from pathlib import Path
p=Path('/home/wzt/ArenaServer/tests/storage/RepositoryBoundaryTest.py')
s=p.read_text()
a=s.index('    def serialization_commit_retry(self):')
b=s.index('    def unknown_commit_outcome(self):',a)
part=s[a:b]
part=part.replace('        seen, failures, saved = set(),[],[]','        seen, failures, saved = set(),[],[]\n        winner_ack = threading.Event()\n        failed_connections, retry_fences = {}, []')
old='''                try:
                    return super().commit()
                except parent.pg.Error as error:
                    with lock:
                        failures.append(error.sqlstate)
                    raise
'''
new='''                try:
                    result = super().commit()
                except parent.pg.Error as error:
                    with lock:
                        failures.append(error.sqlstate)
                        failed_connections[identity] = connection
                    raise
                else:
                    if first:
                        winner_ack.set()
                    return result
'''
assert old in part
part=part.replace(old,new)
old='''        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda target:database.run(operation(target),self.budget),(left,right)))
'''
new='''        def retry_after_winner_ack(delay):
            # This test arranges exactly one abort at COMMIT. The winner may
            # still be flushing WAL when the loser receives 40001, so fence the
            # next snapshot after its real acknowledgment. This sleep hook runs
            # only after the failed loan has been quarantined and returned.
            identity = threading.get_ident()
            with lock:
                failed = failed_connections.get(identity)
            require(failed is not None and failed.closed,
                    "retry fixture waited while retaining its failed COMMIT loan")
            require(winner_ack.wait(timeout=5), "winner did not acknowledge its actual COMMIT")
            time.sleep(delay)
            with lock:
                retry_fences.append(identity)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda target:database.run(operation(target),self.budget,
                sleep=retry_after_winner_ack),(left,right)))
'''
assert old in part
part=part.replace(old,new)
part=part.replace('        require(failures==["40001"],', '        require(len(retry_fences)==1 and winner_ack.is_set(),\n                "COMMIT fixture did not fence exactly one retry after actual winner acknowledgment")\n        require(failures==["40001"],')
part=part.replace('                    callback_calls=sorted(calls.values()),first_attempt_scope_revoked=True)', '                    callback_calls=sorted(calls.values()),first_attempt_scope_revoked=True,\n                    retry_fenced_after_winner_ack=True, failed_loan_closed_before_fence=True)')
s=s[:a]+part+s[b:]
p.write_text(s)