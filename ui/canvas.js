const seed = JSON.parse(document.getElementById('payload').textContent)
const rowPitch=202, paddedNodeHeight=182, baseScale=0.68
const palette = {start:'var(--sub)',init:'var(--sub)',step:'var(--sub)',submitted:'var(--warn)',
  accepted:'var(--ok)',failed:'var(--bad)',rejected:'var(--bad)',unknown:'var(--sub)',future:'#8694ab'}
const labels = {start:'启动中',init:'执行中',step:'执行中',submitted:'待复核',accepted:'已验收',
  failed:'未完成',rejected:'验收未通过',unknown:'状态未知',future:'未启动'}
const paths = {
  spark:'M12 2v20M3 7l18 10M3 17L21 7',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
  audit:'M12 2L3 6v6q0 6 9 10 9-4 9-10V6zM8 12l3 3 5-6',
  layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  terminal:'M3 4h18v16H3zM7 9l3 3-3 3m6 0h4',
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2',
  moon:'M20 15A9 9 0 0 1 9 3a9.5 9.5 0 1 0 11 12Z',
  monitor:'M2 4h20v13H2zM12 17v4M8 21h8',
  pulse:'M1 12h6l3-8 4 16 3-8h6',
  reload:'M21 4v6h-6M3 20v-6h6M21 10a9 9 0 0 0-17-2M3 14a9 9 0 0 0 17 2',
  tree:'M2 9h6v6H2zM16 3h6v6h-6zM16 15h6v6h-6zM8 12h4m4-6h-4v12h4',
  layout:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  search:'M17 17l5 5M19 11a8 8 0 1 0-16 0 8 8 0 1 0 16 0',
  panel:'M3 4h18v16H3zM15 4v16',fit:'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',
  bars:'M3 5h8M7 12h10M12 19h9',list:'M7 5h14M7 12h14M7 19h14M3 5h.1M3 12h.1M3 19h.1',
  back:'M4 4v16M20 5L8 12l12 7z',close:'M6 6l12 12M6 18L18 6',play:'M6 4l13 8-13 8z',pause:'M8 5v14M16 5v14'
}
const shortTitle = text => Array.from(text).slice(0,10).join('')
const parse = rows => rows.map(r=>{
  const workTitle=shortTitle(r.workTitle||r.work)
  return {...r,taskTitle:shortTitle(r.taskTitle||r.task),workTitle,
    events:r.events.map(e=>({...e,ms:Date.parse(e.at),work:workTitle}))}
})
const done = r=>r.events.find(e=>['submitted','failed','unknown'].includes(e.kind))
const status = r=>r.events.at(-1).kind
const usage=r=>r && done(r)?.usage
const isNum=v=>typeof v==='number'&&Number.isFinite(v)
const fmtScaled=(scaled,unit='')=>{
  const whole=Math.floor(scaled/100), frac=scaled%100
  return frac?`${whole}.${String(frac).padStart(2,'0').replace(/0+$/,'')}${unit}`:`${whole}${unit}`
}
const num=v=>{
  if(!isNum(v))return '—'
  const sign=v<0?'-':'', abs=Math.abs(v)
  if(abs<1000){
    const scaled=Math.round(abs*100)
    return sign+(scaled>=100000?'1k':fmtScaled(scaled))
  }
  const kScaled=Math.round(abs/10)
  if(kScaled<100000)return sign+fmtScaled(kScaled,'k')
  return sign+fmtScaled(Math.round(abs/10000),'m')
}
const exactNum=v=>isNum(v)?v.toLocaleString('en-US'):'—'
const exactTitle=(v,suffix=' token')=>isNum(v)?`${v.toLocaleString('en-US')}${suffix}`:undefined
const rateText=v=>{
  if(!isNum(v))return '—'
  const s=v.toFixed(1).replace(/\.0$/,'')
  return `${s==='-0'?'0':s}%`
}
const pctInt=(known,total)=>total?`${Math.round(known*100/total)}%`:'—'
const duration=n=>[Math.floor(n/60000),Math.floor(n/1000)%60].map(v=>String(v).padStart(2,'0')).join(':')
const phases={starting:'启动中',reading:'读取材料',tool:'执行工具',waiting:'等待响应',responding:'接收响应'}
const timeoutReasons={idle:'无进展超时',limit:'总时限超时',stopped:'已人工停止'}
const timeoutOf=r=>r.events.findLast(e=>e.timeout)?.timeout
const failureOf=r=>r.events.findLast(e=>e.failure)?.failure
const failureLabel=r=>failureOf(r)?.label||timeoutReasons[timeoutOf(r)?.reason]||
  ({failed:'失败未分类',rejected:'验收未通过',unknown:'状态未知'}[status(r)])
const stateLabel=r=>failureLabel(r)||phases[r.events.at(-1).phase]||labels[status(r)]
const fixed=t=>t.mode?t.mode==='fixed':t.max_seconds===t.idle_seconds
// Match scoring.delivered even for snapshots containing obsolete per-run scores.
const delivered=r=>['accepted','rejected'].includes(status(r))&&
  (!r.takeover||(status(r)==='rejected'&&r.audit?.verified))&&
  r.events.some(e=>e.kind==='submitted')&&!r.events.some(e=>
    ['failed','unknown'].includes(e.kind)||e.failure||e.timeout?.reason)
const runScore=(r,report)=>delivered(r)?report?.scores?.[r.run]:null
const graded=a=>isNum(a.report?.score)&&a.runs.some(delivered)
const engine=r=>r?.engine||r?.resolution?.observedEngine||(r?'未知':'待启动')
const modelName=r=>done(r)?.selected_model||'未记录'
const taskLabel=r=>({start:'执行中',step:'执行中',init:'执行中',submitted:'待复核',accepted:'已验收'}[status(r)]||'需处理')
const taskFlow=(doc,runs=[])=>{
  if(!doc)return []
  // Only link runs explicitly identified by this plan or a historical handoff.
  // Handoffs arrive in insertion order. The server marks superseded ones stale.
  const linked=new Map(),latest=new Map(),byWork=new Map()
  for(const r of doc.runs)if(!r.stale)linked.set(r.run,r.work)
  for(const h of doc.handoffs){
    if(h.stale)continue
    latest.set(h.work,h)
    if(h.run)linked.set(h.run,h.work)
  }
  for(const r of runs){
    const name=linked.get(r.run)
    if(!name)continue
    if(!byWork.has(name))byWork.set(name,[])
    byWork.get(name).push(r)
  }
  const norm=v=>v.trim().toLowerCase()
  return Object.entries(doc.plan.works).map(([name,work])=>{
    const resolved=doc.plan.assessment?.resolved[name]
    const deps=Object.keys(work.deps||{})
    const plannedEngine=resolved?.engine
    const plannedModel=resolved?.model||work.model
    const source=resolved?.source==='native'?'原生代理':resolved?.lead?'主控':''
    const planned=[source,plannedEngine||work.owner,plannedModel].filter(Boolean).join(' · ')
    const handoff=latest.get(name)
    const workRuns=byWork.get(name)||[]
    const r=workRuns.at(-1)
    const direct=handoff&&['native','lead'].includes(handoff.source)
    const prefix=direct?(handoff.source==='native'?'原生代理':'主控'):''
    // Compare engine identifiers only. Older rows may only have a display name.
    const observedKey=direct?handoff.execution?.engine:r?.resolution?.observedEngine
    const actualEngine=observedKey||(!direct&&r?.engine)
    const actualModel=direct?handoff.execution?.model:r&&(done(r)?.selected_model||r.resolution?.observed)
    const reason=direct?handoff.execution?.reason:r?.resolution?.reason
    const actual=!handoff&&!r?'未启动':[prefix,actualEngine||(!direct&&'执行端未知'),actualModel||'模型未知'].filter(Boolean).join(' · ')
    const state=direct?'已交接':r?stateLabel(r):handoff?'已交接':labels.future
    const color=direct?palette.accepted:r?palette[status(r)]:palette.future
    const diffs=[]
    if(plannedEngine&&observedKey&&norm(plannedEngine)!==norm(observedKey)){
      diffs.push(`执行端偏离：${plannedEngine} → ${actualEngine}`)
    }
    if(plannedModel&&actualModel&&norm(plannedModel)!==norm(actualModel)){
      diffs.push(`模型偏离：${plannedModel} → ${actualModel}`)
    }
    const deviation=diffs.length?diffs.join(' · ')+`（${reason||'原因未上报'}）`:''
    return {name,role:work.role,deps,planned,actual,state,color,deviation,handoff,runs:workRuns}
  })
}
const summarize=(task,runs,doc)=>{
  const first=runs[0]?.events[0].ms??Date.parse(doc.decisions[0].at)
  const last=Math.max(first,...runs.map(r=>r.events.at(-1).ms),
    ...(doc?.decisions||[]).map(d=>Date.parse(d.at)),...(doc?.handoffs||[]).map(h=>Date.parse(h.at)),
    ...(doc?.closed&&doc.closure?[Date.parse(doc.closure.at)]:[]))
  const elapsed=last-first
  const totals=runs.map(r=>usage(r)?.total_tokens).filter(isNum)
  const agyTokens=totals.length?totals.reduce((a,b)=>a+b,0):null
  const agyComplete=runs.length>0&&totals.length===runs.length
  const initial=[...new Map([...runs].reverse().map(r=>[r.work,r])).values()]
  const current=new Set(doc?.runs?.filter(r=>!r.stale).map(r=>r.run))
  const eligible=runs.filter(r=>!doc||current.has(r.run))
  const latest=[...new Map(eligible.map(r=>[r.work,r])).values()]
  const pending=doc?.closed?[]:doc?eligible.filter(r=>!done(r)||status(r)==='submitted'||
    (latest.includes(r)&&doc.missing.includes(r.work)&&taskLabel(r)==='需处理'&&!r.takeover)):
    latest.filter(r=>status(r)!=='accepted'&&!r.takeover)
  const states=pending.map(taskLabel)
  const state=doc?.closed?'已结项':doc?.mode==='blocked'?'受阻':
    ['需处理','待复核','执行中'].find(k=>states.includes(k))||
    (doc?(doc.missing.length?'待交接':'待结项'):latest.some(r=>r.takeover)?'已接管':'已验收')
  const followUp=!['已结项','已验收','已接管'].includes(state)
  const color=({'已验收':palette.accepted,'需处理':palette.failed,'受阻':palette.failed,
    '待复核':palette.submitted,'待交接':palette.submitted,'待结项':palette.submitted})[state]||palette.init
  const next=pending.map(r=>r.workTitle+' · '+stateLabel(r)).join('　')||
    (doc?.missing?.length?'缺少交接 · '+doc.missing.join('、'):doc?.plan?.reason)
  const report=runs.find(r=>r.assessment)?.assessment
  const leadTokens=isNum(report?.lead_tokens)?report.lead_tokens:null
  const baselineTokens=isNum(report?.baseline_tokens)&&report.baseline_tokens>0?report.baseline_tokens:null
  const totalTokens=leadTokens!=null&&agyComplete?leadTokens+agyTokens:null
  const gptSaved=baselineTokens!=null&&leadTokens!=null?(baselineTokens-leadTokens)*100/baselineTokens:null
  const totalSaved=baselineTokens!=null&&totalTokens!=null
    ?(isNum(report?.saved)?report.saved:(baselineTokens-totalTokens)*100/baselineTokens)
    :null
  return {task,title:runs[0]?.taskTitle||shortTitle(doc.plan.goal),project:runs[0]?.project||'',
    projectTitle:runs[0]?.projectTitle||'未归类',runs,first,elapsed,last,initial,pending,followUp,next,models:[...new Set(runs.map(modelName))],state,color,
    covered:totals.length,tokens:agyTokens,leadTokens,baselineTokens,totalTokens,gptSaved,totalSaved,report}
}
// Theme follows this browser. Navigation belongs to the current tab only.
const themeKey='melon-board.theme', pageKey='melon-board.page'
function readSetting(storage,key){
  try{return JSON.parse(globalThis[storage].getItem(key))}
  catch{return null} // Storage may be disabled or contain an old, invalid value.
}
function saveSetting(storage,key,value){
  try{globalThis[storage].setItem(key,JSON.stringify(value))}
  catch{ /* Keep the current view usable when browser storage is unavailable. */ }
}
function restorePage(){
  const saved=readSetting('sessionStorage',pageKey)
  if(!saved)return {}
  if(saved.screen==='task'){
    const runs=seed.runs.filter(r=>r.task===saved.task)
    const hasDoc=seed.documents?.some(d=>d.task===saved.task)
    if(!runs.length&&!hasDoc)return {screen:'history'}
    const index=runs.findIndex(r=>r.run===saved.run)
    return {screen:'task',task:saved.task,detail:!!runs.length&&saved.detail===true,planOpen:!!hasDoc&&(!runs.length||saved.planOpen===true),
      view:[0,1,2].includes(saved.view)?saved.view:0,
      chosen:saved.run===null?0:index<0?1:index+1,panel:saved.panel===true}
  }
  if(saved.screen==='policy')return {screen:'policy',policyTab:[0,1,2,3].includes(saved.policyTab)?saved.policyTab:0}
  return ['home','history','analysis','documents'].includes(saved.screen)?{screen:saved.screen}:{}
}
const savedTheme=readSetting('localStorage',themeKey)
const app=Vue.createApp({
  data:()=>({planOpen:false,controlNotes:{},live:seed.live,offline:false,rows:parse(seed.runs),task:seed.runs.at(-1)?.task,
    lookup:'',theme:['Light','Dark','System'].includes(savedTheme)?savedTheme:'Light',paused:false,showRecent:true,windowSize:seed.runs.length>20?20:0,
    menu:[['home','总览','layout'],['history','任务中心','layers'],['documents','任务交接','list'],['policy','代理策略','tree'],['analysis','数据分析','bars']],
    grouped:readSetting('localStorage','melon-board.grouped')!==false,
    projectOpen:readSetting('localStorage','melon-board.open')||{},
    documents:seed.documents||[],analysis:seed.analysis,
    strategy:seed.strategy,policyTab:0,finding:null,
    applying:false,draftMessage:'',
    grading:'全部',failureFilter:'',now:Date.now(),
    category:'',modelFilter:'',plotMode:0,periodOnly:false,
    screen:'home',detail:false,collapsed:innerWidth<1080,filter:'',scope:'全部',ranks:seed.rankings,traceZoom:1,
    tokens:[['input_tokens','输入'],['output_tokens','输出'],['thinking_tokens','思考'],['cache_read_tokens','缓存读取'],['total_tokens','总计']],
    dimensions:[['quality','交付质量',50],['speed','时效',20],['rework','返工控制',15],['economy','用量节约',15]],
    view:0,panel:innerWidth>850,chosen:1,query:'',cursor:null,speed:4,playing:false,
    offsets:{},x:0,y:0,z:baseScale,w:0,h:0,drag:null,...restorePage()}),
  computed:{
    pageState(){
      const screen=this.screen
      if(screen==='task')return {screen,task:this.task,detail:this.detail,planOpen:this.showPlan,view:this.view,
        run:this.runs[this.chosen-1]?.run??null,panel:this.panel}
      return screen==='policy'?{screen,policyTab:this.policyTab}:{screen}
    },
    canControl(){
      return this.live&&!this.offline&&this.cursor===null&&this.current&&!done(this.current)&&
        this.node.limit?.controllable&&isNum(this.node.limit.extra_seconds)
    },
    awaitingControl(){
      const note=this.controlNotes[this.current?.run]
      return note?.pending&&(!note.minutes||this.node.limit.extra_seconds===note.extra)
    },
    controlNote(){
      const note=this.controlNotes[this.current?.run]
      if(!note||this.cursor!==null)return ''
      if(this.node.limit?.reason==='stopped')return '已停止委派'
      if(note.minutes&&this.node.limit?.extra_seconds>=note.extra+note.minutes*60)return '加时已生效'
      if(!note.pending)return note.message
      if(done(this.current))return '本轮已结束，操作未确认'
      return '请求已发送，等待执行端确认'
    },
    zoom(){return this.z/baseScale},
    summaries(){
      const groups=new Map()
      for(const r of this.rows){
        if(!groups.has(r.task))groups.set(r.task,[])
        groups.get(r.task).push(r)
      }
      const docs=new Map(this.documents.map(d=>[d.task,d]))
      for(const name of docs.keys())if(!groups.has(name))groups.set(name,[])
      return [...groups].map(([name,rs])=>summarize(name,rs,docs.get(name))).sort((a,b)=>b.first-a.first)
    },
    categories(){return [...new Set(this.summaries.map(a=>a.report?.category||'待分类'))]},
    subtitle(){
      const count=this.summaries.length
      if(this.screen==='home')return count?(this.focusTasks.length?'当前有 '+this.focusTasks.length+' 项任务需要跟进':'暂无待跟进的任务')+'　·　近期 '+this.recent.length+' 个任务，'+this.graded.length+' 个已评分':'等待首次委派'
      if(this.screen==='documents')return this.documents.length+' 份任务文档 · 决策、验收项与交付证据'
      if(this.screen==='history')return '显示 '+this.shown.length+' / '+count+' 个任务'+(this.grouped?'，按项目最近活动排序':'，按启动时间倒序')
      if(this.screen==='analysis')return '最近 '+this.recent.length+' 个任务 · '+this.recentRuns.length+' 轮委派'
      return '查看委派规则、实际分工与基于任务记录的优化建议。'
    },
    focusTasks(){return this.summaries.filter(a=>a.followUp).sort((a,b)=>b.last-a.last)},
    recent(){return this.screen==='analysis'&&!this.windowSize?this.summaries:this.summaries.slice(0,this.screen==='analysis'||this.periodOnly?this.windowSize||this.summaries.length:20)},
    ranges(){return [5,10,20].filter(n=>n<this.summaries.length).concat(0)},
    recentRuns(){return this.recent.flatMap(a=>a.runs)},
    drafts(){return this.analysis?.stale?[]:this.strategy.optimization?.drafts||[]},
    reviewItems(){return this.strategy.review?.items||[]},
    reviewStatus(){return this.strategy.stale?'规则或任务已更新，旧诊断已失效。':'暂无主控诊断。'},
    stageCount(){return this.rows.filter(r=>r.route?.stage).length},
    diagnosisHistory(){return this.strategy.optimization?.history||[]},
    diagnosisTitle(){
      if(this.analysis?.stale)return '等待重新分析'
      const count=this.drafts.length+this.reviewItems.length
      if(count)return '有 '+count+' 项建议待复核'
      if(!this.rows.length||!this.analysis?.report)return '等待分析数据'
      return '建议保持当前策略'
    },
    currentBrief(){
      const run=this.current
      if(!run||this.cursor!==null)return null
      const doc=this.documents.find(d=>d.task===run.task)
      if(!doc)return null
      const link=doc.runs.find(r=>r.run===run.run)
      const handoff=doc.handoffs.findLast(h=>h.run===run.run&&h.work===run.work)
      // Historical runs can predate the plan. Only trust an explicit handoff for this run.
      const version=link?.version??handoff?.version
      const plan=doc.decisions.find(p=>p.version===version)
      const work=plan?.works[run.work]
      if(!work||link?.author)return null
      return {version,goal:plan.goal,scope:work.scope,constraints:plan.constraints,
        criteria:work.criteria.map(k=>plan.criteria[k]),summary:handoff?.summary,
        historical:!link,stale:link?.stale||handoff?.stale}
    },
    evidenceStats(){
      const tasks=this.summaries, n=tasks.length
      return [['已评分任务',tasks.filter(graded).length,n],
        ['已报用量的轮次',tasks.reduce((s,a)=>s+a.covered,0),this.rows.length],
        ['主控用量已知',tasks.filter(a=>a.leadTokens!=null).length,n],
        ['有节约率基线',tasks.filter(a=>a.gptSaved!=null||a.totalSaved!=null).length,n]]
    },
    failureOptions(){return [...new Set(this.rows.map(failureLabel).filter(Boolean))]},
    reliability(){
      const all=new Map()
      for(const r of this.recentRuns){
        if(!all.has(engine(r)))all.set(engine(r),[])
        all.get(engine(r)).push(r)
      }
      return [...all].map(([name,runs])=>({
        name,count:runs.length,delivered:runs.filter(delivered).length,
        failed:runs.filter(r=>status(r)==='failed'||(status(r)==='rejected'&&failureOf(r))).length,
        causes:runs.reduce((counts,r)=>{
          const label=failureLabel(r)
          if(label&&(failureOf(r)||status(r)==='failed'))counts.set(label,(counts.get(label)||0)+1)
          return counts
        },new Map()),
        timeouts:runs.filter(r=>['idle','limit'].includes(timeoutOf(r)?.reason)).length,
        unknown:runs.filter(r=>status(r)==='unknown').length,
        pending:runs.filter(r=>status(r)==='submitted').length,
        active:runs.filter(r=>!done(r)).length,
        takeovers:runs.filter(r=>r.takeover).length
      }))
    },
    timeoutGroups(){return !this.analysis?.stale?this.analysis?.report?.timeoutGroups||[]:[]},
    scopes(){
      return ['全部','执行中','待复核','需处理','待交接','待结项','受阻','已验收','已接管','已结项','待评分']
        .map(name=>({name,count:this.summaries.filter(a=>this.inScope(a,name)).length}))
        .filter(s=>s.name==='全部'||s.name===this.scope||(s.count>0&&(s.name!=='已验收'||s.count<this.summaries.length)))
    },
    policies(){
      const categories=new Set(this.summaries.filter(graded).map(a=>a.report.category))
      return [...categories].map(name=>{
        const options=this.ranks.filter(r=>r.category===name)
        const suggested=this.analysis?.stale?null:this.analysis?.report?.suggestions?.find(s=>s.category===name)?.candidate
        const winner=options.find(r=>r.model===suggested?.model && r.agent===suggested.agent && r.stage===suggested.stage &&
            r.role===suggested.role && r.capability===suggested.capability && r.route===suggested.route)
        return {name,options,winner,total:this.summaries.filter(a=>graded(a)&&a.report.category===name).length}
      })
    },
    found(){return this.summaries.filter(a=>this.matchesTask(a,this.lookup))},
    usageSummary(){
      const tasks=this.recent, runs=this.recentRuns
      const leadTasks=tasks.filter(a=>a.leadTokens!=null)
      const leadTokens=leadTasks.length?leadTasks.reduce((s,a)=>s+a.leadTokens,0):null
      const agyRuns=runs.filter(r=>isNum(usage(r)?.total_tokens))
      const agyTokens=agyRuns.length?agyRuns.reduce((s,r)=>s+usage(r).total_tokens,0):null
      const totalTasks=tasks.filter(a=>a.totalTokens!=null)
      const totalTokens=totalTasks.length?totalTasks.reduce((s,a)=>s+a.totalTokens,0):null
      const gptTasks=tasks.filter(a=>a.gptSaved!=null)
      const gptBase=gptTasks.reduce((s,a)=>s+a.baselineTokens,0)
      const gptUsed=gptTasks.reduce((s,a)=>s+a.leadTokens,0)
      const gptSaved=gptTasks.length&&gptBase>0?(gptBase-gptUsed)*100/gptBase:null
      const totalSavedTasks=tasks.filter(a=>a.totalSaved!=null)
      const totalBase=totalSavedTasks.reduce((s,a)=>s+a.baselineTokens,0)
      const totalUsed=totalSavedTasks.reduce((s,a)=>s+a.totalTokens,0)
      const totalSaved=totalSavedTasks.length&&totalBase>0?(totalBase-totalUsed)*100/totalBase:null
      return {
        tasks:tasks.length, runs:runs.length,
        leadTokens, leadKnown:leadTasks.length, leadCoverage:tasks.length?leadTasks.length/tasks.length:0,
        agyTokens, agyKnown:agyRuns.length, agyCoverage:runs.length?agyRuns.length/runs.length:0,
        totalTokens, totalKnown:totalTasks.length, totalCoverage:tasks.length?totalTasks.length/tasks.length:0,
        gptSaved, gptComparable:gptTasks.length, gptBase:gptTasks.length?gptBase:null, gptUsed:gptTasks.length?gptUsed:null,
        totalSaved, totalComparable:totalSavedTasks.length, totalBase:totalSavedTasks.length?totalBase:null, totalUsed:totalSavedTasks.length?totalUsed:null
      }
    },
    passMetric(){
      const decided=this.recent.filter(a=>a.initial.length&&a.initial.every(r=>['accepted','rejected','failed'].includes(status(r))))
      const passed=decided.filter(a=>a.initial.every(r=>status(r)==='accepted')).length
      return ['首次通过率',decided.length?Math.round(passed*100/decided.length)+'%':'—',passed+' / '+decided.length+' 项全部分工首轮通过']
    },
    homeMetrics(){
      if(!this.focusTasks.length)return [this.metrics[0],this.passMetric,this.metrics[1],this.metrics[2]]
      return [...['执行中','待复核','需处理'].map(s=>[s,this.focusTasks.filter(a=>this.inScope(a,s)).length,'按任务去重']),this.metrics[2]]
    },
    usageStats(){
      return [this.tokens[4],...this.tokens.slice(0,4)].map(([key,label])=>{
        const values=this.recentRuns.map(r=>usage(r)?.[key]).filter(isNum)
        return [label,values.length?values.reduce((s,v)=>s+v,0):null,values.length]
      })
    },
    models(){
      const groups=new Map()
      for(const a of this.recent){
        for(const r of a.runs){
          if(!delivered(r))continue
          const name=modelName(r),agent=engine(r),stage=r.route?.stage||'阶段未知'
          const key=JSON.stringify([agent,stage,name])
          if(!groups.has(key))groups.set(key,{name,agent,stage,items:[],scores:new Map()})
          const g=groups.get(key)
          g.items.push(r)
          if(graded(a)&&name!=='未记录'&&isNum(runScore(r,a.report))){
            if(!g.scores.has(a.task))g.scores.set(a.task,[])
            g.scores.get(a.task).push(a.report.scores[r.run])
          }
        }
      }
      return [...groups.values()].map(({name,agent,stage,items,scores})=>{
        const values=items.map(r=>usage(r)?.total_tokens).filter(isNum)
        const times=items.filter(done).map(r=>done(r).ms-r.events[0].ms)
        const avg=xs=>xs.reduce((sum,x)=>sum+x,0)/xs.length
        return {name,agent,stage,tasks:new Set(items.map(r=>r.task)).size,count:items.length,known:values.length,
          tokens:values.length?values.reduce((s,v)=>s+v,0):null,avg:times.length?duration(avg(times)):'—',
          score:scores.size?avg([...scores.values()].map(avg)).toFixed(1):'—'}
      })
    },
    ceiling(){return this.plotMode?Math.max(4000,4000*Math.ceil(Math.max(0,...this.graded.map(a=>a.elapsed))/4000)):100},
    series(){
      const set=this.graded.slice().reverse()
      return set.map((a,i)=>({a,x:set.length===1?50:8+i*84/(set.length-1),y:100-100*(this.plotMode?a.elapsed:a.report.score)/this.ceiling,
        text:this.plotMode?duration(a.elapsed):a.report.score}))
    },
    points(){return this.series.map(v=>v.x+','+v.y).join(' ')},
    graded(){return this.recent.filter(graded)},
    active(){return this.summaries.find(a=>a.task===this.task)},
    report(){return this.active?.report},
    shown(){
      if(this.screen==='home')return this.summaries.filter(a=>!a.followUp).sort((a,b)=>b.last-a.last).slice(0,5)
      return (this.periodOnly?this.recent:this.summaries).filter(a=>this.matchesTask(a,this.filter)&&this.inScope(a,this.scope)&&this.inScope(a,this.grading)&&
        (!this.failureFilter||a.runs.some(r=>failureLabel(r)===this.failureFilter))&&
        (!this.category||(a.report?.category||'待分类')===this.category)&&(!this.modelFilter||a.models.includes(this.modelFilter)))
    },
    taskGroups(){
      if(this.screen!=='history'||!this.grouped)return [{key:'',open:true,tasks:this.shown}]
      const groups=new Map()
      for(const a of this.shown){
        const key=a.project
        if(!groups.has(key))groups.set(key,{key,title:a.projectTitle,tasks:[],last:0,count:0,pending:0})
        const g=groups.get(key)
        g.tasks.push(a)
        g.last=Math.max(g.last,a.last)
        g.count+=a.runs.length
        if(a.followUp)g.pending++
      }
      const expand=this.filter.trim()||this.scope!=='全部'||this.grading!=='全部'||this.modelFilter||this.category||this.failureFilter||this.periodOnly
      return [...groups.values()].sort((a,b)=>b.last-a.last).map((g,i)=>({
        ...g,open:!!expand||(this.projectOpen['p:'+g.key]??i===0),forced:!!expand
      }))
    },
    metrics(){
      const g=this.graded,n=g.length,u=this.usageSummary
      const avg=f=>n?g.reduce((s,a)=>s+f(a),0)/n:null
      return [
        ['平均任务分',n?avg(a=>a.report.score).toFixed(1):'—',n+' 次主控评分'],
        ['平均任务跨度',n?duration(avg(a=>a.elapsed)):'—','仅已评分任务'],
        ['委派 token',num(u.agyTokens),u.agyKnown+' / '+u.runs+' 轮已上报',exactTitle(u.agyTokens)],
        ['零返工率',n?Math.round(avg(a=>Number(!a.report.rework_runs.length))*100)+'%':'—',n?g.reduce((s,a)=>s+a.report.rework_runs.length,0)+' 次返工':'暂无评分']
      ]
    },
    lanes(){
      const bars=(a,b,background)=>({left:this.pct(a),width:this.pct(this.first+b-a),background})
      const list=[{title:this.nodes[0].name,sub:'Codex · 主控',tip:this.nodes[0].name+' · Codex · 主控',index:0,depth:0,bars:[bars(this.first,this.at,'var(--faint)')],events:[]}]
      this.nodes.slice(1).forEach((n,i)=>{
        const r=n.record
        if(!r)return
        const finish=done(r),end=finish?.ms??this.at,decision=r.events.at(-1),tok=usage(r)?.total_tokens
        const spans=[bars(r.events[0].ms,end,finish?.kind==='failed'?palette.failed:palette.init)]
        if(finish?.kind==='submitted')spans.push(bars(end,['accepted','rejected'].includes(status(r))?decision.ms:this.at,'#edb252'))
        const tokText=isNum(tok)?num(tok)+' token':'—'
        const tokExact=isNum(tok)?exactNum(tok)+' token':'未上报'
        list.push({title:n.name,sub:n.label+' · '+duration(n.elapsed)+' · '+tokText,
          tip:n.name+' · '+n.label+' · '+duration(n.elapsed)+' · '+tokExact,
          run:r.run,depth:1,index:i+1,bars:spans,events:r.events.filter(e=>e.kind==='step'||['accepted','rejected','failed'].includes(e.kind))})
      })
      return list
    },
    tasks(){return [...new Set([...this.documents.map(d=>d.task),...this.rows.map(r=>r.task)])].reverse()},
    taskDoc(){return this.documents.find(d=>d.task===this.task)},
    showPlan(){return !!this.taskDoc&&this.planOpen},
    flowNodes(){return taskFlow(this.taskDoc,this.runs)},
    flowGroups(){
      const groups=[],waiting=new Map(this.flowNodes.map(n=>[n.name,n]))
      while(waiting.size){
        const ready=[...waiting.values()].filter(n=>n.deps.every(dep=>!waiting.has(dep)))
        if(!ready.length){
          groups.push([...waiting.values()].map(n=>({...n,deviation:'计划存在循环依赖，无法排序'})))
          break
        }
        groups.push(ready)
        for(const node of ready)waiting.delete(node.name)
      }
      return groups
    },
    runs(){return this.rows.filter(r=>r.task===this.task)},
    names(){return this.runs.map(r=>'R'+this.ordinal(r)+' · '+r.workTitle)},
    matches(){
      const q=this.query.toLowerCase()
      return this.names.map((name,i)=>({name,i,work:this.runs[i].work}))
        .filter(m=>(m.name+' '+m.work).toLowerCase().includes(q))
    },
    first(){return this.runs[0]?.events[0].ms??0},
    // Replay spans execution events only. Late lead notes belong to the latest view.
    last(){return this.runs.reduce((m,r)=>Math.max(m,r.events.at(-1).ms),this.first)},
    at(){return this.cursor??this.last},
    visible(){
      if(this.cursor===null)return this.runs
      return this.runs.map(r=>{
        const events=r.events.filter(e=>e.ms<=this.at).map(e=>
          Date.parse(e.failure?.at)>this.at?{...e,failure:null}:e)
        const takeover=Date.parse(r.takeover?.at)<=this.at?r.takeover:null
        const route=events.some(e=>e.kind==='init')?r.route:null
        return {task:r.task,work:r.work,workTitle:r.workTitle,run:r.run,engine:r.engine,
          retryOf:r.retryOf,session:r.session,route,takeover,events}
      }).filter(r=>r.events.length)
    },
    visibleUsage(){
      const values=this.visible.map(r=>usage(r)?.total_tokens).filter(isNum)
      return {tokens:values.length?values.reduce((a,b)=>a+b):null,covered:values.length}
    },
    total(){return this.visible.reduce((n,r)=>n+r.events.length,0)},
    nodes(){
      const visible=new Map(this.visible.map(r=>[r.run,r]))
      const children=this.runs.map(({run},i)=>{
        const r=visible.get(run)
        const state=r?status(r):'future',last=r?.events.at(-1),limit=r&&timeoutOf(r)
        const original=visible.get(r?.session?.parent||r?.retryOf)
        const retry=r&&this.visible.find(a=>(a.session?.parent||a.retryOf)===run&&status(a)==='accepted')
        const relation=original?(r.session?.label||'重试')+' R'+this.ordinal(original)
          :retry?'R'+this.ordinal(retry)+' '+(retry.session?.label||'重试')+'通过':''
        const deadline=limit?(fixed(limit)?'固定':'动态')+'期限 '+duration(limit.deadline_seconds*1000):''
        const notes=[r?.takeover?'主控已接管':'',relation,deadline].filter(Boolean)
        return {id:run,name:this.names[i],record:r,state,label:r?stateLabel(r):labels.future,color:palette[state],
          engine:engine(r),limit,original,retry,relation,deadline,
          note:notes.join(' · ')||last?.tool||last?.reason||(r?this.eventName(last):'尚未启动'),
          elapsed:r?this.elapsed(r):0,x:488,y:i*rowPitch,...this.offsets[i+1]}
      })
      const accepted=children.filter(n=>n.state==='accepted').length
      return [{id:'root',engine:'主控',name:this.active?.title,label:'主控',color:'var(--ink)',note:'已委派 '+visible.size+' 次 · 已验收 '+accepted+' 次',
        x:0,y:rowPitch*(children.length-1)/2,...this.offsets[0]},...children]
    },
    stats(){
      return [['执行中',['start','step','init']],['待复核',['submitted']],['已验收',['accepted']],['未通过',['failed','rejected','unknown']]]
        .map(([label,keys])=>({label,color:palette[keys[0]],count:this.nodes.filter(n=>keys.includes(n.state)).length}))
    },
    node(){return this.nodes[this.chosen]},
    current(){return this.node?.record},
    siblings(){return this.visible.filter(r=>r.work===this.current?.work)},
    log(){return (this.chosen?[...(this.current?.events??[])]:this.visible.flatMap(r=>r.events)).reverse().sort((a,b)=>b.ms-a.ms)},
    bounds(){
      const X=this.nodes.map(n=>n.x),Y=this.nodes.map(n=>n.y)
      return [Math.min(...X)-14,Math.min(...Y)-12,Math.max(...X)-Math.min(...X)+296,Math.max(...Y)-Math.min(...Y)+paddedNodeHeight]
    },
    edges(){
      const root=this.nodes[0]
      return this.nodes.slice(1).map((n,i)=>{
        const forward=n.x>root.x,a=root.x+(forward?268:0),b=root.y+79,c=n.x+(forward?0:268),d=n.y+79,m=(a+c)/2
        const flow=n.state==='init'||n.state==='step'?'out':n.state==='submitted'?'in':''
        const deg=Math.atan2(1.5*(d-b),.75*(c-a))*180/Math.PI+(flow==='in'?180:0)
        return {run:n.id,path:'M'+a+' '+b+' C'+m+' '+b+' '+m+' '+d+' '+c+' '+d,end:{x:c,y:d},
          color:this.panel&&this.chosen===i+1?'var(--ink)':'var(--line2)',dash:n.record?'':'6 5',
          flow,cue:'translate('+m+' '+((b+d)/2)+') rotate('+deg.toFixed(1)+')'}
      })
    }
  },
  methods:{
    model:r=>r ? done(r)?.selected_model || (done(r)?'未记录':'待上报') : '—',
    usage,num,exactNum,exactTitle,rateText,pctInt,
    ordinal(r){return this.runs.filter(a=>a.work===r.work).findIndex(a=>a.run===r.run)+1},
    pct(ms){return (ms-this.first)*100/(this.last-this.first||1)+'%'},
    traceSeek(e){const rect=e.currentTarget.getBoundingClientRect();this.seek(Math.round(this.first+(this.last-this.first)*(e.clientX-rect.left)/rect.width))},
    async changeTime(minutes){
      const run=this.current.run,extra=this.node.limit.extra_seconds
      if(this.awaitingControl&&(minutes||!this.controlNotes[run].minutes))return
      if(!minutes&&!confirm('停止本轮委派？已经写入的文件将保留。'))return
      this.controlNotes[run]={extra,minutes,pending:true}
      const note=this.controlNotes[run]
      try{
        const res=await fetch('/control',{method:'POST',headers:{'Content-Type':'application/json','X-Board-Action':'1'},
          body:JSON.stringify({run,minutes,extra}),signal:AbortSignal.timeout(5000)})
        if(!res.ok)Object.assign(note,{pending:false,message:(await res.json()).error})
      }catch{Object.assign(note,{pending:false,message:'未收到响应，请核对本轮状态后再操作'})}
    },
    setTheme(v){
      this.theme=v
      document.documentElement.dataset.theme=v.toLowerCase()
    },
    toggleProject(g){
      this.projectOpen['p:'+g.key]=!g.open
      saveSetting('localStorage','melon-board.open',this.projectOpen)
    },
    searchTasks(){const text=this.lookup;this.center();this.filter=text},
    stateLabel,runScore,gradedTask:graded,fixed,engine,failureOf,
    matchesTask(a,query){return [a.task,a.title,a.project,a.projectTitle,a.report?.category||'待分类',...a.models,...a.runs.flatMap(r=>[r.work,r.workTitle])].join(' ').toLowerCase().includes(query.trim().toLowerCase())},
    inScope(a,s){
      if(s==='全部')return true
      if(s==='待跟进')return a.followUp
      if(a.state===s)return true
      if(s==='待评分')return !a.report&&a.runs.some(delivered)&&a.runs.every(r=>['accepted','failed','rejected','unknown'].includes(status(r)))
      if(s==='已评分')return graded(a)
      return a.pending.some(r=>taskLabel(r)===s)
    },
    center(scope='全部'){this.go('history');if(scope==='已评分')this.grading=scope;else this.scope=scope},
    evidence(r){this.center('已评分');this.category=r.category;this.modelFilter=r.model},
    returnToTasks(){this.go('history',true)},
    go(screen,keep=false){
      if(innerWidth<=980)this.collapsed=true
      if(!keep&&screen!=='task'){this.filter='';this.scope='全部';this.grading='全部';this.modelFilter='';this.failureFilter='';this.category='';this.periodOnly=false}
      this.latest();this.screen=screen;this.detail=false;this.query='';this.lookup=''
    },
    openTask(task){
      this.go('task');this.task=task;this.reset();this.view=0;this.traceZoom=1
      this.planOpen=!!this.taskDoc
    },
    planTab(){this.latest();this.detail=false;this.planOpen=true;this.query=''},
    tab(open){
      if(open&&!this.runs.length&&this.taskDoc){this.planTab();return}
      this.planOpen=false;this.latest();this.detail=open;this.query='';if(open)this.view=0
    },
    inspectRun(r){this.tab(true);this.pickRun(r)},
    pickRun(r){this.pick(this.runs.findIndex(a=>a.run===r.run)+1)},
    color:k=>palette[k],
    eventName:e=>e.failure?.label||timeoutReasons[e.timeout?.reason]||e.timeout?.update||[phases[e.phase],e.tool].filter(Boolean).join(' · ')||({start:'开始委派',init:'会话初始化',step:e.tool||'步骤更新',submitted:'提交结果 · 待复核'}[e.kind]||labels[e.kind]),
    stamp:n=>new Date(n-new Date(n).getTimezoneOffset()*60000).toISOString().replace('T',' ').slice(0,23),
    duration,
    elapsed(r){
      const clock=this.cursor===null&&this.live?Math.max(this.now,this.at):this.at
      return (done(r)?.ms??clock)-r.events[0].ms
    },
    result:r=>done(r)?.kind==='submitted'?'脚本检查通过':labels[done(r)?.kind??status(r)],
    verdict:r=>done(r)?.kind==='submitted'?labels[status(r)]:'尚无结论',
    reset(){this.latest();this.chosen=1;this.query='';this.layout()},
    find(i=this.matches[0]?.i){if(i!==undefined){this.query='';this.pick(i+1);this.view=0;this.fit()}},
    pick(i){this.chosen=i;this.panel=true},
    layout(){this.offsets={};this.fit()},
    fit(){
      const [a,b,w,h]=this.bounds
      // Keep small graphs at the three-row scale, centred on their actual bounds.
      const fitHeight=Math.max(h,paddedNodeHeight+2*rowPitch)
      this.z=Math.max(.2*baseScale,Math.min(baseScale,(this.w-44)/w,(this.h-162)/fitHeight))
      this.x=this.w/2-(a+w/2)*this.z;this.y=this.h/2-(b+h/2)*this.z
    },
    scale(n,a=this.w/2,b=this.h/2){
      const q=baseScale*Math.min(2,Math.max(.2,n))
      this.x=a+(this.x-a)*q/this.z;this.y=b+(this.y-b)*q/this.z;this.z=q
    },
    wheel(e){const r=this.$refs.area.getBoundingClientRect();this.scale(this.zoom*Math.exp(-e.deltaY*.002),e.clientX-r.left,e.clientY-r.top)},
    locate(e){const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(e.currentTarget.getScreenCTM().inverse());this.x=this.w/2-p.x*this.z;this.y=this.h/2-p.y*this.z},
    startDrag(e){
      const k=e.target.closest('.node')?.dataset.index,n=k==null?this:this.nodes[k]
      this.drag={k,a:e.clientX,b:e.clientY,x:n.x,y:n.y}
      e.currentTarget.setPointerCapture(e.pointerId)
    },
    move(e){
      const d=this.drag;if(!d)return
      const dx=e.clientX-d.a,dy=e.clientY-d.b
      if(!d.moved&&Math.hypot(dx,dy)<4)return
      d.moved=true
      if(d.k!=null)this.offsets[d.k]={x:d.x+dx/this.z,y:d.y+dy/this.z}
      else {this.x=d.x+dx;this.y=d.y+dy}
    },
    endDrag(){const d=this.drag;if(d?.k!=null&&!d.moved)this.pick(+d.k);this.drag=null},
    stop(){clearInterval(this.timer);this.playing=false},
    seek(t){this.stop();this.cursor=t},
    latest(){this.stop();this.cursor=null},
    togglePlay(){
      if(this.playing)return this.stop()
      if(this.at===this.last)this.cursor=this.first
      this.playing=true
      this.timer=setInterval(()=>{
        this.cursor=Math.min(this.last,this.at+100*this.speed)
        if(this.at>=this.last)this.stop()
      },100)
    },
    draftLabel(item){
      if(item.stage)return item.stage+' · '+item.old+' → '+item.value
      return item.profile+' · '+(item.field==='idle'?'无进展时限':'总时限')+' '+item.old+' → '+item.value+' 分钟'
    },
    async applyDraft(change){
      if(!this.live||this.offline||this.applying||!this.drafts.includes(change))return
      const key=this.strategy.optimization.key
      if(!confirm('确认保存为新策略版本？后续委派将使用此默认值。\n'+this.draftLabel(change)))return
      this.applying=true
      this.draftMessage=''
      try{
        const res=await fetch('/apply-draft',{method:'POST',
          headers:{'Content-Type':'application/json','X-Board-Action':'1'},
          body:JSON.stringify({key,change})})
        const result=await res.json()
        this.draftMessage=res.ok?'策略已保存，可在变更历史核对。':result.error
        await this.refresh(true)
      }catch{this.draftMessage='未收到有效响应，请刷新核对策略版本。'}
      finally{this.applying=false}
    },
    async refresh(manual=false){
      if(!manual && this.paused)return
      if(this.fetching)return
      this.fetching=true
      try{
        const res=await fetch('/events',{signal:AbortSignal.timeout(3000)})
        if(!res.ok)throw Error()
        const text=await res.text()
        this.offline=false;this.now=Date.now()
        if(text!==this.previous){
          const {runs,rankings,strategy,documents,analysis}=JSON.parse(text)
          this.documents=documents||[];this.analysis=analysis
          this.rows=parse(runs);this.ranks=rankings;this.strategy=strategy;this.previous=text
          if(!this.tasks.includes(this.task)){this.task=this.tasks[0];this.reset()}
        }
      }catch{this.offline=true}
      this.fetching=false
    }
  },
  watch:{
    grouped(value){saveSetting('localStorage','melon-board.grouped',value)},
    theme(value){saveSetting('localStorage',themeKey,value)},
    pageState(value){saveSetting('sessionStorage',pageKey,value)},
    'names.length'(){this.$nextTick(this.fit)},
    detail(){this.observe()},
    task(){this.observe()}
  },
  mounted(){
    this.observe=()=>this.$nextTick(()=>{
      this.observer?.disconnect()
      if(!this.$refs.area)return
      this.observer=new ResizeObserver(([e])=>{this.w=e.contentRect.width;this.h=e.contentRect.height;this.fit()})
      this.observer.observe(this.$refs.area)
    })
    this.observe()
    matchMedia('(max-width:980px)').addEventListener('change',e=>{this.collapsed=e.matches})
    this.setTheme(this.theme)
    document.addEventListener('keydown',e=>{
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){
        e.preventDefault();this.collapsed=false;this.$nextTick(()=>this.$refs.lookup.focus())
      }
    })
    if(this.live){this.refresh();setInterval(()=>this.refresh(),1000)}
  }
})
// Only reorder a recognised delegation header. Free-form prompts keep their order.
function promptSections(body){
  const text=body.trim()
  const header=text.match(/^(仅用 [^。\n]+。)只读写 ([^。\n]+)。(保留已有改动，[^。\n]+。由主控执行测试。)/)
  const task=header?text.slice(header[0].length).trim():text
  const lines=task.includes('\n')?[task]:task.split(/(?<=[。！？])\s*/u).filter(Boolean)
  const sections=task?[{label:header?'任务要求':'提示词正文',lines}]:[]
  if(header){
    sections.push({label:'仅可读写的文件',files:header[2].split('、')})
    sections.push({label:'执行与验收',lines:[header[1],...header[3].split(/(?<=。)/u)]})
  }
  return sections
}
app.component('run-prompt',{
  props:['run','brief','restricted'],
  data:()=>({body:undefined,loading:false,error:false,raw:false}),
  computed:{sections(){return promptSections(this.body)} },
  methods:{
    async toggle(event){
      if(!event.target.open||this.body!==undefined||this.loading)return
      this.loading=true
      this.error=false
      try{
        const response=await fetch('/prompt/'+this.run,{headers:{'X-Board-Prompt':'1'},signal:AbortSignal.timeout(5000)})
        if(!response.ok)throw Error()
        this.body=await response.json()
      }catch{
        this.error=true
      }finally{
        this.loading=false
      }
    }
  },
  template:`<details class="run-prompt" @toggle="toggle">
    <summary>委派提示词 <small v-if="body">{{Array.from(body.trim()).length}} 字符</small></summary>
    <small v-if="error" role="alert">读取失败，收起后重新展开可重试</small>
    <small v-else-if="loading">正在读取…</small>
    <template v-else-if="body===null||body===''">
      <div v-if="brief" class="prompt-text prompt-brief">
        <small>{{brief.historical?'历史交接':'委派计划'}} v{{brief.version}}{{brief.stale?' · 已过期':''}} · 原文未留存</small>
        <div class="prompt-part"><strong>任务目标</strong><p>{{brief.goal}}</p></div>
        <div v-if="brief.scope" class="prompt-part"><strong>工作范围</strong><p>{{brief.scope}}</p></div>
        <div class="prompt-part"><strong>验收要求</strong><p v-for="criterion in brief.criteria">{{criterion}}</p></div>
        <div v-if="brief.constraints" class="prompt-part"><strong>约束</strong><p>{{brief.constraints}}</p></div>
        <div v-if="brief.summary" class="prompt-part"><strong>交接摘要</strong><p>{{brief.summary}}</p></div>
      </div>
      <small v-else>本轮没有留存原文，也没有关联的分工说明。</small>
      <small v-if="restricted">此通道禁止保存输入原文。</small>
      <small v-else>后续普通委派可在任务名前加 <code>--save-prompt</code>，仅保存允许在本机明文留存的内容。</small>
    </template>
    <template v-else-if="body">
      <div class="segments prompt-mode" role="group" aria-label="提示词显示方式">
        <button :class="{selected:!raw}" :aria-pressed="!raw" @click="raw=false">易读</button>
        <button :class="{selected:raw}" :aria-pressed="raw" @click="raw=true">原文</button>
      </div>
      <pre v-if="raw" class="prompt-text" tabindex="0">{{body}}</pre>
      <div v-else class="prompt-text" tabindex="0">
        <div v-for="part in sections" class="prompt-part">
          <strong>{{part.label}}</strong>
          <code v-for="file in part.files">{{file}}</code>
          <p v-for="line in part.lines">{{line}}</p>
        </div>
      </div>
    </template>
  </details>`
})
app.component('icon',{props:['name'],data:()=>({paths}),template:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="paths[name]"/></svg>'})
app.component('brand',{props:['engine'],template:`<svg width="23" height="23" viewBox="0 0 24 24">
<g v-if="engine==='Codex'"><rect width="24" height="24" rx="7" fill="#253654"/><path d="m6 8 4 4-4 4m6 0h6" stroke="white" fill="none" stroke-width="2"/></g>
<g v-else-if="engine==='Claude Code'" stroke="#d97750" stroke-width="3" stroke-linecap="round"><path d="M12 3v18M3 12h18M5 5l14 14M19 5L5 19"/></g>
<g v-else-if="engine!=='Antigravity'" stroke="currentColor" fill="none" stroke-width="2"><rect x="3" y="5" width="18" height="14" rx="4"/><path d="M8 10v4m8-4v4"/></g>
<g v-else fill="none"><path d="M2 19Q6 17 9 7T16 7Q19 16 22 19" stroke="#4a79eb" stroke-width="4"/><path d="M13 3Q17 6 18 13" stroke="#20b88b" stroke-width="3"/></g></svg>`})
/* POLICY EDITOR */
app.mount('#app')
