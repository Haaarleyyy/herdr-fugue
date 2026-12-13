"""Model families, Symphony 2D combinations, and catalog discovery across AGY, Codex, Gemini, and Claude."""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

VALID_EFFORTS: tuple[str, ...] = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
ROUTE_RE = re.compile(r"^(gemini|codex|agy|claude):([^\x00-\x1f:@]+)(?:@(none|minimal|low|medium|high|xhigh|max|ultra|persistent))?$")

PROVIDER_META = {
    "agy": {"badge": "AGY", "name": "Antigravity"},
    "codex": {"badge": "Codex", "name": "OpenAI Codex"},
    "gemini": {"badge": "Gemini", "name": "Gemini CLI"},
    "claude": {"badge": "Claude", "name": "Claude Code"},
}


def configured_codex() -> tuple[str, str]:
    """Read the local model and effort for display without changing CLI overrides."""
    try:
        import tomllib
        home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
        with (home / "config.toml").open("rb") as stream:
            config = tomllib.load(stream)
        profile = config.get("profiles", {}).get(config.get("profile"), {})
        model = profile.get("model", config.get("model"))
        effort = profile.get("model_reasoning_effort", config.get("model_reasoning_effort"))
        return (model if isinstance(model, str) else "", effort if effort in VALID_EFFORTS else "")
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        # Python 3.10 has no built-in TOML reader. Leave unknown settings blank.
        return "", ""


@dataclass(frozen=True)
class ModelEntry:
    route: str
    backend: str
    slug: str
    title: str
    family: str  # "gemini" | "claude" | "gpt" | "other"
    note: str = ""
    recommended_for: tuple[str, ...] = ()
    supports_effort: bool = False
    # None means no catalog declaration. An empty tuple permits only the CLI default.
    supported_efforts: tuple[str, ...] | None = None


@dataclass(frozen=True)
class SymphonyFamily:
    """A 2D Symphony family supporting horizontal `←/→` model & effort stepping (like AGY Orchestrator)."""
    id: str
    backend: str
    title: str
    kind: str  # "gemini" | "claude" | "gpt" | "other"
    note: str
    efforts: tuple[str, ...]               # e.g. ("low", "medium", "high", "xhigh") or ("", "low", "medium", "high", "xhigh", "max")
    default_effort: str
    slug_by_effort: dict[str, str] | None  # For AGY where effort is baked into slug; None uses `slug@effort`
    base_slug: str
    recommended_for: tuple[str, ...] = ()

    @property
    def selectable_efforts(self) -> tuple[str, ...]:
        # Empty effort still represents existing routes with no CLI override.
        return tuple(e for e in self.efforts if e)

    def route_for(self, effort: str | None = None) -> str:
        eff = self.default_effort if effort is None else effort
        if eff not in self.efforts:
            eff = self.default_effort
        if self.slug_by_effort is not None:
            slug = self.slug_by_effort.get(eff) or self.base_slug
            return f"{self.backend}:{slug}"
        return f"{self.backend}:{self.base_slug}@{eff}" if eff else f"{self.backend}:{self.base_slug}"

    def match_route(self, route: str) -> str | None:
        """If `route` belongs to this family, return its matched effort token; else None."""
        try:
            backend, slug, effort = parse_route(route)
        except ValueError:
            return None
        if backend != self.backend:
            return None
        if self.slug_by_effort is not None:
            for eff_key, eff_slug in self.slug_by_effort.items():
                if slug == eff_slug and not effort:
                    return eff_key
            if slug == self.base_slug:
                return effort if effort in self.efforts else self.default_effort
            return None
        if slug == self.base_slug:
            # Keep a saved Codex override visible even if the catalog has since changed.
            if backend == "codex":
                return effort
            return effort if effort in self.efforts else ""
        return None


SYMPHONY_FAMILIES: tuple[SymphonyFamily, ...] = (
    SymphonyFamily(
        id="agy-neon",
        backend="agy",
        title="AGY · Gemini 4 Neon",
        kind="gemini",
        note="AGY 旗舰规划模型，全局架构视野与方案拆解极强",
        efforts=("low", "medium", "high", "xhigh"),
        default_effort="high",
        slug_by_effort={
            "low": "gemini-4-neon-low",
            "medium": "gemini-4-neon-medium",
            "high": "gemini-4-neon-high",
            "xhigh": "gemini-4-neon-xhigh",
        },
        base_slug="gemini-4-neon-high",
        recommended_for=("plan",),
    ),
    SymphonyFamily(
        id="agy-carbon",
        backend="agy",
        title="AGY · Gemini 4 Carbon",
        kind="gemini",
        note="AGY 高速高性价比工程模型，响应极快",
        efforts=("low", "medium", "high"),
        default_effort="high",
        slug_by_effort={
            "low": "gemini-4-carbon-low",
            "medium": "gemini-4-carbon-medium",
            "high": "gemini-4-carbon-high",
        },
        base_slug="gemini-4-carbon-high",
        recommended_for=("plan",),
    ),
    SymphonyFamily(
        id="agy-hydrogen",
        backend="agy",
        title="AGY · Gemini 4 Hydrogen",
        kind="gemini",
        note="AGY 多模态与空间推理模型",
        efforts=("low", "medium", "high", "xhigh"),
        default_effort="high",
        slug_by_effort={
            "low": "gemini-4-hydrogen-low",
            "medium": "gemini-4-hydrogen-medium",
            "high": "gemini-4-hydrogen-high",
            "xhigh": "gemini-4-hydrogen-xhigh",
        },
        base_slug="gemini-4-hydrogen-high",
    ),
    SymphonyFamily(
        id="agy-orch",
        backend="agy",
        title="AGY · Orchestrator",
        kind="gemini",
        note="AGY 内置编排器系列（Neon / Carbon / Argon）",
        efforts=("medium", "high", "xhigh"),
        default_effort="high",
        slug_by_effort={
            "medium": "gemini-pro-orchestrator",
            "high": "gemini-pro-orchestrator-neon",
            "xhigh": "gemini-pro-orchestrator-argon",
        },
        base_slug="gemini-pro-orchestrator-neon",
    ),
    SymphonyFamily(
        id="codex-62-sol",
        backend="codex",
        title="Codex · GPT-6.2 Sol",
        kind="gpt",
        note="Codex 旗舰编码主力，落地写代码、改文件与跑测试极稳",
        efforts=("", "low", "medium", "high", "xhigh", "max", "ultra"),
        default_effort="",
        slug_by_effort=None,
        base_slug="gpt-6.2-sol",
        recommended_for=("build",),
    ),
    SymphonyFamily(
        id="codex-62-astra",
        backend="codex",
        title="Codex · GPT-6.2 Astra",
        kind="gpt",
        note="Codex 最高能力旗舰，Claude 零额度时无缝接管独立审核",
        efforts=("", "low", "medium", "high", "xhigh", "max", "ultra"),
        default_effort="",
        slug_by_effort=None,
        base_slug="gpt-6.2-astra",
        recommended_for=("fallback", "review", "solve"),
    ),
    SymphonyFamily(
        id="agy-claude-opus",
        backend="agy",
        title="AGY · Claude Opus 5.5",
        kind="claude",
        note="走 AGY 账号额度 · 顶级代码审计与重大疑难根因攻坚",
        efforts=("low", "medium", "high"),
        default_effort="high",
        slug_by_effort={
            "low": "claude-opus-5-5-low",
            "medium": "claude-opus-5-5-medium",
            "high": "claude-opus-5-5-high",
        },
        base_slug="claude-opus-5-5",
        recommended_for=("review", "solve"),
    ),
    SymphonyFamily(
        id="agy-claude-sonnet",
        backend="agy",
        title="AGY · Claude Sonnet 5.5",
        kind="claude",
        note="走 AGY 账号额度 · 更省配额的高水准审查与修复模型",
        efforts=("low", "medium", "high"),
        default_effort="high",
        slug_by_effort={
            "low": "claude-sonnet-5-5-low",
            "medium": "claude-sonnet-5-5-medium",
            "high": "claude-sonnet-5-5-high",
        },
        base_slug="claude-sonnet-5-5",
        recommended_for=("review",),
    ),
    SymphonyFamily(
        id="codex-61-sol",
        backend="codex",
        title="Codex · GPT-6.1 Sol",
        kind="gpt",
        note="高性价比日常编码主力",
        efforts=("", "low", "medium", "high", "xhigh", "max", "ultra"),
        default_effort="",
        slug_by_effort=None,
        base_slug="gpt-6.1-sol",
        recommended_for=("build",),
    ),
    SymphonyFamily(
        id="codex-6-astra",
        backend="codex",
        title="Codex · GPT-6 Astra",
        kind="gpt",
        note="上一代 Astra 深度审查模型",
        efforts=("", "low", "medium", "high", "xhigh", "max", "ultra"),
        default_effort="",
        slug_by_effort=None,
        base_slug="gpt-6-astra",
    ),
    SymphonyFamily(
        id="gemini-cli",
        backend="gemini",
        title="Gemini CLI · 独立账号",
        kind="gemini",
        note="使用本机独立 Gemini CLI 账号",
        efforts=("",),
        default_effort="",
        slug_by_effort=None,
        base_slug="default",
    ),
    SymphonyFamily(
        id="claude-cli-opus",
        backend="claude",
        title="Claude Code · Opus",
        kind="claude",
        note="使用独立 Claude Code 账号（不走 AGY 额度）",
        efforts=("",),
        default_effort="",
        slug_by_effort=None,
        base_slug="opus",
    ),
    SymphonyFamily(
        id="claude-cli-sonnet",
        backend="claude",
        title="Claude Code · Sonnet",
        kind="claude",
        note="使用独立 Claude Code 账号调用 Sonnet",
        efforts=("",),
        default_effort="",
        slug_by_effort=None,
        base_slug="sonnet",
    ),
)

BUILTIN_MODELS: tuple[ModelEntry, ...] = (
    ModelEntry("agy:gemini-4-neon-high", "agy", "gemini-4-neon-high", "Gemini 4 Neon (High)", "gemini",
               "AGY 主力高阶规划模型", ("plan",)),
    ModelEntry("agy:gemini-4-neon-xhigh", "agy", "gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)", "gemini",
               "超高推理强度 Neon", ("plan",)),
    ModelEntry("agy:gemini-4-neon-medium", "agy", "gemini-4-neon-medium", "Gemini 4 Neon (Medium)", "gemini",
               "均衡速度与深度 Neon", ()),
    ModelEntry("agy:gemini-4-neon-low", "agy", "gemini-4-neon-low", "Gemini 4 Neon (Low)", "gemini",
               "快速响应 Neon", ()),
    ModelEntry("agy:gemini-4-carbon-high", "agy", "gemini-4-carbon-high", "Gemini 4 Carbon (High)", "gemini",
               "AGY 高性价比工程模型", ("plan",)),
    ModelEntry("agy:gemini-4-carbon-medium", "agy", "gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)", "gemini",
               "轻量快速日常规划", ()),
    ModelEntry("agy:gemini-4-carbon-low", "agy", "gemini-4-carbon-low", "Gemini 4 Carbon (Low)", "gemini",
               "极速 Carbon", ()),
    ModelEntry("agy:gemini-4-hydrogen-high", "agy", "gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)", "gemini",
               "AGY 多模态与空间分析模型", ()),
    ModelEntry("agy:gemini-4-hydrogen-xhigh", "agy", "gemini-4-hydrogen-xhigh", "Gemini 4 Hydrogen (XHigh)", "gemini",
               "Hydrogen 超高强度推理", ()),
    ModelEntry("agy:gemini-pro-orchestrator-neon", "agy", "gemini-pro-orchestrator-neon", "Orchestrator (Neon)", "gemini",
               "AGY Neon 编排器", ()),
    ModelEntry("agy:gemini-pro-orchestrator", "agy", "gemini-pro-orchestrator", "Orchestrator (Carbon)", "gemini",
               "AGY Carbon 编排器", ()),
    ModelEntry("agy:gemini-pro-orchestrator-argon", "agy", "gemini-pro-orchestrator-argon", "Orchestrator (Argon)", "gemini",
               "AGY Argon 编排器", ()),
    ModelEntry("agy:claude-opus-5-5-high", "agy", "claude-opus-5-5-high", "Claude Opus 5.5 (High)", "claude",
               "走 AGY 额度 · 顶级代码审计与疑难攻坚", ("review", "solve")),
    ModelEntry("agy:claude-opus-5-5-medium", "agy", "claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)", "claude",
               "走 AGY 额度 · 均衡速度 Opus 5.5", ("review", "solve")),
    ModelEntry("agy:claude-opus-5-5-low", "agy", "claude-opus-5-5-low", "Claude Opus 5.5 (Low)", "claude",
               "走 AGY 额度 · 快速扫描 Opus 5.5", ()),
    ModelEntry("agy:claude-sonnet-5-5-high", "agy", "claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)", "claude",
               "走 AGY 额度 · 省配额高水平审核", ("review",)),
    ModelEntry("agy:claude-sonnet-5-5-medium", "agy", "claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)", "claude",
               "走 AGY 额度 · 日常高速审查", ()),
    ModelEntry("agy:claude-sonnet-5-5-low", "agy", "claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)", "claude",
               "走 AGY 额度 · 轻量 Sonnet 5.5", ()),
    ModelEntry("codex:gpt-6.2-sol", "codex", "gpt-6.2-sol", "GPT-6.2 Sol", "gpt",
               "Codex 旗舰编码主力", ("build",), supports_effort=True),
    ModelEntry("codex:gpt-6.2-astra", "codex", "gpt-6.2-astra", "GPT-6.2 Astra", "gpt",
               "Codex 最高能力旗舰 · 零额度接管审核", ("fallback", "review", "solve"), supports_effort=True),
    ModelEntry("codex:gpt-6.1-sol", "codex", "gpt-6.1-sol", "GPT-6.1 Sol", "gpt",
               "高性价比 Codex 编码模型", ("build",), supports_effort=True),
    ModelEntry("codex:gpt-6-astra", "codex", "gpt-6-astra", "GPT-6 Astra", "gpt",
               "GPT-6 Astra 审查模型", (), supports_effort=True),
    ModelEntry("gemini:default", "gemini", "default", "Gemini CLI (Default)", "gemini",
               "独立 Gemini CLI 账号", ()),
    ModelEntry("claude:opus", "claude", "opus", "Claude Code · Opus", "claude",
               "独立 Claude Code 账号", ()),
    ModelEntry("claude:sonnet", "claude", "sonnet", "Claude Code · Sonnet", "claude",
               "独立 Claude Code 账号", ()),
)

PRESETS: tuple[dict, ...] = (
    {
        "id": "flagship",
        "name": "★ 旗舰五重奏",
        "desc": "Neon 规划 · 6.2 Sol 编码 · Claude Opus (AGY) 审核与攻坚 · 6.2 Astra 零额兜底",
        "routes": {
            "plan": "agy:gemini-4-neon-high",
            "build": "codex:gpt-6.2-sol",
            "review": "agy:claude-opus-5-5-high",
            "solve": "agy:claude-opus-5-5-high",
            "fallback": "codex:gpt-6.2-astra",
        },
    },
    {
        "id": "deep-xhigh",
        "name": "⚡ 极限推理",
        "desc": "全声部拉满推理深度：Neon XHigh · 6.2 Sol (High) · Opus High · Astra (XHigh)",
        "routes": {
            "plan": "agy:gemini-4-neon-xhigh",
            "build": "codex:gpt-6.2-sol@high",
            "review": "agy:claude-opus-5-5-high",
            "solve": "agy:claude-opus-5-5-high",
            "fallback": "codex:gpt-6.2-astra@xhigh",
        },
    },
    {
        "id": "balanced-quota",
        "name": "🌿 轻量合奏",
        "desc": "Carbon High 快速出方案 · 6.2 Sol 实施 · Sonnet 5.5 审核 · Opus 仅攻克重难点",
        "routes": {
            "plan": "agy:gemini-4-carbon-high",
            "build": "codex:gpt-6.2-sol",
            "review": "agy:claude-sonnet-5-5-high",
            "solve": "agy:claude-opus-5-5-high",
            "fallback": "codex:gpt-6.2-astra",
        },
    },
    {
        "id": "codex-astra-guard",
        "name": "🛡️ Astra 守护",
        "desc": "零 Claude 额度消耗：Neon 规划 · 6.2 Sol 编码 · 6.2 Astra 全程审核与攻坚",
        "routes": {
            "plan": "agy:gemini-4-neon-high",
            "build": "codex:gpt-6.2-sol",
            "review": "codex:gpt-6.2-astra",
            "solve": "codex:gpt-6.2-astra",
            "fallback": "codex:gpt-6.2-astra",
        },
    },
)


def active_preset_name(routes: dict[str, str]) -> str:
    for preset in PRESETS:
        if preset["routes"] == routes:
            return preset["name"]
    return "✦ 自定义合奏"


def parse_route(route: str) -> tuple[str, str, str]:
    """Return (backend, model_slug, effort_or_empty). Raises ValueError on malformed route."""
    if not isinstance(route, str):
        raise ValueError(f"模型入口格式无效 {route!r}")
    match = ROUTE_RE.fullmatch(route.strip())
    if not match:
        raise ValueError(f"模型入口格式无效 {route!r}（示例：agy:gemini-4-neon-high 或 codex:gpt-6.2-sol@high）")
    backend, slug, effort = match.groups()
    return backend, slug, effort or ""


def format_route_display(route: str) -> tuple[str, str, str]:
    """Return (provider_badge, friendly_title, raw_slug_with_effort) for UI display."""
    try:
        backend, slug, effort = parse_route(route)
    except ValueError:
        return "?", str(route), str(route)
    badge = PROVIDER_META.get(backend, {}).get("badge", backend.upper())
    base_route = f"{backend}:{slug}"
    known = {m.route: m for m in BUILTIN_MODELS}
    if base_route in known:
        title = known[base_route].title
    elif slug == "claude-opus-5-5":
        title = "Claude Opus 5.5"
    elif slug == "claude-sonnet-5-5":
        title = "Claude Sonnet 5.5"
    else:
        title = slug
    if effort:
        title = f"{title} · {effort.upper()}"
    slug_label = f"{slug}@{effort}" if effort else slug
    return badge, title, slug_label


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _extract_efforts(row: dict) -> tuple[str, ...] | None:
    raw = row.get("supported_reasoning_levels")
    if not isinstance(raw, list):
        raw = row.get("reasoning_levels")
    if not isinstance(raw, list):
        return None
    found: list[str] = []
    for item in raw:
        val = item.get("effort") if isinstance(item, dict) else item
        if isinstance(val, str):
            norm = val.strip().lower()
            if norm in VALID_EFFORTS and norm not in found:
                found.append(norm)
    return tuple(found)


def discover_models(cache_dir: Path | None = None, *, refresh_agy: bool = False) -> list[ModelEntry]:
    """Merge built-in catalog with local Codex model caches and optional live `agy models`."""
    by_route: dict[str, ModelEntry] = {m.route: m for m in BUILTIN_MODELS}

    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    for cache_path in (
        codex_home / "models_cache.json",
        codex_home / "opencodex-catalog.json",
        Path.home() / ".opencodex" / "discovered-native-models.json",
    ):
        payload = _read_json(cache_path)
        if not isinstance(payload.get("models"), list):
            continue
        for item in payload["models"]:
            if not isinstance(item, dict):
                continue
            row = item.get("row") if isinstance(item.get("row"), dict) else item
            slug = row.get("slug") or item.get("slug")
            if not isinstance(slug, str) or not slug or slug == "codex-auto-review":
                continue
            route = f"codex:{slug}"
            efforts = _extract_efforts(row)
            if route in by_route:
                if efforts is not None and by_route[route].supported_efforts is None:
                    by_route[route] = replace(by_route[route], supports_effort=bool(efforts), supported_efforts=efforts)
                continue
            display = row.get("display_name") or slug
            desc = str(row.get("description") or "本机 Codex 已发现模型").strip()
            family = "gpt" if slug.startswith("gpt") else "other"
            supports_effort = bool(efforts) if efforts is not None else slug.startswith(("gpt-6", "gpt-5"))
            by_route[route] = ModelEntry(
                route=route,
                backend="codex",
                slug=slug,
                title=str(display),
                family=family,
                note=desc[:72],
                recommended_for=(),
                supports_effort=supports_effort,
                supported_efforts=efforts,
            )

    agy_cache_file = (cache_dir / "agy_models_cache.json") if cache_dir else None
    agy_rows: list[tuple[str, str]] = []
    if refresh_agy and shutil.which("agy"):
        try:
            proc = subprocess.run(
                ["agy", "models"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=18,
                check=False,
            )
            if proc.returncode == 0:
                clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]|\r[^\n]*\r", "", proc.stdout)
                for line in clean.splitlines():
                    line = line.strip()
                    if not line or line.startswith(("Fetching", "Error:")):
                        continue
                    parts = re.split(r"\s{2,}", line, maxsplit=1)
                    slug = parts[0].strip()
                    label = parts[1].strip() if len(parts) > 1 else slug
                    if re.fullmatch(r"[a-z0-9][a-z0-9._-]*", slug):
                        agy_rows.append((slug, label))
                if agy_rows and agy_cache_file:
                    try:
                        agy_cache_file.parent.mkdir(parents=True, exist_ok=True)
                        agy_cache_file.write_text(
                            json.dumps({"updated_at": time.time(), "models": agy_rows}, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                    except OSError:
                        pass
        except (OSError, subprocess.SubprocessError):
            pass
    elif agy_cache_file and agy_cache_file.is_file():
        cached = _read_json(agy_cache_file).get("models", [])
        if isinstance(cached, list):
            for pair in cached:
                if isinstance(pair, list) and len(pair) == 2:
                    agy_rows.append((str(pair[0]), str(pair[1])))

    for slug, label in agy_rows:
        route = f"agy:{slug}"
        if route in by_route:
            continue
        family = "claude" if "claude" in slug else ("gemini" if "gemini" in slug else "other")
        note = "走 AGY 额度 · 本机实时发现" if family == "claude" else "AGY 实时发现模型"
        by_route[route] = ModelEntry(
            route=route,
            backend="agy",
            slug=slug,
            title=label,
            family=family,
            note=note,
            recommended_for=(),
            supports_effort=False,
        )

    return list(by_route.values())


def symphony_families_for_role(role: str, current_route: str, discovered: list[ModelEntry]) -> list[SymphonyFamily]:
    """Return ordered 2D Symphony families for `role`, appending any extra discovered models."""
    by_route = {entry.route: entry for entry in discovered}
    families: list[SymphonyFamily] = []
    for fam in SYMPHONY_FAMILIES:
        if fam.slug_by_effort is None:
            entry = by_route.get(f"{fam.backend}:{fam.base_slug}")
            if entry and entry.supported_efforts is not None:
                effs = ("", *entry.supported_efforts)
                default_eff = fam.default_effort if fam.default_effort in effs else ""
                fam = replace(fam, efforts=effs, default_effort=default_eff)
        families.append(fam)
    covered_routes: set[str] = set()
    for fam in families:
        for eff in fam.efforts:
            covered_routes.add(fam.route_for(eff))

    for entry in discovered:
        if entry.route in covered_routes:
            continue
        if entry.supported_efforts is not None:
            effs = ("", *entry.supported_efforts)
        elif entry.supports_effort:
            effs = ("", "low", "medium", "high", "xhigh", "max", "ultra")
        else:
            effs = ("",)
        badge = PROVIDER_META.get(entry.backend, {}).get("badge", entry.backend.upper())
        families.append(
            SymphonyFamily(
                id=f"dyn-{entry.route}",
                backend=entry.backend,
                title=f"{badge} · {entry.title}",
                kind=entry.family,
                note=entry.note,
                efforts=effs,
                default_effort="",
                slug_by_effort=None,
                base_slug=entry.slug,
            )
        )
        covered_routes.add(entry.route)

    # Ensure current custom route is always representable in the 2D wheel
    if not any(fam.match_route(current_route) is not None for fam in families):
        try:
            b, s, e = parse_route(current_route)
            badge = PROVIDER_META.get(b, {}).get("badge", b.upper())
            effs = ("", "low", "medium", "high", "xhigh", "max", "ultra", "persistent") if e else ("",)
            if e and e not in effs:
                effs = (*effs, e)
            families.insert(
                0,
                SymphonyFamily(
                    id=f"custom-{b}-{s}",
                    backend=b,
                    title=f"{badge} · {s}",
                    kind="claude" if "claude" in s else ("gemini" if "gemini" in s else "gpt"),
                    note="自定义模型入口",
                    efforts=effs,
                    default_effort=e,
                    slug_by_effort=None,
                    base_slug=s,
                ),
            )
        except ValueError:
            pass

    # Sort primary role-recommended family first, then secondary recommendations
    families.sort(key=lambda f: (f.recommended_for.index(role) if role in f.recommended_for else 99))
    return families


def check_cli_health() -> list[dict]:
    items = []
    for key, label, hint in (
        ("agy", "Antigravity CLI (AGY)", "提供 Gemini 方案与 AGY 配额下的 Claude 审核/攻坚"),
        ("codex", "OpenAI Codex CLI", "提供 GPT-6.2 Sol 代码实施与 GPT-6.2 Astra 备用审核"),
        ("gemini", "Gemini CLI (可选)", "可选独立 Gemini 账号支持"),
        ("claude", "Claude Code (可选)", "可选独立 Claude Code 账号支持"),
        ("hc", "Herdr Core (hc)", "Herdr 持久化终端与 OSC 7501 状态同步"),
        ("herdr-app", "Herdr Desktop", "Herdr 桌面端工作空间宿主"),
    ):
        path = shutil.which(key)
        items.append({"cmd": key, "label": label, "path": path, "ok": bool(path), "hint": hint})
    return items
