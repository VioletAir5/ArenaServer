from pathlib import Path
import subprocess,json,hashlib,difflib,re,ast
root=Path.cwd();out=root/'.cache/day35-fairness/release-steady-profile-proposal-20261104'
prior=root/'.cache/day35-fairness/release4dea-resume-20261104-221122'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
checks={}
commands=[('perf-build-options',['/usr/local/bin/perf','version','--build-options']),('perf-record-help',['/usr/local/bin/perf','record','-h']),('perf-software-events',['/usr/local/bin/perf','list','software']),('release-elf-sections',['readelf','-SW',str(prior/'baseline')]),('release-functions',['nm','-C','-S','--defined-only',str(prior/'baseline')])]
for label,args in commands:
 p=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=20)
 text=p.stdout
 if label=='release-functions':
  text='\n'.join(line for line in text.splitlines() if any(s in line for s in ('LobbyAuthority::State::working(', 'LobbyAuthority::State::freeze(', 'LobbyAuthority::State::transact(', 'RoomCoordinator::State::pass(', 'encodeCoreCheckpoint(', 'validMetadata(', 'RoomMigration::plan(')))+'\n'
 (out/(label+'.txt')).write_text(text)
 checks[label]=dict(command=args,exit_code=p.returncode,output_sha256=sha(out/(label+'.txt')))
helptext=(out/'perf-record-help.txt').read_text();options=(out/'perf-build-options.txt').read_text();sections=(out/'release-elf-sections.txt').read_text()
supported=all(s in helptext for s in ('--no-buildid','--no-buildid-cache','dwarf|lbr','8192')) and 'dwarf-unwind: [ on  ]' in options and 'cpu-clock' in (out/'perf-software-events.txt').read_text()
assert supported,'Installed tool does not satisfy prepared route; do not profile/retry'
assert all(s in sections for s in ('.eh_frame_hdr','.eh_frame','.symtab'))
assert '.debug_info' not in sections
source=prior/'native-baseline.cpp';original=source.read_text()
assert sha(source)=='6092326784b34e29b40bebc863d4366f45e45b433321f6cfcacfae356cf5c61e'
cpp=original
replacements=[('#include <unistd.h>','#include <unistd.h>\n#include <sys/prctl.h>'),('constexpr std::size_t Ticks=40;','constexpr std::size_t Ticks=240;'),(' const auto before=authority->snapshot();const auto anchor=', ' std::cout<<"UNSCORED_PROFILE_BEGIN rooms="<<Rooms<<" seconds=12 expected_due=240000 mono_ns="<<monoNanos()<<std::endl;\n const auto before=authority->snapshot();const auto anchor='),('sample("measurement")','sample("unscored_profile")'),('"MEASUREMENT expected_due="','"UNSCORED_PROFILE expected_due="'),('"RESULT ran="','"UNSCORED_RESULT ran="'),(' expected_due=40000 closed=',' expected_due=240000 closed='),(' if(argc!=2)return 64;',' if(argc!=2)return 64;if(prctl(PR_SET_PTRACER,PR_SET_PTRACER_ANY,0L,0L,0L)!=0){std::cerr<<"PROFILER_PERMISSION_FAILED"<<std::endl;return 65;}')]
for a,b in replacements:
 assert cpp.count(a)==1,(a,cpp.count(a));cpp=cpp.replace(a,b)
(out/'native-release-profile.cpp').write_text(cpp)
(out/'helper.patch').write_text(''.join(difflib.unified_diff(original.splitlines(True),cpp.splitlines(True),fromfile='original/native-baseline.cpp',tofile='cache/native-release-profile.cpp')))
for suffix in ('warmup(){','close(){'):
 # Exact warmup and physical-close function source must remain untouched.
 start=original.index(' void '+suffix) if suffix=='warmup(){' else original.index(' bool '+suffix)
 end=original.index('\n }',start)+3
 assert original[start:end] in cpp,suffix
plan=dict(prepared_only=True,base_commit='4dea44f19aec45af86e4b544280e79e7a9aff2f9',production_edits=False,builds_executed=False,workloads_executed=False,tool_checks=checks,tool_route_supported=True,event_permission_not_tested=True,release_elf_sha256=sha(prior/'baseline'),release_elf_has=['.eh_frame','.eh_frame_hdr','.symtab'],release_elf_lacks=['.debug_info'],symbol_limit='CFI+symtab allow function attribution if runtime unwinding succeeds; line numbers/inlined frames and complete8KiB stacks are not guaranteed.',original_helper_sha256=sha(source),prepared_helper_sha256=sha(out/'native-release-profile.cpp'),helper_changes=['cache-only owned-fixture ptracer permission; no host sysctl','unscored12s/240000due instead of original2s/40000','explicit UNSCORED markers; original warmup45s/close/IO model/limits unchanged'],configuration=dict(rooms=1000,hot_rooms=0,io_threads=1,manual_tick_period_ms=50,warmup_seconds=45,unscored_profile_seconds=12,unscored_expected_due=240000,formal_acceptance=False,p99_canonical_ack_ms=None,clock_replacement=False),perf=dict(binary='/usr/local/bin/perf',event='cpu-clock:u',hz=49,call_graph='dwarf,8192',capture_seconds=8,no_buildid=True,no_buildid_cache=True,graceful_stop='SIGINT to owned perf PID after8s',record_total_deadline_seconds=60,finalization_budget_after_8s_sampling_seconds=52,incomplete_record='failed; preserve original bytes; no salvage or automatic retry'),next_command='python3 .cache/day35-fairness/release-steady-profile-proposal-20261104/run.py --run',fallback=dict(execute_automatically=False,scope=['temporary observation-only LobbyAuthority.cpp','temporary observation-only RoomCoordinator.cpp','cache-only fixed-size aggregate collector/helper'],phases={'Authority owner CPU':['working','jobs/mutation','advance','registry checkpoint','appendRoomCutoffs','reconcileTransports','freeze inclusive','freeze migration.plan','freeze projectImages','freeze validMetadata','freeze validateFrozen','encode inclusive','encodeCoreCheckpoint','metadata serialize','commit enqueue','ACK completeScheduling','ACK publish/completion'], 'Co owner CPU':['pass inclusive','schedule']},measurement_rules=['fixed count/total/max CPU+steady wall aggregates, no per-candidate logging','parent and nested phase numbers overlap; report disjoint residual or inclusive labels','commit submit to canonical owner ACK is async wall latency, not CPU','dump after actual warmup reset and before stop; teardown excluded','no deadline/limit/tick/ACK/liveness modifications; no public Stats API or test hook'],build_proof='ordinary Release CMake-j2 actual dependency closure; no .o/.a overlay; exact source/library/ELF SHA before/observed/restore; restore source then ordinary CMake rebuild before release window',trigger='Only if this bounded perf attempt lacks valid function stacks or fails to finalize; ask parent to authorize separate observer run, do not loop.'),expected_additional_work='Primary: one ordinary up-to-date Release target build plus helper compile/link, original bootstrap/warmup,12s unscored run,8s profiling,<=60s finalize, offline processing/close/hash. Fallback needs a separately reviewed two-TU observation patch, normal build, one run, exact restore/rebuild.')
(out/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
print(json.dumps({k:plan[k] for k in ('prepared_only','tool_route_supported','event_permission_not_tested','original_helper_sha256','prepared_helper_sha256')}))
ast.parse((out/'run.py').read_text(),filename=str(out/'run.py'))
plan['runner_sha256']=sha(out/'run.py');plan['runner_ast_parse_passed']=True
plan['current_head']=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
plan['current_git_status']=subprocess.check_output(['git','status','--short'],text=True)
(out/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
print(json.dumps(dict(runner_ast_parse_passed=True,runner_sha256=plan['runner_sha256'],head=plan['current_head'],git_status=plan['current_git_status'],phase='prepare-only; no build/workload run')))