"""Public progress updates and tool summaries from native client events.

Only explicit user-facing commentary is eligible for text display. Never
forward reasoning, raw commands, tool output, search queries or final answers.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shlex
import stat

LIMIT = 40
MAX_BYTES = 2 * 1024 * 1024
TOOLS = {
    'read_file': ('read', '读取文件'), 'view_file': ('read', '读取文件'),
    'list_dir': ('read', '浏览目录'), 'list_directory': ('read', '浏览目录'),
    'read_slices': ('read', '读取文件片段'), 'quick_outline': ('read', '查看代码结构'),
    'batch_search': ('search', '批量搜索'), 'find_by_name': ('search', '查找文件'),
    'grep_search': ('search', '搜索项目'), 'web_search': ('search', '搜索网络'),
    'search_web': ('search', '搜索网络'), 'search_file_content': ('search', '搜索项目'),
    'apply_edits': ('edit', '编辑文件'), 'edit_file': ('edit', '编辑文件'),
    'write_file': ('edit', '写入文件'), 'replace_file_content': ('edit', '编辑文件'),
    'run_checks': ('check', '运行检查'), 'github.search': ('search', '搜索 GitHub'),
    'github.search_code': ('search', '搜索 GitHub 代码'),
    'github.fetch_pr': ('read', '查看 GitHub 拉取请求'),
    'github.fetch_issue': ('read', '查看 GitHub 议题'),
    'web.run': ('search', '查阅网页'), 'web_fetch': ('read', '查看网页'),
    'read': ('read', '读取文件'), 'write': ('edit', '写入文件'), 'edit': ('edit', '编辑文件'),
    'grep': ('search', '搜索项目'), 'glob': ('search', '匹配文件名'),
    'google_web_search': ('search', '搜索网络'),
    'agent': ('tool', '委派子任务'), 'task': ('tool', '委派子任务'),
    'todowrite': ('tool', '更新任务清单'), 'write_todos': ('tool', '更新任务清单'),
}
CHECK = re.compile(r"(?:^|[\s'\"])(?:pytest|unittest|vitest|jest|go test|cargo test|(?:npm|pnpm|yarn|bun) (?:run )?(?:test|lint|check|build))(?:\s|$|['\"])")
SAFE_FILE = re.compile(r"[\w .()（）\[\]·+@-]{1,120}\.[a-zA-Z\d]{1,12}$")


def _obj(v):
    return v if isinstance(v, dict) else {}


def _file(params):
    value = params.get("Path") or params.get("path") or params.get("file_path")
    if isinstance(value, str):
        name = value.replace(chr(92), "/").rsplit("/", 1)[-1]
        if SAFE_FILE.fullmatch(name) and not name.startswith("."):
            return name[:84]
    return ""


def _seconds(v):
    if isinstance(v, (float, int)) and 0 <= v < 864000 and math.isfinite(v):
        return round(v, 3)
    return None


def _tool(name, params):
    if not isinstance(name, str):
        return None
    name = name.lower().removeprefix("mcp_agy-fast_fast_")
    name = {"websearch": "web_search", "webfetch": "web_fetch",
            "mcp__github__get_file_contents": "github.fetch_file"}.get(name, name)
    if name in ("run_shell_command", "run_command", "bash", "exec_command"):
        return _command(params.get("command") or params.get("cmd") or params.get("CommandLine"))
    if name == "github.fetch_file":
        return "read", "GitHub · " + (_file(params) or "仓库文件")
    if name not in TOOLS:
        return ("tool", "外部工具") if name else None
    kind, label = TOOLS[name]
    if kind in ("read", "edit"):
        label = _file(params) or label
    if name == "batch_search" and isinstance(params.get("queries"), list):
        n = len(params["queries"])
        if n:
            label += f" · {n} 个查询"
    return kind, label


def _command(command):
    """Show an operation category, never interpolate command arguments."""
    generic = ("run", "运行命令")
    if not isinstance(command, str):
        return generic
    try:
        words = shlex.split(command[:4096])
        if len(words) >= 3 and Path(words[0]).name in ("bash", "sh", "zsh") and words[1] in ("-lc", "-c"):
            command = words[2]
        # A terminal often sends one multi-line script. Preserve unquoted
        # newlines so a leading cd/date does not mask the operation after it.
        lexer = shlex.shlex(command[:4096], posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        words = [w.strip("\n") or ";" for w in lexer]
        while words and words[0] == ";":
            words.pop(0)
        # Skip shell setup without ever displaying the working directory or arguments.
        while words and words[0] in ("cd", "pwd", "set", "export", "date"):
            end = next((i for i, word in enumerate(words) if word in ("&&", ";")), None)
            if end is None or end == len(words) - 1:
                break
            words = words[end + 1:]
    except ValueError:
        return generic
    if not words:
        return generic
    op = Path(words[0]).name
    if op in ("ssh", "mosh"):
        return "remote", "执行远程命令"
    if CHECK.search(command[:2048]):
        return "check", "运行检查"
    if op == "date":
        return "check", "查看系统时间"
    if op in ("ls", "tree", "pwd"):
        return "read", "浏览目录"
    if op == "sed" and any(w.startswith("-i") for w in words[1:]):
        return "edit", "替换文件内容"
    if op in ("cat", "head", "tail", "less", "wc", "stat", "sed", "nl"):
        return "read", {"head": "查看文件开头", "tail": "查看文件末尾", "wc": "统计文件内容",
                        "stat": "查看文件属性", "sed": "处理文本片段"}.get(op, "查看文件内容")
    if op in ("rg", "grep", "find", "fd", "ag"):
        return "search", "查找文件或匹配内容"
    if op in ("ps", "pgrep", "top", "nvidia-smi", "df", "du"):
        return "check", "查看显卡占用" if op == "nvidia-smi" else "查看磁盘占用" if op in ("df", "du") else "查看进程"
    if op in ("python", "python3", "node"):
        return "run", "运行 Node.js 脚本" if op == "node" else "运行 Python 脚本"
    if op == "git":
        if len(words) > 1 and words[1] in ("status", "log", "show", "diff"):
            return "read", "Git · " + words[1]
        return "run", "执行 Git 操作"
    return generic


def _commentary(text):
    if not isinstance(text, str):
        return ""
    # A progress preview is plain text, not a command or Markdown renderer.
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]|[\u202a-\u202e\u2066-\u2069]", "", text[:2048])
    text = re.sub(r"\x60{3}[\s\S]*?(?:\x60{3}|$)|\x60[^\x60]*\x60", "…", text)
    text = re.sub(r"(?i)(?:https?://|(?:/|~/)[\w.-]+/|sk-|bearer\s+|(?:token|password|api[_-]?key|密钥|密码)\s*[:=：]\s*)\S+", "…", text)
    text = " ".join(text.split())
    return text[:511] + "…" if len(text) > 512 else text


def _event(obj):
    event = obj.get("event") or obj.get("type")
    if event == "step_update":
        step = _obj(obj.get("step_update", obj))
        if step.get("step_type") != "tool":
            return
        info = _obj(step.get("tool_info"))
        tag = _tool(step.get("tool_name") or info.get("name"), _obj(info.get("parameters")))
        status = step.get("state")
        phase = ("error" if info.get("error") or status in ("ERROR", "FAILED", "CANCELLED")
                 else "done" if status in ("DONE", "COMPLETED") else "active")
        return step.get("step_index"), tag, phase, _seconds(step.get("duration_seconds"))
    if event not in ("item.started", "item.updated", "item.completed"):
        return
    item = _obj(obj.get("item"))
    kind = item.get("type")
    if kind == "agent_message" and item.get("phase") == "commentary" and event == "item.completed":
        summary = _commentary(item.get("text"))
        if not summary:
            return
        tag = "progress", summary
    elif kind == "command_execution":
        tag = _command(item.get("command"))
    elif kind == "collab_tool_call":
        tag = "tool", {"spawn_agent": "启动子代理", "wait": "等待子代理", "send_input": "发送子任务",
                       "close_agent": "结束子代理"}.get(str(item.get("tool")), "协调子任务")
    elif kind == "file_change":
        files = item.get("changes")
        if not isinstance(files, list) or not files:
            tag = "edit", "变更文件"
        else:
            tag = "edit", (_file(_obj(files[0])) or "变更文件") if len(files) == 1 else f"{len(files)} 个文件"
    elif kind == "mcp_tool_call":
        tag = _tool(item.get("tool"), _obj(item.get("arguments")))
    elif kind == "web_search":
        tag = "search", {"open_page": "打开网页", "find_in_page": "在网页中查找"}.get(
            str(_obj(item.get("action")).get("type")), "搜索网络")
    else:
        return
    phase = ("error" if item.get("error") or item.get("status") in ("failed", "declined", "cancelled")
             or item.get("exit_code") not in (0, None) else "done" if event == "item.completed" else "active")
    return item.get("id"), tag, phase, _seconds(item.get("duration_seconds"))


class Activity:
    def __init__(self, attempt: Path):
        self.file = attempt / "stdout.log"
        self.offset = self.count = 0
        self.rows = {}
        self.seconds = None
        self.partial = False

    def acp_tool(self, update):
        # An ACP update may only contain the ID and the new status.
        key = update.get("toolCallId")
        if not isinstance(key, str):
            return
        phase = {"completed": "done", "failed": "error", "cancelled": "error"}.get(update.get("status"), "active")
        if key in self.rows:
            self.rows[key]["phase"] = phase
        else:
            self._record(key, _tool(update.get("name"), _obj(update.get("rawInput") or update.get("args"))), phase, None)

    def _stream_tool(self, event):
        # Gemini emits tool events directly. Claude nests them in message
        # blocks. Only correlate tool IDs, never copy free text or results.
        if event.get("type") == "tool_use":
            key = event.get("tool_id") or event.get("id")
            name = event.get("tool_name") or event.get("name")
            if name == "StructuredOutput":
                return
            tag = _tool(name, _obj(event.get("parameters") or event.get("input")))
            self._record(key, tag, "active", None)
        elif event.get("type") == "tool_result":
            key = event.get("tool_id") or event.get("tool_use_id")
            if isinstance(key, str) and key in self.rows:
                failed = event.get("is_error") or event.get("error") or event.get("status") == "error"
                self.rows[key]["phase"] = "error" if failed else "done"

    def _add(self, obj):
        if not isinstance(obj, dict):
            return
        if obj.get("type") in ("assistant", "user"):
            blocks = _obj(obj.get("message")).get("content")
            if isinstance(blocks, list):
                for block in blocks:
                    self._stream_tool(_obj(block))
            return
        if obj.get("type") in ("tool_use", "tool_result"):
            self._stream_tool(obj)
            return
        if obj.get("event") == "result":
            self.seconds = _seconds(_obj(obj.get("result")).get("duration_seconds"))
            return
        event = _event(obj)
        if event:
            self._record(*event, shell=_obj(obj.get("item")).get("type") == "command_execution")

    def _record(self, key, tag, phase, duration, shell=False):
        if not tag:
            return
        if not isinstance(key, (str, int)):
            key = ("missing", self.count)
        if key not in self.rows:
            self.count += 1
        self.rows[key] = {"kind": tag[0], "label": tag[1], "phase": phase, "seconds": duration}
        if shell:
            self.rows[key]["shell"] = True
        if len(self.rows) > LIMIT:
            self.rows.pop(next(iter(self.rows)))

    def poll(self, finished=False):
        """Incremental reads. An incomplete final NDJSON line stays pending."""
        try:
            st = self.file.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_size <= self.offset:
                return
            if self.file.resolve() != self.file.absolute():
                return
            with self.file.open('rb') as stream:
                if st.st_size - self.offset > MAX_BYTES:
                    self.partial = True
                    stream.seek(st.st_size - MAX_BYTES - 1)
                    stream.readline(MAX_BYTES + 1)
                    self.offset = stream.tell()
                else:
                    stream.seek(self.offset)
                buf = stream.read(MAX_BYTES)
            for line in buf.splitlines(keepends=True):
                if not finished and not line.endswith(b'\n'):
                    break
                self.offset += len(line)
                try:
                    self._add(json.loads(line))
                except (ValueError, RecursionError, OverflowError):
                    continue
        except OSError:
            return

    def public(self, finished=False):
        rows = [dict(row) for row in self.rows.values()]
        if finished:
            for row in rows:
                if row['phase'] == 'active':
                    row['phase'] = 'unknown'
        return dict(rows=rows, count=self.count, seconds=self.seconds, partial=self.partial)

    def snapshot(self, finished=False):
        self.poll(finished=finished)
        return self.public(finished=finished)


def saved_activity(attempt: Path):
    return Activity(attempt).snapshot(finished=True)


def display_messages(folder: Path, messages: list) -> list:
    """Recover old generic Codex labels for display only, without changing state/version.

    Legacy turns have no attempt ID. Require a unique answer and matching
    event sequence. Skip large histories rather than delay opening a chat.
    """
    def generic(row):
        return (row.get("kind") == "tool" and row.get("label") == "调用工具"
                or row.get("kind") == "run" and row.get("label") == "运行命令" and not row.get("shell"))

    wanted = {m["text"] for m in messages if str(m.get("route", "")).startswith("codex:")
              and any(generic(row) for row in (m.get("activity") or {}).get("rows", []))}
    if not wanted:
        return messages
    matches = {}
    try:
        for i, path in enumerate(folder.glob("*/answer.json")):
            if i >= 64:
                return messages
            if not re.fullmatch("[0-9a-f]{32}", path.parent.name) or path.resolve() != path:
                continue
            if not path.is_file() or path.stat().st_size > 128 * 1024:
                continue
            text = _obj(json.loads(path.read_bytes())).get("summary")
            if isinstance(text, str) and text.strip() in wanted:
                key = text.strip()
                matches[key] = path.parent if key not in matches else None
    except (ValueError, OSError, RuntimeError):
        return messages
    result = list(messages)
    for i, message in enumerate(messages):
        attempt = matches.get(message["text"])
        if not attempt or sum(m["text"] == message["text"] for m in messages) != 1:
            continue
        old = message["activity"]["rows"]
        fresh = saved_activity(attempt)["rows"]
        if len(old) == len(fresh) and all(a == b or (generic(a) and b["kind"] != "progress" and a.get("phase") == b["phase"])
                                          for a, b in zip(old, fresh)):
            result[i] = dict(message, activity=dict(message["activity"], rows=fresh))
    return result
