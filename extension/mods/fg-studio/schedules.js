// Scheduling is explicit. A time phrase opens a preview and never starts a service by itself.
import { div } from "gpui-kit";
import { h_flex, v_flex, InputState, Input, TextareaState, Textarea } from "gpui-base";
import { theme, notify, writeTextFile } from "herdr";
import { button, line, gap, scroll, leaf, MODES, PHASE, AGENTS, modelCaption } from "./ui.js";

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
function instruction(raw){
  return raw.trim().replace(/^(?:(?:请|麻烦|以后|从现在开始|你能不能|能不能|帮我|给我|为我|替我|在这个对话里)[\s，,]*)+/,"");
}
export function parseSchedule(raw,now=new Date()){
  const s=instruction(raw)
    .replace(/^(?:设置|设|创建|建|新建|添加|增加|加|开启|开|安排)(?:一下)?\s*(?:一个|个|一条|条)?\s*定时(?:任务|计划|提醒)[\s，,：:]*/,"")
    .replace(/^每(?:隔)?\s*半(?:个)?小时/,"每30分钟")
    .replace(/^每(?:隔)?\s*(?:个)?(小时|分钟)/,"每1$1");
  const interval=s.match(/^每(?:隔)?\s*([\d零一二两三四五六七八九十]+)\s*个?\s*(半小时|分钟|小时|天)/);
  const body=m=>s.slice(m[0].length).replace(/^[\s，,、:：]+/,"");
  if(interval){
    const minutes=number(interval[1])*({"分钟":1,"小时":60,"半小时":60,"天":1440})[interval[2]]+(interval[2]==="半小时"?30:0);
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

// Only target this chat. A project-wide plan or a second matching plan must
// never be changed just because the user says "暂停这个任务".
function control(raw){
  const text=instruction(raw).replace(/[。！!]+$/,"").trim();
  const m=text.match(/^(暂停|停止|恢复|继续|取消|删除|查看|列出)(?:一下)?(?:当前对话的|本对话的|这个|这条|刚才的)?定时(?:任务|计划|提醒)$/);
  if(m)return {op:({暂停:"pause",停止:"pause",恢复:"resume",继续:"resume",取消:"delete",删除:"delete",查看:"list",列出:"list"})[m[1]]};
  // A replacement is one edit, so a failed validation never deletes a plan.
  const replace=text.match(/^(?:(?:先)?(?:取消|删除|删掉|停掉)(?:原来的|原有的|之前的|旧的|这个)?(?:每)?(半小时|30分钟|一小时|60分钟)?(?:定时|巡检)(?:任务|计划|提醒)?|(?:先)?(?:把|将)(?:原来的|之前的|旧的|这个)?(?:定时|巡检)任务(?:删了|删掉|删除|取消))[\s，,。]*(?:然后|再)?\s*(?:改为|改成|换成)?\s*(.+)$/);
  const edit=text.match(/^(?:把|将)?(?:当前对话的|本对话的|这个|这条|刚才的)?(?:定时(?:任务|计划|提醒)|巡检频率)?(?:调整|修改|改)(?:为|成|到)\s*(.+)$/);
  if(edit||replace){
    const rule=parseSchedule(replace?replace[2]:edit[1]);
    if(rule){
      const task=/^(?:一次|执行一次|运行一次|检查一次)?$/.test(rule.text)?"":rule.text;
      const old=replace?.[1];
      return {op:"edit",rule,task,minutes:old?(/^(半|30)/.test(old)?30:60):null};
    }
  }
  return null;
}

function target(items,cmd){
  if(items.length!==1||cmd.op==="list")return null;
  const item=items[0];
  if(cmd.minutes&&(item.rule.kind!=="interval"||item.rule.minutes!==cmd.minutes))return null;
  if(cmd.op==="resume"&&item.state!=="paused"||cmd.op==="pause"&&item.state!=="active")return null;
  return item;
}

export function initTimers(d){
  d.timerEpoch=0;d.timerFields={};
  for(const [key,placeholder] of Object.entries({name:"名称（选填）",date:"YYYY-MM-DD",time:"08:00",minutes:"分钟",text:"每次要执行的任务"})){
    const f=key==="text"?TextareaState.new({placeholder,rows:4}):InputState.new({placeholder});
    f.on("change",(_e,c)=>c.notify());
    d.timerFields[key]=f;
  }
}
function form(d,task,rule={},edit="",action="",name="",thread=""){
  const tomorrow=new Date();
  tomorrow.setDate(tomorrow.getDate()+1);
  d.timerForm={task,kind:rule.kind||"daily",day:rule.day??0,edit,action,thread,allowWrite:false};
  d.timerError="";d.timerConfirm="";
  const values={name,time:rule.time??"08:00",date:rule.date||date(tomorrow),minutes:String(rule.minutes??30),text:task.text};
  for(const [k,v] of Object.entries(values))d.timerFields[k].set_value(v);
}
export function openTimers(d,c,thread=""){
  if(!d.data||d.pending||d.loading)return;
  d.timerThread=thread;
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
  // A question can start with a cadence too, e.g. “每小时巡检有必要吗？”
  if(!explicit&&/(?:有必要|为什么|为啥|什么意思|[吗呢么][？?。！!]*$)/.test(d.input.value().trim()))return false;
  const thread=action==="reply"&&d.detail?.stage==="complete"&&!d.detail.dispatch?d.detail.id:"";
  const command=thread&&d.page==="chat"&&control(d.input.value());
  if(command){
    const items=d.detail.timers||[],item=target(items,command),op=command.op;
    if(!item){
      if(!items.length&&command.task){
        form(d,{action:"start",mode:"ask",route:req.route,text:command.task},command.rule,"",action,"",thread);
        review(d,"create");
        d.timerForm.unmatched=true;
        return true;
      }
      openTimers(d,c,thread);
      if(op!=="list")d.timerError=items.length>1?"当前对话有多个计划，请选择要操作的那一项。":
        "本对话中没有匹配的计划。外部定时任务需要单独处理，未作任何更改。";
      return true;
    }
    form(d,command.task?{...item.task,text:command.task}:item.task,command.rule||item.rule,item.id,action,item.name,thread);
    review(d,op);
    d.timerForm.before=item;
    return true;
  }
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
  const inline=thread&&parsed&&parsed.text&&!explicit&&d.page==="chat";
  if(!inline)openTimers(d,c);
  form(d,task,parsed||{},"",parsed&&!explicit?action:"","",thread);
  if(inline)review(d,"create");
  return true;
}
function review(d,op){
  const f=d.timerForm;
  f.inline=true;f.op=op;f.original=d.input.value();f.files=[...d.files];f.origin=f.thread;
  if(op==="create"&&f.task.mode==="edit"&&/^(?:帮我|请)?(?:检查|查看|查询|汇报|监控|看看|观察|跟踪|巡检)/.test(f.task.text)){
    f.canEdit=true;f.task.mode="ask";
  }
  d.extras=false;
}
function update(d,result){
  d.timerItems=result.items||[];d.timerWarning=result.warning||"";
  if(d.detail)d.detail.timers=d.timerItems.filter(i=>i.thread===d.detail.id&&i.state!=="finished");
}
export function refreshTimers(d,c){
  if(d.page!=="timers"||d.pending||d.timerForm)return;
  const folder=d.folder,epoch=++d.timerEpoch;
  c.spawn(async ctx=>{
    try{
      const result=await d.bridge("schedules","",folder);
      if(d.folder===folder&&epoch===d.timerEpoch&&d.page==="timers")update(d,result);
    }catch(e){if(epoch===d.timerEpoch)d.timerError=String(e.message||e);}
    finally{ctx.notify();}
  });
}
function change(d,c,op,props){
  if(d.pending||d.loading)return;
  const folder=d.folder,nonce=d.data.nonce,path=d.data.data,f=d.timerForm;
  d.pending=true;d.timerEpoch++;d.timerError="";d.proposalError="";
  c.spawn(async ctx=>{
    try{
      await writeTextFile(path+"/"+nonce+".json",JSON.stringify({action:"schedule",op,...props}),null);
      const result=await d.bridge("request",nonce,folder);
      if(d.folder!==folder)return;
      update(d,result);d.timerForm=null;d.timerConfirm="";
      if(result.choice&&d.detail?.token===result.choice.token){
        d.detail.timerChoice=result.choice;
        if(d.page==="timers")d.go("chat",ctx);
      }
      if(f?.original&&f.origin===d.detail?.id){
        if(d.input.value()===f.original&&JSON.stringify(d.files)===JSON.stringify(f.files)){
          d.input.set_value("");d.files=[];
        }
        d.go("chat",ctx);
        if(result.warning)d.error=result.warning;
        if(["pause","resume","delete"].includes(op))notify({title:({pause:"定时任务已暂停",resume:"定时任务已恢复",delete:"已删除计划，保留对话"})[op]});
      }
      if(op==="create"||op==="edit")notify({title:"定时任务已启用",body:"下次执行  "+when(result.items.find(i=>!props.id||i.id===props.id).next)});
      if(op==="run"){d.timerOpen=props.id;d.load(d.detail?.id||"",ctx);}
    }catch(e){
      d.timerError=String(e.message||e).slice(0,350);
      if(props.proposalToken)d.proposalError=props.proposalToken;
    }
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
  if(r.kind==="interval"&&r.minutes>0&&r.minutes%60===0)return r.minutes===60?"每小时":"每 "+r.minutes/60+" 小时";
  if(r.kind==="interval")return "每 "+r.minutes+" 分钟";
  return (r.kind==="once"?r.date:r.kind==="weekly"?"每周"+days[r.day]:kinds[r.kind])+" "+r.time;
}
function formRule(d){
  const f=d.timerForm,k=f.kind,value=key=>d.timerFields[key].value().trim();
  const rule=k==="interval"?{kind:k,minutes:Number(value("minutes"))}:{kind:k,time:value("time")};
  if(k==="weekly")rule.day=f.day;
  if(k==="once")rule.date=value("date");
  return rule;
}
function saveForm(d,c){
  const f=d.timerForm,rule=formRule(d),name=d.timerFields.name.value().trim(),text=d.timerFields.text.value().trim();
  const props={rule,name,allowWrite:f.allowWrite};
  if(f.thread)props.thread=f.thread;
  if(f.proposalToken)props.proposalToken=f.proposalToken;
  if(f.edit)change(d,c,"edit",{...props,id:f.edit,text});
  else change(d,c,"create",{...props,task:{...f.task,text}});
}
function dismiss(d){
  d.timerForm=null;d.timerError="";
}
function sendPlain(d,c){
  const action=d.timerForm.action;
  dismiss(d);d.go("chat",c);d.request(action,c,"plain");
}
const consent=(f)=>button("timer-consent","允许无人值守时修改项目文件",f.allowWrite?"circle-check":"square",()=>f.allowWrite=!f.allowWrite,{color:"#B97717",on:f.allowWrite});

// Replace the composer with a small confirmation, leaving the transcript in
// place. No provider call or background job is needed to preview a time.
export function timerReview(d){
  const t=theme(),f=d.timerForm,op=f.op,save=op==="create"||op==="edit";
  const need=save&&writes(f.task),busy=d.pending||d.loading||d.busy();
  const label=({create:f.unmatched?"仅新建计划":"确认创建",edit:"确认修改",pause:"确认暂停",resume:"确认恢复",delete:"确认删除"})[op];
  const submit=c=>save?saveForm(d,c):change(d,c,op,{thread:f.thread,id:f.edit});
  return panel().gap(6)
    .child(row().child(line((op==="edit"&&f.before?ruleLabel(f.before.rule)+" → ":"")+ruleLabel(formRule(d))+"  ·  当前对话",14,t.accent).font_semibold())
      .child(gap()).child(line(modelCaption(d.data,f.task.route),12,t.muted).flex_initial().tooltip(f.task.route)))
    .when(!!f.before,e=>e.child(note("当前计划 · "+f.before.name)))
    .when(!!f.unmatched,e=>e.child(note("本对话没有旧计划。新建不会关闭外部巡检，请先核对，避免重复运行。","#B97717")))
    .child(line(f.task.text.replace(/\s+/g," "),13).tooltip(f.task.text))
    .child(note(op==="delete"?"仅删除计划，保留对话和已有结果。":op==="pause"?"暂停后不再触发，不影响已启动的运行。":
      "到点后在这里继续，使用最近的聊天记录和模型额度。"+(writes(f.task)?"可修改项目文件。":"只读检查。"),writes(f.task)?"#B97717":t.muted))
    .when(need,e=>e.child(consent(f)))
    .when(!!d.timerError,e=>e.child(note(d.timerError,"#CB603B")))
    .child(row().child(button("timer-cancel","返回输入",null,()=>dismiss(d),{off:d.pending}))
      .child(button("timer-message","只发送原消息",null,c=>sendPlain(d,c),{off:busy}))
      .child(gap())
      .when(save,e=>e.child(button("timer-adjust","调整",null,c=>{f.inline=false;d.timerThread="";d.go("timers",c);},{border:true,off:busy})))
      .child(button("timer-save",label,op==="delete"?null:"check",submit,{strong:op!=="delete",danger:op==="delete",off:busy||need&&!f.allowWrite})));
}
export function timerBar(d){
  const items=d.detail?.timers||[],first=items[0];
  const active=items.filter(i=>i.state==="active");
  const label=items.length>1?"本对话 "+items.length+" 个计划 · "+active.length+" 个已启用":
    first?ruleLabel(first.rule)+(first.next?" · 下次 "+when(first.next):" · 已暂停"):"";
  return row()
    .when(!!first,x=>x.child(button("thread-timers",label,"calendar",c=>openTimers(d,c,d.detail.id),
      {h:26,color:active.length?theme().accent:theme().muted,tip:"管理当前对话的定时任务"})));
}

// Proposals are independent of the composer. Never paste model text into a
// user's draft or treat a button click as permission to send a chat message.
export function proposalCard(d,m){
  const t=theme(),v=d.detail,items=v.timers||[],decision=v.timerChoice;
  if(decision){
    const item=items.find(i=>i.id===decision.id);
    const title=({dismiss:"已忽略建议，计划未变",delete:"已删除计划",pause:"已暂停计划",
      resume:"已恢复计划",edit:"已修改计划",create:"已创建计划"})[decision.op];
    return panel().gap(5)
      .child(row().child(line(title,14,t.accent).font_semibold()).child(gap())
        .when(!!item,x=>x.child(button("proposal-manage","管理计划","calendar",c=>openTimers(d,c,v.id),{border:true}))))
      .when(!!item,x=>x.child(note(item.name+"  ·  "+ruleLabel(item.rule)+(item.next?"  ·  下次 "+when(item.next):"  ·  已暂停"),t.foreground))
        .when(!!item.until,y=>y.child(note("截止 "+when(item.until)+(item.stopOnCompletion?"，任务完成后提前结束":"")))));
  }
  const cmd=control(m.proposal),item=cmd&&target(items,cmd);
  const parsed=!cmd&&parseSchedule(m.proposal);
  const createOnly=!items.length&&!!cmd?.task;
  const op=createOnly?"create":cmd?.op||"create",rule=cmd?.rule||item?.rule||parsed;
  const task=item?{...item.task,text:cmd.task||item.task.text}:
    {action:"start",mode:"ask",route:m.route,text:cmd?.task||(parsed?parsed.text:m.proposal)};
  const busy=d.pending||d.loading||d.job?.busy||!!d.timerForm;
  const props={thread:v.id,proposalToken:v.token};
  const save=op==="create"||op==="edit",unmatched=cmd&&!item&&!createOnly;
  const ready=!unmatched&&!!rule&&!!task.text&&(!save||!writes(task));
  const label=({create:createOnly?"仅新建计划":"确认创建",edit:"确认修改",pause:"确认暂停",resume:"确认恢复",delete:"确认删除"})[op];
  const apply=(c,adjust)=>{
    if(unmatched){openTimers(d,c,v.id);return;}
    if(!save){change(d,c,op,{...props,id:item.id});return;}
    form(d,task,rule||{},item?.id,"",item?.name,v.id);
    d.timerForm.proposalToken=v.token;
    d.timerForm.unmatched=createOnly;
    if(adjust){d.timerThread=v.id;d.go("timers",c);}
    else {saveForm(d,c);d.timerForm=null;}
  };
  const title=createOnly?"本对话没有旧计划，要单独新建吗？":unmatched?"请核对原计划":!rule?"请补充执行时间":
    ({create:"要在当前对话创建定时任务吗？",edit:"要修改这项定时任务吗？",delete:"要删除这项定时任务吗？",
      pause:"要暂停这项定时任务吗？",resume:"要恢复这项定时任务吗？"})[op];
  return panel().gap(7)
    .child(row().child(line(title,14.5).font_semibold()).child(gap()).child(line("待确认",12,t.accent)))
    .when(!!item,x=>x.child(note("当前计划 · "+item.name)))
    .when(!unmatched&&!!rule,x=>x.child(note((op==="edit"?ruleLabel(item.rule)+" → ":"")+ruleLabel(rule)+"  ·  "+MODES[task.mode]+"  ·  "+modelCaption(d.data,task.route),t.accent)))
    .child(note(unmatched?m.proposal:task.text,t.foreground))
    .child(note(createOnly?"新建不会关闭外部巡检，请先核对，避免重复运行。":unmatched?(items.length>1?"当前对话有多个计划，请从列表中选择。":"没有匹配的对话计划。外部任务不会自动取消，当前未作更改。"):
      op==="delete"?"保留已有聊天记录，仅停止未来的触发。":save?"确认后才会启用，结果回到本对话。不用重新发送消息。":"确认后才会生效。"))
    .when(d.proposalError===v.token&&!!d.timerError,x=>x.child(note(d.timerError,"#CB603B")))
    .child(row().child(button("proposal-dismiss","忽略建议",null,c=>change(d,c,"dismiss",props),{off:busy}))
      .child(gap())
      .when(unmatched||save,x=>x.child(button("proposal-adjust",unmatched?"查看计划":!rule?"设置时间":"调整",null,c=>apply(c,true),{border:true,off:busy})))
      .when(ready,x=>x.child(button("proposal-apply",label,op==="delete"?null:"check",c=>apply(c,false),
        {strong:op!=="delete",danger:op==="delete",off:busy}))));
}
function editor(d){
  const t=theme(),f=d.timerForm,k=f.kind,task=f.task,need=writes(task);
  const value=key=>d.timerFields[key].value().trim();
  const thread=!f.proposalToken&&!f.edit&&d.detail?.stage==="complete"&&!d.detail.dispatch&&["ask","edit"].includes(d.detail.mode)
    &&["ask","edit"].includes(task.mode)&&!task.delegates&&!task.parallel&&d.detail.id;
  return panel()
    .child(line(f.edit?"编辑定时任务":f.action?"已识别时间，请核对任务":"新建定时任务",16).font_semibold())
    .child(note(describe(task),t.accent))
    .when(!!f.unmatched,e=>e.child(note("仅新建计划，不会关闭外部巡检。","#B97717")))
    .when(!!f.canEdit,e=>e.child(button("timer-mode",need?"切换为只读问答":"切换为直接修改",null,()=>{
      f.allowWrite=false;task.mode=need?"ask":"edit";
    },{border:true})))
    .when(!!thread,e=>e.child(row()
      .child(button("timer-thread","在当前对话继续",null,()=>f.thread=thread,{on:!!f.thread,border:!f.thread}))
      .child(button("timer-independent","每次新建对话",null,()=>f.thread="",{on:!f.thread,border:!!f.thread}))))
    .child(field(d,"name")).child(field(d,"text"))
    .when(!!task.refs?.length,e=>e.child(note("引用 "+task.refs.length+" 段对话")))
    .child(row().children(Object.entries(kinds).map(([key,label])=>button("freq-"+key,label,null,()=>f.kind=key,{on:key===k,border:key!==k}))))
    .when(k==="weekly",e=>e.child(row().children([...days].map((day,i)=>button("day-"+i,"周"+day,null,()=>f.day=i,{on:f.day===i,h:26})))))
    .child(row().when(k==="interval",e=>e.child(line("每")).child(field(d,"minutes",90)).child(line("分钟运行一次")))
      .when(k==="once",e=>e.child(field(d,"date",132)))
      .when(k!=="interval",e=>e.child(field(d,"time",86)).child(line("本机时间 · 24 小时制",12,t.muted))))
    .child(note(f.thread?"在原对话继续，带入最近的聊天记录，不继承历史授权。":"每次新建独立对话，不自动带入聊天记录或历史授权。"))
    .child(note("使用所选客户端的额度。保存后启用 macOS 后台服务，退出 Herdr 后仍可执行。"))
    .when(need,e=>e.child(consent(f)))
    .child(row().child(button("timer-cancel","取消",null,c=>{dismiss(d);if(f.original||f.proposalToken)d.go("chat",c);else refreshTimers(d,c);},{off:d.pending}))
      .when(!!f.action,e=>e.child(button("timer-message","只发送原消息",null,c=>sendPlain(d,c),{off:d.pending||d.loading})))
      .child(gap()).child(button("timer-save",f.edit?"修改并启用":"确认创建","check",c=>saveForm(d,c),{strong:true,off:d.pending||d.loading||!value("text")||need&&!f.allowWrite})));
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
      .child(line(active?"已启用":item.state==="paused"?"已暂停":"已结束",12,active?t.accent:t.dim)))
    .child(note(ruleLabel(item.rule)+(item.next?"   ·   下次 "+when(item.next):""),t.foreground))
    .when(!!item.until,e=>e.child(note("截止 "+when(item.until)+(item.stopOnCompletion?"，任务完成后提前结束":""))))
    .child(note((item.thread?"原对话继续":"每次新建对话")+"  ·  "+describe(item.task)))
    .when(!!item.thread,e=>e.child(button("timer-origin-"+id,d.data.items.find(i=>i.id===item.thread)?.title.slice(0,24)||"打开原对话","comment",c=>d.open(item.thread,c),{h:25,color:t.accent,off:d.pending})))
    .when(expanded,e=>e.child(note(item.task.text,t.foreground)))
    .when(!!item.skipped,e=>e.child(note(when(item.skipped)+" 上轮仍在运行或等你处理，本次已跳过。")))
    .children(item.history.slice(0,expanded?20:1).map((ev,i)=>historyRow(d,ev,id+i)))
    .child(row()
      .child(button("timer-expand-"+id,expanded?"收起":"详情与记录",null,()=>d.timerOpen=expanded?"":id,{color:t.accent,h:27}))
      .when(item.state!=="finished",e=>e.child(action(active?"pause":"resume",active?"暂停":"恢复",{border:true})))
      .child(button("timer-edit-"+id,"编辑",null,()=>form(d,item.task,item.rule,id,"",item.name,item.thread),{off:d.pending,h:27}))
      .child(action("run",d.timerConfirm==="run"+id?"确认立即修改":"立即运行",{border:true}))
      .child(gap()).child(action("delete",d.timerConfirm==="delete"+id?"确认删除":"删除",{danger:true})))
    .when(d.timerConfirm==="delete"+id,e=>e.child(note("删除计划会保留对话，不会停止已经启动的任务。")));
}
export function timers(d){
  const t=theme(),items=(d.timerItems||[]).filter(i=>!d.timerThread||i.thread===d.timerThread),repeat=d.detail?.stage==="complete";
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
      .child(row().child(line(d.timerThread?"本对话的定时任务":"定时任务",20).font_semibold()).child(line(leaf(d.folder),12,t.dim).flex_1()).child(gap())
        .when(!!d.timerThread&&!d.timerForm,e=>e.child(button("timer-all","查看项目全部",null,c=>openTimers(d,c))))
        .when(!d.timerForm,e=>e.child(button("timer-refresh","刷新",null,c=>refreshTimers(d,c),{off:d.pending}))
          .when(repeat,x=>x.child(button("timer-repeat","复用首条任务",null,()=>form(d,repeatTask(d)),{off:d.pending||d.loading||d.busy()})))
          .child(button("timer-new",draft?"使用当前草稿":"新建任务","plus",create,{strong:true,off:d.pending||d.loading||d.busy()}))))
      .when(!!d.timerWarning,e=>e.child(note(d.timerWarning,"#B97717")))
      .when(!!d.timerError,e=>e.child(note(d.timerError,"#CB603B")))
      .when(!!d.timerForm,e=>e.child(editor(d)))
      .when(!d.timerForm,e=>e.child(note("Mac 登录且唤醒时每分钟检查一次。错过多轮只补跑一次，上一轮还在运行或等你确认时跳过。"))
        .when(!items.length,x=>x.child(panel().child(line(d.timerItems?(d.timerThread?"本对话还没有定时任务":"这个项目还没有定时任务"):"正在读取计划…",15).font_medium())
          .child(note("点「新建任务」，或在对话里输入「每天早上八点检查实验结果」，发送后核对时间并确认创建。"))))
        .children(items.map(item=>timerCard(d,item)))));
}
