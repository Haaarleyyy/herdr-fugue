"""Use temporary homes, real desktop workers and fake provider clients."""
from datetime import datetime
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from aris_bridge import read, write
from desktop import Workspace
import schedules
import timer_agent
from test_flow import FAKE, P


class CalendarTest(unittest.TestCase):
    def test_schedule_intent_uses_only_explicit_current_instructions(self):
        for text in ("实验结束之后记得整理一个实验记录md给我", "全部实验结束再给我总结就行",
                     "把实验都跑完后再通知我", "明天下午三点实验就结束了", "解释「每小时检查进度」这句话",
                     "看一下日志\n\n参考本机文件：\n/tmp/每小时巡检.md", "实验跑完之后提醒我",
                     "修改完成后提醒我", "已经有每小时巡检了，全部结束再给我总结", "不用每小时检查了"):
            with self.subTest(text=text):
                self.assertNotEqual(schedules.chat_intent(text), "proposal")
        for text in ("不是为啥要开定时任务啊", "当前有哪些定时任务", "每小时巡检有必要吗？",
                     "请不要设置定时任务", "为什么又要修改巡检", "这次巡检的结果呢"):
            with self.subTest(text=text):
                self.assertEqual(schedules.chat_intent(text), "inspect")
        for text in ("这次训练帮我一小时盯一回", "每隔一小时检查进度", "帮我明天下午三点提醒一下",
                     "请暂停现有巡检", "把定时任务改成每天早上八点", "每天晚上汇报一次结果",
                     "这次实验每隔一小时看一下是否完成，不要改代码", "Please check the logs every 2 hours"):
            with self.subTest(text=text):
                self.assertEqual(schedules.chat_intent(text), "proposal")

    def test_calendar(self):
        stamp = lambda v: int(datetime.strptime(v, "%Y-%m-%d %H:%M").timestamp())
        now = stamp("2026-12-11 08:00")  # Friday
        for rule, target in [
            (dict(kind="once", date="2027-01-01"), "2027-01-01 08:00"),
            (dict(kind="daily"), "2026-12-12 08:00"),
            (dict(kind="weekly", day=4), "2026-12-18 08:00"),
            (dict(kind="weekdays"), "2026-12-14 08:00"),
        ]:
            self.assertEqual(schedules.next_time(dict(rule,time="08:00"),now), stamp(target))
        self.assertEqual(schedules.next_time(dict(kind="interval",minutes=30),now+6000,now),now+7200)
        for rule in [None, dict(kind="weekly", day=7,time="08:00"),dict(kind="daily",time="24:01"),
                     dict(kind="once",date="2026-02-29",time="09:00"),
                     dict(kind="once",date="2020-01-01",time="08:00"),
                     *[dict(kind="interval",minutes=m) for m in (True,0,100000,2.5)]]:
            with self.assertRaises(ValueError):
                schedules.next_time(rule,now)


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.project = self.home/"项目 with spaces"
        self.project.mkdir()
        env = dict(HOME=str(self.home), HERDR_APP_HOME=str(self.home/"app"),
                   PATH=f"{self.home}:{Path(sys.executable).parent}:/usr/bin:/bin")
        for stub in (patch.dict(os.environ,env),patch("timer_agent.ensure"),patch("timer_agent.ready",return_value=True)):
            stub.start()
            self.addCleanup(stub.stop)
        for cli in ("codex","agy","claude","gemini"):
            exe = self.home/cli
            exe.write_text(FAKE)
            exe.chmod(0o755)
        self.ws = Workspace(self.project)
        self.store = self.ws.data.parent
        self.file = self.store/"schedules.json"
        self.task = dict(action="start",mode="ask",route="codex:default",text="每日检查")
        self.rule = dict(kind="interval",minutes=1)
        self.now = int(time.time())
        self.workers = []
        self.addCleanup(self.wait)
        original = subprocess.Popen
        def track(*a,**kw):
            proc = original(*a,**kw)
            self.workers.append(proc)
            return proc
        stub = patch("subprocess.Popen", side_effect=track)
        stub.start()
        self.addCleanup(stub.stop)

    def wait(self):
        for proc in self.workers:
            self.assertEqual(proc.wait(timeout=12),0)
        self.workers.clear()

    def change(self, op, **kwargs):
        return schedules.change(self.ws, dict(op=op,**kwargs),now=self.now)["items"]

    def create(self, task=None, rule=None, **kwargs):
        return self.change("create",task=task or self.task,rule=rule or self.rule,**kwargs)[0]

    def tick(self, delay):
        schedules.tick(self.store,Workspace,now=self.now+delay)

    def transcript(self):
        run = "chat-" + uuid4().hex
        path = self.ws.state_file(run)
        path.parent.mkdir(parents=True)
        write(path, dict(mode="ask", next="complete", route="codex:default", task="迁移过来的实验",
                         messages=[dict(role="user", text="实验标记 abc123"),
                                   dict(role="ask", route="codex:default", text="进度 20%")]))
        return run, path

    def test_two_ticks_continue_same_imported_chat(self):
        run, path = self.transcript()
        item = self.create(thread=run)
        self.assertEqual(self.ws.snapshot(run, False)["detail"]["timers"][0]["id"], item["id"])
        self.assertEqual(item["anchor"], 2)
        self.assertNotIn("abc123", self.file.read_text())
        self.assertNotIn("token", self.file.read_text())
        updated = read(path)
        updated["messages"].append(dict(role="user", text="改为查看实验 B"))
        write(path, updated)
        (self.project/"scenario.json").write_text(json.dumps([["codex","default","ready","最新读数 53%"],
                                                              ["codex","default","ready","最新读数 70%"]]))
        self.tick(60)
        self.wait()
        self.tick(120)
        self.wait()
        self.assertEqual([r["id"] for r in self.ws.records()], [run])
        messages = self.ws.detail(run)["messages"]
        self.assertEqual([m["text"] for m in messages[-4:]], ["每日检查","最新读数 53%","每日检查","最新读数 70%"])
        self.assertTrue(messages[-2]["scheduledAt"])
        prompts = [p.read_text() for p in path.parent.glob("*/prompt.txt")]
        self.assertEqual(len(prompts), 2)
        for prompt in prompts:
            self.assertIn("实验标记 abc123", prompt)
            self.assertIn("改为查看实验 B", prompt)
            self.assertNotIn("status=schedule", prompt)
        self.assertTrue(any("最新读数 53%" in p for p in prompts))
        # A later manual job cannot replace either scheduled result.
        write(self.ws.job, dict(jobs=[dict(run=run, key="manual", error="新错误", busy=False)]))
        events = self.change("list")[0]["history"]
        self.assertEqual(len(events), 2)
        for event in events:
            self.assertEqual(event["runs"], [dict(id=run, stage="complete", error="")])

    def test_thread_isolation_waiting_trash_and_consent(self):
        run, path = self.transcript()
        other, _ = self.transcript()
        for bad in ["", "../other", True, "chat-"+uuid4().hex]:
            with self.assertRaises(ValueError):
                self.create(thread=bad)
        for invalid in [dict(self.task, mode="edit"),dict(self.task,token="old"),
                        dict(self.task,delegates=["agy:default"]),dict(self.task,action="reply")]:
            with self.assertRaises(ValueError):
                self.create(invalid, thread=run)
        item = self.create(thread=run)
        self.assertFalse(schedules.chat_plans(self.ws, other))
        with self.assertRaises(ValueError):
            self.change("delete",id=item["id"],thread=other)
        state = read(path)
        write(path,dict(state,next="input",pending_question={"id":"wait"}))
        self.tick(60)
        self.assertEqual(self.change("list")[0]["skipped"],self.now+60)
        self.assertFalse(self.workers)
        write(path,state)
        with patch.object(self.ws,"jobs",return_value=[dict(busy=True,run=run)]):
            with self.assertRaisesRegex(ValueError,"尚未结束"):
                self.change("run", id=item["id"])
        self.ws.edit_trash("trash",run+":"+self.ws.preview(run)["signature"])
        self.tick(120)
        self.assertEqual(self.change("list")[0]["state"],"paused")
        self.assertFalse(self.workers)
        self.assertEqual(read(path),state)

    def test_long_chat_retains_experiment_and_does_not_switch_mode(self):
        run,path = self.transcript()
        state = read(path)
        state["messages"][-1]["text"] = "测" * 31000 + "建计划时的最新结论"
        write(path,state)
        self.create(dict(self.task,mode="edit",route="codex:gpt-6.2-sol"),thread=run,allowWrite=True)
        state["messages"].append(dict(role="user",text="后续补充"))
        write(path,state)
        (self.project/"scenario.json").write_text(json.dumps([["codex","gpt-6.2-sol","done"]]))
        self.tick(60)
        self.wait()
        prompt = next(path.parent.glob("*/prompt.txt")).read_text()
        for key in ("实验标记 abc123","建计划时的最新结论","后续补充"):
            self.assertIn(key,prompt)
        detail = self.ws.detail(run)
        self.assertEqual(detail["messages"][-1]["route"],"codex:gpt-6.2-sol")
        self.assertEqual(detail["route"],"codex:default")
        self.assertEqual(detail["mode"],"ask")

    def test_model_can_only_propose(self):
        run, path = self.transcript()
        (self.project/"scenario.json").write_text(json.dumps([["codex","default","schedule","每隔60分钟检查训练"]]))
        self.ws.launch(dict(self.task, action="reply", id=run, token=self.ws.detail(run)["token"],
                            text="这次训练帮我一小时盯一回"))
        self.wait()
        self.assertEqual(read(path)["messages"][-1]["proposal"],"每隔60分钟检查训练")
        self.assertFalse(self.file.exists())
        timer_agent.ensure.assert_not_called()

    def test_proposal_history_does_not_rearm_scheduling(self):
        run, path = self.transcript()
        self.create(thread=run, name="original-hourly-plan", rule=dict(kind="interval", minutes=60))
        original = self.file.read_bytes()
        state = read(path)
        state["messages"].extend([
            dict(role="user", scheduledAt=self.now, text="每小时巡检进度"),
            dict(role="ask", route="codex:default", text="已运行 3 小时"),
            dict(role="user", text="结束后帮我记录"),
            dict(role="ask", route="codex:default", text="请核对建议", proposal="把定时任务改成每小时巡检")])
        write(path, state)
        for text, plain, inspect in [
            ("实验结束之后记得整理一个实验记录md给我", False, False),
            ("全部实验结束再给我总结就行", False, False),
            ("不是为啥要开定时任务啊", False, True),
            ("每隔一个小时查看实验进度", True, False)]:
            with self.subTest(text=text):
                before = set(path.parent.glob("*/schema.json"))
                (self.project/"scenario.json").write_text(json.dumps([["codex","default","ready","普通回复"]]))
                self.ws.launch(dict(self.task, action="reply", id=run, token=self.ws.detail(run)["token"],
                                    text=text, plainMessage=plain))
                self.wait()
                schema, = set(path.parent.glob("*/schema.json")) - before
                self.assertEqual(read(schema)["properties"]["status"]["enum"], ["ready"])
                prompt = schema.with_name("prompt.txt").read_text()
                self.assertNotIn("status=schedule", prompt)
                self.assertEqual("original-hourly-plan" in prompt, inspect)
                self.assertIn("历史建议", prompt)
                self.assertIn("历史定时执行", prompt)
                answer = read(path)["messages"][-1]
                self.assertEqual(answer["text"], "普通回复")
                self.assertNotIn("proposal", answer)
                self.assertEqual(self.file.read_bytes(), original)

    def test_proposal_choice_is_durable_and_scoped(self):
        run,path = self.transcript()
        state = read(path)
        state["messages"][-1]["proposal"] = "每小时检查实验进度"
        write(path,state)
        token = self.ws.detail(run)["token"]
        with self.assertRaisesRegex(ValueError,"更新"):
            self.create(thread=run,proposalToken="old")
        self.assertFalse(self.file.exists())
        with self.assertRaisesRegex(ValueError,"允许"):
            self.create(dict(self.task,mode="edit"),thread=run,proposalToken=token)
        self.assertIsNone(self.ws.snapshot(run,False)["detail"]["timerChoice"])
        item=self.create(thread=run,proposalToken=token)
        choice=self.ws.snapshot(run,False)["detail"]["timerChoice"]
        self.assertEqual(choice,dict(op="create",token=token,id=item["id"]))
        with self.assertRaisesRegex(ValueError,"已处理"):
            self.change("dismiss",thread=run,proposalToken=token)
        self.assertEqual(read(path),state)
        state["messages"][-1]["proposal"]="改成每两小时一次"
        write(path,state)
        self.assertIsNone(self.ws.snapshot(run,False)["detail"]["timerChoice"])
        self.change("dismiss",thread=run,proposalToken=self.ws.detail(run)["token"])
        self.assertEqual(self.ws.snapshot(run,False)["detail"]["timerChoice"]["op"],"dismiss")
        self.assertEqual(self.change("list")[0]["rule"],self.rule)

    def test_deadline_skips_missed_occurrences_and_prevents_manual_runs(self):
        run,_=self.transcript()
        with self.assertRaisesRegex(ValueError,"截止时间"):
            self.create(thread=run,until=self.now+60)
        item=self.create(thread=run,until=self.now+121)
        self.tick(200)
        self.assertFalse(self.workers)
        self.assertEqual(self.change("list")[0]["state"],"finished")
        self.now+=200
        with self.assertRaisesRegex(ValueError,"截止时间"):
            self.change("run",id=item["id"])

    def test_early_finish_is_only_available_to_opted_in_readonly_checks(self):
        run,_=self.transcript()
        with self.assertRaisesRegex(ValueError,"只读"):
            self.create(dict(self.task,mode="edit"),thread=run,allowWrite=True,stopOnCompletion=True)
        self.create(thread=run,stopOnCompletion=True,until=self.now+600)
        (self.project/"scenario.json").write_text(json.dumps([["codex","default","ready","同步延迟"],
                                                              ["codex","default","finished","实验已结束"]]))
        self.tick(60)
        self.wait()
        self.assertEqual(self.change("list")[0]["state"],"active")
        self.tick(120)
        self.wait()
        self.tick(180)
        self.assertFalse(self.workers)
        row=self.change("list")[0]
        self.assertEqual(row["state"],"finished")
        self.assertIsNone(row["next"])
        self.assertEqual(self.ws.detail(run)["messages"][-1]["text"],"实验已结束")

    def test_real_tick_and_coalescing(self):
        item = self.create()
        self.tick(59)
        self.assertFalse(self.workers)
        (self.project/"scenario.json").write_text(json.dumps([["codex","default","ready"]]))
        self.tick(190)
        self.tick(190)
        self.wait()
        row = self.change("list")[0]
        self.assertEqual(row["next"],self.now+240)
        self.assertEqual(len(row["history"]),1)
        run = row["history"][0]["runs"][0]
        self.assertEqual(run["stage"],"complete")
        self.assertEqual(self.ws.detail(run["id"])["messages"][0]["text"],"每日检查")
        self.assertEqual(self.ws.jobs()[0]["schedule"],item["id"])
        self.assertFalse((self.project/".herdr-flow").exists())
        self.assertEqual(len((self.project/"calls").read_text().splitlines()),1)
        self.assertNotIn("id", read(self.file)[0]["task"])

    def test_concurrent_ticks_once_and_public_bridge(self):
        date = datetime.fromtimestamp(self.now+180)
        nonce = uuid4().hex
        rule = dict(kind="once",date=date.strftime("%Y-%m-%d"),time=date.strftime("%H:%M"))
        write(self.ws.data/(nonce+".json"),dict(action="schedule",op="create",rule=rule,task=self.task))
        self.assertEqual(self.ws.request(nonce)["items"][0]["state"],"active")
        rows = read(self.file)
        rows[0]["next"] = self.now-60
        write(self.file,rows)
        (self.project/"scenario.json").write_text(json.dumps([["codex","default","ready"]]))
        cmd = [sys.executable,"-B",str(Path(__file__).with_name("desktop.py")),"tick"]
        procs = [subprocess.Popen(cmd,stdout=subprocess.PIPE) for _ in range(3)]
        for p in procs:
            self.assertEqual(p.communicate(timeout=8)[0],b"")
        end = time.monotonic()+10
        while any(j.get("busy") for j in self.ws.jobs()) and time.monotonic()<end:
            time.sleep(.05)
        row = self.change("list")[0]
        self.assertIsNone(row["next"])
        self.assertEqual(row["state"],"finished")
        self.assertEqual(len(row["history"]),1)
        self.assertEqual(row["history"][0]["runs"][0]["stage"],"complete")
        self.assertEqual(len((self.project/"calls").read_text().splitlines()),1)

    def test_control_isolation_and_validation(self):
        item = self.create()
        ident = item["id"]
        with self.assertRaisesRegex(ValueError,"相同"):
            self.create()
        with self.assertRaisesRegex(ValueError,"允许"):
            self.create(dict(self.task,mode="edit"))
        for invalid in [dict(self.task,action="approve"),dict(self.task,id="fake"),
                        dict(self.task,action="parallel",parallel=["agy:default","agy:default"]),
                        dict(self.task,mode="team",gate=False),dict(self.task,route="unknown:default")]:
            with self.assertRaises(ValueError):
                self.create(invalid)
        other = self.home/"另一个项目"
        other.mkdir()
        self.assertEqual(schedules.change(Workspace(other),dict(op="list"))["items"],[])
        with self.assertRaises(ValueError):
            schedules.change(Workspace(other),dict(op="delete",id=ident))
        self.assertIsNone(self.change("pause",id=ident)[0]["next"])
        self.tick(6000)
        self.assertFalse(self.workers)
        self.assertEqual(self.change("resume",id=ident)[0]["next"],self.now+60)
        edited = self.change("edit",id=ident,rule=dict(kind="interval",minutes=13))[0]
        self.assertEqual(edited["next"],self.now+780)
        self.assertEqual(self.change("delete",id=ident),[])
        self.assertFalse(list(self.project.iterdir()))

    def test_gate_prevents_repeating_unresolved_plan(self):
        routes=read(Path(__file__).with_name("models.json"))
        self.create(dict(action="start",text="制定计划",mode="team",routes=routes,gate=True))
        (self.project/"scenario.json").write_text(json.dumps([P]))
        self.tick(60)
        self.wait()
        self.tick(120)
        row = self.change("list")[0]
        self.assertEqual(len(row["history"]),1)
        self.assertEqual(row["history"][0]["runs"][0]["stage"],"confirm")
        self.assertEqual(row["skipped"],self.now+120)
        with self.assertRaisesRegex(ValueError,"尚未结束"):
            self.change("run",id=row["id"])

    def test_write_consent_and_edit(self):
        item = self.create(dict(self.task,mode="edit"),allowWrite=True)
        edit = dict(id=item["id"],rule=self.rule,text="修改测试文件",name="修改任务")
        with self.assertRaisesRegex(ValueError,"允许"):
            self.change("edit",**edit)
        self.assertEqual(read(self.file)[0]["task"]["text"],self.task["text"])
        self.change("edit",**edit,allowWrite=True)
        (self.project/"scenario.json").write_text(json.dumps([["codex","default","done"]]))
        self.tick(61)
        self.wait()
        row = self.change("list")[0]
        self.assertEqual(row["name"],"修改任务")
        link = row["history"][0]["runs"][0]
        self.assertEqual(link["stage"],"complete")
        self.assertEqual(self.ws.detail(link["id"])["messages"][0]["text"],"修改测试文件")
        self.assertEqual(self.ws.snapshot("",False)["scheduledKeys"],[self.ws.jobs()[0]["key"]])
        self.assertTrue((self.project/"product.txt").is_file())

    def test_parallel_history_and_manual(self):
        for name in ("codex","agy"):
            cli=self.home/name
            cli.write_text(FAKE.replace("Path('scenario.json')","Path(name+'.json')"))
            (self.project/(name+".json")).write_text(json.dumps([[name,"default","ready"]]))
        row=self.create(dict(self.task,action="parallel",parallel=["codex:default","agy:default"]))
        self.change("run",id=row["id"])
        self.wait()
        row=self.change("list")[0]
        links=row["history"][0]["runs"]
        self.assertEqual([l["stage"] for l in links],["complete","complete"])
        self.assertEqual(len({l["id"] for l in links}),2)
        self.assertEqual(row["next"],self.now+60)
        self.assertTrue(row["history"][0]["manual"])

    def test_inaccessible_project_and_missing_tool_pause(self):
        row = self.create()
        self.project.rename(self.home/"moved")
        self.project.mkdir()
        self.tick(60)
        row = self.change("list")[0]
        self.assertEqual(row["state"],"paused")
        self.assertIn("替换",row["history"][0]["error"])
        with self.assertRaisesRegex(ValueError,"替换"):
            self.change("resume",id=row["id"])
        self.create()
        (self.home/"codex").unlink()
        self.tick(60)
        row = self.change("list")[0]
        self.assertEqual(row["state"],"paused")
        self.assertIn("codex",row["history"][0]["error"])
        self.assertFalse(self.workers)

    def test_failed_registration_and_corrupt_store(self):
        with patch("timer_agent.ensure",side_effect=ValueError("无法启动")):
            with self.assertRaisesRegex(ValueError,"无法启动"):
                self.create()
        self.assertFalse(self.file.exists())
        self.file.write_text("broken")
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(self.file.read_text(),"broken")


class AgentTest(unittest.TestCase):
    def test_service_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp).resolve()
            store=home/"测试 目录"
            (store/"engine").mkdir(parents=True)
            flow=store/"engine/flow"
            flow.touch(mode=0o700)
            path,spec=timer_agent.definition(store,home)
            loaded=[]
            def ctl(op,*args):
                if op=="bootstrap":
                    loaded.append(args[-1])
                if op=="bootout":
                    loaded.remove(args[-1])
                return subprocess.CompletedProcess([],int(op=="print" and not loaded),"","")
            with patch.dict(os.environ,HOME=str(home)),patch("timer_agent._ctl",side_effect=ctl):
                timer_agent.ensure(store)
                timer_agent.ensure(store)
                self.assertTrue(timer_agent.ready(store))
                self.assertEqual(loaded,[str(path)])
                self.assertEqual(plistlib.loads(path.read_bytes()),spec)
                self.assertEqual(spec["ProgramArguments"],[str(flow),"desktop","tick"])
                timer_agent.remove(store,home)
                self.assertFalse(path.exists())
                self.assertFalse(loaded)
                path.write_bytes(plistlib.dumps(dict(Label="other")))
                with self.assertRaises(ValueError):
                    timer_agent.remove(store,home)
                self.assertTrue(path.is_file())
