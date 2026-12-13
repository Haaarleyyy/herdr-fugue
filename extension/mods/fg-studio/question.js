import { div } from "gpui-kit";
import { h_flex, v_flex, Textarea } from "gpui-base";
import { theme } from "herdr";
import { ROLES, line, glyph, provider, clickable, button, gap, caption } from "./ui.js";

export function answerText(d) {
  const choice=d.detail?.question?.options?.[d.answerIndex];
  return [choice,d.answer.value().trim()].filter(Boolean).join("\n");
}

function inputBox(d) {
  const t=theme();
  return div().w_full().rounded(10).border_1().border_color(t.input).bg(t.background).px(11).py(8).flex_none()
    .child(Textarea.new(d.answer).w_full().h(d.h<510?25:44).text_color(t.foreground).text_size(13.5));
}

export function questionPanel(d) {
  const q=d.detail.question, t=theme(), compact=d.w<470, tiny=d.w<370;
  const approval=q?.kind==="confirm_action", locked=d.pending||d.loading||d.busy();
  const ink=approval?"#C17A21":t.accent;
  if(!q)return v_flex().flex_none().gap(7)
    .child(line("补充已解决的条件或缺失信息，再继续原任务",12,t.muted))
    .child(inputBox(d))
    .child(h_flex().gap(4).items_center()
      .child(button("change-client","更换模型","sliders",c=>d.go("models",c)))
      .child(gap()).child(button("continue-paused",answerText(d)?"补充并继续":"继续任务","chevron-right",c=>d.request("resume",c),{off:locked,strong:true})));
  const options=q.options||[], route=q.route;
  const orchWorker=d.detail.orchestra?.board.workers.find(w=>w.id===q.worker_id);
  const orchSub=orchWorker?.sub_workers?.find(s=>s.id===q.sub_worker_id);
  const role=d.detail.mode==="edit"?"直接修改":orchWorker?(orchSub?orchWorker.name+" / "+orchSub.name:orchWorker.name):ROLES[q.role]||"主控";
  const end=button("end-question","结束任务",null,()=>d.ending=true,{off:locked,tip:"结束当前任务，保留已经完成的修改"});
  const form=v_flex().w_full().flex_none().rounded(16).border_1().border_color(t.border).bg(t.background)
    .p(compact?10:14).gap(9);
  const body=v_flex().id("question-"+q.id).w_full().flex_none().min_h(0)
    .max_h(Math.max(74,Math.min(330,d.h-(approval?230:318))))
    .overflow_y_scroll().gap(5)
    .child(div().flex_none().w_full().text_size(15).line_height("22px").font_medium().pb(4).child(q.question));
  if(!approval)body.children(options.map((option,i)=>{
    const on=d.answerIndex===i;
    const el=h_flex().items_center().w_full().flex_none().gap(10).rounded(9).px(11).py(8)
      .border_1().border_color(on?t.accent:t.border).bg(on?t.selected:t.background)
      .hover(s=>s.bg(on?t.selected:t.hover))
      .child(h_flex().items_center().justify_center().size(15).rounded_full().flex_none()
        .border_1().border_color(on?t.accent:t.dim)
        .when(on,e=>e.child(div().size(9).rounded_full().bg(t.accent))))
      .child(div().min_w(0).flex_1().text_size(13).line_height("19px").child(option));
    return locked?el:clickable(el,"answer-option-"+i,()=>d.answerIndex=on?-1:i);
  }));
  return form
    .child(h_flex().items_center().gap(7).flex_none()
      .child(provider(route.split(":")[0],16))
      .child(line(caption(d.data,route),12.5,t.muted).font_medium())
      .when(!compact,e=>e.child(line("·  "+role,12,t.dim))).child(gap())
      .child(h_flex().gap(5).px(8).h(23).items_center().flex_none().bg(ink+"15").rounded(7)
        .child(glyph(approval?"circle-check":"comment",13,ink))
        .child(line(approval?"操作待确认":"需要你回答",11.5,ink).font_medium())))
    .child(body)
    .when(!approval,e=>e.child(inputBox(d)))
    .when(!d.ending,e=>e
      .child(line(approval?"仅批准本次操作。拒绝后模型将跳过这一步。":"回答会保存到任务记录，请勿填写密码、令牌或私钥。",11.5,t.dim))
      .child(h_flex().flex_none().gap(5).items_center()
        .child(end).child(gap())
        .when(approval,x=>x
          .child(button("deny","拒绝",null,c=>d.request("decline",c),{border:true,off:locked}))
          .child(button("allow",tiny?"批准本次":"仅批准本次","check",c=>d.request("allow_once",c),{strong:true,off:locked})))
        .when(!approval,x=>x.child(button("answer","回答并继续","send",c=>d.request("answer",c),{strong:true,off:locked||!answerText(d)})))))
    .when(d.ending,e=>e.child(h_flex().items_center().gap(4).flex_none()
      .child(line("保留已有修改并结束？",12,t.muted)).child(gap())
      .child(button("remain","返回",null,()=>d.ending=false))
      .child(button("end-now","确认结束",null,c=>d.request("end_input",c),{off:locked,border:true,danger:true}))));
}
