from pathlib import Path
import base64,hashlib,json
root=Path.cwd().resolve()
parts=[root/'.cache/day34-migration'/('migration-source-'+str(i)+'.b64') for i in range(8)]
source=base64.b64decode(''.join(path.read_text() for path in parts),validate=True)
assert len(source)==32663
destination=root/'tests/lobby/RoomMigrationProcessTest.py'
assert not destination.exists(),'do not overwrite an existing owned file'
compile(source,str(destination),'exec')
with destination.open('xb') as output:output.write(source)
destination.chmod(0o755)
print(json.dumps(dict(bytes=len(source),sha256=hashlib.sha256(source).hexdigest())))
