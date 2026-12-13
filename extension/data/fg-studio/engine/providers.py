"""Run a single native CLI turn with real-time NDJSON thinking-chain events and quota detection."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Callable

from catalog import parse_route
import agy_acp
import questions


class ProviderError(RuntimeError):
    pass


class QuotaExhausted(ProviderError):
    pass


# A bare HTTP 429 can mean transient rate limiting. Only quota-specific diagnostics qualify.
QUOTA = re.compile(
    r"quota[_ -](?:exceeded|exhausted)|(?:exceeded|exhausted|reached|hit)"
    r".{0,60}?(?:quota|usage limit|your capacity on this model)|"
    r"(?:quota|usage limit|credits)\b.{0,45}?(?:exceeded|exhausted|depleted|reached|used up)|"
    r"insufficient[_ -](?:quota|credits)|(?:额度|配额).{0,12}(?:用尽|用完|耗尽|已满)",
    re.I,
)

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def decode_object(raw: str) -> dict:
    raw = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n(.*)\n```", raw, re.S | re.I)
    value = json.loads(fence.group(1) if fence else raw)
    if not isinstance(value, dict):
        raise ValueError("需要 JSON 对象")
    return value


# AGY matches permissions against the registered server/tool identifier.
# The PascalCase names in denied_actions are presentation labels only.
AGY_READ = ("batch_search", "quick_outline", "read_slices")
AGY_WRITE = ("apply_edits", "run_checks")
AGY_LABELS = {"McpAgy-fastFast" + t.title().replace("_", ""): t for t in AGY_READ + AGY_WRITE}


def agy_settings(writable: bool) -> str:
    tools = AGY_READ + (AGY_WRITE if writable else ())
    return json.dumps({"permissions": {"allow": [f"mcp(agy-fast_fast/{t})" for t in tools]}})


def agy_denial(envelope: dict, stderr: str) -> str | None:
    """Never advance the workflow on denied tools, even for exit 0 / SUCCESS."""
    denied = envelope.get("denied_actions")
    if not denied and "headless mode cannot prompt" not in stderr.lower():
        return None
    item = denied[0] if isinstance(denied, list) and denied and isinstance(denied[0], dict) else {}
    label = str(item.get("display_name") or item.get("action") or "MCP")[:90]
    name = AGY_LABELS.get(label, label)
    return f"AGY 未获准使用工具 {name}，后台无法弹出授权窗口。本阶段已暂停，可更换模型或检查工具权限后继续。"


def _unpack_result(obj: dict) -> dict:
    # Modern AGY wraps its final status/response in an event. Leave flat
    # envelopes (including other providers' result payloads) untouched.
    if obj.get("event") == "result" and isinstance(obj.get("result"), dict):
        return obj["result"]
    return obj


def decode_envelope(raw: str) -> dict:
    """Decode either a single JSON envelope OR an NDJSON `stream-json` stream (picking terminal result)."""
    text = raw.strip()
    if not text:
        raise ValueError("输出为空")
    try:
        return _unpack_result(decode_object(text))
    except ValueError:
        pass
    last_obj: dict | None = None
    terminal_obj: dict | None = None
    # Gemini streams response chunks separately from its final status.
    # Only the last turn after tool calls contains the structured answer.
    response = []
    for line in text.splitlines():
        line = line.strip()
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            if obj.get("type") == "tool_use":
                response.clear()
            if obj.get("type") == "message" and obj.get("role") == "assistant" and isinstance(obj.get("content"), str):
                response.append(obj["content"])
            event_result = obj.get("event") == "result"
            obj = _unpack_result(obj)
            last_obj = obj
            if event_result or obj.get("type") == "result" or "structured_output" in obj or obj.get("status") in ("SUCCESS", "ERROR"):
                terminal_obj = obj
    if terminal_obj is not None:
        if response and terminal_obj.get("type") == "result" and "response" not in terminal_obj:
            terminal_obj["response"] = "".join(response)
        return terminal_obj
    if last_obj is not None:
        return last_obj
    raise ValueError("未找到有效 JSON 对象")


def empty_claude_bucket(project: Path) -> str | None:
    """Use the native quota report when the account exposes a shared Claude bucket (weekly or 5h)."""
    try:
        proc = subprocess.run(
            ["agy", "usage", "--json"],
            cwd=project,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=12,
            check=True,
        )
        obj = decode_object(proc.stdout)
        if obj.get("status") != "SUCCESS":
            return None
        groups = obj["command"]["data"]["groups"]
        for group in groups:
            gname = group.get("name", "").casefold()
            shared = gname == "claude and gpt models" or "claude" in gname
            for bucket in group.get("buckets", []):
                bucket_id = bucket.get("id", "")
                fraction = bucket.get("remaining_fraction")
                if (shared or bucket_id.startswith("3p-")) and type(fraction) in (int, float) and fraction <= 0:
                    return bucket_id or group["name"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return None


def _classify_event_obj(evt: dict) -> tuple[str, str] | None:
    """Classify a structured NDJSON event from `codex --json` or `agy stream-json` into (kind, text).

    Kinds: 'thought' | 'explore' | 'command' | 'edit' | 'subagent'
    """
    if evt.get("event") == "step_update" and isinstance(evt.get("step_update"), dict):
        evt = evt["step_update"]
    etype = str(evt.get("type") or evt.get("event") or "")

    # 1. Codex `--json` event protocol (`item.started` / `item.updated` / `item.completed`)
    item = evt.get("item")
    if isinstance(item, dict):
        itype = str(item.get("type") or "")
        if itype == "reasoning":
            txt = " ".join(str(item.get("text") or item.get("summary") or "").split())
            return ("thought", txt[:96] or "正在进行因果推演与方案权衡...")
        if itype == "command_execution":
            cmd = " ".join(str(item.get("command") or "").split())
            if cmd:
                return ("command", f"$ {cmd[:88]}")
        if itype == "file_change":
            changes = item.get("changes")
            if isinstance(changes, list) and changes:
                paths = [str(c.get("path") or "") for c in changes if isinstance(c, dict) and c.get("path")]
                if paths:
                    return ("edit", "更新文件 " + ", ".join(Path(p).name for p in paths[:3]))
            return ("edit", "正在写入工作区文件变更")
        if itype == "mcp_tool_call":
            tname = str(item.get("tool") or "")
            if any(k in tname for k in ("edit", "write", "apply")):
                return ("edit", f"批量编辑 · {tname}")
            if any(k in tname for k in ("check", "run", "exec")):
                return ("command", f"执行检查 · {tname}")
            return ("explore", f"检索分析 · {tname}")
        if itype == "agent_message" and etype == "item.completed":
            return ("thought", "正在整理结构化交接结论...")

    # 2. AGY `stream-json` event protocol (`step_update`, `tool_info`, `subagent_info`)
    if etype in ("init", "result"):
        return None
    sub_info = evt.get("subagent_info")
    if isinstance(sub_info, dict) and sub_info:
        role = str(sub_info.get("role") or sub_info.get("name") or "子代理")
        return ("subagent", f"委派协同 · {role}")

    tool_info = evt.get("tool_info")
    if isinstance(tool_info, dict) and tool_info:
        tname = str(tool_info.get("name") or tool_info.get("tool_name") or "")
        params = tool_info.get("parameters") if isinstance(tool_info.get("parameters"), dict) else {}
        low = tname.lower()
        if any(k in low for k in ("edit", "write", "patch")):
            target = Path(str(params.get("Path") or params.get("path") or "")).name
            return ("edit", f"修改代码 {target}".strip())
        if any(k in low for k in ("command", "bash", "exec", "check")):
            summary = str(params.get("toolSummary") or params.get("CommandLine") or tname)
            return ("command", " ".join(summary.split())[:88])
        target = Path(str(params.get("Path") or params.get("path") or "")).name
        label = str(params.get("toolSummary") or target or tname)
        return ("explore", f"查阅上下文 · {' '.join(label.split())[:80]}")

    step_type = str(evt.get("step_type") or etype).lower()
    text_body = " ".join(
        str(evt.get("thinking") or evt.get("thought") or evt.get("summary") or evt.get("message") or evt.get("text") or "").split()
    )
    if any(k in step_type for k in ("think", "reason", "plan")):
        return ("thought", text_body[:96] or "正在深度推演逻辑链...")
    if any(k in step_type for k in ("edit", "write")):
        return ("edit", text_body[:90] or "正在应用代码改动...")
    if any(k in step_type for k in ("cmd", "command", "shell", "exec")):
        return ("command", text_body[:90] or "正在运行验证命令...")
    if any(k in step_type for k in ("read", "search", "grep", "glob", "tool")):
        return ("explore", text_body[:90] or "正在检索项目文件...")
    if text_body and not text_body.startswith("{"):
        return ("thought", text_body[:96])
    return None


class _StreamScanner:
    """Incrementally scans stdout/stderr log files for new thinking-chain steps without re-reading."""

    def __init__(self, out_path: Path, err_path: Path):
        self.out_path = out_path
        self.err_path = err_path
        self.out_pos = 0
        self.err_pos = 0
        self.seen: list[tuple[str, str]] = []
        self.latest: tuple[str, str] = ("thought", "正在连接模型并载入项目上下文...")

    def poll(self) -> list[tuple[str, str]]:
        fresh: list[tuple[str, str]] = []
        for attr, path in (("out_pos", self.out_path), ("err_pos", self.err_path)):
            pos = getattr(self, attr)
            try:
                with path.open("rb") as stream:
                    stream.seek(pos)
                    raw = stream.read()
                    if not raw:
                        continue
                    # Only consume up to the last newline so partial JSON lines aren't split
                    nl = raw.rfind(b"\n")
                    if nl == -1:
                        continue
                    chunk = raw[: nl + 1]
                    setattr(self, attr, pos + len(chunk))
            except OSError:
                continue

            text = ANSI_ESCAPE.sub("", chunk.decode("utf-8", errors="replace")).replace("\r", "\n")
            for line in text.splitlines():
                clean = " ".join(line.strip().split())
                if not clean or clean in {"{", "}", "[", "]"}:
                    continue
                classified: tuple[str, str] | None = None
                if clean.startswith("{") and clean.endswith("}"):
                    try:
                        evt = json.loads(clean)
                        if isinstance(evt, dict):
                            classified = _classify_event_obj(evt)
                    except ValueError:
                        classified = None
                else:
                    low = clean.lower()
                    if low.startswith(("$ ", "running ", "executing ", "+ ")):
                        classified = ("command", clean[:90])
                    elif any(k in low for k in ("reading ", "searching ", "inspect")):
                        classified = ("explore", clean[:90])
                    elif any(k in low for k in ("editing ", "updated ", "patched ", "wrote ")):
                        classified = ("edit", clean[:90])
                    elif len(clean) >= 6:
                        classified = ("thought", clean[:92])

                if classified:
                    self.latest = classified
                    if not self.seen or self.seen[-1] != classified:
                        self.seen.append(classified)
                        fresh.append(classified)
        return fresh


def _run_monitored(
    args: list[str],
    project: Path,
    *,
    backend: str,
    stdin_text: str,
    out_path: Path,
    err_path: Path,
    on_tick: Callable[[float, tuple[str, str], list[tuple[str, str]]], None] | None = None,
) -> int:
    start = time.monotonic()
    scanner = _StreamScanner(out_path, err_path)
    stdin_mode = subprocess.PIPE if stdin_text else subprocess.DEVNULL
    with out_path.open("w", encoding="utf-8") as out, err_path.open("w", encoding="utf-8") as err:
        with subprocess.Popen(
            args,
            cwd=project,
            stdin=stdin_mode,
            stdout=out,
            stderr=err,
            text=bool(stdin_text),
        ) as proc:
            if stdin_text and proc.stdin is not None:
                pipe = proc.stdin

                def _feed():
                    try:
                        pipe.write(stdin_text)
                    except OSError:
                        pass
                    finally:
                        try:
                            pipe.close()
                        except OSError:
                            pass

                threading.Thread(target=_feed, daemon=True).start()

            try:
                while True:
                    try:
                        code = proc.wait(timeout=0.12)
                    except subprocess.TimeoutExpired:
                        code = None
                    if backend == "gemini":
                        try:
                            with out_path.open("rb") as stream:
                                if b"Opening authentication page in your browser" in stream.read(1024):
                                    raise ProviderError("请先在独立终端运行 gemini 完成登录，再续跑本阶段。")
                        except OSError:
                            pass
                    if on_tick is not None:
                        new_steps = scanner.poll()
                        on_tick(time.monotonic() - start, scanner.latest, new_steps)
                    if code is not None:
                        return code
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()


def invoke(
    route: str,
    role: str,
    project: Path,
    attempt: Path,
    prompt: str,
    statuses: list[str],
    *,
    assignments: int = 0,
    extra_schema: dict | None = None,
    writable_override: bool | None = None,
    executable: str | None = None,
    on_tick: Callable[[float, tuple[str, str], list[tuple[str, str]]], None] | None = None,
    on_permission=None,
    on_tool=None,
) -> dict:
    backend, model, effort = parse_route(route)
    model_args = [] if model == "default" else ["--model", model]
    writable = (role in {"build", "solve"}) if writable_override is None else bool(writable_override)
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "status": {"type": "string", "enum": statuses},
            "summary": {"type": "string"},
        },
        "required": ["status", "summary"],
    }
    if "needs_input" in statuses:
        schema["properties"].update(question={"type":"string"}, options={"type":"array","items":{"type":"string"}})
        schema["required"].extend(["question", "options"])
    if assignments:
        fields_by_slot = {f"task{i}":{"type":"string"} for i in range(assignments)}
        schema["properties"].update(fields_by_slot)
        schema["required"].extend(fields_by_slot)
        # Gemini's JSON mode wraps a text response and does not receive our
        # output schema. Give every lead the exact same named fields on input.
        example = {"status": "ready", "summary": "分工概述",
                   **{key: f"第 {i+1} 项的具体任务" for i,key in enumerate(fields_by_slot)}}
        prompt += ("\n仅返回单个 JSON 对象，逐项填写具体任务，字段名和类型如下。"
                   "不要输出数组、额外字段或代码块。\n" + json.dumps(example,ensure_ascii=False))
    if extra_schema:
        schema["properties"].update(extra_schema)
        for key in extra_schema:
            if key not in schema["required"]:
                schema["required"].append(key)
        if backend == "gemini":
            prompt += "\n请严格按以下 JSON Schema 返回单个对象，不要额外文本。\n" + json.dumps(schema, ensure_ascii=False)
    interactive = backend == "agy" and on_permission is not None
    if interactive:
        # ACP has no --json-schema. Preserve the desktop's structured contract
        # and validate the reply using the same checks as a print-mode turn.
        prompt += ("\n工具请求由工作台逐项确认。若被拒绝，不得绕开限制，依据已有资料回答并说明局限。"
                   "\n仅返回一个符合以下格式的 JSON 对象。\n" + json.dumps(schema, ensure_ascii=False))
    schema_file = attempt / "schema.json"
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    prompt_file = attempt / "prompt.txt"
    prompt_file.write_text(prompt, encoding="utf-8")
    answer_file = attempt / "answer.json"
    stdin = ""

    if interactive:
        reply = agy_acp.run(project, attempt, model, effort, prompt, writable, on_tick, on_permission, on_tool)
        try:
            result = decode_object(reply)
        except ValueError as exc:
            raise ProviderError("AGY 未返回有效的结构化答复，已保留本轮进度。") from exc
        answer_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return _validate_result(result, statuses, attempt, assignments, extra_schema, schema)
    if backend == "codex":
        effort_args = ["-c", f'model_reasoning_effort="{effort}"'] if effort else []
        args = [
            "codex",
            "exec",
            *model_args,
            *effort_args,
            "--json",
            "--skip-git-repo-check",
            "--ephemeral",
            "--sandbox",
            "workspace-write" if writable else "read-only",
            "--output-schema",
            str(schema_file),
            "-o",
            str(answer_file),
            "-",
        ]
        stdin = prompt
    elif backend == "agy":
        if role in ("review", "solve") and model.lower().startswith("claude"):
            empty = empty_claude_bucket(project)
            if empty:
                raise QuotaExhausted(f"AGY 报告 {empty} 剩余额度为零。")
        effort_args = ["--effort", effort] if effort else []
        args = [
            "agy",
            *model_args,
            *effort_args,
            "--mode",
            "accept-edits" if writable else "plan",
            "--settings",
            agy_settings(writable),
            "--output-format",
            "stream-json",
            "--json-schema",
            str(schema_file),
            "-p",
            prompt,
        ]
    elif backend == "claude":
        args = [
            "claude",
            *model_args,
            "--permission-mode",
            "acceptEdits" if writable else "plan",
            "--verbose",
            "--output-format",
            "stream-json",
            "--json-schema",
            json.dumps(schema),
            "-p",
            prompt,
        ]
    else:
        args = [
            "gemini",
            *model_args,
            "--approval-mode",
            "auto_edit" if writable else "plan",
            "--output-format",
            "stream-json",
            "-p",
            prompt,
        ]

    if executable:
        args[0]=executable
        if backend=="codex":
            args.insert(1, "--no-daemon")
    out_path, err_path = attempt / "stdout.log", attempt / "stderr.log"
    code = _run_monitored(
        args,
        project,
        backend=backend,
        stdin_text=stdin,
        out_path=out_path,
        err_path=err_path,
        on_tick=on_tick,
    )

    envelope: dict = {}
    if backend != "codex":
        try:
            envelope = decode_envelope(out_path.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            if code == 0 and backend != "agy":
                raise ProviderError(f"客户端返回了无效 JSON，见 {out_path}")
    if backend == "agy":
        diagnostic = agy_denial(envelope, err_path.read_text(encoding="utf-8", errors="replace")[-3500:])
        if diagnostic:
            raise ProviderError(diagnostic)
        if not code and not envelope:
            raise ProviderError(f"AGY 未返回有效结果，已保留断点。日志见 {out_path}")
    status = envelope.get("status")
    is_err = bool(code or envelope.get("error") or envelope.get("is_error") or (backend == "agy" and status != "SUCCESS")
                  or (backend == "gemini" and status == "error"))
    if is_err:
        error = (
            envelope.get("error")
            or (envelope.get("result") if envelope.get("is_error") else None)
            or err_path.read_text(encoding="utf-8", errors="replace")[-3500:]
            or str(status)
        )
        error = error if isinstance(error, str) else json.dumps(error, ensure_ascii=False)
        if backend == "agy" and status in (None, "ERROR") and QUOTA.search(error):
            raise QuotaExhausted(error)
        reason = f"退出码 {code}" if code else "服务未返回成功结果"
        raise ProviderError(f"{backend} 调用失败（{reason}） {error}")

    if backend == "codex":
        if not answer_file.is_file():
            raise ProviderError(f"Codex 没有输出最终答复，见 {err_path}")
        result = decode_object(answer_file.read_text(encoding="utf-8"))
    elif isinstance(envelope.get("structured_output"), dict):
        result = envelope["structured_output"]
    elif isinstance(envelope.get("result"), dict):
        result = envelope["result"]
    else:
        raw_resp = envelope.get("response") or envelope.get("result") or ""
        try:
            result = decode_object(raw_resp if isinstance(raw_resp, str) else json.dumps(raw_resp))
        except ValueError as exc:
            raise ProviderError(f"{backend} 返回的结果为空或格式错误，已保留断点。日志见 {out_path}") from exc

    return _validate_result(result, statuses, attempt, assignments, extra_schema, schema)


def _validate_result(result, statuses, attempt, assignments, extra_schema, schema):
    if result.get("status") in questions.QUESTIONS and result["status"] in statuses:
        try:
            fields = questions.fields(result)
        except ValueError as exc:
            raise ProviderError(str(exc)) from exc
        summary = result.get("summary")
        if not isinstance(summary, str) or not summary.strip() or summary.strip() == fields["question"]:
            summary = "需要你确认后再继续。" if result["status"] == "confirm_action" else "还需要你补充一项信息。"
        return dict(status=result["status"], summary=summary.strip(), **fields)
    if (
        result.get("status") not in statuses
        or not isinstance(result.get("summary"), str)
        or not result["summary"].strip()
    ):
        raise ProviderError(f"交接缺少有效状态或内容，见 {attempt}")
    reply = {"status": result["status"], "summary": result["summary"].strip()}
    if assignments:
        tasks=[result.get(f"task{i}") for i in range(assignments)]
        if set(result)!=set(schema["required"]) or not all(
                isinstance(t,str) and t.strip() and len(t)<=3000 for t in tasks):
            raise ProviderError("主控未返回有效分工，尚未启动任何子任务。")
        reply["tasks"]=[t.strip() for t in tasks]
    if extra_schema:
        for key in extra_schema:
            if key in result:
                reply[key] = result[key]
    return reply
