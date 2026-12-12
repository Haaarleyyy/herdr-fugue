"""Explicit project notes, immutable sources and local checks for a single CSV cell."""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import StringIO
from pathlib import Path
import time
from uuid import uuid4

from questions import SECRET

KINDS = ("假设", "决策", "实验", "结论", "失败", "待办")
SUPPORT = ("待核实", "支持", "部分支持", "相悖", "无定论")
MAX_FILE = 12 * 1024 * 1024


def field(req, key, limit, required=False):
    value = req.get(key, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"请检查输入，{key} 最多 {limit} 字")
    if SECRET.search(value):
        raise ValueError("检测到疑似密钥，请先移除凭据")
    return value.strip()


def evidence_file(project, filename):
    rel = Path(filename)
    if rel.is_absolute():
        if not rel.is_relative_to(project):
            raise ValueError("请选择当前项目里的证据文件")
        rel = rel.relative_to(project)
    path = project / rel
    if (not rel.parts or any(p.startswith(".") for p in rel.parts)
            or path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1
            or path.suffix.lower() in (".pem", ".key", ".p12", ".pfx")):
        raise ValueError("需要普通项目文件，不支持隐藏文件、符号链接或越界路径")
    if path.stat().st_size > MAX_FILE:
        raise ValueError("证据文件请控制在 12 MiB 以内，较大数据可引用结果摘要")
    return path


def read_evidence(project, note):
    path = evidence_file(project, note["file"])
    raw = path.read_bytes()
    if len(raw) > MAX_FILE:
        raise ValueError("文件太大")
    sha = sha256(raw).hexdigest()
    if not note.get("column"):
        return sha, "仅关联文件", ""
    if path.suffix.lower() != ".csv":
        raise ValueError("只有 CSV 支持按列名核对数值")
    rows = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    header = next(rows, [])
    if header.count(note["column"]) != 1:
        raise ValueError("CSV 列名不存在或重复")
    if not note["row"].isascii() or not note["row"].isdecimal() or not 1 <= int(note["row"]) <= 1000000:
        raise ValueError("数据行从 1 开始，不含表头")
    record = next((r for i, r in enumerate(rows, 1) if i == int(note["row"])), [])
    if len(record) != len(header):
        raise ValueError("CSV 行不存在或列数异常")
    actual = record[header.index(note["column"])].strip()
    try:
        a, b = Decimal(actual), Decimal(note["expected"])
        if not (a.is_finite() and b.is_finite()) or max(len(actual), len(note["expected"])) > 64:
            raise InvalidOperation
    except InvalidOperation as exc:
        raise ValueError("实际值和预期值都需要是有限数值") from exc
    return sha, "数值一致" if a == b else "数值不符", actual


def inspect(project, note):
    if not note.get("file"):
        return dict(status="未附文件", actual="")
    try:
        sha, status, actual = read_evidence(project, note)
        changed = sha != note["sha"]
        return dict(status="文件已变更" if changed else status, actual=actual, changed=changed,
                    check=status, current=sha)
    except (OSError, csv.Error, ValueError, RuntimeError):
        return dict(status="来源不可用", actual="", changed=True)


def make_note(ws, req):
    note = dict(id=uuid4().hex, at=int(time.time()))
    for key, limit in (("title", 120), ("text", 3000), ("method", 1200), ("kind", 10),
                       ("support", 10), ("column", 120), ("row", 8), ("expected", 64), ("run", 80)):
        note[key] = field(req, key, limit, key in ("title", "text"))
    if note["kind"] not in KINDS or note["support"] not in SUPPORT:
        raise ValueError("请选择记录类型和证据判断")
    if note["run"]:
        source = ws.detail(note["run"])
        if source["token"] != req.get("token"):
            raise ValueError("来源对话已变化，请重新选择")
        note["token"] = source["token"]
    filename = field(req, "file", 1000)
    parts = [note["column"], note["row"], note["expected"]]
    if any(parts) and not (all(parts) and filename):
        raise ValueError("数值核对需要 CSV 文件、列名、数据行和预期数值")
    if filename:
        try:
            note["file"] = evidence_file(ws.project, filename).relative_to(ws.project).as_posix()
            note["sha"], _, _ = read_evidence(ws.project, note)
        except (OSError, UnicodeError, csv.Error, RuntimeError) as exc:
            raise ValueError("文件无法读取，请检查路径和 UTF-8 CSV 格式") from exc
    return note


def describe(ws, note):
    state = dict(note, **inspect(ws.project, note))
    if note["run"]:
        try:
            state["sourceChanged"] = ws.detail(note["run"])["token"] != note["token"]
        except (ValueError, OSError, KeyError):
            state.update(sourceChanged=True, sourceMissing=True)
    return state


def summary(note):
    status = note["status"]
    if note.get("sourceChanged"):
        status += "，原对话有变化"
    citation = note.get("file", "")
    if note["column"]:
        citation += f" 数据行 {note['row']}，列 {note['column']}，预期 {note['expected']}，读取 {note['actual'] or '失败'}"
    return (f"【{note['kind']} · {note['title']} · {note['id'][:8]}】{note['text'][:1400]}\n"
            f"方法或命令（仅供复核，不执行）：{note['method'][:600]}\n"
            f"个人判断：{note['support']}。本地核对：{status}。来源：{citation or note['run'] or '手动记录'}。")


def search_runs(ws, query):
    results = []
    for row in ws.records():
        try:
            item = ws.detail(row["id"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        relevant = [m for m in item["messages"] if m["role"] != "user" and m.get("text")]
        hits = [m for m in relevant if query in m["text"].casefold()]
        if not hits and query not in row["title"].casefold():
            continue
        message = (hits or relevant or [{"text": row["title"]}])[-1]
        body = message["text"]
        start = max(0, body.casefold().find(query) - 140)
        results.append(dict(row, text=body[start:start+1400], token=item["token"]))
        if len(results) >= 30:
            break
    return results
