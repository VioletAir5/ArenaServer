from pathlib import Path
p=Path('tests/lobby/RoomMigrationProcessTest.py');s=p.read_text()
a="        output=self.cluster.root/'migration-archives'"
b="        output=self.args.report.parent/(self.args.report.stem+'-replays-'+str(os.getpid())+'-'+str(time.time_ns()))\n        output.mkdir(mode=0o700,parents=True)\n        self.report['replay_directory']=str(output)"
assert s.count(a)==1;s=s.replace(a,b)
a="            native=subprocess.run([str(self.args.replay),str(path)],cwd=self.args.repository_root,"
b="            verification=output/(name+'.verified.json')\n            native=subprocess.run([str(self.args.replay),str(path),'--report',str(verification)],cwd=self.args.repository_root,"
assert s.count(a)==1;s=s.replace(a,b)
a="                ticks=result['ticks'],checksum=result['checksum'],applied=result['applied'],duplicates=result['duplicates']))"
b="                verification=verification.name,verification_sha256=digest(verification),\n                ticks=result['ticks'],checksum=result['checksum'],applied=result['applied'],duplicates=result['duplicates']))"
assert s.count(a)==1;s=s.replace(a,b)
a="    output=json.dumps(report,indent=2)"
b="    report['full_count_gate']=bool(report.get('passed') and args.count == 1000 and not args.diagnostic)\n    output=json.dumps(report,indent=2)"
assert s.count(a)==1;s=s.replace(a,b)
p.write_text(s)