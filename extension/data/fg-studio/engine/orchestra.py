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
MAX_EXTRA_WORKERS = 2
MAX_TOTAL_WORKERS = 6
MAX_SUB_WORKERS = 3
MAX_DEPTH = 3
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
    "plan_revise": "快速修订方案",
    "confirm": "待确认方案",
    "lead_assign": "主控拆单分工",
    "dept_plan": "部门拆单分派",
    "dept_integrate": "部门汇总交付",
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
    {"id": "backend", "name": "后端实现", "kind": "code", "writable": True, "can_delegate": True},
    {"id": "report", "name": "汇报撰写", "kind": "doc", "writable": True, "can_delegate": False},
    {"id": "frontend", "name": "前端实现", "kind": "code", "writable": True, "can_delegate": True},
    {"id": "test", "name": "测试验证", "kind": "test", "writable": True, "can_delegate": False},
    {"id": "research", "name": "资料调研", "kind": "research", "writable": False, "can_delegate": False},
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

PLAN_ASSIGN_WITH_EXTRA_SCHEMA = {
    **PLAN_ASSIGN_SCHEMA,
    "extra_workers": {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
                "kind": {"type": "string", "enum": ["code", "doc", "test", "research", "custom"]},
                "route": {"type": "string"},
                "writable": {"type": "boolean"},
                "can_delegate": {"type": "boolean"},
                "instruction": {"type": "string"},
                "depends_on": {"type": "array", "items": {"type": "string"}},
                "allowed_paths": {"type": "array", "items": {"type": "string"}},
                "verify_cmd": {"type": "string"},
            },
            "required": [
                "id",
                "name",
                "kind",
                "route",
                "writable",
                "can_delegate",
                "instruction",
                "depends_on",
                "allowed_paths",
                "verify_cmd",
            ],
        },
    },
}

DEPT_PLAN_SCHEMA = {
    "mode": {"type": "string", "enum": ["direct", "delegate"]},
    "sub_tasks": {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
                "route": {"type": "string"},
                "writable": {"type": "boolean"},
                "instruction": {"type": "string"},
                "depends_on": {"type": "array", "items": {"type": "string"}},
                "allowed_paths": {"type": "array", "items": {"type": "string"}},
                "verify_cmd": {"type": "string"},
            },
            "required": [
                "id",
                "name",
                "route",
                "writable",
                "instruction",
                "depends_on",
                "allowed_paths",
                "verify_cmd",
            ],
        },
    },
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
    if health is None:
        available = [k for k in ("agy", "codex", "gemini", "claude") if shutil.which(k)]

    def prefer(*names):
        cmd = next((n for n in names if n in available), available[0] if available else names[0])
        return f"{cmd}:default"

    plan_lead = report = prefer("agy", "gemini", "codex", "claude")
    lead = backend = fallback = prefer("codex", "claude", "agy", "gemini")
    critic = prefer("codex", "claude", "gemini", "agy")
    review = prefer("agy", "claude", "gemini", "codex")

    return {
        "plan_lead": plan_lead,
        "plan_critics": [critic],
        "plan_debate_rounds": 2,
        "lead": lead,
        "allow_dynamic_workers": True,
        "workers": [
            {"id": "backend", "name": "后端实现", "kind": "code", "route": backend, "writable": True, "can_delegate": True, "sub_route": ""},
            {"id": "report", "name": "汇报撰写", "kind": "doc", "route": report, "writable": True, "can_delegate": False, "sub_route": ""},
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
        raw_route = str(item.get("route") or "").strip()
        route = _norm_route(raw_route) if raw_route else _norm_route(default_route)
        writable = item.get("writable")
        if not isinstance(writable, bool):
            raise ValueError(f"工位 {wid} 必须明确选择只读或可写")
        can_delegate = item.get("can_delegate", False)
        if not isinstance(can_delegate, bool):
            raise ValueError(f"工位 {wid} 的部门分派开关无效")
        sub_route_raw = str(item.get("sub_route") or "").strip()
        sub_route = _norm_route(sub_route_raw) if sub_route_raw else ""
        workers.append(
            dict(
                id=wid,
                name=name,
                kind=kind,
                route=route,
                writable=writable,
                can_delegate=can_delegate,
                sub_route=sub_route,
            )
        )

    allow_dynamic = cfg.get("allow_dynamic_workers", False)
    if not isinstance(allow_dynamic, bool):
        raise ValueError("主控动态扩编开关无效")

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
        "allow_dynamic_workers": allow_dynamic,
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


def required_routes(cfg: dict, stage: str = "all", state: dict | None = None) -> list[str]:
    clean = validate_config(cfg)
    extra_routes: list[str] = []
    if isinstance(state, dict):
        for w in (state.get("board") or {}).get("workers") or []:
            if w.get("route"):
                extra_routes.append(w["route"])
            for s in w.get("sub_workers") or []:
                if s.get("route"):
                    extra_routes.append(s["route"])
    sub_routes = [w["sub_route"] for w in clean["workers"] if w.get("sub_route")]
    if stage in ("plan", "plan_draft", "plan_critique", "plan_converge"):
        return [clean["plan_lead"], *clean["plan_critics"]]
    if stage in ("lead_assign", "execute", "lead_supervise", "lead_integrate", "lead_rework"):
        return [clean["lead"], *(w["route"] for w in clean["workers"]), *sub_routes, *extra_routes, clean["review"]]
    if stage == "review":
        return [clean["review"]]
    if stage == "fallback":
        return [clean["fallback"]]
    return [
        clean["plan_lead"],
        *clean["plan_critics"],
        clean["lead"],
        *(w["route"] for w in clean["workers"]),
        *sub_routes,
        *extra_routes,
        clean["review"],
    ]


def _make_worker_record(w: dict, *, depth: int = 2, dynamic: bool = False) -> dict:
    return {
        **w,
        "depth": depth,
        "dynamic": bool(dynamic),
        "can_delegate": bool(w.get("can_delegate", False)) and depth < MAX_DEPTH,
        "sub_route": str(w.get("sub_route") or ""),
        "delegation_mode": "",
        "delegation_outline": "",
        "sub_workers": [],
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
        "steering_notes": [],
        "board": {
            "phase": "planning",
            "terminal": "",
            "outline": "",
            "activity": None,
            "audit_round": 0,
            "workers": [_make_worker_record(w, depth=2, dynamic=False) for w in clean["workers"]],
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


def _write_compact(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def snapshot_files(project: Path, limit: int = 250000) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}

    def fail(exc):
        raise ValueError("无法完整检查项目文件，请检查访问权限后继续") from exc

    stack: list[tuple[str, str]] = [(str(project), "")]
    while stack:
        cur, rel_dir = stack.pop()
        try:
            with os.scandir(cur) as entries:
                for entry in entries:
                    name = entry.name
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        fail(exc)
                    if is_dir:
                        if name in IGNORE_DIRS:
                            continue
                        stack.append((entry.path, f"{rel_dir}/{name}" if rel_dir else name))
                        continue
                    if name in IGNORE_DIRS and entry.is_symlink():
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        fail(exc)
                    if len(result) >= limit:
                        raise ValueError(f"项目超过 {limit} 个文件，无法完整检查改动范围。请缩小项目目录。")
                    result[f"{rel_dir}/{name}" if rel_dir else name] = (st.st_size, st.st_mtime_ns)
        except OSError as exc:
            fail(exc)
    return result


def diff_snapshots(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    changed = []
    for path in set(before) | set(after):
        if before.get(path) != after.get(path):
            changed.append(path)
    return sorted(changed)


def _scope_path(value: str) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise ValueError("改动范围必须是项目内的相对路径")
    path = value.removeprefix("./").removesuffix("/")
    if (not path or any(part in ("", ".", "..") or part in IGNORE_DIRS for part in path.split("/"))
            or re.search(r"[\x00-\x1f*?\[\]\\:]", path)):
        raise ValueError("改动范围请写具体的相对目录或文件，不能使用项目根目录、通配符或忽略目录")
    return path


def check_scope(changed_files: list[str], allowed_paths: list[str]) -> list[str]:
    prefixes = [_scope_path(p) for p in allowed_paths]
    return [path for path in changed_files
            if not any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)]


def _previewable(project: Path, rel: str) -> bool:
    p = project / rel
    try:
        return (p.resolve() == p and p.is_relative_to(project) and p.is_file()
                and p.stat().st_nlink == 1 and p.stat().st_size <= 64000
                and not any(part.startswith(".") for part in Path(rel).parts)
                and p.suffix.lower() not in {".pem", ".key", ".p12", ".pfx"})
    except (OSError, RuntimeError):
        return False


def collect_diff_summary(project: Path, changed_files: list[str]) -> str:
    if not changed_files:
        return "（工作区无文件变动）"
    parts = [f"变更文件（{len(changed_files)} 个）：" + ", ".join(changed_files[:20])]
    changed_files = [rel for rel in changed_files if _previewable(project, rel)]
    if changed_files and (project / ".git").exists():
        try:
            stat = subprocess.run(
                ["git", "--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--stat", "--", *changed_files[:25]],
                cwd=project,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True, errors="replace",
                timeout=10,
                check=False,
            )
            if stat.stdout.strip():
                parts.append("git diff --stat:\n" + stat.stdout.strip()[:1200])
            diff = subprocess.run(
                ["git", "--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--", *changed_files[:15]],
                cwd=project,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True, errors="replace",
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
        if _previewable(project, rel):
            try:
                txt = p.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if txt and "\x00" not in txt:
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
    if not isinstance(raw_tasks, list):
        raise ValueError("分工必须是工单列表")
    for item in raw_tasks:
        if not isinstance(item, dict):
            raise ValueError("分工条目无效")
        wid = str(item.get("worker_id") or "").strip().lower()
        if wid not in valid_set or wid in by_id:
            raise ValueError(f"未知或重复工位：{wid}")
        instr = item.get("instruction")
        if not isinstance(instr, str) or not instr.strip() or len(instr) > 4000:
            raise ValueError(f"工位 {wid} 的任务说明无效")
        deps = item.get("depends_on")
        if (not isinstance(deps, list) or any(not isinstance(d, str) or d not in valid_set or d == wid for d in deps)
                or len(set(deps)) != len(deps)):
            raise ValueError(f"工位 {wid} 的依赖无效")
        paths = item.get("allowed_paths")
        if not isinstance(paths, list) or len(paths) > 20:
            raise ValueError(f"工位 {wid} 的改动范围无效")
        allowed = [_scope_path(p) for p in paths]
        verify_cmd = str(item.get("verify_cmd") or "").strip()[:300]
        by_id[wid] = dict(
            worker_id=wid,
            instruction=instr.strip(),
            depends_on=deps,
            allowed_paths=allowed,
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
    for w in workers:
        if bool(by_id[w["id"]]["allowed_paths"]) != w["writable"]:
            raise ValueError("可写工位必须列出具体改动范围，只读工位必须填空列表")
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


def _path_within(child_path: str, parent_paths: list[str]) -> bool:
    norm = _scope_path(child_path)
    parents = [_scope_path(p) for p in parent_paths]
    return any(norm == p or norm.startswith(p + "/") for p in parents)


def _check_acyclic(ids: list[str], deps_by_id: dict[str, list[str]], err_msg: str) -> None:
    indeg = {wid: len(deps_by_id[wid]) for wid in ids}
    adj: dict[str, list[str]] = {wid: [] for wid in ids}
    for wid in ids:
        for dep in deps_by_id[wid]:
            adj[dep].append(wid)
    q = deque(wid for wid in ids if indeg[wid] == 0)
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)
    if visited != len(ids):
        raise ValueError(err_msg)


def normalize_assignments_with_extras(
    raw_tasks: list[dict],
    raw_extras: list[dict],
    base_workers: list[dict],
    installed_backends: set[str],
    default_route: str = "",
) -> tuple[list[dict], list[dict]]:
    if not isinstance(raw_extras, list):
        raise ValueError("额外部门工位必须是列表")
    if len(raw_extras) > MAX_EXTRA_WORKERS:
        raise ValueError(f"主控最多额外增设 {MAX_EXTRA_WORKERS} 个部门工位")
    if len(base_workers) + len(raw_extras) > MAX_TOTAL_WORKERS:
        raise ValueError(f"总部门工位数不能超过 {MAX_TOTAL_WORKERS} 个")

    base_ids = [w["id"] for w in base_workers]
    seen_ids = set(base_ids)
    extra_workers: list[dict] = []
    extra_specs: dict[str, dict] = {}
    for i, item in enumerate(raw_extras):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i + 1} 个额外工位无效")
        wid = str(item.get("id") or "").strip().lower()
        if not WORKER_ID_RE.fullmatch(wid) or wid in seen_ids:
            raise ValueError(f"额外工位标识无效或重复：{wid or i + 1}")
        seen_ids.add(wid)
        name = " ".join(str(item.get("name") or "").split())[:24]
        if not name:
            raise ValueError(f"额外工位 {wid} 需要名称")
        kind = str(item.get("kind") or "custom").strip()[:16] or "custom"
        raw_route = str(item.get("route") or "").strip()
        route = _norm_route(raw_route) if raw_route else _norm_route(default_route)
        backend = parse_route(route)[0]
        if installed_backends and backend not in installed_backends:
            raise ValueError(f"额外工位 {wid} 指定了未安装的客户端：{backend}")
        writable = item.get("writable")
        if not isinstance(writable, bool):
            raise ValueError(f"额外工位 {wid} 必须明确选择只读或可写")
        can_delegate = item.get("can_delegate")
        if not isinstance(can_delegate, bool):
            raise ValueError(f"额外工位 {wid} 的部门分派开关无效")
        instr = item.get("instruction")
        if not isinstance(instr, str) or not instr.strip() or len(instr) > 4000:
            raise ValueError(f"额外工位 {wid} 的任务说明无效")
        paths = item.get("allowed_paths")
        if not isinstance(paths, list) or len(paths) > 20:
            raise ValueError(f"额外工位 {wid} 的改动范围无效")
        allowed = [_scope_path(p) for p in paths]
        if bool(allowed) != writable:
            raise ValueError(f"额外工位 {wid} 可写时必须列出具体改动范围，只读时必须填空列表")
        verify_cmd = str(item.get("verify_cmd") or "").strip()[:300]
        rec = _make_worker_record(
            dict(id=wid, name=name, kind=kind, route=route, writable=writable, can_delegate=can_delegate, sub_route=""),
            depth=2,
            dynamic=True,
        )
        rec.update(instruction=instr.strip(), allowed_paths=allowed, verify_cmd=verify_cmd)
        extra_workers.append(rec)
        extra_specs[wid] = item

    all_ids = [*base_ids, *(w["id"] for w in extra_workers)]
    all_set = set(all_ids)
    # Validate dependencies for extra workers across all_ids
    deps_by_id: dict[str, list[str]] = {}
    for w in extra_workers:
        deps = extra_specs[w["id"]].get("depends_on")
        if (
            not isinstance(deps, list)
            or any(not isinstance(d, str) or d not in all_set or d == w["id"] for d in deps)
            or len(set(deps)) != len(deps)
        ):
            raise ValueError(f"额外工位 {w['id']} 的依赖无效")
        w["depends_on"] = deps
        deps_by_id[w["id"]] = deps

    # Validate base workers tasks (allowing depends_on to reference extra workers too)
    if not isinstance(raw_tasks, list):
        raise ValueError("分工必须是工单列表")
    by_base_id: dict[str, dict] = {}
    base_set = set(base_ids)
    for item in raw_tasks:
        if not isinstance(item, dict):
            raise ValueError("分工条目无效")
        wid = str(item.get("worker_id") or "").strip().lower()
        if wid not in base_set or wid in by_base_id:
            raise ValueError(f"未知或重复固定工位：{wid}")
        instr = item.get("instruction")
        if not isinstance(instr, str) or not instr.strip() or len(instr) > 4000:
            raise ValueError(f"工位 {wid} 的任务说明无效")
        deps = item.get("depends_on")
        if (
            not isinstance(deps, list)
            or any(not isinstance(d, str) or d not in all_set or d == wid for d in deps)
            or len(set(deps)) != len(deps)
        ):
            raise ValueError(f"工位 {wid} 的依赖无效")
        paths = item.get("allowed_paths")
        if not isinstance(paths, list) or len(paths) > 20:
            raise ValueError(f"工位 {wid} 的改动范围无效")
        allowed = [_scope_path(p) for p in paths]
        verify_cmd = str(item.get("verify_cmd") or "").strip()[:300]
        by_base_id[wid] = dict(
            worker_id=wid,
            instruction=instr.strip(),
            depends_on=deps,
            allowed_paths=allowed,
            verify_cmd=verify_cmd,
        )
        deps_by_id[wid] = deps
    if len(by_base_id) != len(base_ids):
        missing = [wid for wid in base_ids if wid not in by_base_id]
        raise ValueError("主控分工缺少固定工位：" + "、".join(missing))
    for w in base_workers:
        if bool(by_base_id[w["id"]]["allowed_paths"]) != w["writable"]:
            raise ValueError("可写工位必须列出具体改动范围，只读工位必须填空列表")
    _check_acyclic(all_ids, deps_by_id, "主控分工存在循环依赖")
    return [by_base_id[wid] for wid in base_ids], extra_workers


def normalize_sub_tasks(
    raw_subs: list[dict],
    parent_worker: dict,
    installed_backends: set[str],
) -> list[dict]:
    depth = int(parent_worker.get("depth", 2))
    if depth >= MAX_DEPTH or not parent_worker.get("can_delegate"):
        raise ValueError(f"已达最大层级上限（{MAX_DEPTH} 层）或该工位未开启部门分派，禁止继续创建子代理")
    if not isinstance(raw_subs, list) or not 1 <= len(raw_subs) <= MAX_SUB_WORKERS:
        raise ValueError(f"部门分派需包含 1 至 {MAX_SUB_WORKERS} 个第 {MAX_DEPTH} 层子代理")

    parent_writable = bool(parent_worker.get("writable"))
    parent_paths = list(parent_worker.get("allowed_paths") or [])
    default_sub_route = parent_worker.get("sub_route") or parent_worker["route"]
    seen: set[str] = set()
    subs: list[dict] = []
    raw_by_id: dict[str, dict] = {}
    for i, item in enumerate(raw_subs):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i + 1} 个子代理工单无效")
        sid = str(item.get("id") or "").strip().lower()
        if not WORKER_ID_RE.fullmatch(sid) or sid in seen:
            raise ValueError(f"子代理标识无效或重复：{sid or i + 1}")
        seen.add(sid)
        name = " ".join(str(item.get("name") or "").split())[:24]
        if not name:
            raise ValueError(f"子代理 {sid} 需要名称")
        raw_route = str(item.get("route") or "").strip()
        route = _norm_route(raw_route) if raw_route else _norm_route(default_sub_route)
        backend = parse_route(route)[0]
        if installed_backends and backend not in installed_backends:
            raise ValueError(f"子代理 {sid} 指定了未安装的客户端：{backend}")
        writable = item.get("writable")
        if not isinstance(writable, bool):
            raise ValueError(f"子代理 {sid} 必须明确选择只读或可写")
        if writable and not parent_writable:
            raise ValueError(f"只读部门不能创建可写子代理：{sid}")
        instr = item.get("instruction")
        if not isinstance(instr, str) or not instr.strip() or len(instr) > 4000:
            raise ValueError(f"子代理 {sid} 的任务说明无效")
        paths = item.get("allowed_paths")
        if not isinstance(paths, list) or len(paths) > 20:
            raise ValueError(f"子代理 {sid} 的改动范围无效")
        allowed = [_scope_path(p) for p in paths]
        if bool(allowed) != writable:
            raise ValueError(f"子代理 {sid} 可写时必须列出具体改动范围，只读时必须填空列表")
        for p in allowed:
            if not _path_within(p, parent_paths):
                raise ValueError(f"子代理 {sid} 的路径 {p} 超出父部门范围 {parent_paths}")
        verify_cmd = str(item.get("verify_cmd") or "").strip()[:300]
        rec = _make_worker_record(
            dict(id=sid, name=name, kind=parent_worker.get("kind", "code"), route=route, writable=writable, can_delegate=False, sub_route=""),
            depth=MAX_DEPTH,
            dynamic=True,
        )
        rec.update(instruction=instr.strip(), allowed_paths=allowed, verify_cmd=verify_cmd, parent_id=parent_worker["id"])
        subs.append(rec)
        raw_by_id[sid] = item

    sub_ids = [s["id"] for s in subs]
    sub_set = set(sub_ids)
    deps_by_id: dict[str, list[str]] = {}
    for s in subs:
        deps = raw_by_id[s["id"]].get("depends_on")
        if (
            not isinstance(deps, list)
            or any(not isinstance(d, str) or d not in sub_set or d == s["id"] for d in deps)
            or len(set(deps)) != len(deps)
        ):
            raise ValueError(f"子代理 {s['id']} 的依赖无效")
        s["depends_on"] = deps
        deps_by_id[s["id"]] = deps
    _check_acyclic(sub_ids, deps_by_id, "部门内部子代理分工存在循环依赖")
    return subs


def _sub_worker_by_id(parent_worker: dict, sid: str) -> dict:
    for s in parent_worker.get("sub_workers") or []:
        if s["id"] == sid:
            return s
    raise ValueError(f"找不到子代理 {parent_worker['id']}/{sid}")


def valid_allow_once_target(state: dict, q: dict) -> bool:
    if not isinstance(q, dict) or q.get("role") != "execute":
        return False
    wid = q.get("worker_id")
    if not wid:
        return False
    try:
        w = _worker_by_id(state, wid)
    except ValueError:
        return False
    sid = q.get("sub_worker_id")
    if sid:
        try:
            sub = _sub_worker_by_id(w, sid)
        except ValueError:
            return False
        return bool(sub.get("writable")) and sub.get("route") == q.get("route")
    return bool(w.get("writable")) and w.get("route") == q.get("route")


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


def _sanitize_worker(w: dict) -> dict:
    clean = {k: v for k, v in w.items() if k not in ("pending_result", "baseline_id")}
    if "sub_workers" in clean and isinstance(clean["sub_workers"], list):
        clean["sub_workers"] = [
            {k: v for k, v in s.items() if k not in ("pending_result", "baseline_id")}
            for s in clean["sub_workers"]
        ]
    return clean


def _pending_steering(folder: Path | None) -> list[dict]:
    if folder is None:
        return []
    inbox = folder / "steering.jsonl"
    if not inbox.is_file():
        return []
    items: list[dict] = []
    try:
        with FileLock(folder / "steering.lock"):
            if not inbox.is_file():
                return []
            for raw in inbox.read_text(encoding="utf-8", errors="replace").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict) and obj.get("id") and obj.get("text"):
                        items.append(obj)
                except ValueError:
                    continue
    except OSError:
        return []
    return items


def _append_steering(folder: Path, text: str, target: str = "all") -> dict:
    entry = {
        "id": uuid4().hex[:12],
        "at": int(time.time()),
        "text": text,
        "target": target or "all",
    }
    inbox = folder / "steering.jsonl"
    with FileLock(folder / "steering.lock"):
        with inbox.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def _drain_steering(folder: Path, state: dict) -> list[dict]:
    inbox = folder / "steering.jsonl"
    if not inbox.is_file():
        return []
    raw_items: list[dict] = []
    with FileLock(folder / "steering.lock"):
        if not inbox.is_file():
            return []
        for raw in inbox.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict) and obj.get("id") and obj.get("text"):
                    raw_items.append(obj)
            except ValueError:
                continue
        inbox.unlink(missing_ok=True)
    if not raw_items:
        return []
    notes = state.setdefault("steering_notes", [])
    seen = {n.get("id") for n in notes if isinstance(n, dict)}
    applied: list[dict] = []
    now = int(time.time())
    workers = state.get("board", {}).get("workers") or []
    for item in raw_items:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        target = str(item.get("target") or "all").strip().lower() or "all"
        text = str(item["text"]).strip()
        if not text:
            continue
        target_label = "全体/主控"
        target_worker = None
        if target != "all":
            target_worker = next((w for w in workers if w["id"] == target), None)
            target_label = target_worker["name"] if target_worker else target
        record = {
            "id": item["id"],
            "at": int(item.get("at") or now),
            "applied_at": now,
            "target": target,
            "target_name": target_label,
            "text": text,
        }
        notes.append(record)
        applied.append(record)
        note_line = f"【执行中用户实时引导（目标：{target_label}）】{text}"
        state["user_notes"] = (state.get("user_notes", "") + "\n" + note_line).strip()
        if target == "all":
            for w in workers:
                if w.get("status") != "done":
                    w["guidance"] = (w.get("guidance", "") + "\n" + note_line).strip()
                    for sub in w.get("sub_workers") or []:
                        if sub.get("status") != "done":
                            sub["guidance"] = (sub.get("guidance", "") + "\n" + note_line).strip()
        elif target_worker is not None:
            target_worker["guidance"] = (target_worker.get("guidance", "") + "\n" + note_line).strip()
            target_worker["messages"].append({"role": "user", "text": f"【中途插话引导】{text}"})
            for sub in target_worker.get("sub_workers") or []:
                if sub.get("status") != "done":
                    sub["guidance"] = (sub.get("guidance", "") + "\n" + note_line).strip()
        _log_supervision(
            state,
            "user_steer",
            "guided",
            f"用户中途插话引导（{target_label}）：{text}",
            worker_id="" if target == "all" else target,
        )
    return applied


def detail_payload(state: dict, run_id: str, token: str, hidden: set[str], *, folder: Path | None = None) -> dict:
    workers = state["board"]["workers"]
    has_pending = any(
        w.get("pending_result") is not None
        or any(s.get("pending_result") is not None for s in (w.get("sub_workers") or []))
        for w in workers
    )
    applied_notes = [{**n, "applied": True} for n in (state.get("steering_notes") or [])]
    seen_ids = {n.get("id") for n in applied_notes}
    queued_notes = []
    for item in _pending_steering(folder):
        if item["id"] in seen_ids:
            continue
        target = str(item.get("target") or "all").strip().lower() or "all"
        tw = next((w for w in workers if w["id"] == target), None)
        queued_notes.append({
            "id": item["id"],
            "at": int(item.get("at") or 0),
            "target": target,
            "target_name": "全体/主控" if target == "all" else (tw["name"] if tw else target),
            "text": item["text"],
            "applied": False,
        })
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
            "steering_notes": [*applied_notes, *queued_notes],
            "board": {
                **state["board"],
                "has_pending_results": has_pending,
                "workers": [_sanitize_worker(w) for w in workers],
            },
        },
        "gate": True if state["next"] == "complete" else state.get("plan_gate", True),
    }


def apply_plan_decision(state: dict, decision: str, text: str = "", *, redebate: bool = False) -> None:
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
        if text.strip():
            note = text.strip()
            if len(note) > 4000:
                raise ValueError("附注说明请控制在 4000 字以内")
            current["approval_note"] = note
            state["user_notes"] = (state.get("user_notes", "") + "\n用户确认实施附注：" + note).strip()
            _log_supervision(state, "approve_note", "approved", f"用户附带说明确认实施：{note}")
        state["next"] = "lead_assign"
        state["board"]["phase"] = "assigning"
    elif decision == "cancelled":
        current["decision"] = "cancelled"
        state["next"] = "cancelled"
        state["board"]["phase"] = "cancelled"
    elif decision == "feedback" and text.strip():
        current["decision"] = "feedback"
        current["feedback"] = text.strip()
        state["next"] = "plan_draft" if redebate else "plan_revise"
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
        if op not in ("stop", "retry", "nudge", "steer"):
            raise ValueError("无效的工位操作")
        if op == "steer":
            if not active:
                raise ValueError("任务当前未在运行，请直接在输入框发送意见或继续任务")
            if not 1 <= len(text) <= 4000:
                raise ValueError("请输入 1 至 4000 字的中途引导内容")
            target = "all"
            if wid and wid != "all":
                _worker_by_id(state, wid)
                target = wid
            entry = _append_steering(file.parent, text, target=target)
            return {"updated": True, "steering": entry}
        worker_row = _worker_by_id(state, wid)
        if op == "nudge" and not 1 <= len(text) <= 4000:
            raise ValueError("请输入 1 至 4000 字的纠偏指令")
        if active:
            execution_id = state["board"].get("execution_id", "")
            if req.get("executionId") != execution_id or not re.fullmatch("[a-f0-9]{32}", execution_id):
                raise ValueError("工位尚未启动或已进入下一轮，请刷新后重试")
            session = guarded(file.parent, active["key"] + "-" + execution_id)
            if op == "stop" and worker_row["status"] in ("running", "delegating") and session.is_dir():
                (session / f"{wid}.stop").touch()
                for sub in worker_row.get("sub_workers") or []:
                    (session / f"{wid}__{sub['id']}.stop").touch()
                return {"updated": True}
            raise ValueError("任务正在运行中，请先停止该工位或等当前阶段结束后再重试/纠偏")
        if op == "stop":
            raise ValueError("工位已经停止")
        if any(
            w.get("pending_result") is not None
            or any(s.get("pending_result") is not None for s in (w.get("sub_workers") or []))
            for w in state["board"]["workers"]
        ):
            raise ValueError("请先继续当前核验或回答工位问题")
        if state["next"] == "input" or state.get("pending_question"):
            raise ValueError("请先回答当前问题，再重试或纠偏")
        if not state["board"].get("outline") or not worker_row.get("instruction"):
            raise ValueError("主控尚未完成有效分工")
        # Not active: modify state and relaunch from execute
        if state["next"] in ("plan_draft", "plan_revise", "plan_critique", "plan_converge", "confirm", "cancelled"):
            raise ValueError("请先确认方案并进入主控执行阶段")
        affected = _dependents_of(state["board"]["workers"], {wid})
        for w in state["board"]["workers"]:
            if w["id"] in affected:
                w["status"] = "pending"
                w["error"] = ""
                w["retries"] = 0
                w["delegation_mode"] = ""
                w["delegation_outline"] = ""
                w["sub_workers"] = []
                w.pop("pending_result", None)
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
            if _drain_steering(folder, state):
                save()
            return res, attempt
        finally:
            worker.finish_stage()

    with FileLock(ws.root / "run.lock", blocking=False):
        # Optional updated config on resume / approve / feedback
        grants = {}
        if req.get("replaceConfig") and req.get("config"):
            if req["action"] not in ("approve", "resume", "feedback"):
                raise ValueError("请先处理当前请求，再更换工位配置")
            clean_cfg = validate_config(req["config"])
            if state["board"].get("outline"):
                old = state["config"]["workers"]
                if [{**w, "route": ""} for w in old] != [{**w, "route": ""} for w in clean_cfg["workers"]]:
                    raise ValueError("已分工后不能更改工位或写入权限")
                base_rows = [w for w in state["board"]["workers"] if not w.get("dynamic")]
                for w, spec in zip(base_rows, clean_cfg["workers"]):
                    if w.get("pending_result") and w["route"] != spec["route"]:
                        raise ValueError("请先完成当前工位核验，再切换工位模型")
                    w["route"] = spec["route"]
            else:
                state["board"]["workers"] = initial_state(state["task"], clean_cfg)["board"]["workers"]
            state["config"] = clean_cfg
            state["plan_gate"] = clean_cfg["plan_gate"]
            save()

        # 1. Consume pending question reply if in `input`
        if state["next"] == "input":
            q = state.get("pending_question")
            if not q or req["action"] not in questions.RESPONSES:
                raise ValueError("请先回答当前问题，再继续任务")
            answer = questions.resolve(state, req)
            action = req["action"]
            if action == "allow_once":
                if not valid_allow_once_target(state, q):
                    raise ValueError("仅允许提出确认请求的原工位和模型执行")
                grant_key = f"{q['worker_id']}:{q['sub_worker_id']}" if q.get("sub_worker_id") else q["worker_id"]
                grants[grant_key] = questions.permit(q, action)
                answer = "此前确认仅适用于当次请求，不可重复使用。"
            state.pop("pending_question", None)
            if action == "end_input":
                state["next"] = "cancelled"
                state["board"]["phase"] = "cancelled"
                _log_supervision(state, "user_end", "cancelled", "用户结束了任务")
                save()
                return
            resume_stage = q.get("resume_stage") or "execute"
            target_wid = q.get("worker_id") or ""
            target_sid = q.get("sub_worker_id") or ""
            _log_supervision(
                state,
                "user_answer",
                "answered",
                f"用户答复：{answer}",
                worker_id=f"{target_wid}/{target_sid}" if target_sid else target_wid,
            )
            if target_wid and target_sid:
                w = _worker_by_id(state, target_wid)
                sub = _sub_worker_by_id(w, target_sid)
                sub["guidance"] = (sub.get("guidance", "") + "\n此前问题：" + q["question"] + "\n用户补充决定：" + answer).strip()
                sub["messages"].append({"role": "user", "text": answer})
                sub["status"] = "pending"
                sub["error"] = ""
                w["status"] = "delegating"
            elif target_wid:
                w = _worker_by_id(state, target_wid)
                w["guidance"] = (w.get("guidance", "") + "\n此前问题：" + q["question"] + "\n用户补充决定：" + answer).strip()
                w["messages"].append({"role": "user", "text": answer})
                w["status"] = "pending"
                w["error"] = ""
                if w.get("delegation_mode") == "delegate" and all(s["status"] == "done" for s in (w.get("sub_workers") or [])):
                    w["delegation_mode"] = ""
                    w["delegation_outline"] = ""
                    w["sub_workers"] = []
            else:
                state["user_notes"] = (state.get("user_notes", "") + "\n用户答复：" + answer).strip()
            state["next"] = resume_stage
            save()

        # 2. Consume plan gate decision if in `confirm`
        if state["next"] == "confirm":
            if not worker.decision:
                return
            apply_plan_decision(state, worker.decision, worker.text, redebate=bool(req.get("redebate")))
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
                    subs = w.get("sub_workers") or []
                    if subs and w.get("delegation_mode") == "delegate" and any(s["status"] != "done" for s in subs):
                        for s in subs:
                            if s["status"] in ("failed", "stopped", "running"):
                                s["status"] = "pending"
                                s["error"] = ""
                                s["retries"] = 0
                        if w["status"] in ("failed", "stopped", "running"):
                            w["status"] = "delegating"
                            w["error"] = ""
                    elif w["status"] in ("failed", "stopped", "running"):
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
            if _drain_steering(folder, state):
                save()
            stage = state["next"]
            cfg = state["config"]

            if stage == "plan_revise":
                state["board"]["phase"] = "planning"
                rounds = state["plan_rounds"]
                latest_fb = next((r["feedback"] for r in reversed(rounds) if r.get("feedback")), "")
                prev_plan = state.get("plan_text", "")
                prompt = (
                    f"当前阶段：方案快速修订（严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                    f"{ctx_line}{state.get('prior_context', '')}"
                    f"原始任务：\n{state['task']}\n"
                    f"当前已会审收敛的方案：\n{prev_plan}\n"
                    f"用户最新修改意见或追问：\n{latest_fb}\n"
                    + (f"用户补充引导：\n{state['user_notes']}\n" if state.get("user_notes") else "")
                    + "请在不推翻既有共识的前提下：\n"
                    "1. 先在开头简明直接回应用户的追问或修改要求；\n"
                    "2. 基于当前方案做针对性修订，输出更新后的完整可执行方案（保留原本已达成共识且未被要求修改的部分，仅调整受影响的章节）。\n"
                    "最终只输出 JSON，status 为 ready，summary 用中文 Markdown。"
                )
                res, attempt = call_single("plan_revise", cfg["plan_lead"], prompt, ["ready"], writable=False)
                ver = len(rounds) + 1
                note = _save_note(folder, attempt, f"快速修订方案 v{ver}", res["status"], res["summary"])
                entry = {
                    "route": cfg["plan_lead"],
                    "summary": res["summary"],
                    "note": note,
                    "activity": saved_activity(attempt),
                }
                rounds.append(
                    {
                        "version": ver,
                        "mode": "fast",
                        "draft": entry,
                        "critiques": [],
                        "debates": [],
                        "final": entry,
                        "decision": None,
                        "feedback": "",
                    }
                )
                state["plan_text"] = res["summary"]
                state["next"] = "confirm"
                state["board"]["phase"] = "confirm"
                save()
                continue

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
                # Resume from the last fully checked proposal, replacing any unfinished round.
                while debates and (any(c["status"] in ("pending", "running") for c in debates[-1]["critiques"])
                                   or not any(c["status"] == "done" for c in debates[-1]["critiques"])):
                    debates.pop()
                proposal_text = (debates[-1]["proposal"] if debates else current_round["draft"])["summary"]

                for d_idx in range(len(debates) + 1, target_debates + 1):
                    ensure_not_stopped()
                    if _drain_steering(folder, state):
                        save()
                    live_notes = f"用户中途实时补充引导（必须优先吸收）：\n{state['user_notes']}\n" if state.get("user_notes") else ""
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
                            f"{live_notes}"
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
                        "proposal": {"route": cfg["plan_lead"], "summary": proposal_text, "note": reb_note,
                                     "activity": saved_activity(reb_attempt) if d_idx > 1 else current_round["draft"].get("activity")},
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

                    # The coordinator owns state writes. Poll each reviewer independently
                    # so a slow first response cannot hide another reviewer's activity.
                    attempts = [folder / f"{int(time.time() * 1000) % 10000000:07d}-r{d_idx}c{i}-{uuid4().hex[:6]}"
                                for i in range(len(slot_critics))]
                    trackers = [Activity(path) for path in attempts]

                    def run_critic(idx: int, c_route: str, prop: str, rnum: int) -> tuple[int, dict | None, str, Path]:
                        ensure_not_stopped()
                        attempt = attempts[idx]
                        attempt.mkdir(parents=True, exist_ok=True)
                        prompt = (
                            f"当前阶段：方案红队审查（审查员 #{idx + 1} · 第 {rnum}/{target_debates} 轮讨论，严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                            f"{ctx_line}{state.get('prior_context', '')}"
                            f"原始任务：\n{state['task']}\n"
                            f"{live_notes}"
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
                        futures = {pool.submit(run_critic, i, c["route"], proposal_text, d_idx): i
                                   for i, c in enumerate(slot_critics)}
                        while futures:
                            completed, _ = wait(futures, timeout=.4, return_when=FIRST_COMPLETED)
                            for fut in completed:
                                futures.pop(fut)
                                idx, res, err, attempt = fut.result()
                                critic = slot_critics[idx]
                                critic["activity"] = trackers[idx].snapshot(finished=True)
                                if res is not None:
                                    note = _save_note(folder, attempt, f"红队审查 #{idx + 1}（第 {d_idx} 轮）", res["status"], res["summary"])
                                    critic.update(status="done", verdict=res["status"], summary=res["summary"], note=note)
                                else:
                                    critic.update(status="failed", error=err)
                            changed = bool(completed)
                            for idx in futures.values():
                                recent = trackers[idx].snapshot()
                                if slot_critics[idx].get("activity") != recent:
                                    slot_critics[idx].update(status="running", activity=recent)
                                    changed = True
                            if changed:
                                save()
                    if not any(c["status"] == "done" for c in slot_critics):
                        raise ProviderError("方案红队审查全部失败：" + "; ".join(c["error"] for c in slot_critics if c["error"]))
                    # Early stop if all completed critics reached explicit consensus after at least 1 round
                    if d_idx < target_debates and all(c["status"] == "done" and c.get("verdict") == "agree" for c in slot_critics):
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
                    + (f"用户中途实时补充引导（必须吸收进最终方案）：\n{state['user_notes']}\n" if state.get("user_notes") else "")
                    + f"多模型共 {len(debates) or 1} 轮讨论记录：\n{debate_history[-18000:]}\n"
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
                installed_backends = {k for k in ("codex", "agy", "claude", "gemini") if shutil.which(k)}
                allow_extra = bool(cfg.get("allow_dynamic_workers"))
                worker_list = "\n".join(
                    f"- worker_id={w['id']} | 名称={w['name']} | 类型={w['kind']} | 权限={'可写' if w['writable'] else '只读'} | 可再分派={'是' if w.get('can_delegate') else '否'} | 模型={w['route']}"
                    for w in cfg["workers"]
                )
                extra_clause = (
                    f"5. 除上述固定核心工位外，如任务确有需要，可在 extra_workers 中按需动态增设最多 {MAX_EXTRA_WORKERS} 个额外第 2 层部门工位（无必要则填 []）；"
                    f"额外工位必须使用本机已安装客户端（{', '.join(sorted(installed_backends)) or 'codex'}），可写工位必须指定具体相对目录白名单，并决定 can_delegate 是否允许该部门再拆出第 3 层子代理；\n"
                    "6. summary 用中文 Markdown 简述固定工位与动态增设部门的分工、依赖关系与监工验收重点。\n"
                    if allow_extra
                    else "5. summary 用中文 Markdown 简述分工、依赖关系与监工验收重点。\n"
                )
                base_prompt = (
                    f"当前阶段：主控拆单分工（只读，不直接写业务代码）。工作目录：{project}\n"
                    f"{ctx_line}{state.get('prior_context', '')}"
                    f"原始任务：\n{state['task']}\n"
                    f"用户已确认的最终方案：\n{state['plan_text']}\n"
                    f"用户补充：{state.get('user_notes', '')}\n"
                    f"固定核心部门工位清单：\n{worker_list}\n"
                    "请你作为第 1 层执行主控，将已确认方案精准拆分为第 2 层部门工单：\n"
                    "1. plan_tasks 必须覆盖上述固定清单中的每一个 worker_id；\n"
                    "2. depends_on 声明前置依赖的 worker_id 列表（严禁环路；例如汇报/文档撰写如需依赖后端或新增实现部门的真实代码与测试结果，必须把它们放入 depends_on）；\n"
                    "3. allowed_paths 列出该工位允许修改的相对目录/文件前缀白名单（只读工位填 []；可写工位必须填具体相对路径，不能填根目录或通配符）；\n"
                    "4. verify_cmd 填写该工位完成后应自检的验证命令（无则填 \"\"）；\n"
                    + extra_clause
                    + "严格按 JSON Schema 输出，status 为 ready。"
                )
                assigned = None
                extra_records: list[dict] = []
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
                        extra_schema=PLAN_ASSIGN_WITH_EXTRA_SCHEMA if allow_extra else PLAN_ASSIGN_SCHEMA,
                    )
                    outline = res["summary"]
                    try:
                        if allow_extra:
                            assigned, extra_records = normalize_assignments_with_extras(
                                res.get("plan_tasks") or [],
                                res.get("extra_workers") or [],
                                cfg["workers"],
                                installed_backends,
                                default_route=cfg["lead"],
                            )
                        else:
                            assigned = normalize_assignments(res.get("plan_tasks") or [], cfg["workers"])
                            extra_records = []
                        break
                    except ValueError as exc:
                        last_err = str(exc)
                if assigned is None:
                    state["next"] = state["board"]["phase"] = "paused"
                    message = f"主控连续两次分工无效，未启动工位。{last_err}"
                    _log_supervision(state, "assign", "paused", message)
                    save()
                    return

                by_wid = {t["worker_id"]: t for t in assigned}
                base_rows = [_make_worker_record(w, depth=2, dynamic=False) for w in cfg["workers"]]
                for w in base_rows:
                    spec = by_wid[w["id"]]
                    w.update(
                        status="pending",
                        instruction=spec["instruction"],
                        depends_on=spec["depends_on"],
                        allowed_paths=spec["allowed_paths"],
                        verify_cmd=spec["verify_cmd"],
                    )
                state["board"]["workers"] = [*base_rows, *extra_records]
                state["board"]["outline"] = outline
                state["board"]["outline_activity"] = saved_activity(attempt)
                if extra_records:
                    _log_supervision(
                        state,
                        "dynamic_workers",
                        "added",
                        "主控按方案动态增设部门工位：" + "、".join(f"{e['name']}({e['id']})" for e in extra_records),
                    )
                _log_supervision(state, "assign", "ready", outline)
                state["next"] = "execute"
                state["board"]["phase"] = "executing"
                save()
                continue

            if stage == "execute":
                state["board"]["phase"] = "executing"
                save()
                _run_execution_phase(worker, state, folder, project, save, call_single, ctx_line, grants)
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
                    + (f"用户补充与实时插话引导：\n{state['user_notes']}\n" if state.get("user_notes") else "")
                    + f"各子代理完工汇报：\n{worker_reports}\n"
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
                    + (f"用户最新补充与实时引导：\n{state['user_notes']}\n" if state.get("user_notes") else "")
                    + f"现有工位：\n{worker_list}\n"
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
                if not chosen or not isinstance(targets, list) or len(chosen) != len(targets):
                    raise ValueError("主控未返回有效的返工工位，请继续任务重新分派")

                affected = _dependents_of(state["board"]["workers"], set(chosen))
                for w in state["board"]["workers"]:
                    if w["id"] in affected:
                        w["status"] = "pending"
                        w["error"] = ""
                        w["retries"] = 0
                        w["delegation_mode"] = ""
                        w["delegation_outline"] = ""
                        w["sub_workers"] = []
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
                state["board"]["supervision_log"][-1]["activity"] = saved_activity(attempt)
                state["next"] = "execute"
                state["board"]["phase"] = "executing"
                save()
                continue

            raise ValueError("未知的深度编排阶段，请检查任务记录")


def _run_execution_phase(worker, state: dict, folder: Path, project: Path, save, call_single, ctx_line: str, grants: dict) -> None:
    cfg = state["config"]
    workers = state["board"]["workers"]
    execution_id = uuid4().hex
    state["board"]["execution_id"] = execution_id
    session = folder / (worker.job["key"] + "-" + execution_id)
    session.mkdir(mode=0o700)
    use_hc = _use_hc()
    hc_bin = shutil.which("hc") if use_hc else None
    clients = {
        parse_route(r)[0]: shutil.which(parse_route(r)[0])
        for r in [
            cfg["lead"],
            *(w["route"] for w in workers),
            *(w["sub_route"] for w in workers if w.get("sub_route")),
            *(s["route"] for w in workers for s in (w.get("sub_workers") or [])),
            *(k + ":default" for k in ("codex", "agy", "claude", "gemini") if shutil.which(k)),
        ]
    }
    conf = {
        "project": str(project),
        "stop": str(worker.stop),
        "clients": clients,
        "node": shutil.which("node"),
        "pid": os.getpid(),
    }
    write(session / "config.json", conf)
    worker_timeout = int(os.environ.get("FUGUE_ORCHESTRA_WORKER_TIMEOUT", "14400"))
    stall_timeout = int(os.environ.get("FUGUE_ORCHESTRA_STALL_TIMEOUT", "1800"))
    # Keep an interrupted writable turn's baseline until the scope check succeeds.
    # Never silently turn an unchecked write into the next attempt's baseline.
    def baseline_file(w):
        ident = w["baseline_id"]
        if not re.fullmatch("[0-9a-f]{32}", ident):
            raise ValueError("工位基线无效")
        return folder / f"scope-{ident}.json"

    def pause(w, error, status="failed"):
        w.update(status=status, error=error)
        state["next"] = state["board"]["phase"] = "paused"
        _log_supervision(state, "worker_check", status, error, worker_id=w["id"])
        save()

    def changed_since_start(w):
        original = read(baseline_file(w))
        before = {path: tuple(meta) for path, meta in original.items()}
        changed = diff_snapshots(before, snapshot_files(project))
        violations = check_scope(changed, w["allowed_paths"])
        w.update(changed_files=changed, out_of_scope_files=violations, diff_summary="")
        return violations

    def release_baseline(w):
        target = baseline_file(w)
        del w["baseline_id"]
        save()
        target.unlink(missing_ok=True)

    def build_worker_prompt(w: dict) -> str:
        upstream = _upstream_context(state, w)
        scope_note = (
            "允许改动的目录/文件范围：" + ", ".join(w["allowed_paths"])
            if w.get("allowed_paths")
            else "无写入权限"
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
            + "\n完成用 done，遇到阻塞/需主控协调或重大风险用 escalate，需补充信息用 needs_input。"
            "summary 用中文 Markdown 写明你实际做了什么、改了哪些文件、运行了什么检查和结果。"
            + grants.pop(w["id"], "")
        )

    def execute_batch(batch: list[dict]) -> None:
        """Capture the whole batch before processing any questions or verdicts."""
        for w in batch:
            if w["writable"]:
                if not w.get("allowed_paths"):
                    raise ValueError("没有有效改动范围，不能启动可写工位")
                for rel in w["allowed_paths"]:
                    path = project / _scope_path(rel)
                    if path.resolve() != path:
                        raise ValueError("工位写入路径包含符号链接，请使用真实项目路径")
                before = snapshot_files(project)
                w["baseline_id"] = uuid4().hex
                _write_compact(baseline_file(w), before)
                save()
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
                    w["activity"] = tracker.snapshot(finished=True)
                    w["ended"] = int(time.time())
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {"error": (str(exc) or "子代理运行异常")[:500]}
                    if (session / f"{w['id']}.stop").exists():
                        res = {"stopped": True, "error": w.get("error") or "工位已停止"}
                    w.update(status="checking", pending_result=res)
                    changed = True

                # Watchdog poll on active workers (0 LLM tokens!)
                for wid, (tracker, turn_dir, _) in list(trackers.items()):
                    w = _worker_by_id(state, wid)
                    recent = tracker.snapshot()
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
                    if worker_timeout > 0 and now_mono - start_times[wid] > worker_timeout:
                        (session / f"{wid}.stop").touch()
                        w["error"] = f"工位运行超过 {worker_timeout} 秒超时，已中断，等待重试"
                        changed = True
                    elif stall_timeout > 0 and now_mono - last_activity_at[wid] > stall_timeout:
                        (session / f"{wid}.stop").touch()
                        w["error"] = f"工位连续 {stall_timeout} 秒无活动输出，已中断，等待重试"
                        changed = True
                if _drain_steering(folder, state):
                    changed = True
                if changed:
                    save()
                if worker.stop.exists() and not futures:
                    raise KeyboardInterrupt
    def pause_sub(parent_w, sub, error, status="failed"):
        sub.update(status=status, error=error)
        parent_w.update(status=status, error=f"子代理「{sub['name']}」：{error}")
        state["next"] = state["board"]["phase"] = "paused"
        _log_supervision(state, "sub_worker_check", status, error, worker_id=f"{parent_w['id']}/{sub['id']}")
        save()

    def build_sub_prompt(parent_w: dict, sub: dict) -> str:
        sibling_blocks = []
        for dep_id in sub.get("depends_on") or []:
            up = _sub_worker_by_id(parent_w, dep_id)
            last_reply = next((m.get("text", "") for m in reversed(up.get("messages") or []) if m.get("role") != "user"), "")
            sibling_blocks.append(
                f"### 同部门上游子代理：{up['name']}（{up['id']}）\n"
                f"- 产出摘要：\n{last_reply[:3000]}\n"
                f"- 文件变更：\n{up.get('diff_summary') or '（无文件变动）'}"
            )
        parent_up = _upstream_context(state, parent_w)
        scope_note = (
            "允许改动的目录/文件范围：" + ", ".join(sub["allowed_paths"])
            if sub.get("allowed_paths")
            else "无写入权限"
        )
        mode_rule = (
            "严格只读分析，禁止修改任何项目文件，禁止执行终端/Bash 命令。"
            if not sub["writable"]
            else f"你可以在允许范围内修改文件并运行验证命令。{scope_note}，严禁修改范围外的无关文件。"
        )
        verify_note = f"\n建议验证命令：{sub['verify_cmd']}" if sub.get("verify_cmd") else ""
        guidance_note = f"\n【部门/用户最新指令】：\n{sub['guidance']}" if sub.get("guidance") else ""
        return (
            f"当前层级：第 {MAX_DEPTH} 层叶子执行子代理（不可再派生下级代理）。\n"
            f"所属部门：{parent_w['name']}（{parent_w['id']}） · 子代理：{sub['name']}（{sub['id']}）。工作目录：{project}\n"
            f"{ctx_line}原始任务：\n{state['task']}\n"
            f"已确认方案：\n{state['plan_text']}\n"
            f"部门总任务：{parent_w['instruction']}\n"
            f"分配给你的子任务：\n{sub['instruction']}{verify_note}\n"
            + (f"部门上游证据：\n{parent_up}\n" if parent_up else "")
            + (f"同部门上游子代理产出：\n" + "\n\n".join(sibling_blocks) + "\n" if sibling_blocks else "")
            + guidance_note
            + f"\n执行纪律：{mode_rule}\n"
            + questions.RULES
            + (questions.WRITE_RULES if sub["writable"] else "")
            + "\n完成用 done，遇到阻塞/风险用 escalate，需人工补充信息用 needs_input。"
            "summary 用中文 Markdown 写明你实际做了什么、改了哪些文件、运行了什么检查和结果。"
            + grants.pop(f"{parent_w['id']}:{sub['id']}", "")
        )

    def execute_sub_batch(parent_w: dict, batch: list[dict]) -> None:
        for sub in batch:
            if sub["writable"]:
                if not sub.get("allowed_paths"):
                    raise ValueError("第 3 层可写子代理缺少改动范围")
                for rel in sub["allowed_paths"]:
                    if not _path_within(rel, parent_w["allowed_paths"]):
                        raise ValueError("第 3 层子代理路径超出父部门范围")
                    path = project / _scope_path(rel)
                    if path.resolve() != path:
                        raise ValueError("子代理写入路径包含符号链接，请使用真实项目路径")
                before = snapshot_files(project)
                sub["baseline_id"] = uuid4().hex
                _write_compact(baseline_file(sub), before)
                save()
        trackers: dict[str, tuple[Activity, Path, float]] = {}
        futures = {}
        start_times: dict[str, float] = {}
        last_activity_at: dict[str, float] = {}
        last_log_bytes: dict[str, int] = {}

        with ThreadPoolExecutor(max_workers=max(1, len(batch))) as pool:
            for sub in batch:
                stop_id = f"{parent_w['id']}__{sub['id']}"
                slot = f"{stop_id}-{uuid4().hex[:8]}"
                slot_dir = session / slot
                slot_dir.mkdir(parents=True, exist_ok=True)
                statuses = ["done", "escalate", *questions.QUESTIONS] if sub["writable"] else ["done", "escalate", "needs_input"]
                write(
                    slot_dir / "request.json",
                    {
                        "worker_id": stop_id,
                        "route": sub["route"],
                        "writable": sub["writable"],
                        "prompt": build_sub_prompt(parent_w, sub),
                        "statuses": statuses,
                    },
                )
                (session / f"{stop_id}.stop").unlink(missing_ok=True)
                now = time.time()
                sub.update(status="running", error="", started=int(now), ended=0, activity=None)
                start_times[sub["id"]] = time.monotonic()
                last_activity_at[sub["id"]] = time.monotonic()
                last_log_bytes[sub["id"]] = 0
                trackers[sub["id"]] = (Activity(slot_dir / "turn"), slot_dir / "turn", now)
                if use_hc and hc_bin:
                    fut = pool.submit(_hc_terminal, hc_bin, project, session, slot, parent_w.get("terminal") or state["board"].get("terminal", ""))
                else:
                    fut = pool.submit(_run_child_slot_inline, session, slot)
                futures[fut] = sub
            worker.update(
                stage="execute",
                route=",".join(s["route"] for s in batch),
                started=int(time.time()),
                activity=None,
            )
            save()

            while futures:
                if worker.stop.exists() or (session / f"{parent_w['id']}.stop").exists():
                    for sub in list(futures.values()):
                        (session / f"{parent_w['id']}__{sub['id']}.stop").touch()
                done_set, _ = wait(futures, timeout=0.35, return_when=FIRST_COMPLETED)
                changed = False
                now_mono = time.monotonic()
                for fut in done_set:
                    sub = futures.pop(fut)
                    tracker, _, _ = trackers.pop(sub["id"])
                    sub["activity"] = tracker.snapshot(finished=True)
                    sub["ended"] = int(time.time())
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {"error": (str(exc) or "第 3 层子代理运行异常")[:500]}
                    stop_id = f"{parent_w['id']}__{sub['id']}"
                    if (session / f"{stop_id}.stop").exists() or (session / f"{parent_w['id']}.stop").exists():
                        res = {"stopped": True, "error": sub.get("error") or "子代理已停止"}
                    sub.update(status="checking", pending_result=res)
                    changed = True

                for sid, (tracker, turn_dir, _) in list(trackers.items()):
                    sub = _sub_worker_by_id(parent_w, sid)
                    recent = tracker.snapshot()
                    if sub.get("activity") != recent:
                        sub["activity"] = recent
                        changed = True
                    log_bytes = sum(
                        (turn_dir / fn).stat().st_size
                        for fn in ("stdout.log", "stderr.log")
                        if (turn_dir / fn).is_file()
                    )
                    if log_bytes > last_log_bytes.get(sid, 0):
                        last_log_bytes[sid] = log_bytes
                        last_activity_at[sid] = now_mono
                    stop_id = f"{parent_w['id']}__{sid}"
                    if worker_timeout > 0 and now_mono - start_times[sid] > worker_timeout:
                        (session / f"{stop_id}.stop").touch()
                        sub["error"] = f"子代理运行超过 {worker_timeout} 秒超时，已中断"
                        changed = True
                    elif stall_timeout > 0 and now_mono - last_activity_at[sid] > stall_timeout:
                        (session / f"{stop_id}.stop").touch()
                        sub["error"] = f"子代理连续 {stall_timeout} 秒无活动输出，已中断"
                        changed = True
                if _drain_steering(folder, state):
                    changed = True
                if changed:
                    save()
                if worker.stop.exists() and not futures:
                    raise KeyboardInterrupt

    def drive_department(w: dict) -> str:
        """Return 'direct' (run w directly), 'ready' (w integrated into pending_result), or 'halt' (paused/input)."""
        if _drain_steering(folder, state):
            save()
        installed_backends = {k for k in ("codex", "agy", "claude", "gemini") if shutil.which(k)}
        if not w.get("delegation_mode"):
            if not w.get("can_delegate") or int(w.get("depth", 2)) >= MAX_DEPTH:
                w["delegation_mode"] = "direct"
                return "direct"
            upstream = _upstream_context(state, w)
            default_sub = w.get("sub_route") or w["route"]
            base_plan_prompt = (
                f"当前阶段：第 2 层部门主管拆单评估（严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                f"部门名称：{w['name']}（worker_id={w['id']} · 权限={'可写' if w['writable'] else '只读'} · 允许路径={w.get('allowed_paths') or []}）\n"
                f"原始任务：\n{state['task']}\n"
                f"已确认方案：\n{state['plan_text']}\n"
                f"上级主控分配给本部门的任务：\n{w['instruction']}\n"
                + (f"用户补充与实时插话引导：\n{state['user_notes']}\n" if state.get("user_notes") else "")
                + (f"上游部门证据：\n{upstream}\n" if upstream else "")
                + (f"最新纠偏/补充指令：\n{w['guidance']}\n" if w.get("guidance") else "")
                + f"请决定本部门如何执行：\n"
                f"- 若任务较集中、直接完成更高效：返回 mode=\"direct\"，sub_tasks=[]；\n"
                f"- 若任务较大、适合拆给多个专职子代理：返回 mode=\"delegate\"，在 sub_tasks 拆出 1 至 {MAX_SUB_WORKERS} 个第 {MAX_DEPTH} 层叶子子代理（第 {MAX_DEPTH} 层不可再派生下级代理）：\n"
                f"  1. 每个可写子代理的 allowed_paths 必须是本部门路径 {w.get('allowed_paths') or []} 的子集；只读部门只能创建只读子代理（allowed_paths=[]）；\n"
                f"  2. route 可留空（默认继承 {default_sub}），或选用本机已安装客户端（{', '.join(sorted(installed_backends)) or 'codex'}）；\n"
                f"  3. depends_on 声明同部门子代理间的先后依赖（严禁环路）。\n"
                "严格按 JSON Schema 输出，status 为 ready，summary 用中文简述评估结论。"
            )
            subs = None
            last_err = ""
            outline = ""
            chosen_mode = "direct"
            for _ in range(2):
                prompt = base_plan_prompt + (f"\n上次部门拆单校验失败：{last_err}，请修正。" if last_err else "")
                res, _ = call_single(
                    "dept_plan",
                    w["route"],
                    prompt,
                    ["ready"],
                    writable=False,
                    extra_schema=DEPT_PLAN_SCHEMA,
                )
                outline = res["summary"]
                chosen_mode = res.get("mode") or "direct"
                if chosen_mode == "direct":
                    subs = []
                    break
                try:
                    subs = normalize_sub_tasks(res.get("sub_tasks") or [], w, installed_backends)
                    break
                except ValueError as exc:
                    last_err = str(exc)
            if subs is None:
                pause(w, f"部门「{w['name']}」连续两次子代理拆单无效，已暂停。{last_err}")
                return "halt"
            if chosen_mode == "direct":
                w["delegation_mode"] = "direct"
                _log_supervision(state, "dept_plan", "direct", f"部门「{w['name']}」选择直接实施：{outline}", worker_id=w["id"])
                save()
                return "direct"
            w["delegation_mode"] = "delegate"
            w["delegation_outline"] = outline
            w["sub_workers"] = subs
            w["status"] = "delegating"
            _log_supervision(
                state,
                "dept_delegate",
                "delegate",
                f"部门「{w['name']}」拆出 {len(subs)} 个第 {MAX_DEPTH} 层子代理（{', '.join(s['name'] for s in subs)}）：{outline}",
                worker_id=w["id"],
            )
            save()

        if w.get("delegation_mode") != "delegate":
            return "direct"

        # Drive Layer-3 leaf sub-agents inside department w
        subs = w["sub_workers"]
        while True:
            if worker.stop.exists():
                raise KeyboardInterrupt
            if all(s["status"] == "done" for s in subs):
                sub_reports = "\n\n".join(
                    f"### 子代理：{s['name']}（{s['id']} · {s['route']}）\n"
                    f"- 改动文件：{', '.join(s.get('changed_files') or []) or '无'}\n"
                    f"- 产出摘要：\n{(s['messages'][-1]['text'] if s.get('messages') else '')[:2800]}\n"
                    f"- 工作区差异：\n{(s.get('diff_summary') or '')[:1200]}"
                    for s in subs
                )
                integ_prompt = (
                    f"当前阶段：第 2 层部门汇总交付（严格只读，禁止修改文件，禁止执行终端/Bash 命令）。工作目录：{project}\n"
                    f"部门：{w['name']}（{w['id']}）\n"
                    f"上级分配任务：{w['instruction']}\n"
                    + (f"用户补充与实时插话引导：\n{state['user_notes']}\n" if state.get("user_notes") else "")
                    + f"下属第 {MAX_DEPTH} 层子代理全部完成，交付结果如下：\n{sub_reports}\n"
                    "请整合全部子代理产出，向上级主控提交本部门的完整交付报告（含改动文件清单、验证结果和剩余注意点）。\n"
                    "最终只输出 JSON，status 为 done，summary 用中文 Markdown。"
                )
                dept_res, _ = call_single("dept_integrate", w["route"], integ_prompt, ["done"], writable=False)
                all_changed = sorted({p for s in subs for p in (s.get("changed_files") or [])})
                w["changed_files"] = all_changed
                w["out_of_scope_files"] = []
                w["diff_summary"] = collect_diff_summary(project, all_changed) if all_changed else ""
                w.update(status="checking", pending_result={"status": "done", "summary": dept_res["summary"]})
                _log_supervision(state, "dept_integrate", "done", dept_res["summary"], worker_id=w["id"])
                save()
                return "ready"

            checking_subs = [s for s in subs if s.get("pending_result") is not None]
            if not checking_subs:
                ready_subs = [
                    s for s in subs
                    if s["status"] == "pending" and all(_sub_worker_by_id(w, dep)["status"] == "done" for dep in (s.get("depends_on") or []))
                ]
                if not ready_subs:
                    pause(w, f"部门「{w['name']}」存在未完成的第 {MAX_DEPTH} 层子代理，已暂停。")
                    return "halt"
                execute_sub_batch(w, [s for s in ready_subs if not s["writable"]] or ready_subs[:1])
                continue

            for sub in checking_subs:
                res = sub["pending_result"]
                if res.get("terminal"):
                    sub["terminal"] = res["terminal"]
                if sub.get("baseline_id"):
                    violations = changed_since_start(sub)
                    if violations:
                        pause_sub(w, sub, "检测到第 3 层子代理越界修改，请先人工核对并还原后继续：" + "、".join(violations[:12]))
                        return "halt"
                    sub["diff_summary"] = collect_diff_summary(project, sub["changed_files"])
                    release_baseline(sub)
                status = res.get("status")
                if res.get("stopped") or res.get("error") or not res.get("summary"):
                    sub.pop("pending_result")
                    pause_sub(w, sub, res.get("error") or "第 3 层子代理未返回有效结果", "stopped" if res.get("stopped") else "failed")
                    return "halt"
                if status in questions.QUESTIONS:
                    q = questions.pending(res, "execute", sub["route"])
                    q.update(worker_id=w["id"], sub_worker_id=sub["id"], resume_stage="execute")
                    sub.pop("pending_result")
                    sub["messages"].append({"role": "worker", "route": sub["route"], "text": res["summary"], "activity": sub.get("activity")})
                    sub["status"] = "input"
                    w["status"] = "input"
                    state["pending_question"] = q
                    state["next"] = state["board"]["phase"] = "input"
                    save()
                    return "halt"
                if status != "done":
                    sub.pop("pending_result")
                    pause_sub(w, sub, "第 3 层子代理尚未完成：" + res["summary"][:400])
                    return "halt"
                sub.pop("pending_result")
                sub["messages"].append({"role": "worker", "route": sub["route"], "text": res["summary"], "activity": sub.get("activity")})
                sub["status"] = "done"
                sub["error"] = ""
                sub["guidance"] = ""
                _log_supervision(state, "sub_done", "done", f"第 3 层子代理「{sub['name']}」完成交付", worker_id=f"{w['id']}/{sub['id']}")
                save()

    try:
        # On restart, verify a previously interrupted turn before dispatching *any* new work.
        for w in workers:
            for sub in w.get("sub_workers") or []:
                if sub.get("baseline_id"):
                    violations = changed_since_start(sub)
                    if violations:
                        pause_sub(w, sub, "检测到第 3 层子代理越界修改，请先人工核对并还原后继续：" + "、".join(violations[:12]))
                        return
                    if sub.get("pending_result") is None:
                        release_baseline(sub)
                if sub["status"] == "running":
                    sub["status"] = "pending"
            if w.get("baseline_id"):
                violations = changed_since_start(w)
                if violations:
                    pause(w, "检测到越界修改，请先人工核对并还原后继续：" + "、".join(violations[:12]))
                    return
                if w.get("pending_result") is None:
                    release_baseline(w)
            if w["status"] == "running":
                w["status"] = "pending"

        while True:
            if worker.stop.exists():
                raise KeyboardInterrupt
            if _drain_steering(folder, state):
                save()
            if all(w["status"] == "done" for w in workers):
                state["next"] = "lead_integrate"
                return
            checking = [w for w in workers if w.get("pending_result") is not None]
            if not checking:
                delegating = [w for w in workers if w["status"] == "delegating"]
                if delegating:
                    outcome = drive_department(delegating[0])
                    if outcome == "halt":
                        return
                    continue
                ready = [w for w in workers if w["status"] == "pending" and all(
                    _worker_by_id(state, dep)["status"] == "done" for dep in w["depends_on"])]
                if not ready:
                    state["next"] = state["board"]["phase"] = "paused"
                    return
                # Check if a ready department should evaluate/run Layer-3 delegation first
                delegable = [
                    w for w in ready
                    if w.get("can_delegate") and int(w.get("depth", 2)) < MAX_DEPTH and w.get("delegation_mode") != "direct"
                ]
                if delegable:
                    outcome = drive_department(delegable[0])
                    if outcome == "halt":
                        return
                    continue
                # Read-only work can overlap. Each writer gets a separate snapshot.
                execute_batch([w for w in ready if not w["writable"]] or ready[:1])
                continue

            for w in checking:
                res = w["pending_result"]
                if res.get("terminal"):
                    w["terminal"] = res["terminal"]
                if w.get("baseline_id"):
                    violations = changed_since_start(w)
                    if violations:
                        pause(w, "检测到越界修改，请先人工核对并还原后继续：" + "、".join(violations[:12]))
                        return
                    w["diff_summary"] = collect_diff_summary(project, w["changed_files"])
                    release_baseline(w)

                # Hard conditions are decided by the scheduler, never by a model verdict.
                status = res.get("status")
                if res.get("stopped") or res.get("error") or not res.get("summary"):
                    w.pop("pending_result")
                    pause(w, res.get("error") or "工位没有返回有效结果", "stopped" if res.get("stopped") else "failed")
                    return
                if status in questions.QUESTIONS:
                    q = questions.pending(res, "execute", w["route"])
                    q.update(worker_id=w["id"], resume_stage="execute")
                    w.pop("pending_result")
                    w["messages"].append({"role": "worker", "route": w["route"], "text": res["summary"],
                                          "activity": w.get("activity")})
                    w["status"] = "input"
                    state["pending_question"] = q
                    state["next"] = state["board"]["phase"] = "input"
                    save()
                    return
                if status != "done":
                    w.pop("pending_result")
                    pause(w, "工位尚未完成：" + res["summary"][:400])
                    return

                state["board"]["phase"] = "supervising"
                _drain_steering(folder, state)
                save()
                remaining = ", ".join(f"{x['id']}({x['status']})" for x in workers)
                steer_block = (
                    f"用户补充与实时中途插话引导（必须核验该工位是否已满足；若遗漏请立即给出 nudge 纠偏指令）：\n{state['user_notes']}\n"
                    if state.get("user_notes")
                    else ""
                )
                sup_prompt = (
                    f"当前阶段：主控监工裁决（只读）。工作目录：{project}\n"
                    f"被检查工位：{w['name']}（{w['id']} · {w['route']} · 已重试 {w['retries']}/{MAX_SUPERVISE_FIXES} 次）\n"
                    f"分配任务：{w['instruction']}\n"
                    f"{steer_block}"
                    "本轮事件：工位提交结果，请核验交付物与验收标准。\n"
                    f"子代理输出：\n{(res.get('summary') or '（无摘要）')[:3500]}\n"
                    f"工作区真实变动：\n{w['diff_summary'] or '（无变动）'}\n"
                    f"全局工位状态：{remaining}\n"
                    "请你作为执行主控给出裁决：\n"
                    "- accept：该工位交付合格，允许放行下游依赖（若无实质错误且无需纠偏则选 accept）；\n"
                    "- nudge：存在遗漏验收项或未达标之处，给出具体纠偏指令 guidance 让该工位立即返修；\n"
                    "- retry：发生临时错误/中断，可重跑该工位；\n"
                    "- needs_input：超出已确认方案范围、必须由人类拍板时填写 question 与 options；\n"
                    "- abort：持续失败无法继续，暂停等待人工介入。\n"
                    + questions.RULES
                    + "\n严格按 JSON Schema 输出，必须提供 status、summary、guidance、question、options。"
                )
                sup_res, sup_attempt = call_single(
                    "lead_supervise",
                    cfg["lead"],
                    sup_prompt,
                    ["accept", "nudge", "retry", "needs_input", "abort"],
                    writable=False,
                    extra_schema=LEAD_SUPERVISE_SCHEMA,
                )
                w.pop("pending_result")
                w["messages"].append({"role": "worker", "route": w["route"], "text": res["summary"],
                                      "activity": w.get("activity")})
                verdict = sup_res["status"]
                guidance = str(sup_res.get("guidance") or "").strip()
                _log_supervision(state, "supervise", verdict, sup_res["summary"], worker_id=w["id"])
                state["board"]["supervision_log"][-1]["activity"] = saved_activity(sup_attempt)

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
                        w["delegation_mode"] = ""
                        w["delegation_outline"] = ""
                        w["sub_workers"] = []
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
                    w["status"] = "input"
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
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,65}-[0-9a-f]{8}", slot_name) or sess_dir.resolve() != sess_dir:
        raise ValueError("无效子代理槽位")
    res = _run_child_slot_inline(sess_dir, slot_name)
    write(sess_dir / slot_name / "result.json", res)
