#!/usr/bin/env python3
"""Read-only source/Markdown audit; writes only this evidence directory's audit outputs.

Run from any directory with Python 3.10+: python -B audit-snippets.py [--require-days64].
A token-equivalent snippet is source evidence, not a proof of its accompanying explanation.
Mermaid checks are static; this script does not render or claim a full grammar parse.
"""
from __future__ import annotations
import argparse
import collections
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys

BASE = Path(__file__).resolve().parent
GUIDE = BASE.parent
ROOT = GUIDE.parent.parent
EXCLUDED = {"审查结果.md"}
SOURCE_SUFFIXES = {".h", ".hpp", ".cpp", ".cc", ".c", ".cxx", ".proto", ".py", ".cmake"}
TOKEN = re.compile(r"//[^\n]*|/\*[\s\S]*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[A-Za-z_$][\w$]*|[0-9]+(?:[A-Za-z0-9_.]*)|::|->\*|->|==|!=|<=|>=|&&|\|\||<<|>>|\+\+|--|\+=|-=|\.\.\.|[^\s]", re.UNICODE)
LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
PATH = re.compile(r"(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z0-9_.-]+\.(?:cpp|hpp|h|cc|cxx|c|py|proto|cmake|md)|CMakeLists\.txt")
QUALIFIED = re.compile(r"(?<![A-Za-z0-9_.])([A-Za-z_][A-Za-z0-9_]*)::([A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*)")
HISTORICAL_NAMES = {"SessionManager", "MessageRouter", "IConnection", "ConnectionRuntime", "Fiber", "IOManager", "RequestContext"}
HISTORICAL_CUE = re.compile(r"旧|历史|未|没有|不存在|待实现|规划|计划|目标|移除|删除|重构|替换|v0\.2|不能|不是|不再|尚|候选|教学|建议|改成|对比|对照")
SKIP_QUALIFIED_ROOT = {"std", "boost", "service", "arena", "google", "detail", "protocol", "http", "asio", "beast", "websocket", "wire", "domain", "net", "testing", "spdlog"}


def rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def tokenize(text: str, suffix: str = ""):
    """Conservative lexical comparison; removes comments/spacing, keeps literal spelling.
    No preprocessor expansion, type checking or C++ parse is attempted.
    """
    if suffix in {".py", ".cmake"}:
        # Source snippets used here have no multiline Python strings or quoted '#'.
        # Keep quoted '#' intact; erase only full-line comments.
        text = re.sub(r"(?m)^[ \t]*#[^\n]*", lambda m: " " * len(m.group()), text)
    tokens, offsets = [], []
    for match in TOKEN.finditer(text):
        value = match.group()
        if value.startswith(("//", "/*")):
            continue
        tokens.append(value)
        offsets.append(match.start())
    return tokens, offsets


def find_tokens(needle, haystack):
    if not needle:
        return []
    first = needle[0]
    n = len(needle)
    return [i for i, value in enumerate(haystack) if value == first and haystack[i:i+n] == needle]


def source_inventory():
    paths = []
    for directory in [ROOT / x for x in ("shared", "domain", "services", "tests", "tools")]:
        if directory.exists():
            for path in directory.rglob("*"):
                if path.is_file() and (path.suffix in SOURCE_SUFFIXES or path.name in {"README.md", "CMakeLists.txt"}):
                    paths.append(path)
    for path in (ROOT / "CMakeLists.txt", ROOT / "CMakePresets.json"):
        if path.exists():
            paths.append(path)
    return sorted(set(paths), key=str)


def expected_languages(path: Path):
    if path.name == "CMakeLists.txt" or path.suffix == ".cmake":
        return {"cmake"}
    return {
        ".cpp": {"cpp", "c++", "cxx"}, ".hpp": {"cpp", "c++", "cxx"},
        ".h": {"cpp", "c++", "cxx", "c"}, ".c": {"c"},
        ".py": {"python", "py"}, ".proto": {"proto", "protobuf"},
        ".md": {"text", "markdown", "md"}, ".json": {"json"},
    }.get(path.suffix, set())


def extract_fences(doc: Path, lines, findings):
    blocks, opened = [], None
    for index, line in enumerate(lines):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if not marker:
            continue
        fence, info = marker.groups()
        if opened is None:
            opened = {"char": fence[0], "length": len(fence), "language": info.strip().split()[0] if info.strip() else "", "start": index + 1}
        elif fence[0] == opened["char"] and len(fence) >= opened["length"] and not info.strip():
            opened["end"] = index + 1
            opened["code"] = "\n".join(lines[opened["start"]:index])
            blocks.append(opened)
            opened = None
    if opened is not None:
        findings.append({"severity": "error", "kind": "unclosed_fence", "file": rel(doc), "line": opened["start"]})
    return blocks


def mermaid_static(code: str):
    lines = [line.strip() for line in code.splitlines() if line.strip() and not line.lstrip().startswith("%%")]
    issues = []
    if not lines:
        return ["empty diagram"]
    header = lines[0].split()[0]
    allowed = {"flowchart", "graph", "sequenceDiagram", "stateDiagram-v2", "classDiagram", "erDiagram", "gantt", "journey", "pie", "mindmap", "timeline", "gitGraph", "quadrantChart", "requirementDiagram"}
    if header not in allowed:
        issues.append("unknown diagram header: " + header)
    if header in {"flowchart", "graph"} and not re.match(r"^(?:flowchart|graph)\s+(?:TB|TD|BT|LR|RL)(?:\s|$)", lines[0]):
        issues.append("flowchart direction not recognized")
    # Check delimiters outside quoted node labels; excludes '<' and '>' used in arrows.
    stack, quote, escaped = [], None, False
    pairs = {"[": "]", "(": ")", "{": "}"}
    for ch in code:
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch == '"':
            quote = ch
        elif ch in pairs:
            stack.append(pairs[ch])
        elif ch in "])}":
            if not stack or stack.pop() != ch:
                issues.append("unbalanced node/state delimiter")
                break
    if stack:
        issues.append("unclosed node/state delimiter")
    if quote:
        issues.append("unclosed double-quoted label")
    if header == "sequenceDiagram":
        scopes = []
        for line in lines[1:]:
            token = line.split()[0]
            if token in {"alt", "opt", "loop", "par", "critical", "rect", "break"}:
                scopes.append(token)
            elif token == "end":
                if not scopes:
                    issues.append("sequence end without opening block")
                else:
                    scopes.pop()
            elif token in {"else", "and", "option"} and not scopes:
                issues.append("sequence branch outside block")
        if scopes:
            issues.append("unclosed sequence block: " + ",".join(scopes))
    if header in {"flowchart", "graph"}:
        count = 0
        for line in lines[1:]:
            if line.startswith("subgraph "):
                count += 1
            elif line == "end":
                count -= 1
                if count < 0:
                    issues.append("subgraph end without opening")
        if count > 0:
            issues.append("unclosed subgraph")
    return list(dict.fromkeys(issues))


def self_check():
    """Negative fixtures ensure a clean report is not caused by disabled checks."""
    checked = []
    errors = []
    extract_fences(Path("synthetic.md"), ["```cpp", "x();"], errors)
    assert any(item["kind"] == "unclosed_fence" for item in errors)
    checked.append("unclosed code fence is detected")
    assert mermaid_static("flowchart TD\nA[bad")
    checked.append("unclosed Mermaid node delimiter is detected")
    assert mermaid_static("sequenceDiagram\nalt open\nA->>B: x")
    checked.append("missing sequence end is detected")
    assert not mermaid_static("sequenceDiagram\nalt a\nA->>B: x\nelse b\nB-->>A: y\nend")
    checked.append("balanced sequence alternatives are accepted")
    source = "# comment\n\nvalue = 1\n"
    words, offsets = tokenize(source, ".py")
    assert words[0] == "value" and source.count("\n", 0, offsets[0]) + 1 == 3
    checked.append("Python comment normalization preserves real source line offsets")
    assert tokenize('send("a b");')[0] != tokenize('send("ab");')[0]
    checked.append("whitespace inside string literals is not erased")
    assert find_tokens(["* allocation is performed.", "*/"], ["/* start", "* allocation is performed.", "*/"]) == [1]
    checked.append("clipped comment excerpt can match real contiguous lines")
    return checked


def main():
    self_tests = self_check()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-days64", action="store_true")
    args = parser.parse_args()
    findings, snippets, diagrams, links, symbols, history = [], [], [], [], [], []
    paths = source_inventory()
    texts = {p: p.read_text(encoding="utf-8-sig", errors="replace") for p in paths}
    token_cache = {}
    symbol_cache = {}
    by_name = collections.defaultdict(list)
    declared_classes = collections.defaultdict(list)
    for p, text in texts.items():
        by_name[p.name].append(p)
        for name in re.findall(r"\b(?:class|struct|enum(?:\s+(?:class|struct))?)\s+([A-Za-z_][A-Za-z0-9_:]*)|\busing\s+([A-Za-z_][A-Za-z0-9_]*)\s*=", text):
            for value in name:
                if value:
                    declared_classes[value.split("::")[-1]].append(p)
    docs = sorted((p for p in GUIDE.rglob("*.md") if p.name not in EXCLUDED), key=str)
    doc_hashes = {}
    for doc in docs:
        text = doc.read_text(encoding="utf-8-sig")
        lines = text.splitlines()
        doc_hashes[rel(doc)] = hashlib.sha256(text.encode()).hexdigest()
        blocks = extract_fences(doc, lines, findings)
        fenced_lines = set()
        for block in blocks:
            fenced_lines.update(range(block["start"], block["end"] + 1))
            language = block["language"].lower()
            if language == "mermaid":
                issues = mermaid_static(block["code"])
                diagrams.append({"file": rel(doc), "line": block["start"], "mode": "static_not_parsed_or_rendered", "status": "obvious_issue" if issues else "no_obvious_issue_in_static_checks", "issues": issues})
                for issue in issues:
                    findings.append({"severity": "error", "kind": "mermaid_static", "file": rel(doc), "line": block["start"], "message": issue})
                continue
            context = "\n".join(lines[max(0, block["start"] - 6):block["start"] - 1])
            actual = "实际源码节选" in context
            if not actual:
                continue
            entry = {"file": rel(doc), "line": block["start"], "language": language, "declared_sources": [], "status": "unresolved"}
            heading = context[context.rfind("实际源码节选"):]
            declarations = LINK.findall(heading)
            declarations.extend(PATH.findall(heading + "\n" + "\n".join(block["code"].splitlines()[:3])))
            candidates = []
            for item in declarations:
                raw = item.strip("`<>").split("#")[0]
                if raw.startswith(("http:", "https:")):
                    continue
                found = []
                if "/" in raw or "\\" in raw:
                    raw = raw.replace("\\", "/")
                    base = doc.parent if raw.startswith(".") else ROOT
                    candidate = Path(os.path.abspath(base / raw))
                    if candidate.exists():
                        found = [candidate]
                else:
                    found = by_name.get(raw, [])
                for p in found:
                    if p not in candidates:
                        candidates.append(p)
            entry["declared_sources"] = [rel(p) for p in candidates]
            if not candidates:
                # Unattributed main-chapter excerpts may be resolved by unique lexical match.
                candidates = list(texts)
                entry["source_inferred"] = True
            matches = []
            for p in candidates:
                source = texts.get(p)
                if source is None:
                    source = p.read_text(encoding="utf-8-sig", errors="replace")
                # Prefer real lines: preserves clipped-comment excerpts and their anchors.
                source_lines = [line.strip() for line in source.splitlines()]
                snippet_lines = [line.strip() for line in block["code"].splitlines()]
                raw_positions = find_tokens(snippet_lines, source_lines)
                if raw_positions:
                    for position in raw_positions:
                        matches.append({"source": rel(p), "start_line": position + 1, "end_line": position + len(snippet_lines), "comparison": "contiguous_lines_ignoring_indentation"})
                    continue
                if p not in token_cache:
                    token_cache[p] = tokenize(source, p.suffix)
                haystack, offsets = token_cache[p]
                needle, _ = tokenize(block["code"], p.suffix)
                for position in find_tokens(needle, haystack):
                    start_line = source.count("\n", 0, offsets[position]) + 1
                    end_line = source.count("\n", 0, offsets[position + len(needle) - 1]) + 1
                    matches.append({"source": rel(p), "start_line": start_line, "end_line": end_line, "comparison": "tokens_ignoring_comments_and_whitespace"})
            entry["matches"] = matches
            if matches:
                entry["status"] = "source_tokens_match"
                line_match = re.search(r"第\s*(\d+)\s*行", heading)
                if line_match:
                    claimed = int(line_match.group(1))
                    entry["claimed_start_line"] = claimed
                    entry["line_claim_mode"] = "near" if "附近" in heading else "start"
                    exact = any(m["start_line"] == claimed for m in matches)
                    nearby = any(abs(m["start_line"] - claimed) <= 3 for m in matches)
                    if not exact and not (entry["line_claim_mode"] == "near" and nearby):
                        findings.append({"severity": "warning", "kind": "snippet_line_claim", "file": rel(doc), "line": block["start"], "claimed": claimed, "actual_starts": sorted({m["start_line"] for m in matches})})
                for p in candidates:
                    if any(m["source"] == rel(p) for m in matches):
                        expected = expected_languages(p)
                        if expected and language not in expected:
                            findings.append({"severity": "warning", "kind": "source_fence_language", "file": rel(doc), "line": block["start"], "source": rel(p), "actual_language": language, "expected": sorted(expected)})
                        break
            else:
                entry["status"] = "source_tokens_mismatch"
                findings.append({"severity": "error", "kind": "source_snippet_mismatch", "file": rel(doc), "line": block["start"], "declared_sources": entry["declared_sources"], "first_lines": block["code"].splitlines()[:4]})
            snippets.append(entry)
        # Verify all source links and one-based anchors independently of snippets.
        for line_no, line in enumerate(lines, 1):
            if line_no in fenced_lines:
                continue
            for target in LINK.findall(line):
                raw, _, fragment = target.partition("#")
                if raw.startswith(("http:", "https:", "obsidian:")) or not raw:
                    continue
                p = Path(os.path.abspath(doc.parent / raw.strip("<>")))
                if p == ROOT or ROOT not in p.parents:
                    continue
                source_link = "/developer-guide/" not in p.as_posix()
                if not source_link:
                    continue
                record = {"file": rel(doc), "line": line_no, "target": target, "exists": p.exists()}
                links.append(record)
                if not p.exists():
                    findings.append({"severity": "error", "kind": "missing_source_link", **record})
                elif re.fullmatch(r"L\d+", fragment):
                    number = int(fragment[1:])
                    line_count = len(p.read_text(encoding="utf-8-sig", errors="replace").splitlines())
                    if not 1 <= number <= line_count:
                        findings.append({"severity": "error", "kind": "source_anchor_range", **record, "line_count": line_count})
            for name in HISTORICAL_NAMES:
                if re.search(r"\b" + name + r"\b", line):
                    context = "\n".join(lines[max(0, line_no - 2):min(len(lines), line_no + 1)])
                    exists = name in declared_classes
                    clear = bool(HISTORICAL_CUE.search(context))
                    history.append({"file": rel(doc), "line": line_no, "name": name, "declared_in_current_sources": exists, "historical_or_planned_cue": clear, "text": line.strip()})
                    if not exists and not clear:
                        findings.append({"severity": "warning", "kind": "historical_name_needs_context", "file": rel(doc), "line": line_no, "name": name, "text": line.strip()})
            for match in QUALIFIED.finditer(line):
                first, tail = match.groups()
                if first in SKIP_QUALIFIED_ROOT:
                    continue
                if first in {"shared_future", "future"}:
                    symbols.append({"file": rel(doc), "line": line_no, "symbol": first + "::" + tail, "status": "external_standard_library_reference", "evidence": ["C++ standard-library future/shared_future API; not a project class assertion"]})
                    continue
                context = "\n".join(lines[max(0, line_no - 2):min(len(lines), line_no + 1)])
                potential = declared_classes.get(first, [])
                member = tail.split("::")[-1]
                literal = first + "::" + tail
                if literal not in symbol_cache:
                    direct = [p for p, s in texts.items() if literal in s]
                    containing = [p for p in potential if re.search(r"\b" + re.escape(member) + r"\b", texts[p])]
                    if "::" in tail:
                        nested_name = tail.split("::")[-2]
                        nested_scope = first + "::" + "::".join(tail.split("::")[:-1])
                        containing += [p for p in declared_classes.get(nested_name, []) if nested_scope in texts[p] and re.search(r"\b" + re.escape(member) + r"\b", texts[p])]
                    symbol_cache[literal] = (direct, containing)
                direct, containing = symbol_cache[literal]
                evidence = direct or containing
                status = "qualified_spelling_found" if direct else "class_and_member_spelling_found" if containing else "planned_or_historical" if HISTORICAL_CUE.search(context) else "unresolved_manual_review"
                symbols.append({"file": rel(doc), "line": line_no, "symbol": literal, "status": status, "evidence": [rel(p) for p in evidence[:8]]})
                if status == "unresolved_manual_review":
                    findings.append({"severity": "warning", "kind": "qualified_symbol_unresolved", "file": rel(doc), "line": line_no, "symbol": literal})
    days = sorted(int(p.stem[3:]) for p in docs if p.parent == GUIDE / "daily" and re.fullmatch(r"Day\d+", p.stem))
    missing_days = sorted(set(range(1, 65)) - set(days))
    if missing_days:
        findings.append({"severity": "error" if args.require_days64 else "info", "kind": "daily_not_final", "missing_days": missing_days})
    changed_documents = []
    for doc in docs:
        current = hashlib.sha256(doc.read_text(encoding="utf-8-sig").encode()).hexdigest()
        if current != doc_hashes[rel(doc)]:
            changed_documents.append(rel(doc))
    if changed_documents:
        findings.append({"severity": "error" if args.require_days64 else "info", "kind": "documents_changed_during_scan", "files": changed_documents})
    counts = collections.Counter(item["kind"] for item in findings)
    by_severity = collections.Counter(item["severity"] for item in findings)
    result = {
        "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds"),
        "checker_self_tests": self_tests,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "manual_name_confirmations": [
            {"symbol": "Worker::addConnection", "source": "services/gateway/src/net/TcpServer.cpp", "class_line": 51, "member_line": 71, "disposition": "Real nested TcpServer::Worker; shorthand is not a missing class."},
            {"symbol": "Worker::removeClosedConnections", "source": "services/gateway/src/net/TcpServer.cpp", "class_line": 51, "member_line": 193, "disposition": "Real nested TcpServer::Worker; owner deferred cleanup confirmed."},
            {"symbol": "Mailbox::post", "source": "services/gateway/src/net/ConnectionHost.cpp", "class_line": 17, "member_line": 28, "disposition": "Real nested ConnectionHost::Mailbox; independent synchronized completion admission."},
            {"symbol": "shared_future::get", "disposition": "External standard-library reading requirement, not a claim that the repository declares shared_future."}
        ],
        "scope": "Current repository docs/developer-guide Markdown; excludes this report to avoid self-audit recursion.",
        "mode": "read-only source/token/anchor/fence/static-Mermaid checks plus name-evidence triage; no compilation or runtime tests",
        "limitations": ["Token-equivalence does not prove explanation, ownership, concurrency or historical claims.", "Symbol spelling evidence is not an AST/type-resolution proof.", "Mermaid parser was not available in bundled Node modules; only obvious delimiter/header/block errors checked; not rendered.", "Only actual-source-labelled fenced excerpts are automatically compared; teaching/pseudocode remains labelled design material.", "CMake/Python snippet lexical comparisons omit full-line comments; C++ comparisons omit comments and whitespace only."],
        "summary": {"documents": len(docs), "daily": len(days), "missing_days": missing_days, "source_snippets": len(snippets), "source_links": len(links), "mermaid_diagrams": len(diagrams), "qualified_symbol_mentions": len(symbols), "findings_by_kind": dict(counts), "findings_by_severity": dict(by_severity)},
        "document_sha256": doc_hashes,
        "source_sha256": {rel(p): hashlib.sha256(s.encode()).hexdigest() for p, s in texts.items()},
        "findings": findings, "snippets": snippets, "diagrams": diagrams, "source_links": links, "qualified_symbols": symbols, "historical_names": history,
    }
    (BASE / "audit-snippets.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = ["# 源码节选与语法静态审查", "", f"运行时间：{result['generated_at']}（Asia/Shanghai）。", "", "## 审查边界", "", "这是对当前文件的实际脚本运行结果，不是对教材语义质量的自动证明。它检查已标注实际源码的片段、链接/行锚、围栏、Mermaid明显语法和名称证据；不替代所有权/状态机/历史演进的人工逐函数复核。", "", "Mermaid仅做静态检查，**未使用完整parser，未渲染**。已验证bundled Node的mermaid模块不可用，未安装额外依赖。", "", "## 当前结果", "", f"扫描 {len(docs)} 个Markdown，当前 {len(days)} 个Day；匹配 {len(snippets)} 个实际源码节选，检查 {len(links)} 个源码链接与 {len(diagrams)} 个Mermaid图。该数量只描述审查范围，不代表教学深度。", "", f"error={by_severity['error']}，warning={by_severity['warning']}，info={by_severity['info']}。逐项原始结果和文件hash见 [audit-snippets.json](audit-snippets.json)。", ""]
    if missing_days:
        report += ["本轮为阶段性审查；尚未落盘：" + "、".join(f"Day{x:02d}" for x in missing_days) + "。全部64天生成后须重新运行 `--require-days64`，不能把此轮当最终验收。", ""]
    report += ["## 需要作者处理或确认的条目", ""]
    for item in findings:
        if item["severity"] == "info":
            continue
        location = item.get("file", "") + (":" + str(item["line"]) if "line" in item else "")
        report.append(f"- **{item['severity']} / {item['kind']}** `{location}`：" + json.dumps({k: v for k, v in item.items() if k not in {"severity", "kind", "file", "line"}}, ensure_ascii=False))
    if not [x for x in findings if x["severity"] != "info"]:
        report.append("本轮规则未发现需要处理的结构/词法条目；这不等于所有语义均已证明。")
    report += ["", "## 人工复核记录与剩余限制", "", "已逐函数复核主章节03/04/05/06/10，并只读交叉核对02/07/08/09/12/13/14：TCP逻辑关闭与注销回收、Asio强缓冲/弱连接、WS handler强保活、Host owner Mailbox和drain、PacketCodec终态、generation、Session三元组与缺失RPC/分房/生产密码入口已分别核对。", "", "名称复核：Worker::addConnection与removeClosedConnections为TcpServer.cpp第51行所声明嵌套TcpServer::Worker的真实方法（第71/193行）；Mailbox::post为ConnectionHost.cpp第17/28行的真实嵌套类型/方法；shared_future::get分流为标准库阅读引用，并保留记录而非当项目类型。详见JSON manual_name_confirmations。", "", "此前发送作者的修订包括02独立测试target、12连接ID分配时机、Host与Transport暂停职责、WS/base owner及关闭分支；应以最终章节是否完成修订为准，不以本段记录作为已修复证据。历史名称出现自动依据邻近否定/规划提示分流，仍不能自动证明某次Git提交完成过某功能。", "", "源码token匹配只消除错引、格式差异和行号漂移，不能验证该节选足以支撑上下文结论；计划日状态、外部文献和未运行测试必须由各自证据审查。此脚本不改作者章节，也不执行性能/负载/调试工具。", "", "复现命令（仓库根目录）：", "", "```bash", "python3 -B docs/developer-guide/evidence/audit-snippets.py --require-days64", "```", ""]
    (BASE / "审查结果.md").write_text("\n".join(report), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False))
    return 1 if by_severity["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
