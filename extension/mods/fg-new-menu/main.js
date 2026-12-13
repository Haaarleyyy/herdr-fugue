// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { ConversationMenu } from "./conversation.js";
import { ProjectDialog } from "./project.js";
import { UpdateDialog } from "./update.js";
import { View, div, svg, image } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { checking, theme, spaces, panes, knownAgents, run, openOverlay, closeOverlay, props, window, keys, shared, setShared } from "herdr";

// The last agents each machine reported, shown at once while knownAgents() checks again.
const KNOWN = "new-menu.agents";

function formatShortcut(keys, mac) {
  const labels = mac
    ? { control: "⌃", alt: "⌥", shift: "⇧", platform: "⌘", function: "Fn" }
    : { control: "Ctrl", alt: "Alt", shift: "⇧", platform: "Super", function: "Fn" };
  const modifier = new Map([
    ["ctrl", "control"], ["alt", "alt"], ["shift", "shift"], ["fn", "function"],
    ["cmd", "platform"], ["super", "platform"], ["win", "platform"],
    ["secondary", mac ? "platform" : "control"],
  ]);
  const keyLabels = new Map([...Object.entries(labels), ["escape", "Esc"], ["pageup", "Page Up"], ["pagedown", "Page Down"]]);
  const lowerAscii = text => text.replace(/[A-Z]/g, letter => letter.toLowerCase());

  return (keys ?? "").split(/\p{White_Space}+/u).filter(Boolean).map(stroke => {
    const parts = stroke.split("-");
    const held = new Set();
    let key;
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i];
      const lower = lowerAscii(part);
      const mod = modifier.get(lower);
      if (mod) {
        held.add(mod);
      } else if (i === parts.length - 1) {
        if (/^[A-Z]$/.test(part)) held.add("shift");
        key = lower;
      } else if (parts[i + 1] === "" && stroke.endsWith("-")) {
        key = "-";
        break;
      } else if (parts[i + 1].length > 1 && parts[i + 1].startsWith(">")) {
        key = part;
        i++;
      } else {
        return stroke;
      }
    }
    // A modifier-only stroke presses the first held key in GPUI's priority order.
    if (key === undefined) {
      key = ["shift", "control", "alt", "platform", "function"].find(mod => held.has(mod));
      if (key === undefined) return stroke;
      held.delete(key);
    }
    const first = [...key][0] ?? "";
    const label = keyLabels.get(key) ?? first.toUpperCase() + key.slice(first.length);
    return [...Object.keys(labels).filter(mod => held.has(mod)).map(mod => labels[mod]), label].join(mac ? "" : " ");
  }).join(", ");
}

function shortcut(name) {
  const k = keys().find(b => b.section === "global" && b.action === name);
  return formatShortcut(k?.keys, window()?.platform === "macos");
}

export default class NewMenu extends View {
  init(_props, cx) {
    if(props()?.update){this.update=new UpdateDialog(cx);return;}
    if(props()?.conversation){this.conversation=new ConversationMenu(cx);return;}
    if(props()?.project){this.project=new ProjectDialog(cx);return;}
    const machine = spaces().find(s => s.active)?.machine;
    const where = machine ?? "";
    this.agents = shared(KNOWN)?.[where] ?? [];
    this.handle = cx.focus_handle();
    if(checking())return;
    this.handle.focus();
    cx.spawn(async cx => {
      try {
        this.agents = await knownAgents({ on: machine });
        setShared(KNOWN, { ...shared(KNOWN), [where]: this.agents });
      }
      catch { this.failed = true; }
      cx.notify();
    });
  }
  row(id, icon, name, action, hint = "", enabled = true) {
    const t = theme();
    return h_flex().id(id).h(31).px(9).gap(10).rounded(7).items_center().flex_none()
      .text_color(enabled ? t.foreground : t.dim).when(enabled, el => el.hover(s => s.bg(t.selected)))
      .when(enabled, el=>el.cursor_pointer()).on_click(() => { if (enabled) { closeOverlay(props().overlay); action(); } })
      .child(icon).child(div().flex_1().child(name)).child(div().text_size(11).text_color(t.dim).child(hint));
  }
  render() {
    if(this.update)return this.update.render();
    if(this.conversation)return this.conversation.render();
    if(this.project)return this.project.render();
    const t = theme();
    const space = spaces().find(s => s.active);
    if (!space?.machine && !this.advanced) {
      const glyph = name=>svg("mods/workspace-chrome/"+name+".svg").size(15).text_color(t.muted);
      const item = (id,pic,label,info="") => this.row("desk-"+id,pic,label,()=>run("fg-rail.desk-"+id),info);
      const divider=()=>div().h(1).mx(5).my(5).bg(t.border);
      return v_flex().w_full().bg(t.popover).p(5).text_size(13)
        .id("desk-menu").track_focus(this.handle)
        .child(item("new",image("mods/fg-studio/brand.svg").size(16),"新对话","多模型协作"))
        .child(item("folder",glyph("folder-plus"),"打开项目…"))
        .child(item("space",glyph("layers"),"新建工作空间…"))
        .child(div().px(9).pt(10).pb(5).text_size(11.5).text_color(t.dim).child("单模型对话"))
        .child(item("codex",image("icons/codex.svg").size(15),"Codex"))
        .child(item("agy",image("icons/antigravity.svg").size(15),"Antigravity"))
        .child(item("claude",image("icons/claude.svg").size(15),"Claude Code"))
        .child(item("gemini",svg("icons/gemini.svg").size(15),"Gemini"))
        .child(divider())
        .child(this.row("quota",svg("mods/fg-rail/usage.svg").size(15),"模型用量",()=>run("fg-rail.usage")))
        .child(this.row("worktree-new",glyph("branch"),"新建工作树…",()=>openOverlay({ mod:"fg-worktree", kind:"dialog", width:460, height:280, props:{space:space?.id,folder:shared("fg-studio.nav."+space?.tabs.find(t=>t.active)?.id)?.folder || panes().find(p=>p.focused)?.cwd,action:"new"} })))
        .child(this.row("worktrees",glyph("branch"),"打开工作树…",()=>openOverlay({ mod:"fg-worktree", kind:"dialog", width:560, height:480, props:{space:space?.id,folder:shared("fg-studio.nav."+space?.tabs.find(t=>t.active)?.id)?.folder || panes().find(p=>p.focused)?.cwd,action:"open"} })))
        .child(h_flex().id("advanced").h(31).px(9).gap(10).rounded(7).items_center().cursor_pointer().hover(s=>s.bg(t.selected))
          .on_click((_e,c)=>{this.advanced=true;c.notify();}).child(glyph("terminal")).child(div().flex_1().child("终端与高级工具")).child(glyph("chevron-right")));
    }
    const startAgent = agent => run("tab.new", { space: space?.id, argv: agent.run });
    const installed = this.agents.filter(a => a.installed);
    const choices = this.failed ? installed : [...installed, ...this.agents.filter(a => !a.installed).slice(0, 2)];
    return v_flex().min_h(0).w_full().h(Math.min(491, 167 + Math.max(1, choices.length + (this.failed ? 1 : 0)) * 31)).bg(t.popover).p(5).text_size(12.8)
      .id("new-menu").track_focus(this.handle)
      .on_key_down((e) => {
        if (e.modifiers.control || e.modifiers.platform || e.modifiers.alt) return;
        const agent = /^[1-9]$/.test(e.key) ? installed[Number(e.key) - 1] : null;
        if (!agent) return;
        closeOverlay(props().overlay);
        startAgent(agent);
      })
      .child(this.row("terminal", svg("icons/shell.svg").size(14), "终端", () => run("tab.new", { space: space?.id }), shortcut("tab.new")))
      .child(div().px(9).pt(8).pb(4).text_size(11).text_color(t.dim).child("启动代理"))
      .child(v_flex().flex_1().min_h(0).overflow_y_scrollbar()
        .children(choices.map((a, i) => this.row(a.key, a.tint ? svg(a.icon).size(14).text_color(t.foreground) : image(a.icon).size(14), a.name,
          () => startAgent(a), a.installed ? (i < 9 ? String(i + 1) : "") : "未安装", a.installed)))
        .when(this.failed || this.agents.length === 0, el => el.child(div().px(9).py(6).text_color(t.dim).child(this.failed ? "无法检查已安装的代理" : "正在检查已安装的代理…"))))
      .child(div().h(1).mx(4).my(5).bg(t.border))
      .child(this.row("space", div().w(14).child("+"), "新建空间", () => run("space.new"), shortcut("space.new")))
      .child(this.row("worktree", svg("mods/workspace-chrome/branch.svg").size(14), "新建工作树…", () => openOverlay({ mod: "fg-worktree", kind: "dialog", width: 460, height: 280, props: { space: space?.id, folder: panes().find(p => p.focused)?.cwd, action: "new" } }), "", Boolean(space)))
      .child(this.row("worktree-open", svg("mods/workspace-chrome/branch.svg").size(14), "打开工作树\u2026", () => openOverlay({ mod: "fg-worktree", kind: "dialog", width: 560, height: 480, props: { space: space?.id, folder: panes().find(p => p.focused)?.cwd, action: "open" } }), "", Boolean(space)));
  }
}
