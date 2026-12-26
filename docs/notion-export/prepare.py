"""Prepare a lossless document copy for native Notion pages; never edit originals."""
from pathlib import Path
import re, json, hashlib, zipfile, os
from urllib.parse import unquote
BASE=Path.cwd()/'docs/developer-guide'
OUT=Path.cwd()/'docs/notion-export'
mapping=json.loads((OUT/'page-map.json').read_text(encoding='utf-8-sig'))
BT=chr(96)
def pathnorm(p): return Path(os.path.normpath(str(p)))
def linkify(text,current):
    def convert(m):
        label,target=m[1],m[2].strip('<>')
        if re.match(r'^(https?|mailto):',target): return m[0]
        if target.startswith('#'): return label
        if target.startswith('file:'):
            return BT+label+BT
        path,sep,anchor=target.partition('#')
        if re.match(r'^[a-zA-Z]+:',target): return m[0]
        real=pathnorm(current.parent/unquote(path))
        try: rel=real.relative_to(BASE).as_posix()
        except ValueError:
            try: rel=real.relative_to(BASE.parents[1]).as_posix()
            except ValueError: rel=path
            return BT+rel+((':'+anchor[1:]) if re.fullmatch(r'L\d+',anchor) else '')+BT
        if rel in mapping:
            return '['+label+']('+mapping[rel]['url'].split('?')[0]+')'
        return '['+label+'（本地原始文件）]('+mapping['__attachments']['url'].split('?')[0]+')'
    text=re.sub(r'\[([^\]\n]*)\]\((<?[^)\n]+>?)\)',convert,text)
    parts=re.split(r'(`[^`]*`|\[[^\]\n]*\]\([^)\n]+\))',text)
    for k in range(0,len(parts),2):
        parts[k]=re.sub(r'(?<![\w:/])(?:[\w\u4e00-\u9fff.-]+/)*[\w\u4e00-\u9fff.-]+\.md(?![\w])',lambda m:BT+m[0]+BT,parts[k])
    return ''.join(parts).replace('仓库AGENTS.md记录','仓库'+BT+'AGENTS.md'+BT+'记录')

def cells(line):
    raw=line.strip().strip('|'); out=[]; buf=[]; code=False; esc=False
    for c in raw:
        if esc: buf.append(c); esc=False; continue
        if c=='\\': buf.append(c); esc=True; continue
        if c==BT: code=not code; buf.append(c); continue
        if c=='|' and not code: out.append(''.join(buf).strip()); buf=[]
        else: buf.append(c)
    out.append(''.join(buf).strip())
    return out

def convert(p):
    src=p.read_text(encoding='utf-8-sig')
    lines=src.splitlines()
    if lines and lines[0].startswith('# '): lines=lines[1:]
    result=['<table-of-contents />','']
    i=0
    while i<len(lines):
        line=lines[i]
        fence=re.match(r'^\s*('+BT+r'{3,}|~{3,})(.*)$',line)
        if fence:
            mark=fence[1][0]; lang=fence[2].strip()
            lang={'cpp':'c++','hpp':'c++','text':'plain text','py':'python','proto':'protobuf'}.get(lang,lang)
            result.append(BT*3+lang); i+=1
            while i<len(lines) and not re.match(r'^\s*'+re.escape(mark)+r'{3,}\s*$',lines[i]):
                result.append(lines[i]);i+=1
            if i==len(lines): raise ValueError('Unclosed fence: '+str(p))
            result.append(BT*3);i+=1;continue
        if line.startswith('|') and i+1<len(lines) and re.match(r'^\|?\s*:?-{3,}',lines[i+1].strip()):
            table=[cells(line)];i+=2
            while i<len(lines) and lines[i].strip().startswith('|'):
                table.append(cells(lines[i]));i+=1
            columns=len(table[0])
            if any(len(row)!=columns for row in table): raise ValueError('Table column mismatch: '+str(p))
            result.append('<table header-row="true">')
            for row in table:
                result.append('\t<tr>')
                for cell in row: result.append('\t\t<td>'+linkify(cell,p)+'</td>')
                result.append('\t</tr>')
            result.append('</table>');continue
        if line.startswith('>'):
            quote=[]
            while i<len(lines) and lines[i].startswith('>'):
                quote.append(re.sub(r'^> ?', '', lines[i]));i+=1
            match=re.match(r'^\[!([A-Za-z]+)\](-?)\s*(.*)$',quote[0])
            if match:
                title=match[3] or match[1]
                body=[linkify(x,p) for x in quote[1:]]
                if match[2]:
                    result+=['<toggle>',title,'']+body+['</toggle>']
                else:
                    result+=['<callout icon="📘" color="blue_bg">','\t**'+title+'**']+['\t'+x for x in body if x.strip()]+['</callout>']
            else: result.append('> '+'<br>'.join(linkify(x,p) for x in quote if x.strip()))
            continue
        line=linkify(line,p)
        line=re.sub(r'\[\[([^\]|]+)(?:\|([^\]]+))?\]\]',lambda m:m[2] or m[1],line)
        result.append(line);i+=1
    text='\n'.join(result).strip()+'\n'
    if p.name=='README.md' and p.parent==BASE:
        intro=('<callout icon="📘" color="blue_bg">\n'
               '\t这是从本地已核验教材导入的Notion私人副本，章节与每日教程均可从下方直接打开。\n'
               '\t源码路径仍以本地ArenaServer仓库为定位依据；完整Markdown与原始日志的本地位置见“原始文件与离线备份”。\n'
               '</callout>\n\n')
        text=intro+text.replace('Obsidian阅读位置：','原Obsidian阅读位置：')
        text+='\n## Notion附加导航\n\n'
        text+='[事实索引与验证证据]('+mapping['__evidence_index']['url'].split('?')[0]+')\n\n'
        text+='[原始文件与离线备份]('+mapping['__attachments']['url'].split('?')[0]+')\n\n'
        text+='[已有ArenaServer 64天特训中心](../../developer-guide/README.md)\n'
    parent_blocks=json.loads((OUT/'parent-blocks.json').read_text(encoding='utf-8-sig'))
    rel=p.relative_to(BASE).as_posix()
    if rel in parent_blocks:
        text+='\n## 子页面目录\n\n'+'\n\n'.join(parent_blocks[rel])+'\n'
    return src,text

items=[]
for p in sorted(BASE.rglob('*.md')):
    rel=p.relative_to(BASE).as_posix(); src,converted=convert(p)
    target=OUT/'content'/rel
    target.parent.mkdir(parents=True,exist_ok=True);target.write_text(converted,encoding='utf-8')
    items.append({'path':rel,'page_id':mapping[rel]['id'],'url':mapping[rel]['url'],
                  'title':mapping[rel]['properties']['title'],'content':converted,
                  'source_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
                  'notion_markdown_sha256':hashlib.sha256(converted.encode()).hexdigest()})
(OUT/'payloads.json').write_text(json.dumps(items,ensure_ascii=False,indent=2),encoding='utf-8')
bundle=OUT/'ArenaServer-developer-guide-2026-10-25.zip'
with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for p in sorted(BASE.rglob('*')):
        if p.is_file() and '__pycache__' not in p.parts:
            z.write(p,arcname='developer-guide/'+p.relative_to(BASE).as_posix())
manifest={'pages':len(items),'daily':sum(x['path'].startswith('daily/Day') for x in items),
 'bundle':str(bundle),'bundle_bytes':bundle.stat().st_size,
 'bundle_sha256':hashlib.sha256(bundle.read_bytes()).hexdigest(),
 'items':[{k:v for k,v in x.items() if k!='content'} for x in items]}
(OUT/'prepared-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in manifest.items() if k!='items'},ensure_ascii=False,indent=2))
