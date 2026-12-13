"""Opt-in macOS test. A temporary launchd job invokes a fake CLI, then is removed."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "extension/data/fg-studio/engine"
if sys.platform != "darwin":
    sys.exit("需要 macOS 和已登录的桌面会话")
with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp:
    home = Path(tmp).resolve()
    engine = home / "app/data/fg-studio/engine"
    shutil.copytree(source, engine)
    sys.path.insert(0, str(engine))
    import schedules
    import timer_agent
    from aris_bridge import write
    from desktop import Workspace
    project = home / "模拟项目"
    project.mkdir()
    bin_dir = home / "bin"
    bin_dir.mkdir()
    cli = bin_dir / "codex"
    cli.write_text("#!" + sys.executable + """
import json, sys, time
from pathlib import Path
prompt = sys.stdin.read()
assert sys.argv[1] == "exec" and "read-only" in sys.argv and "模拟指令" in prompt and "之前的实验" in prompt
time.sleep(1)
Path(sys.argv[sys.argv.index("-o")+1]).write_text(json.dumps(dict(status="ready",summary="模拟成功")))
""")
    cli.chmod(0o700)
    env = {"HOME":str(home),"PATH":str(bin_dir)+":"+str(Path(sys.executable).parent)+":/usr/bin:/bin"}
    definition = timer_agent.definition
    def isolated(store, user):
        path, spec = definition(store,user)
        assert path.is_relative_to(home) and store == engine.parent
        spec["EnvironmentVariables"] = env
        spec["StandardErrorPath"] = str(home/"error.log")
        spec["StandardOutPath"] = str(home/"tick.log")
        return path,spec
    with patch.dict(os.environ,env),patch("timer_agent.definition",side_effect=isolated):
        ws = Workspace(project)
        assert shutil.which("codex") == str(cli)
        path,spec=isolated(ws.data.parent,home)
        try:
            thread="chat-"+"a"*32
            transcript=ws.state_file(thread)
            transcript.parent.mkdir(parents=True)
            write(transcript,dict(mode="ask",route="codex:default",task="测试",next="complete",
                                  messages=[dict(role="user",text="之前的实验")]))
            result=schedules.change(ws,dict(op="create",thread=thread,rule=dict(kind="interval",minutes=1),
                task=dict(action="start",mode="ask",route="codex:default",text="模拟指令")),now=int(time.time())-61)
            assert not result["warning"],result
            print("Temporary launchd service ready. Waiting for a real minute tick.",flush=True)
            deadline=time.monotonic()+100
            while time.monotonic()<deadline:
                jobs=ws.jobs()
                if jobs and not jobs[0]["busy"]:
                    assert len(jobs)==1 and not jobs[0].get("error"),jobs
                    assert jobs[0]["run"]==thread and len(ws.records())==1
                    assert ws.detail(thread)["messages"][-1]["text"]=="模拟成功"
                    print("LAUNCHD TICK PASS",flush=True)
                    break
                time.sleep(1)
            else:
                for log in home.glob("*.log"):
                    print(log.read_text()[:500])
                raise TimeoutError("No run")
        finally:
            timer_agent.remove(ws.data.parent,home)
            assert not path.exists()
            assert timer_agent._ctl("print", timer_agent._domain()+"/"+spec["Label"]).returncode != 0
            print("Temporary service removed.",flush=True)
