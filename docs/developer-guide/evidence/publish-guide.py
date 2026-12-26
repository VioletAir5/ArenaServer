"""Publish only this guide to its explicitly requested Obsidian folder."""
from pathlib import Path
import argparse, hashlib, json, os, re
from urllib.parse import quote, unquote
BASE=Path(__file__).resolve().parents[1]
ROOT=BASE.parents[1]
DEST=Path(r"C:\Users\wuzhitao\Documents\Obsidian Vault\ArenaServer\architecture\developer-guide")
VAULT=DEST.parents[1]
BT=chr(96)
def sha(data): return hashlib.sha256(data).hexdigest()
def inside(path,parent):
    try: path.relative_to(parent); return True
    except ValueError: return False
def transform(p,text):
    def convert(m):
        raw=m[2]; target=raw.strip("<>")
        if not target.startswith("../"): return m[0]
        path,sep,anchor=target.partition("#")
        real=Path(os.path.normpath(str(p.parent/unquote(path))))
        if inside(real,BASE): return m[0]
        if not inside(real,ROOT): raise ValueError("Unexpected external local link: "+target)
        relative=real.relative_to(ROOT).as_posix()
        uri="file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/"+quote(relative,safe="/")
        if sep: uri+="#"+anchor
        return "["+m[1]+"]("+uri+")"
    return re.sub(r"\[([^\]\n]*)\]\((<?[^)\n]+>?)\)",convert,text)
def files():
    for p in sorted(BASE.rglob("*")):
        if p.is_file() and not p.name.startswith("_") and p.name!="publish-manifest.json" and "__pycache__" not in p.parts:
            yield p
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--verify-only",action="store_true")
    args=ap.parse_args()
    records=[]; errors=[]
    for p in files():
        rel=p.relative_to(BASE); dst=DEST/rel
        source=p.read_bytes()
        expected=transform(p,source.decode("utf-8-sig")).encode("utf-8") if p.suffix==".md" else source
        if not args.verify_only:
            dst.parent.mkdir(parents=True,exist_ok=True); dst.write_bytes(expected)
        actual=dst.read_bytes() if dst.exists() else b""
        if actual!=expected: errors.append(str(rel))
        records.append({"path":rel.as_posix(),"source_sha256":sha(source),
                        "vault_sha256":sha(actual),"source_links_adapted":actual!=source})
    plan=json.loads((BASE/"evidence/plan-source-manifest.json").read_text(encoding="utf-8-sig"))
    for item in ("plan","diagnostics"):
        p=Path(plan[item]["path"])
        if sha(p.read_bytes())!=plan[item]["sha256"]: errors.append("original_"+item+"_changed")
    result={"destination":str(DEST),"files":records,"errors":errors,
            "internal_links":"Relative links retained; repository source links adapted to WSL file URLs.",
            "original_plan_and_diagnostics_unchanged":not any(x.startswith("original_") for x in errors)}
    if not args.verify_only:
        raw=json.dumps(result,ensure_ascii=False,indent=2).encode("utf-8")
        (BASE/"evidence/publish-manifest.json").write_bytes(raw)
        (DEST/"evidence/publish-manifest.json").write_bytes(raw)
        home=VAULT/"ArenaServer.md"
        text=home.read_text(encoding="utf-8-sig")
        link="[源码级开发者手册与64天工程教程](architecture/developer-guide/README.md)"
        if link not in text:
            home.write_text(text.rstrip()+"\n\n## 源码教材与独立开发\n\n- "+link+"\n",encoding="utf-8")
        additions=BASE/"evidence/tool-additions.json"
        if additions.exists():
            for item in json.loads(additions.read_text(encoding="utf-8-sig")):
                note=VAULT/"tool"/item["name"]
                existing=note.read_text(encoding="utf-8-sig")
                if item["heading"] not in existing:
                    note.write_text(existing.rstrip()+"\n\n"+item["text"].rstrip()+"\n",encoding="utf-8")
    print(json.dumps({"destination":str(DEST),"file_count":len(records),
                      "errors":errors,"verified_only":args.verify_only},ensure_ascii=False,indent=2))
    raise SystemExit(1 if errors else 0)
if __name__=="__main__":main()
