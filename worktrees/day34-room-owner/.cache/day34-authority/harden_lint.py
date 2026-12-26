from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tools/architecture/boundary_lint.py')
s=p.read_text()
anchor='''def _cpp_aliases(text):'''
helper='''def _cpp_scope(code, position):
    """Identify the lexical brace scope of a literal registration or consumer."""
    stack = []
    for at, char in enumerate(code[:position]):
        if char == '{':
            stack.append(at)
        elif char == '}' and stack:
            stack.pop()
    return tuple(stack)


'''
assert anchor in s
s=s.replace(anchor,helper+anchor,1)
old="""    return (all(value in body for value in required)
            and body.count('output.') == 2"""
new="""    expected_parse = _compact('''
        const auto parsed = guarded([&] {
            require(!bytes.empty());
            require(maximum <= kMaxPayloadBytes && bytes.size() <= maximum, CodecError::Capacity);
            auto temporary = std::unique_ptr<google::protobuf::Message>(output.New());
            google::protobuf::io::CodedInputStream input(reinterpret_cast<const std::uint8_t*>(bytes.data()), static_cast<int>(bytes.size()));
            input.SetTotalBytesLimit(static_cast<int>(maximum));
            input.SetRecursionLimit(16);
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
    return (body == expected_parse and serialized == expected_serializer
            and all(value in body for value in required)
            and body.count('output.') == 2"""
assert old in s
s=s.replace(old,new,1)
s=s.replace("and 'GetUnknownFields(message).field_count()' in known_body", "and 'if(reflection->GetUnknownFields(message).field_count())returnfalse;' in known_body")
s=s.replace("and 'FindValueByNumber(value)' in known_body", "and 'if(!field->enum_type()->FindValueByNumber(value))returnfalse;' in known_body\n            and known_body.count('returntrue;') == 1")
s=s.replace("constructors.append(_cpp_arguments(clean[begin + 1:end]))", "constructors.append((_cpp_arguments(clean[begin + 1:end]), constructor.start(), end + 1))",1)
old="""        if not any(len(args) == 3 and _compact(args[2]) == 'std::move(' + registry + ')' for args in constructors):
            problems.append((_line(clean, declaration.start()), 'native handler registry is not consumed directly by a Server'))"""
new="""        scope = _cpp_scope(code, declaration.start())
        consumers = [(begin, end) for args, begin, end in constructors
                     if len(args) == 3 and _compact(args[2]) == 'std::move(' + registry + ')'
                     and begin > declaration.end() and _cpp_scope(code, begin) == scope]
        if len(consumers) != 1:
            problems.append((_line(clean, declaration.start()), 'native handler registry requires one direct Server consumer in its own scope'))
        registry_uses = [(declaration.start(), declaration.end()), *consumers]"""
assert old in s
s=s.replace(old,new,1)
old="""            args = _cpp_arguments(clean[begin + 1:end])
            if len(args) != 2"""
new="""            registry_uses.append((mutation.start(), end + 1))
            if _cpp_scope(code, mutation.start()) != scope:
                problems.append((line, 'native handler map mutation outside its closed declaration scope'))
            args = _cpp_arguments(clean[begin + 1:end])
            if len(args) != 2"""
assert old in s
s=s.replace(old,new,1)
old="""                binding = bindings[0]
                brace = code.find('{', binding.end())"""
new="""                binding = bindings[0]
                if (not declaration.end() <= binding.start() < mutation.start()
                        or _cpp_scope(code, binding.start()) != scope):
                    problems.append((line, 'native shared handler binding is outside its listener scope'))
                    continue
                brace = code.find('{', binding.end())"""
assert old in s
s=s.replace(old,new,1)
anchor="""        for alias, allowed in allowed_alias_uses.items():"""
insert="""        for use in re.finditer(r'\\b' + re.escape(registry) + r'\\b', code):
            if not any(begin <= use.start() < end for begin, end in registry_uses):
                problems.append((_line(clean, use.start()), 'native handler map escapes its closed listener'))
"""
assert anchor in s
s=s.replace(anchor,insert+anchor,1)
p.write_text(s)
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/architecture/BoundaryContractTest.py')
s=p.read_text()
anchor="""    report = dict(passed=True, scope='normal source boundary and executable contract acceptance',"""
new=r'''    mutation('native_strict_helper_early_return_cannot_bypass_a_string_decoy_guard',
        lambda tree: native_room_change(tree, 'const auto parsed = guarded(', 'return {};\n    const auto parsed = guarded(',
            'services/room/worker/src/RoomWire.cpp'), 'contract_registration_dynamic')
    mutation('native_handler_map_alias_cannot_hide_a_dynamic_registration',
        lambda tree: native_room_change(tree, 'handlers.emplace("room.create", roomHandler);',
            'auto& hiddenMap = handlers;\n        handlers.emplace("room.create", roomHandler);'),
        'contract_registration_dynamic')
    mutation('native_make_unique_in_another_scope_is_not_a_real_map_consumer',
        lambda tree: native_room_change(tree, 'std::move(handlers)',
            '([&] { return std::move(handlers); })()'), 'contract_registration_dynamic')

'''
assert anchor in s
s=s.replace(anchor,new+anchor,1)
p.write_text(s)
print('Bound native maps to their actual lexical consumer and rejected early strict-helper bypass')