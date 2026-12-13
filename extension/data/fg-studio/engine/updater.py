"""Fetch one pinned FUGUE branch. Never checkout, reset or run a remote installer."""
from pathlib import Path
import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from installer import (BRANCH, REPOSITORY, ID, RECEIPT, STORE, TARGETS, changed_targets,
                       check, copy_source, manage, read, safe, validate_source)

REF = "refs/heads/" + BRANCH
SHA = re.compile("[0-9a-f]{40}")


def git(cwd, *args, timeout=20, problem="无法读取更新内容，请重新检查。"):
    # Do not inherit a project Git directory, URL rewrites, filters, hooks or credentials.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https")
    try:
        result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args],
                                cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise ValueError("未找到 Git，请先安装 Git。") from None
    check(result.returncode == 0, problem)
    return result.stdout


def latest(cwd):
    output = git(cwd, "ls-remote", "--exit-code", "--refs", REPOSITORY, REF,
                 problem="无法连接 GitHub 或找不到 main 分支，请检查网络后重试。")
    fields = output.decode().split()
    check(len(fields) == 2 and fields[1] == REF and SHA.fullmatch(fields[0]),
          "远端返回的版本信息无效。")
    return fields[0]


def snapshot(repo, revision, dest):
    # Read blobs without checkout or extractall. Reject new install targets and links.
    raw = git(repo, "archive", "--format=tar", revision + ":extension")
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for entry in archive:
            if entry.isdir():
                continue
            name = entry.name
            check(entry.isfile() and Path(name).as_posix() == name and
                  any(name == target or name.startswith(target + "/") for target in TARGETS),
                  "新版扩展目录结构已变化，请使用新版安装程序。")
            path = safe(dest, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                shutil.copyfileobj(archive.extractfile(entry), f)


def merge(repo, current, target, tree):
    base, incoming = repo / "base", repo / "incoming"
    snapshot(repo, current, base)
    snapshot(repo, target, incoming)
    names = {p.relative_to(folder) for folder in (base, incoming)
             for p in folder.rglob("*") if p.is_file()}
    for name in sorted(names):
        old, local, new = (folder / name for folder in (base, tree, incoming))
        a, b, c = (p.read_bytes() if p.is_file() else None for p in (old, local, new))
        if a == c or b == c:
            continue
        if a != b:
            problem = f"本地改动与新版冲突，已停止更新。请检查 {name}"
            check(None not in (a, b, c) and all(b"\x00" not in data for data in (a, b, c)), problem)
            c = git(repo, "merge-file", "-p", str(local), str(old), str(new), problem=problem)
        if c is None:
            local.unlink()
        else:
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(c)


def verify(tree, changes):
    for p in tree.rglob("*"):
        if p.is_file() and p.suffix == ".py":
            compile(p.read_bytes(), str(p), "exec")
        elif p.is_file() and p.suffix == ".json":
            read(p)
    flow = tree / STORE / "engine/flow"
    check(subprocess.run(["/bin/sh", "-n", flow], capture_output=True).returncode == 0,
          "新版启动脚本校验失败。")
    deadline = time.monotonic() + 90
    for name in sorted(changes):
        if not name.startswith("mods/"):
            continue
        check(shutil.which("herdr-app"), "缺少 herdr-app，无法校验新版界面。")
        remaining = deadline - time.monotonic()
        check(remaining > 0, "新版界面校验超时，请重试。")
        # Herdr writes jsconfig.json and editor typings next to the checked mod.
        preview = tree.parent / "preview" / name
        shutil.copytree(tree / name, preview)
        result = subprocess.run(["herdr-app", "check", preview],
                                capture_output=True, timeout=min(remaining, 30))
        check(result.returncode == 0, f"新版界面校验未通过，已保留原版。请检查 {name}")


def apply(root, repo, receipt, target):
    current = receipt["revision"]
    git(repo, "init", "--bare", "-q")
    git(repo, "fetch", "--no-tags", "--no-recurse-submodules", REPOSITORY, REF,
        timeout=90, problem="下载失败，请检查网络后重试。")
    check(git(repo, "rev-parse", "FETCH_HEAD").decode().strip() == target,
          "远端版本已变化，请重新检查后再更新。")
    git(repo, "merge-base", "--is-ancestor", current, target,
        problem="远端历史已变化，无法安全升级。已保留当前版本。")
    tree = repo / "extension"
    before = copy_source(root, tree)
    merge(repo, current, target, tree)
    after = validate_source(tree)
    verify(tree, changed_targets(before, after))
    check(validate_source(tree) == after, "校验时文件发生变化，请重试。")
    return manage(root, Path.home(), "install", repo, revision=target, expected=(receipt, before))


def request(root, args):
    receipt = read(safe(root, RECEIPT))
    check(receipt.get("id") == ID and receipt.get("targets") == TARGETS,
          "无法识别本机安装记录，请从 main 分支重新安装。")
    current = receipt.get("revision") or ""
    check(SHA.fullmatch(current), "缺少版本记录，请从 main 分支的 Git 工作目录安装一次。")
    result = dict(branch=BRANCH, current=current)
    with tempfile.TemporaryDirectory(prefix="fugue-update-") as tmp:
        repo = Path(tmp).resolve()
        if args == ["check"]:
            target = latest(repo)
            return dict(result, latest=target, state="current" if target == current else "available")
        check(len(args) == 2 and args[0] == "apply" and SHA.fullmatch(args[1]), "请重新检查版本。")
        target = args[1]
        if target == current:
            return dict(result, latest=current, state="current")
        with safe(root, STORE + "/update.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("另一个更新正在进行，请稍后重试。") from None
            message = apply(root, repo, receipt, target)
        return dict(result, current=target, latest=target, state="updated", message=message)


def main():
    os.umask(0o077)
    root = Path(__file__).resolve().parents[3]
    try:
        result = request(root, sys.argv[1:])
    except subprocess.TimeoutExpired:
        result = dict(state="error", error="检查或下载超时，请稍后重试。")
    except (SyntaxError, json.JSONDecodeError, tarfile.TarError, UnicodeError):
        result = dict(state="error", error="更新文件格式异常，已保留当前版本。")
    except ValueError as exc:
        result = dict(state="error", error=str(exc)[:200])
    except OSError:
        result = dict(state="error", error="无法读写更新文件，请检查目录权限和剩余空间。")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
