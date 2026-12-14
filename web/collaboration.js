"use strict";
const $=id=>document.getElementById(id);
const base="/api/collaboration";
let members=[],capabilities=[],current=null,editing=null,records=[],policyLoad=0,workspaceZone=null;
function node(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e}
function option(v,t){const o=node("option",t);o.value=v;return o}
function button(text,handler){const b=node("button",text);b.type="button";b.onclick=()=>run(handler);return b}
function status(s){$("status").textContent=s}
async function api(path,method="GET",payload){const r=await fetch(base+path,{method,credentials:"same-origin",headers:{"X-Workspace-Request":"1","Content-Type":"application/json"},body:payload===undefined?undefined:JSON.stringify(payload)});const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:JSON.stringify(d.detail));return d}
async function run(fn){try{await fn()}catch(e){status(e.message)}}
function displayName(id){return id==="human"?"我":members.find(m=>m.id===id)?.name||id}
const kinds={"daily.goal":"每日目标","daily.calendar":"私人日历","daily.mood":"心情","daily.sticker":"贴纸","daily.note":"备注","shared.goal":"共同目标","shared.calendar":"共同日历","shared.message":"互相留言","shared.memory":"共同回忆","shared.focus":"专注时间","shared.report":"工作周报（成员撰写）"};
function selectMembers(el,includeHuman,all){const old=el.value;el.replaceChildren();if(all)el.append(option("all","共同视图"));if(includeHuman)el.append(option("human","我"));members.forEach(m=>el.append(option(m.id,m.name)));if([...el.options].some(o=>o.value===old))el.value=old}
async function loadMembers(){const d=await api("/members");members=d.items;capabilities=d.capabilities;const first=!workspaceZone;workspaceZone=d.timezone||null;$("mcp-url").value=d.mcp_url||"";$("copy-mcp-url").disabled=!d.mcp_url;if(first&&d.workspace_day){$("calendar-month").value=d.workspace_day.slice(0,7);$("summary-end").value=d.workspace_day;const start=new Date(d.workspace_day+"T12:00:00Z");start.setUTCDate(start.getUTCDate()-6);$("summary-start").value=start.toISOString().slice(0,10);if(!editing)form.elements.day.value=d.workspace_day}$("mode").textContent=d.mcp_enabled?"成员 MCP 已启用 · 项目、Studio、日常与共同空间":"成员 MCP 未启用 · 可管理成员与权限，AI 尚不能通过此入口访问。";["policy-member","record-owner","participants","daily-filter","summary-member"].forEach(id=>selectMembers($(id),id!=="policy-member",id==="daily-filter"));$("member-list").replaceChildren();members.forEach(m=>{const e=node("div",undefined,"entry");const head=node("h3",(m.avatar||"AI")+" · "+m.name);head.style.color=m.accent||"#8064AA";e.append(head,node("p",(m.enabled?"已启用":"已禁用")+" · "+m.id,"muted"),node("p",m.last_activity?"最近操作："+m.last_activity:"尚无真实操作记录","muted"),button("编辑外观",()=>editProfile(e,m)),button("配置权限",async()=>{show("policy");$("policy-member").value=m.id;await loadPolicy()}));$("member-list").append(e)});if(!members.length)$("member-list").append(node("p","还没有 AI 成员。","muted"));await loadPolicy()}
function editProfile(container,m){const old=container.querySelector("form");if(old){old.remove();return}const form=node("form"),n=node("input"),a=node("input"),color=node("input");n.value=m.name;n.required=true;n.maxLength=100;a.value=m.avatar||"AI";a.required=true;a.maxLength=12;color.type="color";color.value=m.accent||"#B59AD3";for(const [title,input] of [["显示名称",n],["头像文字或表情",a],["成员色彩",color]]){const label=node("label",title);label.append(input);form.append(label)}const save=node("button","保存外观");save.type="submit";form.append(save,button("取消",()=>form.remove()));form.onsubmit=e=>{e.preventDefault();run(async()=>{await api("/members/"+encodeURIComponent(m.id)+"/profile","PUT",{name:n.value,avatar:a.value,accent:color.value});await loadMembers();status("成员外观已保存")})};container.append(form)}
$("copy-mcp-url").onclick=()=>run(async()=>{if(!$("mcp-url").value)return;await navigator.clipboard.writeText($("mcp-url").value);status("MCP 地址已复制")});
$("new-member").onsubmit=e=>{e.preventDefault();run(async()=>{await api("/members","POST",{name:new FormData(e.target).get("name")});e.target.reset();await loadMembers();status("成员已创建，默认禁止访问")})}
function show(panel){document.querySelectorAll("main>section").forEach(e=>e.hidden=e.id!==panel);document.querySelectorAll("[data-panel]").forEach(b=>b.setAttribute("aria-current",String(b.dataset.panel===panel)))}
document.querySelectorAll("[data-panel]").forEach(b=>b.onclick=()=>{show(b.dataset.panel);if(b.dataset.panel==="daily")run(async()=>{await loadRecords();await loadCalendar()});if(b.dataset.panel==="review")run(loadReview)});
const policyUI=window.DaylightPolicy;
let policyScopes=[],scopeDraft=new Map(),selectedPreset=null,policySaving=false;
const readCapability=policyUI.read;
function scopeLabel(scope){return policyScopes.find(s=>s.key===scope)?.label||scope}
function rawRules(){return [...$("rules").children].map(row=>{const [cap,scope,mode]=row.querySelectorAll("select,input");return {capability:cap.value,scope:scope.value,mode:mode.value}})}
function addRule(r={}){
  const row=node("div",undefined,"rule"),cap=node("select"),scope=node("input"),mode=node("select");
  cap.setAttribute("aria-label","能力");scope.setAttribute("aria-label","资源范围");scope.setAttribute("list","resource-scopes");mode.setAttribute("aria-label","执行模式");
  capabilities.forEach(c=>cap.append(option(c,policyUI.capabilityLabel(c)+" · "+c)));
  cap.value=r.capability||capabilities[0];scope.value=r.scope||"self";
  [["deny","禁止访问"],["approval","需要审批"],["direct","直接执行"]].forEach(([v,t])=>mode.append(option(v,t)));mode.value=r.mode||"deny";
  row.append(cap,scope,mode,button("删除",()=>{row.remove();advancedChanged()}));$("rules").append(row);
}
function setRules(rules){$("rules").replaceChildren();rules.forEach(addRule)}
function advancedChanged(){if(scopeDraft.size)status("尚未应用的模块范围调整已取消；高级规则保留。");scopeDraft.clear();selectedPreset=null;renderPolicy()}
$("rules").addEventListener("change",advancedChanged);
$("daily-enabled").onchange=advancedChanged;
$("enabled").onchange=()=>{selectedPreset=null;renderPolicy()};
function moduleState(id,rules=rawRules()){return policyUI.describe(id,rules,capabilities,$("daily-enabled").checked)}
function scopeItems(id){
  const list=policyScopes.filter(s=>policyUI.validScope(id,s.key)&&s.key!=="*");
  if(id!=="studio")return list.map(s=>({...s,depth:0}));
  const byParent=new Map(),seen=new Set(),ordered=[];
  for(const s of list){const parent=s.parent_key||"studio:root";if(s.key==="studio:root")continue;if(!byParent.has(parent))byParent.set(parent,[]);byParent.get(parent).push(s)}
  function visit(s,depth){if(seen.has(s.key))return;seen.add(s.key);ordered.push({...s,depth:Math.min(depth,5)});for(const child of byParent.get(s.key)||[])visit(child,depth+1)}
  // Root is a broad grant, so only present it through the explicit all-files switch.
  for(const s of byParent.get("studio:root")||[])visit(s,0);
  for(const s of list)if(s.key!=="studio:root")visit(s,0);
  return ordered;
}
function replaceModule(m,mode,scopes,protect){
  const old=moduleState(m.id);
  if(old.legacy)throw Error("跨日常空间的自定义规则需先在高级设置中处理。");
  if(old.mode==="custom"&&!confirm("将 "+m.title+" 的自定义规则替换为普通模块授权？该模块原有例外将被移除。"))return false;
  const next=policyUI.compile(m.id,mode,scopes,protect,capabilities);
  setRules(policyUI.replaceGroup(m.id,rawRules(),next));
  if(m.id==="own")$("daily-enabled").checked=mode!=="deny";
  scopeDraft.delete(m.id);selectedPreset=null;renderPolicy();return true;
}
function makeScopeEditor(m,draft){
  const box=node("div",undefined,"permission-scope-editor");
  const note=node("p",m.id==="project"?"选择具体项目及其所属任务；创建新项目需要项目创建空间权限。":"选择文件夹会包含其现有及未来子文件。单独文件授权可能仍需要父目录或关联文件的查看权限。","muted");box.append(note);
  const allLabel=node("label"),all=node("input");all.type="checkbox";all.checked=draft.scopes.includes("*")||draft.scopes.includes("studio:root");all.setAttribute("aria-label",m.title+"全部范围");
  allLabel.append(all,node("span",m.id==="project"?"全部项目（包括未来新增）":"全部文件（包括未来新增）"));box.append(allLabel);
  const search=node("input");search.type="search";search.placeholder="搜索名称";search.setAttribute("aria-label","搜索"+m.title+"范围");
  const list=node("div",undefined,"permission-scope-list");box.append(search,list);
  const options=scopeItems(m.id);
  for(const key of draft.scopes)if(key!=="*"&&key!=="studio:root"&&!options.some(s=>s.key===key))options.push({key,label:"原有范围："+scopeLabel(key),depth:0});
  function draw(){
    list.replaceChildren();
    const wide=all.checked;search.disabled=wide;
    for(const item of options){
      if(search.value&&!item.label.toLocaleLowerCase().includes(search.value.toLocaleLowerCase()))continue;
      const label=node("label",undefined,"permission-scope-item");label.style.paddingInlineStart=String(8+(item.depth||0)*12)+"px";
      const input=node("input");input.type="checkbox";input.checked=wide||draft.scopes.includes(item.key);input.disabled=wide;
      input.setAttribute("aria-label",item.label+" · "+item.key);
      input.onchange=()=>{draft.scopes=input.checked?[...new Set([...draft.scopes,item.key])]:draft.scopes.filter(k=>k!==item.key);updateCount()};
      label.append(input,node("span",(item.key.startsWith("dir:")?"▸ ":"")+item.label));list.append(label);
    }
    if(!list.children.length)list.append(node("p","没有匹配资源。","muted"));
    updateCount();
  }
  const count=node("p",undefined,"muted");
  const apply=button("应用模块设置",()=>{if(!draft.scopes.length)throw Error("请至少选择一个资源范围");replaceModule(m,draft.mode,draft.scopes,draft.protect)});
  const cancel=button("取消调整",()=>{scopeDraft.delete(m.id);renderPolicy()});
  function updateCount(){count.textContent=all.checked?"已选择全部范围":("已选择 "+draft.scopes.length+" 个范围");apply.disabled=!draft.scopes.length}
  all.onchange=()=>{draft.scopes=all.checked?["*"]:[];draw()};search.oninput=draw;
  const footer=node("div",undefined,"row");footer.append(count,apply,cancel);box.append(footer);draw();return box;
}
function renderPolicy(){
  if(!current)return;
  const rules=rawRules(),enabled=$("enabled").checked;
  $("permission-name").textContent=current.member.name;
  $("permission-avatar").textContent=current.member.avatar||"AI";
  const dirty=enabled!==!!current.member.enabled||
    $("daily-enabled").checked!==!!current.member.daily_enabled||
    policyUI.signature(rules)!==policyUI.signature(current.rules)||scopeDraft.size>0;
  const memberState=enabled?"成员已启用":"成员已禁用";
  $("permission-state").textContent=memberState+" · "+(policySaving?"正在保存":dirty?"有未保存的修改":"配置已保存");
  const root=$("permission-modules");root.replaceChildren();
  const states=policyUI.modules.map(m=>moduleState(m.id,rules));
  for(const [i,m] of policyUI.modules.entries()){
    const state=states[i],draft=scopeDraft.get(m.id),card=node("section",undefined,"permission-module");
    const row=node("div",undefined,"permission-module-row"),icon=node("span",m.icon,"permission-module-icon"),info=node("div",undefined,"permission-module-info");
    info.append(node("strong",m.title),node("small",m.description,"muted"));
    const scopeText=state.mode==="custom"?"已有高级例外 · 原样保留":state.mode==="deny"?"未授权":m.id==="shared"?"本人拥有或受邀参与的记录":state.scopes.map(scopeLabel).join("、");
    info.append(node("small",scopeText,"permission-scope-text"));
    if(state.mode==="direct")info.append(node("small",state.protect?"敏感操作需审批":"敏感操作直接执行","muted"));
    const select=node("select");select.setAttribute("aria-label",m.title+"权限");
    for(const key of ["deny","read","approval","direct"])select.append(option(key,policyUI.labels[key]));
    if(state.mode==="custom")select.append(option("custom","自定义（保留）"));
    select.value=draft?.mode||state.mode;select.disabled=!enabled||state.legacy||policySaving;
    select.onchange=()=>run(()=>{
      if(select.value==="custom"){scopeDraft.delete(m.id);renderPolicy();return;}
      if(select.value==="deny"||!m.flexible){
        if(!replaceModule(m,select.value,m.scope?[m.scope]:[],$("protect-sensitive").checked))renderPolicy();
      }else{
        const scopes=state.mode==="custom"?[]:[...state.scopes];
        if(scopes.length&&!scopeDraft.has(m.id)){
          if(!replaceModule(m,select.value,scopes,$("protect-sensitive").checked))renderPolicy();
        }else{scopeDraft.set(m.id,{mode:select.value,scopes:draft?.scopes||scopes,protect:$("protect-sensitive").checked});renderPolicy()}
      }
    });
    const controls=node("div",undefined,"permission-module-controls");controls.append(select);
    if(m.flexible&&state.mode!=="deny"&&!draft&&enabled&&!policySaving){controls.append(button("调整范围",()=>{scopeDraft.set(m.id,{mode:state.mode==="custom"?"read":state.mode,scopes:[...state.scopes],protect:state.mode==="custom"?$("protect-sensitive").checked:state.protect});renderPolicy()}))}
    row.append(icon,info,controls);card.append(row);
    if(state.legacy)card.append(node("p","存在覆盖多个日常空间的旧规则，请在高级设置中修改，避免误扩大或缩小访问范围。","muted"));
    if(draft&&enabled)card.append(makeScopeEditor(m,draft));
    root.append(card);
  }
  const counts=Object.fromEntries(Object.keys(policyUI.labels).map(k=>[k,states.filter(s=>s.mode===k).length]));
  const pending=scopeDraft.size;
  $("permission-summary").textContent=!enabled?(current.member.enabled?"成员关闭，保存后所有业务访问失效。":"成员已禁用，所有业务访问关闭。"):[...Object.keys(counts).filter(k=>counts[k]).map(k=>counts[k]+" 个模块"+policyUI.labels[k]),...(pending?["有 "+pending+" 个模块尚未应用范围"]:[])].join(" · ");
  $("save-policy").disabled=policySaving||enabled&&pending>0;
  $("enabled").disabled=policySaving;$("advanced-policy").inert=policySaving;$("full-scope-choice").inert=policySaving;
  $("protect-sensitive").disabled=!enabled||policySaving||pending>0;
  const custom=states.some(s=>s.mode==="custom");
  const direct=states.filter(s=>s.mode==="direct");
  const mixed=direct.some(s=>s.protect)&&direct.some(s=>!s.protect);
  $("protect-sensitive").indeterminate=mixed;
  $("permission-protect-hint").textContent=mixed?"各模块敏感操作设置不同；调整此开关会统一普通模块的敏感操作策略，自定义规则不变。":custom?"自定义模块不受此开关影响，原有例外将保留。":"仅影响直接操作模块；仅查看与操作需审批的模块不变。";
  document.querySelectorAll("[data-preset]").forEach(b=>{b.setAttribute("aria-pressed",String(b.dataset.preset===selectedPreset));b.disabled=policySaving});
}
$("protect-sensitive").onchange=()=>run(()=>{
  let rules=rawRules();const protect=$("protect-sensitive").checked;
  for(const m of policyUI.modules){const s=moduleState(m.id,rules);if(s.mode==="direct")rules=policyUI.replaceGroup(m.id,rules,policyUI.compile(m.id,"direct",s.scopes,protect,capabilities))}
  setRules(rules);selectedPreset=null;renderPolicy();
});
async function loadPolicy(){
  const memberId=$("policy-member").value,loadId=++policyLoad;
  $("rules").replaceChildren();$("policy-form").hidden=true;$("full-scope-choice").hidden=true;$("advanced-policy").open=false;
  current=null;scopeDraft.clear();selectedPreset=null;
  if(!memberId)return;
  const isCurrent=()=>loadId===policyLoad&&$("policy-member").value===memberId;
  try{
    const [policy,scopes]=await Promise.all([api("/members/"+encodeURIComponent(memberId)+"/policy"),api("/scopes")]);
    if(!isCurrent())return;
    current=policy;policyScopes=scopes.items;
    $("resource-scopes").replaceChildren(...policyScopes.map(item=>option(item.key,item.label)));
    $("enabled").checked=!!policy.member.enabled;$("daily-enabled").checked=!!policy.member.daily_enabled;
    setRules(policy.rules);
    const direct=policyUI.modules.map(m=>moduleState(m.id,policy.rules)).filter(s=>s.mode==="direct");
    $("protect-sensitive").checked=direct.every(s=>s.protect);
    // Recognize exact preset matches; never translate legacy rules on load.
    for(const name of ["read","partner","full","deny"]){
      const p=policyUI.preset(name,capabilities);
      if(p.enabled===!!policy.member.enabled&&p.dailyEnabled===!!policy.member.daily_enabled&&policyUI.signature(p.rules)===policyUI.signature(policy.rules)){selectedPreset=name;break;}
    }
    $("policy-form").hidden=false;renderPolicy();
  }catch(error){if(isCurrent())throw error}
}
$("policy-member").onchange=()=>run(loadPolicy);
$("add-rule").onclick=()=>{addRule();advancedChanged()};
function applyPreset(name,scopeChoice="all"){
  if((rawRules().length||scopeDraft.size)&&!confirm("应用快捷方案将替换当前权限及自定义例外。确定继续？"))return;
  const preset=policyUI.preset(name,capabilities,scopeChoice);
  setRules(preset.rules);scopeDraft.clear();
  $("enabled").checked=preset.enabled;$("daily-enabled").checked=preset.dailyEnabled;$("protect-sensitive").checked=name!=="full";
  for(const id of preset.pending||[])scopeDraft.set(id,{mode:"direct",scopes:[],protect:false});
  selectedPreset=name;$("full-scope-choice").hidden=true;renderPolicy();
}
document.querySelectorAll("[data-preset]").forEach(b=>b.onclick=()=>run(()=>{
  if(b.dataset.preset!=="full"){applyPreset(b.dataset.preset);return;}
  $("full-scope-choice").hidden=false;$("full-scope").value="";$("apply-full-scope").disabled=true;$("full-scope").focus();
}));
$("full-scope").onchange=()=>{$("apply-full-scope").disabled=!$("full-scope").value};
$("apply-full-scope").onclick=()=>run(()=>{const scope=$("full-scope").value;if(scope)applyPreset("full",scope)});
function policyPreview(previous,rules,enabled,dailyEnabled){
  const old=new Map(previous.rules.map(r=>[JSON.stringify([r.capability,r.scope]),r]));
  const next=new Map(rules.map(r=>[JSON.stringify([r.capability,r.scope]),r]));
  const rank={deny:0,approval:1,direct:2};
  const added={read:new Map(),write:new Map()},removed=new Map(),denyRemoved=new Map();
  const add=(bucket,r)=>{const group=policyUI.modules.find(m=>m.id===policyUI.group(r))?.title||"高级权限";const label=r.scope==="*"?(policyUI.group(r)==="shared"?"本人及受邀共同记录":policyUI.group(r)==="project"?"全部项目（含未来新增）":policyUI.group(r)==="studio"?"全部文件（含未来新增）":scopeLabel(r.scope)):scopeLabel(r.scope);const key=group+" / "+label;bucket.set(key,(bucket.get(key)||0)+1)};
  const active=(r,on,daily)=>r&&on&&!(policyUI.group(r)==="own"&&!daily)?rank[r.mode]:0;
  for(const [key,r] of next){const before=old.get(key);if(active(r,enabled,dailyEnabled)>active(before,!!previous.member.enabled,!!previous.member.daily_enabled))add(readCapability(r.capability)?added.read:added.write,r)}
  for(const [key,r] of old){const after=next.get(key);if(active(r,!!previous.member.enabled,!!previous.member.daily_enabled)>active(after,enabled,dailyEnabled))add(removed,r);if(r.mode==="deny"&&(!after||after.mode!=="deny"))add(denyRemoved,r)}
  const describe=bucket=>bucket.size?[...bucket].map(([s,n])=>s+"（"+n+" 项）").join("、"):"无";
  return ["保存 "+displayName(previous.member.id)+" 的权限？","成员："+(enabled?"启用":"禁用"),"自己的日常："+(dailyEnabled?"启用":"关闭"),"新增读取："+describe(added.read),"新增写入及导出："+describe(added.write),"撤销或收紧："+describe(removed),"移除禁止规则（可能扩大访问）："+describe(denyRemoved)].join("\n");
}
$("policy-form").onsubmit=e=>{
  e.preventDefault();run(async()=>{
    const policy=current;if(!policy||policySaving||$("policy-member").value!==policy.member.id)return;
    if($("enabled").checked&&scopeDraft.size)throw Error("请先应用或取消未完成的模块范围调整。");
    const rules=rawRules(),enabled=$("enabled").checked,daily_enabled=$("daily-enabled").checked;
    if(rules.length>2000||rules.some(r=>!r.scope.trim()||r.scope.length>200)||new Set(rules.map(r=>JSON.stringify([r.capability,r.scope]))).size!==rules.length){$("advanced-policy").open=true;throw Error("权限规则存在空范围、重复项或超出 2000 条限制。")}
    if(!confirm(policyPreview(policy,rules,enabled,daily_enabled)))return;
    policySaving=true;status("正在保存权限配置…");renderPolicy();$("policy-member").disabled=true;
    try{await api("/members/"+encodeURIComponent(policy.member.id)+"/policy","PUT",{revision:policy.member.revision,enabled,daily_enabled,rules});if($("policy-member").value===policy.member.id)await loadMembers();status("已保存权限配置")}
    finally{policySaving=false;$("policy-member").disabled=false;renderPolicy()}
  });
};
async function loadBindings(){const d=await api("/bindings");$("binding-list").replaceChildren();d.families.forEach(f=>{const row=node("div",undefined,"entry"),bound=d.bindings.find(b=>b.family===f.family);row.append(node("p","连接 "+f.family.slice(0,10)+"… · "+f.client+" · "+f.scopes.join(" / ")));if(bound){row.append(node("p",displayName(bound.member_id)+(bound.revoked?" · 已撤销":" · 已绑定")));if(!bound.revoked)row.append(button("撤销",async()=>{await api("/bindings/revoke","POST",{member_id:bound.member_id,family:f.family});await loadBindings()}))}else{const s=node("select");s.setAttribute("aria-label","绑定成员");selectMembers(s,false,false);row.append(s,button("绑定",async()=>{if(!s.value)return;await api("/bindings","POST",{member_id:s.value,family:f.family});await loadBindings()}))}$("binding-list").append(row)});if(!d.families.length)$("binding-list").append(node("p","没有有效的新协作 OAuth 授权。"))}
$("refresh-bindings").onclick=()=>run(loadBindings);
const form=$("record-form");Object.entries(kinds).forEach(([k,v])=>$("record-kind").append(option(k,v)));
const reportFields = $("report-fields");
const evidenceList = $("report-evidence-list");
const addEvidenceButton = $("add-report-evidence");
const maxEvidenceLinks = 20;
const maxEvidenceUrlLength = 2048;

function safeEvidenceUrl(value) {
    if (typeof value !== "string" || [...value].length > maxEvidenceUrlLength ||
        /[\s\x00-\x1f\x7f-\x9f\\]|%(?:0[0-9a-f]|1[0-9a-f]|7f)/i.test(value)) return false;
    const authority = value.match(/^https?:\/\/([^/?#]+)/i)?.[1];
    if (!authority || authority.includes("@")) return false;
    try {
        return Boolean(new URL(value).hostname);
    } catch {
        return false;
    }
}

function updateEvidenceControls() {
    [...evidenceList.children].forEach((row, index) => {
        row.querySelector("legend").textContent = "证据 " + (index + 1);
        row.querySelector("[data-remove-evidence]").setAttribute("aria-label", "移除证据 " + (index + 1));
    });
    addEvidenceButton.disabled = evidenceList.children.length >= maxEvidenceLinks;
}

function addReportEvidence(evidence) {
    const row = $("report-evidence-template").content.firstElementChild.cloneNode(true);
    const label = row.querySelector("[name=evidence_label]");
    label.value = evidence?.label ?? "";
    row.querySelector("[name=evidence_url]").value = evidence?.url ?? "";
    row.querySelector("[data-remove-evidence]").onclick = () => {
        row.remove();
        updateEvidenceControls();
        addEvidenceButton.focus();
    };
    evidenceList.append(row);
    return label;
}

function updateRecordFields() {
    const isReport = form.elements.kind.value === "shared.report";
    reportFields.hidden = reportFields.disabled = !isReport;
    // Old reports can still carry ordinary timestamp fields.
    const hideTime = isReport && !editing?.content.start;
    $("record-time-fields").hidden = hideTime;
    form.elements.start.disabled = form.elements.end.disabled = hideTime;
}

function clearReportErrors() {
    reportFields.querySelectorAll("input").forEach(input => input.setCustomValidity(""));
}

function invalidReportField(input, message) {
    input.setCustomValidity(message);
    input.reportValidity();
    return null;
}

function readReportFields() {
    const {period_start: start, period_end: end} = form.elements;
    if (start.value && !end.value) return invalidReportField(end, "请填写周期结束日期。");
    if (end.value && !start.value) return invalidReportField(start, "请填写周期开始日期。");
    if (end.value < start.value) return invalidReportField(end, "周期结束日期须在开始当天或之后。");

    const evidence = [];
    for (const row of evidenceList.children) {
        const label = row.querySelector("[name=evidence_label]");
        const url = row.querySelector("[name=evidence_url]");
        if (!label.value.trim() || [...label.value].length > 180) {
            return invalidReportField(label, "证据标题须为 1 至 180 个字符。");
        }
        if (!safeEvidenceUrl(url.value)) {
            return invalidReportField(url, "请输入完整的 HTTP(S) 网址，最多 2048 个字符，网址中不能包含登录凭据。");
        }
        evidence.push({label: label.value, url: url.value});
    }
    return {period_start: start.value || null, period_end: end.value || null, evidence};
}

form.elements.kind.onchange = updateRecordFields;
reportFields.addEventListener("input", clearReportErrors);
addEvidenceButton.onclick = () => {
    addReportEvidence().focus();
    updateEvidenceControls();
};

function localDay(){if(workspaceZone){const parts=new Intl.DateTimeFormat("en-CA",{timeZone:workspaceZone,year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(new Date()),value=k=>parts.find(p=>p.type===k).value;return value("year")+"-"+value("month")+"-"+value("day")}const d=new Date();return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-")}
function resetEdit() {
    editing = null;
    form.reset();
    form.elements.day.value = localDay();
    form.elements.owner.disabled = form.elements.kind.disabled = form.elements.day.disabled = false;
    clearReportErrors();
    evidenceList.replaceChildren();
    updateEvidenceControls();
    updateRecordFields();
    $("edit-title").textContent = "新增记录";
}
resetEdit();$("cancel-edit").onclick=resetEdit;
function edit(r) {
    editing = r;
    const f = form.elements;
    f.owner.value = r.owner;
    f.kind.value = r.kind;
    f.day.value = r.day;
    f.title.value = r.content.title;
    f.text.value = r.content.text;
    f.start.value = r.content.start || "";
    f.end.value = r.content.end || "";
    f.completed.checked = r.content.completed;
    f.period_start.value = r.content.period_start || "";
    f.period_end.value = r.content.period_end || "";
    [...$("participants").options].forEach(o => o.selected = r.content.participants.includes(o.value));
    f.owner.disabled = f.kind.disabled = f.day.disabled = true;
    updateRecordFields();
    clearReportErrors();
    evidenceList.replaceChildren();
    if (Array.isArray(r.content.evidence)) r.content.evidence.forEach(addReportEvidence);
    updateEvidenceControls();
    $("edit-title").textContent = "编辑 " + kinds[r.kind];
    f.title.focus();
}
function requestId(){return crypto.randomUUID()}
async function changeRecord(r,action){await api("/records","POST",{kind:r.kind,action,owner:r.owner,day:r.day,record_id:r.id,expected_version:r.version,request_id:requestId()});await refreshDaily()}
function recordMatchesMember(record, member) {
    return member === "all" || record.owner === member ||
        (record.kind.startsWith("shared.") &&
            (member === "human" || record.content.participants.includes(member)));
}
let recordsLoad = 0;
async function loadRecords() {
    const request = ++recordsLoad;
    const day = $("day-filter").value;
    const suffix = day ? "?day=" + encodeURIComponent(day) : "";
    const [daily, tasks] = await Promise.all([api("/records" + suffix), api("/tasks" + suffix)]);
    if (request !== recordsLoad) return;
    records = daily.items;
    boardTasks = tasks.items;
    renderRecords();
    renderLinkedTasks();
}
function refreshDaily() {
    return Promise.all([loadRecords(), loadCalendar()]);
}
let boardTasks=[];
function renderLinkedTasks(){const f=$("daily-filter").value,out=$("linked-task-list");$("linked-tasks").hidden=f!=="all"&&f!=="human";out.replaceChildren();boardTasks.forEach(t=>{const row=node("div",undefined,"entry"),label=node("label"),check=node("input");check.type="checkbox";check.checked=t.status==="done";check.setAttribute("aria-label","完成任务 "+t.title);check.onchange=()=>run(async()=>{check.disabled=true;try{await api("/tasks/"+t.id+"/completion","POST",{expected_version:t.mcp_version,completed:check.checked});await loadRecords();await loadCalendar()}catch(e){await loadRecords();throw e}});label.append(check,node("span",t.title));row.append(label,node("p",[t.plan_date?"计划："+t.plan_date:"",t.due_date?"截止："+t.due_date:""].filter(Boolean).join(" · "),"muted"));out.append(row)});if(!boardTasks.length)out.append(node("p","暂无匹配任务。","muted"))}
function renderReportFields(article, content) {
    const period = content.period_start && content.period_end
        ? "报告周期（含首尾） " + content.period_start + " 至 " + content.period_end
        : "未填写报告周期";
    article.append(node("p", period, "muted"));
    if (!Array.isArray(content.evidence)) return;

    const list = node("ul");
    for (const evidence of content.evidence) {
        if (typeof evidence?.label !== "string" || !evidence.label.trim() || !safeEvidenceUrl(evidence.url)) continue;
        const item = node("li");
        const link = node("a", evidence.label);
        link.href = evidence.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        const paragraph = node("p");
        paragraph.append(link);
        item.append(paragraph);
        list.append(item);
    }
    if (list.children.length) article.append(node("p", "证据链接", "muted"), list);
}
function renderRecords(){const f=$("daily-filter").value;$("record-list").replaceChildren();const boards=new Map();records.filter(r=>recordMatchesMember(r,f)).forEach(r=>{if(!boards.has(r.owner)){const board=node("section",undefined,"member-board");const head=node("h2",displayName(r.owner));const owner=members.find(m=>m.id===r.owner);if(owner){head.textContent=(owner.avatar||"AI")+" · "+owner.name;head.style.color=owner.accent||"#8064AA"}board.append(head);boards.set(r.owner,board);$("record-list").append(board)}const e=node("article",undefined,"entry");e.append(node("h3",r.content.title||kinds[r.kind]),node("p",displayName(r.owner)+" · "+kinds[r.kind]+" · "+r.day+" · 操作者 "+displayName(r.updated_by),"muted"),node("p",r.content.text||""),node("p",r.content.start? r.content.start+" — "+r.content.end:""),node("p",r.content.participants.length?"参与者："+r.content.participants.map(displayName).join("、"):""));if(r.kind==="shared.report")renderReportFields(e,r.content);e.append(button("编辑",()=>edit(r)),button("删除",async()=>{if(confirm("删除这条记录？"))await changeRecord(r,"delete")}));if(r.kind.endsWith(".goal")&&!r.content.completed)e.append(button("完成",()=>changeRecord(r,"complete")));if(r.content.completed)e.append(node("span"," 已完成"));boards.get(r.owner).append(e)});if(!$("record-list").children.length)$("record-list").append(node("p","暂无记录。","muted"))}
$("daily-filter").onchange=()=>{renderRecords();renderLinkedTasks();run(loadCalendar)};
$("day-filter").onchange = () => {
    const day = $("day-filter").value;
    if (day) $("calendar-month").value = day.slice(0, 7);
    run(refreshDaily);
};
$("refresh-records").onclick=()=>run(refreshDaily);
form.onsubmit = event => {
    event.preventDefault();
    const f = form.elements;
    const kind = f.kind.value;
    const report = kind === "shared.report" ? readReportFields() : {};
    if (!report) return;

    run(async () => {
        const content = {
            title: f.title.value,
            text: f.text.value,
            start: f.start.disabled ? null : f.start.value || null,
            end: f.end.disabled ? null : f.end.value || null,
            completed: f.completed.checked,
            participants: kind.startsWith("shared.") ? [...$("participants").selectedOptions].map(o => o.value) : [],
            ...report,
        };
        await api("/records", "POST", {
            kind, action: editing ? "update" : "create", owner: f.owner.value, day: f.day.value,
            record_id: editing?.id || null, expected_version: editing?.version || null,
            request_id: requestId(), content,
        });
        resetEdit();
        await refreshDaily();
        status("记录已保存");
    });
};
async function loadRequests(){const req=await api("/requests");$("request-list").replaceChildren();[...req.items,...(req.approved||[])].forEach(r=>{const e=node("div",undefined,"entry");e.append(node("h3",displayName(r.member_id)+" · "+r.capability),node("p",(r.state==="approved"?"已批准 · 待领取 · ":"待审批 · ")+"有效期："+r.expires_at),node("p",r.capability.startsWith("access.")?"申请披露的资源":"修改前"),node("pre",JSON.stringify(r.before,null,2)),node("p",r.capability.startsWith("access.")?"一次性访问申请":"申请变更"),node("pre",JSON.stringify(r.proposal,null,2)));(r.state==="approved"?[false]:[true,false]).forEach(approve=>e.append(button(approve?(r.capability.startsWith("access.")?"批准一次性访问":"批准并执行"):(r.state==="approved"?"撤销访问":"拒绝"),async()=>{await api("/requests/"+encodeURIComponent(r.id)+"/review","POST",{approve,fingerprint:r.fingerprint});await refreshReview()})));$("request-list").append(e)});if(!req.items.length&&!(req.approved||[]).length)$("request-list").append(node("p","暂无待审批"))}
async function loadReview(){await Promise.all([loadRequests(),collaborationAudit.load()])}
async function refreshReview(){await Promise.all([loadRequests(),collaborationAudit.refresh()])}
let calendarLoad = 0;
async function loadCalendar() {
    const request = ++calendarLoad;
    const month = $("calendar-month").value;
    const grid = $("calendar-grid");
    if (!month) {
        grid.replaceChildren();
        return;
    }
    const suffix = "?month=" + encodeURIComponent(month);
    const [daily, tasks] = await Promise.all([api("/records" + suffix), api("/tasks" + suffix)]);
    if (request !== calendarLoad || month !== $("calendar-month").value) return;
    const filter = $("daily-filter").value;
    const visibleRecords = daily.items.filter(record => recordMatchesMember(record, filter));
    const visibleTasks = filter === "all" || filter === "human" ? tasks.items : [];
    const [year, monthNumber] = month.split("-").map(Number);
    const offset = (new Date(year, monthNumber - 1, 1).getDay() + 6) % 7;
    const daysInMonth = new Date(year, monthNumber, 0).getDate();
    grid.replaceChildren();
    ["一","二","三","四","五","六","日"].forEach(day => grid.append(node("small", day)));
    for (let i = 0; i < offset; i++) grid.append(node("span", ""));
    for (let i = 1; i <= daysInMonth; i++) {
        const day = month + "-" + String(i).padStart(2, "0");
        const recordCount = visibleRecords.filter(record => record.day === day).length;
        const taskCount = visibleTasks.filter(task => task.plan_date === day || task.due_date === day).length;
        const total = recordCount + taskCount;
        const cell = button(i + (total ? " · " + total : ""), async () => {
            $("day-filter").value = day;
            await loadRecords();
        });
        if (total) cell.className = "has-record";
        cell.setAttribute("aria-label", day + " " + recordCount + " 条记录，" + taskCount + " 项任务");
        grid.append(cell);
    }
}
async function loadSummary(){const member=$("summary-member").value,start=$("summary-start").value,end=$("summary-end").value;if(!member||!start||!end)throw Error("请选择成员和报告日期");const d=await api("/work-summary?"+new URLSearchParams({member_id:member,start,end}));const out=$("summary-output"),days=node("div",undefined,"activity-days");out.replaceChildren(node("p",displayName(member)+" · "+d.start+" 至 "+d.end+" · 实际操作 "+d.total+" 次"));d.days.forEach(x=>{const cell=node("span",undefined,x.count>5?"busy":x.count?"active":"");cell.title=x.day+" · "+x.count+" 次";cell.setAttribute("aria-label",cell.title);days.append(cell)});out.append(days);d.actions.forEach(x=>out.append(node("p",x.action+" · "+x.count+" 次")));out.append(node("p","仅统计真实执行的协作操作，不等同于工作时长或项目完成率。","muted"))}
$("calendar-month").value=localDay().slice(0,7);$("summary-end").value=localDay();const week=new Date();week.setDate(week.getDate()-6);$("summary-start").value=[week.getFullYear(),String(week.getMonth()+1).padStart(2,"0"),String(week.getDate()).padStart(2,"0")].join("-");$("refresh-calendar").onclick=()=>run(loadCalendar);$("refresh-summary").onclick=()=>run(loadSummary);
$("legacy-preview").onclick=()=>run(async()=>{const d=await api("/legacy-journal/preview");const out=$("legacy-result");out.replaceChildren(node("p","可复制 "+d.ready+" 条；已复制 "+d.already_imported+" 条；冲突 "+d.conflict+" 条。"),node("p","复制后，已获用户日常读取权限的 AI 可能可以访问这些记录。旧日历保留，后续不会自动同步。","muted"));if(d.ready)out.append(button("确认复制",async()=>{if(!confirm("确认复制旧日记到用户记录板？现有 AI 权限将适用于复制后的记录。"))return;const result=await api("/legacy-journal/import","POST",{fingerprint:d.fingerprint});out.replaceChildren(node("p","已复制 "+result.imported+" 条，未覆盖任何现有记录。"));await loadRecords();await loadCalendar()}))});
$("refresh-review").onclick=()=>run(refreshReview);
if (location.hash === "#audit") {
    show("review");
    $("audit").focus();
    run(loadReview);
} else {
    show("members");
}
run(async () => {
    await loadMembers();
    collaborationAudit.updateMemberNames(displayName);
});
