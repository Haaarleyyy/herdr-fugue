from pathlib import Path
from unittest import TestCase,main
from unittest.mock import patch
import sys, json, tempfile, sqlite3, os, time, datetime
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'extension/mods/fg-rail'))
import usage as u

class TestUsage(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        p=patch.multiple(u,HOME=root,DATA=root/'cache',SETTINGS={'claude':root/'claude.json','agy':root/'agy.json'})
        p.start()
        self.addCleanup(p.stop)
        for f in u.SETTINGS.values():
            f.write_text('{"other":{"color":"dark"},"hooks":{"other":true}}')
    def test_codex_real(self):
        data=u.codex_windows({'primary':{'usedPercent':1,'windowDurationMins':10080,'resetsAt':1797653125}})
        self.assertEqual((len(data),data[0]['pct'],data[0]['label']),(1,99,'7 天'))
    def test_codex_2windows_zero_exhausted(self):
        data=u.codex_windows({'primary':{'usedPercent':100,'windowDurationMins':300},'secondary':{'usedPercent':0,'windowDurationMins':10080}})
        self.assertEqual([r['pct'] for r in data],[0,100])
    def test_codex_foreign_missing(self):
        self.assertIsNone(u.codex_windows({'primary':{'window_minutes':60}})[0]['pct'])
    def test_utc(self):
        self.assertEqual(u.timestamp('2026-12-12T09:00:20Z'),u.timestamp('2026-12-12T17:00:20+08:00'))
        self.assertEqual(u.timestamp(1797653125000),1797653125)
        self.assertIsNone(u.timestamp('not-a-date'))
    def test_gy_groups(self):
        data=u.agy_windows([{'buckets':[{'id':'3p-weekly','remaining_fraction':0.65}, {'id':'gemini-5h','remaining_fraction':0.398}]}])
        self.assertEqual([(row['group'],row['pct']) for row in data],[('Gemini',39.8),('Claude / GPT',65)])
    def test_gy_unknown_and_disabled(self):
        data=u.agy_windows([{'buckets':[{'id':'a-5h','remaining_amount':0}, {'id':'b-5h','remaining_fraction':1,'disabled':True}]}])
        self.assertEqual([i['pct'] for i in data],[None,None])
        self.assertEqual(data[0]['count'],0)
        self.assertIsNone(data[0]['reset'])
    def test_claude(self):
        data=u.claude_windows({'rate_limits':{'five_hour':{'used_percentage':20,'resets_at':1700000000},'seven_day':{'used_percentage':36.1}}})
        self.assertEqual([r['pct'] for r in data],[80,63.9])
        self.assertEqual(u.claude_windows({}),[])
    def test_optin_restore(self):
        for src,path in u.SETTINGS.items():
            before=u.read(path)
            self.assertEqual(u.toggle_line(src, True),{'hook':'on'})
            self.assertEqual(u.line_state(src),'on')
            self.assertEqual(u.toggle_line(src, False),{'hook':'off'})
            self.assertEqual(u.read(path),before)
    def test_do_not_replace_user_status(self):
        for src,path in u.SETTINGS.items():
            path.write_text('{"statusLine":{"type":"command","command":"original"}}')
            self.assertEqual(u.line_state(src),'existing')
            for enable in (True, False):
                self.assertIn("error",u.toggle_line(src,enable))
                self.assertEqual(u.read(path)['statusLine']['command'],'original')
    def test_safe_snapshot(self):
        for src in ['agy','claude']:
            u.toggle_line(src,True)
            payload={'session_id':'private','prompt':'private','email':'private','plan_tier':'Pro','quota':{'gemini-5h':{'remaining_fraction':.24}},'rate_limits':{'seven_day':{'used_percentage':77}}}
            u.capture(src,payload)
            f=u.DATA/(src+'.json')
            self.assertNotIn("private",f.read_text())
            self.assertEqual(u.read(f)['rows'][0]['pct'],24 if src=='agy' else 23)
            u.toggle_line(src,False)
            self.assertFalse(f.exists())
    def test_snapshot_fallback(self):
        path=u.HOME/'.codex/sessions/2026/12/12'
        path.mkdir(parents=True)
        now=datetime.datetime.now(datetime.timezone.utc)
        entry={'timestamp':now.isoformat(),'payload':{'type':'token_count','rate_limits':{'limit_id':'codex','plan_type':'prolite','primary':{'window_minutes':10080,'used_percent':22}}}}
        (path/'example.jsonl').write_text(json.dumps(entry))
        with patch.dict(os.environ,{'CODEX_HOME':str(u.HOME/'.codex')}), patch.object(u,'codex_live',side_effect=TimeoutError):
            snap=u.sample('codex')
            self.assertEqual(snap['source'],'本机会话')
            self.assertEqual(snap['rows'][0]['pct'],78)
            self.assertEqual(snap['plan'],'Pro Lite')
    def test_switch_ro(self):
        db=u.HOME/'.cc-switch/cc-switch.db'
        db.parent.mkdir()
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE proxy_request_logs(created_at INTEGER, app_type TEXT, model TEXT, output_tokens INTEGER, status_code INTEGER)")
            t=int(time.time())
            for age,code,amount in [(0,200,50),(86400,200,120),(0,500,300),(8*86400,200,800)]:
                conn.execute("insert into proxy_request_logs values(?, 'codex','test-model',?,?)",(t-age,amount,code))
        before=db.read_bytes()
        data=u.cc_metrics()
        self.assertEqual(data['models'][0][2:],[2,170,1,50])
        self.assertEqual(data['days'][-1]['output'],50)
        self.assertEqual(db.read_bytes(),before)
    def test_no_cc_db(self):
        self.assertFalse(u.cc_metrics()['days'])
        self.assertFalse((u.HOME/'.cc-switch').exists())

if __name__=='__main__':
    main()
