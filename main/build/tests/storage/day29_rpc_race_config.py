from pathlib import Path
p=Path("/home/wzt/ArenaServer/build/tests/storage/day29_rpc_race_repro.py")
s=p.read_text()
s=s.replace("import threading\n","import threading\nimport re\n")
s=s.replace("range(1,2)","range(1,3)")
start=s.index("    monitor=threading.Thread(target=observe,daemon=True)")
end=s.index("finally:\n    try:\n        test.stop()",start)
s=s[:start]+'''    cluster.sql("ALTER SYSTEM SET log_lock_waits=on; "
        "ALTER SYSTEM SET deadlock_timeout='100ms'; SELECT pg_reload_conf();", "postgres")
    report["private_settings"]=dict(log_lock_waits=True,deadlock_timeout_ms=100,
        production_changed=False)
    asyncio.run(exercise())
'''+s[end:]
s=s.replace('        report["service_shutdowns"]=test.log','''        report["service_shutdowns"]=test.log
        report["pg_lock_messages"]=[line for line in cluster.log.read_text(errors="replace").splitlines()
            if any(term in line for term in ("deadlock detected","still waiting for",
                "acquired ShareLock","ShareLock on transaction","while inserting index tuple",
                "while updating tuple","while locking tuple"))
            and "STATEMENT:" not in line
            and not re.search(r"\\b(SELECT|INSERT|UPDATE|DELETE)\\s",line)]
        print(json.dumps(dict(pg_lock_messages=report["pg_lock_messages"])),flush=True)''')
p.write_text(s)
