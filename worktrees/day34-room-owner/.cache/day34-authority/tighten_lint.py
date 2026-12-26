from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tools/architecture/boundary_lint.py')
s=p.read_text()
s=s.replace("            or re.search(r'\\bMessage\\b', bodies['parse'][0]).group() != 'Message'\n",'')
s=s.replace("            or 'auto job=std::make_shared<Job>(Job{' not in re.sub(r'\\s+', ' ', clean)\n               and 'autojob=std::make_shared<Job>(Job{std::move(request),std::move(context),std::move(completion),cancelled});' not in admission", "            or 'autojob=std::make_shared<Job>(Job{std::move(request),std::move(context),std::move(completion),cancelled});' not in admission")
s=s.replace("            or re.search(r'job\\s*->\\s*request\\s*\\.\\s*(?:set_|mutable_)', code)):","            or len(re.findall(r'job\\s*->\\s*request\\b', code)) != 1):")
anchor="""    binding = re.search(r'const\\s+auto\\s*&"""
idx=s.index(anchor,s.index('def _native_worker_dispatch'))
insert="""    for function, signature in (('parse', 'parse(constJob&job)const'),
                                ('response', 'response(constJob&job,constMessage&message)const')):
        at = bodies[function][2]
        if _compact(clean[at:clean.find('{', at)]) != signature:
            return {}, problem
    job = re.search(r'\\bstruct\\s+Job\\s*\\{', code)
    if not job:
        return {}, problem
    end = _balanced_end(clean, job.end() - 1, '{', '}')
    if _compact(clean[job.end():end]) != ('arena::rpc::Requestrequest;'
            'arena::internal_rpc::Contextcontext;Server::Completioncompletion;'
            'std::shared_ptr<std::atomic<bool>>cancelled;'):
        return {}, problem
"""
s=s[:idx]+insert+s[idx:]
p.write_text(s)
print('Tightened closed queue/Job/parser/serializer binding proofs')