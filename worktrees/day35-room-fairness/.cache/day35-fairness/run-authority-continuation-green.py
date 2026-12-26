from pathlib import Path
import subprocess,json,time,hashlib
root=Path.cwd();p=root/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text()
old='''        std::vector<ScheduledAdmission>& scheduled,
        std::optional<RoomIdentity>& after
''';new='''        std::vector<ScheduledAdmission>& scheduled,
        std::vector<RoomIdentity>& blocked,
        std::optional<RoomIdentity>& after
''';assert s.count(old)==1;s=s.replace(old,new)
old='''            // A non-progressing room waits for a new publication or pulse.
            cell.blockedRevision = candidate.base->revision;'''
# Actual formatter wraps the comment to root's 70 columns.
if old not in s:
 old='''            // A non-progressing room waits for a new publication or
            // pulse.
            cell.blockedRevision = candidate.base->revision;'''
assert s.count(old)==1;s=s.replace(old,'''            // Qualification belongs to this disposable candidate.
            blocked.push_back(id);''')
old='''            after = id;''';assert s.count(old)==1;s=s.replace(old,'''            blocked.pop_back();
            after = id;''')
old='''            std::vector<ScheduledAdmission> scheduled;
            std::optional<RoomIdentity> after;''';new='''            std::vector<ScheduledAdmission> scheduled;
            std::vector<RoomIdentity> blocked;
            std::optional<RoomIdentity> after;''';assert s.count(old)==1;s=s.replace(old,new)
old='''                scheduled.reserve(config.directoryLimits.maxCommands);
                if (maintenance)''';new='''                scheduled.reserve(config.directoryLimits.maxCommands);
                blocked.reserve(schedules.size());
                if (maintenance)''';assert s.count(old)==1;s=s.replace(old,new)
old='''                appendRoomCutoffs(*candidate, scheduled, after);''';new='''                appendRoomCutoffs(*candidate, scheduled, blocked, after);''';assert s.count(old)==1;s=s.replace(old,new)
old='''                {
                    resume();
                    return;
                }
            }
            reconcileTransports(*candidate);''';new='''                {
                    // No mutation or WAL: these proofs describe the
                    // exact still-published predecessor only.
                    for (const auto id : blocked)
                        if (auto found = schedules.find(id);
                            found != schedules.end())
                            found->second.blockedRevision = source->revision;
                    resume();
                    return;
                }
            }
            reconcileTransports(*candidate);''';assert s.count(old)==1;s=s.replace(old,new)
old='''                if (tick)
                    for (auto& [id, cell] : schedules)
                    {
                        (void)id;
                        cell.blockedRevision = 0;
                    }
                resume();''';new='''                resume();''';assert s.count(old)==1;s=s.replace(old,new)
p.write_text(s)
subprocess.run(['clang-format','-style=file:/home/wzt/ArenaServer/.clang-format','-i',str(p)],check=True)
out=root/'.cache/day35-fairness'/('authority-continuation-green-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sources=['services/lobby/src/LobbyAuthority.cpp','services/lobby/include/lobby/LobbyAuthority.h','tests/lobby/LobbyAuthorityTest.cpp'];sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();before={n:sha(root/n) for n in sources};e=dict(source_hashes_before=before,commands=[])
print(json.dumps({'directory':str(out),'stage':'normal -j2 continuation GREEN build'}),flush=True)
for label,cmd in [('build',['cmake','--build','build','--target','arena_lobby_authority_tests','-j2']),('tests',[str(root/'build/tests/lobby/arena_lobby_authority_tests'),'--gtest_output=xml:'+str(out/'tests.xml')])]:
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:r=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=180)
 e['commands'].append(dict(label=label,command=cmd,elapsed=time.monotonic()-start,exit_code=r.returncode));print(json.dumps(e['commands'][-1]),flush=True)
 (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
 if r.returncode:
  print((out/(label+'.log')).read_text()[-12000:],flush=True)
  raise SystemExit(r.returncode)
e['source_hashes_after']={n:sha(root/n) for n in sources};e['source_stable']=before==e['source_hashes_after'];e['binary_sha256']=sha(root/'build/tests/lobby/arena_lobby_authority_tests');e['authority_library_sha256']=sha(root/'build/services/lobby/libarena_lobby_authority.a')
(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
print(json.dumps({'finished':str(out),'source_stable':e['source_stable']}),flush=True)
