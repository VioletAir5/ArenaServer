from pathlib import Path
p=Path('tests/runtime/ConfigDiscoveryIntegrationTest.py')
s=p.read_text().replace("for role in ('gateway','lobby','auth'):", "for role in ('gateway','lobby',*reversed(self.room_roles),'auth'):")
p.write_text(s)
p=Path('tests/storage/PersistentGatewayTest.py')
s=p.read_text()
a='''        self.export_replays()
        self.children['auth'].stop()'''
b='''        self.export_replays()
        for role in reversed(self.room_roles):
            self.children[role].stop()
        self.children['auth'].stop()'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''            for name in names if (root/name).exists()}''','''            for name in names}''')
p.write_text(s)
p=Path('tests/room/FullJourneyIntegrationTest.py')
s=p.read_text().replace('''"active", "auth_inflight", "storage_inflight", "journal_pending", "owner_pending"))''','''"active", "auth_inflight", "storage_inflight", "room_inflight", "journal_pending", "owner_pending"))''')
p.write_text(s)