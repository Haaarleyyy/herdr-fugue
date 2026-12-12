// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { startUsage, usageRings } from "./usage.js";
// 最左侧的图标导航栏（rail）：切换侧边栏显示的页面。
// 页面状态存在 shared("fg.sidebar.page")，fg-sheet-side 读同一个键决定画哪一页。

import { View, div, svg, image } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { checking, focused, home, panes, spaces, run, setShared, shared, theme, window } from "herdr";

export const PAGE_KEY = "fg.sidebar.page";
export const PAGES = [
  { id: "desktop", label: "赋格 · 工作台", icon: "desktop" },
  { id: "projects", label: "项目", icon: "folder" },
  { id: "spaces", label: "工作空间", icon: "layers" },
  { id: "usage", label: "模型用量", icon: "usage" },
  { id: "agents", label: "代理", icon: "terminal" },
  { id: "machines", label: "工作设备", icon: "monitor" },
];

export const currentPage = () => {
  const page = shared(PAGE_KEY);
  return PAGES.some((p) => p.id === page) ? page : "desktop";
};

const RAIL = 44;

export default class Rail extends View {
  init(_props, cx) {
    this.cx = cx;
    this.height = 600;
    startUsage(cx);
    // Drop sidebar snippets when a tab closes. The project's saved history is untouched.
    if(!checking())cx.timer.every(5000,()=>{
      const active=panes().filter(p=>p.mod==="fg-studio").map(p=>p.tab);
      const last=shared("fg-studio.visibleTabs")||[];
      if(JSON.stringify(active)===JSON.stringify(last))return;
      for(const tab of last)if(!active.includes(tab))setShared("fg-studio.nav."+tab,null);
      setShared("fg-studio.visibleTabs",active);
    });
    if (!checking()) cx.timer.after(1200,()=>{
      const space=spaces().find(s=>s.active);
      if(!space || space.machine || currentPage()!=="desktop")return;
      const path=focused()?.cwd||space.folder;
      if(path && path!==home() && path!=="/" && !panes().some(p=>p.mod==="fg-studio" && space.tabs.some(t=>t.id===p.tab)))
        run("fg-rail.desk");
    });
  }

  nav(t, item) {
    const on = currentPage() === item.id;
    return h_flex()
      .id(`rail-${item.id}`)
      .size(32)
      .flex_none()
      .items_center()
      .justify_center()
      .rounded(8)
      .when(on, (el) => el.bg(t.selected))
      .when(!on, (el) => el.hover((s) => s.bg(t.hover)))
      .text_color(on ? t.foreground : t.dim)
      .tooltip(item.label)
      .cursor_pointer()
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click(() => {
        if (item.id === "desktop") run("fg-rail.desk");
        else if (item.id === "usage") run("fg-rail.usage");
        else setShared(PAGE_KEY, item.id);
      })
      .child(item.id === "desktop" ? image("mods/fg-studio/brand.svg").size(19).flex_none() : svg(item.id === "usage" ? "mods/fg-rail/usage.svg" : `mods/workspace-chrome/${item.icon}.svg`).size(17).flex_none());
  }

  foot(t, id, label, icon, action) {
    return h_flex()
      .id(`rail-${id}`)
      .size(32)
      .flex_none()
      .items_center()
      .justify_center()
      .rounded(8)
      .text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground))
      .tooltip(label)
      .cursor_pointer()
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click(action)
      .child(svg(`mods/workspace-chrome/${icon}.svg`).size(17).flex_none());
  }

  render() {
    const t = theme();
    const mac = window()?.platform === "macos";
    return v_flex()
      .id("rail")
      .on_size_change((size,cx) => { this.height = size.height; cx.notify(); })
      .size_full()
      .w(RAIL)
      .min_h(0)
      .items_center()
      .pt(mac && window()?.titlebar === "none" ? 40 : 10)
      .pb(8)
      .gap(4)
      .children(PAGES.map((item) => this.nav(t, item)))
      .child(div().flex_1())
      .when(this.height > 446, el => el.child(v_flex().gap(9).pb(8).items_center().children(usageRings(t))))
      .child(this.foot(t, "settings", "设置", "settings", () => run("app.settings")));
  }
}
