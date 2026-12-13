"""Exercise native command boundaries, Symphony 2D model families, thinking stream, and layered board."""
import fcntl
import json
import os
import pty
import struct
import termios
import select
import time
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from aris_bridge import collect_aris_board, emit_herdr_status
from catalog import PRESETS, SYMPHONY_FAMILIES, discover_models, format_route_display, parse_route, symphony_families_for_role
from providers import _classify_event_obj, decode_envelope
from tui import SLASH_COMMANDS, render_layered_board, render_pixel_logo, render_startup_banner, shimmer_text

FAKE = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
def arg(k): return args[args.index(k)+1]
if name == "agy" and args[:1] == ["usage"]:
    fraction = float(Path("remaining").read_text()) if Path("remaining").is_file() else 1
    five_h = float(Path("remaining_5h").read_text()) if Path("remaining_5h").is_file() else 1
    groups = [{"name":"Gemini Models","buckets":[{"id":"gemini-weekly","window":"weekly","remaining_fraction":0}]},
              {"name":"Claude and GPT models","buckets":[
                  {"id":"3p-weekly","window":"weekly","remaining_fraction":fraction},
                  {"id":"3p-5h","window":"5h","remaining_fraction":five_h}
              ]}]
    print(json.dumps({"status":"SUCCESS","command":{"data":{"groups":groups}}}))
    sys.exit(0)
if name == "agy" and args[:1] == ["models"]:
    print("gemini-4-neon-high             Gemini 4 Neon (High)\\nclaude-opus-5-5-high           Claude Opus 5.5 (High)")
    sys.exit(0)
plan = Path('scenario.json')
steps = json.loads(plan.read_text())
step = steps.pop(0)
plan.write_text(json.dumps(steps))
assert step[0] == name, (step, name)
expected_model = step[1]
expected_effort = ""
if "@" in expected_model:
    expected_model, expected_effort = expected_model.split("@", 1)
if expected_model != "default":
    assert arg("--model") == expected_model, args
if expected_effort:
    if name == "codex":
        assert f'model_reasoning_effort="{expected_effort}"' in args, args
    elif name == "agy":
        assert arg("--effort") == expected_effort, args
elif name == "codex":
    assert not any(a.startswith("model_reasoning_effort=") for a in args), args
data = step[2]
with open("calls", "a") as f: print(name, step[1], data, file=f)
if name == "agy":
    assert "--dangerously-skip-permissions" not in args
    allow = json.loads(arg("--settings"))["permissions"]["allow"]
    expected = ["batch_search", "quick_outline", "read_slices"]
    if arg("--mode") == "accept-edits":
        expected += ["apply_edits", "run_checks"]
    assert allow == ["mcp(agy-fast_fast/" + tool + ")" for tool in expected], allow
    if data == "denied":
        print(json.dumps({"event":"result","result":{"status":"SUCCESS","response":"",
            "denied_actions":[{"action":"mcp","display_name":"McpAgy-fastFastBatchSearch"}]}}))
        sys.exit(0)
    if data == "headless":
        print('a tool required the "mcp" permission that headless mode cannot prompt for', file=sys.stderr)
        sys.exit(0)
if name == "agy" and data in ("quota","auth","rate"):
    msg = {"quota":"model quota exhausted","auth":"authentication required","rate":"429 too many requests"}[data]
    print(json.dumps({"type":"result","status":"ERROR","error":msg}))
    sys.exit(1)
result = {"status":data, "summary":step[3] if len(step)>3 else "测试证据 " + data}
if data in ("needs_input","confirm_action"):
    if len(step)>4: result.update(question=step[4], options=step[5])
    if name=="codex":
        schema=json.loads(Path(arg("--output-schema")).read_text())
        assert set(schema["required"])=={"status","summary","question","options"}
        assert "needs_input" in sys.stdin.read()
if data == "done": Path("product.txt").write_text("changed")
if data == "approve": assert Path("product.txt").read_text() == "changed"
if name == "codex":
    assert "--json" in args
    assert arg("--sandbox") == ("read-only" if data in ("ready","approve","revise","schedule","finished") else "workspace-write")
    assert data in json.loads(Path(arg("--output-schema")).read_text())["properties"]["status"]["enum"]
    print(json.dumps({"type":"item.started","item":{"type":"reasoning","text":"梳理代码改动..."}}), flush=True)
    Path(arg("-o")).write_text(json.dumps(result))
elif name == "agy":
    assert arg("--mode") == ("accept-edits" if data in ("blocked","done","confirm_action") or (data=="needs_input" and "writable" in step) else "plan")
    assert arg("--output-format") == "stream-json"
    print(json.dumps({"type":"step_update","step_type":"thinking","thinking":"正在检查实现方案..."}), flush=True)
    print(json.dumps({"event":"result","result":{"status":"SUCCESS","structured_output":result}}), flush=True)
elif name == "claude":
    assert arg("--permission-mode") == ("acceptEdits" if data in ("blocked","done","confirm_action") or (data=="needs_input" and "writable" in step) else "plan")
    assert arg("--output-format") == "stream-json" and "--verbose" in args
    print(json.dumps({"type":"assistant","message":{"content":[{"type":"thinking","thinking":"HIDDEN"},
        {"type":"tool_use","id":"one","name":"Read","input":{"file_path":"/HIDDEN/notes.md"}}]}}))
    print(json.dumps({"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"one","content":"HIDDEN"}]}}))
    print(json.dumps({"type":"result","structured_output":result}))
else:
    assert "--approval-mode" in args and arg("--output-format") == "stream-json"
    print(json.dumps({"type":"message","role":"assistant","content":"HIDDEN"}))
    print(json.dumps({"type":"tool_use","tool_name":"run_shell_command","tool_id":"one","parameters":{"command":"nvidia-smi HIDDEN"}}))
    print(json.dumps({"type":"tool_result","tool_id":"one","status":"error","output":"HIDDEN"}))
    print(json.dumps({"type":"message","role":"user","content":"HIDDEN"}))
    for chunk in (json.dumps(result)[:7],json.dumps(result)[7:]):
        print(json.dumps({"type":"message","role":"assistant","delta":True,"content":chunk}))
    print(json.dumps({"type":"result","status":"success"}))
'''

P = ["agy", "gemini-4-neon-high", "ready"]
SOL = "gpt-6.2-sol"
ASTRA = "gpt-6.2-astra"
CLAUDE = "claude-opus-5-5-high"
B = ["codex", SOL, "done"]
R = ["agy", CLAUDE, "approve"]


class FlowTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "项目 with spaces"
        self.project.mkdir()
        fakebin = Path(tmp.name) / "bin"
        fakebin.mkdir()
        for name in ("gemini", "codex", "agy", "claude"):
            path = fakebin / name
            path.write_text(FAKE)
            path.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": str(fakebin) + os.pathsep + os.environ["PATH"],
            "HERDR_APP_HOME": str(Path(tmp.name) / "herdr"),
        }

    def cli(self, *args, code=0, stdin=None):
        proc = subprocess.run(
            [sys.executable, "-B", str(BASE / "workflow.py"), *args],
            input=stdin or "",
            timeout=20,
            cwd=self.project,
            env=self.env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc

    def scenario(self, steps):
        (self.project / "scenario.json").write_text(json.dumps(steps))

    def saved(self):
        path, = self.project.glob(".herdr-flow/runs/*/state.json")
        return path.parent.name, json.loads(path.read_text())

    def test_question_retains_checkpoint_on_eof(self):
        self.scenario([P, ["codex",SOL,"needs_input","构建已完成","部署到哪里？",["仅本地","远程测试"]], B, R])
        self.cli("run","生成应用",stdin="\n",code=2)
        rid,state=self.saved()
        self.assertEqual(state["next"],"input")
        self.cli("resume",rid,code=2)
        self.assertEqual(self.saved()[1]["pending_question"],state["pending_question"])
        self.cli("resume",rid,stdin="1\n")
        self.assertEqual(self.saved()[1]["history"][1]["answer"],"仅本地")

    def test_gate_full_plan_eof_and_resume(self):
        lines = [f"步骤 {i}" for i in range(40)]
        self.scenario([[*P, "\n".join(lines)], B, R])
        out = self.cli("run", "默认必须确认", code=2)
        rid, state = self.saved()
        self.assertTrue(state["plan_gate"])
        self.assertEqual(state["next"], "confirm")
        self.assertIn("步骤 39", out.stdout)
        self.assertFalse((self.project / "product.txt").exists())
        board = collect_aris_board(self.project)
        self.assertIn("等待确认", render_layered_board(self.project, board, state["routes"], state))
        self.assertIn("等待确认", board["tasks"][0]["next_authorized"])
        self.assertEqual([r["recorded_status"] for r in board["roles"] if r["id"] == "build"], ["idle"])
        self.cli(stdin="/gate off\nq\n")
        out = self.cli("resume", rid, "--current-models", stdin="/pause\n", code=2)
        self.assertIn("步骤 39", out.stdout)
        self.assertEqual(self.saved()[1]["next"], "confirm")
        self.cli("resume", rid, stdin="\n")
        _, state = self.saved()
        self.assertEqual(state["next"], "complete")
        self.assertEqual([h["role"] for h in state["history"]], ["plan", "build", "review"])
        self.assertEqual(state["history"][0]["decision"], "approved")

    def test_gate_multiturn_only_latest_reaches_build_and_review(self):
        final = "第3稿\n" + "x" * 12500 + "\n测试尾部不能截断"
        self.scenario([[*P, "旧稿A"], [*P, "旧稿B"], [*P, final], B, R])
        out = self.cli("run", "新增缓存", stdin="不用数据库\n兼容旧版吗？\n确认通过\n")
        rid, state = self.saved()
        self.assertEqual(state["next"], "complete")
        self.assertIn("第 3 版", out.stdout)
        self.assertIn("测试尾部不能截断", out.stdout)
        run = self.project / ".herdr-flow/runs" / rid
        prompts = [f.read_text() for f in sorted(run.glob("*/prompt.txt"))]
        self.assertEqual(len(prompts), 5)
        for phrase in ("原始任务", "新增缓存", "旧稿B", "不用数据库", "兼容旧版吗？"):
            self.assertIn(phrase, prompts[2])
        for prompt in prompts[3:]:
            self.assertNotIn("旧稿A", prompt)
            self.assertNotIn("旧稿B", prompt)
            self.assertNotIn(state["history"][0]["note"], prompt)
            self.assertIn(final, prompt)
        self.assertIn("不用数据库", (run / "TIMELINE.md").read_text())
        self.assertEqual([x.get("decision") for x in state["history"][:3]], ["feedback", "feedback", "approved"])

    def test_cancel_is_terminal_and_preserves_history(self):
        self.scenario([P, P])
        self.cli("run", "取消测试", stdin="修改边界\n/cancel\n")
        rid, state = self.saved()
        self.assertEqual(state["next"], "cancelled")
        self.assertEqual([x["role"] for x in state["history"]], ["plan", "plan"])
        self.assertFalse((self.project / "product.txt").exists())
        self.assertFalse(collect_aris_board(self.project)["tasks"][0]["active"])
        self.cli("resume", rid, code=1, stdin="\n")
        self.cli("drop", "--all")
        self.assertEqual(self.saved()[1]["next"], "cancelled")

    def test_gate_planner_retry_keeps_feedback_and_gate(self):
        self.scenario([P, ["agy", "gemini-4-neon-high", "auth"]])
        self.cli("run", "任务", stdin="改用标准库\n", code=1)
        rid, state = self.saved()
        self.assertEqual(state["next"], "plan")
        self.assertEqual(state["history"][-1]["feedback"], "改用标准库")
        self.scenario([P])
        self.cli("resume", rid, code=2)
        self.assertEqual(self.saved()[1]["next"], "confirm")
        self.assertFalse((self.project / "product.txt").exists())

    def test_one_off_auto_and_project_mode(self):
        self.scenario([P, B, R])
        self.cli(stdin="/auto 只这一次\nq\n")
        self.assertEqual(self.saved()[1]["next"], "complete")
        self.assertFalse((self.project / ".herdr-flow/preferences.json").exists())
        self.cli(stdin="/gate\nq\n")
        self.scenario([P, B, R, P])
        self.cli("run", "项目自动")
        self.cli("run", "--gate", "要求确认", stdin="   \n", code=2)
        states = [json.loads(p.read_text()) for p in self.project.glob(".herdr-flow/runs/*/state.json")]
        self.assertEqual({s["task"]: s["next"] for s in states},
                         {"只这一次": "complete", "项目自动": "complete", "要求确认": "confirm"})

    def test_resume_between_plan_and_build_in_legacy_run(self):
        self.scenario([P])
        self.cli("run", "老断点", code=2)
        rid, state = self.saved()
        state.pop("plan_gate")
        state.pop("plan_text")
        state.update(next="build")
        checkpoint = self.project / ".herdr-flow/runs" / rid / "state.json"
        checkpoint.write_text(json.dumps(state))
        proc = self.cli("resume", rid, code=2)
        self.assertIn("测试证据 ready", proc.stdout)
        self.assertEqual(self.saved()[1]["next"], "confirm")
        self.assertFalse((self.project / "product.txt").exists())

    def test_recover_pending_plan_receipt_does_not_bypass_gate(self):
        self.scenario([P])
        self.cli("run", "已写回执", code=2)
        rid, state = self.saved()
        note = Path(state["history"][0]["note"])
        state.pop("plan_text")
        state.update(next="plan", history=[], attempt=note.parent.name)
        checkpoint = self.project / ".herdr-flow/runs" / rid / "state.json"
        checkpoint.write_text(json.dumps(state))
        self.cli("resume", rid, code=2)
        self.assertEqual(self.saved()[1]["next"], "confirm")
        self.assertEqual(len((self.project / "calls").read_text().splitlines()), 1)

    def test_herdr_identity_and_wait_status(self):
        with patch.dict(os.environ, {"HC_TERMINAL_ID": "test"}), patch("aris_bridge.sys.stdout") as stream:
            stream.isatty.return_value = True
            emit_herdr_status("blocked", "赋格 · FUGUE · 等待确认方案")
            msg = stream.write.call_args.args[0]
            self.assertIn("7501;state=blocked:app=superaris-coding-flow", msg)
            self.assertIn("等待确认方案", msg)

    def test_terminal_gate_shortcuts_paste_and_enter(self):
        self.scenario([[*P, "第一版只读方案"], [*P, "修订版只读方案"], B, R])
        master, slave = pty.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 26, 100, 0, 0))
        self.addCleanup(os.close, master)
        proc = subprocess.Popen(
            [str(BASE / "flow")], stdin=slave, stdout=slave, stderr=slave,
            cwd=self.project, env={**self.env, "TERM": "xterm-256color", "NO_COLOR": ""},
        )
        os.close(slave)
        self.addCleanup(proc.wait, 3)
        self.addCleanup(proc.kill)

        def expect(text):
            received = bytearray()
            end = time.monotonic() + 8
            while text.encode() not in received:
                if time.monotonic() >= end or not select.select([master], [], [], 1)[0]:
                    if time.monotonic() < end and proc.poll() is None:
                        continue
                    self.fail(f"missing {text!r}, output: {received[-900:]!r}")
                chunk = os.read(master, 65536)
                if not chunk:
                    self.fail(f"unexpected EOF, waiting for {text}")
                received.extend(chunk)

        expect("先确认方案")
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 26, 72, 0, 0))
        expect("─" * 70)
        os.write(master, "保留草稿".encode() + b"\x07")
        expect("全自动直通")
        os.write(master, b"\x07")
        expect("先确认方案")
        os.write(master, b"\r")
        expect("/cancel")
        self.assertEqual(self.saved()[1]["task"], "保留草稿")
        self.assertEqual(self.saved()[1]["next"], "confirm")
        os.write(master, "\x1b[200~改成\n离线运行\n\x1b[201~".encode())
        expect("改成 离线运行")
        self.assertEqual(self.saved()[1]["next"], "confirm")
        os.write(master, b"\r")
        expect("/cancel")
        self.assertEqual(self.saved()[1]["history"][0]["feedback"], "改成 离线运行")
        self.assertFalse((self.project / "product.txt").exists())
        os.write(master, b"\r")
        expect("先确认方案")
        self.assertEqual(self.saved()[1]["next"], "complete")
        os.write(master, b"\x04")
        expect("\x1b[?2004l\x1b[?25h")
        self.assertEqual(proc.wait(4), 0)

    def test_handoff_rework_and_superaris_board_sync(self):
        self.scenario([P, B, ["agy", CLAUDE, "revise"], B, R])
        self.cli("run", "--auto", "完成一个改动")
        run_id, state = self.saved()
        self.assertEqual(state["next"], "complete")
        self.assertEqual([x["role"] for x in state["history"]], ["plan", "build", "review", "build", "review"])
        self.assertIn("测试证据 approve", (self.project / state["history"][-1]["note"]).read_text())

        board_data = collect_aris_board(self.project)
        self.assertEqual(len(board_data["roles"]), 5)
        layered = render_layered_board(self.project, board_data, state["routes"], state)
        for layer_tag in ("L0 ·", "L1 ·", "L2 ·", "L3 ·", "L4 ·", "L5 ·", "L6 ·"):
            self.assertIn(layer_tag, layered)

    def test_deep_fix_and_review_fallback(self):
        self.scenario([
            P,
            ["codex", SOL, "escalate"],
            ["agy", CLAUDE, "done"],
            ["agy", CLAUDE, "quota"],
            ["codex", ASTRA, "approve"],
        ])
        self.cli("run", "--auto", "定位并修复")
        _, state = self.saved()
        self.assertEqual([x["role"] for x in state["history"]], ["plan", "build", "solve", "fallback"])
        self.assertTrue(state["fallback_active"])

    def test_solver_quota_pauses_only_solver(self):
        self.scenario([P, ["codex", SOL, "escalate"], ["agy", CLAUDE, "quota"]])
        self.cli("run", "--auto", "修复", code=1)
        run_id, state = self.saved()
        self.assertEqual(state["next"], "solve")
        self.scenario([["agy", CLAUDE, "done"], R])
        self.cli("resume", run_id)
        self.assertEqual(self.saved()[1]["next"], "complete")

    def test_zero_weekly_or_5h_bucket_routes_directly_to_astra(self):
        (self.project / "remaining_5h").write_text("0")
        self.scenario([P, B, ["codex", ASTRA, "approve"]])
        self.cli("run", "--auto", "五小时窗口零额度审核")
        self.assertEqual(self.saved()[1]["history"][-1]["role"], "fallback")

    def test_codex_empty_efforts_override_guesses_and_secondary_catalogs(self):
        primary = [
            {"slug":"gpt-5-empty", "supported_reasoning_levels":[], "reasoning_levels":["high"]},
            {"slug":"gpt-6.2-sol", "supported_reasoning_levels":[]},
            {"slug":"gpt-6-unknown", "supported_reasoning_levels":["future", None]},
            {"slug":"gpt-6-missing"},
            {"slug":"gpt-6-alt"},
        ]
        secondary = [
            {"row":{"slug":"gpt-6.2-sol", "reasoning_levels":["ultra"]}},
            {"row":{"slug":"gpt-5-empty", "reasoning_levels":["high"]}},
            {"row":{"slug":"gpt-6-alt", "reasoning_levels":["minimal", {"effort":"high"}, "HIGH"]}},
        ]
        for name, models in (("models_cache.json", primary), ("opencodex-catalog.json", secondary)):
            (self.project / name).write_text(json.dumps({"models":models}))
        with patch.dict(os.environ, HOME=str(self.project), CODEX_HOME=str(self.project)):
            discovered = discover_models()
        families = symphony_families_for_role("plan", "codex:gpt-6.2-sol@max", discovered)
        for slug in ("gpt-5-empty", "gpt-6.2-sol", "gpt-6-unknown"):
            matches = [f.efforts for f in families if f.base_slug == slug]
            self.assertEqual(matches, [("",)], slug)
        by_slug = {f.base_slug: f for f in families}
        self.assertIn("ultra", by_slug["gpt-6-missing"].efforts)
        self.assertEqual(by_slug["gpt-6-alt"].efforts, ("", "minimal", "high"))

    def test_tui_reset_stale_codex_effort(self):
        import tui
        routes = dict(PRESETS[0]["routes"], plan="codex:gpt-6.2-sol@max")
        for levels in ([], ["low", "medium"]):
            cache = {"models":[{"slug":"gpt-6.2-sol", "supported_reasoning_levels":levels}]}
            with (self.subTest(levels=levels), patch("catalog._read_json", return_value=cache),
                  patch.object(tui, "_RawMode"), patch.object(tui, "_InPlaceFrame") as frame,
                  patch.object(tui, "_read_key_events", return_value=["TAB", "RIGHT", "ENTER"]),
                  patch("sys.stdout")):
                saved = []
                tui.interactive_symphony_selector(self.project, BASE, routes, dict, saved.append)
                self.assertIn("未列出", frame.return_value.draw.call_args.args[0])
                self.assertEqual(saved[0]["plan"], "codex:gpt-6.2-sol"+("@low" if levels else ""))

    def test_tui_effort_cycle_skips_empty_route(self):
        import tui
        base="codex:gpt-6.2-sol"
        cache={"models":[{"slug":"gpt-6.2-sol","supported_reasoning_levels":["low","high"]}]}
        for initial,key,target in [("@high","RIGHT","@low"),("@low","LEFT","@high"),("","RIGHT","@low")]:
            with (self.subTest(initial=initial,key=key), patch("catalog._read_json",return_value=cache),
                  patch.object(tui,"configured_codex",return_value=("", "")),
                  patch.object(tui,"_RawMode"), patch.object(tui,"_InPlaceFrame"),
                  patch.object(tui,"_read_key_events",return_value=["TAB",key,"ENTER"]), patch("sys.stdout")):
                saved=[]
                routes=dict(PRESETS[0]["routes"],plan=base+initial)
                tui.interactive_symphony_selector(self.project,BASE,routes,dict,saved.append)
                self.assertEqual(saved[0]["plan"],base+target)

    def test_reasoning_effort_and_standalone_claude_route(self):
        self.cli("configure", stdin="2\ncodex:gpt-6.2-sol@high\n3\nclaude:opus\n\n")
        self.scenario([P, ["codex", "gpt-6.2-sol@high", "done"], ["claude", "opus", "approve"]])
        self.cli("run", "--auto", "高强度推理编码")
        _, state = self.saved()
        self.assertEqual(state["history"][1]["route"], "codex:gpt-6.2-sol@high")
        self.assertEqual(state["history"][2]["route"], "claude:opus")

    def test_auth_and_transient_rate_error(self):
        self.scenario([P, B, ["agy", CLAUDE, "auth"]])
        self.cli("run", "--auto", "开发", code=1)
        run_id, state = self.saved()
        self.assertEqual(state["next"], "review")
        self.scenario([["agy", CLAUDE, "rate"]])
        self.cli("resume", run_id, code=1)
        self.assertFalse(self.saved()[1]["fallback_active"])
        self.scenario([R])
        self.cli("resume", run_id)

    def test_invalid_decision_cannot_approve(self):
        self.scenario([P, B, ["agy", CLAUDE, "invalid"]])
        self.cli("run", "--auto", "核对", code=1)
        self.assertEqual(self.saved()[1]["next"], "review")

    def test_repeated_revisions_and_reviewer_escalation(self):
        revise = ["agy", CLAUDE, "revise"]
        self.scenario([
            P, B, revise, B, revise, B, revise,
            ["agy", CLAUDE, "done"],
            ["agy", CLAUDE, "escalate"],
            ["agy", CLAUDE, "blocked"],
        ])
        self.cli("run", "--auto", "处理反复失败", code=2)
        _, state = self.saved()
        self.assertEqual(state["next"], "paused")
        self.assertEqual(sum(s["role"] == "solve" for s in state["history"]), 2)

    def test_independent_gemini_cli_planner(self):
        self.cli("configure", stdin="1\ngemini:default\n\n")
        self.scenario([["gemini", "default", "ready"], B, R])
        self.cli("run", "--auto", "使用独立规划账户")
        self.assertEqual(self.saved()[1]["history"][0]["route"], "gemini:default")

    def test_custom_reviewer_and_registered_superaris_report(self):
        self.cli("configure", stdin="3\ncodex:gpt-6.2-astra\n\n")
        handle = self.project / ".aris/workbench/handles/example.json"
        handle.parent.mkdir(parents=True)
        handle.write_text(json.dumps({"id": "example", "active": True}))
        self.scenario([P, B, ["codex", ASTRA, "approve"]])
        self.cli("run", "--auto", "完成任务", "--handle", "example")
        ext_report, = self.project.glob(".aris/workbench/reports/example/*.json")
        self.assertEqual(json.loads(ext_report.read_text())["outcome"], "completed")
        self.assertEqual(self.saved()[1]["history"][-1]["route"], "codex:gpt-6.2-astra")

    def test_install_into_existing_menu_twice(self):
        cfg = Path(self.env["HERDR_APP_HOME"]) / "programs.json"
        cfg.parent.mkdir()
        cfg.write_text(json.dumps({"programs": {"existing": {"name": "已有入口"}}, "shells": ["zsh"]}))
        self.cli("install")
        self.cli("install")
        obj = json.loads(cfg.read_text())
        self.assertEqual(obj["programs"]["existing"]["name"], "已有入口")
        self.assertEqual(obj["shells"], ["zsh"])
        self.assertEqual(len(list(cfg.parent.glob("*.bak.json"))), 1)
        entry = obj["programs"]["superaris-coding-flow"]
        self.assertEqual(entry["name"], "赋格 · FUGUE")
        self.assertEqual((cfg.parent / entry["icon"]).read_bytes(), (BASE / "fugue.svg").read_bytes())
        self.assertFalse(entry["tint"])
        launcher, = entry["run"]
        proc = subprocess.run([launcher, "show"], cwd=self.project, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(ASTRA, proc.stdout)

    def test_native_results_and_legacy_output(self):
        result = {"status":"SUCCESS", "structured_output":{"status":"ready","summary":"数据"}}
        nested = json.dumps({"event":"result", "result":result})
        self.assertEqual(decode_envelope(nested),result)
        self.assertEqual(decode_envelope('{"event":"init"}\n'+nested+'\n{"event":"stats"}'),result)
        self.assertEqual(decode_envelope(json.dumps(result)),result)
        other = {"type":"result","result":{"status":"done","summary":"ok"}}
        self.assertEqual(decode_envelope(json.dumps(other)),other)
        tool={"event":"step_update","step_update":{"tool_info":{"name":"mcp_agy-fast_fast_batch_search"}}}
        self.assertEqual(_classify_event_obj(tool)[0],"explore")

    def test_headless_missing_stdout_is_actionable(self):
        self.scenario([["agy",P[1],"headless"]])
        proc=self.cli("run","查找文件",code=1)
        self.assertIn("后台无法弹出授权窗口",proc.stdout+proc.stderr)
        self.assertEqual(self.saved()[1]["next"],"plan")

    def test_review_denied_does_not_approve_or_trigger_fallback(self):
        self.scenario([P,B,["agy",CLAUDE,"denied"]])
        proc=self.cli("run","--auto","审核检查",code=1)
        self.assertIn("batch_search",proc.stdout+proc.stderr)
        _, state=self.saved()
        self.assertEqual(state["next"],"review")
        self.assertFalse(state["fallback_active"])

    def test_symphony_ui_stream_classifier_and_no_usage_command(self):
        # Verify `/usage` is completely removed from slash commands and CLI subcommands
        slash_names = {c[0] for c in SLASH_COMMANDS}
        self.assertNotIn("/usage", slash_names)
        self.assertNotIn("/quota", slash_names)
        bad = subprocess.run([sys.executable, "-B", str(BASE / "workflow.py"), "usage"], cwd=self.project, capture_output=True)
        self.assertNotEqual(bad.returncode, 0)

        # Verify startup banner omits detailed pipeline table, workspace path, and Herdr terminal ID
        old_hc = os.environ.get("HC_TERMINAL_ID")
        os.environ["HC_TERMINAL_ID"] = "t2w"
        try:
            banner = render_startup_banner(self.project, PRESETS[0]["routes"], git_badge="main", pending_runs=1)
        finally:
            if old_hc is None:
                os.environ.pop("HC_TERMINAL_ID", None)
            else:
                os.environ["HC_TERMINAL_ID"] = old_hc
        self.assertNotIn("Pipeline", banner)
        self.assertNotIn("Gemini 方案", banner)
        self.assertNotIn(str(self.project), banner)
        self.assertNotIn("Herdr t2w", banner)
        self.assertEqual(len(render_pixel_logo()), 5)

        # Verify ending/dropping a pending run cleans up both `.herdr-flow/runs/<id>` and closes SuperARIS handle
        self.scenario([P, ["codex", SOL, "escalate"], ["agy", CLAUDE, "quota"]])
        self.cli("run", "--auto", "待取消任务", code=1)
        rid, _ = self.saved()
        self.cli("drop", rid)
        self.assertEqual(list(self.project.glob(".herdr-flow/runs/*/state.json")), [])
        hpath = self.project / f".aris/workbench/handles/flow-{rid}.json"
        if hpath.is_file():
            self.assertFalse(json.loads(hpath.read_text())["active"])

        # Verify 2D Symphony families round-trip routes & efforts cleanly
        discovered = discover_models(self.project / ".herdr-flow")
        for fam in SYMPHONY_FAMILIES:
            for eff in fam.efforts:
                r = fam.route_for(eff)
                b, s, _ = parse_route(r)
                self.assertTrue(b and s)
                self.assertEqual(fam.match_route(r), eff)
        role_fams = symphony_families_for_role("review", "agy:claude-opus-5-5-high", discovered)
        self.assertEqual(role_fams[0].id, "agy-claude-opus")

        # Verify stream-json & codex --json thinking chain classification + shimmer
        self.assertEqual(_classify_event_obj({"type": "item.started", "item": {"type": "reasoning", "text": "分析架构"}})[0], "thought")
        self.assertEqual(_classify_event_obj({"type": "item.started", "item": {"type": "command_execution", "command": "pytest"}})[0], "command")
        self.assertEqual(_classify_event_obj({"type": "item.completed", "item": {"type": "file_change", "changes": [{"path": "a.py"}]}})[0], "edit")
        self.assertEqual(_classify_event_obj({"type": "step_update", "tool_info": {"name": "read_file", "parameters": {"Path": "b.py"}}})[0], "explore")
        env_decoded = decode_envelope('{"type":"init"}\n{"type":"step_update","thinking":"ok"}\n{"type":"result","status":"SUCCESS","structured_output":{"status":"ready","summary":"ok"}}')
        self.assertEqual(env_decoded["structured_output"]["status"], "ready")
        self.assertTrue(shimmer_text("⠋ 思考中", 1.5, "review"))


if __name__ == "__main__":
    unittest.main()
