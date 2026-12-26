from pathlib import Path
import ast,hashlib,json
p=Path('tests/lobby/ServiceRestartAcceptanceTest.py');s=p.read_text();before=hashlib.sha256(p.read_bytes()).hexdigest()
s=s.replace("        self.phase = 'baseline'\n", "        self.phase = 'baseline'\n        self.frozen_terminal = None\n",1)
old="""        if final or settling:
            require(state['played'] == state['duration'] == self.args.battle_ticks,
                    'natural settlement did not consume the exact declared battle duration')
            require('settlement' in state and state['settlement']['reason'] == 1 and
                    state['settlement']['match'] == self.match and
                    state['settlement']['room'] == self.room and
                    state['settlement']['tick'] == snapshot['tick'] and
                    state['settlement']['checksum'] == snapshot['checksum'],
                    'terminal room has an early abort or inconsistent frozen result')
"""
new="""        if final or settling:
            require(state['played'] == state['duration'] == self.args.battle_ticks,
                    'natural settlement did not consume the exact declared battle duration')
            if settling:
                require('settlement' not in state, 'Settling exposed a result before the external durable ACK')
            else:
                require('settlement' in state and state['settlement']['reason'] == 1 and
                        state['settlement']['match'] == self.match and
                        state['settlement']['room'] == self.room and
                        state['settlement']['tick'] == snapshot['tick'] and
                        state['settlement']['checksum'] == snapshot['checksum'],
                        'terminal room has an early abort or inconsistent frozen result')
            frozen = dict(room=snapshot['room'], incarnation=snapshot['incarnation'],
                          tick=snapshot['tick'], checksum=snapshot['checksum'],
                          played=state['played'], duration=state['duration'])
            # Both bots must retain the same cutoff while PostgreSQL commits.
            # A direct Finished observation still requires its own durable ACK.
            with self.lock:
                if self.frozen_terminal is not None:
                    require(frozen == self.frozen_terminal, 'terminal snapshot changed after Settling began')
                elif settling:
                    self.frozen_terminal = frozen
                    self.report['frozen_terminal_observation'] = dict(frozen, observed_at=time.monotonic())
"""
assert old in s;s=s.replace(old,new,1);ast.parse(s);p.write_text(s)
out=Path('.cache/day34-real/restart-renewal/settling-contract-fix.json');out.write_text(json.dumps(dict(file=str(p),
 before_sha256=before,after_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
 unchanged_hard_gates=dict(restarts=90,windows=75,battle_ticks=6000,total_timeout_seconds=540,logical_operations=1666,minimum_ratio=.999),
 scope='Settling hides the pending external result and freezes the cutoff; Finished must expose Completed at the identical cutoff and pass real PostgreSQL/receipt/outbox verification'),indent=2)+'\n')
print(str(out))