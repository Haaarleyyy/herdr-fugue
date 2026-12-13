"""AGY-inspired pixel emblem, 2D Symphony (↑↓←→) model selector, Codex-style shimmering
thinking chain, and multi-color layered SuperARIS board.

Pure Python stdlib (`termios`, `tty`, `select`, `unicodedata`, `math`) — zero external dependencies.
Uses open-right spine panels so CJK fonts never suffer right-border drift.
"""
from __future__ import annotations

import codecs
from collections.abc import Callable
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import select
import shutil
import sys
import time
import unicodedata

from catalog import (
    PRESETS,
    PROVIDER_META,
    SymphonyFamily,
    active_preset_name,
    check_cli_health,
    configured_codex,
    discover_models,
    format_route_display,
    parse_route,
    symphony_families_for_role,
)

try:
    import termios
    import tty
except ImportError:  # pragma: no cover
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _colors_enabled() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def fg_rgb(r: int, g: int, b: int) -> str:
    return f"\033[38;2;{r};{g};{b}m"


def bg_rgb(r: int, g: int, b: int) -> str:
    return f"\033[48;2;{r};{g};{b}m"


class Theme:
    """Balanced TrueColor palette readable on dark (#121214) and light (#FFFFFF) terminals."""

    def __init__(self, enabled: bool | None = None):
        on = _colors_enabled() if enabled is None else enabled
        self.on = on
        self.reset = "\033[0m" if on else ""
        self.bold = "\033[1m" if on else ""
        self.italic = "\033[3m" if on else ""
        self.dim = fg_rgb(115, 128, 148) if on else ""
        self.border = fg_rgb(82, 95, 118) if on else ""
        self.indigo = fg_rgb(99, 102, 241) if on else ""     # Layer 0 / Header
        self.blue = fg_rgb(59, 130, 246) if on else ""       # AGY / Primary
        self.cyan = fg_rgb(14, 165, 233) if on else ""       # Layer 1: Plan / Explore
        self.emerald = fg_rgb(16, 185, 129) if on else ""    # Layer 2: Build / Edit / Codex
        self.violet = fg_rgb(139, 92, 246) if on else ""     # Layer 3: Review / Claude
        self.lavender = fg_rgb(167, 139, 250) if on else ""  # Thinking reasoning
        self.rose = fg_rgb(236, 72, 153) if on else ""       # Layer 4: Solve
        self.amber = fg_rgb(245, 158, 11) if on else ""      # Layer 5: Fallback / Command
        self.teal = fg_rgb(20, 184, 166) if on else ""       # Layer 6: SuperARIS Handles
        self.red = fg_rgb(239, 68, 68) if on else ""         # Error / Blocked

    def paint(self, text: str, *styles: str) -> str:
        if not self.on or not styles:
            return text
        return "".join(styles) + text + self.reset

    def provider_color(self, backend: str, slug: str = "") -> str:
        if backend == "codex":
            return self.emerald
        if backend == "claude" or "claude" in slug.lower():
            return self.violet
        if backend == "gemini":
            return self.cyan
        return self.blue

    def role_layer_color(self, role: str) -> str:
        return {
            "plan": self.cyan,
            "build": self.emerald,
            "review": self.violet,
            "solve": self.rose,
            "fallback": self.amber,
        }.get(role, self.indigo)


T = Theme()


# ---------------------------------------------------------------------------
# FUGUE · the two strokes of an F share the stem of a quaver (fugue.svg).
# ---------------------------------------------------------------------------

BRAND = "赋格 · FUGUE"
LOGO = (
    "....tttttttt",
    "....ttttttt.",
    "....bb......",
    "....bbbbbb..",
    "...ibbbbb...",
    "...ii.......",
    ".ppii.......",
    "pppii.......",
    "pppp........",
    ".pp.........",
)


def render_pixel_logo() -> list[str]:
    palette = {"t": (6, 172, 182), "b": (51, 120, 236), "i": (86, 91, 234), "p": (139, 73, 232)}
    lines = []
    for upper, lower in zip(LOGO[::2], LOGO[1::2]):
        cells = []
        for a, b in zip(upper, lower):
            top, bottom = palette.get(a), palette.get(b)
            glyph = (" " if not bottom else "▄") if not top else ("▀" if not bottom else "█")
            if T.on and top and bottom and top != bottom:
                cells.append(T.paint("▀", fg_rgb(*top), bg_rgb(*bottom)))
            elif T.on and (top or bottom):
                cells.append(T.paint(glyph, fg_rgb(*(top or bottom))))
            else:
                cells.append(glyph)
        lines.append("".join(cells))
    return lines


# ---------------------------------------------------------------------------
# Display Cell Helpers & Open-Right Spine Panels (Zero CJK Right-Wall Drift)
# ---------------------------------------------------------------------------

def char_width(ch: str) -> int:
    if not ch or unicodedata.combining(ch):
        return 0
    if ord(ch) < 32 or (0x7F <= ord(ch) < 0xA0):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1


def disp_width(text: str) -> int:
    clean = ANSI_RE.sub("", text)
    return sum(char_width(ch) for ch in clean)


def clip_cells(text: str, max_cells: int, ellipsis: str = "...") -> str:
    if max_cells <= 0:
        return ""
    clean = " ".join(ANSI_RE.sub("", str(text)).splitlines())
    if disp_width(clean) <= max_cells:
        return clean
    ell_w = disp_width(ellipsis)
    budget = max(0, max_cells - ell_w)
    used = 0
    out: list[str] = []
    for ch in clean:
        w = char_width(ch)
        if used + w > budget:
            break
        out.append(ch)
        used += w
    return "".join(out) + (ellipsis if max_cells >= ell_w else "")


def pad_cells(text: str, width: int) -> str:
    return text + (" " * max(0, width - disp_width(text)))


def wrap_cells(text: str, width: int, max_lines: int | None = 12) -> list[str]:
    width = max(20, width)
    lines: list[str] = []
    for raw_line in str(text).splitlines():
        raw_line = raw_line.rstrip()
        if not raw_line:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        cur: list[str] = []
        used = 0
        for ch in raw_line:
            if ord(ch) < 32 and ch != "\t":
                continue
            if ch == "\t":
                ch = "  "
            for sub in ch:
                w = char_width(sub)
                if used + w > width and cur:
                    lines.append("".join(cur))
                    if max_lines is not None and len(lines) >= max_lines:
                        lines[-1] = clip_cells(lines[-1], width - 3) + "..."
                        return lines
                    cur = [sub]
                    used = w
                else:
                    cur.append(sub)
                    used += w
        if cur:
            lines.append("".join(cur))
            if max_lines is not None and len(lines) >= max_lines:
                return lines
    return lines or ["-"]


def terminal_width(default: int = 88) -> int:
    # Herdr may inherit a stale COLUMNS from the login shell before the pane settles.
    try:
        cols = os.get_terminal_size(sys.stdout.fileno()).columns
    except (OSError, AttributeError, ValueError):
        cols = 0
    return cols or shutil.get_terminal_size((default, 28)).columns


def term_cols(default: int = 88) -> int:
    return max(30, min(terminal_width(default) - 2, 96))


def spine_panel(
    title: str,
    rows: list[str],
    *,
    width: int | None = None,
    footer: str = "",
    accent: str | None = None,
) -> str:
    """Render sleek open-right spine panel (`╭─` / `│` / `╰─`), immune to CJK font width quirks."""
    w = width or term_cols()
    spine_col = accent or T.border
    out: list[str] = []
    if title:
        t_clean = f" {title} "
        dashes = max(4, w - 3 - disp_width(t_clean))
        out.append(
            T.paint("╭─", spine_col)
            + T.paint(t_clean, accent or T.bold, T.bold)
            + T.paint("─" * dashes, T.border)
        )
    else:
        out.append(T.paint("╭" + "─" * (w - 1), spine_col))

    for row in rows:
        if row == "---":
            out.append(T.paint("├" + "─" * (w - 1), T.border))
        else:
            out.append(T.paint("│ ", spine_col) + row)

    if footer:
        f_clean = f" {clip_cells(footer, w - 6)} "
        dashes = max(4, w - 3 - disp_width(f_clean))
        out.append(
            T.paint("╰─", spine_col)
            + T.paint(f_clean, T.dim)
            + T.paint("─" * dashes, T.border)
        )
    else:
        out.append(T.paint("╰" + "─" * (w - 1), spine_col))
    return "\n".join(out)


def short_path(path: Path) -> str:
    home = str(Path.home())
    raw = str(path)
    return "~" + raw[len(home):] if raw.startswith(home) else raw


ROLE_META = {
    "plan": ("01", "方案设计", "只读规划", "阅读项目与记忆，输出可执行方案、验收条件与测试建议"),
    "build": ("02", "代码实施", "读写编码", "按方案落地代码改动并执行测试，遇深层阻碍可升级攻坚"),
    "review": ("03", "独立审核", "AGY 额度", "走 AGY 额度独立核查磁盘改动与测试证据，把控合并质量"),
    "solve": ("04", "疑难攻坚", "AGY 额度", "接管重大架构分歧或反复失败，定位根因修复后重交独立审核"),
    "fallback": ("05", "备用审核", "零额兜底", "当 AGY Claude 配额耗尽时自动接管独立审核，保障流程不断流"),
}


def render_startup_banner(
    project: Path,
    routes: dict[str, str],
    *,
    git_badge: str = "",
    pending_runs: int = 0,
) -> str:
    """Compact home header with the active ensemble and optional workspace state."""
    room = term_cols() - 17
    details = []
    if pending_runs:
        details.append(f"{pending_runs} 个待续跑 · /resume")
    if git_badge:
        details.append(git_badge)
    info_rows = [
        "",
        T.paint("F U G U E", T.indigo, T.bold) + T.paint("  赋格", T.bold)
        + T.paint("   Herdr × SuperARIS", T.dim),
        T.paint(active_preset_name(routes), T.violet, T.bold) + T.paint("   Shift+Tab 调整声部", T.dim),
        T.paint(clip_cells("   ·   ".join(details), room), T.dim) if details
        else T.paint("01 方案   →   02 实施   →   03 审核", T.dim),
        "",
    ]
    return "\n" + "\n".join(f"  {art}   {info}".rstrip() for art, info in zip(render_pixel_logo(), info_rows))


# ---------------------------------------------------------------------------
# Raw Terminal Key Reader & In-Place Frame Renderer
# ---------------------------------------------------------------------------

class _InPlaceFrame:
    def __init__(self):
        self.prev_lines = 0

    def draw(self, text: str) -> None:
        lines = text.split("\n")
        buf: list[str] = []
        if self.prev_lines > 1:
            buf.append(f"\033[{self.prev_lines - 1}A")
        buf.append("\r\033[J")
        buf.append("\n".join(lines))
        sys.stdout.write("".join(buf))
        sys.stdout.flush()
        self.prev_lines = len(lines)

    def clear(self) -> None:
        if self.prev_lines <= 0:
            return
        buf: list[str] = []
        if self.prev_lines > 1:
            buf.append(f"\033[{self.prev_lines - 1}A")
        buf.append("\r\033[J")
        sys.stdout.write("".join(buf))
        sys.stdout.flush()
        self.prev_lines = 0


def discard_pending_input() -> None:
    """An Enter typed while waiting for the planner must never approve an unseen plan."""
    if termios is not None and sys.stdin.isatty():
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def _read_key_events() -> list[str]:
    fd = sys.stdin.fileno()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    chunks = [os.read(fd, 4096)]
    while select.select([fd], [], [], 0.008)[0]:
        more = os.read(fd, 4096)
        if not more:
            break
        chunks.append(more)
    raw = b"".join(chunks)
    if not raw:
        return ["CTRL_D"]
    # A pasted trailing newline must not submit a task or accept a proposal.
    while raw.rfind(b"\x1b[200~") > raw.rfind(b"\x1b[201~"):
        if not select.select([fd], [], [], 1.0)[0]:
            raw += b"\x1b[201~"
            break
        more = os.read(fd, 4096)
        if not more:
            return ["CTRL_D"]
        raw += more
    text = decoder.decode(raw, final=True)
    text = re.sub(r"\x1b\[200~(.*?)\x1b\[201~",
                  lambda m: re.sub(r"[\x00-\x1f\x7f]+", " ", m[1]), text, flags=re.S)

    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b":
            if i + 1 < n and text[i + 1] == "[":
                j = i + 2
                while j < n and not ("@" <= text[j] <= "~"):
                    j += 1
                if j < n:
                    seq = text[i + 2 : j + 1]
                    i = j + 1
                    if seq == "A":
                        tokens.append("UP")
                    elif seq == "B":
                        tokens.append("DOWN")
                    elif seq == "C":
                        tokens.append("RIGHT")
                    elif seq == "D":
                        tokens.append("LEFT")
                    elif seq == "Z":
                        tokens.append("SHIFT_TAB")
                    elif seq in ("H", "1~", "7~"):
                        tokens.append("HOME")
                    elif seq in ("F", "4~", "8~"):
                        tokens.append("END")
                    elif seq == "3~":
                        tokens.append("DELETE")
                    continue
            elif i + 1 < n and text[i + 1] == "O":
                if i + 2 < n:
                    code = text[i + 2]
                    i += 3
                    if code == "A":
                        tokens.append("UP")
                    elif code == "B":
                        tokens.append("DOWN")
                    elif code == "C":
                        tokens.append("RIGHT")
                    elif code == "D":
                        tokens.append("LEFT")
                    continue
            tokens.append("ESC")
            i += 1
        elif ch in ("\r", "\n"):
            tokens.append("ENTER")
            if ch == "\r" and i + 1 < n and text[i + 1] == "\n":
                i += 2
            else:
                i += 1
        elif ch == "\t":
            tokens.append("TAB")
            i += 1
        elif ch in ("\x7f", "\x08"):
            tokens.append("BACKSPACE")
            i += 1
        elif ch == "\x07":
            tokens.append("CTRL_G")
            i += 1
        elif ch == "\x03":
            tokens.append("CTRL_C")
            i += 1
        elif ch == "\x04":
            tokens.append("CTRL_D")
            i += 1
        elif ch == "\x01":
            tokens.append("HOME")
            i += 1
        elif ch == "\x05":
            tokens.append("END")
            i += 1
        elif ch == "\x15":
            tokens.append("CTRL_U")
            i += 1
        elif ch == "\x0b":
            tokens.append("CTRL_K")
            i += 1
        elif ch == "\x0c":
            tokens.append("CTRL_L")
            i += 1
        elif ch == "\x10":
            tokens.append("UP")
            i += 1
        elif ch == "\x0e":
            tokens.append("DOWN")
            i += 1
        elif ch == "\x12":
            tokens.append("CTRL_R")
            i += 1
        elif ord(ch) >= 32:
            tokens.append(ch)
            i += 1
        else:
            i += 1
    return tokens


class _RawMode:
    def __init__(self):
        self.fd: int | None = None
        self.old = None

    def __enter__(self):
        if termios is not None and tty is not None and sys.stdin.isatty() and sys.stdout.isatty():
            self.fd = sys.stdin.fileno()
            self.old = termios.tcgetattr(self.fd)
            attrs = termios.tcgetattr(self.fd)
            attrs[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
            attrs[0] &= ~(termios.IXON | termios.ICRNL)
            attrs[6][termios.VMIN] = 1
            attrs[6][termios.VTIME] = 0
            termios.tcsetattr(self.fd, termios.TCSADRAIN, attrs)
        return self

    def __exit__(self, *_):
        if self.fd is not None and self.old is not None and termios is not None:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)


# ---------------------------------------------------------------------------
# AGY-Style 2D "交响曲 (Symphony)" ↑ ↓ ← → Selector
# ---------------------------------------------------------------------------

EFFORT_BARS: dict[str, tuple[str, str]] = {
    "": ("────", "—"),
    "none": ("────", "None"),
    "minimal": ("▁───", "Min"),
    "low": ("▂───", "Low"),
    "medium": ("▂▄──", "Med"),
    "high": ("▂▄▆─", "High"),
    "xhigh": ("▂▄▆█", "XHigh"),
    "max": ("████", "Max"),
    "ultra": ("████", "Ultra"),
    "persistent": ("████", "持续"),
}


def render_effort_chip(effort: str, *, active: bool, color: str) -> str:
    bars, label = EFFORT_BARS.get(effort, ("▂▄▆─", effort.capitalize()))
    if active:
        return (
            T.paint("◀ ", T.blue, T.bold)
            + T.paint(bars, color, T.bold)
            + " "
            + pad_cells(T.paint(label, T.bold), 5)
            + T.paint(" ▶", T.blue, T.bold)
        )
    bar_col = color if effort else T.dim
    return f"  {T.paint(bars, bar_col)} {pad_cells(T.paint(label, T.dim if not effort else color), 5)}  "


def prompt_inline_input(title: str, prompt_label: str, default: str = "") -> str | None:
    if not (sys.stdin.isatty() and sys.stdout.isatty() and termios is not None):
        raw = input(f"{prompt_label} [{default}] › ").strip()
        return raw or default or None

    buf = list(default)
    pos = len(buf)
    frame = _InPlaceFrame()
    w = term_cols()

    with _RawMode():
        while True:
            before = "".join(buf[:pos])
            after = "".join(buf[pos:])
            cursor_ch = after[0] if after else " "
            rest = after[1:] if after else ""
            styled_line = (
                T.paint(f"{prompt_label} › ", T.blue, T.bold)
                + before
                + T.paint(cursor_ch, "\033[7m" if T.on else "")
                + rest
            )
            frame.draw(spine_panel(title, [styled_line], width=w, footer="Enter 确认 · Ctrl+U 清空 · Esc 取消", accent=T.blue))

            for ev in _read_key_events():
                if ev in ("ESC", "CTRL_C", "CTRL_D"):
                    frame.clear()
                    return None
                if ev == "ENTER":
                    frame.clear()
                    return "".join(buf).strip()
                if ev == "LEFT":
                    pos = max(0, pos - 1)
                elif ev == "RIGHT":
                    pos = min(len(buf), pos + 1)
                elif ev == "HOME":
                    pos = 0
                elif ev == "END":
                    pos = len(buf)
                elif ev == "BACKSPACE":
                    if pos > 0:
                        buf.pop(pos - 1)
                        pos -= 1
                elif ev == "DELETE":
                    if pos < len(buf):
                        buf.pop(pos)
                elif ev == "CTRL_U":
                    buf.clear()
                    pos = 0
                elif ev == "CTRL_K":
                    del buf[pos:]
                elif len(ev) == 1:
                    buf.insert(pos, ev)
                    pos += 1


def interactive_symphony_selector(
    root: Path,
    base_dir: Path,
    current_routes: dict[str, str],
    validate_fn,
    save_project_fn,
    save_global_fn=None,
    *,
    start_on_preset: bool = False,
) -> dict[str, str]:
    """AGY Orchestrator ('交响曲') style 2D selector controlled via ↑ ↓ ← → and Tab.

    - Row 0: Symphony Preset combination (`←/→` switches full combination live)
    - Rows 1..5: The 5 workflow roles (`plan`, `build`, `review`, `solve`, `fallback`)
      - Col 0 (Model Family): `←/→` cycles model families
      - Col 1 (Reasoning Effort): `←/→` steps effort meter (`▂▄▆█`)
      - `Tab` / `Space` / `e`: toggles horizontal stop between [模型] and [强度]
    """
    routes = dict(current_routes)
    discovered = discover_models(root)
    _, codex_effort = configured_codex()
    roles = ("plan", "build", "review", "solve", "fallback")

    # row_idx: 0 = Preset row, 1..5 = roles[0..4]
    row_idx = 0 if start_on_preset else 1
    col_idx = 0  # 0 = model family stop, 1 = effort bar stop
    notice = ""
    frame = _InPlaceFrame()
    w = term_cols()

    def resolve_state(role: str, route: str) -> tuple[list[SymphonyFamily], int, str]:
        fams = symphony_families_for_role(role, route, discovered)
        for idx, fam in enumerate(fams):
            matched_eff = fam.match_route(route)
            if matched_eff is not None:
                if not matched_eff and fam.backend == "codex" and codex_effort in fam.selectable_efforts:
                    matched_eff = codex_effort
                return fams, idx, matched_eff
        return fams, 0, fams[0].default_effort

    def current_preset_index() -> int:
        for idx, preset in enumerate(PRESETS):
            if preset["routes"] == routes:
                return idx
        return -1

    with _RawMode():
        sys.stdout.write("\033[?25l")
        sys.stdout.flush()
        try:
            while True:
                p_idx = current_preset_index()
                p_name = PRESETS[p_idx]["name"] if p_idx >= 0 else "✦ 自定义合奏"
                p_desc = (
                    PRESETS[p_idx]["desc"]
                    if p_idx >= 0
                    else "已单独微调各声部模型 · 按 ←/→ 可随时切回整套预设组合"
                )

                rows_ui: list[str] = []
                # Row 0: Symphony Preset Switcher
                on_preset = row_idx == 0
                ptr0 = T.paint("❯ ", T.violet, T.bold) if on_preset else "  "
                lbl0 = pad_cells(T.paint("00 合奏预设", T.violet if on_preset else T.bold, T.bold), 13)
                if on_preset:
                    chip0 = (
                        T.paint("◀ ", T.violet, T.bold)
                        + T.paint(pad_cells(p_name, 22), T.violet, T.bold)
                        + T.paint(" ▶", T.violet, T.bold)
                    )
                else:
                    chip0 = "  " + pad_cells(T.paint(p_name, T.violet), 22) + "  "
                dots = "  ".join(
                    T.paint("●", T.violet, T.bold) if i == p_idx else T.paint("○", T.dim)
                    for i in range(len(PRESETS))
                )
                rows_ui.append(f"{ptr0}{lbl0} {chip0}   {dots}")
                rows_ui.append("---")

                active_detail = p_desc
                for r_pos, role in enumerate(roles, 1):
                    num, rtitle, mode_tag, duty = ROLE_META[role]
                    route = routes[role]
                    fams, f_idx, eff = resolve_state(role, route)
                    fam = fams[f_idx]
                    rcol = T.role_layer_color(role)
                    pcol = T.provider_color(fam.backend, fam.base_slug)
                    on_row = row_idx == r_pos
                    on_model = on_row and col_idx == 0
                    on_effort = on_row and col_idx == 1

                    ptr = T.paint("❯ ", rcol, T.bold) if on_row else "  "
                    role_col = pad_cells(T.paint(f"{num} {rtitle}", rcol if on_row else T.bold, T.bold), 13)

                    fam_label = clip_cells(fam.title, 24)
                    if on_model:
                        model_chip = (
                            T.paint("◀ ", T.blue, T.bold)
                            + pad_cells(T.paint(fam_label, pcol, T.bold), 24)
                            + T.paint(" ▶", T.blue, T.bold)
                        )
                    else:
                        model_chip = "  " + pad_cells(T.paint(fam_label, pcol if on_row else ""), 24) + "  "

                    if eff not in fam.efforts:
                        label = EFFORT_BARS[eff][1]
                        eff_chip = pad_cells(T.paint(f"  {label} 未列出", T.amber), 14)
                    elif fam.selectable_efforts:
                        eff_chip = render_effort_chip(eff, active=on_effort, color=pcol)
                    else:
                        fixed_txt = T.paint("◀ 固定强度 ▶", T.dim) if on_effort else T.paint("  固定强度  ", T.dim)
                        eff_chip = pad_cells(fixed_txt, 14)

                    tag_col = T.paint(mode_tag, T.amber if role == "fallback" else T.dim)
                    rows_ui.append(f"{ptr}{role_col} {model_chip} {eff_chip}  {tag_col}")

                    if on_row:
                        active_detail = f"[{rtitle}] {fam.note}  ·  实际路由 {route}"
                        if eff not in fam.efforts:
                            active_detail = f"{route} 的强度未列出，切至强度后按 ← 或 → 重新选择"

                rows_ui.append("---")
                rows_ui.append(T.paint("✦ ", T.indigo, T.bold) + clip_cells(notice or active_detail, w - 8))

                footer = "↑↓ 选声部 · ←→ 切换模型/组合 · Tab 切至强度 · c 自定义 · g 全局默认 · Enter 完成"
                frame.draw(
                    spine_panel(
                        "♪ 赋格 · 声部编排",
                        rows_ui,
                        width=w,
                        footer=footer,
                        accent=T.violet,
                    )
                )
                notice = ""

                for ev in _read_key_events():
                    if ev in ("CTRL_C", "CTRL_D", "ESC", "q", "Q"):
                        frame.clear()
                        save_project_fn(routes)
                        return routes
                    if ev == "ENTER":
                        frame.clear()
                        save_project_fn(routes)
                        summary = "  ·  ".join(
                            f"{ROLE_META[r][1]} {format_route_display(routes[r])[1]}"
                            for r in ("plan", "build", "review", "fallback")
                        )
                        print(
                            T.paint("  ♪ 已切换合奏：", T.violet, T.bold)
                            + T.paint(active_preset_name(routes), T.bold)
                            + T.paint(f"  ({summary})", T.dim)
                        )
                        return routes
                    if ev == "UP":
                        row_idx = (row_idx - 1) % (len(roles) + 1)
                        if row_idx == 0:
                            col_idx = 0
                    elif ev == "DOWN":
                        row_idx = (row_idx + 1) % (len(roles) + 1)
                        if row_idx == 0:
                            col_idx = 0
                    elif ev in ("TAB", "SHIFT_TAB", " ", "e", "E"):
                        if row_idx == 0:
                            row_idx = 1
                            col_idx = 0
                        else:
                            col_idx = 1 - col_idx
                    elif ev in ("LEFT", "RIGHT"):
                        step = 1 if ev == "RIGHT" else -1
                        if row_idx == 0:
                            cur_p = current_preset_index()
                            nxt_p = (0 if cur_p < 0 else (cur_p + step) % len(PRESETS))
                            routes = validate_fn(dict(PRESETS[nxt_p]["routes"]))
                        else:
                            role = roles[row_idx - 1]
                            fams, f_idx, eff = resolve_state(role, routes[role])
                            if col_idx == 0:
                                new_fam = fams[(f_idx + step) % len(fams)]
                                kept_eff = eff if eff in new_fam.selectable_efforts else new_fam.default_effort
                                routes = validate_fn({**routes, role: new_fam.route_for(kept_eff)})
                            else:
                                fam = fams[f_idx]
                                levels = fam.selectable_efforts
                                if levels:
                                    e_pos = levels.index(eff) if eff in levels else (-1 if step > 0 else 0)
                                    new_eff = levels[(e_pos + step) % len(levels)]
                                    routes = validate_fn({**routes, role: fam.route_for(new_eff)})
                                elif eff:
                                    routes = validate_fn({**routes, role: fam.route_for()})
                                else:
                                    notice = f"{fam.title} 不支持调整思考强度，按 Tab 可切回模型列"
                    elif ev in ("1", "2", "3", "4", "5"):
                        row_idx = int(ev)
                    elif ev == "0":
                        row_idx = 0
                        col_idx = 0
                    elif ev == "CTRL_R":
                        frame.clear()
                        print(T.paint("  ⟳ 正在同步本机 AGY 与 Codex 模型目录...", T.blue), flush=True)
                        discovered = discover_models(root, refresh_agy=True)
                        notice = "已同步最新本机模型列表"
                    elif ev in ("g", "G") and save_global_fn is not None:
                        save_project_fn(routes)
                        save_global_fn(routes)
                        notice = f"✓ 已保存为当前项目及全局默认 ({base_dir / 'models.json'})"
                    elif ev in ("c", "C"):
                        target_role = roles[row_idx - 1] if row_idx > 0 else "plan"
                        frame.clear()
                        typed = prompt_inline_input(
                            f"自定义「{ROLE_META[target_role][1]}」路由",
                            "客户端:模型ID[@强度]",
                            routes[target_role],
                        )
                        if typed:
                            try:
                                routes = validate_fn({**routes, target_role: typed})
                                notice = f"✓ 已设置 {ROLE_META[target_role][1]} → {typed}"
                            except ValueError as exc:
                                notice = f"✗ {exc}"
        finally:
            sys.stdout.write("\033[?25h")
            sys.stdout.flush()


# ---------------------------------------------------------------------------
# Generic Interactive List Selector (for /resume, /runs, quota recovery)
# ---------------------------------------------------------------------------

@dataclass
class SelectOption:
    value: str
    label: str
    badge: str = ""
    badge_color: str = ""
    detail: str = ""
    tag: str = ""


def interactive_select(
    title: str,
    options: list[SelectOption],
    *,
    subtitle: str = "",
    initial_value: str | None = None,
    searchable: bool = True,
    hotkeys: dict[str, str] | None = None,
    max_visible: int = 9,
) -> tuple[str, str | None]:
    if not options:
        return ("cancel", None)
    hotkeys = hotkeys or {}

    if not (sys.stdin.isatty() and sys.stdout.isatty() and termios is not None):
        print(f"\n{title}")
        for idx, opt in enumerate(options, 1):
            prefix = f"[{opt.badge}] " if opt.badge else ""
            print(f" {idx}. {prefix}{opt.label}")
        raw = input("选择编号（回车取消）› ").strip()
        if raw.isdecimal() and 1 <= int(raw) <= len(options):
            return ("select", options[int(raw) - 1].value)
        return ("cancel", None)

    cursor = next((i for i, o in enumerate(options) if o.value == initial_value), 0)
    query = ""
    frame = _InPlaceFrame()
    w = term_cols()

    def filtered() -> list[SelectOption]:
        if not query:
            return options
        q = query.casefold()
        return [
            o for o in options
            if q in o.label.casefold() or q in o.value.casefold() or q in o.badge.casefold() or q in o.detail.casefold()
        ]

    with _RawMode():
        sys.stdout.write("\033[?25l")
        sys.stdout.flush()
        try:
            while True:
                vis = filtered()
                cursor = max(0, min(cursor, len(vis) - 1)) if vis else 0
                rows: list[str] = []
                if subtitle:
                    rows.append(T.paint(clip_cells(subtitle, w - 6), T.dim))
                if searchable:
                    q_disp = T.paint(query, T.bold) + T.paint("▏", T.blue) if query else T.paint("输入关键词筛选...", T.dim)
                    rows.append(T.paint("⌕ ", T.blue, T.bold) + q_disp)
                if rows:
                    rows.append("---")

                if not vis:
                    rows.append(T.paint("  无匹配项，按 Backspace 修改筛选词", T.amber))
                else:
                    start = max(0, min(cursor - max_visible // 2, max(0, len(vis) - max_visible)))
                    end = min(len(vis), start + max_visible)
                    for idx in range(start, end):
                        opt = vis[idx]
                        active = idx == cursor
                        ptr = T.paint("❯ ", T.blue, T.bold) if active else "  "
                        bcol = opt.badge_color or T.blue
                        btxt = pad_cells(T.paint(f"[{opt.badge}]", bcol, T.bold), 10) + " " if opt.badge else ""
                        ttxt = f"  {T.paint(opt.tag, T.dim)}" if opt.tag else ""
                        lbl = T.paint(clip_cells(opt.label, w - 24), T.blue, T.bold) if active else clip_cells(opt.label, w - 24)
                        rows.append(f"{ptr}{btxt}{lbl}{ttxt}")
                if vis and vis[cursor].detail:
                    rows.append("---")
                    rows.append(T.paint(clip_cells(vis[cursor].detail, w - 6), T.dim))

                hint_parts = ["↑/↓ 选择", "Enter 确认"]
                for hk, hdesc in hotkeys.items():
                    hint_parts.append(f"{hk} {hdesc}")
                hint_parts.append("Esc 返回")
                frame.draw(spine_panel(title, rows, width=w, footer=" · ".join(hint_parts), accent=T.blue))

                for ev in _read_key_events():
                    if ev in ("CTRL_C", "CTRL_D", "ESC"):
                        frame.clear()
                        return ("cancel", None)
                    if ev == "UP" and vis:
                        cursor = (cursor - 1) % len(vis)
                    elif ev == "DOWN" and vis:
                        cursor = (cursor + 1) % len(vis)
                    elif ev == "ENTER" and vis:
                        picked = vis[cursor].value
                        frame.clear()
                        return ("select", picked)
                    elif ev == "DELETE" and "d" in hotkeys and vis:
                        picked = vis[cursor].value
                        frame.clear()
                        return ("hotkey:d", picked)
                    elif ev == "BACKSPACE" and query:
                        query = query[:-1]
                        cursor = 0
                    elif ev == "CTRL_U":
                        query = ""
                        cursor = 0
                    elif len(ev) == 1:
                        if not query and ev in hotkeys and vis:
                            picked = vis[cursor].value
                            frame.clear()
                            return (f"hotkey:{ev}", picked)
                        if not searchable and ev in ("q", "Q"):
                            frame.clear()
                            return ("cancel", None)
                        if searchable:
                            query += ev
                            cursor = 0
        finally:
            sys.stdout.write("\033[?25h")
            sys.stdout.flush()


# ---------------------------------------------------------------------------
# Minimalist Composer with Slash-Command Palette (No `/usage`)
# ---------------------------------------------------------------------------

SLASH_COMMANDS: tuple[tuple[str, str, str], ...] = (
    ("/model", "声部编排", "用 ↑↓←→ 调整预设与各声部模型"),
    ("/gate", "方案确认", "切换本项目的确认模式，也可用 /gate on 或 /gate off"),
    ("/auto", "单次直通", "输入 /auto 任务内容，只让这次任务自动实施"),
    ("/board", "分层看板", "以多层配色查看 SuperARIS 五阶段状态（/board open 打开网页端）"),
    ("/resume", "续跑/结束", "继续执行未完成任务，或按 d 一键结束并移除待续跑任务"),
    ("/runs", "运行历史", "浏览历史流水线记录与各阶段交接摘要"),
    ("/doctor", "环境自检", "检查本机 AGY、Codex、Herdr 与 SuperARIS 连接状态"),
    ("/clear", "刷新界面", "清屏并回到极简初始头部"),
    ("/help", "快捷键说明", "查看方案确认、声部编排与兜底规则"),
    ("/quit", "退出控制台", "退出赋格控制台"),
)


def prompt_composer(
    history: list[str], *, confirming: bool = False, plan_gate: bool = True,
    toggle_gate: Callable[[], bool] | None = None,
) -> str | None:
    """Edit a task or a plan reply. Only an explicit empty Enter approves a plan."""
    if not (sys.stdin.isatty() and sys.stdout.isatty() and termios is not None):
        try:
            return input("\n› ")
        except EOFError:
            return None

    buf: list[str] = []
    pos = 0
    hist_idx = len(history)
    saved_draft = ""
    slash_cursor = 0
    frame = _InPlaceFrame()

    def matching_slash(text: str) -> list[tuple[str, str, str]]:
        if confirming or not text.startswith("/"):
            return []
        token = text.split()[0].casefold()
        if token in ("/symphony", "/preset", "/presets"):
            return [SLASH_COMMANDS[0]]
        return [cmd for cmd in SLASH_COMMANDS if cmd[0].startswith(token) or token[1:] in cmd[0]]

    with _RawMode():
        sys.stdout.write("\033[?2004h\033[?25l")
        sys.stdout.flush()
        try:
            while True:
                w = term_cols()
                current = "".join(buf)
                matches = matching_slash(current)
                slash_cursor = max(0, min(slash_cursor, len(matches) - 1)) if matches else 0

                rule = T.paint("─" * w, T.border)
                if not buf:
                    prompt_rows = [
                        " "
                        + T.paint("❯ ", T.blue, T.bold)
                        + T.paint(" ", "\033[7m" if T.on else "")
                        + T.paint(clip_cells(
                            "输入修改意见或追问，直接回车确认实施" if confirming
                            else "输入开发任务，或按 / 查看命令", w - 6), T.dim)
                    ]
                else:
                    before = "".join(buf[:pos])
                    after = "".join(buf[pos:])
                    cursor_ch = after[0] if after else " "
                    rest = after[1:] if after else ""
                    avail = w - 6
                    raw_with_marker = before + "\x00" + cursor_ch + "\x01" + rest
                    prompt_rows = []
                    cur_line: list[str] = []
                    used = 0
                    in_cursor = False
                    for ch in raw_with_marker:
                        if ch == "\x00":
                            in_cursor = True
                            continue
                        if ch == "\x01":
                            in_cursor = False
                            continue
                        cw = char_width(ch)
                        if used + cw > avail and cur_line:
                            prefix = " " + T.paint("❯ ", T.blue, T.bold) if not prompt_rows else "   "
                            prompt_rows.append(prefix + "".join(cur_line))
                            cur_line = []
                            used = 0
                        styled_ch = T.paint(ch, "\033[7m") if (in_cursor and T.on) else ch
                        cur_line.append(styled_ch)
                        used += cw
                    prefix = " " + T.paint("❯ ", T.blue, T.bold) if not prompt_rows else "   "
                    prompt_rows.append(prefix + "".join(cur_line))
                    if len(prompt_rows) > 6:
                        prompt_rows = prompt_rows[-6:]

                block = [rule, *prompt_rows, rule]

                if confirming:
                    block.append(
                        T.paint("  Enter ", T.emerald, T.bold) + "通过  "
                        + T.paint("/cancel ", T.rose) + "取消  "
                        + T.paint("Ctrl+C ", T.dim) + "暂存"
                    )
                elif matches:
                    for idx, (cmd, short, desc) in enumerate(matches):
                        sel = idx == slash_cursor
                        ptr = T.paint("  ❯ ", T.blue, T.bold) if sel else "    "
                        c_txt = pad_cells(T.paint(cmd, T.blue, T.bold) if sel else T.paint(cmd, T.bold), 10)
                        s_txt = pad_cells(T.paint(short, T.violet if sel else T.dim), 10)
                        d_txt = T.paint(clip_cells(desc, w - 26), T.bold if sel else T.dim)
                        block.append(f"{ptr}{c_txt} {s_txt} {d_txt}")
                else:
                    shortcuts = [
                        T.paint("● 先确认方案" if plan_gate else "● 全自动直通", T.teal if plan_gate else T.amber, T.bold)
                        + T.paint("  Ctrl+G 切换", T.dim),
                        T.paint("Shift+Tab ", T.violet) + "选模",
                        T.paint("/resume ", T.blue) + "续跑",
                        T.paint("/board ", T.teal) + "看板",
                        T.paint("/runs ", T.blue) + "记录",
                    ]
                    hint = "  "
                    for item in shortcuts:
                        if disp_width(hint + item) > w:
                            break
                        hint += item + "   "
                    block.append(hint.rstrip())

                frame.draw("\n".join(block))

                # Redraw even when a resize arrives before the first keystroke.
                while term_cols() == w and not select.select([sys.stdin], [], [], 0.35)[0]:
                    pass
                if term_cols() != w:
                    width = terminal_width()
                    frame.prev_lines = sum(max(1, (disp_width(line) + width - 1) // width) for line in block)
                    continue
                for ev in _read_key_events():
                    if confirming and ev in {"CTRL_C", "CTRL_D"}:
                        frame.clear()
                        return None
                    if ev == "CTRL_D" and not buf:
                        frame.clear()
                        return None
                    if ev == "CTRL_C":
                        if buf:
                            buf.clear()
                            pos = 0
                        else:
                            frame.clear()
                            return "/quit"
                    elif ev == "CTRL_G" and toggle_gate and not confirming:
                        plan_gate = toggle_gate()
                    elif ev == "CTRL_L" and not confirming:
                        frame.clear()
                        return "/clear"
                    elif ev == "SHIFT_TAB" and not confirming:
                        frame.clear()
                        return "/model"
                    elif ev == "ESC":
                        buf.clear()
                        pos = 0
                    elif ev == "TAB" and not confirming:
                        if not buf:
                            buf = list("/")
                            pos = 1
                        elif matches:
                            chosen_cmd = matches[slash_cursor][0]
                            buf = list(chosen_cmd)
                            pos = len(buf)
                    elif ev == "UP":
                        if matches:
                            slash_cursor = (slash_cursor - 1) % len(matches)
                        elif history:
                            if hist_idx == len(history):
                                saved_draft = "".join(buf)
                            if hist_idx > 0:
                                hist_idx -= 1
                                buf = list(history[hist_idx])
                                pos = len(buf)
                    elif ev == "DOWN":
                        if matches:
                            slash_cursor = (slash_cursor + 1) % len(matches)
                        elif hist_idx < len(history):
                            hist_idx += 1
                            restored = saved_draft if hist_idx == len(history) else history[hist_idx]
                            buf = list(restored)
                            pos = len(buf)
                    elif ev == "LEFT":
                        pos = max(0, pos - 1)
                    elif ev == "RIGHT":
                        pos = min(len(buf), pos + 1)
                    elif ev == "HOME":
                        pos = 0
                    elif ev == "END":
                        pos = len(buf)
                    elif ev == "BACKSPACE":
                        if pos > 0:
                            buf.pop(pos - 1)
                            pos -= 1
                    elif ev == "DELETE":
                        if pos < len(buf):
                            buf.pop(pos)
                    elif ev == "CTRL_U":
                        buf.clear()
                        pos = 0
                    elif ev == "CTRL_K":
                        del buf[pos:]
                    elif ev == "ENTER":
                        text = "".join(buf).strip()
                        if confirming:
                            if buf and not text:
                                buf.clear()
                                pos = 0
                                continue
                            frame.clear()
                            if text:
                                print(f"  {T.paint('你', T.indigo, T.bold)}  {text}", flush=True)
                            return text
                        if matches and " " not in text and matches == matching_slash(text):
                            text = matches[slash_cursor][0]
                        if not text:
                            continue
                        frame.clear()
                        if not text.startswith("/"):
                            print(f"\n  {T.paint('❯', T.blue, T.bold)} {T.paint(text, T.bold)}")
                        return text
                    elif len(ev) == 1:
                        if not confirming and not buf and ev == "?":
                            frame.clear()
                            return "/help"
                        buf.insert(pos, ev)
                        pos += 1
        finally:
            sys.stdout.write("\033[?2004l\033[?25h")
            sys.stdout.flush()


# ---------------------------------------------------------------------------
# Codex-CLI-Style Shimmering Thinking Chain & Stage Progress UI
# ---------------------------------------------------------------------------

# Base RGB stops for per-role shimmer wave
ROLE_SHIMMER_BASE: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "plan": ((72, 138, 190), (210, 248, 255)),      # Deep Cyan -> Ice Peak
    "build": ((52, 158, 122), (215, 255, 238)),     # Emerald -> Mint Peak
    "review": ((132, 102, 225), (238, 228, 255)),   # Violet -> Lavender Peak
    "solve": ((205, 82, 148), (255, 225, 242)),     # Rose -> Blush Peak
    "fallback": ((205, 142, 38), (255, 244, 205)),  # Amber -> Gold Peak
}


def shimmer_text(text: str, phase: float, role: str = "plan") -> str:
    """Render Codex-CLI-style traveling color wave shimmer across `text`."""
    if not T.on:
        return text
    base_rgb, peak_rgb = ROLE_SHIMMER_BASE.get(role, ((105, 125, 165), (235, 245, 255)))
    chars = list(text)
    n = max(1, len(chars))
    center = (phase * 2.4) % (n + 10) - 5.0
    out: list[str] = []
    for idx, ch in enumerate(chars):
        if ch == " ":
            out.append(" ")
            continue
        dist = abs(idx - center)
        weight = max(0.0, math.cos(min(dist / 4.2, 1.0) * (math.pi / 2.0))) ** 1.8
        r = int(base_rgb[0] + (peak_rgb[0] - base_rgb[0]) * weight)
        g = int(base_rgb[1] + (peak_rgb[1] - base_rgb[1]) * weight)
        b = int(base_rgb[2] + (peak_rgb[2] - base_rgb[2]) * weight)
        bold = "\033[1m" if weight > 0.62 else ""
        out.append(f"{bold}{fg_rgb(r, g, b)}{ch}{T.reset}")
    return "".join(out)


STEP_STYLES: dict[str, tuple[str, str]] = {
    "thought": ("思考", "lavender"),
    "explore": ("探索", "cyan"),
    "command": ("命令", "amber"),
    "edit": ("变更", "emerald"),
    "subagent": ("协同", "blue"),
}


class StageProgressUI:
    """Codex-CLI-inspired multi-color thinking chain + traveling shimmer status bar."""

    def __init__(self, interactive: bool | None = None):
        self.interactive = (sys.stdout.isatty() and _colors_enabled()) if interactive is None else interactive
        self._tick_count = 0
        self._start_ts = 0.0
        self._active_role = "plan"
        self._printed_steps = 0

    def _style_for_step(self, kind: str) -> tuple[str, str]:
        label, attr = STEP_STYLES.get(kind, ("进展", "dim"))
        return label, getattr(T, attr, T.dim)

    def render_breadcrumb(self, active_role: str, completed_roles: list[str], fallback_active: bool) -> str:
        review_key = "fallback" if fallback_active else "review"
        chain = ["plan", "build", review_key]
        if active_role == "solve" or "solve" in completed_roles:
            chain = ["plan", "build", "solve", review_key]
        parts: list[str] = []
        for r in chain:
            _, rtitle, _, _ = ROLE_META[r]
            rcol = T.role_layer_color(r)
            if r == active_role:
                parts.append(T.paint(f"● {rtitle}", rcol, T.bold))
            elif r in completed_roles:
                parts.append(T.paint(f"✓ {rtitle}", T.dim))
            else:
                parts.append(T.paint(f"○ {rtitle}", T.border))
        return T.paint("  ───  ", T.border).join(parts)

    def start_stage(self, role: str, route: str, history: list[dict], fallback_active: bool) -> None:
        self._active_role = role
        self._start_ts = time.monotonic()
        self._tick_count = 0
        self._printed_steps = 0
        done_roles = [h["role"] for h in history]
        num, rtitle, mode_tag, _ = ROLE_META[role]
        backend, slug, _ = parse_route(route)
        badge, friendly, slug_disp = format_route_display(route)
        rcol = T.role_layer_color(role)
        pcol = T.provider_color(backend, slug)

        if not self.interactive:
            print(f"\n▶ {rtitle} · {route}", flush=True)
            return

        print(f"\n  {self.render_breadcrumb(role, done_roles, fallback_active)}")
        print(
            f"  {T.paint('▎', rcol, T.bold)} {T.paint(f'{num} {rtitle}', rcol, T.bold)}  "
            f"{T.paint(f'[{badge}]', pcol, T.bold)} {T.paint(friendly, T.bold)} "
            f"{T.paint(f'({slug_disp} · {mode_tag})', T.dim)}",
            flush=True,
        )

    def _emit_step_line(self, kind: str, text: str) -> None:
        if self._printed_steps >= 16:
            return
        label, col = self._style_for_step(kind)
        w = term_cols()
        body = clip_cells(text, w - 16)
        if kind == "thought":
            styled_body = T.paint(body, col, T.italic)
        elif kind in ("command", "edit"):
            styled_body = T.paint(body, col)
        else:
            styled_body = T.paint(body, T.dim)
        bullet = T.paint("•", col, T.bold)
        tag = T.paint(f"{label}", col, T.bold)
        sys.stdout.write(f"\r\033[K    {bullet} {tag}  {styled_body}\n")
        self._printed_steps += 1

    def tick(self, elapsed: float, latest: tuple[str, str], fresh_steps: list[tuple[str, str]]) -> None:
        if not self.interactive:
            return
        for kind, msg in fresh_steps:
            self._emit_step_line(kind, msg)

        glyph = SPINNER_FRAMES[self._tick_count % len(SPINNER_FRAMES)]
        self._tick_count += 1
        mins, secs = divmod(int(elapsed), 60)
        clock = f"{mins:02d}:{secs:02d}" if mins else f"{secs}s"
        w = term_cols()
        cur_kind, cur_msg = latest
        step_lbl, step_col = self._style_for_step(cur_kind)
        shimmer_head = shimmer_text(f"{glyph} {step_lbl}中", self._tick_count * 0.75, self._active_role)
        preview = clip_cells(cur_msg, max(20, w - 26))
        line = (
            f"\r\033[K    {shimmer_head}  "
            f"{T.paint(preview, step_col if cur_kind != 'explore' else T.dim)}  "
            f"{T.paint(f'({clock})', T.dim)}"
        )
        sys.stdout.write(line)
        sys.stdout.flush()

    def clear_tick(self) -> None:
        if self.interactive:
            sys.stdout.write("\r\033[K")
            sys.stdout.flush()

    def finish_stage(self, role: str, route: str, status: str, summary: str, note_rel: str) -> None:
        self.clear_tick()
        elapsed = max(0.1, time.monotonic() - self._start_ts) if self._start_ts else 0.0
        if not self.interactive:
            print(f"  {status} · {summary}", flush=True)
            return

        status_styles = {
            "ready": (T.cyan, "✓ 方案就绪 (READY)"),
            "done": (T.emerald, "✓ 实施完成 (DONE)"),
            "approve": (T.emerald, "★ 审核通过 (APPROVE)"),
            "revise": (T.amber, "↻ 退回修改 (REVISE)"),
            "escalate": (T.rose, "⚡ 升级疑难攻坚 (ESCALATE)"),
            "blocked": (T.red, "⏸ 外部阻塞 (BLOCKED)"),
        }
        scol, slabel = status_styles.get(status, (T.blue, status.upper()))
        w = term_cols()
        rows = [
            f"{T.paint(slabel, scol, T.bold)}   {T.paint(f'{elapsed:.1f}s  ·  {note_rel}', T.dim)}",
            "---",
            *wrap_cells(summary, w - 6, max_lines=10),
        ]
        print(spine_panel("", rows, width=w, accent=scol), flush=True)

    def quota_fallback_notice(self, failed_route: str, fallback_route: str, reason: str = "") -> None:
        self.clear_tick()
        if not self.interactive:
            print(f"  Claude 审核额度已用完，转交 {fallback_route}。", flush=True)
            return
        _, fb_title, fb_slug = format_route_display(fallback_route)
        w = term_cols()
        rows = [
            T.paint("⚡ AGY Claude 审核额度已耗尽 · 自动切换备用审核声部", T.amber, T.bold),
            f"原通道 {T.paint(failed_route, T.dim)} → 已无缝转交 {T.paint(f'{fb_title} ({fb_slug})', T.emerald, T.bold)}",
        ]
        if reason:
            rows.append(T.paint(clip_cells(f"诊断：{reason}", w - 6), T.dim))
        print(spine_panel("", rows, width=w, accent=T.amber), flush=True)


# ---------------------------------------------------------------------------
# Multi-Color Layered SuperARIS `/board` & Info Panels
# ---------------------------------------------------------------------------

def render_layered_board(
    project: Path,
    board_data: dict,
    routes: dict[str, str],
    latest_run: dict | None = None,
) -> str:
    """Render SuperARIS `/board` with distinct color coding for every architectural layer."""
    w = term_cols()
    roles_by_id = {r["id"]: r for r in board_data.get("roles", []) if isinstance(r, dict) and r.get("id")}
    tasks = board_data.get("tasks", [])
    active_waits = sum(1 for t in tasks if t.get("active"))
    closed_waits = sum(1 for t in tasks if not t.get("active"))

    # Map latest run history per role for rich layer status
    hist_by_role: dict[str, dict] = {}
    nxt_role = ""
    if latest_run:
        nxt_role = str(latest_run.get("next") or "")
        for h in latest_run.get("history", []):
            hist_by_role[h["role"]] = h

    out_sections: list[str] = []

    # Layer 0: Workbench Overview Layer (Indigo)
    l0_rows = [
        (
            f"{T.paint('项目空间', T.bold)}  {short_path(project)}   "
            f"{T.paint('宿主', T.dim)} {T.paint(str(board_data.get('project', {}).get('host', 'herdr')).upper(), T.indigo, T.bold)}   "
            f"{T.paint('活跃句柄', T.dim)} {T.paint(str(active_waits), T.amber if active_waits else T.emerald, T.bold)}   "
            f"{T.paint('已归档', T.dim)} {T.paint(str(closed_waits), T.teal)}"
        ),
        f"{T.paint('当前合奏', T.bold)}  {T.paint(active_preset_name(routes), T.violet, T.bold)}",
    ]
    out_sections.append(spine_panel("L0 · SuperARIS 工作台总览层", l0_rows, width=w, accent=T.indigo))

    # Layers 1..5: Color-Differentiated Pipeline Layers
    layer_defs = (
        ("plan", "L1 · 01 方案规划层 (Plan Layer)", T.cyan),
        ("build", "L2 · 02 代码实施层 (Build Layer)", T.emerald),
        ("review", "L3 · 03 独立审核层 (Review Layer)", T.violet),
        ("solve", "L4 · 04 疑难攻坚层 (Solve Layer)", T.rose),
        ("fallback", "L5 · 05 备用兜底层 (Fallback Layer)", T.amber),
    )

    for role_key, layer_title, lcol in layer_defs:
        _, rname, mode_tag, duty = ROLE_META[role_key]
        rec = roles_by_id.get(role_key, {})
        route = str(rec.get("requested_model") or routes.get(role_key, ""))
        badge, friendly, slug_disp = format_route_display(route)
        rec_status = str(rec.get("recorded_status") or "idle")
        last_h = hist_by_role.get(role_key)

        if role_key == "plan" and nxt_role in {"confirm", "cancelled"}:
            st_pill = T.paint("等待确认" if nxt_role == "confirm" else "已取消", T.amber, T.bold)
        elif nxt_role == role_key:
            st_pill = T.paint("● 执行/待命", lcol, T.bold)
        elif last_h:
            st_pill = T.paint(f"✓ {last_h['status'].upper()}", lcol, T.bold)
        elif rec_status == "working":
            st_pill = T.paint("● WORKING", lcol, T.bold)
        else:
            st_pill = T.paint("○ 待触发", T.dim)

        row_1 = (
            f"{T.paint(f'[{badge}]', lcol, T.bold)} {T.paint(friendly, T.bold)} "
            f"{T.paint(f'({slug_disp})', T.dim)}   {st_pill}   {T.paint(mode_tag, T.dim)}"
        )
        layer_rows = [row_1]
        if last_h and last_h.get("note"):
            layer_rows.append(T.paint(f"交接产物：{last_h['note']}", T.dim))
        else:
            layer_rows.append(T.paint(clip_cells(duty, w - 6), T.dim))

        out_sections.append(spine_panel(layer_title, layer_rows, width=w, accent=lcol))

    # Layer 6: SuperARIS Transport Handles & Color-Tagged Reports Stream (Teal)
    l6_rows: list[str] = []
    if not tasks:
        l6_rows.append(T.paint("暂无已记录的 SuperARIS 任务句柄（提交首个任务后自动生成分层追踪记录）", T.dim))
    else:
        for task in tasks[-4:]:
            tid = task.get("id", "")
            active = bool(task.get("active"))
            stage = str(task.get("next_authorized") or "")
            if stage.endswith("用户已取消"):
                st_txt = T.paint("已取消", T.dim)
            elif active and stage.endswith("等待确认方案"):
                st_txt = T.paint("待确认方案", T.amber, T.bold)
            else:
                st_txt = T.paint("等待验收", T.amber, T.bold) if active else T.paint("已归档", T.emerald, T.bold)
            l6_rows.append(f"{T.paint(f'[{tid}]', T.teal, T.bold)}  {st_txt}  ·  {clip_cells(str(task.get('wait_for') or ''), w - 32)}")
            for rep in task.get("reports", [])[-5:]:
                msg = str(rep.get("message") or "")
                # Color each report line according to the stage layer it belongs to!
                r_col = T.teal
                for r_key, r_zh, c_val in (
                    ("plan", "方案", T.cyan),
                    ("build", "实施", T.emerald),
                    ("review", "审核", T.violet),
                    ("solve", "疑难处理", T.rose),
                    ("fallback", "备用审核", T.amber),
                ):
                    if f"[{r_zh}" in msg or r_key in msg:
                        r_col = c_val
                        break
                l6_rows.append(f"  {T.paint('▎', r_col, T.bold)} {T.paint(clip_cells(msg, w - 10), r_col)}")

    out_sections.append(
        spine_panel(
            "L6 · SuperARIS 句柄与交接事件层",
            l6_rows,
            width=w,
            footer="输入 /board open 在浏览器打开 SuperARIS 网页看板",
            accent=T.teal,
        )
    )
    return "\n" + "\n".join(out_sections)


def render_doctor_panel(project: Path) -> str:
    w = term_cols()
    rows: list[str] = []
    for item in check_cli_health():
        icon = T.paint("✓", T.emerald, T.bold) if item["ok"] else T.paint("○", T.amber)
        name = pad_cells(T.paint(item["label"], T.bold if item["ok"] else T.dim), 26)
        loc = clip_cells(item["path"] or "未安装 (可选)", max(20, w - 34))
        rows.append(f"{icon} {name} {T.paint(loc, T.dim)}")
    rows.append("---")
    aris_launch = project / ".aris/workbench/launch.json"
    herdr_id = os.environ.get("HC_TERMINAL_ID") or "独立终端"
    rows.append(f"{T.paint('Herdr 终端句柄', T.bold)}   {T.paint(herdr_id, T.blue)}")
    rows.append(
        f"{T.paint('SuperARIS 工作台', T.bold)} "
        f"{T.paint('已连接 (.aris/workbench)', T.emerald) if aris_launch.is_file() else T.paint('首次运行任务时自动初始化', T.dim)}"
    )
    return spine_panel("环境与集成自检 (/doctor)", rows, width=w, accent=T.emerald)


def render_plan_confirmation(summary: str, version: int, planner: str, builder: str) -> str:
    """Keep the complete proposal in terminal scrollback, separate from the live editor."""
    w = term_cols()
    source = format_route_display(planner)[1]
    target = format_route_display(builder)[1]
    title = clip_cells(f"01 方案 · 第 {version} 版   {source}", w - 10)
    clean = ANSI_RE.sub("", summary)
    rows = wrap_cells(clean, w - 5, max_lines=None)
    # A literal Markdown rule is part of the model's answer.
    rows = ["--- " if row == "---" else row for row in rows]
    rows += ["---", T.paint("等待确认", T.amber, T.bold) + T.paint(
        clip_cells(f"   通过后交给 02 实施 · {target}", w - 12), T.dim)]
    return spine_panel(title, rows, width=w, accent=T.cyan)


def render_help_panel() -> str:
    w = term_cols()
    rows = [
        T.paint("01 方案确认", T.cyan, T.bold),
        "  回车通过并交给 02 实施。输入问题或修改意见，继续只读讨论。",
        "  /cancel 取消任务   Ctrl+C 暂存   /resume 继续确认",
        "  Ctrl+G 或 /gate 切换项目默认模式   /auto 任务 仅本次直通",
        "---",
        T.paint("声部编排  /model 或 Shift+Tab", T.violet, T.bold),
        "  ↑ ↓ 选择预设或声部   ← → 更换组合、模型或推理强度",
        "  Tab 切换模型与强度   g 保存全局默认   c 输入自定义路由",
        "---",
        T.paint("工作流", T.indigo, T.bold),
        "  01 只读方案 → 确认 → 02 实施 → 03 独立审核",
        "  04 接管疑难与反复返修   05 在 AGY Claude 审核额度耗尽时接管",
    ]
    return spine_panel("赋格 · 使用指南  /help", rows, width=w, accent=T.indigo)
