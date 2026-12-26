from pathlib import Path
import ast
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day32-config')
for path in ['shared/runtime/config.py','shared/runtime/health.py']:
    tree=ast.parse((root/path).read_text())
    values=[]
    for node in ast.walk(tree):
        if isinstance(node,ast.Constant) and isinstance(node.value,(bytes,str)):
            if node.value in (bytes([13,10,13,10]),bytes([92,114,92,110,92,114,92,110]),chr(92),chr(92)*2):
                values.append({'repr':repr(node.value),'length':len(node.value),'line':node.lineno})
    print(path,values)