// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { div, svg, image } from "gpui-kit";
import { h_flex, v_flex, Input } from "gpui-base";
import { openOverlay, focused, panes, run, shared, setShared } from "herdr";

const leaf=s=>s?.split("/").pop()||"项目";
const line=(s,n,c)=>div().min_w(0).text_size(n).text_color(c).truncate().child(s);
const icon=(name,color,size=15)=>svg(name==="research"?"mods/fg-studio/book.svg":name==="usage"?"mods/fg-rail/usage.svg":"mods/workspace-chrome/"+name+".svg")
  .size(size).flex_none().text_color(color);
const agentNames={codex:"Codex",claude:"Claude",agy:"AGY",gemini:"Gemini",team:"多模型协作",orchestra:"深度编排",parallel:"并行问答",dispatch:"主控调度"};
function agentPic(agent,t){
  if(!agentNames[agent])return icon("comment",t.muted,13);
  if(agent==="dispatch"||agent==="team"||agent==="parallel"||agent==="orchestra")return icon("layers",t.muted,14);
  if(agent==="gemini")return svg("icons/gemini.svg").size(14).flex_none().text_color(t.foreground);
  return image("icons/"+(agent==="agy"?"antigravity":agent)+".svg").size(14).flex_none();
}
const age=seconds=>{
  if(!seconds)return "";
  const m=Math.floor((Date.now()/1000-seconds)/60);
  if(m<1)return "刚刚";
  if(m<60)return m+" 分";
  if(m<1440)return Math.floor(m/60)+" 时";
  return Math.floor(m/1440)+" 天";
};
const addProject=()=>run("fg-rail.desk-add");
const stop=(_e,c)=>c.stop_propagation();
function action(id,img,label,fn,t) {
  return h_flex().id("tree-"+id).items_center().justify_center().size(25).flex_none().rounded(6)
    .hover(e=>e.bg(t.hover)).cursor_pointer().tooltip(label).accessibility_label(label)
    .on_mouse_down("left",stop).on_click((e,c)=>{stop(e,c);fn(c);c.notify();}).child(icon(img,t.muted,15));
}
function row(id,glyph,label,fn,t,on=false) {
  return h_flex().id("desk-"+id).h(34).gap(10).px(10).items_center().flex_none().rounded(8)
    .when(on,e=>e.bg(t.selected)).when(!on,e=>e.hover(s=>s.bg(t.hover))).cursor_pointer()
    .on_click((e,c)=>{fn(c);c.notify();}).child(icon(glyph,t.foreground,16)).child(line(label,13,t.foreground).flex_1());
}
export function desktopSide(t,d,width) {
  const tab=focused()?.tab;
  const own=panes().filter(p=>p.mod==="fg-studio").map(p=>({tab:p.tab,...shared("fg-studio.nav."+p.tab)}));
  const here=own.find(p=>p.tab===tab), active=here||own[0];
  const q=(d.finding?d.query.value():"").trim().toLowerCase();
  const visit=(folder,extra={})=>{
    if(!folder){addProject();return;}
    d.folded.delete(folder);
    d.finding=false;d.query.set_value("");
    const to={folder,...extra};
    if(here&&(!to.tab||to.tab===tab)){
      setShared("fg-studio.destination",{...to,tab});run("fg-studio.navigate");
    }else{setShared("fg-studio.visit",to);run("fg-rail.desk-visit");}
  };
  if(here){
    const location=JSON.stringify([here.folder,here.selected||here.blank]);
    if(d.lastLocation!==location){d.lastLocation=location;d.folded.delete(here.folder);}
  }
  const list=[...(shared("fg-studio.projects")||[])];
  for(const p of own)if(p.folder&&!list.some(v=>v.folder===p.folder))list.push(p);
  const tree=v_flex().id("project-threads").flex_1().min_h(0).overflow_y_scrollbar().mode("hover").gap(4).pb(8);
  let groups=0;
  for(const [idx,p] of list.entries()){
    const folder=p.folder, selected=folder===here?.folder;
    const drafts=own.flatMap(v=>(v.drafts||[]).filter(item=>item.folder===folder).map(item=>({...item,owner:v.tab})));
    const repeated=list.filter(x=>leaf(x.folder)===leaf(folder)).length>1;
    const title=leaf(folder)+(repeated?"  ·  "+leaf(folder.split("/").slice(0,-1).join("/")):"");
    const items=[...drafts.map((v,i)=>({...v,title:v.id===here?.blank?"新对话":"草稿"+(drafts.length>1?" "+(i+1):""),draft:true})),
      ...(p.items||[])].filter(v=>!q||v.title.toLowerCase().includes(q)||title.toLowerCase().includes(q));
    if(q&&!items.length&&!title.toLowerCase().includes(q))continue;
    groups++;
    const expanded=!!q||!d.folded.has(folder), more=d.more.has(folder)||!!q;
    const live=id=>(p.runs||[]).find(j=>j.id===id);
    const current=selected?(here.highlighted||here.selected||here.blank):"";
    const shown=more?items:items.filter((v,i)=>i<6||v.id===current||live(v.id));
    const block=v_flex().gap(1).flex_none().w_full();
    const folderRow=h_flex().items_center().gap(2).flex_none().h(33).pr(3)
      .child(h_flex().id("project-"+idx).flex_1().min_w(0).h(31).pl(4).pr(3).gap(6)
        .items_center().rounded(7).hover(s=>s.bg(t.hover)).cursor_pointer().tooltip(folder)
        .on_click((e,c)=>{if(expanded)d.folded.add(folder);else d.folded.delete(folder);c.notify();})
        .child(icon(expanded?"chevron-down":"chevron-right",t.dim,12))
        .child(icon("folder",selected?t.foreground:t.muted,16))
        .child(line(title,13,selected?t.foreground:t.muted).font_medium().flex_1())
        .when(!expanded&&p.busy,e=>e.child(icon("spinner",t.accent,12).spin(950))))
      .child(action("new-"+idx,"square-pen","在 "+leaf(folder)+" 中新建对话",()=>visit(folder),t));
    block.child(folderRow);
    if(expanded) {
      for(const v of shown){
        const on=selected&&current===v.id&&here.page==="chat";
        const busy=live(v.id), wait=["input","confirm"].includes(v.stage);
        const note=busy?.queued?"排队中":busy?"运行中":v.stage==="input"?"待回答":v.stage==="confirm"?"待确认":v.stage==="paused"?"已暂停":age(v.at);
        block.child(h_flex().id("thread-"+idx+"-"+v.id).ml(18).h(32).pr(9).pl(11).items_center()
          .gap(6).rounded(8).flex_none().cursor_pointer().tooltip((agentNames[v.agent]?agentNames[v.agent]+" · ":"")+v.title)
          .when(on,e=>e.bg(t.selected)).when(!on,e=>e.hover(s=>s.bg(t.hover)))
          .on_mouse_down("right",(_e,c)=>{
            c.stop_propagation();
            openOverlay({mod:"fg-new-menu",kind:"popup",width:222,
              props:{conversation:{folder,id:v.id,title:v.title,draft:!!v.draft,owner:v.owner}}});
          })
          .on_click((e,c)=>{visit(folder,v.draft?{draft:v.id,tab:v.owner}:{id:v.id});c.notify();})
           .when(!!v.agent,e=>e.child(agentPic(v.agent,t)))
          .when(!v.agent&&v.draft,e=>e.child(icon("square-pen",t.muted,13)))
          .child(line(v.title,12.8,on?t.foreground:v.draft?t.muted:t.foreground).flex_1())
          .when(!!busy&&!busy.queued,e=>e.child(icon("spinner",t.accent,12).spin(950)))
          .when(!!note&&(width>=207||wait),e=>e.child(line(note,11,wait||busy?t.accent:t.dim).flex_none())));
      }
      if(!items.length)block.child(h_flex().id("empty-"+idx).h(29).pl(32).items_center().cursor_pointer()
        .on_click((e,c)=>{visit(folder);c.notify();}).child(line("开始第一段对话",12,t.dim)));
      if(!q&&items.length>6&&(more||shown.length<items.length))
        block.child(h_flex().id("more-"+idx).h(28).pl(30).items_center().cursor_pointer()
          .on_click((e,c)=>{if(more)d.more.delete(folder);else d.more.add(folder);c.notify();})
          .child(line(more?"收起":"显示另外 "+(items.length-shown.length)+" 条对话",11.5,t.muted)));
    }
    tree.child(block);
  }
  if(!groups)tree.child(q?line("没有匹配的对话",12,t.dim).px(10).pt(9):
    row("empty","folder-plus","添加第一个项目",addProject,t));
  return v_flex().size_full().min_h(0).px(10).pt(6).pb(8)
    .child(row("new","square-pen","新对话",()=>visit(active?.folder||list[0]?.folder),t))
    .when(!d.finding,el=>el.child(row("find","search","搜索对话",()=>{d.finding=true;d.query.focus();},t)))
    .when(!!d.finding,el=>el.child(h_flex().items_center().gap(6).rounded(8).pl(9).pr(4).h(34).bg(t.hover).flex_none()
      .child(icon("search",t.muted)).child(Input.new(d.query).flex_1().min_w(0).text_size(13).text_color(t.foreground))
      .child(action("clear","x","关闭搜索",()=>{d.query.set_value("");d.finding=false;},t))))
    .child(h_flex().flex_none().items_center().pl(9).pr(3).mt(13).h(32)
      .child(line("项目",11.8,t.dim).font_medium().flex_1())
      .child(action("add","folder-plus","添加项目或新建文件夹",addProject,t)))
    .child(tree)
    .child(div().h(1).flex_none().mx(8).my(7).bg(t.border))
    .when(!!here,e=>e.child(row("research","research","研究工作台",()=>run("fg-studio.templates"),t,here.page==="lab")))
    .when(!!here,e=>e.child(row("models","layers","模型配置",()=>run("fg-studio.models"),t,here.page==="models")))
    .child(row("usage","usage","模型用量",()=>run("fg-rail.usage"),t))
    .child(row("stats","clock","调用统计",()=>run("fg-rail.usage-stats"),t));
}
