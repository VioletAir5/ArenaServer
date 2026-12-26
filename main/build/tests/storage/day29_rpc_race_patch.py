from pathlib import Path
root=Path("/home/wzt/ArenaServer")
p=root/"services/storage/server.py"
s=p.read_text()
s=s.replace("            started = asyncio.get_running_loop().time()\n            try:",
            "            started = asyncio.get_running_loop().time()\n            wall_started = datetime.now(timezone.utc).timestamp()\n            try:")
s=s.replace("                    remaining=context.remaining())),file=sys.stderr,flush=True)",
            "                    remaining=context.remaining(),\n                    wall_elapsed=datetime.now(timezone.utc).timestamp()-wall_started)),file=sys.stderr,flush=True)")
s=s.replace("        def persist(work):\n            current = work.matches.get(value.match_id)",
            "        last_state = [\"admission\"]\n        def persist(work):\n            last_state[0] = \"get\"\n            current = work.matches.get(value.match_id)")
s=s.replace("                assembled = work.matches.create(",
            "                last_state[0] = \"create\"\n                assembled = work.matches.create(")
s=s.replace("                    work.matches.start(value.match_id, started)",
            "                    last_state[0] = \"start\"\n                    work.matches.start(value.match_id, started)")
s=s.replace("                    current = work.matches.finish(value.match_id, finished, value.final_tick,",
            "                    last_state[0] = \"finish\"\n                    current = work.matches.finish(value.match_id, finished, value.final_tick,")
s=s.replace("                    current = work.matches.abort(value.match_id, finished, value.final_tick,",
            "                    last_state[0] = \"abort\"\n                    current = work.matches.abort(value.match_id, finished, value.final_tick,")
s=s.replace("            receipt = work.settlements.commit(command)",
            "            last_state[0] = \"settlement\"\n            receipt = work.settlements.commit(command)")
s=s.replace("        match, receipt, replayed = await self.worker.run(persist, context)",
            "        try:\n            match, receipt, replayed = await self.worker.run(persist, context)\n"
            "        except (StorageError, RpcError):\n"
            "            print(\"[DEBUG-rpc-race-state]\"+json.dumps(dict(last_state=last_state[0])),file=sys.stderr,flush=True)\n"
            "            raise")
p.write_text(s)
p=root/"tests/storage/StorageRpcTest.py"
s=p.read_text().replace("            replies = await asyncio.gather(*(self.call(\"match.save_result\", \"SaveResultRequest\",\n"
            "                \"SaveResultReply\", match=value) for _ in range(2)))\n"
            "            require(sum(not reply.replayed for reply in replies) == 1,",
            "            replies = await asyncio.gather(*(self.call(\"match.save_result\", \"SaveResultRequest\",\n"
            "                \"SaveResultReply\", match=value) for _ in range(2)), return_exceptions=True)\n"
            "            self.report[\"concurrent_duplicate_outcomes\"] = [\n"
            "                dict(kind=type(reply).__name__,status=reply.status,retryable=reply.retryable)\n"
            "                if isinstance(reply, BaseException) and hasattr(reply, \"status\")\n"
            "                else dict(kind=type(reply).__name__,replayed=reply.replayed)\n"
            "                if not isinstance(reply, BaseException) else dict(kind=type(reply).__name__)\n"
            "                for reply in replies]\n"
            "            require(all(not isinstance(reply, BaseException) for reply in replies)\n"
            "                    and sum(not reply.replayed for reply in replies) == 1,")
s=s.replace("\"concurrent duplicate results did not produce one original commit\")",
            "\"concurrent duplicate results did not produce one original commit: \"\n"
            "                    + json.dumps(self.report[\"concurrent_duplicate_outcomes\"]))")
s=s.replace('            if line.startswith("[DEBUG-rpc-race]"))',
            '            if line.startswith("[DEBUG-rpc-race]"))\n'
            '        self.report.setdefault("last_states", []).extend(\n'
            '            json.loads(line[len("[DEBUG-rpc-race-state]"):]) for line in error.splitlines()\n'
            '            if line.startswith("[DEBUG-rpc-race-state]"))')
p.write_text(s)
p=root/"build/tests/storage/day29_rpc_race_repro.py"
s=p.read_text().replace("import sys\n", "import sys\nimport threading\nimport time\n")
s=s.replace('async def exercise():', '''halt=threading.Event()
observations=[]
def role(query):
    text=query.lower()
    for table in ("game_match","match_player","settlement","inventory","asset_ledger","outbox","runtime_ids"):
        if "arena."+table in text:
            return table+"_"+text.split()[0]
    return "other"
def observe():
    known=set()
    try:
        with test.connection() as connection:
            while not halt.wait(.02):
                rows=connection.execute("SELECT pid,state,wait_event_type,wait_event,pg_blocking_pids(pid),query "
                    "FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()").fetchall()
                snapshot=[dict(pid=r[0],state=r[1],wait_type=r[2],wait=r[3],blockers=r[4],role=role(r[5])) for r in rows]
                signature=json.dumps(snapshot,sort_keys=True)
                if signature not in known and any(r["wait_type"]=="Lock" for r in snapshot):
                    known.add(signature)
                    observations.append(snapshot)
    except BaseException as error:
        report["monitor_error"]=type(error).__name__
async def exercise():''')
s=s.replace('        item=dict(iteration=iteration)',
            '        for key in ("concurrent_result_outcomes","concurrent_result_database","concurrent_duplicate_outcomes"):\n'
            '            test.report.pop(key,None)\n'
            '        began_steady,began_wall=time.monotonic(),time.time()\n'
            '        item=dict(iteration=iteration)')
s=s.replace('        item["outcomes"]=test.report.get("concurrent_result_outcomes")',
            '        item["elapsed_steady"]=time.monotonic()-began_steady\n'
            '        item["elapsed_wall"]=time.time()-began_wall\n'
            '        item["duplicates"]=test.report.get("concurrent_duplicate_outcomes")\n'
            '        item["outcomes"]=test.report.get("concurrent_result_outcomes")')
s=s.replace("    asyncio.run(exercise())",
            "    monitor=threading.Thread(target=observe,daemon=True)\n"
            "    monitor.start()\n"
            "    try:\n"
            "        asyncio.run(exercise())\n"
            "    finally:\n"
            "        halt.set()\n"
            "        monitor.join(timeout=3)\n"
            "        report[\"blocking_roles\"]=observations\n"
            "        print(json.dumps(dict(blocking_roles=observations)),flush=True)")
s=s.replace('        report["diagnostics"]=test.report.get("diagnostics",[])',
            '        report["last_states"]=test.report.get("last_states",[])\n'
            '        print(json.dumps(dict(last_states=report["last_states"])),flush=True)\n'
            '        report["diagnostics"]=test.report.get("diagnostics",[])')
p.write_text(s)
