// ===== Fornax Informer mysteries: which clues you have, where the missing ones are =========
// The server reads the game's log for clue pickups (live/clues.py); this view asks for the
// state every few seconds while it is open and redraws only when the answer changed.
var CLUES=null, CLUES_JSON="", CLUES_OPEN={};
function cluesLoad(){
  return api("/api/mysteries").then(function(d){
    var j=JSON.stringify(d);
    if(j===CLUES_JSON) return;
    CLUES=d; CLUES_JSON=j;
    if(VIEW==="clues") renderAll(); else if(DATA) renderTabs();
  }).catch(function(){ if(!CLUES){ CLUES={available:false, error:"Could not reach OpenWarframe to read the clues."}; if(VIEW==="clues") renderAll(); } });
}
setInterval(function(){ if(DATA&&(VIEW==="clues"||!CLUES)) cluesLoad(); }, 5000);
// the sidebar count follows pickups while another view is open too
setInterval(function(){ if(DATA&&VIEW!=="clues") cluesLoad(); }, 60000);
function clueTime(iso){
  if(!iso) return "";
  var d=new Date(iso), today=d.toDateString()===new Date().toDateString();
  return today?d.toLocaleTimeString([], {hour:"numeric", minute:"2-digit"}):d.toLocaleString([], {dateStyle:"medium", timeStyle:"short"});
}
function clueList(ns){ return ns.length>1?ns.slice(0,-1).join(", ")+" and "+ns[ns.length-1]:String(ns[0]); }
function clueMissing(c, area){ return c.clues.filter(function(x){ return !x.found&&(!area||x.area===area); }).map(function(x){ return x.n; }); }
// the clues still to find across cases not yet solved, for the sidebar count
function cluesLeft(){
  if(!CLUES||!CLUES.available) return "";
  var n=CLUES.cases.reduce(function(a,c){ return a+(c.solved_at?0:clueMissing(c).length); }, 0);
  return n?n+" to find":"";
}
function cluesFornaxRank(){
  var s=((DATA&&DATA.tau&&DATA.tau.syndicates)||[]).find(function(x){ return x.tag==="TauFornaxSyndicate"; });
  return s?s.rank:null;
}
function cluesStatus(M){
  var h='<div class="box"><h2>Fornax Informer mysteries <span class="muted">clues from your game log</span></h2>';
  var rank=cluesFornaxRank();
  if(rank!=null&&rank<3) h+='<p><b>The Informer opens at Fornax Alliance rank 3 (Headliner).</b> You are rank '+esc(rank)+'.</p>';
  var L=M.log||{}, here=M.here;
  if(!L.found) h+='<p>Warframe\'s log (EE.log) was not found on this computer, so pickups cannot be followed. Click a clue in the table to mark it found.</p>';
  else if(L.live&&here) h+='<p class="mx-here"><b>You are in '+esc(here.label)+'</b>'+(here.since?' <span class="muted">since '+esc(clueTime(here.since))+'</span>':'')+'</p>'+cluesHere(M);
  else if(L.live) h+='<p class="muted">Warframe is running. Clues you pick up show here within a few seconds.</p>';
  else h+='<p class="muted">Warframe is not running. This shows every pickup OpenWarframe has seen in your game log, including the last session.</p>';
  return h+'</div>';
}
// what can be picked up where the player is now
function cluesHere(M){
  var lines=M.cases.filter(function(c){ return c.here&&!c.solved_at; }).map(function(c){
    var miss=clueMissing(c, c.here);
    if(!miss.length) return '<li>'+esc(c.title)+': nothing left '+(c.here==="inside"?'inside '+esc(c.hub):'on this route')+'.</li>';
    return '<li><b>'+esc(c.title)+'</b>: clue'+(miss.length>1?'s ':' ')+esc(clueList(miss))+(c.here==="inside"?' inside this hub.':' on the stretch of this route next to '+esc(c.hub)+'.')+'</li>';
  });
  return lines.length?'<ul class="tau-list">'+lines.join('')+'</ul>':'';
}
function cluesMatrix(M){
  var ins=Math.max.apply(null, M.cases.map(function(c){ return c.inside; }));
  var outs=Math.max.apply(null, M.cases.map(function(c){ return c.clues.length-c.inside; }));
  var h='<div class="box"><h2>Every clue <span class="muted">click one to mark it by hand</span></h2><div class="mx-wrap"><table class="mx">';
  h+='<caption class="sr-only">Clues found in each mystery. Inside means inside the hub, outside means on the Nightwalk next to it.</caption>';
  h+='<thead><tr><th scope="col">Mystery</th><th scope="colgroup" colspan="'+ins+'">Inside the hub</th><th scope="colgroup" colspan="'+outs+'">Outside, on the Nightwalk</th><th scope="col">Status</th></tr></thead><tbody>';
  M.cases.forEach(function(c){
    h+='<tr><th scope="row"><a href="#mc-'+esc(c.id)+'">'+esc(c.title)+'</a><div class="muted">'+esc(c.hub)+'</div></th>';
    var inside=c.clues.filter(function(x){ return x.area==="inside"; }), outside=c.clues.filter(function(x){ return x.area==="outside"; });
    [[inside,ins],[outside,outs]].forEach(function(g){
      for(var i=0;i<g[1];i++){
        var x=g[0][i];
        if(!x){ h+='<td class="mx-na" aria-hidden="true"></td>'; continue; }
        var how=x.marked!=null?(x.found?'found':'missing')+' (marked by hand)':x.found?'found'+(x.at?' '+clueTime(x.at):'')+(x.where?', '+x.where:''):'missing';
        h+='<td><button type="button" class="mx-c '+(x.found?'got':'miss')+(x.marked!=null?' hand':'')+'" data-mcase="'+esc(c.id)+'" data-mn="'+x.n+'"'
          +' aria-label="'+esc(c.title+', clue '+x.n+', '+how)+'" title="Clue '+x.n+': '+esc(how)+'">'+(x.found?'<span aria-hidden="true">✓</span>':'')+'<span class="mx-n">'+x.n+'</span></button></td>';
      }
    });
    h+='<td>'+cluesState(c)+'</td></tr>';
  });
  h+='</tbody></table></div><p class="muted">Numbers are the game\'s own clue numbers. Clicking a clue marks it found or missing by hand (for pickups made while OpenWarframe was not reading the log); click again to cycle back.</p></div>';
  return h;
}
function cluesState(c){
  var have=c.have+' of '+c.clues.length;
  if(c.solved_at) return '<span class="pill p-owned">Solved</span> <span class="muted">'+have+'</span>';
  if(c.accused_today) return '<span class="pill p-warn">Accused today</span> <span class="muted">'+have+'</span>';
  if(c.have===c.clues.length) return '<span class="pill p-owned">Ready to solve</span>';
  return '<span class="muted">'+have+'</span>';
}
// hub on the left, the Nightwalk stretch next to it on the right; not to scale
function cluesLayout(c){
  var inside=c.clues.filter(function(x){ return x.area==="inside"; }), outside=c.clues.filter(function(x){ return x.area==="outside"; });
  var dot=function(x, cx, cy){
    return '<g class="'+(x.found?'ly-got':'ly-miss')+'"><circle cx="'+cx+'" cy="'+cy+'" r="13"/><text x="'+cx+'" y="'+(cy+4.5)+'" text-anchor="middle">'+x.n+'</text></g>';
  };
  var s='<svg class="ly" viewBox="0 0 560 128" role="img" aria-label="'+esc(c.hub+': '+inside.filter(function(x){return x.found}).length+' of '+inside.length+' inside, '+outside.filter(function(x){return x.found}).length+' of '+outside.length+' on the Nightwalk next to it')+'">';
  s+='<rect class="ly-zone'+(c.here==="inside"?' ly-you':'')+'" x="4" y="18" width="232" height="104" rx="12"/><text class="ly-lbl" x="14" y="13">'+esc(c.hub)+(c.here==="inside"?' · you are here':'')+'</text>';
  inside.forEach(function(x,i){ s+=dot(x, 42+(i%3)*78, 48+Math.floor(i/3)*44); });
  s+='<path class="ly-arrow" d="M244 70 H306" marker-end="url(#ly-head)"/><text class="ly-small" x="275" y="60" text-anchor="middle">Laika:</text><text class="ly-small" x="275" y="92" text-anchor="middle">Head Out</text>';
  s+='<defs><marker id="ly-head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 z" class="ly-headp"/></marker></defs>';
  s+='<rect class="ly-zone ly-walk'+(c.here==="outside"?' ly-you':'')+'" x="314" y="18" width="242" height="104" rx="12"/><text class="ly-lbl" x="324" y="13">Nightwalk next to the hub'+(c.here==="outside"?' · you are here':'')+'</text>';
  outside.forEach(function(x,i){ s+=dot(x, 346+i*(outside.length>3?60:80), 70); });
  return s+'</svg>';
}
function cluesSpots(c, area){
  var spots=(c.spots||[]).filter(function(s){ return s.area===area; });
  if(!spots.length) return '';
  return '<ol class="tau-list">'+spots.map(function(s){
    return '<li>'+esc(s.where)+(s.says?'<div class="muted">Says: '+esc(s.says)+'</div>':'')+(s.note?'<div class="muted">'+esc(s.note)+'</div>':'')+'</li>';
  }).join('')+'</ol>';
}
function cluesDetails(key, summary, body, openByDefault){
  var open=key in CLUES_OPEN?CLUES_OPEN[key]:!!openByDefault;
  return '<details data-mopen="'+esc(key)+'"'+(open?' open':'')+'><summary>'+summary+'</summary>'+body+'</details>';
}
function cluesCase(c){
  var missIn=clueMissing(c,"inside"), missOut=clueMissing(c,"outside");
  var h='<div class="box mc" id="mc-'+esc(c.id)+'"><h2>'+esc(c.title)+' <span class="muted">'+esc(c.hub)+' · '+c.have+' of '+c.clues.length+'</span></h2>';
  h+=cluesLayout(c);
  var steps=[];
  if(c.solved_at){
    // past this point the answer is no spoiler: say how the case ends
    steps.push('<b>Solved</b> '+esc(clueTime(c.solved_at))+': you confronted the culprit. If the case is still open in the Informer:');
    ((c.answer||{}).finish||[]).forEach(function(t){ steps.push(esc(t)); });
  }
  else {
    if(missIn.length) steps.push('<b>Inside '+esc(c.hub)+'</b>: clue'+(missIn.length>1?'s ':' ')+esc(clueList(missIn))+' still to find. Fast travel to '+esc(c.hub)+' (newsstand: '+esc(c.newsstand||'')+') and check the spots below.');
    else steps.push('Inside '+esc(c.hub)+': all '+c.inside+' found.');
    if(missOut.length) steps.push('<b>Outside</b>: clue'+(missOut.length>1?'s ':' ')+esc(clueList(missOut))+'. Talk to Laika by the '+esc(c.hub)+' exit and choose Head Out (any Nightwalk to or from '+esc(c.hub)+'), or play a mission that starts or ends there. They sit on the stretch right next to the hub.');
    else steps.push('Outside: all '+(c.clues.length-c.inside)+' found.');
    if(c.accused_today) steps.push('You made an accusation in this case at '+esc(clueTime(c.accused_at))+'. If it was wrong, the case stays locked until the reset at '+esc(clueTime(CLUES.next_reset))+'; if it was right, talk to the people named in the answer below.');
    else if(!missIn.length&&!missOut.length) steps.push('<b>All clues found.</b> Open the Informer at a newsstand, go to Suspects and choose Solve.');
    else steps.push('You can accuse before every clue is in (Informer, Suspects, Solve), but a wrong guess locks the case until the reset.');
  }
  h+='<ol class="tau-list mc-steps">'+steps.map(function(s){ return '<li>'+s+'</li>'; }).join('')+'</ol>';
  if(c.solved_at&&(c.answer||{}).reward) h+='<p class="muted">Reward: '+esc(c.answer.reward)+'</p>';
  var spots='<h3>Inside '+esc(c.hub)+'</h3>'+cluesSpots(c,"inside")+'<h3>Outside, on the Nightwalk</h3>'+cluesSpots(c,"outside")
    +'<p class="muted">These are the guides\' spots, in their walking order. Their numbers are not the game\'s, so compare each "Says" with your notebook to see which you have. The minimap marks a clipping within about 10 meters.'
    +(c.pictures?' <a href="'+esc(c.pictures)+'" target="_blank" rel="noopener">Pictures of every spot</a> (itemlevel.net).':'')+'</p>';
  h+=cluesDetails(c.id+":spots", 'Where the clippings are', spots, !c.solved_at&&(missIn.length||missOut.length));
  var got=c.clues.filter(function(x){ return x.found; });
  if(got.length) h+=cluesDetails(c.id+":got", 'Picked up ('+got.length+')', '<ul class="tau-list">'+got.map(function(x){
    return '<li>Clue '+x.n+' <span class="muted">'+(x.marked!=null?'marked by hand':esc([clueTime(x.at), x.where].filter(Boolean).join(' · ')))+'</span></li>'; }).join('')+'</ul>');
  var a=c.answer;
  if(a) h+=cluesDetails(c.id+":answer", 'The answer (spoiler)', '<p><b>Culprit:</b> '+esc(a.culprit)+'</p>'+(a.why?'<p>'+esc(a.why)+'</p>':'')
    +((a.then||[]).length?'<ol class="tau-list">'+a.then.map(function(t){ return '<li>'+esc(t)+'</li>'; }).join('')+'</ol>':'')
    +(a.reward?'<p class="muted">Reward: '+esc(a.reward)+'</p>':''));
  return h+'</div>';
}
function renderClues(){
  if(!CLUES){ $("view").innerHTML='<div class="empty"><p>Reading your game log…</p></div>'; cluesLoad(); return []; }
  var M=CLUES;
  if(!M.available){ $("view").innerHTML='<div class="empty"><p>'+esc(M.error||"The mysteries file is missing from this install.")+'</p></div>'; return []; }
  var h='<div class="focus"><h2 class="sr-only">Fornax Informer mysteries</h2>'+cluesStatus(M)+cluesMatrix(M);
  h+='<div class="mc-list">'+M.cases.map(cluesCase).join('')+'</div>';
  h+='<div class="box"><h2>How the mysteries work</h2><ul class="tau-list">'+(M.how_it_works||[]).map(function(t){ return '<li>'+esc(t)+'</li>'; }).join('')+'</ul></div>';
  if((M.sources||[]).length) h+='<div class="box"><h2>Sources <span class="muted">checked '+esc(M.last_verified)+'</span></h2><ul class="tau-list">'+M.sources.map(function(s){ return '<li><a href="'+esc(s.url)+'" target="_blank" rel="noopener">'+esc(s.title||s.url)+'</a>'+(s.license?' <span class="muted">'+esc(s.license)+'</span>':'')+'</li>'; }).join('')+'</ul>'
    +'<p class="muted">Which clues you have comes from Warframe\'s own log; spots and answers are paraphrased from the sources, which disagree in places.</p></div>';
  var focusKeyWas=document.activeElement&&document.activeElement.getAttribute&&document.activeElement.getAttribute("data-mn")?[document.activeElement.getAttribute("data-mcase"), document.activeElement.getAttribute("data-mn")]:null;
  $("view").innerHTML=h+'</div>';
  cluesWire();
  if(focusKeyWas){ var b=document.querySelector('[data-mcase="'+focusKeyWas[0]+'"][data-mn="'+focusKeyWas[1]+'"]'); if(b) b.focus(); }
  cluesLoad();
  return [];
}
function cluesWire(){
  var v=$("view");
  [].forEach.call(v.querySelectorAll("details[data-mopen]"), function(d){
    d.addEventListener("toggle", function(){ CLUES_OPEN[d.getAttribute("data-mopen")]=d.open; });
  });
  [].forEach.call(v.querySelectorAll("[data-mcase]"), function(b){ b.onclick=function(){ cluesMark(b.getAttribute("data-mcase"), +b.getAttribute("data-mn")); }; });
}
// found by the log -> missing by hand -> back to the log; missing -> found by hand -> back
function cluesMark(id, n){
  var c=CLUES.cases.find(function(x){ return x.id===id; }), x=c&&c.clues.find(function(y){ return y.n===n; });
  if(!x) return;
  var next=x.marked!=null?null:!x.found;
  api("/api/mysteries",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({case:id, clue:n, found:next})}).then(function(d){
    if(d.error){ toast(plainMsg(d.error)||"Could not change that clue.", 8000); return; }
    CLUES=d; CLUES_JSON=JSON.stringify(d); renderAll();
    var y=d.cases.find(function(q){ return q.id===id; }).clues.find(function(q){ return q.n===n; });
    toast(c.title+", clue "+n+": "+(next===null?(y.found?"found (from your game log)":"missing (as your game log says)"):(next?"marked found":"marked missing")), 5000,
      {label:"Undo", run:function(){ cluesUndo(id, n, x); }});
  }).catch(unreachable);
}
function cluesUndo(id, n, was){
  var back=was.marked;
  api("/api/mysteries",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({case:id, clue:n, found:back})}).then(function(d){
    if(d.error){ toast(plainMsg(d.error)||"Could not undo that.", 8000); return; }
    CLUES=d; CLUES_JSON=JSON.stringify(d); renderAll();
  }).catch(unreachable);
}
