import importlib.util,json,time,types,sys
from pathlib import Path
sys.dont_write_bytecode=True
spec=importlib.util.spec_from_file_location('churn', '/home/wzt/ArenaServer/tests/gateway/net/TcpServerChurnMonitor.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
snapshot=json.loads(Path('/home/wzt/ArenaServer/build/churn-20261005-001133/summary.json').read_text())
view=types.SimpleNamespace(args=types.SimpleNamespace(http_port=snapshot['http_port']),state=snapshot,snapshot=lambda:snapshot,http=None)
module.Monitor.start_http(view)
try: time.sleep(3600)
finally: view.http.shutdown();view.http.server_close()
