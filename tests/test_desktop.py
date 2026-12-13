import os, sys, json, time, tempfile, unittest, subprocess
from pathlib import Path
from test_flow import FAKE, P, B, R

ACP = '''#!/usr/bin/env python3
import json, sys
from pathlib import Path
assert sys.argv[1:] == ["acp"]
def send(**data):
    print(json.dumps(dict(jsonrpc="2.0",**data)),flush=True)
def update(event,**data):
    send(method="session/update",params=dict(sessionId="abc",update=dict(sessionUpdate=event,**data)))
for line in sys.stdin:
    msg=json.loads(line)
    params=msg["params"]
    result={}
    if msg["method"]=="initialize":
        assert params["clientCapabilities"]=={}
        result=dict(protocolVersion=1)
    elif msg["method"]=="session/new":
        assert Path(params["cwd"])==Path.cwd() and not params["mcpServers"]
        result=dict(sessionId="abc",models=dict(availableModels=[dict(modelId="gemini-4-neon-high")]))
    elif msg["method"]=="session/set_model":
        assert params["modelId"]=="gemini-4-neon-high"
        model=params["modelId"]
    elif msg["method"]=="session/set_mode":
        mode=params["modeId"]
    elif msg["method"]=="session/prompt":
        assert model and mode in ("accept-edits","plan")
        Path("sent").write_text(mode+" "+params["prompt"][0]["text"])
        for i, [name,args,choice] in enumerate(json.loads(Path("tools").read_text())):
            update("agent_thought_chunk",content=dict(type="text",text="private-test"))
            update("agent_message_chunk",content=dict(type="text",text="before tool"))
            tool=dict(toolCallId=str(i),name=name,args=args,rawInput=args,kind="read" if name=="read_file" else "execute")
            update("tool_call",**tool)
            options=[dict(kind=k,optionId=k+"-opaque") for k in ("allow_always","allow_once","reject_once")]
            send(id=str(i),method="session/request_permission",params=dict(sessionId="abc",options=options,toolCall=tool))
            reply=json.loads(sys.stdin.readline())
            assert reply["id"]==str(i) and reply["result"]["outcome"]==dict(outcome="selected",optionId=choice+"-opaque")
            update("tool_call_update",toolCallId=str(i),status="completed" if choice=="allow_once" else "failed",rawOutput="private-test")
        if not Path("empty").exists():
            raw=json.dumps(dict(status="done" if mode=="accept-edits" else "ready",summary="只返回这句"))
            for part in (raw[:5],raw[5:]):
                update("agent_message_chunk",content=dict(type="text",text=part))
        result=dict(stopReason="end_turn")
    else:
        raise AssertionError(msg["method"])
    send(id=msg["id"],result=result)
'''

class DesktopTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        home = Path(d.name)
        self.p = home / "项目 + space"
        self.p.mkdir()
        for name in ("agy", "codex", "gemini", "claude"):
            exe = home / name
            exe.write_text(FAKE.replace("plan = Path('scenario.json')", "if Path('slow').exists(): __import__('time').sleep(10)\nplan = Path('scenario.json')"))
            exe.chmod(0o755)
        self.env = dict(os.environ, HOME=str(home), PATH=str(home)+":"+str(Path(sys.executable).parent)+":/usr/bin:/bin")
        self.data = self.call("load", "")
        self.base = dict(mode="team", routes=self.data["routes"], text="测试", gate=True)
    def call(self, op, key):
        return json.loads(subprocess.check_output([sys.executable, "-B", str(Path(__file__).with_name("desktop.py")), op, str(self.p), key], env=self.env))
    def send(self, action, **kwargs):
        nonce = self.data["nonce"]
        path = Path(self.data["data"])/(nonce+".json")
        detail = self.data.get("detail", {})
        path.write_text(json.dumps(dict(self.base, id=detail.get("id"), token=detail.get("token")) | kwargs | dict(action=action)))
        result = self.call("request", nonce)
        self.assertFalse(path.exists(),result)
        self.assertNotIn("problem", result)
        return result
    def wait(self, error=False):
        path = Path(self.data["jobPath"])
        end = time.monotonic()+10
        while time.monotonic()<end:
            job = json.loads(path.read_text())
            if not job["busy"]: break
            time.sleep(.05)
        self.assertFalse(job["busy"],job)
        self.assertEqual(bool(job.get("error")),error,job)
        self.data = self.call("sync", job.get("run") or "")
        self.assertNotIn("problem", self.data)
        return self.data["detail"]
    def steps(self,*steps):
        (self.p/"scenario.json").write_text(json.dumps(steps))
    def acp(self, *tools):
        (self.p.parent/"agy").write_text(ACP)
        (self.p/"tools").write_text(json.dumps(tools))
        return dict(route="agy:"+P[1],interactiveTools=True)
    def permission(self, job, old=None):
        end=time.monotonic()+6
        while time.monotonic()<end:
            current=json.loads(Path(self.data["jobPath"]).read_text())
            p=current.get("permission")
            if p and p["id"]!=old:
                self.data=self.call("sync",job["run"])
                self.assertEqual(self.data["job"]["permission"],p)
                return dict(key=job["key"],id=job["run"],permissionId=p["id"])
            self.assertTrue(current["busy"],current)
            time.sleep(.05)
        self.fail("no permission prompt")
    def test_acp_one_decision_per_call(self):
        opts=self.acp(["read_file",{"Path":"/example dir/REVIEW.md"},"allow_once"],
                      ["run_command",{"CommandLine":"ls folder"},"reject_once"])
        job=self.send("start",mode="edit",**opts)
        first=self.permission(job)
        self.assertEqual(self.data["job"]["permission"]["detail"],"/example dir/REVIEW.md")
        for invalid in (dict(key="f"*32),dict(id="chat-"+"0"*32),dict(permissionId="111")):
            self.rejected(action="tool_permission",decision="allow",**(first|invalid))
        self.send("tool_permission",decision="allow",**first)
        self.rejected(action="tool_permission",decision="allow",**first)
        second=self.permission(job,first["permissionId"])
        self.assertIn("ls folder",self.data["job"]["permission"]["detail"])
        self.rejected(action="tool_permission",decision="allow",**first)
        self.send("tool_permission",decision="reject",**second)
        d=self.wait()
        self.assertEqual(d["stage"],"complete")
        self.assertEqual(d["messages"][-1]["text"],"只返回这句")
        self.assertEqual([r["phase"] for r in d["messages"][-1]["activity"]["rows"]],["done","error"])
        self.assertNotIn("permission",self.data["job"])
        self.assertTrue((self.p/"sent").read_text().startswith("accept-edits "))
        for hidden in ("ls folder","private-test","example dir"):
            self.assertNotIn(hidden,json.dumps(self.data))
    def test_acp_read_only_denial_empty_and_stop(self):
        opts=self.acp(["run_command",{"CommandLine":"echo hello"},"reject_once"])
        (self.p/"empty").touch()
        job=self.send("start",mode="ask",**opts)
        first=self.permission(job)
        self.assertIn("只读",self.data["job"]["permission"]["reason"])
        self.rejected(action="tool_permission",decision="allow",**first)
        self.send("tool_permission",decision="reject",**first)
        d=self.wait()
        self.assertEqual(d["stage"],"complete")
        self.assertEqual(len(d["messages"]),1)
        self.assertIn("未获授权",d["messages"][-1]["interrupted"])
        job=self.send("reply",mode="ask",**opts)
        second=self.permission(job)
        self.send("stop",key=job["key"])
        self.wait(True)
        self.assertNotIn("permission",self.data["job"])
        self.rejected(action="tool_permission",decision="allow",**second)
    def test_acp_recover_legacy_blocked_turn(self):
        self.steps(["agy",P[1],"denied"])
        self.send("start",mode="edit",route="agy:"+P[1])
        self.assertTrue(self.wait(True)["blockedTool"])
        self.rejected(action="end_blocked",id=self.data["detail"]["id"],key=self.data["job"]["key"],token="stale")
        self.send("resume",localRetry=True,**self.acp())
        d=self.wait()
        self.assertEqual((d["mode"],d["stage"],len(d["messages"])),("ask","complete",2))
        self.assertTrue((self.p/"sent").read_text().startswith("plan "))
        self.assertIn("不要执行命令",(self.p/"sent").read_text())
    def test_acp_end_blocked_does_not_run_anything(self):
        self.steps(["agy",P[1],"denied"])
        job=self.send("start",mode="edit",route="agy:"+P[1])
        d=self.wait(True)
        self.send("end_blocked",key=job["key"])
        after=self.call("sync",job["run"])
        self.assertEqual(after["detail"]["stage"],"complete")
        self.assertEqual(len(after["detail"]["messages"]),len(d["messages"]))
        self.assertNotIn("error",after["job"])
        self.assertEqual(len((self.p/"calls").read_text().splitlines()),1)
    def test_acp_unlisted_model_does_not_prompt(self):
        self.acp()
        self.send("start",mode="ask",interactiveTools=True,route="agy:missing")
        self.wait(True)
        self.assertIn("missing",self.data["job"]["error"])
        self.assertFalse((self.p/"sent").exists())
    def test_acp_unreviewable_input_cannot_be_approved(self):
        from agy_acp import permission_preview
        for args in ({"CommandLine":"token=hidden"}, {"access_token":"private"}, {"Path":"x"*4100}, {"Path":"a\u202eb"}, {}):
            preview=permission_preview(dict(name="read_file",rawInput=args),True)
            self.assertIn("reason",preview)
            self.assertNotIn("detail",preview)
        tool=dict(name="read_file",rawInput={"Path":"shown"},args={"Path":"other"})
        self.assertIn("reason",permission_preview(tool,True))
    def test_acp_timeout_rejects_and_clears_prompt(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import desktop
        worker=desktop.Worker(SimpleNamespace(data=self.p),dict(action="start"),dict(key="abc"))
        worker.tracker=desktop.Activity(self.p)
        with patch.object(desktop,"TOOL_WAIT",0), patch.object(worker,"update"):
            self.assertFalse(worker.tool_permission(dict(title="读取文件"),None))
        self.assertNotIn("permission",worker.job)
        self.assertIn("超时",worker.job["notice"])
    def test_gate(self):
        self.steps(P,P,B,R)
        self.send("start")
        d=self.wait()
        self.assertEqual(d["stage"],"confirm")
        self.send("feedback",text="通过")
        self.assertEqual(self.wait()["stage"],"confirm")
        self.send("approve",token=d["token"])
        self.wait(True)
        self.assertFalse((self.p/"product.txt").exists())
        self.send("approve")
        self.assertEqual(self.wait()["stage"],"complete")
    def test_cancel(self):
        self.steps(P)
        self.send("start")
        self.wait()
        self.send("cancel")
        self.assertEqual(self.wait()["stage"],"cancelled")
        self.assertFalse((self.p/"product.txt").exists())
    def test_auto(self):
        self.steps(P,B,R)
        self.send("start",gate=False)
        self.assertEqual(self.wait()["stage"],"complete")
    def test_chat(self):
        self.steps(P,B)
        self.send("start",mode="ask",route=self.base["routes"]["plan"])
        self.assertEqual(self.wait()["stage"],"complete")
        self.assertFalse((self.p/".herdr-flow").exists())
        self.send("reply",mode="edit",route=self.base["routes"]["build"])
        self.assertEqual(len(self.wait()["messages"]),4)
        self.assertTrue((self.p/"product.txt").exists())
    def test_stop(self):
        self.steps(P)
        (self.p/"slow").touch()
        job=self.send("start")
        time.sleep(.5)
        self.send("stop",key=job["key"])
        self.wait(True)
        (self.p/"slow").unlink()
        self.send("resume")
        self.assertEqual(self.wait()["stage"],"confirm")
    def test_team_follow(self):
        self.steps(P,B,R,P)
        self.send("start",gate=False)
        prev=self.wait()
        self.send("follow",text="也要处理空结果",gate=True)
        current=self.wait()
        self.assertEqual(current["stage"],"confirm")
        self.assertEqual(current["parent"],prev["id"])
        file=next((self.p/".herdr-flow/runs"/current["id"]).glob("*/prompt.txt"))
        self.assertIn("测试证据 approve",file.read_text())
        self.assertIn("也要处理空结果",file.read_text())
    def test_team_to_ask(self):
        self.steps(P,B,R,P)
        self.send("start",gate=False)
        prev=self.wait()
        self.send("follow",text="解释一下",mode="ask",route=self.base["routes"]["plan"])
        current=self.wait()
        self.assertEqual(current["stage"],"complete")
        self.assertEqual(current["parent"],prev["id"])
        self.assertEqual(current["mode"],"ask")
    def test_save(self):
        self.send("save",gate=False)
        snap=self.call("load","")
        self.assertFalse(snap["gate"])
        self.assertEqual(self.data["routes"],snap["routes"])

    def test_native_denial_retry_pauses_for_confirmation(self):
        self.steps(["agy", P[1], "denied"], P)
        self.send("start")
        broken = self.wait(True)
        self.assertEqual(broken["stage"], "plan")
        self.assertIn("batch_search", self.data["job"]["error"])
        self.assertNotIn("调用失败（0）", self.data["job"]["error"])
        self.send("resume")
        fixed = self.wait()
        self.assertEqual(fixed["id"], broken["id"])
        self.assertEqual(fixed["stage"], "confirm")
        self.assertEqual(fixed["messages"][-1]["role"], "plan")
        self.assertFalse((self.p/"product.txt").exists())

    def test_legacy_error_is_explained_without_changing_job(self):
        job_path=Path(self.data["jobPath"])
        job={"busy":False,"error":"agy 调用失败（0） a tool required the mcp permission that headless mode cannot prompt for"}
        job_path.write_text(json.dumps(job))
        self.assertIn("继续任务",self.call("sync","")["job"]["error"])
        self.assertEqual(json.loads(job_path.read_text()),job)

    def test_live_progress_and_history(self):
        script=self.p.parent/'agy'
        before="plan = Path('scenario.json')"
        script.write_text(script.read_text().replace(before,'''def activity(i, state, tool, params):
    print(json.dumps({"event":"step_update","step_update":{"step_type":"tool","step_index":i,"state":state,
       "tool_name":tool,"tool_info":{"name":tool,"parameters":params,"output":"private-output"}}}),flush=True)
activity(1,"ACTIVE","read_file",{"Path":"/never-show/notes.md"})
activity(1,"DONE","read_file",{"Path":"/never-show/notes.md"})
activity(2,"ACTIVE","mcp_agy-fast_fast_batch_search",{"queries":[{"pattern":"hidden-pattern"}]})
import time
time.sleep(1.7)
activity(2,"DONE","mcp_agy-fast_fast_batch_search",{"queries":[{"pattern":"hidden-pattern"}]})
'''+before))
        self.steps(P)
        self.send("start")
        path=Path(self.data["jobPath"])
        end=time.monotonic()+5
        while time.monotonic()<end:
            job=json.loads(path.read_text())
            if job.get("activity",{}) and job["activity"]["count"]==2:
                break
            time.sleep(.05)
        self.assertTrue(job["busy"])
        self.assertEqual([r["phase"] for r in job["activity"]["rows"]],["done","active"])
        d=self.wait()
        self.assertEqual(d["stage"],"confirm")
        a=d["messages"][-1]["activity"]
        self.assertEqual([r["phase"] for r in a["rows"]],["done","done"])
        self.assertEqual(a["rows"][0]["label"],"notes.md")
        self.assertEqual(a["rows"][1]["kind"],"search")
        self.assertEqual(a,self.call("sync", d["id"])["detail"]["messages"][-1]["activity"])
        for secret in ("hidden-pattern","never-show","private-output"):
            self.assertNotIn(secret,str(job)+str(a))

    def test_solo_activity(self):
        script=self.p.parent/'codex'
        script.write_text(script.read_text().replace("assert \"--json\" in args",'''assert "--json" in args
    print(json.dumps({"type":"item.completed","item":{"id":"1","type":"command_execution","command":"pytest --token=hidden","exit_code":1}}))'''))
        self.steps(["codex",B[1],"ready"])
        self.send("start",mode="ask",route=self.base["routes"]["build"])
        msg=self.wait()["messages"][-1]
        self.assertEqual(msg["activity"]["rows"][0]["kind"],"check")
        self.assertEqual(msg["activity"]["rows"][0]["phase"],"error")
        self.assertNotIn("hidden", str(msg))

    def test_public_progress_and_command_categories(self):
        from activity import saved_activity
        items = [
            dict(type="agent_message", phase="commentary", text="正在核对实验日志。 token=HIDDEN"),
            dict(type="agent_message", phase="final_answer", text="HIDDEN"),
            dict(type="agent_message", text="HIDDEN"),
            dict(type="reasoning", text="HIDDEN", summary="HIDDEN"),
            dict(type="command_execution", command="/bin/zsh -lc 'ssh HIDDEN hostname'"),
            dict(type="command_execution", command="rg HIDDEN"),
            dict(type="command_execution", command="tail /HIDDEN/log"),
            dict(type="command_execution", command="nvidia-smi", aggregated_output="HIDDEN"),
        ]
        (self.p/"stdout.log").write_text("".join(json.dumps(dict(type="item.completed",item=dict(item,id=i)))+"\n"
                                                for i,item in enumerate(items)))
        rows = saved_activity(self.p.resolve())["rows"]
        self.assertEqual([r["kind"] for r in rows],["progress","remote","search","read","check"])
        self.assertIn("正在核对实验日志", rows[0]["label"])
        self.assertNotIn("HIDDEN", str(rows))

    def test_inline_tool_labels_and_command_wrappers(self):
        from activity import saved_activity
        item = dict(type="mcp_tool_call", id="gh", tool="github.fetch_file",
                    arguments={"path":"HIDDEN/README.md","repository_full_name":"HIDDEN"})
        events = [{"type":"item.started","item":item}, {"type":"item.completed","item":dict(item,result="HIDDEN")},
                  {"type":"item.completed","item":{"id":"cli","type":"command_execution",
                   "command":"/bin/zsh -lc 'cd /HIDDEN && git diff -- HIDDEN'"}}]
        (self.p/"stdout.log").write_text("".join(json.dumps(o)+"\n" for o in events))
        a = saved_activity(self.p.resolve())
        self.assertEqual([r["label"] for r in a["rows"]], ["GitHub · README.md","Git · diff"])
        self.assertEqual(a["rows"][0]["phase"], "done")
        self.assertNotIn("HIDDEN",str(a))

    def test_legacy_activity_labels_only_when_unambiguous(self):
        from activity import display_messages
        folder=self.p.resolve()
        log=folder/("a"*32)
        log.mkdir()
        (log/"answer.json").write_text(json.dumps({"summary":"ok"}))
        item=dict(type="mcp_tool_call",id=1,tool="github.fetch_file",arguments={"path":"docs/README.md"})
        (log/"stdout.log").write_text(json.dumps(dict(type="item.completed",item=item)))
        row=dict(kind="tool",label="调用工具",phase="done",seconds=None)
        msgs=[dict(role="ask",route="codex:default",text="ok",activity=dict(rows=[row],count=1))]
        self.assertEqual(display_messages(folder,msgs)[0]["activity"]["rows"][0]["label"],"GitHub · README.md")
        self.assertEqual(msgs[0]["activity"]["rows"][0]["label"],"调用工具")
        self.assertEqual(display_messages(folder,msgs*2),msgs*2)
        second=folder/("b"*32)
        second.mkdir()
        (second/"answer.json").write_text(json.dumps({"summary":"ok"}))
        self.assertEqual(display_messages(folder,msgs),msgs)

    def test_multiline_commands_report_the_action_not_shell_setup(self):
        from activity import saved_activity
        commands = ["date '+%T'\ncd /HIDDEN\ntail -n 100 HIDDEN", "cd /HIDDEN &&\nls -l",
                    "cd /HIDDEN\npython3 -c 'print(1)'", "cd /HIDDEN;\n\ngrep HIDDEN file"]
        events = [dict(type="item.completed",item=dict(type="command_execution",id=i,command=c))
                  for i,c in enumerate(commands)]
        (self.p/"stdout.log").write_text("".join(json.dumps(o)+"\n" for o in events))
        rows=saved_activity(self.p.resolve())["rows"]
        self.assertTrue(all(r["shell"] for r in rows))
        self.assertEqual([r["label"] for r in rows],["查看文件末尾","浏览目录","运行 Python 脚本","查找文件或匹配内容"])
        self.assertNotIn("HIDDEN",str(rows))

    def test_streaming_provider_tools_and_final_answer(self):
        self.steps(["claude","default","ready","Claude reply"], ["gemini","default","ready","Gemini reply"])
        self.send("start",mode="ask",route="claude:default")
        first = self.wait()["messages"][-1]
        self.send("reply",mode="ask",route="gemini:default",text="next")
        history = self.wait()["messages"]
        self.assertEqual(history[1], first)
        self.assertEqual([first["text"],history[-1]["text"]],["Claude reply","Gemini reply"])
        for msg,label,phase in [(first,"notes.md","done"), (history[-1],"查看显卡占用","error")]:
            a=msg["activity"]
            self.assertEqual(a["count"],1)
            self.assertEqual((a["rows"][0]["label"],a["rows"][0]["phase"]),(label,phase))
            self.assertNotIn("HIDDEN",str(a))

    def test_safe_bounded_activity(self):
        from activity import Activity, LIMIT, saved_activity
        event={"type":"item.started","item":{"type":"command_execution","id":"s","command":"echo TOPSECRET"}}
        path=self.p.resolve()/"stdout.log"
        a=Activity(self.p.resolve())
        path.write_text(json.dumps(event)[:20])
        a.poll()
        self.assertFalse(a.public()["rows"])
        with path.open("a") as f:
            f.write(json.dumps(event)[20:]+"\n")
            f.write(json.dumps({"type":"item.completed","item":{"type":"reasoning","text":"TOPSECRET"}})+"\n")
            f.write(json.dumps({"event":"step_update","step_update":{"step_type":"thinking","thinking":"TOPSECRET"}})+"\n")
            f.write("not json\n")
        a.poll()
        self.assertEqual(len(a.public()["rows"]),1)
        self.assertNotIn("TOPSECRET",str(a.public()))
        with path.open("a") as f:
            for i in range(LIMIT+15):
                f.write(json.dumps({"type":"item.completed","item":{"type":"file_change","id":str(i),"changes":[{"path":"dir/file.py"}]}})+"\n")
        a.poll()
        self.assertEqual(a.public()["count"],LIMIT+16)
        self.assertEqual(len(a.public()["rows"]),LIMIT)
        self.assertEqual(a.public()["rows"][-1]["kind"],"edit")
        self.assertEqual(a.public(),saved_activity(self.p.resolve()))
        other=self.p/"link"
        other.mkdir()
        (other/"stdout.log").symlink_to(path)
        self.assertEqual(saved_activity(other.resolve())["count"],0)

    def test_recover_dead_worker_with_reused_pid(self):
        path=Path(self.data['jobPath'])
        path.write_text(json.dumps(dict(busy=True,pid=os.getpid(),key="old")))
        self.assertFalse(self.call("sync","")["job"]["busy"])
        self.assertFalse(json.loads(path.read_text())["busy"])

    def rejected(self, **kwargs):
        nonce=self.data['nonce']
        path=Path(self.data['data'])/(nonce+'.json')
        path.write_text(json.dumps(self.base|dict(action="start")|kwargs))
        return self.call("request",nonce)["problem"]

    def test_two_panels_cannot_duplicate(self):
        self.steps(P)
        (self.p/"slow").touch()
        job=self.send("start")
        self.assertTrue(self.call("sync","")["job"]["busy"])
        self.assertIn("已在运行",self.rejected())
        time.sleep(.5)
        self.send("stop",key=job["key"])
        self.wait(True)

    def test_project_config_and_missing_tab(self):
        root=Path(self.data["data"])
        (root/"preferences.json").write_text('{"plan_gate":false}')
        (root/"models.json").write_text("bad")
        view=self.call("load","chat-"+"a"*32)
        self.assertTrue(view['gate'])
        self.assertIn("上次对话",view["warning"])
        self.assertIn("项目配置",view["warning"])
        self.assertEqual((root/"models.json").read_text(),"bad")
        self.assertEqual(view["routes"], self.data["routes"])

    def test_missing_backend_before_start(self):
        (self.p.parent/"agy").unlink()
        self.assertIn("未找到 agy",self.rejected())
        self.assertFalse((self.p/".herdr-flow").exists())
        self.assertFalse(Path(self.data["jobPath"]).exists())

    def test_effort_picker_exposes_only_explicit_levels(self):
        self.env["CODEX_HOME"] = str(self.p.parent)
        config=self.p.parent/"config.toml"
        config.write_text('model="gpt-6.2-astra"\nmodel_reasoning_effort="xhigh"\nprofile="local"\n'
                          '[profiles.local]\nmodel="gpt-6.2-sol"\nmodel_reasoning_effort="high"\n')
        metadata=self.call("load","")
        self.assertTrue(all(c["effort"] for m in metadata["models"] for c in m["choices"]))
        self.assertTrue(any(m["route"]=="codex:default" and not m["choices"] for m in metadata["models"]))
        self.assertEqual(metadata["codexEffort"], "high" if sys.version_info >= (3,11) else "")
        self.assertEqual(metadata["codexModel"], "codex:gpt-6.2-sol" if sys.version_info >= (3,11) else "")
        config.write_text('model="unknown"\nmodel_reasoning_effort="invalid"\n')
        metadata=self.call("load","")
        self.assertEqual(metadata["codexModel"], "")
        self.assertEqual(metadata["codexEffort"], "")
        config.write_text('bad = [')
        self.assertEqual(self.call("load","")["codexEffort"], "")

    def test_saved_effort_after_codex_cache_change(self):
        self.env["CODEX_HOME"] = str(self.p.parent)
        cache = self.p.parent / "models_cache.json"
        model = "gpt-6.2-sol"
        base = "codex:" + model
        routes = dict(self.base["routes"], plan=base+"@max")
        self.send("save", routes=routes)
        for levels in ([], ["low", "medium"]):
            cache.write_text(json.dumps({"models":[{"slug":model,"supported_reasoning_levels":levels}]}))
            self.data = self.call("load", "")
            self.assertEqual(self.data["routes"]["plan"], base+"@max")
            item = next(m for m in self.data["models"] if m["route"] == base)
            self.assertEqual([c["effort"] for c in item["choices"]], levels)
            self.assertIn("未列出 max", self.rejected(routes=routes))
            self.assertFalse(Path(self.data["jobPath"]).exists())
        self.steps(["codex", model, "ready"])
        self.send("start", routes=dict(routes, plan=base))
        self.assertEqual(self.wait()["stage"], "confirm")

    def test_custom_app_home_and_separate_projects(self):
        other=self.p.parent/"配置路径"
        self.env["HERDR_APP_HOME"]=str(other)
        snap=self.call("load","")
        self.assertTrue(Path(snap["data"]).is_relative_to(other.resolve()))
        self.p=self.p.parent/"另外的项目"
        self.p.mkdir()
        self.assertNotEqual(self.call("load","")["data"],snap["data"])

    def test_available_client_default(self):
        self.assertTrue({"agy:default","codex:default","gemini:default","claude:default"}.issubset(m["route"] for m in self.data["models"]))
        self.steps(["codex","default","ready"])
        self.send("start",mode="ask",route="codex:default")
        self.assertEqual(self.wait()["stage"],"complete")

    def test_external_aris_symlink(self):
        (self.p/".aris").symlink_to(self.p.parent)
        self.assertIn("真实记录目录",self.rejected())
        self.assertFalse((self.p.parent/"workbench").exists())

    def test_invalid_progress_backed_up(self):
        job=Path(self.data["jobPath"])
        job.write_text("partial")
        self.assertFalse(self.call("load","active")["job"]["busy"])
        self.assertIn("备份",json.loads(job.read_text())["error"])
        self.assertEqual(next(job.parent.glob("job-invalid-*.json")).read_text(),"partial")

    def test_one_client_team(self):
        self.steps(["codex","default","ready"], ["codex","default","done"], ["codex","default","approve"])
        self.base["routes"]=dict.fromkeys(self.base["routes"],"codex:default")
        self.send("start")
        self.assertEqual(self.wait()["stage"],"confirm")
        self.send("approve")
        self.assertEqual(self.wait()["stage"],"complete")

    def launch_question(self, *more, auto=False):
        self.steps(P, [*B[:2],"needs_input","应用已构建。","要部署到哪里？",["本机","已有 VPS","已有 VPS",""]], *more)
        self.send("start",gate=not auto)
        d=self.wait()
        if not auto:
            self.assertEqual(d["stage"],"confirm")
            self.send("approve")
            d=self.wait()
        self.assertEqual(d["stage"],"input")
        self.assertFalse(self.data["job"]["busy"])
        self.assertTrue(self.data["job"]["waiting"])
        return d

    def respond(self,action="answer",text="",**kw):
        self.send(action,text=text,questionId=self.data["detail"]["question"]["id"],**kw)
        return self.wait()

    def test_interactive_reopen_multiple_answers_and_review(self):
        one=self.launch_question([*B[:2],"needs_input","保留了构建产物","服务器别名是什么？",[]],B,R)
        self.assertEqual(one["question"]["options"],["本机","已有 VPS"])
        self.assertNotIn("product.txt",[p.name for p in self.p.iterdir()])
        self.data=self.call("load","active")
        self.assertEqual(self.data["detail"],one)
        two=self.respond(text="已有 VPS")
        self.assertNotEqual(two["question"]["id"],one["question"]["id"])
        self.assertFalse((self.p/"product.txt").exists())
        final=self.respond(text="staging-local")
        self.assertEqual((final["id"],final["stage"]),(one["id"],"complete"))
        self.assertEqual([m["text"] for m in final["messages"] if m["role"]=="user"],["测试","已有 VPS","staging-local"])
        runs=self.p/".herdr-flow/runs"/one["id"]
        for pattern in ("04-build-*/prompt.txt","05-review-*/prompt.txt"):
            prompt=next(runs.glob(pattern)).read_text()
            self.assertIn("已有 VPS",prompt)
            self.assertIn("staging-local",prompt)
        self.assertEqual(len((self.p/"calls").read_text().splitlines()),5)

    def test_no_blank_stale_or_secret_answers(self):
        one=self.launch_question(B,R,auto=True)
        args=dict(id=one["id"],action="answer",token=one["token"],questionId=one["question"]["id"])
        for amendment in (dict(text="  "),dict(token="old"),dict(questionId="stale"),dict(text="密码=example123"),dict(action="allow_once")):
            self.assertTrue(self.rejected(**(args|amendment)))
        self.send("resume")
        self.assertEqual(self.wait(True)["stage"],"input")
        self.assertEqual(self.respond(text="仅本机")["stage"],"complete")
        self.assertTrue(self.rejected(**args))
        self.assertEqual(len((self.p/"calls").read_text().splitlines()),4)

    def test_separate_consent_and_no_reuse(self):
        self.launch_question([*B[:2],"confirm_action","已就绪","是否发布到演示环境？",["yes"]],B,R)
        q=self.respond(text="演示环境")
        self.assertEqual(q["question"]["kind"],"confirm_action")
        self.assertEqual(q["question"]["options"],[])
        self.assertTrue(self.rejected(id=q["id"],token=q["token"],action="answer",questionId=q["question"]["id"],text="yes"))
        done=self.respond("allow_once")
        self.assertEqual(done["stage"],"complete")
        run=self.p/".herdr-flow/runs"/q["id"]
        self.assertIn("本轮调度器单次授权", next(run.glob("04-build-*/prompt.txt")).read_text())
        self.assertNotIn("本轮调度器单次授权", next(run.glob("05-review-*/prompt.txt")).read_text())

    def test_stop_at_question(self):
        self.launch_question(B,R)
        self.assertEqual(self.respond("end_input")["stage"],"cancelled")
        self.assertFalse((self.p/"product.txt").exists())
        self.assertEqual(len((self.p/"calls").read_text().splitlines()),2)

    def test_question_returns_to_reviewer(self):
        self.steps(P,B,[*R[:2],"needs_input","已检查改动","验收针对哪个环境？",["测试","本地"]], R)
        self.send("start",gate=False)
        self.assertEqual(self.wait()["question"]["role"],"review")
        self.assertEqual(self.respond(text="本地")["stage"],"complete")
        self.assertEqual((self.p/"calls").read_text().count("codex"),1)

    def test_solver_question_and_old_paused_task(self):
        self.steps(P,[*B[:2],"escalate"],[*R[:2],"needs_input","已排查","请提供环境名称",[],"writable"],
                   [*R[:2],"blocked"], [*R[:2],"done"], R)
        self.send("start",gate=False)
        self.assertEqual(self.wait()["question"]["role"],"solve")
        self.assertEqual(self.respond(text="本地环境")["stage"],"paused")
        self.send("resume",text="本地依赖已经就绪")
        done=self.wait()
        self.assertEqual(done["stage"],"complete")
        p=next((self.p/".herdr-flow/runs"/done["id"]).glob("05-solve-*/prompt.txt"))
        self.assertIn("本地依赖已经就绪",p.read_text())

    def test_direct_edit_defer_deny(self):
        self.steps([*B[:2],"needs_input","请问目标目录？"],[*B[:2],"confirm_action","已检查","能否覆盖已有配置？",[]],B)
        opts=dict(mode="edit",route=self.base["routes"]["build"])
        self.send("start",**opts)
        d=self.wait()
        self.assertEqual(d["question"]["question"],"请问目标目录？")
        self.assertEqual(self.respond(text="示例目录",**opts)["question"]["kind"],"confirm_action")
        last=self.respond("decline",**opts)
        self.assertEqual(last["stage"],"complete")
        self.assertIn("跳过",last["messages"][-2]["text"])
        self.assertEqual(d["id"],last["id"])

    def test_solo_end_never_runs_again(self):
        self.steps([*B[:2],"needs_input","示例项目放在哪里？"],B)
        opts=dict(mode="edit",route=self.base["routes"]["build"])
        self.send("start",**opts)
        self.assertEqual(self.wait()["stage"],"input")
        self.assertEqual(self.respond("end_input",**opts)["stage"],"cancelled")
        self.send("resume",**opts)
        self.assertEqual(self.wait(True)["stage"],"cancelled")
        self.assertFalse((self.p/"product.txt").exists())

    def test_partial_execution_preserves_answer_after_failure(self):
        self.launch_question([*B[:2],"invalid"],B,R)
        d=self.data["detail"]
        self.send("answer",questionId=d["question"]["id"],text="只运行本地测试")
        self.assertEqual(self.wait(True)["stage"],"build")
        self.send("resume",text="")
        self.assertEqual(self.wait()["stage"],"complete")
        prompt=next((self.p/".herdr-flow/runs"/d["id"]).glob("03-build-*/prompt.txt"))
        self.assertIn("只运行本地测试",prompt.read_text())

    def test_create_project_is_empty_and_non_destructive(self):
        from desktop import create_project
        folder=Path(create_project(self.p, " 新的 Project + 2 ")["folder"])
        self.assertEqual(folder,self.p.resolve()/"新的 Project + 2")
        self.assertEqual(list(folder.iterdir()),[])
        (folder/"example").write_text("keep")
        for name in ["新的 Project + 2","..","../else","/absolute","",".","a/b","a\nb"]:
            with self.assertRaises(ValueError):
                create_project(self.p,name)
        self.assertEqual((folder/"example").read_text(),"keep")

    def test_many_conversations_isolated_by_project(self):
        self.steps(P,P,P)
        ids=[]
        for i in range(3):
            self.send("start",text="项目 A 提问 "+str(i),mode="ask",route=self.base["routes"]["plan"])
            ids.append(self.wait()["id"])
        self.assertEqual({v["id"] for v in self.call("load","")["items"]},set(ids))
        old=self.p
        self.p=self.p.parent/"子目录"/self.p.name
        self.p.mkdir(parents=True)
        self.data=self.call("load","")
        self.assertEqual(self.data["items"],[])
        self.steps(P)
        self.send("start",text="项目 B 的第一条",mode="ask",route=self.base["routes"]["plan"])
        self.assertNotIn(self.wait()["id"],ids)
        self.assertNotIn("detail",self.call("load",ids[0]))
        self.p=old
        self.assertEqual(self.call("load",ids[1])["detail"]["messages"][0]["text"],"项目 A 提问 1")

    def test_trash_whole_thread_and_restore(self):
        self.steps(P,B,R,P)
        self.send("start",gate=False)
        first=self.wait()
        self.send("follow",text="第二轮")
        last=self.wait()
        self.assertEqual(last["stage"],"confirm")
        preview=self.call("trash-preview",first["id"])
        self.assertEqual(preview["ids"],[first["id"],last["id"]])
        self.assertEqual(preview,self.call("trash-preview",last["id"]))
        state=self.p/".herdr-flow/runs"/first["id"]/"state.json"
        original=state.read_bytes()
        key=last["id"]+":"+preview["signature"]
        moved=self.call("trash",key)
        self.assertIn("problem",self.call("trash",key))
        for run in ("active",first["id"],last["id"]):
            snap=self.call("sync",run)
            self.assertEqual(snap["items"],[])
            self.assertNotIn("detail",snap)
            self.assertEqual(len(snap["trash"]),1)
        nonce=self.data["nonce"]
        (Path(self.data["data"])/(nonce+".json")).write_text(json.dumps(dict(self.base,action="approve",id=last["id"],token=last["token"])))
        self.assertIn("回收站",self.call("request",nonce)["problem"])
        self.assertEqual(state.read_bytes(),original)
        self.assertEqual((self.p/"product.txt").read_text(),"changed")
        self.assertEqual(self.call("restore",moved["key"])["ids"],preview["ids"])
        self.assertEqual(self.call("load",last["id"])["detail"],last)
        self.assertEqual(self.call("load",first["id"])["detail"],first)
        self.assertEqual(self.call("sync","")["trash"],[])
        self.assertIn("problem",self.call("restore",moved["key"]))

    def test_trash_stale_confirmation_and_project_scope(self):
        self.steps(P,P)
        self.send("start",mode="ask",route=self.base["routes"]["plan"])
        run=self.wait()["id"]
        key=run+":"+self.call("trash-preview",run)["signature"]
        self.send("reply",mode="ask",route=self.base["routes"]["plan"],text="继续")
        second=self.wait()
        self.assertIn("已更新",self.call("trash",key)["problem"])
        self.assertEqual(self.call("sync",run)["detail"],second)
        key=run+":"+self.call("trash-preview",run)["signature"]
        row=self.call("trash",key)
        self.assertFalse((self.p/".herdr-flow").exists())
        old=self.p
        self.p=old.parent/"other"/old.name
        self.p.mkdir(parents=True)
        self.assertIn("problem",self.call("restore",row["key"]))
        self.assertIn("problem",self.call("trash",key))
        self.assertEqual(self.call("load","")["trash"],[])
        self.p=old
        self.assertIn("ids",self.call("restore",row["key"]))
        self.assertEqual(self.call("sync",run)["detail"],second)

    def test_trash_branch_isolation_and_parent_navigation(self):
        self.steps(P,B,R,P,P)
        self.send("start",gate=False)
        root=self.wait()["id"]
        self.send("follow",text="左分支")
        left=self.wait()["id"]
        self.data=self.call("sync",root)
        self.send("follow",text="右分支")
        right=self.wait()["id"]
        def remove(run):
            prev=self.call("trash-preview",run)
            self.assertEqual(prev["ids"],[run])
            return self.call("trash",run+":"+prev["signature"])["key"]
        lkey=remove(left)
        self.assertEqual(self.call("trash-preview",right)["ids"],[right])
        self.assertEqual(self.call("sync",right)["detail"]["parent"],root)
        rkey=remove(root)
        self.assertFalse(self.call("sync",right)["detail"]["parent"])
        self.assertEqual([i["id"] for i in self.call("sync","")["items"]],[right])
        self.call("restore",rkey)
        self.call("restore",lkey)
        self.assertEqual(self.call("sync",right)["detail"]["parent"],root)
        self.assertEqual(len(self.call("sync","")["items"]),3)

    def test_trash_busy_invalid_path_and_integrity(self):
        import fcntl
        self.steps(P)
        self.send("start")
        run=self.wait()["id"]
        key=run+":"+self.call("trash-preview",run)["signature"]
        store=Path(self.data["data"])
        for path in (store/"worker.lock",self.p/".herdr-flow/run.lock"):
            with path.open("a") as f:
                fcntl.flock(f,fcntl.LOCK_EX)
                self.assertIn("运行任务",self.call("trash",key)["problem"])
        for arg in (run,"../state.json","chat-","",run+":incorrect"):
            self.assertIn("problem",self.call("trash",arg))
        self.assertEqual(len(self.call("sync","")["items"]),1)
        target=self.p/"dont-touch"
        target.write_text("[]")
        (store/"trash.json").symlink_to(target)
        self.assertIn("problem",self.call("trash",key))
        self.assertEqual(target.read_text(),"[]")

    def delayed_clients(self):
        # Per-provider barriers, never share the sequential mock's scenario file.
        for provider in ("codex","agy","claude","gemini"):
            path=self.p.parent/provider
            path.write_text(FAKE.replace("plan = Path('scenario.json')",'''import time
Path(name+".entered").touch()
end=time.monotonic()+14
while Path(name+".hold").exists() and time.monotonic()<end:
    time.sleep(.03)
plan=Path(name+".json")'''))
            (self.p/(provider+".json")).write_text(json.dumps([[provider,"default","ready","答复来自 "+provider]]))

    def job_until(self, key, done=True):
        end=time.monotonic()+9
        while time.monotonic()<end:
            rec=json.loads(Path(self.data["jobPath"]).read_text())
            job=next(j for j in rec["jobs"] if j["key"]==key)
            if job["busy"]!=done:return job
            time.sleep(.04)
        self.fail("任务状态超时")

    def test_parallel_four_agents_cancel_just_one(self):
        self.delayed_clients()
        names=["codex","agy","claude","gemini"]
        for name in names:(self.p/(name+".hold")).touch()
        job=self.send("parallel",mode="ask",parallel=[name+":default" for name in names])
        all_jobs=[job,*job["siblings"]]
        self.assertEqual(len(set(j["run"] for j in all_jobs)),4)
        try:
            end=time.monotonic()+6
            while len(list(self.p.glob("*.entered")))<4 and time.monotonic()<end:time.sleep(.03)
            self.assertEqual(len(list(self.p.glob("*.entered"))),4)
            snap=self.call("sync",job["run"])
            self.assertEqual(snap["job"]["key"],job["key"])
            self.assertEqual(len(snap["jobs"]),4)
            self.assertEqual(len(set(row["batch"] for row in snap["items"])),1)
            self.assertEqual({row["agent"] for row in snap["items"]},set(names))
            self.assertIn("运行任务",self.call("trash",job["run"]+":x")["problem"])
            self.send("stop",key=job["key"])
            self.assertIn("已停止",self.job_until(job["key"])["error"])
            self.assertEqual(len(self.call("sync","")["jobs"]),3)
        finally:
            for name in names:(self.p/(name+".hold")).unlink(missing_ok=True)
        for j,name in zip(all_jobs[1:],names[1:]):
            self.assertNotIn("error",self.job_until(j["key"]))
            d=self.call("sync",j["run"])["detail"]
            self.assertEqual(d["route"],name+":default")
            self.assertEqual(d["messages"][-1]["text"],"答复来自 "+name)
        self.assertFalse(self.call("sync","")["jobs"])

    def test_parallel_queue_single_writer(self):
        self.delayed_clients()
        for name in ("codex","claude"):
            (self.p/(name+".json")).write_text(json.dumps([[name,"default","done"]]))
        hold=self.p/"codex.hold";hold.touch()
        a=self.send("start",mode="edit",route="codex:default")
        try:
            b=self.send("start",mode="edit",route="claude:default",text="另一项任务")
            self.assertTrue(b["queued"])
            c=self.send("start",mode="ask",route="gemini:default")
            self.assertNotIn("error",self.job_until(c["key"]))
            self.assertFalse((self.p/"claude.entered").exists())
            self.assertEqual(len(self.call("sync","")["jobs"]),2)
            self.assertTrue((self.p/"codex.entered").exists())
        finally:hold.unlink(missing_ok=True)
        self.assertNotIn("error",self.job_until(a["key"]))
        self.assertNotIn("error",self.job_until(b["key"]))
        self.assertTrue((self.p/"claude.entered").exists())

    def test_parallel_explicit_handoff(self):
        self.delayed_clients()
        a=self.send("parallel",mode="ask",parallel=["codex:default","gemini:default","claude:default"])
        for j in [a,*a["siblings"]]: self.assertNotIn("error",self.job_until(j["key"]))
        self.data=self.call("sync",a["run"])
        self.send("follow",mode="team",text="汇总成方案",refs=[a["siblings"][0]["run"]],gate=True)
        d=self.wait()
        self.assertEqual(d["stage"],"confirm")
        self.assertEqual(d["parent"],a["run"])
        prompt=next((self.p/".herdr-flow/runs"/d["id"]).glob("*/prompt.txt")).read_text()
        for name in ["codex","gemini"]:self.assertIn("答复来自 "+name,prompt)
        self.assertNotIn("答复来自 claude",prompt)
        self.assertFalse((self.p/"product.txt").exists())

    def test_parallel_bad_targets_rejected_before_start(self):
        for names in (["codex:default"],["codex:default","codex:other"],["codex:default","unknown:default"]):
            self.assertTrue(self.rejected(action="parallel",mode="ask",parallel=names))
        self.assertTrue(self.rejected(action="parallel",mode="edit",parallel=["codex:default","agy:default"]))
        (self.p.parent/"claude").unlink()
        self.assertIn("未找到",self.rejected(action="parallel",mode="ask",parallel=["codex:default","claude:default"]))
        self.assertFalse(self.call("sync","")["items"])
