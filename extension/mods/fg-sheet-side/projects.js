// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
// 项目视图：空间按仓库分组，空间下面再挂它自己的 agent（三层树）。
// 和 Herdr 原版一样读每个空间的实时目录；git 仓库以 git-common-dir 为准，
// 不是仓库的空间按它所在的文件夹归组。

import { div, image, svg } from "gpui-kit";
import { h_flex } from "gpui-base";
import { agents, openOverlay, panes, run, setShared, shared } from "herdr";
import { markFill, place } from "./spaces.js";

const base = (path) => (path ?? "").replace(/\/+$/, "").split("/").pop() || path;


const FOLDED = "sidebar.projects.folded";
const FOLDED_SPACES = "sidebar.spaces.folded";

export function foldedProjects() {
  const raw = shared(FOLDED);
  return new Set(Array.isArray(raw) ? raw : []);
}

function foldedSpaces() {
  const raw = shared(FOLDED_SPACES);
  return new Set(Array.isArray(raw) ? raw : []);
}

function toggle(key, cx, kind) {
  const set = kind === "space" ? foldedSpaces() : foldedProjects();
  if (set.has(key)) set.delete(key);
  else set.add(key);
  setShared(kind === "space" ? FOLDED_SPACES : FOLDED, [...set]);
  cx.notify();
}

// 项目表头：折叠箭头 + 名字 + 空间数，「…」打开该组第一个空间的菜单。
function header(t, key, label, count, on, folded, first, cx) {
  return h_flex()
    .id(`project-${key}`)
    .h(30).flex_none().mx(8).mt(4).px(6).gap(6).items_center().rounded(7)
    .cursor_pointer().hover((s) => s.bg(t.hover))
    .on_click(() => toggle(key, cx, "project"))
    .child(svg(`mods/workspace-chrome/chevron-${folded ? "right" : "down"}.svg`).size(12).flex_none().text_color(t.dim))
    .child(svg("mods/workspace-chrome/folder.svg").size(14).flex_none().text_color(folded ? t.dim : t.muted))
    .child(div().flex_1().min_w(0).truncate().text_size(12).font_medium()
      .text_color(on ? t.foreground : t.muted).child(label))
    .child(div().text_size(11).text_color(t.dim).child(String(count)))
    .child(div().id(`project-menu-${key}`).flex_none().w(20).h(20)
      .flex().items_center().justify_center().rounded(5).text_size(13).text_color(t.dim)
      .hover((s) => s.bg(t.selected).text_color(t.foreground))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((_e, cx) => {
        cx.stop_propagation();
        if (first) openOverlay({ mod: "fg-sheet-side", kind: "popup", width: 216, height: 260,
          props: { menu: "space", space: first } });
      })
      .child("…"));
}

// 窄栏时一个项目只占一格。
function railMark(t, key, label, on) {
  return h_flex().id(`project-rail-${key}`).flex_none().justify_center()
    .child(h_flex().w(32).h(24).rounded(6).items_center().justify_center()
      .when(on, (el) => el.bg(t.selected))
      .hover((s) => s.bg(t.hover)).tooltip(label)
      .child(svg("mods/workspace-chrome/folder.svg").size(15).text_color(on ? t.foreground : t.muted)));
}

// 运行时长（和官方 agents 列表同一个口径）
function age(ms) {
  const m = Math.floor(ms / 60000);
  if (m < 1) return "<1m";
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h` : `${Math.floor(h / 24)}d`;
}

// 空间下面的 agent 行：图标 + 名字 + 运行时长 + 状态点，点击聚焦。
function agentRow(t, a, now) {
  const pic = a.program?.icon;
  const tone = a.status === "blocked" ? t.blocked
    : a.status === "done" ? t.done
    : a.status === "working" ? t.working : t.dim;
  return h_flex()
    .id(`space-agent-${a.address}`)
    .h(24).flex_none().mx(8).pl(40).pr(8).gap(6).items_center().rounded(6)
    .text_size(12).text_color(a.focused ? t.foreground : t.muted)
    .when(a.focused, (el) => el.bg(t.selected))
    .hover((s) => s.bg(t.hover))
    .cursor_pointer()
    .tooltip([a.space_name, a.tab_name].filter(Boolean).join(" · "))
    .on_click(() => run("pane.focus", { pane: a.pane }))
    .when(Boolean(pic), (el) => el.child(div().flex_none().opacity(0.7)
      .child(a.program.tint ? svg(pic).size(13).text_color(tone) : image(pic).size(13))))
    // 优先显示标签名（人给的 / agent 的会话标题），否则程序名
    .child(div().flex_1().min_w(0).truncate()
      .child(a.tab_name || a.pane_name || a.title || a.program?.name || a.program?.key || a.address))
    .when(typeof a.since === "number", (el) => el.child(
      div().flex_none().text_size(10.5).text_color(t.dim).child(age(now - a.since))))
    .child(div().flex_none().size(6).rounded(3).bg(tone));
}

// 在 SpaceList.ordered() 的结果上插入项目表头 + 空间下的 agent。
export function projectRows(list, t, collapsed, sp, ms, colors, cx) {
  const rows = list.ordered(sp, ms);
  const fromIndex = list.pressed === null ? -1 : sp.findIndex((s) => s.id === list.pressed);
  const folded = foldedProjects();
  const foldedSp = foldedSpaces();
  const ps = panes();
  const all = agents();
  const now = Date.now();
  const bySpace = new Map();
  for (const a of all) {
    if (!bySpace.has(a.space)) bySpace.set(a.space, []);
    bySpace.get(a.space).push(a);
  }
  const out = [];
  let activeAt = -1;
  let lastKey = null;
  let group = [];

  const draw = (r, badge) => {
    const fill = markFill(t, colors[r.w.id]);
    return collapsed ? list.compact(r, t, fill) : list.row({ ...r, badge }, t, fill, fromIndex, sp);
  };
  const push = (el, active) => {
    if (active) activeAt = out.length;
    out.push(el);
  };
  const flush = () => {
    if (!group.length) return;
    const first = group[0];
    const isFolded = folded.has(first.key);
    const on = group.some((m) => m.r.w.active);
    push(collapsed
      ? railMark(t, first.key, first.label, on)
      : header(t, first.key, first.label, group.length, on, isFolded, first.r.w.id, cx),
      false);
    if (isFolded) return;
    for (const m of group) {
      const kids = bySpace.get(m.r.w.id) ?? [];
      push(draw(m.r, kids.length || null), m.r.w.active);
      // 空间下面挂它自己的 agent（折叠了就不画）
      if (collapsed || !kids.length || foldedSp.has(m.r.w.id)) continue;
      for (const a of kids) push(agentRow(t, a, now), false);
    }
  };

  for (const r of rows) {
    const cwd = place(r.w, ps);
    const key = r.g?.repo ?? `dir:${cwd ?? ""}`;
    const label = r.g?.name ?? (cwd ? base(cwd) : r.w.name);
    if (key !== lastKey) {
      flush();
      group = [];
      lastKey = key;
    }
    group.push({ r, key, label });
  }
  flush();

  list.activeAt = activeAt;
  return out;
}
