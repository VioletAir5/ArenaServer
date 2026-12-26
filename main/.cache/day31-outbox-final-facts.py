from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'services/storage/server.py'
s=p.read_text().replace('deduplicated=0,last_error_category=None,last_error_sqlstate=None)', 'deduplicated=0, last_error_category=None, last_error_sqlstate=None)').replace('isinstance(error,StorageError)', 'isinstance(error, StorageError)')
p.write_text(s)
p=root/'tests/storage/StorageRpcTest.py'
s=p.read_text()
a='''        require(self.query("SELECT state FROM arena.outbox WHERE event_id=%s",
                           (live_event,))[0][0] == "published", "shutdown abandoned an in-flight acknowledgement")'''
b='''        facts = self.query("SELECT state,attempt_count,created_at,updated_at,available_at,"
            "last_attempt_at,published_at,clock_timestamp() FROM arena.outbox WHERE event_id=%s",
            (live_event,))[0]
        self.report["outbox_shutdown"] = dict(event_id=live_event,
            publisher=stopped["publisher"],row=dict(zip(
                ("state","attempt_count","created_at","updated_at","available_at",
                 "last_attempt_at","published_at","database_now"),
                (value.isoformat() if hasattr(value,"isoformat") else value for value in facts))))
        require(facts[0] == "published", "shutdown abandoned an in-flight acknowledgement")'''
assert a in s
s=s.replace(a,b)
p.write_text(s)