"""Exercise the managed update path with disposable Git history and no network."""
from pathlib import Path
import fcntl
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

bundle = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(bundle / "extension/data/fg-studio/engine"))
import installer
import updater


class Updates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "模拟用户"
        self.app = self.home / "app"
        self.store = self.app / installer.STORE
        self.src = self.home / "source"
        self.rel = Path(installer.STORE) / "engine/fixture.py"
        self.upstream = self.src / "extension" / self.rel
        self.local = self.app / self.rel
        (self.app / "layouts").mkdir(parents=True)
        (self.app / "layouts/main.json").write_text("{}")
        installer.copy_source(bundle / "extension", self.src / "extension")
        self.assertEqual(updater.REF, "refs/heads/main")
        self.run_git("init", "-q")
        self.run_git("symbolic-ref", "HEAD", updater.REF)
        self.upstream.write_text("first = 1\nsecond = 2\nthird = 3\n")
        self.base = self.commit()
        installer.manage(self.app, self.home, "install", self.src, revision=self.base)
        original = updater.git

        def local_remote(cwd, *args, **kwargs):
            if args[0] in ("ls-remote", "fetch"):
                self.assertEqual(args[-2:], (updater.REPOSITORY, updater.REF))
                return subprocess.check_output(["git", *args[:-2], str(self.src), args[-1]],
                                               cwd=cwd, stderr=subprocess.DEVNULL)
            return original(cwd, *args, **kwargs)
        mocked = patch.object(updater, "git", local_remote)
        mocked.start()
        self.addCleanup(mocked.stop)

    def run_git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
            "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.src, text=True).strip()

    def commit(self):
        self.run_git("add", "extension")
        self.run_git("commit", "-qm", "fixture")
        return self.run_git("rev-parse", "HEAD")

    def test_upgrade_preserves_local_edits_and_unchanged_panels(self):
        self.assertEqual(updater.request(self.app, ["check"])["state"], "current")
        panel = self.app / "mods/fg-studio"
        inode = panel.stat().st_ino
        self.local.write_text(self.local.read_text().replace("first = 1", "first = 5"))
        local_only = self.local.with_name("local_only.py")
        local_only.write_text("custom = True")
        self.upstream.write_text(self.upstream.read_text().replace("third = 3", "third = 6"))
        extra = self.upstream.with_name("new.py")
        extra.write_text("new = True")
        target = self.commit()
        files = [self.store / "chats/example/state.json", self.store / "preferences.json",
                 self.app / "settings.json", self.store / "models.json"]
        for f in files:
            f.parent.mkdir(exist_ok=True, parents=True)
            f.write_text('["keep"]')
        found = updater.request(self.app, ["check"])
        self.assertEqual((found["state"],found["latest"]), ("available", target))
        result = updater.request(self.app, ["apply", target])
        self.assertEqual(result["state"], "updated")
        self.assertEqual(panel.stat().st_ino, inode)
        self.assertEqual(self.local.read_text(), "first = 5\nsecond = 2\nthird = 6\n")
        self.assertTrue(local_only.is_file())
        self.assertTrue(self.local.with_name("new.py").is_file())
        self.assertTrue(all(f.read_text()=='["keep"]' for f in files))
        self.assertEqual(updater.request(self.app, ["apply",target])["state"], "current")
        [backup] = list((self.store / "backups").iterdir())
        self.assertTrue((backup / "mods/fg-studio/chat.js").is_file())
        self.assertIn("third = 3", (backup / self.rel).read_text())
        extra.unlink()
        self.assertEqual(updater.request(self.app, ["apply",self.commit()])["state"], "updated")
        self.assertFalse(self.local.with_name("new.py").exists())

    def test_conflict_busy_and_moved_branch_never_apply(self):
        self.local.write_text("local = True")
        self.upstream.write_text("upstream = True")
        target = self.commit()
        with self.assertRaisesRegex(ValueError, "冲突"):
            updater.request(self.app, ["apply",target])
        self.assertEqual(self.local.read_text(), "local = True")
        self.local.write_text(self.run_git("show", self.base+":extension/"+str(self.rel))+"\n")
        (self.store / "demo").mkdir()
        with (self.store / "demo/worker.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, "正在运行"):
                updater.request(self.app, ["apply",target])
        with (self.store / "update.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, "另一个更新"):
                updater.request(self.app, ["apply",target])
        with self.assertRaisesRegex(ValueError, "版本已变化"):
            updater.request(self.app, ["apply","a"*40])
        with self.assertRaisesRegex(ValueError, "重新检查"):
            updater.request(self.app, ["apply","--help"])
        self.assertEqual(installer.read(self.app / installer.RECEIPT)["revision"],self.base)
        self.assertFalse((self.store / "backups").exists())

    def test_bad_tree_and_concurrent_change(self):
        self.upstream.write_text("invalid = ")
        with self.assertRaises(SyntaxError):
            updater.request(self.app, ["apply",self.commit()])
        self.upstream.write_text("valid = 3")
        target = self.commit()
        def race(tree, changes):
            self.local.write_text("newer_local = 4")
        with patch.object(updater,"verify",race), self.assertRaisesRegex(ValueError,"本机版本已变化"):
            updater.request(self.app, ["apply",target])
        self.assertEqual(self.local.read_text(), "newer_local = 4")
        self.upstream.with_name("link").symlink_to("/tmp")
        with self.assertRaisesRegex(ValueError, "目录结构"):
            updater.request(self.app, ["apply",self.commit()])
        self.assertFalse((self.store / "backups").exists())

    def test_rewritten_history_and_unknown_install(self):
        self.upstream.write_text("newer = True")
        target = self.commit()
        receipt = self.app / installer.RECEIPT
        info = installer.read(receipt)
        info["revision"]="f"*40
        receipt.write_text(json.dumps(info))
        with self.assertRaisesRegex(ValueError,"远端历史"):
            updater.request(self.app, ["apply",target])
        del info["revision"]
        receipt.write_text(json.dumps(info))
        with self.assertRaisesRegex(ValueError,"缺少版本记录"):
            updater.request(self.app, ["check"])
        self.assertFalse((self.store / "backups").exists())
