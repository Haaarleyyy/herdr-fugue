// Run the desk's choice and send callbacks without Herdr, accounts or disk writes.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const buttons = new Map();
function element() {
  let id;
  return new Proxy({}, {get(_, key, el) {
    if (key === "when") return (yes, fn) => yes ? fn(el) : el;
    if (key === "id") return name => {id = name; return el;};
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
const modules = ["ui","orchestra","lab","question","workspace","dispatch","pages","main"].map(name =>
  readFileSync(new URL("../extension/mods/fg-studio/"+name+".js", import.meta.url), "utf8")
    .replace(/^import .*$/gm,"").replace(/^export (default )?/gm,""));
modules[1] = "Object.assign(this, (()=>{" + modules[1] + "\nreturn {cloneOrchestra,orchestraRoster,orchestraBoard}})());";
modules[2] = "Object.assign(this, (()=>{" + modules[2] + "\nreturn {lab,initLab,openLab,emptyResearch,researchRequest,researchStrip}})());";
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

function editable(){
  let text="";
  return {on(){},focus(){},set_value(v){text=v;},value(){return text;}};
}
ctx.TextareaState=ctx.InputState={new:editable};
ctx.notify=()=>{};
const desk=studio(agents);
ctx.initLab(desk);
desk.folder="/demo";
desk.input=editable();
desk.input.set_value("Compare the two groups");
desk.data.orchestra=band.data.orchestra;
desk.data.nonce="normal";
desk.data.labNonce="independent";
desk.data.data="/test";
desk.lab={
  skills:[{id:"design",name:"Design",desc:"Check",version:"1",sha:"abc",enabled:true,globalEnabled:false,override:true},
          {id:"data",name:"Data",desc:"Audit",version:"2",sha:"def",enabled:true,globalEnabled:true}],
  templates:[{id:"example",name:"Study",text:"Try this",workers:[{id:"study",name:"Design",kind:"research",writable:false}],
              bindings:{"worker:study":["design"]},goal:"Review",rounds:2}],
  notes:[{id:"n1",at:1700000000,title:"Observation",text:"Results",file:"results.csv",status:"数值一致",kind:"实验",support:"待核实"}]
};
desk.bridge=async (op,nonce,folder)=>{
  if(request.action==="lab"){
    assert.equal(nonce,"independent");
    assert.equal(folder,desk.folder);
    return desk.lab;
  }
  assert.equal(nonce,"normal");
  return {run:"test"};
};
function labClick(id){
  buttons.clear();
  ctx.lab(desk);
  assert(buttons.has("fg-"+id),id);
  buttons.get("fg-"+id)({},cx);
}
click(desk,"add-child-claude");
desk.selection.bindings={"child:0":["data"],"child:1":["design"]};
click(desk,"remove-child0");
assert.equal(desk.selection.bindings["child:0"][0],"design");
assert.equal(desk.selection.bindings["child:1"],undefined);
desk.pickAgent("team",cx);
assert.equal(ctx.researchRequest(desk),null);
labClick("use-recipe-0");
assert.equal(desk.mode,"orchestra");
assert.equal(desk.input.value(),"Compare the two groups\n\nTry this");
assert.equal(desk.orchestra.plan_debate_rounds,2);
desk.lab.templates[0].text="Check again";
labClick("use-recipe-0");
assert.equal(desk.input.value(),"Compare the two groups\n\nCheck again");
assert.equal(ctx.researchRequest(desk).bindings["worker:study"][0],"design");
labClick("lab-tab-skills");
await pending;
assert(!desk.labError,desk.labError);
labClick("lab-scope-global");
labClick("lab-disable0");
await pending;
assert.equal(request.scope,"global");
assert.equal(request.value,true);
labClick("lab-attach1");
assert.equal(ctx.researchRequest(desk).bindings.all[0],"data");
labClick("lab-tab-evidence");
await pending;
labClick("new-note");
for(const [k,v] of Object.entries({title:"Check",text:"Compare",file:"results.csv",column:"score",row:"2",expected:"0.86"}))
  desk.labForm[k].set_value(v);
labClick("save-note");
await pending;
assert(!desk.labError,desk.labError);
assert.equal(request.op,"note");
assert.equal(request.expected,"0.86");
assert.equal(desk.labFormOpen,false);
labClick("lab-cite0");
labClick("desk-back");
desk.request("start",cx);
await pending;
assert(!desk.error,desk.error);
desk.blank="draft-id";
desk.drafts={};
ctx.stash(desk);
assert.equal(Object.keys(desk.drafts).length,0);
assert.equal(request.research.versions.design,"abc");
assert.equal(request.research.versions.data,"def");
assert.equal(request.research.notes[0],"n1");
assert.equal(request.gate,true);
console.log("Verified research desk, skill scopes, role isolation, notes, evidence and template submission.");
