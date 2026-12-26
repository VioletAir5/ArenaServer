from pathlib import Path
import hashlib,json
r=Path(__file__).resolve().parents[2];c=Path(__file__).resolve().parent
fixed=(r/'.cache/archive-runtime/ReplayArchiver.green.cpp').read_bytes()
assert hashlib.sha256(fixed).hexdigest()=='231c215a41060146f8d2bf99347c902f22dff7cb4754b0495b5d531ac8b0076a'
(c/'ReplayArchiver.fixed-231c.cpp').write_bytes(fixed)
s=fixed.decode()
a='''        if (active != job || job->phase != Phase::Writing ||
            job->write != cell || cell->handled)
            return;'''
b='''        if (active != job || job->phase != Phase::Publishing ||
            job->publication != cell || cell->handled)
            return;'''
assert a in s and b in s
bad=s.replace(a,'        if (active != job) return;').replace(b,'        if (active != job) return;').replace('        cell->handled = true;\n','')
(c/'ReplayArchiver.bad-duplicate.cpp').write_text(bad)
a='''        if (selected->groups.empty())
        {'''
assert a in s
(c/'ReplayArchiver.bad-sparse.cpp').write_text(s.replace(a,a+'\n            firstEligible.reset();',1))
manifest={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [c/'ReplayArchiver.fixed-231c.cpp',c/'ReplayArchiver.bad-duplicate.cpp',c/'ReplayArchiver.bad-sparse.cpp']}
(c/'archiver-variants.json').write_text(json.dumps(manifest,indent=2));print(json.dumps(manifest,indent=2))