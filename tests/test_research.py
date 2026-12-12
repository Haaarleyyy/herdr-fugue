"""Exercise the real desktop bridge with local-only projects and simulated clients."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import desktop
import orchestra
import research
import research_skills as skills
import test_orchestra as fixtures
from aris_bridge import read, write


def md(text="Instructions", version="1"):
    return f"---\nname: guide\ndescription: >\n  A local guide\nversion: {version}\n---\n{text}".encode()


class DeskTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home), HERDR_APP_HOME=str(self.home / "app"))
        env.start()
        self.addCleanup(env.stop)
        for name in ("a", "b"):
            (self.home/name).mkdir()
        self.ws = desktop.Workspace(self.home/"a")
        self.other = desktop.Workspace(self.home/"b")
        self.csv = self.ws.project/"scores.csv"
        self.csv.write_text("id,score\nA,1.000\nB,1.25\n")
        self.note = dict(kind="实验", title="对照实验", text="第二行得分", support="部分支持",
                         file="scores.csv", column="score", row="2", expected="1.25")

    def call(self, op="list", ws=None, **fields):
        ws = ws or self.ws
        key = uuid4().hex
        write(ws.data/(key+".json"), dict(action="lab", op=op, **fields))
        return ws.request(key)

    def freeze(self, **selection):
        state = {}
        research.freeze(self.ws, {"research": selection}, state)
        return state

    def test_builtin_templates(self):
        result = self.call()
        self.assertEqual(len(result["skills"]), 12)
        self.assertEqual(len(result["templates"]), 7)
        for t in result["templates"]:
            config = dict(orchestra.default_config([]), workers=[dict(w, route="claude:default") for w in t["workers"]])
            clean = orchestra.validate_config(config)
            self.assertTrue(clean["plan_gate"])
            research.valid_bindings(t["bindings"], clean, None, {s["id"]:s for s in result["skills"]})

    def test_private_notes_and_archival(self):
        data = self.call("note", **self.note)
        ident = data["active"]
        self.assertFalse(self.call(ws=self.other)["notes"])
        self.assertEqual(data["notes"][0]["status"], "数值一致")
        self.assertIn("1.25", research.context(self.freeze(notes=[ident]), "review"))
        self.assertTrue(self.call("archive", id=ident)["notes"][0]["archived"])
        with self.assertRaises(ValueError):
            self.freeze(notes=[ident])
        self.assertFalse(self.call("restore", id=ident)["notes"][0]["archived"])

    def test_mismatch_change_and_missing(self):
        result = self.call("note", **dict(self.note, expected="1.26"))
        self.assertEqual(result["notes"][0]["status"], "数值不符")
        self.csv.write_text("id,score\nA,1.000\nB,1.26\n")
        self.assertEqual(self.call()["notes"][0]["status"], "文件已变更")
        with self.assertRaises(ValueError):
            self.freeze(notes=[result["active"]])
        self.csv.unlink()
        self.assertEqual(self.call()["notes"][0]["status"], "来源不可用")

    def test_csv_rejects_bad_and_ambiguous_cells(self):
        for change in ({"column": "bad"}, {"row": "0"}, {"expected": "NaN"}, {"row":"4"}, {"row":""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.call("note", **dict(self.note, **change))
        self.csv.write_text("score,score\nA,1\nB,2\n")
        with self.assertRaises(ValueError):
            self.call("note", **self.note)

    def test_no_other_projects_hidden_files_or_symlinks(self):
        secret = self.home / "b/results.csv"
        secret.write_bytes(self.csv.read_bytes())
        (self.ws.project/"link.csv").symlink_to(secret)
        (self.ws.project/".hidden.csv").write_bytes(self.csv.read_bytes())
        for name in ("../b/results.csv", str(secret), "link.csv", ".hidden.csv"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.call("note", **dict(self.note, file=name))

    def test_skill_declarations_and_freeze(self):
        directory = self.home/".codex/skills/demo"
        directory.mkdir(parents=True)
        file = directory/"SKILL.md"
        file.write_bytes(md("reference-v1"))
        g = next(g for g in self.call()["skills"] if g["name"]=="guide")
        self.assertNotIn("body", g)
        self.assertEqual(g["desc"], "A local guide")
        self.assertEqual(self.call("inspect",key=g["id"])["preview"]["body"], "reference-v1")
        config = dict(bindings={"agent:codex":[g["id"]]}, versions={g["id"]:g["sha"]})
        state = self.freeze(**config)
        file.write_bytes(md("replacement"))
        self.assertNotIn("reference-v1",research.context(state,"plan","claude:default"))
        self.assertIn("reference-v1",research.context(state,"plan","codex:default"))
        with self.assertRaises(ValueError):
            self.freeze(**config)
        self.assertNotIn("reference-v1",json.dumps(research.info(state)))

    def test_scopes(self):
        self.call("enable",key="review",value=False,scope="global")
        self.call("enable",key="review",value=True,scope="project")
        enabled = lambda ws: next(g["enabled"] for g in self.call(ws=ws)["skills"] if g["id"]=="review")
        self.assertTrue(enabled(self.ws))
        row = next(g for g in self.call()["skills"] if g["id"]=="review")
        self.assertFalse(row["globalEnabled"])
        self.assertTrue(row["override"])
        self.assertFalse(enabled(self.other))
        self.call("enable",key="review",value=None,scope="project")
        self.assertFalse(enabled(self.ws))
        with self.assertRaises(ValueError):
            self.freeze(bindings={"all":["review"]})

    def test_import_preview_pin_rollback_remove(self):
        url = "https://github.com/example/demo/tree/v1/skills/sample"
        self.assertEqual(skills.github_url(url), "https://raw.githubusercontent.com/example/demo/v1/skills/sample/SKILL.md")
        for bad in ("file:///tmp/SKILL.md", "https://github.com.bad/a/b/tree/main/x",
                    "https://github.com/o/r/tree/../w", url + "?test", url.replace("tree", "blob")):
            with self.assertRaises(ValueError):
                skills.github_url(bad)
        versions = [dict(skills.parse_markdown(md("text "+v,v),"GitHub"),url=url) for v in ("1","2")]
        with patch.object(skills, "fetch", side_effect=versions):
            for item in versions:
                self.call("preview",url=url)
                with self.assertRaises(ValueError):
                    self.call("install",url=url,sha="unreviewed")
                key=self.call("install",url=url,sha=item["sha"])["active"]
        self.assertFalse(any(g["id"]==key for g in self.call(ws=self.other)["skills"]))
        result = self.call("rollback",key=key,sha=versions[1]["sha"])
        self.assertEqual(next(g["version"] for g in result["skills"] if g["id"]==key), "1")
        self.call("remove",key=key,sha=versions[0]["sha"])
        self.assertFalse(any(g["id"]==key for g in self.call()["skills"]))

    def test_save_preset_does_not_save_chat_or_permission(self):
        cfg = orchestra.default_config([])
        cfg["plan_gate"]=False
        result=self.call("saveTemplate", name="复现组", text="核对计算", config=cfg,
                         selection=dict(notes=["secret"], bindings={"worker:backend":["code"]}))
        row=result["templates"][0]
        self.assertTrue(row["config"]["plan_gate"])
        self.assertNotIn("secret",str(row))
        self.assertEqual(len(self.call(ws=self.other)["templates"]),7)
        self.assertEqual(len(self.call("deleteTemplate",id=row["id"])["templates"]),7)

    def test_search_and_source_change(self):
        run = "chat-" + uuid4().hex
        file = self.ws.state_file(run)
        file.parent.mkdir(parents=True)
        state = dict(mode="ask", task="阅读文档", next="complete", route="codex:default",
                     messages=[dict(role="user",text="阅读文档"),dict(role="ask",text="结果仅供参考")])
        write(file,state)
        hit=self.call("runs",query="仅供参考")["runs"][0]
        self.assertEqual(hit["id"],run)
        saved=self.call("note",**self.note,run=run,token=hit["token"])
        write(file,dict(state,task="revised"))
        self.assertTrue(self.call()["notes"][0]["sourceChanged"])
        with self.assertRaises(ValueError):
            self.freeze(notes=[saved["active"]])

    def test_experiment_dispatch_per_worker(self):
        f=fixtures.OrchestraTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        desk=research.get_desk(f.ws,{})
        keys={s["id"]:s["sha"] for s in desk["skills"]}
        cfg=f._cfg(critics=["codex:default"])
        bindings={"plan":["question"],"critic":["critique"],"worker:backend":["code"],
                  "worker:report":["writing"],"review":["review"]}
        job=f._req(dict(action="start", mode="orchestra", config=cfg, text="模拟实验",gate=True,
                        research=dict(template="实验",bindings=bindings,versions=keys)))
        item=f._wait(job["run"])["detail"]
        self.assertEqual(item["stage"],"confirm")
        self.assertEqual(item["research"]["template"],"实验")
        f._req(dict(action="approve",id=job["run"],token=item["token"]))
        result=f._wait(job["run"])
        self.assertEqual(result["detail"]["stage"],"complete",result["job"].get("error"))
        prompts=[p.read_text() for p in f.ws.state_file(job["run"]).parent.rglob("prompt.txt")]
        for label, method in (("当前阶段：方案起草","研究构思"),("当前阶段：方案红队审查","批判性审查"),
                              ("当前工位：后端实现","算法实现"),("当前工位：汇报撰写","科学写作"),
                              ("当前阶段：独立只读终审","同行评审")):
            matches=[p for p in prompts if label in p]
            self.assertTrue(matches,label)
            self.assertTrue(all("参考方法 · "+method in p and p.count("参考方法 ·")==1 for p in matches),label)


if __name__ == "__main__":
    unittest.main()
