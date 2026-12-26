from pathlib import Path
p=Path('tests/lobby/ServiceSupervisorTest.py')
s=p.read_text()
a='''            settings = module.configuration(module.arguments(argv), self.environment)
            children'''
b='''            settings = module.configuration(module.arguments(argv), self.environment)
            defaults, health = module.room_nodes(argparse.Namespace(room_node=[], room_health_port=[]))
            self.assertEqual(defaults, {"room-a": 7103, "room-b": 7104})
            self.assertEqual(health, {"room-a": 17103, "room-b": 17104})
            children'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    def test_room_failure_has_its_own_lifetime_budget_and_bystanders(self):'''
b='''    def test_shared_room_runtime_file_reloads_each_physical_node_without_restart(self):
        path = self.root / "rooms.json"
        path.write_text("{}")
        process = self.start(extra=("--room-runtime-config", str(path)))
        self.ready(process)
        before = self.initial_pids()
        process.send_signal(signal.SIGHUP)
        self.until(lambda: all(any(row["event"] == "reload" for row in self.fixture_rows(role))
                               for role in ("room-a", "room-b")))
        self.assertFalse(any(row["event"] == "reload" for role in ("storage", "auth", "lobby", "gateway")
                             for row in self.fixture_rows(role)))
        self.assert_bystanders_alive(before, set())
        self.stop(process)

    def test_room_failure_has_its_own_lifetime_budget_and_bystanders(self):'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)