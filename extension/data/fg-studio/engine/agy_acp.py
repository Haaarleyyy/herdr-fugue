"""One interactive AGY turn. The client only handles one-shot tool decisions.

No filesystem or terminal capabilities are advertised. The agent executes its
own tools. Never forward private reasoning, raw output or arbitrary RPCs.
"""
from __future__ import annotations

import json
import os
import re
import select
import subprocess
import time
import unicodedata

import questions


class DeniedWithoutReply(RuntimeError):
    """The agent ended its turn immediately after a rejected permission."""


def permission_preview(tool, writable):
    """Only offer approval when the actual inputs can be reviewed in full."""
    name = tool.get("name")
    args = tool.get("rawInput", tool.get("args"))
    titles = {"read_file": "读取文件", "list_dir": "浏览目录", "run_command": "执行命令",
              "edit_file": "修改文件", "write_file": "写入文件"}
    if (not isinstance(name, str) or not re.fullmatch(r"[\w.-]{1,100}", name)
            or not isinstance(args, dict) or not args or tool.get("args", args) != args):
        return {"title": "调用工具", "reason": "无法完整核对工具参数"}
    read_only = name in ("read_file", "list_dir") and tool.get("kind") in ("read", "search")
    title = titles.get(name, "调用 " + name)
    text = json.dumps(args, ensure_ascii=False, indent=2)
    if (len(text) > 4000 or questions.SECRET.search(text.replace('"', ''))
            or re.search(r"(?i)\b(?:bearer|authorization|password|api[_. -]?key)\b|"
                         r"(?:token|secret|passwd|密钥|口令)\s*[:=]", text.replace('"', ''))
            or any(unicodedata.category(c) in ("Cf", "Cs") for c in text)):
        return {"title": title, "reason": "参数过长或可能含有敏感信息，无法安全展示"}
    if read_only and set(args) == {"Path"} and isinstance(args["Path"], str) and args["Path"].isprintable():
        text = args["Path"]
    preview = dict(title=title, detail=text)
    if not writable and not read_only:
        preview["reason"] = "只读问答不批准此类操作"
    return preview


class Client:
    def __init__(self, proc, tick, decide, activity, writable):
        self.proc, self.tick, self.decide = proc, tick, decide
        self.activity, self.writable = activity, writable
        self.session = None
        self.sequence = 0
        self.buffer = bytearray()
        self.chunks = []
        self.denied = False

    def send(self, **fields):
        raw = memoryview((json.dumps(dict(jsonrpc="2.0", **fields), ensure_ascii=False)+"\n").encode())
        while raw:
            self.tick()
            if select.select([], [self.proc.stdin], [], .12)[1]:
                raw = raw[os.write(self.proc.stdin.fileno(), raw[:4096]):]

    def receive(self, deadline):
        while b"\n" not in self.buffer:
            self.tick()
            if deadline and time.monotonic() > deadline:
                raise RuntimeError("AGY 交互连接超时，请检查客户端登录状态。")
            if select.select([self.proc.stdout], [], [], .12)[0]:
                data = os.read(self.proc.stdout.fileno(), 65536)
                if not data:
                    raise RuntimeError("AGY 交互连接已关闭，请检查 agy acp 是否可用。")
                self.buffer.extend(data)
                if len(self.buffer) > 16*1024*1024:
                    raise RuntimeError("AGY 交互事件过大，已停止接收。")
        line, _, self.buffer = self.buffer.partition(b"\n")
        return json.loads(line)

    def permission(self, params):
        tool = params.get("toolCall") or {}
        choices = {o["kind"]: o["optionId"] for o in params.get("options", [])
                   if o.get("kind") in ("allow_once", "reject_once") and o.get("optionId")}
        preview = permission_preview(tool, self.writable)
        if "allow_once" not in choices:
            preview["reason"] = "AGY 未提供单次授权选项"
        allowed = self.decide(preview, self.proc) and not preview.get("reason")
        self.denied |= not allowed
        choice = choices.get("allow_once" if allowed else "reject_once")
        return dict(outcome="selected", optionId=choice) if choice else dict(outcome="cancelled")

    def call(self, method, **params):
        self.sequence += 1
        prompting = method == "session/prompt"
        deadline = None if prompting else time.monotonic()+45
        self.send(id=self.sequence, method=method, params=params)
        while True:
            self.tick()
            msg = self.receive(deadline)
            if "method" not in msg:
                if msg.get("id") != self.sequence:
                    continue
                if msg.get("error"):
                    raise RuntimeError(f"AGY {method} 失败，{str(msg['error'].get('message', ''))[:260]}")
                return msg["result"]
            data = msg.get("params", {})
            current = prompting and data.get("sessionId") == self.session
            if "id" in msg:
                if current and msg["method"] == "session/request_permission":
                    self.send(id=msg["id"], result={"outcome": self.permission(data)})
                else:
                    self.send(id=msg["id"], error={"code": -32601, "message": "Unsupported request"})
            elif current and msg["method"] == "session/update":
                update = data.get("update", {})
                kind = update.get("sessionUpdate")
                if kind in ("tool_call", "tool_call_update"):
                    self.activity(update)
                    self.chunks.clear()  # Discard pre-tool commentary, keep the final reply.
                elif kind == "agent_message_chunk" and update.get("content", {}).get("type") == "text":
                    self.chunks.append(update["content"]["text"])

    def turn(self, project, model, effort, prompt, attempt):
        self.call("initialize", protocolVersion=1, clientCapabilities={})
        session = self.call("session/new", cwd=str(project), mcpServers=[])
        self.session = session["sessionId"]
        mode = "accept-edits" if self.writable else "plan"
        models = session.get("models", {})
        if model != "default":
            if model not in {m["modelId"] for m in models.get("availableModels", [])}:
                raise RuntimeError(f"AGY 交互模式没有列出 {model}，请重新选择模型。")
            self.call("session/set_model", sessionId=self.session, modelId=model)
        if effort:
            self.call("session/set_config_option", sessionId=self.session, configId="thought_level", value=effort)
        self.call("session/set_mode", sessionId=self.session, modeId=mode)
        (attempt/"acp.json").write_text(json.dumps(dict(
            model=models.get("currentModelId") if model == "default" else model, effort=effort, mode=mode)))
        result = self.call("session/prompt", sessionId=self.session, prompt=[dict(type="text", text=prompt)])
        reply = "".join(self.chunks).strip()
        if result.get("stopReason") != "end_turn":
            raise RuntimeError("AGY 提前结束了本轮，已保留对话。")
        if not reply and self.denied:
            raise DeniedWithoutReply("本次操作未获授权，AGY 未返回答复。可以继续提问。")
        return reply


def run(project, attempt, model, effort, prompt, writable, tick, decide, activity):
    with (attempt/"stderr.log").open("wb") as err, subprocess.Popen(
        ["agy", "acp"], cwd=project, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=err, bufsize=0,
    ) as proc:
        try:
            return Client(proc, tick, decide, activity, writable).turn(project, model, effort, prompt, attempt)
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()
