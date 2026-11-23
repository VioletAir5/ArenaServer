"""Inspect source dependencies, SQL ownership and declared RPC contracts.

This is a conservative repository boundary check, not a general C++ compiler or
proof of arbitrary dynamically constructed SQL/RPC. Unsupported dynamic service
method selection is rejected rather than silently accepted.
"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path, PurePosixPath
import re
import shlex

SUFFIXES = {".h", ".hpp", ".hh", ".cpp", ".cc", ".c", ".py", ".sql", ".proto"}
CPP = {".h", ".hpp", ".hh", ".cpp", ".cc", ".c"}
SQL = re.compile(r"\b(?:SELECT\s+(?:[^;]*\bFROM\b|(?:pg_catalog\.)?[a-z_]+\s*\()|INSERT\s+INTO\s+|UPDATE\s+(?:[a-z_]+\.)?[a-z_]+\s+SET\s+|DELETE\s+FROM\s+|(?:CREATE|ALTER|DROP)\s+TABLE\s+)", re.I | re.S)
CPP_TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|R"(?P<delim>[^ ()\\\t\r\n]{0,16})\(.*?\)(?P=delim)"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
INCLUDE = re.compile(r'^\s*#\s*include\s*[<"]([^>"\n]+)[>"]', re.M)
COMMON_REQUEST = {"request_id": ("uint64",1), "correlation_id": ("string",2), "deadline_unix_ms": ("uint64",3), "method": ("string",4), "idempotency_key": ("string",5), "payload": ("bytes",6), "service_token": ("string",7), "protocol_version": ("uint32",8), "caller_service": ("string",9), "service_path": ("string",10), "target_service": ("string",11)}
COMMON_RESPONSE = {"request_id": ("uint64",1), "correlation_id": ("string",2), "status": ("Status",3), "retryable": ("bool",4), "payload": ("bytes",5), "protocol_version": ("uint32",6)}


def _line(text, offset):
    return text.count("\n", 0, offset) + 1


def _owner(path):
    bits = PurePosixPath(path).parts
    return bits[1] if bits and bits[0] == "services" and len(bits)>1 else (bits[0] if bits else '')


_CPP_CACHE_THRESHOLD = 4096


def _cpp_uncached(text):
    """Blank comments while preserving source positions and string contents."""
    def replace(match):
        value = match.group()
        return re.sub(r"[^\n]", " ", value) if value.startswith(("//", "/*")) else value
    return CPP_TOKEN.sub(replace, text)


@lru_cache(maxsize=128)
def _cpp_cached(text):
    return _cpp_uncached(text)


def _cpp(text):
    """Keep small lexical fragments from evicting full source strings."""
    return (_cpp_cached(text) if len(text) >= _CPP_CACHE_THRESHOLD
            else _cpp_uncached(text))


def _cpp_code_uncached(text):
    return CPP_TOKEN.sub(lambda match: re.sub(r"[^\n]", " ", match.group()), _cpp(text))


@lru_cache(maxsize=128)
def _cpp_code_cached(text):
    return _cpp_code_uncached(text)


def _cpp_code(text):
    """Mask literals with the same bounded, source-sized cache policy."""
    return (_cpp_code_cached(text) if len(text) >= _CPP_CACHE_THRESHOLD
            else _cpp_code_uncached(text))


# Preserve the existing cache-observation seam; cached values are immutable
# strings keyed by their full text, never files, paths or analyzer results.
for _front, _cached in ((_cpp, _cpp_cached), (_cpp_code, _cpp_code_cached)):
    _front.cache_info = _cached.cache_info
    _front.cache_clear = _cached.cache_clear
    _front.cache_parameters = _cached.cache_parameters


def _strings_uncached(text):
    clean=_cpp(text)
    previous_end=None
    accumulated=''
    start_line=1
    for match in CPP_TOKEN.finditer(clean):
        value=match.group()
        if value.startswith('R"'):
            value=value[value.index("(")+1:value.rindex(")")]
        elif value.startswith('"'):
            try:
                value=ast.literal_eval(value)
            except (SyntaxError,ValueError):
                value=value[1:-1]
        else:
            previous_end=None
            accumulated=''
            continue
        line=_line(text,match.start())
        yield value,line
        gap=clean[previous_end:match.start()] if previous_end is not None else 'reset'
        if re.fullmatch(r"\s*(?:u8|u|U|L)?",gap):
            accumulated+=value
            yield accumulated,start_line
        else:
            accumulated=value
            start_line=line
        previous_end=match.end()


@lru_cache(maxsize=128)
def _strings_cached(text):
    """Retain only immutable literal values and their source line numbers."""
    return tuple(_strings_uncached(text))


def _strings(text):
    """Return an independent iterator over pure, exact-text lexical facts."""
    if len(text) >= _CPP_CACHE_THRESHOLD:
        yield from _strings_cached(text)
    else:
        yield from _strings_uncached(text)


_strings.cache_info = _strings_cached.cache_info
_strings.cache_clear = _strings_cached.cache_clear
_strings.cache_parameters = _strings_cached.cache_parameters


def _constant_string(node):
    if isinstance(node,ast.Constant) and isinstance(node.value,str):
        return node.value
    if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Add):
        left,right=_constant_string(node.left),_constant_string(node.right)
        return left+right if left is not None and right is not None else None
    if isinstance(node,ast.JoinedStr):
        return ''.join(value.value if isinstance(value,ast.Constant) else ' dynamic ' for value in node.values)
    return None


def _scc(edges):
    """Tarjan SCC; return only cycles, including self edges."""
    graph = defaultdict(set)
    for a,b in edges:
        graph[a].add(b)
        graph[b]
    index = 0
    indices, low, stack, active, found = {}, {}, [], set(), []
    def visit(node):
        nonlocal index
        indices[node] = low[node] = index
        index += 1
        stack.append(node)
        active.add(node)
        for child in sorted(graph[node]):
            if child not in indices:
                visit(child)
                low[node] = min(low[node], low[child])
            elif child in active:
                low[node] = min(low[node], indices[child])
        if low[node] == indices[node]:
            part=[]
            while True:
                child=stack.pop()
                active.remove(child)
                part.append(child)
                if child==node:
                    break
            if len(part)>1 or node in graph[node]:
                found.append(sorted(part))
    for node in sorted(graph):
        if node not in indices:
            visit(node)
    return sorted(found)


def _cmake_commands(text):
    # The repository uses plain commands/quoted arguments. Ignore comments,
    # preserve parenthesized generator expressions and quoted whitespace.
    clean=re.sub(r"#[^\n]*", "", text)
    for match in re.finditer(r"\b(add_library|add_executable|target_link_libraries|add_dependencies)\s*\(",clean,re.I):
        start=match.end()
        pos,depth,quote=start,1,False
        while pos<len(clean) and depth:
            ch=clean[pos]
            if ch=='"' and (pos==0 or clean[pos-1]!='\\'):
                quote=not quote
            if not quote:
                depth += (ch=='(')-(ch==')')
            pos+=1
        if depth:
            raise ValueError("unterminated CMake command")
        yield match.group(1).lower(),shlex.split(clean[start:pos-1],posix=True),_line(clean,match.start())


def _balanced_end(text, at, opening, closing):
    """Match one source delimiter while ignoring string and character literals."""
    depth = 0
    for_position = at
    while for_position < len(text):
        token = CPP_TOKEN.match(text, for_position)
        if token:
            for_position = token.end()
            continue
        value = text[for_position]
        if value == opening:
            depth += 1
        elif value == closing:
            depth -= 1
            if depth == 0:
                return for_position
        for_position += 1
    raise ValueError('unclosed source delimiter')


def _proto(text):
    clean = _cpp(text)
    result = {}
    for match in re.finditer(r"\bmessage\s+(\w+)\s*\{", clean):
        begin = match.end() - 1
        end = _balanced_end(clean, begin, '{', '}')
        body = clean[begin + 1:end]
        # Nested enum/message fields are not fields of this message.
        direct = []
        position = 0
        while position < len(body):
            if body[position] == '{':
                position = _balanced_end(body, position, '{', '}') + 1
            else:
                direct.append(body[position])
                position += 1
        result[match.group(1)] = {
            m.group(2): (m.group(1), int(m.group(3)))
            for m in re.finditer(r"(?:repeated\s+|optional\s+)?([\w.]+)\s+(\w+)\s*=\s*(\d+)\s*;", ''.join(direct))}
    statuses = set()
    match = re.search(r"\benum\s+Status\s*\{([^{}]*)\}", clean, re.S)
    if match:
        statuses = {m.group(1) for m in re.finditer(r"(\w+)\s*=\s*\d+\s*;", match.group(1))}
    return result, statuses


def _cpp_arguments(text):
    """Split one closed argument list; nested calls/lambdas stay intact."""
    result, start, at = [], 0, 0
    while at < len(text):
        token = CPP_TOKEN.match(text, at)
        if token:
            at = token.end()
            continue
        if text[at] in '([{':
            opening = text[at]
            at = _balanced_end(text, at, opening, {'(': ')', '[': ']', '{': '}'}[opening]) + 1
        elif text[at] == ',':
            result.append(text[start:at].strip())
            at += 1
            start = at
        else:
            at += 1
    result.append(text[start:].strip())
    return result


@lru_cache(maxsize=128)
def _cpp_function(text, name, *, overloads=False):
    """Find actual definitions, excluding declarations, calls and string decoys."""
    code = _cpp_code(text)
    found = []
    for candidate in re.finditer(r'\b' + re.escape(name) + r'\s*\(', code):
        begin = candidate.end() - 1
        end = _balanced_end(text, begin, '(', ')')
        suffix = re.match(r'\s*(?:const\s*)?(?:noexcept\s*)?\{', code[end + 1:])
        if suffix:
            brace = end + 1 + suffix.end() - 1
            finish = _balanced_end(text, brace, '{', '}')
            prefix = text[max(0, text.rfind('}', 0, candidate.start()) + 1):candidate.start()]
            found.append((text[brace + 1:finish], prefix, candidate.start()))
    if overloads:
        return tuple(found)
    return found[0] if len(found) == 1 else None


def _compact(text):
    return re.sub(r'\s+', '', _cpp(text))


@lru_cache(maxsize=128)
def _cpp_scope(code, position):
    """Identify the lexical brace scope of a literal registration or consumer."""
    stack = []
    for at, char in enumerate(code[:position]):
        if char == '{':
            stack.append(at)
        elif char == '}' and stack:
            stack.pop()
    return tuple(stack)


def _cpp_aliases(text):
    return {m.group(1): m.group(2) for m in re.finditer(
        r'\bnamespace\s+(\w+)\s*=\s*((?:\w+::)*\w+)\s*;', _cpp_code(text))}


def _cpp_type(name, aliases):
    bits = name.split('::')
    if bits[0] in aliases:
        bits = aliases[bits[0]].split('::') + bits[1:]
    return '.'.join(bits)


def _strict_room_wire(sources):
    """Recognize only the current bounded, temporary-then-swap strict codec.

    This checks the finite source shape used below; it is not a claim that arbitrary
    C++ functions with similar names are secure parsers.
    """
    text = _cpp(sources.get('services/room/worker/src/RoomWire.cpp', ''))
    code = _cpp_code(text)
    wire = re.search(r'namespace\s+service::room::wire\s*\{', code)
    if not wire:
        return False
    outer = (*_cpp_scope(code, wire.start()), wire.end() - 1)
    inner = re.match(r'\s*namespace\s*\{', code[wire.end():])
    if not inner:
        return False
    helpers = (*outer, wire.end() + inner.end() - 1)
    parse = _cpp_function(text, 'parseMessage')
    serializer = _cpp_function(text, 'serializeMessage')
    if not parse or not serializer or any(_cpp_scope(code, row[2]) != outer for row in (parse, serializer)):
        return False

    def helper_declaration(name, spelling):
        declarations = list(re.finditer(r'\b' + name + r'\s*=', code))
        if len(declarations) != 1:
            return False
        binding = declarations[0]
        start = re.search(r'\b(?:constexpr\s+unsigned|using)\s+$', code[:binding.start()])
        end = code.find(';', binding.end())
        return (start is not None and end >= 0 and _cpp_scope(code, binding.start()) == helpers
                and _compact(text[start.start():end + 1]) == _compact(spelling))

    if not all(helper_declaration(name, spelling) for name, spelling in (
            ('maxMessageDepth', 'constexpr unsigned maxMessageDepth = 16;'),
            ('Field', 'using Field = google::protobuf::FieldDescriptor;'),
            ('FieldLists', 'using FieldLists = std::array<std::vector<const Field*>, maxMessageDepth + 1>;'))):
        return False

    known = {}
    for body, _, start in _cpp_function(text, 'known', overloads=True):
        if _cpp_scope(code, start) != helpers:
            return False
        signature = _compact(text[start:code.find('{', start)])
        if signature in known:
            return False
        known[signature] = _compact(body)
    expected_known = {
        _compact('known(const google::protobuf::Message& message)'): _compact("""
            FieldLists fields;
            return known(message, fields, 0);
        """),
        _compact('known(const google::protobuf::Message& message, FieldLists& lists, unsigned depth)'): _compact("""
            if (depth > maxMessageDepth) return false;
            const auto* reflection = message.GetReflection();
            if (reflection->GetUnknownFields(message).field_count()) return false;
            auto& fields = lists[depth];
            fields.clear();
            reflection->ListFields(message, &fields);
            for (const auto* field : fields) {
                const auto type = field->cpp_type();
                if (type != Field::CPPTYPE_MESSAGE && type != Field::CPPTYPE_ENUM) continue;
                const auto count = field->is_repeated() ? reflection->FieldSize(message, field) : 1;
                for (int i = 0; i < count; ++i) {
                    if (type == Field::CPPTYPE_MESSAGE) {
                        const auto& child = field->is_repeated()
                            ? reflection->GetRepeatedMessage(message, field, i)
                            : reflection->GetMessage(message, field);
                        if (!known(child, lists, depth + 1)) return false;
                    } else {
                        const auto value = field->is_repeated()
                            ? reflection->GetRepeatedEnumValue(message, field, i)
                            : reflection->GetEnumValue(message, field);
                        if (!field->enum_type()->FindValueByNumber(value)) return false;
                    }
                }
            }
            return true;
        """),
    }
    expected_parse = _compact('''
        const auto parsed = guarded([&] {
            require(!bytes.empty());
            require(maximum <= kMaxPayloadBytes && bytes.size() <= maximum, CodecError::Capacity);
            auto temporary = std::unique_ptr<google::protobuf::Message>(output.New());
            google::protobuf::io::CodedInputStream input(reinterpret_cast<const std::uint8_t*>(bytes.data()), static_cast<int>(bytes.size()));
            input.SetTotalBytesLimit(static_cast<int>(maximum));
            input.SetRecursionLimit(maxMessageDepth);
            require(temporary->ParseFromCodedStream(&input) && input.ConsumedEntireMessage() && known(*temporary));
            require(temporary->SerializeAsString() == bytes, CodecError::NonCanonical);
            output.GetReflection()->Swap(&output, temporary.get());
            return true;
        });
        if (!parsed) return std::unexpected(parsed.error());
        return {};
    ''')
    expected_serializer = _compact('''
        return guarded([&] {
            require(known(message));
            require(maximum <= kMaxPayloadBytes && message.ByteSizeLong() <= maximum, CodecError::Capacity);
            std::string result;
            require(message.SerializeToString(&result));
            return result;
        });
    ''')
    return (known == expected_known and _compact(parse[0]) == expected_parse
            and _compact(serializer[0]) == expected_serializer)


def _native_worker_mailbox(clean, bodies):
    '''Prove the current immutable Job handoffs; unknown queue code fails closed.

    Exact expressions bind admission, queues, CPU and completion to one Job.
    Call discovery masks literals; the frame only permits its const getters.
    '''
    code = _cpp_code(clean)

    def calls(body, name):
        result = []
        for match in re.finditer(r'\b' + re.escape(name) + r'\s*\(', _cpp_code(body)):
            end = _balanced_end(body, match.end() - 1, '(', ')')
            result.append(_compact(body[match.start():end + 1]))
        return result

    def exact_call(body, name, expected):
        return calls(body, name) == [_compact(expected)]

    job = re.search(r'\bstruct\s+Job\s*\{', code)
    if not job:
        return False
    end = _balanced_end(clean, job.end() - 1, '{', '}')
    if _compact(clean[job.end():end]) != (
            'arena::rpc::Requestrequest;arena::internal_rpc::Contextcontext;'
            'Server::Completioncompletion;std::shared_ptr<std::atomic<bool>>cancelled;'
            'boolfinished{false};RoomKeyroom{};std::size_tbytes{0},operations{0};'
            'std::shared_ptr<Computation>computation;'):
        return False
    getters = []
    for match in re.finditer(r'\bjob\s*(?:->|\.)\s*request\b', code):
        getter = re.match(r'\s*\.\s*(method|payload|ByteSizeLong|request_id|correlation_id)\s*\(\s*\)', code[match.end():])
        if not getter:
            return False
        getters.append(getter.group(1))
    if sorted(getters) != sorted(['method'] * 2 + ['payload'] * 3 +
                                ['ByteSizeLong', 'request_id', 'correlation_id']):
        return False
    control = bodies['pumpControl'][0]
    binding = re.search(r'const\s+auto\s*&\s*method\s*=\s*job\s*->\s*request\s*\.\s*method\s*\(\s*\)\s*;', _cpp_code(control))
    expected_control = '''
        while (!busy) {
            if (queue.empty()) {
                std::size_t count;
                { std::lock_guard lock(mutex); count = activeJobs; }
                if (stopping.load() && !count) journal->stop();
                return;
            }
            auto job = std::move(queue.front()); queue.pop_front(); busy = true;
            try {
                if (job->cancelled->load()) { finish(job, arena::rpc::CANCELLED); continue; }
                if (std::chrono::steady_clock::now() >= job->context.deadline) {
                    finish(job, arena::rpc::DEADLINE_EXCEEDED); continue;
                }
                if (!intent() || !journal->stats().accepting) {
                    finish(job, arena::rpc::UNAVAILABLE); continue;
                }
    '''
    if not binding or _compact(control[:binding.start()]) != _compact(expected_control):
        return False
    admission = bodies['admit'][0]
    boundary = re.search(r'\{\s*std::lock_guard\s+lock\(mutex\);', _cpp_code(admission))
    expected_admission = '''
        auto cancelled = std::make_shared<std::atomic<bool>>(false);
        auto job = std::make_shared<Job>(Job{std::move(request), std::move(context),
                                           std::move(completion), cancelled});
        Status rejected = arena::rpc::OK;
        if (job->request.method() == "room.execute") {
            pb::ExecuteRequest request;
            if (!wire::parseMessage(job->request.payload(), request) || !request.has_base())
                rejected = arena::rpc::INVALID_ARGUMENT;
            else {
                job->room = {request.base().room_id(), request.base().incarnation()};
                job->operations = static_cast<std::size_t>(request.operations_size());
                job->bytes = job->request.ByteSizeLong();
                if (!job->operations || job->operations > config.messageBudget)
                    rejected = arena::rpc::OVERLOADED;
            }
        }
    '''
    if not boundary or _compact(admission[:boundary.start()]) != _compact(expected_admission):
        return False
    expected_post = '''
        boost::asio::post(strand, [self = shared_from_this(), job] {
            try {
                if (job->operations) {
                    auto& mailbox = self->mailboxes[job->room];
                    const bool ready = mailbox.empty() && !self->runningRooms.contains(job->room);
                    if (ready) self->readyRooms.push_back(job->room);
                    try { mailbox.push_back(job); }
                    catch (...) { if (ready) self->readyRooms.pop_back(); throw; }
                } else if (job->cancelled->load())
                    self->finish(job, arena::rpc::CANCELLED, false);
                else self->queue.push_back(job);
            } catch (...) {
                if (job->operations) {
                    const auto found = self->mailboxes.find(job->room);
                    if (found != self->mailboxes.end() && found->second.empty())
                        self->mailboxes.erase(found);
                }
                self->finish(job, arena::rpc::OVERLOADED, false);
            }
            self->pump();
        })
    '''
    if not exact_call(admission, 'boost::asio::post', expected_post):
        return False
    pump = bodies['pump'][0]
    expected_prefix = '''
        pumpControl(); if (stopping.load()) drainMailboxes();
        try {
            while (computations.size() < config.computeThreads && !readyRooms.empty()) {
                const auto room = readyRooms.front(); readyRooms.pop_front();
                auto found = mailboxes.find(room);
                if (found == mailboxes.end() || found->second.empty() || runningRooms.contains(room)) continue;
                auto job = found->second.front(); found->second.pop_front();
                try {
                    if (job->cancelled->load()) throw Rejected{arena::rpc::CANCELLED};
                    if (stopping.load() || !intent()) throw Rejected{arena::rpc::UNAVAILABLE};
                    if (std::chrono::steady_clock::now() >= job->context.deadline)
                        throw Rejected{arena::rpc::DEADLINE_EXCEEDED};
                    qualify(job); const auto identity = workerId; runningRooms.insert(room);
                    computations.push_back(job);
                    try { prepareCompletion(job); }
                    catch (...) { computations.pop_back(); runningRooms.erase(room); throw; }
                    { std::lock_guard lock(mutex); ++computing; }
                    try {
    '''
    submit = calls(pump, 'pool->submit')
    submit_at = re.search(r'\bpool\s*->\s*submit\s*\(', _cpp_code(pump))
    if not submit_at or _compact(pump[:submit_at.start()]) != _compact(expected_prefix):
        return False
    expected_submit = '''
        pool->submit([job, identity]() mutable {
            auto cell = job->computation;
            try { cell->response = compute(job, identity); }
            catch (const Rejected& error) { cell->response.set_status(error.status); }
            catch (const std::bad_alloc&) { cell->response.set_status(arena::rpc::OVERLOADED); }
            catch (...) { cell->response.set_status(arena::rpc::INTERNAL); }
            job.reset(); cell->ready.store(true, std::memory_order_release);
            boost::system::error_code ignored;
            arena::runtime::cancelTimer(cell->wakeup, ignored);
        })
    '''
    if submit != [_compact(expected_submit)]:
        return False
    if _compact(bodies['prepareCompletion'][0]) != _compact('''
        auto cell = std::make_shared<Computation>(strand);
        cell->wakeup.expires_at(std::chrono::steady_clock::time_point::max());
        cell->wakeup.async_wait([self = shared_from_this(), job](auto) { self->completeComputation(job); });
        job->computation = std::move(cell);
    '''):
        return False
    completed = bodies['completeComputation'][0]
    selected = re.search(r'\btry\s*\{', _cpp_code(completed))
    if not selected:
        return False
    end = _balanced_end(completed, selected.end() - 1, '{', '}')
    if _compact(completed[selected.end():end]) != _compact('''
        qualify(job);
        if (job->cancelled->load()) finish(job, arena::rpc::CANCELLED, false);
        else if (stopping.load()) finish(job, arena::rpc::UNAVAILABLE, false);
        else if (std::chrono::steady_clock::now() >= job->context.deadline)
            finish(job, arena::rpc::DEADLINE_EXCEEDED, false);
        else finish(job, std::move(job->computation->response), false);
    ''') or len(re.findall(r'\breturn\b', _cpp_code(completed))) != 1:
        return False
    if not exact_call(completed, 'qualify', 'qualify(job)'):
        return False
    if calls(completed, 'finish') != [_compact(value) for value in (
            'finish(job, arena::rpc::CANCELLED, false)',
            'finish(job, arena::rpc::UNAVAILABLE, false)',
            'finish(job, arena::rpc::DEADLINE_EXCEEDED, false)',
            'finish(job, std::move(job->computation->response), false)',
            'finish(job, error.status, false)', 'finish(job, arena::rpc::INTERNAL, false)')]:
        return False
    # Cancellation may recover only the original weak Job and
    # complete it only while it still occupies the control queue.
    cancelled = _cpp_function(clean, 'cancelQueuedControl')
    if not cancelled or _compact(cancelled[0]) != _compact('''
        auto job = pending.lock();
        if (!job) return;
        const auto found = std::find(queue.begin(), queue.end(), job);
        if (found == queue.end()) return;
        queue.erase(found);
        finish(job, arena::rpc::CANCELLED, false);
        job.reset();
        pump();
    '''):
        return False
    # Neither consumer nor the cancellation path may substitute a Job.
    if len(re.findall(r'\bjob\s*=(?!=)', code)) != 5:
        return False
    return True


def _native_worker_dispatch(text, sources):
    """Prove the finite control queue and immutable CPU mailbox dispatch."""
    clean, code = _cpp(text), _cpp_code(text)
    aliases = _cpp_aliases(text)
    problem = 'unsupported native shared-handler dispatch or strict codec dataflow'
    if aliases.get('pb') != 'arena::room' or 'wire' in aliases or not _strict_room_wire(sources):
        return {}, problem
    bodies = {name: _cpp_function(clean, name) for name in
              ('admit', 'pump', 'pumpControl', 'qualify', 'compute', 'prepareCompletion',
               'completeComputation', 'parse', 'response', 'receipt', 'health')}
    if not all(bodies.values()):
        return {}, problem
    parsed = _compact(bodies['parse'][0])
    serialized = _compact(bodies['response'][0])
    if (not re.search(r'\btemplate\s*<\s*class\s+Message\s*>\s*Message\s*$', bodies['parse'][1])
            or not parsed.startswith('Messagevalue;autoparsed=wire::parseMessage(job.request.payload(),value);')
            or 'if(!parsed)throwRejected{codecStatus(parsed.error())};' not in parsed
            or not parsed.endswith('returnvalue;')
            or len(re.findall(r'\breturn\b', _cpp_code(bodies['parse'][0]))) != 1
            or 'r.set_payload(decoded(wire::serializeMessage(message)));' not in serialized
            or not serialized.endswith('returnr;')
            or len(re.findall(r'\breturn\b', _cpp_code(bodies['response'][0]))) != 1
            or not _native_worker_mailbox(clean, bodies)):
        return {}, problem
    for function, signature in (('parse', 'parse(constJob&job)const'),
                                ('response', 'response(constJob&job,constMessage&message)')):
        at = bodies[function][2]
        if _compact(clean[at:clean.find('{', at)]) != signature:
            return {}, problem
    binding = re.search(r'const\s+auto\s*&\s*(\w+)\s*=\s*job\s*->\s*request\s*\.\s*method\s*\(\s*\)\s*;', bodies['pumpControl'][0])
    if not binding:
        return {}, problem
    tail = bodies['pumpControl'][0][binding.end():]
    tail = tail[:tail.find('}')].strip()
    selector = re.escape(binding.group(1))
    branch = re.compile(r'(?:else\s+)?if\s*\(\s*' + selector +
                        r'\s*==\s*"([a-z][a-z0-9_.]*)"\s*\)\s*'
                        r'(\w+)\s*\(\s*job\s*(?:,\s*(true|false)\s*)?\)\s*;')
    dispatch, spans = {}, []
    for row in branch.finditer(tail):
        method, function, flag = row.groups()
        if method in dispatch:
            return {}, problem
        dispatch[method] = function
        spans.append(row.span())
    remainder = tail
    for begin, end in reversed(spans):
        remainder = remainder[:begin] + remainder[end:]
    if _compact(remainder) != 'elsefinish(job,arena::rpc::NOT_FOUND);' or not dispatch:
        return {}, problem
    response_function = bodies['response']
    if not re.search(r'const\s+Message\s*&\s*message', clean[response_function[2]:clean.find('{', response_function[2])]):
        return {}, problem
    receipt_type = re.search(r'((?:\w+::)+\w+)\s*$', bodies['receipt'][1])
    if not receipt_type:
        return {}, problem
    reply_type = _cpp_type(receipt_type.group(1), aliases)
    receipt_body = bodies['receipt'][0]
    receipt_return = re.search(r'\breturn\s+(\w+)\s*;', _cpp_code(receipt_body))
    if not receipt_return or not re.search(r'\b' + re.escape(receipt_type.group(1)) + r'\s+' + receipt_return.group(1) + r'\s*;', _cpp_code(receipt_body)):
        return {}, problem

    def response_types(body):
        variables = {m.group(2): _cpp_type(m.group(1), aliases) for m in re.finditer(
            r'\b((?:\w+::)+\w+)\s+(\w+)\s*;', _cpp_code(body))}
        output = set()
        for call in re.finditer(r'\bresponse\s*\(', _cpp_code(body)):
            begin = call.end() - 1
            end = _balanced_end(body, begin, '(', ')')
            args = _cpp_arguments(body[begin + 1:end])
            if len(args) != 2 or _compact(args[0]) not in ('*job', 'job'):
                return None
            value = args[1]
            if re.fullmatch(r'\w+', value) and value in variables:
                output.add(variables[value])
            elif re.fullmatch(r'receipt\s*\(.*\)', value, re.S):
                output.add(reply_type)
            else:
                return None
        return output or None

    result = {}
    for method, function in dispatch.items():
        body = _cpp_function(clean, function)
        if not body:
            return {}, problem
        requests = re.findall(r'\bparse\s*<\s*((?:\w+::)+\w+)\s*>\s*\(\s*\*job\s*\)', _cpp_code(body[0]))
        emitted = response_types(body[0])
        if len(requests) != 1 or emitted is None:
            return {}, problem
        result[method] = (_cpp_type(requests[0], aliases), emitted, body[0])
    compute = bodies['compute'][0]
    request = re.search(r'\b((?:\w+::)+\w+)\s+request\s*;', _cpp_code(compute))
    qualified = re.findall(r'\bparse\s*<\s*((?:\w+::)+\w+)\s*>\s*\(\s*\*job\s*\)', _cpp_code(bodies['qualify'][0]))
    if (not request or qualified != [request.group(1)]
            or not _compact(compute).startswith(_compact('''
                pb::ExecuteRequest request;
                check(bool(wire::parseMessage(job->request.payload(), request)));
            '''))
            or len(re.findall(r'\bwire\s*::\s*parseMessage\s*\(', _cpp_code(compute))) != 1
            or not _compact(compute).endswith('returnresponse(*job,reply);')
            or len(re.findall(r'\breturn\b', _cpp_code(compute))) != 1):
        return {}, problem
    emitted = response_types(compute)
    if emitted is None:
        return {}, problem
    result['room.execute'] = (_cpp_type(request.group(1), aliases), emitted, compute)
    health = bodies['health'][0]
    emitted = response_types(health)
    if emitted is None or 'Jobjob{request,{},{},{}};' not in _compact(health):
        return {}, problem
    result['health.ready'] = (None, emitted, health)
    return result, None


def _returned_native_lambda(body, prelude=''):
    """Extract the sole returned lambda, with no alternate factory return."""
    if not body:
        return None
    source = _cpp(body[0]).strip()
    code = _cpp_code(source)
    match = re.search(r'\breturn\s+(\[)', code)
    if not match or _compact(source[:match.start()]) != _compact(prelude):
        return None
    capture_end = _balanced_end(source, match.start(1), '[', ']')
    brace = code.find('{', capture_end + 1)
    if brace < 0:
        return None
    end = _balanced_end(source, brace, '{', '}')
    return source[match.start(1):end + 1] if _compact(source[end + 1:]) == ';' else None


def _lobby_execute_delegate(handler, sources):
    if _compact(handler) != 'service::lobby::makeLobbyExecuteHandler(weakService,structuredLog.playerHasher())':
        return None
    source = _cpp(sources.get('services/lobby/src/LobbyRpcHandlers.cpp', ''))
    entry = _cpp_function(source, 'makeLobbyExecuteHandler')
    if not entry or _compact(entry[0]) != 'returnmakeExecuteHandler(std::move(service),false,std::move(playerHasher));':
        return None
    body = _returned_native_lambda(_cpp_function(source, 'makeExecuteHandler'),
                                   'using Server = arena::internal_rpc::Server;')
    if body is None:
        return None
    compact = _compact(_cpp_code(body))
    if ('arena::lobby::ExecuteRequesttyped;constbooldecoded=typed.ParseFromString(request.payload());' not in compact
            or compact.count('typed.ParseFromString(') != 1
            or compact.count('owner->execute(') != 1
            or 'owner->execute(std::move(typed),std::move(context),' not in compact
            or 'arena::lobby::ExecuteReplyreply;reply=std::move(*result);' not in compact
            or '!reply.SerializeToArray(payload->data(),static_cast<int>(payload->size()))' not in compact
            or 'auto*payload=response.mutable_payload();' not in compact):
        return None
    return body


_OPERATIONS_IMPLEMENTATION = 'services/lobby/app/NormalAckOperationsServer.cpp'
_OPERATIONS_BINDINGS = {
    'lobby.normal_ack.arm': ('Arm', 'normal_ack_manifest_v1', 'normal_ack_status_v1'),
    'lobby.normal_ack.status': ('Status', 'normal_ack_header_v1', 'normal_ack_status_v1'),
    'lobby.normal_ack.stop': ('Stop', 'normal_ack_header_v1', 'normal_ack_status_v1'),
    'lobby.hot_offer.status': ('Status,true', 'hot_offer_status_request_v1', 'hot_offer_status_reply_v1'),
}


def _operations_transport_matches(sources, transport):
    source = _cpp(sources[_OPERATIONS_IMPLEMENTATION])
    code = _cpp_code(source)
    header = _cpp(sources.get('services/lobby/app/NormalAckOperationsServer.h', ''))
    capacity = re.search(r'\bwireFrameBytes\s*=\s*(\d+)\s*\*\s*(\d+)\s*;', _cpp_code(header))
    if not capacity or not isinstance(transport, dict):
        return False
    expected_frame = int(capacity[1]) * int(capacity[2]) - 4
    if transport.get('max_frame_bytes') != expected_frame:
        return False
    checks = (
        'server.service = "lobby";',
        'server.endpoint = {boost::asio::ip::address_v4::loopback(), m_config.port};',
        'server.callerTokens.emplace("operations", token);',
        'server.maxPeers = server.maxActive = 1;',
        'server.maxFrame = NormalAckOperationsConfig::wireFrameBytes - 4;',
        'server.allowConnectionReuse = false;',
        'server.strictRequestWire = true;',
    )
    # Inspect source spellings, then verify the matches start at live
    # code in the same direct scope as the native handler map.
    declaration = re.search(r'\bServer::Handlers\s+handlers\s*;', code)
    if not declaration:
        return False
    scope = _cpp_scope(code, declaration.start())
    for snippet in checks:
        tokens = re.findall(r'"[^"]*"|\w+|[^\s]', snippet)
        pattern = r'(?<!\w)' + r'\s*'.join(map(re.escape, tokens))
        matches = list(re.finditer(pattern, source))
        if (len(matches) != 1 or not code[matches[0].start():].startswith('server')
                or _cpp_scope(code, matches[0].start()) != scope):
            return False
    return True


def _operations_delegate(name, handler, clean):
    command, _, _ = _OPERATIONS_BINDINGS[name]
    if _compact(handler) != 'Gate::handler(m_gate,service,m_config.binding,NormalAckCommand::' + command + ')':
        return None
    raw = _returned_native_lambda(_cpp_function(clean, 'handler'))
    if raw is None:
        return None
    compact = _compact(raw)
    start = re.match(r'\[gate=std::move\(gate\),weak=std::move\(weak\),binding,kind,hot\]'
                     r'\(rpc::Requestrequest,arena::internal_rpc::Contextcontext,Server::Completioncomplete\)'
                     r'->Server::Cancellation\{', compact)
    if not start:
        return None
    hot = re.search(r'\bif\s*\(\s*hot\s*\)\s*\{', _cpp_code(raw))
    if not hot:
        return None
    hot_end = _balanced_end(raw, hot.end() - 1, '{', '}')
    head = _compact(raw[:hot.start()])
    hot_body = _compact(raw[hot.end():hot_end])
    normal = _compact(raw[hot_end + 1:])
    if ('if(request.caller_service()!="operations"){failReply(complete,rpc::UNAUTHENTICATED);return{};}' not in head
            or 'constautobytes=std::as_bytes(std::span(request.payload().data(),request.payload().size()));' not in head
            or not hot_body.startswith('if(!decodeHotOfferStatusRequest(bytes,binding)){failReply(complete,rpc::INVALID_ARGUMENT);returncancellation;}')
            or not normal.startswith('autodecoded=decodeNormalAckHeader(bytes,binding);if(!decoded||*decoded!=kind){failReply(complete,rpc::INVALID_ARGUMENT);returncancellation;}')
            or 'encodeHotOfferStatus(*status,binding)' not in hot_body
            or 'encodeNormalAckStatus(*status,binding,kind)' not in normal
            or any('reply.set_payload(encoded->data(),encoded->size());' not in body for body in (hot_body, normal))
            or re.findall(r'\bservice->(\w+)\(', _cpp_code(hot_body)) != ['hotOfferStatus']
            or re.findall(r'\bservice->(\w+)\(', _cpp_code(normal)) != ['armNormalAck', 'normalAckStatus', 'stopNormalAck']
            or _compact("""
                if (kind == NormalAckCommand::Arm) {
                    auto manifest = decodeNormalAckManifest(bytes, binding);
                    if (!manifest) {
                        callback(std::unexpected(rpc::INVALID_ARGUMENT));
                        return cancellation;
                    }
                    admission = service->armNormalAck(std::move(*manifest), std::move(callback));
                } else if (kind == NormalAckCommand::Status)
                    admission = service->normalAckStatus(std::move(callback));
                else admission = service->stopNormalAck(std::move(callback));
            """) not in normal):
        return None
    return raw


def _native_registrations(text, sources=None):
    """Inspect literal native listener maps and narrowly proven shared dispatch."""
    sources = sources or {}
    clean, code = _cpp(text), _cpp_code(text)
    registered, handlers, problems = {}, {}, []
    aliases = _cpp_aliases(text)
    operations_listener = clean == _cpp(sources.get(_OPERATIONS_IMPLEMENTATION, '')) and bool(clean)
    maps = list(re.finditer(r'\b(?:arena::internal_rpc::)?Server::Handlers\s+(\w+)\s*;', code))
    constructors = []
    pattern = r'\b(?:arena::internal_rpc::)?Server\s+\w+\s*\(|\bstd::make_unique\s*<\s*(?:arena::internal_rpc::)?Server\s*>\s*\('
    for constructor in re.finditer(pattern, code):
        begin = constructor.end() - 1
        try:
            end = _balanced_end(clean, begin, '(', ')')
            constructors.append((_cpp_arguments(clean[begin + 1:end]), constructor.start(), end + 1))
        except ValueError:
            problems.append((_line(clean, begin), 'unclosed native Server construction'))
    shared, shared_problem = None, None
    for declaration in maps:
        registry = declaration.group(1)
        scope = _cpp_scope(code, declaration.start())
        consumers = [(begin, end) for args, begin, end in constructors
                     if len(args) == 3 and _compact(args[2]) == 'std::move(' + registry + ')'
                     and begin > declaration.end() and _cpp_scope(code, begin) == scope]
        if len(consumers) != 1:
            problems.append((_line(clean, declaration.start()), 'native handler registry requires one direct Server consumer in its own scope'))
        registry_uses = [(declaration.start(), declaration.end()), *consumers]
        pattern = r'\b' + re.escape(registry) + r'\s*(?:\.\s*(\w+)\s*\(|(\[)|=)'
        allowed_alias_uses = defaultdict(list)
        for mutation in re.finditer(pattern, code):
            line = _line(clean, mutation.start())
            if mutation.group(1) != 'emplace':
                problems.append((line, 'unsupported native handler map mutation'))
                continue
            begin = mutation.end() - 1
            try:
                end = _balanced_end(clean, begin, '(', ')')
            except ValueError:
                problems.append((line, 'unclosed native handler registration'))
                continue
            registry_uses.append((mutation.start(), end + 1))
            if _cpp_scope(code, mutation.start()) != scope:
                problems.append((line, 'native handler map mutation outside its closed declaration scope'))
            args = _cpp_arguments(clean[begin + 1:end])
            if len(args) != 2 or not re.fullmatch(r'"([a-z][a-z0-9_.]*)"', args[0]):
                problems.append((line, 'native registration requires a literal method'))
                continue
            name, handler = args[0][1:-1], args[1]
            emitted = None
            if re.fullmatch(r'\w+', handler):
                if shared is None:
                    shared, shared_problem = _native_worker_dispatch(clean, sources)
                bindings = list(re.finditer(r'\b(?:const\s+)?auto\s+' + re.escape(handler) + r'\s*=\s*\[', code))
                if len(bindings) != 1 or name not in shared or shared_problem:
                    problems.append((line, shared_problem or 'unsupported named native handler'))
                    continue
                binding = bindings[0]
                if (not declaration.end() <= binding.start() < mutation.start()
                        or _cpp_scope(code, binding.start()) != scope):
                    problems.append((line, 'native shared handler binding is outside its listener scope'))
                    continue
                brace = code.find('{', binding.end())
                finish = _balanced_end(clean, brace, '{', '}')
                lambda_body = clean[brace + 1:finish]
                compact = _compact(lambda_body)
                if ('returnself->admit(std::move(request),std::move(context),std::move(complete));' not in compact
                        or len(re.findall(r'\brequest\b', _cpp_code(lambda_body))) != 1):
                    problems.append((line, 'named handler does not forward the original request to the verified queue'))
                    continue
                allowed_alias_uses[handler].extend([(binding.start(), finish + 1), (mutation.start(), end + 1)])
                request, emitted, body = shared[name]
            else:
                if operations_listener and name in _OPERATIONS_BINDINGS:
                    body = _operations_delegate(name, handler, clean)
                elif handler.lstrip().startswith('['):
                    body = handler
                elif name == 'lobby.execute':
                    body = _lobby_execute_delegate(handler, sources)
                else:
                    body = None
                if body is None:
                    problems.append((line, 'native handler requires an inline lambda or proven finite shared dispatch'))
                    continue
                request = None
                parsed = []
                body_code = _cpp_code(body)
                for candidate in re.finditer(r'\b((?:\w+::)+\w+)\s+(\w+)\s*;', body_code):
                    variable = re.escape(candidate.group(2))
                    direct = re.search(r'\b' + variable + r'\s*\.\s*ParseFromString\s*\(', body_code)
                    strict = re.search(r'\bservice::room::wire::parseMessage\s*\(\s*\w+\s*\.\s*payload\s*\(\s*\)\s*,\s*' + variable + r'\s*,\s*4096\s*\)', body_code)
                    if direct or strict and _strict_room_wire(sources):
                        parsed.append(_cpp_type(candidate.group(1), aliases))
                if len(parsed) > 1:
                    problems.append((line, 'native handler parses multiple unsupported request types'))
                request = parsed[0] if len(parsed) == 1 else None
                if re.search(r'\bself\s*->\s*health\s*\(\s*request\s*\)', body_code):
                    if shared is None:
                        shared, shared_problem = _native_worker_dispatch(clean, sources)
                    if shared_problem or name != 'health.ready':
                        problems.append((line, shared_problem or 'unsupported native health delegation'))
                    else:
                        request, emitted, _ = shared[name]
            if name in registered:
                problems.append((line, 'duplicate native handler registration'))
            registered[name] = (request, name, line)
            handlers[name] = (body, line, emitted)
        for use in re.finditer(r'\b' + re.escape(registry) + r'\b', code):
            if not any(begin <= use.start() < end for begin, end in registry_uses):
                problems.append((_line(clean, use.start()), 'native handler map escapes its closed listener'))
        for alias, allowed in allowed_alias_uses.items():
            for use in re.finditer(r'\b' + re.escape(alias) + r'\b', code):
                if not any(begin <= use.start() < end for begin, end in allowed):
                    problems.append((_line(clean, use.start()), 'native shared handler alias is mutable or escapes the closed listener'))
    return registered, handlers, problems


def _module_path(node, path):
    if isinstance(node,ast.Import):
        return [item.name for item in node.names]
    if not isinstance(node,ast.ImportFrom):
        return []
    if node.level:
        parts=list(PurePosixPath(path).parent.parts)
        parts=parts[:len(parts)-node.level+1]
        return [".".join(parts+([node.module] if node.module else []))]
    return [node.module or ""]


def _registrations(tree, class_name="StorageService"):
    """Read literal dispatch bindings and reject unsupported registry mutation."""
    registrations={}
    problems=[]
    service=next((node for node in tree.body if isinstance(node,ast.ClassDef) and node.name==class_name),None)
    if service is None:
        return registrations,{},problems
    methods={node.name:node for node in service.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}
    init=methods.get('__init__')
    checked_loop_assignments=set()

    def is_registry(node):
        return isinstance(node,ast.Attribute) and isinstance(node.value,ast.Name) and node.value.id=='self' and node.attr=='handlers'

    def record(name,request,handler,line):
        if name in registrations:
            problems.append((line,'duplicate dispatch registration: '+name))
        registrations[name]=(request,handler,line)

    def binding(name,value,line):
        if not isinstance(name,ast.Constant) or not isinstance(name.value,str):
            problems.append((line,'dynamic dispatch key cannot be checked against its exact loop binding'))
            return
        if isinstance(value,ast.Attribute) and isinstance(value.value,ast.Name) and value.value.id=='self':
            record(name.value,None,value.attr,line)
        elif (isinstance(value,ast.Call) and isinstance(value.func,ast.Attribute) and value.func.attr=='_handler' and len(value.args)==2
              and isinstance(value.args[0],ast.Constant) and isinstance(value.args[0].value,str)
              and isinstance(value.args[1],ast.Attribute) and isinstance(value.args[1].value,ast.Name) and value.args[1].value.id=='self'):
            record(name.value,value.args[0].value,value.args[1].attr,line)
        else:
            problems.append((line,'unsupported dispatch binding for '+name.value))

    if init:
        # Accept the current literal loop only when its actual assignment
        # binds the same method/request/handler variables from those rows.
        # An unused row table or an unrelated dynamic write proves no API.
        for node in ast.walk(init):
            if not (isinstance(node,ast.For) and isinstance(node.iter,(ast.Tuple,ast.List)) and isinstance(node.target,(ast.Tuple,ast.List)) and len(node.target.elts)==3 and all(isinstance(item,ast.Name) for item in node.target.elts)):
                continue
            key_name,request_name,handler_name=(item.id for item in node.target.elts)
            matching=[]
            for statement in node.body:
                if not isinstance(statement,ast.Assign) or len(statement.targets)!=1:
                    continue
                target,value=statement.targets[0],statement.value
                if (isinstance(target,ast.Subscript) and is_registry(target.value)
                        and isinstance(target.slice,ast.Name) and target.slice.id==key_name
                        and isinstance(value,ast.Call) and isinstance(value.func,ast.Attribute)
                        and isinstance(value.func.value,ast.Name) and value.func.value.id=='self'
                        and value.func.attr=='_handler' and len(value.args)==2 and not value.keywords
                        and isinstance(value.args[0],ast.Name) and value.args[0].id==request_name
                        and isinstance(value.args[1],ast.Name) and value.args[1].id==handler_name):
                    matching.append(statement)
            if len(matching)!=1:
                continue
            rows=[]
            for row in node.iter.elts:
                if not isinstance(row,(ast.Tuple,ast.List)) or len(row.elts)!=3:
                    break
                method,request,handler=row.elts
                if not (isinstance(method,ast.Constant) and isinstance(method.value,str) and isinstance(request,ast.Constant) and isinstance(request.value,str) and isinstance(handler,ast.Attribute) and isinstance(handler.value,ast.Name) and handler.value.id=='self'):
                    break
                rows.append((method.value,request.value,handler.attr,row.lineno))
            else:
                checked_loop_assignments.add(id(matching[0]))
                for row in rows:
                    record(*row)
        for node in ast.walk(init):
            if isinstance(node,ast.Assign):
                for target in node.targets:
                    if isinstance(target,ast.Subscript) and is_registry(target.value):
                        if id(node) not in checked_loop_assignments:
                            binding(target.slice,node.value,node.lineno)
                    elif is_registry(target):
                        if isinstance(node.value,ast.Dict):
                            for key,value in zip(node.value.keys,node.value.values):
                                binding(key,value,node.lineno)
                        else:
                            problems.append((node.lineno,'dispatch registry must be constructed from checked literal bindings'))
            elif isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and is_registry(node.func.value):
                problems.append((node.lineno,'unsupported dispatch registry mutation: '+node.func.attr))
            elif isinstance(node,(ast.AugAssign,ast.AnnAssign,ast.Delete)):
                targets=node.targets if isinstance(node,ast.Delete) else [node.target]
                if any(is_registry(target) or isinstance(target,ast.Subscript) and is_registry(target.value) for target in targets):
                    problems.append((node.lineno,'unsupported dispatch registry mutation'))
    for name,method in methods.items():
        if name=='__init__':
            continue
        for node in ast.walk(method):
            if isinstance(node,ast.Assign) and any(is_registry(target) or isinstance(target,ast.Subscript) and is_registry(target.value) for target in node.targets):
                problems.append((node.lineno,'dispatch registry mutation outside constructor requires explicit analysis'))
            elif isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and is_registry(node.func.value):
                problems.append((node.lineno,'dispatch registry mutation outside constructor requires explicit analysis'))
    return registrations,methods,problems


def analyze(root, contract_path=None, policy_path=None):
    """Return JSON-serializable diagnostics and the source-derived graphs."""
    root=Path(root).resolve()
    contract_path=Path(contract_path) if contract_path else root/'services/storage/contract.json'
    policy_path=Path(policy_path) if policy_path else root/'tools/architecture/boundary_policy.json'
    contract=json.loads(contract_path.read_text(encoding='utf-8-sig'))
    policy=json.loads(policy_path.read_text(encoding='utf-8-sig'))
    issues=[]
    def issue(code,path,line,message):
        issues.append(dict(code=code,path=str(path),line=line,message=message))
    contract_files=[(contract_path,contract)]
    service_root = root / 'services'
    primary_service = contract.get('service') if isinstance(contract, dict) else None
    candidates = (*service_root.glob('*/contract.json'), *service_root.glob('*/contract.*.json'))
    for candidate in sorted(candidates):
        if candidate.resolve() == contract_path.resolve():
            continue
        supplemental = candidate.name != 'contract.json'
        if not supplemental and candidate.parent.name == primary_service:
            continue
        value = json.loads(candidate.read_text(encoding='utf-8-sig'))
        if supplemental and (not isinstance(value, dict)
                or value.get('service') != candidate.parent.name
                or value.get('registration_kind') != 'native_server'):
            issue('contract_fields', candidate.relative_to(root), 1,
                  'supplemental listener must declare its owning service and native registration')
            continue
        contract_files.append((candidate, value))
    sources={}
    for source_root in policy['source_roots']:
        for path in sorted((root/source_root).rglob('*')):
            if path.is_file() and (path.suffix in SUFFIXES or path.name=='CMakeLists.txt'):
                relative=path.relative_to(root).as_posix()
                sources[relative]=path.read_text(encoding='utf-8-sig')
    allowed=policy['module_dependencies']
    sql_files=set(policy['sql_implementation_files'])
    includes,imports,build,rpc_calls=[],[],[],[]
    include_index={}
    for path in sources:
        bits=PurePosixPath(path).parts
        if 'include' in bits:
            at=bits.index('include')
            include_name='/'.join(bits[at+1:])
            if include_name in include_index and include_index[include_name]!=path:
                issue('ambiguous_project_include',path,1,f'{include_name} also resolves to {include_index[include_name]}')
            else:
                include_index[include_name]=path
        elif path.endswith('.proto'):
            include_index[PurePosixPath(path).stem+'.pb.h']=path
    trees={}
    def dependency(kind,path,line,target):
        owner,other=_owner(path),_owner(target)
        if owner==other:
            return
        if other not in allowed.get(owner,[]):
            issue(kind+'_boundary',path,line,f'{owner} must not depend on {other}: {target}')
        if kind=='include' and '/src/' in target:
            issue('private_implementation',path,line,f'cross-module private source include: {target}')
    for path,text in sources.items():
        owner=_owner(path)
        if owner not in allowed:
            issue('unknown_module',path,1,f'new module {owner} requires explicit policy')
        is_sql_allowed=path in sql_files
        strings=[]
        if PurePosixPath(path).suffix in CPP:
            clean=_cpp(text)
            code=_cpp_code(text)
            for match in INCLUDE.finditer(clean):
                if not code[match.start():match.end()].lstrip().startswith('#'):
                    continue
                name=match.group(1)
                line=_line(text,match.start())
                if any(name==header or header.endswith('/') and name.startswith(header) for header in policy['database_headers']) and not is_sql_allowed:
                    issue('database_driver',path,line,f'database implementation header {name} is private to Storage')
                candidate=(PurePosixPath(path).parent/name).as_posix()
                # Resolve relative ../ paths without requiring the included file
                # to exist on the host's native path syntax.
                resolved_candidate=(root/candidate).resolve()
                candidate=resolved_candidate.relative_to(root).as_posix() if resolved_candidate.is_relative_to(root) else ''
                target=candidate if candidate in sources else include_index.get(name)
                if target:
                    includes.append(dict(source=path,target=target,line=line))
                    dependency('include',path,line,target)
                elif name.startswith(('net/','auth/','match/','room/','arena/','services/')):
                    issue('unresolved_project_include',path,line,f'project include not found: {name}')
            strings=list(_strings(text))
            if not is_sql_allowed:
                for execution in re.finditer(r'\b(?:PQexec(?:Params|Prepared)?|sqlite3_exec|mysql_query)\s*\(',code):
                    issue('database_driver',path,_line(text,execution.start()),'direct native database execution belongs to Storage persistence')
            for match in re.finditer(r'\b(\w+)\.set_method\s*\((.*?)\)',code,re.S):
                args=clean[match.start(2):match.end(2)].strip()
                literal=re.fullmatch(r'"([a-z][a-z0-9_.]*)"',args)
                if literal:
                    targets = set()
                    for target_match in re.finditer(r'\b' + re.escape(match.group(1)) + r'\.set_target_service\s*\((.*?)\)', code, re.S):
                        argument = clean[target_match.start(1):target_match.end(1)].strip()
                        target_literal = re.fullmatch(r'"([a-z][a-z0-9_-]*)"', argument)
                        if target_literal:
                            targets.add(target_literal.group(1))
                        else:
                            issue('dynamic_rpc_target', path, _line(text, target_match.start()),
                                  'explicit service target must be a declared literal')
                    if len(targets) > 1:
                        issue('dynamic_rpc_target', path, _line(text, match.start()), 'one request variable has ambiguous service targets')
                    rpc_calls.append(dict(source=path,caller=owner,method=literal.group(1),target=next(iter(targets)) if len(targets)==1 else None,line=_line(text,match.start())))
                elif owner!='shared':
                    issue('dynamic_rpc_method',path,_line(text,match.start()),'service RPC method must be a declared literal')
        elif path.endswith('.py'):
            try:
                tree=ast.parse(text,filename=path)
                trees[path]=tree
            except SyntaxError as error:
                issue('parse_error',path,error.lineno or 1,str(error))
                continue
            nodes=list(ast.walk(tree))
            docs={id(node.value) for node in nodes if isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str)}
            for node in nodes:
                for module in _module_path(node,path):
                    first=module.split('.')[0]
                    if first in policy['database_driver_modules'] and not is_sql_allowed:
                        issue('database_driver',path,node.lineno,f'database driver {module} is private to Storage persistence')
                    if module.startswith(('services.','shared.','domain.')):
                        target=module.replace('.','/')+'.py'
                        imports.append(dict(source=path,target=target,line=node.lineno))
                        dependency('import',path,node.lineno,target)
                if isinstance(node,ast.Constant) and isinstance(node.value,str) and id(node) not in docs:
                    strings.append((node.value,node.lineno))
                if isinstance(node,(ast.BinOp,ast.JoinedStr)):
                    value=_constant_string(node)
                    if value is not None:
                        strings.append((value,node.lineno))
                if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute):
                    if node.func.attr in ('execute','executemany','cursor','copy') and not is_sql_allowed and path not in policy.get('redis_implementation_files',[]):
                        issue('sql_boundary',path,node.lineno,'direct database execution belongs to Storage persistence')
                    elif node.func.attr=='call' and owner!='shared':
                        argument=node.args[0] if node.args else next((k.value for k in node.keywords if k.arg=='method'),None)
                        method=_constant_string(argument)
                        if method is not None and re.fullmatch('[a-z][a-z0-9_.]*',method) and '.' in method:
                            rpc_calls.append(dict(source=path,caller=owner,method=method,line=node.lineno))
                        else:
                            issue('dynamic_rpc_method',path,node.lineno,'service RPC method must be a declared literal')
        elif path.endswith('.sql'):
            if not any(path.startswith(prefix+'/') for prefix in policy['sql_data_roots']):
                issue('sql_file_boundary',path,1,'SQL file must belong to Storage migrations or fixtures')
        if not is_sql_allowed:
            for value,line in strings:
                if SQL.search(value):
                    issue('sql_boundary',path,line,'SQL belongs to Storage persistence; business code must use a repository/RPC')
    # Build graph derives declared project targets and literal links from all
    # production CMake files, including newly added services.
    targets={}
    commands=[]
    for path,text in sources.items():
        if PurePosixPath(path).name!='CMakeLists.txt':
            continue
        try:
            for command,args,line in _cmake_commands(text):
                commands.append((command,args,line,path))
                if command in ('add_library','add_executable') and args:
                    if '$' in args[0] or 'ALIAS' in args:
                        issue('cmake_dynamic_dependency',path,line,'dynamic/alias project target declarations require explicit supported resolution')
                    targets[args[0]]=path
        except ValueError as error:
            issue('cmake_parse',path,1,str(error))
    utility_targets={match.group(1) for path,text in sources.items() if PurePosixPath(path).name=='CMakeLists.txt' for match in re.finditer(r'\badd_custom_target\s*\(\s*([A-Za-z_][A-Za-z_0-9]*)',_cpp(text))}
    for command,args,line,path in commands:
        if command not in ('target_link_libraries','add_dependencies') or not args:
            continue
        source=args[0]
        for target in args[1:]:
            if '$' in target or (target.startswith('arena_') and target not in targets and target not in utility_targets):
                issue('cmake_dynamic_dependency',path,line,f'unresolved project dependency: {target}')
            if target in targets:
                build.append(dict(source=source,target=target,path=path,line=line))
                dependency('build',targets.get(source,path),line,targets[target])
    # Validate contract identity and every registration against real handlers,
    # proto types, envelope fields and public status enum.
    try:
        proto,statuses=_proto(sources.get('shared/proto/rpc.proto',''))
    except ValueError as error:
        issue('proto_parse', 'shared/proto/rpc.proto', 1, str(error))
        proto, statuses = {}, set()
    payload_proto = {}
    short_proto = defaultdict(list)
    for proto_path, proto_source in sources.items():
        if not proto_path.endswith('.proto'):
            continue
        try:
            messages, _ = _proto(proto_source)
        except ValueError as error:
            issue('proto_parse', proto_path, 1, str(error))
            continue
        package = re.search(r'\bpackage\s+([\w.]+)\s*;', _cpp(proto_source))
        prefix = package.group(1) + '.' if package else ''
        for message in messages:
            payload_proto[prefix + message] = proto_path
            short_proto[message].append(proto_path)
    for message, paths in short_proto.items():
        if len(paths) == 1:
            payload_proto[message] = paths[0]
    native_implementations = {c.get('implementation') for _, c in contract_files
                              if isinstance(c, dict) and c.get('registration_kind') == 'native_server'}
    for path, source in sources.items():
        if PurePosixPath(path).suffix in CPP and re.search(r'\bServer::Handlers\s+\w+', _cpp_code(source)) and re.search(r'\bServer\s+\w+\s*\(|\bstd::make_unique\s*<\s*(?:arena::internal_rpc::)?Server\s*>', _cpp_code(source)):
            if path not in native_implementations:
                issue('contract_native_undeclared', path, 1, 'native Server handler registration requires a service contract')
    for name,expected in (('Request',COMMON_REQUEST),('Response',COMMON_RESPONSE)):
        for field,spec in expected.items():
            if proto.get(name,{}).get(field)!=spec:
                issue('rpc_envelope','shared/proto/rpc.proto',1,f'{name}.{field} must be {spec}')
    declared={}
    all_registered={}
    implementations = set()
    for current_path,current in contract_files:
        if not isinstance(current,dict):
            issue('contract_fields',str(current_path),1,'service contract must be an object')
            continue
        service=current.get('service')
        implementation=current.get('implementation','')
        if not isinstance(service,str) or not isinstance(implementation,str):
            issue('contract_fields',str(current_path),1,'service/implementation must be nonempty strings')
            continue
        if implementation in implementations:
            issue('contract_duplicate', str(current_path), 1, 'listener implementation is already declared')
        implementations.add(implementation)
        if service not in allowed or _owner(implementation)!=service:
            issue('contract_owner',str(current_path),1,'contract service and actual implementation owner must agree')
        if service=='storage' and current.get('physical_sql_owner')!='storage':
            issue('contract_owner',str(current_path),1,'Storage owns physical SQL')
        native = current.get('registration_kind') == 'native_server'
        if native:
            registered, handlers, registration_problems = _native_registrations(sources.get(implementation, ''), sources)
            default = re.search(r'\bmaxBudget\s*\{\s*(\d+)\s*\}', _cpp_code(sources.get('shared/include/rpc/Server.h', '')))
            actual_maximum = int(default.group(1)) if default else None
            implementation_source = _cpp_code(sources.get(implementation, ''))
            assignments = list(re.finditer(r'\b\w+\.maxBudget\s*=\s*([^;]+);', implementation_source))
            for assignment in assignments:
                literal = re.fullmatch(r'(\d+)ms|std::chrono::milliseconds\s*\(\s*(\d+)\s*\)', assignment.group(1).strip())
                if not literal:
                    actual_maximum = None
                    break
                actual_maximum = int(literal.group(1) or literal.group(2))
            if current.get('transport', {}).get('max_timeout_ms') != actual_maximum:
                issue('contract_transport', implementation, 1, 'native Server budget differs from its service contract')
            if implementation == _OPERATIONS_IMPLEMENTATION and (implementation not in sources
                    or not _operations_transport_matches(sources, current.get('transport'))):
                issue('contract_transport', implementation, 1,
                      'Operations listener must use its declared frame budget and one closed loopback command')
        else:
            registered,handlers,registration_problems=_registrations(trees.get(implementation,ast.Module(body=[],type_ignores=[])),current.get('service_class','StorageService'))
        for line,message in registration_problems:
            issue('contract_registration_dynamic',implementation,line,message)
        all_registered.update({(service, name): value for name, value in registered.items()})
        local_declared={}
        methods=current.get('methods',[])
        if not isinstance(methods,list) or not methods:
            issue('contract_fields',str(current_path),1,'service contract must declare a nonempty method list')
            methods=[]
        for method in methods:
            if not isinstance(method,dict):
                issue('contract_fields',str(current_path),1,'method declaration must be an object')
                continue
            name=method.get('name')
            if not isinstance(name,str) or not name or (service, name) in declared:
                issue('contract_duplicate',str(current_path),1,f'duplicate/empty method {name}')
                continue
            declared[(service, name)]=method
            local_declared[name]=method
            required=('owner','logical_owner','callers','handler','request','response','deadline_ms','errors','idempotency','cancellation')
            if any(key not in method for key in required):
                issue('contract_fields',str(current_path),1,f'{name} missing explicit owner/deadline/error/idempotency contract')
                continue
            if (not isinstance(method['owner'],str) or method['owner']!=service or not isinstance(method['logical_owner'],str) or method['logical_owner'] not in allowed):
                issue('contract_owner',str(current_path),1,f'{name} owner is invalid')
            if (not isinstance(method['callers'],list) or not method['callers'] or any(not isinstance(caller,str) or not caller for caller in method['callers']) or not isinstance(method['cancellation'],str) or not method['cancellation'].strip()):
                issue('contract_fields',str(current_path),1,f'{name} caller/cancellation contract is empty or invalid')
            if implementation == _OPERATIONS_IMPLEMENTATION:
                payload = _OPERATIONS_BINDINGS.get(name)
                encoding = dict(request=payload[1], response=payload[2]) if payload else None
                if (not encoding or method.get('payload_encoding') != encoding or method['callers'] != ['operations']
                        or method['request'] is not None or method['response'] is not None):
                    issue('contract_fields', str(current_path), 1,
                          f'{name} must declare the fixed Operations payloads and caller')
            deadline=method['deadline_ms']
            transport=current.get('transport',{})
            maximum=transport.get('max_timeout_ms',0) if isinstance(transport,dict) else 0
            if type(deadline) is not int or type(maximum) is not int or not 0<deadline<=maximum:
                issue('contract_deadline',str(current_path),1,f'{name} deadline exceeds transport maximum')
            common_errors=current.get('common_errors',[])
            if (not isinstance(common_errors,list) or not isinstance(method['errors'],list) or any(not isinstance(error,str) for error in common_errors+method['errors'])):
                issue('contract_errors',str(current_path),1,f'{name} errors must be arrays of enum names')
                errors=set()
            else:
                errors=set(common_errors)|set(method['errors'])
            if not errors or not errors<=statuses or 'OK' in errors or 'OUTCOME_UNKNOWN' not in errors:
                issue('contract_errors',str(current_path),1,f'{name} declares unknown/missing public errors including unknown outcome')
            idem=method['idempotency']
            if not isinstance(idem,dict):
                issue('contract_idempotency',str(current_path),1,f'{name} idempotency must be an object')
                idem={}
            if idem.get('kind') not in ('read_only','non_idempotent','semantic_key') or idem.get('automatic_retries')!=0:
                issue('contract_idempotency',str(current_path),1,f'{name} has unsupported idempotency/retry policy')
            if idem.get('kind')=='semantic_key' and not idem.get('key'):
                issue('contract_idempotency',str(current_path),1,f'{name} semantic deduplication requires a key')
            for direction in ('request','response'):
                if method[direction] is not None and (not isinstance(method[direction],str) or method[direction] not in payload_proto):
                    issue('contract_proto',str(current_path),1,f'{name} {direction} type does not exist: {method[direction]}')
            actual=registered.get(name)
            if actual is None:
                issue('contract_registration',implementation,1,f'declared method {name} is not registered')
                continue
            request,handler,line=actual
            if request!=method['request'] or handler!=method['handler']:
                issue('contract_registration',implementation,line,f'{name} actual request/handler differs from declaration')
            node=handlers.get(handler) if isinstance(handler,str) else None
            if native:
                if node is None:
                    issue('contract_handler', implementation, line, f'{name} native handler missing')
                if method['response'] is not None:
                    response_path = method.get('response_implementation', implementation)
                    if not isinstance(response_path, str) or _owner(response_path) != service or response_path not in sources:
                        issue('contract_response', implementation, line, f'{name} response implementation must belong to its service')
                    else:
                        response_text = _cpp_code(node[0] if response_path == implementation and node else sources[response_path])
                        response_type = str(method['response']).replace('.', '::')
                        emitted = (method['response'] in node[2] if node and node[2] is not None else
                            any(re.search(r'\b' + re.escape(match.group(1)) + r'\s*\.\s*Serialize(?:AsString|ToString|ToArray)\s*\(', response_text)
                                for match in re.finditer(r'\b' + re.escape(response_type) + r'\s+(\w+)\s*;', response_text)))
                        if not emitted:
                            issue('contract_response', response_path, 1, f'{name} does not serialize declared reply {method["response"]}')
                continue
            if node is None:
                issue('contract_handler',implementation,line,f'{name} handler missing')
            else:
                replies={n.args[0].value for n in ast.walk(node) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='message' and n.args and isinstance(n.args[0],ast.Constant)}
                if method['response'] is not None and (not isinstance(method['response'],str) or method['response'] not in replies):
                    issue('contract_response',implementation,node.lineno,f'{name} does not produce declared reply {method["response"]}')
        for name,(_,_,line) in registered.items():
            if name not in local_declared:
                issue('contract_orphan',implementation,line,f'registered method {name} lacks contract')
    # SQL ownership declarations must cover actual schema creation, including
    # migration metadata. Do not silently exclude newly added tables.
    tables=set()
    for path,text in sources.items():
        if path.endswith('.up.sql') or path=='services/storage/migrate.py':
            for match in re.finditer(r'\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?((?:arena|public)\.[a-z_][a-z_0-9]*)',text,re.I):
                tables.add(match.group(1).lower())
    owners=contract.get('data_owners',{})
    if not isinstance(owners,dict):
        issue('data_owner',str(contract_path),1,'data_owners must be an object')
        owners={}
    for name in sorted(tables):
        if name not in owners or not isinstance(owners[name],str) or owners[name] not in allowed:
            issue('data_owner',str(contract_path),1,f'table {name} has no valid logical owner')
    for name in sorted(set(owners)-tables):
        issue('data_owner_orphan',str(contract_path),1,f'declared table {name} does not exist in migrations')
    # Transport declarations must match the actual reusable server defaults,
    # not merely agree with other declarations.
    rpc_tree=trees.get('shared/runtime/rpc.py')
    if rpc_tree:
        server=next((n for n in rpc_tree.body if isinstance(n,ast.ClassDef) and n.name=='Server'),None)
        init=next((n for n in server.body if isinstance(n,ast.FunctionDef) and n.name=='__init__'),None) if server else None
        defaults={arg.arg:value for arg,value in zip(init.args.kwonlyargs,init.args.kw_defaults)} if init else {}
        maximum=defaults.get('max_timeout')
        if not isinstance(maximum,ast.Constant) or maximum.value*1000!=(contract.get('transport',{}).get('max_timeout_ms') if isinstance(contract.get('transport'),dict) else None):
            issue('contract_transport','shared/runtime/rpc.py',getattr(init,'lineno',1),'Server max_timeout differs from declared deadline ceiling')
    registered=all_registered
    runtime=[]
    for call in rpc_calls:
        candidates = [value for (service, name), value in declared.items()
                      if name == call['method'] and call['caller'] in value.get('callers', [])
                      and (not call.get('target') or service == call['target'])]
        if len(candidates) != 1:
            named = [value for (service, name), value in declared.items() if name == call['method'] and (not call.get('target') or service == call['target'])]
            if len(named) == 1:
                candidates = named
        method = candidates[0] if len(candidates) == 1 else None
        if method is None:
            issue('rpc_undeclared',call['source'],call['line'],f'RPC {call["method"]} has no owner contract')
            continue
        callee=method.get('owner')
        callers=method.get('callers')
        if not isinstance(callee,str) or not isinstance(callers,list):
            continue
        runtime.append(dict(source=call['caller'],target=callee,method=call['method'],path=call['source'],line=call['line']))
        if call['caller'] not in callers:
            issue('rpc_caller',call['source'],call['line'],f'{call["caller"]} is not declared caller of {call["method"]}')
    cycles={}
    for kind,edges in (('build',[(e['source'],e['target']) for e in build]),('include',[(e['source'],e['target']) for e in includes]),('rpc',[(e['source'],e['target']) for e in runtime]),('python_import',[(e['source'],e['target']) for e in imports])):
        cycles[kind]=_scc(edges)
        for cycle in cycles[kind]:
            issue(kind+'_cycle','',1,' -> '.join(cycle))
    issues.sort(key=lambda i:(i['path'],i['line'],i['code'],i['message']))
    return dict(schema_version=1,passed=not issues,issues=issues,inventory=dict(files=len(sources),modules=sorted({_owner(p) for p in sources})),contracts=dict(declared=sorted({name for service,name in declared}),registered=sorted({name for service,name in registered}),qualified_declared=sorted(service+'/'+name for service,name in declared),qualified_registered=sorted(service+'/'+name for service,name in registered),native_and_python_calls=rpc_calls,data_tables=sorted(tables)),graphs=dict(build=build,include=includes,python_import=imports,rpc=runtime),cycles=cycles,limitations=['Static literal source policy; arbitrary macro-generated or runtime-generated source requires separate compiler/runtime checks.','Gateway forwards to Lobby; Lobby owns Registry/Queue and one authoritative journal; independent Room workers execute isolated kernels through a finite verified native dispatch. This static source check does not prove arbitrary C++ control flow or replace runtime authorization tests.','Caller declarations are build contracts, not a substitute for runtime caller identity authorization.'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--contract',type=Path)
    parser.add_argument('--policy',type=Path)
    parser.add_argument('--report',type=Path)
    parser.add_argument('--dot',type=Path)
    args=parser.parse_args()
    result=analyze(args.root,args.contract,args.policy)
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if args.dot:
        args.dot.parent.mkdir(parents=True,exist_ok=True)
        lines=['digraph boundaries {']
        for kind in ('build','rpc'):
            for edge in result['graphs'][kind]:
                lines.append(f'  {json.dumps(kind+":"+edge["source"])} -> {json.dumps(kind+":"+edge["target"])};')
        args.dot.write_text('\n'.join(lines+['}'])+'\n',encoding='utf-8')
    print(json.dumps(dict(passed=result['passed'],issues=result['issues'],files=result['inventory']['files']),ensure_ascii=False))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())