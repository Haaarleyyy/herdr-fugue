import os,sys,shutil,subprocess,tempfile,uuid,json,time
from pathlib import Path
hc=shutil.which('hc')
def sandbox(tmp):
    env={k:v for k,v in os.environ.items() if not k.startswith("HC_")}
    for n in ['XDG_STATE_HOME','XDG_CONFIG_HOME','XDG_RUNTIME_DIR','XDG_CACHE_HOME','XDG_DATA_HOME']:
        p=tmp/n;p.mkdir(mode=0o700)
        env[n]=str(p)
    env['HC_SESSION']='fugue-test-'+uuid.uuid4().hex[:8]
    env['HC_SOCKET']=str(tmp/'hc.sock')
    env['HOME']=str(tmp)
    return env

SOURCE=Path(__file__).resolve().parents[1]/'extension/data/fg-studio/engine'
STUB=r'''
import sys,json,os,time
from pathlib import Path
n=Path(sys.argv[0]).name
a=sys.argv[1:]
def arg(k):return a[a.index(k)+1]
out=dict(status='ready',summary=n+' result')
if n=='codex':
    assert arg('--sandbox')=='read-only'
    p=sys.stdin.read()
    fields=json.loads(Path(arg('--output-schema')).read_text())['required']
else:
    p=arg('-p')
    assert 'plan' in a
    if n=='agy': fields=json.loads(Path(arg('--json-schema')).read_text())['required']
    elif n=='claude': fields=json.loads(arg('--json-schema'))['required']
    else:
        assert '--json-schema' not in a
        fields=None
route=n+':'+(arg('--model') if '--model' in a else 'default')
if '你是主控。请按用户要求拆分' in p or '你是主控，正在主持第' in p:
    example=json.loads(p.splitlines()[-1])
    assert not fields or set(example)==set(fields)
    assert 'task0' in example
    for k in example:
        if k.startswith('task'):
            out[k]='Check '+k if not Path('invalid').exists() else ''
    if Path('extra').exists():out['task9']='unrequested'
    Path('planned-by').write_text(route)
elif '你是主控。按原始需求汇总' in p:
    Path('summary-input').write_text(p)
    Path('merged-by').write_text(route)
    out['summary']='merged'
else:
    if n=="agy":
        print(json.dumps(dict(event='step_update',step_type='tool',step_index=0,tool_name='batch_search',tool_info=dict(parameters=dict(queries=["hidden terms"])))),flush=True)
        print(json.dumps(dict(event='step_update',step_type='thinking',thinking="internal data")),flush=True)
    Path(n+'.entered').touch()
    end=time.time()+27
    while Path(n+'.hold').exists() and time.time()<end: time.sleep(.05)
    if Path(n+'.fail').exists():sys.exit(2)
    if '你好子任务' in p: out['summary']='answer!'
if n=='codex':Path(arg('-o')).write_text(json.dumps(out))
if n=='agy':print(json.dumps({'event':'result','result':{'status':'SUCCESS','structured_output':out}}))
if n=='claude':print(json.dumps({'structured_output':out,'result':'structured'}))
if n=='gemini':print(json.dumps({'response':json.dumps(out)}))
'''
def check(tmp):
    bin=tmp/'bin';bin.mkdir()
    for name in ('codex','agy','claude','gemini'):
        p=bin/name;p.write_text('#!'+sys.executable+'\n'+STUB);p.chmod(0o755)
    os.environ.update(PATH=str(bin)+':'+os.environ['PATH'], HERDR_APP_HOME=str(tmp/'app'))
    proj=tmp/'测试项目';proj.mkdir()
    ws=Workspace(proj)
    for k in ('codex','agy','claude','gemini'):assert Path(shutil.which(k))==bin/k
    def request(**args):
        key=uuid.uuid4().hex
        write(ws.data/(key+'.json'),args)
        return ws.request(key)
    def start(*agents,lead='codex:default',rounds=1):
        nonlocal run
        item=request(action='start',route=lead,mode='ask',delegates=[k+':default' for k in agents],rounds=rounds,text='测试读文件')
        run=item['run']
    run=''
    def ctrl(op,index=0):
        s=ws.snapshot(run,False)
        return request(action='dispatch',op=op,text='你好子任务',id=run,token=s['detail']['token'],key=s['job']['key'],index=index)
    def waituntil(fn=lambda:False,end=False):
        deadline=time.time()+42
        while True:
            s=ws.snapshot(run,False)
            if not s['job']['busy']:
                print('end',s['detail']['stage'],s['job'].get('error',''),[m['status']+m.get('error','')[:100] for m in s['detail']['dispatch']['members']],flush=True)
                assert end
                return s['detail']
            if fn():return s
            if time.time()>deadline:raise TimeoutError(s['job'])
            time.sleep(.12)
    def done():return waituntil(end=True)
    # The real background entry point, with no registration in the user's LaunchAgents.
    from unittest.mock import patch
    import schedules
    with patch("timer_agent.ensure"),patch("timer_agent.ready",return_value=True):
        request(action="schedule",op="create",rule=dict(kind="interval",minutes=1),
                task=dict(action="start",route="codex:default",mode="ask",
                          delegates=["agy:default"],rounds=2,text="定时调度测试"))
        schedules.tick(ws.data.parent,Workspace,now=int(time.time())+62)
        timed=request(action="schedule",op="list")["items"][0]
        run=timed["history"][0]["runs"][0]["id"]
        assert done()["dispatch"]["current_round"]==2
        assert ws.detail(run)["stage"]=="complete"
        request(action="schedule",op="delete",id=timed["id"])
        print("TIMED DISPATCH PASS",flush=True)
    for items in ([],['agy']*5,['foo']):
        try:start(*items)
        except ValueError:pass
        else:raise AssertionError(items)
    (proj/'agy.hold').touch();(proj/'claude.hold').touch();(proj/'gemini.fail').touch()
    start('agy','claude','gemini','codex')
    s=waituntil(lambda:(proj/'agy.entered').exists() and (proj/'claude.entered').exists())
    t=s['detail']['dispatch']['terminal']
    assert t.startswith("t")
    print('lead',t,flush=True)
    time.sleep(.6)
    snap=ws.detail(run)
    assert snap['dispatch']['members'][0]['activity']['rows'][0]['kind']=='search'
    assert 'hidden terms' not in json.dumps(snap) and 'internal data' not in json.dumps(snap)
    ctrl('ask',0);ctrl('stop',1)
    (proj/'agy.hold').unlink()
    d=done()
    m=d['dispatch']['members']
    assert [i['status'] for i in m]==['done','stopped','failed','done']
    assert m[0]['messages'][-1]['text']=='answer!'
    assert m[0]['activity']['rows'][0]['phase']=='unknown'
    assert m[0]['messages'][0]['activity']['rows'][0]['kind']=='search'
    assert m[0]['messages'][-1]['activity']==m[0]['activity']
    assert 'activity' in d['messages'][-1] and 'outline_activity' in d['dispatch']
    assert m[0]['messages'][0]['terminal']!=t and m[0]['messages'][0]['parent']==t
    assert 'answer!' in (proj/'summary-input').read_text() and d['stage']=='complete'
    (proj/'gemini.fail').unlink()
    ctrl('retry',2);assert done()['dispatch']['members'][2]['status']=='done'
    ctrl('ask',2);assert done()['dispatch']['members'][2]['messages'][-1]['text']=='answer!'
    ctrl('merge');assert done()['messages'][-1]['text']=='merged'
    (proj/'claude.entered').unlink()
    ctrl('retry',1);waituntil(lambda:(proj/'claude.entered').exists())
    takeover=ctrl('take',1)['opened']
    assert ws.detail(takeover)['route']=='claude:default' and ws.detail(takeover)['origin']==run
    assert done()['dispatch']['members'][1]['status']=='taken'
    assert ctrl('take',1)['opened']==takeover
    (proj/'invalid').touch()
    start('agy','agy')
    d=done()
    assert d['stage']=='dispatch' and all(not i['task'] for i in d['dispatch']['members'])
    (proj/'invalid').unlink()
    ctrl('restart')
    d=done()
    assert d['stage']=='complete'
    assert len(set(m['messages'][0]['terminal'] for m in d['dispatch']['members']))==2
    start('agy', rounds=3)
    d=done()
    assert d['stage']=='complete' and d['dispatch']['rounds']==3
    assert len(d['dispatch']['round_notes'])==2
    assert len([m for m in d['dispatch']['members'][0]['messages'] if m['role']=='ask'])==3
    (proj/'agy.hold').touch();(proj/'agy.entered').unlink()
    start('agy')
    s=waituntil(lambda:(proj/'agy.entered').exists())
    request(action='stop',key=s['job']['key'],id=run)
    d=done()
    assert d['stage']=='dispatch' and d['dispatch']['members'][0]['status']=='stopped'
    (proj/'agy.hold').unlink()
    try:start('agy',lead='unknown:default')
    except ValueError:pass
    else:raise AssertionError('unknown lead')
    # Exercise model selection and follow-ups without a Codex prerequisite.
    (bin/'hc').symlink_to(hc)
    os.environ['PATH']=os.pathsep.join([str(bin),str(Path(sys.executable).parent),'/usr/bin','/bin'])
    for lead in ('codex:test-model','agy:test-model@high','claude:test-model','gemini:test-model'):
        if lead.startswith('agy:'):
            (bin/'codex').unlink()
            assert not shutil.which('codex')
        start('agy','gemini',lead=lead,rounds=2)
        d=done()
        assert d['stage']=='complete' and d['route']==lead
        assert len(d['dispatch']['round_notes'])==1 and d['dispatch']['current_round']==2
        assert [m['task'] for m in d['dispatch']['members']]==['Check task0','Check task1']
        for marker in ('planned-by','merged-by'):
            assert (proj/marker).read_text()==lead.split('@')[0]
            (proj/marker).unlink()
        ctrl('ask',0)
        d=done()
        assert d['dispatch']['members'][0]['messages'][-1]['text']=='answer!'
        assert d['route']==lead and d['messages'][-1]['route']==lead
        ctrl('merge')
        assert done()['messages'][-1]['text']=='merged'
        assert (proj/'merged-by').read_text()==lead.split('@')[0] and 'answer!' in (proj/'summary-input').read_text()
        print('lead verified',lead,flush=True)
    (proj/'extra').touch()
    (proj/'agy.entered').unlink()
    start('agy',lead='gemini:default')
    d=done()
    assert d['stage']=='dispatch' and not (proj/'agy.entered').exists()
    assert not (proj/'.herdr-flow').exists()
    print('DISPATCH PASS',flush=True)
def check_orchestra():
    # The Core server does not inherit later environment changes from the desktop.
    import test_orchestra as fixtures
    case = fixtures.OrchestraTest()
    original = fixtures.STUB
    fixtures.STUB = original.replace('Path(os.environ["ORCH_TEST_STATE"])',
                                     'Path(sys.argv[0]).parent.parent / "stub_state"')
    try:
        case.setUp()
        os.environ.pop("FUGUE_ORCHESTRA_INLINE", None)
        cfg = case._cfg(critics=["codex:default"])
        cfg["lead"] = "gemini:default"
        for cli in ("codex", "agy", "gemini", "claude"):
            assert Path(shutil.which(cli)) == case.bin / cli
        job = case._req(dict(action="start", mode="orchestra", text="Implement and verify",
                             gate=False, config=cfg))
        snap = case._wait(job["run"], timeout=60)
        assert not snap["job"].get("error"), snap["job"].get("error")
        board = snap["detail"]["orchestra"]["board"]
        assert snap["detail"]["stage"] == "complete", [w["error"] for w in board["workers"]]
        assert all(w["terminal"] and w["status"] == "done" for w in board["workers"])
        assert "汇报 v2" in (case.project / "docs/REPORT.md").read_text()
        print("ORCHESTRA PASS", flush=True)
    finally:
        fixtures.STUB = original
        case.doCleanups()


if not hc:sys.exit("需要 Herdr Core（hc）")
with tempfile.TemporaryDirectory(dir='/private/tmp') as f:
    tmp=Path(f);env=sandbox(tmp)
    shutil.copytree(SOURCE,tmp/"engine")
    sys.path.insert(0,str(tmp/"engine"))
    from desktop import Workspace, read, write
    os.environ.clear();os.environ.update(env)
    try:
        check_orchestra()
        check(tmp)
    finally:
        if (tmp/'hc.sock').exists():
            subprocess.run([hc,'server','stop'],env=env,timeout=20,capture_output=True)
