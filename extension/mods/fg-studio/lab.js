// Research desk. Keep unpublished selections and inputs with this view, never in shared.json.
import { div } from "gpui-kit";
import { h_flex, v_flex, InputState, Input, TextareaState, Textarea } from "gpui-base";
import { theme, notify, pickFiles, writeTextFile } from "herdr";
import { button, line, gap, glyph, scroll, leaf, stamp, AGENTS } from "./ui.js";
import { cloneOrchestra } from "./orchestra.js";

const tabs=[["templates","工作流","layers"],["skills","技能中心","spark"],["notes","研究笔记","book"],["evidence","证据核查","circle-check"]];
const labels=["假设","决策","实验","结论","失败","待办"];
const opinions=["待核实","支持","部分支持","相悖","无定论"];
const fields={search:"搜名称、用途或来源",url:"GitHub 技能目录或 SKILL.md 链接",preset:"给这套分工起个名字",
  findNote:"搜笔记、文件名或对话内容",title:"一句话概括，例如「去掉模块 A 后误差上升」",text:"记录观察、依据、局限或下一步",method:"配置、种子、方法或实际命令（仅记录）",
  file:"选择项目文件或输入相对路径",column:"列名",row:"数据行（从 1 开始）",expected:"预期数值"};
const row=(space=6)=>h_flex().w_full().flex_none().items_center().gap(space);
const stack=(space=8)=>v_flex().w_full().flex_none().gap(space);
const panel=()=>stack().p(13).rounded(13).border_1().border_color(theme().border);
const text=(s,color=theme().muted,size=12.5)=>div().w_full().flex_none().text_size(size).line_height("20px").text_color(color).child(String(s));
const chip=(id,title,fn,on=false,opts={})=>button("lab-"+id,title,null,fn,{on,border:!on,size:12,h:27,color:on?theme().accent:theme().muted,...opts});
const alert=title=>notify({title,timeout:2400});
const copy=value=>JSON.parse(JSON.stringify(value));
export const emptyResearch=()=>({template:"",bindings:{},versions:{},notes:[]});

export function initLab(d){
  d.labTab="templates";d.labScope="project";d.labTarget="all";d.labLimit=16;
  d.selection=emptyResearch();d.labForm={};d.labEpoch=0;
  for(const [k,placeholder] of Object.entries(fields)){
    const f=k==="text"?TextareaState.new({placeholder,rows:4}):InputState.new({placeholder});
    f.on("change",(_e,c)=>{if(k==="search"||k==="findNote")d.labLimit=16;c.notify();});
    d.labForm[k]=f;
  }
}
export function resetLab(d){
  d.labEpoch++;d.lab=null;d.labSending=false;d.labPreview=null;d.labFormOpen=false;
  d.labSource=null;d.labTarget="all";d.labRuns=null;d.labFocus="";d.labScope="project";d.labSaving=false;
  d.labArchive=false;d.labImport=false;d.labFilter="全部";d.labError="";
  for(const f of Object.values(d.labForm||{}))f.set_value("");
}
const val=(d,k)=>d.labForm[k].value().trim();
function field(d,k){
  const t=theme(),area=k==="text";
  return div().flex_1().min_w(0).px(9).py(6).border_1().border_color(t.input).rounded(9).bg(t.background)
    .child((area?Textarea.new(d.labForm[k]).h(84):Input.new(d.labForm[k]).h(21)).w_full().text_size(13).text_color(t.foreground));
}
function actions(d,c,op="list",fields={},complete=null){
  if(!d.data||d.labSending||d.pending)return;
  const epoch=++d.labEpoch, folder=d.folder, path=d.data.data, nonce=d.data.labNonce;
  d.labSending=true;d.labError="";
  c.spawn(async ctx=>{
    try{
      await writeTextFile(path+"/"+nonce+".json",JSON.stringify({action:"lab",op,...fields}),null);
      const data=await d.bridge("request",nonce,folder);
      if(d.folder!==folder||d.labEpoch!==epoch)return;
      if(data.skills)d.lab=data;
      if(complete)complete(data,ctx);
    }catch(e){if(d.labEpoch===epoch)d.labError=String(e.message||e).slice(0,350);}
    finally{if(d.labEpoch===epoch)d.labSending=false;ctx.notify();}
  });
}
export function openLab(d,c,tab="templates",target="all"){
  if(!d.data||d.pending||d.loading||d.labSending)return;
  if(d.labFormOpen&&tab!==d.labTab){
    tab=d.labTab;alert("请先保存或取消正在编辑的笔记");
  }
  d.labTab=tab;d.labTarget=target;d.labLimit=16;d.labFocus="";d.labFilter="全部";
  d.labPreview=null;d.labRuns=null;d.labImport=false;d.labSaving=false;
  d.labForm.search.set_value("");d.labForm.findNote.set_value("");
  d.go("lab",c);
  actions(d,c);
}
function roles(d){
  const result=[["all","全部角色"]];
  if(d.dispatch)return [...result,["lead","主控"],...d.dispatch.map((r,i)=>["child:"+i,(i+1)+" · "+AGENTS[r.split(":")[0]]])];
  if(d.parallel)return [...result,...d.parallel.map(k=>["agent:"+k,AGENTS[k]])];
  if(d.mode==="orchestra"&&d.orchestra)return [...result,["plan","起草"],["critic","会审"],["lead","主控"],
    ...d.orchestra.workers.map(w=>["worker:"+w.id,w.name]),["review","终审"]];
  return d.mode==="team"?[...result,["plan","方案"],["build","实施"],["review","审核"]]:result;
}
export function researchRequest(d){
  const source=d.selection;
  if(!source)return null;
  const s=emptyResearch();
  s.template=d.mode==="orchestra"?source.template:"";s.notes=[...source.notes];
  for(const [k] of roles(d)){
    const items=source.bindings[k]||[];
    if(items.length){
      s.bindings[k]=items;
      for(const item of items)s.versions[item]=source.versions[item];
    }
  }
  return s.template||s.notes.length||Object.keys(s.versions).length?s:null;
}
function ensureDraft(d){
  if(!d.detail)return;
  d.follow=false;d.job={};d.changeDetail(null,{fresh:true,folder:d.folder,source:""});
  d.mode="team";d.source="";d.selection=emptyResearch();d.publish();
}
function attachSkill(d,skill){
  const target=d.labTarget,s=d.selection;
  const keys=s.bindings[target]||[];
  if(keys.includes(skill.id)){
    s.bindings[target]=keys.filter(k=>k!==skill.id);
  }else{
    if(!skill.enabled)return alert("请先启用此技能");
    if(keys.length>=3)return alert("每个角色最多选择三个技能");
    s.bindings[target]=[...keys,skill.id];s.versions[skill.id]=skill.sha;
  }
}
function toggleNote(d,n){
  if(d.detail)ensureDraft(d);
  const s=d.selection;
  if(s.notes.includes(n.id))s.notes=s.notes.filter(k=>k!==n.id);
  else if(s.notes.length>=5)alert("每个任务最多引用五条笔记");
  else s.notes.push(n.id);
}
function applyTemplate(d,t,c){
  const items=d.lab.skills, lookup=key=>items.find(s=>s.id===key&&s.enabled);
  const keys=Object.values(t.bindings).flat();
  if(keys.some(k=>!lookup(k)))return alert("模板引用的技能已禁用或移除，请先检查技能中心");
  ensureDraft(d);
  const cfg=cloneOrchestra(t.config||d.data.orchestra);
  if(!cfg)return alert("配置尚未就绪，请重新载入项目");
  if(!t.config){
    cfg.workers=t.workers.map((w,i)=>({...w,route:cfg.workers.find(x=>x.id===w.id)?.route||
      cfg.workers[i]?.route||(w.writable?cfg.lead:cfg.plan_lead)}));
    cfg.plan_debate_rounds=t.rounds;
  }
  d.pickAgent("orchestra",c);cfg.plan_gate=true;d.orchestra=cfg;d.gate=true;
  const prior=d.selection.insertedText;
  let current=d.input.value().trim();
  // Only replace text we inserted and which is still intact. Keep user edits.
  if(prior&&(current===prior||current.endsWith("\n\n"+prior))){
    current=current.slice(0,-prior.length).trimEnd();
  }
  const append=t.text&&!current.includes(t.text)?t.text:"";
  d.selection={...emptyResearch(),notes:d.selection.notes,template:t.name,insertedText:append,bindings:copy(t.bindings),
    versions:Object.fromEntries(keys.map(key=>[key,lookup(key).sha]))};
  d.input.set_value([current,append].filter(Boolean).join("\n\n"));
  d.go("chat",c);d.input.focus();
}
export function researchStrip(d){
  const t=theme(),s=researchRequest(d);
  const count=Object.keys(s?.versions||{}).length, notes=s?.notes.length||0;
  return row(4).flex_wrap()
    .child(button("templates",s?.template||"工作流","layers",c=>openLab(d,c,"templates"),
      {size:12,h:27,color:s?.template?t.accent:t.muted,tip:"选择科研模板或保存自己的分工"}))
    .child(button("skills",count?"技能 "+count:"技能","spark",c=>openLab(d,c,"skills"),
      {size:12,h:27,color:count?t.accent:t.muted,tip:"按角色选择技能"}))
    .child(button("notes",notes?"笔记 "+notes:"项目笔记","book",c=>openLab(d,c,"notes"),
      {size:12,h:27,color:notes?t.accent:t.muted,tip:"引用已保存的研究记录"}))
    .when(!!s,e=>e.child(gap()).child(button("reset-lab","","x",()=>{d.selection=emptyResearch();},
      {tip:"清除本次技能和笔记引用，保留文字与工位",h:25})));
}

function templates(d){
  const t=theme(),custom=!d.detail&&d.mode==="orchestra"&&!!d.orchestra;
  return stack(10)
    .child(row().flex_wrap()
      .child(line("从研究问题开始",16).font_semibold()).child(gap())
      .when(custom,e=>e.child(chip("save-team","存为项目模板",()=>d.labSaving=!d.labSaving,d.labSaving))))
    .child(text("选择后会填入可编辑的任务、模型和技能，默认先确认方案。你点发送后才会调用模型。"))
    .when(custom&&d.labSaving,e=>e.child(panel()
      .child(text("保存当前分工、模型、技能和输入框正文。不会保存笔记引用和附件。"))
      .child(row().child(field(d,"preset")).child(button("save-team-ok","保存","check",c=>
        actions(d,c,"saveTemplate",{name:val(d,"preset"),config:d.orchestra,selection:researchRequest(d)||{},text:d.input.value()},
          ()=>{d.labForm.preset.set_value("");d.labSaving=false;alert("已保存项目模板");}),{strong:true,off:d.labSending})))))
    .children(d.lab.templates.map((p,i)=>{
      const writes=p.workers.filter(w=>w.writable).length;
      return panel().child(row().child(glyph(writes?"pen":"flask",17,t.accent))
        .child(line(p.name,14.5).font_semibold().flex_1())
        .when(!!p.config,x=>x.child(chip("delete-template"+i,d.labDelete===p.id?"确认删除":"删除",c=>{
          if(d.labDelete!==p.id){d.labDelete=p.id;return;}
          actions(d,c,"deleteTemplate",{id:p.id},()=>d.labDelete="");
        },false,{danger:d.labDelete===p.id})))
        .child(button("use-recipe-"+i,d.detail?"新对话使用":"使用","chevron-right",c=>applyTemplate(d,p,c),
          {h:28,size:12,border:true,off:d.labSending})))
        .child(text(p.goal,t.foreground,13))
        .child(row().flex_wrap().child(line(p.rounds+" 轮会审",11.5,t.muted))
          .child(line(writes?writes+" 个读写工位":"全程只读",11.5,writes?"#B77929":"#248A72").font_medium())
          .child(line("·  "+p.workers.map(w=>w.name).join("  /  "),11.5,t.muted).flex_1()));
    }));
}

function scopes(d){
  return row().child(line("适用范围",12,theme().muted))
    .children([["project","仅本项目"],["global","所有项目"]].map(([k,name])=>chip("scope-"+k,name,()=>d.labScope=k,d.labScope===k)));
}
function showPreview(d,c,params){
  actions(d,c,params.url?"preview":"inspect",params,r=>{d.labPreview=r.preview;d.labDelete="";});
}
function previewPane(d,g){
  const t=theme(),remote=!g.id;
  const update=(c,op)=>actions(d,c,op,{key:g.id,scope:g.scope||d.labScope,url:g.url,sha:g.sha},()=>{
    d.labPreview=null;d.labImport=false;alert(op==="remove"?"已移除导入副本":"技能库已更新");
  });
  return stack().child(row().child(button("preview-close","技能中心","chevron-left",()=>d.labPreview=null))
      .child(gap()).child(line(g.source+" · "+g.version,12,t.muted)))
    .child(line(g.name,18).font_semibold()).child(text(g.desc))
    .when(!!(g.location||g.url),x=>x.child(text((g.url||g.location)+"  ·  SHA-256 "+g.sha.slice(0,12),t.dim)))
    .when(!!g.compatibility,x=>x.child(text("依赖声明　"+g.compatibility)))
    .when(!!g.missing?.length,x=>x.child(text("本机未找到　"+g.missing.join(" / "),"#C67D26")))
    .when(!!g.tools,x=>x.child(text("工具声明　"+g.tools)))
    .when(!!g.hints?.length,x=>x.child(text(g.hints.join(" · "),"#B97922")))
    .child(text("仅将下方指南作为任务参考，不安装脚本或依赖。第三方文字可能影响模型行为，请核实来源。"))
    .when(remote,x=>x.child(scopes(d)))
    .child(row().flex_wrap()
      .when(remote,x=>x.child(button("install-skill","确认导入","check",c=>update(c,"install"),{strong:true,off:d.labSending})))
      .when(!remote&&!!g.url,x=>x.child(chip("update","预览更新",c=>{
        d.labScope=g.scope;showPreview(d,c,{url:g.url});
      })).when(g.rollback,y=>y.child(chip("rollback","切回上一版",c=>update(c,"rollback"))))
        .child(chip("remove",d.labDelete===g.id?"确认移除":"移除副本",c=>{
          if(d.labDelete===g.id)update(c,"remove");else d.labDelete=g.id;
        }))))
    .child(panel().child(text(g.body,t.foreground)));
}
function skillCards(d){
  if(d.labPreview)return previewPane(d,d.labPreview);
  const t=theme(),s=d.selection;
  const pool=d.lab.skills, q=val(d,"search").toLowerCase(), task=d.input.value().toLowerCase();
  const targets=roles(d);
  const target=targets.some(x=>x[0]===d.labTarget)?d.labTarget:"all";
  const ids=s.bindings[target]||[];
  const score=g=>(g.tags||"").split(" ").filter(k=>k&&task.includes(k)).length;
  const rows=pool.filter(g=>[g.name,g.desc,g.source,g.tags].join(" ").toLowerCase().includes(q))
    .filter(g=>d.labFilter==="已选"?ids.includes(g.id):d.labFilter==="外部"?g.source!=="赋格":true)
    .sort((a,b)=>Number(ids.includes(b.id))-Number(ids.includes(a.id))||score(b)-score(a));
  const catalogAction=(c,g,value)=>actions(d,c,"enable",{scope:d.labScope,key:g.id,value});
  return stack(10)
    .child(row().child(line("技能中心",16).font_semibold()).child(line(pool.length+" 项",12,t.dim)).child(gap())
      .child(button("lab-github","导入 GitHub","plus",()=>d.labImport=!d.labImport,{border:true,h:28})))
    .when(d.labImport,e=>e.child(panel().child(text("粘贴公开 GitHub 技能目录或 SKILL.md 地址。只获取 Markdown，预览后再确认。"))
      .child(row().child(field(d,"url")).child(button("try-url","预览","chevron-right",c=>showPreview(d,c,{url:val(d,"url")}),
        {strong:true,off:d.labSending||!val(d,"url")})))))
    .when(!d.detail,e=>e.child(row().flex_wrap().child(line("挂载到",12,t.dim))
      .children(targets.map(([key,name],i)=>chip("target"+i,name,()=>d.labTarget=key,target===key)))))
    .when(!!d.detail,e=>e.child(text("已发送的任务固定使用当时的技能版本。新建对话后可以重新挂载。")))
    .child(row().flex_wrap().child(field(d,"search"))
      .children(["全部","外部","已选"].map((name,i)=>chip("group"+i,name,()=>d.labFilter=name,d.labFilter===name))))
    .child(scopes(d))
    .child(text("范围控制技能是否可用，挂载只影响本次任务。每个角色最多 3 项。"))
    .when(!rows.length,e=>e.child(text("暂无匹配技能，换个关键词或切换筛选条件。")))
    .children(rows.slice(0,d.labLimit).map((g,i)=>{
      const on=ids.includes(g.id), changed=on&&s.versions[g.id]!==g.sha;
      const global=d.labScope==="global", projectOnly=g.id.startsWith("project:");
      const available=global?g.globalEnabled:g.enabled;
      const disabled=!g.enabled&&!on;
      return panel().child(row().child(line(g.name,14).font_semibold().flex_1())
        .when(score(g)>0,e=>e.child(line("匹配任务",11,t.accent)))
        .child(line(g.source,11.5,t.dim))
        .when(!d.detail,e=>e.child(chip("attach"+i,on?"移除":"挂载",()=>{d.labTarget=target;attachSkill(d,g);},on,{off:disabled}))))
        .child(text(g.desc.slice(0,164)+(g.desc.length>164?"…":"")))
        .when(changed,e=>e.child(text("版本已变化，请先移除，再核对并挂载。","#C67D26")))
        .child(row().flex_wrap().child(button("view-guide"+i,"详情","book",c=>showPreview(d,c,{key:g.id}),{h:25,size:12}))
          .child(line(g.version.slice(0,16),11,t.dim)).child(gap())
          .when(g.override&&d.labScope==="project",z=>z.child(chip("inherit"+i,"跟随全局",c=>catalogAction(c,g,null))))
          .when(global&&g.override&&!projectOnly,x=>x.child(line("本项目已"+(g.enabled?"启用":"停用"),11,t.dim)))
          .when(global&&projectOnly,x=>x.child(line("仅本项目可用",11,t.dim)))
          .when(!global||!projectOnly,x=>x.child(chip("disable"+i,available?"停用":"启用",c=>catalogAction(c,g,!available),false,{off:d.labSending}))));
    }))
    .when(rows.length>d.labLimit,x=>x.child(button("more-skills","显示更多","chevron-down",()=>d.labLimit+=16)));
}

function beginNote(d,source=null){
  for(const k of ["title","text","method","file","column","row","expected"])d.labForm[k].set_value("");
  d.labKind=d.labTab==="evidence"?"结论":"实验";d.labOpinion="待核实";d.labSource=source;
  if(source){
    d.labForm.title.set_value(source.title.slice(0,100));
    d.labForm.text.set_value(source.text.slice(0,1400));
  }
  d.labFormOpen=true;
}
function chooseFile(d,c){
  const folder=d.folder, input=d.labForm.file;
  c.spawn(async ctx=>{
    try{
      const result=await pickFiles({prompt:"关联本项目的结果文件",multiple:false});
      if(folder===d.folder&&result?.length){
        const f=Array.isArray(result)?result[0]:result;
        input.set_value(f.startsWith(folder+"/")?f.slice(folder.length+1):f);
      }
    }catch(e){d.labError=String(e.message||e);}
    ctx.notify();
  });
}
function saveNote(d,c){
  const note={kind:d.labKind,support:d.labOpinion,run:d.labSource?.id||"",token:d.labSource?.token};
  for(const k of ["title","text","method","file","column","row","expected"])note[k]=val(d,k);
  actions(d,c,"note",note,r=>{
    d.labFormOpen=false;d.labSource=null;d.labRuns=null;d.labArchive=false;
    d.labForm.findNote.set_value("");d.labFocus=r.active;
    if(!note.file)d.labTab="notes";
    alert("已保存到本项目");
  });
}
function editor(d){
  const t=theme();
  return stack(10)
    .child(row().child(line("新增研究记录",16).font_semibold()).child(gap())
      .child(button("cancel-note","取消",null,()=>d.labFormOpen=false,{off:d.labSending})))
    .child(row().flex_wrap().children(labels.map((k,i)=>chip("kind"+i,k,()=>d.labKind=k,d.labKind===k))))
    .when(!!d.labSource,x=>x.child(row().child(line("引用对话 · "+d.labSource.title,12,t.muted).flex_1())
      .child(button("unpin-source","","x",()=>d.labSource=null,{tip:"解除对话关联"}))))
    .child(row().child(field(d,"title")))
    .child(row().child(field(d,"text")))
    .child(row().child(field(d,"method")))
    .child(line("个人判断",12,t.muted).font_medium())
    .child(row().flex_wrap().children(opinions.map((k,i)=>chip("opinion"+i,k,()=>d.labOpinion=k,d.labOpinion===k))))
    .child(line("关联证据　·　可选",12,t.muted).font_medium())
    .child(row().child(field(d,"file")).child(button("choose-proof","选文件","clip",c=>chooseFile(d,c),{border:true})))
    .child(text("项目内普通文件，最大 12 MiB。CSV 可以再填以下三项，按表头和数据行精确比对单个数值。"))
    .child(row().child(field(d,"column")).child(field(d,"row")).child(field(d,"expected")))
    .child(row().child(line("保存在本机，主动引用后才随任务发送。",11.5,t.dim).flex_1()).child(button("save-note","保存记录","check",
      c=>saveNote(d,c),{strong:true,off:d.labSending||!val(d,"title")||!val(d,"text")})));
}
function card(d,n,i){
  const t=theme(),open=n.id===d.labFocus, selected=d.selection.notes.includes(n.id);
  const status=n.status, bad=n.changed||n.sourceChanged||status==="数值不符";
  const ink=bad?"#C57826":status==="数值一致"?"#24916F":t.muted;
  return panel()
    .child(row().child(line(n.kind,12,t.accent).font_medium())
      .child(line(n.title,14).font_semibold().flex_1().tooltip(n.title))
      .child(line(stamp(n.at),11,t.dim)))
    .child(row().flex_wrap().child(line("个人判断 · "+n.support,12,t.muted))
      .child(line("本地核对 · "+status,12,ink).font_medium())
      .when(n.sourceChanged,x=>x.child(line("原对话有变化",11.5,ink))))
    .when(!!n.file,e=>e.child(line(n.file+(n.column?"  ·  "+n.column+" 第 "+n.row+" 行  ·  预期 "+n.expected+"  /  实际 "+(n.actual||"—"):""),12,ink).tooltip(n.file)))
    .when(open,e=>e.child(text(n.text,t.foreground,13))
      .when(!!n.method,x=>x.child(text("方法与配置　"+n.method)))
      .when(!!n.sha,x=>x.child(line("存档指纹  "+n.sha.slice(0,16)+(n.changed&&n.current?"   当前  "+n.current.slice(0,16):""),11,t.dim))))
    .when(!open,e=>e.child(line(n.text,12.5,t.muted)))
    .child(row(3).flex_wrap()
      .child(button("read-note"+i,open?"收起":"展开",open?"chevron-down":"chevron-right",()=>d.labFocus=open?"":n.id,{size:12,h:26}))
      .when(!!n.run&&!n.sourceMissing,x=>x.child(button("open-source"+i,"原对话","comment",c=>d.open(n.run,c),{size:12,h:26})))
      .when(open,x=>x.child(button("archive-note"+i,n.archived?"恢复":"归档",null,c=>
        actions(d,c,n.archived?"restore":"archive",{id:n.id},()=>{d.selection.notes=d.selection.notes.filter(k=>k!==n.id);d.labFocus="";}),{size:12,h:26})))
      .child(gap())
      .when(!n.archived,x=>x.child(chip("cite"+i,selected?"取消引用":d.detail?"新对话引用":"引用",()=>toggleNote(d,n),selected,
        {off:!selected&&(n.changed||n.sourceChanged)}))));
}
function notebook(d,evidence){
  if(d.labFormOpen)return editor(d);
  const t=theme(),q=val(d,"findNote").toLowerCase();
  const last=d.detail?.messages?.slice().reverse().find(m=>m.role!=="user"&&m.text);
  const all=d.lab.notes.filter(n=>!!n.archived===!!d.labArchive&&(!evidence||!!n.file));
  const rows=all.filter(n=>[n.title,n.text,n.kind,n.support,n.status,n.method,n.file,n.column].join(" ").toLowerCase().includes(q));
  const issues=all.filter(n=>n.changed||n.sourceChanged||n.status==="数值不符").length;
  return stack(10)
    .child(row().flex_wrap()
      .child(line(evidence?"证据核查":"项目研究笔记",16).font_semibold())
      .child(line(all.length+" 条",12,t.dim)).child(gap())
      .when(!evidence&&!!last,e=>e.child(chip("from-current","摘录当前对话",()=>beginNote(d,{
        id:d.detail.id,token:d.detail.token,title:d.detail.messages[0]?.text||"对话摘录",text:last.text
      }))))
      .child(chip("archive",d.labArchive?"返回记录":"已归档",()=>{d.labArchive=!d.labArchive;d.labRuns=null;},d.labArchive))
      .child(button("new-note","新增","plus",()=>beginNote(d),{strong:true,h:28})))
    .child(text(evidence?"核查文件指纹和 CSV 单元格，不判定研究结论。点击右上方刷新重新读取。":"按项目检索笔记和历史对话。新建记录时可以保留对话来源。"))
    .when(evidence,e=>e.child(panel().child(row().flex_wrap()
      .child(line(all.filter(n=>n.status==="数值一致").length+" 项数值一致",13,"#24916F"))
      .child(gap()).child(line(issues+" 项需复核",13,issues?"#C57826":t.muted))
      .child(gap()).child(line(all.filter(n=>n.status==="仅关联文件").length+" 项仅关联文件",13,t.muted)))))
    .child(row().child(field(d,"findNote"))
      .when(!evidence,e=>e.child(button("lookup-runs",d.labRuns?"返回笔记":"搜对话","search",c=>{
        if(d.labRuns){d.labRuns=null;return;}
        actions(d,c,"runs",{query:val(d,"findNote")},r=>d.labRuns=r.runs);
      },{border:true,h:30,off:d.labSending}))))
    .when(!evidence&&!!d.labRuns,e=>e
      .child(text(d.labRuns.length?"最近匹配的对话摘录，保存前请核对原文。":"没有匹配的对话。"))
      .children(d.labRuns.map((r,i)=>panel()
        .child(line(r.title,14).font_semibold()).child(text(r.text.slice(0,220)))
        .child(row().child(button("jump"+i,"原对话","comment",c=>d.open(r.id,c))).child(gap())
          .child(chip("save-excerpt"+i,"整理为笔记",()=>beginNote(d,r)))))))
    .when(evidence||!d.labRuns,e=>e
      .when(!rows.length,x=>x.child(panel().child(text(q?"没有匹配记录。":evidence?"暂无证据文件。点击「新增」关联实验输出或核对 CSV 数值。":"从「搜对话」摘录关键结论，或新建一条假设、实验或失败记录。"))))
      .children(rows.slice(0,d.labLimit).map((n,i)=>card(d,n,i)))
      .when(rows.length>d.labLimit,x=>x.child(button("more-notes","显示更多","chevron-down",()=>d.labLimit+=16))));
}
export function lab(d){
  const t=theme(),s=researchRequest(d),small=d.w<540;
  return v_flex().flex_1().min_h(0).px(small?12:24).pb(12).items_center()
    .child(stack(9).max_w(760).pt(7).pb(11)
      .child(row().child(line("研究工作台",20).font_semibold()).child(line("2.0",11,t.accent).font_medium())
        .child(gap()).child(line(leaf(d.folder),12,t.dim).max_w(small?90:220))
        .child(button("refresh-desk","刷新",null,c=>{d.labPreview=null;actions(d,c);},{tip:"刷新技能与证据状态",off:d.labSending})))
      .child(row(4).flex_wrap().children(tabs.map(([k,title,icon])=>button("lab-tab-"+k,title,small?null:icon,c=>{
        if(k!==d.labTab&&d.labFormOpen)return alert("请先保存或取消正在编辑的笔记");
        openLab(d,c,k);
      },{on:d.labTab===k,color:d.labTab===k?t.accent:t.muted,h:30,size:small?12:13,off:d.labSending})))))
    .when(!!d.labError,e=>e.child(text(d.labError,"#CB702A").max_w(760).pb(6)))
    .when(!d.lab,e=>e.child(line(d.labSending?"正在读取项目资料…":"读取失败，请刷新重试",13,t.muted)).child(gap()))
    .when(!!d.lab,e=>e.child(scroll("research-"+d.labTab+"-"+(d.labPreview?"preview":d.labFormOpen?"editor":"index"))
      .w_full().max_w(760).child(d.labTab==="templates"?templates(d):d.labTab==="skills"?skillCards(d):notebook(d,d.labTab==="evidence"))))
    .child(row().max_w(760).pt(9)
      .child(line(d.labSending?"正在更新…":d.detail?"当前任务的技能已固定":Object.keys(s?.versions||{}).length+" 个技能  ·  "+(s?.notes.length||0)+" 条笔记",12,t.muted).flex_1())
      .when(d.detail&&!d.labFormOpen,e=>e.child(button("empty-draft","新建草稿","square-pen",()=>ensureDraft(d),{border:true,h:28})))
      .child(button("desk-back","回到对话","chevron-right",c=>d.go("chat",c),{strong:true,h:29})));
}
