// ===== Tau (Update 45) loot planner ======================================================
function tauPct(n){
  if(n==null) return '';
  var d=n>=10?1:n>=1?2:3;
  return (+n.toFixed(d))+'%';
}
function tauStatus(s){
  var cls={Mastered:"p-mastered",Owned:"p-owned",Missing:"p-never",Unknown:"p-warn"}[s]||"p-never";
  return '<span class="pill '+cls+'">'+esc(s)+'</span>';
}
function tauNum(n){ return n==null?'-':amt(n).toLocaleString(); }
// ----- Tonight on Tau: a goal picker with steps built by guide/tau_goals.py -----
var TAU_GOAL=null; try{ TAU_GOAL=localStorage.getItem("owf-tau-goal"); }catch(e){}
function tauResetTime(){
  var n=new Date(), r=new Date(Date.UTC(n.getUTCFullYear(),n.getUTCMonth(),n.getUTCDate()+1));
  return r.toLocaleTimeString([], {hour:"numeric", minute:"2-digit"});
}
// which of the profile and the inventory the ranks and daily limits came from (account/sync.py)
function tauSource(){
  var f=DATA&&DATA.meta&&DATA.meta.standing_from;
  if(!f||!f.read_at) return '';
  var d=new Date(f.read_at), today=d.toDateString()===new Date().toDateString();
  var at=today?d.toLocaleTimeString([], {hour:"numeric", minute:"2-digit"}):d.toLocaleString([], {dateStyle:"medium", timeStyle:"short"});
  var h='<p class="muted">Ranks and daily limits from your '+(f.source==="inventory"?'inventory':'profile')+', read at '+esc(at)+'.</p>';
  return h+(f.note?'<p class="muted">'+esc(f.note)+'</p>':'');
}
function tauGoals(t){
  var G=t.goals||{};
  if(G.error) return '<div class="box"><p>'+esc(G.error)+'</p></div>';
  var list=G.goals||[];
  if(!list.length) return '';
  var cur=list.find(function(g){return g.id===TAU_GOAL})||list[0];
  var h='<div class="box tg"><h2>Tonight on Tau <span class="muted">pick a goal; the steps follow your profile and inventory</span></h2>';
  if((G.status||[]).length){
    h+='<div class="tg-status">'+G.status.map(function(s){
      var full=s.after===0;
      var txt=s.left==null?"today's limit unknown":full?'limit reached today':tauNum(s.after)+' left today'+(s.after!==s.left?' after turn-ins':'');
      return '<span class="tg-chip'+(full?' full':'')+'"><b>'+esc(s.name)+'</b> rank '+s.rank+(s.title?' '+esc(s.title):'')+' · '+txt+'</span>';
    }).join('')+'<span class="tg-chip">Limits reset at '+esc(tauResetTime())+'</span></div>'+tauSource();
  }
  h+='<div class="seg tg-goals" role="group" aria-label="Goal">'+list.map(function(g){return '<button type="button" data-tgoal="'+esc(g.id)+'" aria-pressed="'+(g===cur)+'">'+esc(g.title)+'</button>'}).join('')+'</div>';
  if(cur.summary) h+='<p class="tg-sum">'+esc(cur.summary)+'</p>';
  if(!(cur.steps||[]).length) h+='<p class="muted">Nothing to do for this goal right now.</p>';
  else h+='<ol class="tg-steps">'+cur.steps.map(function(st){
    var flag=st.flag==="limit"?' <span class="pill p-warn">limit reached</span>':st.flag==="quick"?' <span class="pill p-owned">quick</span>':'';
    return '<li><div class="tg-do">'+esc(st.do)+flag+'</div>'+(st.detail?'<div class="muted">'+esc(st.detail)+'</div>':'')
      +((st.items||[]).length?'<ul>'+st.items.map(function(i){return '<li>'+esc(i)+'</li>'}).join('')+'</ul>':'')+'</li>';
  }).join('')+'</ol>';
  return h+'</div>';
}
function tauGoalsWire(){
  var box=$("tau-goals");
  if(!box) return;
  box.onclick=function(e){
    var b=e.target.closest("[data-tgoal]");
    if(!b) return;
    TAU_GOAL=b.getAttribute("data-tgoal");
    try{ localStorage.setItem("owf-tau-goal",TAU_GOAL); }catch(x){}
    box.innerHTML=tauGoals(DATA.tau||{});
    var nb=box.querySelector('[data-tgoal="'+TAU_GOAL+'"]');
    if(nb) nb.focus();
  };
}
function tauSyndicate(s){
  var h='<div class="box"><h2>'+esc(s.name)+' <span class="muted">'+(s.joined?'rank '+s.rank+(s.title?' · '+esc(s.title):''):'not met yet')+'</span></h2>';
  if(s.rank_width){
    var pct=Math.min(100,Math.round(100*s.in_rank/s.rank_width));
    h+='<div>'+tauNum(s.in_rank)+' of '+tauNum(s.rank_width)+' standing in this rank<div class="bar"><i style="width:'+pct+'%"></i></div></div>';
  }
  if(s.daily_left!=null) h+='<div class="muted">Today you can still earn '+tauNum(s.daily_left)+' standing (the daily limit is '+tauNum(s.daily_cap)+').</div>';
  var n=s.next;
  if(n){
    h+='<h3>Next: rank '+n.rank+' '+esc(n.title||'')+(n.ready?' <span class="pill p-owned">ready</span>':'')+'</h3>';
    h+='<ul class="tau-list">';
    h+='<li>'+(n.standing_short?tauNum(n.standing_short)+' more standing, about '+n.days+' day'+(n.days===1?'':'s')+' at the daily limit':'Standing: done')+'</li>';
    if(n.credits) h+='<li>'+tauNum(n.credits)+' credits'+(DATA.meta.inventory&&DATA.meta.inventory.credits!=null?' <span class="muted">(you have '+tauNum(DATA.meta.inventory.credits)+')</span>':'')+'</li>';
    (n.sacrifice||[]).forEach(function(x){
      var have=x.have==null?'':(x.short?' <span class="pill p-warn">have '+tauNum(x.have)+'</span>':' <span class="pill p-owned">have '+tauNum(x.have)+'</span>');
      h+='<li>'+tauNum(x.need)+' × '+esc(x.name)+have+(x.where&&x.short!==0?'<div class="muted">'+esc(x.where)+'</div>':'')+(x.short!==0?(x.buy||[]).map(function(b){return '<div class="muted">Or buy from '+esc(b)+'</div>'}).join(''):'')+'</li>';
    });
    if(n.unlocks) h+='<li class="muted">Unlocks '+esc(n.unlocks)+'</li>';
    h+='</ul>';
  } else if(s.joined) h+='<p>Top rank.</p>';
  if((s.later||[]).length){
    h+='<details><summary>Later rank-ups still need ('+s.later.length+')</summary><ul class="tau-list">'+s.later.map(function(x){
      return '<li>'+tauNum(x.short)+' more × '+esc(x.name)+' <span class="muted">'+(x.ranks.length>1?'ranks ':'rank ')+x.ranks.join(', ')+'</span>'
        +(x.where?'<div class="muted">'+esc(x.where)+'</div>':'')+(x.buy||[]).map(function(b){return '<div class="muted">Or buy from '+esc(b)+'</div>'}).join('')+'</li>';
    }).join('')+'</ul></details>';
  }
  var pl=s.plan;
  if(pl&&(pl.steps||[]).length){
    h+='<h3>Do now</h3><ol class="tau-list">'+pl.steps.map(function(st){
      if(st.kind==="rank_up") return '<li><b>Rank up to '+esc(st.title||("rank "+st.rank))+'</b></li>';
      return '<li>Turn in '+st.items.map(function(x){return x.count+' × '+esc(x.name)}).join(', ')+' <span class="muted">'+tauNum(st.standing)+' standing</span></li>';
    }).join('')+'</ol><p class="muted">Stops at the standing this rank can hold and at today\'s limit; anything past those is lost.</p>';
  }
  if((s.in_hand||[]).length){
    h+='<h3>Carrying <span class="muted">'+tauNum(s.in_hand_total)+' standing'+(pl?', '+tauNum(pl.spare_total)+' of it spare':'')+'</span></h3><ul class="tau-list">'+s.in_hand.map(function(x){return '<li>'+x.count+' × '+esc(x.name)+' <span class="muted">'+tauNum(x.standing)+'</span></li>'}).join('')+'</ul>';
    if(pl&&pl.keep.length) h+='<details><summary>Kept for later rank-ups</summary><ul class="tau-list">'+pl.keep.map(function(k){return '<li>'+esc(k.name)+': keep '+Math.min(k.held,k.need)+' of '+k.held+' <span class="muted">'+(k.ranks.length>1?'ranks ':'rank ')+k.ranks.join(', ')+(k.held<k.need?'; '+(k.need-k.held)+' more needed':'')+'</span></li>'}).join('')+'</ul></details>';
  }
  if((s.standing_items||[]).length) h+='<details><summary>What each turn-in is worth</summary><ul class="tau-list">'+s.standing_items.map(function(x){return '<li>'+esc(x.name)+' <span class="muted">'+tauNum(x.standing)+'</span></li>'}).join('')+'</ul></details>';
  if(s.earn) h+='<p class="muted">'+esc(s.earn)+'</p>';
  return h+'</div>';
}
function tauDrops(a){
  return a.rotations.map(function(r){
    return '<div><b>'+esc(r.rotation==="per kill"?"Per kill":/stage/i.test(r.rotation)?r.rotation:"Rotation "+r.rotation)+'</b><ul class="tau-list">'+r.drops.map(function(d){
      return '<li>'+(d.need?'<b>':'')+esc(d.name)+(d.need?'</b>':'')+' <span class="muted">'+tauPct(d.chance)+'</span></li>'; }).join('')+'</ul></div>';
  }).join('');
}
function tauActivityTable(rows, kill){
  if(!rows.length) return '<p class="muted">Nothing here drops what you still need.</p>';
  var h='<table class="wb-table"><thead><tr><th scope="col">'+(kill?'Enemy':'Where')+'</th><th scope="col" class="num">'+(kill?'Per kill':'Per run')+'</th><th scope="col">What you need from it</th><th scope="col">Drop table</th></tr></thead><tbody>';
  rows.forEach(function(a){
    var where=esc(a.place)+(a.mission?'<div class="muted">'+esc(a.mission)+(a.level?' · level '+esc(a.level):'')+'</div>':'');
    var best=a.best_rotation&&!kill?'<div class="muted">'+esc(/stage/i.test(a.best_rotation)?a.best_rotation:"rotation "+a.best_rotation)+'</div>':'';
    h+='<tr><td>'+where+'</td><td class="num">'+tauPct(a.score)+best+'</td><td>'+esc(a.needs.slice(0,6).join(", "))+(a.needs.length>6?' <span class="muted">+'+(a.needs.length-6)+' more</span>':'')+'</td>'
      +'<td><details><summary>Show</summary>'+tauDrops(a)+'</details></td></tr>';
  });
  return h+'</tbody></table>';
}
function tauItemRow(r){
  var src=r.best?esc(r.best):'<span class="muted">no known source</span>';
  var price=r.slug?(r.price!=null?amt(r.price).toLocaleString()+' p':'<span class="muted">-</span>')+' <a href="https://warframe.market/items/'+encodeURIComponent(r.slug)+'" target="_blank" rel="noopener" aria-label="'+esc(r.name)+' on warframe.market">market</a>':'<span class="muted">not tradeable</span>';
  var h='<tr><td><b>'+esc(r.name)+'</b>';
  if((r.parts||[]).length&&r.need){
    h+='<ul class="tau-list">'+r.parts.map(function(p){
      var have=p.have==null?'':' <span class="muted">have '+tauNum(p.have)+' of '+p.need+'</span>';
      var s=(p.sources||[])[0];
      return '<li>'+esc(p.name)+have+(s&&p.short!==0?'<div class="muted">'+esc(s.where)+': '+esc(s.detail)+'</div>':'')+'</li>';
    }).join('')+'</ul>';
  }
  return h+'</td><td>'+tauStatus(r.status)+'</td><td class="num">'+(r.count==null?'-':tauNum(r.count))+'</td><td>'+src+'</td><td class="num">'+price+'</td></tr>';
}
function renderTau(){
  var t=DATA.tau||{};
  if(!t.available){ $("view").innerHTML='<div class="empty"><p>'+esc(t.error||"The Tau knowledge file is missing from this install.")+'</p></div>'; return []; }
  var inv=DATA.meta.inventory, h='<div class="focus"><h2 class="sr-only">Tau loot planner</h2>';
  var notes=[];
  if(t.quest_done===false) notes.push('<b>You have not finished the Tau quest.</b> It gives the Brysko blueprint and opens Fornax, Perita and both syndicates below.');
  if(t.inventory_before_tau) notes.push('<b>Your inventory was read before you played Tau</b>, so Tau items, cards and specimens show as 0. Use Get inventory from game (or load a new inventory file) to count them.');
  else if(!inv) notes.push('Load your inventory to count your Tau mods, arcanes, parts and rank-up items. Without it, only what your profile shows as leveled is known.');
  if(notes.length) h+='<div class="box">'+notes.map(function(n){return '<p>'+n+'</p>'}).join('')+'</div>';
  h+='<div id="tau-goals">'+tauGoals(t)+'</div>';
  h+='<div class="row2">'+(t.syndicates||[]).map(tauSyndicate).join('')+'</div>';
  if((t.advice||[]).length){
    h+='<div class="box"><h2>How to go about it</h2><ol class="tau-list">'+t.advice.map(function(a){
      return '<li><b>'+esc(a.title)+'</b>'+(a.source==="community"?' <span class="pill p-warn">third-party guide</span>':'')+'<div>'+esc(a.text)+'</div></li>'; }).join('')+'</ol></div>';
  }
  var runs=(t.runs||[]).filter(function(a){return a.score>0}), kills=(t.enemies||[]).filter(function(a){return a.score>0});
  h+='<div class="box"><h2>Missions and bounties <span class="muted">ranked by the chance one run drops something you need</span></h2>'+tauActivityTable(runs,false)
    +'<p class="muted">The score adds up the chances of everything you still need in the best rotation, so 100% or more means about one needed drop a run. Chips show in the tables but do not count, since every Fornax reward pays them.</p></div>';
  h+='<div class="box"><h2>Enemies <span class="muted">chance per kill</span></h2>'+tauActivityTable(kills,true)+'</div>';
  var priced=(t.items||[]).some(function(r){return r.slug});
  h+='<div class="box"><h2>Every new Tau item'+(priced?' <button class="btn" type="button" id="tau-prices" data-busy="prices">Check market prices</button>':'')+'</h2>';
  (t.groups||[]).forEach(function(g){
    var rows=(t.items||[]).filter(function(r){return r.group===g.id});
    if(!rows.length) return;
    var left=rows.filter(function(r){return r.need}).length;
    h+='<h3>'+esc(g.title)+' <span class="muted">'+(left?left+' to get':'all done')+'</span></h3>'+(g.note?'<p class="muted">'+esc(g.note)+'</p>':'');
    h+='<table class="wb-table"><thead><tr><th scope="col">Item</th><th scope="col">Status</th><th scope="col" class="num">Have</th><th scope="col">Best source</th><th scope="col" class="num">Market</th></tr></thead><tbody>'+rows.map(tauItemRow).join('')+'</tbody></table>';
  });
  h+='</div>';
  if((t.sources||[]).length) h+='<div class="box"><h2>Sources <span class="muted">checked '+esc(t.last_verified||'')+'</span></h2><ul class="tau-list">'+t.sources.map(function(s){return '<li><a href="'+esc(s.url)+'" target="_blank" rel="noopener">'+esc(s.title||s.url)+'</a>'+(s.license?' <span class="muted">'+esc(s.license)+'</span>':'')+'</li>'}).join('')+'</ul><p class="muted">Drop chances come from DE\'s official drop tables. Vendor prices and ranks the game data does not carry come from the wiki and are rechecked by hand.</p></div>';
  $("view").innerHTML=h+'</div>';
  var b=$("tau-prices"); if(b) b.onclick=tauPrices;
  tauGoalsWire();
  return [];
}
function tauPrices(){
  var rows=(DATA.tau.items||[]).filter(function(r){return r.slug&&r.price==null});
  if(!rows.length){ toast("Prices are already shown for every tradeable Tau item."); return; }
  whileBusy("prices", function(){ toast("Checking warframe.market for "+rows.length+" items. This takes up to a minute.", 60000);
    return api("/api/prices",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({kind:"tau", ids:rows.map(function(r){return r.id})})}); })
    .then(function(p){
      if(p.error){ var why=plainMsg(p.error); toast(priceTrouble(rows.length, false, 0)+(why?" "+why:""), 10000); return; }
      var got=priceCount(p), trouble=priceTrouble(amt(p.failed), !!p.rate_limited, got);
      DATA.tau.items.forEach(function(r){ if(p[r.id]&&typeof p[r.id]==="object") r.price=p[r.id].typical; });
      if(got) renderAll();
      toast(got?"Prices loaded for "+got+" items. "+(trouble||""):(trouble||"No prices came back."), trouble?12000:6000);
    }).catch(unreachable);
}
