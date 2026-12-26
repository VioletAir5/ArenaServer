from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'tests/storage/CMakeLists.txt'
s=p.read_text()
s=s.replace("assert psycopg_pool.__version__ == '3.2.8'; print", "assert psycopg_pool.__version__ == '3.2.8'; assert psycopg.pq.version() >= 170000; print")
s=s.replace('require psycopg==3.2.13 and psycopg_pool==3.2.8. Install', 'require psycopg==3.2.13, psycopg_pool==3.2.8 and libpq 17+. Install')
anchor='''        set(persistent_gateway_arguments --repository-root "${PROJECT_SOURCE_DIR}"'''
added='''        set(deadline_test_arguments --repository-root "${PROJECT_SOURCE_DIR}"
            --pg-bin "${ARENA_POSTGRES_BIN}"
            --report "${CMAKE_CURRENT_BINARY_DIR}/deadline-cancellation-report.json")
        if(ARENA_POSTGRES_SHARE)
            list(APPEND deadline_test_arguments --pg-share "${ARENA_POSTGRES_SHARE}")
        endif()
        add_test(NAME PostgresDeadlineCancellation COMMAND "${asset_test_python}"
            "${CMAKE_CURRENT_SOURCE_DIR}/DeadlineCancellationTest.py" ${deadline_test_arguments})
        set_tests_properties(PostgresDeadlineCancellation PROPERTIES TIMEOUT 90 RUN_SERIAL TRUE
            LABELS "integration;storage;postgresql;rpc;deadline;cancellation")
'''
assert anchor in s and 'NAME PostgresDeadlineCancellation' not in s
s=s.replace(anchor,added+anchor)
p.write_text(s)
p=root/'tests/storage/StorageRpcTest.py'
s=p.read_text()
s=s.replace('''            deadline = time.monotonic()+3
            while worker.stats["active"] and time.monotonic() < deadline:
                await asyncio.sleep(.005)''', '''            deadline = cancellation_started+.1
            while worker.stats["active"] and time.monotonic() < deadline:
                await asyncio.sleep(.001)''')
s=s.replace('''            require(time.monotonic()-cancellation_started < .75, "PG cancellation waited for statement timeout")''', '''            cancellation_elapsed = time.monotonic()-cancellation_started
            require(cancellation_elapsed <= .1, "actual PG worker/loan cancellation exceeded100ms")''')
s=s.replace('''                        cancellation_elapsed=time.monotonic()-cancellation_started)''', '''                        cancellation_elapsed=cancellation_elapsed)''')
p.write_text(s)