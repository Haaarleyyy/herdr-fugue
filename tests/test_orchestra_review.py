"""Regression tests for the Orchestra delivery and consent checks."""
import os
import unittest

import test_orchestra as fixtures
from aris_bridge import read


class DeliveryChecks(unittest.TestCase):
    BACKEND = '    n = bump("worker_backend")'

    def run_case(self, edits=(), *, scenario="review", with_report=False, empty_assignment=False, read_only=False):
        stub = fixtures.STUB
        for old, new in edits:
            self.assertIn(old, stub, "PR 测试桩已变，请先调整替换位置")
            stub = stub.replace(old, new)
        # Use exactly the PR's own fixture, substituting only simulated CLI responses.
        if not with_report:
            # Match the one-worker roster, or simulate two empty assignment lists.
            count = 0 if empty_assignment else 1
            marker = "def emit(obj):"
            self.assertIn(marker, stub)
            stub = stub.replace(marker, marker + '\n    if "plan_tasks" in obj:\n        obj["plan_tasks"] = obj["plan_tasks"][:%d]' % count)
        fixture = fixtures.OrchestraTest()
        original = fixtures.STUB
        self.addCleanup(fixture.doCleanups)
        try:
            fixtures.STUB = stub
            fixture.setUp()
        finally:
            fixtures.STUB = original
        self.f = fixture
        os.environ["ORCH_SCENARIO"] = scenario
        cfg = fixture._cfg(critics=["codex:default"])
        if not with_report:
            cfg["workers"] = cfg["workers"][:1]
        if read_only:
            for worker in cfg["workers"]:
                worker["writable"] = False
        job = fixture._req(dict(action="start", mode="orchestra", config=cfg,
                                gate=True, text="在示例项目实现接口并核查变更"))
        self.run_id = job["run"]
        first = fixture._wait(self.run_id)["detail"]
        self.assertEqual(first["stage"], "confirm")
        self.assertFalse((fixture.project/"src/api.py").exists())
        fixture._req(dict(action="approve", mode="orchestra", id=self.run_id,
                          token=first["token"], config=cfg))
        self.run_folder = fixture.ws.state_file(self.run_id).parent
        return fixture._wait(self.run_id)["detail"]

    def test_worker_approval_reaches_user(self):
        reply = '''    emit(dict(status="confirm_action",summary="需要批准",question="允许本次演示操作吗？",options=[]))
    sys.exit(0)'''
        d = self.run_case([(self.BACKEND,reply)])
        self.assertEqual(d["stage"], "input", "主控的 accept 不能替代人工授权")
        self.assertEqual(d["question"]["kind"], "confirm_action")
        self.assertEqual(d["question"]["question"], "允许本次演示操作吗？")

    def test_failed_process_not_delivered(self):
        d = self.run_case([(self.BACKEND,"    sys.exit(2)")])
        self.assertEqual(d["stage"], "paused")
        self.assertNotEqual(d["orchestra"]["board"]["workers"][0]["status"], "done")

    def test_invalid_assignment_cannot_grant_project_scope(self):
        # Simulate two schema-valid but empty assignment lists.
        d = self.run_case(empty_assignment=True)
        self.assertFalse((self.f.project/"src/api.py").exists(), "两次空分工后仍启动了写入")
        self.assertEqual(d["stage"], "paused")
        with self.assertRaises(ValueError):
            self.f._req(dict(action="orchestra_control", op="retry", workerId="backend",
                             id=self.run_id, token=d["token"]))

    def test_rework_really_updates_report(self):
        # A real CLI rarely writes the revision within the first 120 ms.
        marker = '    # Verify downstream worker'
        slow = '''    if "终审返工第" in prompt:
        import time
        time.sleep(0.7)
'''
        d = self.run_case([(marker,slow + marker)], scenario="full", with_report=True)
        self.assertEqual(d["stage"], "complete")
        self.assertIn("汇报 v2", (self.f.project/"docs/REPORT.md").read_text(encoding="utf-8"),
                      "终审要求报告返工，但最终仍为首稿")
        report = next(w for w in d["orchestra"]["board"]["workers"] if w["id"]=="report")
        self.assertEqual(len([m for m in report["messages"] if m["role"]=="worker"]), 2)

    def test_out_of_scope_content_not_forwarded_or_accepted(self):
        line = self.BACKEND + '\n    Path("unexpected.txt").write_text("review-fixture-marker")'
        d = self.run_case([(self.BACKEND,line)])
        forwarded = any("review-fixture-marker" in f.read_text(encoding="utf-8")
                        for f in self.run_folder.glob("*-lead_supervise-*/prompt.txt"))
        self.assertFalse(forwarded, "越界文件的测试标记出现在发给主控的提示词")
        self.assertEqual(d["stage"], "paused")
        self.assertEqual(d["orchestra"]["board"]["workers"][0]["out_of_scope_files"], ["unexpected.txt"])
        self.assertTrue((self.f.project/"unexpected.txt").exists())
        self.submit(d, "resume")
        again = self.f._wait(self.run_id)["detail"]
        self.assertEqual(again["stage"], "paused")
        self.assertEqual(read(self.f.state_dir/"counters.json")["worker_backend"], 1)
        (self.f.project/"unexpected.txt").unlink()
        self.submit(again, "resume")
        self.assertEqual(self.f._wait(self.run_id)["detail"]["stage"], "complete")

    def test_retry_does_not_skip_pending_input(self):
        d = self.run_case(scenario="needs_input")
        self.assertEqual(d["stage"],"input")
        counters = self.f.state_dir/"counters.json"
        initial = read(counters)["worker_backend"]
        try:
            self.f._req(dict(action="orchestra_control",op="retry",workerId="backend",
                             id=self.run_id, token=d["token"]))
        except ValueError:
            pass  # Rejecting this click is expected. The question must still exist.
        after = self.f._wait(self.run_id)["detail"]
        self.assertEqual(after["stage"],"input", "重试不应代替用户回答")
        self.assertEqual(after["question"]["id"],d["question"]["id"])
        self.assertEqual(read(counters)["worker_backend"], initial)


    def submit(self, d, action, **args):
        req = dict(action=action, id=self.run_id, mode="orchestra", token=d["token"], **args)
        if d.get("question"):
            req["questionId"] = d["question"]["id"]
        return self.f._req(req)

    def request_permission(self):
        ask = self.BACKEND + '''
    if n == 1:
        emit(dict(status="confirm_action",summary="等待批准",question="允许此模拟操作吗？",options=[]))
        sys.exit(0)
    if "本轮调度器单次授权" in prompt:
        bump("grants")
    if "不执行本次操作" in prompt:
        bump("declined")'''
        return self.run_case([(self.BACKEND, ask)])

    def test_single_grant_locked_to_worker_and_turn(self):
        d = self.request_permission()
        q = d["question"]
        self.assertEqual(q["worker_id"], "backend")
        cfg = d["orchestra"]["config"]
        cfg["workers"][0]["route"] = "agy:default"
        with self.assertRaises(ValueError):
            self.submit(d, "allow_once", replaceConfig=True, config=cfg)
        self.submit(d, "allow_once")
        done = self.f._wait(self.run_id)["detail"]
        self.assertEqual(done["stage"], "complete")
        with self.assertRaises(ValueError):
            self.submit(d, "allow_once")
        with self.assertRaises(ValueError):
            self.submit(done, "orchestra_control", op="stop", workerId="backend")
        self.submit(done, "orchestra_control", op="retry", workerId="backend")
        self.assertEqual(self.f._wait(self.run_id)["detail"]["stage"], "complete")
        counts = read(self.f.state_dir/"counters.json")
        self.assertEqual(counts["worker_backend"], 3)
        self.assertEqual(counts["grants"], 1)

    def test_decline_does_not_grant(self):
        self.submit(self.request_permission(), "decline")
        self.assertEqual(self.f._wait(self.run_id)["detail"]["stage"], "complete")
        counts = read(self.f.state_dir/"counters.json")
        self.assertEqual(counts["declined"], 1)
        self.assertNotIn("grants", counts)

    def test_parallel_questions_resume_without_repeating_other_work(self):
        stub = fixtures.STUB
        begin = stub.index('    assert writable', stub.index('elif "当前工位：后端实现"'))
        end = stub.index('elif "当前阶段：主控监工裁决"', begin)
        replies = '''    assert not writable
    if bump("reader_a") == 1:
        emit(dict(status="needs_input", summary="请选择接口", question="哪个版本？", options=["v1", "v2"]))
    else:
        assert "用户补充决定：v2" in prompt
        emit(dict(status="done",summary="v2"))
elif "当前工位：汇报撰写" in prompt:
    assert not writable
    bump("reader_b")
    emit(dict(status="done",summary="report"))
'''
        d = self.run_case([(stub[begin:end], replies),
                           ('"allowed_paths": ["src/"]', '"allowed_paths": []'),
                           ('"allowed_paths": ["docs/"]', '"allowed_paths": []'),
                           ('"depends_on": ["backend"]', '"depends_on": []')],
                          with_report=True, read_only=True)
        self.assertEqual(d["question"]["kind"], "needs_input")
        self.submit(d, "answer", text="v2")
        self.assertEqual(self.f._wait(self.run_id)["detail"]["stage"], "complete")
        counts = read(self.f.state_dir/"counters.json")
        self.assertEqual((counts["reader_a"], counts["reader_b"]), (2, 1))

    def test_end_input_stops_without_second_attempt(self):
        self.submit(self.request_permission(), "end_input")
        self.assertEqual(self.f._wait(self.run_id)["detail"]["stage"], "cancelled")
        self.assertEqual(read(self.f.state_dir/"counters.json")["worker_backend"], 1)


if __name__ == "__main__":
    unittest.main()
