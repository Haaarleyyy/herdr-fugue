// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { div, svg } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { appHome, closeOverlay, exec, notify, openOverlay, props, run, setShared, shared, theme } from "herdr";

const text=(s,size,color)=>div().min_w(0).truncate().text_size(size).text_color(color).child(s);
const close=()=>closeOverlay(props().overlay);
const trashIcon=(color,n=16)=>svg("mods/fg-new-menu/trash.svg").size(n).flex_none().text_color(color);
const warn="#D84D43";

async function bridge(folder,operation,key) {
  const response=await exec(appHome()+"/data/fg-studio/engine/flow",["desktop",operation,folder,key],{timeout:16000});
  const result=JSON.parse(response.stdout||"{}");
  if(result.problem||!result.ids?.length)throw Error(result.problem||response.stderr||"对话暂时无法读取");
  return result;
}

// Don't open the clicked row just to remove it. The project may be in the
// background, and the active composer can contain an unrelated unsent reply.
function unlist(folder,ids) {
  const list=shared("fg-studio.projects")||[];
  setShared("fg-studio.projects",list.map(p=>{
    if(p.folder!==folder)return p;
    const items=p.items.filter(i=>!ids.includes(i.id));
    return {...p,items,selected:ids.includes(p.selected)?"":p.selected};
  }));
}

export class ConversationMenu {
  constructor(cx) {
    this.item=props().conversation;
    this.confirm=!!props().confirm;
    this.busy=false;this.error="";
    if(this.confirm&&!this.item.draft)this.preview(cx);
  }
  preview(cx) {
    this.error="";this.previewing=true;
    cx.spawn(async c=>{
      try {this.info=await bridge(this.item.folder,"trash-preview",this.item.id);}
      catch(e){this.error=String(e.message||e);}
      this.previewing=false;c.notify();
    });
  }
  ask() {
    close();
    openOverlay({mod:"fg-new-menu",kind:"dialog",width:420,modal:true,
      props:{conversation:this.item,confirm:true}});
  }
  submit(cx) {
    const {folder,id,draft,owner}=this.item;
    if(this.busy||(!draft&&!this.info?.signature))return;
    this.busy=true;this.error="";cx.notify();
    cx.spawn(async c=>{
      try {
        let ids=[id];
        if(!draft){
          const result=await bridge(folder,"trash",id+":"+this.info.signature);
          ids=result.ids;
          unlist(folder,ids);
        }
        // Only identifiers cross panes. Draft text, attachments and answers
        // belong to the owner and must not be written to shared.json.
        setShared("fg-studio.binChange",{folder,ids,owner,draft:!!draft,stamp:Date.now()+"-"+id});
        close();run("fg-studio.changed");
        if(!draft)notify({title:"已移到回收站",body:"可在该项目的「全部对话 → 回收站」中恢复。"});
      } catch(e) {
        this.busy=false;this.error=String(e.message||e);
        this.info=null;c.notify();
      }
    });
  }
  render() {
    const t=theme(), a=this.item;
    const title=this.info?.title||a.title||"新对话";
    const count=this.info?.ids.length||1;
    const label=a.draft?"丢弃草稿":"删除对话";
    if(!this.confirm){
      const item=(id,icon,name,fn,ink=t.foreground)=>h_flex().id(id).h(32).px(9).gap(9).rounded(7)
        .items_center().hover(e=>e.bg(t.selected)).cursor_pointer().on_click(fn)
        .child(icon).child(text(name,13,ink).flex_1());
      return v_flex().w_full().bg(t.popover).p(5).gap(2)
        .child(text(title,11.5,t.dim).mx(9).my(5).tooltip(title))
        .child(item("conversation-open",svg("mods/workspace-chrome/chevron-right.svg").size(16).text_color(t.muted),
          a.draft?"打开草稿":"打开对话",()=>{
            setShared("fg-studio.visit",{folder:a.folder,...(a.draft?{draft:a.id,tab:a.owner}:{id:a.id})});
            close();run("fg-rail.desk-visit");
          }))
        .child(div().h(1).mx(5).my(2).bg(t.border))
        .child(item("conversation-delete",trashIcon(warn),label+"…",()=>this.ask(),warn));
    }
    const button=(id,s,fn,strong=false,off=false)=>h_flex().id(id).h(32).px(14).items_center().rounded(8)
      .bg(strong?warn:t.hover).text_color(strong?"#FFFFFF":t.foreground).text_size(13)
      .when(off,e=>e.opacity(.5)).when(!off,e=>e.cursor_pointer().hover(h=>h.opacity(.84)).on_click((_e,c)=>fn(c))).child(s);
    const detail=a.draft?"未发送的文字和附件引用会被丢弃，无法恢复。":
      this.previewing?"正在核对对话范围…":(count>1?"这段对话的 "+count+" 轮记录会一起移到回收站。":"这段对话将移到当前项目的回收站。");
    return v_flex().p(20).gap(10).bg(t.popover).w_full()
      .child(h_flex().gap(9).items_center().child(trashIcon(warn,19)).child(text(label+"？",17,t.foreground).font_semibold()))
      .child(text(title,13.5,t.foreground).tooltip(title).font_medium())
      .child(text(this.error||detail,12.5,this.error?t.ansi1:t.muted).tooltip(this.error||detail))
      .child(text(a.draft?"项目文件和附件原件会保留。":"可在「全部对话 → 回收站」恢复。项目文件会保留。",12,t.muted))
      .child(h_flex().mt(7).gap(8).justify_end()
        .child(button("bin-cancel","取消",close,false,this.busy))
        .child(this.error?button("bin-retry","重新核对",c=>this.preview(c)):
          button("bin-confirm",this.busy?"处理中…":a.draft?"丢弃草稿":"移到回收站",c=>this.submit(c),true,this.previewing||this.busy)));
  }
}
