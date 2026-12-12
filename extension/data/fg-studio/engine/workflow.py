"""Herdr × SuperARIS interactive multi-model coding orchestrator."""
from __future__ import annotations

import argparse
import questions
import research
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import sys
from types import SimpleNamespace
from uuid import uuid4

from aris_bridge import (
    FileLock,
    LockBusy,
    collect_aris_board,
    discover_project_context,
    emit_herdr_status,
    ensure_run_timeline,
    handle_path,
    read,
    record_timeline_event,
    remember,
    render_aris_overview,
    report,
    serve_aris_board,
    sync_aris_finish,
    sync_aris_stage,
    sync_aris_start,
    workspace_git_badge,
    write,
)
from catalog import discover_models, format_route_display, parse_route
from providers import ProviderError, QuotaExhausted, invoke
from tui import (
    BRAND,
    SelectOption,
    StageProgressUI,
    T,
    clip_cells,
    interactive_select,
    interactive_symphony_selector,
    prompt_composer,
    render_doctor_panel,
    render_help_panel,
    render_layered_board,
    render_plan_confirmation,
    discard_pending_input,
    render_startup_banner,
    spine_panel,
    term_cols,
    wrap_cells,
)

BASE = Path(__file__).resolve().parent

LABEL = {"plan": "方案", "build": "实施", "review": "审核", "solve": "疑难处理", "fallback": "备用审核"}
RUN_LABELS = {**LABEL, "input": "待回答", "confirm": "待确认方案", "cancelled": "已取消", "paused": "已暂停", "complete": "已通过"}
TERMINAL = {"complete", "cancelled"}
STATUS = {
    "plan": ["ready"],
    "build": ["done", "escalate", *questions.QUESTIONS],
    "solve": ["done", "blocked", *questions.QUESTIONS],
    "review": ["approve", "revise", "escalate", "needs_input"],
}
STATUS["fallback"] = STATUS["review"]

REVIEW = (
    "独立审核当前磁盘上的实际改动，逐项核对原任务、验收条件、相关文件与测试。"
    "只读，可运行适合当前权限的检查。说明自己核实的证据、未覆盖的风险和必要修改。"
    "通过用 approve，普通缺陷用 revise，重大疑难用 escalate。"
)
INSTRUCTION = {
    "plan": (
        "仅只读分析，不修改文件、不执行写入操作。直接向用户说明方案、范围、验收条件与测试建议。"
        "如有反馈，先回答最新问题，再提供可独立交付的完整修订版。完成后用 ready。"
    ),
    "build": (
        "按方案在当前项目实际完成实现、修复并运行相关测试。说明修改路径、测试命令和结果。"
        "完成用 done。重大架构分歧、根因不明或反复失败用 escalate，列出已尝试方法和证据。"
    ),
    "review": REVIEW,
    "fallback": REVIEW,
    "solve": (
        "接管重大疑难，在现有修改上定位根因并实际完成必要修复与验证。给出文件路径及测试证据。"
        "解决后用 done 交给独立审核。需要用户提供信息时用 needs_input。只有无法通过补充信息修复时才用 blocked 并写明原因。"
    ),
}


def validate(routes: dict) -> dict[str, str]:
    if not isinstance(routes, dict) or set(routes) != set(LABEL):
        raise ValueError("路由配置需要 plan、build、review、solve、fallback 五项")
    cleaned: dict[str, str] = {}
    for key, value in routes.items():
        backend, slug, effort = parse_route(value)
        cleaned[key] = f"{backend}:{slug}@{effort}" if effort else f"{backend}:{slug}"
    return cleaned


def default_routes() -> dict[str, str]:
    return validate(read(BASE.parent / "defaults.json", read(BASE / "models.json")))


def project_routes(root: Path) -> dict[str, str]:
    return validate(read(root / "models.json", default_routes()))


def save_project_routes(root: Path, routes: dict[str, str]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    write(root / "models.json", validate(routes))


def save_global_routes(routes: dict[str, str]) -> None:
    write(BASE.parent / "defaults.json", validate(routes))


def show(routes: dict[str, str]) -> None:
    for i, (key, title) in enumerate(LABEL.items(), 1):
        badge, friendly, slug_disp = format_route_display(routes[key])
        if sys.stdout.isatty():
            col = T.role_layer_color(key)
            print(f"  {T.paint(f'0{i} {title}', col, T.bold)}   [{badge}] {friendly}  ({routes[key]})")
        else:
            print(f" {i}. {title:<6} {routes[key]}")


def configure(root: Path, *, start_on_preset: bool = True) -> dict[str, str]:
    routes = project_routes(root)
    if sys.stdin.isatty() and sys.stdout.isatty():
        return interactive_symphony_selector(
            root,
            BASE,
            routes,
            validate,
            lambda updated: save_project_routes(root, updated),
            save_global_routes,
            start_on_preset=start_on_preset,
        )
    # Non-TTY line mode for scripted configuration & automated tests
    while True:
        for i, (key, title) in enumerate(LABEL.items(), 1):
            print(f" {i}. {title:<6} {routes[key]}")
        try:
            choice = input("改哪一项？输入编号，回车保存并返回 › ").strip()
        except EOFError:
            choice = ""
        if not choice:
            save_project_routes(root, routes)
            return routes
        if choice not in ("1", "2", "3", "4", "5"):
            continue
        role = list(LABEL)[int(choice) - 1]
        discovered = [m.route for m in discover_models(root)]
        options = list(dict.fromkeys([*routes.values(), *default_routes().values(), *discovered, "gemini:default"]))
        for i, route in enumerate(options, 1):
            print(f" {i}. {route}")
        try:
            value = input("选择编号，或输入 客户端:模型ID；回车保留 › ").strip()
        except EOFError:
            value = ""
        if value:
            if value.isdecimal() and 1 <= int(value) <= len(options):
                value = options[int(value) - 1]
            try:
                routes = validate({**routes, role: value})
            except ValueError as exc:
                print(exc)


def install_menu() -> int:
    home = Path(os.environ.get("HERDR_APP_HOME", Path.home() / ".config/herdr-app")).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    target = home / "programs.json"
    cfg = read(target, {})
    if not isinstance(cfg, dict) or not isinstance(cfg.get("programs", {}), dict):
        raise ValueError(f"无法合并 {target}，请检查其 JSON 结构")
    key = "superaris-coding-flow"
    icon = home / "my-icons/fugue.svg"
    icon.parent.mkdir(parents=True, exist_ok=True)
    source = BASE / "fugue.svg"
    if not icon.exists() or icon.read_bytes() != source.read_bytes():
        shutil.copyfile(source, icon)
    entry = {
        "name": BRAND,
        "icon": str(icon.relative_to(home)),
        "tint": False,
        "tile": "#EEF2FF",
        "run": [str(BASE / "flow")],
    }
    programs = cfg.setdefault("programs", {})
    if programs.get(key) != entry:
        if target.exists():
            backup = target.with_name(f"programs.{uuid4().hex[:8]}.bak.json")
            shutil.copy2(target, backup)
            print(f"原配置备份在 {backup}")
        programs[key] = entry
        write(target, cfg)
    if read(target)["programs"].get(key) != entry:
        raise RuntimeError("Herdr 菜单项校验失败")
    print(f"已注册。请在本地 Herdr 项目点击「＋ → 启动代理 → {BRAND}」。")
    return 0


def gate_enabled(root: Path) -> bool:
    return read(root / "preferences.json", {}).get("plan_gate") is not False


def set_gate(root: Path, mode: str = "") -> bool:
    path = root / "preferences.json"
    prefs = read(path, {})
    enabled = (prefs.get("plan_gate") is False) if not mode else mode == "on"
    write(path, {**prefs, "plan_gate": enabled})
    return enabled


def prompt_for(state: dict, project: Path, role: str) -> str:
    history = state["history"]
    plans = [h for h in history if h["role"] == "plan"]
    # Keep rejected drafts out of implementation, repair and audit prompts.
    visible = [h for h in history if role == "plan" or h["role"] != "plan" or h is plans[-1]]
    previous = "\n".join(
        f"- {LABEL[x['role']]}（{x['route']} / {x['status']}） {x['note']}" for x in visible
    )
    handoff = ""
    if plans:
        current = state.get("plan_text") or (project / plans[-1]["note"]).read_text(encoding="utf-8")
        if role == "plan":
            feedback = "\n".join(
                f"第 {i} 版反馈：{h['feedback']}" for i, h in enumerate(plans, 1) if h.get("feedback")
            )
            handoff = (
                f"上一版方案：\n{current}\n用户逐轮反馈（最后一条是本轮输入）：\n{feedback}\n"
                "先回答本轮追问，再给出整合历次意见的完整可执行方案。冲突时遵循最新意见。"
                "即使只是追问也要保留完整方案，不能只输出差异。保持只读，等待用户确认。"
            )
        else:
            handoff = (
                f"最终方案（第 {len(plans)} 版，取代旧稿，与原始任务冲突时以本版为准）：\n{current}"
            )
            if history[-1]["role"] != "plan":
                recent = project / history[-1]["note"]
                if recent.is_file():
                    handoff += "\n最近一次交接：\n" + recent.read_text(encoding="utf-8", errors="replace")[:12000]
    group = {"solve": "build", "fallback": "review"}.get(role, role)
    context = research.context(state, group) + state.get("prior_context", "")
    output = "最终只输出 JSON 对象，键为 status 和 summary。"
    if "needs_input" in STATUS[role]:
        output = questions.RULES + (questions.WRITE_RULES if role in ("build", "solve") else "")
        handoff += questions.dialogue(state)
    ctx_files = discover_project_context(project)
    ctx_line = f"项目规范与上下文参考（若相关请优先阅读）：{', '.join(ctx_files)}\n" if ctx_files else ""
    return (
        f"当前角色：{LABEL[role]}。工作目录：{project}\n"
        f"{ctx_line}"
        f"{context}"
        f"原始任务：\n{state['task']}\n"
        f"请先读取下面的交接文件（路径相对于项目）并核对实际工作区，保留已有用户改动。"
        f"同阶段的中断调用可能已经修改过代码，请先检查。工作流的记录由调度器写入。\n"
        f"{previous or '这是第一个环节。'}\n"
        f"方案与最近一次交接：\n{handoff}\n"
        f"角色要求：{INSTRUCTION[role]}\n"
        f"{output}\nstatus 取值为 {', '.join(STATUS[role])}。"
        "summary 用中文写给下一位同事，列出可核对的方案或结果、文件及剩余事项。"
    )


def next_role(state: dict, role: str, verdict: str) -> str:
    if verdict in questions.QUESTIONS:
        return "input"
    if role == "plan":
        return "confirm" if state.get("plan_gate", True) else "build"
    if verdict == "approve":
        return "complete"
    if verdict == "done":
        return "fallback" if state["fallback_active"] else "review"
    if verdict == "blocked":
        return "paused"
    repairs = sum(x["status"] == "revise" for x in state["history"])
    if verdict == "revise" and repairs <= 2:
        return "build"
    if sum(x["role"] == "solve" and x["status"] not in questions.QUESTIONS for x in state["history"]) >= 2:
        return "paused"
    return "solve"


def consume(
    project: Path,
    folder: Path,
    state: dict,
    attempt: Path,
    role: str,
    route: str,
    receipt: dict,
    ui: StageProgressUI,
    timeline: Path,
) -> None:
    note = attempt / "handoff.md"
    draft = attempt / "handoff.draft.md"
    if not note.exists():
        draft.write_text(f"# {LABEL[role]} · {route}\n", encoding="utf-8")
        remember(
            project,
            SimpleNamespace(
                file=str(draft),
                expected_mtime_ns=None,
                kind="handoff",
                scope=LABEL[role],
                source=str(attempt.relative_to(project)),
                text=f"**{receipt['status']}**\n\n{receipt['summary']}",
            ),
        )
        draft.replace(note)

    note_rel = str(note.relative_to(project))
    state["history"].append({"role": role, "route": route, "status": receipt["status"], "note": note_rel})
    state["next"] = next_role(state, role, receipt["status"])
    if state["next"] == "input":
        q = questions.pending(receipt, role, route)
        state["pending_question"] = q
        state["history"][-1]["question"] = q
    if role == "plan":
        state["plan_text"] = receipt["summary"]
        if state["next"] == "build":
            state["history"][-1]["decision"] = "automatic"
    state.pop("attempt", None)
    write(folder / "state.json", state)

    record_timeline_event(
        project,
        timeline,
        kind="delivery" if state["next"] == "complete" else "handoff",
        scope=f"{LABEL[role]} ({route})",
        source=note_rel,
        text=f"**{receipt['status']}** → 下一阶段 `{state['next']}`\n\n{receipt['summary'][:1200]}",
    )
    sync_aris_stage(
        project,
        folder.name,
        role=role,
        route=route,
        verdict=receipt["status"],
        next_stage=state["next"],
        summary=receipt["summary"],
        note_rel=note_rel,
        labels=LABEL,
    )
    if state["next"] == "confirm":
        ui.clear_tick()  # The gate prints the full plan, including on resume.
    else:
        ui.finish_stage(role, route, receipt["status"], receipt["summary"], note_rel)


def confirm_plan(project: Path, folder: Path, state: dict, timeline: Path) -> None:
    """Only an explicit decision may advance this durable read-only checkpoint."""
    plan = state["history"][-1]
    version = len(state["history"])  # No other stage can precede this decision.
    if plan["role"] != "plan" or not state.get("plan_text", "").strip():
        raise ValueError("待确认方案缺失，已停止实施")
    emit_herdr_status("blocked", f"{BRAND} · 等待确认方案 v{version}")
    print("\n" + render_plan_confirmation(
        state["plan_text"], version, plan["route"], state["routes"]["build"],
    ), flush=True)
    discard_pending_input()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("回车通过 · 输入意见继续讨论 · /cancel 取消 · /pause 暂存", flush=True)
    while True:
        try:
            reply = prompt_composer([], confirming=True)
        except KeyboardInterrupt:
            reply = None
        if reply is None or reply.strip().casefold() in {"/pause", "/quit", "/exit"}:
            print(f"\n方案已暂存，输入 /resume 或执行 flow resume {folder.name} 继续确认。", flush=True)
            return
        if reply and not reply.strip():
            continue
        text = reply.strip()
        action = text.casefold()
        if action in {"", "通过", "确认", "确认通过", "/approve"}:
            decision = "approved"
        elif action in {"/cancel", "取消", "取消本次任务", "cancel"}:
            decision = "cancelled"
        elif action.startswith("/") and " " not in action and action.count("/") == 1:
            print("回车通过 · 输入意见继续讨论 · /cancel 取消 · /pause 暂存", flush=True)
            continue
        else:
            decision = "feedback"
        apply_plan_decision(project, folder, state, timeline, decision, text)
        return


def apply_plan_decision(project, folder, state, timeline, decision, text=""):
    plan = state["history"][-1]
    version = len(state["history"])
    if (state["next"] != "confirm" or plan["role"] != "plan"
            or not state.get("plan_text", "").strip() or plan.get("decision")):
        raise ValueError("方案已更新，请刷新后确认")
    if decision == "approved":
        next_step = "build"
        detail = f"已确认第 {version} 版，交给 02 实施。"
    elif decision == "cancelled":
        next_step = "cancelled"
        detail = "已取消任务，未进入代码实施。"
    elif decision == "feedback" and text.strip():
        next_step = "plan"
        plan["feedback"] = text
        detail = f"用户反馈：{text}"
    else:
        raise ValueError("请明确选择确认、修改或取消")
    plan["decision"] = decision
    state["next"] = next_step
    write(folder / "state.json", state)
    record_timeline_event(
        project, timeline, kind="decision", scope=f"方案确认 · 第 {version} 版",
        source=plan["note"], text=detail,
    )
    sync_aris_stage(
        project, folder.name, role="plan", route=plan["route"], verdict=decision,
        next_stage=next_step, summary=detail, note_rel=plan["note"], labels=LABEL,
    )
    if decision != "feedback":
        print(T.paint(f"  {detail}", T.emerald if decision == "approved" else T.dim), flush=True)


def _prompt_solve_quota_recovery(root: Path, state: dict, exc: QuotaExhausted) -> str | None:
    fb = state["routes"]["fallback"]
    _, fb_title, fb_slug = format_route_display(fb)
    opts = [
        SelectOption(
            value="use_fallback",
            badge="兜底",
            badge_color=T.emerald,
            label=f"使用备用旗舰 {fb_title} ({fb_slug}) 接管本轮疑难攻坚",
            tag="推荐",
            detail="仅替换本次任务的疑难处理模型并立即继续，原项目默认配置保持不变",
        ),
        SelectOption(
            value="pick_model",
            badge="声部编排",
            badge_color=T.violet,
            label="打开声部编排器调整「04 疑难攻坚」模型并继续",
            detail="用 ↑↓←→ 选择任意可用模型",
        ),
        SelectOption(
            value="pause",
            badge="暂停",
            badge_color=T.amber,
            label="保留当前断点并暂停（等配额恢复后 /resume 续跑）",
            detail=f"诊断：{exc}",
        ),
    ]
    act, choice = interactive_select(
        "⚡ AGY Claude 额度不足 · 疑难攻坚恢复",
        opts,
        subtitle="检测到「疑难处理」阶段的 AGY Claude 额度耗尽：",
        searchable=False,
    )
    if act != "select" or choice in (None, "pause"):
        return None
    if choice == "use_fallback":
        return fb
    updated = configure(root, start_on_preset=False)
    return updated["solve"]


def drive(project: Path, folder: Path, state: dict, *, root: Path | None = None, interactive_console: bool = False, desktop=None) -> int:
    checkpoint = folder / "state.json"
    ui = desktop or StageProgressUI()
    timeline = ensure_run_timeline(folder, state["task"], state["routes"])
    sync_aris_start(project, folder.name, state["task"], state["routes"], LABEL,
                    active=state["next"], completed={h["role"] for h in state["history"]})

    grant = ""
    reply = desktop.req if desktop else None
    while state["next"] in LABEL or state["next"] in ("confirm", "input"):
        if state["next"] == "input":
            emit_herdr_status("blocked", f"{BRAND} · 等待回答")
            q = state["pending_question"]
            req = reply if desktop else questions.terminal_reply(q)
            if not req or req.get("action") not in questions.RESPONSES:
                return 2
            last = state["history"][-1]
            if last.get("question") != q or last["role"] != q["role"] or last.get("answer"):
                raise ValueError("提问阶段已更新，请重新载入")
            answer = questions.resolve(state, req)
            action = req["action"]
            if action == "allow_once" and q["route"] != state["routes"][q["role"]]:
                raise ValueError("执行模型已更改，请切回原模型或拒绝本次操作")
            grant = questions.permit(q, action)
            last.update(answer=answer, response=action)
            state.pop("pending_question")
            state["next"] = "cancelled" if action == "end_input" else q["role"]
            write(checkpoint, state)
            record_timeline_event(project, timeline, kind="decision", scope=LABEL[q["role"]],
                                  source=last["note"], text="用户已结束任务" if action=="end_input" else "用户已答复本轮问题")
            sync_aris_stage(project, folder.name, role=q["role"], route=q["route"], verdict=action,
                            next_stage=state["next"], summary="用户已回应", note_rel=last["note"], labels=LABEL)
            if action == "end_input":
                emit_herdr_status("idle", f"{BRAND} · 任务已结束")
                return 0
            if desktop:
                # One click can consume exactly one question, even on immediate re-entry.
                reply = None
            continue
        if state["next"] == "confirm":
            if desktop:
                if not desktop.decision:
                    return 2
                apply_plan_decision(project, folder, state, timeline, desktop.decision, desktop.text)
                desktop.decision = None  # A new revision always needs another explicit decision.
            else:
                confirm_plan(project, folder, state, timeline)
            if state["next"] == "confirm":
                return 2
            if state["next"] == "cancelled":
                emit_herdr_status("idle", f"{BRAND} · 已取消")
                if state.get("handle"):
                    report(project, state["handle"], "blocked", f"{BRAND} {folder.name} · 用户已取消，未实施")
                return 0
            continue

        role = state["next"]
        route = state["routes"][role]
        attempt = folder / state.get("attempt", "unused")
        if state.get("attempt") and (attempt / "receipt.json").is_file():
            data = read(attempt / "receipt.json")
            consume(project, folder, state, attempt, role, data["route"], data, ui, timeline)
            continue

        attempt = folder / f"{len(state['history']) + 1:02d}-{role}-{uuid4().hex[:6]}"
        attempt.mkdir()
        state["attempt"] = attempt.name
        write(checkpoint, state)

        emit_herdr_status("working", f"{BRAND} · {LABEL[role]} ({route})")
        ui.start_stage(role, route, state["history"], state["fallback_active"])
        try:
            result = invoke(
                route,
                role,
                project,
                attempt,
                prompt_for(state, project, role) + grant,
                STATUS[role],
                on_tick=ui.tick,
            )
            grant = ""
        except QuotaExhausted as exc:
            grant = ""
            ui.clear_tick()
            write(attempt / "error.json", {"route": route, "quota_error": str(exc)})
            if role == "review" and route.lower().startswith("agy:claude"):
                fb_route = state["routes"]["fallback"]
                ui.quota_fallback_notice(route, fb_route, str(exc))
                record_timeline_event(
                    project,
                    timeline,
                    kind="decision",
                    scope="配额自动兜底",
                    source=str(attempt.relative_to(project)),
                    text=f"AGY Claude 审核配额耗尽（{exc}），自动切换至 `{fb_route}` 继续审核。",
                )
                state.update(next="fallback", fallback_active=True)
                state.pop("attempt", None)
                write(checkpoint, state)
                continue
            if interactive_console and role == "solve" and route.lower().startswith("agy:claude") and root is not None:
                emit_herdr_status("blocked", f"{BRAND} · 等待配额恢复选择")
                replacement = _prompt_solve_quota_recovery(root, state, exc)
                if replacement:
                    state["routes"] = {**state["routes"], "solve": replacement}
                    state.pop("attempt", None)
                    write(checkpoint, state)
                    continue
            emit_herdr_status("error", f"{BRAND} · 配额耗尽已保留断点")
            raise
        except BaseException:
            ui.clear_tick()
            emit_herdr_status("error", f"{BRAND} · 已中断")
            raise

        write(attempt / "receipt.json", {**result, "route": route})
        consume(project, folder, state, attempt, role, route, result, ui, timeline)

    done = state["next"] == "complete"
    last = state["history"][-1]["note"]
    sync_aris_finish(project, folder.name, done=done, final_note_rel=last)
    emit_herdr_status("done" if done else "blocked", f"{BRAND} · {'审核通过' if done else '已暂停'}")

    if ui.interactive:
        w = term_cols()
        headline = (
            T.paint("★ 流水线已完成并通过独立审核", T.emerald, T.bold)
            if done
            else T.paint("⏸ 流水线已暂停 · 处理阻塞后输入 /resume 续跑", T.amber, T.bold)
        )
        chain_summary = " → ".join(
            T.paint(f"{LABEL[h['role']]}({h['status']})", T.role_layer_color(h["role"]))
            for h in state["history"]
        )
        print(
            "\n"
            + spine_panel(
                "运行结果",
                [
                    headline,
                    f"{T.paint('声部轨迹：', T.dim)}{chain_summary}",
                    f"{T.paint('最终交接：', T.dim)}{last}",
                ],
                width=w,
                footer=f"运行编号 {folder.name}",
                accent=T.emerald if done else T.amber,
            ),
            flush=True,
        )
    else:
        print(f"\n{'审核通过' if done else '已暂停，需要处理阻塞'} · {last}")

    if state.get("handle") and not state.get("reported"):
        message = f"{BRAND} {folder.name} · {last}"
        existing = project / ".aris/workbench/reports" / state["handle"]
        if not any(read(p, {}).get("message") == message for p in existing.glob("*.json")):
            report(project, state["handle"], "completed" if done else "blocked", message)
        state["reported"] = True
        write(checkpoint, state)
    return 0 if done else 2


def run_flow(
    project: Path,
    root: Path,
    *,
    task: str | None = None,
    run_id: str | None = None,
    handle: str | None = None,
    new_routes: bool = False,
    interactive_console: bool = False,
    plan_gate: bool | None = None,
    desktop=None,
) -> int:
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(root / "run.lock", blocking=False):
        if run_id:
            if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}", run_id):
                raise ValueError("运行编号无效")
            folder = root / "runs" / run_id
            state = read(folder / "state.json")
            if not state:
                raise ValueError("找不到该次运行")
            if desktop:
                desktop.validate_current(state)
            if state["next"] == "cancelled":
                raise ValueError("此任务已取消，不能续跑")
            if state["next"] == "complete" and (not state.get("handle") or state.get("reported")):
                print("此任务已通过审核。")
                return 0
            # Legacy snapshots could be saved between plan delivery and the first build.
            # Never rewind a build already started, including a pending provider receipt.
            if (state["next"] == "build" and not state.get("attempt")
                    and state.get("plan_gate", True) and state["history"]
                    and state["history"][-1]["role"] == "plan"
                    and state["history"][-1].get("decision") != "approved"):
                note = project / state["history"][-1]["note"]
                text = state.get("plan_text") or read(note.with_name("receipt.json"), {}).get("summary")
                state.update(next="confirm", plan_gate=True, plan_text=text or note.read_text(encoding="utf-8"))
            if state["next"] == "paused" and desktop and desktop.text:
                state["history"][-1]["supplement"] = questions.check_answer(desktop.text)
            if state["next"] == "paused":
                state.update(next="solve", reported=False)
            if new_routes:
                if state.get("attempt") and (folder / state["attempt"] / "receipt.json").exists():
                    raise ValueError("有已完成但尚未交接的结果，请先按原设置续跑")
                state["routes"] = desktop.routes if desktop else project_routes(root)
                state["fallback_active"] = False
                if state["next"] == "fallback":
                    state["next"] = "review"
            write(folder / "state.json", state)
        else:
            if not task or not task.strip():
                raise ValueError("请输入任务")
            routes = desktop.routes if desktop else project_routes(root)
            if handle and not read(handle_path(project, handle), {}).get("active"):
                raise ValueError("需要已在本项目登记且仍有效的 SuperARIS handle")
            run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
            folder = root / "runs" / run_id
            folder.mkdir(parents=True)
            state = {
                "task": task.strip(),
                **(desktop.parent if desktop else {}),
                "plan_gate": gate_enabled(root) if plan_gate is None else plan_gate,
                "routes": routes,
                "history": [],
                "next": "plan",
                "fallback_active": False,
                "handle": handle,
            }
            write(folder / "state.json", state)

        if sys.stdout.isatty():
            print(T.paint(f"  ✦ 记录目录：{folder.relative_to(project)}", T.dim), flush=True)
        else:
            print(f"项目 {project}\n本次记录 {folder}", flush=True)
        if desktop:
            desktop.bind(folder.name)
        return drive(project, folder, state, root=root, interactive_console=interactive_console, desktop=desktop)


def list_models(root: Path | None = None) -> int:
    entries = discover_models(root, refresh_agy=True)
    if not sys.stdout.isatty():
        for entry in entries:
            print(f"{entry.route:<34} {entry.title}")
        return 0
    w = term_cols()
    rows: list[str] = []
    grouped = [
        ("AGY · Gemini", T.cyan, [e for e in entries if e.backend == "agy" and e.family == "gemini"]),
        ("AGY · Claude (走 AGY 额度)", T.violet, [e for e in entries if e.backend == "agy" and e.family == "claude"]),
        ("OpenAI Codex", T.emerald, [e for e in entries if e.backend == "codex"]),
        ("独立客户端", T.blue, [e for e in entries if e.backend in ("gemini", "claude")]),
    ]
    for idx, (gtitle, gcol, items) in enumerate(grouped):
        if not items:
            continue
        if idx > 0:
            rows.append("---")
        rows.append(T.paint(gtitle, gcol, T.bold))
        for item in items:
            rows.append(f"  {T.paint(f'{item.route:<32}', gcol)} {item.title}")
    print(spine_panel("本机可用模型目录", rows, width=w, footer="按 Shift+Tab 或 /model 使用 ↑↓←→ 编排声部", accent=T.indigo))
    return 0


def _interactive_execute(project: Path, root: Path, **kwargs) -> None:
    try:
        run_flow(project, root, interactive_console=True, **kwargs)
    except KeyboardInterrupt:
        print(T.paint("\n  ⏸ 已中断当前阶段，已完成环节保存在断点中，可输入 /resume 续跑。", T.amber))
    except (OSError, ValueError, RuntimeError, ProviderError) as exc:
        print(
            "\n"
            + spine_panel(
                "执行中止",
                [
                    T.paint("✗ 当前环节未完成", T.red, T.bold),
                    *wrap_cells(str(exc), term_cols() - 6, max_lines=6),
                ],
                footer="问题处理后输入 /resume 即可从当前环节续跑",
                accent=T.red,
            )
        )


def close_pending_run(project: Path, root: Path, run_id: str) -> bool:
    """Terminate and remove an unfinished/abandoned pending run and close its SuperARIS handle."""
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}", run_id):
        raise ValueError("运行编号无效")
    folder = root / "runs" / run_id
    if not folder.is_dir():
        return False
    if read(folder / "state.json", {}).get("next") in TERMINAL:
        raise ValueError("只能移除待续跑的任务")
    try:
        hpath = handle_path(project, f"flow-{run_id}")
        if hpath.is_file():
            hdata = read(hpath, {})
            if hdata.get("active"):
                hdata["active"] = False
                write(hpath, hdata)
    except (OSError, ValueError):
        pass
    shutil.rmtree(folder, ignore_errors=True)
    return True


def _handle_resume_menu(project: Path, root: Path) -> bool:
    """Interactive pending-runs manager: resume OR terminate/delete pending runs. Returns True if list changed."""
    changed = False
    while True:
        all_states = sorted((root / "runs").glob("*/state.json"), reverse=True)
        pending = [p for p in all_states if read(p, {}).get("next") not in TERMINAL]
        if not pending:
            if not changed:
                print(T.paint("  ✓ 当前没有待续跑的未完成任务（输入 /runs 可查看历史记录）。", T.emerald))
            return changed

        opts: list[SelectOption] = []
        for path in pending[:25]:
            st = read(path, {})
            rid = path.parent.name
            nxt = st.get("next", "unknown")
            stage_lbl = RUN_LABELS.get(nxt, nxt)
            steps_done = len(st.get("history", []))
            opts.append(
                SelectOption(
                    value=rid,
                    badge=stage_lbl,
                    badge_color=T.role_layer_color(nxt) if nxt in LABEL else T.amber,
                    label=st.get("task", "未命名任务").splitlines()[0][:64],
                    tag=f"({steps_done} 步完成)",
                    detail=f"运行编号：{rid}  ·  按 Enter 续跑/管理，或按 d 直接结束并移除该任务",
                )
            )
        act, picked_id = interactive_select(
            "待续跑任务管理 (/resume)",
            opts,
            subtitle="Enter 选择续跑或结束 · 按 d 直接结束移除当前项 · 按 x 清空全部待续跑",
            searchable=False,
            hotkeys={"d": "结束并移除", "x": "清空全部"},
        )
        if act == "cancel" or not picked_id:
            return changed

        if act == "hotkey:d":
            if close_pending_run(project, root, picked_id):
                changed = True
                print(T.paint(f"  ✓ 已结束并移除待续跑任务 {picked_id}。", T.emerald))
            continue

        if act == "hotkey:x":
            count = 0
            for p in pending:
                if close_pending_run(project, root, p.parent.name):
                    count += 1
            changed = changed or count > 0
            print(T.paint(f"  ✓ 已结束并清空全部 {count} 个待续跑任务。", T.emerald))
            return changed

        mode_opts = [
            SelectOption(
                value="snapshot",
                badge="原快照",
                badge_color=T.blue,
                label="▶ 继续执行（沿用该任务创建时的模型组合）",
                tag="默认",
            ),
            SelectOption(
                value="current",
                badge="当前合奏",
                badge_color=T.violet,
                label="♪ 继续执行（套用当前最新的 /model 模型组合）",
            ),
            SelectOption(
                value="drop",
                badge="结束移除",
                badge_color=T.red,
                label="✕ 结束并移除此待续跑任务（不再续跑）",
            ),
        ]
        m_act, m_val = interactive_select(f"处理任务 · {picked_id}", mode_opts, searchable=False)
        if m_act != "select" or not m_val:
            continue
        if m_val == "drop":
            if close_pending_run(project, root, picked_id):
                changed = True
                print(T.paint(f"  ✓ 已结束并移除待续跑任务 {picked_id}。", T.emerald))
            continue
        _interactive_execute(project, root, run_id=picked_id, new_routes=(m_val == "current"))
        return True


def _handle_runs_history(project: Path, root: Path) -> None:
    all_states = sorted((root / "runs").glob("*/state.json"), reverse=True)
    if not all_states:
        print(T.paint("  暂无历史运行记录。", T.dim))
        return

    opts: list[SelectOption] = []
    for path in all_states[:30]:
        st = read(path, {})
        rid = path.parent.name
        done = st.get("next") == "complete"
        badge = RUN_LABELS.get(st.get("next", ""), "未完成")
        opts.append(
            SelectOption(
                value=str(path),
                badge=badge,
                badge_color=T.emerald if done else T.amber,
                label=st.get("task", "").splitlines()[0][:62],
                tag=rid[:15],
                detail=" → ".join(f"{LABEL.get(h['role'], h['role'])}({h['status']})" for h in st.get("history", [])) or "尚未完成首个环节",
            )
        )
    act, picked_path = interactive_select("历史运行记录 (/runs)", opts, subtitle="按 Enter 查看阶段交接详情", searchable=True)
    if act != "select" or not picked_path:
        return
    st = read(Path(picked_path), {})
    w = term_cols()
    rows = [T.paint("任务：", T.bold) + clip_cells(st.get("task", ""), w - 12), "---"]
    for idx, item in enumerate(st.get("history", []), 1):
        rcol = T.role_layer_color(item["role"])
        rows.append(
            f"{T.paint('▎', rcol, T.bold)} {idx:02d} {T.paint(LABEL.get(item['role'], item['role']), rcol, T.bold)} "
            f"({item['route']})  →  {T.paint(item['status'], T.bold)}  ·  {T.paint(item['note'], T.dim)}"
        )
        if item.get("feedback"):
            rows.extend(wrap_cells("你的反馈 · " + item["feedback"], w - 6, max_lines=None))
    if st.get("plan_text"):
        rows.append("---")
        rows.extend(wrap_cells("最新方案 · " + st["plan_text"], w - 6, max_lines=None))
    if st.get("history") and (not st.get("plan_text") or st["history"][-1]["role"] != "plan"):
        last_note = project / st["history"][-1]["note"]
        if last_note.is_file():
            rows.append("---")
            content = last_note.read_text(encoding="utf-8", errors="replace")
            rows.extend(wrap_cells(content, w - 6, max_lines=10))
    print(spine_panel(f"运行详情 · {Path(picked_path).parent.name}", rows, width=w, accent=T.indigo))


def _latest_run_state(root: Path) -> dict | None:
    runs = sorted((root / "runs").glob("*/state.json"), reverse=True)
    return read(runs[0], None) if runs else None


def _handle_board_command(project: Path, root: Path, arg: str = "") -> None:
    if arg.strip().lower() == "open":
        serve_aris_board(project, open_browser=True)
        return
    if not sys.stdout.isatty():
        print(render_aris_overview(project))
        return
    bdata = collect_aris_board(project)
    print(render_layered_board(project, bdata, project_routes(root), _latest_run_state(root)))


def handle_gate_command(raw: str, project: Path, root: Path) -> bool:
    cmd, _, arg = raw.partition(" ")
    arg = arg.strip()
    if cmd == "/gate":
        if arg not in {"", "on", "off"}:
            print("用法：/gate 切换，/gate on 开启确认，/gate off 开启直通")
        else:
            enabled = set_gate(root, arg)
            print("  本项目新任务 · " + ("先确认方案" if enabled else "全自动直通"))
        return True
    if cmd == "/auto":
        if arg:
            print("  仅本次任务 · 全自动直通")
            _interactive_execute(project, root, task=arg, plan_gate=False)
        else:
            print("用法：/auto 任务内容")
        return True
    return False


def console(project: Path, root: Path) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return _legacy_pipe_menu(project, root)

    task_history: list[str] = []
    for path in sorted((root / "runs").glob("*/state.json")):
        saved_task = read(path, {}).get("task", "").strip()
        if saved_task and (not task_history or task_history[-1] != saved_task):
            task_history.append(saved_task)

    def draw_home() -> None:
        pending_cnt = sum(
            1 for p in (root / "runs").glob("*/state.json")
            if read(p, {}).get("next") not in TERMINAL
        )
        print(
            render_startup_banner(
                project,
                project_routes(root),
                git_badge=workspace_git_badge(project),
                pending_runs=pending_cnt,
            )
        )

    draw_home()

    while True:
        emit_herdr_status("idle", f"{BRAND} · {project.name}")
        entry = prompt_composer(task_history, plan_gate=gate_enabled(root), toggle_gate=lambda: set_gate(root))
        if entry is None:
            return 0
        raw = entry.strip()
        if not raw:
            continue

        if raw.lower() in {"q", "quit", "exit", "/quit", "/exit", "/q"}:
            return 0
        if raw in {"/clear", "/cls"}:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()
            draw_home()
            continue
        if raw in {"/help", "/?", "?"}:
            print(render_help_panel())
            continue
        if raw in {"/model", "/models", "/symphony", "/preset", "/presets", "/config", "/configure"}:
            configure(root, start_on_preset=True)
            continue
        if raw in {"/resume", "/continue"}:
            if _handle_resume_menu(project, root):
                draw_home()
            continue
        if raw in {"/drop", "/clean"}:
            pending = [p for p in (root / "runs").glob("*/state.json") if read(p, {}).get("next") not in TERMINAL]
            if not pending:
                print(T.paint("  ✓ 当前没有待续跑的任务。", T.emerald))
            else:
                for p in pending:
                    close_pending_run(project, root, p.parent.name)
                print(T.paint(f"  ✓ 已结束并清空 {len(pending)} 个待续跑任务。", T.emerald))
                draw_home()
            continue
        if raw in {"/runs", "/history"}:
            _handle_runs_history(project, root)
            continue
        if raw == "/board" or raw.startswith("/board "):
            _handle_board_command(project, root, raw[6:])
            continue
        if raw in {"/doctor", "/status", "/check"}:
            print(render_doctor_panel(project))
            continue
        if handle_gate_command(raw, project, root):
            continue
        if raw.startswith("/"):
            print(T.paint(f"  未知命令 {raw}，输入 /help 查看可用命令。", T.amber))
            continue

        if not task_history or task_history[-1] != raw:
            task_history.append(raw)
        _interactive_execute(project, root, task=raw)


def _legacy_pipe_menu(project: Path, root: Path) -> int:
    while True:
        mode = "先确认方案" if gate_enabled(root) else "全自动直通"
        print(f"\n{BRAND} · {project} · {mode}")
        show(project_routes(root))
        try:
            action = input("\n1 开始任务   2 更换模型   3 续跑   4 查看可用模型   q 退出\n› ").strip()
        except EOFError:
            return 0
        if action in {"q", "/quit"}:
            return 0
        if handle_gate_command(action, project, root):
            continue
        if action in {"2", "/model"}:
            configure(root)
        elif action in {"4", "/models"}:
            list_models(root)
        elif action == "1":
            task = input("任务（回车提交）› ").strip()
            if task:
                _interactive_execute(project, root, task=task)
        elif action == "3":
            runs = [p for p in sorted((root / "runs").glob("*/state.json"), reverse=True) if read(p)["next"] not in TERMINAL]
            if not runs:
                print("没有待续跑的任务。")
                continue
            for i, path in enumerate(runs, 1):
                print(f" {i}. {path.parent.name} · {read(path)['task'][:60]}")
            picked = input("输入任务编号，回车返回 › ").strip()
            if picked.isdecimal() and 1 <= int(picked) <= len(runs):
                use_current = input("使用当前模型配置？[y/N] › ").strip().lower() == "y"
                _interactive_execute(project, root, run_id=runs[int(picked) - 1].parent.name, new_routes=use_current)
        elif action and not action.startswith("/"):
            _interactive_execute(project, root, task=action)


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{BRAND} · Herdr × SuperARIS 多模型开发工作流")
    parser.add_argument("--project", type=Path, default=Path.cwd())
    subs = parser.add_subparsers(dest="cmd")
    for cmd in ("show", "configure", "models", "install", "doctor"):
        subs.add_parser(cmd)
    board_p = subs.add_parser("board")
    board_p.add_argument("--open", action="store_true", help="在浏览器中打开 SuperARIS 可视化看板")
    board_p.add_argument("--port", type=int, default=0)
    run = subs.add_parser("run")
    run.add_argument("task")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--auto", dest="plan_gate", action="store_false", help="仅本次自动实施")
    mode.add_argument("--gate", dest="plan_gate", action="store_true", help="仅本次强制先确认方案")
    run.set_defaults(plan_gate=None)
    run.add_argument("--handle", help="已有 SuperARIS watch 任务 ID，结束后回报")
    resume = subs.add_parser("resume")
    resume.add_argument("id")
    resume.add_argument("--current-models", action="store_true")
    drop = subs.add_parser("drop")
    drop.add_argument("id", nargs="?", help="要结束移除的运行编号；留空或 --all 清空全部待续跑")
    drop.add_argument("--all", action="store_true")

    args = parser.parse_args()
    project = args.project.expanduser().resolve(strict=True)
    root = project / ".herdr-flow"

    if args.cmd == "install":
        return install_menu()
    if args.cmd == "show":
        show(project_routes(root))
        return 0
    if args.cmd == "configure":
        configure(root)
        return 0
    if args.cmd == "models":
        return list_models(root)
    if args.cmd == "doctor":
        print(render_doctor_panel(project))
        return 0
    if args.cmd == "board":
        _handle_board_command(project, root, "open" if args.open else "")
        return 0
    if args.cmd == "run":
        return run_flow(project, root, task=args.task, handle=args.handle, plan_gate=args.plan_gate)
    if args.cmd == "resume":
        return run_flow(project, root, run_id=args.id, new_routes=args.current_models)
    if args.cmd == "drop":
        if args.all or not args.id:
            pending = [p for p in (root / "runs").glob("*/state.json") if read(p, {}).get("next") not in TERMINAL]
            for p in pending:
                close_pending_run(project, root, p.parent.name)
            print(f"已结束并清理 {len(pending)} 个待续跑任务。")
            return 0
        if close_pending_run(project, root, args.id):
            print(f"已结束并移除任务 {args.id}。")
            return 0
        raise ValueError(f"找不到运行编号 {args.id}")
    return console(project, root)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except LockBusy:
        sys.exit("另一个工作流正在修改本项目，请等它结束。")
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"工作流停止：{exc}")
    except (EOFError, KeyboardInterrupt):
        sys.exit(130)
