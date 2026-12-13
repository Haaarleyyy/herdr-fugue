// Scheduling is explicit. A time phrase opens a preview and never starts a service by itself.
import { div } from "gpui-kit";
import { h_flex, v_flex, InputState, Input, TextareaState, Textarea } from "gpui-base";
import { theme, notify, writeTextFile } from "herdr";
import { button, line, gap, scroll, leaf, MODES, PHASE, AGENTS } from "./ui.js";

const kinds={daily:"每天",weekdays:"工作日",weekly:"每周",interval:"按间隔",once:"仅一次"};
const days="一二三四五六日";
const pad=n=>String(n).padStart(2,"0");
const date=d=>[d.getFullYear(),pad(d.getMonth()+1),pad(d.getDate())].join("-");
function when(at){
  const d=new Date(at*1000);
  return date(d)+" "+pad(d.getHours())+":"+pad(d.getMinutes());
}
function number(s){
  if(/^\d+$/.test(s))return Number(s);
  const digit=c=>"零一二三四五六七八九".indexOf(c==="两"?"二":c);
  if(s.length===1&&s!=="十")return digit(s);
  if(!/^[一二三四五六七八九]?十[一二三四五六七八九]?$/.test(s))return NaN;
  const [a,b]=s.split("十");
  return (a?digit(a):1)*10+(b?digit(b):0);
}
export function parseSchedule(raw,now=new Date()){
  const s=raw.trim().replace(/^(?:请)?(?:以后|从现在开始)?(?:请|帮我|请帮我)?\s*/,"")
    .replace(/^(?:设置|创建|新建|添加|开启)(?:一个|个)?定时任务[\s，,：:]*/,"")
    .replace(/^每(?:隔)?半小时/,"每30分钟");
  const interval=s.match(/^每(?:隔)?\s*([\d零一二两三四五六七八九十]+)\s*(分钟|小时|天)/);
  const body=m=>s.slice(m[0].length).replace(/^[\s，,、:：]+/,"");
  if(interval){
    const minutes=number(interval[1])*({"分钟":1,"小时":60,"天":1440})[interval[2]];
    return {kind:"interval",minutes,text:body(interval)};
  }
  const m=s.match(/^(每天|每日|每个工作日|工作日|每周[一二三四五六日天]|今天|明天|后天|\d{4}-\d{2}-\d{2})\s*(早上|上午|中午|下午|傍晚|晚上|凌晨)?\s*([\d零一二两三四五六七八九十]+)(?:[:：](\d{2})|[点時时](半|[\d零一二三四五六七八九十]+分)?)/);
  if(!m)return null;
  let h=number(m[3]),minute=m[4]?Number(m[4]):m[5]==="半"?30:m[5]?number(m[5].slice(0,-1)):0;
  if(["下午","傍晚","晚上"].includes(m[2])&&h<12||m[2]==="中午"&&h<11)h+=12;
  if(m[2]==="凌晨"&&h===12)h=0;
  const rule={time:pad(h)+":"+pad(minute),text:body(m)};
  if(m[1].startsWith("每周"))return {...rule,kind:"weekly",day:days.indexOf(m[1][2].replace("天","日"))};
  if(m[1].endsWith("工作日"))return {...rule,kind:"weekdays"};
  if(["每天","每日"].includes(m[1]))return {...rule,kind:"daily"};
  const delta=["今天","明天","后天"].indexOf(m[1]), target=new Date(now);
  target.setDate(target.getDate()+delta);
  return {...rule,kind:"once",date:delta<0?m[1]:date(target)};
}

export function initTimers(d){
  d.timerEpoch=0;d.timerFields={};
  for(const [key,placeholder] of Object.entries({name:"名称（选填）",date:"YYYY-MM-DD",time:"08:00",minutes:"分钟",text:"每次要执行的任务"})){
    const f=key==="text"?TextareaState.new({placeholder,rows:4}):InputState.new({placeholder});
    f.on("change",(_e,c)=>c.notify());
    d.timerFields[key]=f;
  }
}
function form(d,task,rule={},edit="",action="",name=""){
  const tomorrow=new Date();
  tomorrow.setDate(tomorrow.getDate()+1);
  d.timerForm={task,kind:rule.kind||"daily",day:rule.day??0,edit,action,allowWrite:false};
  d.timerError="";d.timerConfirm="";
  const values={name,time:rule.time??"08:00",date:rule.date||date(tomorrow),minutes:String(rule.minutes??30),text:task.text};
  for(const [k,v] of Object.entries(values))d.timerFields[k].set_value(v);
}
export function openTimers(d,c){
  if(!d.data||d.pending||d.loading)return;
  d.timerForm=null;d.timerError="";d.timerConfirm="";d.timerOpen="";
  d.timerItems=null;d.timerWarning="";d.go("timers",c);refreshTimers(d,c);
}
function repeatTask(d){
  const v=d.detail, task={action:"start",mode:v.mode,text:v.messages.find(m=>m.role==="user")?.text||""};
  if(v.mode==="team")Object.assign(task,{routes:v.routes,gate:true});
  else if(v.mode==="orchestra")Object.assign(task,{config:{...v.orchestra.config,plan_gate:true},gate:true});
  else task.route=v.route;
  if(v.dispatch)Object.assign(task,{delegates:v.dispatch.members.map(m=>m.route),rounds:v.dispatch.rounds});
  return task;
}
export function offerTimer(d,c,req,action,explicit){
  const parsed=parseSchedule(d.input.value());
  if(!parsed&&!explicit)return false;
  const text=parsed?parsed.text:d.input.value().trim();
  const repeat=d.detail&&/^(?:帮我|请)?(?:重新|再)?(?:执行|运行|做|重复)(?:一下)?(?:这个|该|上面(?:的)?|刚才的|同一(?:个)?)(?:任务|工作)[。！!]?$/.test(text);
  const task=repeat?repeatTask(d):{mode:req.mode,action:req.action==="parallel"?"parallel":"start"};
  if(!repeat){
    const keys=req.parallel?["parallel"]:req.mode==="team"?["routes","gate","refs"]:
      req.mode==="orchestra"?["config","gate","refs"]:["route","delegates","rounds"];
    for(const k of keys)if(req[k]!==undefined)task[k]=req[k];
  }
  task.text=(repeat?task.text:text)+(d.files.length?"\n\n参考本机文件：\n"+d.files.join("\n"):"");
  openTimers(d,c);
  form(d,task,parsed||{},"",parsed&&!explicit?action:"");
  return true;
}
function update(d,result){
  d.timerItems=result.items||[];d.timerWarning=result.warning||"";
}
export function refreshTimers(d,c){
  if(d.page!=="timers"||d.pending||d.timerForm)return;
  const folder=d.folder,epoch=++d.timerEpoch;
  c.spawn(async ctx=>{
    try{
      const result=await d.bridge("schedules","",folder);
      if(d.folder===folder&&epoch===d.timerEpoch)update(d,result);
    }catch(e){if(epoch===d.timerEpoch)d.timerError=String(e.message||e);}
    finally{ctx.notify();}
  });
}
function change(d,c,op,props){
  if(d.pending||d.loading)return;
  const folder=d.folder,nonce=d.data.nonce,path=d.data.data;
  d.pending=true;d.timerEpoch++;d.timerError="";
  c.spawn(async ctx=>{
    try{
      await writeTextFile(path+"/"+nonce+".json",JSON.stringify({action:"schedule",op,...props}),null);
      const result=await d.bridge("request",nonce,folder);
      if(d.folder!==folder)return;
      update(d,result);d.timerForm=null;d.timerConfirm="";
      if(op==="create"||op==="edit")notify({title:"定时任务已启用",body:"下次执行  "+when(result.items.find(i=>!props.id||i.id===props.id).next)});
      if(op==="run"){d.timerOpen=props.id;d.load(d.detail?.id||"",ctx);}
    }catch(e){d.timerError=String(e.message||e).slice(0,350);}
    finally{d.pending=false;ctx.notify();}
  });
}

const row=()=>h_flex().w_full().flex_none().items_center().flex_wrap().gap(6);
const stack=()=>v_flex().w_full().flex_none().gap(9);
const panel=()=>stack().p(14).border_1().border_color(theme().border).rounded(14);
const note=(s,color=theme().muted)=>div().w_full().flex_none().text_size(12.5).line_height("20px").text_color(color).child(s);
const field=(d,k,w=0)=>div().min_w(0).when(!!w,e=>e.w(w)).when(!w,e=>e.w_full())
  .px(9).py(6).rounded(8).border_1().border_color(theme().input)
  .child((k==="text"?Textarea.new(d.timerFields[k]).h(82):Input.new(d.timerFields[k]).h(21)).w_full().text_size(13).text_color(theme().foreground));
const writes=t=>t.mode==="edit"||(["team","orchestra"].includes(t.mode)&&!t.gate);
function describe(t){
  const agent=r=>{const [a,m]=r.split(":");return AGENTS[a]+(m==="default"?"":" · "+m);};
  if(t.parallel)return "并行问答  ·  "+t.parallel.map(agent).join(" / ");
  if(t.delegates)return "主控调度  ·  "+agent(t.route)+" → "+t.delegates.map(agent).join(" / ")+"  ·  "+t.rounds+" 轮";
  if(t.mode==="team"||t.mode==="orchestra"){
    const routes=t.config?[t.config.plan_lead,t.config.lead,t.config.review]:[t.routes.plan,t.routes.build,t.routes.review];
    return MODES[t.mode]+"  ·  "+(t.gate?"先确认方案":"自动实施")+"  ·  "+routes.map(agent).join(" → ");
  }
  return MODES[t.mode]+"  ·  "+agent(t.route);
}
function ruleLabel(r){
  if(r.kind==="interval")return "每 "+r.minutes+" 分钟";
  return (r.kind==="once"?r.date:r.kind==="weekly"?"每周"+days[r.day]:kinds[r.kind])+" "+r.time;
}
function editor(d){
  const t=theme(),f=d.timerForm,k=f.kind,task=f.task,need=writes(task);
  const value=key=>d.timerFields[key].value().trim();
  const save=c=>{
    const rule=k==="interval"?{kind:k,minutes:Number(value("minutes"))}:{kind:k,time:value("time")};
    if(k==="weekly")rule.day=f.day;
    if(k==="once")rule.date=value("date");
    if(f.edit)change(d,c,"edit",{id:f.edit,rule,name:value("name"),text:value("text"),allowWrite:f.allowWrite});
    else change(d,c,"create",{rule,task:{...task,text:value("text")},name:value("name"),allowWrite:f.allowWrite});
  };
  return panel()
    .child(line(f.edit?"编辑定时任务":f.action?"已识别时间，请核对任务":"新建定时任务",16).font_semibold())
    .child(note(describe(task),t.accent))
    .child(field(d,"name")).child(field(d,"text"))
    .when(!!task.refs?.length,e=>e.child(note("引用 "+task.refs.length+" 段对话")))
    .child(row().children(Object.entries(kinds).map(([key,label])=>button("freq-"+key,label,null,()=>f.kind=key,{on:key===k,border:key!==k}))))
    .when(k==="weekly",e=>e.child(row().children([...days].map((day,i)=>button("day-"+i,"周"+day,null,()=>f.day=i,{on:f.day===i,h:26})))))
    .child(row().when(k==="interval",e=>e.child(line("每")).child(field(d,"minutes",90)).child(line("分钟运行一次")))
      .when(k==="once",e=>e.child(field(d,"date",132)))
      .when(k!=="interval",e=>e.child(field(d,"time",86)).child(line("本机时间 · 24 小时制",12,t.muted))))
    .child(note("每次新建独立对话，使用所选客户端的额度。保存后启用 macOS 后台服务，退出 Herdr 后仍可执行。"))
    .when(!!d.detail&&!f.edit,e=>e.child(note("仅执行上方任务，原对话的上下文和授权不会自动带入。")))
    .when(need,e=>e.child(button("timer-consent","允许无人值守时修改项目文件",f.allowWrite?"circle-check":"square",()=>f.allowWrite=!f.allowWrite,{color:"#B97717",on:f.allowWrite})))
    .child(row().child(button("timer-cancel","取消",null,c=>{d.timerForm=null;d.timerError="";refreshTimers(d,c);},{off:d.pending}))
      .when(!!f.action,e=>e.child(button("timer-message","只发送原消息",null,c=>{d.go("chat",c);d.request(f.action,c,"plain");},{off:d.pending||d.loading})))
      .child(gap()).child(button("timer-save",f.edit?"修改并启用":"确认创建","check",save,{strong:true,off:d.pending||d.loading||!value("text")||need&&!f.allowWrite})));
}
function historyRow(d,event,id){
  const stages={...PHASE,running:"运行中",queued:"排队中",hidden:"已移入回收站",missing:"记录不可用"};
  return stack().gap(3)
    .child(row().child(line(when(event.at)+(event.manual?"  ·  手动":""),12,theme().muted))
      .children(event.runs.map((r,i)=>button("timer-link-"+id+"-"+i,(event.runs.length>1?(i+1)+" · ":"")+(r.error?"未完成":stages[r.stage]||"已中断"),r.id?"chevron-right":null,
        c=>d.open(r.id,c),{off:!r.id||r.stage==="missing"||d.pending,color:theme().accent,h:26}))))
    .children([event.error,...event.runs.map(r=>r.error)].filter(Boolean).map(s=>note(s,"#CB603B")));
}
function timerCard(d,item){
  const t=theme(),id=item.id,active=item.state==="active",expanded=d.timerOpen===id;
  const action=(op,label,opts={})=>button("timer-"+op+"-"+id,label,null,c=>{
    if((op==="delete"||op==="run"&&writes(item.task))&&d.timerConfirm!==op+id){d.timerConfirm=op+id;return;}
    change(d,c,op,{id});
  },{off:d.pending||d.loading,h:27,...opts});
  return panel()
    .child(row().child(line(item.name,15).font_semibold().flex_1().tooltip(item.name))
      .child(line(active?"已启用":item.state==="paused"?"已暂停":"已触发",12,active?t.accent:t.dim)))
    .child(note(ruleLabel(item.rule)+(item.next?"   ·   下次 "+when(item.next):""),t.foreground))
    .child(note(describe(item.task)))
    .when(expanded,e=>e.child(note(item.task.text,t.foreground)))
    .when(!!item.skipped,e=>e.child(note(when(item.skipped)+" 上轮仍在运行或等你处理，本次已跳过。")))
    .children(item.history.slice(0,expanded?20:1).map((ev,i)=>historyRow(d,ev,id+i)))
    .child(row()
      .child(button("timer-expand-"+id,expanded?"收起":"详情与记录",null,()=>d.timerOpen=expanded?"":id,{color:t.accent,h:27}))
      .when(item.state!=="finished",e=>e.child(action(active?"pause":"resume",active?"暂停":"恢复",{border:true})))
      .child(button("timer-edit-"+id,"编辑",null,()=>form(d,item.task,item.rule,id,"",item.name),{off:d.pending,h:27}))
      .child(action("run",d.timerConfirm==="run"+id?"确认立即修改":"立即运行",{border:true}))
      .child(gap()).child(action("delete",d.timerConfirm==="delete"+id?"确认删除":"删除",{danger:true})))
    .when(d.timerConfirm==="delete"+id,e=>e.child(note("删除计划会保留对话，不会停止已经启动的任务。")));
}
export function timers(d){
  const t=theme(),items=d.timerItems||[],repeat=d.detail?.stage==="complete";
  const canCompose=!d.detail||repeat&&(!d.detail.dispatch||d.mode==="team");
  const draft=canCompose&&!!d.input.value().trim();
  const create=c=>{
    if(!canCompose){
      form(d,{action:"start",mode:"ask",route:d.route||"codex:default",text:""});
      return;
    }
    const action=!d.detail?"start":["team","orchestra"].includes(d.mode)?"follow":"reply";
    d.request(action,c,"schedule");
    if(!d.timerForm)d.timerError="请返回对话，检查已选模型和任务分工。";
  };
  return scroll("timer-list").px(d.w<480?12:26).items_center()
    .child(stack().max_w(720).pt(14).pb(28).gap(13)
      .child(row().child(line("定时任务",20).font_semibold()).child(line(leaf(d.folder),12,t.dim).flex_1()).child(gap())
        .when(!d.timerForm,e=>e.child(button("timer-refresh","刷新",null,c=>refreshTimers(d,c),{off:d.pending}))
          .when(repeat,x=>x.child(button("timer-repeat","复用首条任务",null,()=>form(d,repeatTask(d)),{off:d.pending||d.loading||d.busy()})))
          .child(button("timer-new",draft?"使用当前草稿":"新建任务","plus",create,{strong:true,off:d.pending||d.loading||d.busy()}))))
      .when(!!d.timerWarning,e=>e.child(note(d.timerWarning,"#B97717")))
      .when(!!d.timerError,e=>e.child(note(d.timerError,"#CB603B")))
      .when(!!d.timerForm,e=>e.child(editor(d)))
      .when(!d.timerForm,e=>e.child(note("Mac 登录且唤醒时每分钟检查一次。错过多轮只补跑一次，上一轮还在运行或等你确认时跳过。"))
        .when(!items.length,x=>x.child(panel().child(line(d.timerItems?"这个项目还没有定时任务":"正在读取计划…",15).font_medium())
          .child(note("点「新建任务」，或在对话里输入「每天早上八点检查实验结果」，发送后核对时间并确认创建。"))))
        .children(items.map(item=>timerCard(d,item)))));
}
