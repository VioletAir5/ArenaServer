from pathlib import Path
import ast, subprocess
root=Path('/home/wzt/ArenaServer')
paths=['.gitignore','CMakePresets.json','services/storage','shared/CMakeLists.txt','shared/README.md','shared/include/rpc','shared/src/rpc','shared/proto/rpc.proto','shared/proto/storage.proto','shared/runtime','tests/CMakeLists.txt','tests/shared/rpc','tests/storage','tests/gateway/net/TcpServerIntegrationTest.py','tests/gateway/net/TcpServerTestHost.cpp']
for folder in ['services/storage','shared/runtime','tests/storage','tests/shared/rpc']:
    for source in (root/folder).glob('*.py'):
        ast.parse(source.read_text(),filename=str(source))
subprocess.run(['git','add','--',*paths],cwd=root,check=True)
subprocess.run(['git','diff','--cached','--check'],cwd=root,check=True)
subprocess.run(['git','diff','--cached','--stat'],cwd=root,check=True)