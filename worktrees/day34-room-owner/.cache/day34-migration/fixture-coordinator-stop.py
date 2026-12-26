from pathlib import Path
p=Path('tests/lobby/ServiceStackFixture.py');s=p.read_text()
s=s.replace("'room_inflight','journal_pending','owner_pending')) and rows[-1].get('journal_closed') is True,", "'room_inflight','journal_pending','owner_pending','coordinator_pending')) and\n                        rows[-1].get('journal_closed') is True and rows[-1].get('local_room_actors') == 0,")
p.write_text(s)
p=Path('tests/lobby/SupervisedProcessIntegrationTest.py');s=p.read_text()
s=s.replace('''"active", "auth_inflight", "storage_inflight", "room_inflight", "journal_pending", "owner_pending")) and
                stops["lobby"]["journal_closed"],''','''"active", "auth_inflight", "storage_inflight", "room_inflight", "journal_pending", "owner_pending", "coordinator_pending")) and
                stops["lobby"]["journal_closed"] and stops["lobby"].get("local_room_actors") == 0,''')
p.write_text(s)
p=Path('tests/room/FullJourneyIntegrationTest.py');s=p.read_text()
s=s.replace('''"active", "auth_inflight", "storage_inflight", "room_inflight", "journal_pending", "owner_pending"))''','''"active", "auth_inflight", "storage_inflight", "room_inflight", "journal_pending", "owner_pending", "coordinator_pending"))''')
s=s.replace('''        assert committed["journal_closed"] is True''','''        assert committed["journal_closed"] is True
        assert committed["local_room_actors"] == 0''')
p.write_text(s)
p=Path('tests/lobby/ServiceRestartAcceptanceTest.py');s=p.read_text()
a="        fields = ('active','queued','busy','workers') if role == 'auth' else ('active','auth_inflight','storage_inflight')\n        require(all(last.get(key) == 0 for key in fields), 'normal selected stop retained actual jobs')"
b="        fields = ('active','queued','busy','workers') if role == 'auth' else (\n            'active','auth_inflight','storage_inflight','room_inflight','journal_pending','owner_pending','coordinator_pending')\n        require(all(last.get(key) == 0 for key in fields), 'normal selected stop retained actual jobs')\n        if role == 'lobby':\n            require(last.get('journal_closed') is True and last.get('local_room_actors') == 0,\n                    'Lobby retained a physical journal worker or local room kernel')"
assert s.count(a)==1;s=s.replace(a,b)
p.write_text(s)