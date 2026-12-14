/* Daylight project hub: all data is stored in the authenticated backend. */
'use strict';
const icons = {
  home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
  projects:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  tasks:'<path d="m4 7 2 2 4-4M13 7h8M4 17l2 2 4-4m3 2h8"/>',
  calendar:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18"/>',
  settings:'<circle cx="12" cy="12" r="3"/><path d="M10 2h4l.6 2.3 2 .9 2-.9 2.8 2.8-.9 2 .9 2L23 12l-1.6 2 .1 2-.9 2-2.8 2.8-2-.9-2 .9L14 22h-4l-.6-2.3-2-.9-2 .9-2.8-2.8.9-2-.9-2L1 12l1.6-2-.1-2 .9-2 2.8-2.8 2 .9 2-.9z"/>',
  plus:'<path d="M12 5v14M5 12h14"/>', edit:'<path d="m16 4 4 4-12 12-5 1 1-5L16 4zM14 6l4 4"/>',
  trash:'<path d="M3 6h18M8 6V4h8v2M6 6l1 15h10l1-15M10 10v7M14 10v7"/>',
  chevron:'<path d="m9 18 6-6-6-6"/>', left:'<path d="m15 18-6-6 6-6"/>', close:'<path d="M18 6 6 18M6 6l12 12"/>',
  arrow:'<path d="M5 12h14m-6-6 6 6-6 6"/>', cloud:'<path d="M20 16.6A4 4 0 0 0 18 9a6 6 0 0 0-11.5 1.3A4.5 4.5 0 0 0 7.5 19H18a3.5 3.5 0 0 0 2-2.4z"/>',
  flag:'<path d="M5 21V4m0 1c7-4 8 4 16 0v11c-8 4-9-4-16 0"/>',clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  sparkle:'<path d="m12 2 2.2 7.8L22 12l-7.8 2.2L12 22l-2.2-7.8L2 12l7.8-2.2z"/>',
  link:'<path d="M10 13a5 5 0 0 0 7 .3l3-3a5 5 0 0 0-7-7l-2 2M14 11a5 5 0 0 0-7-.3l-3 3a5 5 0 0 0 7 7l2-2"/>',
  download:'<path d="M12 3v13m-5-5 5 5 5-5M4 18v3h16v-3"/>', check:'<path d="m5 12 4 4 10-10"/>', search:'<circle cx="11" cy="11" r="7"/><path d="m16 16 5 5"/>',
};
const svg=(name)=>`<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name]||icons.sparkle}</svg>`;
const esc=(s='')=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const datestr=(d)=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
const today=()=>datestr(new Date());
const prettyDate=(s)=>s?`${Number(s.slice(5,7))}月${Number(s.slice(8,10))}日`:'未设置';
const weekday=(date)=>['周日','周一','周二','周三','周四','周五','周六'][date.getDay()];
const statusMap={active:'进行中',planned:'待启动',paused:'暂缓',ready:'可展示',archived:'已归档'};
const taskMap={todo:'待开始',doing:'进行中',done:'已完成'};
const priorityMap={high:'高优先级',medium:'普通',low:'低优先级'};
const accentSymbols={sky:'✧',blue:'◈',purple:'✦',mint:'❋',indigo:'✶',amber:'✳',rose:'♡',slate:'◌',peach:'❀',cyan:'◇'};
const state={view:'dashboard',projects:[],tasks:[],search:'',projectFilter:'all',taskFilter:'all',calendarMonth:new Date(new Date().getFullYear(),new Date().getMonth(),1),selectedDate:today(),projectDetailId:null,mobile:false,roadmap:{}};
let toastTimer=0;
const $=id=>document.getElementById(id);

async function api(path,options={}){
  const opt={credentials:'same-origin',...options,headers:{'X-Workspace-Request':'1',...(options.headers||{})}};
  if(options.body && typeof options.body!=='string'){opt.body=JSON.stringify(options.body);opt.headers['Content-Type']='application/json';}
  let res;
  try{res=await fetch('/api'+path,opt);}catch{throw Error('无法连接服务器，请检查网络');}
  if(!res.ok){if(res.status===401&&path!=='/login'){showAuth();throw Error('登录已失效，请重新登录');}
    const body=await res.json().catch(()=>({}));const detail=body.detail;
    throw Error(typeof detail==='string'?detail:res.status===422?'请检查填写的内容':`请求失败 (${res.status})`);
  }
  return res.json();
}
function toast(message){const el=$('toast');el.textContent=message;el.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('show'),3200);}
function showAuth(){$('auth-screen').hidden=false;$('shell').hidden=true;}
function showShell(){$('auth-screen').hidden=true;$('shell').hidden=false;}
async function load(){const [p,t,r]=await Promise.all([api('/projects'),api('/tasks'),api('/roadmap/overview')]);state.projects=p;state.tasks=t;state.roadmap=r.projects;render();}
const project=id=>state.projects.find(p=>p.id===Number(id));
const projectName=id=>project(id)?.name||'未关联项目';
const remaining=()=>state.tasks.filter(t=>t.status!=='done');
const sorted=(list)=>[...list].sort((a,b)=>(a.status==='done')-(b.status==='done')||String(a.plan_date||a.due_date||'9999').localeCompare(String(b.plan_date||b.due_date||'9999'))||b.id-a.id);
const currentGoals=()=>state.tasks.filter(t=>t.plan_date===today());
const overdue=t=>t.status!=='done'&&t.due_date&&t.due_date<today();
const navItems=[['dashboard','总览','home'],['projects','项目管理','projects'],['tasks','任务清单','tasks'],['calendar','日历计划','calendar'],['settings','设置与备份','settings']];
function renderNav(){ $('nav').innerHTML=navItems.map(([key,label,ic])=>`<button type="button" data-action="view" data-view="${key}" class="${state.view===key?'active':''}">${svg(ic)}<span>${label}</span>${key==='projects'?`<span class="count">${state.projects.length}</span>`:key==='tasks'?`<span class="count">${remaining().length}</span>`:''}</button>`).join('')+`<a class="studio-link" href="/studio/">${svg('sparkle')}<span>创意工作室</span></a>`; }
function render(){renderNav();const pages={dashboard:'总览',projects:'项目管理',tasks:'任务清单',calendar:'日历计划',settings:'设置与备份','project-detail':'项目详情'};$('crumb').textContent=pages[state.view];
  $('today-label').textContent=`${new Date().getMonth()+1}月${new Date().getDate()}日 · ${weekday(new Date())}`;
  $('content').innerHTML=({dashboard:renderDashboard,projects:renderProjects,tasks:renderTasks,calendar:renderCalendar,settings:renderSettings,'project-detail':renderProjectDetail}[state.view])();
}
function go(view){state.view=view;state.search='';state.taskFilter='all';state.projectFilter='all';document.querySelector('.sidebar').classList.remove('open');$('mobile-scrim').hidden=true;render();scrollTo({top:0,behavior:'smooth'});}
function header(kicker,title,sub,button=''){return `<div class="page-head"><div><div class="page-kicker">${kicker}</div><h1 class="page-title">${title}</h1><p class="subtitle">${sub}</p></div>${button?`<div class="head-actions">${button}</div>`:''}</div>`;}
function stat(label,num,hint,ic){return `<div class="stat-card"><div class="stat-heading">${label}<span class="stat-icon">${svg(ic)}</span></div><div class="stat-number">${num}</div><div class="stat-hint">${hint}</div></div>`;}
function section(title,sub='',button=''){return `<div class="section-bar"><div><h2 class="section-title">${title}</h2>${sub?`<div class="section-sub">${sub}</div>`:''}</div>${button}</div>`;}
function taskHtml(t,large=false){const p=project(t.project_id);return `<div class="${large?'task-row':'task-item'}"><input class="task-check" type="checkbox" aria-label="标记${esc(t.title)}完成" data-task-id="${t.id}" ${t.status==='done'?'checked':''}/><div class="task-body"><div class="task-name ${t.status==='done'?'done':''}">${esc(t.title)}</div><div class="task-meta">${p?`<span>${esc(p.name)}</span><i class="dot"></i>`:''}<span>${taskMap[t.status]}</span>${t.due_date?`<i class="dot"></i><span class="${overdue(t)?'due-overdue':''}">${overdue(t)?'已逾期 · ':''}截止 ${prettyDate(t.due_date)}</span>`:''}${t.plan_date&&large?`<i class="dot"></i><span>计划 ${prettyDate(t.plan_date)}</span>`:''}${large&&t.priority==='high'?`<span class="badge priority-high">重要</span>`:''}</div></div><div class="task-item-actions"><button class="tiny-icon" type="button" data-action="edit-task" data-id="${t.id}" aria-label="编辑任务">${svg('edit')}</button></div></div>`;}
function empty(text,button=''){return `<div class="empty"><div class="empty-illustration">${svg('cloud')}</div><div>${text}</div>${button}</div>`;}
function projectCard(p){const count=p.task_total||0,done=p.task_done||0;return `<article class="project-card"><div class="project-top"><span class="project-symbol color-${esc(p.accent)}">${accentSymbols[p.accent]||'✧'}</span><span class="badge status-${p.status}">${statusMap[p.status]}</span></div><h3>${esc(p.name)}</h3><div class="project-category">${esc(p.category)}</div><div class="project-next">${esc(p.next_step||'还没有记录下一步，可以先写下最重要的一件事。')}</div>${progressFragment(p.id,true)}<div class="project-bottom"><span class="project-count">${count?`${done}/${count} 项任务完成`:'暂未建立任务'}${p.due_date?` · ${prettyDate(p.due_date)} 截止`:''}</span><button type="button" data-action="view-project" data-id="${p.id}" class="action-link">查看进度 ${svg('chevron')}</button></div></article>`;}
function renderDashboard(){const goals=currentGoals();const completed=goals.filter(t=>t.status==='done').length;const hour=new Date().getHours();const greeting=hour<11?'早上好':hour<14?'中午好':hour<19?'下午好':'晚上好';const dueSoon=remaining().filter(t=>t.due_date&&t.due_date<=datestr(new Date(Date.now()+7*86400000))).length;const active=state.projects.filter(p=>p.status==='active').length;
return `${header('YOUR LITTLE UNIVERSE',`${greeting}，<span class="gradient">今天也慢慢来。</span>`,'把精力留给真正重要的事。每一步，都算数。',`<button class="btn primary" data-action="new-task">${svg('plus')} 新建任务</button>`)}
<div class="stats-grid">${stat('项目总数',state.projects.length,'你正在积累的作品','projects')}${stat('进行中的项目',active,'持续生长中的想法','sparkle')}${stat('今日目标',`${completed} / ${goals.length}`,'已完成 / 已安排','check')}${stat('近期到期任务',dueSoon,'未来 7 天内（含逾期）','clock')}</div>
<div class="dashboard-layout"><section class="panel">${section('今日待办','把最重要的小目标放在今天。',`<button class="text-link" data-action="new-goal">＋ 添加今日目标</button>`)}${goals.length?sorted(goals).map(t=>taskHtml(t)).join(''):empty('今天还没有安排目标。给自己定一件小事吧。',`<button class="text-link" data-action="new-goal">添加第一个目标</button>`)}</section>
<section class="panel focus-panel"><div class="focus-heading">✧ TODAY'S FOCUS</div><div class="focus-date">${new Date().getMonth()+1}月${new Date().getDate()}日 · ${weekday(new Date())}</div><div class="focus-caption">不必一次完成所有事情。<br>把注意力放在今天，就已经很好。</div><div class="focus-progress"><span style="width:${goals.length?Math.round(completed/goals.length*100):0}%"></span></div><div class="focus-stats"><span>今日完成进度</span><strong>${goals.length?Math.round(completed/goals.length*100):0}%</strong></div><div style="margin-top:30px"><button class="btn" data-action="view" data-view="calendar">${svg('calendar')} 查看日历</button></div></section></div>
${heatmapYear()}
${section('项目小宇宙','最近在推进的项目与下一步。',`<button class="text-link" data-action="view" data-view="projects">查看全部项目 ${svg('chevron')}</button>`)}
<div class="project-grid">${[...state.projects].sort((a,b)=>(a.status==='active'?-1:1)-(b.status==='active'?-1:1)||a.position-b.position).slice(0,6).map(projectCard).join('')}</div>`;}
function renderProjects(){const filters=[['all','全部'],['active','进行中'],['planned','待启动'],['paused','暂缓'],['ready','可展示'],['archived','已归档']];const list=state.projects.filter(p=>(state.projectFilter==='all'||p.status===state.projectFilter)&&(`${p.name} ${p.category} ${p.next_step}`.toLowerCase().includes(state.search.toLowerCase())));return `${header('PROJECT COLLECTION','每一个项目，<span class="gradient">都有自己的节奏。</span>','把想法、阶段和下一步收在一起。',`<button class="btn primary" data-action="new-project">${svg('plus')} 新建项目</button>`)}<div class="filters-row"><input class="filter-input" id="project-search" placeholder="搜索项目名称或关键词…" value="${esc(state.search)}" aria-label="搜索项目"/><select class="filter-select" id="project-filter" aria-label="筛选项目阶段">${filters.map(([v,l])=>`<option value="${v}" ${state.projectFilter===v?'selected':''}>${l}</option>`).join('')}</select></div>${list.length?`<div class="project-grid">${list.map(projectCard).join('')}</div>`:empty('没有找到符合条件的项目。')}`;}
function renderProjectDetail(){const p=project(state.projectDetailId);if(!p)return `<button class="btn" data-action="view" data-view="projects">返回项目</button>`;const ts=state.tasks.filter(t=>t.project_id===p.id);const done=ts.filter(t=>t.status==='done').length;const waiting=ts.filter(t=>t.status==='todo').length;const doing=ts.filter(t=>t.status==='doing').length;return `${header('PROJECT / DETAIL',esc(p.name),`${esc(p.category)} · 项目进度与计划`, `<button class="btn" data-action="view" data-view="projects">${svg('left')} 返回项目</button><button class="btn primary" data-action="edit-project" data-id="${p.id}">${svg('edit')} 编辑项目</button>`)}
<div class="detail-hero"><div class="detail-overview"><span class="project-symbol color-${esc(p.accent)}">${accentSymbols[p.accent]||'✧'}</span><span class="badge status-${p.status}">${statusMap[p.status]}</span></div><h2>下一步行动</h2><p>${esc(p.next_step||'还没有填写下一步。')}</p>${p.description?`<div class="detail-description">${esc(p.description)}</div>`:''}<div class="detail-footer">${p.repo_url?`<a href="${esc(p.repo_url)}" target="_blank" rel="noopener noreferrer" class="btn">${svg('link')} 打开项目仓库</a>`:''}${p.due_date?`<span class="detail-deadline">${svg('calendar')} 项目截止：${prettyDate(p.due_date)}</span>`:''}</div></div>
<div class="stats-grid detail-stats">${stat('关联任务',ts.length,'当前项目的全部任务','tasks')}${stat('进行中',doing,'已经开始的任务','clock')}${stat('待开始',waiting,'可以继续安排','flag')}${stat('已完成',done,'已记录的成果','check')}</div>
<section class="panel">${section('项目任务','按计划日期与截止日期追踪进展。',`<button class="btn primary" data-action="new-project-task" data-id="${p.id}">${svg('plus')} 添加项目任务</button>`)}${ts.length?sorted(ts).map(t=>taskHtml(t,true)).join(''):empty('这个项目暂时没有任务。从一个可完成的小步骤开始。',`<button class="text-link" data-action="new-project-task" data-id="${p.id}">＋ 添加第一个任务</button>`)}</section>${roadmapDetail(p)}`;}
function renderTasks(){const list=state.tasks.filter(t=>(state.taskFilter==='all'||(state.taskFilter==='today'?t.plan_date===today():t.status===state.taskFilter))&&(state.projectFilter==='all'||String(t.project_id)===state.projectFilter)&&(`${t.title} ${t.description} ${projectName(t.project_id)}`.toLowerCase().includes(state.search.toLowerCase())));const options=[['all','全部任务'],['today','今日目标'],['todo','待开始'],['doing','进行中'],['done','已完成']];return `${header('TASK COLLECTION','今天要做的事，<span class="gradient">清清楚楚。</span>','任务可以属于某个项目，也可以是一件独立的小事。',`<button class="btn primary" data-action="new-task">${svg('plus')} 新建任务</button>`)}<div class="filters-row"><input class="filter-input" id="task-search" placeholder="搜索任务…" value="${esc(state.search)}" aria-label="搜索任务"/><select id="task-filter" class="filter-select" aria-label="筛选状态">${options.map(([v,l])=>`<option value="${v}" ${state.taskFilter===v?'selected':''}>${l}</option>`).join('')}</select><select id="task-project" class="filter-select" aria-label="筛选项目"><option value="all">全部项目</option>${state.projects.map(p=>`<option value="${p.id}" ${state.projectFilter===String(p.id)?'selected':''}>${esc(p.name)}</option>`).join('')}</select></div>${list.length?`<div class="task-list">${sorted(list).map(t=>taskHtml(t,true)).join('')}</div>`:empty('这里还没有任务。添加一项，或者调整筛选条件。',`<button class="text-link" data-action="new-task">＋ 新建任务</button>`)}`;}
function dateTasks(day){return state.tasks.filter(t=>t.due_date===day||t.plan_date===day);}
function renderCalendar(){let m=state.calendarMonth;const first=new Date(m.getFullYear(),m.getMonth(),1);const start=first.getDay();const nDays=new Date(m.getFullYear(),m.getMonth()+1,0).getDate();const cells=[];for(let i=0;i<Math.ceil((start+nDays)/7)*7;i++){let d=new Date(m.getFullYear(),m.getMonth(),i-start+1);const ds=datestr(d);const tasks=dateTasks(ds);cells.push(`<button type="button" data-action="select-day" data-date="${ds}" class="calendar-cell ${d.getMonth()!==m.getMonth()?'muted':''} ${ds===today()?'today':''} ${ds===state.selectedDate?'selected':''}" aria-label="${ds}，${tasks.length}项任务"><span class="calendar-number">${d.getDate()}</span><span class="calendar-dots">${tasks.slice(0,5).map(t=>`<b class="${t.due_date===ds?'deadline':''}"></b>`).join('')}</span></button>`);}
const ts=dateTasks(state.selectedDate);return `${header('YOUR TIME','让计划有序，<span class="gradient">也给生活留白。</span>','日历同时显示任务计划日期和截止日期。',`<button class="btn primary" data-action="new-task">${svg('plus')} 添加任务</button>`)}<div class="calendar-layout"><div class="calendar-wrap"><div class="calendar-head"><span class="calendar-month">${m.getFullYear()} 年 ${m.getMonth()+1} 月</span><div class="calendar-nav"><button class="icon-button" data-action="month-prev" aria-label="上个月">${svg('left')}</button><button class="icon-button" data-action="month-next" aria-label="下个月">${svg('chevron')}</button></div></div><div class="calendar-day-heads">${['日','一','二','三','四','五','六'].map(x=>`<div>${x}</div>`).join('')}</div><div class="calendar-days">${cells.join('')}</div><div class="task-meta" style="margin-top:18px"><span class="calendar-dots"><b></b></span> 计划目标 <span class="calendar-dots"><b class="deadline"></b></span> 截止日期</div></div><div class="calendar-right-panel">${section(`${prettyDate(state.selectedDate)} · ${weekday(new Date(state.selectedDate+'T12:00:00'))}`,'当日计划与截止事项')}${ts.length?sorted(ts).map(t=>taskHtml(t)).join(''):empty('这一天还没有任务。')}<button class="btn" style="margin-top:15px" data-action="new-date-task">${svg('plus')} 添加这一天的任务</button></div></div>`;}
function renderSettings(){return `${header('WORKSPACE SETTINGS','给你的想法，<span class="gradient">一个安全的家。</span>','维护少一些，创造多一些。')}<div class="surface setting-card"><div><h3 style="margin-bottom:0">导出全部数据</h3><p>将项目与任务备份为 JSON 文件。文件包含你记录的所有内容，请妥善保管。</p></div><button class="btn" data-action="export">${svg('download')} 导出备份</button></div><div class="surface setting-card"><div><h3 style="margin-bottom:0">访问安全</h3><p>工作台只允许密码登录。上线时请开启 HTTPS，并使用足够强的独立密码。</p></div><button class="btn" data-action="logout">退出登录</button></div><div class="settings-warning">小提示：目前是个人单用户版本，支持数据导出，但暂不提供网页内一键覆盖恢复，以免误操作。恢复可交由本地 Codex 按备份说明进行。</div>`;}

const formField=(label,name,value='',type='text',attrs='')=>`<div class="form-row"><label for="f-${name}">${label}</label><input id="f-${name}" name="${name}" type="${type}" value="${esc(value)}" ${attrs}/></div>`;
const formSelect=(label,name,value,choices)=>`<div class="form-row"><label for="f-${name}">${label}</label><select id="f-${name}" name="${name}">${choices.map(([v,l])=>`<option value="${esc(v)}" ${value===v?'selected':''}>${esc(l)}</option>`).join('')}</select></div>`;
const textarea=(label,name,value='')=>`<div class="form-row"><label for="f-${name}">${label}</label><textarea id="f-${name}" name="${name}">${esc(value)}</textarea></div>`;
const modalButtons=(id,type)=>`<div class="modal-actions">${id?`<button class="btn danger delete" type="button" data-action="delete-${type}" data-id="${id}">${svg('trash')} 删除</button>`:''}<button type="button" class="btn" data-action="close-dialog">取消</button><button class="btn primary" type="submit">${svg('check')} 保存修改</button></div>`;
function openProject(id=null){const p=id?project(id):{name:'',category:'产品',status:'planned',next_step:'',description:'',goal:'',repo_url:'',due_date:'',accent:'sky'};if(!p)return;
 const dlg=$('editor');dlg.dataset.kind='project';dlg.dataset.id=id||'';dlg.innerHTML=`<div class="modal-head"><h2 id="editor-title">${id?'编辑项目':'新建项目'}</h2><button class="icon-button" type="button" data-action="close-dialog" aria-label="关闭">${svg('close')}</button></div><form id="editor-form"><div class="modal-body">${formField('项目名称 *','name',p.name,'text','required maxlength="100"')}
 <div class="form-2col">${formSelect('当前阶段','status',p.status,Object.entries(statusMap))}${formField('项目分类','category',p.category,'text','maxlength="40"')}</div>
 ${formField('下一步要做什么','next_step',p.next_step,'text','maxlength="600"')}${textarea('简介与备注','description',p.description)}${textarea('项目总目标（当前版本）','goal',p.goal||'')}
 <div class="form-2col">${formSelect('项目色彩','accent',p.accent,Object.keys(accentSymbols).map(a=>[a,({sky:'天空蓝',blue:'柔和蓝',purple:'淡紫',mint:'薄荷绿',indigo:'靛蓝',amber:'暖橘',rose:'玫瑰',slate:'雾灰',peach:'蜜桃',cyan:'湖蓝'}[a])]))}${formField('项目截止日期（可选）','due_date',p.due_date||'','date')}</div>${formField('原仓库 / 项目链接','repo_url',p.repo_url,'url','placeholder="https://github.com/..." maxlength="1000"')}
 </div>${modalButtons(id,'project')}</form>`;dlg.showModal();}
function openTask(id=null,defaults={}){const t=id?state.tasks.find(x=>x.id===id):{title:'',description:'',project_id:null,status:'todo',priority:'medium',due_date:'',plan_date:'',...defaults};if(!t)return;
const dlg=$('editor');dlg.dataset.kind='task';dlg.dataset.id=id||'';dlg.innerHTML=`<div class="modal-head"><h2 id="editor-title">${id?'编辑任务':'新建任务'}</h2><button class="icon-button" type="button" data-action="close-dialog" aria-label="关闭">${svg('close')}</button></div><form id="editor-form"><div class="modal-body">${formField('任务名称 *','title',t.title,'text','required maxlength="180" placeholder="例如：验证项目的核心流程"')}${textarea('任务说明（可选）','description',t.description)}
${formSelect('关联项目','project_id',String(t.project_id||''),[['','不关联项目'],...state.projects.map(p=>[String(p.id),p.name])])}<div class="form-2col">${formSelect('进度','status',t.status,Object.entries(taskMap))}${formSelect('优先级','priority',t.priority,Object.entries(priorityMap))}</div>
<div class="form-2col">${formField('计划在哪天做','plan_date',t.plan_date||'','date')}${formField('最晚截止日期','due_date',t.due_date||'','date')}</div>
</div>${modalButtons(id,'task')}</form>`;dlg.showModal();}
async function saveForm(e){if(e.target.id!=='editor-form')return;e.preventDefault();const dlg=$('editor');if(!['project','task'].includes(dlg.dataset.kind))return;const isProject=dlg.dataset.kind==='project';const id=dlg.dataset.id;const fd=new FormData(e.target);const body=Object.fromEntries(fd.entries());for(const date of ['due_date','plan_date'])if(date in body&&!body[date])body[date]=null;
if(!isProject)body.project_id=body.project_id?Number(body.project_id):null;
const submit=e.target.querySelector('button[type=submit]');submit.disabled=true;
try{await api(`/${isProject?'projects':'tasks'}${id?'/'+id:''}`,{method:id?'PUT':'POST',body});dlg.close();await load();toast(id?'保存成功':'创建成功');}
catch(err){toast(err.message);}finally{submit.disabled=false;}}
async function toggleTask(id,checked){const t=state.tasks.find(t=>t.id===id);if(!t)return;const body={title:t.title,description:t.description,project_id:t.project_id,status:checked?'done':'todo',priority:t.priority,due_date:t.due_date,plan_date:t.plan_date};try{await api(`/tasks/${id}`,{method:'PUT',body});await load();toast(checked?'又完成一件事 ✦':'已改回待开始');}catch(e){toast(e.message);await load();}}
async function deleteItem(kind,id){if(!confirm(`确定删除这个${kind==='project'?'项目':'任务'}吗？${kind==='project'?'关联任务将保留，但不再属于该项目。':''}`))return;try{await api(`/${kind==='project'?'projects':'tasks'}/${id}`,{method:'DELETE'});$('editor').close();await load();toast('已删除');}catch(e){toast(e.message);}}
async function exportBackup(){try{const res=await fetch('/api/export',{headers:{'X-Workspace-Request':'1'},credentials:'same-origin'});if(!res.ok)throw Error('备份导出失败');const blob=await res.blob();const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=`daylight-backup-${today()}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);toast('备份已准备好');}catch(e){toast(e.message);}}
async function logout(){try{await api('/logout',{method:'POST'});}catch{}showAuth();$('password').value='';}

// Delegated controls remain active after any view refresh.
document.addEventListener('click',async(e)=>{const btn=e.target.closest('button[data-action]');if(!btn)return;const a=btn.dataset.action;const id=Number(btn.dataset.id);
if(a==='view')return go(btn.dataset.view);
if(a==='view-project'){state.projectDetailId=id;return go('project-detail');}
if(a==='new-project-task')return openTask(null,{project_id:id});
if(a==='new-project')return openProject();
if(a==='edit-project')return openProject(id);
if(a==='new-task')return openTask();
if(a==='new-goal')return openTask(null,{plan_date:today()});
if(a==='new-date-task')return openTask(null,{plan_date:state.selectedDate});
if(a==='edit-task')return openTask(id);
if(a==='close-dialog')return $('editor').close();
if(a==='delete-project'||a==='delete-task')return deleteItem(a.endsWith('project')?'project':'task',id);
if(a==='month-prev'||a==='month-next'){state.calendarMonth=new Date(state.calendarMonth.getFullYear(),state.calendarMonth.getMonth()+(a==='month-next'?1:-1),1);return render();}
if(a==='select-day'){state.selectedDate=btn.dataset.date;return render();}
if(a==='export')return exportBackup();
if(a==='logout')return logout();
if(a==='menu'){document.querySelector('.sidebar').classList.toggle('open');$('mobile-scrim').hidden=false;return;}
});
$('mobile-scrim').addEventListener('click',()=>{document.querySelector('.sidebar').classList.remove('open');$('mobile-scrim').hidden=true;});
document.addEventListener('change',(e)=>{if(e.target.classList.contains('task-check'))return toggleTask(Number(e.target.dataset.taskId),e.target.checked);
if(e.target.id==='task-filter'){state.taskFilter=e.target.value;render();}
if(e.target.id==='task-project'||e.target.id==='project-filter'){state.projectFilter=e.target.value;render();}});
document.addEventListener('input',(e)=>{if(e.target.id==='task-search'||e.target.id==='project-search'){const at=e.target.selectionStart;state.search=e.target.value;render();const input=$(e.target.id);if(input){input.focus();input.setSelectionRange(at,at);}}});
document.addEventListener('submit',saveForm);
$('login-form').addEventListener('submit',async(e)=>{e.preventDefault();const btn=e.target.querySelector('button');btn.disabled=true;$('login-error').textContent='';try{await api('/login',{method:'POST',body:{password:$('password').value}});showShell();$('password').value='';await load();}catch(err){$('login-error').textContent=err.message;}finally{btn.disabled=false;}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('editor').open)$('editor').close();});
(async()=>{try{await api('/session');showShell();await load();}catch{showAuth();}})();
