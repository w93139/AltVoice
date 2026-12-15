"use strict";

const $ = (selector, parent = document) => parent.querySelector(selector);
const $$ = (selector, parent = document) => Array.from(parent.querySelectorAll(selector));
const icon = name => `<svg aria-hidden="true" class="ico"><use href="/static/icons.svg#${name}"></use></svg>`;
const button = (name, title, attrs) => `<button type="button" class="icon" aria-label="${title}" title="${title}" ${attrs}>${icon(name)}</button>`;
const esc = v => String(v).replace(/[&<>"']/g, ch => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[ch]);
const clock = n => Math.floor(n / 60) + ":" + String(Math.floor(n % 60)).padStart(2, "0");
const size = n => n>=1e9?(n/1e9).toFixed(2)+" GB":n ? (n / 1000000).toFixed(2) + " MB" : "0 MB";
const shortDate = stamp => new Date(stamp * 1000).toLocaleString("zh-CN", {
  month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hour12:false
});
const audio = $("#audio");
const dialog = $("#dialog");
const S = {voices:[], songs:[], works:[], job:null, missing:[], bound:false};
const find = (group, id) => S[group].find(row => row.id === id);
const chosen = {song:localStorage.song || "", voice:localStorage.voice || ""};
let filter = "all", toastTimer, jobTimer, afterJob, busy = false;
let currentWork = "", currentUrl = "", currentTrack = "result";
const empty = (art, title) => `<div class="empty">${icon(art)}<span>${title}</span></div>`;

function message(text, warning=false) {
  clearTimeout(toastTimer);
  const bar = $("#toast");
  bar.textContent = text;
  bar.hidden = false;
  bar.classList.toggle("failure", warning);
  toastTimer = setTimeout(() => bar.hidden = true, warning ? 7000 : 3100);
}
function alertBar(text = "") {
  $("#warning").textContent = text;
  $("#warning").hidden = !text;
}
function modal(title, content) {
  stopAudio();
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = content;
  if (!dialog.open) dialog.showModal();
  updateBusy();
}
function page() {
  return ["studio","voices","history"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "studio";
}
function switchPage() {
  const active = page();
  if (dialog.open) dialog.close();
  for (const key of ["studio","voices","history"]) {
    $("#"+key).hidden = key !== active;
    const link = $('nav a[href="#'+key+'"]');
    if (key === active) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  $("#latest").hidden = active !== "studio";
  $("#playback").hidden = active !== "studio" || !currentWork;
  document.title = "AltVoice · " + $("#"+active+" h1").textContent;
  stopAudio();
  drawWave();
  window.scrollTo(0,0);
}
function updateBusy() {
  $$("[data-job],[data-track]").forEach(el => el.disabled = busy || el.hasAttribute("data-missing"));
  const song=find("songs",chosen.song),voice=find("voices",chosen.voice);
  const ready=song && voice && (voice.local || voice.cloud) && !S.missing.length && !busy;
  $("#preview").disabled=!ready || (mode==="manual" && !$("#start").validity.valid);
  $("#full").disabled=!ready;
  $("#preview").title=ready?"试听选段":(!song?"先导入原唱歌曲":!voice?"请选择目标音色":"请检查文件或任务状态");
  $("#full").title=$("#preview").title;
  $("#startChoice").disabled=busy;
  $("#waveRange").disabled=busy;
  $("#start").disabled=busy;
  if(busy)menu(false);
  $("#sync").disabled = busy || !S.bound;
  $("#reset").disabled = busy || !(chosen.song || chosen.voice || currentWork);
}
function choose(kind, id) {
  chosen[kind] = id;
  localStorage.setItem(kind,id);
  currentWork = "";
  stopAudio();
  dialog.close();
  if (kind === "song") {
    setMode("auto",0);
  }
  location.hash = "studio";
  render();
}
function stopAudio() {
  excerpt=false;
  if($("#seek")){$("#seek").value=0;$("#now").textContent="0:00";}
  audio.pause();
  currentUrl = "";
  audio.removeAttribute("src");
  audio.load();
  drawWave();
  paintAudio();
}
function playToggle(path) {
  if (currentUrl !== path) {
    audio.src = path;
    currentUrl = path;
  } else if (!audio.paused) {
    return audio.pause();
  }
  audio.play().catch(error => {
    if (error.name !== "AbortError") message("音频暂时无法播放，请检查文件是否仍在本机。",true);
  });
}
function paintAudio() {
  $$("[data-play]").forEach(el => {
    const on = !audio.paused && currentUrl === el.dataset.play;
    if (el.dataset.on === String(on)) return;
    el.dataset.on = String(on);
    el.title = on ? "暂停" : "播放";
    el.setAttribute("aria-label", el.title);
    el.innerHTML = icon(on ? "pause" : "play");
  });
  const listening=excerpt && !audio.paused;
  if($("#listen").dataset.active!==String(listening)){
    $("#listen").dataset.active=String(listening);
    $("#listen").innerHTML=icon(listening?"pause":"play");
    $("#listen").setAttribute("aria-label",listening?"暂停选段":$("#listen").title);
  }
  if (currentWork && currentUrl === $("#playback [data-play]")?.dataset.play && $("#seek")) {
    $("#seek").value = audio.currentTime;
    $("#now").textContent = clock(audio.currentTime);
  }
}
function playButton(kind,id) {
  return button("play","播放",'data-play="/media/'+kind+'/'+id+'"');
}
function setAB(kind,id) {
  const prev=$("#playback [data-play]");
  if (prev.dataset.play==="/media/"+kind+"/"+id)return;
  const shouldPlay = currentUrl===prev.dataset.play && !audio.paused;
  const at = Number($("#seek").value);
  excerpt=false;
  currentTrack = kind;
  if(kind==="result")activeVersion=id;
  currentUrl = "/media/"+kind+"/"+id;
  audio.src = currentUrl;
  audio.currentTime = at;
  if (shouldPlay) audio.play().catch(e => {if(e.name!=="AbortError")message("播放失败",true);});
  $$("[data-track]").forEach(el=>el.setAttribute("aria-pressed", String(el.dataset.track===kind && el.dataset.id===id)));
  prev.dataset.play=currentUrl;
  const v=find("works",activeVersion);
  if(!v){currentWork="";stopAudio();$("#playback").hidden=true;return;}
  chosen.voice=v.voice_id;
  localStorage.setItem("voice",chosen.voice);
  slot("voice");
  updateBusy();
  $("#playback a[download]").href="/media/result/"+activeVersion+"?export=true";
  $("#playback .songText small").innerHTML=workDesc(v)+" · 耗时 "+v.elapsed+" 秒";
  paintAudio();
}
function showWork(id, focus=true) {
  const work = find("works",id);
  if (!work) return;
  stopAudio();
  currentWork = id;
  currentTrack = "result";
  const block = $("#playback");
  block.hidden = false;
  block.innerHTML = `
    <div class="section-title"><h2>对比试听</h2>
    ${button("x","收起对比",'id="hidePlayer"')}</div>
    <div class="comparison">
      <div class="songText"><strong>${esc(work.title)}</strong><small>${workDesc(work)} · 耗时 ${work.elapsed} 秒</small></div>
      ${versions(work)}
      <a class="secondary" download href="/media/result/${id}?export=true">${icon("download")}导出 WAV</a>
      <div class="timeline">${playButton("result",id)}<span id="now">0:00</span><input id="seek" type="range" min="0" max="${work.seconds}" value="0" step="0.01" aria-label="进度"><span>${clock(work.seconds)}</span></div>
    </div>`;
  $("#seek").oninput = event => {
    const url = $("#playback [data-play]").dataset.play;
    excerpt=false;
    if (currentUrl !== url) {
      currentUrl = url;
      audio.src = url;
    }
    audio.currentTime = Number(event.target.value);
    $("#now").textContent = clock(audio.currentTime);
  };
  $("#hidePlayer").onclick = () => { currentWork = ""; stopAudio(); block.hidden = true; };
  if (focus) requestAnimationFrame(()=>block.scrollIntoView({
    behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"instant":"smooth",block:"nearest"
  }));
}
function slot(kind) {
  const isSong = kind === "song";
  const row = find(isSong?"songs":"voices", chosen[kind]);
  const element = $("#"+kind+"Slot");
  const art = `<img class="illustration" alt="" src="/static/${isSong?"record":"mic"}.webp">`;
  if (!row) {
    element.innerHTML = `<button class="drop" type="button" data-add="${kind}" data-job>
      ${art}
      <span class="dropIcon">${icon(isSong?"upload":"plus")}</span>
      <span class="dropName">${isSong ? "导入歌曲" : "添加音色"}</span>
      <small>${isSong ? "WAV · MP3 · M4A · FLAC" : "参考歌曲或清唱人声"}</small>
    </button>`;
  } else {
    element.innerHTML = `<div class="selected">
      ${art}
      <strong title="${esc(isSong?row.title:displayName(row)) }">${esc(isSong?row.title:displayName(row)) }</strong>
      <small>${isSong ? clock(row.seconds) : esc(displayLabel(row)) + " · " + clock(row.seconds) + " · " + statusText(row)}</small>
      <div class="mini">${!isSong && !row.local && !row.cloud ? "" : !isSong && !row.local ? button("cloud-download","下载到本机",'data-job data-action="download" data-key="'+row.id+'"') : playButton(kind,row.id)}
        <button data-add="${kind}" class="plain" data-job>${icon("repeat-2")}更换</button>
      </div></div>`;
  }
}
function statusText(v) {
  if (v.conflict) return "名称冲突";
  return v.cloud ? v.local ? "本机与私库" : "仅私库" : v.local ? "仅本机" : "文件缺失";
}
function voiceRow(v, selectMode=false) {
  const play = v.local ? playButton("voice",v.id) : icon("cloud");
  const cloudControl = !v.cloud && v.local && !v.conflict && S.bound ?
    button("cloud-upload","上传到私库",`data-key="${v.id}" data-action="upload" data-job`) :
    v.cloud ? button(v.local?"hard-drive":"cloud-download",v.local?"释放本机空间":"下载到本机",
      `data-key="${v.id}" data-action="${v.local?"release":"download"}" data-job`) : "";
  return `<div class="entry voice">
      <div class="lead">${play}</div>
      <div class="songText"><strong>${esc(displayName(v))}</strong><small>${esc(displayLabel(v))} · ${clock(v.seconds)}</small></div>
      <span class="availability">${icon(v.cloud?"cloud":"hard-drive")}${statusText(v)}</span>
      ${selectMode ? "" : '<span class="detail">'+size(v.size)+'</span>'}
      <div class="rowActions">${selectMode?"":button("star",v.favorite?"取消收藏":"收藏音色",'data-job data-fav="'+v.id+'" aria-pressed="'+!!v.favorite+'"')+cloudControl+button("pencil-line","管理音色",'data-job data-edit="'+v.id+'"')}
        <button ${!v.local&&!v.cloud&&!v.conflict?"disabled data-missing":""} class="plain chooseRow" data-choose="voice" data-key="${v.id}" data-job>${v.local?"使用":"下载并使用"}${icon("chevron-right")}</button>
      </div></div>`;
}
function renderVoices() {
  const match = $("#findVoice").value.trim().toLowerCase();
  const rows = S.voices.filter(v => (displayName(v) + " " + displayLabel(v)).toLowerCase().includes(match) && (voiceView==="all" || v[voiceView])).sort((a,b)=>Number(!!b.favorite)-Number(!!a.favorite));
  $("#voiceList").innerHTML = groups(rows,displayName,voiceRow,"voice") || empty("mic-vocal",match?"未找到音色":"暂无音色");
  $("#sizes").textContent = S.voices.length + " 段 · 本机 " + size(S.voices.reduce((sum,v)=>sum+(v.local?v.size:0),0)) +
    (S.bound ? " · 私库 "+size(S.voices.reduce((sum,v)=>sum+(v.cloud?v.size:0),0)) : " · 私库未绑定");
  updateBusy();
  paintAudio();
}
function workRow(w) {
  return `<div class="entry work">
    <div class="lead">${playButton("result",w.id)}</div>
    <div class="songText"><strong>${esc(w.title)}</strong>
      <small>${workDesc(w)}</small></div>
    <span class="detail">${shortDate(w.created)}</span>
    <div class="rowActions"><button class="plain" data-job data-compare="${w.id}">${icon("headphones")}对比</button>
      <a title="导出 WAV" aria-label="导出 WAV" class="icon" download href="/media/result/${w.id}?export=true">${icon("download")}</a>
      ${button("trash-2","移到废纸篓",'data-job data-trash="'+w.id+'"')}</div></div>`;
}
function renderWorks() {
  const match = $("#findWork").value.trim().toLowerCase();
  const rows = S.works.filter(w => (filter==="all"||w.mode===filter) && (w.name + " " + w.title+" "+w.label).toLowerCase().includes(match));
  const fallback = empty("disc-3","暂无作品");
  $("#works").innerHTML = groups(rows,w=>w.title,workRow,"work") || (match ? empty("search","未找到作品") : fallback);
  $("#recentList").innerHTML = S.works.slice(0,3).map(workRow).join("") || fallback;
  updateBusy();
  paintAudio();
}
function render() {
  $("#health").textContent = S.missing.length ? "环境待检查" : "本机就绪";
  $("#status").classList.toggle("issue", Boolean(S.missing.length));
  slot("song");
  slot("voice");
  loadWave();
  renderVoices();
  renderWorks();
  if (!currentWork) $("#playback").hidden = true;
  updateBusy();
}

async function request(path, body, file) {
  const response = await fetch(path, body === undefined && !file ? {} : {
    method:"POST", headers:{"X-AltVoice":"1","Content-Type":file?"application/octet-stream":"application/json"},
    body:file || JSON.stringify(body)
  });
  let out = {};
  try {out = await response.json();} catch {throw new Error("本地服务暂时不可用");}
  if (!response.ok) throw new Error(typeof out.detail === "string"?out.detail:"请检查输入和文件。");
  return out;
}
async function refresh() {
  Object.assign(S,await request("/api/state"));
  render();
}
async function begin(path, body, file, cb) {
  if (busy) return message("已有任务在处理。");
  alertBar();
  stopAudio();
  dialog.close();
  busy = true;
  updateBusy();
  afterJob = cb || "";
  try {
    const job = await request(path,body,file);
    const length=find("songs",chosen.song)?.seconds||0;
    const duration=body.mode==="preview"?Math.min(20,length-(body.start||0)):length;
    const recent=S.works.filter(w=>w.seconds>=10 && w.elapsed>0).slice(0,5);
    const rate=recent.length?recent.reduce((s,w)=>s+w.elapsed/w.seconds,0)/recent.length:2.8;
    const estimate=body.mode?Math.ceil(Math.max(24,duration*rate+length*.08)):0;
    const pending={id:job.id,intent:afterJob,estimate,key:body.key||""};
    localStorage.setItem("altPending",JSON.stringify(pending));
    await monitor(job,pending);
  } catch(error) { resetProgress(); alertBar(error.message); }
}
function resetProgress() {
  clearTimeout(jobTimer);
  busy = false;
  $("#progress").hidden = true;
  updateBusy();
}
async function monitor(job,pending={}) {
  S.job = job;
  clearTimeout(jobTimer);
  if (!job || (pending.id && pending.id!==job.id)){
    resetProgress();await refresh();return alertBar("任务已结束，请查看历史记录。");
  }
  if (job.status === "running") {
    busy = true;
    updateBusy();
    $("#progress").hidden = false;
    if ($("#phase").textContent !== job.phase) $("#phase").textContent = job.phase;
    $("#elapsed").textContent = clock(Math.max(0,Date.now()/1000-job.started));
    const remain=pending.estimate-Math.max(0,Date.now()/1000-job.started);
    $("#estimate").textContent=pending.estimate ? (remain>0?"预计还需 "+clock(Math.ceil(remain)):"正在处理，已超过预计时间"):"";
    $("progress").value = job.percent;
    $("#cancel").hidden = !job.cancelable;
    jobTimer = setTimeout(async ()=>{
      try { await monitor(await request("/api/job?key="+job.id),pending); }
      catch(error) { resetProgress(); alertBar("本地服务连接中断，请刷新重试。"); }
    },800);
    return;
  }
  resetProgress();
  await refresh();
  if(!pending.id) return;
  if(JSON.parse(localStorage.altPending||"null")?.id===job.id)localStorage.removeItem("altPending");
  const cb=pending.intent;
  if (job.status === "error") return alertBar(job.phase);
  if (job.status === "cancelled") return message("任务已取消");
  const data = job.result;
  if (job.kind === "song" || job.kind === "voice") {
    choose(job.kind,data.id);
    if (job.kind === "voice") message(data.reused ? "已复用音色 · "+data.name+" · "+data.label : "已存入本机音色库 · 起点 "+clock(data.start));
  } else if (["preview","full"].includes(job.kind)) {
    restoreWork(data);
  } else {
    const notes = {cleanup:"临时缓存已清理",preference:"本机音色信息已更新",trashVoice:"本机音色已移到废纸篓",upload:"音色已存入私库", sync:"私库目录已刷新", download:"音色已下载", release:"已释放本机空间",trash:"作品已移到废纸篓"};
    message(notes[job.kind] || "完成");
  }
  if(cb==="use" && data?.id===pending.key)choose("voice",data.id);
  if(cb==="picker")showLibrary();
  if(cb==="storage")storage();
  if(job.kind==="trash"){currentWork="";$("#playback").hidden=true;}
  if(job.kind==="trashVoice" && chosen.voice===pending.key)choose("voice","");
}
function uploadFile(file, params) {
  if (!file) return;
  if (file.size > 250*1024*1024) return message("文件大小超过 250 MB。",true);
  return begin("/api/import?"+new URLSearchParams(params),{},file);
}
function songFile(file) {
  if (file) uploadFile(file,{kind:"song",title:file.name.replace(/\.[^.]+$/,"").slice(0,150)});
}
function newVoice(file) {
  if (busy) return;
  const artists = [...new Set(S.voices.map(displayName))];
  modal("添加音色",`<form id="voiceForm">
    <div class="field artistBox"><label for="artistName">歌手或音色名称</label>
      <input id="artistName" name="name" role="combobox" aria-expanded="false" aria-autocomplete="list" aria-controls="artists" maxlength="48" required placeholder="音色名称" autocomplete="off">
      <div id="artists" role="listbox" aria-label="已有歌手" hidden></div></div>
    <label class="field">片段名称<input name="label" maxlength="48" required value="片段 ${S.voices.length+1}" autocomplete="off"></label>
    <label class="field">参考音频<input name="file" type="file" accept="audio/*,.m4a,.flac,.aiff" required></label>
    <fieldset><legend>素材类型</legend>
      <label><input type="radio" name="type" value="mixed" checked>带伴奏的歌曲</label>
      <label><input type="radio" name="type" value="dry">纯人声</label></fieldset>
    <label class="field">参考起点（秒）<input name="start" type="number" min="0" step="0.1" placeholder="自动选段，最长 15 秒"></label>
    <div class="modal-foot">${icon("hard-drive")}仅存本机<button class="primary" data-job>${icon("plus")}提取音色</button></div>
  </form>`);
  const form = $("#voiceForm");
  artistPicker($("#artistName"),artists);
  if (file) {
    const files = new DataTransfer();
    files.items.add(file);
    form.elements.file.files = files.files;
  }
  form.onsubmit = e => {
    e.preventDefault();
    const values = new FormData(form);
    const params = {kind:"voice",name:values.get("name"),label:values.get("label"),dry:values.get("type")==="dry"};
    if (values.get("start") !== "") params.start = values.get("start");
    uploadFile(values.get("file"),params);
  };
}
function showLibrary() {
  modal("选择音色",`
    <div class="pickerTools">
      <label class="search">${icon("search")}<input id="pickerQuery" type="search" placeholder="搜索音色" aria-label="搜索音色库"></label>
      ${S.bound?button("refresh-cw","刷新私库",'id="pickerSync" data-job'):""}
      <button id="pickerAdd" class="plain" data-job>${icon("plus")}添加音色</button>
    </div><div id="libraryItems"></div>`);
  const redraw = () => {
    const query = $("#pickerQuery").value.trim().toLowerCase();
    const list = S.voices.filter(v=>(displayName(v) + " " + displayLabel(v)).toLowerCase().includes(query));
    $("#libraryItems").innerHTML = list.map(v=>voiceRow(v,true)).join("") || empty("mic-vocal",query?"未找到音色":"暂无音色");
    updateBusy();
    paintAudio();
  };
  $("#pickerQuery").oninput = ()=>{stopAudio();redraw();};
  $("#pickerAdd").onclick = () => newVoice();
  if ($("#pickerSync")) $("#pickerSync").onclick = () => library("sync","","picker");
  redraw();
}
function recentSongs() {
  modal("最近导入",S.songs.map(s=>`
    <div class="entry smallRow">${playButton("song",s.id)}
      <div class="songText"><strong>${esc(s.title)}</strong><small>${clock(s.seconds)}</small></div>
      <button class="plain" data-choose="song" data-key="${s.id}" data-job>选择${icon("chevron-right")}</button></div>`
    ).join("")+ '<div class="modal-foot"><button data-add="song" class="secondary" data-job>'+icon("plus")+'导入歌曲</button></div>');
}
function library(action,key="",cb) {
  const run = () => begin("/api/library",{action,key,confirmed:true},null,cb);
  if (!["release","upload"].includes(action)) return run();
  const entry = find("voices",key);
  const upload = action === "upload";
  const title = upload ? "上传到 GitHub 私库" : "释放本机空间";
  const details = upload ? "仅上传以上名称、片段和校验信息。私库的 Git 历史会保留文件。请确认你有权存储此音频。" :
    "校验私库副本后删除本机片段。下次使用时会重新下载。";
  modal(title,`<p><strong>${esc(entry.name)} · ${esc(entry.label)}</strong> · ${size(entry.size)}</p>
    <p>${details}</p><div class="modal-foot"><button class="plain" data-close>取消</button>
    <button class="primary" id="confirmed" data-job>${icon(upload?"cloud-upload":"hard-drive")}${upload?"确认上传":"确认释放"}</button></div>`);
  $("#confirmed").onclick = run;
}
function submit(mode) {
  if (!find("songs",chosen.song)) return message("请先导入原唱歌曲。");
  if (!find("voices",chosen.voice)) return message("请选择目标音色。");
  const start = mode === "preview" && !$("#manual").hidden ? Number($("#start").value):null;
  if (start !== null && (!$("#start").checkValidity() || start > find("songs",chosen.song).seconds-3))
    return message("请调整起点，至少保留 3 秒。",true);
  begin("/api/convert",{...chosen,mode,start});
}
function setup() {
  $(".skip").onclick = event => {
    event.preventDefault();
    $("#main").focus({preventScroll:true});
    $("#main").scrollIntoView({block:"start"});
  };
  $$("[data-i]").forEach(el=>el.outerHTML=icon(el.dataset.i));
  $("#sync").onclick = () => library("sync");
  $("#recent").onclick = recentSongs;
  $("#choose").onclick = showLibrary;
  $("#add").onclick = () => newVoice();
  $("#close").onclick = () => dialog.close();
  $("#preview").onclick = () => submit("preview");
  $("#full").onclick = () => submit("full");
  $("#status").onclick = () => modal("本机环境",
    `<div class="infoLine">AltVoice <span>v${esc(S.version)}</span></div>
    <div class="infoLine">YingMusic-SVC · UVR <span>${S.missing.length?"缺少 "+esc(S.missing.join("、")):"已安装"}</span></div>
    <div class="infoLine">GitHub 私库 <span>${S.bound?"已绑定":"未绑定"}</span></div>`);
  $("#cancel").onclick = () => request("/api/cancel/"+S.job.id,{}).catch(e=>message(e.message,true));
  controls();
  $("#findVoice").oninput = ()=>{stopAudio();renderVoices();};
  $("#findWork").oninput = ()=>{stopAudio();renderWorks();};
  $("#reset").onclick = () => {
    choose("voice","");
    choose("song","");
    alertBar();
  };
  $("#songFile").onchange = e => {songFile(e.target.files[0]); e.target.value = "";};
  $("#filters").onclick = e => {
    const item = e.target.closest("button");
    if (!item) return;
    stopAudio();
    filter = item.dataset.mode;
    $$("#filters button").forEach(el=>el.setAttribute("aria-pressed", String(el===item)));
    renderWorks();
  };
  for (const box of $$("[data-drop]")) {
    box.ondragover = e => {e.preventDefault(); box.classList.add("drag");};
    box.ondragleave = () => box.classList.remove("drag");
    box.ondrop = e => {
      e.preventDefault();
      box.classList.remove("drag");
      if (busy) return;
      const file = e.dataTransfer.files[0];
      if (box.dataset.drop === "song") songFile(file);
      else newVoice(file);
    };
  }
  document.addEventListener("click",e=>{
    const control = e.target.closest("button");
    if (!control) return;
    const data = control.dataset;
    if ("close" in data) return dialog.close();
    if (data.add === "song") {dialog.close(); return $("#songFile").click();}
    if (data.add === "voice") return newVoice();
    if (data.track) return setAB(data.track,data.id);
    if (data.play) {excerpt=false;return playToggle(data.play);}
    if(data.fav){
      const v=find("voices",data.fav);
      return pref(v,!v.favorite);
    }
    if(data.edit)return editVoice(find("voices",data.edit));
    if(data.folder)return request("/api/folder/"+data.folder,{}).catch(e=>message(e.message,true));
    if (data.action) return library(data.action,data.key);
    if (data.trash) {
      const work = find("works",data.trash);
      modal("移到废纸篓",`<p><strong>${esc(work.title)} · ${workDesc(work)} · ${shortDate(work.created)}</strong></p>
        <p>将移除这条历史记录及其对比音频。原始歌曲、音色和导出的文件都会保留。</p>
        <div class="modal-foot"><button class="plain" data-close>取消</button>
        <button class="primary" id="trashWork" data-job>${icon("trash-2")}确认移除</button></div>`);
      $("#trashWork").onclick = () => begin("/api/works/"+data.trash+"/trash?confirmed=true",{});
      return;
    }
    if (data.choose) {
      if (data.choose === "voice" && !find("voices",data.key).local)
        return library("download",data.key,"use");
      return choose(data.choose,data.key);
    }
    if (data.compare && !busy) {
      const w = find("works",data.compare);
      restoreWork(w);
    }
  });
  document.addEventListener("toggle",e=>{
    if(e.target.matches("details:not([open])") && e.target.querySelector("[data-on=true]"))stopAudio();
  },true);
  dialog.addEventListener("close",()=>{if (!dialog.open) stopAudio();});
  window.addEventListener("hashchange",switchPage);
  ["play","pause","ended","timeupdate"].forEach(event=>audio.addEventListener(event,paintAudio));
  switchPage();
}
async function init() {
  setup();
  try {
    await refresh();
    const saved=JSON.parse(localStorage.altStart||"null");
    if(saved?.song===chosen.song && find("songs",chosen.song) && Number.isFinite(saved.at))
      setMode("manual",saved.at);
    const pending=JSON.parse(localStorage.altPending||"null");
    if(pending?.id) {
      const job=await request("/api/job?key="+pending.id);
      if(job)await monitor(job,pending);
      else localStorage.removeItem("altPending");
    }else if(S.job?.status==="running")await monitor(S.job);
  } catch {
    $("#health").textContent = "连接中断";
    alertBar("无法连接本地服务，请检查 AltVoice 是否正在运行。");
  }
}
init();
