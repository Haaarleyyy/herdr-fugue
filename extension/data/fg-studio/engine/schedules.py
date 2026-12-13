"""Local schedules. Bind a new turn to a chat, never to an old permission or reply token."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import re
import time
from uuid import uuid4

from aris_bridge import FileLock, read, write
import timer_agent


def chat_intent(text):
    """Limit provider suggestions to scheduling cues in the current message."""
    # Attachment names, pasted code and quoted examples aren't instructions.
    text = text.partition("\n\n参考本机文件：")[0]
    text = re.sub(r'```[\s\S]*?```|`[^`]*`|「[^」]*」|“[^”]*”|"[^"]*"|^>.*$', "", text, flags=re.M).strip()
    topic = re.search(r"定时|计划任务|巡检|\b(?:re)?schedul(?:e|ed|ing)\b", text, re.I)
    inspect = "inspect" if topic else "chat"
    if re.search(r"为什么|为啥|怎么|如何|是否需要|有必要|什么意思|解释|哪些定时|"
                 r"(?:别|不要|不用|无需|不需要).{0,8}(?:定时|巡检|提醒|每)|[吗么呢][？?。！!]*$|"
                 r"^(?:why|what|how|do not|don['’]t)\b", text, re.I):
        return inspect
    if (re.search(r"(?:已有|已经有|已经设置|原来有).{0,12}(?:定时|巡检|每小时)", text)
            and not re.search(r"改|删|暂停|取消|恢复|停止", text)):
        return inspect
    if topic and re.search(r"新建|添加|增加|创建|加个|加一|设置|设个|设一|开(?:启|个|一|定时)|安排|"
                           r"取消|暂停|停止|停掉|恢复|关闭|删|修改|调整|改成|改为|换成|"
                           r"定时(?:帮我|检查|查看|提醒)|\b(?:reschedule|cancel|pause|resume)\b|^(?:please )?schedule\b", text, re.I):
        return "proposal"
    # A completion condition alone (e.g. “全部实验结束再给我总结”) has
    # neither a cadence nor a clock time. Never inherit one from a prior turn.
    period = r"[\d零一二两三四五六七八九十半]{1,6}\s*个?\s*(?:小时|分钟|天|周)"
    cadence = rf"每\s*(?:隔\s*)?(?:个?\s*(?:小时|分钟|工作日|周|月|日|天)|{period})|{period}.{{0,10}}(?:一次|一回|一遍)"
    clock = rf"{period}(?:后|以后|之后)|(?:今天|明天|后天|早上|上午|中午|下午|晚上|凌晨).{{0,6}}(?:点|\d[:：]\d\d)"
    if (re.search(cadence, text)
            or (re.search(clock, text) and re.search(r"提醒|帮我|记得|检查|查看|汇报|通知|发给我", text))
            or re.search(r"\b(?:every\s+(?:\d+\s+)?(?:minutes?|hours?|days?|weeks?)|hourly|daily|weekly)\b", text, re.I)):
        return "proposal"
    return inspect


def next_time(rule, now, previous=None):
    """Use local civil time for calendar jobs and elapsed minutes for intervals."""
    if not isinstance(rule, dict):
        raise ValueError("请选择执行频率")
    kind = rule.get("kind")
    if kind == "interval":
        minutes = rule.get("minutes")
        if type(minutes) is not int or not 1 <= minutes <= 43200:
            raise ValueError("请输入 1 至 43200 之间的整数分钟数")
        step = minutes * 60
        anchor = previous if previous is not None else now
        return anchor + ((now - anchor) // step + 1) * step
    if kind not in ("once", "daily", "weekly", "weekdays"):
        raise ValueError("请选择执行频率")
    value = rule.get("time")
    if not isinstance(value, str) or not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", value):
        raise ValueError("请用 24 小时制填写时间，例如 08:30")
    hour, minute = map(int, value.split(":"))
    if kind == "once":
        if previous is not None:
            return None
        try:
            at = datetime.strptime(rule["date"], "%Y-%m-%d").replace(hour=hour, minute=minute)
            stamp = int(at.timestamp())
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            raise ValueError("请填写有效日期，例如 2026-12-25") from None
        if stamp <= now or datetime.fromtimestamp(stamp) != at:
            raise ValueError("请指定未来的有效日期和时间")
        return stamp
    day = rule.get("day")
    if kind == "weekly" and (type(day) is not int or not 0 <= day <= 6):
        raise ValueError("请选择星期几")
    today = datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    for offset in range(9):
        at = today + timedelta(days=offset)
        if kind == "weekdays" and at.weekday() >= 5 or kind == "weekly" and at.weekday() != day:
            continue
        stamp = int(at.timestamp())
        if stamp > now:
            return stamp
    raise ValueError("无法计算下次执行时间")


def _file(store, name):
    path = store / name
    if path.resolve() != path:
        raise ValueError("定时任务目录异常")
    return path


def _rows(path):
    rows = read(path, [])
    if not isinstance(rows, list) or not all(
        isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("project"), str)
        and isinstance(r.get("history"), list) and isinstance(r.get("task"), dict)
        and (r.get("next") is None or type(r["next"]) is int)
        and ("until" not in r or type(r["until"]) is int)
        for r in rows
    ):
        raise ValueError("定时任务记录损坏，已保留原文件")
    return rows


def _identity(project):
    info = project.stat()
    return [info.st_ino, getattr(info, "st_birthtime", None)]


def _validate(ws, task, allow_write, *, thread=None, preview=True):
    # Never replay an answer, a one-time permission, a resume or a control command.
    fields = {"action", "mode", "route", "routes", "config", "gate", "text", "refs",
              "parallel", "delegates", "rounds"}
    if not isinstance(task, dict) or not set(task) <= fields or task.get("action") not in ("start", "parallel"):
        raise ValueError("只能定时发起新任务")
    mode = task.get("mode")
    if mode not in ("ask", "edit", "team", "orchestra") or not isinstance(task.get("text"), str) or not task["text"].strip():
        raise ValueError("请选择模式并填写任务内容")
    if (task["action"] == "parallel") != ("parallel" in task) or ("parallel" in task and "delegates" in task):
        raise ValueError("请检查并行问答配置")
    if mode == "orchestra" and not task.get("config"):
        raise ValueError("请确认深度编排的工位配置")
    if mode in ("team", "orchestra") and type(task.get("gate")) is not bool:
        raise ValueError("请选择是否先确认方案")
    if mode == "edit" or mode in ("team", "orchestra") and not task["gate"]:
        if allow_write is not True:
            raise ValueError("请明确允许定时任务自动修改项目，或切换到只读问答或先确认方案")
    if thread is not None:
        if (not isinstance(thread, str) or not thread.startswith("chat-") or mode not in ("ask", "edit")
                or task["action"] != "start" or set(task) != {"action", "mode", "route", "text"}):
            raise ValueError("只能在普通单模型对话中定时追问")
        if preview:
            ws.preflight(task)
            state = ws.scheduled_chat(thread, ws.jobs())
            if state is None:
                raise ValueError("对话还在运行或等待处理，请完成后再启用")
            return len(state["messages"])
        return
    # launch() performs the same preflight and builds the initial state under
    # the project lock. A preview must do both without creating a conversation.
    if not preview:
        return
    if task["action"] == "parallel":
        requests = ws.parallel_requests(task)
    else:
        ws.preflight(task)
        requests = [task]
    jobs = ws.jobs()
    for req in requests:
        ws.initial(req, jobs)  # Validate references and model configuration without launching.


def _status(ws, event, jobs, hidden):
    links = []
    for run in event["runs"]:
        job = jobs.get(run, {})
        if run in hidden:
            links.append(dict(stage="hidden"))
            continue
        # Several occurrences can share one conversation. Its latest job
        # must not overwrite earlier outcomes in the schedule history.
        if event.get("key") and event["key"] != job.get("key"):
            links.append(dict(id=run, **event.get("outcome", {"stage": "missing"})))
            continue
        if job.get("busy"):
            stage = "queued" if job.get("queued") else "running"
        else:
            try:
                stage = read(ws.state_file(run), {})["next"]
            except (KeyError, ValueError, TypeError, OSError):
                stage = "missing"
        links.append(dict(id=run, stage=stage, error=job.get("error", "")[:300]))
    return dict(event, runs=links)


def finish(ws, job, stage):
    """Snapshot the outcome before a later turn replaces this chat's job."""
    store = ws.data.parent
    path = _file(store, "schedules.json")
    with FileLock(_file(store, "schedules.lock")):
        rows = _rows(path)
        for row in rows:
            if row["id"] == job["schedule"] and row.get("thread") == job["run"]:
                for event in row["history"]:
                    if event.get("key") == job["key"]:
                        event["outcome"] = dict(stage=stage, error=job.get("error", "")[:300])
                        if row.get("stopOnCompletion") and job.get("scheduleComplete") and not job.get("error"):
                            row.update(state="finished", next=None)
                        write(path, rows)
                        return


def chat_plans(ws, run):
    """Only expose this project's bound plans, without run logs or write consent."""
    if not run.startswith("chat-"):
        return []
    try:
        rows = _rows(_file(ws.data.parent, "schedules.json"))
        return [{k: r[k] for k in ("id", "name", "rule", "state", "next", "thread", "task",
                                   "until", "stopOnCompletion") if k in r}
                for r in rows if r["project"] == str(ws.project) and r.get("thread") == run
                and r["state"] != "finished"]
    except (OSError, ValueError, KeyError):
        # The scheduler page reports damaged files. Keep the chat usable.
        return []


def _blocked(ws, row):
    if "thread" in row:
        return ws.scheduled_chat(row["thread"], ws.jobs()) is None
    if not row["history"]:
        return False
    jobs = {j["run"]: j for j in ws.jobs() if j.get("run")}
    links = _status(ws, row["history"][0], jobs, ws.hidden())["runs"]
    return any(link["stage"] in ("running", "queued", "input", "paused", "confirm") for link in links)


def _advance(row, now):
    due = next_time(row["rule"], now, row["next"])
    if due is None or ("until" in row and due >= row["until"]):
        row.update(state="finished", next=None)
    else:
        row.update(state="active", next=due)


def _submit(path, rows, row, ws, now, manual=False):
    """Claim this occurrence durably before spawning. Never replay after a crash."""
    due = row["next"]
    once = row["rule"]["kind"] == "once"
    if not manual or once or due is not None and due <= now:
        _advance(row, now)
    event = dict(at=now, runs=[], error="上次调度被中断，请检查对话记录", manual=manual)
    row["history"] = [event, *row["history"][:19]]
    row.pop("skipped", None)
    write(path, rows)
    try:
        task = deepcopy(row["task"])
        _validate(ws, task, row.get("allowWrite"), thread=row.get("thread"), preview=False)
        if "thread" in row:
            task.update(action="reply", id=row["thread"], anchor=row["anchor"],
                        stopOnCompletion=row.get("stopOnCompletion", False))
        task["draft"] = row["id"]
        result = (ws.parallel if task["action"] == "parallel" else ws.launch)(task, schedule=row["id"])
        if "thread" in row:
            event["key"] = result["key"]
        event.update(runs=[j["run"] for j in [result, *result.get("siblings", [])]],
                     error=result.get("warning", ""))
    except Exception as exc:
        event["error"] = (str(exc) or "启动失败")[:300]
        row.update(state="paused", next=None)
    write(path, rows)


def tick(store, workspace, now=None):
    now = int(time.time()) if now is None else now
    path = _file(store, "schedules.json")
    if not path.exists():
        return
    with FileLock(_file(store, "schedules.lock")):
        rows = _rows(path)
        for row in rows:
            if row.get("state") != "active":
                continue
            if "until" in row and now >= row["until"]:
                row.update(state="finished", next=None)
                write(path, rows)
                continue
            if row["next"] is None or row["next"] > now:
                continue
            try:
                project = Path(row["project"])
                if project.resolve() != project or not project.is_dir() or _identity(project) != row["identity"]:
                    raise ValueError("项目已移动、不可访问或被替换，请检查原目录")
                ws = workspace(project)
                if ws.data.parent != store:
                    raise ValueError("项目所属的赋格配置目录已变化")
                if _blocked(ws, row):
                    # Retry a one-off reminder on the next tick instead of losing it.
                    row.update(skipped=now)
                    if row["rule"]["kind"] != "once":
                        _advance(row, now)
                    write(path, rows)
                    continue
                _submit(path, rows, row, ws, now)
            except Exception as exc:
                row.update(state="paused", next=None)
                row["history"] = [dict(at=now, runs=[], error=str(exc)[:300]), *row["history"][:19]]
                write(path, rows)


def _activate(ws, rows, row, now):
    task, rule = row["task"], row["rule"]
    due = next_time(rule, now)
    if "until" in row and (type(row["until"]) is not int or due >= row["until"]):
        raise ValueError("下次运行必须早于计划截止时间")
    if row.get("stopOnCompletion") and (not row.get("thread") or task.get("mode") != "ask"):
        raise ValueError("仅支持在只读对话中根据完成状态提前结束")
    if rule["kind"] != "interval":
        rule["time"] = rule["time"].zfill(5)
    anchor = _validate(ws, task, row.get("allowWrite"), thread=row.get("thread"))
    if anchor is not None:
        row.setdefault("anchor", anchor)
    if any(r["id"] != row["id"] and r["project"] == row["project"]
           and r.get("thread") == row.get("thread")
           and r["task"] == task and r["rule"] == rule and r["state"] == "active" for r in rows):
        raise ValueError("相同的定时任务已启用，请检查任务列表")
    timer_agent.ensure(ws.data.parent)
    row.update(state="active", next=due, name=" ".join((row.get("name") or task["text"]).split())[:60])
    row.pop("skipped", None)


def proposal_choice(ws, detail):
    """Keep decisions separate from the immutable assistant message and draft."""
    if not detail.get("messages") or not detail["messages"][-1].get("proposal"):
        return None
    path = _file(ws.state_file(detail["id"]).parent, "timer-choice.json")
    choice = read(path, {})
    if isinstance(choice, dict) and choice.get("token") == detail["token"]:
        return choice
    return None


def change(ws, req, now=None):
    now = int(time.time()) if now is None else now
    store = ws.data.parent
    path = _file(store, "schedules.json")
    op = req["op"]
    with FileLock(_file(store, "schedules.lock")):
        rows = _rows(path)
        project = str(ws.project)
        choice = None
        if "proposalToken" in req or op == "dismiss":
            thread = req.get("thread")
            if op not in ("dismiss", "create", "edit", "delete", "pause", "resume") or not ws.scheduled_chat(thread, ws.jobs()):
                raise ValueError("请在已完成的原对话中处理建议")
            detail = ws.detail(thread)
            if (req.get("proposalToken") != detail["token"] or not detail["messages"][-1].get("proposal")
                    or proposal_choice(ws, detail)):
                raise ValueError("这条建议已处理或对话已更新，请刷新")
            choice = dict(token=detail["token"], op=op)
        if op == "create":
            row = dict(id=uuid4().hex, project=project, identity=_identity(ws.project),
                       name=req.get("name"), rule=req.get("rule"), task=req.get("task"),
                       allowWrite=req.get("allowWrite") is True, history=[])
            if req.get("thread") is not None:
                row["thread"] = req["thread"]
            if "until" in req:
                row["until"] = req["until"]
            if req.get("stopOnCompletion") is True:
                row["stopOnCompletion"] = True
            _activate(ws, rows, row, now)
            rows.insert(0, row)
            write(path, rows)
        elif op not in ("list", "dismiss"):
            row = next((r for r in rows if r["project"] == project and r["id"] == req.get("id")), None)
            if not row:
                raise ValueError("未找到该定时任务，请刷新")
            if "thread" in req and req["thread"] != row.get("thread"):
                raise ValueError("该计划不属于当前对话")
            if op in ("resume", "run", "edit"):
                if _identity(ws.project) != row["identity"]:
                    raise ValueError("项目目录已被替换，请重新创建任务")
                if "until" in row and now >= row["until"]:
                    raise ValueError("已超过计划截止时间，请按需新建任务")
            if op == "delete":
                rows.remove(row)
            elif op == "pause" and row["state"] == "active":
                row.update(state="paused", next=None)
            elif op == "edit" or op == "resume" and row["state"] == "paused":
                if op == "edit":
                    row.update(rule=req.get("rule"), name=req.get("name",row["name"]),
                               allowWrite=req.get("allowWrite") is True)
                    if "text" in req:
                        row["task"]["text"] = req["text"]
                _activate(ws, rows, row, now)
            elif op == "run":
                if _blocked(ws, row):
                    raise ValueError("上次运行尚未结束，请先处理对应对话")
                _submit(path, rows, row, ws, now, manual=True)
            else:
                raise ValueError("任务状态已更新，请刷新")
            write(path, rows)
        warning = ""
        if choice:
            if op != "dismiss":
                choice["id"] = row["id"]
            write(_file(ws.state_file(thread).parent, "timer-choice.json"), choice)
        if op in ("delete", "pause") and not any(r["state"] == "active" for r in rows):
            try:
                timer_agent.remove(store, Path.home())
            except Exception as exc:
                warning = "计划已停用，后台服务未卸载。" + str(exc)[:150]
        mine = [r for r in rows if r["project"] == project]
        if any(r["state"] == "active" for r in mine):
            try:
                if not timer_agent.ready(store):
                    warning = "定时服务未运行，请检查 macOS 后台项目，然后暂停并恢复任务。"
            except Exception as exc:
                warning = "无法检测定时服务。" + str(exc)[:150]
        jobs = {j["run"]: j for j in ws.jobs() if j.get("run")}
        hidden = ws.hidden()
        items = [dict(r, history=[_status(ws, e, jobs, hidden) for e in r["history"]]) for r in mine]
        return dict(items=items, warning=warning, choice=choice)
