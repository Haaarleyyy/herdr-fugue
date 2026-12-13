import { div } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { theme } from "herdr";
import { ROLES, line, glyph, clickable, provider, caption, effortLabel } from "./ui.js";

const types={
  progress:["进展","spark","#7341C9","#CCAAFF"],
  remote:["远程","terminal","#AD4A77","#FF99BF"],
  read:["读取","file-text","#256AD5","#80B5FF"],
  search:["搜索","search","#8050D5","#C4A5FF"],
  edit:["修改","pen","#BC600F","#FFBC72"],
  check:["检查","circle-check","#078160","#57D9AF"],
  run:["执行","terminal","#097E93","#57C8E5"],
  tool:["工具","layers","#646BB6","#AAB5FF"],
};
const duration=n=>!Number.isFinite(n)?"":n>=60?Math.floor(n/60)+" 分 "+Math.floor(n%60)+" 秒":
  (n<.1?"<0.1":n<10?Number(n.toFixed(1)):Math.round(n))+" 秒";
const dark=t=>{
  const rgb=t.background.slice(1,7);
  return [0,2,4].reduce((v,i)=>v+parseInt(rgb.slice(i,i+2),16),0)<380;
};
const color=(k,t)=>(types[k]||types.tool)[dark(t)?3:2];

// Each turn owns its disclosure. The transcript is the only scroll container.
function row(step,live,t) {
  const [name,icon]=types[step.kind]||types.tool,ink=color(step.kind,t);
  const running=live&&step.phase==="active",failed=step.phase==="error";
  const note=step.kind==="progress",done=step.phase==="done";
  const label=step.label;
  const prefix=!note&&(/^(GitHub · |Git · )/.test(label)||/\.[a-zA-Z0-9]{1,12}$/.test(label));
  const state=failed?"未完成":running?"进行中":done?duration(step.seconds):"状态未知";
  const end=failed?(dark(t)?"#FF9585":"#C94E3B"):running?ink:t.dim;
  return h_flex().w_full().min_w(0).flex_none().gap(8).py(note?4:1)
    .child(h_flex().w(17).h(21).items_center().justify_center().flex_none().child(glyph(icon,14,ink)))
    .when(prefix,e=>e.child(line(name,12,ink).font_medium().flex_none().pt(2)))
    .child(div().flex_1().min_w(0).text_size(note?13.5:12.5).line_height("21px")
      .text_color(prefix?t.muted:ink).child(label))
    .when(!note,e=>e.child(h_flex().gap(6).h(21).flex_none().items_center()
      .when(!!state,x=>x.child(line(state,11.5,end)))
      .child(running?glyph("spinner",12,ink).spin(870):glyph(failed?"x":done?"check":"minus",12,failed?end:ink))));
}

export function inlineActivity(d,key,a,live=false) {
  const t=theme(),rows=a?.rows||[],n=rows.length;
  const open=d.traceOpen?.[key]??live;
  const hidden=open?0:Math.max(0,n-2);
  const partial=a?.partial||a?.count>n;
  const label=open?"收起较早的步骤":"展开前 "+hidden+" 步";
  return v_flex().w_full().min_w(0).flex_none().gap(3)
    .when(n>2&&(!live||hidden||n>6),e=>e.child(clickable(h_flex().items_center().gap(5).h(22).flex_none().rounded(5).hover(x=>x.bg(t.hover))
      .child(glyph(open?"chevron-down":"chevron-right",12,t.dim)).child(line(label,11.5,t.dim)),
      "steps-"+key,()=>{d.traceOpen[key]=!open;},label)))
    .when(partial&&(!hidden||n<=2),e=>e.child(line("仅保留最近 "+n+" 步",11.5,t.dim)))
    .children(rows.slice(hidden).map(r=>row(r,live,t)))
    .when(live&&!n,e=>e.child(line("等待客户端返回进度或回复…",12,t.dim)));
}

const liveKey=j=>"live-"+j.key+"-"+j.started+"-"+j.stage;
export function toggleActivity(d) {
  const j=d.job;
  if(j.run===d.detail?.id&&j.busy){
    const key=liveKey(j);
    d.traceOpen[key]=!(d.traceOpen[key]??true);
    return;
  }
  const i=d.detail?.messages?.findLastIndex(m=>m.activity?.rows?.length>2);
  if(i>=0){
    const key=d.detail.id+"-"+i;
    d.traceOpen[key]=!d.traceOpen[key];
  }
}

// Live events and saved activity share the same presentation, including
// during the hidden layout pass when switching to a running conversation.
export function liveTurn(d) {
  const j=d.job,route=j.route||d.detail?.route||d.route;
  const role=["ask","edit"].includes(d.detail?.mode)?d.detail.mode:j.stage;
  return v_flex().w_full().min_w(0).flex_none().gap(6)
    .when(!!route,e=>e.child(h_flex().h(25).flex_none().items_center().gap(7)
      .child(provider(route.split(":")[0],17))
      .child(line(caption(d.data,route).split("@")[0]+" · "+effortLabel(d.data,route),13).font_semibold().tooltip(route))
      .child(line(ROLES[role]||"回复",12,theme().dim).flex_none())))
    .child(inlineActivity(d,liveKey(j),j.activity,!!j.busy));
}
