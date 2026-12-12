// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { div, image, svg } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { appHome, closeOverlay, exec, run, setShared, shared } from "herdr";

const KEY = "fg.usage.v1.";
const names = {codex:"Codex", agy:"Antigravity", claude:"Claude Code"};
const icons = {codex:"codex", agy:"antigravity", claude:"claude"};
const get = id => shared(KEY + id) || {};
const pad = n => ("0" + n).slice(-2);
const now = () => Math.floor(Date.now()/1000);
const dateText = (s, full=false) => {
  const d = new Date(s*1000);
  const date = (d.getMonth()+1) + "/" + d.getDate();
  const day = !full && d.toDateString() === new Date().toDateString() ? "" : date+" ";
  return day + pad(d.getHours()) + ":" + pad(d.getMinutes());
};
const short = value => value>=1000000 ? (value/1000000).toFixed(2)+"M" :
  value>=1000 ? (value/1000).toFixed(1)+"K" : String(value);
const pct = n => n > 99 && n < 100 ? ">99%" : n > 0 && n < 1 ? "<1%" : Math.round(n)+"%";
const label = (s,size,color) => div().min_w(0).truncate().text_size(size).text_color(color).child(String(s));
const tone = n => n<=15 ? "#D7503D" : n<50 ? "#B47712" : "#16966C";
const rule = t => div().h(1).w_full().flex_none().bg(t.border);
const click = (el,id,tip,fn) => el.id(id).cursor_pointer().tooltip(tip)
  .on_mouse_down("left", (_e,c)=>c.stop_propagation()).on_click(fn);

function refresh(t,id,busy=false) {
  const glyph = busy ? svg("mods/workspace-chrome/spinner.svg").size(13).spin(850)
    : svg("mods/fg-sheet-side/refresh.svg").size(14);
  const box = h_flex().size(22).flex_none().rounded(6).justify_center().items_center().text_color(t.dim)
    .hover(s=>s.bg(t.hover).text_color(t.foreground)).child(glyph);
  return busy ? box : click(box,"quota-refresh-"+id,"刷新"+(names[id]||"全部用量"),()=>run("fg-rail.usage-"+id));
}

function segment(t,key,items) {
  const active = shared(key) || items[0][0];
  return h_flex().w_full().h(27).p(2).gap(2).rounded(8).bg(t.hover).flex_none()
    .children(items.map(([id,name]) => click(
      h_flex().min_w(0).flex_1().h_full().items_center().justify_center().rounded(6).text_size(11.8)
        .text_color(id===active?t.foreground:t.dim)
        .when(id===active,e=>e.bg(t.background).font_medium())
        .when(id!==active,e=>e.hover(s=>s.text_color(t.foreground)))
        .child(name), key+"-"+id, name, ()=>setShared(key,id))));
}

function meter(t,w,isOld,compact) {
  const expired = w.reset && w.reset <= now();
  const valid = !expired && !w.disabled && w.pct != null;
  const color = !valid || isOld ? t.dim : tone(w.pct);
  const value = expired ? "待更新" : w.disabled ? "不可用" : valid ? pct(w.pct) :
    w.count!=null ? "余 "+w.count : "—";
  const reset = !w.reset ? "未提供重置时间" : expired ? dateText(w.reset,true)+" 已到重置时间" :
    dateText(w.reset,true)+" 重置";
  const gap = w.reset-now();
  const remaining = gap>=86400 ? Math.floor(gap/86400)+"天"+Math.floor((gap%86400)/3600)+"时" :
    gap>=3600 ? Math.floor(gap/3600)+"时"+Math.floor((gap%3600)/60)+"分" :
    gap>=60 ? Math.floor(gap/60)+" 分钟" : "<1 分钟";
  return v_flex().flex_none().gap(2).w_full()
    .child(h_flex().items_center().h(18).gap(7)
      .child(label(w.label,11.7,t.foreground).w(w.label.length>4?54:42).flex_none())
      .child(div().flex_1().min_w(0).rounded_full().h(5).bg(t.selected)
        .when(valid && w.pct>0,e=>e.child(div().rounded_full().h(5).bg(color).w(w.pct+"%"))))
      .child(label(value,12,color).w(42).text_right().font_semibold().flex_none()))
    .child(h_flex().justify_between().items_center().h(14)
      .child(label(reset,10.6,t.dim))
      .when(!compact && w.reset && !expired, e=>e.child(label(remaining,10.5,t.dim))));
}

function hookButton(t,id,entry) {
  const active = entry.hook==="on";
  const pending = shared("fg.usage.hook.pending")===id;
  const busy = entry.busy || entry.configuring;
  const caption = busy ? "处理中" : pending ? (active?"确认关闭":"确认启用") : (active?"关闭采集":"启用采集");
  const btn = h_flex().rounded(5).h(20).px(6).flex_none().bg(pending?t.selected:t.hover)
    .items_center().text_size(10.5).text_color(t.accent).child(caption);
  return busy ? btn : click(btn,"capture-"+id,"仅记录额度和套餐。保留其他配置，已有状态栏不会被替换。",(_e,cx)=>{
    if (!pending) { setShared("fg.usage.hook.pending",id); return; }
    setShared("fg.usage.hook.pending",null);
    setShared(KEY+id,{...get(id),configuring:true});
    cx.spawn(async ()=>{
      let response;
      try {
        const r = await exec(appHome()+"/data/fg-studio/engine/flow",["usage-helper",(active?"disable-":"enable-")+id]);
        response = JSON.parse(r.stdout);
      } catch {response={error:"请检查客户端设置"};}
      setShared(KEY+id,{...get(id),...response,configuring:false});
      if (!response.error) run("fg-rail.usage-"+id);
    });
  });
}

function lineOptions(t,id,entry) {
  const open=shared("fg.usage.hook.pending")===id;
  const active=entry.hook==="on";
  const msg = id==="claude" ? (active?(entry.rows?.length?"已启用状态栏采集":"等待客户端上报额度"):"暂无独立额度读数") :
    (active?"已启用状态栏采集":"套餐可从状态栏采集");
  if (entry.hook==="existing") return label("已保留原有状态栏配置",11,t.dim);
  return v_flex().gap(4).flex_none()
    .child(h_flex().items_center().justify_between().gap(3).child(label(msg,11,t.dim)).child(hookButton(t,id,entry)))
    .when(open, el=>el.child(v_flex().gap(4).p(7).rounded(7).bg(t.hover)
      .child(div().text_size(11).line_height("16px").text_color(t.foreground)
        .child(active ? "移除本功能添加的状态栏命令和本地快照。" :
          "在客户端设置中增加状态栏命令。新会话上报时仅在本机保存套餐与额度。"))
      .child(click(label("取消",11,t.accent),"hook-cancel-"+id,"返回",()=>setShared("fg.usage.hook.pending",null)))));
}

function provider(t,id,compact,preview=null) {
  const data=get(id);
  const list=(data.rows||[]).filter(w=>!preview?.group || w.group===preview.group);
  const old = data.error || data.note || (data.at && now()-data.at>900);
  let title=preview?.group || names[id];
  if (preview?.group) title="AGY · "+title;
  const updated=data.at ? dateText(data.at) : "";
  const plan = data.plan || "";
  const detail = shared("fg.usage.detail")===id;
  const paused = Boolean(shared("fg.usage.pause."+id));
  const titleEl=h_flex().min_w(0).flex_1().gap(6).items_center()
    .child(image("icons/"+icons[id]+".svg").size(15).flex_none())
    .child(label(title,13,t.foreground).font_semibold())
    .when(Boolean(plan) && !compact,e=>e.child(label(plan,10.4,t.accent).rounded(5).px(5).py(2).bg(t.hover)))
    .when(!preview && !compact, e=>e.child(svg("mods/workspace-chrome/chevron-"+(detail?"down":"right")+".svg")
       .size(11).flex_none().text_color(t.dim)));
  const box=v_flex().w_full().gap(7).flex_none()
    .child(h_flex().h(22).gap(4).items_center().w_full()
      .child(preview?titleEl:click(titleEl,"provider-"+id,"查看来源和采集设置",()=>setShared("fg.usage.detail",detail?null:id)))
      .when((!!updated || paused) && !compact, e=>e.child(label(paused?"手动":updated,10.3,t.dim).flex_none()
        .tooltip(updated ? "采样于 "+dateText(data.at,true) : "暂停自动刷新")))
      .child(refresh(t,id,data.busy)));
  let prev="";
  for (const w of list) {
    if (w.group && w.group!==prev && !preview) {
      prev=w.group;
      box.child(h_flex().items_center().h(16).gap(6).mt(2)
        .child(w.group==="Gemini" ? svg("icons/gemini.svg").size(11).text_color(t.dim) :
          image("icons/claude.svg").size(12))
        .child(label(w.group,11.8,t.foreground).font_medium()));
    }
    box.child(meter(t,w,old,compact));
  }
  const warn=data.error || data.note;
  if (warn) box.child(label((data.error && list.length?"上次读数 · ":"")+warn,10.7,"#B47712").tooltip(warn));
  else if (!list.length && (id!=="claude" || data.busy)) {
    box.child(label(data.busy?"正在获取额度…":"暂无额度读数",11,t.dim));
  } else if (old && list.length) box.child(label("上次快照 · "+dateText(data.at,true),10.5,t.dim));
  if (!preview && detail) {
    box.child(h_flex().gap(4).items_center().justify_between()
      .child(label((data.source || names[id])+" · "+(data.at ? dateText(data.at,true) : "暂无样本")+
        (compact && plan ? " · "+plan : ""),10.5,t.dim))
      .child(click(label(paused?"仅手动":"自动检查",10.5,paused?t.dim:t.accent).rounded(5).px(6).py(3).bg(t.hover).flex_none(),
        "pause-"+id,paused?"跟随全局自动刷新":"暂停此服务的自动刷新",()=>run("fg-rail.usage-toggle-"+id))));
  }
  if (!preview && ((id==="claude" && !list.length) || (id!=="codex" && detail))) {
    box.child(lineOptions(t,id,data));
  }
  return box;
}

export function quotaPreview(t,p) {
  return v_flex().size_full().rounded(10).bg(t.popover).p(12).gap(8)
    .child(provider(t,p.source,false,p))
    .child(click(label("查看全部用量  ›",11.5,t.accent),"preview-more","打开模型用量",()=>{
      closeOverlay(p.overlay); run("fg-rail.usage");
    }));
}

const apps = {agy:"Antigravity",codex:"Codex",claude:"Claude Code","claude-desktop":"Claude Desktop",dsh:"DeepSeek"};
function stats(t,narrow) {
  const data=get("stats");
  const root=v_flex().w_full().flex_none().gap(11);
  root.child(segment(t,"fg.usage.range",[["today","今天"],["week","近 7 天"]]));
  if (data.error) root.child(label(data.error,11,t.dim));
  if (!data.days?.length) return root.child(label(data.note || "正在读取 CC Switch…",11,t.dim));
  const week=shared("fg.usage.range")==="week";
  const days=week?data.days:data.days.slice(-1);
  const output=days.reduce((n,d)=>n+d.output,0), calls=days.reduce((n,d)=>n+d.calls,0);
  const total = (name,n) => v_flex().gap(2).flex_1().min_w(0)
    .child(label(name,11,t.dim)).child(label(short(n),20,t.foreground).font_semibold().tooltip(String(n)));
  root.child(h_flex().items_center().child(total("成功请求",calls)).child(total("输出 Token",output)));
  if(week) {
    root.child(label("每日输出 Token   ·   "+days[0].day+" – "+days[6].day,10.8,t.dim));
    const max=Math.max(1,...days.map(d=>d.output));
    root.child(h_flex().gap(5).items_end().children(days.map((d,i)=>
      v_flex().id("day-"+i).items_center().flex_1().min_w(0).gap(5)
        .tooltip(d.day+" · "+d.calls+" 次 · "+d.output+" 输出 Token")
        .child(div().w_full().rounded(3).bg(d.output?t.accent:t.selected).opacity(i===6?1:0.54)
          .h(Math.max(2,Math.round(48*d.output/max))))
        .child(label(String(Number(d.day.slice(-2))),10,t.dim)))));
  }
  root.child(rule(t));
  root.child(h_flex().justify_between().child(label("按模型",11,t.dim)).child(label("输出 Token",11,t.dim)));
  const entries=(data.models||[]).map(m=>({app:m[0],name:m[1],calls:m[week?2:4],out:m[week?3:5]}))
    .filter(m=>m.calls>0).sort((a,b)=>b.out-a.out);
  if (!entries.length) root.child(label("所选日期暂无调用记录",11,t.dim));
  for (const [i,m] of entries.entries()) {
    root.child(v_flex().id("model-"+i).gap(3).flex_none().tooltip(m.name+" · "+m.calls+" 次 · "+m.out+" 输出 Token")
      .child(h_flex().items_center().gap(4)
        .child(label(m.name,11.8,t.foreground).font_medium().flex_1())
        .child(label(short(m.out),11.8,t.accent).font_medium().flex_none()))
      .child(label((apps[m.app]||m.app)+" · "+m.calls+" 次",10.6,t.dim))
      .child(div().h(3).w_full().rounded_full().bg(t.selected)
        .when(m.out>0,e=>e.child(div().rounded_full().h(3).w(100*m.out/Math.max(1,entries[0].out)+"%").bg(t.accent)))));
  }
  root.child(rule(t));
  root.child(label("CC Switch · 仅本机已同步记录",10.7,t.dim));
  if(data.last) root.child(label("最近记录  "+dateText(data.last,true),10.7,t.dim));
  return root;
}

export function usagePage(t,width,search) {
  const overview=shared("fg.usage.view")!=="stats";
  const auto=shared("fg.usage.auto")===true;
  const compact=width<224;
  const busy = ["codex","agy","claude","stats"].some(k=>get(k).busy);
  const head = h_flex().h(30).flex_none().gap(5).items_center()
    .child(label("模型用量",13.5,t.foreground).flex_1().font_semibold())
    .child(click(h_flex().items_center().gap(4).h(20).px(5).rounded(5).hover(s=>s.bg(t.hover))
      .child(div().size(5).rounded_full().bg(auto?"#16966C":t.dim))
      .child(label(auto?(compact?"自动":"自动 5 分钟"):"手动",10.5,t.dim)),
      "usage-auto",auto?"窗口可见时每 5 分钟刷新，点击暂停":"开启自动刷新",()=>run("fg-rail.usage-auto")))
    .child(refresh(t,"refresh",busy));
  const content = v_flex().id(overview?"quota-list":"stats-list").flex_1().min_h(0).overflow_y_scrollbar()
    .mode("hover").px(compact?9:14).gap(10).pt(11).pb(12);
  if (overview) {
    content.child(provider(t,"codex",compact)).child(rule(t))
      .child(provider(t,"agy",compact)).child(rule(t)).child(provider(t,"claude",compact));
  } else content.child(stats(t,compact));
  return v_flex().size_full().min_h(0).text_size(12)
    .when(!!search,e=>e.child(h_flex().px(8).flex_none().child(search)))
    .child(v_flex().flex_none().px(compact?9:14).pt(3).gap(4)
      .child(head).child(segment(t,"fg.usage.view",[["quota","剩余额度"],["stats","调用统计"]])))
    .child(content);
}
