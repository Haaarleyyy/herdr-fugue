import { div, svg, image } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { theme } from "herdr";

export const MODES = {team:"多模型协作",orchestra:"深度编排",ask:"只读问答",edit:"直接修改"};
export const ROLES = {
  plan:"方案",plan_draft:"方案起草",plan_critique:"红队会审",plan_converge:"方案收敛",plan_revise:"快速修订",
  lead_assign:"主控拆单",dept_plan:"部门拆单",execute:"子代理执行",dept_integrate:"部门汇总",
  lead_supervise:"主控监工",lead_integrate:"主控汇总",lead_rework:"主控返工",
  build:"实施",review:"审核",solve:"疑难处理",fallback:"备用审核",ask:"问答",edit:"修改"
};
export const PHASE = {
  dispatch:"主控调度",plan_draft:"方案起草",plan_critique:"方案会审",plan_converge:"方案收敛",plan_revise:"快速修订",
  lead_assign:"主控拆单",dept_plan:"部门拆单",execute:"子代理执行",dept_integrate:"部门汇总",
  lead_supervise:"主控监工",lead_integrate:"主控汇总",
  lead_rework:"定向返工",review:"独立终审",fallback:"备用终审",
  input:"待回答",confirm:"待确认方案",complete:"已完成",paused:"待处理",cancelled:"已取消"
};
export const PROVIDERS = {agy:"Antigravity",codex:"Codex",gemini:"Gemini",claude:"Claude Code"};
export const leaf = path => path?.split("/").filter(Boolean).pop() || "打开项目";
export const line = (text, size=13, color=theme().foreground) => div().min_w(0).truncate().text_size(size).text_color(color).child(String(text));
export const logo = (size=18) => image("mods/fg-studio/brand.svg").size(size).flex_none();
export function glyph(key,size=15,color=theme().muted) {
  const custom=["send","copy","clip","sliders","book","spark","flask","pen","comment","stop","paste","calendar"];
  return svg((custom.includes(key) ? "mods/fg-studio/" : "mods/workspace-chrome/")+key+".svg")
    .size(size).flex_none().text_color(color);
}
export function provider(key, size=16) {
  if (key === "gemini") return svg("icons/gemini.svg").size(size).flex_none().text_color(theme().foreground);
  return image("icons/"+(key === "agy" ? "antigravity" : key)+".svg").size(size).flex_none();
}
export function clickable(el,id,fn,tip="") {
  return el.id("fg-"+id).cursor_pointer().when(Boolean(tip),x=>x.tooltip(tip).accessibility_label(tip))
    .on_mouse_down("left",(_e,c)=>c.stop_propagation())
    .on_click((_e,c)=>{c.stop_propagation();fn(c);c.notify();});
}
export function button(id,label,icon,fn,opts={}) {
  const t=theme(), color=opts.strong?t.solid_foreground:opts.danger?"#D95240":opts.color||t.muted;
  const el=h_flex().flex_none().h(opts.h||30).items_center().justify_center().gap(6)
    .rounded(opts.round?18:8).px(label?9:7).text_color(color).text_size(opts.size||12.5)
    .when(opts.strong,x=>x.bg(t.solid).font_medium())
    .when(opts.on,x=>x.bg(t.selected))
    .when(opts.border,x=>x.border_1().border_color(t.border))
    .when(!opts.off,x=>x.hover(s=>opts.strong?s.opacity(.82):s.bg(t.hover).text_color(t.foreground)))
    .when(Boolean(icon),x=>x.child(typeof icon==="string"?glyph(icon,opts.i||15,color):icon))
    .when(Boolean(label),x=>x.child(label))
    .when(opts.arrow,x=>x.child(glyph("chevron-down",11,t.dim)));
  return opts.off?el.opacity(.45):clickable(el,id,fn,opts.tip||label);
}
export const gap = () => div().flex_1().min_w(0);
export const box = () => v_flex().border_1().border_color(theme().border).rounded(14).p(6).flex_none();
export const scroll = (id) => v_flex().id(id).flex_1().min_h(0).overflow_y_scrollbar().mode("hover");
// Reveal the end marker, even if the last message is taller than the window.
export function showLatest(d) {
  d.threadEnd=Math.max(0,d.scroll.content_size().height-d.scroll.viewport_size().height);
  d.scroll.scroll_to_item(1);
}
export function threadView(d,id,body,padding,width=790) {
  const run=d.detail?.id,folder=d.folder,handle=d.scroll;
  // On completion both the progress text and the composer change height.
  // Capture the old bottom before either size callback sees the new layout.
  const live=d.job?.busy&&d.job.run===run;
  if(!live&&d.liveThread===id&&handle?.offset&&handle.offset().y>=d.threadEnd-2){
    handle.scroll_to_item(1);
  }
  d.liveThread=live?id:null;
  const layout=(_size,c)=>{
    if(handle!==d.scroll||d.page!=="chat"||run!==d.detail?.id||folder!==d.folder)return;
    const height=handle.viewport_size().height;
    if(!height)return;
    const previous=d.threadEnd??0, y=handle.offset().y;
    d.threadEnd=Math.max(0,handle.content_size().height-height);
    // Markdown and the composer can resize after the first layout. Follow
    // growth only if the user was still at the previous bottom.
    if(y>=previous-2&&y<d.threadEnd-1){
      handle.scroll_to_item(1);
      c.notify();
    }
  };
  return scroll(id).w_full().max_w(width).track_scroll(handle).on_size_change(layout)
    .child(body.id(id+"-body").w_full().min_w(0).flex_none().on_size_change(layout))
    .child(div().h(padding).w_full().flex_none());
}
export const elapsed = at => {
  const n=Math.max(0,Math.floor(Date.now()/1000)-at);
  return n<60?n+" 秒":n<3600?Math.floor(n/60)+" 分 "+(n%60)+" 秒":Math.floor(n/3600)+" 小时 "+Math.floor(n/60%60)+" 分";
};
export const stamp = at => {
  const d=new Date(at*1000), pad=x=>("0"+x).slice(-2);
  return (new Date().toDateString()===d.toDateString()?"":(d.getMonth()+1)+"/"+d.getDate()+" ")+pad(d.getHours())+":"+pad(d.getMinutes());
};
export const EFFORT_LABELS = {none:"无",minimal:"极低",low:"低",medium:"中",high:"高",xhigh:"极高",max:"Max",ultra:"Ultra",persistent:"Persist"};
export const presetName = (data,routes) => data?.presets?.find(p=>Object.keys(p.routes).every(k=>p.routes[k]===routes[k]))?.name.split(" ").slice(1).join(" ")||"自定义";
// A bare route identifies the family even when there are no adjustable levels.
export function family(data,route) {
  const base=route?.startsWith("codex:")?route.split("@")[0]:route;
  return data?.models?.find(m=>m.route===base||m.choices.some(c=>c.route===route||c.route===base));
}
export function selectedEffort(data,route,includeLocal=true) {
  const f=family(data,route);
  const explicit=f?.choices.find(c=>c.route===route)?.effort||route?.split("@")[1];
  if(explicit)return explicit;
  // Today's CLI settings cannot tell us how an old reply was generated.
  const local=includeLocal&&route?.startsWith("codex:")&&data?.codexEffort;
  return local&&(route==="codex:default"||f?.choices.some(c=>c.effort===local))?local:"";
}
export function routeForModel(data,route,model) {
  const pinned=selectedEffort(data,route,false);
  const match=pinned&&model.backend===family(data,route)?.backend&&model.choices.find(c=>c.effort===pinned);
  return match?.route||model.route;
}
export function effortLabel(data,route,includeLocal=true) {
  const effort=selectedEffort(data,route,includeLocal);
  if(!effort)return "";
  const label=EFFORT_LABELS[effort]||effort;
  return route.includes("@")&&!family(data,route)?.choices.some(c=>c.route===route)?label+"（未列出）":label;
}
export const caption = (data,route) => family(data,route)?.title.split(" · ").pop() || route?.split(":").pop() || "请选择模型";
export const currentModel = (data,route) => route==="codex:default"&&data?.codexModel?data.codexModel:route;
export function modelCaption(data,route,includeLocal=true) {
  const effective=includeLocal?currentModel(data,route):route;
  return [caption(data,effective).split("@")[0],effortLabel(data,effective,includeLocal)].filter(Boolean).join(" · ");
}

export const LEADS=["codex","agy","claude","gemini"];
export const AGENTS={codex:"Codex",claude:"Claude",gemini:"Gemini",agy:"AGY"};
export function agentPicker(d) {
  const t=theme(), multi=!!d.parallel;
  const option=(key,name,icon,on,tip,missing=false)=>{
    const ink=on?t.accent:missing?t.dim:t.foreground;
    return clickable(h_flex().items_center().justify_center().flex_none().rounded(9)
      .h(33).px(d.w<565?7:8).gap(6).when(on,e=>e.bg(t.accent+"12"))
      .when(!on,e=>e.hover(h=>h.bg(t.hover))).child(icon)
      .child(line(name,12.8,ink).font_medium())
      .when(!!missing,e=>e.child(div().size(5).rounded(3).bg(t.dim)))
      .when(multi&&!!AGENTS[key],e=>e.child(glyph(on?"circle-check":"square",13,on?t.accent:t.dim))),
      "agent-"+key,c=>d.pickAgent(key,c),tip);
  };
  return h_flex().items_center().justify_center().gap(4).flex_wrap().flex_none().w_full()
    .child(option("team","协作",glyph("layers",16,d.mode==="team"?t.accent:t.muted),d.mode==="team","多模型协作 · 方案、实施、审核"))
    .when(!d.detail,e=>e.child(option("orchestra","深度编排",glyph("spark",15,d.mode==="orchestra"?t.accent:t.muted),d.mode==="orchestra","方案多模型会审 → 确认后主控拆单监工 → 独立终审")))
    .when(!d.detail,e=>e.child(option("dispatch","主控调度",glyph("sliders",15,d.dispatch?t.accent:t.muted),!!d.dispatch,"自选主控分工与汇总，指定 Agent 并行处理")))
    .children(Object.keys(AGENTS).map(key=>{
      const on=!d.dispatch&&d.mode!=="orchestra"&&(multi?d.parallel.includes(key):d.mode!=="team"&&d.route?.split(":")[0]===key);
      const missing=d.data?.health?.some(s=>s.cmd===key&&!s.ok);
      return option(key,AGENTS[key],provider(key,16),on,PROVIDERS[key]+(missing?" · 未找到客户端":multi?" · 加入或移出并行问答":" · 单独对话"),missing);
    }))
    .when(!d.detail,e=>e.child(option("parallel","并行问答",glyph("spark",15,multi?t.accent:t.muted),multi,
      "勾选多个 Agent，分别创建独立的只读对话")));
}
