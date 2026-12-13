// Run the desk's choice and send callbacks without Herdr, accounts or disk writes.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const buttons = new Map();
const renderedText = [], tooltips = new Map();
function element() {
  let id;
  return new Proxy({}, {get(_, key, el) {
    if (key === "when") return (yes, fn) => yes ? fn(el) : el;
    if (key === "id") return name => {id = name; return el;};
    if (key === "child") return value => {if (typeof value==="string") renderedText.push(value); return el;};
    if (key === "tooltip") return value => {tooltips.set(id,value); return el;};
    if (key === "on_click") return fn => {buttons.set(id, fn); return el;};
    return () => el;
  }});
}
let pending, request;
const cx = {notify(){}, stop_propagation(){}, spawn(fn){pending = fn(cx);}};
const ctx = vm.createContext({
  View:class {}, appHome:()=>"", theme:()=>({}), div:element, svg:element,
  image:element, h_flex:element, v_flex:element, Input:{new:element}, Textarea:{new:element},
  TextView:{markdown:element}, activityPanel:element,
  writeTextFile:async (_, body)=>{request = JSON.parse(body);}
});
const modules = ["ui","orchestra","question","workspace","dispatch","pages","main","chat"].map(name =>
  readFileSync(new URL("../extension/mods/fg-studio/"+name+".js", import.meta.url), "utf8")
    .replace(/^import .*$/gm,"").replace(/^export (default )?/gm,""));
modules[1] = "Object.assign(this, (()=>{" + modules[1] + "\nreturn {cloneOrchestra,orchestraRoster,orchestraBoard}})());";
modules[7] = "Object.assign(this, (()=>{" + modules[7] + "\nreturn {composer,message}})());";
vm.runInContext(modules.join("\n") + "\nthis.Studio=Studio",ctx);
const agents = ["codex","agy","claude","gemini"];
function studio(installed) {
  const health = agents.map(cmd=>({cmd,ok:installed.includes(cmd)}));
  const models = agents.map(backend=>{
    const route=backend+":custom";
    return {backend,route,title:"Custom",choices:[{route,effort:""}]};
  });
  const d = Object.assign(new ctx.Studio(), {
    mode:"team", page:"chat", route:"codex:default", job:{}, agents:{}, files:[],
    input:{value:()=>"Check project",set_value(){}}, w:720,
    data:{models,health,presets:[],core:true}, bridge:async ()=>({run:"test"})
  });
  d.pickAgent("dispatch",cx);
  return d;
}
function draw(d) {
  buttons.clear();
  if (d.page==="models") ctx.models(d);
  else if (d.detail) ctx.orchestraBoard(d,element,element);
  else if (d.mode==="orchestra") ctx.orchestraRoster(d);
  else ctx.roster(d);
}
function click(d,id) {
  draw(d);
  assert(buttons.has("fg-"+id),id);
  buttons.get("fg-"+id)({},cx);
}

for (const lead of agents) {
  const d=studio(agents);
  assert.equal(d.route,"codex:default");
  click(d,"child-model0");
  draw(d);
  assert(!buttons.has("fg-filter-codex"));
  click(d,"mdl0");
  click(d,"select");
  click(d,"lead-model");
  click(d,"filter-"+lead);
  click(d,"mdl0");
  click(d,"select");
  click(d,"lead-"+(lead==="codex"?"agy":"codex"));
  click(d,"lead-"+lead);
  assert.equal(d.route,lead+":custom");
  assert.equal(d.dispatch.join(","),"agy:custom");
  click(d,"dispatch-round-3");
  request=null;
  d.request("start",cx);
  await pending;
  assert(!d.error,d.error);
  assert.equal(request.route,lead+":custom");
  assert.deepEqual(request.delegates,["agy:custom"]);
  assert.equal(request.mode,"ask");
  assert.equal(request.rounds,3);
}
const d=studio(["claude"]);
draw(d);
assert(!buttons.has("fg-lead-codex"));
assert.equal(d.route,"claude:default");
assert.equal(d.dispatch[0],"claude:default");
assert.equal(d.missing().length,0);
console.log("Verified four lead selections, independent child models and single-client dispatch.");

// Exercise the same model picker, request builder and pending-approval buttons used on the desktop.
const band=studio(["claude"]);
const route="claude:default";
band.data.orchestra={
  plan_lead:route,plan_critics:[route],plan_debate_rounds:2,lead:route,
  workers:[{id:"backend",name:"Implementation",route,writable:true}],
  review:route,fallback:route,plan_gate:true
};
band.orchOpen={};
band.pickAgent("orchestra",cx);
assert.equal(band.dispatch,null);
click(band,"orch-add-critic");
click(band,"orch-tpl-research");
click(band,"orch-dr-3");
assert.equal(band.missing().length,0);
click(band,"orch-w-0");
click(band,"mdl0");
click(band,"select");
assert.equal(band.orchestra.workers[0].route,"claude:custom");
band.pickAgent("claude",cx);
assert.equal(band.mode,"ask");
band.pickAgent("orchestra",cx);
band.request("start",cx);
await pending;
assert(!band.error,band.error);
assert.equal(request.mode,"orchestra");
assert.equal(request.gate,true);
assert.equal(request.config.plan_debate_rounds,3);
assert.equal(request.config.workers[1].writable,false);
assert.equal(request.delegates,undefined);
band.detail={id:"example",mode:"orchestra",stage:"input",token:"revision",
  orchestra:{config:band.orchestra,board:{outline:"test",workers:band.orchestra.workers}},
  question:{id:"question",role:"execute",worker_id:"backend",kind:"confirm_action",route,question:"Confirm?"}};
band.job={};
band.h=650;
draw(band);
assert(!buttons.has("fg-ow-retry-0"));
assert(!buttons.has("fg-ow-nudge-0"));
assert(buttons.has("fg-deny"));
click(band,"allow");
await pending;
assert.equal(request.action,"allow_once");
assert.equal(request.questionId,"question");
assert.equal(request.token,"revision");

// Verify Codex max / ultra / persistent reasoning effort buttons in Orchestra model selector.
const effBand=studio(["codex"]);
effBand.data.models=[{
  backend:"codex",
  route:"codex:gpt-6.3-astra",
  title:"Codex · GPT-6.3 Astra",
  choices:["","low","medium","high","xhigh","max","ultra","persistent"].map(effort=>({
    effort,
    route:effort?"codex:gpt-6.3-astra@"+effort:"codex:gpt-6.3-astra"
  }))
}];
effBand.data.orchestra={
  plan_lead:"codex:gpt-6.3-astra",plan_critics:["codex:gpt-6.3-astra"],plan_debate_rounds:2,
  lead:"codex:gpt-6.3-astra",
  workers:[{id:"backend",name:"后端实现",route:"codex:gpt-6.3-astra",writable:true}],
  review:"codex:gpt-6.3-astra",fallback:"codex:gpt-6.3-astra",plan_gate:true
};
effBand.orchOpen={};
effBand.pickAgent("orchestra",cx);
click(effBand,"orch-lead");
draw(effBand);
assert(buttons.has("fg-eff5")&&buttons.has("fg-eff6")&&buttons.has("fg-eff7"));
click(effBand,"eff7");
click(effBand,"select");
assert.equal(effBand.orchestra.lead,"codex:gpt-6.3-astra@persistent");
console.log("Verified Orchestra configuration, mode switching, Codex efforts and per-question consent.");

// The catalog can shrink after a project, template or draft has saved an override.
const baseModel="codex:gpt-6.2-sol", stale=baseModel+"@max";
const availableModel={backend:"codex",route:baseModel,title:"Codex · GPT-6.2 Sol",
  choices:[{effort:"",route:baseModel},{effort:"low",route:baseModel+"@low"}]};
const team=studio(["codex"]);
team.pickAgent("team",cx);
team.data.models=[availableModel];
team.routes={plan:stale,build:baseModel+"@low"};
team.go("models",cx);
click(team,"role0");
assert.equal(ctx.effortLabel(team.data,stale),"Max（未列出）");
draw(team);
assert(buttons.has("fg-eff1")&&!buttons.has("fg-eff2"));
click(team,"eff0");
click(team,"select");
team.request("start",cx);
await pending;
assert.equal(request.routes.plan,baseModel);
assert.equal(request.routes.build,baseModel+"@low");

const lead=studio(["codex"]);
lead.data.models=[{...availableModel,choices:availableModel.choices.slice(0,1)}];
lead.route=stale;
lead.dispatch=[stale];
for(const button of ["lead-model","child-model0"]){
  click(lead,button);
  draw(lead);
  assert(!buttons.has("fg-eff1"));
  click(lead,"eff0");
  click(lead,"select");
}
lead.request("start",cx);
await pending;
assert.equal(request.route,baseModel);
assert.deepEqual(request.delegates,[baseModel]);

effBand.data.models.push(availableModel);
effBand.orchestra.workers[0].route=stale;
click(effBand,"orch-w-0");
click(effBand,"eff0");
click(effBand,"select");
effBand.request("start",cx);
await pending;
assert.equal(request.config.workers[0].route,baseModel);
assert.equal(request.config.lead,"codex:gpt-6.3-astra@persistent");

const solo=studio(["codex"]);
solo.pickAgent("codex",cx);
solo.chooseRoute("codex:removed-model@max");
solo.go("models",cx);
click(solo,"role0");
click(solo,"eff0");
solo.request("start",cx);
await pending;
assert.equal(request.route,"codex:removed-model");
console.log("Verified default effort reset across team, dispatch, Orchestra and solo requests.");

const composerDesk=studio(agents);
composerDesk.pickAgent("codex",cx);
composerDesk.data.models=[...effBand.data.models,
  {backend:"agy",route:"agy:neon-high",title:"AGY · Neon",choices:[{route:"agy:neon-high",effort:"high"}]}];
function checkPicker(name,effort){
  renderedText.length=0;buttons.clear();tooltips.clear();
  ctx.composer(composerDesk,composerDesk.detail?"reply":"start");
  assert(renderedText.join("").includes(name+"·"+effort),renderedText.join(" "));
  assert(buttons.has("fg-pick-model"));
}
composerDesk.chooseRoute("codex:gpt-6.3-astra@xhigh");
checkPicker("GPT-6.3 Astra","极高");
assert(tooltips.get("fg-pick-model").includes("极高 (xhigh)"));
buttons.get("fg-pick-model")({},cx);
assert.equal(composerDesk.role,"solo");
click(composerDesk,"eff7");
composerDesk.mode="edit";composerDesk.detail={mode:"edit"};composerDesk.w=360;
checkPicker("GPT-6.3 Astra","Persist");
for(const [route,name,effort] of [[baseModel,"GPT-6.2 Sol","默认"],[stale,"GPT-6.2 Sol","Max（未列出）"],
    ["agy:neon-high","Neon","高"],["codex:custom@high","custom","高（未列出）"]]){
  composerDesk.chooseRoute(route);
  checkPicker(name,effort);
}
// The history header must use the route saved for that response, even after switching models.
const oldReply={role:"ask",route:"codex:gpt-6.3-astra@xhigh",text:"done"};
composerDesk.detail={id:"old",mode:"ask",messages:[oldReply]};
renderedText.length=0;
ctx.message(composerDesk,oldReply,0);
assert(renderedText.includes("GPT-6.3 Astra · 极高"));
console.log("Verified composer model, effort switching, narrow replies, stale and provider-specific routes.");

// The update dialog checks only on demand. The action pins precisely the SHA on screen.
const updaterSource=readFileSync(new URL("../extension/mods/fg-new-menu/update.js",import.meta.url),"utf8")
  .replace(/^import .*$/gm,"").replace(/^export /gm,"");
const currentRev="1".repeat(40), nextRev="2".repeat(40);
const updates=[], guard={busy:false,unsent:false};
let updateResponse={state:"available",current:currentRev,latest:nextRev};
const modal=vm.createContext({
  appHome:()=>"/app",checking:()=>false,theme:()=>({}),div:element,svg:element,image:element,
  h_flex:element,v_flex:element,panes:()=>[{mod:"fg-studio",tab:"t"}],shared:()=>guard,
  exec:async (file,args)=>{
    assert.equal(file,"/app/data/fg-studio/engine/flow");
    updates.push([...args]);
    return {stdout:JSON.stringify(updateResponse)};
  }
});
vm.runInContext(updaterSource+"\nthis.Dialog=UpdateDialog",modal);
const updateWindow=new modal.Dialog(cx);
function updateState(label,enabled){
  renderedText.length=0;buttons.clear();
  updateWindow.render();
  assert(renderedText.includes(label),renderedText.join(" "));
  assert.equal(buttons.has("update-action"),enabled);
}
updateState("检查中…",false);
await pending;
assert.deepEqual(updates,[["update-helper","check"]]);
guard.busy=true;
updateState("一键更新",false);
guard.busy=false;guard.unsent=true;
updateState("一键更新",false);
guard.unsent=false;
updateState("一键更新",true);
updateResponse={state:"updated",current:nextRev,latest:nextRev};
buttons.get("update-action")({},cx);
updateWindow.request(cx,true);
updateState("更新中…",false);
assert(!buttons.has("update-close"));
await pending;
assert.deepEqual(updates,[["update-helper","check"],["update-helper","apply",nextRev]]);
updateState("更新完成",true);
updateResponse={state:"current",current:nextRev,latest:nextRev};
buttons.get("update-action")({},cx);
await pending;
updateState("已是最新版本",true);
updateResponse={state:"error",error:"检查失败"};
buttons.get("update-action")({},cx);
await pending;
updateState("检查失败",true);
assert.equal(updates.at(-1)[1],"check");
console.log("Verified update check, blocking tasks/drafts, pinned install, double-click prevention, result and retry.");
