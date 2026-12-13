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
    'run_checks': ('check', '运行检查'), 'run_command': ('run', '运行命令'),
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
    if name not in TOOLS:
        return ("tool", "调用工具") if name else None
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
            words = shlex.split(words[2])
    except ValueError:
        return generic
    if not words:
        return generic
    op = Path(words[0]).name
    if op in ("ssh", "mosh"):
        return "remote", "执行远程命令"
    if CHECK.search(command[:2048]):
        return "check", "运行检查"
    if op in ("ls", "tree", "pwd"):
        return "read", "浏览目录"
    if op in ("cat", "head", "tail", "less", "wc", "stat"):
        return "read", "查看文件内容" if op != "tail" else "查看文件末尾"
    if op in ("rg", "grep", "find", "fd", "ag"):
        return "search", "查找文件或匹配内容"
    if op in ("ps", "pgrep", "top", "nvidia-smi", "df", "du"):
        return "check", "检查进程或资源占用"
    if op in ("python", "python3", "node"):
        return "run", "运行脚本"
    if op == "git":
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
    return text[:159] + "…" if len(text) > 160 else text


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
        tag = "tool", "协调子任务"
    elif kind == "file_change":
        files = item.get("changes")
        if not isinstance(files, list) or not files:
            tag = "edit", "变更文件"
        else:
            tag = "edit", (_file(_obj(files[0])) or "变更文件") if len(files) == 1 else f"{len(files)} 个文件"
    elif kind == "mcp_tool_call":
        tag = _tool(item.get("tool"), _obj(item.get("arguments")))
    elif kind == "web_search":
        tag = "search", "搜索网络"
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

    def _add(self, obj):
        if not isinstance(obj, dict):
            return
        if obj.get("event") == "result":
            self.seconds = _seconds(_obj(obj.get("result")).get("duration_seconds"))
            return
        event = _event(obj)
        if not event:
            return
        key, tag, phase, duration = event
        if not tag:
            return
        if not isinstance(key, (str, int)):
            key = ("missing", self.count)
        if key not in self.rows:
            self.count += 1
        self.rows[key] = {"kind": tag[0], "label": tag[1], "phase": phase, "seconds": duration}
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


def saved_activity(attempt: Path):
    activity = Activity(attempt)
    activity.poll(finished=True)
    return activity.public(finished=True)
