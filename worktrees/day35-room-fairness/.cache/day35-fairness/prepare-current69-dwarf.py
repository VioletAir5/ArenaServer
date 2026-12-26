from pathlib import Path
s=Path('.cache/day35-fairness/run-current69-profile.py').read_text()
s=s.replace("('current69-native-profile-'+time.strftime", "('current69-native-dwarf-'+time.strftime")
start=s.index("command('normal-build'")
end=s.index("e['binary_sha256']=sha(out/'baseline')",start)
reuse=r"""previous=cache/'current69-native-profile-20261104-203435'
prior=json.loads((previous/'evidence.json').read_text())
assert prior['native_sources_unchanged'] and prior['linked_libraries_unchanged']
assert sha(previous/'baseline')==prior['binary_sha256']
source=out/'native-profile.cpp';source.write_bytes((previous/'native-profile.cpp').read_bytes())
(out/'baseline').write_bytes((previous/'baseline').read_bytes());(out/'baseline').chmod(0o755)
libs=prior['linked_library_hashes_after']
assert all(sha(path)==h for path,h in libs.items())
audit=json.loads((previous/'compiled-scope-audit.json').read_text())
for obj,record in audit['objects'].items():
 assert sha(obj)==record['object_sha256'], 'changed reused object '+obj
 assert sha(record['source'])==record['source_sha256'], 'changed reused TU '+record['source']
(out/'compiled-scope-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
e['normal_debug_ubsan_flags']=prior['normal_debug_ubsan_flags'];e['harness_sha256']=sha(source)
e['linked_library_hashes_before']=libs;e['reused_exact_binary_from']=str(previous/'baseline')
e['reused_normal_build_evidence']=str(previous/'evidence.json');e['reused_object_source_hashes_verified']=len(audit['objects'])
print(json.dumps({'stage':'exact69 binary+normal libraries SHA verified','directory':str(out),'binary_sha256':sha(out/'baseline')}),flush=True)
"""
s=s[:start]+reuse+s[end:]
s=s.replace("callgraph='frame-pointer'", "callgraph='dwarf16384'")
s=s.replace("'--call-graph','fp'", "'--call-graph','dwarf,16384'")
s=s.replace("'stage':'normal current69 CMake closure -j2'", "'stage':'current69 same-binary DWARF16K preflight'")
Path('.cache/day35-fairness/run-current69-dwarf.py').write_text(s)
print('prepared exact-binary DWARF16K second diagnostic')
