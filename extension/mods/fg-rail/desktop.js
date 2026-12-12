// Modified for FUGUE Desktop 1.5.0 · Herdr Chinese layout and desktop integration.
import { openOverlay, focused, home, layout, notify, panes, pickFolder, run, setShared, shared, spaces } from "herdr";

function reveal() {
  const side = layout()?.children?.find(n => n.id === "sidebar");
  if (side?.hidden) {
    run("layout.show", { id:"sidebar" });
    run("layout.hide", { id:"sheet-left-margin" });
  }
  if (side && side.size?.px < 160) run("layout.resize", { id:"sidebar", px:246 });
  setShared("fg.sidebar.page", "desktop");
}

const leaf = folder => folder.split("/").filter(Boolean).pop();
export function desktop(command, cx) {
  if(command==="desk-add"){openOverlay({mod:"fg-new-menu",kind:"dialog",width:460,height:330,props:{project:true}});return;}
  if (command==="desk-select") {
    const id=shared("fg-studio.targetSpace");
    const next=spaces().find(s=>s.id===id);
    if (!next || next.machine) return;
    run("space.select",{id});
    cx.spawn(async c=>{
      for(let i=0;i<25;i++){
        await c.sleep(60);
        if(spaces().find(s=>s.active)?.id===id){desktop("desk",c);return;}
      }
    });
    return;
  }
  const visit=command==="desk-visit"?shared("fg-studio.visit"):null;
  if(command==="desk-visit"){
    setShared("fg-studio.visit",null);
    if(!visit?.folder)return;
  }
  const space = spaces().find(s => s.active);
  const f = focused();
  const local = !space?.machine;
  const tabs = local ? panes().filter(p => p.mod === "fg-studio" && space?.tabs.some(t => t.id === p.tab)) : [];
  const nav = id => shared("fg-studio.nav."+id);
  const active = tabs.find(p => p.tab === f?.tab);
  const opened = tabs.find(p=>p.tab===visit?.tab) || active || tabs[0];
  if (command === "desk" && opened) {
    reveal();
    if (!active) run("tab.select", { id:opened.tab });
    return;
  }
  const existing = local && (nav(opened?.tab)?.folder || f?.cwd || space?.folder);
  const preset = command.slice(5);
  const source = ["codex","agy","gemini","claude"].includes(preset) ? preset : "";
  cx.spawn(async c => {
    try {
      const worktree = command==="desk-worktree" && shared("fg-studio.worktree");
      const newSpace = !local || command === "desk-space" || !!worktree;
      let folder = visit?.folder || worktree || existing;
      if (!visit && !worktree && (!folder || folder === home() || folder === "/" || newSpace || command === "desk-folder"))
        folder = await pickFolder({ prompt:"打开项目" });
      if (!folder) return;
      reveal();
      if(opened&&!newSpace){
        if(opened.tab!==f?.tab){
          run("tab.select",{id:opened.tab});
          for(let i=0;i<30&&focused()?.tab!==opened.tab;i++)await c.sleep(45);
        }
        if(focused()?.tab!==opened.tab)throw Error("工作台暂不可用，请再试一次。");
        const previous=(shared("fg-studio.projects")||[]).find(p=>p.folder===folder);
        const dest=visit||{folder,source,id:command==="desk-folder"?previous?.selected||"":""};
        setShared("fg-studio.destination",{...dest,tab:opened.tab});
        run("fg-studio.navigate");
        return;
      }
      let target = space;
      if (newSpace) {
        const known = new Set(spaces().map(s => s.id));
        run("space.new", { machine:"", folder, name:leaf(folder) });
        for (let n=0; n<50; n++) {
          await c.sleep(80);
          target = spaces().find(s => !s.machine && !known.has(s.id) && s.folder === folder);
          if (target) break;
        }
        if (!target) throw Error("未找到新工作空间，请在新空间中打开赋格。");
      }
      run("tab.new", { space:target?.id, mod:"fg-studio", name:"赋格",
        props:{ folder, source, fresh:!!visit||command==="desk-new"||!!source, selected:visit?.id||"", uid:Date.now().toString(36) } });
    } catch (e) { notify({ title:"未能打开项目", body:String(e), level:"error" }); }
  });
}
