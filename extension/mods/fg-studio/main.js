import { View, div } from "gpui-kit";
import { h_flex, v_flex, InputState, TextareaState, ScrollHandle } from "gpui-base";
import { appHome, theme, checking, exec, focused, panes, props, readTextFile, writeTextFile, nextCommand, notify, pickFiles, run, shared, setShared } from "herdr";
import { button, line, leaf, gap, glyph, MODES, PHASE, ROLES, LEADS, showLatest } from "./ui.js";
import { modes, models, history, references, conversationMenu } from "./pages.js";
import { toggleActivity } from "./activity.js";
import { answerText } from "./question.js";
import { binChanged, background, publish, restore, draftKey, unsent } from "./workspace.js";
import { initTimers, timers, offerTimer, openTimers, refreshTimers } from "./schedules.js";
import { chat, initComposer, measureTranscript, prepareTranscript } from "./chat.js";
import { cloneOrchestra } from "./orchestra.js";

const FLOW=appHome()+"/data/fg-studio/engine/flow";
const SOLO={codex:"codex:default",agy:"agy:default",claude:"claude:default",gemini:"gemini:default"};

export default class Studio extends View {
  init(_props,cx) {
    const p=props()||{};
    this.folder=p.folder||"";
    this.uid=p.uid;
    this.tab=null;
    this.source=p.source||"";
    this.w=700; this.h=550;
    this.page="chat"; this.hfilter="all"; this.filter="codex";
    this.mode=this.source?"ask":"team"; this.gate=true; this.routes={}; this.route=SOLO[this.source]||SOLO.codex;
    this.dispatch=null;this.dispatchRounds=1;this.childKey="";this.unfolded={};this.childDrafts={};
    this.childInput=TextareaState.new({placeholder:"只追问这个子任务…",rows:2});
    this.childInput.on("change",(_e,c)=>{if(this.childKey)this.childDrafts[this.childKey]=this.childInput.value();c.notify();});
    this.orchestra=null;this.orchOpen={};this.orchNudgeId="";this.orchRedebate=false;this.orchSteerTarget="all";
    this.orchWorkerName=InputState.new({placeholder:"自定义工位名"});
    this.orchWorkerName.on("change",(_e,c)=>c.notify());
    this.orchNudgeInput=TextareaState.new({placeholder:"输入对该工位的纠偏指令…",rows:2});
    this.orchNudgeInput.on("change",(_e,c)=>c.notify());
    this.orchSteerInput=InputState.new({placeholder:"执行中中途插话引导（Enter 发送，不打断写文件）…"});
    this.orchSteerInput.on("change",(_e,c)=>c.notify());
    this.orchSteerInput.on("submit",(_e,c)=>{this.orchestraSteer(c);c.notify();});
    this.agents={};this.parallel=null;this.refs=[];
    this.blank="";this.drafts={}; this.files=[]; this.job={}; this.epoch=0;
    this.input=TextareaState.new({placeholder:"描述任务或提出问题…",rows:3});
    initComposer(this);
    this.binStamp=shared("fg-studio.binChange")?.stamp;
    this.input.on("change",(_e,c)=>{
      if(this.hideBlank&&this.hideBlank===this.blank&&this.input.value()){
        this.hideBlank="";this.publish();
      }
      c.notify();
    });
    this.answer=TextareaState.new({placeholder:"直接回答，或为选项补充说明…",rows:2});
    this.answer.on("change",(_e,c)=>c.notify());
    this.answerIndex=-1;this.answers={};this.ending=false;
    this.search=InputState.new({placeholder:"搜索当前项目的对话"});
    this.search.on("change",(_e,c)=>c.notify());
    this.scroll=ScrollHandle.new();
    this.measureScroll=ScrollHandle.new();
    this.traceOpen={};
    initTimers(this);
    if(checking())return;
    // The pane is created before Herdr has switched focus to the new tab.
    // Resolve its saved identity first and only fall back to a newly shown pane.
    const identify=c=>{
      const own=panes().filter(v=>v.mod==="fg-studio");
      const known=own.find(v=>this.uid && shared("fg-studio.nav."+v.tab)?.uid===this.uid);
      const current=own.find(v=>v.focused&&!shared("fg-studio.nav."+v.tab)?.uid);
      this.tab=known?.tab||current?.tab;
      if(this.tab){this.publish();c.notify();}
    };
    cx.timer.after(90,identify);
    this.identify=identify;
    const last=panes().filter(v=>v.mod==="fg-studio").map(v=>shared("fg-studio.nav."+v.tab))
      .find(nav=>this.uid && nav?.uid===this.uid);
    if(last?.folder){
      this.folder=last.folder;this.source=last.source||"";
    }
    this.load(last?last.selected||"":p.selected||(p.fresh?"":"active"),cx,true);
    cx.timer.every(4200,c=>background(this,c));
    cx.timer.every(7500,c=>{if(this.tab===focused()?.tab)refreshTimers(this,c);});
    cx.timer.every(850,c=>this.poll(c));
    cx.spawn(async c=>{
      for(;;) {
        const cmd=await nextCommand();
        if(cmd==="changed"){binChanged(this,c);continue;}
        if(this.tab!==focused()?.tab || cmd==="focus") continue;
        if(cmd==="manage"&&this.detail) {
          const item=this.data.items.find(i=>i.id===this.detail.id);
          if(item)conversationMenu(this.folder,item);
        }
        if(cmd==="trash"){this.search.set_value("");this.hfilter="trash";this.go("history",c);}
        if(cmd==="new") this.newChat(c);
        if(cmd==="timers")openTimers(this,c);
        if(cmd==="dispatch"&&!this.detail&&!this.busy())this.pickAgent("dispatch",c);
        if(cmd.startsWith("lead-")&&this.page==="chat")this.selectLead(cmd.slice(5));
        if(cmd==="orchestra"&&!this.detail&&!this.busy())this.pickAgent("orchestra",c);
        if(cmd==="parallel"&&!this.detail&&!this.busy())this.pickAgent("parallel",c);
        if(cmd.startsWith("agent-")&&(!this.detail||this.detail.stage==="complete")&&!this.busy()){
          const name=cmd.slice(6);
          if(name==="team"||Object.hasOwn(SOLO,name))this.pickAgent(name,c);
        }
        if(cmd==="navigate") {
          const to=shared("fg-studio.destination");
          if(to&&to.tab===this.tab){
            setShared("fg-studio.destination",null);
            this.navigate(to,c);
          }
        }
        if(cmd==="activity" && this.page==="chat") toggleActivity(this);
        if(cmd==="reference"||cmd==="review") this.fromPanel(cmd,c);
        if(cmd==="open") this.open(shared("fg-studio.pick"),c);
        if(["models","modes","history","chat"].includes(cmd)) this.go(cmd,c);
        if(cmd==="refresh") this.load(this.detail?.id||"",c,true);
        if(cmd==="latest" && this.data?.items.length) this.open(this.data.items[0].id,c);
        c.notify();
      }
    });
  }
  fromPanel(cmd,c) {
    if(this.pending || this.loading || this.busy()) {
      notify({title:"当前项目正在处理任务",body:"完成后即可添加参考文件或发起审查。"});return;
    }
    const ref=shared("fg-studio.reference");
    if(cmd==="reference"&&(!ref?.file||ref.tab!==this.tab||ref.root!==this.folder))return;
    if(this.detail?.dispatch||this.detail && (cmd==="review" || !["confirm","complete"].includes(this.detail.stage)))
      this.changeDetail(null);
    this.go("chat",c);
    if(cmd==="review"){
      this.mode="ask";this.dispatch=null;this.parallel=null;this.refs=[];
      const draft=this.input.value().trim();
      this.input.set_value((draft?draft+"\n":"")+"请只读审查当前项目未提交的更改，按严重程度列出潜在问题、文件位置和验证建议。");
    } else {
      this.files=[...new Set([...this.files,ref.file])];
      setShared("fg-studio.reference",null);
    }
    this.input.focus();
  }
  busy() { return !!this.job.busy; }
  live() { return this.busy() && (this.follow || this.detail?.id===this.job.run); }
  soloReply() { return this.detail && this.detail.mode!=="team" && this.detail.stage==="complete"; }
  publish() { publish(this); }
  agentRoute(b) {
    return this.agents?.[b]||(this.route?.startsWith(b+":")?this.route:SOLO[b]);
  }
  selectLead(backend) {
    if(!this.dispatch||this.detail||this.pending||!LEADS.includes(backend))return;
    if(this.data?.health?.some(s=>s.cmd===backend&&!s.ok))return;
    // Children keep their own full routes, including when using the same client.
    if(this.route?.startsWith(backend+":"))return;
    this.chooseRoute(this.agentRoute(backend));
  }
  pickAgent(b,c) {
    this.picker=null;
    const current=this.route?.split(":")[0];
    if(current)this.agents[current]=this.route;
    if(b==="orchestra"){
      if(this.detail)return;
      this.dispatch=null;this.parallel=null;this.source="";this.mode="orchestra";
      this.orchestra=this.orchestra||cloneOrchestra(this.data?.orchestra);
      this.gate=this.orchestra?.plan_gate??true;
      this.publish();c.notify();return;
    }
    if(b==="dispatch"){
      if(this.detail)return;
      if(this.dispatch)return;
      const available=LEADS.filter(k=>this.data?.health?.some(s=>s.cmd===k&&s.ok));
      const lead=available[0]||LEADS[0], first=available.find(k=>k!==lead)||lead;
      this.parallel=null;this.refs=[];this.mode="ask";this.source=lead;this.route=this.agentRoute(lead);
      this.dispatch=[this.agentRoute(first)];this.dispatchRounds=1;
      this.publish();c.notify();return;
    }
    this.dispatch=null;
    if(b==="parallel"){
      if(this.detail)return;
      this.parallel=this.parallel?null:(this.mode==="team"?[]:[current]);
      if(this.parallel){this.mode="ask";this.refs=[];}
      else if(!this.source)this.mode="team";
    }else if(b==="team"){
      if(this.mode!=="team")this.gate=true;
      this.mode="team";this.source="";this.parallel=null;
    }else if(this.parallel){
      this.parallel=this.parallel.includes(b)?this.parallel.filter(k=>k!==b):[...this.parallel,b];
    }else{
      if(this.mode==="team"||this.mode==="orchestra"||b!==current)this.mode="ask";
      this.route=this.agentRoute(b);this.source=b;this.refs=[];
    }
    this.publish();c.notify();
  }
  handoff(c) {
    this.pickAgent("team",c);
    if(!this.input.value().trim())this.input.set_value("请综合这些对话的结论，核对分歧，先给出一份可执行的方案。");
    this.go("references",c);
  }
  chooseRoute(route) {
    this.route=route;this.source=route.split(":")[0];this.agents[this.source]=route;
    this.publish();
  }
  resetConfig() {
    if(!this.data)return;
    this.routes={...(this.detail?.routes||this.data.routes)};
    this.orchestra=cloneOrchestra(this.detail?.orchestra?.config||this.data.orchestra);
    this.gate=this.detail?.gate??(this.mode==="orchestra"?this.orchestra?.plan_gate:this.data.gate)??true;
    this.route=this.detail?.route||SOLO[this.source]||this.routes.build||SOLO.codex;
    this.global=false;
  }
  missing() {
    if(!this.data?.health)return [];
    const required=this.dispatch?[this.route,...this.dispatch]:this.parallel?this.parallel.map(k=>this.agentRoute(k)):this.mode==="orchestra"&&this.orchestra?[this.orchestra.plan_lead,...this.orchestra.plan_critics,this.orchestra.lead,...this.orchestra.workers.flatMap(w=>w.sub_route?[w.route,w.sub_route]:[w.route]),this.orchestra.review]:this.mode==="team"?[this.routes.plan,this.routes.build,this.routes.review]:[this.route];
    return [...new Set(required.filter(Boolean).map(v=>v.split(":")[0]))]
      .filter(b=>!this.data.health.some(s=>s.cmd===b&&s.ok));
  }
  useLocal(backend) {
    const route=backend+":default";
    if(this.mode==="orchestra"&&this.orchestra){
      this.orchestra.plan_lead=route;
      this.orchestra.plan_critics=this.orchestra.plan_critics.map(()=>route);
      this.orchestra.lead=route;
      this.orchestra.workers=this.orchestra.workers.map(w=>({...w,route,sub_route:""}));
      this.orchestra.review=route;
      this.orchestra.fallback=route;
      this.gate=true;
      return;
    }
    if(this.mode==="team") {
      this.routes=Object.fromEntries(Object.keys(this.routes).map(k=>[k,route]));
      this.gate=true;
    }
    if(this.mode!=="team")this.chooseRoute(route);
  }
  changeDetail(detail,target=null) { return restore(this,detail,target); }
  navigate(to,c) {
    if(this.pending){notify({title:"正在发送，请稍后再切换"});return;}
    const folder=to.folder||this.folder;
    if(!folder){run("fg-rail.desk-folder");return;}
    const draft=to.draft;
    if(draft&&draft!==this.blank&&!this.drafts[draftKey(folder,draft)]){
      notify({title:"此草稿已关闭"});return;
    }
    const same=folder===this.folder;
    if(same&&draft&&draft===this.blank){this.epoch++;this.measuring=null;this.loading=false;this.go("chat",c);this.input.focus();return;}
    const id=to.id||"";
    const fresh=!id&&!draft;
    // Keep the current page intact until the destination is ready. In particular,
    // opening a history row must not briefly reveal the previous conversation.
    this.load(id,c,!same||!this.data,{folder,id,draft,fresh,source:to.source||"",fromPage:this.page});
  }
  go(page,c) {
    if(page!=="timers"&&(this.page==="timers"||this.timerForm?.inline))this.timerForm=null;
    this.page=page;this.role=null;this.cancelling=false;this.extras=false;this.picker=null;
    if((page==="history"||page==="references")&&!this.pending) this.load(this.detail?.id||"",c);
    this.publish();c.notify();
  }
  recover(key,c) {
    if(this.pending||this.loading)return;
    this.pending=true;
    c.spawn(async ctx=>{
      try{
        const result=await this.bridge("restore",key);
        this.hfilter="all";this.search.set_value("");
        setShared("fg-studio.binChange",{folder:this.folder,ids:result.ids,restored:true,stamp:Date.now()+"-"+key});
        notify({title:"对话已恢复",body:"已放回原项目。"});
      }catch(e){this.error=String(e.message||e);}
      finally{this.pending=false;binChanged(this,ctx);ctx.notify();}
    });
  }
  newChat(c) { this.navigate({folder:this.folder},c); }
  open(id,c) { if(id)this.navigate({folder:this.folder,id},c); }
  async bridge(op,key="",folder=this.folder) {
    const out=await exec(FLOW,["desktop",op,folder,key],{timeout:16000});
    if(!out.stdout)throw Error(out.stderr?.trim()||"无法连接本地工作流");
    const info=JSON.parse(out.stdout);
    if(info.problem)throw Error(info.problem);
    return info;
  }
  load(id,c,full=false,target=null) {
    const folder=target?.folder||this.folder;
    if(!folder)return;
    const epoch=++this.epoch;
    this.measuring=null;
    this.loading=true;
    c.spawn(async ctx=>{
      try {
        const info=await this.bridge(full||!this.data?"load":"sync",id,folder);
        if(this.epoch!==epoch)return;
        if(target?.fromPage||this.page==="chat")await prepareTranscript(this,info,epoch,ctx);
        if(this.epoch!==epoch)return;
        if(target?.fromPage){
          if(this.page!==target.fromPage)return;
          this.follow=false;this.cancelling=false;
          this.page="chat";this.role=null;this.extras=false;
        }
        this.data=full?info:{...this.data,...info};
        this.data.jobs=info.jobs||[];
        this.job=info.detail&&info.job?.run===info.detail.id?info.job:{};
        if(!this.busy())this.stopping=false;
        const was=this.detail?.token;
        const changed=this.changeDetail(info.detail||null,{...target,folder:info.folder});
        if(changed)this.timerForm=null;
        if(this.measuring)[this.scroll,this.measureScroll]=[this.measureScroll,this.scroll];
        if(!changed&&this.detail?.route&&was!==this.detail.token&&this.detail.mode!=="team"){
          this.mode=this.detail.mode;this.route=this.detail.route;
          this.source=this.route.split(":")[0];this.agents[this.source]=this.route;
        }
        if(!this.busy())this.pendingText=null;
        if(full&&!changed&&!this.dispatch)this.resetConfig();
        if(!this.busy())this.follow=false;
        this.error=info.warning||(!info.detail?.blockedTool&&((info.detail&&this.job.run===info.detail.id)||(!info.detail&&!this.job.run))?this.job.error||"":"");
        this.publish();
        if(target?.fresh&&!this.detail&&this.page==="chat")this.input.focus();
        // Explicit navigation includes clicking the already selected chat.
        // A background sync alone should never reset a reader's position.
        if(this.detail&&this.page==="chat"&&(changed||target?.id||target?.sent))showLatest(this);
      } catch(e) {
        if(this.epoch===epoch){
          this.error=String(e.message||e);
          if(folder!==this.folder)this.error="未能打开 "+leaf(folder)+"，仍在原项目。"+this.error;
        }
      } finally {
        if(this.epoch===epoch){this.measuring=null;this.loading=false;ctx.notify();}
      }
    });
  }
  poll(c) {
    if(!this.tab)this.identify(c);
    binChanged(this,c);
    if(this.tab && this.data && shared("fg-studio.nav."+this.tab)?.unsent!==unsent(this))this.publish();
    if(this.polling||this.pending||this.loading||!this.data)return;
    const active=this.data.jobs||[];
    if(!active.length&&!this.busy()&&(this.tab!==focused()?.tab||Date.now()-(this.lastPoll||0)<3900))return;
    this.lastPoll=Date.now();this.polling=true;
    const epoch=this.epoch, old=this.job;
    c.spawn(async ctx=>{
      try {
        const raw=await readTextFile(this.data.jobPath);
        if(epoch!==this.epoch||this.pending||!raw)return;
        const latest=JSON.parse(raw);
        const rows=latest.jobs||[latest], running=rows.filter(j=>j.busy);
        const missed=rows.filter(j=>j.schedule&&j.run&&!j.busy&&!this.data.scheduledKeys?.includes(j.key)
          &&!this.data.trash?.some(entry=>entry.ids.includes(j.run)));
        if(missed.length&&this.tab===focused()?.tab){
          const attention=missed.some(j=>j.needsAttention||j.error);
          notify({title:leaf(this.folder),body:attention?"定时任务需要处理，请查看运行记录":"定时任务已完成"});
        }
        // Refresh the selected thread only. A sibling finishing, failing or
        // asking for input must never take over a draft or a different chat.
        const run=this.follow?old.run:this.detail?.id;
        const job=run?rows.find(j=>j.run===run)||{}:{};
        const signature=jobs=>jobs.map(j=>j.key+(j.queued?"/q":"")+(j.permission?.id||"")).join(".");
        for(const before of active){
          if(before.run===run&&this.tab===focused()?.tab)continue;
          const end=rows.find(j=>j.key===before.key);
          if(end?.permission&&end.permission.id!==before.permission?.id){
            notify({title:leaf(this.folder),body:"AGY 正在等待你确认工具权限"});
          }else if(end&&!end.busy){
            const title=this.data.items.find(i=>i.id===before.run)?.title||leaf(this.folder);
            notify({title,body:end.waiting?"任务需要你回答":end.needsAttention?"定时任务等待确认":end.error?"任务已暂停":"对话有新进展"});
          }
        }
        if(missed.length||signature(running)!==signature(active)||job.busy!==old.busy||job.key!==old.key||
           (job.busy&&(job.dispatch||job.mode==="orchestra")&&Date.now()-(this.checked||0)>1700)||job.started!==old.started||job.stage!==old.stage||
           (running.length&&Date.now()-(this.checked||0)>15000)) {
          this.checked=Date.now();
          this.load(run||"",ctx);
        }else if(job.busy){
          this.job=job;ctx.notify();
        }
      }catch(e){if(this.epoch===epoch&&!this.pending)this.load(this.detail?.id||"",ctx);}
      finally {this.polling=false;}
    });
  }
  saveOrchestra(c) {
    if(!this.data||!this.orchestra||this.pending||this.loading)return;
    const nonce=this.data.nonce;
    const cfg={...this.orchestra,plan_gate:this.gate};
    const req={action:"save_orchestra",config:cfg,global:!!this.global};
    this.pending=true;this.error="";
    c.spawn(async ctx=>{
      try{
        await writeTextFile(this.data.data+"/"+nonce+".json",JSON.stringify(req),null);
        const r=await this.bridge("request",nonce);
        this.data.orchestra=cloneOrchestra(r.config||cfg);
        this.orchestra=cloneOrchestra(r.config||cfg);
        this.global=false;
        notify({title:"已保存深度编排默认配置",level:"success"});
      }catch(e){this.error=String(e.message||e);}
      finally{this.pending=false;ctx.notify();}
    });
  }
  orchestraSteer(c) {
    if(this.detail?.mode!=="orchestra"||!this.live()||this.pending||this.loading||this.stopping)return;
    const text=(this.orchSteerInput?.value()||"").trim();
    if(!text)return;
    const id=this.detail.id,nonce=this.data.nonce;
    const target=this.orchSteerTarget||"all";
    const req={action:"orchestra_control",op:"steer",workerId:target,text,key:this.job.key,id,token:this.detail.token};
    this.pending=true;this.error="";
    c.spawn(async ctx=>{
      try{
        await writeTextFile(this.data.data+"/"+nonce+".json",JSON.stringify(req),null);
        await this.bridge("request",nonce);
        this.orchSteerInput.set_value("");
        notify({title:"已发送中途引导",body:"将在当前交接节点与后续工位自动生效",timeout:1800});
        this.pending=false;
        this.load(id,ctx);
      }catch(e){this.error=String(e.message||e);}
      finally{this.pending=false;ctx.notify();}
    });
  }
  orchestraControl(op,workerId,c) {
    if(this.detail?.mode!=="orchestra"||this.pending||this.loading)return;
    const id=this.detail.id,nonce=this.data.nonce;
    const text=op==="nudge"?this.orchNudgeInput.value().trim():"";
    const req={action:"orchestra_control",op,workerId,text,executionId:this.detail.orchestra.board.execution_id,key:this.job.key,id,token:this.detail.token};
    this.pending=true;this.error="";
    c.spawn(async ctx=>{
      try{
        await writeTextFile(this.data.data+"/"+nonce+".json",JSON.stringify(req),null);
        await this.bridge("request",nonce);
        if(op==="nudge"){this.orchNudgeId="";this.orchNudgeInput.set_value("");}
        this.pending=false;
        this.load(id,ctx);
      }catch(e){this.error=String(e.message||e);}
      finally{this.pending=false;ctx.notify();}
    });
  }
  member(op,index,c) {
    if(!this.detail?.dispatch||this.pending||this.loading)return;
    const id=this.detail.id,key=id+"-"+index,nonce=this.data.nonce;
    const text=op==="ask"?this.childInput.value().trim():"";
    const req={action:"dispatch",op,index,text,key:this.job.key,id,token:this.detail.token};
    this.pending=true;this.error="";
    c.spawn(async ctx=>{
      try{
        await writeTextFile(this.data.data+"/"+nonce+".json",JSON.stringify(req),null);
        const r=await this.bridge("request",nonce);
        if(op==="ask"&&this.childKey===key&&this.childInput.value().trim()===text){
          this.childKey="";delete this.childDrafts[key];this.childInput.set_value("");
        }
        this.pending=false;
        if(r.opened)this.open(r.opened,ctx);
        else this.load(id,ctx);
      }catch(e){this.error=String(e.message||e);}
      finally{this.pending=false;ctx.notify();}
    });
  }
  request(action,c,intent="send") {
    if(this.pending||this.loading||!this.data||(!["save","stop","tool_permission"].includes(action)&&this.busy()))return;
    if(action==="start"&&this.parallel&&this.parallel.length<2)return;
    const text=this.input.value().trim();
    const sends=["start","follow","reply","feedback"].includes(action);
    if(sends&&!text&&intent!=="schedule")return;
    const detail=this.detail;
    const approveNote=action==="approve"&&detail?.mode==="orchestra"&&Boolean(text||this.files.length);
    const req={action,key:this.job.key,mode:this.mode,route:this.route,routes:this.routes,gate:this.gate,global:!!this.global,
      text:(sends||approveNote)?text+(this.files.length?"\n\n参考本机文件：\n"+this.files.join("\n"):""):"",
      replaceRoutes:["resume","approve","feedback"].includes(action) && !!detail?.routes && Object.keys(this.routes).some(k=>this.routes[k]!==detail.routes[k])};
    if(this.mode==="orchestra"||detail?.mode==="orchestra"){
      req.config=this.orchestra?{...this.orchestra,plan_gate:this.gate}:undefined;
      req.replaceConfig=["resume","approve","feedback"].includes(action)&&!!detail?.orchestra&&JSON.stringify(req.config)!==JSON.stringify(detail.orchestra.config);
      if(action==="feedback")req.redebate=!!this.orchRedebate;
    }
    if(action==="start"){
      req.draft=this.blank;
      if(this.dispatch){
        if(!this.dispatch.length||this.missing().length||this.data.core===false)return;
        req.mode="ask";
        req.delegates=[...this.dispatch];
        req.rounds=this.dispatchRounds||1;
      }
      if(this.mode==="orchestra"&&(!this.orchestra||this.missing().length))return;
      if(this.parallel){
        req.action="parallel";req.mode="ask";req.parallel=this.parallel.map(b=>this.agentRoute(b));
      }
    }else if(detail){req.id=detail.id;req.token=detail.token;}
    if(["start","follow"].includes(action)&&(this.mode==="team"||this.mode==="orchestra"))req.refs=[...(this.refs||[])];
    if(intent==="plain")req.plainMessage=true;
    else if(["start","follow","reply"].includes(action)&&offerTimer(this,c,req,action,intent==="schedule"))return;
    if(action==="tool_permission"){
      const p=this.job.permission;
      if(!this.live()||this.stopping||!p||p.id!==intent.id||p.decision||this.job.run!==detail?.id)return;
      req.permissionId=p.id;req.decision=intent.decision;
    }else if(["ask","edit"].includes(detail?.mode)||["ask","edit"].includes(req.mode)){
      if(req.route?.startsWith("agy:")&&!req.delegates&&!req.parallel)req.interactiveTools=true;
      if(action==="resume"&&intent==="localRetry")req.localRetry=true;
    }
    if(["answer","allow_once","decline","end_input"].includes(action)){
      if(!detail?.question)return;
      req.questionId=detail.question.id;
      if(action==="answer"){
        req.text=answerText(this);
        if(!req.text)return;
      }
      req.replaceRoutes=!!detail.routes&&Object.keys(this.routes).some(k=>this.routes[k]!==detail.routes[k]);
    }
    if(action==="resume"&&detail?.stage==="paused")req.text=answerText(this);
    const nonce=this.data.nonce;
    this.pending=true;this.error="";this.cancelling=false;
    c.spawn(async ctx=>{
      try {
        await writeTextFile(this.data.data+"/"+nonce+".json",JSON.stringify(req),null);
        const result=await this.bridge("request",nonce);
        if(action==="save"){
          this.data.gate=this.gate;this.data.routes={...this.routes};this.global=false;
          this.go("chat",ctx);notify({title:"已保存项目默认配置",level:"success"});
        } else if(action==="stop") {
          this.stopping=!!result.stopping;
        } else if(action==="tool_permission"){
          if(this.job.permission?.id===req.permissionId)this.job.permission.decision=req.decision;
        } else if(action==="end_blocked"){
          this.load(detail.id,ctx);
        } else {
          this.job=result;this.follow=true;this.stopping=false;this.checked=Date.now();
          this.data.jobs=[result,...(result.siblings||[]),...(this.data.jobs||[]).filter(j=>j.run!==result.run)];
          if(result.warning)notify({title:"部分任务未启动",body:result.warning,level:"error"});
          if(sends||approveNote){this.input.set_value("");this.files=[];this.pendingText=req.text;}
          this.orchRedebate=false;
          this.dispatch=null;this.parallel=null;this.refs=[];
          this.publish();
          if(result.run&&this.data.jobPath)this.load(result.run,ctx,false,{sent:sends});
        }
      } catch(e) {this.error=String(e.message||e);}
      finally {this.pending=false;ctx.notify();}
    });
  }
  attach(c) {
    this.extras=false;
    const epoch=this.epoch;
    c.spawn(async ctx=>{
      try {
        const files=await pickFiles({prompt:"添加参考文件",multiple:true});
        if(epoch===this.epoch&&files?.length){
          this.files=[...new Set([...this.files,...files])];
          if(this.hideBlank===this.blank){this.hideBlank="";this.publish();}
        }
      } catch(e){this.error=String(e.message||e);}
      ctx.notify();
    });
  }
  render() {
    const t=theme(), back=this.page!=="chat",small=this.w<460;
    const body={models,modes,history,chat,references,timers}[this.page];
    const jobs=this.data?.jobs||[];
    const title=leaf(this.folder), thread=this.data?.items?.find(i=>i.id===this.detail?.id);
    return v_flex().relative().size_full().min_w(0).min_h(0).bg(t.background).text_color(t.foreground).text_size(13)
      .id("studio").on_size_change((sz,c)=>{if(this.w!==sz.width||this.h!==sz.height){this.w=sz.width;this.h=sz.height;c.notify();}})
      .when(!!this.measuring,e=>e.child(measureTranscript(this)))
      .child(h_flex().items_center().px(12).h(46).flex_none().gap(3)
        .when(back,el=>el.child(button("back",small?"":"返回","chevron-left",c=>this.go("chat",c),{tip:"返回对话"})))
        .when(!back,el=>el.child(button("project",title.length>20?title.slice(0,19)+"…":title,"folder",()=>run("fg-rail.desk-folder"),{arrow:true,tip:this.folder||"选择项目",color:t.foreground})))
        .when(!back&&!small&&!!thread,e=>e.child(glyph("chevron-right",12,t.dim)).child(line(thread.title,12.5,t.muted).pl(5).flex_1().tooltip(thread.title)))
        .when(back||small||!thread,e=>e.child(gap()))
        .when(!back&&jobs.length>0,el=>el.child(button("live",small?String(jobs.length):jobs.length+" 项任务",glyph("spinner",14,t.accent).spin(950),
          c=>{this.hfilter="running";this.search.set_value("");this.go("history",c);},{tip:"查看正在运行和排队的任务"})))
        .when(!back&&!!this.data,el=>el.child(button("timers",this.w<440?"":this.w<565?"定时":"定时任务","calendar",c=>openTimers(this,c),{tip:"定时任务 · 管理本项目计划与运行记录"})))
        .when(!back,el=>el.child(button("history","","clock",c=>{this.hfilter="all";this.go("history",c);},{tip:"全部对话"})))
        .child(button("config","","sliders",c=>this.go("models",c),{tip:"模型配置",on:this.page==="models"}))
        .child(button("new","","square-pen",c=>this.newChat(c),{tip:"新对话"})))
      .when(Boolean(this.error),el=>el.child(v_flex().mx(15).p(10).bg(t.hover).rounded(10).flex_none()
        .child(div().text_size(12).text_color(t.muted).child(this.error.slice(0,230)))
        .child(h_flex().items_center().gap(4).mt(4)
          .child(button("reload","重新载入",null,c=>this.load(this.detail?.id||"",c,true),{border:true}))
          .when(!!this.data&&this.page!=="models",x=>x.child(button("repair","模型配置","sliders",c=>this.go("models",c))))
          .when(!this.data||!small,x=>x.child(button("switch","打开项目",null,()=>run("fg-rail.desk-folder"))))
          .child(gap()).child(button("dismiss","","x",()=>this.error="",{tip:"收起提示"})))))
      .when(!this.data&&!checking(),el=>el.child(v_flex().flex_1().items_center().justify_center().gap(12)
        .when(this.loading,x=>x.child(glyph("spinner",18).spin(950)))
        .when(!this.loading,x=>x.child(button("begin","打开项目","folder-plus",()=>run("fg-rail.desk-folder"),{strong:true})))))
      .when(!!this.data||checking(),el=>el.child(body(this)));
  }
}
