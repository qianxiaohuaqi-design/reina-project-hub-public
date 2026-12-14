/* Daylight roadmap V0.2. Explicit human review; no auto completion inference. */
'use strict';
const featureStates = {draft:'候选草案',planned:'已纳入目标',doing:'开发中',review:'待验收',blocked:'受阻',accepted:'已验收'};
const milestoneStates = {planned:'待开始',active:'进行中',done:'已完成'};
const roadFor = (pid) => state.roadmap[String(pid)] || {goal:'',planned_total:0,accepted_total:0,draft_total:0,percent:null,milestones:[],features:[],activities:[]};
function progressFragment(pid,compact=false){
 const r=roadFor(pid);
 if(r.percent===null)return `<div class="roadmap-empty-progress">还没有确定当前版本的功能目标</div>`;
 return `<div class="roadmap-progress ${compact?'compact':''}"><div class="roadmap-progress-label"><span>${compact?'版本目标':'当前版本目标完成度'}</span><strong>${r.percent}% <small>(${r.accepted_total}/${r.planned_total})</small></strong></div><div class="roadmap-meter" role="progressbar" aria-label="当前版本目标完成度" aria-valuenow="${r.percent}" aria-valuemin="0" aria-valuemax="100"><span style="width:${r.percent}%"></span></div></div>`;
}
function roadmapDetail(p){
 const r=roadFor(p.id);
 const milestoneHtml=r.milestones.map(m=>`<div class="roadmap-item"><span class="roadmap-dot ${esc(m.status)}"></span><div class="roadmap-item-body"><strong>${esc(m.title)}</strong><p>${esc(m.description||'')}${m.due_date?` · 截止 ${esc(m.due_date)}`:''}</p></div><span class="roadmap-status">${milestoneStates[m.status]||m.status}</span><button class="tiny-icon" aria-label="编辑里程碑" data-action="edit-milestone" data-id="${m.id}">${svg('edit')}</button></div>`).join('');
 const featureHtml=r.features.map(f=>`<div class="roadmap-item feature-item"><span class="roadmap-dot ${esc(f.status)}"></span><div class="roadmap-item-body"><strong>${esc(f.title)}</strong><p>${featureStates[f.status]}${f.acceptance_criteria?` · 验收条件：${esc(f.acceptance_criteria)}`:''}</p>${f.status==='accepted'&&f.acceptance_note?`<div class="roadmap-proof">${svg('check')} 验收说明：${esc(f.acceptance_note)}${f.evidence_url?` · <a href="${esc(f.evidence_url)}" rel="noopener noreferrer" target="_blank">查看证据</a>`:''}</div>`:''}</div><button class="tiny-icon" aria-label="编辑功能" data-action="edit-feature" data-id="${f.id}">${svg('edit')}</button></div>`).join('');
 const history=r.activities.map(a=>`<div class="roadmap-history-item"><span class="roadmap-history-date">${esc(a.created_at.slice(0,10))}</span><span>${esc(a.detail)} <small>· ${a.actor?.startsWith('agent:')?'AI 协作':'人工操作'}</small></span></div>`).join('');
 return `<section class="panel roadmap-panel"><div class="roadmap-head"><div><span class="page-kicker">VERSION ROADMAP</span><h2>项目目标与功能进度</h2><p>确认目标、拆解功能、验收后更新。草案不计入进度。</p></div><button class="btn" data-action="edit-project" data-id="${p.id}">${svg('edit')} 编辑总目标</button></div>
  <div class="roadmap-goal"><div class="roadmap-goal-copy"><small>项目总目标</small><p>${r.goal?esc(r.goal):'尚未填写总目标，可在编辑项目时补充。'}</p></div>${progressFragment(p.id)}</div>
  <div class="roadmap-section-head"><h3>里程碑 <small>${r.milestones.length}</small></h3><button class="btn" data-action="new-milestone" data-id="${p.id}">${svg('plus')} 新增里程碑</button></div>
  ${milestoneHtml||'<div class="roadmap-hint">还没有里程碑，可以先拆分为几个阶段成果。</div>'}
  <div class="roadmap-section-head"><h3>功能与验收 <small>${r.features.length}</small></h3><button class="btn primary" data-action="new-feature" data-id="${p.id}">${svg('plus')} 添加功能</button></div>
  ${featureHtml||'<div class="roadmap-hint">先列出当前版本真正需要完成的功能，草案可以慢慢确认。</div>'}
  <div class="roadmap-section-head"><h3>最近变更</h3></div>${history||'<div class="roadmap-hint">暂时没有变更记录。</div>'}
  </section>`;
}
function milestoneModal(pid,mid=null){
 const r=roadFor(pid),m=mid?r.milestones.find(x=>x.id===mid):{title:'',description:'',due_date:'',status:'planned'};
 if(!m)return;
 const dlg=$('editor');dlg.dataset.kind='milestone';dlg.dataset.id=mid||'';dlg.dataset.projectId=pid;
 dlg.innerHTML=`<div class="modal-head"><h2 id="editor-title">${mid?'编辑里程碑':'新建里程碑'}</h2><button class="icon-button" type="button" data-action="close-dialog" aria-label="关闭">${svg('close')}</button></div><form id="roadmap-form"><div class="modal-body">${formField('阶段成果 *','title',m.title,'text','required maxlength="160"')}${textarea('阶段说明','description',m.description)}<div class="form-2col">${formSelect('阶段状态','status',m.status,Object.entries(milestoneStates))}${formField('目标日期','due_date',m.due_date||'','date')}</div></div>${modalButtons(mid,'milestone')}</form>`;
 dlg.showModal();
}
function featureModal(pid,fid=null){
 const r=roadFor(pid),f=fid?r.features.find(x=>x.id===fid):{title:'',description:'',status:'draft',acceptance_criteria:'',milestone_id:null,evidence_url:'',acceptance_note:''};
 if(!f)return;
 const options=[['','不关联里程碑'],...r.milestones.map(m=>[String(m.id),m.title])];
 const dlg=$('editor');dlg.dataset.kind='feature';dlg.dataset.id=fid||'';dlg.dataset.projectId=pid;
 dlg.innerHTML=`<div class="modal-head"><h2 id="editor-title">${fid?'编辑功能与验收':'新增功能'}</h2><button class="icon-button" type="button" data-action="close-dialog" aria-label="关闭">${svg('close')}</button></div><form id="roadmap-form"><div class="modal-body">${formField('功能名称 *','title',f.title,'text','required maxlength="180"')}${textarea('功能描述','description',f.description)}${textarea('验收标准（标记已验收前必填）','acceptance_criteria',f.acceptance_criteria)}<div class="form-2col">${formSelect('当前状态','status',f.status,Object.entries(featureStates))}${formSelect('所属里程碑','milestone_id',String(f.milestone_id||''),options)}</div>${formField('证据链接（可选）','evidence_url',f.evidence_url,'url','placeholder="https://..."')}${textarea('人工验收说明（标记已验收前必填）','acceptance_note',f.acceptance_note)}<div class="roadmap-form-note">只有已确认范围内、且经过人工验收的功能才会增加进度。候选草案不计入总数。</div></div>${modalButtons(fid,'feature')}</form>`;
 dlg.showModal();
}
async function saveRoadmapForm(e){
 if(e.target.id!=='roadmap-form')return;
 e.preventDefault();
 const dlg=$('editor'),kind=dlg.dataset.kind,id=Number(dlg.dataset.id),pid=Number(dlg.dataset.projectId);
 const fd=new FormData(e.target),body=Object.fromEntries(fd.entries());
 if(body.due_date==='')body.due_date=null;
 if(kind==='feature')body.milestone_id=body.milestone_id?Number(body.milestone_id):null;
 const path=kind==='feature'?id?`/roadmap/features/${id}`:`/roadmap/projects/${pid}/features`:id?`/roadmap/milestones/${id}`:`/roadmap/projects/${pid}/milestones`;
 const submit=e.target.querySelector('[type=submit]');submit.disabled=true;
 try{await api(path,{method:id?'PUT':'POST',body});dlg.close();await load();toast('已保存并更新进度');}
 catch(err){toast(err.message);}finally{submit.disabled=false;}
}
async function deleteRoadmapItem(kind,id){
 if(!confirm(`确定删除这个${kind==='feature'?'功能':'里程碑'}吗？此操作会改变进度统计，并在历史中留下记录。`))return;
 try{await api(`/roadmap/${kind==='feature'?'features':'milestones'}/${id}`,{method:'DELETE'});$('editor').close();await load();toast('已删除');}catch(e){toast(e.message);}
}
// The existing delegated handler ignores actions it does not recognize.
document.addEventListener('click',e=>{
 const btn=e.target.closest('button[data-action]');if(!btn)return;
 const action=btn.dataset.action,id=Number(btn.dataset.id);
 if(action==='new-milestone')milestoneModal(id);
 if(action==='edit-milestone')milestoneModal(state.projectDetailId,id);
 if(action==='new-feature')featureModal(id);
 if(action==='edit-feature')featureModal(state.projectDetailId,id);
 if(action==='delete-feature')deleteRoadmapItem('feature',id);
 if(action==='delete-milestone')deleteRoadmapItem('milestone',id);
});
document.addEventListener('submit',saveRoadmapForm);
