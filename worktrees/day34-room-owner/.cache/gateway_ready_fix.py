from pathlib import Path
p=Path('services/gateway/src/net/LobbyClient.cpp');s=p.read_text();a=s.index('                    self->dependencyReady = false;');b=s.index('\n                }\n            );',a)
s=s[:a]+'''                    // Qualify the entire reply before publishing readiness. Readers
                    // on Gateway reactors must not see a temporary false on success.
                    bool qualified=false;
                    try
                    {
                        if(!self->stopping.load())
                        {
                            const auto current=self->route();
                            qualified=response.status()==arena::rpc::OK &&
                                response.protocol_version()==arena::internal_rpc::protocolVersion &&
                                response.payload().empty() && current && *current==selected;
                        }
                    }
                    catch(...)
                    {
                        // Resolver/allocation failures must revoke the prior result.
                        qualified=false;
                    }
                    qualified=qualified && !self->stopping.load();
                    if(qualified)
                        self->probeVersion.store(selected.version,std::memory_order_release);
                    self->dependencyReady.store(qualified,std::memory_order_release);'''+s[b:];p.write_text(s)
Path('.cache/gateway_ready_build.py').write_text('''from pathlib import Path
import subprocess,time,json,hashlib
out=Path('.cache/gateway-ready-publication');cmd=['cmake','--build','build','--parallel','2'];files=['services/gateway/src/net/LobbyClient.cpp','tests/gateway/net/RemoteLobbyTest.cpp']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
before=manifest();t=time.monotonic()
with (out/'full-build.log').open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=420)
after=manifest();(out/'full-build.json').write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after},indent=2));print(r.returncode,(out/'full-build.log').read_text()[-2200:])
''')