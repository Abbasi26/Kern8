"use strict";
const $ = id => document.getElementById(id);
const jobs = new Map();
const names = {preparing:"Vorbereitung",tokenizing:"Tokenisierung",queued:"Wartend",
  running:"Läuft",done:"Fertig",failed:"Fehler",cancelled:"Abgebrochen"};
let key="", busy=false;
function node(tag, value="", cls="") {
  const x = document.createElement(tag);
  x.textContent=value;
  x.className=cls;
  return x;
}
function error(msg="") {
  $("error").textContent=msg;
  $("error").hidden=!msg;
}
async function request(path, method="GET", body) {
  const res=await fetch("/v1/"+path,{method,headers:{"Content-Type":"application/json",
    Authorization:"Bearer "+key},body:JSON.stringify(body),cache:"no-store",
    signal:AbortSignal.timeout(10000)});
  const data=await res.json();
  if(!res.ok) throw new Error(res.status===401?"Zugriffstoken ungültig.":data.error.message);
  return data;
}
function status(s) {
  $("active").textContent=s.states.running||0;
  $("queued").textContent=(s.states.preparing||0)+(s.states.tokenizing||0)+(s.states.queued||0);
  $("done").textContent=s.counters.done||0;
  $("hits").textContent=s.counters.on_time||0;
  $("policy").textContent=s.policy;
  $("context").textContent=s.context.toLocaleString("de-DE");
  $("p95").textContent=s.p95_ms===null?"–":s.p95_ms+" ms";
  $("gpu").hidden=!s.gpu;
  if(s.gpu) $("memory").textContent=s.gpu.available ?
    s.gpu.free_mib+" MiB frei · "+s.gpu.peak_used_mib+" MiB maximale Belegung"+
    (s.gpu.pressure?" · Parallelität gedrosselt":"") : "Keine Messdaten verfügbar";
  $("slots").replaceChildren(...s.slots.map(slot=>{
    const row=node("div","","slot");
    const header=node("div","","row");
    header.append(node("strong","Slot "+(slot.slot+1)),node("span",slot.busy?"Aktiv":"Frei","status"));
    row.append(header,node("p",slot.prefill_tps+" Eingabe- und "+slot.decode_tps+" Ausgabetokens/s"),
      node("p","Geschätzte Präfixnutzung "+slot.reuse_pct+" %"));
    return row;
  }));
}
function create(id,text) {
  const card=node("article","","panel"), row=node("div","","row");
  const stop=node("button","Abbrechen","quiet"), badge=node("span","Eingereicht","status");
  const answer=node("div","","answer"), info=node("div","","hint mono");
  row.append(badge,stop);
  card.append(row,node("h3",text.length>220?text.slice(0,220)+" …":text),answer,info);
  $("list").prepend(card);
  $("empty").hidden=true;
  const job={card,stop,badge,answer,info,finished:false};
  jobs.set(id,job);
  stop.onclick=async()=>{
    try { await request("jobs/"+id,"DELETE"); }
    catch(e){error(e.message);}
  };
}
async function refresh(id,j) {
  try {
    const data=await request("jobs/"+id);
    j.finished=["done","cancelled","failed"].includes(data.state);
    j.stop.hidden=j.finished;
    j.badge.textContent=data.stop==="limit"?"Ausgabelimit erreicht":names[data.state];
    j.badge.classList.toggle("bad",data.state==="failed"||data.stop==="limit");
    j.answer.textContent=data.error||data.content;
    const items=[data.elapsed_ms+" ms"];
    if(data.ttft_ms!==undefined) items.push("Erste Ausgabe "+data.ttft_ms+" ms");
    if(data.generated!==undefined) items.push(data.generated+" Tokens");
    if(data.due_ms && data.state==="done") items.push(data.on_time?"Frist erfüllt":"Frist verfehlt");
    j.info.textContent=items.join(" · ");
  } catch(e) {
    if(e.message!=="unknown_or_expired") throw e;
    j.finished=true;
    j.stop.hidden=true;
    j.badge.textContent="Abgelaufen";
  }
}
async function tick() {
  if(!key||busy) return;
  busy=true;
  try {
    status(await request("status"));
    const pending=Array.from(jobs).filter(([,j])=>!j.finished);
    for(let i=0;i<pending.length;i+=6)
      await Promise.all(pending.slice(i,i+6).map(([id,j])=>refresh(id,j)));
    $("state").textContent="Verbunden";
    $("state").classList.remove("bad");
  } catch(e) {
    $("state").textContent="Verbindung prüfen";
    $("state").classList.add("bad");
  } finally {busy=false;}
}
$("auth").onsubmit=async e=>{
  e.preventDefault();
  key=$("key").value.trim();
  try {
    status(await request("status"));
    $("key").value="";
    $("login").hidden=true;
    $("workspace").hidden=$("leave").hidden=false;
    $("prompt").focus();
    error();
  } catch(e){key="";error(e.message);}
};
$("composer").onsubmit=async e=>{
  e.preventDefault();
  $("send").disabled=true;
  const prompt=$("prompt").value;
  try{
    const r=await request("jobs","POST",{prompt,max_tokens:Number($("tokens").value),
      weight:Number($("weight").value),due_ms:Math.round(Number($("due").value)*1000)});
    create(r.id,prompt);
    $("prompt").value="";
    error();
    await tick();
  }catch(e){error(e.message);}
  finally{$("send").disabled=false;}
};
$("leave").onclick=()=>{key="";location.reload();};
$("clear").onclick=()=>{
  for(const [id,j] of jobs) if(j.finished){j.card.remove();jobs.delete(id);}
  $("empty").hidden=jobs.size>0;
};
setInterval(()=>{if(!$("workspace").hidden) tick();},650);
