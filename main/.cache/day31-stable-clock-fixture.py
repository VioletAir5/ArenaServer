from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'tests/room/FullJourneyIntegrationTest.py'
s=p.read_text()
helper='''def gateway_clock_fixture(binary, shim, environment):
    """Change only the selected Gateway child's civil clock, preserving sanitizers."""
    if shim is None:
        return dict(enabled=False, mode="unmodified host civil clock")
    if not sys.platform.startswith("linux"):
        raise ValueError("the deterministic civil-clock fixture requires Linux")
    shim = Path(shim).resolve(strict=True)
    target = Path(binary).resolve(strict=True)
    if not shim.is_file() or not target.is_file():
        raise ValueError("clock fixture and trusted gateway target must be files")
    # Inspect the built target without injecting inherited preloads into ldd.
    # Dynamic ASan/TSan must stay first; neither link-order checks nor sanitizer
    # options are disabled to make the fixture load.
    inspect_environment = environment.copy()
    inspect_environment.pop("LD_PRELOAD", None)
    dependencies = subprocess.run(["ldd", str(target)], env=inspect_environment,
        capture_output=True, text=True, timeout=5, check=True).stdout
    runtimes = []
    for line in dependencies.splitlines():
        if not re.match(r"\\s*(?:lib(?:asan|tsan)\\.so|libclang_rt\\.(?:asan|tsan)[^\\s]*\\.so)", line):
            continue
        match = re.search(r"=>\\s+(/[^\\s]+)", line)
        if match is None:
            raise ValueError("trusted target has an unresolved sanitizer runtime")
        runtime = str(Path(match.group(1)).resolve(strict=True))
        if runtime not in runtimes:
            runtimes.append(runtime)
    previous = environment.get("LD_PRELOAD", "")
    environment["LD_PRELOAD"] = " ".join([*runtimes, str(shim), previous]).strip()
    return dict(enabled=True, mode="startup civil time plus real monotonic elapsed time",
        gateway_child_only=True, shim=str(shim), sanitizer_runtimes_first=runtimes,
        inherited_preloads_preserved=bool(previous), host_clock_modified=False)


'''
assert 'def gateway_clock_fixture' not in s
s=s.replace('def scenario(binary, replay_binary, mode, report_dir):',helper+'def scenario(binary, replay_binary, mode, report_dir, clock_shim=None):')
s=s.replace('''        log_path = root / "gateway.log"''', '''        clock_fixture = gateway_clock_fixture(binary, clock_shim, environment)
        log_path = root / "gateway.log"''')
s=s.replace('''                outcome = dict(mode=mode, transports=["tcp", "websocket"], match=match, room=str(room),''','''                outcome = dict(mode=mode, transports=["tcp", "websocket"], match=match, room=str(room),
                               clock_fixture=clock_fixture,''')
s=s.replace('''    parser.add_argument("--report-dir")''','''    parser.add_argument("--report-dir")
    parser.add_argument("--clock-shim", type=Path,
                        help="test-only Linux DSO anchoring Gateway civil time to monotonic elapsed time")''')
s=s.replace('''    results = [scenario(args.binary, args.replay_binary, mode, args.report_dir)''', '''    results = [scenario(args.binary, args.replay_binary, mode, args.report_dir, args.clock_shim)''')
s=s.replace('''    text = json.dumps(dict(passed=True, scenarios=results), indent=2)''', '''    text = json.dumps(dict(passed=True, scenarios=results,
                           clock_fixture=results[0]["clock_fixture"]), indent=2)''')
p.write_text(s)