from pathlib import Path
p=Path('tests/lobby/ServiceSupervisorTest.py')
s=p.read_text().replace('dict(service=service, node_id=role, alive=True, ready=ready)', 'dict(service=service, node_id="another-node" if behavior.get("wrong_node") else role, alive=True, ready=ready)')
a='''        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        paths ='''
b='''        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        for role in ("room-a", "room-b"):
            self.assertEqual(stat.S_IMODE((self.state/role).stat().st_mode), 0o700)
        paths ='''
assert s.count(a)==1
s=s.replace(a,b)
a='''    def test_shared_room_runtime_file_reloads_each_physical_node_without_restart(self):'''
b='''    def test_room_health_cannot_acknowledge_another_node_identity(self):
        self.behavior.write_text(json.dumps({"room-a": {"wrong_node": True}}))
        process = self.start(extra=("--startup-timeout", ".35"))
        self.assertEqual(process.wait(timeout=5), 1)
        self.assertFalse(any(row.get("role") == "lobby" for row in self.rows()))
        self.assertTrue(any(row["event"] == "readiness_timeout" and row.get("role") == "room-a"
                            and row.get("service") == "room" for row in self.rows()))
        self.assert_joined()

    def test_shared_room_runtime_file_reloads_each_physical_node_without_restart(self):'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)