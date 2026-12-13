import unittest, tempfile, json, sys, os, subprocess, fcntl, shutil
from pathlib import Path
bundle=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(bundle))
from manage import manage, TARGETS, STORE, RECEIPT
class Install(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name).resolve()/"模拟用户 with space"
        self.root=self.home/".config/herdr-app"
        (self.root/"layouts").mkdir(parents=True)
        (self.root/"layouts/main.json").write_text("{}")
        (self.root/"settings.json").write_text('{"theme":"keep"}')
        self.engine=self.root/STORE/"engine"
    def apply(self,mode="install",resources=bundle,**kw):
        return manage(self.root,self.home,mode,resources,**kw)
    def test_install_upgrade_remove(self):
        self.apply()
        for name in TARGETS:self.assertTrue((self.root/name).exists(),name)
        (self.engine.parent/"defaults.json").write_text((self.engine/"models.json").read_text())
        chat=self.engine.parent/"sample/chats/history.json";chat.parent.mkdir(parents=True);chat.write_text('["keep"]')
        (self.root/"mods/fg-rail/main.js").write_text("changed")
        self.apply()
        backup=list(self.engine.parent.glob("backups/*/mods/fg-rail/main.js"))
        self.assertEqual(backup[0].read_text(),"changed")
        self.apply("remove")
        for name in TARGETS+[RECEIPT]: self.assertFalse((self.root/name).exists())
        self.assertEqual(chat.read_text(),'["keep"]')
        self.assertTrue((self.engine.parent/"defaults.json").exists())
        self.assertEqual((self.root/"settings.json").read_text(),'{"theme":"keep"}')
        self.apply()
    def test_collision(self):
        p=self.root/"mods/fg-studio";p.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,"同名"):self.apply()
        self.assertTrue(p.is_dir());self.assertFalse(self.engine.exists())
    def test_schedule_survives_upgrade_but_not_reinstall(self):
        self.apply()
        plans=self.engine.parent/"schedules.json"
        plans.write_text('[{"state":"active"}]')
        self.apply()
        self.assertEqual(json.loads(plans.read_text())[0]["state"],"active")
        with (self.engine.parent/"schedules.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError,"调度"):self.apply("remove")
        self.apply("remove")
        self.assertFalse(plans.exists())
        self.assertEqual(len(list(self.engine.parent.glob("backups/*/data/fg-studio/schedules.json"))),1)
        self.apply()
        self.assertFalse(plans.exists())
    def test_symlink(self):
        (self.root/"mods").symlink_to(self.home)
        with self.assertRaisesRegex(ValueError,"符号链接"):self.apply()
        self.assertFalse(self.engine.exists())
    def test_rollback(self):
        self.apply()
        source=self.root/"mods/fg-agents/main.js";source.write_text("original")
        calls=[]
        def move(a,b):
            calls.append(a)
            if len(calls)==15:raise OSError("failed")
            os.replace(a,b)
        with self.assertRaises(OSError):self.apply(move=move)
        self.assertEqual(source.read_text(),"original")
        for name in TARGETS:self.assertTrue((self.root/name).exists(),name)
    def test_busy(self):
        self.apply()
        d=self.engine.parent/"demo";d.mkdir()
        with (d/"worker.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError,"正在运行"):self.apply("remove")
            with self.assertRaisesRegex(ValueError,"正在运行"):self.apply()
    def test_incomplete(self):
        p=self.home/"bundle";(p/"extension").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,"缺少源码文件"):self.apply(resources=p)
        self.assertFalse(self.engine.exists())
    def test_new_profile(self):
        self.apply()
        project=self.home/"空项目";project.mkdir()
        env=dict(HOME=str(self.home),PATH=str(Path(sys.executable).parent)+":/usr/bin:/bin")
        def command(*args):return subprocess.check_output([str(self.engine/"flow"),*args],text=True,env=env)
        snap=json.loads(command("desktop","load",str(project),"active"))
        self.assertTrue(snap["gate"])
        self.assertTrue(Path(snap["data"]).is_relative_to(self.engine.parent))
        self.assertFalse(list(project.iterdir()))
        self.assertEqual(json.loads(command("usage-helper","claude"))["rows"],[])
        cfg=self.home/".claude/settings.json";cfg.parent.mkdir();cfg.write_text('{"keep":true}')
        self.assertEqual(json.loads(command("usage-helper","enable-claude"))["hook"],"on")
        with self.assertRaisesRegex(ValueError,"采集"):self.apply("remove")
        self.assertEqual(json.loads(command("usage-helper","disable-claude"))["hook"],"off")
        self.assertEqual(json.loads(cfg.read_text()),{"keep":True})
        self.apply("remove")
    def test_active_layout(self):
        self.apply()
        (self.root/"shared.json").write_text('{"layout":"fugue-desktop"}')
        with self.assertRaisesRegex(ValueError,"其他布局"):self.apply("remove")
if __name__=='__main__':unittest.main()
