(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const button = $("zp-check");
  const box = document.createElement("dialog");
  box.id="zp-updates"; box.className="zp-window";
  box.setAttribute("aria-labelledby","zp-updates-title");
  box.setAttribute("aria-describedby","zp-network");
  box.innerHTML='<header class="zp-head"><div><small>ZERO PROTOCOL　/　GITHUB</small><h2 id="zp-updates-title">私服更新</h2></div><button class="btn btn-sm" id="zp-close">关闭</button></header>'+
    '<section><div class="zp-versions"><div>当前版本<strong id="zp-local">—</strong></div><div>最新版本<strong id="zp-remote">—</strong></div></div>'+
    '<div id="zp-result" role="status" aria-live="polite"></div><p id="zp-detail"></p>'+
    '<aside id="zp-network" role="note"><b>网络提示</b><span>更新包从 GitHub 下载。如访问不稳定，请提前开启 VPN，并保持连接直到下载完成。</span></aside>'+
    '<footer><button class="btn" hidden id="zp-auto"></button><button class="btn btn-primary" id="zp-refresh">重新检查</button></footer></section>';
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
    if(state.status==="available"){
      result.textContent="发现新版本　"+(state.size/1048576).toFixed(1)+" MB";
      detail.textContent=state.automatic?"退出游戏并重开 GM 即可自动下载并安装。":"请先开启自动更新，再退出游戏并重开 GM。";
    }else if(state.status==="current"){
      result.textContent="已是最新版本";
      detail.textContent=state.checked+"　·　已验证发布签名。"+mode;
    }else{
      result.textContent="未能连接 GitHub 或验证版本清单";
      detail.textContent="当前版本仍可使用。也可从百度网盘「零号协议-免解压整合版」下载新版补丁，退出游戏和 GM 后按包内说明安装。"+mode;
    }
  }
  async function send(action){
    if(busy)return;
    busy=true;refresh.disabled=auto.disabled=true;
    if(action==="check"){
      result.textContent="正在检查 GitHub 上的私服版本…";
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
  button.onclick=()=>{if(!box.open)box.showModal();send("check")};
  refresh.onclick=()=>send("check");
  auto.onclick=()=>{if(state)send(state.automatic?"pause":"resume")};
})();