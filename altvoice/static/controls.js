"use strict";
let mode = "auto", waveSong = "", points = [], excerpt = false;
let voiceView = "all", activeVersion = "";
const displayName = v => v.alias || v.name;
const displayLabel = v => v.caption || v.label;
function artistPicker(input,names){
  const list=$("#artists");
  let index=-1;
  function close(){
    list.hidden=true;
    input.setAttribute("aria-expanded","false");
    input.removeAttribute("aria-activedescendant");
    index=-1;
  }
  function suggest(){
    close();
    const query=input.value.trim().toLowerCase();
    const matches=names.filter(n=>n.toLowerCase().includes(query));
    if(!matches.length)return;
    list.innerHTML=matches.map((name,i)=>`<button id="singer-${i}" role="option" aria-selected="false" tabindex="-1" type="button">${icon("mic-vocal")}<span>${esc(name)}</span></button>`).join("");
    list.hidden=false;
    input.setAttribute("aria-expanded","true");
  }
  function pick(option){
    input.value=option.textContent;
    close();
    input.focus();
  }
  input.oninput=suggest;
  input.onclick=suggest;
  input.onblur=close;
  list.onmousedown=e=>e.preventDefault();
  list.onclick=e=>{const option=e.target.closest("button");if(option)pick(option);};
  input.onkeydown=e=>{
    if(e.isComposing)return;
    if(e.key==="Escape"&&!list.hidden){e.preventDefault();close();return;}
    if(e.key==="Enter"&&index>=0){e.preventDefault();pick(list.children[index]);return;}
    if(!["ArrowUp","ArrowDown"].includes(e.key))return;
    e.preventDefault();
    if(list.hidden)suggest();
    if(list.hidden)return;
    const count=list.children.length;
    index=e.key==="ArrowDown"?(index+1)%count:(index<=0?count-1:index-1);
    Array.from(list.children).forEach((el,i)=>el.setAttribute("aria-selected",String(i===index)));
    input.setAttribute("aria-activedescendant",list.children[index].id);
    list.children[index].scrollIntoView({block:"nearest"});
  };
}
const timecode = n => clock(n) + (n % 1 ? String(n.toFixed(3)).slice(-4).replace(/0+$/,"").replace(/\.$/,"") : "");
const part = w => w.mode==="preview" ? "试听 "+timecode(w.start)+" 起" : "整曲";
const workDesc = w => [w.name,w.label,part(w),clock(w.seconds)].map(esc).join(" · ");
function setMode(value, at) {
  mode=value;
  if (at!==undefined) $("#start").value=at;
  const manual = value==="manual";
  if(manual && chosen.song && $("#start").validity.valid)
    localStorage.setItem("altStart",JSON.stringify({song:chosen.song,at:Number($("#start").value)}));
  else localStorage.removeItem("altStart");
  $("#manual").hidden=!manual;
  $("#startChoice span").textContent=manual?"指定起点":"自动选段";
  for(const opt of $$("[data-option]")) opt.setAttribute("aria-selected",String(opt.dataset.option===value));
  $("#waveRange").value=manual ? $("#start").value : 0;
  drawWave();
  updateBusy();
}
function menu(open, focus=false) {
  $("#startOptions").hidden=!open;
  $("#startChoice").setAttribute("aria-expanded",String(open));
  if(open){
    const box = $("#startChoice").getBoundingClientRect();
    $("#startOptions").classList.toggle("above",innerHeight-box.bottom<140 && box.top>150);
    $('[data-option][aria-selected=true]').focus({preventScroll:true});
  } else if(focus) $("#startChoice").focus({preventScroll:true});
}
function drawWave(){
  const song=find("songs",chosen.song);
  if(!song || $("#wave").hidden || page()!=="studio")return;
  const el=$("#peaks"), w=el.clientWidth,h=el.clientHeight;
  if(!w || !h)return;
  const d=Math.min(devicePixelRatio,2);
  el.width=w*d; el.height=h*d;
  const ctx=el.getContext("2d");
  ctx.scale(d,d);
  const manual=mode==="manual", start=manual?Math.max(0,Math.min(song.seconds,Number($("#start").value))):0;
  $("#listen").title=manual?"播放选段":"播放开头 20 秒";
  if(!excerpt)$("#listen").setAttribute("aria-label",$("#listen").title);
  const end=Math.min(start+20,song.seconds), a=start/song.seconds*w,b=end/song.seconds*w;
  $("#interval").textContent=manual?timecode(start)+" – "+timecode(end):"原曲开头 · "+clock(end);
  $("#duration").textContent=clock(song.seconds);
  $("#waveRange").setAttribute("aria-valuetext",$("#interval").textContent);
  if(manual){
    ctx.fillStyle="#293325";ctx.fillRect(a,0,b-a,h);
    ctx.fillStyle="#dafa9c";ctx.fillRect(a,0,2,h);ctx.fillRect(b-2,0,2,h);
  }
  if(!points.length)return;
  for(let x=0;x<w;x+=4){
    const level=points[Math.floor(x/w*points.length)];
    const height=Math.max(3,level*.009*h);
    ctx.fillStyle=manual && (x<a || x>b)?"#626664":"#dafa9c";
    ctx.fillRect(x,(h-height)/2,2.5,height);
  }
  if(currentUrl==="/media/song/"+chosen.song){
    ctx.fillStyle="#ffffff";ctx.fillRect(audio.currentTime/song.seconds*w,0,2,h);
  }
}
async function loadWave(){
  const song=find("songs",chosen.song);
  $("#wave").hidden=!song;
  if(!song){waveSong=""; points=[];return;}
  const max=Math.floor((song.seconds-3)*1000)/1000;
  $("#start").max=max;
  $("#waveRange").max=song.seconds;
  if(song.id!==waveSong){
    waveSong=song.id;
    points=[];
    try{
      const data=await request("/api/wave/"+waveSong);
      if(waveSong!==song.id)return;
      points=data;
    }catch(e){if(waveSong===song.id){waveSong="";alertBar(e.message);}return;}
  }
  drawWave();
}
function controls(){
  const toggle=$("#startChoice"), options=$$("[data-option]");
  toggle.onclick=()=>menu($("#startOptions").hidden,true);
  toggle.onkeydown=e=>{
    if(["ArrowDown","ArrowUp"].includes(e.key)){e.preventDefault();menu(true);}
  };
  for(const opt of options)opt.onclick=()=>{
    menu(false,true);
    if(excerpt && mode!==opt.dataset.option)stopAudio();
    setMode(opt.dataset.option);
    if(mode==="manual")$("#start").select();
  };
  $(".modeBox").onkeydown=e=>{
    if($("#startOptions").hidden)return;
    if(e.key==="Tab"){menu(false);return;}
    if(e.key==="Escape"){e.preventDefault();menu(false,true);return;}
    if(["ArrowDown","ArrowUp","Home","End"].includes(e.key)){
      e.preventDefault();const i=options.indexOf(document.activeElement);
      options[e.key==="Home"?0:e.key==="End"?1:(i+1)%2].focus();
    }
  };
  document.addEventListener("pointerdown",e=>{if(!e.target.closest(".modeBox"))menu(false);});
  $("#start").oninput=()=>{if(excerpt)stopAudio();setMode("manual");};
  $("#waveRange").oninput=e=>{
    if(excerpt)stopAudio();
    setMode("manual",Math.min(Number($("#start").max),Math.round(Number(e.target.value)*10)/10));
  };
  $("#waveRange").onkeydown=e=>{
    if(!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key))return;
    e.preventDefault();
    if(excerpt)stopAudio();
    const amount=["ArrowLeft","ArrowDown"].includes(e.key)?-1:1;
    setMode("manual",Math.max(0,Math.min(Number($("#start").max),Number(e.target.value)+amount)));
  };
  $("#listen").onclick=()=>{
    if(excerpt && !audio.paused) return stopAudio();
    stopAudio();
    const at=mode==="manual"?Number($("#start").value):0;
    if(mode==="manual"&&!$("#start").checkValidity())return $("#start").reportValidity();
    excerpt=true;
    playToggle("/media/song/"+chosen.song);
    audio.currentTime=at;
  };
  audio.addEventListener("timeupdate",()=>{
    if(excerpt && audio.currentTime>=(mode==="manual"?Number($("#start").value):0)+20)stopAudio();
    drawWave();
  });
  new ResizeObserver(drawWave).observe($("#peaks"));
  $("#storage").onclick=storage;
  $("#vfilters").onclick=e=>{
    const tab=e.target.closest("[data-view]");
    if(!tab)return;
    stopAudio();
    voiceView=tab.dataset.view;
    $$("[data-view]").forEach(b=>b.setAttribute("aria-pressed",String(tab===b)));
    renderVoices();
  };
}
function groups(rows,getKey,content,kind) {
  const items=new Map();
  for(const row of rows){
    const key=getKey(row);
    if(!items.has(key))items.set(key,[]);
    items.get(key).push(row);
  }
  return Array.from(items,([k,list],i)=>`<details class="group" ${i<3?"open":""}>
    <summary>${icon("chevron-right")}<strong>${esc(k)}</strong><small>${list.length} ${kind==="voice"?"段":"版"}</small></summary>
    ${list.map(v=>content(v)).join("")}</details>`).join("");
}
function restoreWork(w){
  choose("song",w.song_id);
  choose("voice",w.voice_id);
  if(w.mode==="preview")setMode("manual",w.start);
  showWork(w.id);
}
function versions(w) {
  const tracks=S.works.filter(v=>v.song_id===w.song_id && v.mode===w.mode && v.start===w.start && Math.abs(v.seconds-w.seconds)<0.02);
  const list=[w,...tracks.filter(v=>v.id!==w.id)];
  activeVersion=w.id;
  return `<div class="tracks filters"><button data-track="original" data-id="${w.id}" aria-pressed="false">原唱</button>${list.map((v,i)=>
    `<button data-track="result" data-id="${v.id}" title="${esc(v.name+" · "+v.label+" · "+shortDate(v.created))}" aria-pressed="${i===0}">${list.length===1?"换声版":(i+1)+" · "+esc(v.name)+" / "+esc(v.label)}</button>`
  ).join("")}</div>`;
}
async function storage(){
  try{
    const data=await request("/api/storage");
    const rows=[["songs","原始歌曲"],["voices","音色库"],["results","转换作品"],["cache","临时缓存"]];
    modal("本机存储",rows.map(([key,name])=>`<div class="infoLine"><b>${name}</b><span>${size(data[key==="results"?"works":key])}</span>${button("folder-open","打开"+name,'data-folder="'+key+'"')}</div>`).join("")+
      `<div class="infoLine">磁盘可用空间<span>${size(data.free)}</span></div>
      <div class="modal-foot"><button class="plain" data-folder="data">${icon("folder-open")}打开数据目录</button>
      <button class="secondary" id="clearCache" data-job>${icon("trash-2")}清理缓存</button></div>`);
    $("#clearCache").onclick=()=>{
      modal("清理临时缓存",`<p>仅清理 AltVoice 创建的中断任务文件。原曲、音色和作品都会保留。</p>
      <div class="modal-foot"><button class="plain" data-close>取消</button><button id="clearConfirm" class="primary" data-job>确认清理</button></div>`);
      $("#clearConfirm").onclick=()=>begin("/api/cleanup?confirmed=true",{},null,"storage");
    };
  }catch(e){message(e.message,true);}
}
function pref(v, favorite, name=displayName(v),label=displayLabel(v)){
  return begin("/api/preference/"+v.id,{name,label,favorite});
}
function editVoice(v){
  modal("管理音色",`<form id="editForm">
    <label class="field">本机显示名称<input name="name" maxlength="48" required value="${esc(displayName(v))}"></label>
    <label class="field">本机片段名称<input name="label" maxlength="48" required value="${esc(displayLabel(v))}"></label>
    <div class="modal-foot">${v.local&&!v.cloud&&!v.conflict ? '<button class="plain danger" type="button" id="trashVoice">'+icon("trash-2")+'移到废纸篓</button>':""}
    <button class="primary" data-job>保存修改</button></div></form>`);
  $("#editForm").onsubmit=e=>{
    e.preventDefault();
    const form=new FormData(e.target);
    pref(v,!!v.favorite,form.get("name"),form.get("label"));
  };
  if($("#trashVoice"))$("#trashVoice").onclick=()=>{
    modal("移除本机音色",`<p>${esc(displayName(v))} · ${esc(displayLabel(v))}</p><p>这段音色将移到废纸篓。历史作品保留。</p>
    <div class="modal-foot"><button class="plain" data-close>取消</button><button class="primary" id="voiceConfirm" data-job>确认移除</button></div>`);
    $("#voiceConfirm").onclick=()=>library("trashVoice",v.id);
  };
}
