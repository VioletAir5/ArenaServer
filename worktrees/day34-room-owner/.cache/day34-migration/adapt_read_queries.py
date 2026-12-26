from pathlib import Path
p=Path('tests/lobby/RoomMigrationFaultTest.py');s=p.read_text();pos=s.index('    def finish_room(self,row,state):')
s=s[:pos]+'''    def wait_snapshot_after(self,row,tick,deadline):
        # Query the committed image until the real periodic writer advances it.
        # A read itself must never manufacture a tick or consume an input slot.
        end=min(self.deadline,deadline)
        while True:
            check(time.monotonic() < end, 'committed Room tick did not advance before deadline')
            value=self.snapshot(row)
            check(time.monotonic() <= end, 'committed Room snapshot exceeded deadline')
            if value['tick'] > tick:
                return value
            time.sleep(.005)

'''+s[pos:]
s=s.replace("        case['published_before_kill'] = self.view(published)\n", "        case['published_before_kill'] = self.view(published)\n        recovery_anchor=published.physical_tick\n")
s=s.replace("            target_ack = self.snapshot(row)\n            check(target_ack['tick'] > published.physical_tick, 'no target-owner ACK before committed crash')", "            target_ack = self.wait_snapshot_after(row,published.physical_tick,time.monotonic()+2)\n            recovery_anchor=target_ack['tick']\n            case['target_ack_before_kill_tick']=recovery_anchor")
s=s.replace("                    state = self.alice.room_snapshot()\n                    if state['tick'] > before.physical_tick: break", "                    state = self.snapshot(row)\n                    if state['tick'] > recovery_anchor: break")
s=s.replace("        case.update(recovery_ms=(time.monotonic()-killed)*1000,recovered=self.view(current),", "        case.update(recovery_ms=(time.monotonic()-killed)*1000,recovered=self.view(current),\n            recovery_anchor_tick=recovery_anchor,first_recovery_tick=state['tick'],")
s=s.replace("            state = self.snapshot(row)\n            check(state['tick'] > current.physical_tick, 'target did not ACK while old reply was held')", "            state = self.wait_snapshot_after(row,current.physical_tick,started+.95)")
p.write_text(s)
