// ---- Build workbench: a Warframe and its weapons, edited slot by slot, judged for a goal -------
// Server side: builds/workbench.py and app/workbench.py. The draft is kept in this browser
// (localStorage); saved builds live in builds.json in the OpenWarframe folder.
var WB={meta:null, part:"frame", cat:{}, ev:{}, prev:{}, rank:null, cmp:null, cmpIds:{}, cmpGoal:"", ownedOnly:false, allItems:false,
  showExport:"", showImport:false, seq:{}, busy:"", err:{}, loading:{}, build:null};
var WB_PARTS=[["frame","Warframe","Warframe"],["primary","Primary","Primary"],["secondary","Secondary","Secondary"],["melee","Melee","Melee"]];
var WB_KIND={frame:"frame", primary:"weapon", secondary:"weapon", melee:"weapon"};
var WB_SHARD=[["","None"],["strength","Crimson: Ability Strength"],["duration","Crimson: Ability Duration"],["health","Azure: Health"],["shields","Azure: Shields"],["armor","Azure: Armor"]];
function wbSlot(){ return {id:"", rank:0, pol:""}; }
function wbEmpty(kind){
  var s={slots:[0,1,2,3,4,5,6,7].map(wbSlot), exilus:wbSlot()};
  if(kind==="frame"){ s.aura=wbSlot(); s.arcanes=[{id:"",rank:0},{id:"",rank:0}]; s.shards=["","","","",""]; s.tauforged=false; s.abilities=[]; s.reactor=true; }
  else { s.riven={text:"",drain:18}; s.arcane=""; s.incarnon={mode:"",perks:{}}; s.context={target:"",level:"",aim:"body",attack:"normal",combo:12,xstatus:0,stripped:false,stacks:true}; s.stance="match"; s.catalyst=true; }
  return s;
}
function wbNew(){ return {id:"", name:"New build", goal:"balanced", team:"squad", notes:"", parts:{}}; }
function wbLoadDraft(){
  try{ var d=JSON.parse(localStorage.getItem("owf-workbench")||"null"); if(d&&d.parts) return d; }catch(e){}
  return wbNew();
}
function wbSaveDraft(){ try{ localStorage.setItem("owf-workbench",JSON.stringify(WB.build)); }catch(e){} }
function wbPart(){ return WB.build.parts[WB.part]||null; }
function wbCat(){ var p=wbPart(); return p?WB.cat[p.item]:null; }
function wbName(m){ return m?(m.label||m.name):""; }
function wbMod(cat,id){ if(!cat||!id) return null; if(id==="riven") return {id:"riven",name:"Riven Mod (yours)",max_rank:8,counts:true}; for(var i=0;i<cat.mods.length;i++) if(cat.mods[i].id===id) return cat.mods[i]; return null; }
function wbGoal(k){ var g=(WB.meta&&WB.meta.goals||[]).filter(function(x){return x.key===k})[0]; return g||(WB.meta&&WB.meta.goals||[])[0]||{key:"balanced",label:"Balanced",summary:"",not_judged:[],weights:{}}; }
function wbItems(part){
  var cat=WB_PARTS.filter(function(p){return p[0]===part})[0][2];
  var rows=(DATA.items||[]).filter(function(r){ return r.category===cat; });
  return rows.slice().sort(function(a,b){ return (b.owned===true)-(a.owned===true)||String(a.name).localeCompare(String(b.name)); });
}

function wbInit(){
  if(!WB.build) WB.build=wbLoadDraft();
  if(WB.meta||WB.loading.meta) return;
  WB.loading.meta=true;
  api("/api/workbench/builds").then(function(m){ WB.meta=m; WB.loading.meta=false; if(!DATA.meta.inventory) WB.ownedOnly=false; wbEnsure(); if(VIEW==="workbench") renderAll(); })
    .catch(function(){ WB.loading.meta=false; WB.err.meta="Could not reach OpenWarframe. Is the app still running?"; if(VIEW==="workbench") renderAll(); });
}
// load the catalog for every part that has an item, then evaluate it
function wbEnsure(){
  Object.keys(WB.build.parts).forEach(function(part){
    var p=WB.build.parts[part]; if(!p||!p.item) return;
    if(WB.cat[p.item]){ if(!WB.ev[part]&&!WB.loading["ev:"+part]) wbEval(part); return; }
    if(WB.loading["cat:"+p.item]) return;
    WB.loading["cat:"+p.item]=true;
    api("/api/workbench/catalog?kind="+WB_KIND[part]+"&id="+encodeURIComponent(p.item)).then(function(c){
      WB.loading["cat:"+p.item]=false;
      if(c.error){ WB.err[part]=c.error; if(VIEW==="workbench") renderAll(); return; }
      WB.cat[p.item]=c; delete WB.err[part];
      if(WB_KIND[part]==="frame" && (!p.spec.abilities||!p.spec.abilities.length)) p.spec.abilities=c.abilities.map(function(a){return a.key});
      wbEval(part);
    }).catch(function(){ WB.loading["cat:"+p.item]=false; WB.err[part]="Could not reach OpenWarframe. Is the app still running?"; if(VIEW==="workbench") renderAll(); });
  });
}
function wbBody(part, extra){
  var p=WB.build.parts[part], b={kind:WB_KIND[part], item:p.item, spec:p.spec, goal:WB.build.goal, team:WB.build.team, owned_only:WB.ownedOnly&&!!DATA.meta.inventory};
  Object.keys(extra||{}).forEach(function(k){ b[k]=extra[k]; });
  return {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(b)};
}
var wbTimer=null;
function wbChanged(part){ wbSaveDraft(); clearTimeout(wbTimer); wbTimer=setTimeout(function(){ wbEval(part||WB.part); }, 120); }
function wbEval(part){
  var p=WB.build.parts[part]; if(!p||!WB.cat[p.item]) return;
  var my=WB.seq[part]=(WB.seq[part]||0)+1; WB.loading["ev:"+part]=true;
  api("/api/workbench/eval", wbBody(part)).then(function(e){
    WB.loading["ev:"+part]=false;
    if(my!==WB.seq[part]) return;  // a newer edit of this part is on its way
    if(WB.ev[part]&&!WB.ev[part].error) WB.prev[part]=WB.ev[part];
    WB.ev[part]=e; if(VIEW==="workbench") renderAll();
  }).catch(function(){ WB.loading["ev:"+part]=false; WB.ev[part]={error:"Could not reach OpenWarframe. Is the app still running?"}; if(VIEW==="workbench") renderAll(); });
}

// ---- drawing ------------------------------------------------------------------------------
function wbSel(key, label, opts, cur, extra){
  return '<label>'+esc(label)+' <select data-wbk="'+esc(key)+'"'+(extra||'')+'>'+opts.map(function(o){ return o.group!=null?(o.group?'<optgroup label="'+esc(o.group)+'">':'</optgroup>'):'<option value="'+esc(o[0])+'"'+(String(o[0])===String(cur)?' selected':'')+(o[2]?' title="'+esc(o[2])+'"':'')+'>'+esc(o[1])+'</option>'; }).join('')+'</select></label>';
}
function wbPct(v){ return v==null?"-":Math.round(v*100)+"%"; }
function wbNum(v){ if(v==null||!isFinite(v)) return "-"; return Math.abs(v)>=100?Math.round(v).toLocaleString():(Math.round(v*100)/100).toLocaleString(); }
function renderWorkbench(){
  wbInit();
  var v=$("view");
  if(WB.err.meta){ v.innerHTML='<div class="empty">'+esc(WB.err.meta)+'</div>'; return []; }
  if(!WB.meta){ v.innerHTML='<div class="empty">Loading the build workbench…</div>'; return []; }
  var b=WB.build, g=wbGoal(b.goal), inv=!!DATA.meta.inventory;
  var h='<div class="wb">';
  // what the build is for, and the saved builds
  h+='<section class="wb-bar" aria-label="Build">';
  h+='<label>Build name <input type="text" data-wbk="name" maxlength="80" value="'+esc(b.name)+'"></label>';
  h+=wbSel("goal","Goal",WB.meta.goals.map(function(x){return [x.key,x.label]}),b.goal);
  h+=wbSel("team","Playing",Object.keys(WB.meta.teams).map(function(k){return [k,WB.meta.teams[k]]}),b.team);
  if(inv) h+='<label><input type="checkbox" data-wbk="owned"'+(WB.ownedOnly?' checked':'')+'> Only mods I own</label>';
  var saved=WB.meta.builds||[];
  h+=wbSel("load","Saved builds",[["","Pick one to open"]].concat(saved.map(function(s){return [s.id, s.name+(s.parts.frame?" · "+(s.parts.frame.item_name||""):"")]})),"");
  h+='<div class="wb-actions"><button class="btn primary" type="button" data-wbk="save">'+(b.id?'Save':'Save build')+'</button>'
    +(b.id?'<button class="btn" type="button" data-wbk="dup">Duplicate</button><button class="btn" type="button" data-wbk="del">Delete</button>':'')
    +'<button class="btn" type="button" data-wbk="new">New build</button><button class="btn" type="button" data-wbk="export">Export as text</button><button class="btn" type="button" data-wbk="import">Import</button></div>';
  h+='</section>';
  h+='<p class="wb-goal"><b>'+esc(g.label)+':</b> '+esc(g.summary)+' <span class="muted">'+esc((WB.meta.team_notes||{})[b.team]||'')+'</span></p>';
  h+='<details class="wb-nj"><summary>What this goal can\'t judge</summary><ul>'+g.not_judged.map(function(x){return '<li>'+esc(x)+'</li>'}).join('')+'</ul>'
    +'<p class="muted">Warframe weights for this goal: Strength x'+g.weights.strength+', Duration x'+g.weights.duration+', Range x'+g.weights.range+', Efficiency x'+g.weights.efficiency+', survivability x'+g.weights.survivability+' (times how many of your abilities use each stat). Weapons are judged against '+({sp:"level 135 Steel Path",normal:"level 35",none:"unarmored"}[g.level]||g.level)+' enemies.</p></details>';
  if(WB.showExport) h+='<section class="wb-box" aria-labelledby="wb-exp-h"><h3 id="wb-exp-h" tabindex="-1">Share this build</h3><label class="wb-wide">Build as text <textarea rows="10" readonly data-wbk="exporttext">'+esc(WB.showExport)+'</textarea></label><div class="wb-actions"><button class="btn" type="button" data-wbk="copy">Copy</button><button class="btn" type="button" data-wbk="closeexp">Close</button></div></section>';
  if(WB.showImport) h+='<section class="wb-box" aria-labelledby="wb-imp-h"><h3 id="wb-imp-h" tabindex="-1">Import a build</h3><label class="wb-wide">Paste the text someone shared (it ends with a line starting OWF1:) <textarea rows="6" data-wbk="importtext"></textarea></label><div class="wb-actions"><button class="btn primary" type="button" data-wbk="doimport">Import</button><button class="btn" type="button" data-wbk="closeimp">Cancel</button></div></section>';
  // the loadout parts
  h+='<div class="wb-parts" role="group" aria-label="Part of the loadout">'+WB_PARTS.map(function(p){ var x=b.parts[p[0]];
    return '<button class="chip" type="button" data-wbk="part:'+p[0]+'" aria-pressed="'+(WB.part===p[0])+'">'+esc(p[1])+(x?': '+esc(x.item_name||''):'')+'</button>'; }).join('')+'</div>';
  h+=wbPartHtml();
  h+=wbRankHtml();
  h+=wbCompareHtml();
  h+='</div>';
  v.innerHTML=h;
  return [];
}
function wbPartHtml(){
  var part=WB.part, p=wbPart(), kind=WB_KIND[part], cat=wbCat(), label=WB_PARTS.filter(function(x){return x[0]===part})[0][1];
  var items=wbItems(part), inv=!!DATA.meta.inventory;
  var shown=items.filter(function(r){ return WB.allItems||!inv||r.owned===true||(p&&r.id===p.item); });
  var h='<section class="wb-item" aria-label="'+esc(label)+'">';
  var opts=[["","Pick a "+label.toLowerCase()]].concat(shown.map(function(r){return [r.id, r.name+(inv&&r.owned!==true?" (not owned)":"")]}));
  h+=wbSel("item",label,opts,p?p.item:"");
  if(inv) h+='<label><input type="checkbox" data-wbk="allitems"'+(WB.allItems?' checked':'')+'> Show ones I don\'t own</label>';
  if(p) h+='<div class="wb-actions"><button class="btn" type="button" data-wbk="opt:scratch" title="Replace this part with the best build for the goal">Suggest for this goal</button>'
    +'<button class="btn" type="button" data-wbk="opt:keep" title="Keep what you placed and fill the empty slots">Fill empty slots</button>'
    +'<button class="btn" type="button" data-wbk="clearpart">Clear</button>'+(part!=="frame"?'<button class="btn" type="button" data-wbk="removepart">Remove from loadout</button>':'')+'</div>';
  if(WB.busy) h+='<p class="muted" role="status">'+esc(WB.busy)+'</p>';
  h+='</section>';
  if(!p) return h+'<p class="muted wb-hint">Pick a '+esc(label.toLowerCase())+(inv?' you own':'')+' to start, then put a mod in each slot, or let <b>Suggest for this goal</b> fill them and change what you like.</p>';
  if(WB.err[part]) return h+'<p class="muted">'+esc(WB.err[part])+'</p>';
  if(!cat) return h+'<p class="muted">Loading what fits…</p>';
  var e=WB.ev[part];
  h+='<div class="wb-grid"><section class="wb-slots" aria-label="Slots">'+wbSlotsHtml(kind,p.spec,cat,e)+(kind==="frame"?wbFrameExtras(p.spec,cat):wbWeaponExtras(p.spec,cat))+'</section>';
  h+='<section class="wb-stats" aria-label="Numbers">'+wbStatsHtml(kind,e,WB.prev[part])+'</section></div>';
  return h;
}
function wbPolOpts(aura){ var P=WB.meta.polarities; return Object.keys(P).filter(function(k){ return aura||k!=="AP_ANY"; }).map(function(k){return [k,P[k]]}); }
function wbSlotsHtml(kind, spec, cat, e){
  var inv=!!DATA.meta.inventory, rows=[];
  if(kind==="frame") rows.push(["aura","Aura",spec.aura]);
  spec.slots.forEach(function(s,i){ rows.push([String(i+1),String(i+1),s]); });
  rows.push(["exilus","Exilus",spec.exilus]);
  var info={}; ((e&&e.slots)||[]).forEach(function(x){ info[x.slot]=x; });
  var used={}; rows.forEach(function(r){ if(r[2].id) used[r[2].id]=r[0]; });
  var h='<table class="wb-table"><thead><tr><th scope="col">Slot</th><th scope="col">Polarity</th><th scope="col">Mod</th><th scope="col">Rank</th><th scope="col" class="num">Drain</th></tr></thead><tbody>';
  rows.forEach(function(r){
    var key=r[0], s=r[2], m=wbMod(cat,s.id), x=info[key];
    var fit=cat.mods.filter(function(mm){
      if(key==="aura") return mm.aura; if(mm.aura) return false; if(key==="exilus") return mm.exilus; return true; });
    if(WB.ownedOnly&&inv) fit=fit.filter(function(mm){ return mm.owned!=null||mm.id===s.id; });
    var scored=fit.filter(function(mm){return mm.counts}), other=fit.filter(function(mm){return !mm.counts});
    var lab=function(mm){ return wbName(mm)+(mm.augment?' (augment: '+mm.augment+')':'')+(inv?(mm.owned==null?' · not owned':' · yours, rank '+mm.owned):'')+(used[mm.id]&&used[mm.id]!==key?' · in slot '+used[mm.id]:''); };
    var opts=[["","Empty"]];
    if(kind==="weapon"&&key!=="exilus") opts.push(["riven","Riven Mod (yours, typed below)"]);
    opts.push({group:"Counted by the model"}); scored.forEach(function(mm){ opts.push([mm.id, lab(mm), mm.text]); }); opts.push({group:""});
    if(other.length){ opts.push({group:"Shown, not counted (effects the model can't judge)"}); other.forEach(function(mm){ opts.push([mm.id, lab(mm), mm.text]); }); opts.push({group:""}); }
    var name=key==="aura"?"Aura slot":key==="exilus"?"Exilus slot":"Slot "+key;
    h+='<tr'+(x&&(x.counted===false)?' class="wb-bad"':'')+'><th scope="row">'+esc(r[1])+'</th>';
    h+='<td><select data-wbk="pol:'+key+'" aria-label="Polarity of '+esc(name.toLowerCase())+'">'+wbPolOpts(key==="aura").map(function(o){return '<option value="'+esc(o[0])+'"'+(o[0]===s.pol?' selected':'')+'>'+esc(o[1])+'</option>'}).join('')+'</select></td>';
    h+='<td><select data-wbk="mod:'+key+'" aria-label="Mod in '+esc(name.toLowerCase())+'">'+opts.map(function(o){ return o.group!=null?(o.group?'<optgroup label="'+esc(o.group)+'">':'</optgroup>'):'<option value="'+esc(o[0])+'"'+(o[0]===s.id?' selected':'')+(o[2]?' title="'+esc(o[2])+'"':'')+'>'+esc(o[1])+'</option>'; }).join('')+'</select>'
      +(x?'<div class="muted wb-why">'+esc(x.why)+(x.problem?' <b>Not counted: '+esc(x.problem)+'.</b>':'')+'</div>':(m&&!m.counts?'<div class="muted wb-why">'+esc(m.text)+' (not scored)</div>':''))
      +'<div class="wb-act"><button class="btn" type="button" data-wbk="rank-slot:'+key+'">What fits here?</button>'+(s.id?'<button class="btn" type="button" data-wbk="clear:'+key+'" aria-label="Empty '+esc(name.toLowerCase())+'">Empty</button>':'')+'</div></td>';
    h+='<td>'+(m&&s.id!=="riven"?'<input type="number" data-wbk="rank:'+key+'" aria-label="Rank of the mod in '+esc(name.toLowerCase())+'" min="0" max="'+m.max_rank+'" step="1" value="'+s.rank+'"> <span class="muted">/ '+m.max_rank+'</span>':'')+'</td>';
    h+='<td class="num">'+(x&&x.drain!=null?(x.drain<0?'+'+(-x.drain):x.drain)+(x.match&&x.drain!==x.listed?'<div class="muted">'+esc(x.match)+'</div>':''):(key==="aura"&&e&&e.capacity&&e.capacity.aura?'+'+e.capacity.aura+(x&&x.match?'<div class="muted">'+esc(x.match)+'</div>':''):''))+'</td>';
    h+='</tr>';
  });
  h+='</tbody></table>';
  return h;
}
function wbFrameExtras(spec, cat){
  var inv=!!DATA.meta.inventory, h='';
  h+='<fieldset class="wb-fs"><legend>Abilities I cast</legend>'+cat.abilities.map(function(a){ var on=spec.abilities.indexOf(a.key)>=0; var u=[]; if(a.strength) u.push("Strength"); if(a.duration) u.push("Duration"); if(a.range) u.push("Range"); if(a.channeled) u.push("channeled");
    return '<label><input type="checkbox" data-wbk="ab:'+a.key+'"'+(on?' checked':'')+'> '+esc(a.name)+' <span class="muted">('+esc(u.join(", ")||"no scaling")+')</span></label>'; }).join('')+'</fieldset>';
  var arcs=cat.arcanes.filter(function(a){ return !WB.ownedOnly||!inv||a.owned!=null||spec.arcanes.some(function(x){return x.id===a.id}); });
  h+='<fieldset class="wb-fs"><legend>Arcanes</legend>';
  [0,1].forEach(function(i){ var cur=spec.arcanes[i]||{id:"",rank:0}, a=cat.arcanes.filter(function(x){return x.id===cur.id})[0];
    h+=wbSel("arc:"+i,"Arcane "+(i+1),[["","Empty"]].concat(arcs.map(function(x){return [x.id, wbName(x)+(x.scored?' (scored)':' (not scored)')+(inv?(x.owned==null?' · not owned':''):''), x.text]})),cur.id);
    if(a) h+='<label>Rank <input type="number" data-wbk="arcrank:'+i+'" min="0" max="'+a.max_rank+'" value="'+cur.rank+'"></label>';
  });
  h+='<p class="muted">Scored: Molt Augmented, Arcane Blessing (full stacks), Arcane Bellicose and Arcane Intention. The rest trigger on something, so they show their text and count for nothing.</p></fieldset>';
  h+='<fieldset class="wb-fs"><legend>Archon Shards</legend>';
  spec.shards.forEach(function(s,i){ h+=wbSel("shard:"+i,"Shard "+(i+1),WB_SHARD,s); });
  h+='<label><input type="checkbox" data-wbk="tau"'+(spec.tauforged?' checked':'')+'> Tauforged (x1.5)</label></fieldset>';
  h+='<fieldset class="wb-fs"><legend>Capacity</legend><label><input type="checkbox" data-wbk="reactor"'+(spec.reactor?' checked':'')+'> Orokin Reactor installed (60 capacity, 30 without)</label></fieldset>';
  return h;
}
var WB_TARGETS=[["","Any enemy"],["Grineer","Grineer"],["Corpus","Corpus"],["Infested","Infested"],["Orokin","Corrupted (Orokin)"],["Murmur","The Murmur"],["Sentient","Sentient"],["Scaldra","Scaldra"],["Techrot","Techrot"],["Fornax Drowners","Fornax Drowners (Tau)"],["Sump Dazannah","Sump Dazannah (Tau)"]];
function wbWeaponExtras(spec, cat){
  var inv=!!DATA.meta.inventory, c=spec.context, h='';
  h+='<fieldset class="wb-fs"><legend>Judged against</legend>';
  h+=wbSel("ctx:target","Enemy",WB_TARGETS,c.target);
  h+=wbSel("ctx:level","Level",[["","From the goal"],["none","No armor (damage test)"],["normal","Normal missions (35)"],["sp","Steel Path (135)"]],c.level);
  h+=wbSel("ctx:aim","Aim",[["body","Body shots"],["head","Headshots"]],c.aim);
  if(cat.melee) h+=wbSel("ctx:combo","Combo",[["1","No combo (1x)"],["6","6x"],["12","12x"]],String(c.combo));
  if(cat.can_heavy) h+=wbSel("ctx:attack","Attack",[["normal","Normal hits"],["heavy","Heavy attack"]],c.attack);
  h+=wbSel("ctx:xstatus","Status types from other sources",["0","1","2","3","4","5"].map(function(n){return [n,n]}),String(c.xstatus));
  h+='<label><input type="checkbox" data-wbk="ctx:stripped"'+(c.stripped?' checked':'')+'> Armor already stripped</label>';
  h+='<label><input type="checkbox" data-wbk="ctx:stacks"'+(c.stacks?' checked':'')+'> On-kill stacks at their maximum</label></fieldset>';
  var arcs=cat.arcanes.filter(function(a){ return !WB.ownedOnly||!inv||a.owned!=null||a.name===spec.arcane; });
  h+='<fieldset class="wb-fs"><legend>Arcane, Riven, Incarnon</legend>';
  h+=wbSel("warc","Arcane",[["","Empty"]].concat(arcs.map(function(a){return [a.name, wbName(a)+(a.scored?' (scored)':' (not scored)'), a.text]})),spec.arcane);
  h+='<label class="wb-wide">Your Riven, one stat per line as the maxed mod shows them (put "Riven Mod" in a slot) <textarea rows="3" data-wbk="riven" placeholder="+152.3% Critical Chance&#10;+120% Toxin">'+esc(spec.riven.text)+'</textarea></label>';
  h+='<label>Riven drain <input type="number" data-wbk="rdrain" min="8" max="26" value="'+spec.riven.drain+'"></label>';
  if(cat.incarnon){ var o=cat.incarnon, modes=[];
    if(o.genesis) modes.push(["off","Not installed"]); modes.push(["normal","Evolutions, normal attack"]); if(o.can_form) modes.push(["form","Incarnon form"]);
    h+=wbSel("inc","Incarnon",[["","Default"]].concat(modes),spec.incarnon.mode);
    o.tiers.forEach(function(t){ h+=wbSel("perk:"+t.tier,"Evolution "+["","I","II","III","IV","V"][t.tier],[["","Best one that can be scored"]].concat(t.options.map(function(p){return [p.name, p.name+(p.counted?'':' (not counted)'), p.text]})),spec.incarnon.perks[t.tier]||""); });
  }
  h+='</fieldset><fieldset class="wb-fs"><legend>Capacity</legend><label><input type="checkbox" data-wbk="catalyst"'+(spec.catalyst?' checked':'')+'> Orokin Catalyst installed (60 capacity, 30 without)</label>';
  if(cat.melee) h+=wbSel("stance","Stance",[["match","In a matching slot (+10)"],["plain","In another slot (+5)"],["none","No stance"]],spec.stance);
  h+='</fieldset>';
  return h;
}
// a row of the numbers table: unmodded, this build, change from the last edit
// lowerBetter: true when less is better, "neutral" for numbers that are neither (capacity)
function wbRow(label, base, now, prev, fmt, lowerBetter){
  var d='';
  if(prev!=null&&now!=null&&isFinite(now)&&isFinite(prev)&&Math.abs(now-prev)>1e-9){ var up=now>prev, good=lowerBetter?!up:up, word=lowerBetter==="neutral"?'':(good?' (better)':' (worse)');
    d='<span class="'+(word?(good?'wb-up':'wb-down'):'')+'">'+(up?'+':'-')+fmt(Math.abs(now-prev)).replace(/^\+/,'')+word+'</span>'; }
  return '<tr><th scope="row">'+esc(label)+'</th><td class="num">'+(base==null?'':fmt(base))+'</td><td class="num"><b>'+fmt(now)+'</b></td><td class="num">'+d+'</td></tr>';
}
function wbStatsHtml(kind, e, prev){
  if(!e) return '<p class="muted">Working out the numbers…</p>';
  if(e.error) return '<p class="muted">'+esc(e.error)+'</p>';
  var g=wbGoal(e.goal), h='', p=prev&&!prev.error&&prev.item===e.item?prev:null;
  h+='<table class="wb-table"><caption>'+esc(e.item)+' for '+esc(g.label.toLowerCase())+'</caption><thead><tr><th scope="col">Stat</th><th scope="col" class="num">Unmodded</th><th scope="col" class="num">This build</th><th scope="col" class="num">Last change</th></tr></thead><tbody>';
  if(kind==="frame"){
    var s=e.stats, b=e.base, ps=p&&p.stats||{};
    h+=wbRow("Goal score (points)",0,e.score,p&&p.score,function(v){return (Math.round(v*10)/10).toLocaleString()});
    [["Strength","strength"],["Duration","duration"],["Range","range"],["Efficiency","efficiency"]].forEach(function(r){ h+=wbRow(r[0],b[r[1]],s[r[1]],ps[r[1]],wbPct); });
    h+=wbRow("Energy cost of abilities",b.energy_cost,s.energy_cost,ps.energy_cost,wbPct,true);
    [["Health","health"],["Shields","shields"],["Armor","armor"],["Effective health","effective_health"],["Energy","energy"]].forEach(function(r){ h+=wbRow(r[0],b[r[1]],s[r[1]],ps[r[1]],wbNum); });
    h+=wbRow("Damage reduction from armor",b.damage_reduction,s.damage_reduction,ps.damage_reduction,wbPct);
  } else {
    var w=e.stats, u=e.unmodded, pw=p&&p.stats||{}, heavy=w.heavy;
    if(w.time_to_kill) h+=wbRow(heavy?"Heavy attacks to kill":"Time to kill (s)",u.time_to_kill,w.time_to_kill,pw.time_to_kill,wbNum,true);
    h+=wbRow(heavy?"One heavy attack to health":"Damage per second to health",u.total_dps,w.total_dps,pw.total_dps,wbNum);
    h+=wbRow("Direct hits",u.direct_dps,w.direct_dps,pw.direct_dps,wbNum);
    h+=wbRow("Status damage over time",u.status_dps,w.status_dps,pw.status_dps,wbNum);
    h+=wbRow(e.slot==="MELEE"?"Per hit, before armor":"Per shot, before armor",u.per_shot,w.per_shot,pw.per_shot,wbNum);
    h+=wbRow("Crit chance",u.crit_chance,w.crit_chance,pw.crit_chance,wbPct);
    h+=wbRow("Crit multiplier",u.crit_multiplier,w.crit_multiplier,pw.crit_multiplier,wbNum);
    h+=wbRow("Status chance",u.status_chance,w.status_chance,pw.status_chance,wbPct);
    if(e.slot!=="MELEE") h+=wbRow("Multishot",u.multishot,w.multishot,pw.multishot,wbNum);
    h+=wbRow(e.slot==="MELEE"?"Attack speed":"Fire rate",u.fire_rate,w.fire_rate,pw.fire_rate,wbNum);
  }
  var c=e.capacity, pc=p&&p.capacity;
  h+=wbRow("Capacity left",null,c.left,pc&&pc.left,function(v){return String(v)},"neutral");
  h+='</tbody></table>';
  h+='<p class="muted">Capacity: '+c.used+' used of '+c.total+' ('+c.base+(c.aura?' + '+c.aura+' from the aura':'')+(c.stance?' + '+c.stance+' from the stance':'')+').</p>';
  if(kind==="frame"){
    var parts=Object.keys(e.terms).filter(function(k){ return Math.abs(e.terms[k])>=0.05; }).map(function(k){ return esc(k.charAt(0).toUpperCase()+k.slice(1))+' '+(e.terms[k]>=0?'+':'')+(Math.round(e.terms[k]*10)/10)+' (weight '+(Math.round(e.weights[k]*100)/100)+')'; });
    h+='<p><b>Where the points come from:</b> '+(parts.join(' · ')||'nothing yet')+'</p>';
    if(e.arcanes&&e.arcanes.length) h+='<p class="muted">Arcanes: '+e.arcanes.map(function(a){ var x=a.effect||{}, bits=[]; if(x.strength) bits.push('+'+Math.round(x.strength*100)+'% Strength'); if(x.health_flat) bits.push('+'+wbNum(x.health_flat)+' health'); return esc(a.name)+' rank '+a.rank+(bits.length?' ('+esc(bits.join(', '))+')':a.scored?'':' (not scored)'); }).join(' · ')+'</p>';
    if(e.uses) h+='<p class="muted">Scaled for: '+esc(e.uses.join(', '))+'.</p>';
  } else {
    if(e.elements&&e.elements.length) h+='<p class="muted">Damage per hit by type: '+e.elements.map(function(x){return esc(x[0])+' '+wbNum(x[1])}).join(' · ')+'</p>';
    if(e.reorder) h+='<p class="wb-tip"><b>Tip:</b> '+esc(e.reorder.text)+'</p>';
    if(e.arcane) h+='<p class="muted">Arcane: '+esc(e.arcane.name)+(e.arcane.counted?'':' (shown, not counted)')+'</p>';
  }
  if(e.issues&&e.issues.length) h+='<div class="wb-issues" role="note"><b>Check:</b><ul>'+e.issues.map(function(x){return '<li>'+esc(x)+'</li>'}).join('')+'</ul></div>';
  if(e.capacity.forma&&e.capacity.forma.length) h+='<button class="btn" type="button" data-wbk="forma">Polarize those slots</button>';
  h+='<ul class="muted buildnotes">'+(e.notes||[]).filter(function(x){return x}).map(function(x){return '<li>'+esc(x)+'</li>'}).join('')+'</ul>';
  return h;
}
function wbRankHtml(){
  var r=WB.rank; if(!r||r.part!==WB.part) return '';
  var res=r.res, h='<section class="wb-box" aria-labelledby="wb-rank-h"><h3 id="wb-rank-h" tabindex="-1">What fits '+esc(r.slot==="aura"?"the aura slot":r.slot==="exilus"?"the Exilus slot":"slot "+r.slot)+'</h3>';
  if(!res) return h+'<p class="muted" role="status">Trying every mod in this slot…</p></section>';
  if(res.error) return h+'<p class="muted">'+esc(res.error)+'</p></section>';
  var pctUnit=res.unit==="percent", fmt=function(v){ return pctUnit?(v>=0?'+':'')+(Math.round(v*1000)/10)+'%':(v>=0?'+':'')+(Math.round(v*10)/10); };
  h+='<p>'+esc(res.headline)+'</p>';
  h+='<p class="muted">Each mod is tried in this slot with the rest of the build as it is, at '+(WB.ownedOnly&&DATA.meta.inventory?'the rank you have':'its top rank')+'. '+(pctUnit?'Change in damage against the goal\'s enemy.':'Change in goal points against an empty slot.')+'</p>';
  h+='<table class="wb-table wb-rank"><thead><tr><th scope="col">#</th><th scope="col">Mod</th><th scope="col" class="num">Change</th><th scope="col">Fits?</th><th scope="col">Why</th><th scope="col"><span class="sr">Use</span></th></tr></thead><tbody>';
  res.rows.forEach(function(x,i){
    h+='<tr'+(x.current?' class="wb-cur"':'')+'><td>'+(i+1)+'</td><td><b>'+esc(x.name)+'</b>'+(x.current?' <span class="pill p-owned">in this slot</span>':'')+'<div class="muted">rank '+x.rank+(DATA.meta.inventory?(x.owned==null?' · not owned':' · yours'):'')+'</div></td>'
      +'<td class="num"><b>'+fmt(x.points)+'</b></td><td>'+(x.fits?'Yes':'No, '+(-x.capacity_left)+' over')+'</td><td class="muted">'+esc(x.effect)+'. '+esc(x.why)+'</td>'
      +'<td>'+(x.current?'':'<button class="btn" type="button" data-wbk="use:'+i+'">Use</button>')+'</td></tr>';
  });
  h+='</tbody></table>';
  if(res.more) h+='<p class="muted">'+res.more+' more that help less.</p>';
  if(res.unscored&&res.unscored.length) h+='<details><summary>'+res.unscored.length+' mods that fit here but the model can\'t score</summary><ul class="muted">'+res.unscored.map(function(u){return '<li><b>'+esc(u.name)+'</b>'+(u.augment?' ('+esc(u.augment)+' augment)':'')+': '+esc(u.text)+'</li>'}).join('')+'</ul></details>';
  h+='<div class="wb-actions"><button class="btn" type="button" data-wbk="closerank">Close</button></div></section>';
  return h;
}
function wbCompareHtml(){
  var saved=WB.meta.builds||[], h='<section class="wb-box" aria-labelledby="wb-cmp-h"><h3 id="wb-cmp-h" tabindex="-1">Compare saved builds</h3>';
  if(!saved.length) return h+'<p class="muted">Save two or three builds, then compare them side by side here.</p></section>';
  h+='<fieldset class="wb-fs"><legend>Pick up to three</legend>'+saved.map(function(s){ return '<label><input type="checkbox" data-wbk="cmp:'+esc(s.id)+'"'+(WB.cmpIds[s.id]?' checked':'')+'> '+esc(s.name)+'</label>'; }).join('')+'</fieldset>';
  h+=wbSel("cmpgoal","Judge them by",[["","Each build's own goal"]].concat(WB.meta.goals.map(function(x){return [x.key,x.label]})),WB.cmpGoal);
  h+='<div class="wb-actions"><button class="btn" type="button" data-wbk="compare">Compare</button></div>';
  var c=WB.cmp; if(!c) return h+'</section>';
  if(c.error) return h+'<p class="muted">'+esc(c.error)+'</p></section>';
  if(c.pending) return h+'<p class="muted" role="status">Working them out…</p></section>';
  WB_PARTS.forEach(function(pp){
    var part=pp[0], cols=c.builds.filter(function(b){return b.parts[part]});
    if(!cols.length) return;
    var kind=WB_KIND[part], mixed=cols.some(function(b){return b.goal!==cols[0].goal});
    var rows=kind==="frame"?[["Goal score (points)",function(e){return e.score},1,function(v){return (Math.round(v*10)/10).toLocaleString()}],["Strength",function(e){return e.stats.strength},1,wbPct],["Duration",function(e){return e.stats.duration},1,wbPct],["Range",function(e){return e.stats.range},1,wbPct],["Efficiency",function(e){return e.stats.efficiency},1,wbPct],["Effective health",function(e){return e.stats.effective_health},1,wbNum],["Energy",function(e){return e.stats.energy},1,wbNum],["Capacity left",function(e){return e.capacity.left},1,String]]
      :[["Time to kill (s)",function(e){return e.stats.time_to_kill||null},-1,wbNum],["Damage per second to health",function(e){return e.stats.total_dps},1,wbNum],["Crit chance",function(e){return e.stats.crit_chance},1,wbPct],["Status chance",function(e){return e.stats.status_chance},1,wbPct],["Capacity left",function(e){return e.capacity.left},1,String]];
    h+='<table class="wb-table"><caption>'+esc(pp[1])+'</caption><thead><tr><th scope="col">Stat</th>'+cols.map(function(b){ var e=b.parts[part]; return '<th scope="col" class="num">'+esc(b.name)+'<div class="muted">'+esc(e.item||'')+' · '+esc(wbGoal(b.goal).label)+'</div></th>'; }).join('')+'</tr></thead><tbody>';
    rows.forEach(function(r){
      var vals=cols.map(function(b){ var e=b.parts[part]; return e&&!e.error?r[1](e):null; });
      var ok=vals.filter(function(v){return v!=null&&isFinite(v)}), best=ok.length>1?(r[2]>0?Math.max.apply(null,ok):Math.min.apply(null,ok)):null;
      if(ok.length>1&&Math.max.apply(null,ok)===Math.min.apply(null,ok)) best=null;  // a tie: nothing to point at
      if(r[0]==="Goal score (points)"&&mixed) best=null;  // points from different goals aren't on one scale
      h+='<tr><th scope="row">'+esc(r[0])+'</th>'+vals.map(function(v,i){ var e=cols[i].parts[part]; if(e&&e.error) return '<td class="muted">'+esc(e.error)+'</td>'; return '<td class="num">'+(v===best?'<b>'+esc(r[3](v))+' (best)</b>':esc(v==null?'-':r[3](v)))+'</td>'; }).join('')+'</tr>';
    });
    h+='</tbody></table>';
    if(kind==="frame"&&cols.some(function(b){return b.goal!==cols[0].goal})) h+='<p class="muted">These builds are judged by different goals, so their points aren\'t on one scale. Pick one goal above to compare points.</p>';
  });
  return h+'</section>';
}

// ---- actions ------------------------------------------------------------------------------
function wbSlotRef(spec, key){ return key==="aura"?spec.aura:key==="exilus"?spec.exilus:spec.slots[+key-1]; }
function wbSetBuild(b, msg){
  var old=WB.build; WB.build=JSON.parse(JSON.stringify(b)); WB.ev={}; WB.prev={}; WB.rank=null;
  WB.part=WB.build.parts.frame?"frame":(Object.keys(WB.build.parts)[0]||"frame");
  wbSaveDraft(); wbEnsure(); renderAll();
  if(msg) toast(msg, 8000, {label:"Undo", run:function(){ wbSetBuild(old); }});
}
function wbRefreshMeta(builds){ if(WB.meta) WB.meta.builds=builds; }
function wbOptimize(keep){
  var part=WB.part, p=wbPart(); if(!p) return;
  WB.busy=keep?"Filling the empty slots…":"Working out the best build for this goal. This can take a few seconds…"; renderAll();
  var spec=p.spec, shard=spec.shards&&spec.shards.some(function(s){return s})?"":(spec.tauforged?"tauforged":"regular");
  api("/api/workbench/optimize", wbBody(part, {keep:keep, shard_kind:keep?"":shard})).then(function(r){
    WB.busy="";
    if(r.error){ toast(r.error, 8000); renderAll(); return; }
    var before=JSON.parse(JSON.stringify(p.spec));
    p.spec=r.spec; WB.prev[part]=WB.ev[part]; WB.ev[part]=r.eval; WB.rank=null; wbSaveDraft(); renderAll();
    toast((keep?"Filled the empty slots":"Suggested a build")+" for "+wbGoal(WB.build.goal).label.toLowerCase()+(r.forma?". Polarized "+r.forma+" slot"+(r.forma===1?"":"s")+" (Forma) to fit.":"."), 8000, {label:"Undo", run:function(){ p.spec=before; wbChanged(part); renderAll(); }});
  }).catch(function(){ WB.busy=""; unreachable(); renderAll(); });
}
function wbRank(key){
  var part=WB.part; if(!wbPart()) return;
  WB.rank={part:part, slot:key, res:null}; renderAll(); var hd=$("wb-rank-h"); if(hd) hd.focus();
  api("/api/workbench/rank", wbBody(part, {slot:key})).then(function(r){ if(!WB.rank||WB.rank.slot!==key) return; WB.rank.res=r; renderAll(); var hd2=$("wb-rank-h"); if(hd2&&document.activeElement===document.body) hd2.focus(); })
    .catch(function(){ WB.rank.res={error:"Could not reach OpenWarframe. Is the app still running?"}; renderAll(); });
}
function wbPost(route, body){ return api("/api/workbench/"+route,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}); }
function onWorkbench(e){
  if(VIEW!=="workbench") return;
  var t=e.target; if(!t.closest) return;
  var el=t.closest("[data-wbk]"); if(!el) return;
  var k=el.getAttribute("data-wbk"), b=WB.build, p=wbPart(), spec=p&&p.spec, cat=wbCat();
  var val=el.type==="checkbox"?el.checked:el.value;
  if(e.type==="input"){
    if(k==="name"){ b.name=val; wbSaveDraft(); }
    if(k==="riven"&&spec){ spec.riven.text=val; wbChanged(); }
    return;
  }
  if(e.type==="click"){
    if(el.tagName!=="BUTTON") return;
    var parts=k.split(":"), cmd=parts[0], arg=parts.slice(1).join(":");
    if(cmd==="part"){ WB.part=arg; WB.rank=null; renderAll(); return; }
    if(cmd==="rank-slot"){ wbRank(arg); return; }
    if(cmd==="clear"&&spec){ var s=wbSlotRef(spec,arg); s.id=""; s.rank=0; wbChanged(); renderAll(); return; }
    if(cmd==="use"&&WB.rank&&WB.rank.res&&spec){ var row=WB.rank.res.rows[+arg], s2=wbSlotRef(spec,WB.rank.slot); s2.id=row.id; s2.rank=row.rank; toast(row.name+" is in "+(WB.rank.slot==="aura"||WB.rank.slot==="exilus"?"the "+WB.rank.slot+" slot":"slot "+WB.rank.slot)+"."); WB.rank=null; wbChanged(); renderAll(); return; }
    if(cmd==="closerank"){ var back=WB.rank&&document.querySelector('[data-wbk="rank-slot:'+WB.rank.slot+'"]'); WB.rank=null; renderAll(); back=document.querySelector('[data-wbk="'+(back?back.getAttribute("data-wbk"):"")+'"]'); if(back) back.focus(); return; }
    if(cmd==="opt"){ wbOptimize(arg==="keep"); return; }
    if(cmd==="clearpart"&&p){ var before=JSON.parse(JSON.stringify(p.spec)), ab=spec.abilities; p.spec=wbEmpty(WB_KIND[WB.part]); if(ab) p.spec.abilities=ab; WB.rank=null; wbChanged(); renderAll(); toast("Cleared the slots.",8000,{label:"Undo",run:function(){ p.spec=before; wbChanged(); renderAll(); }}); return; }
    if(cmd==="removepart"){ delete b.parts[WB.part]; delete WB.ev[WB.part]; WB.rank=null; wbSaveDraft(); renderAll(); return; }
    if(cmd==="forma"&&WB.ev[WB.part]){ WB.ev[WB.part].capacity.forma.forEach(function(o){ wbSlotRef(spec,o.slot).pol=o.polarity; }); wbChanged(); renderAll(); return; }
    if(cmd==="new"){ wbSetBuild(wbNew(), "Started a new build."); return; }
    if(cmd==="save"){ wbPost("save",{build:b}).then(function(r){ if(r.error){ toast(r.error,8000); return; } b.id=r.build.id; wbRefreshMeta(r.builds); wbSaveDraft(); renderAll(); toast("Saved \""+r.build.name+"\" in your OpenWarframe folder."); }).catch(unreachable); return; }
    if(cmd==="dup"&&b.id){ wbPost("duplicate",{id:b.id}).then(function(r){ if(r.error){ toast(r.error,8000); return; } wbRefreshMeta(r.builds); wbSetBuild(r.build, "Opened the copy, \""+r.build.name+"\"."); }).catch(unreachable); return; }
    if(cmd==="del"&&b.id){ var gone=JSON.parse(JSON.stringify(b)); wbPost("delete",{id:b.id}).then(function(r){ wbRefreshMeta(r.builds); b.id=""; wbSaveDraft(); renderAll();
        toast("Deleted \""+gone.name+"\". It stays open here until you start another build.",10000,{label:"Undo",run:function(){ gone.id=""; wbPost("save",{build:gone}).then(function(r2){ wbRefreshMeta(r2.builds); b.id=r2.build.id; wbSaveDraft(); renderAll(); }); }}); }).catch(unreachable); return; }
    if(cmd==="export"){ wbPost("export",{build:b}).then(function(r){ if(r.error){ toast(r.error,8000); return; } WB.showExport=r.text; WB.showImport=false; renderAll(); var hd=$("wb-exp-h"); if(hd) hd.focus(); }).catch(unreachable); return; }
    if(cmd==="copy"){ var ta=document.querySelector('[data-wbk="exporttext"]'); if(navigator.clipboard) navigator.clipboard.writeText(WB.showExport).then(function(){ toast("Copied."); },function(){ ta.select(); toast("Select and copy the text."); }); else { ta.select(); toast("Press Ctrl+C to copy."); } return; }
    if(cmd==="closeexp"){ WB.showExport=""; renderAll(); return; }
    if(cmd==="import"){ WB.showImport=true; WB.showExport=""; renderAll(); var ti=document.querySelector('[data-wbk="importtext"]'); if(ti) ti.focus(); return; }
    if(cmd==="closeimp"){ WB.showImport=false; renderAll(); return; }
    if(cmd==="doimport"){ var tx=(document.querySelector('[data-wbk="importtext"]')||{}).value||""; wbPost("import",{text:tx}).then(function(r){ if(r.error){ toast(r.error,10000); return; } WB.showImport=false; wbSetBuild(r.build, "Imported \""+r.build.name+"\". Click Save build to keep it."); }).catch(unreachable); return; }
    if(cmd==="compare"){ var ids=Object.keys(WB.cmpIds).filter(function(i){return WB.cmpIds[i]}); if(ids.length<1){ toast("Tick the builds to compare."); return; }
      WB.cmp={pending:true}; renderAll(); wbPost("compare",{ids:ids, goal:WB.cmpGoal||null}).then(function(r){ WB.cmp=r; renderAll(); }).catch(function(){ WB.cmp={error:"Could not reach OpenWarframe. Is the app still running?"}; renderAll(); }); return; }
    return;
  }
  if(e.type!=="change") return;
  var pc=k.split(":"), what=pc[0], key=pc.slice(1).join(":");
  if(what==="goal"){ b.goal=val; WB.rank=null; wbSaveDraft(); Object.keys(b.parts).forEach(function(x){ wbEval(x); }); renderAll(); return; }
  if(what==="team"){ b.team=val; wbSaveDraft(); Object.keys(b.parts).forEach(function(x){ wbEval(x); }); renderAll(); return; }
  if(what==="owned"){ WB.ownedOnly=val; WB.rank=null; renderAll(); return; }
  if(what==="allitems"){ WB.allItems=val; renderAll(); return; }
  if(what==="load"){ if(!val) return; var sb=(WB.meta.builds||[]).filter(function(x){return x.id===val})[0]; if(sb) wbSetBuild(sb, "Opened \""+sb.name+"\"."); return; }
  if(what==="cmp"){ WB.cmpIds[key]=val; var n=Object.keys(WB.cmpIds).filter(function(i){return WB.cmpIds[i]}).length; if(n>3){ WB.cmpIds[key]=false; el.checked=false; toast("Up to three builds side by side."); } return; }
  if(what==="cmpgoal"){ WB.cmpGoal=val; return; }
  if(what==="item"){
    if(!val){ return; }
    var row=(DATA.items||[]).filter(function(r){return r.id===val})[0];
    b.parts[WB.part]={item:val, item_name:row?row.name:"", spec:wbEmpty(WB_KIND[WB.part])};
    delete WB.ev[WB.part]; delete WB.prev[WB.part]; delete WB.err[WB.part]; WB.rank=null; wbSaveDraft(); wbEnsure(); renderAll(); return;
  }
  if(!spec) return;
  if(what==="pol"){ wbSlotRef(spec,key).pol=val; wbChanged(); return; }
  if(what==="mod"){ var s3=wbSlotRef(spec,key), m=wbMod(cat,val);
    // a mod can sit in one slot only: moving it here empties the old slot
    [spec.aura,spec.exilus].concat(spec.slots).forEach(function(o){ if(o&&o!==s3&&val&&o.id===val){ o.id=""; o.rank=0; } });
    s3.id=val; s3.rank=m?(WB.ownedOnly&&m.owned!=null?m.owned:m.max_rank):0; if(val==="riven") s3.rank=8; wbChanged(); renderAll(); return; }
  if(what==="rank"){ var s4=wbSlotRef(spec,key), m2=wbMod(cat,s4.id); s4.rank=Math.max(0,Math.min(m2?m2.max_rank:30, parseInt(val,10)||0)); wbChanged(); return; }
  if(what==="ab"){ var kk=+key, i=spec.abilities.indexOf(kk); if(val&&i<0) spec.abilities.push(kk); if(!val&&i>=0) spec.abilities.splice(i,1);
    if(!spec.abilities.length){ spec.abilities.push(kk); el.checked=true; toast("Keep at least one ability you cast."); } wbChanged(); return; }
  if(what==="arc"){ var a=cat.arcanes.filter(function(x){return x.id===val})[0]; spec.arcanes[+key]={id:val, rank:a?(WB.ownedOnly&&a.owned!=null?a.owned:a.max_rank):0};
    var other=spec.arcanes[1-(+key)]; if(other&&val&&other.id===val){ other.id=""; other.rank=0; } wbChanged(); renderAll(); return; }
  if(what==="arcrank"){ spec.arcanes[+key].rank=Math.max(0,parseInt(val,10)||0); wbChanged(); return; }
  if(what==="shard"){ spec.shards[+key]=val; wbChanged(); return; }
  if(what==="tau"){ spec.tauforged=val; wbChanged(); return; }
  if(what==="reactor"){ spec.reactor=val; wbChanged(); return; }
  if(what==="catalyst"){ spec.catalyst=val; wbChanged(); return; }
  if(what==="stance"){ spec.stance=val; wbChanged(); return; }
  if(what==="warc"){ spec.arcane=val; wbChanged(); return; }
  if(what==="rdrain"){ spec.riven.drain=Math.max(8,Math.min(26,parseInt(val,10)||18)); wbChanged(); return; }
  if(what==="riven"){ spec.riven.text=val; wbChanged(); return; }
  if(what==="inc"){ spec.incarnon.mode=val; wbChanged(); return; }
  if(what==="perk"){ spec.incarnon.perks[key]=val; if(!val) delete spec.incarnon.perks[key]; wbChanged(); return; }
  if(what==="ctx"){ var c=spec.context; if(key==="combo"||key==="xstatus") c[key]=+val; else c[key]=val; wbChanged(); return; }
}
$("view").addEventListener("click", onWorkbench);
$("view").addEventListener("change", onWorkbench);
$("view").addEventListener("input", onWorkbench);
// from an item's details: open it in the workbench, as the part of the loadout it belongs to
function openWorkbench(id){
  var row=(DATA.items||[]).filter(function(r){return r.id===id})[0]; if(!row) return;
  var part={Warframe:"frame",Primary:"primary",Secondary:"secondary",Melee:"melee"}[row.category]; if(!part) return;
  if(!WB.build) WB.build=wbLoadDraft();
  var cur=WB.build.parts[part];
  if(!cur||cur.item!==id){ WB.build.parts[part]={item:id, item_name:row.name, spec:wbEmpty(WB_KIND[part])}; delete WB.ev[part]; delete WB.prev[part]; }
  WB.part=part; WB.rank=null; wbSaveDraft(); openView("workbench"); wbEnsure();
}
function onOpenWorkbench(e){ var t=e.target; if(!t.closest) return; var b=t.closest("[data-wbopen]"); if(b&&e.type==="click"){ e.stopPropagation(); openWorkbench(b.getAttribute("data-wbopen")); } }
$("view").addEventListener("click", onOpenWorkbench, true);
