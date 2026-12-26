from pathlib import Path
p=Path('/home/wzt/ArenaServer/tests/storage/RepositoryBoundaryTest.py')
s=p.read_text()
a=s.index('    def serialization_commit_retry(self):')
b=s.index('    def unknown_commit_outcome(self):',a)
part=s[a:b]
part=part.replace('        failed_connections, retry_fences = {}, []', '        failed_connections, retry_fences, timeline = {}, [], []')
part=part.replace('''                try:
                    result = super().commit()''', '''                with lock:
                    timeline.append(dict(phase="commit_enter",at=time.monotonic(),
                                         thread=identity,first=first))
                try:
                    result = super().commit()''')
part=part.replace('''                        failures.append(error.sqlstate)
                        failed_connections[identity] = connection''', '''                        failures.append(error.sqlstate)
                        failed_connections[identity] = connection
                        timeline.append(dict(phase="commit_error",at=time.monotonic(),
                            thread=identity,first=first,sqlstate=error.sqlstate))''')
part=part.replace('''                    if first:
                        winner_ack.set()''', '''                    with lock:
                        timeline.append(dict(phase="commit_ack",at=time.monotonic(),
                                             thread=identity,first=first))
                    if first:
                        winner_ack.set()''')
part=part.replace('''                    saved.append((target,uow.accounts))''', '''                    saved.append((target,uow.accounts))
                    timeline.append(dict(phase="callback_enter",at=time.monotonic(),
                        thread=threading.get_ident(),target=target,attempt=calls[target]))
                # Keep the winner in its real WAL flush long enough to expose
                # a retry snapshot taken before its COMMIT becomes visible.
                # These settings belong only to this private test transaction.
                connection = uow._session.connection()
                connection.execute("SET LOCAL commit_delay=100000")
                connection.execute("SET LOCAL commit_siblings=0")''')
part=part.replace('''                values = (uow.accounts.get(left),uow.accounts.get(right))''', '''                values = (uow.accounts.get(left),uow.accounts.get(right))
                with lock:
                    timeline.append(dict(phase="snapshot_read",at=time.monotonic(),
                        thread=threading.get_ident(),target=target,attempt=calls[target],
                        states=[value.state for value in values]))''')
part=part.replace('''            require(winner_ack.wait(timeout=5), "winner did not acknowledge its actual COMMIT")''', '''            with lock:
                timeline.append(dict(phase="failed_loan_released",at=time.monotonic(),thread=identity))
            require(winner_ack.wait(timeout=5), "winner did not acknowledge its actual COMMIT")''')
part=part.replace('''                retry_fences.append(identity)''','''                retry_fences.append(identity)
                timeline.append(dict(phase="retry_admitted",at=time.monotonic(),thread=identity))''')
part=part.replace('''                    retry_fenced_after_winner_ack=True, failed_loan_closed_before_fence=True)''', '''                    retry_fenced_after_winner_ack=True, failed_loan_closed_before_fence=True,
                    test_local_commit_delay_us=100000,test_local_commit_siblings=0,
                    timeline=timeline)''')
s=s[:a]+part+s[b:]
p.write_text(s)