// ---- shell ----------------------------------------------------------------------
function counts(){
  var c={overview:"", relics:DATA.relics.length, blueprints:DATA.meta.inventory?DATA.blueprints.length:"-", all:DATA.items.length};
  c.Warframes=DATA.items.filter(function(r){return r.group==="Warframes"}).length;
  c.Weapons=DATA.items.filter(function(r){return r.group==="Weapons"}).length;
  c.Companions=DATA.items.filter(function(r){return r.group==="Companions & more"}).length;
  c.farm=((DATA.farm||{}).finish||[]).filter(function(x){return x.missing<=1}).length+' close';
  c.live=LIVE&&LIVE.fissures?(LIVE.fissures.filter(function(f){return f.useful_relics}).length+' for you'):'';
  c.earn=DATA.meta.inventory?((DATA.sell||[]).filter(function(r){return r.spare}).reduce(function(a,r){return a+r.ducats_total},0).toLocaleString()+' d'):'-';
  c.focus=""; c.rewards=REWARD&&(REWARD.state==="watching"||REWARD.state==="reading")?"on":"";
  var inv=!!DATA.meta.inventory;
  c.foundry=inv?(DATA.foundry||[]).filter(function(f){return f.ready}).length+' ready':'-';
  c.resources=inv?(DATA.resources||[]).filter(function(r){return r.short}).length:'-';
  c.sell=inv?(DATA.sell||[]).filter(function(r){return r.spare}).length:'-';
  c.mods=inv?(DATA.mods||[]).length:'-';
  c.locked=DATA.items.filter(function(r){return r.access!=="Available"&&r.access!=="Leveled before"}).length;
  var tau=DATA.tau||{}, wins=DATA.wins||{};
  c.tau=tau.available?(tau.items||[]).filter(function(r){return r.need}).length+' to get':'';
  c.clues=cluesLeft();
  c.wins=wins.available?(wins.wins||[]).filter(function(w){return !w.done}).length:'';
  return c;
}
function renderTabs(){
  var c=counts();
  $("tabs").setAttribute("aria-orientation","vertical");
  var top=$("tabs").scrollTop;  // the list scrolls by itself: redrawing must not jump it back up
  $("tabs").innerHTML=VIEWS.map(function(v){ var on=VIEW===v.id, n=c[v.id];
    var head=SECTIONS[v.id]?'<div class="sec" role="presentation">'+esc(SECTIONS[v.id])+'</div>':'';
    var name=v.label+(n!=null&&n!==''?', '+n:'');  // the full name stays when the sidebar is narrow
    return head+'<button class="tab" role="tab" type="button" data-v="'+v.id+'" aria-selected="'+on+'" aria-controls="view" tabindex="'+(on?0:-1)+'"'
      +' aria-label="'+esc(name)+'" title="'+esc(name)+'"><span class="lbl">'+esc(v.label)+'</span><span class="ab" aria-hidden="true">'+esc(v.ab||v.label.charAt(0))+'</span><span class="n" aria-hidden="true">'+(n==null?'':n)+'</span></button>'; }).join("");
  $("tabs").scrollTop=top;
  var cur=$("tabs").querySelector('[aria-selected="true"]'), box=$("tabs").getBoundingClientRect(), at=cur&&cur.getBoundingClientRect();
  if(at&&box.height&&(at.top<box.top||at.bottom>box.bottom)) cur.scrollIntoView({block:"nearest"});
  var tabs=[].slice.call($("tabs").querySelectorAll(".tab"));
  var open=function(b){ openView(b.dataset.v); };
  tabs.forEach(function(b,i){
    b.onclick=function(){ open(b); };
    // the view list works like tabs: arrows move and open, Home and End jump to the ends
    b.onkeydown=function(e){ var j={ArrowDown:i+1, ArrowUp:i-1, Home:0, End:tabs.length-1}[e.key]; if(j==null) return; e.preventDefault(); open(tabs[(j+tabs.length)%tabs.length]); };
  });
}
function setHash(h, push){ try{ if(location.hash==="#"+h) return; history[push?"pushState":"replaceState"](null,"","#"+h); }catch(e){} }
// Switch views as a new history step (Back returns to where you were); filter tweaks don't add steps.
function openView(v, extra, reset){
  goView(v); if(reset) F={}; if(extra) Object.keys(extra).forEach(function(k){ F[k]=extra[k]; });
  try{ localStorage.setItem("owf-view",VIEW); }catch(e){}
  setHash(VIEW+(F.sub?"/"+F.sub:""), true);
  renderAll(); var t=$("tabs").querySelector('[data-v="'+VIEW+'"]'); if(t) t.focus();
}
// How fresh the data is: an old profile, old game data, or an update that failed offline.
function renderFreshness(){
  var old=document.querySelector(".fresh"); if(old) old.remove();
  if(!DATA||!(VIEW==="focus"||VIEW==="overview")) return;
  var m=DATA.meta, days=function(iso){ return iso?Math.floor((Date.now()-Date.parse(iso))/86400000):null; };
  var msg=null, btn=null, act=null;
  var gd=days(m.game_data), pd=days(m.profile_checked||m.snapshot);  // an unchanged profile is still fresh
  if(m.codex_warning){ msg=m.codex_warning; btn="Try again"; act=updateGameData; }
  else if(m.unknown_blueprints>0){ msg=m.unknown_blueprints+" of your blueprints are newer than the game data, so they are left out."; btn="Update game data"; act=updateGameData; }
  else if(gd!=null&&gd>14){ msg="The game data is "+gd+" days old, so recent items and drop changes may be missing."; btn="Update game data"; act=updateGameData; }
  else if(pd!=null&&pd>7){ msg="Your profile is from "+pd+" days ago."; btn="Refresh profile"; act=function(){ $("refresh").click(); }; }
  if(!msg) return;
  var n=document.createElement("div"); n.className="fresh";
  n.innerHTML='<p>'+esc(msg)+'</p><button class="btn" type="button" data-busy="'+(act===updateGameData?'updatedata':'refresh')+'">'+esc(btn)+'</button>';
  n.querySelector("button").onclick=act;
  $("filters").after(n);
}
// A failed update keeps the data on screen and says so; the server's reason follows only when
// it is a plain sentence (not raw exception text).
var GAME_DATA_FAILED="Could not download game data. Your current data is unchanged. Check your connection and try again.";
function gameDataFailed(err){ var why=plainMsg(err); return GAME_DATA_FAILED+(why?" "+why:""); }
// Each of the three actions resolves to a short line for Sync now's summary (null when it
// stopped to ask something); on their own they show the same line as a toast.
function updateGameData(quiet){
  return whileBusy("updatedata", function(){ toast("Updating the game data. This takes about a minute…", 120000); return api("/api/codex/update",{method:"POST"}); })
    .then(function(d){
      if(d._failed||(d.error&&DATA&&!DATA.error)){ var why=gameDataFailed(d.error); if(quiet!==true) toast(why, 15000); return why; }
      load(d); var msg=d.error?d.error:"Game data updated."; if(quiet!==true) toast(msg); return msg;
    }, function(){ unreachable(); return null; });
}
function refreshProfile(quiet){
  return whileBusy("refresh", function(){ toast("Fetching your profile…", 20000); return api("/api/sync",{method:"POST"}); }).then(function(d){
    // a failed refresh keeps what is on screen: only the very first load has nothing to keep
    if(d.error&&!d.setup&&DATA&&!DATA.error){ if(quiet!==true) toast(d.error, 10000); return d.error; }
    load(d); var note=d.meta&&d.meta.sync_note, msg=d.error?d.error:note||"Profile refreshed.";
    if(quiet!==true) toast(msg, note?12000:undefined); return msg; }, function(){ unreachable(); return null; });
}
function grab(accept, quiet){
  return whileBusy("grab", function(){ toast("Reading the game session and downloading your inventory…", 60000);
    return api("/api/inventory/grab",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({accept:accept===true})}); })
    .then(function(d){
      if(d.needs_consent){ hideToast(); $("risktext").textContent=d.risk; $("consent").showModal(); return null; }
      if(d.error){ if(quiet!==true) toast(d.error,10000); return d.error; }
      load(d); if(quiet!==true) toast("Inventory loaded from the game"); return "Inventory loaded from the game.";
    }, function(){ unreachable(); return null; });
}
// ---- the data block: one button for everything, and a line per source that says how old it is
var GAME_RUNNING=null, GAME_DATA_SYNC_DAYS=7;
function ago(iso){
  var t=Date.parse(iso); if(!iso||isNaN(t)) return "";
  var m=Math.max(0, Math.floor((Date.now()-t)/60000));
  if(m<1) return "just now"; if(m<60) return m+" min ago";
  var h=Math.floor(m/60); if(h<24) return h+" h ago";
  var d=Math.floor(h/24); return d===1?"yesterday":d+" days ago";
}
function daysOld(iso){ var t=Date.parse(iso); return !iso||isNaN(t)?null:Math.floor((Date.now()-t)/86400000); }
// the game data carries a date, not a time: count whole days
function dataAge(iso){ var d=daysOld(iso); return d==null?"":d<1?"today":d===1?"yesterday":d+" days ago"; }
function renderSources(){
  if(!DATA||!DATA.meta) return;
  var m=DATA.meta, can=caps().grab;
  var set=function(id, age, text, warn, tip){ var b=$(id), a=$(age); a.textContent=text; a.classList.toggle("warn", !!warn); b.title=tip;
    b.setAttribute("aria-label", b.querySelector(".lbl").textContent+", "+text+". "+tip); };
  var pAt=m.profile_checked||m.snapshot, pd=daysOld(pAt);
  set("refresh","age-profile", ago(pAt)||"never", pd!=null&&pd>7,
    "Refresh profile. It also refreshes by itself when you open the app after more than a day. Warframe updates the public profile about every 10 minutes.");
  var inv=m.inventory, idays=inv?daysOld(inv.loaded):null;
  set("grab","age-inventory", inv?ago(inv.loaded):"not loaded", !inv||idays>1,
    can?"Get inventory from game. It never refreshes by itself: Warframe has to be running, and you start each read.":"Load an inventory file. Reading it from the game works on Windows with a PC account.");
  var gd=daysOld(m.game_data);
  set("updatedata","age-gamedata", dataAge(m.game_data)||"unknown", gd!=null&&gd>14,
    "Update game data. Sync now also does it when the data is more than "+GAME_DATA_SYNC_DAYS+" days old. It takes about a minute.");
  $("m-grab").hidden=!can;
  var dot=$("gamedot"); dot.hidden=GAME_RUNNING==null||!can;
  dot.classList.toggle("on", GAME_RUNNING===true);
  dot.textContent=GAME_RUNNING?"Warframe is running":"Warframe is not running";
}
// Profile, then the inventory when the game is there to read it from, then old game data.
// A step that fails is named in the summary and the rest still runs.
function syncNow(){
  // a step already running would never hand back its result, so wait for it instead
  if(BUSY.refresh||BUSY.grab||BUSY.updatedata){ toast("Still working on the last request."); return; }
  return whileBusy("syncnow", function(){
    var said=[];
    var add=function(x){ if(x) said.push(x); };
    return refreshProfile(true).then(add)
      .then(function(){ if(caps().grab&&GAME_RUNNING) return grab(false, true).then(add);
        if(caps().grab) said.push("Inventory not read: Warframe is not running."); })
      .then(function(){ var d=DATA&&DATA.meta?daysOld(DATA.meta.game_data):null; if(d!=null&&d>GAME_DATA_SYNC_DAYS) return updateGameData(true).then(add); })
      .then(function(){ if($("consent").open) return; if(said.length) toast(said.join(" "), 12000); });
  });
}
function closeMore(focus){ var m=$("moremenu"); if(m.hidden) return; m.hidden=true; $("more").setAttribute("aria-expanded","false"); if(focus) $("more").focus(); }
function openMore(){
  var m=$("moremenu"), r=$("more").getBoundingClientRect();
  m.hidden=false; $("more").setAttribute("aria-expanded","true");
  // above the button; beside it when the sidebar is narrow, where above would cover Sync now
  var side=document.body.classList.contains("compact")&&r.right+m.offsetWidth+14<window.innerWidth;
  m.style.left=(side?r.right+6:Math.max(8, Math.min(r.left, window.innerWidth-m.offsetWidth-8)))+"px";
  m.style.top=Math.max(8, side?r.bottom-m.offsetHeight:r.top-m.offsetHeight-6)+"px";
  m.querySelector(".mi").focus();
}
function exportAccount(){
  whileBusy("export", function(){ toast("Writing your workbook, dashboard and guide…", 120000);
    return api("/api/export",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}); }).then(function(d){
    if(d.error){ toast(d.error, 10000); return; }
    var warn=(d.files||[]).filter(function(f){return f.format==="warning"});
    toast("Saved to "+d.folder+(warn.length?" ("+warn.length+" warning"+(warn.length===1?"":"s")+")":""), 15000, {label:"Open folder", run:function(){
      apiOk("/api/open-folder",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({folder:d.folder})}).catch(failed("Could not open the folder.")); }});
  }).catch(unreachable);
}
// warframe.market answers: item id -> price, plus "failed" (how many could not be fetched) and
// "rate_limited" (the market asked us to slow down). Both are optional.
function priceCount(p){ return Object.keys(p||{}).filter(function(k){ var v=p[k]; return !!v&&typeof v==="object"&&!Array.isArray(v); }).length; }
function priceTrouble(failedN, limited, loaded){
  if(limited) return "warframe.market asked OpenWarframe to slow down. Try again in a minute.";
  if(failedN>0&&!loaded) return "Could not reach warframe.market. Check your connection and try again.";
  if(failedN>0) return failedN+" price"+(failedN===1?"":"s")+" could not be loaded. Try again for the rest.";
  return "";
}
function checkUpdate(){
  api("/api/update").then(function(u){
    var a=$("newversion"), b=$("updatenow");
    if(u&&u.newer){
      a.href=u.url; a.hidden=false;
      a.textContent=u.can_install?"What's new in "+u.latest:"Version "+u.latest+" is out: see what's new";
      b.hidden=!u.can_install; b.disabled=false; b.textContent="Update to "+u.latest+" now";
      b.onclick=function(){ installUpdate(u); };
    } else { a.hidden=true; b.hidden=true; }
  }).catch(function(){});
}
// Download, check and install the new version; the app closes and the new one opens by itself.
function installUpdate(u){
  var b=$("updatenow"); b.disabled=true; b.textContent="Downloading "+u.latest+"…";
  api("/api/update/install",{method:"POST"}).then(function(r){
    if(r&&r.ok){
      $("view").innerHTML='<div class="empty" role="status"><p><b>Installing OpenWarframe '+esc(r.latest)+'.</b></p><p>'
        +(u.kind==="installer"?'The installer window shows its progress. ':'')+'OpenWarframe closes now and opens again by itself when the update is done.</p></div>';
      return;
    }
    b.disabled=false; b.textContent="Update to "+u.latest+" now";
    toast((r&&r.error)||"The update failed.", 9000);
  }).catch(function(){ b.disabled=false; b.textContent="Update to "+u.latest+" now"; unreachable(); });
}
function renderNotice(){
  var old=document.querySelector(".notice"); if(old) old.remove();
  // Foundry, Resources, Sell and Mods say this in their own empty state; don't say it twice
  if(DATA.meta.inventory||!(["relics","blueprints","overview"].indexOf(VIEW)>=0)) return;
  var n=document.createElement("div"); n.className="notice";
  var c=caps();
  n.innerHTML='<p><b>Your public profile shows what you have leveled, not what you own.</b> '+esc(invHint("").trim())+'</p>'
    +(c.grab?'<button class="btn primary" type="button" data-busy="grab">Get inventory from game</button>':c.game_here?'<button class="btn" type="button">Load inventory file</button>':'');
  var b=n.querySelector("button"); if(b) b.onclick=c.grab?function(){ grab(false); }:function(){ $("invfile").click(); };
  $("filters").after(n);
}
function nowCard(){
  var f=DATA.farm||{}, m=(f.missions||[])[0], c=(f.crack||[])[0];
  var one=(f.finish||[]).filter(function(x){return x.missing===1}).length;
  if(!m) return "";
  var pop=(f.missions||[]).filter(function(x){return x.popular})[0];
  var h='<div class="now"><h2 class="eyebrow">Do this now</h2>';
  h+='<div class="what">Run '+esc(m.place)+' · '+esc(m.mission)+', rotation '+esc(m.best_rotation)+'</div>';
  h+='<div class="why">It drops the most of what you need: '+esc((m.gives[0]||"").split(" · ")[0])+(m.gives[1]?' and '+(m.needed_count-1)+' more':'')+'.</div>';
  h+='<div class="also">';
  if(c) h+='<span>Then crack <b>'+esc(c.name)+'</b>: you have '+c.count+', and it holds '+c.needed+' part'+(c.needed===1?'':'s')+' you need.</span>';
  if(pop&&pop!==m) h+='<span>Prefer a well-known farm? <b>'+esc(pop.place)+'</b> ('+esc(pop.mission)+').</span>';
  if(one) h+='<span><b>'+one+'</b> items are one piece away. Open Finish an item.</span>';
  h+='</div></div>';
  return h;
}
function renderFinish(){
  var rows=sorted(filtered());
  if(!rows.length){ $("view").innerHTML=nowCard()+'<div class="empty">Nothing matches.</div>'; return rows; }
  var h=nowCard()+'<h2 class="sr-only">Items to finish</h2><div class="cards">';
  rows.slice(0,200).forEach(function(c){
    var left=c.missing===0?'<span class="pill p-owned">Ready to build</span>':'<span class="pill p-warn">'+c.missing+' of '+c.total+' missing</span>';
    h+='<div class="fcard"><h3>'+esc(c.name)+left+'</h3><button class="btn" type="button" data-goal="'+esc(c.id)+'">'+(isGoal(c.id)?'Remove goal':'Make this my goal')+'</button><span class="muted">'+esc(c.category)+' · '+esc(c.access)+'</span><ul>';
    c.pieces.forEach(function(p){
      var done=p.short===0;
      var have=p.have==null?'':' <span class="muted">('+p.have+'/'+p.need+')</span>';
      var route='';
      if(!done && p.crack){
        if(p.crack.length) route='<div class="route">Crack '+esc(p.crack[0].relic)+': you have '+p.crack[0].have+(p.crack.length>1?' (and '+(p.crack.length-1)+' other relic'+(p.crack.length>2?'s':'')+' you own)':'')+'</div>';
        else if(p.relic_only) route='<div class="route no">You have none of the relics that hold it.'+(p.farm_relic?' Farm '+esc(p.farm_relic.relic)+' on '+esc(p.farm_relic.where)+' first.':' Only vaulted relics hold it.')+'</div>';
      }
      h+='<li class="'+(done?'ok':'')+'">'+esc(p.name)+have+route+(done?'':'<div class="src">'+p.sources.map(esc).join('<br>')+'</div>')+'</li>';
    });
    h+='</ul>';
    var cost=c.cost||{credits:0,resources:[]};
    var shortRes=cost.resources.filter(function(x){return x.short});
    h+='<div class="src"><b>To build:</b> '+(cost.credits||0).toLocaleString()+' credits'+(cost.resources.length?' · '+cost.resources.slice(0,4).map(function(x){return x.need.toLocaleString()+'× '+esc(x.name)+(x.short?' <b>(short '+x.short.toLocaleString()+')</b>':'')}).join(', '):'')+'</div>';
    var buyable=c.pieces.filter(function(p){return p.short!==0 && p.slug});
    if(buyable.length){
      var priced=buyable.filter(function(p){return p.price!=null});
      if(priced.length===buyable.length){
        var tot=priced.reduce(function(a,p){return a+p.price*(p.short||1)},0);
        h+='<div class="src"><b>Buy instead:</b> about '+tot+' platinum on warframe.market ('+priced.map(function(p){return esc(p.name)+' '+esc(p.price)+'p'}).join(', ')+')</div>';
      } else {
        h+='<button class="btn" type="button" data-buy="'+esc(c.id)+'">Price the missing pieces</button>';
      }
    }
    h+='</div>';
  });
  $("view").innerHTML=h+'</div>';
  $("view").querySelectorAll("[data-goal]").forEach(function(b){ b.onclick=function(){ toggleGoal(b.dataset.goal); }; });
  $("view").querySelectorAll("[data-buy]").forEach(function(b){ b.onclick=function(){
    var card=(DATA.farm.finish||[]).find(function(x){return x.id===b.dataset.buy});
    var ids=card.pieces.filter(function(p){return p.short!==0 && p.slug}).map(function(p){return p.id});
    b.textContent="Checking…"; b.disabled=true;
    api("/api/prices",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({kind:"pieces",ids:ids})}).then(function(p){
      if(p.error){ toast(priceTrouble(1, false, 0)+(plainMsg(p.error)?" "+plainMsg(p.error):""), 10000); b.textContent="Price the missing pieces"; b.disabled=false; return; }
      (DATA.farm.finish||[]).forEach(function(c){ c.pieces.forEach(function(x){ if(p[x.id]&&typeof p[x.id]==="object") x.price=p[x.id].typical; }); });
      var why=priceTrouble(amt(p.failed), !!p.rate_limited, priceCount(p)); if(why) toast(why, 10000);
      renderAll();
    }).catch(function(){ unreachable(); b.textContent="Price the missing pieces"; b.disabled=false; });
  }; });
  return rows;
}
function renderEarnings(){
  var inv=DATA.meta.inventory;
  if(!inv){ $("view").innerHTML='<div class="empty">'+esc(invHint("Earnings come from your inventory."))+'</div>'; return []; }
  var sell=(DATA.sell||[]).filter(function(r){return r.spare});
  var relics=(DATA.relics||[]).filter(function(r){return r.count>0});
  var mods=(DATA.mods||[]).filter(function(r){return r.spare && (r.rarity==="Rare"||r.rarity==="Legendary") && r.slug});
  var sum=function(rows,q){ var priced=rows.filter(function(r){return r.price!=null}); return {plat:priced.reduce(function(a,r){return a+r.price*q(r)},0), priced:priced.length, total:rows.length}; };
  var s=sum(sell,function(r){return r.spare}), rl=sum(relics.filter(function(r){return r.slug}),function(r){return r.count}), md=sum(mods,function(r){return r.spare});
  var duc=sell.reduce(function(a,r){return a+r.ducats_total},0);
  var card=function(k,v,sub){ return '<div class="card"><div class="k">'+esc(k)+'</div><div class="v">'+v+'</div><div class="muted">'+sub+'</div></div>'; };
  // one price times every copy you hold: an upper bound, not what a sale brings in
  var pl=function(x,upTo){ return x.priced?((upTo?'up to ':'about ')+x.plat.toLocaleString()+' p'):'?'; };
  var cov=function(x){ return x.priced+' of '+x.total+' priced'; };
  var h='<div class="now"><h2 class="eyebrow">What you can make</h2><div class="what">'+duc.toLocaleString()+' ducats from spare Prime parts'+(s.priced?', or about '+s.plat.toLocaleString()+' platinum on the market':'')+'</div>';
  h+='<div class="why">Prices come from warframe.market sell orders today and change often. Selling takes time; ducats are instant at Baro.</div>';
  h+='<div class="why">These are estimates: one price times how many you hold. Refined relics are priced as intact and ranked mods as unranked, and selling many at once usually brings less.</div>';
  h+='<div class="also"><button class="btn primary" type="button" id="estimate" data-busy="estimate">Estimate platinum value</button><span class="muted">Checks up to 80 items per list. Takes a few minutes the first time.</span></div></div>';
  h+='<div class="overview">';
  h+=card("Spare Prime parts", duc.toLocaleString()+' ducats', pl(s)+' · '+cov(s));
  h+=card("Relics you own", relics.reduce(function(a,r){return a+r.count},0).toLocaleString()+' relics', pl(rl,true)+' · '+cov(rl)+' · priced as intact');
  h+=card("Spare rare mods", mods.reduce(function(a,r){return a+r.spare},0).toLocaleString()+' spare', pl(md,true)+' · '+cov(md)+' · priced unranked');
  h+=card("Wallet now", amt(inv.platinum).toLocaleString()+' p', amt(inv.ducats).toLocaleString()+' ducats · '+amt(inv.credits).toLocaleString()+' credits');
  h+='</div>';
  var top=[].concat(sell.map(function(r){return {name:r.name, what:'spare part ×'+r.spare, n:r.spare, p:r.price!=null?r.price*r.spare:null, d:r.ducats_total}}),
    relics.map(function(r){return {name:r.name, what:'relic ×'+r.count, n:r.count, p:r.price!=null?r.price*r.count:null, d:null}}),
    mods.map(function(r){return {name:r.name, what:'mod ×'+r.spare, n:r.spare, p:r.price!=null?r.price*r.spare:null, d:null}})).filter(function(x){return x.p!=null}).sort(function(a,b){return b.p-a.p}).slice(0,15);
  if(top.length){ h+='<div class="cards"><div class="fcard" style="grid-column:1/-1"><h2>Your 15 most valuable sells <span class="muted">estimates</span></h2><ul>'+top.map(function(x){return '<li><b>'+esc(x.name)+'</b> <span class="muted">'+esc(x.what)+'</span> · '+(x.n>1?'up to ':'about ')+x.p+' p'+(x.d?' or '+x.d+' ducats':'')+'</li>'}).join('')+'</ul></div></div>'; }
  $("view").innerHTML=h;
  $("estimate").onclick=function(){
    var lists=[["sell",sell.filter(function(r){return r.slug&&r.price==null}).sort(function(a,b){return b.ducats_total-a.ducats_total})],
               ["relics",relics.filter(function(r){return r.slug&&r.price==null}).sort(function(a,b){return (b.vaulted_parts-a.vaulted_parts)||(b.count-a.count)})],
               ["mods",mods.filter(function(r){return r.price==null})]];
    var got=0, bad=0, limited=false;
    whileBusy("estimate", function(){
      toast("Checking warframe.market. This can take a few minutes.", 300000);
      var chain=Promise.resolve();
      lists.forEach(function(l){ var rows=l[1].slice(0,80); if(!rows.length) return; chain=chain.then(function(){
        if(limited) return;  // the market asked to slow down: don't ask for the next list
        return api("/api/prices",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({kind:l[0],ids:rows.map(function(r){return r.id})})}).then(function(p){
          if(p.error){ bad+=rows.length; return; }
          got+=priceCount(p); bad+=amt(p.failed); limited=limited||!!p.rate_limited;
          (DATA[l[0]]||[]).forEach(function(r){ if(p[r.id]&&typeof p[r.id]==="object") r.price=p[r.id].typical; }); if(VIEW==="earn") keepFocus(renderEarnings);
        }); }); });
      return chain;
    }).then(function(){ var why=priceTrouble(bad, limited, got);
      toast(why?(got?"Estimates updated for "+got+" items. ":"")+why:(got?"Estimates updated.":"No new prices to check."), why?12000:4000);
    }).catch(unreachable);
  };
  return [];
}
