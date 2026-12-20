(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const button = $("zp-check");
  const box = document.createElement("dialog");
  box.id="zp-updates"; box.className="zp-window";
  box.setAttribute("aria-labelledby","zp-updates-title");
  box.innerHTML='<header class="zp-head"><div><small>ZERO PROTOCOL　/　UPDATES</small><h2 id="zp-updates-title">私服更新</h2></div><button class="btn btn-sm" type="button" id="zp-switch" aria-controls="zp-log">更新日志</button><button class="btn btn-sm" id="zp-close">关闭</button></header>'+
    '<section id="zp-main"><div class="zp-versions"><div>当前版本<strong id="zp-local">—</strong></div><div>最新版本<strong id="zp-remote">—</strong></div></div>'+
    '<div id="zp-result" role="status" aria-live="polite"></div><p id="zp-detail"></p>'+
    '<aside id="zp-network" role="note"><b>网络提示</b><span>新版安装器优先使用腾讯 CNB，备用源为 GitHub。旧安装器继续使用 GitHub。如 GitHub 连接不稳定，请提前准备好 VPN。</span></aside>'+
    '<footer><button class="btn" hidden id="zp-auto"></button><button class="btn btn-primary" id="zp-refresh">重新检查</button></footer></section><section id="zp-log" aria-label="历次更新" hidden></section>';
  document.body.append(box);
  const refresh=$("zp-refresh"), auto=$("zp-auto"), result=$("zp-result"), detail=$("zp-detail");
  let busy=false, state=null;
  $("zp-close").onclick=()=>box.close();
  function paint(){
    $("zp-local").textContent=state.current?"v"+state.current:"—";
    $("zp-remote").textContent=state.latest?"v"+state.latest:"—";
    auto.hidden=!state.installed;
    auto.textContent=state.automatic?"暂停自动更新":"开启自动更新";
    if(state.status==="missing"){
      result.textContent="未安装自动更新器";
      detail.textContent="请先退出游戏和 GM，安装零号协议更新补丁。";return;
    }
    const mode=state.automatic?"启动 GM 时会自动检查并安装私服更新。":"自动更新已暂停，仍可手动检查。";
    const tail=state.last_status?"\n最近记录："+state.last_status:"";
    if(state.status==="available"){
      result.textContent="发现新版本　"+(state.size/1048576).toFixed(1)+" MB";
      detail.textContent=(state.automatic?"退出游戏并重开 GM 即可自动下载并安装。":"请先开启自动更新，再退出游戏并重开 GM。")+tail;
    }else if(state.status==="current"){
      result.textContent="已是最新版本";
      detail.textContent=state.checked+"　·　已验证发布签名。"+mode;
    }else{
      result.textContent="未能连接更新源或验证版本清单";
      const why=state.error?"（"+state.error+"）":"";
      detail.textContent="当前版本仍可使用。"+why+"也可从百度网盘「零号协议-免解压整合版」下载新版补丁，退出游戏和 GM 后按包内说明安装。"+mode+tail;
    }
  }
  async function send(action){
    if(busy)return;
    busy=true;refresh.disabled=auto.disabled=true;
    if(action==="check"){
      result.textContent="正在检查私服版本…";
      $("zp-remote").textContent="—";detail.textContent="仅检查更新，不中断正在运行的游戏。";
    }
    try{
      const r=await fetch("/api/zero-update",{method:"POST",headers:{"Content-Type":"application/json","X-Griffin-Request":"1"},body:JSON.stringify({action}),signal:AbortSignal.timeout(30000)});
      if(!r.ok)throw Error();
      const row=await r.json();
      if(action==="check")state=row;else state.automatic=row.automatic;
      paint();
    }catch{
      result.textContent=action==="check"?"检查未完成，请重试":"设置未保存，请重试";
      detail.textContent="请确认 GM 已重启且本地服务可用。";
    }finally{busy=false;refresh.disabled=auto.disabled=false}
  }
  const view=$("zp-main"),log=$("zp-log"),switcher=$("zp-switch"),heading=$("zp-updates-title");
  let journal=null, requested=null, manual=false, acknowledging=false;
  async function local(body){
    const response=await fetch("/api/zero-update",{
      method:"POST",headers:{"Content-Type":"application/json","X-Griffin-Request":"1"},
      body:JSON.stringify(body),signal:AbortSignal.timeout(6000)
    });
    if(!response.ok)throw Error("local");
    return response.json();
  }
  function entries(){
    if(!requested)requested=local({action:"history"}).then(row=>{
      if(!Array.isArray(row.entries)||!row.entries.length)throw Error("empty");
      journal=row;
      return row;
    }).catch(error=>{requested=null;throw error});
    return requested;
  }
  function tab(notes){
    view.hidden=notes;log.hidden=!notes;
    heading.textContent=notes?"更新日志":"私服更新";
    switcher.textContent=notes?"检查更新":"更新日志";
    switcher.setAttribute("aria-controls",notes?"zp-main":"zp-log");
    box.classList.toggle("zp-reading",notes);
    if(!box.open)box.showModal();
    box.scrollTop=0;
  }
  function add(parent,tag,text,css){
    const el=document.createElement(tag);
    if(css)el.className=css;
    el.textContent=text;
    parent.append(el);
    return el;
  }
  function draw(row,first){
    log.replaceChildren();
    const active=row.entries.find(e=>e.version===row.current)||row.entries[0];
    add(log,"p",first?"已更新至 v"+active.version+"　·　本次更新":"已收录 "+row.entries.length+" 个版本　·　点击版本查看详情","zp-caption");
    for(const entry of row.entries){
      const item=add(log,"details","");
      item.open=entry===active;
      const top=add(item,"summary","");
      add(top,"span","v"+entry.version,"zp-number");
      add(top,"span",entry.title,"zp-topic");
      add(top,"time",entry.date);
      if(entry.version===row.current)add(top,"span","当前","zp-tag");
      const list=add(item,"ul","");
      for(const line of entry.items)add(list,"li",line);
    }
    log.scrollTop=0;
    acknowledge();
  }
  async function acknowledge(){
    if(acknowledging||!journal?.pending||!box.open||log.hidden||document.hidden||!log.querySelector("details[open]"))return;
    acknowledging=true;
    try{
      const result=await local({action:"seen",version:journal.current});
      if(result.ok)journal.pending=false;
    }catch{
      const caption=log.querySelector(".zp-caption");
      if(caption)caption.textContent="已显示本次更新，阅读状态未保存。";
    }finally{acknowledging=false}
  }
  async function showLog(){
    tab(true);
    log.textContent="正在读取本地更新日志…";
    try{
      const row=await entries();
      if(box.open&&!log.hidden)draw(row,false);
    }catch{log.textContent="未能读取更新日志，请关闭后重试。"}
  }
  function automatic(){
    if(manual||!journal?.pending||document.hidden||document.querySelector("dialog[open]"))return;
    manual=true;
    tab(true);
    draw(journal,true);
  }
  function start(){
    entries().then(automatic).catch(()=>{});
    document.addEventListener("close",automatic,true);
    document.addEventListener("visibilitychange",()=>{automatic();acknowledge()});
  }
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",start,{once:true});
  else start();
  switcher.onclick=()=>{
    manual=true;
    if(log.hidden)showLog();
    else {tab(false);if(!state&&!busy)send("check")}
  };
  button.onclick=()=>{manual=true;tab(false);send("check")};
  refresh.onclick=()=>send("check");
  auto.onclick=()=>{if(state)send(state.automatic?"pause":"resume")};
})();