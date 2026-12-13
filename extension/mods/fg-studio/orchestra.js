import { div } from "gpui-kit";
import { h_flex, v_flex, Input, Textarea, TextView } from "gpui-base";
import { theme, notify } from "herdr";
import { inlineActivity, liveTurn } from "./activity.js";
import { questionPanel } from "./question.js";
import { AGENTS, PHASE, button, caption, effortLabel, elapsed, gap, glyph, line, provider, threadView, stamp } from "./ui.js";

const WORKER_STATES = {
  pending: "待派发",
  checking: "待核验",
  input: "待回答",
  running: "执行中",
  delegating: "部门分派中",
  done: "已完成",
  stopped: "已停止",
  failed: "未完成",
};

const AUDIT_VERDICT = {
  approve: ["已通过", "#259673"],
  revise: ["需返工", "#D97731"],
  escalate: ["重大疑难", "#D95240"],
  needs_input: ["待回答", "#256AD5"],
};

const DECISION_TAG = {
  approved: "已确认",
  automatic: "自动实施",
  feedback: "已修订",
  cancelled: "已取消",
};

const para = (text, color) => div().w_full().text_size(13).text_color(color).line_height("21px").child(String(text || ""));
const md = (key, text) => TextView.markdown("orch-" + key, String(text || "")).raw_html(false).selectable(true).w_full().text_size(14);
const shortModel = (data, route, max = 16) => {
  const s = caption(data, route);
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
};

export function cloneOrchestra(cfg) {
  if (!cfg) return null;
  return {
    plan_lead: cfg.plan_lead,
    plan_critics: [...(cfg.plan_critics || [])],
    plan_debate_rounds: Math.max(1, Math.min(3, Number(cfg.plan_debate_rounds || 2))),
    lead: cfg.lead,
    allow_dynamic_workers: Boolean(cfg.allow_dynamic_workers),
    workers: (cfg.workers || []).map(w => ({ ...w, can_delegate: Boolean(w.can_delegate), sub_route: w.sub_route || "" })),
    review: cfg.review,
    fallback: cfg.fallback,
    plan_gate: cfg.plan_gate !== false,
  };
}

function modelPill(d, id, prefix, route, roleKey, opts = {}) {
  const t = theme(), b = (route || "codex:default").split(":")[0];
  const level = effortLabel(d.data, route);
  const effTag = level ? " · " + level : "";
  const label = (prefix ? prefix + " · " : "") + shortModel(d.data, route, opts.max || 16) + effTag;
  return button(
    id,
    label,
    provider(b, 14),
    c => {
      d.go("models", c);
      d.role = roleKey;
      d.filter = b;
    },
    { arrow: true, h: 27, size: 12, color: t.foreground, on: opts.on, border: opts.border ?? true, tip: (prefix || "模型") + " · " + route },
  );
}

function nextWorkerId(workers, base) {
  const clean = (base || "worker").toLowerCase().replace(/[^a-z0-9_-]/g, "") || "worker";
  const used = new Set(workers.map(w => w.id));
  if (!used.has(clean)) return clean;
  for (let i = 2; i < 20; i++) {
    if (!used.has(clean + i)) return clean + i;
  }
  return "w" + Date.now().toString(36).slice(-4);
}

export function orchestraRoster(d) {
  const t = theme(), cfg = d.orchestra;
  if (!cfg) return div();
  const available = (d.data?.health || []).filter(s => s.ok).map(s => s.cmd);
  const defaultRoute = kind => {
    const order = kind === "doc" || kind === "research"
      ? ["agy", "gemini", "claude", "codex"] : ["codex", "claude", "agy", "gemini"];
    const backend = order.find(b => available.includes(b)) || order[0];
    return d.agentRoute(backend);
  };
  const addCritic = () => {
    if (cfg.plan_critics.length >= 2) return;
    const alt = available.find(b => !cfg.plan_critics.some(r => r.startsWith(b + ":")));
    cfg.plan_critics.push(alt ? d.agentRoute(alt) : cfg.plan_critics[0]);
  };
  const addTemplate = tpl => {
    if (cfg.workers.length >= 4) return;
    const id = nextWorkerId(cfg.workers, tpl.id);
    cfg.workers.push({
      id,
      name: tpl.name,
      kind: tpl.kind,
      route: defaultRoute(tpl.kind),
      writable: tpl.writable,
      can_delegate: Boolean(tpl.can_delegate),
      sub_route: "",
    });
  };
  const addCustom = () => {
    if (cfg.workers.length >= 4) return;
    const raw = (d.orchWorkerName?.value() || "").trim();
    if (!raw) return;
    const id = nextWorkerId(cfg.workers, "role");
    cfg.workers.push({
      id,
      name: raw.slice(0, 20),
      kind: "custom",
      route: defaultRoute("code"),
      writable: true,
      can_delegate: false,
      sub_route: "",
    });
    d.orchWorkerName.set_value("");
  };
  const templates = d.data?.workerTemplates || [
    { id: "backend", name: "后端实现", kind: "code", writable: true, can_delegate: true },
    { id: "report", name: "汇报撰写", kind: "doc", writable: true, can_delegate: false },
    { id: "frontend", name: "前端实现", kind: "code", writable: true, can_delegate: true },
    { id: "test", name: "测试验证", kind: "test", writable: true, can_delegate: false },
    { id: "research", name: "资料调研", kind: "research", writable: false, can_delegate: false },
  ];

  return v_flex().gap(9).flex_none().w_full().rounded(14).border_1().border_color(t.border).p(12)
    .child(h_flex().items_center().gap(6).flex_wrap()
      .child(glyph("layers", 16, t.accent))
      .child(line("深度编排", 13).font_semibold())
      .child(line("多模型会审 → 确认 → 主控动态扩编与分管部门（最多三层） → 独立终审", 11.5, t.muted))
      .child(gap())
      .child(button("orch-save", "保存为项目默认", null, c => d.saveOrchestra(c), { h: 25, size: 11.5, border: true, off: d.pending })))
    .child(h_flex().items_center().gap(5).flex_wrap()
      .child(line("1. 方案会审", 12, t.muted).w(74).flex_none())
      .child(modelPill(d, "orch-plan-lead", "起草", cfg.plan_lead, "orch:plan_lead", { max: 14 }))
      .children(cfg.plan_critics.map((r, i) =>
        h_flex().items_center().rounded(8).bg(t.selected).flex_none()
          .child(modelPill(d, "orch-critic-" + i, "红队" + (i + 1), r, "orch:critic:" + i, { border: false, max: 13 }))
          .when(cfg.plan_critics.length > 1, e => e.child(button("orch-del-critic-" + i, "", "x", () => cfg.plan_critics.splice(i, 1), { i: 12, h: 26, tip: "移除此审查模型" })))))
      .when(cfg.plan_critics.length < 2, e => e.child(button("orch-add-critic", "+ 红队审查", null, addCritic, { h: 26, size: 11.5, border: true, tip: "增加第二位并行红队审查模型" })))
      .child(gap())
      .child(h_flex().items_center().gap(3).flex_none()
        .child(line("会审", 11.5, t.dim))
        .children([1, 2, 3].map(n => button("orch-dr-" + n, n + " 轮", null, () => { cfg.plan_debate_rounds = n; },
          { h: 24, size: 11, on: (cfg.plan_debate_rounds || 2) === n, border: (cfg.plan_debate_rounds || 2) !== n, tip: "方案起草与红队来回讨论 " + n + " 轮（提前达成共识自动收敛）" })))))
    .child(h_flex().items_center().gap(5).flex_wrap()
      .child(line("2. 确认后主控", 12, t.muted).w(74).flex_none())
      .child(modelPill(d, "orch-lead", "主控", cfg.lead, "orch:lead", { max: 15 }))
      .child(button("orch-dynamic", "主控可动态扩编", cfg.allow_dynamic_workers ? "circle-check" : "square",
        () => { cfg.allow_dynamic_workers = !cfg.allow_dynamic_workers; },
        { h: 25, size: 11.5, on: !!cfg.allow_dynamic_workers, border: !cfg.allow_dynamic_workers, tip: "开启后，主控除固定工位外，还可按需动态增派最多 2 个第 2 层部门工位" }))
      .child(line("确认方案后拆单、监控与汇总", 11.5, t.dim)))
    .child(v_flex().gap(5).flex_none().w_full()
      .child(h_flex().items_center().gap(5).flex_wrap()
        .child(line("3. 子代理工位", 12, t.muted).w(74).flex_none())
        .child(line("固定 " + cfg.workers.length + " / 4" + (cfg.allow_dynamic_workers ? " · 主控可动态增派 +2（最多 3 层）" : " · 最多 3 层"), 11.5, t.dim)))
      .child(h_flex().items_center().gap(5).flex_wrap().pl(2)
        .children(cfg.workers.map((w, i) =>
          h_flex().items_center().rounded(8).bg(t.selected).flex_none().pr(2)
            .child(modelPill(d, "orch-w-" + i, (i + 1) + " " + w.name, w.route, "orch:worker:" + i, { border: false, max: 13 }))
            .child(button("orch-w-rw-" + i, w.writable ? "读写" : "只读", null, () => { w.writable = !w.writable; },
              { h: 24, size: 11, color: w.writable ? t.accent : t.dim, tip: w.writable ? "允许改文件，点击切为只读" : "仅只读分析，点击切为可写" }))
            .child(button("orch-w-delg-" + i, w.can_delegate ? "可分派" : "直出", null, () => { w.can_delegate = !w.can_delegate; },
              { h: 24, size: 11, color: w.can_delegate ? t.accent : t.dim, tip: w.can_delegate ? "分管部门工位：任务庞大时可拆派最多 3 个第 3 层子代理，点击改为单工位直出" : "单工位直出：点击切换为分管部门（允许下派第 3 层子代理）" }))
            .when(cfg.workers.length > 1, e => e.child(button("orch-w-del-" + i, "", "x", () => cfg.workers.splice(i, 1), { i: 12, h: 24, tip: "移除工位 " + w.name }))))))
      .when(cfg.workers.length < 4, e => e.child(h_flex().items_center().gap(4).flex_wrap().pl(2)
        .children(templates.filter(tpl => !cfg.workers.some(w => w.id === tpl.id)).map(tpl =>
          button("orch-tpl-" + tpl.id, "+ " + tpl.name, null, () => addTemplate(tpl), { h: 25, size: 11.5, border: true })))
        .child(div().w(118).h(26).rounded(7).border_1().border_color(t.border).px(6).flex().items_center()
          .child(Input.new(d.orchWorkerName).w_full().text_size(11.5).text_color(t.foreground)))
        .child(button("orch-add-custom", "+ 自定义", null, addCustom, { h: 25, size: 11.5, border: true, off: !(d.orchWorkerName?.value() || "").trim() })))))
    .child(h_flex().items_center().gap(5).flex_wrap()
      .child(line("4. 独立终审", 12, t.muted).w(74).flex_none())
      .child(modelPill(d, "orch-review", "终审", cfg.review, "orch:review", { max: 14 }))
      .child(modelPill(d, "orch-fallback", "兜底", cfg.fallback, "orch:fallback", { max: 14 }))
      .child(gap())
      .child(button("orch-global", "全局默认", d.global ? "circle-check" : "square", () => { d.global = !d.global; }, { h: 25, size: 11.5, on: d.global })));
}

function stageStepIndex(stage) {
  if (["plan_draft", "plan_revise", "plan_critique", "plan_converge"].includes(stage)) return 0;
  if (stage === "confirm") return 1;
  if (["lead_assign", "dept_plan", "execute", "dept_integrate", "lead_supervise", "lead_integrate", "lead_rework", "input"].includes(stage)) return 2;
  if (["review", "fallback", "complete"].includes(stage)) return 3;
  return 2;
}

function steeringBar(d, workers, showExec) {
  if (!d.orchSteerInput || d.job.queued) return div();
  const t = theme(), text = (d.orchSteerInput.value() || "").trim();
  const activeWorkers = showExec ? workers.filter(w => w.status !== "done") : [];
  const selected = activeWorkers.some(w => w.id === d.orchSteerTarget) ? d.orchSteerTarget : "all";
  if (selected !== d.orchSteerTarget) d.orchSteerTarget = selected;
  const busy = d.pending || d.loading || d.stopping;

  return v_flex().w_full().flex_none().gap(5).pb(4)
    .when(activeWorkers.length > 0, e => e.child(h_flex().items_center().gap(4).flex_wrap()
      .child(line("引导对象", 11, t.dim))
      .child(button("orch-steer-target-all", "全体/主控", null, () => { d.orchSteerTarget = "all"; },
        { h: 22, size: 11, on: selected === "all", border: selected !== "all" }))
      .children(activeWorkers.map(w =>
        button("orch-steer-target-" + w.id, w.name, null, () => { d.orchSteerTarget = w.id; },
          { h: 22, size: 11, on: selected === w.id, border: selected !== w.id })))))
    .child(h_flex().w_full().items_center().gap(6).rounded(12).border_1().border_color(t.input).bg(t.background).px(9).py(5)
      .child(glyph("comment", 14, t.accent))
      .child(div().flex_1().min_w(0).child(Input.new(d.orchSteerInput).w_full().text_size(13).text_color(t.foreground)))
      .child(button("orch-steer-send", "插话引导", "send", c => d.orchestraSteer(c),
        { h: 27, size: 12, strong: true, off: busy || !text, tip: "不中断当前写文件进程，立即注入到下个交接节点、监工核验和后续工位" })));
}

function subWorkerRow(d, w, sub, i, si, allSubs, live) {
  const t = theme(), v = d.detail;
  const subKey = v.id + "-w-" + w.id + "-sub-" + sub.id;
  const subOpen = !!d.orchOpen[subKey];
  const subRunning = live && sub.status === "running";
  const waitingDeps = (sub.depends_on || []).filter(dep => {
    const up = allSubs.find(x => x.id === dep);
    return up && up.status !== "done";
  });
  const depNames = (sub.depends_on || []).map(dep => allSubs.find(x => x.id === dep)?.name || dep);
  const tag = (sub.route || w.route || "codex:default").split(":")[0];
  const stateLabel = subRunning ? "执行中" : (sub.status === "pending" && waitingDeps.length ? "等待前置" : WORKER_STATES[sub.status] || sub.status);
  const stateColor = sub.status === "done" ? "#259673" : sub.status === "failed" ? "#D97731" : subRunning ? t.accent : t.dim;

  return v_flex().flex_none().w_full().rounded(10).bg(t.chrome).gap(5).p(8)
    .child(h_flex().items_center().flex_wrap().gap(6)
      .child(button("ow-sub-" + i + "-" + si, "L3  " + sub.name, provider(tag, 13), () => { d.orchOpen[subKey] = !subOpen; },
        { arrow: true, color: t.foreground, h: 24, size: 12, tip: subOpen ? "收起第 3 层子代理详情" : "展开第 3 层子代理详情" }))
      .child(line(sub.writable ? "读写" : "只读", 10.5, sub.writable ? t.accent : t.dim))
      .when(d.w > 540, e => e.child(line(caption(d.data, sub.route || w.route), 11, t.dim)))
      .when(depNames.length > 0, e => e.child(line("依赖：" + depNames.join("、"), 10.5, t.muted)))
      .child(gap())
      .when(subRunning && !!sub.started && d.w > 420, e => e.child(line(elapsed(sub.started), 11, t.dim)))
      .when(subRunning, e => e.child(glyph("spinner", 12, t.accent).spin(940)))
      .child(line(stateLabel, 11.5, stateColor).pr(2)))
    .when(!!sub.instruction, e => e.child(subOpen ? para(sub.instruction, t.muted).px(4) : line(sub.instruction, 12, t.muted).px(4).tooltip(sub.instruction)))
    .when(!!sub.allowed_paths?.length && (subOpen || !!sub.out_of_scope_files?.length), e => e.child(line("子范围：" + sub.allowed_paths.join(", "), 11, t.dim).px(4)))
    .when(!!sub.changed_files?.length, e => e.child(line("改动文件（" + sub.changed_files.length + "）：" + sub.changed_files.slice(0, 6).join(", "), 11, t.muted).px(4)))
    .when(!!sub.out_of_scope_files?.length, e => e.child(line("⚠️ 越界文件：" + sub.out_of_scope_files.join(", "), 11, "#D97731").px(4)))
    .when(!!sub.error, e => e.child(para(sub.error, "#D97731").px(4)))
    .when(subOpen && !!sub.messages?.length, e => e.children(sub.messages.map((m, k) =>
      v_flex().w_full().flex_none().p(4).gap(3)
        .child(line(m.role === "user" ? "人工指令" : sub.name + " · 汇报", 11, m.role === "user" ? t.muted : t.accent))
        .child(m.role === "user" ? para(m.text, t.foreground) : md(subKey + "-m-" + k, m.text))
        .when(!!m.activity?.rows?.length, x => x.child(inlineActivity(d, subKey + "-m-" + k, m.activity))))))
    .when(subRunning || (subOpen && !!sub.activity?.rows?.length && !["done", "input"].includes(sub.status)),
      e => e.child(inlineActivity(d, subKey + "-work-" + sub.started, sub.activity, subRunning)));
}

function workerCard(d, w, i, allWorkers) {
  const t = theme(), v = d.detail, live = d.live(), busy = d.pending || d.loading || d.stopping;
  const key = v.id + "-w-" + w.id;
  const open = !!d.orchOpen[key];
  const canControl = !live && !v.question && !v.orchestra.board.has_pending_results && !!v.orchestra.board.outline && !["input", "cancelled"].includes(v.stage);
  const running = live && (w.status === "running" || w.status === "delegating");
  const subs = w.sub_workers || [];
  const waitingDeps = (w.depends_on || []).filter(dep => {
    const up = allWorkers.find(x => x.id === dep);
    return up && up.status !== "done";
  });
  const depNames = (w.depends_on || []).map(dep => allWorkers.find(x => x.id === dep)?.name || dep);
  const tag = (w.route || "codex:default").split(":")[0];
  const stateLabel = running ? (w.status === "delegating" ? "部门分派中" : "执行中") : (w.status === "pending" && waitingDeps.length ? "等待上游" : WORKER_STATES[w.status] || w.status);
  const stateColor = w.status === "done" ? "#259673" : w.status === "failed" ? "#D97731" : running ? t.accent : t.dim;
  const lastMsg = [...(w.messages || [])].reverse().find(m => m.role !== "user");
  const nudging = d.orchNudgeId === key;

  return v_flex().flex_none().w_full().rounded(13).border_1().border_color(t.border).gap(7).p(10)
    .child(h_flex().items_center().flex_wrap().gap(6)
      .child(button("ow-exp-" + i, (i + 1) + "  " + w.name, provider(tag, 15), () => { d.orchOpen[key] = !open; },
        { arrow: true, color: t.foreground, h: 27, tip: open ? "收起详情" : "展开详情" }))
      .when(!!w.dynamic, e => e.child(line("动态扩编", 11, "#256AD5").font_medium()))
      .child(line(w.writable ? "读写" : "只读", 11, w.writable ? t.accent : t.dim))
      .when(subs.length > 0, e => e.child(line("部门分派 · " + subs.filter(s => s.status === "done").length + "/" + subs.length + " 子代理", 11, t.accent)))
      .when(subs.length === 0 && !!w.can_delegate, e => e.child(line("分管部门", 11, t.dim)))
      .when(d.w > 540, e => e.child(line(caption(d.data, w.route), 11.5, t.dim)))
      .when(depNames.length > 0, e => e.child(line("依赖：" + depNames.join("、"), 11, t.muted)))
      .child(gap())
      .when(running && !!w.started && d.w > 420, e => e.child(line(elapsed(w.started), 11.5, t.dim)))
      .when(running, e => e.child(glyph("spinner", 13, t.accent).spin(940)))
      .child(line(stateLabel, 12, stateColor).pr(4)))
    .when(!!w.instruction, e => e.child(open ? para(w.instruction, t.muted).px(6) : line(w.instruction, 12.5, t.muted).px(6).tooltip(w.instruction)))
    .when(!!w.delegation_outline && (open || running || subs.length > 0), e => e.child(line("部门拆单：" + w.delegation_outline, 11.5, t.dim).px(6).tooltip(w.delegation_outline)))
    .when(!!w.allowed_paths?.length && (open || !!w.out_of_scope_files?.length), e => e.child(line("允许范围：" + w.allowed_paths.join(", "), 11.5, t.dim).px(6)))
    .when(subs.length > 0, e => e.child(v_flex().gap(5).pl(10).ml(6).border_l(2).border_color(t.border).flex_none()
      .children(subs.map((sub, si) => subWorkerRow(d, w, sub, i, si, subs, live)))))
    .when(!!w.changed_files?.length, e => e.child(line("改动文件（" + w.changed_files.length + "）：" + w.changed_files.slice(0, 6).join(", "), 11.5, t.muted).px(6)))
    .when(!!w.out_of_scope_files?.length, e => e.child(line("⚠️ 越界文件：" + w.out_of_scope_files.join(", "), 11.5, "#D97731").px(6)))
    .when(!!w.error, e => e.child(para(w.error, "#D97731").px(6)))
    .when(open && !!w.messages?.length, e => e.children(w.messages.map((m, k) =>
      v_flex().w_full().flex_none().p(6).gap(4)
        .child(line(m.role === "user" ? "人工指令" : w.name + " · 汇报", 11.5, m.role === "user" ? t.muted : t.accent))
        .child(m.role === "user" ? para(m.text, t.foreground) : md(key + "-m-" + k, m.text))
        .when(!!m.activity?.rows?.length, x => x.child(inlineActivity(d, key + "-m-" + k, m.activity))))))
    .when(running || (open && !!w.activity?.rows?.length && (!lastMsg?.activity || !["done","input"].includes(w.status))),
      e => e.child(inlineActivity(d, key + "-work-" + w.started, w.activity, running)))
    .when(!!w.instruction, e => e.child(h_flex().items_center().flex_wrap().gap(5)
      .child(button("ow-tog-" + i, open ? "收起" : "查看详情", null, () => { d.orchOpen[key] = !open; }, { h: 25, size: 12, color: t.accent }))
      .when(!!lastMsg, x => x.child(button("ow-copy-" + i, "", "copy", c => {
        c.write_to_clipboard(lastMsg.text);
        notify({ title: "已复制工位回复", timeout: 1300 });
      }, { h: 25, tip: "复制最新回复" })))
      .child(gap())
      .when(running, x => x.child(button("ow-stop-" + i, "停止", "stop", c => d.orchestraControl("stop", w.id, c), { danger: true, h: 26, off: busy })))
      .when(canControl && w.status !== "done", x => x.child(button("ow-retry-" + i, "重试", null, c => d.orchestraControl("retry", w.id, c), { h: 26, border: true, off: busy })))
      .when(canControl, x => x.child(button("ow-nudge-" + i, "人工纠偏", "comment", () => {
        d.orchOpen[key] = true;
        d.orchNudgeId = nudging ? "" : key;
        if (!nudging) d.orchNudgeInput.focus();
      }, { h: 26, border: true, off: busy })))))
    .when(open && nudging && canControl, e => e.child(v_flex().p(7).gap(6).w_full().flex_none().bg(t.chrome).rounded(10)
      .child(Textarea.new(d.orchNudgeInput).w_full().h(48).text_size(13.5).text_color(t.foreground))
      .child(h_flex().items_center().gap(6)
        .child(line("发送后将重跑该工位并自动刷新下游依赖与终审", 11.5, t.muted))
        .child(gap())
        .child(button("ow-nudge-cancel-" + i, "取消", null, () => { d.orchNudgeId = ""; }, { h: 26 }))
        .child(button("ow-nudge-send-" + i, "发送纠偏", "send", c => d.orchestraControl("nudge", w.id, c),
          { h: 26, strong: true, off: busy || !d.orchNudgeInput.value().trim() })))));
}

export function orchestraBoard(d, composerFn, progressFn) {
  const t = theme(), v = d.detail, o = v.orchestra, b = o.board, cfg = o.config;
  const live = d.live(), status = v.stage, done = status === "complete" || status === "cancelled";
  const waiting = !live && ["input", "paused"].includes(status);
  const activeStep = stageStepIndex(status);
  const steps = ["方案会审", "确认方案", "主控执行与监控", "独立终审"];
  const rounds = o.plan_rounds || [];
  const latestRound = rounds[rounds.length - 1];
  const councilKey = v.id + "-council";
  const reviewing = live && d.job.stage === "plan_critique";
  const councilOpen = d.orchOpen[councilKey] ?? reviewing;
  const logKey = v.id + "-suplog";
  const logOpen = !!d.orchOpen[logKey];
  const workers = b.workers || [];
  const steeringNotes = o.steering_notes || [];
  const showExec = !!b.outline || !!b.supervision_log?.length || ["lead_assign", "dept_plan", "execute", "dept_integrate", "lead_supervise", "lead_integrate", "lead_rework", "review", "fallback", "complete"].includes(status);

  const foot = live
    ? v_flex().w_full().flex_none().gap(4)
        .child(progressFn(d))
        .child(steeringBar(d, workers, showExec))
    : waiting
      ? questionPanel(d)
      : status === "confirm" || status === "complete"
        ? composerFn(d)
        : h_flex().gap(6).h(45).items_center().flex_none()
            .child(line(PHASE[status] || "任务已中断", 13, t.muted))
            .child(gap())
            .when(!done, el => el.child(button("orch-resume", "继续任务", "chevron-right", c => d.request("resume", c), { strong: true, off: d.pending || d.busy() || d.loading })))
            .when(done, el => el.child(button("orch-new", "新对话", "square-pen", c => d.newChat(c), { strong: true })));

  return v_flex().flex_1().min_h(0).w_full().items_center().px(d.w < 480 ? 12 : 24).pb(14)
    .when(Boolean(v.parent), e => e.child(h_flex().w_full().max_w(790).items_center().flex_none()
      .child(button("orch-prev", "上一轮对话", "chevron-left", c => d.open(v.parent, c), { h: 25, size: 12 }))))
    .child(h_flex().w_full().max_w(790).px(4).h(34).flex_none().gap(7).items_center()
      .children(steps.map((label, idx) => {
        const finished = (idx < activeStep) || (status === "complete");
        const on = idx === activeStep && !done;
        return h_flex().gap(5).items_center().flex_none()
          .when(idx > 0, x => x.child(glyph("chevron-right", 11, t.dim)))
          .child(glyph(finished ? "circle-check" : "square", 13, on ? t.accent : finished ? "#219669" : t.dim))
          .child(line(label, 12, on ? t.foreground : t.muted));
      }))
      .child(gap())
      .when(live, e => e.child(glyph("spinner", 13, t.accent).spin(940)))
      .child(line(live ? (PHASE[d.job.stage] || "运行中") : (PHASE[status] || status), 12, t.muted)))
    .child(threadView(d, "orch-board-" + v.id, v_flex().gap(14).pt(10)
      .child(para(v.task || v.messages?.[0]?.text || "", t.foreground).p(12).rounded(12).bg(t.chrome).flex_none())
      .when(rounds.length > 0, e => e.child(v_flex().w_full().flex_none().rounded(14).border_1().border_color(t.border).p(12).gap(10)
        .child(h_flex().items_center().gap(7).flex_wrap()
          .child(provider(cfg.plan_lead.split(":")[0], 16))
          .child(line((latestRound.mode === "fast" ? "方案快速修订" : "方案会审") + " · 第 " + latestRound.version + " 版", 13.5).font_semibold())
          .when(!!latestRound.decision, x => x.child(line(DECISION_TAG[latestRound.decision] || latestRound.decision, 11.5, t.accent)))
          .child(gap())
          .when((latestRound.debates?.length || 0) > 0 || (latestRound.critiques?.length || 0) > 0, x => x.child(button("orch-council-tog", councilOpen ? "收起讨论过程" : "查看多轮方案讨论（" + ((latestRound.debates?.length || 1) + " 轮 · " + (latestRound.critiques?.length || 0) + " 位红队") + "）", null,
            () => { d.orchOpen[councilKey] = !councilOpen; }, { h: 25, size: 11.5, color: t.accent }))))
        .when(councilOpen, x => x.child(v_flex().gap(10).p(10).rounded(10).bg(t.chrome).flex_none()
          .when((latestRound.debates || []).length > 0, y => y.children(latestRound.debates.map((db, di) =>
            v_flex().gap(6).flex_none().when(di > 0, z => z.pt(8).border_t(1).border_color(t.border))
              .child(line("第 " + db.round + " 轮 · 提案与修订（" + caption(d.data, db.proposal.route) + "）", 12, t.accent).font_medium())
              .child(md(v.id + "-deb-p-" + latestRound.version + "-" + di, db.proposal.summary))
              .when(!!db.proposal.activity?.rows?.length, z => z.child(inlineActivity(d, councilKey + "-p-" + latestRound.version + "-" + di, db.proposal.activity)))
              .children((db.critiques || []).map((c, ci) =>
                v_flex().gap(4).flex_none().pl(8).border_l(2).border_color(t.border)
                  .child(h_flex().items_center().gap(6)
                    .child(provider(c.route.split(":")[0], 14))
                    .child(line("红队 #" + (ci + 1) + " · " + caption(d.data, c.route), 12, t.muted).font_medium())
                    .child(line(c.verdict === "agree" ? "已达成共识" : c.status === "done" ? "已提意见" : c.status === "failed" ? "失败" : "审查中", 11, c.verdict === "agree" ? "#259673" : c.status === "failed" ? "#D97731" : t.dim)))
                  .when(!!c.summary, z => z.child(md(v.id + "-deb-c-" + latestRound.version + "-" + di + "-" + ci, c.summary)))
                  .when(!!c.activity?.rows?.length || reviewing && c.status !== "done" && c.status !== "failed",
                    z => z.child(inlineActivity(d, councilKey + "-c-" + latestRound.version + "-" + di + "-" + ci, c.activity, reviewing && ["pending", "running"].includes(c.status))))
                  .when(!!c.error, z => z.child(para(c.error, "#D97731"))))))))
          .when(!(latestRound.debates || []).length, y => y
            .child(v_flex().gap(4).flex_none()
              .child(line("初稿 · " + caption(d.data, latestRound.draft.route), 12, t.muted).font_medium())
              .child(md(v.id + "-draft-" + latestRound.version, latestRound.draft.summary))
              .when(!!latestRound.draft.activity?.rows?.length, z => z.child(inlineActivity(d, councilKey + "-d-" + latestRound.version, latestRound.draft.activity))))
            .children((latestRound.critiques || []).map((c, ci) =>
              v_flex().gap(4).flex_none().pt(6).border_t(1).border_color(t.border)
                .child(h_flex().items_center().gap(6)
                  .child(provider(c.route.split(":")[0], 14))
                  .child(line("红队审查 #" + (ci + 1) + " · " + caption(d.data, c.route), 12, t.muted).font_medium())
                  .child(line(c.status === "done" ? "已完成" : c.status === "failed" ? "失败" : "审查中", 11, c.status === "failed" ? "#D97731" : t.dim)))
                .when(!!c.summary, z => z.child(md(v.id + "-crit-" + latestRound.version + "-" + ci, c.summary)))
                .when(!!c.activity?.rows?.length, z => z.child(inlineActivity(d, councilKey + "-legacy-" + latestRound.version + "-" + ci, c.activity)))
                .when(!!c.error, z => z.child(para(c.error, "#D97731"))))))))
        .when(!!o.plan_text, x => x.child(md(v.id + "-plan-final", o.plan_text)))
        .when(!!latestRound.final?.activity?.rows?.length, x => x.child(inlineActivity(d, councilKey + "-final-" + latestRound.version, latestRound.final.activity)))
        .when(!o.plan_text && !!latestRound.draft?.summary, x => x.child(line("红队审查与方案收敛进行中…", 12.5, t.muted)))))
      .when(steeringNotes.length > 0, e => e.child(v_flex().w_full().flex_none().rounded(12).border_1().border_color(t.border).bg(t.chrome).p(10).gap(6)
        .child(h_flex().items_center().gap(6)
          .child(glyph("comment", 14, t.accent))
          .child(line("中途插话引导（" + steeringNotes.length + " 条）", 12.5, t.foreground).font_medium()))
        .children(steeringNotes.map((sn, si) =>
          v_flex().gap(2).py(3).when(si > 0, z => z.border_t(1).border_color(t.border)).flex_none()
            .child(h_flex().items_center().gap(6).flex_wrap()
              .when(!!sn.at, z => z.child(line(stamp(sn.at), 11, t.dim)))
              .child(line("→ " + (sn.target_name || "全体/主控"), 11, t.accent).font_medium())
              .child(line(sn.applied ? "已注入生效" : "待交接生效", 11, sn.applied ? "#259673" : "#D97731")))
            .child(para(sn.text, t.foreground))))))
      .when(showExec, e => e.child(v_flex().w_full().flex_none().gap(10)
        .child(h_flex().items_center().gap(7).flex_wrap()
          .child(provider(cfg.lead.split(":")[0], 17))
          .child(line("主控执行与监控 · " + caption(d.data, cfg.lead), 14).font_semibold())
          .child(gap())
          .child(line(workers.filter(w => w.status === "done").length + " / " + workers.length + " 工位完成", 12, t.muted)))
        .when(status === "paused" && !!b.supervision_log?.length, x =>
          x.child(para(b.supervision_log[b.supervision_log.length - 1].text, "#D97731")))
        .when(!!b.outline, x => x.child(v_flex().p(11).rounded(12).bg(t.chrome).flex_none().gap(4)
          .child(line("主控分工与依赖说明", 12, t.muted).font_medium())
          .child(md(v.id + "-outline", b.outline))
          .when(!!b.outline_activity?.rows?.length, y => y.child(inlineActivity(d, v.id + "-outline", b.outline_activity)))))
        .children(workers.map((w, i) => workerCard(d, w, i, workers)))
        .when((b.supervision_log || []).length > 0, x => x.child(v_flex().rounded(12).border_1().border_color(t.border).p(9).gap(6).flex_none()
          .child(h_flex().items_center().gap(6)
            .child(glyph("sliders", 14, t.muted))
            .child(line("监工日志（" + b.supervision_log.length + " 条）", 12.5, t.muted).font_medium())
            .child(gap())
            .child(button("orch-log-tog", logOpen ? "收起" : "展开", null, () => { d.orchOpen[logKey] = !logOpen; }, { h: 24, size: 11.5, color: t.accent })))
          .when(logOpen, y => y.children(b.supervision_log.map((ev, ei) =>
            v_flex().gap(2).py(4).when(ei > 0, z => z.border_t(1).border_color(t.border)).flex_none()
              .child(h_flex().gap(6).items_center()
                .child(line(stamp(ev.at), 11, t.dim))
                .child(line(ev.event + " → " + ev.decision, 11.5, t.accent).font_medium())
                .when(!!ev.worker_id, z => z.child(line("[" + ev.worker_id + "]", 11, t.muted))))
              .child(para(ev.text, t.muted))
              .when(!!ev.activity?.rows?.length, z => z.child(inlineActivity(d, logKey + "-" + ei, ev.activity))))))))))
      .when(!!b.integration?.summary, e => e.child(v_flex().w_full().flex_none().rounded(14).border_1().border_color(t.border).p(12).gap(8)
        .child(h_flex().items_center().gap(7)
          .child(provider(b.integration.route.split(":")[0], 16))
          .child(line("主控整合汇总 · " + caption(d.data, b.integration.route), 13.5).font_semibold())
          .child(gap())
          .child(button("orch-copy-int", "", "copy", c => { c.write_to_clipboard(b.integration.summary); notify({ title: "已复制汇总", timeout: 1300 }); }, { h: 25, tip: "复制主控汇总" })))
        .child(md(v.id + "-integration", b.integration.summary))
        .when(!!b.integration.activity?.rows?.length, x => x.child(inlineActivity(d, v.id + "-integration", b.integration.activity)))))
      .children((b.audits || []).map((a, ai) => {
        const [vLabel, vColor] = AUDIT_VERDICT[a.status] || [a.status, t.muted];
        return v_flex().w_full().flex_none().rounded(14).border_1().border_color(t.border).p(12).gap(8)
          .child(h_flex().items_center().gap(7)
            .child(provider(a.route.split(":")[0], 16))
            .child(line((a.role === "fallback" ? "备用终审" : "独立终审") + " · 第 " + a.round + " 轮 · " + caption(d.data, a.route), 13.5).font_semibold())
            .child(line(vLabel, 12, vColor).font_medium())
            .child(gap())
            .child(button("orch-copy-aud-" + ai, "", "copy", c => { c.write_to_clipboard(a.summary); notify({ title: "已复制终审报告", timeout: 1300 }); }, { h: 25, tip: "复制终审意见" })))
          .child(md(v.id + "-audit-" + ai, a.summary))
          .when(!!a.activity?.rows?.length, x => x.child(inlineActivity(d, v.id + "-audit-" + ai, a.activity)));
      }))
      .when(!d.job.queued && !!d.job.route && !["plan_critique", "execute"].includes(d.job.stage) &&
        (live || d.job.error && !!d.job.activity?.rows?.length), e => e.child(liveTurn(d))), 10))
    .child(v_flex().flex_none().w_full().max_w(790).pt(6).child(foot));
}
