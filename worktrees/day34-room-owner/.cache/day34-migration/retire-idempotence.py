from pathlib import Path
p=Path('services/lobby/src/RoomMigration.cpp')
s=p.read_text()
a='''                        else
                        {
                            if (room->lifecycle !=
                                RoomRouteLifecycle::Active)
                                return reject(Error::Phase);
                            if (!room->handoff ||'''
b='''                        else
                        {
                            // Closing and retired records can only retain a
                            // terminal handoff, whose exact retries stay no-ops.
                            if (!room->handoff ||'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)