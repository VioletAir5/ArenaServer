from pathlib import Path
p=Path('tests/lobby/SupervisedProcessIntegrationTest.py')
s=p.read_text()
s=s.replace('ROLES = ("storage", "auth", "lobby", "gateway")', 'SERVICES = ("storage", "auth", "lobby", "gateway")\nROLES = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")')
s=s.replace('''                    "lobby": self.build / "services/lobby/ArenaLobby"}''','''                    "lobby": self.build / "services/lobby/ArenaLobby",
                    "room": self.build / "services/room/worker/ArenaRoom"}''')
s=s.replace('''                           ARENA_STORAGE_LOBBY_TOKEN=self.other_token, ARENA_JWT_KEY=self.signer_key)''','''                           ARENA_STORAGE_LOBBY_TOKEN=self.other_token, ARENA_JWT_KEY=self.signer_key,
                           ARENA_ROOM_TOKEN=self.room_token)''')
s=s.replace('''                   "--restart-backoff-max", ".2"]
        for role in ROLES:''','''                   "--restart-backoff-max", ".2", "--room-bin", str(self.args.room)]
        for role in self.room_roles:
            command.extend(("--room-node", role+":"+str(self.ports[role]),
                            "--room-health-port", role+":"+str(self.ports[role+"-health"])))
        for role in SERVICES:''')
s=s.replace('''expected = Path(sys.executable).resolve() if role == "storage" else getattr(self.args, role)''','''expected = Path(sys.executable).resolve() if role == "storage" else getattr(self.args, "room" if role in self.room_roles else role)''')
s=s.replace('''            sampled[role] = dict(pid=pid, executable=str(executable),
                                 fd=len(os.listdir(f"/proc/{pid}/fd")))''','''            descriptors = list(Path(f"/proc/{pid}/fd").iterdir())
            sockets = 0
            for descriptor in descriptors:
                try:
                    sockets += os.readlink(descriptor).startswith('socket:')
                except FileNotFoundError:
                    pass
            rss = int(Path(f"/proc/{pid}/statm").read_text().split()[1])*os.sysconf('SC_PAGE_SIZE')
            birth = int(Path(f"/proc/{pid}/stat").read_text().rpartition(')')[2].split()[19])
            sampled[role] = dict(pid=pid, start_ticks=birth, executable=str(executable),
                                 fd=len(descriptors), sockets=sockets, rss_bytes=rss,
                                 service='room' if role in self.room_roles else role, node_id=role)''')
s=s.replace('''for role in ("gateway", "lobby", "storage")),''','''for role in ROLES if role != "auth"),''')
s=s.replace('''"four actual service health endpoints recover"''','''"all six actual service health endpoints recover"''')
s=s.replace('''len({row["pid"] for row in owned}) == 5''','''len({row["pid"] for row in owned}) == len(ROLES)+1''')
a='''                if row.get("state") == "stopped" and row.get("service") in ROLES:
                    require(row["service"] not in stops, "duplicate final service stop report")
                    stops[row["service"]] = row'''
b='''                if row.get("state") == "stopped":
                    role = next((name for name in ROLES if path.name.startswith(name+"-")), None)
                    if role is not None and role != "gateway":
                        require(row.get("service") == ("room" if role in self.room_roles else role),
                                "physical stop report has a wrong logical service")
                        require(role not in stops, "duplicate final physical service stop report")
                        stops[role] = row'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''set(stops) == {"storage", "auth", "lobby"}''','''set(stops) == {"storage", "auth", "lobby", *self.room_roles}''')
s=s.replace('''"active", "auth_inflight", "storage_inflight", "journal_pending", "owner_pending"))''','''"active", "auth_inflight", "storage_inflight", "room_inflight", "journal_pending", "owner_pending"))''')
a='''        self.report["stop_counters"] = stops'''
b='''        for role in self.room_roles:
            require(all(stops[role].get(name) == 0 for name in
                        ("active", "journal_pending", "rpc_active", "rpc_peers")) and
                    stops[role].get("journal_closed") is True,
                    role+" retained physical operations, peers or journal resources")
        self.report["stop_counters"] = stops'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''    parser.add_argument("--pg-share", type=Path)''','''    parser.add_argument("--room", type=Path)
    parser.add_argument("--pg-share", type=Path)''')
s=s.replace('''                 "services/storage/server.py", "tests/lobby/SupervisedProcessIntegrationTest.py"):''','''                 "services/storage/server.py", "services/room/worker/app/main.cpp",
                 "services/room/worker/src/RoomWorker.cpp", "services/room/src/RoomRuntime.cpp",
                 "tests/lobby/ServiceStackFixture.py", "tests/lobby/SupervisedProcessIntegrationTest.py"):''')
p.write_text(s)
# Every consumer explicitly accepts the real Room artifact. Only an existing
# sibling ELF can be derived by ServiceStack when omitted by a direct caller.
for name, anchor in [
 ('tests/lobby/ServiceRestartAcceptanceTest.py', "    parser.add_argument('--repository-root',type=Path,default=ROOT)"),
 ('tests/lobby/LobbyProcessIntegrationTest.py', "    parser.add_argument('--repository-root',type=Path,default=ROOT)"),
 ('tests/lobby/ServiceBoundaryProcessTest.py', "    parser.add_argument('--pg-share', type=Path)"),
 ('tests/storage/PersistentGatewayTest.py', "    parser.add_argument('--pg-share', type=Path)"),
 ('tests/room/FullJourneyIntegrationTest.py', '    parser.add_argument("--pg-share", type=Path)'),
 ('tests/gateway/net/ApplicationLifecycleIntegrationTest.py', '    args = parser.parse_args()')]:
 p=Path(name);s=p.read_text();assert s.count(anchor)==1
 quote='"' if name in ('tests/room/FullJourneyIntegrationTest.py','tests/gateway/net/ApplicationLifecycleIntegrationTest.py') else "'"
 s=s.replace(anchor, '    parser.add_argument('+quote+'--room'+quote+', type=Path)\n'+anchor)
 p.write_text(s)
p=Path('tests/lobby/ServiceRestartAcceptanceTest.py')
s=p.read_text().replace("scope='Day33 formal real four-process fixed 90-restart acceptance'", "scope='Day33 fixed 90-restart acceptance with six real processes and two Room bystanders'")
s=s.replace("require(len(set(initial_pids.values())) == 4, 'Auth/Lobby/Gateway/Storage are not independent actual processes')", "require(len(self.children) == 6 and len(set(initial_pids.values())) == 6, 'six service instances are not independent actual processes')")
s=s.replace('''        for role in ROLES:
            path = Path(getattr(self.args,role)).resolve()''','''        for role in (*ROLES, 'room'):
            path = Path(getattr(self.args,role)).resolve()''')
s=s.replace("'services/auth/src/AuthService.cpp','services/storage/server.py',", "'services/auth/src/AuthService.cpp','services/storage/server.py',\n                'services/room/worker/app/main.cpp','services/room/worker/src/RoomWorker.cpp',\n                'services/room/src/RoomRuntime.cpp',")
p.write_text(s)
p=Path('tests/runtime/ConfigDiscoveryIntegrationTest.py')
s=p.read_text()
s=s.replace("port=self.ports[role],ready=True) for role in ('auth','lobby','gateway')])", "port=self.ports[role],ready=True) for role in ('auth','lobby','gateway')]\n                + [dict(service='room',nodeId=role,host='127.0.0.1',port=self.ports[role],ready=True)\n                   for role in self.room_roles])")
s=s.replace("        self.children['auth'].start()\n        self.children['lobby'].start()", "        self.children['auth'].start()\n        for role in self.room_roles:\n            self.children[role].start()\n        self.children['lobby'].start()")
s=s.replace("              *(node.process.pid for node in self.nodes)]\n        require(len(set(pids)) == 5,'discovery fixture did not use five independent service processes')", "              *(node.process.pid for node in self.nodes),\n              *(self.children[role].process.pid for role in self.room_roles)]\n        require(len(set(pids)) == 7,'discovery fixture did not use seven independent service processes')")
p.write_text(s)
p=Path('tests/storage/PersistentGatewayTest.py')
s=p.read_text().replace('real Gateway/Auth/Lobby/Storage, durable authority', 'real Gateway/Auth/Lobby/Storage/two-Room, durable authority')
s=s.replace("'services/lobby/src/LobbyService.cpp', 'services/lobby/src/AtomicJournal.cpp',", "'services/lobby/src/LobbyService.cpp', 'shared/src/persistence/AtomicJournal.cpp',\n        'services/room/worker/app/main.cpp', 'services/room/worker/src/RoomWorker.cpp',\n        'services/room/worker/src/RoomWire.cpp', 'services/room/src/RoomRuntime.cpp',")
p.write_text(s)
p=Path('tests/lobby/LobbyProcessIntegrationTest.py')
s=p.read_text().replace("for role in ('gateway','lobby','storage'))", "for role in self.children if role != 'auth')")
s=s.replace('real four-process smoke', 'real six-process smoke')
s=s.replace("ROOT/'tests/lobby/ServiceStackFixture.py', Path(__file__)]", "ROOT/'tests/lobby/ServiceStackFixture.py', ROOT/'services/room/worker/app/main.cpp',\n                  ROOT/'services/room/worker/src/RoomWorker.cpp', ROOT/'services/room/src/RoomRuntime.cpp', Path(__file__)]")
p.write_text(s)
p=Path('tests/lobby/ServiceBoundaryProcessTest.py')
s=p.read_text().replace("'shared/proto/rpc.proto', 'tests/lobby/ServiceStackFixture.py',", "'shared/proto/rpc.proto', 'tests/lobby/ServiceStackFixture.py',\n        'services/room/worker/app/main.cpp', 'services/room/worker/src/RoomWorker.cpp',\n        'services/room/worker/src/RoomWire.cpp', 'services/room/src/RoomRuntime.cpp',")
s=s.replace("for name in ('auth', 'lobby', 'gateway')}", "for name in ('auth', 'lobby', 'gateway', 'room')}")
p.write_text(s)
p=Path('tests/room/FullJourneyIntegrationTest.py')
s=p.read_text().replace('all four children', 'all six children').replace('real four-process complete journey', 'real six-process complete journey')
s=s.replace('"services/lobby/src/LobbyService.cpp", "tests/lobby/ServiceStackFixture.py",', '"services/lobby/src/LobbyService.cpp", "tests/lobby/ServiceStackFixture.py",\n                         "services/room/worker/app/main.cpp", "services/room/worker/src/RoomWorker.cpp",\n                         "services/room/src/RoomRuntime.cpp",')
p.write_text(s)