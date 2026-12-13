"""One per-installation macOS launch agent. Only the fixed tick entry point runs."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import plistlib
import subprocess


def definition(store, home):
    key = hashlib.sha256(os.fsencode(store)).hexdigest()[:16]
    label = "io.herdr.fugue.timer." + key
    path = home / "Library/LaunchAgents" / (label + ".plist")
    if path.resolve() != path:
        raise ValueError("定时服务路径含符号链接，请检查 LaunchAgents 目录")
    # All project paths, prompts, CLI settings and run logs stay in the private store.
    spec = dict(Label=label, ProgramArguments=[str(store / "engine/flow"), "desktop", "tick"],
                StartInterval=60, ProcessType="Background")
    return path, spec


def _ctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=5)


def _domain():
    return f"gui/{os.getuid()}"


def _owned(path, spec):
    if not path.exists():
        return False
    if plistlib.loads(path.read_bytes()) != spec:
        raise ValueError("已存在不同的同名定时服务，保留原文件。请检查 " + str(path))
    return True


def ready(store):
    path, spec = definition(store, Path.home())
    return _owned(path, spec) and _ctl("print", _domain()+"/"+spec["Label"]).returncode == 0


def ensure(store):
    path, spec = definition(store, Path.home())
    flow = store / "engine/flow"
    if not flow.is_file() or flow.resolve() != flow or not os.access(flow, os.X_OK):
        raise ValueError("请先安装赋格并检查工作流入口的执行权限")
    if ready(store):
        return
    created = not path.exists()
    if created:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            plistlib.dump(spec, stream)
    try:
        result = _ctl("bootstrap", _domain(), str(path))
        if result.returncode and not ready(store):
            raise ValueError("无法启动定时服务，请检查系统设置中的后台项目。" + result.stderr.strip()[:160])
    except Exception:
        if created:
            path.unlink(missing_ok=True)
        raise


def remove(store, home):
    path, spec = definition(store, home)
    if not _owned(path, spec):
        return
    target = _domain()+"/"+spec["Label"]
    if _ctl("print", target).returncode == 0:
        result = _ctl("bootout", _domain(), str(path))
        if result.returncode:
            raise ValueError("无法卸载定时服务。" + result.stderr.strip()[:160])
    path.unlink()
