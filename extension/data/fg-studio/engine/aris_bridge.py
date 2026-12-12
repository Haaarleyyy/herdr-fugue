"""Deep integration with SuperARIS workbench records, memory ledger, board, and Herdr OSC 7501."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent
WHEEL = BASE / "vendor/superaris-0.1.0-py3-none-any.whl"
if str(WHEEL) not in sys.path:
    sys.path.insert(0, str(WHEEL))

from superaris import board as aris_board
from superaris.platform import FileLock, LockBusy
from superaris.state import directory as aris_dir, launch_lock, read, write
from superaris.tasks import acknowledge, handle_path, remember, report

from catalog import parse_route

__all__ = [
    "FileLock",
    "LockBusy",
    "read",
    "write",
    "handle_path",
    "remember",
    "report",
    "emit_herdr_status",
    "discover_project_context",
    "workspace_git_badge",
    "ensure_run_timeline",
    "record_timeline_event",
    "sync_aris_start",
    "sync_aris_stage",
    "sync_aris_finish",
    "render_aris_overview",
    "collect_aris_board",
    "serve_aris_board",
]

ROLE_SCOPE = {
    "plan": "read-only (project analysis & architecture plan)",
    "build": "workspace-write (implementation & tests)",
    "review": "read-only (independent verification & audit)",
    "solve": "workspace-write (deep root-cause remediation)",
    "fallback": "read-only (quota-fallback verification)",
}


def _in_herdr_tty() -> bool:
    return sys.stdout.isatty() and bool(
        os.environ.get("HC_TERMINAL_ID")
        or os.environ.get("HERDR_ENV")
        or os.environ.get("TERM_PROGRAM", "").lower() == "herdr"
    )


def emit_herdr_status(state: str, title: str | None = None) -> None:
    """Report agent lifecycle state to Herdr Desktop via OSC 7501 & terminal tab title."""
    if not sys.stdout.isatty():
        return
    chunks: list[str] = []
    if _in_herdr_tty() and state in {"idle", "working", "done", "blocked", "error"}:
        chunks.append(f"\x1b]7501;state={state}:app=superaris-coding-flow\x1b\\")
    if title:
        safe = "".join(ch for ch in title if ch >= " " and ch not in "\x07\x1b")[:80]
        chunks.append(f"\x1b]2;{safe}\x07")
    if chunks:
        sys.stdout.write("".join(chunks))
        sys.stdout.flush()


def workspace_git_badge(project: Path) -> str:
    """Return compact git branch + dirty indicator for header display."""
    try:
        branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=project,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if branch.returncode != 0:
            return ""
        bname = branch.stdout.strip() or "HEAD"
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=project,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        changed = len([ln for ln in status.stdout.splitlines() if ln.strip()]) if status.returncode == 0 else 0
        return f"{bname} · {changed} 处改动" if changed else bname
    except (OSError, subprocess.SubprocessError):
        return ""


def discover_project_context(project: Path) -> list[str]:
    """Locate authoritative project instruction & SuperARIS context files without creating noise."""
    pointers: list[str] = []
    for candidate in ("AGENTS.md", "CLAUDE.md", "README.md", ".aris/workbench/launch.json"):
        target = project / candidate
        try:
            if target.is_file() and target.resolve().is_relative_to(project):
                pointers.append(candidate)
        except OSError:
            continue
    return pointers


def ensure_run_timeline(folder: Path, task: str, routes: dict) -> Path:
    """Initialize durable SuperARIS memory timeline file for a workflow run."""
    timeline = folder / "TIMELINE.md"
    if not timeline.exists():
        route_lines = "\n".join(f"- **{k}**: `{v}`" for k, v in routes.items())
        timeline.write_text(
            f"# Herdr × SuperARIS 工作流记录 · {folder.name}\n\n"
            f"## 原始任务\n\n{task}\n\n"
            f"## 初始模型编排\n\n{route_lines}\n",
            encoding="utf-8",
        )
    return timeline


def record_timeline_event(project: Path, timeline: Path, *, kind: str, scope: str, source: str, text: str) -> None:
    """Append an explicit SuperARIS `remember` event (`handoff`, `decision`, `delivery`, `failure`)."""
    try:
        rel_file = str(timeline.resolve().relative_to(project.resolve()))
        remember(
            project,
            SimpleNamespace(
                file=rel_file,
                expected_mtime_ns=None,
                kind=kind,
                scope=scope,
                source=source,
                text=text,
            ),
        )
    except (OSError, ValueError):
        pass


def _flow_owned_launch(launch_data: dict) -> bool:
    return not launch_data or launch_data.get("managed_by") == "herdr-flow"


def _harness_for_backend(backend: str) -> str:
    return {"agy": "agy", "codex": "codex", "claude": "claude", "gemini": "agy"}.get(backend, backend)


def sync_aris_start(
    project: Path, run_id: str, task: str, routes: dict, labels: dict,
    *, active: str = "plan", completed: set[str] | None = None,
) -> str:
    """Mirror active workflow run & 5-stage roles into `.aris/workbench/` for SuperARIS Board."""
    hid = f"flow-{run_id}"
    try:
        root = aris_dir(project)
        launch_path = root / "launch.json"
        with launch_lock(project):
            existing = read(launch_path, {})
            if _flow_owned_launch(existing):
                roles_payload = {}
                for role, route in routes.items():
                    backend, slug, effort = parse_route(route)
                    model_str = f"{slug}@{effort}" if effort else slug
                    status = "done" if completed and role in completed else "idle"
                    if role == active:
                        status = "working"
                    elif role == "plan" and active == "confirm":
                        status = "blocked"
                    roles_payload[role] = {
                        "harness": _harness_for_backend(backend),
                        "requested_model": f"{backend}:{model_str}",
                        "status": status,
                        "automation_owned": True,
                        "inputs": {
                            "task": f"[{labels.get(role, role)}] {task[:160]}",
                            "write_scope": ROLE_SCOPE.get(role, "read-only"),
                        },
                        "delivery": {"phase": "received"},
                    }
                write(
                    launch_path,
                    {
                        "managed_by": "herdr-flow",
                        "host": "herdr",
                        "ui_language": "zh",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                        "active_run": run_id,
                        "roles": roles_payload,
                    },
                )

            hpath = handle_path(project, hid)
            if not hpath.exists():
                record_rel = f".herdr-flow/runs/{run_id}/state.json"
                write(
                    hpath,
                    {
                        "id": hid,
                        "owner_role": "review",
                        "worker_role": "plan",
                        "record": record_rel,
                        "deliverables": [],
                        "wait_for": f"多模型流水线完成：{task[:100]}",
                        "query": f"flow resume {run_id}",
                        "next_authorized": "只读规划，等待方案交接",
                        "paths": {},
                        "reports_seen": [],
                        "active": True,
                    },
                )
    except (OSError, ValueError):
        pass
    return hid


def sync_aris_stage(
    project: Path,
    run_id: str,
    *,
    role: str,
    route: str,
    verdict: str,
    next_stage: str,
    summary: str,
    note_rel: str,
    labels: dict,
) -> None:
    """Record stage completion & update active role status in `.aris/workbench/`."""
    hid = f"flow-{run_id}"
    try:
        root = aris_dir(project)
        launch_path = root / "launch.json"
        with launch_lock(project):
            existing = read(launch_path, {})
            if _flow_owned_launch(existing) and isinstance(existing.get("roles"), dict):
                for rkey, rdata in existing["roles"].items():
                    if not isinstance(rdata, dict):
                        continue
                    if rkey == next_stage:
                        rdata["status"] = "working"
                    elif rkey == role:
                        if next_stage in {"input", "confirm"}:
                            rdata["status"] = "blocked"
                        else:
                            rdata["status"] = "done" if verdict in {"ready", "done", "approve", "approved"} else "idle"
                    elif next_stage in {"complete", "paused"} and rdata.get("status") == "working":
                        rdata["status"] = "done" if next_stage == "complete" else "blocked"
                existing["updated_at"] = datetime.now(timezone.utc).isoformat()
                write(launch_path, existing)

            hpath = handle_path(project, hid)
            handle = read(hpath, {})
            if handle and handle.get("active"):
                deliverables = list(handle.get("deliverables", []))
                if note_rel and note_rel not in deliverables:
                    deliverables.append(note_rel)
                handle["deliverables"] = deliverables
                handle["worker_role"] = next_stage if next_stage in labels else role
                extra = {"complete": "已完成验收", "confirm": "等待确认方案", "input": "等待用户回答", "cancelled": "用户已取消"}
                next_label = labels.get(next_stage, extra.get(next_stage, "暂停等待处理"))
                if next_stage == "cancelled":
                    handle.update(active=False, cancelled=True)
                handle["next_authorized"] = f"下一阶段：{next_label}"
                write(hpath, handle)

        if next_stage == "cancelled":
            return
        outcome = "completed" if next_stage == "complete" else ("blocked" if next_stage in {"paused", "confirm","input"} else "reply")
        headline = summary.splitlines()[0][:140] if summary else verdict
        report(project, hid, outcome, f"[{labels.get(role, role)} · {route}] {verdict}: {headline}")
    except (OSError, ValueError):
        pass


def sync_aris_finish(project: Path, run_id: str, *, done: bool, final_note_rel: str) -> None:
    """Close SuperARIS transport handle with receipt pointer once the run is approved."""
    if not done or not final_note_rel:
        return
    hid = f"flow-{run_id}"
    try:
        hpath = handle_path(project, hid)
        if hpath.is_file() and read(hpath, {}).get("active"):
            acknowledge(project, hid, final_note_rel)
    except (OSError, ValueError):
        pass


def collect_aris_board(project: Path) -> dict:
    return aris_board.collect(project)


def render_aris_overview(project: Path) -> str:
    data = aris_board.collect(project)
    return aris_board.terminal_overview(data, "zh")


def serve_aris_board(project: Path, *, open_browser: bool = True, port: int = 0) -> int:
    return aris_board.serve(project, port=port, open_browser=open_browser, language="zh")
