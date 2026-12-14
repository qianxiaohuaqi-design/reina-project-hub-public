"use strict";
// Pure, lossless adapter for the owner UI. The server remains the authority.
(function(root,factory){const value=factory();if(typeof module==="object"&&module.exports)module.exports=value;else root.DaylightPolicy=value;})(typeof globalThis!=="undefined"?globalThis:this,function(){
  const modules=[
    {id:"project",title:"项目管理",icon:"▦",description:"项目、任务、里程碑、功能与工作活动",flexible:true},
    {id:"studio",title:"Studio 创意工作室",icon:"▤",description:"文件、目录、附件、版本、回收站与备份",flexible:true},
    {id:"own",title:"AI 自己的日常",icon:"✦",description:"自己的目标、日历、心情、贴纸、备注",scope:"self"},
    {id:"human",title:"我的个人日常",icon:"◷",description:"你的目标、日历、心情、贴纸、备注",scope:"owner:human"},
    {id:"shared",title:"共同协作空间",icon:"♧",description:"共同目标、日历、留言、回忆、专注、周报",scope:"*"}
  ];
  const labels={deny:"禁止访问",read:"仅查看",approval:"操作需审批",direct:"直接操作",custom:"自定义"};
  const names={project:"项目",task:"任务",milestone:"里程碑",feature:"功能",activity:"工作活动","studio.file":"文件","studio.directory":"文件夹","studio.trash":"回收站","studio.backup":"备份","studio.attachment":"附件","studio.version":"历史版本","daily.goal":"每日目标","daily.calendar":"私人日历","daily.mood":"心情","daily.sticker":"贴纸","daily.note":"备注","daily.heatmap":"活跃热力图","shared.goal":"共同目标","shared.calendar":"共同日历","shared.message":"留言","shared.memory":"共同回忆","shared.focus":"专注时间","shared.report":"工作周报",audit:"自己的审计记录"};
  const actions={record:"记录",list:"列出",read:"查看",search:"搜索",summary:"汇总",read_own:"查看",create:"创建",update:"编辑",write:"写入",complete:"完成",delete:"删除",archive:"归档",restore:"恢复",reorder:"排序",create_draft:"创建草稿",update_draft:"编辑草稿",submit_review:"提交验收",update_status:"更新状态",unlink_milestone:"解除里程碑关联",move:"移动",rename:"重命名",import:"导入",export:"导出",convert:"转换"};
  function capabilityLabel(cap){const i=cap.lastIndexOf("."),name=cap.slice(0,i),act=cap.slice(i+1);return (names[name]||name)+" · "+(actions[act]||act)}
  function family(cap){if(/^(project|task|milestone|feature|activity)\./.test(cap))return "project";if(cap.startsWith("studio."))return "studio";if(cap.startsWith("daily."))return "daily";if(cap.startsWith("shared."))return "shared";return "other"}
  function group(rule){const f=family(rule.capability);if(f!=="daily")return f;return rule.scope==="self"?"own":rule.scope==="owner:human"?"human":"daily-other"}
  function groupCaps(id,caps){return caps.filter(cap=>family(cap)===(id==="own"||id==="human"?"daily":id))}
  const read=cap=>/\.(list|read|search|summary|read_own)$/.test(cap);
  const sensitive=cap=>/\.(delete|archive|restore|import|export|unlink_milestone)$/.test(cap);
  function validScope(id,s){if(id==="project")return s==="*"||/^project:(?:[0-9]+|workspace|unassigned)$/.test(s);if(id==="studio")return s==="*"||s==="studio:root"||/^(dir|file):[^\s]+$/.test(s);return modules.find(m=>m.id===id)?.scope===s}
  function compile(id,mode,scopes,protect,caps){
    if(mode==="deny")return [];
    if(!["read","approval","direct"].includes(mode)||!scopes.length||scopes.some(s=>!validScope(id,s)))throw Error("请先选择有效的授权范围");
    const unique=[...new Set(scopes)];
    if(unique.includes("*")&&unique.length!==1)throw Error("全部范围与单独资源不能同时选择");
    return groupCaps(id,caps).filter(c=>mode!=="read"||read(c)).flatMap(cap=>unique.map(scope=>({capability:cap,scope,mode:read(cap)?"direct":mode==="approval"||protect&&sensitive(cap)?"approval":"direct"})));
  }
  const signature=rules=>JSON.stringify(rules.map(r=>JSON.stringify([r.capability,r.scope,r.mode])).sort());
  function describe(id,rules,caps,dailyEnabled){
    const selected=rules.filter(r=>group(r)===id);
    const legacy=(id==="own"||id==="human")&&rules.some(r=>group(r)==="daily-other");
    const scopes=[...new Set(selected.map(r=>r.scope))];
    if(legacy)return {mode:"custom",scopes:[],protect:true,legacy:true,count:selected.length};
    if(!selected.length)return {mode:"deny",scopes:[],protect:true,count:0};
    if((id==="own"&&!dailyEnabled)||scopes.some(s=>!validScope(id,s))||scopes.includes("*")&&scopes.length>1)return {mode:"custom",scopes:[],protect:true,count:selected.length};
    for(const mode of ["read","approval","direct"])for(const protect of [true,false]){
      if(signature(compile(id,mode,scopes,protect,caps))===signature(selected))return {mode,scopes,protect,count:selected.length};
    }
    return {mode:"custom",scopes:[],protect:true,count:selected.length};
  }
  function replaceGroup(id,rules,next){
    if((id==="own"||id==="human")&&rules.some(r=>group(r)==="daily-other"))throw Error("存在跨日常空间的高级规则，请先在高级设置中处理，或明确重新应用预设。");
    return [...rules.filter(r=>group(r)!==id),...next];
  }
  function preset(name,caps,scopeChoice="all"){
    if(name==="deny")return {rules:[],enabled:false,dailyEnabled:false};
    if(!["read","partner","full"].includes(name))throw Error("未知授权方案");
    const modes=name==="read"?["read","read","deny","deny","read"]:name==="partner"?["direct","direct","direct","deny","direct"]:["direct","direct","direct","direct","direct"];
    const rules=modules.flatMap((m,i)=>m.flexible&&scopeChoice==="choose"?[]:compile(m.id,modes[i],[m.scope||"*"],name!=="full",caps));
    if(caps.includes("audit.read_own"))rules.push({capability:"audit.read_own",scope:"self",mode:"direct"});
    return {rules,enabled:true,dailyEnabled:name!=="read",pending:scopeChoice==="choose"?modules.filter(m=>m.flexible).map(m=>m.id):[]};
  }
  return {modules,labels,capabilityLabel,family,group,groupCaps,read,sensitive,validScope,compile,signature,describe,replaceGroup,preset};
});
