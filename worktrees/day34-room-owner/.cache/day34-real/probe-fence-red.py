from pathlib import Path
import subprocess,shlex,json,time
root=Path.cwd();out=root/'.cache/day34-real/lobby-probe-fence';out.mkdir(exist_ok=True)
cpp=out/'probe.cpp';cpp.write_text('#include "'+str(root/'tests/lobby/LobbyServiceTest.cpp')+'"\n'+r'''
namespace service::lobby {
namespace {
TEST(LobbyServiceProbeFence, ChangedDiscoveryCannotReusePreviousReadyObservation)
{
    Harness h(false);
    auto snapshot = [&](unsigned version) {
        const auto name = version == 1 ? "old" : "replacement";
        const std::string document = "{\"version\":\""+std::to_string(version)+
            "\",\"desiredReady\":true,\"drainGraceMs\":100,\"nodes\":["
            "{\"service\":\"auth\",\"nodeId\":\""+name+"\",\"host\":\"127.0.0.1\",\"port\":"+
            std::to_string(h.dependencies.auth->port())+",\"ready\":true},"
            "{\"service\":\"storage\",\"nodeId\":\""+name+"\",\"host\":\"127.0.0.1\",\"port\":"+
            std::to_string(h.dependencies.storage->port())+",\"ready\":true}]}";
        auto parsed=arena::runtime::ConfigSnapshot::parse(document);
        if (!parsed) throw std::runtime_error("invalid probe snapshot");
        return *parsed;
    };
    auto store=std::make_shared<arena::runtime::ConfigStore>(snapshot(1));
    h.config.auth.runtime=store;
    h.config.storage.runtime=store;
    h.start();
    ASSERT_TRUE(h.service->stats().ready);
    ASSERT_TRUE(store->publish(snapshot(2)));
    EXPECT_FALSE(h.service->stats().ready) << "new route identity has no successful readiness observation";
    EXPECT_TRUE(h.until([&] { return h.service->stats().ready; }));
}
}
}
''')
build=root/'build/tests/lobby';flags={}
for line in (build/'CMakeFiles/arena_lobby_service_tests.dir/flags.make').read_text().splitlines():
 if ' = ' in line:
  k,v=line.split(' = ',1);flags[k]=shlex.split(v)
commands=[['/usr/bin/g++-15',*flags['CXX_DEFINES'],*flags['CXX_INCLUDES'],*flags['CXX_FLAGS'],'-c',str(cpp),'-o',str(out/'probe.o')]]
link=shlex.split((build/'CMakeFiles/arena_lobby_service_tests.dir/link.txt').read_text());link=[str(out/'probe.o') if x.endswith('LobbyServiceTest.cpp.o') else x for x in link];link[link.index('-o')+1]=str(out/'probe');commands.append(link)
t=time.monotonic()
for index,cmd in enumerate(commands):
 r=subprocess.run(cmd,cwd=build,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=120);(out/('build-'+str(index)+'.log')).write_text(r.stdout)
 if r.returncode:print(r.stdout);raise SystemExit(r.returncode)
r=subprocess.run([str(out/'probe'),'--gtest_filter=LobbyServiceProbeFence.*','--gtest_output=xml:'+str(out/'red.xml')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=30);(out/'red.log').write_text(r.stdout);(out/'red.json').write_text(json.dumps(dict(exit_code=r.returncode,elapsed_with_build_seconds=time.monotonic()-t,scope='deterministic real native RPC discovery identity boundary; no production mutation'),indent=2)+'\n');print(r.stdout);print('exit',r.returncode)