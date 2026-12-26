from pathlib import Path
p=Path('tests/lobby/ServiceSupervisorTest.py')
s=p.read_text()
s=s.replace('ROLES = ("storage", "auth", "lobby", "gateway")', 'ROLES = ("storage", "auth", "room-a", "room-b", "lobby", "gateway")')
s=s.replace('''role = os.environ["ARENA_NODE_ID"]
config''','''role = os.environ["ARENA_NODE_ID"]
service = "room" if role.startswith("room-") else role
config''')
s=s.replace('''elif role == "lobby":
    ports''','''elif service == "room":
    ports = [int(os.environ["ARENA_ROOM_PORT"])]
elif role == "lobby":
    ports''')
s=s.replace('dict(service=role, alive=True, ready=ready)', 'dict(service=service, node_id=role, alive=True, ready=ready)')
s=s.replace('''                         "services/gateway/app/ArenaServer"):''','''                         "services/gateway/app/ArenaServer", "services/room/worker/ArenaRoom"):''')
s=s.replace('''range(7)''','''range(8)''')
s=s.replace('''                 "PGPASSWORD", "ARENA_INTERNAL_TOKEN")''','''                 "PGPASSWORD", "ARENA_INTERNAL_TOKEN", "ARENA_ROOM_TOKEN")''')
a='''        for name, port in self.ports.items():
            command.extend(("--" + name + "-port", str(port)))'''
b='''        for name, port in self.ports.items():
            if name in ('room-a','room-b'):
                command.extend(("--room-node", name+":"+str(port)))
            elif name in ('room-a-health','room-b-health'):
                command.extend(("--room-health-port", name.removesuffix('-health')+":"+str(port)))
            else:
                command.extend(("--" + name + "-port", str(port)))'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''                      "ARENA_LOBBY_TOKEN", "ARENA_STORAGE_LOBBY_TOKEN", "ARENA_LOBBY_STATE_DIR"},''','''                      "ARENA_LOBBY_TOKEN", "ARENA_STORAGE_LOBBY_TOKEN", "ARENA_LOBBY_STATE_DIR",
                      "ARENA_ROOM_TOKEN", "ARENA_ROOM_NODES"},''')
a='''        for role in ROLES:
            environment = next'''
b='''        for room in ('room-a','room-b'):
            allowed[room] = {'ARENA_NODE_ID','ARENA_HEALTH_PORT','ARENA_ROOM_PORT',
                             'ARENA_ROOM_TOKEN','ARENA_ROOM_STATE_DIR'}
        for role in ROLES:
            environment = next'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''["storage", "auth", "lobby"])''','''["storage", "auth", "room-a", "room-b", "lobby"])''')
s=s.replace('''["lobby", "auth", "storage"])''','''["lobby", "room-b", "room-a", "auth", "storage"])''')
s=s.replace('''sum(row["event"] == "started" for row in self.rows()), 5)''','''sum(row["event"] == "started" for row in self.rows()), len(ROLES)+1)''')
s=s.replace('''sum(row["event"] == "started" for row in self.rows()), 4)''','''sum(row["event"] == "started" for row in self.rows()), len(ROLES))''')
s=s.replace('''for role in ("storage", "auth")
                             for row''','''for role in ("storage", "auth", "room-a", "room-b")
                             for row''')
s=s.replace('''("ARENA_JWT_KEY", "ARENA_LOBBY_TOKEN", "PGHOST", "PGUSER")''','''("ARENA_JWT_KEY", "ARENA_LOBBY_TOKEN", "ARENA_ROOM_TOKEN", "PGHOST", "PGUSER")''')
a='''            signer = children["auth"].environment["ARENA_JWT_KEY"]'''
b='''            self.assertEqual(children["room-a"].service, "room")
            self.assertEqual(children["room-b"].service, "room")
            self.assertEqual(children["room-a"].node_id, "room-a")
            self.assertEqual(children["room-a"].environment["ARENA_ROOM_TOKEN"],
                             self.environment["ARENA_ROOM_TOKEN"])
            self.assertEqual(json.loads(children["lobby"].environment["ARENA_ROOM_NODES"]),
                             [dict(nodeId=node, host="127.0.0.1", port=self.ports[node])
                              for node in ("room-a", "room-b")])
            signer = children["auth"].environment["ARENA_JWT_KEY"]'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    def test_public_log_directory_is_rejected_without_chmod_or_children(self):'''
b='''    def test_room_failure_has_its_own_lifetime_budget_and_bystanders(self):
        process = self.start(extra=("--restart-attempts", "1"))
        self.ready(process)
        pids = self.initial_pids()
        os.kill(pids["room-a"], signal.SIGKILL)
        self.until(lambda: any(row["event"] == "recovered" and row["role"] == "room-a"
                               and row.get("service") == "room" for row in self.rows()))
        self.assert_bystanders_alive(pids, {"room-a"})
        os.kill(self.current_pid("room-a"), signal.SIGKILL)
        self.until(lambda: any(row["event"] == "degraded" and row["role"] == "room-a"
                               for row in self.rows()))
        self.assert_bystanders_alive(pids, {"room-a"})
        self.stop(process, expected=1)

    def test_room_nodes_validate_capacity_identity_ports_and_credentials(self):
        cases = [("--room-node", "room-a:7103"),  # duplicate existing physical identity
                 ("--room-node", "../bad:7103"),
                 ("--room-node", "gateway:7103"),
                 ("--room-health-port", "unknown:17103"),
                 ("--room-node", "room-c:"+str(self.ports["storage"]))]
        for extra in cases:
            with self.subTest(extra=extra):
                process = self.start(extra=extra)
                self.assertEqual(process.wait(timeout=4), 2)
                self.assertFalse(any(row["event"] == "started" for row in self.rows()))
        environment = dict(self.environment, ARENA_ROOM_TOKEN=self.environment["ARENA_LOBBY_TOKEN"])
        process = self.start(environment=environment)
        self.assertEqual(process.wait(timeout=4), 2)
        self.assertFalse(any(row["event"] == "started" for row in self.rows()))

    def test_public_log_directory_is_rejected_without_chmod_or_children(self):'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)