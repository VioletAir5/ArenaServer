from pathlib import Path
p=Path('tests/storage/PersistentGatewayTest.py');s=p.read_text()
old="""        attempts = [original.attempts]
        expected = frozen['snapshot']
        for restart in range(2):
            previous = self.intent(match)
            self.stop_lobby(crash=True)
            self.children['lobby'].start()
            alice.close(reset=True)
"""
new="""        attempts, recovery_elapsed = [original.attempts], []
        expected = frozen['snapshot']
        for restart in range(2):
            previous = self.intent(match)
            recovery_started = time.monotonic()
            recovery_deadline = recovery_started + 8
            self.stop_lobby(crash=True)
            self.children['lobby'].start()
            # Share the original recovery budget with Gateway readiness propagation.
            self.until(lambda: health_http(self.ports['gateway-health'])[0] == 200,
                       'Gateway observes recovered Lobby readiness',
                       max(0.0, recovery_deadline-time.monotonic()))
            alice.close(reset=True)
"""
assert s.count(old)==1;s=s.replace(old,new)
old="""            self.until(lambda: self.intent(match).attempts > previous.attempts,
                       'durable recovery reserves a bounded reconciliation attempt', 8)
            current = self.intent(match)
"""
new="""            self.until(lambda: self.intent(match).attempts > previous.attempts,
                       'durable recovery reserves a bounded reconciliation attempt',
                       max(0.0, recovery_deadline-time.monotonic()))
            elapsed = time.monotonic()-recovery_started
            require(elapsed <= 8, 'Lobby/Gateway recovery exceeded its shared eight-second budget')
            recovery_elapsed.append(elapsed)
            current = self.intent(match)
"""
assert s.count(old)==1;s=s.replace(old,new)
old="""                    max_attempts=acknowledged.max_attempts, budget_never_reset=True)
"""
new="""                    max_attempts=acknowledged.max_attempts, budget_never_reset=True,
                    recovery_elapsed_seconds=recovery_elapsed, recovery_limit_seconds=8)
"""
assert s.count(old)==1;s=s.replace(old,new)
p.write_text(s)
print('Readiness, resume and reconciliation now share original8s recovery budget; no native changes.')
