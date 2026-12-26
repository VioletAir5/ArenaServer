from pathlib import Path
p=Path('tools/runtime/RunServices.py')
s=p.read_text().replace('name in (*ROLES, "supervisor", ".", "..")', 'name in (*ROLES, "gateway-ws", "supervisor", ".", "..")')
p.write_text(s)
p=Path('tests/lobby/ServiceSupervisorTest.py')
s=p.read_text().replace('service = "room" if role.startswith("room-") else role', 'service = "room" if "ARENA_ROOM_PORT" in os.environ else role')
s=s.replace('''                 ("--room-node", "gateway:7103"),''','''                 ("--room-node", "gateway:7103"),
                 ("--room-node", "gateway-ws:7103"),''')
p.write_text(s)