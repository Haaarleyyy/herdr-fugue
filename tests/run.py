"""Run the CLI and desktop fixtures in a private copy outside the installed layout."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
tests=root/"tests"
with tempfile.TemporaryDirectory() as tmp:
    copy=Path(tmp)/"fixtures"
    shutil.copytree(root/"extension/data/fg-studio/engine", copy)
    for name in ("test_flow.py","test_desktop.py","test_schedules.py","test_orchestra.py","test_orchestra_review.py"):
        shutil.copy2(tests/name,copy/name)
    # Stable, simulated model names for protocol assertions, never used for installation.
    routes=dict(plan="agy:gemini-4-neon-high",build="codex:gpt-6.2-sol",review="agy:claude-opus-5-5-high",
                solve="agy:claude-opus-5-5-high",fallback="codex:gpt-6.2-astra")
    (copy/"models.json").write_text(json.dumps(routes))
    (copy/"flow").chmod(0o755)
    env=dict(os.environ,HOME=tmp,PATH=str(Path(sys.executable).parent)+os.pathsep+os.environ["PATH"])
    env.pop("HERDR_APP_HOME",None)
    for cwd,units in [(tests,["test_manage","test_usage","test_updater"]),(copy,["test_desktop","test_schedules","test_flow","test_orchestra","test_orchestra_review"])]:
        subprocess.run([sys.executable,"-B","-m","unittest","-v",*units],cwd=cwd,env=env,check=True)
