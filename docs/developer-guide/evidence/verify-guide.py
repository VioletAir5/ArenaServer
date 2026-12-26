"""Read-only checks for the authored guide; --write saves evidence only."""
from pathlib import Path
import argparse, json, re, hashlib, os
from functools import lru_cache
from urllib.parse import unquote
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
BT = chr(96)
EXPECTED = [
 "00-项目阅读指南.md", "01-整体架构与设计决策.md", "02-工程目录与构建系统.md",
 "03-Linux与Reactor底层.md", "04-Transport与连接生命周期.md", "05-Gateway与连接治理.md",
 "06-协议编解码与消息分发.md", "07-认证与Session管理.md", "08-RPC与服务间通信.md",
 "09-游戏业务服务架构.md", "10-并发调度与线程安全.md", "11-测试性能与故障排查.md",
 "12-完整请求生命周期.md", "13-独立功能开发指南.md", "14-当前实现状态与技术债.md",
 "README.md", "daily/README.md", "exercises/README.md", "exercises/独立开发练习.md",
 "evidence/事实索引.md", "evidence/计划任务与源码映射.md", "evidence/验证记录.md"
]
LABELS = ["已实现且有证据", "部分实现", "已被重构替换", "尚未实现", "无法确认"]

@lru_cache(maxsize=None)
def exists(p):
    return p.exists()

@lru_cache(maxsize=None)
def read(p):
    return p.read_text(encoding='utf-8-sig',errors='replace')

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def source_files():
    paths = []
    for folder in ("shared", "domain", "services", "tests", "tools"):
        for p in (ROOT/folder).rglob("*"):
            if p.is_file() and (p.suffix in {".cpp",".h",".hpp",".proto",".py",".html",".md"} or p.name=="CMakeLists.txt"):
                if "__pycache__" not in p.parts:
                    paths.append(p)
    for name in ("CMakeLists.txt","CMakePresets.json","AGENTS.md","CONTEXT.md"):
        paths.append(ROOT/name)
    return sorted(set(paths))

def slug(s):
    s=re.sub(r"[*_]","",s.replace(BT,"")).strip().lower()
    s=re.sub(r"[^\w\u0080-\uffff -]","",s)
    return s.replace(" ","-")

def check(vault=None):
    problems, warnings, links, diagrams = [], [], [], []
    pages = sorted(BASE.rglob("*.md"))
    for name in EXPECTED:
        if not (BASE/name).is_file(): problems.append({"type":"missing_artifact","file":name})
    plan = json.loads((BASE/"evidence/plan-days.json").read_text(encoding="utf-8-sig"))
    days=plan["days"]
    if [d["day"] for d in days] != list(range(1,65)):
        problems.append({"type":"plan_day_set","actual":[d["day"] for d in days]})
    for day in days:
        p=BASE/"daily"/f"Day{day['day']:02d}.md"
        if not p.is_file():
            problems.append({"type":"missing_day","day":day["day"]}); continue
        s=p.read_text(encoding="utf-8-sig")
        heads=re.findall(r"^## ([A-I])\.",s,re.M)
        if heads!=list("ABCDEFGHI"):
            problems.append({"type":"daily_sections","file":p.name,"actual":heads})
        if not all(word in s for word in ("自测","实践","实现状态")):
            problems.append({"type":"daily_learning_missing","file":p.name})
        state=s.split("## I.",1)[-1]
        if not any(label in state for label in LABELS):
            problems.append({"type":"daily_status_missing","file":p.name})
        title=day["heading"].split("｜",2)[-1]
        if title not in s:
            problems.append({"type":"plan_title_missing","file":p.name,"title":title})
        if len(s)<2500:
            warnings.append({"type":"short_day_manual_review","file":p.name,"chars":len(s)})
    for p in pages:
        rel=p.relative_to(BASE).as_posix()
        s=p.read_text(encoding="utf-8-sig")
        opened=None
        prose=[]
        for n,line in enumerate(s.splitlines(),1):
            m=re.match(r"^\s*("+BT+r"{3,}|~{3,})(.*)$",line)
            if m:
                mark=m[1][0]
                if opened is None: opened=(mark,n,m[2].strip())
                elif mark==opened[0]: opened=None
            elif opened is None:
                prose.append(line)
        prose_s='\n'.join(prose)
        if opened: problems.append({"type":"unclosed_fence","file":rel,"line":opened[1]})
        for m in re.finditer(r"\[[^\]\n]*\]\((<?[^)\n]+>?)\)",prose_s):
            target=m[1].strip("<>")
            if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:",target): continue
            path,sep,anchor=target.partition("#")
            if path=="": continue
            dest=Path(os.path.normpath(str(p.parent/unquote(path))))
            entry={"file":rel,"target":target}
            links.append(entry)
            if not exists(dest):
                problems.append({"type":"broken_link",**entry}); continue
            if anchor.startswith("L") and anchor[1:].isdigit() and dest.is_file():
                count=len(read(dest).splitlines())
                if not 1<=int(anchor[1:])<=count:
                    problems.append({"type":"bad_source_line",**entry,"lines":count})
            elif sep and anchor and dest.suffix==".md":
                heads=re.findall(r"^#{1,6}\s+(.+)$",read(dest),re.M)
                if unquote(anchor) not in [slug(h) for h in heads]:
                    warnings.append({"type":"markdown_anchor_manual_review",**entry})
        for m in re.finditer(r"(?m)^("+BT+r"{3}|~{3})mermaid\s*\n([\s\S]*?)^\1\s*$",s):
            body=m[2]
            first=body.strip().splitlines()[0] if body.strip() else ""
            item={"file":rel,"line":s[:m.start()].count("\n")+1,"kind":first}
            diagrams.append(item)
            if not re.match(r"^(flowchart|graph|sequenceDiagram|stateDiagram-v2|classDiagram|erDiagram|gantt|mindmap|timeline)",first):
                problems.append({"type":"unrecognized_mermaid",**item})
            if re.search(r"^\s*end\s*\[",body,re.M):
                warnings.append({"type":"reserved_mermaid_id",**item})
    baseline=[]
    for p in source_files():
        data=p.read_bytes()
        baseline.append({"path":p.relative_to(ROOT).as_posix(),"bytes":len(data),
                         "lines":len(data.splitlines()),"sha256":hashlib.sha256(data).hexdigest()})
    snapshot=BASE/"evidence/source-inventory.json"
    if snapshot.exists():
        old={x["path"]:x["sha256"] for x in json.loads(snapshot.read_text(encoding="utf-8-sig"))["files"]}
        now={x["path"]:x["sha256"] for x in baseline}
        if old!=now: problems.append({"type":"source_baseline_changed"})
    original=Path(plan["path"])
    if original.exists() and sha(original)!=plan["sha256"]:
        problems.append({"type":"original_plan_changed"})
    result={
      "date":datetime.now(timezone(timedelta(hours=8))).isoformat(),
      "head":"b8f00ac5835d39ed681de31fca5c5d96a879414d",
      "pages":len(pages),"daily_pages":len(list((BASE/"daily").glob("Day[0-9][0-9].md"))),
      "local_links_checked":len(links),"mermaid_blocks":diagrams,
      "errors":problems,"warnings":warnings,
      "limits":["Static checks do not establish prose correctness or runtime feature completion.",
                "Mermaid checks identify basic structure; parser/render review is tracked separately.",
                "Source symbol and excerpt audit is a separate artifact.",
                "ASan/TSan/performance/soak were not rerun."]
    }
    if vault:
        root=Path(vault)
        absent=[p.relative_to(BASE).as_posix() for p in pages if not (root/p.relative_to(BASE)).is_file()]
        result["vault"]={"path":str(root),"missing_markdown":absent}
        if absent: result["errors"].append({"type":"vault_missing_files","files":absent})
    return result, baseline

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--write",action="store_true")
    ap.add_argument("--vault")
    args=ap.parse_args()
    result, baseline=check(args.vault)
    if args.write:
        (BASE/"evidence/source-inventory.json").write_text(json.dumps(
           {"head":result["head"],"files":baseline},ensure_ascii=False,indent=2),encoding="utf-8")
        (BASE/"evidence/verification.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k not in ("mermaid_blocks",)},ensure_ascii=False,indent=2))
    raise SystemExit(1 if result["errors"] else 0)
if __name__=="__main__": main()
