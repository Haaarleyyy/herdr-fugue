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

// A public update is a paragraph. Everything the client did until its next
// update belongs to one quiet disclosure, scoped to this turn and agent.
function segments(rows) {
  const parts=[];
  for(const r of rows){
    if(r.kind==="progress")parts.push({text:r.label});
    else {
      if(!parts[parts.length-1]?.tools)parts.push({tools:[]});
      parts[parts.length-1].tools.push(r);
    }
  }
  return parts;
}

function groups(tools) {
  const list=[];
  for(const r of tools){
    const last=list[list.length-1];
    if(last&&last.label===r.label&&last.kind===r.kind&&last.phase===r.phase)last.count++;
    else list.push({...r,count:1});
  }
  return list;
}

const isCommand=r=>r.shell||r.kind==="run"||r.kind==="remote";
const batchKey=(key,index)=>index?key+"-batch-"+(index+1):key;
const describe=r=>/^(GitHub · |Git · )/.test(r.label)||/\.[a-zA-Z0-9]{1,12}$/.test(r.label)
  ?(types[r.kind]||types.tool)[0]+" "+r.label:r.label;
const note=text=>div().w_full().min_w(0).flex_none().text_size(14).line_height("22px").py(2).child(text);

function detail(step,live,t) {
  const ink=color(step.kind,t),failed=step.phase==="error";
  const state=failed?"未完成":step.phase==="done"?(step.count===1?duration(step.seconds):""):
    live&&step.phase==="active"?"进行中":"状态未知";
  return h_flex().w_full().min_w(0).items_center().gap(7).flex_none().py(2)
    .child(glyph((types[step.kind]||types.tool)[1],13,ink))
    .child(line(describe(step)+(step.count>1?" × "+step.count:""),12.5,t.muted).flex_1().tooltip(step.label))
    .when(!!state,e=>e.child(line(state,11.5,failed?warning(t):t.dim).flex_none()));
}
const warning=t=>dark(t)?"#FF9585":"#BC412E";

function summary(tools,live) {
  const active=live?tools.filter(r=>r.phase==="active"):[];
  const failed=tools.filter(r=>r.phase==="error").length;
  const done=tools.filter(r=>r.phase==="done").length;
  const n=tools.length,unknown=n-done-failed-active.length;
  const problem=[failed&&failed+" 项未完成",unknown&&unknown+" 项状态未知"].filter(Boolean).join(" · ");
  const current=active[active.length-1]||tools[n-1];
  let text;
  if(active.length){
    text=current.label==="外部工具"?"正在调用外部工具":"正在"+describe(current);
    if(active.length>1)text+="（"+active.length+" 项进行中）";
    if(done)text+=" · 已完成 "+done+" 项";
  }else if(n===1)text=done&&current.label==="运行命令"?"已运行 1 条命令":describe(current);
  else if(tools.every(isCommand))text=(done===n?"已运行 ":"共 ")+n+" 条命令";
  else if(tools.every(r=>r.label===current.label&&r.kind===current.kind))text=describe(current)+" × "+n;
  else text=(done===n?"已完成 ":"共 ")+n+" 项操作 · "+describe(current);
  return {text,problem,kind:!active.length&&n>1&&tools.every(isCommand)?"run":current.kind};
}

function disclosure(d,key,text,problem,kind,content) {
  const t=theme(),open=!!d.traceOpen?.[key];
  let head=h_flex().min_w(0).items_center().gap(6).flex_none().py(2)
    .child(glyph((types[kind]||types.tool)[1],13,color(kind,t)))
    .child(line(text,12.5,t.muted).flex_initial())
    .when(!!problem,e=>e.child(line(problem,12,warning(t)).flex_none()));
  if(!content)return head;
  head=head.child(glyph(open?"chevron-down":"chevron-right",12,t.dim)).rounded(5).hover(x=>x.bg(t.hover));
  return v_flex().w_full().min_w(0).flex_none().gap(4)
    .child(clickable(head,"steps-"+key,()=>{d.traceOpen[key]=!open;},open?"收起操作详情":"展开操作详情"))
    .when(open,e=>e.child(v_flex().pl(19).gap(3).flex_none().children(content())));
}

export function inlineActivity(d,key,a,live=false) {
  const t=theme(),rows=a?.rows||[];
  const partial=a?.partial||a?.count>rows.length;
  const view=v_flex().w_full().min_w(0).flex_none().gap(6)
    .when(partial,e=>e.child(line("仅显示最近 "+rows.length+" 条记录",11.5,t.dim)));
  if(!rows.length)return view;
  // On completion the answer takes precedence. Reveal earlier updates in
  // chronological order without adding another scroll area or a window.
  if(!live&&rows.length>1){
    const tools=rows.filter(r=>r.kind!=="progress");
    const {text,problem,kind}=tools.length?summary(tools,false):{text:"查看 "+rows.length+" 条进度说明"};
    return view.child(disclosure(d,key,text,problem,kind||"progress",()=>segments(rows).flatMap(p=>
      p.tools?groups(p.tools).map(r=>detail(r,false,t)):[note(p.text)])));
  }
  let index=0;
  return view.children(segments(rows).map(p=>{
    if(!p.tools)return note(p.text);
    const id=batchKey(key,index++);
    const {text,problem,kind}=summary(p.tools,live);
    const details=p.tools.length>1?()=>groups(p.tools).map(r=>detail(r,live,t)):null;
    return disclosure(d,id,text,problem,kind,details);
  }));
}

const liveKey=j=>"live-"+j.key+"-"+j.started+"-"+j.stage;
export function toggleActivity(d) {
  const j=d.job;
  if(j.run===d.detail?.id&&j.busy){
    const batches=segments(j.activity?.rows||[]).filter(p=>p.tools);
    const i=batches.findLastIndex(p=>p.tools.length>1);
    if(i<0)return;
    const key=batchKey(liveKey(j),i);
    d.traceOpen[key]=!d.traceOpen[key];
    return;
  }
  const i=d.detail?.messages?.findLastIndex(m=>m.activity?.rows?.length>1);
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
