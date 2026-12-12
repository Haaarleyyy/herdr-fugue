"""Multi-stage Orchestra workflow: multi-model plan council -> human gate ->
post-approval Lead decomposition & event-driven supervision -> independent final audit.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from uuid import uuid4

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from activity import Activity, saved_activity
from aris_bridge import FileLock, discover_project_context, read, write
from catalog import parse_route
from providers import ProviderError, QuotaExhausted, invoke
import questions

MAX_CRITICS = 2
MAX_PLAN_DEBATE_ROUNDS = 3
MAX_WORKERS = 4
MAX_SUPERVISE_FIXES = 2
MAX_AUDIT_ROUNDS = 2
WORKER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

IGNORE_DIRS = {
    ".git",
    ".herdr-flow",
    ".aris",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".next",
    "dist",
    "build",
    "target",
}

STAGE_LABELS = {
    "plan_draft": "方案起草",
    "plan_critique": "方案红队会审",
    "plan_converge": "方案收敛定稿",
    "confirm": "待确认方案",
    "lead_assign": "主控拆单分工",
    "execute": "子代理执行",
    "lead_supervise": "主控监工裁决",
    "lead_integrate": "主控汇总整合",
    "review": "独立终审",
    "fallback": "备用终审",
    "lead_rework": "主控定向返工",
    "input": "待回答",
    "paused": "已暂停",
    "complete": "已完成",
    "cancelled": "已取消",
}

WORKER_TEMPLATES = (
    {"id": "backend", "name": "后端实现", "kind": "code", "writable": True},
    {"id": "report", "name": "汇报撰写", "kind": "doc", "writable": True},
    {"id": "frontend", "name": "前端实现", "kind": "code", "writable": True},
    {"id": "test", "name": "测试验证", "kind": "test", "writable": True},
    {"id": "research", "name": "资料调研", "kind": "research", "writable": False},
)

PLAN_ASSIGN_SCHEMA = {
    "plan_tasks": {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "worker_id": {"type": "string"},
                "instruction": {"type": "string"},
                "depends_on": {"type": "array", "items": {"type": "string"}},
                "allowed_paths": {"type": "array", "items": {"type": "string"}},
                "verify_cmd": {"type": "string"},
            },
            "required": ["worker_id", "instruction", "depends_on", "allowed_paths", "verify_cmd"],
        },
    }
}

LEAD_SUPERVISE_SCHEMA = {
    "guidance": {"type": "string"},
}

LEAD_REWORK_SCHEMA = {
    "rework_targets": {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "worker_id": {"type": "string"},
                "instruction": {"type": "string"},
            },
            "required": ["worker_id", "instruction"],
        },
    }
}


def _norm_route(route: str) -> str:
    b, s, e = parse_route(route)
    return f"{b}:{s}@{e}" if e else f"{b}:{s}"


def default_config(health: list[dict] | None = None) -> dict:
    available = [
        h["cmd"] for h in (health or []) if h.get("ok") and h.get("cmd") in ("agy", "codex", "gemini", "claude")
    ]
    if not available:
        available = [k for k in ("agy", "codex", "gemini", "claude") if shutil.which(k)]
    has_agy = "agy" in available
    has_codex = "codex" in available
    fallback_one = f"{available[0]}:default" if available else "codex:default"

    plan_lead = "agy:gemini-4-neon-high" if has_agy else ("codex:gpt-6.2-sol" if has_codex else fallback_one)
    critic = "codex:gpt-6.2-astra" if has_codex else ("agy:claude-opus-5-5-high" if has_agy else fallback_one)
    lead = "codex:gpt-6.2-sol" if has_codex else ("agy:gemini-4-neon-high" if has_agy else fallback_one)
    backend = "codex:gpt-6.2-sol" if has_codex else fallback_one
    report = "agy:gemini-4-neon-high" if has_agy else fallback_one
    review = "agy:claude-opus-5-5-high" if has_agy else ("codex:gpt-6.2-astra" if has_codex else fallback_one)
    fallback = "codex:gpt-6.2-astra" if has_codex else review

    return {
        "plan_lead": plan_lead,
        "plan_critics": [critic],
        "plan_debate_rounds": 2,
        "lead": lead,
        "workers": [
            {"id": "backend", "name": "后端实现", "kind": "code", "route": backend, "writable": True},
            {"id": "report", "name": "汇报撰写", "kind": "doc", "route": report, "writable": True},
        ],
        "review": review,
        "fallback": fallback,
        "plan_gate": True,
    }


def validate_config(cfg: dict) -> dict:
    if not isinstance(cfg, dict):
        raise ValueError("深度编排配置格式无效")
    plan_lead = _norm_route(cfg.get("plan_lead"))
    critics_raw = cfg.get("plan_critics")
    if not isinstance(critics_raw, list) or not 1 <= len(critics_raw) <= MAX_CRITICS:
        raise ValueError(f"方案红队审查需要配置 1 至 {MAX_CRITICS} 个模型")
    plan_critics = [_norm_route(r) for r in critics_raw]
    lead = _norm_route(cfg.get("lead"))
    review = _norm_route(cfg.get("review"))
    fallback = _norm_route(cfg.get("fallback") or review)

    workers_raw = cfg.get("workers")
    if not isinstance(workers_raw, list) or not 1 <= len(workers_raw) <= MAX_WORKERS:
        raise ValueError(f"子代理工位需要配置 1 至 {MAX_WORKERS} 个")
    workers = []
    seen_ids: set[str] = set()
    for i, item in enumerate(workers_raw):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i + 1} 个工位配置无效")
        wid = str(item.get("id") or "").strip().lower()
        if not WORKER_ID_RE.fullmatch(wid) or wid in seen_ids:
            raise ValueError(f"工位标识无效或重复：{wid or i + 1}")
        seen_ids.add(wid)
        name = " ".join(str(item.get("name") or "").split())[:24]
        if not name:
            raise ValueError(f"工位 {wid} 需要名称")
        kind = str(item.get("kind") or "custom").strip()[:16] or "custom"
        route = _norm_route(item.get("route"))
        writable = bool(item.get("writable", True))
        workers.append(dict(id=wid, name=name, kind=kind, route=route, writable=writable))

    try:
        debate_rounds = int(cfg.get("plan_debate_rounds", 1))
    except (TypeError, ValueError):
        debate_rounds = 1
    debate_rounds = max(1, min(MAX_PLAN_DEBATE_ROUNDS, debate_rounds))

    return {
        "plan_lead": plan_lead,
        "plan_critics": plan_critics,
        "plan_debate_rounds": debate_rounds,
        "lead": lead,
        "workers": workers,
        "review": review,
        "fallback": fallback,
        "plan_gate": cfg.get("plan_gate") is not False,
    }


def project_config(data_dir: Path, health: list[dict] | None = None) -> dict:
    for path in (data_dir / "orchestra.json", data_dir.parent / "orchestra-defaults.json"):
        raw = read(path, None)
        if isinstance(raw, dict):
            try:
                return validate_config(raw)
            except ValueError:
                continue
    return default_config(health)


def save_project_config(data_dir: Path, cfg: dict) -> dict:
    clean = validate_config(cfg)
    data_dir.mkdir(parents=True, exist_ok=True)
    write(data_dir / "orchestra.json", clean)
    return clean


def save_global_config(data_dir: Path, cfg: dict) -> dict:
    clean = validate_config(cfg)
    write(data_dir.parent / "orchestra-defaults.json", clean)
    return clean


def required_routes(cfg: dict, stage: str = "all") -> list[str]:
    clean = validate_config(cfg)
    if stage in ("plan", "plan_draft", "plan_critique", "plan_converge"):
        return [clean["plan_lead"], *clean["plan_critics"]]
    if stage in ("lead_assign", "execute", "lead_supervise", "lead_integrate", "lead_rework"):
        return [clean["lead"], *(w["route"] for w in clean["workers"]), clean["review"]]
    if stage == "review":
        return [clean["review"]]
    if stage == "fallback":
        return [clean["fallback"]]
    return [
        clean["plan_lead"],
        *clean["plan_critics"],
        clean["lead"],
        *(w["route"] for w in clean["workers"]),
        clean["review"],
    ]


def initial_state(task: str, cfg: dict, *, prior_context: str = "", parent: str | None = None) -> dict:
    clean = validate_config(cfg)
    state: dict = {
        "mode": "orchestra",
        "task": task.strip(),
        "plan_gate": clean["plan_gate"],
        "config": clean,
        "next": "plan_draft",
        "fallback_active": False,
        "plan_text": "",
        "plan_rounds": [],
        "board": {
            "phase": "planning",
            "terminal": "",
            "outline": "",
            "activity": None,
            "audit_round": 0,
            "workers": [
                {
                    **w,
                    "status": "pending",
                    "depends_on": [],
                    "allowed_paths": [],
                    "verify_cmd": "",
                    "instruction": "",
                    "guidance": "",
                    "retries": 0,
                    "started": 0,
                    "ended": 0,
                    "terminal": "",
                    "error": "",
                    "changed_files": [],
                    "out_of_scope_files": [],
                    "diff_summary": "",
                    "activity": None,
                    "messages": [],
                }
                for w in clean["workers"]
            ],
            "supervision_log": [],
            "integration": None,
            "audits": [],
        },
        "history": [],
    }
    if prior_context:
        state["prior_context"] = prior_context
    if parent:
        state["parent"] = parent
    return state


def snapshot_files(project: Path, limit: int = 20000) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}
    count = 0
    for root, dirs, files in os.walk(project, followlinks=False):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not (Path(root) / d).is_symlink()]
        base = Path(root)
        for fname in files:
            p = base / fname
            if p.is_symlink():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            rel = p.relative_to(project).as_posix()
            result[rel] = (st.st_size, st.st_mtime_ns)
            count += 1
            if count >= limit:
                return result
    return result


def diff_snapshots(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    changed = []
    for path in set(before) | set(after):
        if before.get(path) != after.get(path):
            changed.append(path)
    return sorted(changed)


def check_scope(changed_files: list[str], allowed_paths: list[str]) -> list[str]:
    cleaned = [p.strip().lstrip("./").rstrip("/") for p in (allowed_paths or []) if isinstance(p, str)]
    cleaned = [p for p in cleaned if p]
    if not cleaned or any(p in ("*", ".") for p in cleaned):
        return []
    violations = []
    for path in changed_files:
        norm = path.lstrip("./")
        if not any(norm == prefix or norm.startswith(prefix + "/") for prefix in cleaned):
            violations.append(path)
    return violations


def collect_diff_summary(project: Path, changed_files: list[str]) -> str:
    if not changed_files:
        return "（工作区无文件变动）"
    parts = [f"变更文件（{len(changed_files)} 个）：" + ", ".join(changed_files[:20])]
    if (project / ".git").exists():
        try:
            stat = subprocess.run(
                ["git", "diff", "--stat", "--", *changed_files[:25]],
                cwd=project,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if stat.stdout.strip():
                parts.append("git diff --stat:\n" + stat.stdout.strip()[:1200])
            diff = subprocess.run(
                ["git", "diff", "--", *changed_files[:15]],
                cwd=project,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if diff.stdout.strip():
                parts.append("git diff 节选:\n" + diff.stdout.strip()[:2200])
        except (OSError, subprocess.SubprocessError):
            pass
    # Include brief content preview for newly created / non-git files so downstream report sees ground truth.
    budget = 1400
    previews = []
    for rel in changed_files[:6]:
        if budget <= 0:
            break
        p = project / rel
        if p.is_file() and p.stat().st_size <= 64000:
            try:
                txt = p.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if txt:
                chunk = txt[: min(450, budget)]
                previews.append(f"--- {rel} ---\n{chunk}")
                budget -= len(chunk)
    if previews:
        parts.append("文件片段：\n" + "\n".join(previews))
    return "\n\n".join(parts)[:4200]


def normalize_assignments(raw_tasks: list[dict], workers: list[dict]) -> list[dict]:
    valid_ids = [w["id"] for w in workers]
    valid_set = set(valid_ids)
    by_id: dict[str, dict] = {}
    for item in raw_tasks or []:
        if not isinstance(item, dict):
            continue
        wid = str(item.get("worker_id") or "").strip().lower()
        if wid not in valid_set:
            continue
        instr = str(item.get("instruction") or "").strip()
        if not instr:
            continue
        deps = []
        for dep in item.get("depends_on") or []:
            d = str(dep).strip().lower()
            if d in valid_set and d != wid and d not in deps:
                deps.append(d)
        allowed = [
            str(p).strip()
            for p in (item.get("allowed_paths") or [])
            if isinstance(p, str) and str(p).strip()
        ]
        verify_cmd = str(item.get("verify_cmd") or "").strip()[:300]
        by_id[wid] = dict(
            worker_id=wid,
            instruction=instr[:4000],
            depends_on=deps,
            allowed_paths=allowed[:20],
            verify_cmd=verify_cmd,
        )
    if len(by_id) != len(valid_ids):
        missing = [wid for wid in valid_ids if wid not in by_id]
        raise ValueError("主控分工缺少工位：" + "、".join(missing))

    # Cycle detection via Kahn's topological sort
    indeg = {wid: len(by_id[wid]["depends_on"]) for wid in valid_ids}
    adj: dict[str, list[str]] = {wid: [] for wid in valid_ids}
    for wid in valid_ids:
        for dep in by_id[wid]["depends_on"]:
            adj[dep].append(wid)
    q = deque(wid for wid in valid_ids if indeg[wid] == 0)
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)
    if visited != len(valid_ids):
        raise ValueError("主控分工存在循环依赖")
    return [by_id[wid] for wid in valid_ids]


def _log_supervision(state: dict, event: str, decision: str, text: str, worker_id: str = "") -> None:
    state["board"]["supervision_log"].append(
        {
            "at": int(time.time()),
            "event": event,
            "worker_id": worker_id,
            "decision": decision,
            "text": text[:1200],
        }
    )


def _compact_activity(tracker: Activity, finished: bool = False) -> dict:
    tracker.poll(finished=finished)
    pub = tracker.public(finished=finished)
    pub["rows"] = pub["rows"][-4:]
    return pub


def _worker_by_id(state: dict, wid: str) -> dict:
    for w in state["board"]["workers"]:
        if w["id"] == wid:
            return w
    raise ValueError(f"找不到工位 {wid}")


def _dependents_of(workers: list[dict], roots: set[str]) -> set[str]:
    affected = set(roots)
    changed = True
    while changed:
        changed = False
        for w in workers:
            if w["id"] not in affected and any(d in affected for d in w.get("depends_on") or []):
                affected.add(w["id"])
                changed = True
    return affected


def _upstream_context(state: dict, worker: dict) -> str:
    deps = worker.get("depends_on") or []
    if not deps:
        return ""
    blocks = []
    for dep_id in deps:
        up = _worker_by_id(state, dep_id)
        last_reply = ""
        for msg in reversed(up.get("messages") or []):
            if msg.get("role") != "user":
                last_reply = msg.get("text", "")
                break
        blocks.append(
            f"### 上游工位：{up['name']}（{up['id']} · {up['route']}）\n"
            f"- 产出摘要：\n{last_reply[:4000]}\n"
            f"- 实际文件变更：\n{up.get('diff_summary') or '（无文件变动）'}"
        )
    return "\n\n".join(blocks)


def _use_hc() -> bool:
    return os.environ.get("FUGUE_ORCHESTRA_INLINE") != "1" and bool(shutil.which("hc"))


def _hc_terminal(hc_bin: str, project: Path, session: Path, slot: str, parent_tid: str = "") -> dict:
    args = [hc_bin, "run", "--json", "--no-notify", "--rm", "--timeout", "86400", "--cwd", str(project)]
    if parent_tid:
        args.extend(["--parent", parent_tid])
    else:
        args.append("--no-parent")
    args += ["--", sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(session), slot]
    proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    try:
        result = json.loads(proc.stdout)
        info = result["wait"]
        while not info.get("ended"):
            check = subprocess.run(
                [hc_bin, "wait", result["address"], "--json", "--timeout", "86400"],
                capture_output=True,
                text=True,
                check=True,
            )
            info = json.loads(check.stdout)
        if info.get("exit_code") != 0:
            raise RuntimeError("Herdr 子代理终端意外退出，请检查本机客户端和登录状态")
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("Herdr Core 未能启动子代理：" + proc.stderr.strip()[:300]) from exc
    return read(session / slot / "result.json", {})


def _run_child_slot_inline(session: Path, slot: str) -> dict:
    conf = read(session / "config.json")
    if conf.get("node") and not shutil.which("node"):
        os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + str(Path(conf["node"]).parent)
    work = session / slot
    req = read(work / "request.json")
    attempt = work / "turn"
    attempt.mkdir(parents=True, exist_ok=True)
    wid = req["worker_id"]

    def stopped(*_):
        if (
            (session / "closed").exists()
            or Path(conf["stop"]).exists()
            or (session / f"{wid}.stop").exists()
        ):
            raise KeyboardInterrupt
        pid = conf.get("pid")
        if pid:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                raise KeyboardInterrupt

    try:
        reply = invoke(
            req["route"],
            "build" if req["writable"] else "plan",
            Path(conf["project"]),
            attempt,
            req["prompt"],
            req["statuses"],
            writable_override=req["writable"],
            executable=conf.get("clients", {}).get(parse_route(req["route"])[0]),
            on_tick=stopped,
        )
        stopped()
        return {
            "status": reply["status"],
            "summary": reply["summary"],
            "question": reply.get("question"),
            "options": reply.get("options"),
            "terminal": os.environ.get("HC_TERMINAL_ID", ""),
            "activity": saved_activity(attempt),
        }
    except KeyboardInterrupt:
        return {"stopped": True, "error": "已停止"}
    except Exception as exc:
        return {"error": (str(exc) or "子代理执行失败")[:500], "activity": saved_activity(attempt)}


def _ensure_state_messages(state: dict) -> list[dict]:
    """Build linear summary messages for cross-chat quoting (`refs` / `follow`)."""
    msgs = [{"role": "user", "text": state["task"]}]
    for r in state.get("plan_rounds") or []:
        final = r.get("final") or r.get("draft")
        if final and final.get("summary"):
            msgs.append(
                {
                    "role": "plan",
                    "route": final["route"],
                    "text": final["summary"],
                    "decision": r.get("decision"),
                }
            )
        if r.get("feedback"):
            msgs.append({"role": "user", "text": r["feedback"]})
    board = state.get("board") or {}
    integ = board.get("integration")
    if integ and integ.get("summary"):
        msgs.append({"role": "lead_integrate", "route": integ["route"], "text": integ["summary"]})
    for a in board.get("audits") or []:
        if a.get("summary"):
            msgs.append(
                {
                    "role": a.get("role", "review"),
                    "route": a["route"],
                    "text": a["summary"],
                    "status": a.get("status"),
                }
            )
    return msgs


def detail_payload(state: dict, run_id: str, token: str, hidden: set[str]) -> dict:
    return {
        "id": run_id,
        "mode": "orchestra",
        "messages": _ensure_state_messages(state),
        "question": state.get("pending_question"),
        "parent": None if state.get("parent") in hidden else state.get("parent"),
        "stage": state["next"],
        "token": token,
        "orchestra": {
            "config": state["config"],
            "plan_text": state.get("plan_text", ""),
            "plan_rounds": state.get("plan_rounds") or [],
            "board": state["board"],
        },
        "gate": True if state["next"] == "complete" else state.get("plan_gate", True),
    }


def apply_plan_decision(state: dict, decision: str, text: str = "") -> None:
    rounds = state.get("plan_rounds") or []
    if (
        state["next"] != "confirm"
        or not rounds
        or not state.get("plan_text", "").strip()
        or rounds[-1].get("decision")
    ):
        raise ValueError("方案已更新，请刷新后确认")
    current = rounds[-1]
    if decision == "approved":
        current["decision"] = "approved"
        state["next"] = "lead_assign"
        state["board"]["phase"] = "assigning"
    elif decision == "cancelled":
        current["decision"] = "cancelled"
        state["next"] = "cancelled"
        state["board"]["phase"] = "cancelled"
    elif decision == "feedback" and text.strip():
        current["decision"] = "feedback"
        current["feedback"] = text.strip()
        state["next"] = "plan_draft"
        state["board"]["phase"] = "planning"
    else:
        raise ValueError("请明确选择确认、修改或取消")


def control(ws, req: dict) -> dict:
    from desktop import guarded, version

    run = req["id"]
    op = req.get("op")
    wid = str(req.get("workerId") or "").strip().lower()
    text = str(req.get("text") or "").strip()
    file = ws.state_file(run)
    with FileLock(ws.scheduler), FileLock(guarded(file.parent, "control.lock")):
        if run in ws.hidden():
            raise ValueError("对话已移到回收站")
        state = read(file)
        if state.get("mode") != "orchestra":
            raise ValueError("此对话不是深度编排任务")
        active = next((j for j in ws.jobs_locked() if j.get("busy") and j["run"] == run), None)
        if active and req.get("key") != active["key"]:
            raise ValueError("本轮任务已更新，请刷新后重试")
        if not active and req.get("token") != version(state):
            raise ValueError("任务状态已更新，请刷新后重试")
        if op not in ("stop", "retry", "nudge"):
            raise ValueError("无效的工位操作")
        worker_row = _worker_by_id(state, wid)
        if op == "nudge" and not 1 <= len(text) <= 4000:
            raise ValueError("请输入 1 至 4000 字的纠偏指令")
        if active:
            session = guarded(file.parent, active["key"])
            if op == "stop" and worker_row["status"] == "running" and session.is_dir():
                (session / f"{wid}.stop").touch()
                return {"updated": True}
            raise ValueError("任务正在运行中，请先停止该工位或等当前阶段结束后再重试/纠偏")
        # Not active: modify state and relaunch from execute
        if state["next"] in ("plan_draft", "plan_critique", "plan_converge", "confirm", "cancelled"):
            raise ValueError("请先确认方案并进入主控执行阶段")
        affected = _dependents_of(state["board"]["workers"], {wid})
        for w in state["board"]["workers"]:
            if w["id"] in affected:
                w["status"] = "pending"
                w["error"] = ""
                w["retries"] = 0
                if w["id"] == wid and op == "nudge":
                    w["guidance"] = text
                    w["messages"].append({"role": "user", "text": f"【人工纠偏】{text}"})
        _log_supervision(
            state,
            "manual_" + op,
            "retry",
            f"用户对工位「{worker_row['name']}」发起{('纠偏：' + text) if op == 'nudge' else '重试'}",
            worker_id=wid,
        )
        state["next"] = "execute"
        state["board"]["phase"] = "executing"
        write(file, state)
        follow = {
            "action": "resume",
            "mode": "orchestra",
            "id": run,
            "token": version(state),
            "config": state["config"],
            "gate": state.get("plan_gate", True),
        }
    return ws.launch(follow)


def _save_note(folder: Path, attempt: Path, heading: str, status: str, summary: str) -> str:
    note = attempt / "handoff.md"
    note.write_text(f"# {heading}\n\n**{status}**\n\n{summary}\n", encoding="utf-8")
    return str(note.relative_to(folder.parent.parent.parent)) if (folder.parent.name == "runs") else note.name


def drive(worker) -> None:
    ws, req = worker.ws, worker.req
    project = ws.project
    run_id = req["id"]
    file = ws.state_file(run_id)
    folder = file.parent
    state = read(file)
    if state.get("mode") != "orchestra":
        raise ValueError("任务类型不匹配")

    worker.validate_current(state)
    worker.bind(run_id)
    ws.root.mkdir(parents=True, exist_ok=True)
    ctx_files = discover_project_context(project)
    ctx_line = f"项目规范与上下文参考（若相关请优先阅读）：{', '.join(ctx_files)}\n" if ctx_files else ""

    def save() -> None:
        write(file, state)

    def ensure_not_stopped(*_) -> None:
        if worker.stop.exists():
            raise KeyboardInterrupt

    def call_single(role_tag: str, route: str, prompt: str, statuses: list[str], *,
                    writable: bool = False, extra_schema: dict | None = None) -> tuple[dict, Path]:
        ensure_not_stopped()
        attempt = folder / f"{int(time.time() * 1000) % 10000000:07d}-{role_tag}-{uuid4().hex[:6]}"
        attempt.mkdir(parents=True, exist_ok=True)
        worker.start_stage(role_tag, route, attempt=attempt)
        try:
            res = invoke(
                route,
                role_tag,
                project,
                attempt,
                prompt,
                statuses,
                extra_schema=extra_schema,
                writable_override=writable,
                on_tick=worker.tick,
            )
            write(attempt / "receipt.json", {**res, "route": route})
            return res, attempt
        finally:
            worker.finish_stage()

    with FileLock(ws.root / "run.lock", blocking=False):
        # Optional updated config on resume / approve / feedback
        if req.get("replaceConfig") and req.get("config"):
            clean_cfg = validate_config(req["config"])
            state["config"] = clean_cfg
            state["plan_gate"] = clean_cfg["plan_gate"]
            # Update routes on existing workers matching by id
            by_id = {w["id"]: w for w in clean_cfg["workers"]}
            for w in state["board"]["workers"]:
                if w["id"] in by_id:
                    w.update(
                        name=by_id[w["id"]]["name"],
                        route=by_id[w["id"]]["route"],
                        writable=by_id[w["id"]]["writable"],
                    )
            save()

        # 1. Consume pending question reply if in `input`
        if state["next"] == "input":
            q = state.get("pending_question")
            if not q or req["action"] not in questions.RESPONSES:
                raise ValueError("请先回答当前问题，再继续任务")
            answer = questions.resolve(state, req)
            action = req["action"]
            state.pop("pending_question", None)
            if action == "end_input":
                state["next"] = "cancelled"
                state["board"]["phase"] = "cancelled"
                _log_supervision(state, "user_end", "cancelled", "用户结束了任务")
                save()
                return
            resume_stage = q.get("resume_stage") or "execute"
            target_wid = q.get("worker_id") or ""
            _log_supervision(state, "user_answer", "answered", f"用户答复：{answer}", worker_id=target_wid)
            if target_wid:
                w = _worker_by_id(state, target_wid)
                w["guidance"] = (w.get("guidance", "") + "\n用户补充决定：" + answer).strip()
                w["messages"].append({"role": "user", "text": answer})
                w["status"] = "pending"
                w["error"] = ""
            else:
                state["user_notes"] = (state.get("user_notes", "") + "\n用户答复：" + answer).strip()
            state["next"] = resume_stage
            save()

        # 2. Consume plan gate decision if in `confirm`
        if state["next"] == "confirm":
            if not worker.decision:
                return
            apply_plan_decision(state, worker.decision, worker.text)
            worker.decision = None
            save()
            if state["next"] == "cancelled":
                return

        # 3. Resume from paused
        if state["next"] == "paused":
            if worker.text:
                state["user_notes"] = (state.get("user_notes", "") + "\n用户补充说明：" + worker.text).strip()
                _log_supervision(state, "user_resume", "resume", f"用户补充并恢复：{worker.text}")
            if not state.get("plan_text"):
                state["next"] = "plan_draft"
            elif not state["board"].get("outline"):
                state["next"] = "lead_assign"
            elif any(w["status"] != "done" for w in state["board"]["workers"]):
                for w in state["board"]["workers"]:
                    if w["status"] in ("failed", "stopped", "running"):
                        w["status"] = "pending"
                        w["error"] = ""
                        w["retries"] = 0
                state["next"] = "execute"
            else:
                state["next"] = "fallback" if state.get("fallback_active") else "review"
            save()

        # 4. Main durable state loop
        while state["next"] not in ("confirm", "input", "paused", "complete", "cancelled"):
            ensure_not_stopped()
            stage = state["next"]
            cfg = state["config"]

            if stage == "plan_draft":
                state["board"]["phase"] = "planning"
                rounds = state["plan_rounds"]
                prev_feedback = "\n".join(
                    f"第 {r['version']} 版用户反馈：{r['feedback']}" for r in rounds if r.get("feedback")
                )
                prev_plan = state.get("plan_text", "")
                prompt = (
                    f"当前阶段：方案起草（严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                    f"{ctx_line}{state.get('prior_context', '')}"
                    f"原始任务：\n{state['task']}\n"
                    + (
                        f"上一版方案：\n{prev_plan}\n用户最新修改意见：\n{prev_feedback}\n"
                        "请先逐条回应用户反馈，再输出修订后的完整方案初稿。\n"
                        if prev_plan
                        else ""
                    )
                    + "请仅通过阅读文件给出清晰的实施方案初稿，包含目标拆解、涉及文件与接口、风险与边界条件、验收测试命令（写入方案供后续执行工位运行，本阶段不要运行命令）以及文档/汇报要求。\n"
                    "最终只输出 JSON，status 为 ready，summary 用中文 Markdown。"
                )
                res, attempt = call_single("plan_draft", cfg["plan_lead"], prompt, ["ready"], writable=False)
                note = _save_note(folder, attempt, "方案初稿", res["status"], res["summary"])
                rounds.append(
                    {
                        "version": len(rounds) + 1,
                        "draft": {
                            "route": cfg["plan_lead"],
                            "summary": res["summary"],
                            "note": note,
                            "activity": saved_activity(attempt),
                        },
                        "critiques": [
                            {"route": r, "summary": "", "note": "", "status": "pending", "error": "", "activity": None}
                            for r in cfg["plan_critics"]
                        ],
                        "debates": [],
                        "final": None,
                        "decision": None,
                        "feedback": "",
                    }
                )
                state["next"] = "plan_critique"
                save()
                continue

            if stage == "plan_critique":
                current_round = state["plan_rounds"][-1]
                target_debates = max(1, min(MAX_PLAN_DEBATE_ROUNDS, int(cfg.get("plan_debate_rounds", 1))))
                debates = current_round.setdefault("debates", [])
                proposal_text = current_round["draft"]["summary"]

                for d_idx in range(1, target_debates + 1):
                    ensure_not_stopped()
                    if d_idx > 1:
                        prev_debate = debates[-1]
                        prev_crit_txt = "\n\n".join(
                            f"### 红队审查 #{ci + 1}（{c['route']}）\n{c['summary']}"
                            for ci, c in enumerate(prev_debate["critiques"])
                            if c["status"] == "done"
                        )
                        rebuttal_prompt = (
                            f"当前阶段：方案多轮互辩 · 第 {d_idx}/{target_debates} 轮回应与修订（严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                            f"{ctx_line}{state.get('prior_context', '')}"
                            f"原始任务：\n{state['task']}\n"
                            f"上一轮方案：\n{proposal_text}\n"
                            f"红队质疑与补充：\n{prev_crit_txt}\n"
                            "请逐条回应红队质疑（说明采纳了哪些、保留了哪些分歧及理由），给出更新后的修订方案供下一轮检验。\n"
                            "最终只输出 JSON，status 为 ready，summary 用中文 Markdown。"
                        )
                        reb_res, reb_attempt = call_single("plan_draft", cfg["plan_lead"], rebuttal_prompt, ["ready"], writable=False)
                        reb_note = _save_note(folder, reb_attempt, f"方案修订（互辩第 {d_idx} 轮）", reb_res["status"], reb_res["summary"])
                        proposal_text = reb_res["summary"]
                    else:
                        reb_note = current_round["draft"]["note"]

                    slot_critics = [
                        {"route": r, "summary": "", "note": "", "status": "pending", "error": "", "activity": None}
                        for r in cfg["plan_critics"]
                    ]
                    debate_entry = {
                        "round": d_idx,
                        "proposal": {"route": cfg["plan_lead"], "summary": proposal_text, "note": reb_note},
                        "critiques": slot_critics,
                    }
                    debates.append(debate_entry)
                    current_round["critiques"] = slot_critics
                    save()

                    worker.update(
                        stage="plan_critique",
                        route=",".join(c["route"] for c in slot_critics),
                        started=int(time.time()),
                        activity=None,
                    )

                    def run_critic(idx: int, c_route: str, prop: str, rnum: int) -> tuple[int, dict | None, str, Path]:
                        ensure_not_stopped()
                        attempt = folder / f"{int(time.time() * 1000) % 10000000:07d}-r{rnum}c{idx}-{uuid4().hex[:6]}"
                        attempt.mkdir(parents=True, exist_ok=True)
                        prompt = (
                            f"当前阶段：方案红队审查（审查员 #{idx + 1} · 第 {rnum}/{target_debates} 轮讨论，严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                            f"{ctx_line}{state.get('prior_context', '')}"
                            f"原始任务：\n{state['task']}\n"
                            f"当前待审方案（来自 {cfg['plan_lead']}）：\n{prop}\n"
                            "请你站在独立技术审稿人与红队挑战者立场核查该方案与实际代码库：\n"
                            "1. 指出与项目现状矛盾或未经证实的假设；\n"
                            "2. 指出遗漏的边界条件、接口风险、测试盲区或不必要的复杂度；\n"
                            "3. 明确列出你认可的「共识点」、仍存在的「分歧点」以及具体修改建议。\n"
                            "若已完全解决前轮疑虑且无新增实质分歧，可返回 status=agree；否则返回 status=ready。禁止空洞附和。\n"
                            "最终只输出 JSON，summary 用中文 Markdown。"
                        )
                        try:
                            res = invoke(
                                c_route,
                                "plan",
                                project,
                                attempt,
                                prompt,
                                ["ready", "agree"],
                                writable_override=False,
                                on_tick=ensure_not_stopped,
                            )
                            return idx, res, "", attempt
                        except Exception as exc:
                            return idx, None, (str(exc) or "红队审查失败")[:400], attempt

                    with ThreadPoolExecutor(max_workers=MAX_CRITICS) as pool:
                        futures = [pool.submit(run_critic, i, c["route"], proposal_text, d_idx) for i, c in enumerate(slot_critics)]
                        for fut in futures:
                            idx, res, err, attempt = fut.result()
                            if res is not None:
                                note = _save_note(folder, attempt, f"红队审查 #{idx + 1}（第 {d_idx} 轮）", res["status"], res["summary"])
                                slot_critics[idx].update(
                                    status="done",
                                    verdict=res["status"],
                                    summary=res["summary"],
                                    note=note,
                                    error="",
                                    activity=saved_activity(attempt),
                                )
                            else:
                                slot_critics[idx].update(status="failed", error=err, activity=saved_activity(attempt))
                    save()
                    if not any(c["status"] == "done" for c in slot_critics):
                        raise ProviderError("方案红队审查全部失败：" + "; ".join(c["error"] for c in slot_critics if c["error"]))
                    # Early stop if all completed critics reached explicit consensus after at least 1 round
                    done_critics = [c for c in slot_critics if c["status"] == "done"]
                    if d_idx < target_debates and all(c.get("verdict") == "agree" for c in done_critics):
                        break

                state["next"] = "plan_converge"
                save()
                continue

            if stage == "plan_converge":
                current_round = state["plan_rounds"][-1]
                debates = current_round.get("debates") or []
                if debates:
                    debate_history = "\n\n".join(
                        f"## 第 {d['round']} 轮讨论\n"
                        f"### 方案提案（{d['proposal']['route']}）\n{d['proposal']['summary'][:3500]}\n\n"
                        + "\n\n".join(
                            f"### 红队 #{ci + 1}（{c['route']} · {c.get('verdict', 'ready')}）\n{c['summary'][:2500]}"
                            for ci, c in enumerate(d["critiques"])
                            if c["status"] == "done"
                        )
                        for d in debates
                    )
                else:
                    debate_history = "\n\n".join(
                        f"### 红队审查 #{i + 1}（{c['route']}）\n{c['summary']}"
                        for i, c in enumerate(current_round["critiques"])
                        if c["status"] == "done"
                    )
                worker_specs = "\n".join(
                    f"- {w['id']}（{w['name']} · {'可写' if w['writable'] else '只读'} · {w['route']}）"
                    for w in cfg["workers"]
                )
                prompt = (
                    f"当前阶段：方案收敛定稿（严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                    f"{ctx_line}{state.get('prior_context', '')}"
                    f"原始任务：\n{state['task']}\n"
                    f"多模型共 {len(debates) or 1} 轮讨论记录：\n{debate_history[-18000:]}\n"
                    f"后续已配置的子代理工位：\n{worker_specs}\n"
                    "请综合所有轮次的讨论结果，输出**完整、独立可执行**的最终方案供用户确认拍板，必须明确列出：\n"
                    "1. **多模型共识**：各方一致确认的结论与架构原则；\n"
                    "2. **分歧与取舍**：讨论中出现的分歧、各自理由及最终推荐选择；\n"
                    "3. **推荐实施方案**：目标与范围、关键文件/接口、各工位职责与依赖顺序、验收测试命令。\n"
                    "最终只输出 JSON，status 为 ready，summary 用中文 Markdown。"
                )
                res, attempt = call_single("plan_converge", cfg["plan_lead"], prompt, ["ready"], writable=False)
                note = _save_note(folder, attempt, f"收敛方案 v{current_round['version']}", res["status"], res["summary"])
                current_round["final"] = {
                    "route": cfg["plan_lead"],
                    "summary": res["summary"],
                    "note": note,
                    "activity": saved_activity(attempt),
                }
                state["plan_text"] = res["summary"]
                if state.get("plan_gate", True):
                    state["next"] = "confirm"
                    state["board"]["phase"] = "confirm"
                else:
                    current_round["decision"] = "automatic"
                    state["next"] = "lead_assign"
                    state["board"]["phase"] = "assigning"
                save()
                continue

            if stage == "lead_assign":
                state["board"]["phase"] = "assigning"
                worker_list = "\n".join(
                    f"- worker_id={w['id']} | 名称={w['name']} | 类型={w['kind']} | 权限={'可写' if w['writable'] else '只读'} | 模型={w['route']}"
                    for w in cfg["workers"]
                )
                base_prompt = (
                    f"当前阶段：主控拆单分工（只读，不直接写业务代码）。工作目录：{project}\n"
                    f"{ctx_line}{state.get('prior_context', '')}"
                    f"原始任务：\n{state['task']}\n"
                    f"用户已确认的最终方案：\n{state['plan_text']}\n"
                    f"可用子代理工位清单：\n{worker_list}\n"
                    "请你作为执行主控，将已确认方案精准拆分为上述每个工位的执行工单：\n"
                    "1. plan_tasks 必须覆盖清单中每一个 worker_id；\n"
                    "2. depends_on 声明前置依赖的 worker_id 列表（严禁环路；例如汇报/文档撰写如需依赖后端真实代码与测试结果，必须把 backend 放入 depends_on）；\n"
                    "3. allowed_paths 列出该工位允许修改的相对目录/文件前缀白名单（只读工位填 []；若需全项目读写可填 [\".\"]）；\n"
                    "4. verify_cmd 填写该工位完成后应自检的验证命令（无则填 \"\"）；\n"
                    "5. summary 用中文 Markdown 简述分工、依赖关系与监工验收重点。\n"
                    "严格按 JSON Schema 输出，status 为 ready。"
                )
                assigned = None
                last_err = ""
                outline = ""
                for attempt_idx in range(2):
                    prompt = base_prompt + (f"\n上次分工校验失败：{last_err}，请修正。" if last_err else "")
                    res, attempt = call_single(
                        "lead_assign",
                        cfg["lead"],
                        prompt,
                        ["ready"],
                        writable=False,
                        extra_schema=PLAN_ASSIGN_SCHEMA,
                    )
                    outline = res["summary"]
                    try:
                        assigned = normalize_assignments(res.get("plan_tasks") or [], cfg["workers"])
                        break
                    except ValueError as exc:
                        last_err = str(exc)
                if assigned is None:
                    # Safe fallback: sequential chain in configured order
                    assigned = [
                        {
                            "worker_id": w["id"],
                            "instruction": f"按已确认方案完成「{w['name']}」部分工作并记录验证证据。",
                            "depends_on": [cfg["workers"][i - 1]["id"]] if i > 0 else [],
                            "allowed_paths": ["."],
                            "verify_cmd": "",
                        }
                        for i, w in enumerate(cfg["workers"])
                    ]
                    _log_supervision(state, "assign_fallback", "fallback", f"主控分工校验未通过（{last_err}），已降级为按序执行。")

                by_wid = {t["worker_id"]: t for t in assigned}
                for w in state["board"]["workers"]:
                    spec = by_wid[w["id"]]
                    w.update(
                        status="pending",
                        instruction=spec["instruction"],
                        depends_on=spec["depends_on"],
                        allowed_paths=spec["allowed_paths"],
                        verify_cmd=spec["verify_cmd"],
                        guidance="",
                        retries=0,
                        error="",
                        changed_files=[],
                        out_of_scope_files=[],
                        diff_summary="",
                    )
                state["board"]["outline"] = outline
                _log_supervision(state, "assign", "ready", outline)
                state["next"] = "execute"
                state["board"]["phase"] = "executing"
                save()
                continue

            if stage == "execute":
                state["board"]["phase"] = "executing"
                save()
                _run_execution_phase(worker, state, folder, project, save, call_single, ctx_line)
                save()
                continue

            if stage == "lead_integrate":
                state["board"]["phase"] = "integrating"
                worker_reports = "\n\n".join(
                    f"### 工位：{w['name']}（{w['id']} · {w['route']} · {w['status']}）\n"
                    f"- 分配任务：{w['instruction']}\n"
                    f"- 改动文件：{', '.join(w.get('changed_files') or []) or '无'}\n"
                    f"- 越界告警：{', '.join(w.get('out_of_scope_files') or []) or '无'}\n"
                    f"- 产出回复：\n{(w['messages'][-1]['text'] if w.get('messages') else '')[:3500]}\n"
                    f"- 工作区差异：\n{(w.get('diff_summary') or '')[:1500]}"
                    for w in state["board"]["workers"]
                )
                prompt = (
                    f"当前阶段：主控汇总整合（只读，不修改业务代码）。工作目录：{project}\n"
                    f"{ctx_line}原始任务：\n{state['task']}\n"
                    f"已确认方案：\n{state['plan_text']}\n"
                    f"各子代理完工汇报：\n{worker_reports}\n"
                    "请核对所有子代理交付物是否覆盖已确认方案，产出清晰的《交付物汇总》，包含：\n"
                    "1. 各工位完成情况与关键文件路径；\n"
                    "2. 已运行的测试/验证结果；\n"
                    "3. 提请独立终审重点核查的风险点或未覆盖项。\n"
                    "最终只输出 JSON，status 为 ready，summary 用中文 Markdown。"
                )
                res, attempt = call_single("lead_integrate", cfg["lead"], prompt, ["ready"], writable=False)
                note = _save_note(folder, attempt, "主控汇总整合", res["status"], res["summary"])
                state["board"]["integration"] = {
                    "route": cfg["lead"],
                    "summary": res["summary"],
                    "note": note,
                    "at": int(time.time()),
                    "activity": saved_activity(attempt),
                }
                _log_supervision(state, "integrate", "ready", res["summary"])
                state["next"] = "fallback" if state.get("fallback_active") else "review"
                save()
                continue

            if stage in ("review", "fallback"):
                state["board"]["phase"] = "reviewing"
                route = cfg["fallback"] if stage == "fallback" else cfg["review"]
                integ = (state["board"].get("integration") or {}).get("summary", "")
                worker_evidence = "\n\n".join(
                    f"- **{w['name']}**（{w['id']} · {w['route']}）：改动文件 `{', '.join(w.get('changed_files') or []) or '无'}`\n"
                    f"  最新回复：{(w['messages'][-1]['text'] if w.get('messages') else '')[:1800]}"
                    for w in state["board"]["workers"]
                )
                prompt = (
                    f"当前阶段：独立只读终审（严禁修改文件）。工作目录：{project}\n"
                    f"{ctx_line}原始任务：\n{state['task']}\n"
                    f"用户已确认方案：\n{state['plan_text']}\n"
                    f"主控整合汇总：\n{integ}\n"
                    f"各工位交付摘要：\n{worker_evidence}\n"
                    + (f"用户补充说明：\n{state['user_notes']}\n" if state.get("user_notes") else "")
                    + "请你直接检查磁盘上的真实文件与测试结果，重点核查**三者一致性**：\n"
                    "1. 实际代码与测试是否满足已确认方案与验收条件；\n"
                    "2. 汇报/文档中引用的文件路径、指标、实现细节是否与真实代码和测试一致（严禁编造数据）；\n"
                    "3. 若发现问题，请明确指出属于哪个工位（worker_id）及具体返工要求。\n"
                    + questions.RULES
                    + "\n通过用 approve，需要返工用 revise，重大疑难用 escalate，需人工拍板用 needs_input。"
                    "最终只输出 JSON。"
                )
                try:
                    res, attempt = call_single(
                        stage,
                        route,
                        prompt,
                        ["approve", "revise", "escalate", "needs_input"],
                        writable=False,
                    )
                except QuotaExhausted as exc:
                    if stage == "review" and route.lower().startswith("agy:claude"):
                        worker.quota_fallback_notice(route, cfg["fallback"], str(exc))
                        _log_supervision(
                            state,
                            "quota_fallback",
                            "fallback",
                            f"AGY Claude 终审额度耗尽，自动切换至 {cfg['fallback']}",
                        )
                        state["fallback_active"] = True
                        state["next"] = "fallback"
                        save()
                        continue
                    raise

                note = _save_note(folder, attempt, STAGE_LABELS[stage], res["status"], res["summary"])
                audit_round = len(state["board"]["audits"]) + 1
                state["board"]["audits"].append(
                    {
                        "round": audit_round,
                        "role": stage,
                        "route": route,
                        "status": res["status"],
                        "summary": res["summary"],
                        "note": note,
                        "at": int(time.time()),
                        "activity": saved_activity(attempt),
                    }
                )
                verdict = res["status"]
                if verdict == "approve":
                    state["next"] = "complete"
                    state["board"]["phase"] = "done"
                elif verdict == "needs_input":
                    q = questions.pending(res, stage, route)
                    q["resume_stage"] = stage
                    state["pending_question"] = q
                    state["next"] = "input"
                    state["board"]["phase"] = "input"
                elif verdict in ("revise", "escalate") and state["board"]["audit_round"] < MAX_AUDIT_ROUNDS:
                    state["board"]["audit_round"] += 1
                    state["next"] = "lead_rework"
                    state["board"]["phase"] = "reworking"
                else:
                    state["next"] = "paused"
                    state["board"]["phase"] = "paused"
                save()
                continue

            if stage == "lead_rework":
                last_audit = state["board"]["audits"][-1]
                worker_list = "\n".join(
                    f"- {w['id']}（{w['name']} · 依赖={w.get('depends_on') or []}）"
                    for w in state["board"]["workers"]
                )
                prompt = (
                    f"当前阶段：主控定向返工派发（只读）。工作目录：{project}\n"
                    f"独立终审意见（状态 {last_audit['status']}）：\n{last_audit['summary']}\n"
                    f"现有工位：\n{worker_list}\n"
                    "请只选择需要返工的工位写入 rework_targets，给出精确修复指令（不要无故重跑未受影响的工位；若上游返工，依赖它的下游会自动同步刷新）。\n"
                    "严格按 JSON Schema 输出，status 为 ready。"
                )
                res, attempt = call_single(
                    "lead_rework",
                    cfg["lead"],
                    prompt,
                    ["ready"],
                    writable=False,
                    extra_schema=LEAD_REWORK_SCHEMA,
                )
                targets = res.get("rework_targets") or []
                valid_ids = {w["id"] for w in state["board"]["workers"]}
                chosen = {}
                for item in targets:
                    if isinstance(item, dict):
                        wid = str(item.get("worker_id") or "").strip().lower()
                        ins = str(item.get("instruction") or "").strip()
                        if wid in valid_ids and ins:
                            chosen[wid] = ins
                if not chosen:
                    # Fallback: target the first writable worker
                    first = next((w for w in state["board"]["workers"] if w["writable"]), state["board"]["workers"][0])
                    chosen[first["id"]] = f"根据独立终审意见修复问题：\n{last_audit['summary'][:2000]}"

                affected = _dependents_of(state["board"]["workers"], set(chosen))
                for w in state["board"]["workers"]:
                    if w["id"] in affected:
                        w["status"] = "pending"
                        w["error"] = ""
                        w["retries"] = 0
                        if w["id"] in chosen:
                            w["guidance"] = f"【终审返工第 {state['board']['audit_round']} 轮】\n{chosen[w['id']]}"
                        else:
                            w["guidance"] = (
                                f"【上游已按终审意见返工】请基于最新上游改动与测试证据同步刷新「{w['name']}」产出。"
                            )
                _log_supervision(
                    state,
                    "rework",
                    "revise",
                    f"终审打回，主控派修：{', '.join(sorted(affected))}\n{res['summary']}",
                )
                state["next"] = "execute"
                state["board"]["phase"] = "executing"
                save()
                continue


def _run_execution_phase(worker, state: dict, folder: Path, project: Path, save, call_single, ctx_line: str) -> None:
    cfg = state["config"]
    workers = state["board"]["workers"]
    session = folder / worker.job["key"]
    session.mkdir(mode=0o700, exist_ok=True)
    use_hc = _use_hc()
    hc_bin = shutil.which("hc") if use_hc else None
    clients = {
        parse_route(r)[0]: shutil.which(parse_route(r)[0])
        for r in [cfg["lead"], *(w["route"] for w in workers)]
    }
    conf = {
        "project": str(project),
        "stop": str(worker.stop),
        "clients": clients,
        "node": shutil.which("node"),
        "pid": os.getpid(),
    }
    write(session / "config.json", conf)
    worker_timeout = int(os.environ.get("FUGUE_ORCHESTRA_WORKER_TIMEOUT", "900"))
    stall_timeout = int(os.environ.get("FUGUE_ORCHESTRA_STALL_TIMEOUT", "300"))
    worker_baselines: dict[str, dict[str, tuple[int, int]]] = {}

    def build_worker_prompt(w: dict) -> str:
        upstream = _upstream_context(state, w)
        scope_note = (
            "允许改动的目录/文件范围：" + ", ".join(w["allowed_paths"])
            if w.get("allowed_paths")
            else "允许按方案改动相关文件"
        )
        if not w["writable"]:
            mode_rule = "严格只读分析，禁止修改任何项目文件，禁止执行终端/Bash 命令。"
        elif w.get("kind") == "doc":
            mode_rule = (
                f"你可以编辑和创建文档/汇报文件（{scope_note}），请勿修改范围外的代码文件，"
                "且不要执行终端/Bash 命令，直接基于上游工位提供的真实代码差异与测试结果撰写。"
            )
        else:
            mode_rule = f"你可以在工作区修改文件并运行验证命令。{scope_note}，请勿修改范围外的无关文件。"
        verify_note = f"\n建议验证命令：{w['verify_cmd']}" if w.get("verify_cmd") else ""
        guidance_note = f"\n【主控/用户最新纠偏与补充指令（必须优先遵循）】：\n{w['guidance']}" if w.get("guidance") else ""
        prior_self = ""
        if w.get("messages"):
            hist = "\n".join(f"- {m['role']}：{m['text'][:1200]}" for m in w["messages"][-4:])
            prior_self = f"\n本工位历史记录：\n{hist}\n"
        return (
            f"当前工位：{w['name']}（worker_id={w['id']}）。工作目录：{project}\n"
            f"{ctx_line}原始任务：\n{state['task']}\n"
            f"已确认方案：\n{state['plan_text']}\n"
            f"主控分配给你的具体任务：\n{w['instruction']}{verify_note}\n"
            + (f"上游工位真实产出与代码差异（严禁虚构未出现的结果）：\n{upstream}\n" if upstream else "")
            + prior_self
            + guidance_note
            + f"\n执行纪律：{mode_rule}\n"
            + questions.RULES
            + (questions.WRITE_RULES if w["writable"] else "")
            + "\n完成用 done，遇到阻塞/需主控协调或重大风险用 escalate，需要人工确认/回答用 needs_input。"
            "summary 用中文 Markdown 写明你实际做了什么、改了哪些文件、运行了什么检查和结果。"
        )

    def execute_batch(batch: list[dict]) -> list[tuple[dict, dict, list[str], list[str], str]]:
        """Run a batch of workers (parallel if read-only, single if writable) with watchdog."""
        pre_snap = None
        if any(w["writable"] for w in batch):
            snap_now = snapshot_files(project)
            for w in batch:
                if w["writable"] and w["id"] not in worker_baselines:
                    worker_baselines[w["id"]] = snap_now
            pre_snap = snap_now
        results: list[tuple[dict, dict, list[str], list[str], str]] = []
        trackers: dict[str, tuple[Activity, Path, float]] = {}
        futures = {}
        start_times: dict[str, float] = {}
        last_activity_at: dict[str, float] = {}
        last_log_bytes: dict[str, int] = {}

        with ThreadPoolExecutor(max_workers=max(1, len(batch))) as pool:
            for w in batch:
                slot = f"{w['id']}-{uuid4().hex[:8]}"
                slot_dir = session / slot
                slot_dir.mkdir(parents=True, exist_ok=True)
                statuses = ["done", "escalate", *questions.QUESTIONS] if w["writable"] else ["done", "escalate", "needs_input"]
                write(
                    slot_dir / "request.json",
                    {
                        "worker_id": w["id"],
                        "route": w["route"],
                        "writable": w["writable"],
                        "prompt": build_worker_prompt(w),
                        "statuses": statuses,
                    },
                )
                (session / f"{w['id']}.stop").unlink(missing_ok=True)
                now = time.time()
                w.update(status="running", error="", started=int(now), ended=0, activity=None)
                start_times[w["id"]] = time.monotonic()
                last_activity_at[w["id"]] = time.monotonic()
                last_log_bytes[w["id"]] = 0
                trackers[w["id"]] = (Activity(slot_dir / "turn"), slot_dir / "turn", now)
                if use_hc and hc_bin:
                    fut = pool.submit(_hc_terminal, hc_bin, project, session, slot, state["board"].get("terminal", ""))
                else:
                    fut = pool.submit(_run_child_slot_inline, session, slot)
                futures[fut] = w
            worker.update(
                stage="execute",
                route=",".join(w["route"] for w in batch),
                started=int(time.time()),
                activity=None,
            )
            save()

            while futures:
                if worker.stop.exists():
                    (session / "closed").touch()
                done_set, _ = wait(futures, timeout=0.35, return_when=FIRST_COMPLETED)
                changed = False
                now_mono = time.monotonic()
                for fut in done_set:
                    w = futures.pop(fut)
                    tracker, _, _ = trackers.pop(w["id"])
                    w["activity"] = _compact_activity(tracker, finished=True)
                    w["ended"] = int(time.time())
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {"error": (str(exc) or "子代理运行异常")[:500]}
                    changed_files: list[str] = []
                    out_of_scope: list[str] = []
                    diff_summary = ""
                    if pre_snap is not None and w["writable"]:
                        post_snap = snapshot_files(project)
                        base_snap = worker_baselines.get(w["id"], pre_snap)
                        changed_files = diff_snapshots(base_snap, post_snap)
                        out_of_scope = check_scope(changed_files, w.get("allowed_paths") or [])
                        diff_summary = collect_diff_summary(project, changed_files)
                    results.append((w, res, changed_files, out_of_scope, diff_summary))
                    changed = True

                # Watchdog poll on active workers (0 LLM tokens!)
                for wid, (tracker, turn_dir, _) in list(trackers.items()):
                    w = _worker_by_id(state, wid)
                    recent = _compact_activity(tracker, finished=False)
                    if w.get("activity") != recent:
                        w["activity"] = recent
                        changed = True
                    log_bytes = sum(
                        (turn_dir / fn).stat().st_size
                        for fn in ("stdout.log", "stderr.log")
                        if (turn_dir / fn).is_file()
                    )
                    if log_bytes > last_log_bytes.get(wid, 0):
                        last_log_bytes[wid] = log_bytes
                        last_activity_at[wid] = now_mono
                    if now_mono - start_times[wid] > worker_timeout:
                        (session / f"{wid}.stop").touch()
                        w["error"] = f"工位运行超过 {worker_timeout} 秒超时，已中断交由主控裁决"
                        changed = True
                    elif now_mono - last_activity_at[wid] > stall_timeout:
                        (session / f"{wid}.stop").touch()
                        w["error"] = f"工位连续 {stall_timeout} 秒无活动输出，疑似卡住，已交由主控裁决"
                        changed = True
                if changed:
                    save()
                if worker.stop.exists() and not futures:
                    raise KeyboardInterrupt
        return results

    try:
        while True:
            if worker.stop.exists():
                raise KeyboardInterrupt
            if all(w["status"] == "done" for w in workers):
                state["next"] = "lead_integrate"
                return
            ready = [
                w
                for w in workers
                if w["status"] == "pending"
                and all(_worker_by_id(state, dep)["status"] == "done" for dep in (w.get("depends_on") or []))
            ]
            if not ready:
                state["next"] = "paused"
                state["board"]["phase"] = "paused"
                return

            # Parallelize ready read-only workers; serialize writable workers one-by-one for exact diff attribution.
            ro_ready = [w for w in ready if not w["writable"]]
            batch = ro_ready if ro_ready else [ready[0]]
            batch_results = execute_batch(batch)

            for w, res, changed_files, out_of_scope, diff_summary in batch_results:
                if res.get("terminal"):
                    w["terminal"] = res["terminal"]
                if w["writable"]:
                    w["changed_files"] = changed_files
                    w["out_of_scope_files"] = out_of_scope
                    w["diff_summary"] = diff_summary
                manual_stop = (session / f"{w['id']}.stop").exists() and not w.get("error")
                if res.get("stopped") and manual_stop:
                    w["status"] = "stopped"
                    _log_supervision(state, "worker_stop", "stopped", f"工位「{w['name']}」已被手动停止", worker_id=w["id"])
                    save()
                    continue
                if res.get("summary"):
                    w["messages"].append({"role": "worker", "route": w["route"], "text": res["summary"]})

                # Event-driven Lead supervision checkpoint!
                state["board"]["phase"] = "supervising"
                save()
                event_desc = (
                    f"报错/中断：{res.get('error') or w.get('error')}"
                    if (res.get("error") or res.get("stopped"))
                    else f"返回状态：{res.get('status')}"
                )
                scope_alert = (
                    f"\n⚠️ 检测到越界修改（超出 allowed_paths={w.get('allowed_paths')}）：{', '.join(out_of_scope)}"
                    if out_of_scope
                    else "\n文件改动范围检查：正常"
                )
                question_block = (
                    f"\n子代理向用户/主控提出的问题：{res.get('question')}\n候选项：{res.get('options') or []}"
                    if res.get("question")
                    else ""
                )
                remaining = ", ".join(f"{x['id']}({x['status']})" for x in workers)
                sup_prompt = (
                    f"当前阶段：主控监工裁决（只读）。工作目录：{project}\n"
                    f"被检查工位：{w['name']}（{w['id']} · {w['route']} · 已重试 {w['retries']}/{MAX_SUPERVISE_FIXES} 次）\n"
                    f"分配任务：{w['instruction']}\n"
                    f"本轮事件：{event_desc}{scope_alert}{question_block}\n"
                    f"子代理输出：\n{(res.get('summary') or '（无摘要）')[:3500]}\n"
                    f"工作区真实变动：\n{diff_summary or '（无变动）'}\n"
                    f"全局工位状态：{remaining}\n"
                    "请你作为执行主控给出裁决：\n"
                    "- accept：该工位交付合格，允许放行下游依赖（若无实质错误且无需纠偏则选 accept）；\n"
                    "- nudge：存在越界修改、遗漏验收项或未达标之处，给出具体纠偏指令 guidance 让该工位立即返修；\n"
                    "- retry：发生临时错误/中断，可重跑该工位；\n"
                    "- needs_input：超出已确认方案范围、必须由人类拍板时填写 question 与 options；\n"
                    "- abort：持续失败无法继续，暂停等待人工介入。\n"
                    + questions.RULES
                    + "\n严格按 JSON Schema 输出，必须提供 status、summary、guidance、question、options。"
                )
                sup_res, _ = call_single(
                    "lead_supervise",
                    cfg["lead"],
                    sup_prompt,
                    ["accept", "nudge", "retry", "needs_input", "abort"],
                    writable=False,
                    extra_schema=LEAD_SUPERVISE_SCHEMA,
                )
                verdict = sup_res["status"]
                guidance = str(sup_res.get("guidance") or "").strip()
                _log_supervision(state, "supervise", verdict, sup_res["summary"], worker_id=w["id"])

                if verdict == "accept":
                    w["status"] = "done"
                    w["error"] = ""
                    w["guidance"] = ""
                elif verdict in ("nudge", "retry"):
                    if w["retries"] < MAX_SUPERVISE_FIXES:
                        w["retries"] += 1
                        w["status"] = "pending"
                        w["error"] = ""
                        w["guidance"] = guidance or sup_res["summary"]
                    else:
                        w["status"] = "failed"
                        w["error"] = f"主控纠偏达到上限（{MAX_SUPERVISE_FIXES} 次）：{sup_res['summary'][:300]}"
                        state["next"] = "paused"
                        state["board"]["phase"] = "paused"
                        save()
                        return
                elif verdict == "needs_input":
                    q = questions.pending(sup_res, "lead_supervise", cfg["lead"])
                    q["resume_stage"] = "execute"
                    q["worker_id"] = w["id"]
                    state["pending_question"] = q
                    w["status"] = "pending"
                    state["next"] = "input"
                    state["board"]["phase"] = "input"
                    save()
                    return
                else:
                    w["status"] = "failed"
                    w["error"] = sup_res["summary"][:400]
                    state["next"] = "paused"
                    state["board"]["phase"] = "paused"
                    save()
                    return
                state["board"]["phase"] = "executing"
                save()
    finally:
        (session / "closed").touch()


if __name__ == "__main__":
    os.umask(0o077)
    sess_dir, slot_name = Path(sys.argv[1]), sys.argv[2]
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}-[0-9a-f]{8}", slot_name) or sess_dir.resolve() != sess_dir:
        raise ValueError("无效子代理槽位")
    res = _run_child_slot_inline(sess_dir, slot_name)
    write(sess_dir / slot_name / "result.json", res)
