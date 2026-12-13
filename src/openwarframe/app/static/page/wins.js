// ===== Easy wins: what the account can do now for little effort ==========================
var WIN_GROUPS=[["now","A menu away"],["short","A mission or two"],["longer","Takes a while"]];
function winCard(w){
  var h='<div class="fcard"><h3>'+esc(w.title)+(w.mastery?' <span class="pill p-owned">'+amt(w.mastery).toLocaleString()+' MP</span>':'')+'</h3>';
  if(w.detail) h+='<p class="src">'+esc(w.detail)+'</p>';
  if((w.items||[]).length){
    h+='<ul>'+w.items.map(function(it){
      var note=it.note?(it.open===false?' <span class="pill p-warn">'+esc(it.note)+'</span>':' <span class="muted">· '+esc(it.note)+'</span>'):'';
      var more=it.text||it.starts?'<div class="src">'+esc(it.text||("Starts: "+it.starts))+'</div>':'';
      return '<li>'+esc(it.name)+note+more+'</li>'; }).join('')+'</ul>';
  }
  if(w.link) h+='<p><button class="btn" type="button" data-go="'+esc(w.link)+'">Open '+esc((VIEWS.find(function(v){return v.id===w.link})||{label:w.link}).label)+'</button></p>';
  return h+'</div>';
}
function renderWins(){
  var w=DATA.wins||{};
  if(!w.available){ $("view").innerHTML='<div class="empty"><p>'+esc(w.error||"The Easy wins check is not available in this install.")+'</p></div>'; return []; }
  var inv=DATA.meta.inventory, h='<div class="focus"><h2 class="sr-only">Easy wins</h2>';
  h+='<div class="box"><p>Checked against your profile from '+esc(new Date(DATA.meta.snapshot).toLocaleString())
    +(inv?' and your inventory from '+esc(new Date(inv.loaded).toLocaleString())+'. Things you did in game since then still show here until you refresh both.':'. Load your inventory for the checks that need it: the Foundry, upgrades waiting to be installed, Archon Shards, quests and currencies.')+'</p></div>';
  var left=(w.wins||[]).filter(function(x){return !x.done}), done=(w.wins||[]).filter(function(x){return x.done});
  WIN_GROUPS.forEach(function(g){
    var rows=left.filter(function(x){return x.effort===g[0]});
    if(!rows.length) return;
    h+='<h2>'+esc(g[1])+'</h2><div class="wins">'+rows.map(winCard).join('')+'</div>';
  });
  if(!left.length) h+='<div class="empty">Nothing quick left to do. Nice.</div>';
  if(done.length) h+='<h2>Already done</h2><div class="wins">'+done.map(winCard).join('')+'</div>';
  if((w.sources||[]).length) h+='<p class="muted">Quest rewards and vendor tips: '+w.sources.map(function(s){return '<a href="'+esc(s.url)+'" target="_blank" rel="noopener">'+esc(s.title||s.url)+'</a>'}).join(', ')+(w.last_verified?' (checked '+esc(w.last_verified)+')':'')+'. Vendor stock rotates, so check in game before you spend.</p>';
  $("view").innerHTML=h+'</div>';
  $("view").querySelectorAll("[data-go]").forEach(function(b){ b.onclick=function(){ openView(b.dataset.go); }; });
  return [];
}
