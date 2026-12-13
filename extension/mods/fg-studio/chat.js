import { roster, dispatchBoard } from "./dispatch.js";
import { orchestraRoster, orchestraBoard } from "./orchestra.js";
import { questionPanel } from "./question.js";
import { inlineActivity, liveTurn } from "./activity.js";
import { timerReview, timerBar, proposalCard } from "./schedules.js";
import { div } from "gpui-kit";
import { h_flex, v_flex, TextView, Textarea, Popover } from "gpui-base";
import { theme, run, notify } from "herdr";
import { AGENTS,agentPicker,MODES, ROLES, PHASE, EFFORT_LABELS, line, glyph, provider, clickable, button, gap, logo, scroll, threadView, elapsed, leaf, presetName, caption, family, selectedEffort, effortLabel, currentModel, routeForModel, modelCaption, stamp } from "./ui.js";

const starters=[
  ["book","了解项目","ask","请梳理这个项目的用途、目录结构和启动方式，指出最值得先读的三个文件。"],
  ["spark","检查改动","ask","请审查当前项目中还未提交的修改，按影响程度列出问题、位置和建议的验证方法。"],
  ["flask","补充测试","team","请找出项目里最缺少测试的关键逻辑，提出最小的补测方案和验收标准。"]
];
const phaseName=(d,role)=>d.detail?.mode==="ask"?"分析":d.detail?.mode==="edit"?"修改":({
  plan:"制定方案",plan_draft:"方案起草",plan_critique:"方案红队会审",plan_converge:"方案收敛定稿",plan_revise:"快速修订方案",
  lead_assign:"主控拆单分工",dept_plan:"部门拆单分派",execute:"子代理执行",dept_integrate:"部门汇总交付",
  lead_supervise:"主控监工裁决",lead_integrate:"主控汇总整合",lead_rework:"主控定向返工",
  build:"实施",review:"审核",solve:"处理疑难",fallback:"进行备用审核"
})[role]||"准备";
function message(d,m,i,render={t:theme(),titles:new Map(),plans:0}) {
  const {t,titles}=render,user=m.role==="user";
  const copy=button("copy"+i,"","copy",c=>{c.write_to_clipboard(m.text);notify({title:"已复制",timeout:1300});},{tip:"复制消息",i:13,h:24});
  if(user)return h_flex().justify_end().w_full().items_center().gap(4).flex_none().child(copy)
    .child(v_flex().rounded(15).bg(t.chrome).max_w(Math.max(160,Math.min(590,d.w-125))).px(15).py(11)
      .when(!!m.scheduledAt,e=>e.child(line("定时执行 · "+stamp(m.scheduledAt),11.5,t.accent)))
      .child(div().text_size(14).line_height("22px").child(m.text))
      .when(!!m.interrupted,e=>e.child(div().pt(4).text_size(12).text_color(t.muted).child(m.interrupted))));
  if(!titles.has(m.route))titles.set(m.route,modelCaption(d.data,m.route,false));
  if(m.role==="plan")render.plans++;
  const latestProposal=m.proposal&&i===d.detail.messages.length-1&&d.detail.stage==="complete";
  const role=m.proposal?(latestProposal?"定时任务建议":"历史建议"):(ROLES[m.role]||"回复")+(m.role==="plan"?"  ·  第 "+render.plans+" 版":"");
  const tag=({approved:"已确认",automatic:"自动实施",feedback:"已修订",cancelled:"已取消"})[m.decision];
  return v_flex().flex_none().w_full().gap(8)
    .child(h_flex().h(25).flex_none().items_center().gap(7).child(provider(m.route.split(":")[0],17))
      .child(line(titles.get(m.route),13,t.foreground).font_semibold().tooltip(m.route)).child(line(role,12,t.dim))
      .when(!!tag,el=>el.child(line(tag,11,t.dim))).child(gap()).child(copy))
    .child(latestProposal
      ?proposalCard(d,m):TextView.markdown("msg-"+d.detail.id+"-"+i,m.proposal||m.text).raw_html(false).selectable(true).w_full().text_size(14))
    .when(!!m.activity?.rows?.length,e=>e.child(inlineActivity(d,d.detail.id+"-"+i,m.activity)));
}
function permissionPanel(d,p) {
  const t=theme(), off=!!(d.pending||d.stopping||d.loading||p.decision);
  const answer=decision=>c=>d.request("tool_permission",c,{id:p.id,decision});
  const seconds=Math.max(0,Math.ceil(p.expires-Date.now()/1000));
  const status=p.decision?"正在提交选择":seconds?"剩余 "+Math.ceil(seconds/60)+" 分钟，超时自动拒绝":"已超时";
  return v_flex().w_full().flex_none().gap(9).p(12).rounded(14).border_1().border_color(t.border)
    .child(h_flex().items_center().gap(7)
      .child(provider("agy",16))
      .child(line("请求权限 · "+p.title,14).font_semibold()).child(gap())
      .child(button("stop","停止任务","stop",c=>d.request("stop",c),{off:d.stopping||d.pending,h:24})))
    .when(!!p.detail,e=>e.child(v_flex().id("scope-"+p.id).w_full().flex_none().min_h(0)
      .max_h(Math.max(56,Math.min(185,d.h-270))).overflow_y_scroll().rounded(8).bg(t.chrome).p(9)
      .child(div().flex_none().w_full().text_size(13).line_height("19px").child(p.detail))))
    .when(!!p.reason,e=>e.child(div().text_size(12).text_color(t.muted).child(p.reason)))
    .child(h_flex().flex_wrap().gap(7).items_center()
      .child(line(status,11.5,t.dim)).child(gap())
      .child(button("deny-"+p.id,"拒绝",null,answer("reject"),{border:true,off}))
      .when(!p.reason,e=>e.child(button("allow-"+p.id,"仅允许这一次",null,answer("allow"),{strong:true,off:off||!seconds}))));
}
function blockedPanel(d) {
  const t=theme(),off=d.pending||d.loading||d.busy();
  const file=d.job.activity?.rows?.find(r=>r.phase==="error"&&r.kind==="read");
  return v_flex().w_full().flex_none().gap(7).p(12).rounded(14).border_1().border_color(t.border)
    .child(line(file?"读取 "+file.label+" 未获授权":"AGY 工具未获授权",14).font_semibold())
    .child(div().text_size(12.5).text_color(t.muted).child("上次后台运行无法询问权限。重新尝试时，AGY 需要授权的操作会在这里等你确认。"))
    .child(h_flex().flex_wrap().gap(6).items_center()
      .child(button("end-blocked","结束本轮",null,c=>d.request("end_blocked",c),{off}))
      .child(gap())
      .child(button("local-retry","只读重试",null,c=>d.request("resume",c,"localRetry"),{border:true,off,tip:"请模型只参考项目内资料，切换为只读问答"}))
      .child(button("resume","重新尝试",null,c=>d.request("resume",c),{strong:true,off})));
}
function progress(d) {
  const t=theme(), j=d.job;
  if(j.permission&&j.run===d.detail?.id&&!d.stopping)return permissionPanel(d,j.permission);
  const status="正在"+phaseName(d,j.stage);
  return h_flex().items_center().gap(9).flex_none().h(45)
    .child(glyph("spinner",16,t.accent).spin(920)).child(line(d.stopping?"正在停止":j.queued?"排队中 · 等待同项目任务结束":status,13,t.muted))
    .when(!!(j.started||j.at),el=>el.child(line(elapsed(j.started||j.at),12,t.dim))).child(gap())
    .child(button("stop","停止","stop",c=>d.request("stop",c),{off:d.pending||d.stopping,border:true}));
}
function gate(d) {
  const t=theme(),waiting=Boolean(d.input.value().trim()||d.files.length),orch=d.detail?.mode==="orchestra";
  const statusText=d.cancelling?"确认取消任务？":waiting?(orch?(d.orchRedebate?"发送后将重新多轮会审":"发送后将单轮快速修订方案"):"发送后将修订方案"):"等待你确认";
  return h_flex().h(40).mb(6).flex_none().items_center().gap(6).flex_wrap()
    .child(glyph("circle-check",16,t.accent)).child(line(statusText,13).font_medium())
    .child(gap())
    .when(!d.cancelling,el=>el
      .when(orch,x=>x.child(button("orch-redebate","重新会审",d.orchRedebate?"circle-check":"square",()=>d.orchRedebate=!d.orchRedebate,
        {h:27,size:11.5,on:!!d.orchRedebate,border:!d.orchRedebate,tip:"默认单轮快速修订；勾选后将重跑全套多轮红队会审"})))
      .child(button("cancel","取消任务",null,()=>d.cancelling=true,{danger:true}))
      .child(button("approve",orch&&waiting?"附带说明实施":"确认实施","check",c=>d.request("approve",c),
        {strong:true,off:(orch?false:waiting)||d.pending||d.loading,tip:orch&&waiting?"不重改方案，带着当前补充说明直接交给主控开工":"按这版方案开始修改代码"})))
    .when(d.cancelling,el=>el.child(button("keep","继续讨论",null,()=>d.cancelling=false))
      .child(button("cancel-ok","确认取消",null,c=>d.request("cancel",c),{danger:true,border:true,off:d.pending})));
}
// Popover owns the trigger press, outside clicks and Escape. Keep only the
// active menu in view state so dismissing it never modifies a draft or route.
function pickMenu(d,key,label,icon,tip,options,choose) {
  const t=theme(),open=d.picker===key,small=key==="effort",id="fg-pick-"+key;
  const trigger=h_flex().id(id).items_center().min_w(0).h(30).px(d.w<420?4:7).gap(5).rounded(8)
    .cursor_pointer().tooltip(tip).accessibility_label(tip).hover(s=>s.bg(t.hover))
    .when(small,e=>e.flex_none()).when(open,e=>e.bg(t.selected)).when(!!icon,e=>e.child(icon))
    .child(line(label,12.5,t.muted)).child(glyph("chevron-down",11,t.dim));
  return Popover.new(id+"-menu").anchor("bottom_left").trigger(trigger).open(open)
    .on_open_change((show,c)=>{
      if(show){d.picker=key;d.extras=false;}
      else if(d.picker===key)d.picker=null;
      c.notify();
    }).when(open,el=>{
      const rows=options(),height=Math.min(Math.max(1,rows.length)*32,288,Math.max(96,d.h-120));
      const menu=v_flex().w(small?142:Math.min(265,d.w-32)).h(height+12).p(5).rounded(11)
        .border_1().border_color(t.border).bg(t.background).shadow_md()
        .when(!rows.length,e=>e.child(line("没有可用选项",12,t.dim).p(7)))
        .child(scroll(id+"-list").children(rows.map(({id,label,backend,selected,value,tip})=>
          clickable(h_flex().flex_none().items_center().gap(8).h(32).px(9).rounded(7)
            .when(selected,e=>e.bg(t.selected)).hover(s=>s.bg(t.hover))
            .when(!!backend,e=>e.child(provider(backend,15)))
            .child(line(label,13).flex_1()).when(selected,e=>e.child(glyph("check",14,t.accent))),
            "pick-"+key+"-"+id,()=>{
              d.picker=null;choose(value);d.input.focus();
            },tip||label))));
      return el.content(menu);
    });
}
function modelPicker(d) {
  const data=d.data,route=currentModel(data,d.route);
  const backend=route.split(":")[0],model=family(data,route);
  const name=route.endsWith(":default")?AGENTS[backend]:caption(data,route).split("@")[0];
  const effort=selectedEffort(data,route),level=effortLabel(data,route);
  const levels=(model?.choices||[]).filter(o=>o.effort);
  const models=()=>{
    const concrete=new Set(data.models.filter(m=>!m.route.endsWith(":default")).map(m=>m.backend));
    const entries=data.models.filter(m=>!data.health?.some(s=>s.cmd===m.backend&&!s.ok)
      &&(!m.route.endsWith(":default")||!concrete.has(m.backend)));
    // Keep the current model visible even in long local model catalogs.
    const priority=m=>m===model?0:m.backend===backend?1:2;
    return entries.sort((a,b)=>priority(a)-priority(b)).map(m=>{
      const label=m.route.endsWith(":default")?AGENTS[m.backend]:m.title.split(" · ").pop();
      return {id:m.route,label,backend:m.backend,selected:m===model,value:m,tip:AGENTS[m.backend]+" · "+label};
    });
  };
  return h_flex().items_center().min_w(0).flex_initial().gap(1)
    .child(pickMenu(d,"model",name,provider(backend,14),"选择模型 · "+name,models,
      m=>d.chooseRoute(routeForModel(data,route,m))))
    .when(levels.length,e=>e.child(pickMenu(d,"effort",level||"强度",null,
      level?"思考强度 · "+level+" ("+effort+")":"选择思考强度",
      ()=>levels.map(o=>({id:o.effort,label:EFFORT_LABELS[o.effort]||o.effort,selected:o.effort===effort,value:o.route})),
      value=>d.chooseRoute(value))))
    .when(!levels.length&&!!level,e=>e.child(line(level,12.5,theme().muted).flex_none()));
}
function presetPicker(d) {
  const current=presetName(d.data,d.routes);
  return pickMenu(d,"preset",current,glyph("layers"),"选择协作组合",()=>d.data.presets.map(p=>{
    const label=p.name.split(" ").slice(1).join(" ");
    return {id:p.id,label,selected:label===current,value:p.routes,tip:p.desc};
  }),routes=>{d.routes={...routes};d.publish();});
}
// Resolve the current turn at submit time, including handoffs and plan feedback.
function composerAction(d) {
  const v=d.detail;
  if(!v)return "start";
  if(v.dispatch&&d.mode!=="team")return null;
  if(v.stage==="confirm")return "feedback";
  if(v.stage!=="complete")return null;
  return v.mode==="team"||v.mode==="orchestra"||d.mode==="team"?"follow":"reply";
}
function canSend(d) {
  return d.page==="chat"&&!d.timerForm?.inline&&!!d.data&&!d.pending&&!d.loading&&!d.busy()&&!!d.input.value().trim()
    &&(!d.parallel||d.parallel.length>=2)
    &&(!d.dispatch||d.dispatch.length>0&&!d.missing().length&&d.data.core!==false)
    &&(d.mode!=="orchestra"||!!d.orchestra&&!d.missing().length);
}
function sendMessage(d,c) {
  const action=composerAction(d);
  if(action&&canSend(d)){d.picker=null;d.request(action,c);}
}
export function initComposer(d) {
  const input=d.input;
  // Use native submit events so IME composition and pasted newlines stay local.
  const nativeSubmit=typeof input.set_submit_on_enter==="function";
  if(nativeSubmit)input.set_submit_on_enter(true);
  input.on("submit",(event,c)=>{
    if(event.shift||event.secondary||d.page!=="chat"||!composerAction(d))return;
    // Older Herdr textareas insert a newline before reporting submit. Remove
    // only that newline, including when the caret is in the middle of a draft.
    if(!nativeSubmit){
      const {start,end}=input.selected_range();
      if(start===end&&start>0&&input.value()[start-1]==="\n"){
        input.set_selected_range({start:start-1,end});
        input.replace("");
      }
    }
    sendMessage(d,c);
    c.notify();
  });
}
function composer(d) {
  const action=composerAction(d);
  if(d.timerForm?.inline&&d.timerForm.thread===d.detail?.id)return timerReview(d);
  const t=theme(),feedback=action==="feedback",team=d.mode==="team",orch=d.mode==="orchestra",narrow=d.w<565, tiny=d.w<420;
  const multi=!!d.parallel;
  const disabled=!action||!canSend(d);
  const handoff=d.detail?.mode!=="team"&&action==="follow"&&team;
  const solo=!!d.detail&&!team&&!orch&&action==="reply";
  const send=feedback?"发送意见":["follow","reply"].includes(action)?"继续对话":"发送任务";
  return v_flex().flex_none().w_full().gap(6)
    .when(action==="reply"&&!!d.detail?.timers?.length,el=>el.child(timerBar(d)))
    .when(feedback,el=>el.child(gate(d)))
    .when((team||orch)&&!feedback&&(!!d.refs?.length||handoff),el=>el.child(h_flex().flex_wrap().gap(5).items_center()
      .when(handoff,x=>x.child(line("将当前对话交给协作",12,t.muted).pl(7)))
      .children((d.refs||[]).map((id,i)=>{
        const row=d.data.items.find(r=>r.id===id);
        const label=row?(AGENTS[row.agent]||(row.agent==="orchestra"?"深度编排":"协作"))+" · "+row.title.slice(0,9):"引用已失效";
        return button("cited"+i,label,"x",()=>d.refs=d.refs.filter(x=>x!==id),{tip:"移除引用 · "+(row?.title||""),on:true,h:25});
      }))))
    .when(d.files.length, el=>el.child(h_flex().id("refs").gap(5).flex_wrap().max_h(67).overflow_y_scrollbar().mode("hover").children(d.files.map((f,i)=>
      button("ref"+i,leaf(f).slice(0,20),"x",()=>d.files.splice(i,1),{on:true,tip:"移除 "+f,h:26})))))
    .child(v_flex().flex_none().w_full().rounded(19).border_1().border_color(t.input).bg(t.background).p(10).gap(5)
      .child(div().px(5).pt(2).w_full().child(Textarea.new(d.input).w_full()
        .h(action==="start"&&d.h>390?65:44).text_size(14.5).text_color(t.foreground)))
      .child(h_flex().items_center().gap(tiny?1:4).flex_none().h(33)
        .child(button("attach","","plus",()=>{d.picker=null;d.extras=!d.extras;},{i:18,tip:feedback?"添加文件或粘贴":"添加文件、粘贴或定时执行",on:d.extras,round:true}))
        .when(multi,el=>el.child(line("已选 "+d.parallel.length+" 个 Agent",12,t.muted)))
        .when(!!d.dispatch,el=>el.child(line("只读调度  ·  "+d.dispatch.length+" 个子任务",12,t.muted)))
        .when(orch&&!feedback,el=>el.child(line("深度编排  ·  "+(d.orchestra?.workers?.length||0)+" 个工位",12,t.muted))
          .child(button("references",narrow?"":"引用对话","comment",c=>d.go("references",c),{tip:"将其他对话的结果带入深度编排",on:!!d.refs?.length})))
        .when(!feedback&&!multi&&!d.dispatch&&!orch,el=>el
          .when(!!d.detail||!team,x=>x.child(button("mode",tiny?"":team?"协作":MODES[d.mode],team?"layers":d.mode==="ask"?"comment":"pen",c=>d.go("modes",c),{arrow:!tiny,tip:"选择 Agent 与工作方式"})))
          .child(team?presetPicker(d):modelPicker(d))
          .when(team,x=>x.child(button("references",narrow?"":"引用对话","comment",c=>d.go("references",c),{tip:"将其他对话的结果交给协作",on:!!d.refs?.length})))
          .when(solo,x=>x.child(button("handoff",narrow?"":"交给协作","layers",c=>d.handoff(c),{tip:"带着这段对话继续协作，可再引用其他结果"}))))
        .when(feedback,el=>el.child(line(tiny?(orch?"微调方案":"讨论方案"):orch?(d.orchRedebate?"输入改动意见（将重跑红队会审）":"输入追问或微调（默认单轮快速修订）"):"输入修改意见或追问",12,t.dim)))
        .child(gap())
        .when((team||orch)&&!feedback,el=>el.child(button("gate",narrow?"":d.gate?"先确认方案":"自动实施",d.gate?"circle-check":"spark",
          ()=>d.gate=!d.gate,{color:d.gate?t.muted:"#B97717",tip:d.gate?"先确认方案 · 点击切换自动实施":"自动实施 · 点击改为先确认方案"})))
        .child(button("send",feedback&&!tiny?(orch?(d.orchRedebate?"重新会审":"快速修订"):"发送意见"):"","send",c=>sendMessage(d,c),{tip:(multi?"分别发送给所选 Agent":send)+" · Enter 发送，Shift+Enter 换行",round:true,strong:true,i:18,h:32,off:disabled}))))
    .when(d.extras,el=>el.child(h_flex().gap(6).items_center().flex_wrap().flex_none()
      .when(!feedback,x=>x.child(button("schedule","定时执行","calendar",c=>{d.extras=false;d.request(action,c,"schedule");},{border:true,off:d.pending||d.loading||d.busy()})))
      .child(button("files","引用本机文件","clip",c=>d.attach(c),{border:true,tip:"将本机文件路径随消息发送给模型"}))
      .child(button("paste","粘贴文本","paste",c=>{
        const s=c.read_from_clipboard();if(s)d.input.replace(s);else notify({title:"剪贴板里没有文本"});d.extras=false;
      },{border:true}))))
    .when(multi,el=>el.child(div().pl(9).text_size(12).text_color(t.muted).child("勾选 2 至 4 个 Agent，同一条消息会分别发到独立的只读对话。")))
    .when(!feedback&&(d.mode==="edit"||(team||orch)&&!d.gate||(team||orch)&&narrow),el=>el.child(line((team||orch)&&d.gate?"方案确认后再实施":"发送后可直接修改项目文件",11.5,t.dim).pl(10)));
}
function home(d) {
  const t=theme();
  return scroll("home").px(d.w<485?14:30).items_center()
    .child(div().flex_1().min_h(8))
    .child(v_flex().w_full().max_w(685).items_center().flex_none().gap(d.h>440?21:12)
      .child(h_flex().items_center().gap(11).flex_none().child(logo(32))
        .child(line("今天想做什么？",d.w<410?22:26).font_semibold()))
      .child(v_flex().w_full().gap(11).flex_none().child(agentPicker(d))
        .when(!!d.dispatch,e=>e.child(roster(d)))
        .when(d.mode==="orchestra",e=>e.child(orchestraRoster(d)))
        .child(composer(d)))
      .when(d.missing().length>0,el=>el.child(button("setup","缺少所选客户端，配置本机模型","sliders",c=>d.go("models",c),{border:true})))
      .child(h_flex().items_center().justify_center().flex_wrap().gap(8)
        .children(starters.map(([icon,label,mode,text],i)=>button("starter"+i,label,icon,()=>{
          if(d.input.value().trim()){d.input.set_value(d.input.value()+"\n"+text);}
          else {d.input.set_value(text);}
          d.input.focus();
        },{border:true,round:true,h:31,tip:text})))))
    .child(div().flex_1().min_h(15)).child(div().h(d.h>460?40:6).flex_none());
}
function transcript(d) {
  const v=d.detail,j=d.job;
  // Both measurement and visible layout render the entire conversation.
  // Count revisions in one pass and look up each model only once per pass.
  const render={t:theme(),titles:new Map(),plans:0};
  const current=j.run===v?.id&&!j.queued&&(j.busy||(j.error&&j.activity?.rows?.length));
  return threadView(d,"thread-"+(v?.id||"pending"),v_flex().gap(22).pt(14)
    .children((v?.messages||[]).map((m,i)=>message(d,m,i,render)))
    .when(!v&&!!d.pendingText,el=>el.child(message(d,{role:"user",text:d.pendingText},0)))
    .when(!!current,el=>el.child(liveTurn(d)))
    .when(!!d.job.notice&&d.job.run===v?.id,el=>el.child(line(d.job.notice,12,theme().muted))),25);
}

// Herdr applies scroll_to_item after layout. Markdown tables can also change
// height on a subsequent pass. Lay out the incoming transcript at its real
// width while the previous page stays visible. The short viewport puts the
// handle at the end, which Herdr clamps to the displayed height on handoff.
export function measureTranscript(d) {
  // Clip all hit targets too. The inner viewport must fit the 25px end marker.
  return v_flex().absolute().left(0).right(0).bottom(0).h(0).overflow_hidden()
    .child(v_flex().w_full().h(32).flex_none().px(d.w<480?12:24).items_center()
      .child(transcript(d.measuring)));
}
export async function prepareTranscript(d,info,epoch,c) {
  const detail=info.detail;
  if(!detail||detail.dispatch||detail.mode==="orchestra"||
     (d.page==="chat"&&info.folder===d.folder&&detail.id===d.detail?.id))return;
  const scroll=d.measureScroll;
  const next={detail,folder:info.folder,scroll,page:"chat",w:d.w,job:info.job||{},data:info.models?info:d.data,traceOpen:d.traceOpen};
  d.measuring=next;
  scroll.scroll_to_item(1);
  c.notify();
  let last;
  // A hidden pane may not receive layout events. Never block navigation on it.
  for(let attempt=0;attempt<24;attempt++){
    await c.sleep(16);
    if(d.epoch!==epoch||d.measuring!==next)return;
    if(next.threadEnd===undefined)continue;
    const end=scroll.content_size().height-scroll.viewport_size().height;
    if(last===end&&scroll.offset().y>=end-1)break;
    last=end;
  }
}
export function chat(d) {
  const t=theme(),v=d.detail,live=d.live();
  if(!v&&!live)return home(d);
  if(v?.mode==="orchestra")return orchestraBoard(d,composer,progress);
  if(v?.dispatch&&!(v.stage==="complete"&&d.mode==="team"&&!live))return dispatchBoard(d);
  const status=v?.stage, team=v?.mode==="team", done=status==="complete"||status==="cancelled";
  const waiting=!live&&["input","paused"].includes(status);
  const foot=live?progress(d):v?.blockedTool?blockedPanel(d):waiting?questionPanel(d):composerAction(d)?composer(d):h_flex().gap(6).h(45).items_center().flex_none()
      .child(line(PHASE[status]||"任务已中断",13,t.muted)).child(gap())
      .when(!done,el=>el.child(button("fix-models","更换模型",null,c=>d.go("models",c),{border:true}))
        .child(button("resume","继续任务","chevron-right",c=>d.request("resume",c),{strong:true,off:d.pending||d.busy()||d.loading})))
      .when(done,el=>el.child(button("next","新对话","square-pen",c=>d.newChat(c),{strong:true})));
  return v_flex().flex_1().min_h(0).px(d.w<480?12:24).pb(15).items_center()
    .when(!!v?.dispatch&&!live,el=>el.child(h_flex().w_full().max_w(790).flex_none()
      .child(button("to-board","返回主控调度","chevron-left",()=>{d.mode="ask";d.publish();},{h:25,size:12}))))
    .when(!!v?.origin,el=>el.child(h_flex().w_full().max_w(790).flex_none()
      .child(button("to-origin","回到主控对话","chevron-left",c=>d.open(v.origin,c),{h:25,size:12}))))
    .when(Boolean(v?.parent),el=>el.child(h_flex().w_full().max_w(790).items_center().flex_none()
      .child(button("previous","上一轮对话","chevron-left",c=>d.open(v.parent,c),{h:25,size:12}))))
    .when(team,el=>el.child(h_flex().w_full().max_w(790).px(5).h(30).flex_none().gap(7).items_center()
      .children(["plan","build","review"].map((role,i)=>{
        const seen=v.messages.some(m=>m.role===role||(role==="review"&&m.role==="fallback"));
        const active=live ? (d.job.stage||status) : v?.question?.role||status;
        const on=(role===active || role==="review"&&active==="fallback" || role==="build"&&active==="solve" || role==="plan"&&active==="confirm")&&!done;
        return h_flex().gap(5).items_center().flex_none()
          .when(i>0,x=>x.child(glyph("chevron-right",11,t.dim)))
          .child(glyph(seen&&!on?"circle-check":"square",13,on?t.accent:seen?"#219669":t.dim))
          .child(line(role==="plan"?"方案":role==="build"?"实施":"审核",12,on?t.foreground:t.muted));
      })).child(gap()).child(line(live?"运行中":PHASE[status]||"待继续",12,t.muted))))
    .child(transcript(d))
    .child(v_flex().flex_none().w_full().max_w(790).pt(6).child(foot));
}
