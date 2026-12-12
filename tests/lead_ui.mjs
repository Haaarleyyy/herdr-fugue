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
  image:element, h_flex:element, v_flex:element,
  writeTextFile:async (_, body)=>{request = JSON.parse(body);}
});
const modules = ["ui","workspace","dispatch","pages","main"].map(name =>
  readFileSync(new URL("../extension/mods/fg-studio/"+name+".js", import.meta.url), "utf8")
    .replace(/^import .*$/gm,"").replace(/^export (default )?/gm,""));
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
    data:{models,health,core:true}, bridge:async ()=>({run:"test"})
  });
  d.pickAgent("dispatch",cx);
  return d;
}
function draw(d) {
  buttons.clear();
  if (d.page==="models") ctx.models(d);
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
  request=null;
  d.request("start",cx);
  await pending;
  assert(!d.error,d.error);
  assert.equal(request.route,lead+":custom");
  assert.deepEqual(request.delegates,["agy:custom"]);
  assert.equal(request.mode,"ask");
}
const d=studio(["claude"]);
draw(d);
assert(!buttons.has("fg-lead-codex"));
assert.equal(d.route,"claude:default");
assert.equal(d.dispatch[0],"claude:default");
assert.equal(d.missing().length,0);
console.log("Verified four lead selections, independent child models and single-client dispatch.");
