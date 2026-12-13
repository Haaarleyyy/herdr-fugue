import { div } from "gpui-kit";
import { h_flex, v_flex, Input } from "gpui-base";
import { openOverlay,theme,run } from "herdr";
import { AGENTS, EFFORT_LABELS, LEADS, agentPicker, MODES, ROLES, PHASE, PROVIDERS, line, glyph, provider, clickable, button, gap, box, scroll, stamp, family, caption, effortLabel, selectedEffort, routeForModel, presetName } from "./ui.js";

const levels = EFFORT_LABELS;
const subhead = s => line(s,12,theme().dim).mt(13).mb(4).font_medium().flex_none();
const choice = (id,selected,fn) => clickable(h_flex().items_center().gap(10).h(39).px(10).rounded(8).flex_none()
  .when(selected,el=>el.bg(theme().hover)).hover(s=>s.bg(theme().selected)),id,fn);
const checked = selected => selected ? glyph("check",15,theme().accent) : div().size(15);
export function modes(d) {
  const t=theme(),team=d.mode==="team";
  return scroll("mode-scroll").px(18).items_center().child(v_flex().w_full().max_w(630).pt(24).gap(14)
    .child(line("选择 Agent",20).font_semibold())
    .child(agentPicker(d))
    .when(!!d.parallel,e=>e.child(line("勾选 2 至 4 个 Agent，各自打开一段只读对话。",13,t.muted)))
    .when(!d.parallel&&team,e=>e.child(box().child(choice("team",true,c=>d.go("models",c)).h(62)
      .child(glyph("layers",18)).child(v_flex().gap(4).flex_1().min_w(0)
        .child(line("多模型协作",14).font_medium()).child(line("配置方案、实施、审核及备用模型",12,t.dim)))
      .child(glyph("chevron-right",14)))))
    .when(!d.parallel&&!team&&d.mode!=="orchestra"&&!d.dispatch,e=>e.child(box().children([
      ["ask","comment","只读分析项目，可和其他对话同时进行。"],
      ["edit","pen","允许修改项目文件。同一目录有写入任务时自动排队。"]
    ].map(([m,icon,note])=>choice(m,d.mode===m,c=>{d.mode=m;d.go("chat",c);}).h(62)
      .child(glyph(icon,18,t.foreground)).child(v_flex().flex_1().min_w(0).gap(4)
        .child(line(MODES[m],14).font_medium()).child(line(note,12,t.dim))).child(checked(d.mode===m))))))
    .child(h_flex().justify_end().child(button("mode-ok","完成","check",c=>d.go("chat",c),{strong:true}))));
}
export function references(d) {
  const t=theme(),refs=d.refs,origin=d.detail?.id;
  const batch=d.data.items.find(x=>x.id===origin)?.batch;
  const same=i=>!!batch&&i.batch===batch;
  const choices=d.data.items.filter(i=>i.id!==origin&&i.stage==="complete"&&!d.data.jobs.some(j=>j.run===i.id))
    .sort((a,b)=>Number(same(b))-Number(same(a)));
  return v_flex().flex_1().min_h(0).px(d.w<480?14:28).pb(16)
    .child(line("引用项目对话",19).font_semibold().mt(12).mb(8))
    .child(div().text_size(12.5).text_color(t.muted).mb(13)
      .child((origin?"当前对话会随追问交给协作。":"")+"可再选最多 4 段已完成的对话。发送时会把每段最近的内容交给协作模型。"))
    .child(scroll("references").gap(3)
      .when(!choices.length,e=>e.child(line("暂时没有其他已完成的对话",13,t.dim).mt(18)))
      .children(choices.map(i=>{
        const on=refs.includes(i.id);
        return choice("cite-"+i.id,on,()=>{
          if(on)d.refs=refs.filter(id=>id!==i.id);
          else if(refs.length<4)d.refs=[...refs,i.id];
        }).h(55).when(!on&&refs.length>=4,e=>e.opacity(.5))
          .child(glyph(on?"circle-check":"square",16,on?t.accent:t.dim))
          .child(AGENTS[i.agent]?provider(i.agent,16):glyph("layers"))
          .child(v_flex().flex_1().min_w(0).gap(3).child(line(i.title,13.5).tooltip(i.title))
            .child(line((AGENTS[i.agent]||(i.agent==="dispatch"?"主控调度":i.agent==="orchestra"?"深度编排":"协作"))+"   ·   "+stamp(i.at)+(same(i)?"   ·   同一组并行问答":""),11.5,t.dim)));
      })))
    .child(h_flex().items_center().pt(10).gap(8).child(line("已选 "+refs.length+" / 4",12,t.dim)).child(gap())
      .child(button("clear-refs","清空",null,()=>d.refs=[]))
      .child(button("use-refs","回到输入框","check",c=>d.go("chat",c),{strong:true})));
}
function orchestraSlot(d, k) {
  const cfg = d.orchestra;
  if (!cfg || !k.startsWith("orch:")) return null;
  const parts = k.split(":");
  if (parts[1] === "plan_lead") return { title: "方案起草模型", get: () => cfg.plan_lead, set: v => { cfg.plan_lead = v; } };
  if (parts[1] === "critic") {
    const idx = Number(parts[2]);
    return { title: "方案红队 #" + (idx + 1) + " 模型", get: () => cfg.plan_critics[idx], set: v => { cfg.plan_critics[idx] = v; } };
  }
  if (parts[1] === "lead") return { title: "执行主控模型", get: () => cfg.lead, set: v => { cfg.lead = v; } };
  if (parts[1] === "worker") {
    const idx = Number(parts[2]);
    const w = cfg.workers[idx];
    return w ? { title: "工位「" + w.name + "」模型", get: () => w.route, set: v => { w.route = v; } } : null;
  }
  if (parts[1] === "review") return { title: "独立终审模型", get: () => cfg.review, set: v => { cfg.review = v; } };
  if (parts[1] === "fallback") return { title: "备用兜底模型", get: () => cfg.fallback, set: v => { cfg.fallback = v; } };
  return null;
}
function modelList(d) {
  const t=theme(),k=d.role,slot=k.startsWith("child")?Number(k.slice(5)):-1,orch=orchestraSlot(d,k);
  const route=orch?orch.get():slot>=0?d.dispatch[slot]:k==="solo"?d.route:d.routes[k],f=family(d.data,route);
  const choices=(f?.choices||[]).filter(o=>o.effort);
  const current=selectedEffort(d.data,route),label=effortLabel(d.data,route);
  const set=value=>{if(orch)orch.set(value);else if(slot>=0)d.dispatch[slot]=value;else if(k==="solo") d.chooseRoute(value);else d.routes[k]=value;};
  const back=()=>{if(d.dispatch||orch)d.page="chat";d.role=null;d.publish();};
  const lead=!!d.dispatch&&slot<0;
  const services=slot>=0?[route.split(":")[0]]:lead?LEADS:Object.keys(PROVIDERS);
  const options=d.data.models.filter(m=>m.backend===d.filter);
  return v_flex().flex_1().min_h(0).px(d.w<470?12:26).pb(14)
    .child(h_flex().items_center().pt(10).gap(5).flex_none()
      .child(button("roles","","chevron-left",back,{tip:"返回"}))
      .child(line(orch?orch.title:slot>=0?"子任务 "+(slot+1)+" 的模型":d.dispatch?"主控模型":k==="solo"?"对话模型":ROLES[k]+"模型",17).font_semibold())
      .child(gap()).child(button("select","完成","check",back,{strong:true})))
    .child(subhead("服务"))
    .child(h_flex().gap(4).flex_wrap().flex_none().children(services.map(b=>
      button("filter-"+b,lead?AGENTS[b]:d.w<490&&b!==d.filter?"":PROVIDERS[b],provider(b,15),()=>{
        if(lead)d.selectLead(b);
        d.filter=b;
      },{on:d.filter===b,tip:PROVIDERS[b],off:lead&&d.data.health.some(s=>s.cmd===b&&!s.ok)}))))
    .child(subhead("模型"))
    .child(scroll("model-list-"+d.filter).gap(1).children(options.map((m,i)=>
      choice("mdl"+i,f===m,()=>set(routeForModel(d.data,route,m))).child(line(m.title.split(" · ").pop(),13).flex_1()).child(checked(f===m)))))
    .child(div().h(1).bg(t.border).flex_none().mt(8))
    .child(subhead("已选   "+caption(d.data,route)+(label?"   ·   思考强度   "+label:"")))
    .when(choices.length>0,el=>el.child(h_flex().gap(4).flex_wrap().flex_none().children(choices.map(o=>
      button("eff-"+o.effort,levels[o.effort]||o.effort,null,()=>set(o.route),{on:o.effort===current,border:true,h:28})))));
}
export function models(d) {
  if (!d.data?.models) return div();
  if (d.role) return modelList(d);
  const t=theme(),team=d.mode==="team",orch=d.mode==="orchestra"&&!!d.orchestra, routes=d.routes, current=presetName(d.data,routes);
  const orchRows=orch?[
    ["orch:plan_lead","方案起草",d.orchestra.plan_lead],
    ...d.orchestra.plan_critics.map((r,i)=>["orch:critic:"+i,"红队审查"+(i+1),r]),
    ["orch:lead","执行主控",d.orchestra.lead],
    ...d.orchestra.workers.map((w,i)=>["orch:worker:"+i,w.name,w.route]),
    ["orch:review","独立终审",d.orchestra.review],
    ["orch:fallback","备用兜底",d.orchestra.fallback],
  ]:[];
  const roles=team?Object.keys(routes):["solo"];
  return v_flex().flex_1().min_h(0).px(d.w<490?12:24).pb(14)
    .child(scroll("config-scroll").items_center().child(v_flex().max_w(700).w_full().pb(14).flex_none()
      .child(line(orch?"深度编排模型配置":team?"模型配置":d.dispatch?"主控模型":"对话模型",20).font_semibold().mt(12))
      .when(team,el=>el.child(subhead("快捷组合"))
        .child(h_flex().flex_wrap().gap(4).flex_none().children(d.data.presets.map(p=>{
          const name=p.name.split(" ").slice(1).join(" ");
          return button(p.id,name,null,()=>{d.routes={...p.routes};},{size:12,on:current===name,border:current!==name,tip:p.desc});
        }))))
      .child(subhead(orch?"各阶段与子代理工位模型":team?"各阶段使用的模型":"模型与推理强度"))
      .when(orch,el=>el.child(box().children(orchRows.map(([key,label,route],i)=>{
        const b=route.split(":")[0];
        return choice("orole"+i,false,()=>{d.role=key;d.filter=b;})
          .child(line(label,12.5,t.muted).w(d.w<440?70:86).flex_none())
          .child(provider(b)).child(line(caption(d.data,route),13).flex_1().font_medium())
          .when(d.w>525,x=>x.child(line(PROVIDERS[b],12,t.dim)))
          .child(line(effortLabel(d.data,route),12,t.muted)).child(glyph("chevron-right",13,t.dim)).tooltip(route);
      }))))
      .when(!orch,el=>el.child(box().children(roles.map((k,i)=>{
        const route=k==="solo"?d.route:routes[k], b=route.split(":")[0];
        return choice("role"+i,false,()=>{d.role=k;d.filter=b;})
          .child(line(ROLES[k]||(d.dispatch?"主控模型":"当前模型"),12.5,t.muted).w(d.w<440?56:74).flex_none())
          .child(provider(b)).child(line(caption(d.data,route),13).flex_1().font_medium())
          .when(d.w>525,x=>x.child(line(PROVIDERS[b],12,t.dim)))
          .child(line(effortLabel(d.data,route),12,t.muted)).child(glyph("chevron-right",13,t.dim)).tooltip(route);
      }))))
      .when(team||orch,el=>el.child(h_flex().items_center().mt(7).flex_none()
        .child(button("gate-setting",d.gate?"先确认方案":"自动实施",d.gate?"circle-check":"layers",()=>d.gate=!d.gate,{on:d.gate}))
        .child(gap()).child(button("set-global","同时设为全局组合",d.global?"circle-check":"square",()=>d.global=!d.global,{on:d.global}))))
      .child(subhead("本机服务 · 仅检测客户端，登录状态以实际调用为准"))
      .child(h_flex().gap(12).flex_wrap().flex_none().children(d.data.health.map(service=>h_flex().items_center().gap(5).flex_none()
        .child(div().size(6).rounded_full().bg(service.ok?"#27A477":t.dim)).child(line(PROVIDERS[service.cmd]+(service.ok?"":" 未安装"),11.5,t.muted))
        .tooltip(service.path||"未找到该服务"))))
      .when(!d.data.health.some(s=>s.ok),el=>el.child(line("请先安装并登录上方任一客户端。",12,t.muted).mt(10)))
      .when(d.data.health.some(s=>s.ok),el=>el
        .child(subhead((team||orch)?"用同一个客户端的默认模型完成所有阶段":"使用客户端默认模型"))
        .child(h_flex().flex_wrap().gap(6).flex_none().children(d.data.health.filter(s=>s.ok).map(s=>
          button("local-"+s.cmd,PROVIDERS[s.cmd],provider(s.cmd,14),()=>d.useLocal(s.cmd),
            {border:true,on:(orch?orchRows.every(r=>r[2]===s.cmd+":default"):roles.every(k=>(k==="solo"?d.route:routes[k])===s.cmd+":default")),tip:"使用本机默认模型，不指定型号"})))))
      .child(h_flex().mt(8).items_center().gap(5).flex_none()
        .child(button("recheck","重新检测",null,c=>d.load(d.detail?.id||"",c,true),{off:d.loading,tip:"重新载入配置，会还原未保存的设置"}))
        .child(line(d.missing().length?"当前缺少 "+d.missing().map(k=>PROVIDERS[k]||k).join("、"):"所需客户端已找到",11.5,t.dim)))))
    .child(h_flex().flex_none().gap(8).pt(9).items_center()
      .child(button("undo-config","还原",null,()=>d.resetConfig()))
      .child(gap())
      .when(team,el=>el.child(button("save-config","保存为项目默认",null,c=>d.request("save",c),{border:true,off:d.pending})))
      .when(orch,el=>el.child(button("save-orch-config","保存为项目默认",null,c=>d.saveOrchestra(c),{border:true,off:d.pending})))
      .child(button("config-ok","完成","check",c=>d.go("chat",c),{strong:true})));
}
export function conversationMenu(folder,i) {
  openOverlay({mod:"fg-new-menu",kind:"popup",width:222,props:{conversation:{folder,id:i.id,title:i.title}}});
}

export function history(d) {
  const t=theme(),q=d.search.value().trim().toLowerCase();
  const jobs=d.data?.jobs||[], job=i=>jobs.find(j=>j.run===i.id);
  const trash=d.data?.trash||[], inBin=d.hfilter==="trash";
  const list=inBin?trash.filter(i=>i.title.toLowerCase().includes(q)):(d.data?.items||[]).filter(i=>i.title.toLowerCase().includes(q) &&
    (d.hfilter==="all" || (d.hfilter==="running"?!!job(i):d.hfilter==="open" ? !["complete","cancelled"].includes(i.stage):d.hfilter===i.stage)));
  return v_flex().flex_1().min_h(0).px(d.w<450?14:28)
    .child(h_flex().mt(12).mb(12).items_center().flex_none().child(line("全部对话",20).font_semibold()).child(gap())
      .child(button("hist-new","新对话","square-pen",c=>d.newChat(c),{border:true})))
    .child(h_flex().h(36).rounded(10).px(10).gap(8).items_center().flex_none().bg(t.hover)
      .child(glyph("search")).child(Input.new(d.search).flex_1().min_w(0).text_size(13)))
    .child(h_flex().my(10).gap(4).flex_wrap().flex_none().children([["all","全部"],["running","运行与排队"+(jobs.length?" "+jobs.length:"")],["open","未结束"],["confirm","待确认"],["input","待回答"],["complete","已完成"],["trash","回收站"+(trash.length?" "+trash.length:"")]].map(([k,s])=>
      button("hf-"+k,s,null,()=>{if(k==="trash"||inBin)d.search.set_value("");d.hfilter=k;},{on:d.hfilter===k,h:27}))))
    .child(scroll("hist").pb(14).when(!list.length,el=>el.child(line(q?"没有匹配的对话":inBin?"回收站为空":"这里还没有对话",13,t.dim).mt(18)))
      .children(list.map(i=>inBin?
        h_flex().items_center().gap(10).h(58).px(10).flex_none()
          .child(glyph("archive"))
          .child(v_flex().flex_1().min_w(0).gap(4).child(line(i.title,14).tooltip(i.title))
            .child(line("删除于 "+stamp(i.at)+(i.ids.length>1?"   ·   "+i.ids.length+" 轮对话":""),11.5,t.dim)))
          .child(button("restore-"+i.key,"恢复",null,c=>d.recover(i.key,c),{border:true,off:d.pending||d.loading})):
        choice(i.id,d.detail?.id===i.id,c=>d.open(i.id,c)).h(58)
        .on_mouse_down("right",(_e,c)=>{c.stop_propagation();conversationMenu(d.folder,i);})
        .child(AGENTS[i.agent]?provider(i.agent,16):glyph(i.mode==="team"?"layers":"comment"))
        .child(v_flex().flex_1().min_w(0).gap(4).child(line(i.title,14)).child(line((i.agent==="dispatch"?"主控调度  ·  ":i.agent==="orchestra"?"深度编排  ·  ":AGENTS[i.agent]?AGENTS[i.agent]+"  ·  ":"")+MODES[i.mode]+"   ·   "+stamp(i.at),11.5,t.dim)))
        .child(line(job(i)?.queued?"排队中":job(i)?"运行中":PHASE[i.stage]||"已中断",12,["input","confirm"].includes(i.stage)?t.accent:t.dim))
        .child(button("menu-"+i.id,"•••",null,()=>conversationMenu(d.folder,i),{tip:"对话操作",h:26})))));
}
