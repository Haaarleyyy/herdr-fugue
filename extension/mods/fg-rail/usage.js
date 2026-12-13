// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { desktop } from "./desktop.js";
import { image, svg, PathBuilder } from "gpui-kit";
import { h_flex } from "gpui-base";
import { appHome, checking, exec, layout, nextCommand, openOverlay, run, setShared, shared, window as appWindow } from "herdr";

const KEY = "fg.usage.v1.";
const sources = ["codex", "agy", "claude", "stats"];
const age = (at) => Date.now() / 1000 - (at || 0);
const get = id => shared(KEY + id) || {};

function showUsage(view="quota") {
  const side = layout()?.children?.find(node=>node.id==="sidebar");
  if (side?.hidden) {
    run("layout.show",{id:"sidebar"});
    run("layout.hide",{id:"sheet-left-margin"});
  }
  if (side && side.size?.px<160) run("layout.resize",{id:"sidebar",px:268});
  setShared("fg.usage.view",view);
  setShared("fg.sidebar.page","usage");
}

function preview(id,group) {
  const rows=(get(id).rows||[]).filter(r=>!group||r.group===group);
  if (!rows.length) { showUsage(); return; }
  openOverlay({mod:"fg-sheet-side",kind:"popup",width:260,height:108+rows.length*46,
    props:{part:"quota-preview", source:id, group}});
}

export function startUsage(cx) {
  if (checking()) return;
  const running = new Set();
  for (const id of sources) {
    if (get(id).busy || get(id).configuring) setShared(KEY + id, { ...get(id), busy: false, configuring:false });
  }
  function request(id, ctx, manual = false) {
    if (!sources.includes(id) || running.has(id)) return;
    const before = get(id);
    if (before.configuring) return;
    if (!manual && (shared("fg.usage.auto") !== true || shared("fg.usage.pause."+id) || age(before.checked) < 300)) return;
    running.add(id);
    setShared(KEY + id, { ...before, busy: true });
    ctx.spawn(async () => {
      let data;
      try {
        const response = await exec(appHome()+"/data/fg-studio/engine/flow",
          ["usage-helper", id], { timeout: 56000 });
        data = JSON.parse(response.stdout);
      } catch { data = { error: "采集未完成，请重试" }; }
      const prev = get(id);
      const keep = data.error || (data.note && data.at && prev.at > data.at);
      const result = keep ? { ...prev, error: data.error || "实时查询失败" } : data;
      setShared(KEY + id, { ...result, checked: Math.floor(Date.now() / 1000), busy: false });
      running.delete(id);
    });
  }
  const checkAll = ctx => sources.forEach(id => request(id, ctx));
  checkAll(cx);
  cx.timer.every(30000, ctx => {
    if (appWindow()?.visible) checkAll(ctx);
  });
  cx.spawn(async ctx => {
    for (;;) {
      const command = await nextCommand();
      if (command === "update") openOverlay({mod:"fg-new-menu",kind:"dialog",width:448,height:292,props:{update:true}});
      if (command === "desk" || command.startsWith("desk-")) desktop(command, ctx);
      if (command === "usage") showUsage();
      if (command === "usage-stats") showUsage("stats");
      if (command === "usage-week" || command === "usage-today") {
        setShared("fg.usage.range",command === "usage-week" ? "week" : "today");
        showUsage("stats");
      }
      if (command === "usage-quick") preview("agy","Gemini");
      if (command === "usage-options") {
        showUsage();
        setShared("fg.usage.detail",shared("fg.usage.detail")==="agy" ? null : "agy");
      }
      if (command === "usage-auto") {
        const enabled = shared("fg.usage.auto") !== true;
        setShared("fg.usage.auto", enabled);
        if (enabled) checkAll(ctx);
      }
      if (command === "usage-refresh") sources.forEach(id => request(id, ctx, true));
      for (const id of sources) {
        if (command === "usage-" + id) request(id, ctx, true);
        if (command === "usage-toggle-" + id) {
          const key="fg.usage.pause."+id;
          setShared(key,!shared(key));
          request(id,ctx);
        }
      }
    }
  });
}

function arc(pct, color) {
  const delta = Math.min(99.9999,pct) * Math.PI / 50;
  const point = angle => [14+12*Math.sin(angle),14-12*Math.cos(angle)];
  const pen = PathBuilder.stroke(2.35).move_to(14,2);
  if (delta > Math.PI) pen.arc_to(12,12,0,false,true,14,26);
  const [x,y] = point(delta);
  pen.arc_to(12,12,0,false,true,x,y);
  return globalThis.window.paint_path(pen.build(), color).absolute().top(0).left(0).size(28);
}

function ring(t, key, id, icon, name, group) {
  const data = get(id);
  const rows = (data.rows || []).filter(r => !group || r.group === group);
  if (!rows.length) return null;
  const limits = rows.filter(w => w.pct != null && !w.disabled && (!w.reset || age(w.reset) < 0));
  const min = limits.length ? Math.min(...limits.map(r => r.pct)) : null;
  const old = data.error || data.note || age(data.at) > 900;
  const color = old ? t.dim : min <= 15 ? "#DC5A48" : min < 50 ? "#C48621" : "#179971";
  const glyph = icon === "gemini" ? svg("icons/gemini.svg").text_color(t.foreground) : image("icons/" + icon + ".svg");
  return h_flex().id("usage-ring-" + key).relative().size(28).flex_none().items_center().justify_center()
    .rounded_full().hover(el => el.bg(t.hover)).cursor_pointer()
    .tooltip(name + (min == null ? " · 暂无读数" : " · 最低剩余 " + (min > 0 && min < 1 ? "<1" : min > 99 && min < 100 ? ">99" : Math.round(min)) + "%") + (old ? " · 快照" : ""))
    .on_mouse_down("left", (_e, c) => c.stop_propagation())
    .on_click(() => preview(id,group))
    .child(arc(100,t.border))
    .when(min != null && min > 0, el => el.child(arc(Math.max(0.5,min), color)))
    .child(glyph.size(14).flex_none());
}

export function usageRings(t) {
  return [
    ring(t, "codex","codex","codex","Codex",""),
    ring(t, "gemini","agy","gemini","AGY · Gemini","Gemini"),
    ring(t, "agy","agy","antigravity","AGY · Claude / GPT","Claude / GPT"),
    ring(t, "claude","claude","claude","Claude Code","")
  ].filter(Boolean);
}
