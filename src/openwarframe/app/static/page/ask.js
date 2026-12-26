// ===== Ask: questions about your account, answered by a local model ========================
// The server looks for a loaded model (LM Studio, Ollama, llama.cpp) only while this view is
// open. The view is built once and then patched, so typing and reading are never interrupted by
// the page redrawing; the conversation lives in ASK and is gone when the app closes.
var ASK={status:null, looking:false, at:0, log:[], busy:null, draft:"", model:null};
try{ ASK.model=localStorage.getItem("owf-ask-model"); }catch(e){}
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
function askModel(){ var ms=(ASK.status||{}).models||[]; return ms.find(function(m){return m.id===ASK.model})||ms[0]||null; }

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
  else h='<h2>No model is running on this computer</h2><p>This view answers questions about your account with a language model on your own computer, not a cloud service. You need one of these programs, with a model loaded:</p>'
    +'<ul class="tau-list"><li><b>LM Studio</b> is the easiest: '+askLink("https://lmstudio.ai/download","download it")+', get a model in its Discover tab, load it in the Chat tab, then open the Developer tab and turn on Start server.</li>'
    +'<li><b>Ollama</b>: '+askLink("https://ollama.com/download","download it")+', pick a model from '+askLink("https://ollama.com/library","its list")+' and start it with <kbd>ollama run</kbd> and the model\'s name.</li>'
    +'<li><b>llama.cpp</b>: '+askLink("https://github.com/ggml-org/llama.cpp/releases","download it")+' and start llama-server with a model file, on its usual port (9931, or 8080 in older versions).</li></ul>';
  return h+'<p class="muted">This page keeps looking and notices by itself when a model is ready.</p>';
}
function askStatusHtml(){
  var s=ASK.status;
  if(!s) return '<h2>Looking for a model on this computer…</h2>';
  var m=askModel();
  if(!m) return askSetup(s);
  var h='<h2>'+esc(m.title)+' <span class="muted">'+esc(m.server)+(m.context?' · room for '+m.context.toLocaleString()+' tokens':'')+'</span></h2>';
  if(s.models.length>1) h+='<p><label>Model <select id="ask-model">'+s.models.map(function(x){ return '<option value="'+esc(x.id)+'"'+(x.id===m.id?' selected':'')+'>'+esc(x.title+" ("+x.server+")")+'</option>'; }).join('')+'</select></label></p>';
  h+='<p class="muted">The app works out the facts and the model explains them. It can still get things wrong, so each answer shows the facts it was given.</p>'
    +'<p class="muted">Your question and those facts go only to '+esc(m.server)+' on this computer.'+(m.id.indexOf("lmstudio|")===0?' If you use LM Link, LM Studio may run the model on another of your linked devices.':'')+'</p>';
  if(m.context&&m.context<ASK_COMFORT) h+='<p class="muted">It was loaded with little room, so it sees only part of your account. For fuller answers, load it again with a context length of 8,192 or more.</p>';
  if(GAME_RUNNING) h+='<p class="muted">Warframe is running. A model on the same graphics card can slow the game while it answers; a smaller model helps.</p>';
  return h;
}
function askPaintStatus(){
  var box=$("ask-status"); if(!box) return;
  var h=askStatusHtml();
  if(box._html!==h){  // redraw only on a change, so the model list doesn't close under the pointer
    box._html=h;
    keepFocus(function(){ box.innerHTML=h; });
    var sel=$("ask-model"); if(sel) sel.onchange=function(){ ASK.model=sel.value; try{ localStorage.setItem("owf-ask-model", sel.value); }catch(e){} askPaintStatus(); };
  }
  askPaintButtons();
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
  var h="";
  if(a.text) h+='<div class="ask-text">'+askMd(a.text)+'</div>';
  else if(!a.error&&!a.stopped) h+='<p class="muted">'+(a.thinking?"Working it out…":a.model?"Reading your account…":"Collecting facts…")+'</p>';
  if(a.error) h+='<p class="fielderr">'+esc(a.error)+'</p>';
  if(a.stopped) h+='<p class="muted">Stopped.</p>';
  if(a.cut) h+='<p class="muted">The answer ran out of room and stops here. Load the model with a larger context length for longer answers.</p>';
  return h;
}
function askTurn(t, i){
  return '<article class="box ask-turn" id="ask-t'+i+'" aria-label="Question '+(i+1)+'"><h3>'+esc(t.q)+'</h3><div id="ask-a'+i+'">'+askAnswerHtml(t)+'</div><div id="ask-f'+i+'"></div></article>';
}
function askPaintFacts(i){
  var t=ASK.log[i], box=$("ask-f"+i); if(!box||!t.facts) return;
  var n=(t.used||[]).length, out=(t.left_out||[]).length?' Left out for lack of room: '+t.left_out.join(", ")+'.':'';
  box.innerHTML='<details><summary>What '+esc(t.model)+' was told ('+n+(n===1?" section":" sections")+')</summary><pre class="ask-facts" tabindex="0" aria-label="Facts sent to the model">'+esc(t.facts)+'</pre>'
    +'<p class="muted">Sent only to '+esc(t.server)+' on this computer.'+esc(out)+'</p></details>';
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
  var m=askModel(); if(!m){ toast("Load a model first. The steps are at the top of this page.", 8000); return; }
  var history=[];
  ASK.log.forEach(function(t){ if(t.text&&!t.error) history.push({role:"user", content:t.q}, {role:"assistant", content:t.text}); });
  var turn={q:q, text:""}, i=ASK.log.push(turn)-1, abort=new AbortController();
  ASK.busy={turn:turn, abort:abort}; ASK.draft="";
  if($("ask-q")) $("ask-q").value="";
  if($("ask-log")){ $("ask-log").insertAdjacentHTML("beforeend", askTurn(turn, i)); $("ask-t"+i).scrollIntoView({block:"start"}); }
  askPaintButtons();
  var got=function(e){
    if(e.facts!=null){ turn.model=e.model; turn.server=e.server; turn.facts=e.facts; turn.used=e.used; turn.left_out=e.left_out; askPaintFacts(i); }
    else if(e.text) turn.text+=e.text;
    else if(e.reset) turn.text="";
    else if(e.thinking) turn.thinking=true;
    else if(e.error) turn.error=e.error;
    else if(e.done){ turn.done=true; turn.cut=!!e.cut; }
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
  }
  askPaintStatus();
  return [];
}
