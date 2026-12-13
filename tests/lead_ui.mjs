// Run the desk's choice and send callbacks without Herdr, accounts or disk writes.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const buttons = new Map();
const menus = new Map();
const sizes = new Map();
const renderedText = [], tooltips = new Map();
function element() {
  let id;
  return new Proxy({}, {get(_, key, el) {
    if (key === "when") return (yes, fn) => yes ? fn(el) : el;
    if (key === "id") return name => {id = name; return el;};
    if (key === "on_size_change") return fn => {sizes.set(id,fn);return el;};
    if (key === "child") return value => {if (typeof value==="string") renderedText.push(value); return el;};
    if (key === "tooltip") return value => {tooltips.set(id,value); return el;};
    if (key === "on_click") return fn => {buttons.set(id, fn); return el;};
    if (key === "on_open_change") return fn => {menus.set(id, fn); return el;};
    return () => el;
  }});
}
let pending, request;
const cx = {notify(){}, stop_propagation(){}, spawn(fn){pending = fn(cx);}};
const ctx = vm.createContext({
  View:class {}, appHome:()=>"", theme:()=>({background:"#ffffff"}), div:element, svg:element,
  image:element, h_flex:element, v_flex:element, Input:{new:element}, Textarea:{new:element},
  TextView:{markdown:(_key,text)=>element().child(text)}, Popover:{new:id=>element().id(id)},
  writeTextFile:async (_, body)=>{request = JSON.parse(body);}
});
const modules = ["ui","orchestra","question","workspace","dispatch","pages","main","chat","schedules","activity"].map(name =>
  readFileSync(new URL("../extension/mods/fg-studio/"+name+".js", import.meta.url), "utf8")
    .replace(/^import .*$/gm,"").replace(/^export (default )?/gm,""));
modules[1] = "Object.assign(this, (()=>{" + modules[1] + "\nreturn {cloneOrchestra,orchestraRoster,orchestraBoard}})());";
modules[7] = "Object.assign(this, (()=>{" + modules[7] + "\nreturn {initComposer,chat,composer,message,prepareTranscript,measureTranscript}})());";
modules[8] = "Object.assign(this, (()=>{" + modules[8] + "\nreturn {parseSchedule,initTimers,offerTimer,openTimers,refreshTimers,timers,timerReview,timerBar,proposalCard}})());";
modules[9] = "Object.assign(this, (()=>{" + modules[9] + "\nreturn {inlineActivity,liveTurn,toggleActivity}})());";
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
    input:{value:()=>"Check project",set_value(){},focus(){}}, w:720, h:550,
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
renderedText.length=0;
draw(effBand);
assert(!renderedText.includes("默认"));
assert.deepEqual([...buttons.keys()].filter(id=>id.startsWith("fg-eff-")),
  ["low","medium","high","xhigh","max","ultra","persistent"].map(level=>"fg-eff-"+level));
click(effBand,"eff-persistent");
click(effBand,"select");
assert.equal(effBand.orchestra.lead,"codex:gpt-6.3-astra@persistent");

// Verify 3-tier hierarchy controls (dynamic L2 workers + L2->L3 department delegation) and L3 tree rendering.
const tierBand=studio(["claude"]);
tierBand.data.orchestra={
  plan_lead:route,plan_critics:[route],plan_debate_rounds:2,lead:route,allow_dynamic_workers:false,
  workers:[{id:"backend",name:"后端实现",route,writable:true,can_delegate:false}],
  review:route,fallback:route,plan_gate:true
};
tierBand.orchOpen={};
tierBand.pickAgent("orchestra",cx);
click(tierBand,"orch-dynamic");
click(tierBand,"orch-w-delg-0");
assert.equal(tierBand.orchestra.allow_dynamic_workers,true);
assert.equal(tierBand.orchestra.workers[0].can_delegate,true);
request=null;
tierBand.request("start",cx);
await pending;
assert(!tierBand.error,tierBand.error);
assert.equal(request.config.allow_dynamic_workers,true);
assert.equal(request.config.workers[0].can_delegate,true);
tierBand.detail={
  id:"tier-demo",mode:"orchestra",stage:"input",token:"rev-sub",
  orchestra:{
    config:tierBand.orchestra,
    board:{
      outline:"主控分工：后端部门拆分为核心与路由，另动态增设测试部门",
      has_pending_results:false,
      workers:[
        {
          id:"backend",name:"后端实现",route,writable:true,can_delegate:true,
          status:"input",delegation_mode:"delegate",delegation_outline:"拆分核心与路由",
          allowed_paths:["src/"],
          sub_workers:[
            {id:"core",name:"核心模块",route,writable:true,status:"done",depends_on:[],changed_files:["src/core.py"],instruction:"实现核心"},
            {id:"routes",name:"路由模块",route,writable:true,status:"input",depends_on:["core"],instruction:"实现路由"}
          ]
        },
        {id:"qa_dept",name:"集成验证",route,writable:false,dynamic:true,status:"pending",depends_on:["backend"],instruction:"验收"}
      ]
    }
  },
  question:{id:"q-sub",role:"execute",worker_id:"backend",sub_worker_id:"routes",kind:"confirm_action",route,question:"Allow L3 write?"}
};
tierBand.job={};
tierBand.h=650;
draw(tierBand);
assert(buttons.has("fg-ow-sub-0-0"));
assert(buttons.has("fg-ow-sub-0-1"));
assert(buttons.has("fg-allow"));
click(tierBand,"ow-sub-0-0");
assert.equal(tierBand.orchOpen["tier-demo-w-backend-sub-core"],true);

// Verify fast plan revision vs redebate toggle, approve-with-note, and live mid-execution steering bar.
let confirmText="补充细节说明";
tierBand.input={value:()=>confirmText,set_value(v){confirmText=v;}};
tierBand.detail={
  id:"confirm-demo",mode:"orchestra",stage:"confirm",token:"rev-c",
  orchestra:{
    config:tierBand.orchestra,plan_text:"当前方案",
    plan_rounds:[{version:1,draft:{route,summary:"初稿"},critiques:[],debates:[],final:{route,summary:"当前方案"}}],
    board:{outline:"",workers:tierBand.orchestra.workers}
  }
};
tierBand.job={};
buttons.clear();
ctx.composer(tierBand);
assert(buttons.has("fg-orch-redebate"));
assert(buttons.has("fg-approve"),"approve-with-note must stay enabled for orchestra");
request=null;
buttons.get("fg-send")({},cx);
await pending;
assert.equal(request.action,"feedback");
assert.equal(request.redebate,false);
confirmText="方向大改，重新会审";
buttons.clear();
ctx.composer(tierBand);
buttons.get("fg-orch-redebate")({},cx);
assert.equal(tierBand.orchRedebate,true);
request=null;
buttons.get("fg-send")({},cx);
await pending;
assert.equal(request.action,"feedback");
assert.equal(request.redebate,true);
assert.equal(tierBand.orchRedebate,false);
confirmText="直接按 Spark 集群路径开工";
buttons.clear();
ctx.composer(tierBand);
request=null;
buttons.get("fg-approve")({},cx);
await pending;
assert.equal(request.action,"approve");
assert.equal(request.text,"直接按 Spark 集群路径开工");

let steerText="注意不要动 legacy 目录";
tierBand.orchSteerInput={value:()=>steerText,set_value(v){steerText=v;}};
tierBand.orchSteerTarget="all";
tierBand.detail={
  id:"steer-demo",mode:"orchestra",stage:"execute",token:"rev-s",
  orchestra:{
    config:tierBand.orchestra,steering_notes:[],
    board:{outline:"分工",workers:[{id:"backend",name:"后端实现",route,writable:true,status:"running"}]}
  }
};
tierBand.job={busy:true,run:"steer-demo",key:"live-key",stage:"execute"};
draw(tierBand);
assert(buttons.has("fg-orch-steer-target-backend"));
assert(buttons.has("fg-orch-steer-send"));
buttons.get("fg-orch-steer-target-backend")({},cx);
request=null;
buttons.get("fg-orch-steer-send")({},cx);
await pending;
assert.equal(request.action,"orchestra_control");
assert.equal(request.op,"steer");
assert.equal(request.workerId,"backend");
assert.equal(request.text,"注意不要动 legacy 目录");
assert.equal(request.key,"live-key");
console.log("Verified Orchestra configuration, mode switching, Codex efforts, 3-tier hierarchy, fast revision, live steering and per-question consent.");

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
assert.deepEqual([...buttons.keys()].filter(id=>id.startsWith("fg-eff-")),["fg-eff-low"]);
click(team,"eff-low");
click(team,"select");
team.request("start",cx);
await pending;
assert.equal(request.routes.plan,baseModel+"@low");
assert.equal(request.routes.build,baseModel+"@low");

const lead=studio(["codex"]);
lead.data.models=[{...availableModel,choices:[]}];
lead.route=stale;
lead.dispatch=[stale];
for(const button of ["lead-model","child-model0"]){
  click(lead,button);
  draw(lead);
  assert(![...buttons.keys()].some(id=>id.startsWith("fg-eff-")));
  click(lead,"mdl0");
  click(lead,"select");
}
lead.request("start",cx);
await pending;
assert.equal(request.route,baseModel);
assert.deepEqual(request.delegates,[baseModel]);

effBand.data.models.push(availableModel);
effBand.orchestra.workers[0].route=stale;
click(effBand,"orch-w-0");
click(effBand,"eff-low");
click(effBand,"select");
effBand.request("start",cx);
await pending;
assert.equal(request.config.workers[0].route,baseModel+"@low");
assert.equal(request.config.lead,"codex:gpt-6.3-astra@persistent");

const solo=studio(["codex"]);
solo.pickAgent("codex",cx);
solo.data.models=[availableModel,...effBand.data.models.slice(0,1)];
solo.chooseRoute("codex:removed-model@max");
solo.go("models",cx);
click(solo,"role0");
draw(solo);
assert(![...buttons.keys()].some(id=>id.startsWith("fg-eff-")));
click(solo,"mdl0");
click(solo,"eff-low");
click(solo,"mdl1");
assert.equal(solo.route,"codex:gpt-6.3-astra@low");
click(solo,"mdl0");
solo.request("start",cx);
await pending;
assert.equal(request.route,baseModel+"@low");
console.log("Verified concrete effort choices across team, dispatch, Orchestra and solo requests.");

const composerDesk=studio(agents);
composerDesk.pickAgent("codex",cx);
composerDesk.data.models=[...effBand.data.models,availableModel,
  {backend:"codex",route:"codex:default",title:"本机默认",choices:[]},
  {backend:"claude",route:"claude:opus",title:"Claude · Opus",choices:[]},
  {backend:"agy",route:"agy:neon-high",title:"AGY · Neon",choices:[{route:"agy:neon-high",effort:"high"},{route:"agy:neon-low",effort:"low"}]}];
composerDesk.input=editable();
composerDesk.input.set_value("检查进度");
composerDesk.files=["/project/log"];
function drawPicker(){
  assert.equal(composerDesk.page,"chat");
  renderedText.length=0;buttons.clear();menus.clear();tooltips.clear();
  ctx.composer(composerDesk);
}
function checkPicker(name,effort){
  drawPicker();
  assert(renderedText.includes(name)&&renderedText.includes(effort),renderedText.join(" "));
  assert(menus.has("fg-pick-model-menu"));
}
function togglePicker(key,show=true){
  drawPicker();
  menus.get("fg-pick-"+key+"-menu")(show,cx);
  drawPicker();
}
function choose(key,id){
  togglePicker(key);
  assert(!renderedText.some(s=>s.includes("默认")));
  buttons.get("fg-pick-"+key+"-"+id)({},cx);
  assert.equal(composerDesk.picker,null);
  assert.equal(composerDesk.page,"chat");
  assert.equal(composerDesk.input.value(),"检查进度");
  assert.deepEqual(composerDesk.files,["/project/log"]);
}
composerDesk.chooseRoute("codex:gpt-6.3-astra@xhigh");
checkPicker("GPT-6.3 Astra","极高");
assert(tooltips.get("fg-pick-effort").includes("极高 (xhigh)"));
togglePicker("model");togglePicker("model",false);
assert.equal(composerDesk.route,"codex:gpt-6.3-astra@xhigh");
choose("effort","persistent");
composerDesk.mode="edit";composerDesk.detail={mode:"edit",stage:"complete"};composerDesk.w=360;
checkPicker("GPT-6.3 Astra","Persist");
composerDesk.data.codexEffort="xhigh";
composerDesk.data.codexModel="codex:gpt-6.3-astra";
composerDesk.chooseRoute("codex:default");
checkPicker("GPT-6.3 Astra","极高");
assert.equal(ctx.modelCaption(composerDesk.data,composerDesk.route),"GPT-6.3 Astra · 极高");
assert.equal(ctx.modelCaption(composerDesk.data,composerDesk.route,false),"本机默认");
assert.equal(composerDesk.route,"codex:default");
choose("effort","low");
assert.equal(composerDesk.route,"codex:gpt-6.3-astra@low");
choose("model",baseModel);
assert.equal(composerDesk.route,baseModel+"@low");
choose("model","agy:neon-high");
choose("effort","low");
assert.equal(composerDesk.route,"agy:neon-low");
choose("model","claude:opus");
drawPicker();
assert(!menus.has("fg-pick-effort-menu"));
choose("model","codex:gpt-6.3-astra");
assert.equal(composerDesk.mode,"edit");
composerDesk.chooseRoute("codex:gpt-6.3-astra");
checkPicker("GPT-6.3 Astra","极高");
assert.equal(composerDesk.route,"codex:gpt-6.3-astra");
renderedText.length=0;
ctx.message(composerDesk,{role:"ask",route:composerDesk.route,text:"old"},0);
assert(renderedText.includes("GPT-6.3 Astra")&&!renderedText.includes("GPT-6.3 Astra · 极高"));
composerDesk.chooseRoute(baseModel);
renderedText.length=0;
ctx.composer(composerDesk);
assert(renderedText.includes("GPT-6.2 Sol")&&renderedText.includes("强度")&&!renderedText.includes("默认"));
assert.equal(ctx.effortLabel(composerDesk.data,"claude:default"),"");
composerDesk.data.codexEffort="low";
for(const [route,name,effort] of [[baseModel,"GPT-6.2 Sol","低"],[stale,"GPT-6.2 Sol","Max（未列出）"],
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
composerDesk.detail.stage="complete";
choose("model",baseModel);
choose("effort","low");
drawPicker();
buttons.get("fg-send")({},cx);
await pending;
assert.equal(request.action,"reply");
assert.equal(request.route,baseModel+"@low");
assert.equal(request.id,"old");
assert(request.text.includes("检查进度")&&request.text.includes("/project/log"));
const combo=studio(agents);
combo.pickAgent("team",cx);
combo.routes={plan:"agy:default"};
combo.data.presets=[{id:"fast",name:"1 快速",routes:{plan:baseModel}}];
ctx.composer(combo);
menus.get("fg-pick-preset-menu")(true,cx);
ctx.composer(combo);
buttons.get("fg-pick-preset-fast")({},cx);
assert.equal(combo.routes.plan,baseModel);
assert.equal(combo.page,"chat");
assert.equal(combo.picker,null);
console.log("Verified composer model, effort switching, narrow replies, stale and provider-specific routes.");

function editable(){
  let text="",range={start:0,end:0};
  const handlers={};
  return {
    on(key,fn){handlers[key]=fn;},focus(){},
    set_value(v){text=v;range={start:v.length,end:v.length};},value(){return text;},
    selected_range(){return range;},set_selected_range(r){range=r;},
    replace(s){
      text=text.slice(0,range.start)+s+text.slice(range.end);
      const pos=range.start+s.length;
      range={start:pos,end:pos};
      handlers.change?.({},cx);
    },
    enter(shift=false){
      if(shift||!this.nativeSubmit)this.replace("\n");
      handlers.submit?.({shift},cx);
    }
  };
}
ctx.TextareaState=ctx.InputState={new:editable};
ctx.notify=()=>{};
ctx.props=()=>({folder:"/demo",source:"codex"});
ctx.shared=()=>null;
ctx.checking=()=>true;
ctx.ScrollHandle={new:()=>({})};
const keyboard=new ctx.Studio();
keyboard.init({},cx);
keyboard.data={data:"/fake",nonce:"submit",items:[],models:[]};
const submissions=[];
keyboard.bridge=async op=>{
  if(op==="schedules")return {items:[]};
  submissions.push(request);
  return {run:"example"};
};
const input=keyboard.input;
input.enter();
assert.equal(input.value(),"");
input.replace("第一行");
input.enter(true);
input.replace("粘贴\n第三行🪴结尾");
const draft=input.value();
assert.equal(draft,"第一行\n粘贴\n第三行🪴结尾");
assert.equal(submissions.length,0);
input.set_selected_range({start:draft.length-2,end:draft.length-2});
input.enter();
input.enter();
await pending;
assert.equal(submissions.length,1);
assert.equal(submissions[0].action,"start");
assert.equal(submissions[0].text,draft);
assert.equal(input.value(),"");
keyboard.detail={id:"example",token:"rev",stage:"complete",mode:"ask",route:baseModel,messages:[]};
for(const [mode,stage,action] of [["ask","complete","reply"],["team","complete","follow"],["team","confirm","feedback"]]){
  keyboard.mode=mode;
  keyboard.detail.stage=stage;
  input.set_value("继续");
  input.enter();
  await pending;
  assert.equal(submissions.at(-1).action,action);
  assert.equal(submissions.at(-1).id,"example");
}
keyboard.detail.stage="input";
input.set_value("未发草稿");
input.enter();
keyboard.detail.stage="complete";
keyboard.mode="ask";
keyboard.loading=true;
input.set_value("未发草稿");
input.enter();
assert.equal(input.value(),"未发草稿");
keyboard.loading=false;
input.set_value("每半小时检查进度");
input.enter();
await pending;
assert.equal(keyboard.page,"chat");
assert.equal(keyboard.timerForm.thread,"example");
assert(keyboard.timerForm.inline);
assert.equal(keyboard.timerFields.text.value(),"检查进度");
assert.equal(input.value(),"每半小时检查进度");
assert.equal(submissions.length,4);
const native=editable();
native.set_submit_on_enter=v=>native.nativeSubmit=v;
ctx.initComposer({input:native,page:"chat",data:{},busy:()=>false,request:()=>submissions.push(native.value())});
native.set_value("保留\n\n正文");
native.set_selected_range({start:4,end:4});
native.enter();
assert.equal(submissions.at(-1),"保留\n\n正文");
console.log("Verified Enter, Shift+Enter, multiline paste, pending sends, feedback and schedule previews.");

const reader=new ctx.Studio();
reader.init({},cx);
let token="a";
function scrollHandle(){
  return {
    y:0,height:0,viewport:360,jumps:[],
    offset(){return {y:this.y};},viewport_size(){return {height:this.viewport};},
    content_size(){return {height:this.height};},
    scroll_to_item(i){this.jumps.push(i);this.requested=true;}
  };
}
{
  const d=new ctx.Studio();
  d.init({},cx);
  d.scroll=scrollHandle();
  d.route="agy:gemini-4-neon-high";d.mode="edit";
  d.data={data:"/fake",nonce:"submit",items:[],models:[]};
  d.detail={id:"example",route:d.route,stage:"build",mode:"edit",blockedTool:true,
    messages:[{role:"user",text:"请检查一下进度"}]};
  d.job={run:"example",key:"first",busy:false,error:"AGY 未获准使用工具",activity:{rows:[{kind:"read",label:"REVIEW.md",phase:"error"}]}};
  d.bridge=async ()=>({run:"example",key:"job2",busy:true,route:d.route});
  const render=()=>{buttons.clear();renderedText.length=0;ctx.chat(d);};
  render();
  assert(renderedText.includes("读取 REVIEW.md 未获授权"));
  assert(buttons.has("fg-end-blocked")&&buttons.has("fg-resume"));
  buttons.get("fg-local-retry")({},cx);
  await pending;
  assert(request.interactiveTools&&request.localRetry);
  assert.equal(request.action,"resume");
  assert.equal(request.text,"");
  d.job.permission={id:"a",title:"读取文件",detail:"/example/REVIEW.md",expires:Date.now()/1000+300};
  render();
  assert(renderedText.includes("/example/REVIEW.md"));
  assert(buttons.has("fg-deny-a")&&buttons.has("fg-stop"));
  const old=buttons.get("fg-allow-a");
  d.job.permission={...d.job.permission,id:"b"};
  request=null;
  old({},cx);
  assert.equal(request,null);
  render();
  buttons.get("fg-allow-b")({},cx);
  await pending;
  assert.equal(request.action,"tool_permission");
  assert.equal(request.permissionId,"b");
  assert.equal(request.decision,"allow");
  assert.equal(request.key,"job2");
  assert.equal(request.id,"example");
  assert.equal(request.text,"");
  render();
  assert(!buttons.has("fg-allow-b"));
  d.job.permission={id:"c",title:"执行命令",reason:"只读问答不批准此类操作",expires:Date.now()/1000+300};
  render();
  assert(!buttons.has("fg-allow-c"));
  buttons.get("fg-deny-c")({},cx);
  await pending;
  assert.equal(request.decision,"reject");
  assert.equal(request.permissionId,"c");
}
console.log("Verified AGY permission prompts, stale actions, read-only refusal and legacy recovery.");
reader.scroll=scrollHandle();
reader.measureScroll=scrollHandle();
reader.bridge=async (_op,id)=>({folder:"/demo",items:[],job:{},models:[],
  detail:{id,token,stage:"complete",mode:"ask",route:baseModel,
    messages:[{role:"user",text:"问题"},oldReply,{...oldReply,text:"long\n".repeat(300)}]}});
// Simulate two distinct native layouts. A scroll request only takes effect
// after the pass that issued it, and rich text can grow on the second pass.
let pass=0;
cx.sleep=async ()=>{
  const m=reader.measuring;
  assert(m);
  assert.notEqual(m.scroll,reader.scroll);
  assert.notEqual(m.detail.id,reader.detail?.id);
  ctx.measureTranscript(reader);
  const h=m.scroll;
  h.viewport=32;
  if(h.requested)h.y=Math.max(0,h.height-h.viewport);
  h.requested=false;
  h.height=pass++===0?2800:7000;
  h.y=Math.min(h.height-h.viewport,h.y);
  sizes.get("thread-"+m.detail.id+"-body")({},cx);
};
reader.load("first",cx,true);
await pending;
assert(!reader.error,reader.error);
assert(pass>=3);
assert(!reader.measuring);
const first=reader.scroll;
assert.equal(first.y,7000-32,"positioned before the conversation is shown");
const jumps=first.jumps;
jumps.length=0;
ctx.chat(reader);
first.viewport=360;
first.y=first.height-first.viewport;
const layoutFirst=sizes.get("thread-first-body");
layoutFirst({},cx);
first.height+=300;
layoutFirst({},cx);
assert.deepEqual(jumps,[1]);
first.y=first.height-first.viewport;
first.viewport-=40;
sizes.get("thread-first")({},cx);
assert.deepEqual(jumps,[1,1]);
first.y=250;token="b";
reader.load("first",cx);
await pending;
first.height+=400;
layoutFirst({},cx);
assert.equal(jumps.length,2,"sync must not pull a reader away from history");
reader.open("first",cx);
await pending;
assert.equal(reader.scroll,first);
assert.equal(jumps.length,3,"reselecting the same conversation must jump");
first.height+=100;
layoutFirst({},cx);
assert.equal(jumps.length,3);
reader.page="history";
pass=0;
reader.open("other",cx);
assert.equal(reader.page,"history","no flash of the previous conversation");
await pending;
assert.equal(reader.page,"chat");
assert.equal(reader.detail.id,"other");
assert.notEqual(reader.scroll,first);
assert.equal(reader.scroll.y,6968);
layoutFirst({},cx);
assert.equal(jumps.length,3,"late events from the old thread are ignored");
const measurePass=cx.sleep;
let release,signal;
const measuring=new Promise(resolve=>{signal=resolve;});
cx.sleep=()=>new Promise(resolve=>{release=resolve;signal();});
reader.open("slow",cx);
const slow=pending;
await measuring;
assert.equal(reader.detail.id,"other");
assert.equal(reader.measuring.detail.id,"slow");
cx.sleep=measurePass;
pass=0;
reader.open("last",cx);
await pending;
release();
await slow;
assert.equal(reader.detail.id,"last");
assert(!reader.measuring&&!reader.loading);
const lastScroll=reader.scroll;
for(const reading of [false,true]){
  lastScroll.y=reading?100:lastScroll.height-lastScroll.viewport;
  reader.threadEnd=lastScroll.height-lastScroll.viewport;
  reader.job={busy:true,started:1,run:"last",route:baseModel};
  ctx.chat(reader);
  lastScroll.jumps.length=0;
  reader.job={};
  ctx.chat(reader);
  assert.deepEqual(lastScroll.jumps,reading?[]:[1],"keep the summary visible only while following");
}
delete cx.sleep;
console.log("Verified first-frame positioning, reflow, history, late events, rapid switching and reading position.");

const parse=(s)=>JSON.parse(JSON.stringify(ctx.parseSchedule(s,new Date(2026,11,31,8,0))));
for(const prefix of ["给我加一个定时任务 每隔一个小时","每小时","每隔1个小时","请给我设个定时任务，每个小时"]){
  assert.deepEqual(parse(prefix+"查看一下我的实验进度"),{kind:"interval",minutes:60,text:"查看一下我的实验进度"});
}
assert.deepEqual(parse("每隔两个半小时巡检"),{kind:"interval",minutes:150,text:"巡检"});
assert.deepEqual(parse("每天早上八点，检查进度"),{kind:"daily",time:"08:00",text:"检查进度"});
assert.deepEqual(parse("以后每周日晚上八点半 整理报告"),{kind:"weekly",time:"20:30",day:6,text:"整理报告"});
assert.deepEqual(parse("每隔30分钟检查进程"),{kind:"interval",minutes:30,text:"检查进程"});
assert.deepEqual(parse("请帮我设置一个定时任务，每半小时检查实验"),{kind:"interval",minutes:30,text:"检查实验"});
assert.equal(parse("你现在能给我设置定时任务了吗"),null);
assert.deepEqual(parse("明天下午三点做实验"),{kind:"once",date:"2027-01-01",time:"15:00",text:"做实验"});
assert.equal(parse("工作日 18:45 发送报告").kind,"weekdays");
assert.equal(parse("请解释每天早上八点的定时任务"),null);
function timerClick(d,id){
  buttons.clear();
  ctx.timers(d);
  assert(buttons.has("fg-"+id),id);
  buttons.get("fg-"+id)({},cx);
}
const timer=studio(agents);
ctx.initTimers(timer);
timer.folder="/demo";
timer.input=editable();
timer.data.nonce="timed";
timer.data.data="/test";
timer.data.items=[];
timer.dispatchRounds=3;
timer.input.set_value("每天上午九点检查实验");
timer.files=["/demo/a file.csv"];
let scheduled=[],sent=0;
timer.bridge=async(op,key,folder)=>{
  if(op==="schedules")return {items:scheduled};
  assert.equal(key,"timed");
  sent++;
  if(request.op==="create")scheduled=[{...request,id:"one",history:[],state:"active",next:1800000010}];
  if(request.op==="delete")scheduled=[];
  return {items:scheduled};
};
timer.request("start",cx);
await pending;
assert.equal(timer.page,"timers");
assert.equal(sent,0);
assert.equal(timer.timerFields.time.value(),"09:00");
assert.equal(timer.timerFields.text.value(),"检查实验\n\n参考本机文件：\n/demo/a file.csv");
timerClick(timer,"timer-save");
await pending;
assert(!timer.timerError,timer.timerError);
assert.equal(request.action,"schedule");
assert.equal(request.op,"create");
assert.equal(request.task.action,"start");
assert.equal(request.task.delegates[0],"agy:default");
assert.equal(request.task.rounds,3);
assert.equal(request.task.draft,undefined);
assert.equal(request.rule.time,"09:00");
assert.equal(timer.input.value(),"每天上午九点检查实验");
timerClick(timer,"timer-edit-one");
timerClick(timer,"freq-weekly");
timerClick(timer,"day-3");
timerClick(timer,"timer-save");
await pending;
assert.equal(request.op,"edit");
assert.equal(request.rule.day,3);
timerClick(timer,"timer-delete-one");
assert.equal(sent,2);
timerClick(timer,"timer-delete-one");
await pending;
assert.equal(request.op,"delete");
timer.pickAgent("codex",cx);
timer.mode="edit";
timer.request("start",cx,"schedule");
await pending;
buttons.clear();
ctx.timers(timer);
assert(!buttons.has("fg-timer-save"));
timerClick(timer,"timer-consent");
timerClick(timer,"timer-save");
await pending;
assert.equal(request.allowWrite,true);
assert.equal(request.task.mode,"edit");
timer.detail={stage:"complete",mode:"ask",route:"claude:default",messages:[{role:"user",text:"原任务"}]};
timer.mode="ask";
timer.route="codex:gpt-6.3-astra@xhigh";
timer.input.set_value("");
timer.files=[];
timer.drafts={};
ctx.openTimers(timer,cx);
await pending;
timerClick(timer,"timer-new");
await pending;
assert.equal(timer.timerForm.task.route,timer.route);
assert.equal(timer.timerFields.text.value(),"");
assert(ctx.unsent(timer));
buttons.clear();
ctx.timers(timer);
assert(!buttons.has("fg-timer-save"));
timerClick(timer,"timer-cancel");
await pending;
assert(!ctx.unsent(timer));
timerClick(timer,"timer-repeat");
assert.equal(timer.timerFields.text.value(),"原任务");
assert.equal(timer.timerForm.task.route,"claude:default");
timerClick(timer,"timer-cancel");
await pending;
timer.go("chat",cx);
timer.input.set_value("检查实验进展");
timer.extras=true;
buttons.clear();
ctx.composer(timer);
buttons.get("fg-schedule")({},cx);
await pending;
assert.equal(timer.page,"timers");
assert.equal(timer.timerFields.text.value(),"检查实验进展");
assert.equal(timer.timerForm.task.route,timer.route);
assert.equal(timer.timerForm.task.id,undefined);
assert.equal(sent,4);
timerClick(timer,"timer-cancel");
await pending;
timer.go("chat",cx);
timer.files=["/demo/a file.csv"];
timer.input.set_value("以后每天早上八点帮我执行这个任务");
timer.request("reply",cx);
await pending;
assert.equal(timer.timerFields.text.value(),"原任务\n\n参考本机文件：\n/demo/a file.csv");
assert.equal(timer.timerForm.task.route,"claude:default");
timerClick(timer,"timer-message");
await pending;
assert.equal(request.action,"reply");
assert.equal(request.plainMessage,true);
assert(request.text.startsWith("以后每天早上八点帮我执行这个任务"));
console.log("Verified Chinese time previews, schedule actions, recurring dispatch, write consent and ordinary send.");

const thread=new ctx.Studio();
thread.init({},cx);
thread.data={data:"/fake",nonce:"thread",items:[],models:[]};
thread.detail={id:"chat-example",stage:"complete",mode:"ask",route:thread.route,messages:[]};
const changes=[];
let plans=[];
thread.bridge=async op=>{
  if(op==="schedules")return {items:plans};
  changes.push(request);
  assert.equal(request.thread,"chat-example");
  if(request.op==="create")plans=[{...request,id:"t1",state:"active",next:1810000000,history:[]}];
  if(request.op==="pause")plans[0].state="paused";
  if(request.op==="resume")plans[0].state="active";
  if(request.op==="edit")plans[0].rule=request.rule;
  if(request.op==="delete")plans=[];
  return {items:plans,choice:request.proposalToken?{op:request.op,token:request.proposalToken,id:plans[0]?.id}:null};
};
function chatButton(id){
  buttons.clear();
  ctx.composer(thread);
  assert(buttons.has("fg-"+id),id);
  buttons.get("fg-"+id)({},cx);
}
const instruction="给我加一个定时任务 每隔一个小时查看一下我的实验进度";
for(const text of ["实验结束之后记得整理一个实验记录md给我","全部实验结束再给我总结就行","不是为啥要开定时任务啊","每小时巡检有必要吗？"]){
  thread.input.set_value(text);
  assert.equal(ctx.offerTimer(thread,cx,{},"reply",false),false);
  assert(!thread.timerForm);
  assert.equal(thread.page,"chat");
}
thread.input.set_value(instruction);thread.input.enter();
assert.equal(thread.page,"chat");
assert.equal(changes.length,0);
chatButton("timer-cancel");
assert.equal(thread.input.value(),instruction);
thread.input.enter();
chatButton("timer-save");
await pending;
assert.equal(changes.length,1);
assert.equal(request.task.text,"查看一下我的实验进度");
assert.equal(request.rule.minutes,60);
assert.equal(thread.page,"chat");
assert.equal(thread.input.value(),"");
assert.equal(thread.detail.timers.length,1);
for(const [text,op] of [["暂停定时任务","pause"],["恢复这个定时任务","resume"],["把定时任务改成每半小时一次","edit"],["取消定时任务","delete"]]){
  thread.input.set_value(text);thread.input.enter();
  assert.equal(thread.timerForm.op,op);
  chatButton("timer-save");
  await pending;
  assert.equal(request.op,op);
  assert.equal(request.id,"t1");
  if(op==="edit")assert.equal(request.rule.minutes,30);
}
thread.detail.timers=[{id:"a"},{id:"b"}];
thread.input.set_value("删除定时任务");thread.input.enter();
await pending;
assert.equal(thread.page,"timers");
assert.equal(thread.timerThread,"chat-example");
assert.equal(changes.length,5);
thread.go("chat",cx);
thread.detail.timers=[];
thread.input.set_value(instruction);thread.input.enter();
chatButton("timer-adjust");
timerClick(thread,"timer-independent");
assert.equal(thread.timerForm.thread,"");
timerClick(thread,"timer-thread");
assert.equal(thread.timerForm.thread,"chat-example");
timerClick(thread,"timer-cancel");
assert.equal(thread.input.value(),instruction);
thread.input.set_value("保存中的用户草稿");
thread.detail.token="proposal-1";
const suggestion={role:"ask",route:thread.route,proposal:"每隔60分钟检查实验日志"};
thread.detail.messages=[suggestion,{role:"user",text:"结束后再总结"}];
buttons.clear();renderedText.length=0;
ctx.message(thread,suggestion,0);
assert(renderedText.includes("历史建议"));
assert(!buttons.has("fg-proposal-apply"));
thread.detail.messages=[suggestion];
function drawProposal(){
  buttons.clear();renderedText.length=0;
  ctx.message(thread,suggestion,0);
}
function chooseProposal(action){
  drawProposal();
  assert(buttons.has("fg-proposal-"+action),action);
  buttons.get("fg-proposal-"+action)({},cx);
}
chooseProposal("adjust");
assert.equal(thread.timerForm.thread,"chat-example");
assert.equal(thread.timerForm.task.text,"检查实验日志");
assert.equal(changes.length,5);
timerClick(thread,"timer-cancel");
assert.equal(thread.input.value(),"保存中的用户草稿");
chooseProposal("apply");
await pending;
assert.equal(request.op,"create");
assert.equal(request.proposalToken,"proposal-1");
assert.equal(request.task.text,"检查实验日志");
assert.equal(request.rule.minutes,60);
assert.equal(thread.input.value(),"保存中的用户草稿");
drawProposal();
assert(!buttons.has("fg-proposal-apply"));
assert(renderedText.includes("已创建计划"));
thread.detail.timerChoice=null;
thread.detail.token="proposal-2";
suggestion.proposal="取消原来的半小时巡检任务，改为每隔60分钟检查一次服务器上的实验进度。";
thread.detail.timers=[];
drawProposal();
assert(renderedText.includes("仅新建计划"));
assert(renderedText.some(s=>s.includes("不会关闭外部巡检")));
thread.detail.timers=plans;
drawProposal();
assert(!buttons.has("fg-proposal-apply")); // existing plan is hourly, not half-hourly
plans[0].rule.minutes=30;
chooseProposal("apply");
await pending;
assert.equal(request.op,"edit");
assert.equal(request.rule.minutes,60);
assert.equal(request.id,"t1");
assert.equal(request.text,"检查一次服务器上的实验进度");
thread.detail.timerChoice=null;
thread.detail.token="proposal-3";
chooseProposal("dismiss");
await pending;
assert.equal(request.op,"dismiss");
assert.equal(thread.input.value(),"保存中的用户草稿");
thread.input.set_value("把原来的定时任务删了 然后给我加一个定时任务，每隔一个小时查看一下我的实验进度。");
thread.input.enter();
assert.equal(thread.timerForm.op,"edit");
assert.equal(thread.timerForm.edit,"t1");
assert.equal(thread.timerFields.minutes.value(),"60");
assert.equal(thread.timerFields.text.value(),"查看一下我的实验进度");
chatButton("timer-cancel");
thread.mode="edit";
thread.input.set_value(instruction);
thread.input.enter();
assert.equal(thread.timerForm.task.mode,"ask");
chatButton("timer-adjust");
timerClick(thread,"timer-mode");
assert.equal(thread.timerForm.task.mode,"edit");
buttons.clear();
ctx.timers(thread);
assert(!buttons.has("fg-timer-save"));
timerClick(thread,"timer-cancel");
console.log("Verified thread schedule preview, explicit confirmation, scope, management and cancellation.");

thread.job={busy:true,key:"demo",run:thread.detail.id,stage:"plan",started:1,route:thread.route,
  activity:{count:3,rows:[{kind:"progress",phase:"done",label:"正在核对实验进度"},
    {kind:"read",phase:"done",label:"读取训练日志"},{kind:"remote",phase:"active",label:"执行远程命令"}]}};
const trace=thread.job.activity;
const reply=(text,activity)=>({role:"ask",route:thread.route,text,activity});
const stepsFor=label=>({count:1,rows:[{kind:"read",phase:"done",label}]});
function readChat(){
  buttons.clear();
  renderedText.length=0;
  ctx.chat(thread);
  return [...renderedText];
}
thread.detail.messages=[reply("第一条回复",stepsFor("第一条记录")),{role:"user",text:"下一次检查"}];
let lines=readChat();
const parts=["第一条回复","第一条记录","下一次检查","正在核对实验进度","正在执行远程命令 · 已完成 1 项"];
assert.deepEqual(lines.filter(l=>parts.includes(l)),parts);
assert(!lines.includes("实时进展")&&!lines.includes("执行过程")&&!lines.includes("读取训练日志"));
ctx.toggleActivity(thread);
assert(readChat().includes("读取训练日志"));
assert(readChat().includes("正在核对实验进度"));
thread.job.run="unrelated";
assert(!readChat().some(x=>x.includes("执行远程命令")));
thread.job={};
thread.detail.messages.push(reply("第二条回复",trace));
lines=readChat();
assert(lines.includes("1 项状态未知")&&!lines.includes("进行中")&&!lines.includes("正在核对实验进度"));
buttons.get("fg-steps-chat-example-2")({},cx);
lines=readChat();
assert(lines.indexOf("正在核对实验进度")>lines.indexOf("第二条回复"));
assert.equal(lines.filter(l=>l==="第一条记录").length,1);
const commands=Array.from({length:9},()=>({kind:"run",label:"运行命令",phase:"done"}));
const merged={count:10,rows:[trace.rows[0],...commands]};
thread.job={busy:true,key:"batch",run:thread.detail.id,stage:"plan",route:thread.route,started:2,activity:merged};
thread.detail.messages=[{role:"user",text:"进度如何？"}];
lines=readChat();
assert.equal(lines.filter(l=>l==="已运行 9 条命令").length,1);
assert(!lines.includes("运行命令")&&lines.includes("正在核对实验进度"));
buttons.get("fg-steps-live-batch-2-plan")({},cx);
assert(readChat().includes("运行命令 × 9"));
assert.equal(commands.length,9);
assert(!("count" in commands[0]));
buttons.get("fg-steps-live-batch-2-plan")({},cx);
commands[4].phase="error";
commands[8].phase="active";
lines=readChat();
assert(lines.includes("1 项未完成")&&lines.includes("正在运行命令 · 已完成 7 项"));
commands[4].phase=commands[8].phase="done";
commands[8].kind="read";commands[8].label="查看文件末尾";commands[8].shell=true;
assert(readChat().includes("已运行 9 条命令"));
merged.rows.push({kind:"progress",label:"开始核对结果",phase:"done"},...commands.slice(0,2));
merged.count=merged.rows.length;
lines=readChat();
assert.deepEqual(lines.filter(l=>/条命令|核对/.test(l)),["正在核对实验进度","已运行 9 条命令","开始核对结果","已运行 2 条命令"]);
thread.job={};
thread.detail.messages.push(reply("已检查",merged));
lines=readChat();
assert(lines.includes("已运行 11 条命令")&&!lines.includes("开始核对结果"));
buttons.get("fg-steps-chat-example-1")({},cx);
lines=readChat();
assert.deepEqual(lines.filter(l=>/×|开始核对|文件末尾/.test(l)),["运行命令 × 8","查看文件末尾","开始核对结果","运行命令 × 2"]);
thread.detail.messages=Array.from({length:100},(_,i)=>({...reply("记录 "+i,null),role:i%10===0?"plan":"ask"}));
thread.detail.messages.push(reply("定时检查",{count:2,rows:[trace.rows[0],commands[0]]}));
lines=readChat();
assert(lines.includes("方案  ·  第 10 版"));
assert(lines.includes("记录 0")&&lines.includes("记录 99")&&lines.includes("已运行 1 条命令"));
console.log("Verified compact operations, command counts, active and failed steps, and ordered details.");
thread.detail.dispatch={phase:"working",members:["A","B"].map(tag=>({
  route:thread.route,status:"running",task:"任务 "+tag,activity:stepsFor("活动 "+tag),messages:[]
}))};
thread.detail.messages=[{role:"user",text:"并行检查"}];
thread.job={busy:true,run:thread.detail.id,at:1};
thread.mode="ask";
lines=readChat();
assert.deepEqual(lines.filter(l=>/^(任务|活动) [AB]$/.test(l)),["任务 A","活动 A","任务 B","活动 B"]);
const child=thread.detail.dispatch.members[0];
child.status="done";
child.messages=[reply("旧回复",stepsFor("旧步骤")),reply("新回复",child.activity)];
thread.unfolded["chat-example-0"]=true;
lines=readChat();
assert.deepEqual(lines.filter(l=>["旧回复","旧步骤","新回复","活动 A"].includes(l)),["旧回复","旧步骤","新回复","活动 A"]);
const critics=["A","B"].map(tag=>({route:thread.route,status:"running",activity:stepsFor("审查 "+tag)}));
const traceDraft={route:thread.route,summary:"初稿",activity:stepsFor("起草步骤")};
const debate={round:1,proposal:traceDraft,critiques:critics};
thread.detail={id:"review",mode:"orchestra",stage:"plan_critique",messages:[],
  orchestra:{config:{plan_lead:thread.route,lead:thread.route},board:{workers:[]},
    plan_rounds:[{version:1,debates:[debate],draft:traceDraft,critiques:critics}]}};
thread.job={busy:true,stage:"plan_critique",run:"review",route:critics.map(c=>c.route).join(",")};
lines=readChat();
assert.deepEqual(lines.filter(l=>["起草步骤","审查 A","审查 B"].includes(l)),["起草步骤","审查 A","审查 B"]);
assert(!lines.includes(thread.job.route));
thread.detail.stage=thread.job.stage="execute";
thread.detail.orchestra.board.workers=critics.map((c,i)=>({...c,id:"w"+i,name:"工位 "+i,instruction:"执行步骤"}));
lines=readChat();
assert.deepEqual(lines.filter(l=>["起草步骤","审查 A","审查 B"].includes(l)),["审查 A","审查 B"]);
console.log("Verified inline turn order, history, disclosure, live isolation and per-member progress.");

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
