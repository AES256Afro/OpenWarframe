"use strict";
var REWARD=null, REWARD_POLL=null;
var PREFS={goals:[],checks:{},settings:{},skipped:{}}, SESSION=null, SESSION_TICKS={}, EASY=false;
// What this computer and account can do comes from the server (caps). Before the first data
// load, fall back to a guess from the browser.
var MAC=/Macintosh|Mac OS X/.test(navigator.userAgent);
function caps(d){ var src=d||DATA; return (src&&src.meta&&src.meta.caps)||(src&&src.caps)||{game_here:true, grab:!MAC, ocr:true, platform_label:"PC", os:MAC?"mac":"windows"}; }
// One sentence on how to get the inventory, for this computer and account.
function invHint(lead){
  var c=caps();
  if(c.grab) return lead+" With Warframe running and you in your Orbiter, click Get inventory from game.";
  if(!c.game_here) return lead+" Your account plays on "+c.platform_label+", so OpenWarframe works from your public profile; the inventory needs the PC game on this computer.";
  return lead+" Reading it from the running game only works on Windows. If you have an inventory file saved on a Windows PC (openwarframe inventory grab writes one), click Load inventory file.";
}
var DATA=null, LIVE=null, LIVE_AT=0, VIEW="overview", SORT={relics:{k:"count",dir:-1}}, Q="", F={}, OPEN={};
var $=function(id){return document.getElementById(id)};
var esc=function(s){return String(s==null?"":s).replace(/[&<>"]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]})};
// numbers from files and third-party sites: show them only if they really are numbers
var amt=function(v){var n=Number(v);return v==null||v===""||!isFinite(n)?0:n};
// Toasts: one live region that is always in the page (visually hidden while empty), so screen
// readers know it before anything is said. Text is cleared, then set on the next frame, so even
// the same message twice is announced. A toast stays while the pointer or focus is on it.
var TOAST={seq:0, timer:null, ms:0, hold:false, back:null};
function nextFrame(fn){ var done=false, go=function(){ if(!done){ done=true; fn(); } };
  if(window.requestAnimationFrame) requestAnimationFrame(function(){ setTimeout(go, 0); });
  setTimeout(go, 80); }  // a hidden window gets no frames: don't wait for one
function toast(msg, ms, action){
  var t=$("toast"), seq=++TOAST.seq;
  clearTimeout(TOAST.timer); hideToast();
  TOAST.ms=ms||(action?15000:4000);
  nextFrame(function(){
    if(seq!==TOAST.seq) return;  // a newer toast came first
    var m=document.createElement("span"); m.className="msg"; m.textContent=msg;
    if(action){  // e.g. {label:"Undo", run:fn}: a way back for one-click actions
      var k=document.createElement("span"); k.className="sr-only"; k.textContent=" Press Alt+U to reach "+action.label+"."; m.appendChild(k);
    }
    t.appendChild(m);
    if(action){
      var b=document.createElement("button"); b.type="button"; b.className="btn"; b.id="toast-act"; b.textContent=action.label;
      b.setAttribute("aria-keyshortcuts","Alt+U"); b.title=action.label+" (Alt+U)";
      b.onclick=function(){ hideToast(); action.run(); }; t.appendChild(b);
      var x=document.createElement("button"); x.type="button"; x.className="btn"; x.textContent="Dismiss";
      x.onclick=function(){ hideToast(); }; t.appendChild(x);
    }
    t.classList.remove("empty"); placeToast(); armToast();
  });
}
function armToast(){ clearTimeout(TOAST.timer); if(TOAST.hold||$("toast").classList.contains("empty")) return; TOAST.timer=setTimeout(function(){ hideToast(); }, TOAST.ms); }
// focus inside the toast goes back to where it was before Alt+U moved it there
function hideToast(){
  var t=$("toast"), had=t.contains(document.activeElement), back=TOAST.back;
  clearTimeout(TOAST.timer); TOAST.hold=false; TOAST.back=null; t.textContent=""; t.classList.add("empty"); t.classList.remove("up");
  if(had){ var el=back&&document.querySelector(back); if(el) el.focus(); else if(document.activeElement===document.body) $("title").focus(); }
}
// Alt+U reaches the toast's button (Undo, Open folder); Esc in the toast closes it
function toastKey(e){
  var t=$("toast");
  if(e.altKey&&!e.ctrlKey&&!e.metaKey&&(e.key==="u"||e.key==="U")){
    var b=$("toast-act"); if(!b) return; e.preventDefault();
    if(!t.contains(document.activeElement)) TOAST.back=focusKey(document.activeElement);
    b.focus(); return;
  }
  if(e.key==="Escape"&&t.contains(document.activeElement)){ e.preventDefault(); hideToast(); }
}
// say something that is not a toast (a new reward pick) through its own live region
function announce(msg){ var a=$("announce"); a.textContent=""; nextFrame(function(){ a.textContent=msg; }); }
// never cover the control that has focus: move the toast to the top instead
function placeToast(){
  var t=$("toast"), a=document.activeElement; if(t.classList.contains("empty")) return;
  t.classList.remove("up");
  if(!a||a===document.body||t.contains(a)) return;
  var r=a.getBoundingClientRect(), q=t.getBoundingClientRect();
  if(r.bottom>q.top&&r.top<q.bottom&&r.right>q.left&&r.left<q.right) t.classList.add("up");
}
(function(){ var t=$("toast");
  t.addEventListener("mouseenter", function(){ TOAST.hold=true; clearTimeout(TOAST.timer); });
  t.addEventListener("mouseleave", function(){ TOAST.hold=t.contains(document.activeElement); armToast(); });
  t.addEventListener("focusin", function(){ TOAST.hold=true; clearTimeout(TOAST.timer); });
  t.addEventListener("focusout", function(e){ if(t.contains(e.relatedTarget)) return; TOAST.hold=t.matches(":hover"); armToast(); });
  document.addEventListener("focusin", placeToast);
  window.addEventListener("keydown", toastKey);
})();
// Long actions run one at a time: the button says Working… and is marked busy (aria-busy,
// aria-disabled, so it keeps focus) until the answer comes. Buttons carry data-busy="<key>";
// redrawn buttons pick the state up by themselves.
var BUSY={};
function paintBusy(){
  [].forEach.call(document.querySelectorAll("[data-busy]"), function(b){
    var on=!!BUSY[b.getAttribute("data-busy")], was=b.getAttribute("aria-busy")==="true";
    if(on===was) return;
    var lbl=b.querySelector(".lbl")||b, ab=b.querySelector(".ab");
    if(on){ b._label=lbl.textContent; lbl.textContent="Working…"; if(ab){ b._ab=ab.textContent; ab.textContent="…"; }
      b.setAttribute("aria-busy","true"); b.setAttribute("aria-disabled","true"); }
    else { if(b._label!=null) lbl.textContent=b._label; if(ab&&b._ab!=null) ab.textContent=b._ab;
      b.removeAttribute("aria-busy"); b.removeAttribute("aria-disabled"); }
  });
}
// Runs fn (which returns a promise) unless the same action is already running; then the
// returned promise never settles, so a second click does nothing.
function whileBusy(key, fn){
  if(BUSY[key]) return new Promise(function(){});
  BUSY[key]=true; paintBusy();
  var end=function(){ delete BUSY[key]; paintBusy(); }, p;
  try{ p=Promise.resolve(fn()); }catch(e){ p=Promise.reject(e); }
  return p.then(function(v){ end(); return v; }, function(e){ end(); throw e; });
}
if(window.MutationObserver) new MutationObserver(paintBusy).observe(document.body, {childList:true, subtree:true});

// ab: the short label shown when the sidebar is narrow
var VIEWS=[
  {id:"focus", label:"Focus", ab:"Focus"},
  {id:"overview", label:"Overview", ab:"Home"},
  {id:"wins", label:"Easy wins", ab:"Wins"},
  {id:"farm", label:"What to farm", ab:"Farm"},
  {id:"tau", label:"Tau", ab:"Tau"},
  {id:"clues", label:"Mysteries", ab:"Clues"},
  {id:"ask", label:"Ask", ab:"Ask"},
  {id:"live", label:"Live", ab:"Live"},
  {id:"rewards", label:"Reward helper", ab:"Pick"},
  {id:"Warframes", label:"Warframes", group:"Warframes", ab:"Frame"},
  {id:"Weapons", label:"Weapons", group:"Weapons", ab:"Guns"},
  {id:"workbench", label:"Build workbench", ab:"Build"},
  {id:"Companions", label:"Companions & more", group:"Companions & more", ab:"Pets"},
  {id:"relics", label:"Relics", ab:"Relic"},
  {id:"blueprints", label:"Blueprints", ab:"BPs"},
  {id:"foundry", label:"Foundry", ab:"Fndry"},
  {id:"resources", label:"Resources", ab:"Res"},
  {id:"mods", label:"Mods & arcanes", ab:"Mods"},
  {id:"earn", label:"Earnings", ab:"Earn"},
  {id:"sell", label:"Sell list", ab:"Sell"},
  {id:"locked", label:"Can't get yet", ab:"Lock"},
  {id:"all", label:"All items", ab:"All"}
];
// A heading goes above the view that starts each section of the sidebar.
var SECTIONS={focus:"Plan", live:"Right now", Warframes:"Gear", relics:"Inventory", earn:"Trade", locked:"Reference"};

function pill(state){
  var cls={"Mastered":"p-mastered","Owned, mastered":"p-mastered","Leveling":"p-leveling","Owned, not mastered":"p-leveling","Mastered, not owned":"p-violet","Never leveled":"p-never","Not owned":"p-never"}[state]||"p-never";
  return '<span class="pill '+cls+'">'+esc(state)+'</span>';
}
function accessPill(a){
  if(a==="Available") return '<span class="pill p-owned">Available</span>';
  if(a==="Leveled before") return '<span class="muted">-</span>';
  if(a&&a.indexOf("Needs MR")===0) return '<span class="pill p-bad">'+esc(a)+'</span>';
  return '<span class="pill p-warn">'+esc(a)+'</span>';
}

