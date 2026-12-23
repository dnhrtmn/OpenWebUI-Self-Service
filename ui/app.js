(function(){
const P=__PREFIX_JSON__;
// Anmeldung über das Cookie von Open WebUI (gleiche Herkunft, ab 2.1.1). Open WebUI legt im Browser kein Token im
// localStorage ab; das HttpOnly-Cookie "token" setzt es bei jeder Erneuerung neu.
const EMBEDDED=window.self!==window.top;
const STATUS={pending:'offen',approving:'in Bearbeitung',approved:'freigegeben',rejected:'abgelehnt',failed:'Fehler',withdrawn:'zur\u00fcckgezogen',revoked:'entzogen',revoking:'wird entzogen'};
const PER_PAGE=20;
const HEALTH={valves_invalid:'Valves ung\u00fcltig, Portal aus, Guard blockiert',core_handler_missing:'Core-Handler f\u00fcr Wissensdatenbanken nicht gefunden, Guard m\u00f6glicherweise wirkungslos',route_prefix_invalid:'route_prefix ung\u00fcltig, /self-service aktiv',function_inactive:'Function deaktiviert, Guard blockiert weiter',guard_disabled:'Guard per Valve ausgeschaltet',portal_disabled:'Portal per Valve ausgeschaltet',unique_indexes_missing:'Unique-Indizes fehlen (Duplikate offener Antr\u00e4ge?)',policy_violations:'Abweichungen der Rechte-Policy',settings_unreadable:'Einstellungen nicht lesbar',schema_missing:'Datenbankschema unvollst\u00e4ndig (auto_migrate aus, sql/ einspielen)',revocation_stuck:'Entzug eines Konnektor-Zugriffs h\u00e4ngt, siehe Log',sidebar_not_installed:'Skript in static/loader.js nicht geschrieben (Seitenleiste, Links aus Karten)'};
const KIND={knowledge:'Wissensdatenbank',share:'Freigabe',tool:'Tool',skill:'Skill',connector:'Konnektor-Zugriff',access:'Katalog'};
const CTYPE={mcp:'MCP',openapi:'OpenAPI'};
const TARGET={model:'Modell',skill:'Skill',tool:'Tool'};
function reviewer(){return me.is_approver||me.is_admin_reviewer;}
let me=null,items=[],current='mine',conns=[],focusConn='',focusEntry='';
// Zugangstoken leben standardmäßig 15 Minuten (ACCESS_TOKEN_MAX_AGE). Im Overlay erneuert Open WebUI die Sitzung über den
// eigenen fetch-Wrapper im Elternfenster; ein Aufruf darüber setzt auch das Cookie neu. Als eigene Seite geht das
// nicht (dafür braucht es den Browser-Schlüssel von Open WebUI), dann führt der Weg über die Startseite.
async function renew(){
  if(!EMBEDDED)return false;
  try{await window.parent.fetch('/api/v1/auths/',{cache:'no-store'});return true;}catch(e){return false;}
}
function relogin(){
  if(EMBEDDED){try{window.top.location.reload();return;}catch(e){}}
  location.href='/';
}
async function api(path,opts,retried){
  opts=opts||{};
  const r=await fetch(P+'/api'+path,Object.assign({},opts,{credentials:'same-origin',headers:{'Content-Type':'application/json'}}));
  if(r.status===401&&!retried&&await renew())return api(path,opts,true);
  if(r.status===401){relogin();throw new Error('Sitzung abgelaufen, bitte neu anmelden.');}
  const d=await r.json().catch(function(){return {};});
  if(!r.ok) throw new Error(typeof d.detail==='string'?d.detail:('HTTP '+r.status));
  return d;
}
function el(tag,text,cls){const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;}
function fmt(ts){return ts?new Date(ts*1000).toLocaleString('de-DE'):'';}
function msg(text,err){const m=document.getElementById('msg');m.textContent=text||'';m.className=err?'err':'ok';}
function audText(list){return (list||[]).map(function(a){return a.name+(a.type==='team'?' (Team)':'');}).join(', ');}
function statusNode(it){return el('span',it.kind==='tool'&&it.status==='approved'?'angenommen':(STATUS[it.status]||it.status),'st-'+it.status);}
function kindText(it){return it.kind==='share'?('Freigabe '+(TARGET[it.target_type]||'')):it.kind==='access'?('Katalog \u00b7 '+(it.item_label||'')):KIND[it.kind]||it.kind;}

function tabs(){
  const t=[];
  // Katalog (ab 2.0): f\u00fcr Anbieter immer, sonst sobald etwas sichtbar ist oder die Seitenleiste darauf zeigt
  if(me.catalog.enabled&&(me.plugins||me.catalog.provider||me.catalog.visible>0)){t.push(['plugins',me.plugins_label]);document.getElementById('pl-title').textContent=me.plugins_label;}
  if(me.enabled.knowledge)t.push(['knowledge','Wissensdatenbank']);
  if(me.enabled.share&&me.share_types.length)t.push(['share',(me.share_types.indexOf('skill')>=0?'Modell/Skill':'Modell')+' freigeben']);
  if(me.enabled.tool)t.push(['tool','Tool einreichen']);
  if(me.enabled.skill)t.push(['skill','Skill einreichen']);
  if(me.enabled.connector)t.push(['connectors','Konnektoren']);
  t.push(['mine','Meine Antr\u00e4ge']);
  if(reviewer())t.push(['review','Zu pr\u00fcfen']);
  if(me.catalog.enabled&&me.catalog.provider)t.push(['catalog','Katalog pflegen']);
  if(me.recert)t.push(['recert','Rezertifizierung']);
  if(me.is_admin)t.push(['status','Betrieb']);
  const nav=document.getElementById('tabs');nav.textContent='';
  t.forEach(function(x){const b=el('button',x[1]);b.type='button';b.dataset.tab=x[0];b.onclick=function(){show(x[0]);};nav.appendChild(b);});
}
function show(name){
  current=name;msg('');
  document.querySelectorAll('section[data-tab]').forEach(function(s){s.hidden=s.dataset.tab!==name;});
  document.querySelectorAll('#tabs button').forEach(function(b){b.className=b.dataset.tab===name?'on':'';});
  if(name==='mine')loadMine(1);if(name==='review')loadPending(1);if(name==='status'){loadStatus();loadResp();}if(name==='recert')loadRecert();if(name==='share'||name==='skill')loadItems();if(name==='connectors')loadConnectors();
  if(name==='plugins'){closeEntry();loadCatalog(1);if(focusEntry){const id=focusEntry;focusEntry='';openEntry(id);}}if(name==='catalog')loadCatAdmin();
}
function audiencePickers(){
  document.querySelectorAll('[data-aud]').forEach(function(g){
    g.textContent='';
    if(!me.audiences.length){g.appendChild(el('span','Sie sind in keiner Gruppe und keinem Team.','muted'));return;}
    me.audiences.forEach(function(x){const l=el('label');const i=el('input');i.type='checkbox';i.value=x.type+':'+x.id;l.appendChild(i);l.appendChild(document.createTextNode(x.name+(x.type==='team'?' (Team)':'')));g.appendChild(l);});
  });
}
function picked(kind){return Array.prototype.map.call(document.querySelectorAll('[data-aud="'+kind+'"] input:checked'),function(i){const p=i.value.split(':');return {type:p[0],id:p.slice(1).join(':')};});}
function render(target,list,cols){
  target.textContent='';target.className='';
  if(!list.length){target.appendChild(el('p','Keine Eintr\u00e4ge.','muted'));return;}
  const t=el('table'),h=el('tr');cols.forEach(function(c){h.appendChild(el('th',c[0]));});t.appendChild(h);
  list.forEach(function(it){const tr=el('tr');cols.forEach(function(c){const td=el('td');const v=c[1](it);if(v instanceof Node)td.appendChild(v);else td.textContent=v==null?'':v;tr.appendChild(td);});t.appendChild(tr);});
  const wrap=el('div',null,'tbl');wrap.appendChild(t);target.appendChild(wrap);
}
function analysisNode(a){
  const w=el('div',null,'small');if(!a)return w;
  if(a.error)w.appendChild(el('div',a.error,'err'));
  if(a.has_tools_class)w.appendChild(el('div','Funktionen: '+(a.methods.join(', ')||'keine \u00f6ffentlichen Methoden'),'ok'));
  if(a.frontmatter&&a.frontmatter.requirements)w.appendChild(el('div','requirements im Frontmatter: '+a.frontmatter.requirements+' \u2013 Pakete m\u00fcssen offline verf\u00fcgbar sein.','warn'));
  if(a.imports&&a.imports.length)w.appendChild(el('div','Imports: '+a.imports.join(', '),'muted'));
  if(a.files){w.appendChild(el('div','Dateien ('+a.files.length+', davon '+a.scripts+' Skripte): '+a.files.map(function(f){return f.path+' ('+f.bytes+' B'+(f.binary?', bin\u00e4r':'')+')';}).join(', '),'muted'));
    if(a.frontmatter&&a.frontmatter.name)w.appendChild(el('div','Frontmatter: '+a.frontmatter.name+(a.frontmatter.description?' \u2013 '+a.frontmatter.description:''),'ok'));}
  (a.errors||[]).slice(1).forEach(function(e){w.appendChild(el('div',e,'err'));});
  const total=a.flag_count!=null?a.flag_count:(a.flags||[]).length;
  if(a.flags&&a.flags.length){
    w.appendChild(el('div','Hinweise aus der automatischen Durchsicht, keine Sicherheitspr\u00fcfung: '+total+(a.high_count?' (davon '+a.high_count+' mit hohem Risiko)':'')+(a.truncated?' \u2013 angezeigt die ersten '+a.flags.length:''),'warn'));
    const ul=el('ul');a.flags.forEach(function(f){ul.appendChild(el('li',(f.high?'[hoch] ':'')+(f.file?f.file+(f.line?':'+f.line:''):'Zeile '+f.line)+' \u2013 '+f.text,f.high?'err':''));});w.appendChild(ul);}
  else if(a.ok)w.appendChild(el('div','Die automatische Durchsicht hat nichts gefunden. Das ersetzt keine Pr\u00fcfung.','muted'));
  return w;
}
function codeNode(content,title){
  const d=el('details');d.appendChild(el('summary',(title||'Code anzeigen')+' ('+((content||'').split('\n').length)+' Zeilen)'));
  const lines=(content||'').split('\n').map(function(l,i){return String(i+1).padStart(4,' ')+'  '+l;});
  d.appendChild(el('pre',lines.join('\n'),'code'));return d;
}
function filesNode(files){
  const w=el('div');(files||[]).forEach(function(f){
    if(f.encoding==='base64'){w.appendChild(el('div',f.path+' \u2013 Bin\u00e4rdatei, nicht angezeigt','warn small'));return;}
    const d=codeNode(f.content,f.path);if(f.path==='SKILL.md')d.open=true;w.appendChild(d);});
  return w;
}
function pager(box,d,load){
  if(d.total>d.page*d.per_page){const b=el('button','Weitere laden ('+(d.total-d.page*d.per_page)+')','sec');b.onclick=function(){load(d.page+1);};box.appendChild(b);}
}
let mineItems=[];
async function loadMine(page){
  const d=await api('/requests?scope=mine&page='+page+'&per_page='+PER_PAGE);
  mineItems=page===1?d.items:mineItems.concat(d.items);
  const box=document.getElementById('mine');
  render(box,mineItems,[
    ['Art',kindText],
    ['Name',function(it){return it.name;}],
    ['Status',statusNode],
    ['Gruppen/Teams',function(it){return (it.kind==='connector'||it.kind==='access')&&it.personal?'nur ich':(audText(it.audience)||'\u2013');}],
    ['Eingereicht',function(it){return fmt(it.created_at);}],
    ['Kommentar',function(it){
      if(it.status==='revoked'&&it.drift)return 'Objekt nach der Freigabe ge\u00e4ndert, Freigabe entzogen. Bitte neu beantragen.';
      if(it.status==='revoked'&&it.recert)return 'Bei der \u00dcberpr\u00fcfung entzogen'+(it.recert.comment?': '+it.recert.comment:'.');
      if(it.purged_at&&!it.decision_comment)return 'Inhalt nach Aufbewahrungsfrist gel\u00f6scht';
      if(it.status==='revoked'&&it.missing)return 'Zugriff in den Verbindungen entfernt. Bei Bedarf neu beantragen.';
      return it.decision_comment||'';}],
    ['',function(it){
      if(it.status==='approved'&&it.kind==='knowledge'&&it.knowledge_id){const a=el('a','\u00f6ffnen');a.href='/workspace/knowledge/'+encodeURIComponent(it.knowledge_id);return a;}
      if(it.status==='approved'&&it.kind==='share'&&it.published_id)return el('span','ver\u00f6ffentlicht als Version '+(it.version||1),'muted');
      if(it.status==='approved'&&it.kind==='tool')return el('span','Umsetzung durch das AI-Team','muted');
      if(it.status==='approved'&&(it.kind==='skill'||it.kind==='connector'||it.kind==='access'))return el('span','im Chat verf\u00fcgbar','muted');
      if(it.status==='pending'||it.status==='failed'){const b=el('button','zur\u00fcckziehen','sec');b.onclick=async function(){try{await api('/requests/'+it.id+'/withdraw',{method:'POST'});loadMine(1);}catch(e){msg(e.message,true);}};return b;}
      return '';}]
  ]);
  pager(box,d,loadMine);
}
async function loadPending(page){
  const d=await api('/requests?scope=pending&page='+page+'&per_page='+PER_PAGE);const box=document.getElementById('pending');
  if(page===1){box.textContent='';box.className='';}else{const old=box.querySelector('button.more');if(old)old.remove();}
  if(!d.items.length&&page===1){box.appendChild(el('p','Nichts zu pr\u00fcfen.','muted'));return;}
  if(page===1)box.appendChild(el('p',d.total+' offene Antr\u00e4ge','muted small'));
  let cmap={};if(me.enabled.connector&&d.items.some(function(it){return it.kind==='connector';})){
    try{(await api('/connectors')).items.forEach(function(c){cmap[c.key]=c;});}catch(e){}}
  d.items.forEach(function(it){
    const c=el('div',null,'card');
    const head=el('div');head.appendChild(el('span',kindText(it),'badge'));head.appendChild(el('strong',it.name));
    if(it.status==='failed')head.appendChild(el('span',it.interrupted?' \u2013 Freigabe unterbrochen: Ist-Zustand pr\u00fcfen, dann erneut freigeben oder ablehnen':' \u2013 letzter Versuch fehlgeschlagen','err'));c.appendChild(head);
    c.appendChild(el('div','von '+(it.requester?it.requester.name+' <'+it.requester.email+'>':'?')+' am '+fmt(it.created_at),'muted small'));
    if(it.kind==='share')c.appendChild(el('div',(TARGET[it.target_type]||'')+'-ID: '+it.target_id,'small'));
    if(it.kind==='tool')c.appendChild(el('div','Tool-ID: '+it.target_id,'small'));
    if(it.kind==='skill')c.appendChild(el('div','Skill-ID: '+it.target_id+(it.source_skill_id?' \u2013 Quelle: eigener Skill '+it.source_skill_id:' \u2013 eingef\u00fcgte SKILL.md'),'small'));
    if(it.description)c.appendChild(el('div',it.description,'small'));
    c.appendChild(el('div','Begr\u00fcndung: '+it.justification,'small'));
    if(it.kind==='connector'){const cc=cmap[it.target_id];
      c.appendChild(el('div','Konnektor: '+it.target_id+(cc?' \u00b7 Anmeldung: '+cc.auth_label+' \u00b7 Zugriff bisher: '+accessText(cc.access):''),'small'));
      c.appendChild(el('div','Zugriff f\u00fcr: '+(it.personal?'Antragsteller:in pers\u00f6nlich':audText(it.audience)),'small'));
      if(cc&&cc.meta.data_class)c.appendChild(el('div','Datenklasse: '+cc.meta.data_class,'small'));
      c.appendChild(el('div','Freigeben erg\u00e4nzt die Zugriffsrechte dieser Verbindung (Admin-Einstellungen \u2192 Verbindungen). Es werden keine Zugangsdaten weitergegeben.','warn small'));}
    if(it.kind==='access'){
      c.appendChild(el('div','Katalogeintrag: '+(it.item_label||'')+' \u00b7 Objekt-ID '+it.object_id+(it.version?' \u00b7 Version '+it.version:''),'small'));
      c.appendChild(el('div','Zugriff f\u00fcr: '+(it.personal?'Antragsteller:in pers\u00f6nlich':audText(it.audience)),'small'));
      c.appendChild(el('div','Freigeben gibt Lesezugriff auf das Objekt. Kopiert oder installiert wird nichts.','muted small'));}
    const aud=audiencePick(it);if(aud)c.appendChild(aud.node);
    if(it.kind==='share'&&it.mode==='copy'){const rb=el('button','\u00c4nderungen gegen\u00fcber der ver\u00f6ffentlichten Fassung','sec');const rh=el('div');
      rb.onclick=async function(){rb.disabled=true;try{const full=await api('/requests/'+encodeURIComponent(it.id));rh.textContent='';rh.appendChild(releaseNode(full));rb.remove();}catch(e){msg(e.message,true);rb.disabled=false;}};
      c.appendChild(rb);c.appendChild(rh);
      c.appendChild(el('div','Freigeben ver\u00f6ffentlicht diesen Stand als eigenes Modell. Sp\u00e4tere \u00c4nderungen am Original wirken erst nach einem neuen Antrag.','warn small'));}
    const needsConfirm=me.confirm_kinds.indexOf(it.kind)>=0;
    if(it.kind==='tool'||it.kind==='skill'){c.appendChild(analysisNode(it.analysis));
      if(it.sha256){const h=el('div',null,'small muted');h.appendChild(document.createTextNode('SHA-256: '));h.appendChild(el('span',it.sha256,'hash'));c.appendChild(h);}
      const lb=el('button',it.kind==='tool'?'Code laden':'Dateien laden','sec');const holder=el('div');
      lb.onclick=async function(){lb.disabled=true;try{const full=await api('/requests/'+encodeURIComponent(it.id));holder.textContent='';
        holder.appendChild(it.kind==='tool'?codeNode(full.content):filesNode(full.files));lb.remove();}catch(e){msg(e.message,true);lb.disabled=false;}};
      c.appendChild(lb);c.appendChild(holder);
      c.appendChild(el('div',it.kind==='tool'?'Annehmen legt nichts an und f\u00fchrt keinen Code aus. Das AI-Team \u00fcbernimmt die Einreichung und setzt sie selbst um, z. B. als MCP-Server.':'Freigeben ver\u00f6ffentlicht diese Fassung f\u00fcr die Zielgruppen. Der Skill wird dort automatisch angeboten.',it.kind==='tool'?'muted small':'warn small'));}
    const cm=el('textarea');cm.placeholder='Kommentar (optional)';cm.style.minHeight='40px';c.appendChild(cm);
    let confirmBox=null;
    if(needsConfirm){const l=el('label');l.style.fontWeight='400';confirmBox=el('input');confirmBox.type='checkbox';l.appendChild(confirmBox);
      l.appendChild(document.createTextNode(' Ich habe alle Dateien und alle Hinweise gepr\u00fcft.'));c.appendChild(l);}
    const ok=el('button',it.kind==='tool'?'annehmen':'freigeben'),no=el('button','ablehnen','danger');no.style.marginLeft='6px';
    const act=function(path){return async function(){
      const body={comment:cm.value};
      if(path==='approve'){if(confirmBox&&!confirmBox.checked){msg('Bitte die Pr\u00fcfung best\u00e4tigen.',true);return;}
        body.confirm=!!(confirmBox&&confirmBox.checked);const sel=aud?aud.selected():null;if(sel)body.audience=sel;}
      ok.disabled=no.disabled=true;
      try{await api('/requests/'+it.id+'/'+path,{method:'POST',body:JSON.stringify(body)});msg(path==='approve'?(it.kind==='tool'?'Angenommen.':'Freigegeben.'):'Abgelehnt.');loadPending(1);}
      catch(e){msg(e.message,true);ok.disabled=no.disabled=false;}};};
    ok.onclick=act('approve');no.onclick=act('reject');
    const p=el('p');p.appendChild(ok);p.appendChild(no);c.appendChild(p);box.appendChild(c);
  });
  if(d.total>d.page*d.per_page){const b=el('button','Weitere laden ('+(d.total-d.page*d.per_page)+')','sec more');b.onclick=function(){loadPending(d.page+1);};box.appendChild(b);}
}
function releaseNode(full){
  const w=el('div',null,'small');const r=full.release;
  if(full.release_error){w.appendChild(el('div',full.release_error,'err'));return w;}
  if(!r){w.appendChild(el('div','Keine Angaben zur Ver\u00f6ffentlichung.','muted'));return w;}
  w.appendChild(el('div',r.exists?('Ver\u00f6ffentlicht als '+r.published_id+', Version '+r.version+' \u2192 neu: Version '+(r.version+1)+'. Bisher freigegeben f\u00fcr: '+(audText(r.audience_now)||'niemanden')):('Erste Ver\u00f6ffentlichung als '+r.published_id),'muted'));
  if(!r.changes.length){w.appendChild(el('div','Keine inhaltlichen \u00c4nderungen.','ok'));return w;}
  const plain=r.changes.filter(function(x){return !x.diff;});
  if(plain.length){const t=el('div');render(t,plain,[['Feld',function(x){return x.field;}],['Bisher',function(x){return x.before==null?'\u2013':el('pre',x.before,'code');}],['Neu',function(x){return x.after==null?'(entfernt)':el('pre',x.after,'code');}]]);w.appendChild(t);}
  r.changes.filter(function(x){return x.diff;}).forEach(function(x){
    w.appendChild(el('div',x.field+' (vollst\u00e4ndig, Zeilen mit - entfallen, mit + neu)','small'));
    const pre=el('pre',null,'code diff');x.diff.split('\n').forEach(function(line){
      pre.appendChild(el('span',line+'\n',line[0]==='+'&&line.slice(0,3)!=='+++'?'add':line[0]==='-'&&line.slice(0,3)!=='---'?'del':null));});
    w.appendChild(pre);});
  return w;
}
async function loadResp(){
  const box=document.getElementById('rs-box');
  try{const d=await api('/admin/responsibilities');box.textContent='';box.className='';
    const pick=function(scope,id,current){const s=el('select');const o0=el('option','\u2013 zentral / Standard');o0.value='';s.appendChild(o0);
      d.options.forEach(function(g){const o=el('option',g.name);o.value=g.id;o.selected=g.id===current;s.appendChild(o);});
      s.addEventListener('change',async function(){try{await api('/admin/responsibilities',{method:'PUT',body:JSON.stringify({scope_type:scope,scope_id:id,approver_group_id:s.value})});msg('Zust\u00e4ndigkeit gespeichert.');}catch(e){msg(e.message,true);}});return s;};
    box.appendChild(el('div','Zielgruppen \u2192 Approver-Gruppe des Fachbereichs','small'));
    const t1=el('div');render(t1,d.groups,[['Zielgruppe',function(x){return x.name;}],['Entscheidet',function(x){return pick('group',x.id,x.approver_group_id);}]]);box.appendChild(t1);
    if(d.connectors.length){box.appendChild(el('div','Konnektoren \u2192 Datenverantwortliche','small'));
      const t2=el('div');render(t2,d.connectors,[['Konnektor',function(x){return x.name;}],['Entscheidet',function(x){return pick('connector',x.key,x.approver_group_id);}]]);box.appendChild(t2);}
  }catch(e){box.textContent=e.message;box.className='err';}
}
async function loadRecert(){
  const box=document.getElementById('rc-box');
  try{const d=await api('/recert');box.textContent='';box.className='';
    if(!d.items.length){box.appendChild(el('p','Keine aktiven Zugriffe \u00fcber den Self-Service.','muted'));return;}
    d.items.forEach(function(cn){const card=el('div',null,'card');card.appendChild(el('strong',cn.name));card.appendChild(el('span',' '+cn.grants.length+' Zugriff(e)','muted small'));
      const t=el('div');render(t,cn.grants,[
        ['F\u00fcr',function(g){return g.personal?((g.requester||{}).name||'?')+' (pers\u00f6nlich)':audText(g.audience);}],
        ['Beantragt von',function(g){return (g.requester||{}).name||'?';}],
        ['Freigegeben',function(g){return fmt(g.approved_at)+((g.decided_by||{}).name?' von '+g.decided_by.name:'');}],
        ['',function(g){const w=el('div');const cm=el('input');cm.type='text';cm.placeholder='Begr\u00fcndung (optional)';const b=el('button','entziehen','danger');
          b.onclick=async function(){b.disabled=true;try{await api('/recert/'+encodeURIComponent(g.request_id)+'/revoke',{method:'POST',body:JSON.stringify({comment:cm.value})});msg('Zugriff entzogen.');loadRecert();}catch(e){msg(e.message,true);b.disabled=false;}};
          w.appendChild(cm);w.appendChild(b);return w;}]]);
      card.appendChild(t);box.appendChild(card);});
  }catch(e){box.textContent=e.message;box.className='err';}
}
function audiencePick(it){
  // Zielgruppen nur einschr\u00e4nken (Haken entfernen); erweitern geht nur f\u00fcr Admins \u00fcber die API.
  if((it.kind==='connector'||it.kind==='access')&&it.personal)return null;
  const list=it.audience||[];
  const node=el('div',null,'small');node.appendChild(el('div',list.length?'Zielgruppen (Haken entfernen, um einzuschr\u00e4nken):':'Zielgruppen: keine','muted'));
  const box=el('div',null,'groups');const boxes=[];
  list.forEach(function(a){const l=el('label');const i=el('input');i.type='checkbox';i.checked=true;l.appendChild(i);
    l.appendChild(document.createTextNode(a.name+(a.type==='team'?' (Team)':'')));box.appendChild(l);boxes.push([i,a]);});
  node.appendChild(box);
  return {node:node,selected:function(){if(boxes.every(function(x){return x[0].checked;}))return null;
    return boxes.filter(function(x){return x[0].checked;}).map(function(x){return {type:x[1].type,id:x[1].id};});}};
}
async function loadStatus(){
  document.getElementById('st-health').textContent=P+'/api/health';
  const box=document.getElementById('st-box');
  try{const d=await api('/admin/status');box.textContent='';box.className='';
    const dl=el('dl',null,'kv small');
    kv(dl,'Status',el('span',d.status,d.status==='ok'?'ok':d.status==='warning'?'warn':'err'));
    kv(dl,'Version',d.version);kv(dl,'Code (SHA-256)',el('span',d.code_sha256||'\u2013','hash'));
    kv(dl,'Guard',d.guard);kv(dl,'Function aktiv',d.function_active?'ja':'nein');
    kv(dl,'Freigaben in Bearbeitung',String(d.approving));kv(dl,'Modelle teilen',d.share_mode==='copy'?'gepr\u00fcfte Kopie':'Original freigeben');
    kv(dl,'Aufbewahrung',d.retention_days?d.retention_days+' Tage':'unbegrenzt');if(d.schema_error)kv(dl,'Schema',el('span',d.schema_error,'err'));kv(dl,'Ge\u00e4nderte geteilte Objekte',d.share_drift_action==='revoke'?'Freigabe entziehen':'nur melden');
    box.appendChild(dl);
    (d.problems||[]).forEach(function(p){box.appendChild(el('div',HEALTH[p]||p,'err small'));});
    (d.warnings||[]).forEach(function(p){box.appendChild(el('div',HEALTH[p]||p,'warn small'));});
    if(d.valves_error)box.appendChild(el('pre',d.valves_error,'code'));
    box.appendChild(el('h2','Rechte-Policy'));
    const pol=d.policy;
    box.appendChild(el('p',pol?('Zuletzt gepr\u00fcft: '+fmt(pol.checked_at)+' \u2013 '+pol.violations.length+' Abweichung(en)'):'Noch nicht gepr\u00fcft.','muted small'));
    if(pol&&pol.violations.length){const t=el('div');render(t,pol.violations,[['Bereich',function(x){return x.scope;}],['Recht',function(x){return x.permission;}],['Regel',function(x){return x.rule;}]]);box.appendChild(t);}
    const b=el('button','Rechte jetzt pr\u00fcfen','sec');b.onclick=async function(){b.disabled=true;try{await api('/admin/policy-check',{method:'POST'});loadStatus();}catch(e){msg(e.message,true);b.disabled=false;}};
    const mb=el('button','Wartung jetzt ausf\u00fchren','sec');mb.style.marginLeft='6px';mb.onclick=async function(){mb.disabled=true;try{const r=await api('/admin/maintenance',{method:'POST'});msg('Wartung: '+JSON.stringify(r));loadStatus();}catch(e){msg(e.message,true);mb.disabled=false;}};
    const pp=el('p');pp.appendChild(b);pp.appendChild(mb);box.appendChild(pp);
    if(d.maintenance)box.appendChild(el('div','Letzte Wartung: '+fmt(d.maintenance.at),'muted small'));
  }catch(e){box.textContent=e.message;box.className='err';}
}
async function loadItems(){
  const d=await api('/my-items');items=d.items;const s=document.getElementById('sh-item');s.textContent='';
  document.getElementById('sh-title').textContent=(me.share_types.indexOf('skill')>=0?'Modell oder Skill':'Modell')+' freigeben';
  if(me.share_mode==='copy')document.getElementById('sh-intro').textContent='Ver\u00f6ffentlicht wird eine gepr\u00fcfte Kopie Ihres Modells mit dem Stand beim Antrag. Ihr Original bleibt privat und Sie k\u00f6nnen weiter daran arbeiten. \u00c4nderungen ver\u00f6ffentlichen Sie mit einem neuen Antrag.';
  const shareable=items.filter(function(i){return i.shareable;});
  if(!shareable.length){const o=el('option','Keine eigenen freigebbaren Objekte vorhanden');o.value='';s.appendChild(o);}
  ['model','skill'].forEach(function(t){const g=el('optgroup');g.label=t==='model'?'Modelle':'Skills';
    shareable.filter(function(i){return i.type===t;}).forEach(function(i){const o=el('option',i.name);o.value=i.type+':'+i.id;g.appendChild(o);});
    if(g.children.length)s.appendChild(g);});
  showCurrent();
  const src=document.getElementById('sk-source');src.textContent='';
  const own=items.filter(function(i){return i.type==='skill';});
  own.forEach(function(i){const o=el('option',i.name+' ('+i.id+')');o.value=i.id;src.appendChild(o);});
  document.getElementById('sk-src-own').disabled=!own.length;
  if(!own.length){document.getElementById('sk-src-paste').checked=true;}
  skillMode();
}
function skillMode(){
  const own=document.getElementById('sk-src-own').checked;
  document.getElementById('sk-own-box').hidden=!own;document.getElementById('sk-paste-box').hidden=own;
  document.getElementById('sk-content').required=!own;
  if(own)prefillFromSource();
}
function prefillFromSource(){
  const id=val('sk-source');const it=items.find(function(i){return i.type==='skill'&&i.id===id;});if(!it)return;
  document.getElementById('sk-id').value=it.id+'-freigabe';document.getElementById('sk-name').value=it.name+' (freigegeben)';
}
function skillBody(){
  const own=document.getElementById('sk-src-own').checked;
  return own?{source_skill_id:val('sk-source')}:{content:document.getElementById('sk-content').value};
}
document.getElementById('sk-src-own').addEventListener('change',skillMode);
document.getElementById('sk-src-paste').addEventListener('change',skillMode);
document.getElementById('sk-source').addEventListener('change',prefillFromSource);
function showCurrent(){
  const v=document.getElementById('sh-item').value;const it=items.find(function(i){return i.type+':'+i.id===v;});
  const box=document.getElementById('sh-current');
  if(!it){box.textContent='';return;}
  if(it.type==='model'&&me.share_mode==='copy'){
    if(it.blocked){box.textContent='Nicht freigebbar: '+it.blocked;return;}
    box.textContent=it.published?('Ver\u00f6ffentlicht als '+it.published.id+', Version '+(it.published.version||1)+', freigegeben f\u00fcr: '+(audText(it.published.audience)||'niemanden')+'. Ein neuer Antrag ver\u00f6ffentlicht Ihren aktuellen Stand als n\u00e4chste Version.'):'Noch nicht ver\u00f6ffentlicht. Ihr Original bleibt privat.';
    return;}
  box.textContent='Aktuell freigegeben f\u00fcr: '+(it.public?'alle':(audText(it.audience)||'niemanden (privat)'));
}
document.getElementById('sh-item').addEventListener('change',showCurrent);
function accessText(a){
  if(a.public)return 'alle';if(a.admins_only)return 'nur Admins';
  const p=[];if(a.groups.length)p.push('Gruppen: '+a.groups.join(', '));if(a.other_groups)p.push((a.groups.length?'+ ':'')+a.other_groups+(a.other_groups===1?' weitere Gruppe':' weitere Gruppen'));if(a.persons)p.push(a.persons+(a.persons===1?' Einzelperson':' Einzelpersonen'));
  return p.join(' \u00b7 ');
}
function kv(dl,k,v){if(v==null||v==='')return;dl.appendChild(el('dt',k));const dd=el('dd');if(v instanceof Node)dd.appendChild(v);else dd.textContent=v;dl.appendChild(dd);}
async function loadConnectors(){
  const box=document.getElementById('cn-list');
  try{const d=await api('/connectors');conns=d.items;
    if(!d.persistent)msg('Hinweis: ENABLE_PERSISTENT_CONFIG ist aus \u2013 Zugriffsantr\u00e4ge k\u00f6nnen nicht gespeichert werden.',true);
    renderConnectors();}catch(e){box.textContent=e.message;box.className='err';}
}
function renderConnectors(){
  const box=document.getElementById('cn-list');box.textContent='';box.className='';
  const q=val('cn-q').toLowerCase(),onlyMine=document.getElementById('cn-mine').checked,onlyModels=document.getElementById('cn-models').checked;
  const list=conns.filter(function(c){
    if(onlyMine&&!c.my_access)return false;if(onlyModels&&!c.models.length&&!c.hidden_models)return false;
    if(!q)return true;
    return [c.name,c.description,c.key].concat(c.models.map(function(m){return m.name;})).join(' ').toLowerCase().indexOf(q)>=0;});
  box.appendChild(el('p',list.length+' von '+conns.length+' Konnektoren','muted small'));
  list.forEach(function(c){box.appendChild(connectorCard(c));});
  if(focusConn){const k=focusConn;focusConn='';const card=[...box.querySelectorAll('[data-key]')].find(function(n){return n.dataset.key===k;});
    if(card){const d=card.querySelector('details.req');if(d)d.open=true;card.scrollIntoView({block:'start'});
      const c=conns.find(function(x){return x.key===k;});if(c)document.getElementById('cn-q').value=c.name;}}
}
function connectorCard(c){
  const card=el('div',null,'card');card.dataset.key=c.key;const head=el('div');
  head.appendChild(el('span',CTYPE[c.type]||c.type,'badge'));head.appendChild(el('strong',c.name));
  if(!c.enabled)head.appendChild(el('span','deaktiviert','chip muted'));
  else if(c.my_access)head.appendChild(el('span','nutzbar','chip ok'));
  else if(c.pending)head.appendChild(el('span','Antrag offen','chip warn'));
  else head.appendChild(el('span','kein Zugriff','chip muted'));
  card.appendChild(head);
  if(c.description)card.appendChild(el('div',c.description,'small'));
  const dl=el('dl',null,'kv small');
  kv(dl,'Anmeldung',c.auth_label+(c.personal_login?' \u2013 beim ersten Aufruf meldet man sich selbst beim Dienst an':''));
  kv(dl,'Zugriff',accessText(c.access));
  let models=c.models.map(function(m){return m.name+(m.base?' (Basismodell)':'');}).join(', ');
  if(c.hidden_models)models+=(models?' + ':'')+c.hidden_models+' weitere ohne Ihren Zugriff';
  kv(dl,'In Modellen',models||'in keinem Modell hinterlegt \u2013 bei Zugriff im Chat \u00fcber das Werkzeug-Men\u00fc zuschaltbar');
  kv(dl,'Anbindung',c.meta.route_label);kv(dl,'Verantwortlich',c.meta.owner);kv(dl,'Datenklasse',c.meta.data_class);kv(dl,'Hinweise',c.meta.notes);
  if(c.url!==undefined){kv(dl,'URL (nur Admins)',c.url+(c.path?' \u00b7 '+c.path:''));kv(dl,'Katalog-Schl\u00fcssel',c.key);
    if(c.meta.hidden)kv(dl,'Sichtbarkeit','im Katalog nur f\u00fcr Personen mit Zugriff sichtbar');}
  card.appendChild(dl);
  if(!c.my_access&&c.enabled&&c.models.length)card.appendChild(el('div','In den genannten Modellen wird dieser Konnektor ohne Zugriff stillschweigend \u00fcbersprungen.','warn small'));
  if(c.pending)card.appendChild(el('div','Ihr Antrag l\u00e4uft. Den Stand sehen Sie unter \u201eMeine Antr\u00e4ge\u201c.','muted small'));
  else if(c.requestable)card.appendChild(requestForm(c));
  else if(!c.my_access&&c.not_requestable_reason)card.appendChild(el('div',c.not_requestable_reason,'muted small'));
  if(me.is_admin_reviewer)card.appendChild(metaForm(c));
  return card;
}
function requestForm(c){
  const groups=me.audiences.filter(function(a){return a.type==='group';});
  if(c.my_access&&!groups.length)return el('span');
  const d=el('details',null,'req');d.appendChild(el('summary',c.my_access?'F\u00fcr eine Gruppe beantragen':'Zugriff beantragen'));
  const f=el('form');const name='cn-for-'+c.key;
  const opt=function(value,text,checked){const l=el('label');l.style.fontWeight='400';const i=el('input');i.type='radio';i.name=name;i.value=value;i.checked=checked;l.appendChild(i);l.appendChild(document.createTextNode(' '+text));return l;};
  const gbox=el('div',null,'groups');
  groups.forEach(function(g){const l=el('label');const i=el('input');i.type='checkbox';i.value=g.id;l.appendChild(i);l.appendChild(document.createTextNode(g.name));gbox.appendChild(l);});
  if(!c.my_access)f.appendChild(opt('me','f\u00fcr mich',true));
  if(groups.length){f.appendChild(opt('groups','f\u00fcr Gruppen, in denen ich Mitglied bin',c.my_access));f.appendChild(gbox);}
  gbox.hidden=!c.my_access;
  f.addEventListener('change',function(){const r=f.querySelector('input[type=radio]:checked');gbox.hidden=!r||r.value!=='groups';});
  f.appendChild(el('label','Begr\u00fcndung'));const j=el('textarea');j.required=true;j.placeholder='Wof\u00fcr wird der Konnektor ben\u00f6tigt?';f.appendChild(j);
  const b=el('button','Antrag stellen');b.type='submit';const p=el('p');p.appendChild(b);f.appendChild(p);
  f.addEventListener('submit',async function(ev){ev.preventDefault();
    const r=f.querySelector('input[type=radio]:checked');const forGroups=r&&r.value==='groups';
    const aud=forGroups?Array.prototype.map.call(gbox.querySelectorAll('input:checked'),function(i){return {type:'group',id:i.value};}):[];
    if(forGroups&&!aud.length){msg('Bitte mindestens eine Gruppe w\u00e4hlen.',true);return;}
    b.disabled=true;
    try{await api('/requests',{method:'POST',body:JSON.stringify({kind:'connector',connector_key:c.key,justification:j.value,audience:aud})});
      msg('Antrag eingereicht.');loadConnectors();}catch(e){msg(e.message,true);b.disabled=false;}});
  d.appendChild(f);return d;
}
function metaForm(c){
  const d=el('details',null,'req');d.appendChild(el('summary','Katalogangaben bearbeiten (Admin)'));
  const f=el('form');const m=c.meta;
  const field=function(label,node){f.appendChild(el('label',label));f.appendChild(node);return node;};
  const route=el('select');[['','\u2013'],['direct','direkt'],['litellm','\u00fcber LiteLLM'],['other','sonstige']].forEach(function(o){const x=el('option',o[1]);x.value=o[0];x.selected=(m.route||'')===o[0];route.appendChild(x);});
  field('Anbindung',route);
  const inp=function(v){const i=el('input');i.type='text';i.value=v||'';return i;};
  const owner=field('Verantwortlich',inp(m.owner)),dc=field('Datenklasse',inp(m.data_class));
  const notes=field('Hinweise f\u00fcr Nutzende',el('textarea'));notes.value=m.notes||'';
  const chk=function(text,v){const l=el('label');l.style.fontWeight='400';const i=el('input');i.type='checkbox';i.checked=v;l.appendChild(i);l.appendChild(document.createTextNode(' '+text));f.appendChild(l);return i;};
  const req=chk('Zugriffsantr\u00e4ge erlauben',m.requestable!==false),hid=chk('im Katalog verbergen (nur f\u00fcr Personen mit Zugriff sichtbar)',!!m.hidden);
  const kw=field('Suchbegriffe f\u00fcr den Chat-Hinweis (kommagetrennt, z. B. Kundendaten, Angebote)',inp(m.keywords));
  const ch=chk('im Chat erkennen (Hinweis, wenn jemand ohne Zugriff danach fragt)',m.chat_hint!==false);
  const b=el('button','Speichern');b.type='submit';const p=el('p');p.appendChild(b);f.appendChild(p);
  f.addEventListener('submit',async function(ev){ev.preventDefault();b.disabled=true;
    try{await api('/connectors/meta',{method:'PUT',body:JSON.stringify({key:c.key,route:route.value,owner:owner.value,data_class:dc.value,notes:notes.value,requestable:req.checked,hidden:hid.checked,keywords:kw.value,chat_hint:ch.checked})});
      msg('Katalogangaben gespeichert.');loadConnectors();}catch(e){msg(e.message,true);b.disabled=false;}});
  d.appendChild(f);return d;
}
['cn-q','cn-mine','cn-models'].forEach(function(id){document.getElementById(id).addEventListener('input',renderConnectors);document.getElementById(id).addEventListener('change',renderConnectors);});
async function submit(body,form){try{await api('/requests',{method:'POST',body:JSON.stringify(body)});form.reset();msg('Antrag eingereicht.');return true;}catch(e){msg(e.message,true);return false;}}
document.getElementById('f-knowledge').addEventListener('submit',function(ev){ev.preventDefault();
  submit({kind:'knowledge',name:val('kb-name'),description:val('kb-desc'),justification:val('kb-just'),audience:picked('knowledge')},ev.target);});
document.getElementById('f-share').addEventListener('submit',function(ev){ev.preventDefault();
  const p=val('sh-item').split(':');submit({kind:'share',target_type:p[0],target_id:p.slice(1).join(':'),justification:val('sh-just'),audience:picked('share')},ev.target).then(loadItems);});
document.getElementById('f-tool').addEventListener('submit',function(ev){ev.preventDefault();
  submit({kind:'tool',tool_id:val('tl-id'),name:val('tl-name'),description:val('tl-desc'),justification:val('tl-just'),content:document.getElementById('tl-code').value,audience:picked('tool')},ev.target)
  .then(function(ok){if(ok)document.getElementById('tl-analysis').textContent='';});});
document.getElementById('tl-check').addEventListener('click',async function(){
  const box=document.getElementById('tl-analysis');box.textContent='pr\u00fcfe\u2026';
  try{const a=await api('/tools/analyze',{method:'POST',body:JSON.stringify({content:document.getElementById('tl-code').value})});box.textContent='';box.appendChild(analysisNode(a));}
  catch(e){box.textContent=e.message;box.className='err small';}});
document.getElementById('f-skill').addEventListener('submit',function(ev){ev.preventDefault();
  submit(Object.assign({kind:'skill',skill_id:val('sk-id'),name:val('sk-name'),description:val('sk-desc'),justification:val('sk-just'),audience:picked('skill')},skillBody()),ev.target)
  .then(function(ok){if(ok){document.getElementById('sk-analysis').textContent='';loadItems();}});});
document.getElementById('sk-check').addEventListener('click',async function(){
  const box=document.getElementById('sk-analysis');box.textContent='pr\u00fcfe\u2026';box.className='small';
  try{const a=await api('/skills/analyze',{method:'POST',body:JSON.stringify(skillBody())});box.textContent='';box.appendChild(analysisNode(a));}
  catch(e){box.textContent=e.message;box.className='err small';}});
function val(id){return document.getElementById(id).value;}
// ---- Katalog „Plugins“ (ab 2.0): Suche, Details, Hinzufügen; Pflege für Anbieter und Admins ----
const STATE_LABEL={available:'verfügbar',added:'hinzugefügt',requested:'beantragt'};
const CSTATUS={draft:'Entwurf',published:'veröffentlicht',deprecated:'abgekündigt'};
let catTimer=null,catAdmin=null,catEdit=null;
function fillSelect(id,opts,allLabel){
  const s=document.getElementById(id),cur=s.value;s.textContent='';
  if(allLabel!=null){const o0=el('option',allLabel);o0.value='';s.appendChild(o0);}
  opts.forEach(function(x){const o=el('option',x[1]);o.value=x[0];s.appendChild(o);});
  s.value=cur;if(s.value!==cur&&s.options.length)s.selectedIndex=0;
}
function stateChip(st){return el('span',STATE_LABEL[st]||'',st==='added'?'chip ok':st==='requested'?'chip warn':'chip muted');}
function inline(node,text){
  text.split(/(\*\*[^*]+\*\*)/).forEach(function(part){
    if(/^\*\*[^*]+\*\*$/.test(part))node.appendChild(el('strong',part.slice(2,-2)));else if(part)node.appendChild(document.createTextNode(part));});
  return node;
}
function mdNode(text){
  // Kleine, sichere Teilmenge von Markdown: Absätze, Listen, Überschriften, **fett**. Nur Textknoten.
  const w=el('div',null,'md');let list=null,para=null;
  (text||'').split('\n').forEach(function(line){
    const t=line.trim();
    if(!t){list=para=null;return;}
    const li=/^[-*]\s+(.*)$/.exec(t);
    if(li){para=null;if(!list){list=el('ul');w.appendChild(list);}list.appendChild(inline(el('li'),li[1]));return;}
    list=null;
    const h=/^#{1,6}\s+(.*)$/.exec(t);
    if(h){para=null;w.appendChild(inline(el('h3'),h[1]));return;}
    if(para){para.appendChild(document.createTextNode(' '));inline(para,t);return;}
    para=inline(el('p'),t);w.appendChild(para);
  });
  return w;
}
function tile(it){
  const b=el('button',null,'tile');b.type='button';
  const top=el('div',null,'tile-top');top.appendChild(el('span',it.type_label,'badge'));top.appendChild(stateChip(it.state));b.appendChild(top);
  b.appendChild(el('strong',it.title));
  if(it.summary)b.appendChild(el('span',it.summary,'muted sum'));
  const foot=[it.category,it.provider?'Anbieter: '+it.provider:''].filter(Boolean).join(' · ');
  if(foot)b.appendChild(el('span',foot,'muted small'));
  b.onclick=function(){openEntry(it.id);};return b;
}
async function loadCatalog(page){
  const q=document.getElementById('pl-q').value.trim(),t=document.getElementById('pl-type').value,cat=document.getElementById('pl-cat').value;
  const list=document.getElementById('pl-list');
  try{
    const d=await api('/catalog?q='+encodeURIComponent(q)+'&type='+encodeURIComponent(t)+'&category='+encodeURIComponent(cat)+'&page='+page+'&per_page=48');
    fillSelect('pl-type',d.types.map(function(x){return [x.id,x.label+' ('+x.count+')'];}),'Alle Arten');
    fillSelect('pl-cat',d.categories.map(function(x){return [x,x];}),'Alle Kategorien');
    if(page===1){list.textContent='';list.className='tiles';}else{const old=list.querySelector('.more');if(old)old.remove();}
    if(!d.items.length&&page===1){list.appendChild(el('p',q||t||cat?'Keine Treffer.':'Noch keine Einträge im Katalog.','muted'));return;}
    d.items.forEach(function(it){list.appendChild(tile(it));});
    if(d.total>d.page*d.per_page){const b=el('button','Weitere laden ('+(d.total-d.page*d.per_page)+')','sec more');b.type='button';b.onclick=function(){loadCatalog(d.page+1);};list.appendChild(b);}
  }catch(e){list.textContent=e.message;list.className='err';}
}
function closeEntry(){document.getElementById('pl-detail').hidden=true;document.getElementById('pl-browse').hidden=false;}
function objectKv(dl,d){
  const o=d.object||{};
  if(!o.exists){kv(dl,'Objekt',el('span','existiert nicht mehr','err'));return;}
  if(d.item_type==='model'){kv(dl,'Basismodell',o.base_model_id);kv(dl,'Konnektoren',(o.connectors||[]).join(', ')||'keine');kv(dl,'Wissensdatenbanken',(o.knowledge||[]).join(', ')||'keine');}
  if(d.item_type==='prompt')kv(dl,'Befehl im Chat',o.command);
  if(d.item_type==='connector'){
    kv(dl,'Typ',CTYPE[o.type]||o.type);
    kv(dl,'Anmeldung',(o.auth_label||'')+(o.personal_login?' – beim ersten Aufruf melden Sie sich selbst beim Dienst an':''));
    const m=o.meta||{};kv(dl,'Anbindung',m.route_label);kv(dl,'Verantwortlich',m.owner);kv(dl,'Datenklasse',m.data_class);kv(dl,'Hinweise',m.notes);}
  if(o.description&&!d.description)kv(dl,'Beschreibung',o.description);
}
function installNode(d){
  const w=el('div',null,'card');
  if(!d.install.possible){w.appendChild(el('p',d.install.reason||'Hinzufügen ist nicht möglich.','muted'));return w;}
  if(d.state==='requested'){w.appendChild(el('p','Ihr Antrag läuft. Sie werden über die Entscheidung informiert, den Stand sehen Sie unter „Meine Anträge“.','muted'));return w;}
  const forMe=d.state!=='added';
  const auds=d.install.audiences||[];  // nur Zielgruppen, die den Eintrag sehen dürfen (vom Server, S01)
  w.appendChild(el('strong',forMe?'Hinzufügen':'Für Gruppen beantragen'));
  const teams=!(d.install.groups_only||d.install.groups_limited);
  if(!forMe)w.appendChild(el('p','Sie haben bereits Zugriff. Zusätzlich können Sie ihn für eigene Gruppen'+(teams?' oder Teams':'')+' beantragen.','muted small'));
  if(d.install.groups_limited&&auds.length)w.appendChild(el('p','Der Eintrag ist nur für bestimmte Gruppen sichtbar. Beantragen lässt er sich nur für diese.','muted small'));
  if(!forMe&&!auds.length){w.appendChild(el('p','Sie sind in keiner Gruppe.','muted small'));return w;}
  const opts=el('div',null,'groups'),gbox=el('div',null,'groups');gbox.hidden=forMe;
  const radio=function(val,label,checked){const l=el('label');const i=el('input');i.type='radio';i.name='pl-for';i.value=val;i.checked=checked;
    i.onchange=function(){gbox.hidden=val==='me';};l.appendChild(i);l.appendChild(document.createTextNode(' '+label));opts.appendChild(l);};
  if(forMe){radio('me','nur für mich',true);if(auds.length)radio('groups','für Gruppen'+(teams?' / Teams':''),false);w.appendChild(opts);}
  auds.forEach(function(a){const l=el('label');const i=el('input');i.type='checkbox';i.value=a.type+':'+a.id;l.appendChild(i);
    l.appendChild(document.createTextNode(a.name+(a.type==='team'?' (Team)':'')));gbox.appendChild(l);});
  w.appendChild(gbox);
  const lab=el('label','Wofür brauchen Sie es? *');lab.htmlFor='pl-just';const ta=el('textarea');ta.id='pl-just';ta.maxLength=2000;
  w.appendChild(lab);w.appendChild(ta);
  const note=el('div',null,'small');const b=el('button',forMe?'Hinzufügen beantragen':'Für Gruppen beantragen');b.type='button';
  b.onclick=async function(){
    const audience=gbox.hidden?[]:Array.prototype.map.call(gbox.querySelectorAll('input:checked'),function(i){const p=i.value.split(':');return {type:p[0],id:p.slice(1).join(':')};});
    if(!gbox.hidden&&!audience.length){note.textContent='Bitte mindestens eine Gruppe wählen.';note.className='err small';return;}
    if(!ta.value.trim()){note.textContent='Bitte kurz begründen.';note.className='err small';return;}
    b.disabled=true;
    try{await api('/catalog/'+encodeURIComponent(d.id)+'/install',{method:'POST',body:JSON.stringify({justification:ta.value,audience:audience})});
      await openEntry(d.id);msg('Antrag eingereicht. Die Anbieter entscheiden, Sie werden informiert.');}
    catch(e){note.textContent=e.message;note.className='err small';b.disabled=false;}};
  const p=el('p');p.appendChild(b);w.appendChild(p);w.appendChild(note);return w;
}
async function openEntry(id){
  const box=document.getElementById('pl-detail');document.getElementById('pl-browse').hidden=true;box.hidden=false;box.className='';box.textContent='lädt…';
  try{const d=await api('/catalog/'+encodeURIComponent(id));box.textContent='';
    const back=el('button','← zurück zur Übersicht','sec');back.type='button';back.onclick=function(){closeEntry();loadCatalog(1);};box.appendChild(back);
    box.appendChild(el('h2',d.title));
    const meta=el('div');meta.appendChild(el('span',d.type_label,'badge'));meta.appendChild(stateChip(d.state));
    if(d.status!=='published')meta.appendChild(el('span',CSTATUS[d.status]||d.status,'chip warn'));box.appendChild(meta);
    if(d.summary)box.appendChild(el('p',d.summary));
    if(d.description)box.appendChild(mdNode(d.description));
    const dl=el('dl',null,'kv small');
    kv(dl,'Kategorie',d.category);kv(dl,'Schlagworte',(d.tags||[]).join(', '));kv(dl,'Anbieter',d.provider||'zentrale Freigabe');
    kv(dl,'Version',d.version);kv(dl,'Aktualisiert',fmt(d.updated_at));objectKv(dl,d);box.appendChild(dl);
    box.appendChild(el('p','Was Hinzufügen bewirkt: '+d.effect+' Sie erhalten Lesezugriff, kopiert oder installiert wird nichts.','small'));
    box.appendChild(installNode(d));
    if(d.can_maintain&&me.catalog.provider){const eb=el('button','Eintrag bearbeiten','sec');eb.type='button';eb.onclick=function(){show('catalog');editEntry(d);};box.appendChild(eb);}
  }catch(e){box.textContent=e.message;box.className='err';}
}
document.getElementById('pl-q').addEventListener('input',function(){clearTimeout(catTimer);catTimer=setTimeout(function(){loadCatalog(1);},250);});
document.getElementById('pl-type').addEventListener('change',function(){loadCatalog(1);});
document.getElementById('pl-cat').addEventListener('change',function(){loadCatalog(1);});

let catBuilt=false;
async function ensureCatAdmin(force){
  // Daten neu laden; Auswahlfelder und Gruppen nur einmal bauen, damit ein offenes Formular seinen Stand behält.
  if(catAdmin&&!force)return catAdmin;
  catAdmin=await api('/admin/catalog');
  const dlc=document.getElementById('ct-cats');dlc.textContent='';catAdmin.categories.forEach(function(x){const o=el('option');o.value=x;dlc.appendChild(o);});
  if(catBuilt)return catAdmin;
  catBuilt=true;
  fillSelect('ct-type',catAdmin.types.map(function(x){return [x.id,x.label];}));
  fillSelect('ct-provider',catAdmin.provider_groups.map(function(x){return [x.id,x.name];}),catAdmin.provider_required?null:'keine (zentrale Freigabe)');
  const g=document.getElementById('ct-groups');g.textContent='';
  catAdmin.groups.forEach(function(x){const l=el('label');const i=el('input');i.type='checkbox';i.value=x.id;l.appendChild(i);l.appendChild(document.createTextNode(x.name));g.appendChild(l);});
  return catAdmin;
}
async function loadCatAdmin(){
  const box=document.getElementById('ct-list');
  try{await ensureCatAdmin(true);box.textContent='';box.className='';
    render(box,catAdmin.items,[
      ['Titel',function(x){return x.title;}],
      ['Art',function(x){return x.type_label;}],
      ['Status',function(x){if(x.review_reason){const r=el('span','neu prüfen','err');r.title=x.review_reason;return r;}
        return el('span',CSTATUS[x.status]||x.status,x.status==='published'?'ok':x.status==='draft'?'muted':'warn');}],
      ['Anbieter',function(x){return x.provider||'zentral';}],
      ['Sichtbar für',function(x){return x.visibility_names.join(', ')||'niemanden';}],
      ['Geändert',function(x){return fmt(x.updated_at);}],
      ['',function(x){const w=el('div');
        const b=el('button','bearbeiten','sec');b.type='button';
        b.onclick=async function(){try{editEntry(await api('/catalog/'+encodeURIComponent(x.id)));}catch(e){msg(e.message,true);}};
        const del=el('button','löschen','danger');del.type='button';del.style.marginLeft='6px';
        del.onclick=async function(){
          if(!del.dataset.sure){del.dataset.sure='1';del.textContent='wirklich löschen?';return;}
          del.disabled=true;try{await api('/admin/catalog/'+encodeURIComponent(x.id),{method:'DELETE'});msg('Eintrag gelöscht. Erteilte Zugriffe bleiben bestehen.');loadCatAdmin();}
          catch(e){msg(e.message,true);del.disabled=false;}};
        w.appendChild(b);w.appendChild(del);return w;}]]);
  }catch(e){box.textContent=e.message;box.className='err';}
}
function catVis(groups){
  const all=!groups||groups.indexOf('*')>=0;document.getElementById('ct-vis-all').checked=all;document.getElementById('ct-vis-groups').checked=!all;
  document.getElementById('ct-groups').hidden=all;
  document.querySelectorAll('#ct-groups input').forEach(function(i){i.checked=!all&&groups.indexOf(i.value)>=0;});
}
async function loadCandidates(){
  const s=document.getElementById('ct-object');s.textContent='';s.appendChild(el('option','lädt…'));
  try{const d=await api('/admin/catalog/candidates?type='+encodeURIComponent(document.getElementById('ct-type').value));s.textContent='';
    if(!d.items.length){const o=el('option','keine aufnehmbaren Objekte');o.value='';s.appendChild(o);}
    d.items.forEach(function(x){const o=el('option',x.name+(x.name!==x.id?' ('+x.id+')':''));o.value=x.id;o.dataset.name=x.name;s.appendChild(o);});
    nameFromObject();
  }catch(e){s.textContent='';msg(e.message,true);}
}
function nameFromObject(){
  const s=document.getElementById('ct-object'),n=document.getElementById('ct-name'),o=s.options[s.selectedIndex];
  if(o&&o.dataset.name&&!n.dataset.touched)n.value=o.dataset.name;
}
async function newEntry(){
  await ensureCatAdmin();catEdit=null;const f=document.getElementById('f-cat');f.reset();f.hidden=false;
  document.getElementById('ct-head').textContent='Neuer Eintrag';delete document.getElementById('ct-name').dataset.touched;
  document.getElementById('ct-review').hidden=true;document.getElementById('ct-reconfirm-l').hidden=true;
  document.getElementById('ct-type').disabled=false;document.getElementById('ct-object').disabled=false;
  if(catAdmin.provider_groups.length)document.getElementById('ct-provider').value=catAdmin.provider_required?catAdmin.provider_groups[0].id:'';
  catVis(['*']);await loadCandidates();f.scrollIntoView({block:'start'});
}
async function editEntry(d){
  await ensureCatAdmin();catEdit=d;const f=document.getElementById('f-cat');f.reset();f.hidden=false;
  document.getElementById('ct-head').textContent='Eintrag bearbeiten';
  const t=document.getElementById('ct-type'),o=document.getElementById('ct-object');t.value=d.item_type;t.disabled=true;
  o.textContent='';const opt=el('option',((d.object||{}).name||d.object_id)+' ('+d.object_id+')');opt.value=d.object_id;o.appendChild(opt);o.disabled=true;
  const n=document.getElementById('ct-name');n.value=d.title;n.dataset.touched='1';
  document.getElementById('ct-version').value=d.version||'';document.getElementById('ct-summary').value=d.summary||'';
  document.getElementById('ct-desc').value=d.description||'';document.getElementById('ct-cat').value=d.category||'';
  document.getElementById('ct-tags').value=(d.tags||[]).join(', ');document.getElementById('ct-provider').value=d.provider_group_id||'';
  document.getElementById('ct-status').value=d.status;catVis(d.visibility||['*']);
  const rv=document.getElementById('ct-review');rv.hidden=!d.review_reason;
  rv.textContent=d.review_reason?'Neu prüfen: '+d.review_reason+' Der Eintrag ist ausgeblendet, bis jemand das Objekt prüft und mit dem Haken unten speichert.':'';
  document.getElementById('ct-reconfirm-l').hidden=false;f.scrollIntoView({block:'start'});
}
document.getElementById('ct-new').addEventListener('click',function(){newEntry();});
document.getElementById('ct-cancel').addEventListener('click',function(){document.getElementById('f-cat').hidden=true;catEdit=null;});
document.getElementById('ct-type').addEventListener('change',function(){loadCandidates();});
document.getElementById('ct-object').addEventListener('change',nameFromObject);
document.getElementById('ct-name').addEventListener('input',function(){this.dataset.touched='1';});
document.querySelectorAll('input[name="ct-vis"]').forEach(function(r){r.addEventListener('change',function(){document.getElementById('ct-groups').hidden=document.getElementById('ct-vis-all').checked;});});
document.getElementById('f-cat').addEventListener('submit',async function(ev){
  ev.preventDefault();
  const all=document.getElementById('ct-vis-all').checked;
  const groups=Array.prototype.map.call(document.querySelectorAll('#ct-groups input:checked'),function(i){return i.value;});
  if(!all&&!groups.length){msg('Bitte mindestens eine Gruppe wählen oder „alle“.',true);return;}
  const body={item_type:document.getElementById('ct-type').value,object_id:document.getElementById('ct-object').value,
    title:val('ct-name'),summary:val('ct-summary'),description:val('ct-desc'),category:val('ct-cat'),
    tags:val('ct-tags').split(',').map(function(x){return x.trim();}).filter(Boolean),
    provider_group_id:document.getElementById('ct-provider').value||'',visibility:all?['*']:groups,
    version:val('ct-version'),status:document.getElementById('ct-status').value,reconfirm:!!catEdit&&document.getElementById('ct-reconfirm').checked};
  if(!body.object_id){msg('Bitte ein Objekt wählen.',true);return;}
  try{
    if(catEdit)await api('/admin/catalog/'+encodeURIComponent(catEdit.id),{method:'PUT',body:JSON.stringify(body)});
    else await api('/admin/catalog',{method:'POST',body:JSON.stringify(body)});
    document.getElementById('f-cat').hidden=true;catEdit=null;msg('Eintrag gespeichert.');loadCatAdmin();
  }catch(e){msg(e.message,true);}
});
// Schrift, Textgröße und Farbschema wie in Open WebUI (ab 2.0). Im Overlay vom Elternfenster
// (gleiche Herkunft), sonst aus localStorage.theme und den UI-Einstellungen des Kontos.
function lookFont(v){v=typeof v==='string'?v.replace(/[\u0000-\u001f\u007f]/g,'').trim():'';
  if(v)document.documentElement.style.setProperty('--app-font-family','"'+v.replace(/\\/g,'\\\\').replace(/"/g,'\\"')+'"');}
function lookScale(v){const n=parseFloat(v);if(n>=0.5&&n<=3)document.documentElement.style.setProperty('--app-text-scale',String(n));}
function lookTheme(dark){document.documentElement.classList.add(dark?'dark':'light');}
async function look(){
  let src=null;try{if(EMBEDDED)src=window.parent.document.documentElement;}catch(e){}
  if(src){const cs=getComputedStyle(src),f=cs.getPropertyValue('--app-font-family').trim(),sc=cs.getPropertyValue('--app-text-scale').trim();
    if(f)document.documentElement.style.setProperty('--app-font-family',f);lookScale(sc);
    if(src.classList.contains('dark'))lookTheme(true);else if(src.classList.contains('light'))lookTheme(false);return;}
  let t='';try{t=localStorage.getItem('theme')||'';}catch(e){}
  if(t==='light')lookTheme(false);else if(t==='dark'||t==='oled-dark')lookTheme(true);
  try{const r=await fetch('/api/v1/users/user/settings',{credentials:'same-origin'});
    if(r.ok){const ui=((await r.json())||{}).ui||{};lookFont(ui.fontFamily);lookScale(ui.textScale);}}catch(e){}
}
look();
// Im Overlay aus der Seitenleiste (ab 2.0): kein Rücklink, Esc schließt das Overlay.
if(EMBEDDED){
  document.body.classList.add('embedded');
  document.addEventListener('keydown',function(e){if(e.key==='Escape')window.parent.postMessage({type:'wss-close'},location.origin);});
}
// Abmeldung bei Inaktivität (BROWSER_SESSION_IDLE_TIMEOUT): Open WebUI zählt nur Eingaben im
// eigenen Fenster, Eingaben im Portal sieht es nicht. Wie Open WebUI selbst höchstens alle 30 Sekunden melden und
// die anderen Fenster über den Kanal "webui-session" informieren. Ab- und Anmeldung in einem anderen Tab gelten auch hier.
(function(){
  const GAP=30000;let last=-Infinity,bc=null;
  try{bc=new BroadcastChannel('webui-session');
    bc.onmessage=function(e){if(e.data==='logout')relogin();else if(e.data==='login')location.reload();};}catch(e){}
  async function seen(ev){
    if(!ev.isTrusted||document.hidden)return;
    const now=performance.now();if(now-last<GAP)return;last=now;
    try{const r=await fetch('/api/v1/auths/sessions/activity',{method:'POST',credentials:'same-origin',cache:'no-store'});
      if(r.ok&&bc)bc.postMessage('activity');
    }catch(e){last=now-GAP+1000;}
  }
  ['pointerdown','keydown','wheel','touchmove'].forEach(function(t){window.addEventListener(t,seen,{capture:true,passive:true});});
})();
(async function(){
  try{me=await api('/me');tabs();audiencePickers();
    const first=me.enabled.knowledge?'knowledge':(me.enabled.share&&me.share_types.length)?'share':me.enabled.tool?'tool':me.enabled.skill?'skill':'mine';
    const plugins=!!document.querySelector('#tabs button[data-tab="plugins"]');
    // #connectors/<Schlüssel> (Karte im Chat, ab 2.0.0-phase1.2): Konnektor suchen und Antrag aufklappen
    const hp=location.hash.split('/'),h=hp[0];
    if(h==='#connectors'&&hp.length>1){try{focusConn=decodeURIComponent(hp.slice(1).join('/'));}catch(e){focusConn='';}document.getElementById('cn-q').value=focusConn;}
    // #plugins/<Eintrag> (Karte im Chat, ab 2.1.0): Details mit „Hinzufügen“ öffnen
    if(h==='#plugins'&&hp.length>1&&/^[A-Za-z0-9._~-]{1,100}$/.test(hp[1]))focusEntry=hp[1];
    show((h==='#plugins'||!h)&&plugins?'plugins':h==='#connectors'&&me.enabled.connector?'connectors':h==='#mine'?'mine':h==='#catalog'&&me.catalog.provider?'catalog':h==='#review'&&reviewer()?'review':h==='#status'&&me.is_admin?'status':h==='#recert'&&me.recert?'recert':first);
  }catch(e){msg(e.message,true);}
})();
})();
