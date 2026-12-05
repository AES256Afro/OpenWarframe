// ===== reward helper ====================================================================
var REWARD_SAID=null;  // the last pick said out loud: time|name
function rewardPoll(on){
  if(on && !REWARD_POLL){ REWARD_POLL=setInterval(function(){ api("/api/reward").then(function(d){ if(d.error&&!d.state) return; var changed=JSON.stringify(d)!==JSON.stringify(REWARD); REWARD=d; if(changed&&VIEW==="rewards") renderAll(); }).catch(function(){}); }, 1500); }
  if(!on && REWARD_POLL){ clearInterval(REWARD_POLL); REWARD_POLL=null; }
}
function rewardSlots(r){
  return '<ol style="margin:0;padding-left:1.3em;display:grid;gap:6px">'+r.ranked.map(function(x,i){
    var slot=r.slots[x.slot]||{};
    var conf=slot.score!=null?Math.round(slot.score*100)+'% match':'';
    return '<li><b>'+esc(x.name)+'</b> <span class="muted">· '+esc(x.why)+'</span><div class="muted" style="font-size:12px">Read as "'+esc(slot.raw||'')+'" '+(conf?'('+conf+')':'')+(slot["for"]?' · part of '+esc(slot["for"]):'')+'</div></li>';
  }).join('')+'</ol>';
}
function renderRewards(){
  if(!caps().game_here){
    $("view").innerHTML='<div class="empty"><p><b>The reward helper reads the game on this computer.</b></p><p>Your account plays on '+esc(caps().platform_label)+', so there is no game window or game log here to read. Everything else in OpenWarframe works from your public profile.</p></div>';
    return [];
  }
  rewardPoll(true);
  if(REWARD&&REWARD.error&&!REWARD.state){ $("view").innerHTML='<div class="empty">'+esc(REWARD.error)+'</div>'; return []; }
  if(!REWARD){ api("/api/reward").then(function(d){ REWARD=d; renderAll(); }).catch(unreachable); $("view").innerHTML='<div class="empty">Loading…</div>'; return []; }
  var d=REWARD, on=d.state==="watching"||d.state==="reading"||d.state==="starting";
  var h='<div class="focus">';
  h+='<div class="big"><h2 class="eyebrow" style="font:600 11px var(--mono);letter-spacing:.14em;color:var(--gold);margin:0">RELIC REWARD HELPER</h2>';
  h+='<div class="what">'+(on?'Watching for fissure reward screens':'Not watching')+'</div><div class="why">'+esc(d.message||'When the reward screen opens, the helper reads the four names off your screen and picks the best one for your account.')+'</div>';
  h+='<div class="acts"><button class="btn primary" type="button" id="rw-toggle">'+(on?'Stop watching':'Start watching')+'</button><button class="btn" type="button" id="rw-now">Read the screen now</button><button class="btn" type="button" id="rw-pop">Open pop-out window</button><button class="btn" type="button" id="rw-demo">Try with a sample screen</button></div>';
  if(d.ocr&&d.languages) h+='<div class="why"><label>Game language <select id="rw-lang">'+d.languages.map(function(l){return '<option value="'+esc(l[0])+'"'+(l[0]===(d.language||"en")?' selected':'')+'>'+esc(l[1])+'</option>'}).join('')+'</select></label> <span class="muted">The language your Warframe client shows. Reward names are read in it; other languages need that OCR language installed (Windows: Settings, Time and language, Language).</span></div>';
  var hk=d.hotkey||{}, keys=["Ctrl+Alt+F9","Ctrl+Shift+F9","Alt+F9","Ctrl+Alt+R","F9"];
  if(hk.supported){
    var cur=hk.key||"";
    h+='<div class="why"><label>Read-now key <select id="rw-key"><option value=""'+(cur?'':' selected')+'>Off</option>'+keys.map(function(k){return '<option'+(k===cur?' selected':'')+'>'+esc(k)+'</option>'}).join('')+'</select></label> <span class="muted">'+esc(hk.message||'')+' Works while the game has focus; the game never sees that key.</span></div>';
  } else if(d.ocr) h+='<div class="why muted">On this system there is no system-wide key; use <b>Read the screen now</b> (also in the pop-out window).</div>';
  if(!d.ocr) h+='<div class="why"><b>Text recognition is not available here.</b> The helper needs Windows 10 or 11 with an English OCR language pack, or macOS 10.15 or newer.</div>';
  h+='</div>';
  // a new pick is said out loud (the view itself is redrawn, so it can't be the live region)
  var said=d.last?(d.last.time+"|"+(d.last.pick?d.last.pick.name:"")):"";
  if(REWARD_SAID!==null&&said&&said!==REWARD_SAID&&d.last.pick) announce("Pick: "+d.last.pick.name+". "+(d.last.pick.why||""));
  REWARD_SAID=said;
  if(d.last){
    var r=d.last, p=r.pick;
    h+='<div class="big" style="border-color:var(--ok)"><h2 class="eyebrow" style="font:600 11px var(--mono);letter-spacing:.14em;color:var(--ok);margin:0">'+(r.source==="sample"?'SAMPLE SCREEN':'LAST REWARD SCREEN')+' · '+new Date(r.time).toLocaleTimeString()+' · '+r.players+' player'+(r.players===1?'':'s')+'</h2>';
    if(p) h+='<div class="what">Pick: '+esc(p.name)+'</div><div class="why">'+esc(p.why)+'</div>';
    h+=rewardSlots(r);
    if(r.sample_names) h+='<div class="why">Drawn names: '+esc(r.sample_names.join(", "))+'. If they match the list above, reading works on this PC.</div>';
    if(r.saved_to) h+='<div class="why">Screenshot saved for tuning: '+esc(r.saved_to)+'</div>';
    h+='</div>';
  }
  h+='<div class="row2"><div class="box"><h2>How it works</h2><ul style="margin:0;padding-left:1.1em;display:grid;gap:6px;font-size:13px">'+
     '<li>Start watching before you load into a fissure. The Next bar keeps working as usual.</li>'+
     '<li>Run Warframe in <b>borderless</b> or windowed mode. Exclusive fullscreen can make screenshots come back black.</li>'+
     '<li>The pick order: parts you need for something you have not mastered, then vaulted parts, then market price, then ducats.</li>'+
     '<li>The pop-out window stays on top of the game, so you can see the pick without alt-tabbing.</li>'+
     '<li>If a screen was missed, or the game log isn\'t found, press the read-now key (Windows) or click <b>Read the screen now</b> while the reward screen is up.</li>'+
     '<li>It only reads the game log and the screen, never game memory.</li>'+
     '<li><b>Still being tuned.</b> If it misreads names, turn on saving screens below and send a few of them along with a bug report.</li></ul>'+
     '<label class="tick opt" style="margin-top:10px"><input type="checkbox" id="rw-save"'+(d.save_recordings?' checked':'')+'><span class="t">Save each reward screen to help fix misreads<small>Keeps the newest 30 in your data folder (live/recordings). A saved screen shows your squadmates\' names, so look at it before you share it.</small></span><span></span></label></div>';
  h+='<div class="box"><h2>Recent screens <span class="muted">'+(d.history||[]).length+'</span></h2>'+((d.history||[]).length?(d.history||[]).map(function(r){return '<div class="goal"><b>'+esc(r.pick?r.pick.name:'(unreadable)')+'</b><span class="muted">'+new Date(r.time).toLocaleTimeString()+' · '+esc(r.source)+' · '+r.ranked.map(function(x){return esc(x.name)}).join(', ')+'</span></div>'}).join(''):'<p class="muted">Nothing yet.</p>')+'</div></div>';
  h+='</div>';
  $("view").innerHTML=h;
  $("rw-toggle").onclick=function(){ apiOk("/api/reward/watch",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({on:!on})}).then(function(x){ REWARD=x; PREFS.settings=PREFS.settings||{}; PREFS.settings.reward_watch=!on; renderAll(); toast(on?"Stopped watching.":"Watching. Load into a fissure and the pick appears here and in the pop-out."); }).catch(failed(on?"Could not stop watching.":"Could not start watching.")); };
  $("rw-save").onchange=function(){ var on=this.checked; apiOk("/api/reward/recordings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({on:on})}).then(function(x){ REWARD=x; PREFS.settings=PREFS.settings||{}; PREFS.settings.save_recordings=on; renderAll(); toast(on?"Reward screens will be saved (newest 30 kept).":"Reward screens will not be saved."); }).catch(function(e){ failed("Could not change that setting.")(e); renderAll(); }); };
  $("rw-now").onclick=function(){ apiOk("/api/reward/capture",{method:"POST"}).then(function(x){ REWARD=x; renderAll(); }).catch(failed("Could not read the screen.")); };
  var rl=$("rw-lang"); if(rl) rl.onchange=function(){ var lang=this.value; toast("Getting item names for "+this.options[this.selectedIndex].text+"…", 60000);
    api("/api/reward/language",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({lang:lang})}).then(function(x){ if(x._failed){ toast(x.error,9000); renderAll(); return; } REWARD=x; renderAll(); toast(x.error||"Reward names are now read in "+lang+".", x.error?9000:4000); }).catch(unreachable); };
  var rk=$("rw-key"); if(rk) rk.onchange=function(){ apiOk("/api/reward/hotkey",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({key:this.value})}).then(function(x){ REWARD=x; renderAll(); toast((x.hotkey||{}).message||"Saved."); }).catch(function(e){ failed("Could not set that key.")(e); renderAll(); }); };
  $("rw-pop").onclick=function(){ apiOk("/api/reward/popout",{method:"POST"}).then(function(){ toast("Pop-out window opening. It stays on top of the game."); }).catch(failed("Could not open the pop-out window.")); };
  $("rw-demo").onclick=function(){ toast("Drawing a sample reward screen and reading it…",20000); api("/api/reward/demo",{method:"POST"}).then(function(x){ if(x.error){ toast(x.error,8000); return; } return api("/api/reward").then(function(dd){ REWARD=dd; renderAll(); toast("Sample read. Compare the names."); }); }).catch(unreachable); };
  return [];
}

