from pathlib import Path
import json
import re
import subprocess
import sys
root = Path('/home/wzt/ArenaServer')
out = root / 'build/architecture'
out.mkdir(parents=True, exist_ok=True)
result = subprocess.run(['cmake', '-S', str(root), '-B', str(root/'build'), '--graphviz='+str(out/'cmake-targets.dot')], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
(out/'cmake-targets.log').write_text(result.stdout)
if result.returncode:
    print(result.stdout[-6000:])
    raise SystemExit(result.returncode)
text = (out/'cmake-targets.dot').read_text()
nodes = dict(re.findall(r'"(node\d+)"\s*\[\s*label\s*=\s*"([^"]+)"', text))
edges = [(nodes[a], nodes[b]) for a,b in re.findall(r'"(node\d+)"\s*->\s*"(node\d+)"', text)]
project_nodes = {'ArenaServer', 'arena_replay', 'arena_gateway', 'arena_auth', 'arena_match', 'arena_room', 'arena_domain', 'arena_shared'}
assert project_nodes.issubset(nodes.values())
project_edges = sorted((a,b) for a,b in edges if a in project_nodes and b in project_nodes)
visiting, visited, cycles = set(), set(), []
def visit(n, stack):
    if n in visiting:
        cycles.append(stack[stack.index(n):]+[n])
        return
    if n in visited:
        return
    visiting.add(n)
    for a,b in project_edges:
        if a == n:
            visit(b, stack+[n])
    visiting.remove(n)
    visited.add(n)
for n in sorted(project_nodes):
    visit(n, [])
report = dict(source_commit=subprocess.check_output(['git','rev-parse','HEAD'], cwd=root,text=True).strip(), status='passed' if not cycles else 'failed', nodes=sorted(project_nodes), edges=project_edges, cycles=cycles, excluded_test_or_fixture_targets=sorted(set(nodes.values())-project_nodes), excluded_scope='external dependencies and test/fixture custom-command utility targets; raw DOT retained', source='actual CMake graphviz evaluated target graph')
(out/'cmake-targets-report.json').write_text(json.dumps(report, indent=2)+'\n')
print(json.dumps(report))
raise SystemExit(bool(cycles))