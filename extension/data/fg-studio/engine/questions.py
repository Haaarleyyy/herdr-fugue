"""Durable questions. Only a response to the current question may resume it."""
from __future__ import annotations

import re
from uuid import uuid4

QUESTIONS = ("needs_input", "confirm_action")
RESPONSES = ("answer", "allow_once", "decline", "end_input")
RULES = """如实施、验证或审核确实依赖用户决定、缺少外部信息，请先完成与该信息无关的安全工作，
再立即返回 needs_input。不要猜测环境、服务器、账号或替用户做重要取舍，不要在终端等待输入。
例如要求部署却不知道目标时，先问部署到哪台服务器或哪个托管平台。需要地址时只问主机别名、
域名或地址等非机密信息。不要索要密码、私钥、验证码或令牌，让用户在本机配置凭据。
每轮只问一个明确的问题。选项必须简短、中立、互斥；可以没有选项。已有明确答复时不要重复提问。
返回 JSON，包含 status、summary、question、options。提问时 summary 简述已完成的步骤和剩余工作，
question 是完整问题，options 是 0 至 4 个字符串。正常完成时 question 为空字符串，options 为空数组。"""
WRITE_RULES = """
生产环境发布、删除用户数据、覆盖重要配置前，必须先返回 confirm_action，说明本次具体操作、
目标与影响；options 留空，等待用户明确批准。方案通过、自动实施、提供地址和一般问答均不构成授权。
只有调度器在本轮末尾给出的单次授权有效。先核对磁盘和实际执行状态，避免重复执行。
用户拒绝后跳过该操作，保留现有工作并报告未执行项，不能换一种方式绕过拒绝。"""
SECRET = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|(?:sk-(?:proj-)?|ghp_|github_pat_)[\w-]{18,}|"
                    r"(?:https?|ssh)://[^/\s@]+:[^/\s@]+@|(?:password|api[_ -]?key|access[_ -]?token|密码|私钥)\s*[:=：]\s*\S+",re.I)


def check_answer(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请先选择选项或填写回答")
    if len(text) > 6000:
        raise ValueError("请将本次回答缩短至 6000 字以内")
    if SECRET.search(text):
        raise ValueError("回答中可能含有凭据。请在本机配置凭据，只提供非敏感信息或配置名称。")
    return text.strip()


def fields(result):
    text = result.get("question")
    if not isinstance(text, str) or not text.strip():
        text = result.get("summary")
    if not isinstance(text, str) or not text.strip() or len(text) > 2400:
        raise ValueError("模型没有返回清晰的问题，请重试当前阶段")
    choices = []
    items = result.get("options", [])
    if result["status"] == "needs_input" and isinstance(items, list):
        for item in items:
            if isinstance(item, str) and 0 < len(item.strip()) <= 100:
                option = " ".join(item.split())
                if option not in choices:
                    choices.append(option)
            if len(choices) == 4:
                break
    return dict(question=text.strip(), options=choices)


def pending(result, role, route):
    return dict(id=uuid4().hex, role=role, route=route, kind=result["status"], **fields(result))


def resolve(state, req):
    q = state.get("pending_question")
    if (state.get("next") != "input" or not q or not q.get("id")
            or req.get("questionId") != q["id"] or q.get("kind") not in QUESTIONS):
        raise ValueError("问题已更新，请重新载入后回答")
    action = req["action"]
    if action == "end_input":
        return "已结束任务，保留已完成的修改。"
    if q["kind"] == "confirm_action":
        if action == "allow_once":
            return "仅批准本次所列操作。"
        if action == "decline":
            return "不执行本次操作，跳过该步骤并说明剩余工作。"
        raise ValueError("请明确选择是否批准本次操作")
    if action != "answer":
        raise ValueError("请回答当前问题")
    return check_answer(req.get("text"))


def permit(question, action):
    if action == "allow_once":
        return "\n本轮调度器单次授权，仅限以下具体操作，目标或内容有变化必须重新确认：\n" + question["question"]
    return ""


def dialogue(state):
    parts = []
    for item in state["history"]:
        if item.get("answer"):
            parts.append("问题：" + item["question"]["question"] + "\n用户回答：" + item["answer"])
        if item.get("supplement"):
            parts.append("用户补充：" + item["supplement"])
    if not parts:
        return ""
    return "\n此前问答（仅供参考，已过期的批准不再有效，遵守用户拒绝与最新范围）：\n" + "\n".join(parts)[-30000:] + "\n"


def terminal_reply(q):
    print("\n" + q["question"])
    for index, value in enumerate(q["options"], 1):
        print(f"  {index}. {value}")
    confirm = q["kind"] == "confirm_action"
    prompt = "输入「批准本次」或「拒绝」" if confirm else "选择编号或直接回答，请勿输入凭据"
    try:
        text = input(prompt + "，留空稍后继续 › ").strip()
    except EOFError:
        return None
    if not text:
        return None
    if confirm:
        action = {"批准本次": "allow_once", "拒绝": "decline"}.get(text)
        if not action:
            return None
    else:
        action = "answer"
        if text.isdecimal() and len(text) == 1 and 1 <= int(text) <= len(q["options"]):
            text = q["options"][int(text)-1]
    return dict(action=action, questionId=q["id"], text=text)
