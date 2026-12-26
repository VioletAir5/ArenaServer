from pathlib import Path
p=Path('tests/storage/PersistentGatewayTest.py');before=p.read_text()
old="""    def finished(self, peer):
        latest = {}
        def done():
            latest.update(peer.status())
            return latest['phase'] == 5
        self.until(done, 'PostgreSQL acknowledged settlement', 30)
        return latest['settlement']
"""
new="""    def finished(self, peer):
        latest, next_status_at = {}, 0.0
        def done():
            nonlocal next_status_at
            now = time.monotonic()
            # Fast health-poll overrides must not flood the business packet budget.
            if now < next_status_at:
                return False
            next_status_at = now + .05
            latest.update(peer.status())
            return latest['phase'] == 5
        self.until(done, 'PostgreSQL acknowledged settlement', 30)
        return latest['settlement']
"""
assert before.count(old)==1
Path('.cache/day34-real/discovery-polling-before.py').write_text(before)
p.write_text(before.replace(old,new))
print('Only business RoomStatus polling limited to20Hz;30sdeadline and production200/100packetpolicy unchanged.')
