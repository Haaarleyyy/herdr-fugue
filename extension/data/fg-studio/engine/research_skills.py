"""Read-only local SKILL.md discovery and opt-in, Markdown-only GitHub imports."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import shutil
from urllib.request import build_opener, HTTPRedirectHandler, Request

from research_library import GUIDES

MAX_GUIDE = 128 * 1024
MAX_PROMPT = 5500
STORES = [
    ("codex", "Codex", ".codex/skills"),
    ("claude", "Claude", ".claude/skills"),
    ("agy", "AGY", ".gemini/antigravity/skills"),
    ("agy-cli", "AGY CLI", ".gemini/antigravity-cli/skills"),
    ("gemini", "Gemini", ".gemini/skills"),
    ("agents", "Agents", ".agents/skills"),
    ("shared", "Agents", ".agent/skills"),
]


def digest(data):
    return sha256(data).hexdigest()


def parse_markdown(raw, origin):
    if not raw or len(raw) > MAX_GUIDE or b"\x00" in raw:
        raise ValueError("需要 128 KiB 以内的 UTF-8 SKILL.md")
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeError as exc:
        raise ValueError("技能文件需要使用 UTF-8") from exc
    parts = re.split(r"(?m)^---[ \t]*$", text, maxsplit=2)
    if len(parts) != 3 or parts[0].strip() or not parts[2].strip():
        raise ValueError("缺少 SKILL.md 元数据或正文")
    # Only read documented display fields. Do not evaluate YAML tags or tool declarations.
    meta, body = parts[1], parts[2].strip()

    def field(key):
        m = re.search(r"(?m)^" + key + r":[ \t]*(.*)$", meta)
        if not m:
            return ""
        value = m[1].strip()
        if value in ("|", ">", "|-", ">-", ""):
            value = " ".join(re.split(r"\n\S", meta[m.end():], 1)[0].split())
        return value.strip("'\" ")

    name, desc = field("name"), field("description")
    if not name or len(name) > 90 or not desc or not name.isprintable():
        raise ValueError("技能需要有效的 name 和 description")
    version = re.search(r"(?m)^\s*version:\s*['\"]?([\w.+-]+)", meta)
    info = field("compatibility")
    tools = field("allowed-tools")
    hints = []
    if re.search(r"(?:https?://|network|联网|api[_ -]?key)", text, re.I):
        hints.append("含外链或网络说明")
    if re.search(r"\b(?:write|edit|bash|shell)\b|scripts/|写入", text, re.I):
        hints.append("涉及工具或脚本")
    if len(body) > MAX_PROMPT:
        hints.append(f"仅附前 {MAX_PROMPT} 字")
    return dict(name=name, desc=desc[:450], body=body, source=origin, sha=digest(raw),
                compatibility=info[:600], tools=tools[:160], license=field("license")[:90],
                version=version[1] if version else digest(raw)[:8], hints=hints)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("不跟随重定向，请提供 GitHub 技能目录或文件的直接链接")


def github_url(url):
    if not isinstance(url, str) or len(url) > 700:
        raise ValueError("请粘贴 GitHub 技能链接")
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(tree|blob)/"
                         r"([A-Za-z0-9_.-]+)((?:/[A-Za-z0-9_.-]+)*)/?", url.strip())
    if not match:
        raise ValueError("请提供 https://github.com/作者/仓库/tree/版本/技能目录 或 SKILL.md 文件链接")
    owner, repo, mode, ref, path = match.groups()
    if mode == "tree":
        path += "/SKILL.md"
    if not path.endswith("/SKILL.md") or any(p in (".", "..") for p in [owner, repo, ref, *path.split("/")]):
        raise ValueError("仅支持单个技能目录或 SKILL.md")
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}{path}"


def fetch(url):
    target = github_url(url)
    req = Request(target, headers={"User-Agent": "Fugue-Research/2.0", "Accept": "text/plain"})
    try:
        with build_opener(NoRedirect).open(req, timeout=8) as response:
            raw = response.read(MAX_GUIDE + 1)
    except OSError as exc:
        raise ValueError("无法获取公开 SKILL.md，请检查网络、分支和目录") from exc
    return dict(parse_markdown(raw, "GitHub"), url=url.strip())


def discover(project, shared, local):
    result = {}
    for key, (name, desc, tags, body) in GUIDES.items():
        result[key] = dict(id=key, name=name, desc=desc, tags=tags, body=body, hints=[],
                           version="2.0.0", source="赋格", sha=digest(body.encode()))
    for prefix, base in [("home", Path.home()), ("project", project)]:
        for code, label, path in STORES:
            root = base / path
            try:
                if not root.is_dir() or root.resolve() != root:
                    continue
                for file in sorted(root.glob("*/SKILL.md"))[:120]:
                    try:
                        if (file.parent.name.startswith(".") or file.resolve() != file
                                or not file.is_file() or file.stat().st_size > MAX_GUIDE):
                            continue
                        item = parse_markdown(file.read_bytes(), ("项目 · " if prefix == "project" else "") + label)
                        key = prefix + ":" + code + ":" + digest(file.parent.name.encode())[:16]
                        result[key] = dict(item, id=key, location=path + "/" + file.parent.name)
                    except (OSError, ValueError, RuntimeError):
                        continue
            except (OSError, RuntimeError):
                continue
    for scope, data in [("global", shared), ("project", local)]:
        for key, versions in data.get("imports", {}).items():
            result[key] = dict(versions[0], id=key, scope=scope, rollback=len(versions) > 1)
    for key, row in result.items():
        row["globalEnabled"] = shared.get("enabled", {}).get(key, True)
        row["enabled"] = local.get("enabled", {}).get(key, row["globalEnabled"])
        row["override"] = key in local.get("enabled", {})
    return result


def public_skill(row, preview=False):
    fields = {k: v for k, v in row.items() if k != "body"}
    if preview:
        fields["body"] = row["body"][:MAX_PROMPT]
        spec = row.get("compatibility", "")
        tools = ("uv", "Rscript", "python3", "node", "pandoc", "ffmpeg", "git")
        fields["missing"] = [t for t in tools if re.search(r"\b" + t + r"\b", spec) and not shutil.which(t)]
    return fields


def update(data, scope, req, catalog, preview):
    key, op = req.get("key"), req["op"]
    if op == "install":
        if not preview or preview.get("sha") != req.get("sha") or preview.get("url") != req.get("url"):
            raise ValueError("预览已过期，请重新核对技能来源和正文")
        key = scope + ":github:" + digest(github_url(preview["url"]).encode())[:24]
        imports = data.setdefault("imports", {})
        if key not in imports and len(imports) >= 50:
            raise ValueError("当前范围已导入 50 个技能，请先移除未用技能")
        old = imports.get(key, [])
        if not old or old[0]["sha"] != preview["sha"]:
            imports[key] = [preview, *old[:1]]
    elif key not in catalog:
        raise ValueError("找不到该技能，请刷新")
    elif op == "enable":
        if scope == "global" and key.startswith("project:"):
            raise ValueError("项目内技能只可用于本项目")
        flags = data.setdefault("enabled", {})
        if scope == "project" and req.get("value") is None:
            flags.pop(key, None)
        elif type(req.get("value")) is bool:
            flags[key] = req["value"]
        else:
            raise ValueError("请选择启用状态")
    else:
        versions = data.get("imports", {}).get(key)
        if not versions or versions[0]["sha"] != req.get("sha"):
            raise ValueError("技能版本有变化，请刷新")
        if op == "rollback" and len(versions) == 2:
            versions.reverse()
        elif op == "remove":
            del data["imports"][key]
            data.get("enabled", {}).pop(key, None)
        else:
            raise ValueError("没有上一版本")
    return key
