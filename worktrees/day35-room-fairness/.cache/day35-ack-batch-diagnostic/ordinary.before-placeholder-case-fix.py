#!/usr/bin/env python3
"""Isolated Debug ACK diagnostic validation. Prepare is metadata only; execute requires Root grant."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,re,shlex,signal,subprocess,time,traceback
import xml.etree.ElementTree as ET
C=Path(__file__).resolve().parent;ROOT=C.parent.parent;COMMIT='4d47b622a4c196221d6cfcce172e9095d4a0d26c'
ORIGINS=ROOT/'.cache/day35-ack-batch-diagnostic-build-preparation/compile-link-origins.json'
ORIGINS_SHA='e04e637c9e2ce7721340a10f2a8a89b81f9e21c3d4a046a80a24b15831c4c754'
QA=C/'qa-test-manifest.json';HEADER=C/'AckBatchCounts.private.h'
HEADER_SHA='2ed1b0a0fbe835a1997887b26dbd942f1c9b9a2ebd537bf77da08c4c41c7953d'
TEST_SHA='1b58b6dcd62da4d3a605c0455bdc377def86be9d9573a3dae4cec889141edf3b'
def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()
def save(p,v):p.write_text(json.dumps(v,indent=2)+'\n')
def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT,text=True).strip()
def resources():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'threads':len(list(Path('/proc/self/task').iterdir()))}
def identity(pid):
    try:
        s=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
        return {'pid':int(pid),'starttoken':int(s[19]),'pgid':int(s[2])}
    except (OSError,ValueError,IndexError):return None
def members(pgid):return [x for p in Path('/proc').iterdir() if p.name.isdecimal() for x in [identity(p.name)] if x and x['pgid']==pgid]
def dependencies(d,cwd):
    s=Path(d).read_text().replace(chr(92)+chr(10),' ')
    return sorted({str((Path(cwd)/x).resolve()) for x in shlex.split(s.partition(':')[2])})
def expand(argv,out,derived):
    result=[]
    for token in argv:
        token=token.replace('<OUT>',str(out))
        for label,path in derived.items():token=token.replace('<DIAG_'+label.upper()+'_CPP>',path)
        assert '<OUT>' not in token and '<DIAG_' not in token
        result.append(token)
    return result
def output(argv):return Path(argv[argv.index('-o')+1])
def ar_members(p):
    b=Path(p).read_bytes();assert b.startswith(b'!<arch>\n');pos=8;longs=b'';result={}
    while pos<len(b):
        h=b[pos:pos+60];assert len(h)==60 and h[58:60]==b'`\n';n=int(h[48:58]);name=h[:16].decode().strip();value=b[pos+60:pos+60+n];assert len(value)==n;pos+=60+n+(n&1)
        if name=='//':longs=value;continue
        if name in ['/','/SYM64/']:continue
        if name.startswith('/') and name[1:].isdigit():
            at=int(name[1:]);name=longs[at:longs.index(b'\n',at)].decode().rstrip('/')
        else:name=name.rstrip('/')
        assert name not in result;result[name]=hashlib.sha256(value).hexdigest()
    assert pos==len(b);return result

def prepare():
    assert git('rev-parse','HEAD')==COMMIT and not git('status','--porcelain','--untracked-files=no')
    assert sha(ORIGINS)==ORIGINS_SHA and sha(HEADER)==HEADER_SHA and sha(C/'AckBatchCountsTest.cpp')==TEST_SHA
    origins=json.loads(ORIGINS.read_text());d=origins['debug'];qa=json.loads(QA.read_text());review=json.loads((C/'source-self-review.json').read_text());proof=json.loads((C/'inverse-byte-proof.json').read_text())
    assert review['source_commit']==proof['source_commit']==origins['source_commit']==COMMIT and review['header']['sha256']==proof['header_sha256']==HEADER_SHA
    assert qa['planned_unique_count']==qa['planned_execution_count']==189 and qa['test_sha256']==TEST_SHA
    normal=json.loads(Path(d['evidence']).read_text());assert sha(d['evidence'])==d['evidence_sha256']=='2a19efce488abe2d5d5a56005a50d465a95ac67182c6e5689366032b57ba740a'
    refs=[ORIGINS,QA,HEADER,C/'AckBatchCountsTest.cpp',C/'source-self-review.json',C/'inverse-byte-proof.json',C/'root-source-review.json',ROOT/'.cache/day35-ack-batch-diagnostic-build-preparation/independent-source-review.json',Path(d['evidence'])]
    assert sha(C/'root-source-review.json')=='1ee9016502e96bfeeb42d85005b7333a67310a9f75ef6a4c36d530eb7294654d'
    assert sha(ROOT/'.cache/day35-ack-batch-diagnostic-build-preparation/independent-source-review.json')=='dd606298c845965cdd62af1654a9abf0fb0128f0b449871c8ed354980e43457a'
    debug_root=Path(d['tests']['AH']['source']).parents[2]
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=debug_root,text=True).strip()==COMMIT and not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=debug_root,text=True).strip()
    protected={str(p):sha(p) for p in refs};derived={}
    for row in proof['files']:
        original=ROOT/row['source'];candidate=Path(row['derived']);assert sha(original)==row['original_sha256']==row['inverse_sha256'] and sha(candidate)==row['derived_sha256'] and row['inverse_byte_equal']
        key='AH' if 'LobbyAuthority' in candidate.name else 'Co' if 'RoomCoordinator' in candidate.name else 'Worker';derived[key]=str(candidate);protected[str(original)]=sha(original);protected[str(candidate)]=sha(candidate)
    assert set(derived)=={'AH','Co','Worker'}
    for recipe in d['tests'].values():
        for path,h in [(recipe['reused_Test_object'],recipe['reused_Test_object_sha256']),(recipe['reused_Test_dep'],recipe['reused_Test_dep_sha256']),(recipe['original_link_recipe'],recipe['original_recipe_sha256']),(recipe['source'],recipe['source_sha256'])]:assert sha(path)==h;protected[path]=h
        for path in dependencies(recipe['reused_Test_dep'],recipe['cwd']):protected[path]=sha(path)
    for recipe in d['archives'].values():
        assert sha(recipe['original'])==recipe['original_sha256'] and sha(recipe['recipe'])==recipe['recipe_sha256']
        for path in [recipe['original'],recipe['recipe'],recipe['original_object']]:protected[path]=sha(path)
        for item in recipe['retained_members']:assert sha(item['path'])==item['sha256'];protected[item['path']]=item['sha256']
    # Preserve actual old executables as bytes even though all selected cases run again.
    for row in normal['commands']:
        if row.get('suite') in ['authority','coordinator','worker']:protected[row['argv'][0]]=sha(row['argv'][0])
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid());out=C/('ordinary-'+stamp);commands=[]
    def add(label,argv,cwd,timeout,kind='build',**extra):commands.append({'label':label,'argv':argv,'cwd':cwd,'timeout_s':timeout,'kind':kind,**extra})
    for key,recipe in d['compile'].items():
        argv=expand(recipe['argv'],out,derived);assert '-g' in argv and '-fsanitize=undefined' in argv and not any('fsanitize=address' in x or 'fsanitize=thread' in x for x in argv);add('compile-'+key,argv,recipe['cwd'],180)
    oracle=d['oracle'];av=expand(oracle['compile_argv'],out,derived);assert '-g' in av and '-fsanitize=undefined' in av;add('compile-QA',av,oracle['compile_cwd'],120)
    for key,recipe in d['archives'].items():
        add('archive-'+key,expand(recipe['create_argv'],out,derived),d['build'],30);add('index-'+key,expand(recipe['index_argv'],out,derived),d['build'],30)
    for key,recipe in d['tests'].items():add('link-'+key,expand(recipe['link_argv'],out,derived),recipe['cwd'],120)
    qa_link=expand(oracle['link_argv'],out,derived);assert '-fsanitize=undefined' in qa_link and not any('--wrap=' in x for x in qa_link);add('link-QA',qa_link,oracle['link_cwd'],120)
    for command in commands:
        for token in command['argv']:
            if token.startswith('-') or '<' in token:continue
            path=(Path(command['cwd'])/token).resolve()
            if path.is_file() and not path.is_relative_to(out):protected[str(path)]=sha(path)
        if '-o' in command['argv']:assert output(command['argv']).is_relative_to(out)
    qa_binary=output(qa_link)
    for label,pattern,budget in [('header','AckBatchHeader.*',20),('oracle','AckBatchOracle.*',20)]:
        names=[n for n in qa['new_tests'] if n.startswith('AckBatchHeader.' if label=='header' else 'AckBatchOracle.')];add('test-'+label,[str(qa_binary),'--gtest_filter='+pattern,'--gtest_output=xml:'+str(out/(label+'.xml'))],d['build'],budget,'test',suite=label,expected=names,xml=str(out/(label+'.xml')))
    for key,recipe in d['tests'].items():
        binary=output(expand(recipe['link_argv'],out,derived));add('test-'+key,[str(binary),'--gtest_output=xml:'+str(out/(key+'.xml'))],recipe['cwd'],180 if key!='Worker' else 120,'test',suite=key,expected=qa['existing_suites'][key]['tests'],xml=str(out/(key+'.xml')))
    assert len(commands)==19 and sum(len(x['expected']) for x in commands if x['kind']=='test')==189
    v={'status':'PREPARED_NOT_BUILT_NOT_RUN_ROOT_GRANT_REQUIRED','source_commit':COMMIT,'runner_sha256':sha(__file__),'out':str(out),'protected_inputs':protected,'derived':derived,'header':str(HEADER),'header_sha256':HEADER_SHA,'commands':commands,'debug_recipes':d,'QA_manifest_sha256':sha(QA),'future_ELFs':None,'future_evidence':None,'scope':'New private4TUs/3AR/4ELF only; Header5 and realAHoracle1 in separateprocesses plusunchangedAH101/Co49/Worker33. InheritedDebugUBSan, originalwraps retained on existing suites; no original CMake/AR/ELF writes. No performance/SLOclaim.'}
    plan=C/('ordinary-plan-'+stamp+'.json');save(plan,v);print(json.dumps({'plan':str(plan),'sha256':sha(plan),'runner_sha256':sha(__file__),'commands':19,'tests':189,'original_AR_ELF_protected':True}))

def strict_json(s):
    def pairs(items):
        d={}
        for k,v in items:assert k not in d;d[k]=v
        return d
    return json.loads(s,object_pairs_hook=pairs)
def footer(line,synthetic=False):
    prefix='[ACK-BATCH-DIAG] ';assert line.startswith(prefix) and line.endswith('\n') and len(line.encode())<=4096
    x=strict_json(line[len(prefix):]);assert set(x)=={'schema','kind','scope','instance','begin_ns','end_ns','flags','rows'} and x['schema']==1
    kinds={'AH':(4,42),'Co':(2,21),'Worker':(8,21),'CO':(2,21),'WORKER':(8,21)};r,n=kinds[x['kind']]
    assert len(x['rows'])==r and all(len(row)==n for row in x['rows']) and all(type(v) is int and 0<=v<=2**64-1 for row in x['rows'] for v in row)
    assert all(type(x[k]) is int and 0<=x[k]<=2**64-1 for k in ['instance','begin_ns','end_ns','flags']) and x['instance']>0
    if not synthetic:assert x['flags']==0 and x['end_ns']>=x['begin_ns']>0 and x['scope']==('ACK_OWNER_DRAINED' if x['kind']=='Worker' else 'OWNER_STOPPED')
    return x

def execute(path):
    plan=json.loads(path.read_text());assert sha(__file__)==plan['runner_sha256'] and git('rev-parse','HEAD')==COMMIT and not git('status','--porcelain','--untracked-files=no')
    assert all(sha(p)==h for p,h in plan['protected_inputs'].items());out=Path(plan['out']);assert out.is_relative_to(C) and not out.exists();out.mkdir()
    E={'status':'RUNNING','source_commit':COMMIT,'plan':str(path),'protected_inputs_before':plan['protected_inputs'],'plan_sha256':sha(path),'runner_identity':identity(os.getpid()),'resource_before':resources(),'commands':[],'actual_cases':{},'footers':{}}
    def run(command):
        row=dict(command);row.update(stdout=str(out/(row['label']+'.stdout.log')),stderr=str(out/(row['label']+'.stderr.log')),signals=[]);E['commands'].append(row);save(out/'evidence.json',E)
        av=row['argv']
        if '-o' in av:output(av).parent.mkdir(parents=True,exist_ok=True)
        for token in av:
            if token.startswith(str(out)) and token.endswith('.a'):Path(token).parent.mkdir(parents=True,exist_ok=True)
        with Path(row['stdout']).open('w') as stdout,Path(row['stderr']).open('w') as stderr:
            child=subprocess.Popen(av,cwd=row['cwd'],stdout=stdout,stderr=stderr,start_new_session=True);row['identity']=identity(child.pid);assert row['identity'] and row['identity']['pgid']==child.pid
            save(out/'evidence.json',E);print(json.dumps({'phase':row['label'],'identity':row['identity'],'out':str(out)}),flush=True)
            try:row['rc']=child.wait(timeout=row['timeout_s'])
            except subprocess.TimeoutExpired:
                row['timed_out']=True;now=identity(child.pid)
                if now==row['identity']:
                    try:os.killpg(child.pid,signal.SIGTERM);row['signals'].append('SIGTERM')
                    except ProcessLookupError:pass
                try:row['rc']=child.wait(timeout=5)
                except subprocess.TimeoutExpired:row['rc']=None;row['residual_requires_Root_handling']=True
        row['remaining_group']=members(child.pid);row['stdout_sha256']=sha(row['stdout']);row['stderr_sha256']=sha(row['stderr']);save(out/'evidence.json',E)
        assert row['rc']==0 and not row.get('timed_out') and not row['remaining_group'],row['label']
        for log in [row['stdout'],row['stderr']]:
            with Path(log).open(errors='replace') as f:assert not any(re.search(r'runtime error:|UndefinedBehaviorSanitizer',l,re.I) for l in f),'Actual inheritedUBSan diagnostic'
        return row
    try:
        for command in plan['commands']:
            row=run(command)
            if command['label'].startswith('compile-'):
                av=command['argv'];dp=Path(av[av.index('-MF')+1]);deps=dependencies(dp,command['cwd']);assert str(HEADER) in deps;row['actual_dependencies']={p:sha(p) for p in deps};row['object_sha256']=sha(output(av))
            if command['kind']!='test':continue
            tree=ET.parse(command['xml']);cs=tree.findall('.//testcase');names=[x.attrib['classname']+'.'+x.attrib['name'] for x in cs];assert len(names)==len(set(names))==len(command['expected']) and set(names)==set(command['expected']) and all(x.attrib.get('status','run')=='run' and x.find('failure') is None and x.find('error') is None and x.find('skipped') is None for x in cs)
            E['actual_cases'][command['suite']]=names;row['xml_sha256']=sha(command['xml']);found=[]
            with Path(row['stderr']).open(errors='strict') as f:
                for line in f:
                    assert not line.startswith('[ACK-BATCH-DIAG-GAP]'),'Incomplete diagnostic footer'
                    if line.startswith('[ACK-BATCH-DIAG] '):found.append(footer(line))
            assert len({x['instance'] for x in found})==len(found),'Duplicate oncefooter instance'
            required={'header':set(),'oracle':{'AH'},'AH':{'AH'},'Co':{'AH','Co','Worker'},'Worker':{'Worker'}}[command['suite']]
            assert required<={x['kind'] for x in found},'Missing actual diagnostic component footer'
            E['footers'][command['suite']]=found
            if command['suite']=='header':
                witnesses=[]
                for case in cs:
                    for prop in case.findall('./properties/property'):
                        k=prop.attrib['name'];raw=bytes.fromhex(prop.attrib['value']).decode()
                        if k.endswith('_footer_hex'):witnesses.append(footer(raw,True))
                        elif k=='gap_line_hex':assert raw.startswith('[ACK-BATCH-DIAG-GAP] ') and raw.count('\n')==1 and len(raw)<=128
                assert len(witnesses)==5;E['header_JSON_witnesses']=witnesses
            if command['suite']=='oracle':
                props={p.attrib['name']:p.attrib['value'] for p in cs[0].findall('./properties/property')};assert len(found)==1 and found[0]['kind']=='AH' and props['authority_physical_closed']=='1'
                actual=int(props['authority_stats_committed_total']);initial=int(props['authority_initial_committed']);assert actual==initial+2
                first=sum(sum(row[:19]) for row in found[0]['rows']);second=sum(sum(row[19:38]) for row in found[0]['rows']);assert first==second==actual
                E['independent_AH_business_oracle']={'Stats_committed':actual,'initial_actual_committed':initial,'successful_serial_submissions':2,'footer_jobs_hist_count':first,'footer_commands_hist_count':second,'matches':True}
            save(out/'evidence.json',E)
        proofs={}
        for key,recipe in plan['debug_recipes']['archives'].items():
            private=Path(recipe['private_archive'].replace('<OUT>',str(out)));actual=ar_members(private);expected={recipe['member_basename']:sha(out/'debug'/key/recipe['member_basename'])};expected.update({Path(x['path']).name:x['sha256'] for x in recipe['retained_members']});assert actual==expected;proofs[key]={'path':str(private),'sha256':sha(private),'members':actual}
        E['private_archive_member_proofs']=proofs;union=sum(E['actual_cases'].values(),[]);assert len(union)==len(set(union))==189;E['status']='ISOLATED_ACK_DIAGNOSTIC_189_ORDINARY_PASS_NOT_SLO'
    except BaseException:E['status']='FAILED_PRESERVED_NO_RETRY';E['traceback']=traceback.format_exc()
    finally:
        E['protected_inputs_after']={p:sha(p) for p in plan['protected_inputs']};E['protected_inputs_stable']=E['protected_inputs_before']==E['protected_inputs_after'];E['resource_after']=resources();E['resources_balanced']=E['resource_before']==E['resource_after'];E['remaining_groups']=[x for row in E['commands'] for x in members(row['identity']['pgid'])];E['runner_stable']=sha(__file__)==plan['runner_sha256'];E['source_current_clean']=git('rev-parse','HEAD')==COMMIT and not git('status','--porcelain','--untracked-files=no')
        if not(E['protected_inputs_stable'] and E['resources_balanced'] and not E['remaining_groups'] and E['runner_stable'] and E['source_current_clean']):E['status']='FAILED_PRESERVED_NO_RETRY'
        save(out/'evidence.json',E);print(json.dumps({'status':E['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'actual_unique':len(set(sum(E['actual_cases'].values(),[]))),'remaining_groups':E['remaining_groups'],'protected_stable':E['protected_inputs_stable'],'resources_balanced':E['resources_balanced']}),flush=True)
    raise SystemExit(0 if E['status']=='ISOLATED_ACK_DIAGNOSTIC_189_ORDINARY_PASS_NOT_SLO' else 1)
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--prepare',action='store_true');a.add_argument('--execute',action='store_true');a.add_argument('--plan',type=Path);args=a.parse_args();assert args.prepare!=args.execute
    if args.prepare:prepare()
    else:assert args.plan;execute(args.plan.resolve())
