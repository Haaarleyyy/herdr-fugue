import { shared, setShared, focused, notify } from "herdr";
import { leaf } from "./ui.js";
import { cloneOrchestra } from "./orchestra.js";

const KEY="fg-studio.projects";
export const projects=()=>shared(KEY)||[];
export const draftId=()=>"draft-"+Date.now().toString(36)+"-"+Math.random().toString(36).slice(2,7);
export const draftKey=(folder,id)=>JSON.stringify([folder,id]);
// Follow-up rounds have distinct worker IDs. Keep a linear conversation in
// one row while retaining each round in the project's full history. Real
// branches remain separate, and malformed ancestry never hides all rows.
export function threads(records=[],selected=""){
  const byID=new Map(records.map(i=>[i.id,i]));
  const children=new Map();
  for(const i of records){
    if(i.parent&&byID.has(i.parent))children.set(i.parent,(children.get(i.parent)||0)+1);
  }
  const hidden=new Set(), items=[];
  let highlighted=selected;
  for(const i of records){
    if(children.get(i.id)===1)continue;
    let first=i;
    while(first.parent&&children.get(first.parent)===1&&!hidden.has(first.parent)){
      hidden.add(first.parent);
      if(first.parent===selected)highlighted=i.id;
      first=byID.get(first.parent);
    }
    items.push({id:i.id,title:first.title.slice(0,72),stage:i.stage,at:i.at,agent:i.agent||"",batch:i.batch||""});
  }
  for(const i of records)if(children.get(i.id)===1&&!hidden.has(i.id))
    items.push({id:i.id,title:i.title.slice(0,72),stage:i.stage,at:i.at,agent:i.agent||"",batch:i.batch||""});
  return {items,highlighted};
}

// Only a successful load registers a folder. Use the canonical path from the
// engine. Tab props are just the starting location, never a project identity.
export function workload(data) {
  const list=(data.jobs||[]).filter(j=>j.busy);
  const runs=list.map(j=>({id:j.run,queued:!!j.queued})).filter(r=>r.id);
  return {busy:list.length>0,run:list[0]?.run||"",key:list.map(j=>j.key).join("."),runs};
}
function index(folder,items,job,selected,background=false) {
  const list=projects(), pos=list.findIndex(p=>p.folder===folder), prev=list[pos];
  if(background&&(!prev||prev.key!==job.previousKey))return;
  const row={folder,items,runs:job.runs||[],busy:!!job.busy,run:job.run||"",key:job.key||"",
    selected:selected||(items.some(i=>i.id===prev?.selected)?prev.selected:"")};
  if(prev&&JSON.stringify(prev)===JSON.stringify(row))return;
  const next=[...list];
  if(pos<0)next.unshift(row);else next[pos]=row;
  setShared(KEY,next);
}
// Only publish a boolean. Hot reloading the mod would discard in-memory drafts.
export function unsent(d) {
  return !!(d.input.value() || d.files.length || d.answer?.value() || d.childInput?.value() ||
    d.orchNudgeInput?.value() || d.timerForm && d.page==="timers" ||
    Object.values(d.drafts).some(x=>x.text || x.files?.length) ||
    Object.values(d.childDrafts||{}).some(Boolean) || Object.values(d.answers||{}).some(x=>x.text));
}
export function publish(d) {
  if(!d.tab||!d.data||!d.folder)return;
  const selected=d.detail?.id||"";
  const {items,highlighted}=threads(d.data.items,selected);
  const all=workload(d.data);
  index(d.folder,items,all,highlighted);
  // Unsent text, attachments and form answers never enter persisted shared state.
  const drafts=Object.values(d.drafts).filter(x=>x.blank&&x.id!==d.blank)
    .map(x=>({id:x.id,folder:x.folder,agent:x.dispatch?"dispatch":x.parallel?"parallel":x.mode==="orchestra"?"orchestra":x.mode==="team"?"team":x.route?.split(":")[0]}));
  if(!selected&&d.blank&&!d.follow&&d.hideBlank!==d.blank)drafts.unshift({id:d.blank,folder:d.folder,agent:d.dispatch?"dispatch":d.parallel?"parallel":d.mode==="orchestra"?"orchestra":d.mode==="team"?"team":d.route?.split(":")[0]});
  const entry={folder:d.folder,uid:d.uid,page:d.page,selected,highlighted,unsent:unsent(d),busy:all.busy,run:all.run,runs:all.runs,
    items:items.slice(0,18),drafts,blank:!d.follow?d.blank:"",source:d.source};
  const key="fg-studio.nav."+d.tab;
  if(JSON.stringify(shared(key))!==JSON.stringify(entry))setShared(key,entry);
}
export function stash(d) {
  const id=d.detail?.id||d.blank;
  if(!d.folder||!id)return;
  const key=draftKey(d.folder,id);
  if(!d.input.value()&&!d.files.length&&!d.dispatch&&!(d.mode==="orchestra"&&!d.detail)){delete d.drafts[key];return;}
  d.drafts[key]={id,folder:d.folder,blank:!d.detail,text:d.input.value(),files:[...d.files],
    mode:d.mode,route:d.route,routes:{...d.routes},orchestra:cloneOrchestra(d.orchestra),gate:d.gate,source:d.source,token:d.detail?.token,
    dispatch:d.dispatch?[...d.dispatch]:null,dispatchRounds:d.dispatchRounds||1,parallel:d.parallel?[...d.parallel]:null,refs:[...(d.refs||[])],agents:{...d.agents}};
}

export function restore(d, detail, target) {
  const dest=target?.folder||d.folder;
  const switchFolder=dest!==d.folder;
  const blank=detail?"":target?.draft||((target?.fresh||switchFolder||d.detail||!d.blank)?draftId():d.blank);
  const changed=switchFolder||blank!==d.blank||detail?.id!==d.detail?.id;
  const answerKey=(folder,v)=>v?.question?.id?draftKey(folder,v.question.id):
      v?.stage==="paused"?draftKey(folder,v.id):"";
  const before=answerKey(d.folder,d.detail), after=answerKey(dest,detail);
  if(before!==after) {
    if(before&&changed)d.answers[before]={text:d.answer.value(),index:d.answerIndex};
    else if(before)delete d.answers[before];
    const saved=d.answers[after];
    d.answer.set_value(saved?.text||"");d.answerIndex=saved?.index??-1;
    d.ending=false;
  }
  if(changed) {
    stash(d);
    d.traceKey=null;d.tracePosition=null;
    d.folder=dest;d.detail=detail;d.blank=blank;
    const key=draftKey(dest,detail?.id||blank);
    const draft=d.drafts[key];
    delete d.drafts[key];
    d.source=draft?.source??detail?.route?.split(":")[0]??target?.source??(switchFolder?"":d.source);
    d.agents={};d.dispatch=null;d.dispatchRounds=1;d.childKey="";d.parallel=null;d.refs=[];d.stopping=false;
    d.input.set_value(draft?.text||"");d.files=draft?.files||[];
    d.mode=detail?.mode||(d.source?"ask":"team");
    d.extras=false;d.cancelling=false;
    d.resetConfig();
    if(draft&&draft.token===detail?.token){
      d.dispatch=draft.dispatch||null;d.dispatchRounds=draft.dispatchRounds||1;d.parallel=draft.parallel;d.refs=draft.refs||[];d.agents=draft.agents||{};
      d.mode=draft.mode;d.route=draft.route;d.routes=draft.routes;d.orchestra=cloneOrchestra(draft.orchestra)||d.orchestra;d.gate=draft.gate;
    }
    if(switchFolder){d.search.set_value("");d.hfilter="all";d.stopping=false;}
  } else d.detail=detail;
  return changed;
}

// Jobs run outside the view. Keep background rows up to date even after
// their project is no longer displayed. Never load a background conversation
// into the foreground view or change its composer.
export function background(d,c) {
  if(!d.tab||d.scanning||d.pending||d.loading||d.tab!==focused()?.tab)return;
  const tasks=projects().filter(p=>p.busy&&p.folder!==d.folder);
  if(!tasks.length)return;
  d.scanning=true;
  c.spawn(async ctx=>{
    try{
      for(const item of tasks){
        try{
          const info=await d.bridge("sync","",item.folder);
          if(d.folder===item.folder||info.folder!==item.folder||d.tab!==focused()?.tab)continue;
          if(!projects().some(p=>p.folder===item.folder&&p.key===item.key&&p.busy))continue;
          const status=workload(info);
          index(item.folder,threads(info.items).items,{...status,previousKey:item.key},item.selected,true);
          if(!status.busy)notify({title:leaf(item.folder),body:info.job.waiting?"有问题待回答":info.job.error?"任务已暂停":"对话有新进展"});
        }catch{}
      }
    }finally{d.scanning=false;ctx.notify();}
  });
}


// Also consume in poll: commands can arrive while a different pane is focused.
// Revision stamps prevent a saved event from being replayed on the next launch.
export function binChanged(d,c) {
  if(d.pending||d.loading||!d.tab||!d.data)return;
  const change=shared("fg-studio.binChange");
  if(!change||change.stamp===d.binStamp)return;
  d.binStamp=change.stamp;
  const {folder,ids,draft,owner}=change;
  if(draft){
    if(owner!==d.tab)return;
    for(const id of ids)delete d.drafts[draftKey(folder,id)];
    if(folder!==d.folder||!ids.includes(d.blank)||d.follow){d.publish();c.notify();return;}
    d.input.set_value("");d.files=[];
  } else if(folder!==d.folder)return;
  const current=ids.includes(d.detail?.id);
  if(!draft&&!change.restored){
    d.data.items=d.data.items.filter(row=>!ids.includes(row.id));
  }
  if(draft||current&&!change.restored){
    // Keep a saved conversation's unsent reply in memory for undo. A discarded
    // new draft, by contrast, must not be re-stashed or shown as a new row.
    d.epoch++;d.follow=false;d.error="";d.pendingText=null;
    d.changeDetail(null,{fresh:true});
    d.hideBlank=d.blank;
    d.publish();c.notify();
  }
  if(!draft)d.load(d.detail?.id||"",c);
}
