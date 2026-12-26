import pathlib,json,hashlib,xml.etree.ElementTree as ET
root=pathlib.Path(__file__).resolve().parents[2];out=root/'.cache/archive-slice/normal-20261104-213541-green'
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
m=json.loads((out/'meta.json').read_text());a=json.loads((out/'scope-audit.json').read_text())
m['owned_after']={p:sha(root/p) for p in m['owned_before']};m['source_stable']=m['owned_before']==m['owned_after'];m['tests']=19;m['failures']=1;m['skips']=0;m['failure']='Unconsumed heap allocation predicate; actual GCC15 symbol is _M_realloc_append, not insert. Not a successful injection.'
a['dependency_sha_after']={p:sha(p) for p in a['dependency_sha_before']};a['static_libraries_after']={p:sha(p) for p in a['static_libraries']};a['binary_sha_after']=sha(root/'build/tests/lobby/arena_lobby_replay_store_tests')
assert m['source_stable'];assert a['dependency_sha_before']==a['dependency_sha_after'];assert a['binary_sha_before']==a['binary_sha_after']
(out/'meta.json').write_text(json.dumps(m,indent=2));(out/'scope-audit.json').write_text(json.dumps(a,indent=2));print('Failed 18/19 preserved; source/dependency/library/binary SHA stable')