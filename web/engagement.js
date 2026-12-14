/* V0.3: truthful daily activity, mood stickers, and understated motion. */
'use strict';
const diaryStickers = [['🌱','有进展'],['✨','新灵感'],['📚','学习'],['💻','开发'],['☕','休息'],['🌙','晚间'],['🎨','创作'],['🧩','解决难题'],['🎯','达成目标'],['🌸','好心情'],['🧠','思考'],['🌈','开心']];
const diaryMoods = [['great','开心'],['good','不错'],['neutral','平静'],['tired','疲惫'],['low','低落']];
state.daily = {};
state.heatMetric = 'completed_tasks';
state.calendarLoadedYear = null;
function calendarData(day) {return state.daily[day] || {day,completed_tasks:0,active_projects:0,events:0,stickers:[],mood:'',note:''};}
async function loadCalendarYear(year) {
  const start = `${year}-01-01`, end = `${year}-12-31`;
  const result = await api(`/calendar/heatmap?start=${start}&end=${end}`);
  for (const day of result.days) state.daily[day.day] = day;
  state.calendarLoadedYear = year;
}
async function loadRecentActivity() {
  const end=new Date(); const start=new Date(end.getFullYear(),end.getMonth(),end.getDate()-83);
  const result=await api(`/calendar/heatmap?start=${datestr(start)}&end=${datestr(end)}`);
  for(const day of result.days) state.daily[day.day]=day;
}
// Preserve the earlier app bootstrap and task reload behavior.
const baseLoad = load;
load = async function() {
  await baseLoad();
  try {await Promise.all([loadCalendarYear(state.calendarMonth.getFullYear()), loadRecentActivity()]);
    if (state.view === 'calendar' || state.view === 'dashboard') render();
  } catch (e) {toast(`活动日历暂不可用：${e.message}`);}
};
function heatCell(day, subtle=false){
  const item = calendarData(day), n=Number(item[state.heatMetric]||0);
  return Math.min(n===0?0:n===1?1:n<=3?2:n<=6?3:4, 4);
}
function heatLegend(){return `<div class="heat-legend">少 ${[0,1,2,3,4].map(v=>`<i class="heat-level heat-${v}"></i>`).join('')} 多</div>`;}
function heatmapYear() {
  const now=new Date();let base=new Date(now.getFullYear(),now.getMonth(),now.getDate());
  // 12 full columns of weeks, chronological; Sunday first.
  base.setDate(base.getDate()-83);
  const dates=Array.from({length:84},(_,i)=>{const d=new Date(base);d.setDate(base.getDate()+i);return datestr(d);});
  return `<section class="surface heatmap-card"><div class="heat-header"><div><div class="eyebrow">DAILY ACTIVITY</div><h3>最近 12 周的脚印</h3><p>只统计实际记录的完成与变更，不按任务计划推测。</p></div><div class="heat-choices" role="group" aria-label="热力图指标"><button class="heat-pill ${state.heatMetric==='completed_tasks'?'on':''}" data-action="heat-metric" data-metric="completed_tasks">完成任务</button><button class="heat-pill ${state.heatMetric==='active_projects'?'on':''}" data-action="heat-metric" data-metric="active_projects">有记录的项目</button></div></div><div class="heat-scroll"><div class="heat-grid" role="group" aria-label="最近12周工作记录">${dates.map(d=>{const n=calendarData(d)[state.heatMetric]||0;return `<button class="heat-box heat-${heatCell(d)}" type="button" data-action="heat-day" data-date="${d}" aria-label="${d}: ${n}${state.heatMetric==='completed_tasks'?'项完成任务':'个活动项目'}" title="${d} · ${n}${state.heatMetric==='completed_tasks'?'项任务':'个项目'}"></button>`}).join('')}</div></div><div class="heat-footer"><small>较早的完成记录可能不完整 · 时区按服务器配置</small>${heatLegend()}</div></section>`;
}
function daySheet(day) {
 const x=calendarData(day), dateObj=new Date(`${day}T12:00:00`);
 return `<div class="daily-panel"><div class="daily-title"><div><span class="eyebrow">DAY MARKS</span><h3>${dateObj.getMonth()+1}月${dateObj.getDate()}日 · ${weekday(dateObj)}</h3></div><button class="btn" type="button" data-action="edit-day" data-date="${day}">${svg('edit')} 编辑印记</button></div><div class="day-stat-row"><span><strong>${x.completed_tasks}</strong> 已完成任务</span><span><strong>${x.active_projects}</strong> 有记录项目</span></div>${x.stickers.length?`<div class="day-sticker-list" aria-label="每日贴纸">${x.stickers.map(emoji=>`<span class="day-sticker">${emoji}</span>`).join('')}</div>`:'<p class="day-empty">今天还没有贴纸，给这一天留个小记号吧。</p>'}${x.note?`<div class="day-note-copy">${esc(x.note)}</div>`:''}</div>`;
}
function enhancedCalendar() {
 const m=state.calendarMonth,first=new Date(m.getFullYear(),m.getMonth(),1),offset=first.getDay(),ndays=new Date(m.getFullYear(),m.getMonth()+1,0).getDate();
 const cells=[];
 for(let i=0;i<Math.ceil((offset+ndays)/7)*7;i++){
   const d=new Date(m.getFullYear(),m.getMonth(),i-offset+1),ds=datestr(d),ts=dateTasks(ds),log=calendarData(ds);
   cells.push(`<button type="button" data-action="select-day" data-date="${ds}" class="calendar-cell enhanced-cell ${d.getMonth()!==m.getMonth()?'muted':''} ${ds===today()?'today':''} ${ds===state.selectedDate?'selected':''}" aria-label="${ds}，${ts.length}项计划，${log.completed_tasks}项完成"><span class="calendar-number">${d.getDate()}</span><span class="calendar-stickers">${(log.stickers||[]).slice(0,3).map(s=>`<span>${s}</span>`).join('')}</span><span class="calendar-dots">${ts.slice(0,4).map(t=>`<b class="${t.due_date===ds?'deadline':''}"></b>`).join('')}</span><span class="calendar-activity heat-${heatCell(ds)}"></span></button>`);
 }
 const ts=dateTasks(state.selectedDate);
 return `${header('YOUR TIME','让计划有序，<span class="gradient">也给生活留白。</span>','日历显示计划、实际完成记录，以及你为每天留下的印记。',`<button class="btn primary" data-action="new-task">${svg('plus')} 添加任务</button>`)}
 ${heatmapYear()}
 <div class="calendar-layout enhanced-calendar"><div class="calendar-wrap"><div class="calendar-head"><span class="calendar-month">${m.getFullYear()} 年 ${m.getMonth()+1} 月</span><div class="calendar-nav"><button class="icon-button" data-action="month-prev" aria-label="上个月">${svg('left')}</button><button class="icon-button" data-action="month-next" aria-label="下个月">${svg('chevron')}</button></div></div><div class="calendar-day-heads">${['日','一','二','三','四','五','六'].map(x=>`<div>${x}</div>`).join('')}</div><div class="calendar-days">${cells.join('')}</div><div class="task-meta" style="margin-top:18px"><span class="calendar-dots"><b></b></span> 计划目标 <span class="calendar-dots"><b class="deadline"></b></span> 截止日期 <span class="calendar-activity heat-2" style="position:static;display:inline-block;width:13px;height:6px"></span> 活动量</div></div><div class="calendar-right-panel">${daySheet(state.selectedDate)}${section('当日任务','计划事项与截止日期')}${ts.length?sorted(ts).map(t=>taskHtml(t)).join(''):empty('这一天没有安排任务。')}<button class="btn" style="margin-top:15px" data-action="new-date-task">${svg('plus')} 添加这一天的任务</button></div></div>`;
}
renderCalendar=enhancedCalendar;
function editDaily(day){
 const v=calendarData(day),dlg=$('editor');dlg.dataset.kind='daily-note';dlg.dataset.day=day;
 const stickerChoices=diaryStickers.map(([emoji,label])=>`<label class="sticker-choice"><input type="checkbox" name="stickers" value="${emoji}" ${(v.stickers||[]).includes(emoji)?'checked':''}><span>${emoji}</span><small>${label}</small></label>`).join('');
 dlg.innerHTML=`<div class="modal-head"><h2 id="editor-title">${prettyDate(day)} · 每日印记</h2><button class="icon-button" type="button" data-action="close-dialog" aria-label="关闭">${svg('close')}</button></div><form id="daily-note-form"><div class="modal-body">${formSelect('今天的心情','mood',v.mood||'',[['','暂不记录'],...diaryMoods])}<div class="form-row"><label>今天的贴纸（最多 6 个）</label><div class="sticker-grid">${stickerChoices}</div></div>${textarea('今天的碎碎念（可选）','note',v.note||'')}<p class="day-form-hint">贴纸和心情不会影响项目完成率；它们只是这一天的个人印记。</p></div><div class="modal-actions"><button type="button" class="btn" data-action="close-dialog">取消</button><button type="submit" class="btn primary">${svg('check')} 保存这一天</button></div></form>`;
 dlg.showModal();
}
document.addEventListener('click',async (e)=>{
 const b=e.target.closest('button[data-action]');if(!b)return;
 if(b.dataset.action==='edit-day')editDaily(b.dataset.date);
 if(b.dataset.action==='heat-metric'){state.heatMetric=b.dataset.metric;render();}
 if(b.dataset.action==='heat-day'){
   state.selectedDate=b.dataset.date;
   const d=new Date(`${state.selectedDate}T12:00:00`);
   state.calendarMonth=new Date(d.getFullYear(),d.getMonth(),1);
   go('calendar');
   if(state.calendarLoadedYear!==d.getFullYear()) {try{await loadCalendarYear(d.getFullYear());render();}catch(err){toast(err.message);}}
 }
 if(b.dataset.action==='month-prev'||b.dataset.action==='month-next'){
  const year=state.calendarMonth.getFullYear();
  if(state.calendarLoadedYear!==year){try{await loadCalendarYear(year);render();}catch(err){toast(err.message);}}
 }
});
document.addEventListener('submit',async(e)=>{
 if(e.target.id!=='daily-note-form')return;
 e.preventDefault();const day=$('editor').dataset.day;
 const selected=[...e.target.querySelectorAll('input[name=stickers]:checked')].map(x=>x.value);
 if(selected.length>6){toast('最多选择六张贴纸');return;}
 const body={stickers:selected,mood:e.target.elements.mood.value,note:e.target.elements.note.value};
 const btn=e.target.querySelector('button[type=submit]');btn.disabled=true;
 try{
  const n=await api(`/calendar/days/${day}`,{method:'PUT',body});
  state.daily[day]={...calendarData(day),...n};$('editor').close();render();toast('已留下一枚今日印记 ✨');
 }catch(err){toast(err.message);}finally{btn.disabled=false;}
});

// Cosmetic liquid highlight; only read pointer coordinates when motion is allowed.
if (window.matchMedia && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
 document.addEventListener('pointermove', (e)=>{
  const card=e.target.closest('.focus-panel,.heatmap-card,.project-card');
  if(!card)return;
  const rect=card.getBoundingClientRect();
  card.style.setProperty('--glow-x',`${e.clientX-rect.left}px`);
  card.style.setProperty('--glow-y',`${e.clientY-rect.top}px`);
 },{passive:true});
}
