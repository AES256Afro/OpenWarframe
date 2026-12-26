// ===== Ask: questions about your account, answered by a local or cloud model ===============
// The server looks for a loaded model (LM Studio, Ollama, llama.cpp) only while this view is
// open. The view is built once and then patched, so typing and reading are never interrupted by
// the page redrawing; the conversation lives in ASK and is gone when the app closes.
// A cloud model answers only when the player picked it in the list: PREFS.settings.ask_model.
var ASK={status:null, cloud:null, looking:false, at:0, log:[], busy:null, draft:""};
var ASK_STARTERS=["What should I do next?","What should I farm tonight?","Which items can I finish soonest?","What is the quickest mastery I can get?","Is anything at Baro worth buying for me?"];
var ASK_COMFORT=8192;  // tokens; below this most of the account does not fit

function askLook(){
  if(ASK.looking) return;
  ASK.looking=true;
  api("/api/ask").then(function(d){ ASK.status=d; }, function(){ ASK.status={error:"Could not reach OpenWarframe. Is the app still running?", models:[], servers:[]}; })
    .then(function(){ ASK.looking=false; ASK.at=Date.now(); if(VIEW==="ask") askPaintStatus(); });
}
// often while waiting for a model to be loaded, seldom once there is one
setInterval(function(){
  if(!DATA||VIEW!=="ask"||document.hidden||ASK.busy) return;
  if(Date.now()-ASK.at>(((ASK.status||{}).models||[]).length?20000:4000)) askLook();
}, 1000);
function askCloudLook(){
  return api("/api/ask/cloud").then(function(d){ ASK.cloud=d; }, function(){ ASK.cloud={error:"Could not reach OpenWarframe. Is the app still running?"}; })
    .then(function(){ if(VIEW==="ask"){ askPaintCloud(); askPaintStatus(); } });
}
function askProviders(){ return (ASK.cloud||{}).providers||[]; }
function askLocal(){ return (ASK.status||{}).models||[]; }
function askWant(){ return String((PREFS.settings||{}).ask_model||""); }
function askWaiting(){ return !ASK.cloud&&askWant().indexOf("cloud|")===0; }  // chosen, but its list is still on the way
// the chosen model, else the first one on this computer; never a cloud model nobody chose
function askModel(){
  var want=askWant(), found=askLocal().find(function(m){return m.id===want});
  askProviders().forEach(function(p){ p.models.forEach(function(m){ if(m.id===want) found=Object.assign({cloud:p}, m); }); });
  return found||(askWaiting()?null:askLocal()[0])||null;
}
function askChoose(id){ PREFS.settings=PREFS.settings||{}; PREFS.settings.ask_model=id; savePrefs(); askPaintStatus(); }

// -- the model box -------------------------------------------------------------------------
function askLink(url, text){ return '<a href="'+url+'" target="_blank" rel="noopener">'+esc(text)+'</a>'; }
function askSetup(s){
  var up=(s.servers||[])[0], h='';
  if(s.error) return '<h2>No model yet</h2><p>'+esc(s.error)+'</p>';
  if(up&&up.needs_key) h='<h2>'+esc(up.label)+' asks for an API key</h2><p>OpenWarframe can\'t send one yet. '
    +(up.id==="lmstudio"?'In LM Studio, open the Developer tab, then Server Settings, and turn off Require Authentication ('+askLink("https://lmstudio.ai/docs/developer/core/authentication","what that setting does")+').':'Start '+esc(up.label)+' without an API key to use it here.')+'</p>';
  else if(up) h='<h2>'+esc(up.label)+' is running, but no chat model is loaded</h2><p>'
    +(up.id==="lmstudio"?'In LM Studio, open the Chat tab, click the model loader at the top and pick a model. No model in the list? Download one in the Discover tab first.'
      :up.id==="ollama"?'In a terminal, run <kbd>ollama run</kbd> with a model name, for example one from '+askLink("https://ollama.com/library","Ollama\'s model list")+'.'
      :'Start llama-server with a model file.')+' Set its context length to 8,192 or more if you can.</p>';
  else h='<h2>No model is running on this computer</h2><p>This view answers questions about your account with a language model. It can run on your own computer, which is free and keeps your questions there. You need one of these programs, with a model loaded:</p>'
    +'<ul class="tau-list"><li><b>LM Studio</b> is the easiest: '+askLink("https://lmstudio.ai/download","download it")+', get a model in its Discover tab, load it in the Chat tab, then open the Developer tab and turn on Start server.</li>'
    +'<li><b>Ollama</b>: '+askLink("https://ollama.com/download","download it")+', pick a model from '+askLink("https://ollama.com/library","its list")+' and start it with <kbd>ollama run</kbd> and the model\'s name.</li>'
    +'<li><b>llama.cpp</b>: '+askLink("https://github.com/ggml-org/llama.cpp/releases","download it")+' and start llama-server with a model file, on its usual port (9931, or 8080 in older versions).</li></ul>';
  return h+'<p class="muted">This page keeps looking and notices by itself when a model is ready.</p>'
    +(askProviders().some(function(p){return p.models.length})?'':'<p>You can also use a cloud model such as Claude, GPT or Gemini with your own API key: open <b>Cloud models</b> below.</p>');
}
function askPick(m){
  var local=askLocal(), groups=askProviders().filter(function(p){return p.models.length});
  if(!groups.length&&local.length<2) return '';
  var opts=function(ms, more){ return ms.map(function(x){ return '<option value="'+esc(x.id)+'"'+(m&&x.id===m.id?' selected':'')+'>'+esc(x.title+more(x))+'</option>'; }).join(''); };
  return '<p><label>Model <select id="ask-model">'+(m?'':'<option value="" selected>Choose a model…</option>')
    +(local.length?'<optgroup label="On this computer">'+opts(local, function(x){return " ("+x.server+")"})+'</optgroup>':'')
    +groups.map(function(p){ return '<optgroup label="'+esc(p.label)+' (cloud)">'+opts(p.models, function(x){return x.price?" ("+x.price+")":""})+'</optgroup>'; }).join('')
    +'</select></label></p>';
}
// why the chosen cloud model is not the one in use
function askMissing(m){
  var want=askWant(); if(want.indexOf("cloud|")!==0||(m&&m.id===want)) return '';
  var p=askProviders().find(function(x){return want.indexOf("cloud|"+x.id+"|")===0});
  return '<p class="fielderr">'+esc((p&&p.error)||(ASK.cloud||{}).error||"The cloud model you chose is not available. Choose another one, or save its API key again under Cloud models.")+'</p>';
}
function askStatusHtml(){
  var s=ASK.status, m=askModel();
  if(!m&&(!s||askWaiting())) return '<h2>Looking for a model…</h2>';
  if(!m) return askMissing(m)+askPick(m)+askSetup(s);
  var h='<h2>'+esc(m.title)+' <span class="muted">'+esc(m.server)+(m.cloud?' · cloud':m.context?' · room for '+m.context.toLocaleString()+' tokens':'')+'</span></h2>'+askMissing(m)+askPick(m)
    +'<p class="muted">The app works out the facts and the model explains them.'+(m.lookups?' When they are not enough, it can look up more in the app\'s own data: an item, a list of your items, or what a place drops.':'')+' It can still get things wrong, so each answer shows everything it was told.</p>';
  if(m.cloud){
    var c=m.cloud;
    return h+'<p>When you ask, your question, the earlier messages in this conversation, the facts shown under the answer and the results of its lookups go to '+esc(c.label)+' over the internet. Your player name and account ID are not sent. '+esc(c.note)+'</p>'
      +'<p class="muted">Each answer counts toward your '+esc(c.label)+' account: '+askLink(c.links.prices,"prices")+', '+askLink(c.links.usage,"your usage")+', '+askLink(c.links.data,c.id==="openrouter"?"your privacy settings":"what "+c.label+" does with your data")+'.'+(m.lookups?' An answer with lookups costs more, because everything is sent again with the results.':'')+'</p>';
  }
  h+='<p class="muted">Your question and those facts go only to '+esc(m.server)+' on this computer.'+(m.id.indexOf("lmstudio|")===0?' If you use LM Link, LM Studio may run the model on another of your linked devices.':'')+'</p>';
  if(m.context&&m.context<ASK_COMFORT) h+='<p class="muted">It was loaded with little room, so it sees only part of your account. For fuller answers, load it again with a context length of '+(m.tools?'12,000 or more, which also lets it look things up in the app\'s data':'8,192 or more')+'.</p>';
  else if(m.tools&&!m.lookups) h+='<p class="muted">Load it with a context length of 12,000 or more, and it can also look things up in the app\'s data while it answers.</p>';
  if(GAME_RUNNING) h+='<p class="muted">Warframe is running. A model on the same graphics card can slow the game while it answers; a smaller model helps.</p>';
  return h;
}
function askPaintStatus(){
  var box=$("ask-status"); if(!box) return;
  var h=askStatusHtml();
  if(box._html!==h){  // redraw only on a change, so the model list doesn't close under the pointer
    box._html=h;
    keepFocus(function(){ box.innerHTML=h; });
    var sel=$("ask-model"); if(sel) sel.onchange=function(){ if(sel.value) askChoose(sel.value); };
  }
  askPaintButtons();
}

// -- cloud models and their keys -----------------------------------------------------------
// A key goes from the box to the server once and is never sent back to this page.
var ASK_KEYFORM='<form id="ask-keyform" hidden><p><label>Service <select id="ask-prov"></select></label></p><p id="ask-prov-help"></p>'
  +'<label for="ask-key">API key</label><input type="password" id="ask-key" autocomplete="off" spellcheck="false" maxlength="600" aria-describedby="ask-key-err ask-key-where"><p class="fielderr" id="ask-key-err" role="alert"></p>'
  +'<div class="ask-acts"><button class="btn" type="submit" id="ask-key-go">Check and save key</button><span class="muted" id="ask-key-where"></span></div></form>';
function askKeysHtml(c){
  if(c.providers&&!c.place) return '<p>OpenWarframe keeps API keys only in Windows Credential Manager or the macOS Keychain. This system has neither, so cloud models are not available here.</p>';
  var h='<p>Optional. A cloud model needs no graphics card, but the company that runs it gets your question with facts about your account, and charges you for each answer. Your questions go there only while you have a cloud model selected.</p>';
  if(c.error) h+='<p class="fielderr">'+esc(c.error)+'</p>';
  return h+askProviders().filter(function(p){return p.has_key}).map(function(p){
    return '<p class="ask-acts"><b>'+esc(p.label)+'</b> <span>key saved'+(p.error?'':', '+p.models.length+(p.models.length===1?' model':' models'))+'</span> <button class="btn" type="button" data-askrm="'+esc(p.id)+'" aria-label="Remove the '+esc(p.label)+' key">Remove key</button></p>'+(p.error?'<p class="fielderr">'+esc(p.error)+'</p>':'');
  }).join('');
}
function askPaintCloud(){
  var box=$("ask-keys"), c=ASK.cloud; if(!box||!c) return;
  var h=askKeysHtml(c), form=$("ask-keyform"), prov=$("ask-prov");
  if(box._html!==h){
    box._html=h; box.innerHTML=h;
    box.querySelectorAll("[data-askrm]").forEach(function(b){ b.onclick=function(){ askRemoveKey(b); }; });
  }
  form.hidden=!c.place||!askProviders().length;
  if(form.hidden||prov.options.length) return;
  prov.innerHTML=askProviders().map(function(p){ return '<option value="'+esc(p.id)+'">'+esc(p.label+" ("+p.makes+")")+'</option>'; }).join('');
  $("ask-key-where").textContent="Kept in "+c.place+", not in OpenWarframe's files or backups.";
  prov.onchange=askPaintProvider; form.onsubmit=function(e){ e.preventDefault(); askSaveKey(); };
  askPaintProvider();
}
function askPaintProvider(){
  var p=askProviders().find(function(x){return x.id===$("ask-prov").value}); if(!p) return;
  $("ask-key-err").textContent="";
  $("ask-prov-help").innerHTML='Make a key on your '+askLink(p.links.keys, p.label+" API keys page")+', copy it and paste it here. Most services show a key only once. '
    +(p.id==="google"?'A free key works, with limits.':(p.id==="openrouter"?'Some models there are free, the others need credit: ':'Your account there needs some credit: ')+askLink(p.links.billing,"billing page")+'.')+' '+askLink(p.links.prices,"Prices")+'. '+esc(p.note);
}
function askKeyPost(what){ return apiOk("/api/ask/key",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(what)}); }
function askSaveKey(){
  var box=$("ask-key"), err=$("ask-key-err"), go=$("ask-key-go"), pid=$("ask-prov").value, key=box.value.trim();
  if(go.getAttribute("aria-disabled")==="true") return;
  err.textContent="";
  if(!key){ err.textContent="Paste your API key first."; box.focus(); return; }
  go.setAttribute("aria-disabled","true"); go.textContent="Checking the key…";
  askKeyPost({provider:pid, key:key}).then(function(d){
    ASK.cloud=d; box.value="";
    if(d.first) askChoose(d.first);
    askPaintCloud(); askPaintStatus();
    $("ask-cloud").open=false;
    var m=d.first?askModel():null, next=m?$("ask-q"):$("ask-model");
    toast(m?"Key saved. "+m.title+" answers your questions now. You can change that in the Model list.":"Key saved. Choose a model in the Model list.", 8000);
    if(next){ next.focus(); $("ask-status").scrollIntoView({block:"nearest"}); }
  }, function(e){ err.textContent=e&&e.server?e.message:"Could not reach OpenWarframe. Is the app still running?"; box.focus(); })
  .then(function(){ go.removeAttribute("aria-disabled"); go.textContent="Check and save key"; });
}
function askRemoveKey(b){
  var pid=b.dataset.askrm, p=askProviders().find(function(x){return x.id===pid});
  askKeyPost({provider:pid, remove:true}).then(function(d){
    ASK.cloud=d; if(askWant().indexOf("cloud|"+pid+"|")===0) askChoose("");
    askPaintCloud(); askPaintStatus(); $("ask-key").focus();
    toast("The "+p.label+" key is removed from this computer. To end the key itself, delete it on the "+p.label+" website.", 10000);
  }, failed("Could not remove the key."));
}
function askPaintButtons(){
  if(!$("ask-go")) return;
  var ready=!!askModel()&&!ASK.busy;
  $("ask-go").setAttribute("aria-disabled", String(!ready));
  $("ask-stop").hidden=!ASK.busy; $("ask-new").hidden=!ASK.log.length;
  $("ask-start").hidden=!!ASK.log.length||!askModel();
}

// -- answers -------------------------------------------------------------------------------
// The little Markdown models write: headings, lists, bold, code. Everything is escaped first,
// and links stay text: a model's web address is not to be trusted.
function askInline(s){ return esc(s).replace(/`([^`]+)`/g,"<code>$1</code>").replace(/\*\*(.+?)\*\*/g,"<b>$1</b>").replace(/(^|[\s(])\*([^\s*][^*]*)\*(?=[\s).,:;!?]|$)/g,"$1<i>$2</i>"); }
function askMd(text){
  var out="", list="", para=[];
  var endPara=function(){ if(para.length) out+="<p>"+para.map(askInline).join("<br>")+"</p>"; para=[]; };
  var endList=function(){ if(list) out+="</"+list+">"; list=""; };
  String(text).trim().split("\n").forEach(function(line){
    var b=/^\s*[-*•]\s+(.*)$/.exec(line), n=/^\s*(\d+)[.)]\s+(.*)$/.exec(line), head=/^#{1,6}\s+(.*)$/.exec(line);
    if(/^\s*([-*•]|\d+[.)]|#+|[-*_]{3,})\s*$/.test(line)) return;  // a rule, or a marker whose text is still coming
    if(b||n){ endPara(); var want=b?"ul":"ol"; if(list!==want){ endList(); list=want; out+=b?"<ul>":'<ol start="'+(+n[1])+'">'; } out+="<li>"+askInline(b?b[1]:n[2])+"</li>"; }
    else if(head){ endPara(); endList(); out+="<p><b>"+askInline(head[1].replace(/\*\*/g,""))+"</b></p>"; }
    else if(!line.trim()) endPara();
    else { endList(); para.push(line); }
  });
  endPara(); endList();
  return out;
}
function askAnswerHtml(a){
  var h="", looks=a.lookups||[], names=looks.map(function(l){return l.title}).join("; ");
  if(a.note) h+='<p class="muted">'+esc(a.note)+'</p>';
  if(names) h+='<p class="muted">Looked up: '+esc(names)+'.</p>';
  if(a.text) h+='<div class="ask-text">'+askMd(a.text)+'</div>';
  else if(!a.error&&!a.stopped) h+='<p class="muted">'+(a.thinking||names?"Working it out…":a.model?"Reading your account…":"Collecting facts…")+'</p>';
  if(a.error) h+='<p class="fielderr">'+esc(a.error)+(a.link?' '+askLink(a.link[0], a.link[1])+'.':'')+'</p>';
  if(a.stopped) h+='<p class="muted">Stopped.</p>';
  if(a.cut) h+='<p class="muted">The answer ran out of room and stops here. '+(a.cloud?'Ask for the rest, or ask for less at once.':'Load the model with a larger context length for longer answers.')+'</p>';
  if(a.tokens) h+='<p class="muted">'+a.tokens[0].toLocaleString()+' tokens sent, '+a.tokens[1].toLocaleString()+' written.</p>';
  return h;
}
function askTurn(t, i){
  return '<article class="box ask-turn" id="ask-t'+i+'" aria-label="Question '+(i+1)+'"><h3>'+esc(t.q)+'</h3><div id="ask-a'+i+'">'+askAnswerHtml(t)+'</div><div id="ask-f'+i+'"></div></article>';
}
function askPaintFacts(i){
  var t=ASK.log[i], box=$("ask-f"+i); if(!box||!t.facts) return;
  var n=(t.used||[]).length, looks=t.lookups||[], was=box.querySelector("details"), out=(t.left_out||[]).length?' Left out for lack of room: '+t.left_out.join(", ")+'.':'';
  var told=t.facts+looks.map(function(l){ return "\n\n## Looked up: "+l.title+"\n"+l.text; }).join(""), at=was?was.querySelector("pre").scrollTop:0;
  box.innerHTML='<details'+(was&&was.open?' open':'')+'><summary>What '+esc(t.model)+' was told ('+n+(n===1?" section":" sections")+(looks.length?", "+looks.length+(looks.length===1?" lookup":" lookups"):"")+')</summary><pre class="ask-facts" tabindex="0" aria-label="Facts sent to the model">'+esc(told)+'</pre>'
    +'<p class="muted">'+(t.cloud?'Sent to '+esc(t.server)+' over the internet.':'Sent only to '+esc(t.server)+' on this computer.')+esc(out)+'</p></details>';
  if(at) box.querySelector("pre").scrollTop=at;
}
var askDrawn=null;
function askPaintAnswer(i){  // many small pieces arrive a second: draw once a frame
  if(askDrawn!==null) return;
  askDrawn=i; nextFrame(function(){ askDrawn=null; var el=$("ask-a"+i); if(el&&ASK.log[i]) el.innerHTML=askAnswerHtml(ASK.log[i]); });
}

function askStop(){ if(ASK.busy){ ASK.busy.turn.stopped=true; ASK.busy.abort.abort(); } }
function askSend(q){
  q=(q||"").trim();
  if(!q){ $("ask-q").focus(); return; }
  if(ASK.busy){ toast("The model is still answering. Press Stop to ask something else."); return; }
  var m=askModel(); if(!m){ toast(askPick(null)?"Choose a model first, at the top of this page.":"Load a model first. The steps are at the top of this page.", 8000); return; }
  var history=[];
  ASK.log.forEach(function(t){ if(t.text&&!t.error) history.push({role:"user", content:t.q}, {role:"assistant", content:t.text}); });
  var turn={q:q, text:""}, i=ASK.log.push(turn)-1, abort=new AbortController();
  ASK.busy={turn:turn, abort:abort}; ASK.draft="";
  if($("ask-q")) $("ask-q").value="";
  if($("ask-log")){ $("ask-log").insertAdjacentHTML("beforeend", askTurn(turn, i)); $("ask-t"+i).scrollIntoView({block:"start"}); }
  askPaintButtons();
  var got=function(e){
    if(e.facts!=null){ turn.model=e.model; turn.server=e.server; turn.cloud=e.cloud; turn.facts=e.facts; turn.used=e.used; turn.left_out=e.left_out; askPaintFacts(i); }
    else if(e.lookup){ (turn.lookups=turn.lookups||[]).push({title:e.lookup, text:e.text}); askPaintFacts(i); }
    else if(e.text) turn.text+=e.text;
    else if(e.reset) turn.text="";
    else if(e.thinking) turn.thinking=true;
    else if(e.note) turn.note=e.note;
    else if(e.error){ turn.error=e.error; turn.link=e.link; }
    else if(e.done){ turn.done=true; turn.cut=!!e.cut; turn.tokens=e.tokens; }
    else return;
    askPaintAnswer(i);
  };
  fetch("/api/ask",{method:"POST", signal:abort.signal, headers:{"Content-Type":"application/json","X-OpenWarframe-Token":API_TOKEN}, body:JSON.stringify({question:q, history:history, model:m.id})}).then(function(r){
    if(!r.ok||!r.body) return r.json().then(function(d){ turn.error=(d&&d.error)||"OpenWarframe could not do that (error "+r.status+")."; askLook(); });
    var reader=r.body.getReader(), dec=new TextDecoder(), rest="";
    var next=function(){ return reader.read().then(function(x){
      rest+=x.value?dec.decode(x.value,{stream:true}):"";
      var lines=rest.split("\n"); rest=lines.pop();
      lines.forEach(function(l){ if(l) got(JSON.parse(l)); });
      return x.done?null:next();
    }); };
    return next();
  }).then(function(){ if(!turn.done&&!turn.error) turn.error="The answer stopped before it was finished. Ask again."; }, function(){
    if(!turn.stopped) turn.error="Could not reach OpenWarframe. Is the app still running?";
  }).then(function(){
    ASK.busy=null; askPaintAnswer(i); askPaintButtons();
    announce(turn.error||(turn.stopped?"Stopped.":"The answer is ready."));
    if(turn.error) askLook();
  });
}

function renderAsk(){
  if(!$("ask-log")){
    $("view").innerHTML='<div class="focus ask"><h2 class="sr-only">Ask about your account</h2><div class="box" id="ask-status"></div>'
      +'<details class="box" id="ask-cloud"><summary>Cloud models with your own API key</summary><div id="ask-keys"><p class="muted">Looking for saved keys…</p></div>'+ASK_KEYFORM+'</details>'
      +'<div id="ask-start" class="ask-start" role="group" aria-label="Questions to start with" hidden>'+ASK_STARTERS.map(function(q,i){ return '<button class="btn" type="button" data-askq="'+i+'">'+esc(q)+'</button>'; }).join('')+'</div>'
      +'<div id="ask-log" class="ask-log">'+ASK.log.map(askTurn).join('')+'</div>'
      +'<div class="box ask-in"><label for="ask-q">Your question</label><textarea id="ask-q" rows="2" maxlength="2000" placeholder="Name an item to get its exact sources, for example: how do I get Wisp Prime?" aria-describedby="ask-hint"></textarea>'
      +'<div class="ask-acts"><button class="btn primary" type="button" id="ask-go">Ask</button><button class="btn" type="button" id="ask-stop" hidden>Stop</button><button class="btn" type="button" id="ask-new" hidden>New conversation</button><span class="muted" id="ask-hint">Enter sends, Shift+Enter starts a new line.</span></div></div></div>';
    ASK.log.forEach(function(t,i){ askPaintFacts(i); });
    var q=$("ask-q"); q.value=ASK.draft;
    q.oninput=function(){ ASK.draft=q.value; };
    q.onkeydown=function(e){ if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){ e.preventDefault(); askSend(q.value); } };
    $("ask-go").onclick=function(){ askSend(q.value); };
    $("ask-stop").onclick=function(){ askStop(); q.focus(); };
    $("ask-new").onclick=function(){ askStop(); ASK.log=[]; $("ask-log").textContent=""; askPaintButtons(); q.focus(); };
    $("view").querySelectorAll("[data-askq]").forEach(function(b){ b.onclick=function(){ askSend(ASK_STARTERS[+b.dataset.askq]); q.focus(); }; });
    if(Date.now()-ASK.at>4000) askLook();
    if(ASK.cloud) askPaintCloud(); else askCloudLook();
  }
  askPaintStatus();
  return [];
}
