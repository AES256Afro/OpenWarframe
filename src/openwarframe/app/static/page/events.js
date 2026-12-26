// Every answer is JSON. A failed request (an HTTP error, or a body with "error") still comes back
// as an object with .error set, so the caller can say what went wrong; _failed holds the HTTP
// status. apiOk() turns any of those into a rejection for callers that only need to know it worked.
// Every change sends the launch token the server put in the page (it refuses changes without it).
var API_TOKEN=(document.querySelector('meta[name="openwarframe-token"]')||{}).content||"";
function api(path, opts){
  opts=opts||{};
  if(opts.method&&opts.method!=="GET"){ var h=new Headers(opts.headers||{}); h.set("X-OpenWarframe-Token", API_TOKEN); opts=Object.assign({}, opts, {headers:h}); }
  return fetch(path, opts).then(function(r){
    return r.text().then(function(txt){
      var d=null; try{ d=txt?JSON.parse(txt):null; }catch(e){ d=null; }
      if(r.ok&&d!==null) return d;
      if(r.ok) throw new Error("The answer from OpenWarframe could not be read.");
      if(!d||typeof d!=="object"||Array.isArray(d)) d={};
      if(!d.error) d.error="OpenWarframe could not do that (error "+r.status+").";
      try{ Object.defineProperty(d, "_failed", {value:r.status}); }catch(e){}
      return d;
    });
  });
}
function apiOk(path, opts){ return api(path, opts).then(function(d){ if(d&&d.error){ var e=new Error(d.error); e.server=true; throw e; } return d; }); }
// Raw exception text from the server is not for players: pass on only a plain sentence.
function plainMsg(s){ s=String(s==null?"":s);
  return s.length<=240 && /^[A-Z][^\n]*[.!?]$/.test(s) && !/(Errno|Error\b|Exception|Traceback|https?:\/\/|ConnectionPool|Max retries|\bSSL\b|\w\(\w*=)/.test(s)?s:""; }
// a .catch() handler: what failed, then the server's reason if it is readable
function failed(what){ return function(e){
  var why=e&&e.server?plainMsg(e.message):"Is OpenWarframe still running?";
  toast(what+(why?" "+why:""), 10000); }; }
// for things the player clicked: say so when the app can't be reached instead of doing nothing
function unreachable(){ toast("Could not reach OpenWarframe. Is the app still running?", 10000); }

// typing on a view without a list opens All items (and says so) instead of doing nothing
var NO_SEARCH={focus:1, overview:1, earn:1, rewards:1, workbench:1, tau:1, wins:1, ask:1};
var searchTimer=null;
$("q").oninput=function(){
  var v=this.value;
  clearTimeout(searchTimer);
  searchTimer=setTimeout(function(){  // wait for a pause in typing: every render rebuilds the list
    Q=v.trim().toLowerCase();
    if(Q && NO_SEARCH[VIEW]){ goView("all"); setHash("all", true); toast("Searching All items."); }
    renderAll();
  }, 150);
};
$("refresh").onclick=refreshProfile;
$("syncnow").onclick=syncNow;
$("loadinv").onclick=function(){ closeMore(); $("invfile").click(); };
$("export").onclick=function(){ closeMore(true); exportAccount(); };
$("updatedata").onclick=updateGameData;
// where the game can't be read (macOS, console accounts) the Inventory line opens the file picker
$("grab").onclick=function(){ if(caps().grab) grab(false); else $("invfile").click(); };
// the menu names every action in full, for anyone told to "click Get inventory from game"
$("m-refresh").onclick=function(){ closeMore(true); refreshProfile(); };
$("m-grab").onclick=function(){ closeMore(true); grab(false); };
$("m-updatedata").onclick=function(){ closeMore(true); updateGameData(); };
$("more").onclick=function(){ if($("moremenu").hidden) openMore(); else closeMore(); };
$("moremenu").onkeydown=function(e){
  var it=[].slice.call(this.querySelectorAll(".mi:not([hidden])")), i=it.indexOf(document.activeElement);
  if(e.key==="Escape"){ e.preventDefault(); e.stopPropagation(); closeMore(true); }
  else if(e.key==="Tab") closeMore();
  else { var j={ArrowDown:i+1, ArrowUp:i-1, Home:0, End:it.length-1}[e.key]; if(j==null) return; e.preventDefault(); it[(j+it.length)%it.length].focus(); }
};
document.addEventListener("click", function(e){ if(!$("moremenu").hidden&&!e.target.closest("#moremenu, #more")) closeMore(); });
window.addEventListener("resize", function(){ closeMore(); });
$("consent-yes").onclick=function(){ $("consent").close(); grab(true); };
$("consent-no").onclick=function(){ $("consent").close(); };  // Escape closes it too (native dialog)
function sendInventory(file){
  file.text().then(function(txt){ toast("Reading inventory…",20000); return api("/api/inventory",{method:"POST",headers:{"Content-Type":"application/json"},body:txt}); })
    .then(function(d){ if(d.error){ toast(d.error,8000); return; } load(d); toast("Inventory loaded"); })
    .catch(unreachable);
}
$("invfile").onchange=function(){ if(this.files[0]) sendInventory(this.files[0]); this.value=""; };
// Drop an inventory file anywhere. The overlay shows only while a file is dragged over the
// window, and hides itself once dragover stops arriving (drag ended, cancelled or left),
// so selecting and dragging text never leaves it stuck.
var dz=$("dropzone"), dzTimer=null;
function hideDrop(){ dz.hidden=true; clearTimeout(dzTimer); }
function dragHasFile(e){ var t=e.dataTransfer&&e.dataTransfer.types; return !!t && Array.prototype.indexOf.call(t,"Files")>=0; }
window.addEventListener("dragover",function(e){
  if(!dragHasFile(e)) return;
  e.preventDefault(); dz.hidden=false;
  clearTimeout(dzTimer); dzTimer=setTimeout(hideDrop, 400);
});
window.addEventListener("dragleave",function(e){ if(!e.relatedTarget) hideDrop(); });
window.addEventListener("dragend",hideDrop);
window.addEventListener("keydown",function(e){ if(e.key==="Escape"&&!dz.hidden) hideDrop(); });
dz.addEventListener("click",hideDrop);
window.addEventListener("drop",function(e){
  hideDrop();
  if(!dragHasFile(e)) return;
  e.preventDefault();
  var f=e.dataTransfer.files[0]; if(f) sendInventory(f);
});
// One CSV cell. Text a spreadsheet would run as a formula (= + - @, tab, CR) gets a leading quote,
// as in exports/data.py; numbers stay numbers.
function csvCell(v){ var s=v==null?"":(typeof v==="object"?JSON.stringify(v):String(v)); if(typeof v!=="number"&&/^[=+\-@\t\r]/.test(s)) s="'"+s; return /[",\r\n]/.test(s)?'"'+s.replace(/"/g,'""')+'"':s; }
$("csv").onclick=function(){
  var spec=currentSpec(), rows=sorted(filtered());
  var cols=spec.cols.map(function(c){return c.k});
  var csv=[spec.cols.map(function(c){return csvCell(c.l)}).join(",")].concat(rows.map(function(r){ return cols.map(function(k){return csvCell(r[k])}).join(","); })).join("\r\n");
  var a=document.createElement("a"); a.href=URL.createObjectURL(new Blob(["﻿"+csv],{type:"text/csv"})); a.download="openwarframe-"+VIEW.toLowerCase()+".csv"; a.click();
};
setInterval(function(){ fetch("/api/ping").catch(function(){}); }, 10000);
// the world state feeds Live, Focus and the Next bar on every screen: keep it current everywhere
setInterval(function(){ if(DATA) loadLive(true); }, 60000);
// Foundry timers and the session countdown move with the clock
setInterval(function(){ if(DATA&&(VIEW==="foundry"||VIEW==="focus")) renderAll(); sessionTimeCheck(); renderSources(); }, 60000);
var DATA_VERSION=null;
function pollVersion(){
  api("/api/version").then(function(v){
    if(!v||v.error) return;
    if(v.game_running!==GAME_RUNNING){ GAME_RUNNING=v.game_running; renderSources(); }
    if(DATA_VERSION===null){ DATA_VERSION=v.version; return; }
    if(v.version!==DATA_VERSION){ DATA_VERSION=v.version; api("/api/data").then(function(d){ if(d.error&&DATA&&!DATA.error) return; load(d); toast("Updated with new profile or inventory data, or the daily reset."); }).catch(function(){}); }
  }).catch(function(){});
}
pollVersion(); setInterval(pollVersion, 30000);
try{ VIEW=localStorage.getItem("owf-view")||"focus"; }catch(e){}
// deep links: http://127.0.0.1:<port>/#relics opens that tab
// #farm/finish also opens a sub-tab (What to farm and Live)
function hashView(){ var parts=decodeURIComponent((location.hash||"").slice(1)).toLowerCase().split("/"), hit=null; VIEWS.forEach(function(v){ if(v.id.toLowerCase()===parts[0]) hit=v.id; }); if(hit&&parts[1]) F={sub:parts[1]}; return hit; }
// Back and Forward (pushState entries fire popstate; typed links fire hashchange): follow the address
function fromHash(){ var keepF=F; F={}; var hv=hashView(); if(!hv){ F=keepF; return; } var sub=F.sub;
  if(hv===VIEW && (sub||null)===(keepF.sub||null)){ F=keepF; return; }  // already showing it
  goView(hv); if(sub) F.sub=sub; try{ localStorage.setItem("owf-view",VIEW); }catch(e){} if(DATA) renderAll(); }
window.addEventListener("hashchange", fromHash);
window.addEventListener("popstate", fromHash);
// "/" searches, "?" lists the shortcuts; not while typing or while a dialog is open
function typing(el){ return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)); }
window.addEventListener("keydown", function(e){
  if(e.ctrlKey||e.metaKey||e.altKey||typing(e.target)||document.querySelector("dialog[open]")) return;
  if(e.key==="/"){ if($("q").hidden) return; e.preventDefault(); $("q").focus(); $("q").select(); }
  else if(e.key==="?"){ e.preventDefault(); $("keys").showModal(); }
});
$("keys-close").onclick=function(){ $("keys").close(); };  // Escape closes it too (native dialog)
// Narrow sidebar: the button pins it on or off; with no choice made it narrows by itself under 1000 px
var NARROW=window.matchMedia?window.matchMedia("(max-width:1000px)"):null;
function applyCompact(){ var pick=(PREFS.settings||{}).compact; var on=pick==null?!!(NARROW&&NARROW.matches):!!pick;
  document.body.classList.toggle("compact", on);
  $("compact").setAttribute("aria-pressed", String(on)); }
if(NARROW){ if(NARROW.addEventListener) NARROW.addEventListener("change", applyCompact); else if(NARROW.addListener) NARROW.addListener(applyCompact); }
$("compact").onclick=function(){ PREFS.settings=PREFS.settings||{}; PREFS.settings.compact=!document.body.classList.contains("compact"); savePrefs(); applyCompact(); closeMore(true); };
applyCompact();
$("view").innerHTML='<div class="empty" id="boot">Loading your account…</div>';
var bootTimer=setInterval(function(){ if(DATA||!$("boot")){ clearInterval(bootTimer); return; } api("/api/status").then(function(s){ var b=$("boot"); if(b&&s.status) b.textContent=s.status; }).catch(function(){}); }, 1500);
var PREFS_LOADED=false;
api("/api/prefs").then(function(p){ PREFS_LOADED=true; PREFS=Object.assign({goals:[],checks:{},settings:{},skipped:{}}, p||{});
  if((PREFS.settings||{}).start!=="last") VIEW="focus";
  var sub=null, hv=hashView(); if(hv){ sub=F.sub; VIEW=hv; }
  goView(VIEW); if(sub) F.sub=sub;  // filters and sort as you left them
  setHash(VIEW+(F.sub?"/"+F.sub:""), false);  // so Back can return to the first view too
  Object.keys(PREFS.views||{}).forEach(function(v){ if(PREFS.views[v]&&PREFS.views[v].sort) SORT[v]=PREFS.views[v].sort; });
  VIEW_STATE_SAVED=JSON.stringify(PREFS.views||{});
  restoreSession(); applySettings(); applyCompact(); }).catch(function(){})
.then(function(){ return api("/api/data"); }).then(function(d){ load(d); checkUpdate(); }).catch(function(e){
  var net=e&&e.name==="TypeError"&&/fetch/i.test(e.message||"");
  $("view").innerHTML='<div class="empty">'+(net?"Could not reach the OpenWarframe server. Close this window and open OpenWarframe again.":"Something went wrong showing your data: "+esc(String((e&&e.message)||e)))+'</div>';
});
