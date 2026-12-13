"""FUGUE extension manager. Operates only on a fixed list of extension paths."""
from pathlib import Path
import os, sys, shutil, json, hashlib, tempfile, fcntl, time, contextlib, shlex, uuid
REPOSITORY="https://github.com/Haaarleyyy/herdr-fugue.git"
BRANCH="main"
MODS="agents changes confirm files help machine-add menu new-menu peek picker preview prompt rail sheet-pane sheet-side sheet-tabs toast worktree studio".split()
STORE="data/fg-studio"
TARGETS=[STORE+"/engine", *["mods/fg-"+n for n in MODS], "layouts/fugue-desktop.json"]
RECEIPT=STORE+"/installed.json"
ID="fugue-herdr-extension"
def check(condition,message):
    if not condition:raise ValueError(message)
def safe(root,name):
    p=root/name
    check(p.resolve()==p and p.is_relative_to(root) and ".." not in p.parts, "遇到符号链接或越界路径，已停止操作。")
    return p
def read(p):
    return json.loads(p.read_text(encoding="utf-8"))
def validate_source(tree):
    result={}
    for path in tree.rglob("*"):
        check(not path.is_symlink(),"扩展源码含符号链接，无法继续。")
        if path.is_dir():continue
        name=path.relative_to(tree).as_posix()
        check(any(name==k or name.startswith(k+"/") for k in TARGETS),"扩展路径无效")
        result[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    base=STORE+"/engine/"
    check("mods/fg-studio/schedules.js" in result, "缺少定时任务组件")
    check("mods/fg-new-menu/update.js" in result, "缺少版本更新组件")
    for filename in ("installer.py","updater.py","schedules.py","timer_agent.py","flow","workflow.py","desktop.py","dispatch.py","orchestra.py","providers.py","models.json",
                     "aris_bridge.py","tui.py","questions.py","activity.py","catalog.py","agy_acp.py"):
        check(base+filename in result, "源码缺失 "+filename)
    check(result.get(base+"vendor/superaris-0.1.0-py3-none-any.whl")=="89df05ee5ac12d5d097318087f1d533d75ccab99704a62391b30d499f654c7b4",
          "SuperARIS 依赖缺失或不完整，请重新下载源码。")
    return result

def copy_source(source,stage):
    for name in TARGETS:
        src=safe(source,name)
        dest=stage/name
        check(src.exists(),"缺少源码文件 "+name)
        dest.parent.mkdir(parents=True,exist_ok=True)
        if src.is_dir():
            check((src/("flow" if name==STORE+"/engine" else "main.js")).is_file(), "组件不完整 "+name)
            shutil.copytree(src,dest,symlinks=True,ignore=shutil.ignore_patterns("__pycache__","*.pyc",".DS_Store","jsconfig.json","*.d.ts"))
        else:
            shutil.copy2(src,dest)
    return validate_source(stage)

def changed_targets(before,after):
    paths={p for p in before.keys() | after.keys() if before.get(p)!=after.get(p)}
    return {name for name in TARGETS if any(p==name or p.startswith(name+"/") for p in paths)}

def ensure_idle(root,stack):
    for p in safe(root,STORE).glob("*/worker.lock"):
        check(p.resolve()==p,"任务锁路径异常。")
        lock=stack.enter_context(p.open("rb"))
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError("还有赋格任务正在运行。请等任务完成后重试。")
def check_remove(root,home):
    shared=root/"shared.json"
    if shared.is_file():
        state=read(shared)
        check(state.get("layout")!="fugue-desktop","请先在 Herdr 中关闭赋格对话标签，切换到其他布局，再移除。")
    flow=str(root/STORE/"engine/flow")
    for config in (home/".claude/settings.json",home/".gemini/antigravity-cli/settings.json"):
        if config.is_file():
            try: hook=read(config).get("statusLine")
            except (ValueError,AttributeError):hook=config.read_text()
            check(shlex.quote(flow)+" usage-helper capture-" not in str(hook) and flow+" usage-helper capture-" not in str(hook),
                  "请在模型用量页面关闭赋格的状态栏采集，再移除扩展。")

def manage(root,home,action,resources,move=os.replace,*,revision="",expected=None):
    root=root.absolute()
    check(action in ("install","remove"),"无效操作。")
    check(root==root.resolve() and (root/"layouts/main.json").is_file(),"找不到标准 Herdr 配置，请先启动一次 Herdr 桌面版。自定义配置路径需为真实目录。")
    tree=resources/"extension"
    with contextlib.ExitStack() as stack:
        # A directory lock serializes two simultaneous installer launches.
        fd=os.open(root,os.O_RDONLY)
        stack.callback(os.close,fd)
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError("另一个安装程序正在工作。")
        receipt=safe(root,RECEIPT)
        previous=read(receipt) if receipt.is_file() else {}
        owned=previous.get("id")==ID and previous.get("targets")==TARGETS
        check(not receipt.exists() or owned,"安装记录无法识别，已保留原文件。")
        if action=="remove":
            check(owned,"当前未安装此扩展。")
            check_remove(root,home)
        if owned:
            lock=stack.enter_context(safe(root,STORE+"/schedules.lock").open("a"))
            try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise ValueError("定时任务正在调度，请稍后重试。")
        ensure_idle(root,stack)
        for name in TARGETS:
            dst=safe(root,name)
            check(not dst.exists() or owned, "发现同名文件，未覆盖原有配置。请先检查 "+name)
        backup=safe(root,STORE+"/backups/"+time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:8])
        with tempfile.TemporaryDirectory(prefix=".fg-stage-",dir=root) as tmp:
            stage=Path(tmp)/"new"
            unchanged=set()
            if action=="install":
                after=copy_source(tree,stage)
                if expected is not None:
                    # A fetch/merge may take time. Recheck the live inputs under the install lock.
                    before=copy_source(root,Path(tmp)/"current")
                    check((previous,before)==expected,"本机版本已变化，请重新检查更新。")
                    unchanged=set(TARGETS)-changed_targets(before,after)
                (stage/STORE/"engine/flow").chmod(0o755)
                (stage/RECEIPT).write_text(json.dumps(dict(id=ID,targets=TARGETS,version="1.7.0",revision=revision),indent=2))
            old=[];new=[]
            try:
                # An uninstall archives schedules so a later reinstall cannot replay them.
                extra=[STORE+"/schedules.json"] if action=="remove" else []
                for name in [*TARGETS,RECEIPT,*extra]:
                    dst=safe(root,name)
                    if dst.exists():
                        b=backup/name
                        b.parent.mkdir(parents=True,exist_ok=True)
                        if name in unchanged:
                            # Back up the full extension, but avoid reloading unchanged open views.
                            move(Path(tmp)/"current"/name,b)
                            continue
                        move(dst,b)
                        old.append((dst,b))
                    if action=="install":
                        dst.parent.mkdir(parents=True,exist_ok=True)
                        move(stage/name,dst)
                        new.append((dst,stage/name))
                if action=="remove":
                    sys.path.insert(0,str(resources/"extension"/STORE/"engine"))
                    try:
                        import timer_agent
                        timer_agent.remove(root/STORE,home)
                    finally:
                        sys.path.pop(0)
            except BaseException:
                for dst,src in reversed(new): os.replace(dst,src)
                for dst,b in reversed(old): os.replace(b,dst)
                raise
        msg="已移除扩展，对话与项目数据已保留。" if action=="remove" else "已安装赋格 1.7.0。"
        if old:msg+="\n上一版已备份到 "+str(backup)
        return msg
