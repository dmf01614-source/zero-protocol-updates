"use strict";

const $ = id => document.getElementById(id);
const state = {
  page: "hub", groups: [], group: "economy", category: "指挥官等级",
  rank: "", detail: "", offset: 0, limit: 60, total: 0,
  selected: "", uid: "", accounts: [], settings: {}, busy: "", hot: false, draft: [], row: null,
  adv: "events", currentHover: 0, catalogRequest: 0, advancedRequest: 0,
};
const advanced = {events:"活动轮询与海报",signin:"每日签到",rules:"战斗设置",keys:"快捷键",map:"战场地图",toolbox:"目录与工具箱"};
const tacticalGroups = {
  "即时战斗": [
    ["damage", "一击必杀 / 伤害倍率", [[1, "×1"], [10, "×10"], [100, "×100"], [999999, "一击必杀"]]],
    ["invulnerable", "我方无敌锁血"], ["zero_cooldown", "我方技能零冷却"],
    ["battle_speed", "战斗加速", [[1, "1x"], [2, "2x"], [4, "4x"]]],
    ["free_fairy", "妖精指令免扣除"], ["free_ap", "战棋无限步数（行动点免扣除）"],
  ],
  "制造与消耗": [
    ["free_sortie", "出击人力与弹粮免扣除"], ["instant", "制造 / 修复 / 技能训练 0 秒"],
    ["free_workshop", "制造 / 训练 / 强化 / 校准零消耗"], ["free_mall", "商城钻石免扣除"],
    ["free_gacha", "皮肤采购免扣除"],
    ["free_sim_energy", "模拟作战动能免扣除（含扫荡、融合演习）"],
    ["rarity", "人形制造高星权重", [[1, "常驻 UP"], [5, "额外 ×5"], [10, "额外 ×10"], [100, "优先 5★ 及以上"]]],
    ["battle_rewards", "作战经验与好感", [[1, "1x"], [5, "5x"], [10, "10x"], [50, "50x"]]],
  ],
  "画面与高级战斗": [
    ["uncensored", "一键反和谐（返回主页再进入）"], ["open_stages","关卡和模拟无视前置（重登）"],
  ],
};

const escape = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const set = (id, contents) => { $(id).innerHTML = contents; };
const num = value => value == null ? "—" : Number(value).toLocaleString("zh-CN");
const checked = value => value ? " checked" : "";
const disabled = value => value ? " disabled" : "";
const saveLocked = () => Boolean(state.busy && !state.hot);
const qp = values => new URLSearchParams(values);
const picture = values => "/api/picture?" + qp(values);
const label = (text, classes = "") => '<span class="' + classes + '">' + escape(text) + '</span>';

async function request(action, options = {}) {
  const method = options.body !== undefined || options.png ? "POST" : "GET";
  const headers = method === "POST" ? {"X-Griffin-Request": "1"} : {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const url = "/api/" + action + (options.query ? "?" + qp(options.query) : "");
  const response = await fetch(url, {method, headers, body: options.png || JSON.stringify(options.body)});
  if (!response.ok) {
    let message = "本地请求失败（" + response.status + "）";
    try { message = (await response.json()).error || message; } catch {}
    throw new Error(message);
  }
  return response.json();
}

function notice(message, error = false) {
  $("notice").textContent = message;
  $("notice").title = message;
  $("notice").classList.toggle("error", error);
}
const work = task => async (...args) => {
  try { await task(...args); }
  catch (error) { notice(error.message, true); }
};

function dialog(title, body, footer = "") {
  $("dialogTitle").textContent = title;
  set("dialogBody", body);
  set("dialogFoot", footer);
  if (!$("dialog").open) $("dialog").showModal();
}
$("closeDialog").onclick = () => $("dialog").close();

function confirmChange(message) {
  const box=$("dialog");
  if(box.open)return Promise.resolve(false);
  return new Promise(resolve=>{
    let accepted=false;
    box.addEventListener("close",()=>resolve(accepted),{once:true});
    dialog("确认更改","<p>"+escape(message)+"</p>",
      '<button class="btn" id="cancelChange">取消</button><button class="btn btn-amber" id="acceptChange">确认更改</button>');
    $("cancelChange").onclick=()=>box.close();
    $("acceptChange").onclick=()=>{accepted=true;box.close();};
    $("cancelChange").focus();
  });
}

function selected(value) {
  state.selected = value;
  const current = state.accounts.find(account => account.choice === value);
  state.uid = current?.has_save && !current.damaged ? current.uid : "";
  $("current").textContent = current ? current.role + " · " + (current.name || "待命名") : "当前未选择存档";
  $("current").title = $("current").textContent;
}

let inspectorRequest=0;
function clearInspector() {
  ++inspectorRequest;
  state.row = null;
  $("itemTitle").textContent = "条目属性";
  set("inspector", "");
}
function clearAccountState() {
  Owned.reset();
  if ($("dialog").open) $("dialog").close();
  chosenRows.clear();
  rowQuantities.clear();
  ++state.catalogRequest;
  clearInspector();
  state.draft = [];
  state.rows = [];
  set("rows", "");
  draftCount();
}

let closing = false;
let pendingChild = null;

function updateChildNotice(current) {
  const pending = pendingChild;
  if (!pending || pending.pid !== current.childPid || current.childExit == null) return;
  if (current.busy && current.childExit === 0) return;
  pendingChild = null;
  if (current.childExit !== 0) {
    notice("本地服务异常退出，退出码 " + current.childExit + "。请查看日志。", true);
  } else if (pending.stopping && $("notice").textContent === pending.text) {
    notice("游戏和本地服务已正常关闭");
  }
}
let statusRequest = 0;

function renderVictory() {
  const b = $("victory");
  if (!b) return;
  const why = closing ? "正在关闭游戏" : !state.busy ? "游戏未启动" :
    !state.hot ? "请先登录所选账号" : !state.canWin ? "等待可结算的战斗" : "";
  b.disabled = Boolean(why);
  b.title = why || "仅对当前战斗发送一次结算请求";
  b.textContent = why ? "立即 S 胜 · " + why : "当前战斗立即 S 胜";
}

function renderStatus() {
  $("lock").classList.toggle("busy", saveLocked());
  let title = "当前没有客户端或服务端占用";
  let label = "可改档 · 离线";
  if (state.busy) {
    title = state.hot ? "当前登录 UID " + state.boundUid + "。账号和立绘写入需先关闭游戏。" : state.busy;
    label = !state.service ? "等待本地服务" : !state.boundUid ? "等待游戏登录" :
      state.hot ? "热修改就绪" : "登录账号与所选档不一致";
    if (state.servicePid) label += " · 服务 PID " + state.servicePid;
  }
  $("lockText").textContent = closing ? "正在关闭游戏" : label;
  $("lock").title = title;
  $("lock").onclick = () => notice(title, saveLocked());
  renderVictory();
}

const hotkeys = Object.values(tacticalGroups).flat().slice(0,11);
function renderHub() {
  $("hubCur").textContent = $("current").textContent;
  const scroll = $("quick").scrollTop;
  set("accounts",state.accounts.filter(a=>a.uid).map(a=>{
    const current = a.choice === state.selected, key=escape(a.choice);
    return `<article class="acct-row ${current?"selected":""}">
      <button class="account-select" data-choice="${key}" ${disabled(state.busy||a.damaged)}>
        <b>${escape(a.name||"待命名")}</b> <span class="acct-tag ${current?"cur":""}">${current?"当前使用":escape(a.source)}</span>
        <div class="mono muted">UID ${escape(a.uid)} · Lv.${num(a.level)} · ${escape(a.damaged?"存档损坏":a.source)}</div>
      </button><div class="actions">${[["rename","改名"],["clone","复制"],["skip_beginner","跳过新手引导"],["delete","删除"]].map(([op,t])=>
        `<button class="btn btn-xs ${op==="delete"?"btn-danger":""}" data-account="${op}" data-choice="${key}" ${disabled(state.busy||op!=="delete"&&(a.damaged||!a.has_save))}>${t}</button>`).join("")}</div></article>`;
  }).join("")||'<div class="muted">尚无本地账号。可在这里新建，或在游戏登录框注册。</div>');
  document.querySelector("[data-account=new]").disabled = Boolean(state.busy);
  document.querySelector('[data-choice=""]').disabled=Boolean(state.busy);
  set("quick", Object.entries(tacticalGroups).map(([title,items])=>`<div class="cheat-group-title">${title}</div>`+
    items.map(row=>{
      const [key,name,choices]=row,n=hotkeys.indexOf(row)+1,current=state.settings.tactics?.[key];
      const head=`<strong>${n?`<span class="cheat-key">[F${n}]</span> `:""}${name}</strong>`;
      return choices?`<label class="cheat-row">${head}<select class="input" data-tactical-value="${key}">${choices.map(([v,t])=>
      `<option value="${v}" ${v===current?"selected":""}>${t}</option>`).join("")}</select></label>`:
      `<button class="cheat-row" data-tactical="${key}" aria-pressed="${!!current}">${head}<span class="switch ${current?"on":""}"></span></button>`;
    }).join("")+(items.some(([id])=>id==="instant") ?
      '<div class="muted process-limit">零秒适用于新任务。当前客户端的情报解析设施没有可用线程。</div>' : "")+
    (title==="即时战斗"?'<button id="victory" class="btn btn-sm">当前战斗立即 S 胜</button>':"")).join(""));
  $("quick").scrollTop=scroll;
  $("deletedSaves").disabled = Boolean(state.busy);
  renderVictory();
  $("victory").onclick=work(async()=>{
    if (!state.canWin || !state.hot || closing) return;
    state.canWin=false;
    renderVictory();
    await request("victory",{body:{uid:state.uid}});
    notice("已向当前战斗发送一次结算请求");
  });
}
document.addEventListener("keydown",work(async e=>{
  if(e.repeat||e.ctrlKey||e.altKey||e.shiftKey||$("dialog").open||!/^F([1-9]|1[01])$/.test(e.key))return;
  e.preventDefault();
  const [key,,options]=hotkeys[Number(e.key.slice(1))-1],value=state.settings.tactics[key];
  const next=options?options[(options.findIndex(([v])=>v===value)+1)%options.length][0]:!value;
  await saveSettings({tactics:{...state.settings.tactics,[key]:next}});
}));
async function refreshStatus(first = false) {
  const token = ++statusRequest;
  const current = await request("status");
  if (token !== statusRequest) return;
  updateChildNotice(current);
  const old = state.busy + state.hot;
  Object.assign(state, {busy: current.busy, hot: current.hot, settings: current.settings,
                        accounts: current.accounts, config: current, service: current.service,
                        boundUid: current.boundUid, servicePid: current.servicePid, canWin: current.canWin});
  const oldUid = state.uid;
  const changed = state.selected !== current.settings.cn_account;
  if (changed) clearAccountState();
  selected(current.settings.cn_account);
  renderStatus();
  if (state.page==="adv" && state.adv==="events") await refreshExpiredCoalition();
  if (first || (state.page === "hub" && !document.activeElement.closest("#quick"))) renderHub();
  if (state.page === "mod" && (changed || oldUid !== state.uid || old !== state.busy + state.hot)) {
    clearInspector();
    await refreshCatalog();
  }
}

async function accountAction(action, fields) {
  const data = await request("account", {body: {action, ...fields}});
  ++statusRequest;
  if (data.selected !== state.selected) clearAccountState();
  state.accounts = data.accounts;
  state.settings.cn_account = data.selected;
  selected(data.selected);
  renderHub();
  if ($("dialog").open) $("dialog").close();
  notice({restore_deleted:"已按快照恢复并切换至原账号",new: "已创建并选中账号", rename: "已保存指挥官名字",
          clone: "已备份原档并切换副本", delete: "已删除账号并保留快照 " + (data.snapshot || ""),
          skip_beginner: data.snapshot ? "已跳过序章与新手引导，旧档可在版本历史还原" : "该档已跳过新手引导",
          select: "已切换出击存档"}[action]);
}

$("deletedSaves").onclick=work(async()=>{
  const rows=await request("deleted");
  const existing=new Set(state.accounts.map(a=>a.uid));
  dialog("恢复已删除的存档",rows.length ? rows.map((r,i)=>
    '<p class="field-row"><span>'+escape(r.name)+' · UID '+escape(r.uid)+' · '+escape(r.date)+
    (r.blocked?' · '+escape(r.blocked):r.account_only?' · 仅账号，原来没有存档':'')+'</span>'+
    '<button class="btn btn-sm" data-deleted="'+i+'"'+disabled(existing.has(r.uid)||Boolean(r.blocked))+'>'+
    (existing.has(r.uid)?"该 UID 已存在":r.blocked?"不可恢复":r.account_only?"仅恢复账号":"恢复此版本")+'</button></p>').join("") :
    "<p>没有可恢复的删除快照。</p>","只恢复原 UID，不覆盖已有账号。");
  for(const b of $("dialogBody").querySelectorAll("[data-deleted]")){
    b.onclick=()=>{
      const row=rows[Number(b.dataset.deleted)];
      dialog("确认恢复存档","<p>"+escape(row.name)+" · UID "+escape(row.uid)+" · "+escape(row.date)+(row.account_only?" · 仅恢复账号，不生成存档":"")+
        '</p><label for="restoreUid">输入原 UID 确认恢复并切换账号</label><input class="input" id="restoreUid" inputmode="numeric">',
        '<span id="restoreError" class="error"></span><button class="btn btn-green" id="confirmRestore">确认恢复</button>');
      $("confirmRestore").onclick=work(async e=>{
        const button=e.currentTarget;
        button.disabled=true;
        try {
          await accountAction("restore_deleted",{uid:row.uid,version:row.version,confirm:$("restoreUid").value.trim()});
        }catch(error){
          if(button.isConnected) $("restoreError").textContent=error.message;
          throw error;
        }finally{button.disabled=false;}
      });
      $("restoreUid").focus();
    };
  }
});

function manageAccount(action, choice) {
  const account = state.accounts.find(row => row.choice === choice);
  if (action === "select" || action === "clone" || action === "skip_beginner") {
    return accountAction(action, {choice});
  }
  const deleting = action === "delete";
  const creating = action === "new";
  const identity = account ? account.role + " · " + account.name : "";
  const input = deleting ? '<p>' + escape(identity) + ' 将移出账号列表。' +
    (account.damaged ? '损坏存档会原样归档，不能直接恢复。' : account.has_save ?
      '可在「恢复已删」中按原 UID 恢复。' : '当前没有存档，快照只能恢复账号。') + '</p>'  +
    '<label for="confirmUid">输入 UID 二次确认</label><input id="confirmUid" class="input" inputmode="numeric" required>' :
    '<label for="commanderName">指挥官名字</label><input id="commanderName" class="input" maxlength="16" value="' +
    escape(creating ? "" : account.name) + '" required>';
  const kind = creating ? '<label for="startKind">起步样板</label><select id="startKind" class="input">' +
    '<option value="new">空白新手</option><option value="blank_skip">白板直入基地（跳过序章和新手引导）</option>' +
    '<option value="fresh_full">满配零通关（全关卡解锁，保留首通）</option>' +
    '<option value="full">全开爽玩</option>' +
    '<option value="perfect">完美剧情</option></select>' : '';
  dialog(deleting ? "确认删除存档" : creating ? "创建本地账号" : "重命名指挥官",
         '<form id="accountForm" class="account-form">' + input + kind + '</form>',
         '<span id="accountError" class="error" role="alert"></span>' +
         '<button id="confirmAccount" class="btn ' + (deleting ? "btn-danger" : "btn-green") +
         '" form="accountForm" type="submit">' + (deleting ? "保存快照并删除" : "保存") + '</button>');
  const submit = $("confirmAccount");
  const feedback = $("accountError");
  $("accountForm").onsubmit = work(async e => {
    e.preventDefault();
    if (submit.disabled) return;
    feedback.textContent = "";
    submit.disabled = true;
    try {
      await accountAction(action, deleting ? {choice, confirm: $("confirmUid").value.trim()} :
        {choice, name: $("commanderName").value, kind: creating ? $("startKind").value : undefined});
    } catch (error) {
      feedback.textContent = error.message;
      throw error;
    } finally { submit.disabled = false; }
  });
  (deleting ? $("confirmUid") : $("commanderName")).focus();
}

async function saveSettings(fields) {
  try {
    state.settings = await request("settings", {body: fields});
    ++statusRequest;
  } catch (error) {
    // Only roll back the failed control. Preserve other unsaved form edits.
    for (const key of Object.keys(fields)) {
      const input = document.querySelector('[data-setting="'+key+'"],[data-number="'+key+'"]');
      if (input?.type === "checkbox") input.checked = Boolean(state.settings[key]);
      else if (input) input.value = state.settings[key];
    }
  
    if ("target_practice" in fields && $("targetPractice")) $("targetPractice").value = state.settings.target_practice;
    if (state.page === "hub") renderHub();
    throw error;
  }
  if (state.page === "hub") renderHub();
  notice("已写入本地设置");
}

async function go(page) {
  state.page = page;
  hideHover();
  document.querySelectorAll(".main-tab").forEach(tab => tab.classList.toggle("active", tab.dataset.page === page));
  document.querySelectorAll(".page").forEach(section => section.classList.toggle("active", section.id === "page-" + page));
  if (page === "hub") renderHub();
  if (page === "mod") await refreshCatalog();
  if (page === "art") await PortraitEditor.open();
  if (page === "oc") await OriginalPortrait.open();
  if (page === "adv") await renderAdvanced();
}

function pill(text, key, value, active) {
  return '<button class="f-pill' + (active ? " active" : "") + '" data-' + key + '="' + escape(value) +
    '" title="' + escape(text) + '">' + escape(text) + '</button>';
}

function sidebar(text, key, value, active, tag = "") {
  return '<button class="subcat-btn' + (active ? " active" : "") + '" data-' + key + '="' + escape(value) +
         '" title="' + escape(text) + '">' + label(text, "lbl") + label(tag, "tag") + '</button>';
}

async function refreshCatalog() {
  if (Owned.active()) return Owned.refresh();
  const serial = ++state.catalogRequest;
  if (!state.groups.length) state.groups = await request("catalog");
  const group = state.groups.find(g => g.id === state.group);
  set("groups", state.groups.map(g => '<button data-group="' + g.id + '" class="g-pill' +
    (g.id === state.group ? " active" : "") + '">' + escape(g.name) + '</button>').join(""));
  const all = ["gun", "equip", "fairy", "sangvis"].includes(state.group);
  set("categories", (all ? sidebar("全部", "category", "", !state.category) : "") +
    group.categories.map(c => sidebar(c.name, "category", c.name, state.category === c.name, num(c.count))).join(""));
  const params = {group: state.group, category: state.category, rank: state.rank, detail: state.detail,
                  search: $("search").value, uid: state.uid, offset: state.offset, limit: state.limit};
  const data = await request("catalog", {query: params});
  if (serial !== state.catalogRequest) return;
  state.total = data.total;
  state.rows = data.rows;
  $("total").textContent = num(data.total) + " 条";
  $("pagination").textContent = (Math.floor(state.offset / state.limit) + 1) + " / " +
      Math.max(1, Math.ceil(data.total / state.limit));
  document.querySelector('[data-turn="-1"]').disabled = state.offset === 0;
  document.querySelector('[data-turn="1"]').disabled = state.offset + state.limit >= data.total;
  $("tableScroll").scrollTop = 0;
  set("facets", (data.ranks.length ? pill("全部星级", "rank", "", !state.rank) +
    data.ranks.sort((a,b) => b.localeCompare(a)).map(r => pill(r, "rank", r, state.rank === r)).join("") : "") +
    (data.details.length ? pill("全部细类", "detail", "", !state.detail) +
      data.details.map(d => pill(d, "detail", d, state.detail === d)).join("") : ""));
  renderRows();
}

const rowQuantities = new Map();
const stackable = row => ["balance","item","gift"].includes(row.kind);

function rowActions(r) {
  const locked = saveLocked() || !r.writable;
  if (["title", "collection", "medal"].includes(r.kind) || !r.writable) return label("只读", "badge");
  if (r.kind === "commander") return '<button class="btn btn-xs" data-inspect="' + escape(r.key) + '">编辑</button>';
  if (r.kind === "mission") return r.count ? label("已开放", "badge ok") :
    '<button class="btn btn-xs" data-op="unlock"' + disabled(locked) + '>解锁</button>';
  if (r.kind.endsWith("_collection")) return r.count ? label("已解锁", "badge ok") :
    '<button class="btn btn-xs" data-inspect="' + escape(r.key) + '">解锁条件</button>';
  if (r.unique) {
    const canAdd = canAddSingle(r);
    const caption = canAdd ? "添加 1 件" : r.count ? "已持有" : "已暂存";
    return '<button class="btn btn-xs btn-amber" data-op="add"' + disabled(locked || !canAdd) + '>' + caption + '</button>' +
      '<button class="btn btn-xs btn-danger" data-op="subtract"' + disabled(locked || !r.count || !draftValue(r)) + '>删除</button>';
  }
  const value = rowQuantities.get(r.key) ?? $("quantity").value;
  const controls = '<span class="qty-controls"><input type="number" class="input mono" data-amount ' +
    'aria-label="' + escape(r.name + " 数量") + '" min="1" step="1" max="2147483647" value="' + escape(value) + '"' + disabled(locked) + '>' +
    '<button class="btn btn-xs btn-amber" data-op="batch"' + disabled(locked) + '>添加</button>' +
    '<button class="btn btn-xs btn-danger" data-op="subtract"' + disabled(locked || !draftValue(r)) + '>删除</button></span>';
  if (!stackable(r)) return controls;
  return controls + '<button class="btn btn-xs" data-op="set"' + disabled(locked) + '>设为</button>' +
    (r.cap == null ? "" : '<button class="btn btn-xs" data-op="full"' + disabled(locked) + '>拉满</button>');
}

const chosenRows = new Map();
const canCount = r => r.writable && !["commander","mission","collection","medal","title"].includes(r.kind) && !r.kind.endsWith("_collection");
const canBatchAdd = row => canCount(row) && !row.unique;
const canAddSingle = row => canCount(row) && row.unique && row.count === 0 &&
  !state.draft.some(op => op.key === row.key);
const canPick = row => canCount(row) && (!row.unique || (row.count > 0 && draftValue(row) > 0));
function updateSelection() {
  const rows = (state.rows || []).filter(canBatchAdd);
  const n = rows.filter(r => chosenRows.has(r.key)).length;
  $("pickPage").checked = n > 0 && n === rows.length;
  $("pickPage").indeterminate = n > 0 && n < rows.length;
  $("pickPage").disabled = saveLocked() || !rows.length;
  const regular = [...chosenRows.values()].filter(canBatchAdd).length;
  const single = chosenRows.size - regular;
  $("selectionCount").textContent = "已选 " + chosenRows.size + " 项" +
    (single ? "（其中 " + single + " 项限持，仅可单件删除）" : "");
  $("unselect").disabled = !chosenRows.size;
  $("bulkAdd").disabled = saveLocked() || !regular;
  $("bulkRemove").disabled = saveLocked() || !chosenRows.size;
}
function queueOps(ops, uid, draft) {
  if (uid !== state.uid || draft !== state.draft || !uid || saveLocked()) throw new Error("存档或草稿已变化，请重新选择。");
  if (!ops.length) return notice("请先选择可操作条目。");
  state.draft = [...draft, ...ops];
  draftCount();
  renderRows();
  notice("已暂存 " + ops.length + " 项，请核对差异后写入。");
}
async function changeQuantity(rows, action, input) {
  if (action === "batch") rows = rows.filter(canBatchAdd);
  if (!rows.length) return notice("请先选择可操作条目。");
  const useAmount = rows.some(row => !row.unique);
  const total = useAmount ? input.valueAsNumber : 1;
  if (useAmount && (!input.value || !input.validity.valid || !Number.isSafeInteger(total) || total < 1)) {
    input.focus();
    throw new Error("请填写有效的正整数数量。");
  }
  const uid = state.uid, draft = state.draft, ops = [], picks = [];
  const issues = [];
  for (const row of rows) {
    const count = draftValue(row);
    const left = Math.max(0,(row.cap ?? 2147483647) - count);
    if (!canCount(row)) issues.push(row.name + " 只读");
    else if (action === "batch" && total > left) issues.push(row.name + " 还可添加 " + left);
    else if (action === "subtract" && (row.unique ? 1 : total) > count) issues.push(row.name + " 可删除 " + count);
    else if (action === "set" && row.cap != null && total > Math.max(count,row.cap)) issues.push(row.name + " 上限 " + row.cap);
  }
  if (issues.length) return dialog("以下条目受限，本次未暂存",issues.map(s=>"<p>"+escape(s)+"</p>").join(""),"请调整数量或取消受限项");
  for (const row of rows) {
    const prior = draft.filter(o => o.key === row.key);
    const amount = row.unique ? 1 : total;
    const op = {key:row.key,action,amount};
    ops.push(op);
    if (action !== "subtract" || stackable(row)) continue;
    const item = await request("item", {query:{uid, key:row.key}});
    const removed = new Set(prior.filter(o => o.action === "subtract").flatMap(o => o.instances));
    const choices = item.instances.filter(i => !removed.has(i.id));
    op.revision = item.revision;
    if (amount > choices.length) throw new Error(row.name + " 草稿中新增的实例还没有编号，请先写入或清空草稿。");
    const available = choices.filter(i=>!i.protection.length).length;
    if (available < amount) throw new Error(row.name+" 仅 "+available+" 个未锁定且可选，请先解除保护或减少数量。");
    picks.push({row,op,choices});
  }
  if (uid !== state.uid || draft !== state.draft) return;
  if (!picks.length) return queueOps(ops,uid,draft);
  dialog("选择要删除的实例", picks.map(({row,op,choices},index) =>
    '<fieldset class="instance-list" data-picker="' + index + '"><legend>' + escape(row.name) + ' · 选 ' + op.amount + ' 个</legend>' +
    choices.map(i => instanceLabel(i, choices.length === op.amount)).join("") + '</fieldset>').join(""),
    '<span id="pickCount"></span><button class="btn btn-danger" disabled id="pickRemove">暂存删除</button>');
  const sync = () => {
    for (const [i,pick] of picks.entries()) {
      const panel = $("dialogBody").querySelector('[data-picker="'+i+'"]');
      pick.op.instances = [...panel.querySelectorAll("input:checked")].map(el => el.value);
    }
    $("pickCount").textContent = picks.map(p => p.op.instances.length + " / " + p.op.amount).join(" · ");
    $("pickRemove").disabled = picks.some(p => p.op.instances.length !== p.op.amount);
  };
  for (const panel of $("dialogBody").querySelectorAll("[data-picker]")) panel.onchange = sync;
  sync();
  $("pickRemove").onclick = work(() => {
    sync();
    if ($("pickRemove").disabled) return;
    $("dialog").close();
    queueOps(ops,uid,draft);
  });
}
function instanceLabel(i, select = false) {
  return '<label><input type="checkbox" value="' + escape(i.id) + '"' + checked(select&&!i.protection.length) + disabled(i.protection.length) + '><span class="mono">#'  +
    escape(i.id) + '</span><span>' + escape([...i.protection,...i.fields.slice(0,5).map(f => f.name + " " + f.value)].join(" · ")) + '</span></label>';
}
function draftValue(row) {
  const matching = state.draft.filter(op => op.key === row.key);
  if (!matching.length || row.count == null) return row.count;
  return matching.reduce((n, op) => {
    if (op.action === "add") return n + 1;
    if (op.action === "batch") return n + op.amount;
    if (op.action === "subtract") return n - op.amount;
    if (op.action === "set" || op.action === "commander_progress") return op.amount;
    if (op.action === "zero") return 0;
    if (op.action === "unlock" || op.action === "unlock_collection") return 1;
    if (op.action === "full") return Math.max(n, row.cap ?? n);
    return n;
  }, row.count);
}

function renderRows() {
  set("rows", (state.rows || []).map(r => {
    if (!canPick(r)) chosenRows.delete(r.key);
    else if (chosenRows.has(r.key)) chosenRows.set(r.key,r);
    const next = draftValue(r);
    return '<tr tabindex="0" class="row-click' + (r.key === state.row?.key ? " selected" : "") +
      '" data-row="' + escape(r.key) + '" data-preview="' + escape(r.name) + '">' +
      '<td>' + (canPick(r) ? '<input type="checkbox" data-pick aria-label="勾选 ' + escape(r.name) + (r.unique ? '（仅删除）' : '') + '"' +
        checked(chosenRows.has(r.key)) + disabled(saveLocked()) + '>' : '') + '</td>' +
      '<td class="mono">' + escape(r.id) + '</td><td>' + escape(r.name) + ' ' +
      (r.rank ? label(r.rank, "badge") : "") + (r.detail ? label(" " + r.detail, "muted") : "") + '</td>' +
      '<td class="mono">' + num(r.count) + (next !== r.count ? label(" → " + num(next), "amber") : "") +
      '</td><td><div class="row-actions">' + rowActions(r) + '</div></td></tr>';
  }).join("") || '<tr><td colspan="5" class="muted">无匹配条目</td></tr>');
  updateSelection();
}

function draftCount() {
  $("draftText").textContent = "草稿 " + state.draft.length + " 项";
  $("openDiff").disabled = !state.draft.length;
}

function addDraft(row, operation) {
  if (!state.uid || saveLocked()) throw new Error(saveLocked() ? state.busy : "请先在账号总管选择存档。");
  state.draft = [...state.draft, {key: row.key, ...operation}];
  draftCount();
  renderRows();
  notice("已暂存 · " + row.name);
}

async function inspect(key) {
  const token = ++inspectorRequest;
  const uid = state.uid;
  const item = await request("item", {query: {key, uid}});
  if (token !== inspectorRequest || uid !== state.uid) return;
  state.row = item;
  renderRows();
  $("itemTitle").textContent = item.name;
  const blocked = disabled(!item.writable || saveLocked());
  let contents = '<div class="field-row"><label>当前持有</label>' + label(num(item.count), "mono amber") + '</div>';
  if (item.cap !== null) contents += '<div class="field-row"><label>上限</label>' + label(num(item.cap), "mono") + '</div>';
  if (item.kind === "commander") {
    contents += '<label class="field-row"><span>目标' + escape(item.name) +
      '</span><input id="cmdValue" type="number" min="' + (item.id === "lv" ? 1 : 0) +
      '" max="' + escape(item.cap) + '" value="' + escape(item.count ?? 0) + '"></label>' +
      '<button id="cmdSave" class="btn btn-amber"' + blocked + '>暂存目标</button>';
  } else if (item.kind.endsWith("_collection") && item.missions.length && !item.count) {
    contents += '<label>来源关卡<select id="gatingMission" class="input">' + item.missions.map(id =>
      '<option value="' + id + '">' + id + '</option>').join("") + '</select></label>' +
      '<button id="collectionSave" class="btn btn-amber"' + blocked + '>暂存关卡解锁</button>';
  } else if (item.instances.length) {
    contents += '<p class="muted">到「已持有编辑」查看和修改实例。删除时可核对具体编号。</p>';
  }
  contents += '<div class="muted description">' + escape(item.description || item.source || "该项缺少可写原生依据。") + '</div>';
  set("inspector", contents);
  if ($("cmdSave")) $("cmdSave").onclick = work(() => addDraft(item, {action: "commander_progress", amount: Number($("cmdValue").value)}));
  if ($("collectionSave")) $("collectionSave").onclick = work(() =>
    addDraft(item, {action: "unlock_collection", amount: Number($("gatingMission").value)}));
}

async function diff(extra = {}) {
  if (saveLocked() || !state.uid) throw new Error(saveLocked() ? state.busy : "请选择存档。");
  const uid = state.uid, draft = state.draft;
  const data = await request("preview", {body: {uid, operations: draft, ...extra}});
  if (uid !== state.uid || draft !== state.draft) return;
  const summary = (data.totals || []).map(r => '<tr><td>'+escape(r.name)+'</td><td>'+num(r.before)+'</td><td class="amber">'+(r.delta>0?"+":"")+num(r.delta)+'</td><td>'+num(r.after)+'</td></tr>').join("");
  const detail = (data.edits || []).map(s=>"<p>"+escape(s)+"</p>").join("");
  dialog("写入前 JSON 差异 · " + data.changes.length + " 项",
    (summary ? "<table><thead><tr><th>条目</th><th>原持有</th><th>合计变化</th><th>写入后</th></tr></thead><tbody>"+summary+"</tbody></table>" : "") +
    detail + '<details open><summary>完整字段差异</summary><pre>' + escape(JSON.stringify(data.changes, null, 2)) + '</pre></details>',
    '<span class="muted mono" title="' + escape(data.after) + '">' + data.before.slice(0, 12) + ' → ' + data.after.slice(0, 12) +
    '</span><button id="commit" class="btn btn-green"' + disabled(!data.changes.length) +
    '>' + (data.online ? "由服务端应用" : "确认原子写入") + '</button>');
  $("commit").onclick = work(async () => {
    $("commit").disabled = true;
    try {
      if (uid !== state.uid || draft !== state.draft) throw new Error("账号或草稿已变化，请重新预览。");
      const saved = await request("commit", {body: {uid, id: data.id}});
      if (uid !== state.uid) return;
      Owned.reset();
      chosenRows.clear();
      state.draft = [];
      draftCount();
      $("dialog").close();
      const rowKey = Owned.active() ? "" : state.row?.key;
      clearInspector();
      await refreshCatalog();
      if (rowKey && state.rows.some(r=>r.key===rowKey)) await inspect(rowKey);
      notice(saved.online ? "服务端已热写并保留版本。切换游戏页面查看，读数仍旧时退出到标题再登录。" :
        "已写入并读回版本 " + saved.version);
    } finally { if ($("commit")) $("commit").disabled = false; }
  });
}

async function history() {
  if (!state.uid) throw new Error("请选择要查看的存档。");
  const rows = await request("history", {query: {uid: state.uid}});
  dialog("存档版本历史", rows.length ? '<table><thead><tr><th>版本</th><th>摘要</th><th>操作</th></tr></thead><tbody>' +
    rows.map(row => '<tr><td class="mono">' + escape(row.version) + '</td><td>' + escape(row.label) +
      '<div class="muted">' + escape(row.date) + '</div></td><td><button class="btn btn-sm" data-rollback="' +
      escape(row.version) + '"' + disabled(saveLocked() || !["legacy", "committed"].includes(row.status)) +
      '>预览回滚</button></td></tr>').join("") + '</tbody></table>' : '<p class="muted">当前存档没有版本记录。</p>');
}

function hover(event, row) {
  hideHover();
  const current = ++state.currentHover;
  const box = $("hover"), name = row.dataset.preview;
  box.classList.toggle("portrait", /^(gun|sangvis|skin|fairy):/.test(row.dataset.row || ""));
  const img = box.querySelector("img");
  const msg = box.querySelector(".hover-thumb span");
  box.querySelector("strong").textContent = name;
  box.querySelector(".hover-description").textContent = row.dataset.desc || "";
  img.onload = img.onerror = null;
  img.removeAttribute("src");
  img.hidden = true;
  msg.hidden = false;
  msg.textContent = "读取原版资源…";
  placeHover(event);
  setTimeout(async () => {
    if (current !== state.currentHover) return;
    box.classList.add("show");
    placeHover(hoverPoint);
    const params = row.dataset.row ? {key: row.dataset.row} : {event: row.dataset.eventKind, id: row.dataset.eventId};
    img.onload = () => {
      if (current !== state.currentHover) return;
      img.hidden = false;
      msg.hidden = true;
      placeHover(hoverPoint);
    };
    img.onerror = () => {
      if (current !== state.currentHover) return;
      img.removeAttribute("src");
      msg.textContent = "本地缺少可核实的原始图像";
    };
    img.src = picture(params);
    if (!row.dataset.row) return;
    try {
      const info = await request("item", {query: {key: row.dataset.row}});
      if (current === state.currentHover) {
        box.querySelector(".hover-description").textContent = info.description || info.source;
        placeHover(hoverPoint);
      }
    } catch {}
  }, 240);
}

let hoverPoint;
function placeHover(event) {
  hoverPoint = {clientX:event.clientX, clientY:event.clientY};
  const box = $("hover");
  if (!box.classList.contains("show")) return;
  const x = event.clientX + 16 + box.offsetWidth <= innerWidth - 6 ? event.clientX + 16 : event.clientX - box.offsetWidth - 16;
  box.style.left = Math.max(6,x) + "px";
  box.style.top = Math.max(6, Math.min(event.clientY + 12, innerHeight - box.offsetHeight - 6)) + "px";
}
function hideHover() { state.currentHover++; $("hover").classList.remove("show"); }

function navAdvanced() {
  set("advancedNav", Object.entries(advanced).map(([key, title]) =>
    sidebar(title, "advanced", key, state.adv === key)).join(""));
}

const calendarLabels={current:"当期联动",gun:"普通人形",equip:"普通装备",heavy:"重型制造与妖精",skin:"光辉典藏",coalition:"协议同归",rescue:"限定救援",exclusive:"专装打捞",logistics:"后勤大成功",heavy_gun:"重型人形",heavy_equip:"重型装备",fairy:"妖精制造"};
function calendarPanel(){
  const cal=state.events.calendar;
  if (!cal) return "";
  const {settings:cfg,groups,now,fairy,recommendations:rec}=cal;
  const date=n=>new Date(n*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
  const name=(k,i)=>state.events.groups[k==="collab"?"campaign":k].find(r=>r.id===i)?.name||String(i);
  const list=(k,ids)=>ids.map(i=>escape(name(k,i))).join("、")||"无";
  const button=(k,action,title)=>'<button class="btn btn-xs" data-cal="'+action+'" data-group="'+k+'">'+title+'</button>';
  const row=(k,title)=>{
    const g=groups[k], left=Math.max(0,g.end-now);
    return '<div id="coalitionStatus" style="padding:10px 0;border-top:1px solid #393939"><div class="h-title"><strong>'+title+' · '+(g.automatic?"自动":"指定")+'</strong><span class="muted">'+(g.paused?"已暂停":g.end?"余 "+Math.floor(left/86400)+" 天 "+Math.floor(left%86400/3600)+" 小时":"未开")+'</span></div>'+
      '<div>本期　'+list(k,g.active)+'</div><div class="muted">下期　'+list(k,g.upcoming)+'</div>'+
      '<div class="actions">'+button(k,"auto","恢复自动")+
      (g.end?button(k,g.paused?"resume":"pause",g.paused?"继续":"暂停")+(g.paused?"":button(k,"extend","延长 7 天")):"")+'</div></div>';
  };
  const rates=Object.entries(cfg.rates).map(([k,r])=>'<label style="display:flex;align-items:center;gap:5px"><input type="checkbox" data-rate="'+k+'"'+checked(r.enabled)+'>'+calendarLabels[k]+' × <input class="input" style="width:65px" type="number" min="1" max="10" step="0.1" data-factor="'+k+'" value="'+r.factor+'"></label>').join("");
  const slides=cfg.order.map((k,i)=>'<div class="h-title" data-slide="'+k+'"><label><input type="checkbox" data-visible="'+k+'"'+checked(!cfg.hidden.includes(k))+'>'+calendarLabels[k]+'</label><span>'+
    button(k,"up","上移")+button(k,"down","下移")+'</span></div>').join("");
  const body=Object.values(rec).filter(r=>r?.mid).map(r=>escape(r.title)+"（"+r.mid+"） · "+escape(r.names.join("、"))).join("<br>");
  return '<article class="card"><div class="h-title"><span class="lead">活动日历</span><span class="muted">联动每 21 天一期</span></div>'+
    (fairy?'<p>前进营地 · '+escape(fairy.title)+'　森林的馈赠 × 3160　余 '+(fairy.used==null?"未知":1-fairy.used)+'/1　'+date(fairy.end)+' 换为 '+escape(fairy.next)+'</p>':"")+
    '<p>灰域探查 · 基础专属自选 80 件，高阶专属自选 95 件</p>'+
    '<details><summary>本周推荐 · 不另加权</summary><p>'+body+'</p></details>'+
    '<p>当期联动　'+list("collab",groups.collab.active)+'　'+(groups.collab.end?date(groups.collab.end)+' 关卡与兑换同时结束':'未开放')+'</p>'+
    '<div class="actions"><select id="singleCollab" class="input">'+cal.collabs.map(i=>'<option value="'+i+'"'+(groups.collab.active.includes(i)?' selected':'')+'>'+escape(name("collab",i))+'</option>').join("")+'</select>'+button("collab","switch","切换当期联动")+'</div>'+
    '<p class="h-title"><strong>光辉典藏 · 服装与家具</strong><span>装扮总概率 5%　单抽 6 / 11 连 60 采购币</span></p>'+
    row("coalition","协议同归 · 28 天一期")+
    '<p class="muted">斯氏联合基地常驻。每 28 天轮换 3 位首领，10 期一轮。勾选只对本期生效，不改变下期排期。</p></article>'+
    '<article class="card"><details><summary>全年概率提升 · 单项设置</summary><div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:12px 0">'+rates+
    '</div><p>同类只加权一次，配方、保底及资格不变。后勤倍率调整大成功加成，重型装备仅在原生开放时有效。</p>'+button("display","rates","保存概率设置")+'</details></article>'+
    '<article class="card"><details><summary>主页海报 · 预览、顺序和间隔</summary><div id="slideOrder">'+slides+'</div><label>间隔（秒） <input type="number" class="input" id="slideSeconds" min="1" max="60" value="'+cfg.interval+'"></label>'+
    button("display","save","保存显示")+button("display","defaults","恢复海报默认")+
    '<div style="display:flex;gap:8px;flex-wrap:wrap">'+(cal.previews||[]).map(x=>'<figure style="margin:6px"><img style="width:170px;height:72px;object-fit:contain" src="'+escape(picture(x.query))+'"><figcaption>'+escape(x.title)+'</figcaption></figure>').join("")+'</div></details></article>';
}
function showPoolLimit() {
  const msg="最多同时开放 3 个首领限定池。请先取消一个已选首领，再勾选其他首领。0 号常驻池不占名额。";
  dialog("首领限定池已达上限", "<p>"+escape(msg)+"</p>",
    '<button class="btn btn-amber" id="ackPoolLimit">知道了</button>');
  $("ackPoolLimit").onclick=()=>$("dialog").close();
  $("ackPoolLimit").focus();
}

async function calendarClick(d,button){
  const group=d.group, action=d.cal, body={group,action};
  if(action==="up"||action==="down"){
    const row=button.closest("[data-slide]"), other=action==="up"?row.previousElementSibling:row.nextElementSibling;
    if(other)row.parentNode.insertBefore(action==="up"?row:other,action==="up"?other:row);
    return;
  }
  if(group==="collab" && action==="switch"){
    body.id=Number($("singleCollab").value);
    if(state.events.calendar.groups.collab.active.includes(body.id)){
      notice("已是当期联动，结束时间不变。");
      return;
    }
    if(!await confirmChange("切换后原联动关卡和兑换立即结束。新一期持续 21 天，已登录的游戏请重新登录更新入口。"))return;
  }
  if(action==="rates")body.rates=Object.fromEntries([...document.querySelectorAll("[data-rate]")].map(e=>[e.dataset.rate,{enabled:e.checked,factor:Number(document.querySelector('[data-factor="'+e.dataset.rate+'"]').value)}]));
  if(action==="defaults")body.defaults=true;
  if(action==="save"){
    body.interval=Number($("slideSeconds").value);
    body.order=[...$("slideOrder").children].map(e=>e.dataset.slide);
    body.hidden=[...document.querySelectorAll("[data-visible]")].filter(el=>!el.checked).map(e=>e.dataset.visible);
  }
  if(group!=="collab"&&!await confirmChange("确认"+button.textContent+"？只更新所选分组，游戏内请重登查看。"))return;
  notice("正在保存活动设置…");
  try{await request("event",{body});notice("活动设置已保存");}
  finally {if(state.page==="adv"&&state.adv==="events")await renderAdvanced();}
}

function eventPanel(group, items, title) {
  const current = state.events.active[group];
  const isActive = id => Array.isArray(current) ? current.includes(id) : current === id;
  return '<article class="card" data-event-panel="' + group + '"><div class="h-title"><span class="lead">' +
    escape(title) + '</span>' +
    '<span class="badge ok">已选 '+state.events.calendar.groups.coalition.active.length+' / 3</span></div>' +
    '<p class="muted">勾选立即开启，取消即关闭。满 3 个请先取消一位。手选只在本期生效，下期按原排期轮换。</p>' +
    '<div class="multi-list event-list">' + items.map(item => {
      const attributes = ' data-event-kind="' + group + '" data-event-id="' + escape(item.id) + '" data-preview="' +
        escape(item.name) + '" data-desc="' + escape(item.details) + '"';
      const active = isActive(item.id);
      if(item.permanent)
        return '<div class="multi-item"><span>'+escape(item.name)+'</span><span class="badge ok">常驻</span></div>';
      return '<label class="multi-item"'+attributes+'><span class="item-title" title="'+escape(item.name)+'">'+
        escape(item.name)+(active?' <span class="badge ok">运行中</span>':'')+
        '</span><span class="actions">'+(active?'':'<button type="button" class="btn btn-xs btn-amber" data-immediate="'+item.id+'">立即刷出</button>')+
        '<input aria-label="'+escape(item.name)+'" title="本期收归" type="checkbox" data-event-toggle="'+item.id+'"'+checked(active)+'></span></label>';
    }).join("") + '</div></article>';
}

function hongyuWeekCard(info) {
  if (!info || !Number.isInteger(info.day) || info.day<0 || info.day>7 || !/^[012]{7}$/.test(info.marks)) return "";
  // Same page and state atlas as the Unity home poster. Only the game can claim mail.
  const crop=(x,y,w,h,sx,sy,sw=w,sh=h)=>
    '<span aria-hidden="true" style="position:absolute;left:'+x/16+'%;top:'+y/9+'%;width:'+w/16+'%;height:'+h/9+
    '%;background-image:url(/ui/hyweek-atlas.png);background-size:'+140000/sw+'% '+150000/sh+
    '%;background-position:'+100*sx/(1400-sw)+'% '+100*sy/(1500-sh)+'%;background-repeat:no-repeat"></span>';
  const d=info.day, received=info.marks.split("2").length-1;
  const tags=Array.from(info.marks,(n,i)=>i%2
    ?crop(843+308*((i-1)/2),663,77,38,1200,470+48*n)
    :crop(662+231*(i/2),580,154,40,1200,220+48*n)).join("");
  const rewards=info.rewards, states=["未解锁","待领取","已领取"];
  const icons=rewards.map(r=>{
    const big=r.day%2, i=(r.day-1)/2, same=rewards.filter(t=>t.day===r.day);
    const gap=same.length===2?76:43;
    const mid=big?739+231*i:754+308*(r.day/2-1)+(same.indexOf(r)-(same.length-1)/2)*gap;
    const x=mid-(big?105:gap/2), y=big?351:646;
    const title="第"+r.day+"天　"+r.label+" ×"+r.quantity+"　·　"+states[info.marks[r.day-1]];
    const label=big?r.label:(same.length<4?"×":"")+r.quantity;
    return '<button type="button" data-week-detail="'+escape(title)+'" title="'+escape(title)+'" style="position:absolute;display:block;padding:0;min-width:0;border:none;background:none;color:#311920;cursor:pointer;left:'+
       x/16+'%;top:'+y/9+'%;width:'+(big?210:gap)/16+'%;height:'+(big?224:71)/9+'%;font-weight:700;font-size:'+
       (big?[1.6,1.27,1.1,1.36][i]:1)+'cqw;line-height:1;white-space:nowrap">'+
       '<img alt="" draggable="false" style="display:block;object-fit:contain;width:100%;height:'+(big?81:61)+'%;margin:0 auto '+(big?'0.55':'0.23')+'cqw" src="'+escape(picture({key:r.key}))+'">'+escape(label)+'</button>';
  }).join("");
  return '<article class="card hy-week"><div class="h-title"><span class="lead">红玉七日签到 · 绯星之约</span>'+
    '<span class="muted">累计 '+d+'/7 天　已领取 '+received+'/7</span></div>'+
    '<div role="group" aria-label="红玉七日签到奖励" style="position:relative;aspect-ratio:16/9;background:url(/ui/hyweek-page.png) center/contain no-repeat;container-type:inline-size">'+
    crop(1300,92,153,150,954,d*150)+crop(631,716,920,94,0,d*150+35,920,94)+tags+icons+
    '<span data-week-caption hidden aria-live="polite" style="position:absolute;left:39.5%;width:40%;bottom:3%;background:#590f22;color:#fff4da;line-height:3.6cqw;text-align:center;font-size:1.5cqw"></span>'+
    '<span style="position:absolute;left:79%;top:92.25%;width:18%;text-align:center;font-size:1.5cqw;font-weight:bold;color:#a61d33">'+
    (received===7?"已全部领取":"请在游戏邮箱领取")+'</span></div></article>';
}

function bindHongyuWeek(root) {
  const caption=root.querySelector("[data-week-caption]");
  if (!caption) return;
  let timer;
  root.querySelectorAll("[data-week-detail]").forEach(el=>el.addEventListener("click",()=>{
    clearTimeout(timer);
    caption.hidden=false;
    caption.textContent=el.dataset.weekDetail;
    if(el.animate && !window.matchMedia("(prefers-reduced-motion: reduce)").matches)
      el.animate([{transform:"scale(1)"},{transform:"scale(1.07)",filter:"brightness(1.2)"},{transform:"scale(1)"}],{duration:280});
    timer=setTimeout(()=>caption.hidden=true,3000);
  }));
}

async function renderAdvanced() {
  navAdvanced();
  const token=++state.advancedRequest, page=state.adv;
  const current=()=>token===state.advancedRequest&&state.adv===page&&state.page==="adv";
  if (page === "events") {
    set("advanced",'<div class="card">正在读取活动…</div>');
    const data=await request("events");
    if(!current())return;
    state.events=data;
  }
  if (page === "events") {
    set("advanced", calendarPanel() +
      '<div class="card h-title"><span class="lead">活动轮询</span><label><input type="checkbox" ' +
      'data-setting="home_banners"' + checked(state.events.home) + '> 主页活动海报</label></div>' +
      '<div class="event-panels">' + eventPanel("coalition", state.events.groups.coalition, "协议同归 · 选择首领") + '</div>');
  }
  if (state.adv === "signin") {
    if (!state.uid) {
      set("advanced",'<div class="card">请先在「账号与修改器」选择存档。</div>');
      return;
    }
    const uid = state.uid;
    set("advanced",'<div class="card">正在读取签到日历…</div>');
    const a=await request("attendance",{query:{uid}});
    if (!current() || uid!==state.uid) return;
    set("advanced",hongyuWeekCard(a.hongyu)+'<div class="card"><div class="h-title"><span class="lead">每日签到 · 30 天循环</span><span>下次签到第 '+a.day+' 天</span></div><div class="calendar">'+a.days.map((r,i)=>
    '<div class="field-row"><b>'+(i+1)+'</b>'+escape(r)+'</div>').join("")+'</div>'+(a.week.length?'<h4>新人 7 日签到</h4><div class="calendar">'+a.week.map((v,i)=>"<div class=field-row><b>"+(i+1)+"</b>"+escape(v)+"</div>").join("")+
      '</div>':'')+'<div class="actions"><button class="btn" id="resetSign"'+disabled(state.busy)+'>重置至第 1 天</button>'+
      '<span class="muted">仅调整下次每日签到的天数，保留今日领取状态。请先关闭游戏。</span></div></div>');
    bindHongyuWeek($("advanced"));
    $("resetSign").onclick=work(async e=>{
      const button=e.currentTarget;
      button.disabled=true;
      try{
        const saved=await request("reset-sign",{body:{uid}});
        if (state.adv==="signin" && uid===state.uid) await renderAdvanced();
        notice(saved.changed?"下次每日签到已重置为第 1 天，已保留存档版本。":"下次每日签到已经是第 1 天。");
      }finally{if(button.isConnected)button.disabled=Boolean(state.busy)}
    });
  }
  if (state.adv === "rules") renderRules();
  if (state.adv === "keys") renderKeys();
  if (state.adv === "toolbox") {
    const titles = {game:"客户端", save:"本地存档", log:"服务端日志", mods:"模组", runtime:"运行目录"};
    set("advanced", '<div class="card"><div class="h-title"><span class="lead">目录与工具箱</span></div>' +
      Object.entries(state.config.paths).map(([key, path]) => '<div class="field-row"><div><strong>' + titles[key] +
        '</strong><div class="muted description">' + escape(path) + '</div></div><button class="btn btn-sm" data-path="' +
        key + '">打开</button></div>').join("") +
      '<div class="actions spread"><button class="btn" id="buildLog">构建日志</button></div></div>');
    $("buildLog").onclick = work(async () => {
      const log = await request("log");
      dialog("本地构建日志", '<pre>' + escape(log.lines.join("\n") || "尚无构建记录") + '</pre>');
    });
  }
  if (state.adv === "map") {
    const controls = Object.entries(state.config.settingsLabels).filter(([key])=>key.startsWith("map_")).map(([key,title])=>
      '<label><input type="checkbox" data-setting="'+key+'"'+checked(state.settings[key])+'>'+escape(title)+'</label>').join("");
    set("advanced", '<div class="card"><div class="h-title"><span class="lead">实时战场地图</span>' +
      '<span id="mapInfo" class="muted">等待部署</span></div><svg id="map" class="map" aria-label="战场地图"></svg>' +
      '<div class="actions">'+controls+'</div><div id="mapDetails" class="muted"></div></div>');
    await updateMap();
  }
}

function renderRules() {
  const labels = state.config.settingsLabels;
  const settings = state.settings;
  const switches = Object.entries(labels).filter(([k]) => !k.startsWith("map_") && k!=="custom_keys");
  const simLabels = {sim_enemy_team:"模拟器敌队 ID", sim_runs:"模拟场数", sim_seed:"随机种子",
                     sim_limit_drone_seconds:"无人机限时（秒）", sim_limit_other_seconds:"其他单位限时（秒）"};
  set("advanced", '<div class="event-panels"><article class="card"><div class="h-title"><span class="lead">战斗与规则</span></div>' +
    switches.map(([k,name]) => '<label class="field-row"><span>' + escape(name) +
      '</span><input type="checkbox" data-setting="' + k + '"' + checked(settings[k]) + '></label>').join("") +
    '<label class="field-row">自定义靶机敌队<input class="input" id="targetPractice" value="' +
      escape(settings.target_practice) + '" placeholder="多个 ID 用逗号分隔"></label>' +
    Object.entries(state.config.simNumbers).map(([k, [min,max]]) => '<label class="field-row"><span>' + simLabels[k] +
      '</span><input data-number="' + k + '" type="number" min="' + min + '" max="' + max +
      '" value="' + escape(settings[k]) + '"></label>').join("") +
    '</article><article class="card"><div class="h-title"><span class="lead">GameConfig</span></div>' +
    state.config.gameConfig.map(([k,name,min,max]) => '<label class="field-row"><span>' + escape(name) +
      '</span><input data-game-config="' + k + '" type="number" min="' + min + '" max="' + max +
      '" value="' + escape(settings.game_config[k] ?? "") + '" placeholder="' + min + '–' + max + '"></label>').join("") +
    '<button id="saveConfig" class="btn btn-amber spread">保存规则值</button></article></div>');
  $("targetPractice").onchange = work(e => saveSettings({target_practice: e.target.value}));
  $("saveConfig").onclick = work(() => saveSettings({game_config: Object.fromEntries(
    [...document.querySelectorAll("[data-game-config]")].map(input => [input.dataset.gameConfig,input.value]))}));
}

function renderKeys() {
  set("advanced", '<div class="card"><div class="h-title"><span class="lead">快捷键</span>' +
    '<label><input type="checkbox" data-setting="custom_keys"' + checked(state.settings.custom_keys) +
    '> 启用自定义</label></div>' + state.config.keyActions.map(([id,name,group,initial]) =>
      '<label class="field-row"><span>' + escape(group + " · " + name) + '</span><select data-key="' + id +
      '" class="input">' + Object.entries(state.config.keyLabels).map(([key, caption]) =>
        '<option value="' + escape(key) + '"' + ((state.settings.keys[id] || initial) === key ? " selected" : "") +
        '>' + escape(caption) + '</option>').join("") + '</select></label>').join("") +
    '<button class="btn btn-amber spread" id="saveKeys">保存快捷键</button></div>');
  $("saveKeys").onclick = work(() => saveSettings({keys: Object.fromEntries(
    [...document.querySelectorAll("[data-key]")].map(input => [input.dataset.key,input.value]))}));
}

const sideColors = {ours:"#e4e4e7", enemy:"#f87171", neutral:"#93a1b5", hidden:"#3f4b5e", allied:"#34d399"};

let mapRequest = 0, mapRendered = 0;
async function updateMap() {
  if (closing || state.page !== "adv" || state.adv !== "map" || !$("map")) return;
  const view = $("map"), uid = state.uid, ticket = ++mapRequest;
  const data = await request("map");
  if (closing || view !== $("map") || uid !== state.uid || ticket < mapRendered ||
      state.page !== "adv" || state.adv !== "map") return;
  mapRendered = ticket;
  if (view.mapUid !== uid || view.mapMission !== data?.mission || !data?.nodes?.length) {
    view.mapSelection = null;
    view.mapUid = uid;
    view.mapMission = data?.mission;
  }
  if (!data?.nodes?.length) {
    view.replaceChildren();
    view.onclick = null;
    $("mapDetails").textContent = "";
    $("mapInfo").textContent = "当前没有进行中的战场";
    return;
  }
  $("mapInfo").textContent = (data.name || data.mission) + " · 第 " + data.turn + " 回合 · 行动力 " + data.ap;
  const xs = data.nodes.map(n => n.x), ys = data.nodes.map(n => n.y);
  const pad = 80;
  $("map").setAttribute("viewBox", [Math.min(...xs) - pad, -Math.max(...ys) - pad,
    Math.max(...xs) - Math.min(...xs) + 2 * pad, Math.max(...ys) - Math.min(...ys) + 2 * pad].join(" "));
  const byId = new Map(data.nodes.map(n => [n.id, n]));
  const links = [], nodes = [];
  const edges = new Set();
  for (const node of data.nodes) {
    for (const target of node.links) {
      const near = byId.get(target);
      const key = [node.id,target].sort().join("-");
      if (!near || edges.has(key)) continue;
      edges.add(key);
      links.push('<line x1="' + node.x + '" y1="' + -node.y + '" x2="' + near.x + '" y2="' + -near.y +
        '" stroke="#3f4b5e" stroke-width="8"/>');
    }
    const teams = node.echelons.map(e => e.label).join("、");
    const caption = [state.settings.map_ids && node.id, state.settings.map_buildings && node.building_name,
                     state.settings.map_chibis && teams].filter(Boolean).join(" · ");
    nodes.push('<g data-map-id="' + node.id + '"><circle cx="' + node.x + '" cy="' + -node.y + '" r="19" fill="' +
      (sideColors[node.side] || sideColors.neutral) + '"><title>' + escape(caption || node.id) + '</title></circle>' +
      (caption ? '<text x="' + node.x + '" y="' + (-node.y - 27) + '" fill="#eef2f7" font-size="26" ' +
        'text-anchor="middle">' + escape(caption) + '</text>' : "") + '</g>');
  }
  $("map").innerHTML = links.join("") + nodes.join("");
  const showDetails = id => {
    const node = byId.get(id);
    view.mapSelection = node ? id : null;
    $("mapDetails").textContent = node ? "节点 " + id + " · " +
      [node.building_name,node.echelons.map(e => e.label).join("、"),node.enemy_team && "敌队 " + node.enemy_team]
        .filter(Boolean).join(" · ") : "";
  };
  showDetails(view.mapSelection);
  view.onclick = event => showDetails(Number(event.target.closest("[data-map-id]")?.dataset.mapId));
}

let checkingBattle = false;
async function checkBattle() {
  if (checkingBattle || closing || !state.busy || !state.settings.confirm_battles) return;
  checkingBattle = true;
  let data;
  try { data = await request("battle"); }
  finally { checkingBattle = false; }
  if (closing || !state.busy || !state.settings.confirm_battles) return;
  const box = $("dialog");
  if (box.open) {
    const shown = $("dialogFoot").querySelector("[data-battle-id]");
    if (shown && shown.dataset.battleId !== String(data?.id)) {
      box.close();
      notice("原战果确认已失效，请按游戏当前提示操作。");
    }
    return;
  }
  if (!Number.isSafeInteger(data?.id) || data.id <= 0) return;
  dialog("战斗结算确认", '<pre>' + escape(JSON.stringify(data.summary || {}, null, 2)) + '</pre>' +
    '<p class="muted">拒绝后本场战果不计入。游戏会提示“非法操作！请重新登录！”，关闭提示并重新登录，再返回战役重打。</p>',
    '<button class="btn btn-danger" data-battle-id="' + data.id + '" data-result="false">拒绝并重打</button><button class="btn btn-green" data-battle-id="' + data.id + '" data-result="true">接受战果</button>');
}

function syncCoalitionPanel(panel,result,top) {
  state.events=result;
  const buffer=document.createElement("div");
  buffer.innerHTML=calendarPanel();
  $("coalitionStatus").replaceWith(buffer.querySelector("#coalitionStatus"));
  panel.outerHTML=eventPanel("coalition",result.groups.coalition,"协议同归 · 选择首领");
  document.querySelector('[data-event-panel="coalition"] .event-list').scrollTop=top;
}

async function refreshExpiredCoalition() {
  const panel=document.querySelector('[data-event-panel="coalition"]');
  const g=state.events?.calendar?.groups?.coalition;
  if (!panel || panel.dataset.saving || !g || g.paused || Date.now()<g.end*1000) return;
  const result=await request("events");
  if (panel.isConnected && !panel.dataset.saving && state.page==="adv" && state.adv==="events")
    syncCoalitionPanel(panel,result,panel.querySelector(".event-list").scrollTop);
}

async function updateEvent(panel, immediate = null, toggle = null) {
  const group = panel.dataset.eventPanel;
  if(group==="coalition"){
    const g=state.events.calendar.groups.coalition, active=g.active;
    const id=immediate ?? Number(toggle.dataset.eventToggle);
    const enable=immediate!==null || toggle.checked;
    if(panel.dataset.saving){
      if(toggle)toggle.checked=active.includes(id);
      return;
    }
    if(enable===active.includes(id))return;
    if(enable && active.length>=3){
      if(toggle)toggle.checked=false;
      return showPoolLimit();
    }
    const body={group,expected:active,serial:g.serial};
    if(immediate!==null)Object.assign(body,{action:"immediate",immediate});
    else Object.assign(body,{action:"manual",ids:enable?[...active,id]:active.filter(x=>x!==id)});
    panel.dataset.saving="1";
    const list=panel.querySelector(".event-list");
    const top=list.scrollTop;
    const controls=panel.querySelectorAll("input,button");
    controls.forEach(el=>el.disabled=true);
    try{
      const result=await request("event",{body});
      if(!panel.isConnected || state.adv!=="events" || state.page!=="adv")return;
      syncCoalitionPanel(panel,result,top);
      notice("收归名单已同步，重新进入收归页查看。");
    }catch(err){
      if(toggle)toggle.checked=active.includes(id);
      if(panel.isConnected && state.adv==="events" && state.page==="adv")await renderAdvanced();
      throw err;
    }finally{
      delete panel.dataset.saving;
      controls.forEach(el=>el.disabled=false);
    }
    return;
  }

}

const click = work(async event => {
  const button = event.target.closest("button");
  if (!button || button.disabled) return;
  const d = button.dataset;
  if (d.cal) return calendarClick(d,button);
  if (d.page) return go(d.page);
  if (d.account || "choice" in d) {
    return manageAccount(d.account || "select", d.choice);
  }
  if (d.switch) {
    const keys = d.switch.split(",");
    const enabled = !keys.every(k => state.settings[k]);
    return saveSettings(Object.fromEntries(keys.map(k => [k, enabled])));
  }
  if (d.tactical) {
    return saveSettings({tactics: {...state.settings.tactics, [d.tactical]: !state.settings.tactics[d.tactical]}});
  }
  if (d.do) {
    if (closing) return;
    if (d.do === "launch" && window.GFDeparture) {
      try {
        await GFDeparture.present(request,notice,data=>{
          const text="正在启动少女前线 · 服务 PID "+data.pid;
          pendingChild={pid:data.pid,stopping:false,text};
          notice(text);
        });
      } finally {
        await refreshStatus();
      }
      return;
    }
    if (d.do === "stop") {
      closing=true;
      renderStatus();
      notice("正在关闭游戏并等待本地服务退出…");
    }
    try {
      const data = await request(d.do, {body: {}});
      if (d.do === "launch" || data.pending) {
        const text = data.pending ? "已请求退出，仍在等待游戏或本地服务关闭。" :
          "已请求启动游戏 · 服务 PID " + data.pid;
        pendingChild = {pid:data.pid, stopping:Boolean(data.pending), text};
        notice(text);
      } else {
        pendingChild = null;
        notice(data.closed ? "游戏和本地服务已正常关闭" : "当前没有可关闭的客户端窗口");
      }
    } finally {
      closing=false;
      await refreshStatus();
    }
    return;
  }
  if (d.qty) { $("quantity").value = d.qty; renderRows(); return; }
  if (d.group || "category" in d || "rank" in d || "detail" in d || d.turn) {
    if (d.group) {
      state.group = d.group;
      const group = state.groups.find(g => g.id === state.group);
      state.category = ["gun","equip","fairy","sangvis"].includes(d.group) ? "" : group.categories[0].name;
      state.rank = "";
      state.detail = "";
    }
    if ("category" in d) { state.category = d.category; state.rank = ""; state.detail = ""; }
    if ("rank" in d) { state.rank = d.rank; state.detail = ""; }
    if ("detail" in d) state.detail = d.detail;
    state.offset = d.turn ? Math.max(0, state.offset + Number(d.turn) * state.limit) : 0;
    if (state.total && state.offset >= state.total && d.turn) return;
    clearInspector();
    return refreshCatalog();
  }
  if (d.inspect) return inspect(d.inspect);
  if (d.op) {
    const row = state.rows.find(r => r.key === button.closest("[data-row]").dataset.row);
    if (!row || !row.writable) return;
    if (d.op === "add") {
      if (canAddSingle(row)) addDraft(row, {action:"add", amount:1});
      return;
    }
    if (row.unique && canCount(row) && d.op !== "subtract") return;
    if (d.op === "unlock" || d.op === "full") return addDraft(row, {action: d.op});
    return changeQuantity([row], d.op, button.closest("[data-row]").querySelector("[data-amount]"));
  }
  if (d.rollback) return diff({restore: d.rollback});
  if (d.advanced) {
    state.adv = d.advanced;
    return renderAdvanced();
  }
  if ("immediate" in d) return updateEvent(button.closest("[data-event-panel]"), Number(d.immediate));
  if (d.path) {
    await request("paths", {body: {name: d.path}});
    return notice("已请求打开目录 · "+state.config.paths[d.path]);
  }
  if ("result" in d) {
    const box = $("dialog"), current = () => box.open &&
      $("dialogFoot").querySelector("[data-battle-id]")?.dataset.battleId === d.battleId;
    if (!d.battleId || !current() || box.dataset.sendingBattle === d.battleId) return;
    box.dataset.sendingBattle = d.battleId;
    try {
      const result = await request("battle", {body: {id: Number(d.battleId), send: d.result === "true"}});
      if (!current()) return;
      box.close();
      if (!result?.ok) throw new Error("该战斗确认已失效，请检查游戏状态。");
    } finally {
      if (box.dataset.sendingBattle === d.battleId) delete box.dataset.sendingBattle;
    }
  }
});

$("quick").addEventListener("change", work(async event => {
  const key = event.target.dataset.tacticalValue;
  if (key) await saveSettings({tactics: {...state.settings.tactics, [key]: Number(event.target.value)}});
}));

document.addEventListener("click", click);
$("rows").onclick = work(event => {
  if (event.target.closest("button,input,label")) return;
  const row = event.target.closest("[data-row]");
  if (row) return inspect(row.dataset.row);
});
$("rows").onkeydown = work(event => {
  if (event.target.matches("[data-row]") && event.key === "Enter") return inspect(event.target.dataset.row);
});
document.addEventListener("change", work(async event => {
  const d = event.target.dataset;
  if (d.setting) return saveSettings({[d.setting]: event.target.checked});
  if (d.number) return saveSettings({[d.number]: Number(event.target.value)});
  if (d.eventToggle) return updateEvent(event.target.closest("[data-event-panel]"), null, event.target);
}));
document.addEventListener("pointerover", event => {
  const row = event.target.closest("[data-preview]");
  if (row && !row.contains(event.relatedTarget)) hover(event, row);
});
document.addEventListener("pointermove", placeHover);
document.addEventListener("pointerout", event => {
  const row = event.target.closest("[data-preview]");
  if (row && !row.contains(event.relatedTarget)) hideHover();
});
document.addEventListener("scroll", hideHover, true);
$("rows").oninput = event => {
  if (event.target.matches("[data-amount]"))
    rowQuantities.set(event.target.closest("[data-row]").dataset.row, event.target.value);
};
$("rows").onchange = event => {
  if (!event.target.matches("[data-pick]")) return;
  const key = event.target.closest("[data-row]").dataset.row;
  const row = state.rows.find(r=>r.key===key);
  if (event.target.checked && row && canPick(row)) chosenRows.set(key,row);
  else chosenRows.delete(key);
  updateSelection();
};
$("pickPage").onchange = event => {
  for (const row of state.rows.filter(canBatchAdd)) {
    if (event.target.checked) chosenRows.set(row.key,row);
    else chosenRows.delete(row.key);
  }
  renderRows();
};
$("unselect").onclick = () => { chosenRows.clear(); renderRows(); };
$("bulkAdd").onclick = work(()=>changeQuantity([...chosenRows.values()],"batch",$("quantity")));
$("bulkRemove").onclick = work(()=>changeQuantity([...chosenRows.values()],"subtract",$("quantity")));
Owned.bind();
$("quantity").oninput = () => { renderRows(); };
$("refresh").onclick = work(async () => { clearInspector(); await refreshCatalog(); notice("已重新读取存档目录"); });
$("history").onclick = work(history);
$("clearDraft").onclick = work(async () => { state.draft = []; draftCount(); renderRows(); if (Owned.active()) await Owned.refresh(); notice("草稿已清空"); });
$("openDiff").onclick = work(() => diff());
let searchTimer;
$("search").oninput = () => { clearTimeout(searchTimer); clearInspector(); state.offset = 0;
  searchTimer = setTimeout(work(refreshCatalog), 180); };
$("applyDraft").onclick=work(()=>diff());
$("logs").onclick=work(async()=>dialog("构建日志","<pre>"+escape((await request("log")).lines.join("\\n")||"暂无构建记录")+"</pre>"));
draftCount();

// A covered GM window can resume before its next timer tick. Refresh both
// the bound game and any short-lived prompt without changing its decision.
let waking = false;
async function resumeTerminal() {
  if (closing || waking || document.hidden) return;
  waking = true;
  try {
    await refreshStatus();
    if (!closing && !document.hidden) await checkBattle();
  } finally {
    waking = false;
  }
}
window.addEventListener("focus", work(resumeTerminal));
document.addEventListener("visibilitychange", work(resumeTerminal));
setInterval(work(() => refreshStatus()), 5000);
setInterval(work(checkBattle), 850);
setInterval(work(updateMap), 1500);
work(async () => {
  await refreshStatus(true);
  notice("本地服务已连接");
  await checkBattle();
})();


