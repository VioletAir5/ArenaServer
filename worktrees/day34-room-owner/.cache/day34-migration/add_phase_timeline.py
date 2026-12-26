from pathlib import Path
p=Path('tests/lobby/RoomMigrationProcessTest.py');s=p.read_text();pos=s.index('\nclass ReplayReader:')
s=s[:pos]+'''
class ObservedMigrationReply:
    """Test-only metadata: RPC decode completion, never an internal commit instant."""
    def __init__(self,value,observed_at_ns):
        self.value,self.observed_at_ns=value,observed_at_ns

    def __getattr__(self,name):
        return getattr(self.value,name)

'''+s[pos:]
s=s.replace("                return self.protocol.message(reply).FromString(payload)","                value=self.protocol.message(reply).FromString(payload)\n                return ObservedMigrationReply(value,time.monotonic_ns()) if reply == 'arena.lobby.MigrationReply' else value")
s=s.replace("        return dict(room=value.room_id,incarnation=str(value.incarnation),migration=value.migration_id,", "        return dict(observed_at_ns=value.observed_at_ns,\n            timestamp_semantics='observer RPC decode completion; not internal WAL commit time',\n            room=value.room_id,incarnation=str(value.incarnation),migration=value.migration_id,")
p.write_text(s)
p=Path('tests/lobby/RoomMigrationFaultTest.py');s=p.read_text().replace('import traceback\n','import traceback\nfrom xml.sax.saxutils import escape\nimport xml.etree.ElementTree as ET\n')
pos=s.index('\nclass SyncGate:')
s=s[:pos]+'''
PHASE_LABELS={0:'无迁移',1:'准备',2:'冻结中',3:'已冻结',4:'已转移',5:'已提交',6:'已中止'}
VICTIM_LABELS={'source':'源 Room','target':'目标 Room','coordinator':'Lobby'}


def write_phase_timeline(report,path):
    """Render actual observer samples; unsampled transitions are never interpolated."""
    cases=report.get('phase_crash',{}).get('cases',[])
    indexed={(case['phase'],case['victim']):case for case in cases}
    rows=[]
    svg=['<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="910" viewBox="0 0 1400 910">',
         '<rect width="1400" height="910" fill="#101827"/>',
         '<g font-family="Microsoft YaHei,Noto Sans CJK SC,sans-serif" fill="#e5edf7">',
         '<text x="24" y="36" font-size="23">Room 迁移故障阶段时序（真实观测）</text>',
         '<text x="24" y="64" font-size="13">时间戳为 RPC 解码完成；阶段点不代表内部 WAL 提交瞬间，未采样中间阶段不补画。</text>']
    left,width=390,960
    for second in range(11):
        x=left+width*second/10
        svg.append(f'<line x1="{x}" y1="94" x2="{x}" y2="848" stroke="#334155"/>')
        svg.append(f'<text x="{x}" y="88" font-size="12" text-anchor="middle">{second}s</text>')
    for index,(phase,victim) in enumerate((p,v) for p in ('PREPARING','FROZEN','TRANSFERRED','COMMITTED')
                                        for v in ('source','target','coordinator')):
        case=indexed.get((phase,victim))
        y=120+index*61
        label=f'{phase} / {VICTIM_LABELS[victim]}'
        svg.append(f'<text x="24" y="{y}" font-size="15">{escape(label)}</text>')
        row=dict(requested_phase=phase,victim=victim,executed=case is not None,observations=[])
        if case is None:
            svg.append(f'<text x="24" y="{y+21}" font-size="12" fill="#94a3b8">未执行</text>')
        else:
            killed=case.get('kill_started_at_ns')
            recovered=case.get('recovered_at_ns')
            observations=case.get('observations',[])
            # Keep all samples in JSON, and one point per actual phase transition in SVG.
            row.update(kill_started_at_ns=killed,kill_joined_at_ns=case.get('kill_joined_at_ns'),
                recovered_at_ns=recovered,recovery_ms=case.get('recovery_ms'),
                recovery_phase=case.get('recovered',{}).get('phase'),passed=case.get('passed',False),
                observations=observations)
            pre=[];last=None
            for observation in observations:
                observed=observation['observed_at_ns'];actual=observation['phase']
                if actual == last: continue
                last=actual
                if killed is None or observed < killed:
                    pre.append(PHASE_LABELS[actual]);continue
                delta=(observed-killed)/1e6
                if delta <= 10000:
                    x=left+width*delta/10000
                    svg.append(f'<circle cx="{x:.2f}" cy="{y}" r="4" fill="#60a5fa"><title>{escape(PHASE_LABELS[actual])} {delta:.2f} ms（观测）</title></circle>')
            before=' → '.join(pre) or '无崩溃前阶段样本'
            svg.append(f'<text x="24" y="{y+21}" font-size="11" fill="#94a3b8">{escape(before)}</text>')
            if killed is not None:
                svg.append(f'<path d="M{left-4},{y-6}l8,12m0,-12l-8,12" stroke="#fb7185" stroke-width="2"/>')
            if recovered is not None and killed is not None:
                measured=(recovered-killed)/1e6
                x=left+width*min(measured,10000)/10000
                phase_label=PHASE_LABELS.get(row['recovery_phase'],'未知')
                svg.append(f'<line x1="{left}" y1="{y}" x2="{x:.2f}" y2="{y}" stroke="#34d399" stroke-width="2"/>')
                svg.append(f'<circle cx="{x:.2f}" cy="{y}" r="5" fill="#34d399"/>')
                svg.append(f'<text x="{left+8}" y="{y+22}" font-size="12">恢复 {measured:.2f} ms；阶段 {escape(phase_label)}</text>')
        rows.append(row)
    svg.extend(['<text x="24" y="884" font-size="13">× SIGKILL　蓝点：采样到的阶段变化　绿点：首次超过崩溃前锚点的已提交 tick；恢复硬上限 10 秒。</text>','</g></svg>'])
    svg_path=path.with_suffix('.phases.svg');json_path=path.with_suffix('.phases.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    svg_path.write_text(''.join(svg),encoding='utf-8')
    json_path.write_text(json.dumps(dict(timestamp_semantics='observer RPC decode completion; not internal commit instant',
        time_axis='milliseconds since SIGKILL started',recovery_limit_ms=10000,rows=rows),ensure_ascii=False,indent=2)+'\\n',encoding='utf-8')
    return dict(svg=str(svg_path),json=str(json_path),planned_rows=12,executed_rows=len(cases),
        timestamp_semantics='observer RPC decode completion; not internal commit instant')


def timeline_self_test():
    import tempfile
    cases=[]
    for index,(phase,victim) in enumerate((p,v) for p in ('PREPARING','FROZEN','TRANSFERRED','COMMITTED')
                                        for v in ('source','target','coordinator')):
        killed=1_000_000_000+index*20_000_000_000
        cases.append(dict(phase=phase,victim=victim,passed=True,kill_started_at_ns=killed,
            kill_joined_at_ns=killed+1_000_000,recovered_at_ns=killed+125_000_000,recovery_ms=125,
            recovered=dict(phase=5),observations=[dict(phase=1,observed_at_ns=killed-1_000_000),
                dict(phase=5,observed_at_ns=killed+120_000_000)]))
    with tempfile.TemporaryDirectory(prefix='phase-timeline-unit-') as folder:
        path=Path(folder)/'synthetic-unit-report.json'
        artifacts=write_phase_timeline(dict(phase_crash=dict(cases=cases)),path)
        tree=ET.parse(artifacts['svg']);data=json.loads(Path(artifacts['json']).read_text())
        text=''.join(tree.getroot().itertext())
        check(len(data['rows']) == 12 and text.count('恢复 125.00 ms') == 12 and '10s' in text,
            'synthetic phase timeline row/numeric labels')
        check(all([p['phase'] for p in row['observations']] == [1,5] for row in data['rows']),
            'phase timeline invented unsampled intermediate phases')
    return dict(timeline_unit_rows=12,timeline_fixture='synthetic unit only',timeline_business_processes_started=0)

'''+s[pos:]
s=s.replace("        case = dict(phase=phase,victim=victim,passed=False,room=row['room'])", "        case = dict(phase=phase,victim=victim,passed=False,room=row['room'],\n            observations=row['phase_observations'])")
s=s.replace("        self.call('room.migration.start',request,'arena.lobby.MigrationReply')\n        if phase", "        prepared=self.call('room.migration.start',request,'arena.lobby.MigrationReply')\n        row['phase_observations'].append(self.view(prepared))\n        if phase")
s=s.replace("        killed = time.monotonic()\n        self.children[role].stop(crash=True)", "        killed = time.monotonic()\n        case['kill_started_at_ns']=time.monotonic_ns()\n        self.children[role].stop(crash=True)\n        case['kill_joined_at_ns']=time.monotonic_ns()")
s=s.replace("                current = self.status(row['room'],int(row['incarnation']))\n                if current.phase", "                current = self.status(row['room'],int(row['incarnation']))\n                row['phase_observations'].append(self.view(current))\n                if current.phase")
s=s.replace("        case.update(recovery_ms=(time.monotonic()-killed)*1000,recovered=self.view(current),", "        case['recovered_at_ns']=time.monotonic_ns()\n        case.update(recovery_ms=(time.monotonic()-killed)*1000,recovered=self.view(current),")
s=s.replace("print(json.dumps(dict(**checker_self_test(),phase_selector_checks=2)))", "print(json.dumps(dict(**checker_self_test(),**timeline_self_test(),phase_selector_checks=2)))")
s=s.replace("        args.report.parent.mkdir(parents=True,exist_ok=True)\n        args.report.write_text", "        report['phase_timeline_artifacts']=write_phase_timeline(report,args.report)\n        args.report.parent.mkdir(parents=True,exist_ok=True)\n        args.report.write_text")
p.write_text(s)
