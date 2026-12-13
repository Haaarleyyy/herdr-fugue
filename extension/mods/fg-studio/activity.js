// Keep the latest public update visible even with the timeline folded.
import { div } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { theme } from "herdr";
import { ROLES, line, glyph, button, clickable, gap, caption } from "./ui.js";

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
const muted=(label,t)=>line(label,11.5,t.dim).flex_none();

export function groups(d) {
  const list=[];
  for(const [i,m] of (d.detail?.messages||[]).entries()){
    if(m.activity?.count)list.push({key:d.detail.id+"-"+i,role:m.role,route:m.route,a:m.activity});
  }
  const j=d.job,live=d.live();
  if(live||(j.error && j.run===d.detail?.id && j.activity?.count)){
    list.push({key:j.key+"-"+j.started+"-"+j.stage,role:d.detail?.mode==="ask"?"ask":d.detail?.mode==="edit"?"edit":j.stage,
      route:j.route,live,a:j.activity||{rows:[],count:0}});
  }
  return list;
}
function row(step,index,n,t) {
  const [name,icon]=types[step.kind]||types.tool,ink=color(step.kind,t);
  const running=step.phase==="active",failed=step.phase==="error";
  const bar=()=>div().w(1).h(4).bg(t.border).flex_none();
  const end=failed?(dark(t)?"#FF9585":"#C94E3B"):running?ink:t.dim;
  return h_flex().gap(9).h(31).items_center().flex_none().px(2)
    .child(v_flex().w(23).items_center().flex_none()
      .child(index===0?div().h(4):bar())
      .child(h_flex().size(23).items_center().justify_center().rounded_full().bg(ink+"18")
        .child(glyph(icon,13,ink)))
      .child(index===n-1?div().h(4):bar()))
    .child(line(name,12,ink).font_medium().flex_none())
    .child(line(step.label,12.5,step.kind==="progress"?ink:t.foreground).flex_1().tooltip(step.label))
    .child(line(failed?"未完成":running?"进行中":step.phase==="unknown"?"已记录":step.kind==="progress"?"":duration(step.seconds)||"完成",11.5,end).flex_none())
    .child(running?glyph("spinner",13,ink).spin(870):glyph(failed?"x":step.phase==="unknown"?"minus":"check",13,failed?end:ink));
}
// In a multi-agent board keep just the last few public tool events per card.
export function taskActivity(a,open,live) {
  const t=theme(),rows=a.rows.slice(open?-4:-1).map(r=>!live&&r.phase==="active"?{...r,phase:"unknown"}:r);
  return v_flex().flex_none().w_full().px(6).gap(2)
    .when(open&&a.count>rows.length,e=>e.child(line("共 "+a.count+" 次操作，显示最近 "+rows.length+" 次",11.5,t.dim)))
    .children(rows.map((r,i)=>row(r,i,rows.length,t)));
}
export function toggleActivity(d) {
  const list=groups(d);
  if(!list.length)return;
  const g=list.find(g=>g.key===d.traceKey)||list[list.length-1];
  d.traceOpen[g.key]=!(d.traceOpen[g.key]??!!g.live);
  d.tracePosition=null;
}
export function activityPanel(d) {
  const t=theme(), list=groups(d);
  if(!list.length)return div().h(0);
  const g=list.find(g=>g.key===d.traceKey)||list[list.length-1],at=list.indexOf(g);
  const a=g.a,n=a.rows.length,open=d.traceOpen[g.key]??!!g.live;
  const counts={};
  for(const r of a.rows)counts[r.kind]=(counts[r.kind]||0)+1;
  const select=i=>{
    d.traceKey=i===list.length-1?null:list[i].key;
    d.traceOpen[list[i].key]=true;d.tracePosition=null;
  };
  const label=g.live?"实时进展":"执行过程";
  const show=d.w<480?2:d.w<610?3:5;
  const latest=a.rows.slice().reverse().find(r=>r.kind==="progress");
  const tools=a.rows.filter(r=>r.kind!=="progress");
  // Pin commentary above the rolling tool list. Keep older progress reports
  // accessible in the expanded timeline when a new one arrives.
  const pinned=g.live&&latest;
  const keys=Object.keys(counts).filter(k=>!pinned||k!=="progress");
  const previewLimit=d.h<460?28:d.w<520?40:80;
  const rows=open?a.rows.filter(r=>r!==pinned):g.live?tools.slice(-1):[];
  const ink=color("progress",t);
  const partial=a.partial||a.count>n;
  const tip=(open?"收起":"展开")+"执行过程";
  const header=clickable(h_flex().h(32).flex_none().px(8).gap(8).rounded(8).items_center().hover(s=>s.bg(t.hover))
    .child(glyph("spark",15,color("search",t)))
    .child(line(label,12.5,t.muted).font_medium().flex_none())
    .when(!n,el=>el.child(line("等待客户端返回进展",12,t.dim).flex_1()))
    .when(n>0&&d.w<355,el=>el.child(muted(n+" 项",t)))
    .when(n>0&&d.w>=355,el=>el.children(keys.slice(0,show).map(k=>{
      const ink=color(k,t);
      return h_flex().gap(4).items_center().px(6).h(20).rounded(6).bg(ink+"13").flex_none()
        .child(div().size(5).rounded_full().bg(ink)).child(line((types[k]||types.tool)[0]+" "+counts[k],11.5,ink).font_medium());
    })))
    .when(keys.length>show&&d.w>=355,el=>el.child(muted("…",t)))
    .child(gap())
    .when(!g.live&&d.w>450&&!!a.seconds,el=>el.child(muted(duration(a.seconds),t)))
    .child(glyph(open?"chevron-down":"chevron-right",13,t.dim)),"act-"+g.key,()=>toggleActivity(d),tip);
  const limit=Math.min(rows.length, d.h<430?1:d.h<600?2:4);
  const pos=g.key+"-"+a.count+"-"+open+"-"+limit;
  if(open && limit && d.tracePosition!==pos){
    d.tracePosition=pos;
    d.traceScroll.scroll_to_item(rows.length-1);
  }
  return v_flex().w_full().min_w(0).flex_none()
    .when(!g.live,el=>el.mb(4))
    .when(open&&!!n,el=>el.rounded(13).border_1().border_color(t.border).px(4).pt(3).pb(7))
    .child(header)
    .when(!!pinned,el=>el.child(h_flex().mx(6).px(9).py(6).gap(7).rounded(8).bg(ink+"10").flex_none().items_center()
      .child(glyph("spark",14,ink))
      .child(div().min_w(0).flex_1().text_size(13).line_height("20px").text_color(ink).tooltip(pinned.label)
        .child(pinned.label.length>previewLimit?pinned.label.slice(0,previewLimit)+"…":pinned.label))))
    .when(open&&(list.length>1||n>0)&&(!g.live||d.h>510),el=>el.child(h_flex().items_center().gap(6).px(9).h(24).flex_none()
      .child(line([ROLES[g.role],caption(d.data,g.route)].filter(Boolean).join("  ·  "),11.5,t.dim).flex_1())
      .when(partial&&d.w>410,b=>b.child(muted("最近 "+n+" 项",t)))
      .when(list.length>1,b=>b
        .child(button("act-prev","","chevron-left",()=>select(at-1),{tip:"上一阶段",i:12,h:22,off:at===0}))
        .child(muted((at+1)+" / "+list.length,t))
        .child(button("act-next","","chevron-right",()=>select(at+1),{tip:"下一阶段",i:12,h:22,off:at===list.length-1})))))
    .when(!open&&!!limit,el=>el.child(row(rows[0],0,1,t)))
    .when(open&&!!limit,el=>el.child(v_flex().id("activity-rows-"+g.key).px(7).h(limit*31).flex_none()
      .overflow_y_scrollbar().mode("hover").track_scroll(d.traceScroll)
      .children(rows.map((r,i)=>row(r,i,rows.length,t)))));
}
