import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {test} from 'node:test'
import {runInNewContext} from 'node:vm'

function board(runs,component=()=>{},storage={}) {
  let options
  runInNewContext(readFileSync(new URL('../ui/canvas.js', import.meta.url),'utf8'), {
    document:{getElementById:()=>({textContent:JSON.stringify({runs})})},
    Vue:{createApp(config){options=config;return {component,mount(){}}}},
    innerWidth:1200, clearInterval, ...storage,
  })
  const view=Object.assign(options.data(),options.methods,{watch:options.watch})
  for(const [key,get] of Object.entries(options.computed))Object.defineProperty(view,key,{get})
  return view
}

const row=(run,work,start,...events)=>({task:'test',run,work,
  events:['start',...events].map((kind,i)=>({kind,at:new Date(start+i).toISOString()}))})

test('live controls wait for acknowledgement and disappear during replay or offline',()=>{
  const record=row('r','build',100,'init')
  record.events[1].timeout={mode:'dynamic',controllable:true,extra_seconds:0}
  const v=board([record])
  assert.ok(!v.canControl)
  v.live=true
  assert.ok(v.canControl)
  v.controlNotes.r={extra:0,minutes:5,pending:true}
  assert.ok(v.awaitingControl)
  v.rows[0].events[1].timeout.extra_seconds=300
  assert.equal(v.controlNote,'加时已生效')
  assert.ok(!v.awaitingControl)
  v.seek(101)
  assert.ok(!v.canControl)
  v.latest()
  v.offline=true
  assert.ok(!v.canControl)
})

test('a late extension error does not replace a newer stop request',async()=>{
  const record=row('r','build',100,'init')
  record.events[1].timeout={mode:'dynamic',controllable:true,extra_seconds:0}
  let fail
  const fetch=(_url,opts)=>JSON.parse(opts.body).minutes
    ?new Promise((_,reject)=>{fail=reject}):Promise.resolve({ok:true})
  const v=board([record],undefined,{fetch,AbortSignal,confirm:()=>true})
  const first=v.changeTime(5)
  await v.changeTime(0)
  fail(new Error('late response'))
  await first
  assert.equal(v.controlNotes.r.minutes,0)
  assert.ok(v.awaitingControl)
  v.rows[0].events[1].timeout.reason='stopped'
  assert.equal(v.controlNote,'已停止委派')
})

test('executor confirmation supersedes a lost HTTP response',async()=>{
  const record=row('r','build',100,'init')
  record.events[1].timeout={mode:'dynamic',controllable:true,extra_seconds:0}
  const v=board([record],undefined,{AbortSignal,fetch:async()=>{throw Error('offline')}})
  await v.changeTime(10)
  assert.match(v.controlNote,/未收到响应/)
  v.rows[0].events[1].timeout.extra_seconds=600
  assert.equal(v.controlNote,'加时已生效')
})

test('each dispatch has its own edge, outcome and replay selection',()=>{
  const view=board([row('a','design',1,'failed'),row('b','design',4,'submitted','rejected'),
    row('c','design',7,'submitted','accepted')])
  assert.equal(view.edges.length,3)
  assert.equal(new Set(view.edges.map(e=>e.path)).size,3)
  assert.equal(view.nodes.slice(1).map(n=>n.state).join(),'failed,rejected,accepted')
  assert.equal(view.active.state,'已验收')
  assert.equal(view.lanes.length,4)
  view.inspectRun(view.runs[1])
  assert.equal(view.current.run,'b')
  view.pickRun(view.siblings[2])
  assert.equal(view.current.run,'c')
  view.seek(5)
  assert.equal(view.current,undefined)
  assert.equal(view.edges[2].dash,'6 5')
  assert.equal(view.nodes[2].state,'submitted')
  assert.equal(view.log.length,0)
  view.latest()
  assert.equal(view.current.run,'c')
})

test('interleaved work keeps separate round numbers and search targets',()=>{
  const view=board([row('a','design',1,'failed'),row('b','test',2,'init'),row('c','design',4,'init')])
  assert.equal(view.names.join(),'R1 · design,R1 · test,R2 · design')
  view.query='R2'
  view.find()
  assert.equal(view.current.run,'c')
  assert.equal(view.siblings.length,2)
})

test('parallel runs pulse independently through execution, review and replay',()=>{
  const view=board([row('a','美术',1,'init','step','submitted','accepted'),
    row('b','玩法',2,'init','step','submitted','rejected'),row('c','音效',4,'init','failed'),
    row('d','关卡',5,'unknown')])
  for(const [time,expected] of [[1,',,,'],[3,'out,out,,'],[4,'in,out,,'],[5,',in,out,'],[6,',,,']]){
    view.seek(time)
    assert.equal(view.edges.map(e=>e.flow).join(),expected)
  }
  view.seek(4)
  view.offsets={1:{x:-320,y:20}}
  assert.equal(view.edges[0].flow,'in')
  assert.equal(view.edges[0].end.x,-52)
  view.latest()
  assert.ok(view.edges.every(e=>e.flow===''))
})

test('titles preserve aliases, retries and unambiguous search when labels coincide',()=>{
  const rows=[row('a','art',1,'failed'),row('b','scene',2,'init'),row('c','art',3,'init')]
  const view=board(rows.map(r=>({...r,taskTitle:'逆时钟塔优化',workTitle:'场景美术'})))
  assert.equal(view.nodes[0].name,'逆时钟塔优化')
  assert.equal(view.names.join(),'R1 · 场景美术,R1 · 场景美术,R2 · 场景美术')
  assert.ok(view.matchesTask(view.active,'逆时钟塔'))
  assert.ok(view.matchesTask(view.active,'场景美术'))
  view.query='scene'
  view.find()
  assert.equal(view.current.run,'b')
  view.query='R2'
  view.find()
  assert.equal(view.current.run,'c')
  assert.equal(view.siblings.length,2)
})

test('token formatting uses decimal lowercase k/m with carry, trim and exact hover values',()=>{
  const view=board([])
  for(const [input,expected] of [
    [null,'—'],[undefined,'—'],[NaN,'—'],[0,'0'],[999,'999'],[999.994,'999.99'],[999.995,'1k'],
    [1000,'1k'],[1004,'1k'],[1005,'1.01k'],[1200,'1.2k'],[1250,'1.25k'],[9999,'10k'],
    [999994,'999.99k'],[999995,'1m'],[999999,'1m'],[1000000,'1m'],[1004999,'1m'],
    [1005000,'1.01m'],[1500000,'1.5m'],[12345678,'12.35m']
  ])assert.equal(view.num(input),expected)
  assert.equal(view.exactNum(1234567),'1,234,567')
  assert.equal(view.exactTitle(1234567),'1,234,567 token')
  assert.equal(view.exactNum(null),'—')
  assert.equal(view.exactTitle(null),undefined)
})

test('GPT lead usage, GPT/overall savings and coverage never treat incomplete data as zero',()=>{
  const runWith=(task,run,work,start,totalTokens,assessment)=>({
    task,run,work,assessment,
    events:[
      {kind:'start',at:new Date(start).toISOString()},
      {kind:'submitted',at:new Date(start+1).toISOString(),...(totalTokens!=null?{usage:{total_tokens:totalTokens}}:{})},
      {kind:'accepted',at:new Date(start+2).toISOString()}
    ]
  })
  const view=board([
    runWith('t1','r1','a',1,30000,{baseline_tokens:100000,lead_tokens:20000,saved:50}),
    runWith('t2','r2','a',4,10000,{baseline_tokens:100000,lead_tokens:40000}),
    runWith('t2','r3','b',7,null),
    runWith('t3','r4','a',10,2000,{baseline_tokens:0,lead_tokens:5000}),
    runWith('t4','r5','a',13,10000,{baseline_tokens:50000,lead_tokens:null})
  ])
  const byTask=new Map(view.summaries.map(a=>[a.task,a]))
  assert.equal(byTask.get('t1').totalTokens,50000)
  assert.equal(byTask.get('t1').gptSaved,80)
  assert.equal(byTask.get('t1').totalSaved,50)
  assert.equal(byTask.get('t2').totalTokens,null)
  assert.equal(byTask.get('t2').gptSaved,60)
  assert.equal(byTask.get('t2').totalSaved,null)
  assert.equal(byTask.get('t3').totalTokens,7000)
  assert.equal(byTask.get('t3').gptSaved,null)
  assert.equal(byTask.get('t3').totalSaved,null)
  assert.equal(byTask.get('t4').totalTokens,null)
  assert.equal(byTask.get('t4').gptSaved,null)
  assert.equal(byTask.get('t4').totalSaved,null)
  assert.equal(view.rows[0].assessment.lead_tokens,20000)
  assert.equal(view.rows[0].events[1].usage.total_tokens,30000)

  view.screen='analysis'
  view.windowSize=0
  const u=view.usageSummary
  assert.equal(u.leadTokens,65000)
  assert.equal(u.leadKnown,3)
  assert.equal(u.agyTokens,52000)
  assert.equal(u.agyKnown,4)
  assert.equal(u.totalTokens,57000)
  assert.equal(u.totalKnown,2)
  assert.equal(u.gptComparable,2)
  assert.equal(u.gptSaved,70)
  assert.equal(u.totalComparable,1)
  assert.equal(u.totalSaved,50)
  assert.equal(view.rateText(u.gptSaved),'70%')
  assert.equal(view.rateText(u.totalSaved),'50%')

  const empty=board([])
  assert.equal(empty.usageSummary.leadTokens,null)
  assert.equal(empty.usageSummary.agyTokens,null)
  assert.equal(empty.usageSummary.totalTokens,null)
  assert.equal(empty.usageSummary.gptSaved,null)
  assert.equal(empty.usageSummary.totalSaved,null)
  assert.equal(empty.pctInt(0,0),'—')
  assert.equal(empty.rateText(null),'—')
})

test('prompt reads are on demand, scoped to one run and retryable',async()=>{
  let component
  const calls=[]
  runInNewContext(readFileSync(new URL('../ui/canvas.js', import.meta.url),'utf8'), {
    document:{getElementById:()=>({textContent:'{"runs":[]}'})},
    Vue:{createApp(){return {component(name,c){if(name==='run-prompt')component=c},mount(){}}}},
    AbortSignal,
    fetch:async (url,options)=>{
      calls.push(url)
      assert.equal(options.headers['X-Board-Prompt'],'1')
      return {ok:calls.length>1,json:async()=>url.endsWith('a')?'第一轮':null}
    }
  })
  const make=run=>Object.assign(component.data(),component.methods,{run})
  const a=make('a'),b=make('b')
  const open={target:{open:true}}
  await a.toggle({target:{open:false}})
  assert.equal(calls.length,0)
  await a.toggle(open)
  assert.equal(a.error,true)
  await a.toggle(open)
  await a.toggle(open)
  assert.equal(a.body,'第一轮')
  assert.equal(b.body,undefined)
  await b.toggle(open)
  assert.equal(b.body,null)
  assert.deepEqual(calls,['/prompt/a','/prompt/a','/prompt/b'])
})

test('prompt context follows the linked version, including historical handoffs, never a sibling',()=>{
  const v=board([row('a','contract',1,'submitted','accepted'),row('b','contract',4,'failed')])
  const plan=version=>({version,goal:'目标'+version,criteria:{check:'审查'+version},
    works:{contract:{criteria:['check'],scope:'接口'}}})
  const doc={task:'test',runs:[],decisions:[plan(1),plan(2)],missing:[],
    handoffs:[{run:'a',work:'contract',version:1,source:'historical',summary:'已核对',stale:true}]}
  v.documents=[doc]
  assert.equal(v.currentBrief.goal,'目标1')
  assert.equal(v.currentBrief.summary,'已核对')
  assert.equal(v.currentBrief.criteria[0],'审查1')
  assert.equal(v.currentBrief.stale,true)
  v.chosen=2
  assert.equal(v.currentBrief,null)
  doc.runs.push({run:'b',work:'contract',version:2})
  assert.equal(v.currentBrief.goal,'目标2')
  assert.equal(v.currentBrief.summary,undefined)
  v.cursor=5
  assert.equal(v.currentBrief,null)
  v.cursor=null
  doc.runs[0].author='a'
  assert.equal(v.currentBrief,null)
})

test('diagnosis prioritizes current evidence and keeps history separate',()=>{
  const v=board([row('a','work',1,'failed')])
  v.strategy={optimization:{drafts:[],history:[{stale:true}]}}
  v.analysis={report:{suggestions:[]},stale:false}
  assert.equal(v.stageCount,0)
  assert.equal(v.diagnosisTitle,'建议保持当前策略')
  assert.equal(v.diagnosisHistory.length,1)
  v.strategy.optimization.drafts.push({profile:'review'})
  assert.equal(v.diagnosisTitle,'有 1 项建议待复核')
  v.analysis.stale=true
  assert.equal(v.diagnosisTitle,'等待重新分析')
  assert.equal(v.drafts.length,0)
})

test('lead panel only totals agent usage visible at replay time',()=>{
  const r=row('a','开发',1,'init','submitted','accepted')
  r.events[2].usage={total_tokens:1200}
  const view=board([r])
  view.seek(2)
  assert.equal(view.visibleUsage.tokens,null)
  view.seek(3)
  assert.equal(view.visibleUsage.tokens,1200)
  assert.equal(view.visibleUsage.covered,1)
})

test('readable prompts separate the delegation header without altering free-form text',()=>{
  let prompt
  board([], (name,c)=>{if(name==='run-prompt')prompt=c})
  const body='仅用 read_file 阅读。只读写 a.js、b.css。保留已有改动，禁止提交。由主控执行测试。调整数字。验证 1.25k。'
  const parts=prompt.computed.sections.call({body})
  assert.equal(parts[0].lines.join('|'),'调整数字。|验证 1.25k。')
  assert.equal(parts[1].files.join('|'),'a.js|b.css')
  assert.equal(parts[2].lines.join(''),'仅用 read_file 阅读。保留已有改动，禁止提交。由主控执行测试。')
  const plain='保留换行。\n  <code>hello</code>'
  assert.equal(prompt.computed.sections.call({body:plain})[0].lines[0],plain)
})

test('small graphs use the four-node scale and remain centred',()=>{
  const fit=(count,w=904,h=560)=>{
    const view=board(Array.from({length:count-1},(_,i)=>row(String(i),'开发',i+1,'init')))
    Object.assign(view,{w,h})
    view.fit()
    const [x,y,width,height]=view.bounds
    assert.ok(Math.abs(view.x+(x+width/2)*view.z-w/2)<1e-6)
    assert.ok(Math.abs(view.y+(y+height/2)*view.z-h/2)<1e-6)
    return view
  }
  const pair=fit(2)
  assert.equal(Math.round(pair.z*100),68)
  assert.equal(pair.z,fit(3).z)
  assert.equal(pair.z,fit(4).z)
  assert.ok(fit(5).z<pair.z)
  assert.equal(fit(2,480).z,fit(4,480).z)
  assert.equal(Math.round(pair.zoom*100),100)
  assert.equal(fit(2,1200,960).z,0.68)
  assert.equal(fit(4,1200,960).zoom,1)
  pair.scale(1.2)
  assert.equal(pair.zoom,1.2)
  pair.scale(1)
  assert.equal(pair.z,0.68)
  pair.$refs={area:{getBoundingClientRect:()=>({left:0,top:0})}}
  const anchor=(123-pair.x)/pair.z
  pair.wheel({clientX:123,clientY:100,deltaY:-50})
  assert.ok(Math.abs(pair.zoom-Math.exp(.1))<1e-9)
  assert.ok(Math.abs((123-pair.x)/pair.z-anchor)<1e-9)
})

test('refresh restores the chosen theme and page, keeping tabs independent',()=>{
  const store=()=>{
    const values=new Map()
    return {getItem:k=>values.get(k)??null,setItem:(k,v)=>values.set(k,v)}
  }
  const storage={localStorage:store(),sessionStorage:store()}
  const rows=[row('one','设计',1),row('two','开发',2)]
  const reload=(runs=rows)=>board(runs,undefined,storage)
  const v=reload()
  assert.equal(v.theme,'Light')
  v.watch.theme('System')
  for(const screen of ['history','analysis','policy','home']){
    v.go(screen)
    v.policyTab=2
    v.watch.pageState(v.pageState)
    assert.equal(reload().screen,screen)
    if(screen==='policy')assert.equal(reload().policyTab,2)
  }
  v.openTask('test')
  v.tab(true)
  v.view=1
  v.pick(2)
  v.watch.pageState(v.pageState)
  const next=reload([rows[1],rows[0],{...row('three','新任务',3),task:'another'}])
  assert.equal(next.theme,'System')
  assert.equal(next.task,'test')
  assert.equal(next.current.run,'two')
  assert.equal(next.detail,true)
  assert.equal(next.view,1)
  assert.equal(next.panel,true)
  assert.equal(reload([]).screen,'history')
  const other=board(rows,undefined,{...storage,sessionStorage:store()})
  assert.equal(other.screen,'home')
  assert.equal(other.theme,'System')
  v.pick(0)
  v.watch.pageState(v.pageState)
  assert.equal(reload().chosen,0)
})

test('invalid or unavailable browser storage does not break navigation',()=>{
  const broken={getItem:()=>'{',setItem(){throw Error('disabled')}}
  const v=board([],undefined,{sessionStorage:broken,localStorage:broken})
  assert.equal(v.theme,'Light')
  assert.equal(v.screen,'home')
  v.go('policy')
  v.watch.pageState(v.pageState)
  assert.equal(v.screen,'policy')
})

test('late failure classification and takeover stay outside the original replay duration',()=>{
  const r=row('r','audit',1000,'init','failed')
  r.events[2].failure={origin:'lead',code:'auth',label:'认证失败',memo:'复查登录状态',at:new Date(10200000).toISOString()}
  r.takeover={at:new Date(10800000).toISOString(),reason:'主控重新验证'}
  const v=board([r])
  assert.equal(v.last,1002)
  assert.equal(v.node.label,'认证失败')
  assert.match(v.node.note,/已接管/)
  v.seek(v.last)
  assert.equal(v.current.takeover,null)
  assert.equal(v.failureOf(v.current),undefined)
  assert.doesNotMatch(JSON.stringify(v.log),/认证失败|登录状态/)
  v.latest()
  v.documents=[{task:'test',closed:true}]
  assert.equal(v.active.state,'已结项')
  assert.equal(v.focusTasks.length,0)
  assert.equal(v.inScope(v.active,'已验收'),false)
  assert.equal(v.node.state,'failed')
})

test('phase, deadline, retry and acceptance reflect only the visible events',()=>{
  const a=row('old','inspect',100,'init','step','step','step','failed')
  const b=row('next','inspect',110,'submitted','accepted')
  b.retryOf='old'
  a.engine='Claude Code'
  b.engine='Codex'
  const phases=['starting','reading','tool','waiting','responding']
  phases.forEach((phase,i)=>a.events[i].phase=phase)
  a.events[1].timeout={mode:'dynamic',idle_seconds:60,deadline_seconds:60,max_seconds:300}
  a.events[3].timeout={...a.events[1].timeout,deadline_seconds:120}
  a.events[5].timeout={...a.events[3].timeout,reason:'idle'}
  const v=board([a,b])
  for(const [i,label] of ['启动中','读取材料','执行工具','等待响应','接收响应'].entries()){
    v.seek(100+i)
    assert.equal(v.node.label,label)
    assert.equal(v.nodes[2].engine,'待启动')
  }
  v.seek(101)
  assert.equal(v.node.deadline,'动态期限 01:00')
  v.seek(110)
  assert.equal(v.node.label,'无进展超时')
  assert.equal(v.node.engine,'Claude Code')
  assert.equal(v.nodes[2].engine,'Codex')
  assert.equal(v.node.deadline,'动态期限 02:00')
  assert.equal(v.nodes[2].relation,'重试 R1')
  assert.equal(v.node.retry,undefined)
  v.seek(111)
  assert.equal(v.node.retry,undefined)
  v.seek(112)
  assert.equal(v.node.relation,'R2 重试通过')
  assert.equal(v.fixed({idle_seconds:60,max_seconds:60}),true)
  assert.equal(v.fixed({mode:'dynamic',idle_seconds:60,max_seconds:60}),false)
})

test('independent rejection keeps its score when the lead takes over',()=>{
  const author=row('author','code',1,'submitted','rejected')
  author.events[1].selected_model='author-model'
  author.audit={reviewer:'review',verified:true,rev:'abc'}
  author.takeover={at:new Date(4).toISOString()}
  author.assessment={score:44,scores:{author:44},rework_runs:[]}
  const v=board([author])
  assert.equal(v.models[0].score,'44.0')
  assert.equal(v.reliability.find(a=>a.name==='未知').takeovers,1)
  v.rows[0].audit.verified=false
  assert.equal(v.models.length,0)
})

test('drafts require explicit consent and live current evidence',async()=>{
  const log=[]
  let accepted=false
  const v=board([],()=>{},{
    confirm:()=>accepted,
    fetch:async(url,options)=>{log.push({url,options});return {ok:false,json:async()=>({error:'已过期'})}}
  })
  const change={profile:'review',field:'idle',old:5,value:7}
  v.analysis={stale:false}
  v.strategy={optimization:{key:'proof',drafts:[change]}}
  v.refresh=async()=>{}
  accepted=true
  await v.applyDraft(change)
  v.live=true
  v.analysis.stale=true
  assert.equal(v.drafts.length,0)
  await v.applyDraft(change)
  v.analysis.stale=false
  accepted=false
  await v.applyDraft(change)
  assert.equal(log.length,0)
  accepted=true
  await v.applyDraft(change)
  assert.equal(log.length,1)
  assert.equal(log[0].url,'/apply-draft')
  assert.deepEqual(JSON.parse(log[0].options.body),{key:'proof',change})
  assert.equal(v.draftMessage,'已过期')
})

test('quality excludes unverified outputs even if legacy scores exist',()=>{
  const rows=['failed','unknown','accepted','review_blocked','integration','pending','takeover','valid'].map((k,i)=>{
    const r=row(k,k,i*10,...(['failed','unknown','accepted'].includes(k)?[k]:k==='pending'?['submitted']:['submitted','rejected']))
    if(['review_blocked','integration'].includes(k))r.events.at(-1).failure={code:k,label:'审核受阻'}
    if(k==='takeover')r.takeover={at:new Date(500).toISOString()}
    r.events[1].selected_model='X'
    return r
  })
  rows[0].assessment={score:90,scores:Object.fromEntries(rows.map(r=>[r.run,r.run==='valid'?92:1])),rework_runs:[]}
  const v=board(rows)
  assert.equal(v.models.length,1)
  assert.equal(v.models[0].score,'92.0')
  assert.equal(v.models[0].count,1)
  for(const r of v.runs.slice(0,-1))assert.equal(v.runScore(r,v.report),null)
  assert.deepEqual(Array.from(v.reliability,group=>group.name),['未知'])
  const stats=v.reliability.find(g=>g.name==='未知')
  assert.equal(stats.delivered,1)
  assert.equal(stats.failed,3)
  assert.equal(stats.causes.get('审核受阻'),2)
  const failure=board(rows.slice(0,-1))
  assert.equal(failure.graded.length,0)
  assert.equal(failure.metrics[0][1],'—')
  assert.equal(failure.inScope(failure.active,'已评分'),false)
  v.screen='history'
  v.failureFilter='审核受阻'
  assert.equal(v.shown.length,1)
  v.failureFilter='认证失败'
  assert.equal(v.shown.length,0)
})

test('stale timeout suggestions and null task scores never drive analytics',()=>{
  const r=row('a','editor',1,'submitted','accepted')
  r.assessment={score:null,scores:{a:52},rework_runs:[]}
  const v=board([r])
  v.analysis={stale:true,report:{timeoutGroups:[{agent:'Codex'}]}}
  assert.equal(v.timeoutGroups.length,0)
  assert.equal(v.models[0].score,'—')
  assert.equal(v.graded.length,0)
  v.analysis.stale=false
  assert.equal(v.timeoutGroups.length,1)
})

test('project groups follow activity, remember collapse and expand matches without changing flat order',()=>{
  const a={...row('ra','w',1,'accepted'),task:'a',project:'app',projectTitle:'应用'}
  const b={...row('rb','w',2,'failed'),task:'b'}
  const c={...row('rc','w',3,'accepted'),task:'c',project:'app',projectTitle:'应用'}
  const stored=new Map()
  const storage={localStorage:{getItem:k=>stored.get(k),setItem:(k,v)=>stored.set(k,v)}}
  const v=board([a,b,c],undefined,storage)
  v.center()
  assert.equal(v.taskGroups.map(g=>g.title).join(),'应用,未归类')
  assert.equal(v.taskGroups[0].tasks.map(t=>t.task).join(),'c,a')
  assert.equal(v.taskGroups[1].open,false)
  v.toggleProject(v.taskGroups[0])
  const reloaded=board([a,b,c],undefined,storage)
  reloaded.center()
  assert.equal(reloaded.taskGroups[0].open,false)
  v.filter='应用'
  assert.equal(v.taskGroups.length,1)
  assert.ok(v.taskGroups[0].open)
  v.filter=''
  v.scope='需处理'
  assert.equal(v.taskGroups[0].title,'未归类')
  assert.ok(v.taskGroups[0].open)
  v.scope='全部'
  v.grouped=false
  assert.equal(v.taskGroups[0].tasks.map(t=>t.task).join(),'c,b,a')
})

test('delivery follows current handoffs, not the last event alone',()=>{
  const r=row('r','x',1,'failed')
  r.takeover={at:new Date(20).toISOString()}
  const v=board([r])
  assert.equal(v.active.state,'已接管')
  assert.equal(v.focusTasks.length,0)
  v.rows.push(row('retry','x',3,'failed'))
  assert.equal(v.active.state,'需处理')
  const doc={task:'test',mode:'hybrid',plan:{goal:'目标'},decisions:[{at:new Date(1).toISOString()}],
    runs:[{run:'retry',stale:true}],missing:['new']}
  v.documents=[doc]
  assert.equal(v.active.state,'待交接')
  doc.missing=[]
  assert.equal(v.active.state,'待结项')
  doc.closed=true
  assert.equal(v.active.state,'已结项')
  v.rows=[]
  doc.mode='direct'
  assert.equal(v.summaries[0].title,'目标')
  assert.equal(v.summaries[0].models.length,0)
  assert.equal(v.passMetric[1],'—')
})

test('active audit blocks closure even if other work has a native handoff',()=>{
  const v=board([row('a','build',1,'submitted','accepted'),row('b','audit',3,'submitted')])
  v.documents=[{task:'test',runs:[{run:'a'},{run:'b',author:'a'}],missing:[]}]
  assert.equal(v.active.state,'待复核')
  v.rows[1].events.push({kind:'accepted',ms:9})
  assert.equal(v.active.state,'待结项')
  v.documents[0].closed=true
  assert.equal(v.active.state,'已结项')
})

test('the analysis summary renders outside the task document loop',()=>{
  const ui=name=>readFileSync(new URL('../ui/'+name,import.meta.url),'utf8')
  const Vue=runInNewContext(ui('vendor/vue-3.5.46.js')+';Vue')
  const [summary]=ui('canvas.html').match(/<article v-if="analysis[\s\S]*?<\/article>/)
  const render=Vue.compile(summary)
  const report={choices:{direct:1},closed:1,suggestions:[]}
  assert.equal(render({analysis:{report,stale:false}},[]).type,'article')
})

test('session recovery links accepted turns without counting a retry and respects replay',()=>{
  const a=row('a','design',100,'submitted','accepted')
  const b=row('b','design',110,'submitted','accepted')
  b.session={parent:'a',action:'resume',label:'续接原会话',reason:'按原范围继续'}
  const v=board([a,b])
  assert.equal(v.nodes[2].relation,'续接原会话 R1')
  assert.equal(v.nodes[1].relation,'R2 续接原会话通过')
  v.seek(102)
  assert.equal(v.nodes[1].relation,'')
  v.seek(110)
  assert.equal(v.nodes[2].original.run,'a')
  assert.equal(v.nodes[1].relation,'')
})

test('task flow shows native, legacy unknown and unstarted nodes without polluting runs and flags model deviation',()=>{
  const at=new Date(10).toISOString()
  const v=board([])
  v.documents=[{
    task:'plan-task',
    plan:{
      goal:'计划展示',
      works:{
        nativeWork:{model:'gpt-5'},
        legacyWork:{model:'gpt-5'},
        pendingWork:{model:'gpt-5',deps:{nativeWork:'交接'}}
      }
    },
    decisions:[{at}],
    handoffs:[
      {work:'nativeWork',source:'native',at,execution:{engine:'Codex',model:'gpt-5'}},
      {work:'legacyWork',source:'native',at}
    ],
    runs:[],
    missing:['pendingWork']
  }]
  v.openTask('plan-task')
  assert.equal(v.screen,'task')
  assert.equal(v.showPlan,true)
  assert.equal(v.runs.length,0)
  assert.equal(v.nodes.length,1)
  const byName=new Map(v.flowNodes.map(n=>[n.name,n]))
  assert.equal(byName.get('nativeWork').actual,'原生代理 · Codex · gpt-5')
  assert.equal(byName.get('nativeWork').state,'已交接')
  assert.equal(byName.get('legacyWork').actual,'原生代理 · 模型未知')
  assert.equal(byName.get('legacyWork').state,'已交接')
  assert.equal(byName.get('pendingWork').actual,'未启动')
  assert.equal(byName.get('pendingWork').state,'未启动')

  const r={...row('r1','impl',100,'submitted','accepted'),task:'drift-task',engine:'Antigravity'}
  r.events[1].selected_model='gemini-2.5-pro'
  const d=board([r])
  d.documents=[{
    task:'drift-task',
    plan:{goal:'偏离检查',works:{impl:{model:'gpt-5'}}},
    decisions:[{at}],
    handoffs:[],
    runs:[{run:'r1',work:'impl'}],
    missing:[]
  }]
  d.openTask('drift-task')
  assert.equal(d.runs.length,1)
  assert.equal(d.flowNodes[0].actual,'Antigravity · gemini-2.5-pro')
  assert.match(d.flowNodes[0].deviation,/模型偏离：gpt-5 → gemini-2.5-pro.*原因未上报/)
})

test('an explicit historical link survives stale associations without promoting a requested engine',()=>{
  const r=row('old','资料',1,'submitted','accepted')
  r.resolution={engine:'requested',model:'planned'}
  const v=board([r])
  v.documents=[{task:r.task,plan:{works:{资料:{owner:'owner'}}},
    runs:[{run:r.run,work:r.work,stale:true}],
    handoffs:[{work:r.work,source:'historical',run:r.run}]}]
  assert.equal(v.flowNodes[0].runs.length,1)
  assert.equal(v.flowNodes[0].actual,'执行端未知 · 模型未知')
  assert.equal(v.flowNodes[0].deviation,'')
})
