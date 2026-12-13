import { div, image, svg } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { appHome, checking, closeOverlay, exec, panes, props, shared, theme } from "herdr";

const labels = {
  checking:"正在检查更新…", current:"已是最新版本", available:"发现新版本",
  installing:"正在下载并校验更新…", updated:"更新完成", error:"更新未完成"
};
const text = (s, size, color) => div().min_w(0).text_size(size).text_color(color).child(s);
const close = () => closeOverlay(props().overlay);

function blocker() {
  const tabs = panes().filter(p=>p.mod==="fg-studio").map(p=>shared("fg-studio.nav."+p.tab));
  if(tabs.some(t=>t?.busy))return "有任务正在运行，请等任务完成后再更新。";
  if(tabs.some(t=>t?.unsent))return "工作台中有未发送的内容，请先保存并清空草稿。";
  return "";
}

export class UpdateDialog {
  constructor(cx) {
    this.data = {};
    if(!checking())this.request(cx,false);
  }
  request(cx, install) {
    if(this.busy || install && (this.data.state!=="available" || blocker()))return;
    this.busy = true;
    const args = install ? ["apply",this.data.latest] : ["check"];
    this.data = {...this.data, state:install?"installing":"checking",error:"",message:""};
    cx.notify();
    cx.spawn(async c=>{
      try {
        const res = await exec(appHome()+"/data/fg-studio/engine/flow", ["update-helper",...args],
          {timeout:install?300000:30000});
        const data = JSON.parse(res.stdout);
        if(!["current","available","updated","error"].includes(data.state) ||
          data.state==="available" && !/^[a-f0-9]{40}$/.test(data.latest))throw Error();
        this.data = {...this.data,...data};
      } catch {
        this.data = {...this.data,state:"error",error:"无法读取更新结果，请重新检查版本。"};
      } finally {
        this.busy=false;
        c.notify();
      }
    });
  }
  render() {
    const t=theme(), {state,current,latest,error,message}=this.data;
    const available=state==="available", blocked=available?blocker():"";
    const note=error||blocked||(available?"请先保存草稿。更新前会自动备份，保留对话和设置。":
      state==="updated"?"已备份上一版。若界面未刷新，请重新打开 Herdr。":
      state==="installing"?"正在合并本地改动，请保持工作台打开。":
      "跟踪 GitHub 上的 main 分支。仅在打开此窗口或重新检查时联网。");
    const row=(label,value,highlight)=>h_flex().items_center().gap(12).h(30)
      .child(text(label,12,t.muted).flex_1())
      .child(text(value?.slice(0,8)||"—",13,highlight?t.accent:t.foreground).font_medium().tooltip(value||label));
    const button=(id,title,fn,primary,disabled)=>h_flex().id(id).h(32).px(14).rounded(8).items_center()
      .text_size(13).bg(primary?t.solid:t.hover).text_color(primary?t.solid_foreground:t.foreground)
      .when(!!disabled,e=>e.opacity(.45))
      .when(!disabled,e=>e.cursor_pointer().hover(s=>s.opacity(.82)).on_click((_e,c)=>fn(c))).child(title);
    return v_flex().w_full().p(20).gap(12).bg(t.popover)
      .child(h_flex().items_center().gap(10)
        .child(image("mods/fg-studio/brand.svg").size(30).flex_none())
        .child(v_flex().gap(2)
          .child(text("赋格 · 版本更新",17,t.foreground).font_semibold())
          .child(text("Haaarleyyy/herdr-fugue  ·  main",11.5,t.muted))))
      .child(v_flex().py(4).px(12).rounded(10).border_1().border_color(t.border)
        .child(row("本机提交",current,false))
        .child(div().h(1).bg(t.border))
        .child(row("远端提交",state==="checking"||state==="error"?"":latest,available)))
      .child(v_flex().gap(4)
        .child(h_flex().items_center().gap(6)
          .when(!!this.busy,e=>e.child(svg("mods/workspace-chrome/spinner.svg").size(14).text_color(t.muted).spin(950)))
          .child(text(labels[state]||labels.checking,13,error?t.ansi1:available?t.accent:t.foreground).font_semibold()))
        .child(text(note,12,t.muted).line_height("18px").tooltip(message||note)))
      .child(h_flex().justify_end().gap(8)
        .child(button("update-close","关闭",close,false,state==="installing"))
        .child(button("update-action",this.busy?state==="installing"?"更新中…":"检查中…":available?"一键更新":"重新检查",
          c=>this.request(c,available),true,this.busy||blocked)));
  }
}
