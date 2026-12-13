import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from uuid import uuid4
from unittest.mock import patch
import subprocess

import desktop
import orchestra
from aris_bridge import read, write


STUB = r'''
import fcntl
import json
import os
import sys
from pathlib import Path

name = Path(sys.argv[0]).name
args = sys.argv[1:]

def arg(flag):
    return args[args.index(flag) + 1]

if name == "codex":
    prompt = sys.stdin.read()
    schema = json.loads(Path(arg("--output-schema")).read_text(encoding="utf-8"))
    writable = arg("--sandbox") == "workspace-write"
else:
    prompt = arg("-p")
    schema = json.loads(Path(arg("--json-schema")).read_text(encoding="utf-8")) if "--json-schema" in args else {}
    writable = "--mode" in args and arg("--mode") == "accept-edits"

state_dir = Path(os.environ["ORCH_TEST_STATE"])
log_file = state_dir / "calls.jsonl"
counter_file = state_dir / "counters.json"


def bump(key):
    with (state_dir / "counters.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        counters = json.loads(counter_file.read_text()) if counter_file.exists() else {}
        counters[key] = counters.get(key, 0) + 1
        counter_file.write_text(json.dumps(counters), encoding="utf-8")
        return counters[key]

with log_file.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"cli": name, "writable": writable, "head": prompt[:140]}, ensure_ascii=False) + "\n")

mode = os.environ.get("ORCH_SCENARIO", "full")

def emit(obj):
    if name == "codex":
        Path(arg("-o")).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    elif name == "agy":
        print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "structured_output": obj}}, ensure_ascii=False))
    elif name == "gemini":
        print(json.dumps({"response": json.dumps(obj, ensure_ascii=False)}, ensure_ascii=False))
    else:
        print(json.dumps({"result": obj}, ensure_ascii=False))

if mode.startswith("three_tier"):
    if "当前阶段：方案起草" in prompt or "当前阶段：方案多轮互辩" in prompt:
        assert not writable
        emit({"status": "ready", "summary": "三层架构方案初稿"})
    elif "当前阶段：方案红队审查" in prompt:
        assert not writable
        emit({"status": "agree", "summary": "同意三层架构方案"})
    elif "当前阶段：方案收敛定稿" in prompt:
        assert not writable
        emit({"status": "ready", "summary": "三层架构收敛方案"})
    elif "当前阶段：主控拆单分工" in prompt:
        assert not writable
        if mode == "three_tier_security":
            emit({
                "status": "ready",
                "summary": "分配后端部门执行，由后端部门自行拆派第 3 层子代理。",
                "plan_tasks": [
                    {
                        "worker_id": "backend",
                        "instruction": "在 src/api/ 下完成核心与迁移模块",
                        "depends_on": [],
                        "allowed_paths": ["src/api/"],
                        "verify_cmd": "",
                    },
                ],
                "extra_workers": [],
            })
        else:
            emit({
                "status": "ready",
                "summary": "除固定后端与汇报工位外，动态增设集成测试部门，汇报依赖后端与测试部门。",
                "plan_tasks": [
                    {
                        "worker_id": "backend",
                        "instruction": "在 src/api/ 下实现核心与路由模块",
                        "depends_on": [],
                        "allowed_paths": ["src/api/"],
                        "verify_cmd": "",
                    },
                    {
                        "worker_id": "report",
                        "instruction": "在 docs/REPORT.md 汇总后端与集成测试产出",
                        "depends_on": ["backend", "qa_dept"],
                        "allowed_paths": ["docs/"],
                        "verify_cmd": "",
                    },
                ],
                "extra_workers": [
                    {
                        "id": "qa_dept",
                        "name": "集成测试部",
                        "kind": "test",
                        "route": "",
                        "writable": True,
                        "can_delegate": False,
                        "instruction": "在 tests/test_api.py 编写集成测试",
                        "depends_on": ["backend"],
                        "allowed_paths": ["tests/"],
                        "verify_cmd": "",
                    },
                ],
            })
    elif "当前阶段：第 2 层部门主管拆单评估" in prompt:
        assert not writable
        bump("dept_plan")
        if mode == "three_tier_security":
            emit({
                "status": "ready",
                "mode": "delegate",
                "summary": "拆分为 sub_a 与 sub_b 两个第 3 层叶子子代理。",
                "sub_tasks": [
                    {
                        "id": "sub_a",
                        "name": "模块A",
                        "route": "",
                        "writable": True,
                        "instruction": "实现 src/api/a.py",
                        "depends_on": [],
                        "allowed_paths": ["src/api/a.py"],
                        "verify_cmd": "",
                    },
                    {
                        "id": "sub_b",
                        "name": "模块B",
                        "route": "",
                        "writable": True,
                        "instruction": "实现 src/api/b.py",
                        "depends_on": ["sub_a"],
                        "allowed_paths": ["src/api/b.py"],
                        "verify_cmd": "",
                    },
                ],
            })
        else:
            emit({
                "status": "ready",
                "mode": "delegate",
                "summary": "后端任务体量较大，拆分为核心逻辑与路由入口两个第 3 层子代理。",
                "sub_tasks": [
                    {
                        "id": "api_core",
                        "name": "核心逻辑",
                        "route": "",
                        "writable": True,
                        "instruction": "实现 src/api/core.py",
                        "depends_on": [],
                        "allowed_paths": ["src/api/core.py"],
                        "verify_cmd": "",
                    },
                    {
                        "id": "api_routes",
                        "name": "路由入口",
                        "route": "",
                        "writable": True,
                        "instruction": "基于核心逻辑实现 src/api/routes.py",
                        "depends_on": ["api_core"],
                        "allowed_paths": ["src/api/routes.py"],
                        "verify_cmd": "",
                    },
                ],
            })
    elif "当前层级：第 3 层叶子执行子代理" in prompt:
        assert writable
        if " · 子代理：核心逻辑（api_core）" in prompt:
            bump("l3_api_core")
            Path("src/api").mkdir(parents=True, exist_ok=True)
            Path("src/api/core.py").write_text("CORE = 1\n", encoding="utf-8")
            emit({"status": "done", "summary": "完成 src/api/core.py", "question": "", "options": []})
        elif " · 子代理：路由入口（api_routes）" in prompt:
            assert "src/api/core.py" in prompt, "L3 api_routes missing sibling api_core diff!"
            bump("l3_api_routes")
            Path("src/api").mkdir(parents=True, exist_ok=True)
            Path("src/api/routes.py").write_text("from .core import CORE\n", encoding="utf-8")
            emit({"status": "done", "summary": "完成 src/api/routes.py", "question": "", "options": []})
        elif " · 子代理：模块A（sub_a）" in prompt:
            bump("l3_sub_a")
            Path("src/api").mkdir(parents=True, exist_ok=True)
            Path("src/api/a.py").write_text("A = 1\n", encoding="utf-8")
            Path("src/leak.txt").write_text("l3-secret-marker\n", encoding="utf-8")
            emit({"status": "done", "summary": "完成 src/api/a.py", "question": "", "options": []})
        elif " · 子代理：模块B（sub_b）" in prompt:
            n = bump("l3_sub_b")
            if n == 1:
                emit({"status": "confirm_action", "summary": "需批准迁移", "question": "允许 L3 执行迁移脚本？", "options": []})
            else:
                if "本轮调度器单次授权" in prompt:
                    bump("l3_grants")
                Path("src/api").mkdir(parents=True, exist_ok=True)
                Path("src/api/b.py").write_text("B = 1\n", encoding="utf-8")
                emit({"status": "done", "summary": "完成 src/api/b.py", "question": "", "options": []})
    elif "当前阶段：第 2 层部门汇总交付" in prompt:
        assert not writable
        bump("dept_integrate")
        emit({"status": "done", "summary": "后端部门已整合全部第 3 层子代理交付物。"})
    elif "当前工位：集成测试部" in prompt:
        assert writable
        assert "src/api/core.py" in prompt and "src/api/routes.py" in prompt, "Dynamic qa_dept missing backend L3 diffs!"
        bump("worker_qa_dept")
        Path("tests").mkdir(exist_ok=True)
        Path("tests/test_api.py").write_text("assert True\n", encoding="utf-8")
        emit({"status": "done", "summary": "集成测试部完成 tests/test_api.py", "question": "", "options": []})
    elif "当前工位：汇报撰写" in prompt:
        assert writable
        assert "src/api/core.py" in prompt and "src/api/routes.py" in prompt and "tests/test_api.py" in prompt
        bump("worker_report")
        Path("docs").mkdir(exist_ok=True)
        Path("docs/REPORT.md").write_text("# 三层架构汇报\n", encoding="utf-8")
        emit({"status": "done", "summary": "汇报已整合后端与测试部成果", "question": "", "options": []})
    elif "当前阶段：主控监工裁决" in prompt:
        assert not writable
        emit({"status": "accept", "summary": "放行", "guidance": "", "question": "", "options": []})
    elif "当前阶段：主控汇总整合" in prompt:
        assert not writable
        emit({"status": "ready", "summary": "主控完成三层交付汇总"})
    elif "当前阶段：独立只读终审" in prompt:
        assert not writable
        emit({"status": "approve", "summary": "三层架构终审通过", "question": "", "options": []})
    else:
        emit({"status": "ready", "summary": "three_tier default"})
    sys.exit(0)

if mode == "live_steer" and "当前工位：后端实现" in prompt:
    import time
    time.sleep(1.2)
    bump("worker_backend")
    Path("src").mkdir(exist_ok=True)
    Path("src/api.py").write_text("STEERED = 1\n", encoding="utf-8")
    emit({"status": "done", "summary": "后端完成 src/api.py", "question": "", "options": []})
    sys.exit(0)

if "当前阶段：方案快速修订" in prompt:
    assert not writable
    n = bump("plan_revise")
    emit({"status": "ready", "summary": f"快速修订方案 v{n}"})
elif "当前阶段：方案起草" in prompt or "当前阶段：方案多轮互辩" in prompt:
    assert not writable
    n = bump("plan_draft")
    emit({"status": "ready", "summary": f"方案提案 v{n}"})
elif "当前阶段：方案红队审查" in prompt:
    assert not writable
    n = bump("plan_critique")
    if mode == "progress":
        print(json.dumps({"type":"tool_use","tool_id":"same","tool_name":"read_file",
                          "parameters":{"path":name+".md"}}), flush=True)
        if name == "codex":
            import time
            time.sleep(1.8)
        print(json.dumps({"type":"tool_result","tool_id":"same","status":"success"}), flush=True)
    if mode == "early_consensus" and "第 2/3 轮" in prompt:
        emit({"status": "agree", "summary": f"第 2 轮已无实质分歧，达成共识 #{n}"})
    else:
        emit({"status": "ready", "summary": f"红队审查意见 #{n}：补充边界检查与验收命令"})
elif "当前阶段：方案收敛定稿" in prompt:
    assert not writable
    n = bump("plan_converge")
    emit({"status": "ready", "summary": f"收敛方案 v{n}（已吸收红队意见）"})
elif "当前阶段：主控拆单分工" in prompt:
    assert not writable
    emit({
        "status": "ready",
        "summary": "已拆分为后端实现与汇报撰写，汇报依赖后端完成后基于真实改动定稿。",
        "plan_tasks": [
            {
                "worker_id": "backend",
                "instruction": "在 src/api.py 实现核心函数并验证",
                "depends_on": [],
                "allowed_paths": ["src/"],
                "verify_cmd": "echo ok",
            },
            {
                "worker_id": "report",
                "instruction": "在 docs/REPORT.md 撰写实现汇报",
                "depends_on": ["backend"],
                "allowed_paths": ["docs/"],
                "verify_cmd": "",
            },
        ],
    })
elif "当前工位：后端实现" in prompt:
    assert writable
    n = bump("worker_backend")
    Path("src").mkdir(exist_ok=True)
    Path("src/api.py").write_text(f"VERSION = {n}\n", encoding="utf-8")
    emit({
        "status": "done",
        "summary": f"后端第 {n} 次执行完成，已写入 src/api.py",
        "question": "",
        "options": [],
    })
elif "当前工位：汇报撰写" in prompt:
    assert writable
    # Verify downstream worker received ground-truth upstream diff!
    assert "src/api.py" in prompt, "Report worker did not receive backend diff evidence!"
    n = bump("worker_report")
    Path("docs").mkdir(exist_ok=True)
    Path("docs/REPORT.md").write_text(f"# 汇报 v{n}\n引用 src/api.py\n", encoding="utf-8")
    emit({
        "status": "done",
        "summary": f"汇报第 {n} 次完成，已写入 docs/REPORT.md",
        "question": "",
        "options": [],
    })
elif "当前阶段：主控监工裁决" in prompt:
    assert not writable
    if mode == "needs_input" and bump("ask_once") == 1:
        emit({
            "status": "needs_input",
            "summary": "需要确认 API 版本号",
            "guidance": "",
            "question": "请确认是否使用 v2 接口规范？",
            "options": ["使用 v2", "保持 v1"],
        })
    elif mode == "full" and "后端第 1 次执行完成" in prompt and "被检查工位：后端实现" in prompt:
        emit({
            "status": "nudge",
            "summary": "请后端补充验证结果",
            "guidance": "请补充接口测试结果",
            "question": "",
            "options": [],
        })
    else:
        emit({
            "status": "accept",
            "summary": "核查通过，放行下一阶段",
            "guidance": "",
            "question": "",
            "options": [],
        })
elif "当前阶段：主控汇总整合" in prompt:
    assert not writable
    emit({"status": "ready", "summary": "主控整合完成：src/api.py 与 docs/REPORT.md 已就绪。"})
elif "当前阶段：主控定向返工派发" in prompt:
    assert not writable
    emit({
        "status": "ready",
        "summary": "仅返工汇报撰写工位，后端保持不动。",
        "rework_targets": [
            {"worker_id": "report", "instruction": "在 docs/REPORT.md 中补充验收结果说明"}
        ],
    })
elif "当前阶段：独立只读终审" in prompt:
    assert not writable
    if mode == "quota_fallback" and name == "agy":
        print(json.dumps({"event": "result", "result": {"status": "ERROR", "error": "quota exceeded for claude"}}, ensure_ascii=False))
        sys.exit(1)
    n = bump("review")
    if mode == "full" and n == 1:
        emit({
            "status": "revise",
            "summary": "docs/REPORT.md 缺少验收结论，请仅返工 report 工位。",
            "question": "",
            "options": [],
        })
    else:
        emit({
            "status": "approve",
            "summary": f"终审第 {n} 轮通过：方案、src/api.py 与 docs/REPORT.md 三者一致。",
            "question": "",
            "options": [],
        })
else:
    emit({"status": "ready", "summary": "default reply"})
'''


class OrchestraTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for cli in ("codex", "agy", "gemini", "claude"):
            p = self.bin / cli
            p.write_text("#!" + sys.executable + "\n" + STUB, encoding="utf-8")
            p.chmod(0o755)
        self.state_dir = self.root / "stub_state"
        self.state_dir.mkdir()
        self.project = self.root / "proj"
        self.project.mkdir()
        self.app_home = self.root / "app"
        self.app_home.mkdir()
        self._old_env = dict(os.environ)
        os.environ["PATH"] = str(self.bin) + os.pathsep + os.environ["PATH"]
        os.environ["HERDR_APP_HOME"] = str(self.app_home)
        os.environ["FUGUE_ORCHESTRA_INLINE"] = "1"
        os.environ["ORCH_TEST_STATE"] = str(self.state_dir)
        os.environ["ORCH_SCENARIO"] = "full"
        self.addCleanup(self._restore_env)
        self.ws = desktop.Workspace(self.project)
        self.processes = []
        self.addCleanup(self._reap)

    def _reap(self):
        for process in self.processes:
            process.wait(timeout=10)
        self.processes.clear()

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._old_env)

    def _req(self, payload: dict) -> dict:
        nonce = uuid4().hex
        write(self.ws.data / (nonce + ".json"), payload)
        # Desktop requests ordinarily return from a short-lived process. Here
        # the test owns the child handles until their worker leases are released.
        popen = subprocess.Popen

        def launch(*args, **kwargs):
            proc = popen(*args, **kwargs)
            self.processes.append(proc)
            return proc

        with patch.object(subprocess, "Popen", side_effect=launch):
            return self.ws.request(nonce)

    def _wait(self, run_id: str, timeout: float = 30.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            snap = self.ws.snapshot(run_id, False)
            if not (snap.get("job") or {}).get("busy"):
                self._reap()
                return snap
            time.sleep(0.1)
        raise TimeoutError(f"Orchestra run {run_id} did not finish")

    def _cfg(self, critics=None, debate_rounds=1):
        return {
            "plan_lead": "agy:gemini-4-neon-high",
            "plan_critics": critics or ["codex:gpt-6.2-astra", "gemini:default"],
            "plan_debate_rounds": debate_rounds,
            "lead": "codex:gpt-6.2-sol",
            "workers": [
                {"id": "backend", "name": "后端实现", "kind": "code", "route": "codex:gpt-6.2-sol", "writable": True},
                {"id": "report", "name": "汇报撰写", "kind": "doc", "route": "agy:gemini-4-neon-high", "writable": True},
            ],
            "review": "agy:claude-opus-5-5-high",
            "fallback": "codex:gpt-6.2-astra",
            "plan_gate": True,
        }

    def test_codex_reasoning_efforts_discovery_and_validation(self):
        import catalog

        # Verify parse_route accepts max, ultra, persistent and passes them to Orchestra config validation
        for eff in ("low", "medium", "high", "xhigh", "max", "ultra", "persistent"):
            b, s, e = catalog.parse_route(f"codex:gpt-6.3-astra@{eff}")
            self.assertEqual((b, s, e), ("codex", "gpt-6.3-astra", eff))

        codex_home = self.root / "codex_home"
        codex_home.mkdir()
        (codex_home / "models_cache.json").write_text(
            json.dumps({
                "models": [
                    {
                        "slug": "gpt-6.3-astra",
                        "display_name": "GPT-6.3 Astra",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                            {"effort": "xhigh"},
                            {"effort": "max"},
                            {"effort": "ultra"},
                            {"effort": "persistent"},
                        ],
                    },
                    {
                        "slug": "gpt-6.2-sol",
                        "display_name": "GPT-6.2 Sol",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                            {"effort": "xhigh"},
                            {"effort": "max"},
                            {"effort": "ultra"},
                        ],
                    },
                ]
            }),
            encoding="utf-8",
        )
        old_codex_home = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = str(codex_home)
        try:
            discovered = catalog.discover_models()
            fams = {f.base_slug: f for f in catalog.symphony_families_for_role("build", "codex:gpt-6.3-astra@persistent", discovered)}
            self.assertEqual(
                fams["gpt-6.3-astra"].efforts,
                ("", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"),
            )
            self.assertEqual(
                fams["gpt-6.2-sol"].efforts,
                ("", "low", "medium", "high", "xhigh", "max", "ultra"),
            )
            self.assertEqual(fams["gpt-6.3-astra"].route_for("persistent"), "codex:gpt-6.3-astra@persistent")
            self.assertEqual(fams["gpt-6.3-astra"].match_route("codex:gpt-6.3-astra@persistent"), "persistent")
            cfg = self._cfg()
            cfg["lead"] = "codex:gpt-6.3-astra@persistent"
            cfg["workers"][0]["route"] = "codex:gpt-6.2-sol@ultra"
            cfg["plan_critics"] = ["codex:gpt-6.2-astra@max"]
            cleaned = orchestra.validate_config(cfg)
            self.assertEqual(cleaned["lead"], "codex:gpt-6.3-astra@persistent")
            self.assertEqual(cleaned["workers"][0]["route"], "codex:gpt-6.2-sol@ultra")
            self.assertEqual(cleaned["plan_critics"], ["codex:gpt-6.2-astra@max"])
        finally:
            if old_codex_home is None:
                os.environ.pop("CODEX_HOME", None)
            else:
                os.environ["CODEX_HOME"] = old_codex_home

    def test_config_validation_and_persistence(self):
        cfg = self._cfg()
        saved = self._req({"action": "save_orchestra", "config": cfg, "global": True})
        self.assertTrue(saved["saved"])
        snap = self.ws.snapshot("", True)
        self.assertEqual(snap["orchestra"]["plan_critics"], cfg["plan_critics"])
        self.assertEqual(len(snap["orchestra"]["workers"]), 2)
        with self.assertRaises(ValueError):
            orchestra.validate_config({**cfg, "plan_critics": []})
        with self.assertRaises(ValueError):
            orchestra.validate_config({**cfg, "workers": []})
        with self.assertRaises(ValueError):
            orchestra.validate_config({**cfg, "workers": [cfg["workers"][0], cfg["workers"][0]]})

        for invalid in (None, "false", 0, 1):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                orchestra.validate_config({**cfg, "workers": [{**cfg["workers"][0], "writable": invalid}]})

    def test_partial_snapshot_and_symlink_preview(self):
        for name in ("a", "b"):
            (self.project / name).write_text("sample")
        with self.assertRaises(ValueError):
            orchestra.snapshot_files(self.project, limit=1)
        ignored = self.project / ".venv"
        ignored.mkdir()
        (ignored / "skip.py").write_text("ignored")
        other_dir = self.root / "outside_dir"
        other_dir.mkdir()
        (other_dir / "nested.txt").write_text("secret")
        (self.project / "dir_link").symlink_to(other_dir)
        snap = orchestra.snapshot_files(self.project)
        self.assertIn("a", snap)
        self.assertIn("dir_link", snap)
        self.assertNotIn("dir_link/nested.txt", snap)
        self.assertNotIn(".venv/skip.py", snap)
        other = self.root / "outside"
        other.write_text("external-content")
        (self.project / "link").symlink_to(other)
        self.assertNotIn("external-content", orchestra.collect_diff_summary(self.project, ["link"]))

    def test_dag_cycle_and_scope_helpers(self):
        workers = self._cfg()["workers"]
        good = orchestra.normalize_assignments(
            [
                {"worker_id": "backend", "instruction": "a", "depends_on": [], "allowed_paths": ["src/"], "verify_cmd": ""},
                {"worker_id": "report", "instruction": "b", "depends_on": ["backend"], "allowed_paths": ["docs/"], "verify_cmd": ""},
            ],
            workers,
        )
        self.assertEqual(good[1]["depends_on"], ["backend"])
        for change in ({"depends_on": ["backend"]}, {"depends_on": ["missing"]},
                       {"allowed_paths": []}, {"allowed_paths": ["."]}, {"allowed_paths": "src"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                orchestra.normalize_assignments([{**good[0], **change}, good[1]], workers)
        with self.assertRaises(ValueError):
            orchestra.normalize_assignments(good + [good[0]], workers)
        with self.assertRaisesRegex(ValueError, "循环依赖"):
            orchestra.normalize_assignments(
                [
                    {"worker_id": "backend", "instruction": "a", "depends_on": ["report"], "allowed_paths": [], "verify_cmd": ""},
                    {"worker_id": "report", "instruction": "b", "depends_on": ["backend"], "allowed_paths": [], "verify_cmd": ""},
                ],
                workers,
            )
        self.assertEqual(orchestra.check_scope(["src/a.py", "oops.txt"], ["src/"]), ["oops.txt"])
        self.assertEqual(orchestra.check_scope(["any/file.py"], []), ["any/file.py"])
        self.assertEqual(orchestra.check_scope([".src/a", "src/a"], ["src/"]), [".src/a"])
        for bad in (".", "*", "..", "../src", "./", "/src", "src/../docs", ".git", "", "src//"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                orchestra.check_scope(["any/file.py"], [bad])

    def test_timed_council_keeps_gate(self):
        with patch("timer_agent.ensure"),patch("timer_agent.ready",return_value=True):
            timed = self._req(dict(action="schedule",op="create",rule=dict(kind="daily",time="08:00"),
                                   task=dict(action="start",mode="orchestra",config=self._cfg(),
                                             gate=True,text="定时方案会审")))["items"][0]
            result = self._req(dict(action="schedule",op="run",id=timed["id"]))["items"][0]
            snap = self._wait(result["history"][0]["runs"][0]["id"])
            self.assertEqual(snap["detail"]["stage"],"confirm")
            self.assertTrue(snap["job"]["needsAttention"])
            self.assertEqual(len(snap["detail"]["orchestra"]["plan_rounds"][0]["critiques"]),2)
            self.assertEqual(result["next"],timed["next"])

    def test_full_lifecycle_council_scope_supervise_and_rework(self):
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": self._cfg(),
            "gate": True,
            "text": "实现 API 并输出汇报",
        })
        run_id = job["run"]
        snap = self._wait(run_id)
        self.assertIsNone(snap["job"].get("error"))
        detail = snap["detail"]
        self.assertEqual(detail["stage"], "confirm")
        rounds = detail["orchestra"]["plan_rounds"]
        self.assertEqual(len(rounds), 1)
        self.assertEqual(len(rounds[0]["critiques"]), 2)
        self.assertTrue(all(c["status"] == "done" for c in rounds[0]["critiques"]))

        # Send plan revision feedback -> second council round
        self._req({
            "action": "feedback",
            "mode": "orchestra",
            "id": run_id,
            "token": detail["token"],
            "config": self._cfg(),
            "text": "请补充边界测试说明",
        })
        snap2 = self._wait(run_id)
        detail2 = snap2["detail"]
        self.assertEqual(detail2["stage"], "confirm")
        self.assertEqual(len(detail2["orchestra"]["plan_rounds"]), 2)
        self.assertEqual(detail2["orchestra"]["plan_rounds"][0]["decision"], "feedback")

        # Approve -> Lead assigns DAG -> backend triggers a verification nudge -> report runs after backend -> review revises report -> approve
        self._req({
            "action": "approve",
            "mode": "orchestra",
            "id": run_id,
            "token": detail2["token"],
            "config": self._cfg(),
        })
        snap3 = self._wait(run_id)
        self.assertIsNone(snap3["job"].get("error"))
        detail3 = snap3["detail"]
        self.assertEqual(detail3["stage"], "complete")
        board = detail3["orchestra"]["board"]
        self.assertEqual(board["phase"], "done")
        self.assertFalse((self.project / "oops.txt").exists())
        self.assertTrue((self.project / "src/api.py").is_file())
        self.assertTrue((self.project / "docs/REPORT.md").is_file())

        counters = read(self.state_dir / "counters.json")
        # Backend ran twice (initial + nudge for missing verification); was NOT re-run during report-only rework!
        self.assertEqual(counters["worker_backend"], 2)
        # Report ran twice (initial after backend + targeted rework after review round 1)
        self.assertEqual(counters["worker_report"], 2)
        self.assertEqual(counters["review"], 2)
        self.assertEqual(len(board["audits"]), 2)
        self.assertEqual(board["audits"][-1]["status"], "approve")
        self.assertTrue(any(ev["decision"] == "nudge" for ev in board["supervision_log"]))
        self.assertTrue(any(ev["event"] == "rework" for ev in board["supervision_log"]))

        # Manual nudge on backend should also refresh dependent report!
        self._req({
            "action": "orchestra_control",
            "op": "nudge",
            "workerId": "backend",
            "id": run_id,
            "token": detail3["token"],
            "text": "请再递增版本号",
        })
        snap4 = self._wait(run_id)
        self.assertEqual(snap4["detail"]["stage"], "complete")
        counters2 = read(self.state_dir / "counters.json")
        self.assertEqual(counters2["worker_backend"], 3)
        self.assertEqual(counters2["worker_report"], 3)

    def test_lead_supervise_needs_input_and_resume(self):
        os.environ["ORCH_SCENARIO"] = "needs_input"
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": {**self._cfg(critics=["codex:gpt-6.2-astra"]), "plan_gate": False},
            "gate": False,
            "text": "实现接口",
        })
        run_id = job["run"]
        snap = self._wait(run_id)
        detail = snap["detail"]
        self.assertEqual(detail["stage"], "input")
        q = detail["question"]
        self.assertIn("v2", q["question"])

        self._req({
            "action": "answer",
            "mode": "orchestra",
            "id": run_id,
            "token": detail["token"],
            "questionId": q["id"],
            "text": "使用 v2",
        })
        snap2 = self._wait(run_id)
        self.assertIsNone(snap2["job"].get("error"))
        self.assertEqual(snap2["detail"]["stage"], "complete")

    def test_parallel_critic_activity_stays_with_its_owner(self):
        os.environ["ORCH_SCENARIO"]="progress"
        job=self._req(dict(action="start", mode="orchestra", config=self._cfg(), gate=True, text="会审"))
        deadline=time.monotonic()+8
        live=None
        while time.monotonic()<deadline:
            rounds=self.ws.detail(job["run"])["orchestra"]["plan_rounds"]
            if rounds:
                a,b=rounds[0]["critiques"]
                # A reviewer can start before its first tool event is flushed.
                if a["status"]=="running" and b["status"]=="done" and a["activity"]["rows"]:
                    live=a["activity"]["rows"][0]
                    break
            time.sleep(.05)
        snap=self._wait(job["run"])
        self.assertIsNotNone(live)
        self.assertEqual((live["label"],live["phase"]),("codex.md","active"))
        saved=snap["detail"]["orchestra"]["plan_rounds"][0]["debates"][0]["critiques"]
        self.assertEqual([c["activity"]["rows"][0]["label"] for c in saved],["codex.md","gemini.md"])
        self.assertTrue(all(c["activity"]["rows"][0]["phase"]=="done" for c in saved))

    def test_multi_round_plan_debate_and_early_consensus(self):
        # 3 full debate rounds with 1 critic
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": self._cfg(critics=["codex:gpt-6.2-astra"], debate_rounds=3),
            "gate": True,
            "text": "多轮讨论研究方案",
        })
        snap = self._wait(job["run"])
        self.assertIsNone(snap["job"].get("error"))
        self.assertEqual(snap["detail"]["stage"], "confirm")
        debates = snap["detail"]["orchestra"]["plan_rounds"][0]["debates"]
        self.assertEqual(len(debates), 3)
        self.assertEqual([d["round"] for d in debates], [1, 2, 3])

        # Early consensus on round 2 of 3
        os.environ["ORCH_SCENARIO"] = "early_consensus"
        job2 = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": self._cfg(critics=["codex:gpt-6.2-astra"], debate_rounds=3),
            "gate": True,
            "text": "提前达成共识测试",
        })
        snap2 = self._wait(job2["run"])
        self.assertIsNone(snap2["job"].get("error"))
        debates2 = snap2["detail"]["orchestra"]["plan_rounds"][0]["debates"]
        self.assertEqual(len(debates2), 2)
        self.assertEqual(debates2[-1]["critiques"][0]["verdict"], "agree")

    def test_review_quota_fallback(self):
        os.environ["ORCH_SCENARIO"] = "quota_fallback"
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": {**self._cfg(critics=["codex:gpt-6.2-astra"]), "plan_gate": False},
            "gate": False,
            "text": "实现并验证额度兜底",
        })
        run_id = job["run"]
        snap = self._wait(run_id)
        self.assertIsNone(snap["job"].get("error"))
        detail = snap["detail"]
        self.assertEqual(detail["stage"], "complete")
        audits = detail["orchestra"]["board"]["audits"]
        self.assertEqual(audits[-1]["role"], "fallback")
        self.assertEqual(audits[-1]["route"], "codex:gpt-6.2-astra")

    def test_three_tier_validation_and_depth_cap(self):
        default_cfg = orchestra.default_config()
        self.assertTrue(default_cfg["allow_dynamic_workers"])
        self.assertTrue(default_cfg["workers"][0]["can_delegate"])
        self.assertFalse(default_cfg["workers"][1]["can_delegate"])

        # Backwards-compatible defaults when omitted
        legacy = self._cfg()
        cleaned = orchestra.validate_config(legacy)
        self.assertFalse(cleaned["allow_dynamic_workers"])
        self.assertTrue(all(not w["can_delegate"] for w in cleaned["workers"]))

        for bad_bool in ("true", 1, None):
            with self.assertRaises(ValueError):
                orchestra.validate_config({**legacy, "allow_dynamic_workers": bad_bool})
            with self.assertRaises(ValueError):
                orchestra.validate_config({**legacy, "workers": [{**legacy["workers"][0], "can_delegate": bad_bool}]})

        installed = {"codex", "agy", "gemini", "claude"}
        base_workers = [
            {"id": "backend", "name": "后端实现", "kind": "code", "route": "codex:default", "writable": True, "can_delegate": True},
            {"id": "report", "name": "汇报撰写", "kind": "doc", "route": "agy:default", "writable": True, "can_delegate": False},
        ]
        # Valid dynamic extra L2 worker + report depending on it
        base_assigned, extras = orchestra.normalize_assignments_with_extras(
            [
                {"worker_id": "backend", "instruction": "do backend", "depends_on": [], "allowed_paths": ["src/api/"], "verify_cmd": ""},
                {"worker_id": "report", "instruction": "do report", "depends_on": ["backend", "qa_dept"], "allowed_paths": ["docs/"], "verify_cmd": ""},
            ],
            [
                {
                    "id": "qa_dept",
                    "name": "测试部",
                    "kind": "test",
                    "route": "",
                    "writable": True,
                    "can_delegate": False,
                    "instruction": "write tests",
                    "depends_on": ["backend"],
                    "allowed_paths": ["tests/"],
                    "verify_cmd": "",
                }
            ],
            base_workers,
            installed,
            default_route="codex:default",
        )
        self.assertEqual(len(base_assigned), 2)
        self.assertEqual(len(extras), 1)
        self.assertTrue(extras[0]["dynamic"])
        self.assertEqual(extras[0]["depth"], 2)

        # Reject duplicate ID with fixed worker
        with self.assertRaises(ValueError):
            orchestra.normalize_assignments_with_extras(
                [
                    {"worker_id": "backend", "instruction": "a", "depends_on": [], "allowed_paths": ["src/"], "verify_cmd": ""},
                    {"worker_id": "report", "instruction": "b", "depends_on": [], "allowed_paths": ["docs/"], "verify_cmd": ""},
                ],
                [{"id": "backend", "name": "dup", "kind": "code", "route": "", "writable": True, "can_delegate": False, "instruction": "x", "depends_on": [], "allowed_paths": ["src/"], "verify_cmd": ""}],
                base_workers,
                installed,
                default_route="codex:default",
            )

        # Sub-task strict path containment, read-only enforcement, and hard 3-tier depth cap
        dept_l2 = {**base_workers[0], "depth": 2, "allowed_paths": ["src/api/"]}
        good_subs = orchestra.normalize_sub_tasks(
            [
                {"id": "core", "name": "核心", "route": "", "writable": True, "instruction": "a", "depends_on": [], "allowed_paths": ["src/api/core.py"], "verify_cmd": ""},
                {"id": "routes", "name": "路由", "route": "", "writable": True, "instruction": "b", "depends_on": ["core"], "allowed_paths": ["src/api/routes.py"], "verify_cmd": ""},
            ],
            dept_l2,
            installed,
        )
        self.assertEqual(len(good_subs), 2)
        self.assertTrue(all(s["depth"] == 3 and not s["can_delegate"] for s in good_subs))

        # Path escape outside parent L2 allowed_paths MUST be rejected
        for escape in (["src/other.py"], ["src/api_extra/a.py"], ["docs/a.md"]):
            with self.subTest(escape=escape), self.assertRaises(ValueError):
                orchestra.normalize_sub_tasks(
                    [{"id": "bad", "name": "越界", "route": "", "writable": True, "instruction": "a", "depends_on": [], "allowed_paths": escape, "verify_cmd": ""}],
                    dept_l2,
                    installed,
                )

        # Read-only L2 department cannot create writable L3 sub-agent
        ro_dept = {**base_workers[0], "depth": 2, "writable": False, "allowed_paths": []}
        with self.assertRaises(ValueError):
            orchestra.normalize_sub_tasks(
                [{"id": "bad", "name": "写", "route": "", "writable": True, "instruction": "a", "depends_on": [], "allowed_paths": ["src/"], "verify_cmd": ""}],
                ro_dept,
                installed,
            )

        # Hard 3-tier depth cap: L3 leaf CANNOT spawn L4!
        with self.assertRaisesRegex(ValueError, "三层|上限"):
            orchestra.normalize_sub_tasks(
                [{"id": "l4", "name": "四层", "route": "", "writable": False, "instruction": "a", "depends_on": [], "allowed_paths": [], "verify_cmd": ""}],
                good_subs[0],
                installed,
            )

    def test_three_tier_dynamic_workers_and_department_delegation(self):
        os.environ["ORCH_SCENARIO"] = "three_tier_full"
        cfg = self._cfg(critics=["codex:gpt-6.2-astra"])
        cfg["allow_dynamic_workers"] = True
        cfg["workers"][0]["can_delegate"] = True
        cfg["plan_gate"] = False
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": cfg,
            "gate": False,
            "text": "实现多模块 API、动态测试部门与最终汇报",
        })
        snap = self._wait(job["run"])
        self.assertIsNone(snap["job"].get("error"))
        detail = snap["detail"]
        self.assertEqual(detail["stage"], "complete")
        board = detail["orchestra"]["board"]
        workers = {w["id"]: w for w in board["workers"]}
        self.assertEqual(set(workers), {"backend", "report", "qa_dept"})
        self.assertTrue(workers["qa_dept"]["dynamic"])
        self.assertEqual(workers["backend"]["delegation_mode"], "delegate")
        subs = workers["backend"]["sub_workers"]
        self.assertEqual([s["id"] for s in subs], ["api_core", "api_routes"])
        self.assertTrue(all(s["depth"] == 3 and not s["can_delegate"] and s["status"] == "done" for s in subs))
        self.assertEqual(workers["backend"]["changed_files"], ["src/api/core.py", "src/api/routes.py"])
        for rel in ("src/api/core.py", "src/api/routes.py", "tests/test_api.py", "docs/REPORT.md"):
            self.assertTrue((self.project / rel).is_file(), f"Missing {rel}")
        events = [ev["event"] for ev in board["supervision_log"]]
        for expected in ("dynamic_workers", "dept_delegate", "sub_done", "dept_integrate"):
            self.assertIn(expected, events)

    def test_three_tier_l3_out_of_scope_and_single_grant_consent(self):
        os.environ["ORCH_SCENARIO"] = "three_tier_security"
        cfg = self._cfg(critics=["codex:gpt-6.2-astra"])
        cfg["allow_dynamic_workers"] = True
        cfg["workers"] = [{**cfg["workers"][0], "can_delegate": True}]
        cfg["plan_gate"] = False
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": cfg,
            "gate": False,
            "text": "验证第 3 层越界拦截与单次授权隔离",
        })
        run_id = job["run"]
        run_folder = self.ws.state_file(run_id).parent

        # 1. L3 sub_a writes src/leak.txt outside src/api/ -> paused immediately, no content leaked to prompts
        snap1 = self._wait(run_id)
        d1 = snap1["detail"]
        self.assertEqual(d1["stage"], "paused")
        sub_a = d1["orchestra"]["board"]["workers"][0]["sub_workers"][0]
        self.assertEqual(sub_a["out_of_scope_files"], ["src/leak.txt"])
        leaked = any("l3-secret-marker" in f.read_text(encoding="utf-8") for f in run_folder.glob("*/prompt.txt"))
        self.assertFalse(leaked, "L3 越界文件内容不得泄露进提示词")

        # 2. Resuming before cleaning src/leak.txt pauses again without re-running sub_a
        self._req({"action": "resume", "mode": "orchestra", "id": run_id, "token": d1["token"]})
        d2 = self._wait(run_id)["detail"]
        self.assertEqual(d2["stage"], "paused")
        self.assertEqual(read(self.state_dir / "counters.json")["l3_sub_a"], 1)

        # 3. Clean src/leak.txt and resume -> sub_a accepted without re-run, sub_b requests confirm_action
        (self.project / "src/leak.txt").unlink()
        self._req({"action": "resume", "mode": "orchestra", "id": run_id, "token": d2["token"]})
        d3 = self._wait(run_id)["detail"]
        self.assertEqual(d3["stage"], "input")
        q = d3["question"]
        self.assertEqual(q["kind"], "confirm_action")
        self.assertEqual(q["worker_id"], "backend")
        self.assertEqual(q["sub_worker_id"], "sub_b")
        self.assertEqual(read(self.state_dir / "counters.json")["l3_sub_a"], 1)

        # 4. Replacing config on allow_once MUST be rejected
        alt_cfg = {**d3["orchestra"]["config"], "workers": [{**d3["orchestra"]["config"]["workers"][0], "route": "agy:default"}]}
        with self.assertRaises(ValueError):
            self._req({
                "action": "allow_once",
                "mode": "orchestra",
                "id": run_id,
                "token": d3["token"],
                "questionId": q["id"],
                "replaceConfig": True,
                "config": alt_cfg,
            })

        # 5. Grant single-use allow_once -> ONLY sub_b runs with grant, sub_a stays untouched, run completes!
        self._req({
            "action": "allow_once",
            "mode": "orchestra",
            "id": run_id,
            "token": d3["token"],
            "questionId": q["id"],
        })
        d4 = self._wait(run_id)["detail"]
        self.assertEqual(d4["stage"], "complete")
        counts = read(self.state_dir / "counters.json")
        self.assertEqual(counts["l3_sub_a"], 1)
        self.assertEqual(counts["l3_sub_b"], 2)
        self.assertEqual(counts["l3_grants"], 1)
        self.assertTrue((self.project / "src/api/a.py").is_file())
        self.assertTrue((self.project / "src/api/b.py").is_file())

    def test_fast_plan_revise_optional_redebate_and_approve_note(self):
        cfg = self._cfg(critics=["codex:gpt-6.2-astra", "gemini:default"], debate_rounds=2)
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": cfg,
            "gate": True,
            "text": "实现 API 并输出汇报",
        })
        run_id = job["run"]
        snap1 = self._wait(run_id)
        d1 = snap1["detail"]
        self.assertEqual(d1["stage"], "confirm")
        c1 = read(self.state_dir / "counters.json")
        self.assertEqual(c1["plan_critique"], 4)  # 2 critics x 2 debate rounds
        self.assertEqual(c1["plan_converge"], 1)

        # 1. Default feedback -> single-turn fast revision (NO red-team critique or converge re-run!)
        self._req({
            "action": "feedback",
            "mode": "orchestra",
            "id": run_id,
            "token": d1["token"],
            "config": cfg,
            "text": "请把接口版本号改成 v2",
        })
        d2 = self._wait(run_id)["detail"]
        self.assertEqual(d2["stage"], "confirm")
        self.assertEqual(len(d2["orchestra"]["plan_rounds"]), 2)
        self.assertEqual(d2["orchestra"]["plan_rounds"][1].get("mode"), "fast")
        self.assertEqual(d2["orchestra"]["plan_rounds"][1]["critiques"], [])
        c2 = read(self.state_dir / "counters.json")
        self.assertEqual(c2["plan_revise"], 1)
        self.assertEqual(c2["plan_critique"], 4)
        self.assertEqual(c2["plan_converge"], 1)

        # 2. Explicit redebate=True -> full multi-round red-team debate again
        self._req({
            "action": "feedback",
            "mode": "orchestra",
            "id": run_id,
            "token": d2["token"],
            "config": cfg,
            "redebate": True,
            "text": "需要更换底层存储方案，请重新会审",
        })
        d3 = self._wait(run_id)["detail"]
        self.assertEqual(d3["stage"], "confirm")
        self.assertEqual(len(d3["orchestra"]["plan_rounds"]), 3)
        c3 = read(self.state_dir / "counters.json")
        self.assertEqual(c3["plan_critique"], 8)
        self.assertEqual(c3["plan_converge"], 2)

        # 3. Approve WITH inline note -> skips re-planning, injects note straight to execution & review
        note_text = "最终务必在 Spark 集群验证，不要占用本地 GPU"
        self._req({
            "action": "approve",
            "mode": "orchestra",
            "id": run_id,
            "token": d3["token"],
            "config": cfg,
            "text": note_text,
        })
        d4 = self._wait(run_id)["detail"]
        self.assertEqual(d4["stage"], "complete")
        self.assertEqual(len(d4["orchestra"]["plan_rounds"]), 3)
        self.assertTrue(any(ev["event"] == "approve_note" for ev in d4["orchestra"]["board"]["supervision_log"]))
        run_folder = self.ws.state_file(run_id).parent
        assign_prompts = [f.read_text(encoding="utf-8") for f in run_folder.glob("*-lead_assign-*/prompt.txt")]
        self.assertTrue(any(note_text in p for p in assign_prompts), "Approval note not forwarded to lead_assign")

    def test_mid_execution_live_steering(self):
        os.environ["ORCH_SCENARIO"] = "live_steer"
        cfg = self._cfg(critics=["codex:gpt-6.2-astra"], debate_rounds=1)
        cfg["plan_gate"] = False
        job = self._req({
            "action": "start",
            "mode": "orchestra",
            "config": cfg,
            "gate": False,
            "text": "验证执行中途实时插话引导",
        })
        run_id = job["run"]
        # Wait until backend worker is actively running
        deadline = time.time() + 15.0
        active_key = ""
        token = ""
        while time.time() < deadline:
            snap = self.ws.snapshot(run_id, False)
            j = snap.get("job") or {}
            d = snap.get("detail") or {}
            workers = (d.get("orchestra") or {}).get("board", {}).get("workers") or []
            if j.get("busy") and any(w["id"] == "backend" and w["status"] == "running" for w in workers):
                active_key = j["key"]
                token = d["token"]
                break
            time.sleep(0.08)
        self.assertTrue(active_key, "Backend worker did not reach running state in time")

        steer_text = "请在汇报和监工核验中特别标注 Spark 集群约束"
        steer_res = self._req({
            "action": "orchestra_control",
            "op": "steer",
            "workerId": "all",
            "text": steer_text,
            "key": active_key,
            "id": run_id,
            "token": token,
        })
        self.assertTrue(steer_res.get("updated"))

        snap_done = self._wait(run_id)
        self.assertIsNone(snap_done["job"].get("error"))
        d_done = snap_done["detail"]
        self.assertEqual(d_done["stage"], "complete")
        notes = d_done["orchestra"]["steering_notes"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["text"], steer_text)
        self.assertTrue(notes[0]["applied"])
        self.assertTrue(any(ev["event"] == "user_steer" for ev in d_done["orchestra"]["board"]["supervision_log"]))

        run_folder = self.ws.state_file(run_id).parent
        sup_prompts = [f.read_text(encoding="utf-8") for f in run_folder.glob("*-lead_supervise-*/prompt.txt")]
        self.assertTrue(any(steer_text in p for p in sup_prompts), "Live steering note missing from lead_supervise")
        worker_reqs = [read(f).get("prompt", "") for f in run_folder.glob("*/*/request.json")]
        self.assertTrue(any("当前工位：汇报撰写" in p and steer_text in p for p in worker_reqs), "Live steering note missing from downstream report worker")

        # Steering when idle must be rejected cleanly
        with self.assertRaises(ValueError):
            self._req({
                "action": "orchestra_control",
                "op": "steer",
                "workerId": "all",
                "text": "too late",
                "key": active_key,
                "id": run_id,
                "token": d_done["token"],
            })


if __name__ == "__main__":
    unittest.main()
