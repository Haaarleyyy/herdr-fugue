"""Local, read-only quota adapters for Herdr. Emit only display metrics, never account identifiers."""
import json
import math
import os
import selectors
import shutil
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

HOME = Path.home()
DATA = Path(__file__).resolve().parents[2] / "data" / "fg-usage"
SETTINGS = {"claude": HOME / ".claude/settings.json", "agy": HOME / ".gemini/antigravity-cli/settings.json"}


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def numeric(val):
    return type(val) in (int, float) and math.isfinite(val)


def timestamp(raw):
    if isinstance(raw, str):
        try:
            raw = float(raw) if raw.isdigit() else datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    if not numeric(raw) or raw <= 0:
        return None
    return int(raw / 1000 if raw > 100000000000 else raw)


def window(group, label, remaining, reset, count=None, disabled=False):
    if numeric(remaining):
        percent = round(max(0, min(100, remaining)), 5)
    else:
        percent = None
    if disabled:
        percent, count = None, None
    return dict(group=group, label=label, pct=percent, reset=timestamp(reset),
                count=count if numeric(count) and count >= 0 else None, disabled=bool(disabled))


def plan_label(x):
    if not isinstance(x, str):
        return ""
    raw = " ".join(x.split())[:30]
    return {"prolite": "Pro Lite", "plus": "Plus", "pro": "Pro", "free": "Free",
            "enterprise": "Enterprise", "team": "Team", "business": "Business",
            "edu": "Edu", "unknown": ""}.get(raw.lower(), raw)


def cli_env():
    env = dict(os.environ)
    dirs = [HOME / ".local/bin", *sorted((HOME / ".nvm/versions/node").glob("*/bin"), reverse=True),
            Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin"), Path("/bin")]
    env["PATH"] = os.pathsep.join([str(p) for p in dirs if p.is_dir()] + [env.get("PATH", "")])
    return env


def codex_windows(data):
    rows = []
    for key in ("primary", "secondary"):
        w = data.get(key) or {}
        if not w:
            continue
        mins = w.get("windowDurationMins", w.get("window_minutes"))
        label = "主窗口" if key == "primary" else "次窗口"
        if numeric(mins) and mins > 0:
            label = (f"{mins//1440:g} 天" if mins % 1440 == 0 else
                     f"{mins//60:g} 小时" if mins % 60 == 0 else f"{mins:g} 分钟")
        used = w.get("usedPercent", w.get("used_percent"))
        rows.append(window("", label, 100-used if numeric(used) else None, w.get("resetsAt", w.get("resets_at"))))
    return rows


def codex_live():
    env = cli_env()
    exe = shutil.which("codex", path=env["PATH"])
    if not exe:
        raise FileNotFoundError
    proc = subprocess.Popen([exe, "app-server"], cwd=HOME, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env, bufsize=0)
    def send(payload):
        proc.stdin.write(json.dumps(payload).encode("utf-8")+b"\n")
    answer = {}
    try:
        send(dict(id=1, method="initialize", params={"clientInfo": {
            "name": "herdr_usage", "title": "Herdr Usage", "version": "1.0"}}))
        deadline = time.monotonic()+23
        buf = b""
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while len(answer) < 2:
                delay = deadline-time.monotonic()
                if delay <= 0 or not sel.select(delay):
                    raise TimeoutError
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    try:
                        packet = json.loads(raw)
                    except ValueError:
                        continue
                    rid = packet.get("id")
                    if rid == 1:
                        send({"method":"initialized"})
                        send({"id":2, "method":"account/read", "params":{"refreshToken": False}})
                        send({"id":3, "method":"account/rateLimits/read"})
                    elif rid in (2,3):
                        answer[rid] = packet.get("result") or {}
    finally:
        proc.stdin.close()
        proc.stdout.close()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    acct = answer.get(2, {}).get("account") or {}
    limits = answer.get(3, {})
    main = (limits.get("rateLimitsByLimitId") or {}).get("codex") or limits.get("rateLimits") or {}
    rows = codex_windows(main)
    if not rows:
        if acct.get("type") in ("apiKey", "apikey") or (2 in answer and not acct and "account" in answer[2]):
            return dict(rows=[], note="当前登录方式未提供订阅额度", source="Codex", plan="", at=int(time.time()))
        raise ValueError
    return dict(rows=rows, source="Codex", plan=plan_label(main.get("planType") or acct.get("planType")),
                at=int(time.time()))


def codex_snapshot():
    # Only token_count metadata is parsed. No prompt, response or account object is retained.
    files = (Path(os.environ.get("CODEX_HOME", HOME/".codex")) / "sessions").glob("*/*/*/*.jsonl")
    now = time.time()
    for path in sorted(files, key=lambda p:p.stat().st_mtime, reverse=True)[:8]:
        if path.stat().st_mtime < now-86400:
            continue
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size-2*1024*1024))
            for line in reversed(f.readlines()):
                if b'"token_count"' not in line or b'"rate_limits"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                item = obj.get("payload") or {}
                d = item.get("rate_limits") or {}
                if item.get("type") != "token_count" or d.get("limit_id") not in ("codex", None):
                    continue
                rows = codex_windows(d)
                at = timestamp(obj.get("timestamp"))
                if rows and at and now-86400 <= at <= now+60:
                    return dict(rows=rows, plan=plan_label(d.get("plan_type")), source="本机会话", at=at,
                                note="实时查询失败，显示会话快照")
    return None


def agy_windows(groups):
    result = []
    for g in groups:
        for b in g.get("buckets", []):
            bid = b.get("id") or ""
            group = ("Gemini" if bid.startswith("gemini-") else "Claude / GPT" if bid.startswith("3p-")
                     else str(g.get("name") or "其他")[:26])
            freq = b.get("window") or bid.rsplit("-", 1)[-1]
            label = {"weekly":"7 天", "7d":"7 天", "5h":"5 小时", "daily":"1 天"}.get(freq, str(freq)[:12] or "额度")
            frac = b.get("remaining_fraction")
            reset = b.get("reset_time")
            if not reset and numeric(b.get("reset_in_seconds")) and b["reset_in_seconds"] > 0:
                reset = time.time()+b["reset_in_seconds"]
            result.append(window(group, label, 100*frac if numeric(frac) else None, reset,
                                 b.get("remaining_amount"), b.get("disabled",False)))
    return sorted(result,key=lambda w:({"Gemini":0, "Claude / GPT":1}.get(w["group"],2),w["group"],w["label"]!="5 小时"))


def agy_live():
    p = subprocess.run(["agy","usage","--json"], env=cli_env(), cwd=HOME, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=48, check=True)
    data = json.loads(p.stdout)["command"]["data"]
    rows = agy_windows(data.get("groups",[]))
    if not rows:
        raise ValueError
    return dict(rows=rows, plan=plan_label(data.get("plan_tier")), source="AGY", at=int(time.time()))


def claude_windows(obj):
    rows = []
    limits = obj.get("rate_limits") or {}
    for key, label in (("five_hour","5 小时"),("seven_day","7 天"),("spend_limit","消费额度")):
        w = limits.get(key) or {}
        used = w.get("used_percentage")
        if numeric(used):
            rows.append(window("",label,100-used,w.get("resets_at")))
    return rows


def cc_metrics():
    path = HOME/".cc-switch/cc-switch.db"
    if not path.is_file():
        return dict(note="未找到 CC Switch 本地统计", days=[])
    now = datetime.now()
    midnight = now.replace(hour=0,minute=0,second=0,microsecond=0)
    start = midnight-timedelta(days=6)
    daily = [dict(day=(start+timedelta(days=i)).strftime("%m/%d"), calls=0, output=0) for i in range(7)]
    models = defaultdict(lambda:[0,0,0,0])
    latest = 0
    conn = sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=1)
    try:
        query = """select date(created_at,'unixepoch','localtime'), app_type, model,
            count(*), sum(output_tokens), max(created_at)
            from proxy_request_logs where created_at between ? and ? and status_code between 200 and 299
            group by 1,2,3"""
        for day, app, model, calls, out, last in conn.execute(query,(int(start.timestamp()),int(now.timestamp()))):
            n = (datetime.fromisoformat(day)-start).days
            if not 0<=n<=6: continue
            latest=max(latest,last)
            daily[n]["calls"]+=calls
            daily[n]["output"]+=int(out or 0)
            t = models[(str(app)[:22],str(model or "未标注")[:64])]
            t[0]+=calls
            t[1]+=int(out or 0)
            if n==6:
                t[2]+=calls
                t[3]+=int(out or 0)
    finally:
        conn.close()
    return dict(days=daily,models=[list(key)+values for key,values in models.items()],last=latest,at=int(now.timestamp()))


def line_spec(src):
    import shlex
    cmd = shlex.quote(str(Path(__file__).resolve().parents[2]/"data/fg-studio/engine/flow"))+" usage-helper capture-"+src
    return dict(type="command",command=cmd,**({"stack_with_default":True} if src=="agy" else {}))


def line_state(src):
    cfg=read(SETTINGS[src])
    cur=cfg.get("statusLine")
    if cur==line_spec(src): return "on"
    return "existing" if "statusLine" in cfg else "off"


def toggle_line(src, enable):
    # Called only by the explicit enable/disable control; preserve other user settings.
    import tempfile
    path=SETTINGS[src]
    if not path.is_file() or path.is_symlink():
        return dict(error="未找到可修改的客户端配置")
    before=path.read_bytes()
    cfg=json.loads(before)
    if enable and "statusLine" not in cfg:
        cfg["statusLine"]=line_spec(src)
    elif not enable and cfg.get("statusLine")==line_spec(src):
        del cfg["statusLine"]
    else:
        return dict(error="已有状态栏配置，已保留")
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=path.parent,delete=False) as tmp:
        json.dump(cfg,tmp,ensure_ascii=False,indent=2)
        tmp.write("\n")
    try:
        if before!=path.read_bytes():
            return dict(error="配置刚刚发生变化，请重试")
        os.replace(tmp.name,path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    (DATA/(src+".json")).unlink(missing_ok=True)
    return dict(hook=line_state(src))


def capture(src, obj):
    if src=="claude":
        rows=claude_windows(obj)
    else:
        buckets=[dict(v,id=k) for k,v in (obj.get("quota") or {}).items() if isinstance(v,dict)]
        rows=agy_windows([{"buckets":buckets}])
    plan=plan_label(obj.get("plan_tier"))
    if not rows and not plan: return
    snapshot=dict(rows=rows,plan=plan,source="状态栏",at=int(time.time()))
    DATA.mkdir(parents=True,exist_ok=True,mode=0o700)
    dest=DATA/(src+".json")
    temp=dest.with_suffix("."+str(os.getpid())+".tmp")
    temp.write_text(json.dumps(snapshot,ensure_ascii=False),encoding="utf-8")
    temp.replace(dest)
    parts=[]
    for row in rows:
        if row['pct'] is not None:
            parts.append(f"{row['group']} {row['label']} {row['pct']:.0f}%".strip())
    if parts: print("剩余  "+"  ·  ".join(parts))


def sample(src):
    if src=="stats": return cc_metrics()
    if src=="codex":
        try: return codex_live()
        except Exception:
            snap=codex_snapshot()
            if snap: return snap
            raise
    hook=line_state(src)
    snap=read(DATA/(src+".json")) if hook=="on" else {}
    if time.time()-snap.get("at",0)>86400: snap={}
    if src=="claude":
        return {**snap,"hook":hook,"rows":snap.get("rows",[])}
    try:
        live=agy_live()
        return {**live,"plan":live.get("plan") or snap.get("plan",""),"hook":hook}
    except Exception:
        if snap.get("rows"):return {**snap,"hook":hook,"note":"实时查询失败，显示状态栏快照"}
        raise


def main(command):
    if command in ("capture-agy","capture-claude"):
        capture(command.split("-")[1],json.load(sys.stdin))
        return
    try:
        if command in ("enable-agy","disable-agy","enable-claude","disable-claude"):
            mode,src=command.split("-")
            result=toggle_line(src,mode=="enable")
        elif command in ("agy","codex","claude","stats"):
            result=sample(command)
        else:
            result={"error":"不支持的来源"}
    except (TimeoutError,subprocess.TimeoutExpired):
        result={"error":"查询超时，请稍后刷新"}
    except FileNotFoundError:
        result={"error":"未找到客户端"}
    except Exception:
        result={"error":"未获取数据，请检查登录或网络"}
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__":
    os.umask(0o077)
    main(sys.argv[1])
