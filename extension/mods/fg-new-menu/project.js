// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { div, svg } from "gpui-kit";
import { h_flex, v_flex, InputState, Input } from "gpui-base";
import { appHome, closeOverlay, exec, home, pickFolder, props, run, setShared, theme } from "herdr";
const icon=(name,t)=>svg("mods/workspace-chrome/"+name+".svg").size(16).flex_none().text_color(t.muted);
const text=(s,size,color)=>div().min_w(0).text_size(size).text_color(color).truncate().child(s);
const close=()=>closeOverlay(props().overlay);
export class ProjectDialog {
  constructor(cx){
    this.parent=home()+"/Documents";
    this.title=InputState.new({placeholder:"项目名称"});
    this.title.on("change",(_e,c)=>{this.error="";c.notify();});
    this.title.on("submit",(_e,c)=>this.create(c));
    this.busy=false;this.error="";
  }
  choose(cx) {
    if(this.busy)return;
    cx.spawn(async c=>{
      try{
        const parent=await pickFolder({prompt:"选择存放位置"});
        if(parent){this.parent=parent;this.error="";}
      }catch(e){this.error=String(e.message||e);}
      c.notify();
    });
  }
  create(cx) {
    const value=this.title.value().trim();
    if(this.busy||!value)return;
    this.busy=true;this.error="";cx.notify();
    cx.spawn(async c=>{
      try{
        const response=await exec(appHome()+"/data/fg-studio/engine/flow",["desktop","create",this.parent,value],{timeout:10000});
        const result=JSON.parse(response.stdout||"{}");
        if(!result.folder)throw Error(result.problem||response.stderr||"创建失败，请检查存放位置");
        setShared("fg-studio.visit",{folder:result.folder});
        close();run("fg-rail.desk-visit");
      }catch(e){this.error=String(e.message||e);this.busy=false;c.notify();}
    });
  }
  render(){
    const t=theme(), enabled=!this.busy&&!!this.title.value().trim();
    const button=(id,label,fn,strong=false,off=false)=>h_flex().id(id).h(32).px(13).flex_none().items_center()
      .rounded(9).text_size(13).bg(strong?t.solid:t.hover).text_color(strong?t.solid_foreground:t.foreground)
      .when(off,e=>e.opacity(.45)).when(!off,e=>e.hover(s=>s.opacity(.83)).cursor_pointer().on_click((_e,c)=>fn(c))).child(label);
    return v_flex().p(20).w_full().gap(11).bg(t.popover).text_color(t.foreground).text_size(13)
      .child(text("添加项目",18,t.foreground).font_semibold())
      .child(h_flex().id("open-folder").gap(10).h(40).px(11).items_center().rounded(9).border_1().border_color(t.border)
        .cursor_pointer().hover(s=>s.bg(t.hover)).on_click(()=>{if(!this.busy){close();run("fg-rail.desk-folder");}})
        .child(icon("folder",t)).child(text("打开已有文件夹",13,t.foreground).flex_1()).child(icon("chevron-right",t)))
      .child(h_flex().items_center().gap(10).child(text("或新建空项目",12,t.dim)).child(div().flex_1().h(1).bg(t.border)))
      .child(h_flex().id("project-name").w_full().h(36).items_center().px(11).rounded(9).border_1().border_color(t.input)
        .cursor_text().on_click(()=>this.title.focus()).child(Input.new(this.title).flex_1().min_w(0).text_size(13).text_color(t.foreground)))
      .child(h_flex().items_center().gap(7).child(text("位置",12,t.dim)).child(text(this.parent,12,t.muted).flex_1().tooltip(this.parent))
        .child(button("pick-location","选择…",c=>this.choose(c),false,this.busy)))
      .child(text(this.error||"新建后会在项目下打开第一段对话。",11.5,this.error?t.ansi1:t.dim).tooltip(this.error||"存放位置下会创建同名文件夹"))
      .child(h_flex().justify_end().gap(8).child(button("cancel-project","取消",close,false,this.busy))
        .child(button("create-project",this.busy?"创建中…":"创建项目",c=>this.create(c),true,!enabled)));
  }
}
