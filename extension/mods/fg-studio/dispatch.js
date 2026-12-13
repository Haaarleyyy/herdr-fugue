import { inlineActivity } from "./activity.js";
import { div } from "gpui-kit";
import { h_flex, v_flex, Textarea, TextView } from "gpui-base";
import { theme, notify } from "herdr";
import { AGENTS, LEADS, button, caption, gap, glyph, line, provider, threadView, elapsed } from "./ui.js";

const steps={planning:"正在分工",working:"子任务执行中",merging:"正在汇总",paused:"已暂停",done:"已汇总"};
const states={pending:"待分工",running:"执行中",done:"已完成",stopped:"已停止",taken:"已接管",failed:"未完成"};
const para=(text,t)=>div().w_full().text_size(13).text_color(t).line_height("21px").child(text);
const md=(key,text)=>TextView.markdown("dispatch-"+key,text).raw_html(false).selectable(true).w_full().text_size(14);

export function roster(d) {
  const t=theme(), members=d.dispatch, lead=d.route.split(":")[0];
  const missing=b=>d.data?.health?.some(s=>s.cmd===b&&!s.ok);
  const note=d.data?.core===false?"未找到 Herdr Core（hc），安装后请重新检测。":missing(lead)?"请选择已安装的主控，或安装客户端后重新检测。":
    members.some(r=>missing(r.split(":")[0]))?"请移除未安装的 Agent，或安装后重新检测。":"可重复添加同一 Agent，最多 4 个。分工、子任务和汇总分别使用模型额度。";
  return v_flex().gap(8).flex_none().w_full().rounded(14).border_1().border_color(t.border).p(12)
    .child(h_flex().items_center().gap(5).flex_wrap()
      .child(line("主控",13).font_semibold().pr(3))
      .children(LEADS.map(b=>button("lead-"+b,AGENTS[b],provider(b,14),()=>d.selectLead(b),
        {h:28,size:12.5,on:b===lead,color:b===lead?t.accent:t.muted,off:missing(b)||d.pending,tip:missing(b)?"未安装 "+AGENTS[b]:"由 "+AGENTS[b]+" 分工与汇总"})))
      .child(gap())
      .child(button("lead-model",caption(d.data,d.route).slice(0,22),"sliders",c=>{
        d.go("models",c);d.role="solo";d.filter=lead;
      },{arrow:true,h:27,tip:"选择主控型号与推理强度 · "+d.route})))
    .child(div().w_full().h(1).bg(t.border).flex_none())
    .child(h_flex().items_center().gap(5).flex_wrap()
      .child(line("讨论轮数",12,t.muted))
      .children([1,2,3].map(n=>button("dispatch-round-"+n,n+" 轮",null,()=>{d.dispatchRounds=n;},{h:24,size:11.5,on:(d.dispatchRounds||1)===n,border:(d.dispatchRounds||1)!==n,tip:n===1?"单轮并行分工与汇总":"多轮交叉质疑与补充（第 "+n+" 轮后汇总共识、分歧与推荐方案）"})))
      .child(line((d.dispatchRounds||1)>1?"每轮结束后主控会带入各方观点发起下一轮交叉追问":"可切换 2～3 轮进行多模型双向讨论",11.5,t.dim)))
    .child(h_flex().items_center().flex_wrap().gap(5)
      .child(line("子任务  "+members.length+"/4",12,t.muted))
      .children(members.map((route,i)=>{
        const name=route.split(":")[0], model=caption(d.data,route);
        return h_flex().items_center().rounded(8).bg(t.selected).flex_none()
          .child(button("child-model"+i,(i+1)+"  "+AGENTS[name]+" · "+(model.length>16?model.slice(0,14)+"…":model),null,
            c=>{d.go("models",c);d.role="child"+i;d.filter=name;},
            {h:27,arrow:true,tip:"选择此项的模型 · "+route,size:12,color:t.foreground}))
          .child(button("remove-child"+i,"","x",()=>members.splice(i,1),{i:12,h:26,tip:"移除第 "+(i+1)+" 项"}));
      }))
      .when(!members.length,e=>e.child(line("从下方添加 Agent",12,t.dim))))
    .child(h_flex().items_center().gap(5).flex_wrap()
      .children(["agy","claude","gemini","codex"].map(b=>button("add-child-"+b,"+ "+AGENTS[b],provider(b,14),
        ()=>members.push(d.agentRoute(b)),{h:27,border:true,off:members.length>=4||missing(b),tip:missing(b)?"未安装":d.agentRoute(b)}))))
    .child(div().text_size(11.5).text_color(t.muted).child(note));
}

function childCard(d,m,i) {
  const t=theme(), id=d.detail.id+"-"+i, open=!!d.unfolded[id], active=d.live(), canAsk=!active||d.detail.dispatch.phase==="working";
  const tag=m.route.split(":")[0], busy=d.pending||d.loading||d.stopping, running=active&&m.status==="running";
  const color=m.status==="done"?"#259673":m.status==="failed"?"#D97731":running?t.accent:t.dim;
  const last=m.messages[m.messages.length-1];
  const drafts=d.childDrafts;
  const edit=()=>{d.unfolded[id]=true;d.childKey=id;d.childInput.set_value(drafts[id]||"");d.childInput.focus();};
  return v_flex().flex_none().w_full().rounded(14).border_1().border_color(t.border).gap(7).p(10)
    .child(h_flex().items_center().flex_wrap().gap(5)
      .child(button("expand-"+i,(i+1)+"   "+AGENTS[tag],provider(tag,16),()=>d.unfolded[id]=!open,
        {arrow:true,color:t.foreground,tip:open?"收起子任务":"展开子任务"}))
      .when(d.w>580,e=>e.child(line(caption(d.data,m.route),12,t.dim)))
      .child(gap())
      .when(running&&!!m.started&&d.w>410,e=>e.child(line(elapsed(m.started),11.5,t.dim)))
      .when(running,e=>e.child(glyph("spinner",13,t.accent).spin(940)))
      .child(line(m.queued?"追问待处理":!active&&m.status==="running"?"已中断":states[m.status]||m.status,12,color).pr(6)))
    .when(!!m.task,e=>e.child(open?para(m.task,t.muted).px(7):line(m.task,13,t.muted).px(7).tooltip(m.task)))
    .when(!!m.error,e=>e.child(para(m.error,"#D97731").px(7)))
    .when(open,e=>e.children(m.messages.map((a,k)=>v_flex().w_full().flex_none().p(7).gap(5)
      .child(line(a.role==="user"?"我的追问":AGENTS[tag]+"  ·  回复",12,a.role==="user"?t.muted:t.accent))
      .child(a.role==="user"?para(a.text,t.foreground):md(id+"-"+k,a.text))
      .when(!!a.activity?.rows?.length,x=>x.child(inlineActivity(d,id+"-reply-"+k,a.activity))))))
    .when(running||(open&&!!m.activity?.rows?.length&&(m.status!=="done"||!last?.activity)),
      e=>e.child(inlineActivity(d,id+"-child-"+m.started,m.activity,running)))
    .when(!!m.task,e=>e.child(h_flex().items_center().flex_wrap().gap(4)
      .child(button("toggle-"+i,open?"收起":"查看详情",null,()=>d.unfolded[id]=!open,{h:26,color:t.accent}))
      .when(!!last&&last.role!=="user",x=>x.child(button("copy-child"+i,"","copy",c=>{
        c.write_to_clipboard(last.text);notify({title:"已复制回复"});
      },{h:26,tip:"复制最后一次回复"})))
      .child(gap())
      .when(running,x=>x.child(button("stop-child"+i,"停止","stop",c=>d.member("stop",i,c),{danger:true,h:27,off:busy})))
      .when(!active&&m.status!=="done",x=>x.child(button("retry-child"+i,"重试",null,c=>d.member("retry",i,c),{h:27,border:true,off:busy})))
      .when(canAsk&&(!active||!["stopped","taken"].includes(m.status)),x=>x.child(button("ask-child"+i,"追问","comment",edit,{h:27,border:true,off:busy||m.queued})))
      .child(button("take-child"+i,"接管",null,c=>d.member("take",i,c),
        {tip:"转为独立对话继续，正在进行的这项子任务会停止",h:27,border:true,off:busy}))))
    .when(open&&d.childKey===id,e=>e.child(v_flex().p(7).gap(6).w_full().flex_none().bg(t.chrome).rounded(10)
      .child(Textarea.new(d.childInput).w_full().h(50).text_size(14).text_color(t.foreground))
      .child(h_flex().items_center().flex_wrap().gap(4)
        .child(line(running?"本项完成后追问":active&&!canAsk?"本轮结束后可发送":"回复后由主控重新汇总",11.5,t.muted))
        .child(gap()).child(button("close-child"+i,"收起",null,()=>d.childKey="",{h:27}))
        .child(button("send-child"+i,"发送","send",c=>d.member("ask",i,c),
          {h:27,strong:true,off:busy||!canAsk||m.queued||!d.childInput.value().trim()})))));
}
export function dispatchBoard(d) {
  const t=theme(), v=d.detail, b=v.dispatch, live=d.live(), done=v.stage==="complete";
  const lead=v.route.split(":")[0];
  const count=b.members.filter(m=>m.status==="done").length;
  const busy=d.pending||d.loading, summaries=v.messages.slice(1);
  return v_flex().flex_1().min_h(0).w_full().items_center().px(d.w<480?12:24).pb(12)
    .child(h_flex().w_full().max_w(785).flex_none().items_center().gap(7).h(40)
      .child(provider(lead,18)).child(line(AGENTS[lead]+" 主控",14).font_semibold().tooltip(v.route))
      .when(d.w>560,e=>e.child(line(caption(d.data,v.route),12,t.dim).tooltip(v.route)))
      .when((b.rounds||1)>1,e=>e.child(line("第 "+(b.current_round||1)+"/"+b.rounds+" 轮",11.5,t.accent).font_medium()))
      .when(live,e=>e.child(glyph("spinner",14,t.accent).spin(940)))
      .child(line(live?steps[b.phase]:done?"已汇总":"待继续",12,t.muted))
      .child(gap()).when(live&&d.w>440,e=>e.child(line(elapsed(d.job.at),12,t.dim)))
      .child(line(count+" / "+b.members.length+" 已完成",12,t.muted)))
    .child(threadView(d,"board-"+v.id,v_flex().gap(12).pt(8)
      .child(para(v.messages[0].text,t.foreground).p(12).rounded(12).bg(t.chrome).flex_none())
      .when(!!b.outline,e=>e.child(md(v.id+"-plan",b.outline)))
      .when(!!b.outline_activity?.rows?.length,e=>e.child(inlineActivity(d,v.id+"-plan",b.outline_activity)))
      .children((b.round_notes||[]).map((rn,ri)=>v_flex().w_full().gap(5).p(10).rounded(12).bg(t.chrome).flex_none()
        .child(line("第 "+rn.round+" 轮交叉讨论引导（共识与追问）",12,t.accent).font_medium())
        .child(md(v.id+"-rnote-"+ri,rn.summary))
        .when(!!rn.activity?.rows?.length,e=>e.child(inlineActivity(d,v.id+"-rnote-"+ri,rn.activity)))))
      .children(b.members.map((m,i)=>childCard(d,m,i)))
      .children(summaries.map((a,i)=>v_flex().w_full().gap(8).p(6).flex_none()
        .child(h_flex().items_center().gap(6)
          .child(provider((a.route||v.route).split(":")[0],16))
          .child(line((done&&i===summaries.length-1?"主控汇总":"历史汇总")+"  ·  第 "+(i+1)+" 轮",14).font_semibold())
          .child(gap()).child(button("copy-summary"+i,"","copy",c=>{c.write_to_clipboard(a.text);notify({title:"已复制汇总"});},{tip:"复制汇总"})))
        .child(md(v.id+"-summary-"+i,a.text))
        .when(!!a.activity?.rows?.length,e=>e.child(inlineActivity(d,v.id+"-summary-"+i,a.activity)))))
      .when(live&&["planning","merging"].includes(b.phase),e=>e.child(v_flex().w_full().gap(5).flex_none()
        .child(line(AGENTS[lead]+" 主控 · "+steps[b.phase],12,t.muted))
        .child(inlineActivity(d,v.id+"-lead-"+b.phase+"-"+b.current_round,b.activity,true)))),8,785))
    .child(h_flex().flex_none().w_full().max_w(785).items_center().flex_wrap().gap(6).pt(9)
      .child(line("只读调度",12,t.dim)).child(gap())
      .when(live,e=>e.child(button("stop","全部停止","stop",c=>d.request("stop",c),{off:busy||d.stopping,border:true})))
      .when(!live&&!b.outline,e=>e.child(button("restart","重新分工",null,c=>d.member("restart",0,c),{strong:true,off:busy})))
      .when(!live&&!!count,e=>e.child(button("merge","重新汇总",null,c=>d.member("merge",0,c),{border:true,off:busy})))
      .when(!live&&done,e=>e.child(button("handoff","交给协作","layers",c=>d.handoff(c),{strong:true,off:busy}))));
}
