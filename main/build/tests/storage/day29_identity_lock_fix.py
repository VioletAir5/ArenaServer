from pathlib import Path
root=Path("/home/wzt/ArenaServer")
p=root/"services/storage/repositories.py"
s=p.read_text()
anchor="    def get(self, match_id: int) -> Match | None:\n"
method='''    def get_for_result(self, match_id: int) -> Match | None:
        """Reserve a result identity before reading its possibly absent parent.

        The uint64-to-signed-bigint bijection uses PostgreSQL's single-key
        advisory namespace, separate from migration's two-integer keys. The
        reservation lasts until this UoW commits or rolls back. Waiting does
        not refresh a SERIALIZABLE snapshot; whole-UoW retries still apply.
        """
        connection = self._session.connection()
        _integer(match_id, 1, _UINT64_MAX)
        key = match_id if match_id < (1 << 63) else match_id - (1 << 64)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_catalog.pg_advisory_xact_lock(%s::bigint)", (key,))
            return self._get_locked(cursor, match_id)

'''
assert s.count(anchor)==1
s=s.replace(anchor,method+anchor)
p.write_text(s)
p=root/"services/storage/server.py"
s=p.read_text()
start=s.index("            except StorageError as error:\n",s.index("    def _handler("))
end=s.index("        return invoke\n",start)
s=s[:start]+"            except StorageError as error:\n                raise _storage_error(error) from None\n"+s[end:]
s=s.replace("            started = asyncio.get_running_loop().time()\n","")
s=s.replace("            wall_started = datetime.now(timezone.utc).timestamp()\n","")
s=s.replace('        try:\n            match, receipt, replayed = await self.worker.run(persist, context)\n'
            '        except (StorageError, RpcError):\n'
            '            print("[DEBUG-rpc-race-state]"+json.dumps(dict(last_state=last_state[0])),file=sys.stderr,flush=True)\n'
            '            raise',
            '        match, receipt, replayed = await self.worker.run(persist, context)')
s="".join(line for line in s.splitlines(keepends=True) if "last_state" not in line)
s=s.replace("        def persist(work):\n            current = work.matches.get(value.match_id)",
            "        def persist(work):\n            current = work.matches.get_for_result(value.match_id)")
assert "[DEBUG-" not in s
p.write_text(s)
p=root/"tests/storage/StorageRpcTest.py"
s=p.read_text()
start=s.index('        self.report.setdefault("diagnostics", []).extend(')
end=s.index('        require(process.returncode == 0,',start)
s=s[:start]+s[end:]
assert "[DEBUG-" not in s
p.write_text(s)
p=root/"tests/storage/RepositoryBoundaryTest.py"
s=p.read_text()
s=s.replace("                def operation(uow):\n                    ObserveCommit.retained.append(uow.accounts)",
            "                def operation(uow):\n                    uow.matches.get_for_result(account_id)\n                    ObserveCommit.retained.append(uow.accounts)")
s=s.replace('                require(len(made)==1 and not error.delays,"deferred violation did not fail only at commit")',
            '                require(len(made)==1 and not error.delays,"deferred violation did not fail only at commit")\n'
            '                require(self.query("SELECT count(*) FROM pg_locks WHERE locktype=\\\'advisory\\\' "\n'
            '                    "AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) "\n'
            '                    "AND objsubid=1")[0][0] == 0,\n'
            '                    "failed COMMIT retained a transaction identity reservation")')
s=s.replace('        return dict(repetitions=3,actual_commit_failures=ObserveCommit.failures,rounds=rounds)',
            '        return dict(repetitions=3,actual_commit_failures=ObserveCommit.failures,rounds=rounds,\n'
            '                    identity_locks_released_on_commit_failure=True)')
s=s.replace('            self.error(lambda:database.run(lambda u:u.accounts.get(invalid),self.budget),\n'
            '                       "invalid_request",attempts=1)',
            '            self.error(lambda:database.run(lambda u:u.accounts.get(invalid),self.budget),\n'
            '                       "invalid_request",attempts=1)\n'
            '            self.error(lambda:database.run(lambda u:u.matches.get_for_result(invalid),self.budget),\n'
            '                       "invalid_request",attempts=1)')
p.write_text(s)
