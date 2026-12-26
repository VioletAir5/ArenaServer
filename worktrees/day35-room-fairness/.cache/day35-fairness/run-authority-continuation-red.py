from pathlib import Path
import subprocess,json,time,hashlib,xml.etree.ElementTree as ET
root=Path.cwd();p=root/'tests/lobby/LobbyAuthorityTest.cpp'
s=p.read_text()
marker='TEST_F(\n    LobbyAuthorityTest,\n    FrozenManualTargetResumesAfterAbortAndDoesNotLeakToANewIncarnation\n)'
test=r'''TEST_F(
    LobbyAuthorityTest,
    InvalidContinuationJobCannotConsumeAnUnadmittedRoomTarget
)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const std::array ids{manual(55), manual(56), manual(57)};
    auto first = submit(
        [](auto&, auto capture) { capture(pong()); }, true
    );
    auto invalid = submit(
        [](auto&, auto capture)
        {
            capture(pong());
            capture(pong());
        },
        true
    );
    authority->requestTick();
    ASSERT_TRUE(await(first));
    auto rejected = await(invalid);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    ASSERT_TRUE(
        until(
            [&]
            {
                return std::all_of(
                    ids.begin(), ids.end(),
                    [&](auto id)
                    {
                        return authority->snapshot()->directory->find(id)
                                   ->admittedTick == 1;
                    }
                );
            }
        )
    );
    for (const auto id : ids)
    {
        const auto* route = authority->snapshot()->directory->find(id);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, 1u);
    }
}

'''
assert s.count(marker)==1;s=s.replace(marker,test+marker);p.write_text(s)
subprocess.run(['clang-format','-style=file:/home/wzt/ArenaServer/.clang-format','-i',str(p)],check=True)
out=root/'.cache/day35-fairness'/('authority-continuation-red-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
sources=['services/lobby/src/LobbyAuthority.cpp','services/lobby/include/lobby/LobbyAuthority.h','tests/lobby/LobbyAuthorityTest.cpp'];sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();before={n:sha(root/n) for n in sources};e=dict(source_hashes_before=before,commands=[])
(out/'LobbyAuthorityTest-red.cpp').write_bytes(p.read_bytes())
print(json.dumps({'directory':str(out),'stage':'normal -j2 continuation RED build'}),flush=True)
for label,cmd in [('build',['cmake','--build','build','--target','arena_lobby_authority_tests','-j2']),('test',[str(root/'build/tests/lobby/arena_lobby_authority_tests'),'--gtest_filter=LobbyAuthorityTest.InvalidContinuationJobCannotConsumeAnUnadmittedRoomTarget','--gtest_output=xml:'+str(out/'tests.xml')])]:
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:r=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=180)
 e['commands'].append(dict(label=label,command=cmd,elapsed=time.monotonic()-start,exit_code=r.returncode));print(json.dumps(e['commands'][-1]),flush=True)
 (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
 if r.returncode:
  print((out/(label+'.log')).read_text()[-9000:],flush=True)
  if label=='build':raise SystemExit(r.returncode)
e['source_hashes_after']={n:sha(root/n) for n in sources};e['source_stable']=before==e['source_hashes_after'];e['binary_sha256']=sha(root/'build/tests/lobby/arena_lobby_authority_tests');e['authority_library_sha256']=sha(root/'build/services/lobby/libarena_lobby_authority.a')
(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
print(json.dumps({'finished':str(out),'source_stable':e['source_stable']}),flush=True)
