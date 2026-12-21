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
    const view=board(Array.from({length:count-1},(_,i)=>row(String(i),'开发'+i,i+1,'init')))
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
    if(screen==='policy'){
      assert.equal(reload().policyTab,2)
      for(const id of [0,3,1,2]){
        v.policyTab=id
        v.watch.pageState(v.pageState)
        assert.equal(reload().policyTab,id)
      }
    }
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

test('takeover completes delivery only, without rewriting failed attempts or later retries',()=>{
  const failed={...row('a','设计',1,'failed'),takeover:{reason:'已接管'}}
  const v=board([failed])
  assert.equal(v.active.state,'主控接管完成')
  assert.equal(v.focusTasks.length,0)
  assert.equal(v.nodes[1].state,'failed')
  assert.equal(v.inScope(v.active,'已验收'),false)
  const retried=board([failed,row('b','设计',3,'init')])
  assert.equal(retried.active.state,'执行中')
  assert.equal(retried.active.rounds,2)
})

test('parallel first attempts split around the controller only on wide canvases',()=>{
  const v=board(Array.from({length:5},(_,i)=>row(String(i),'work'+i,i+1)))
  Object.assign(v,{w:1200,h:700})
  const children=v.nodes.slice(1)
  assert.equal(new Set(children.map(n=>n.x)).size,2)
  assert.ok(children.every(n=>Math.abs(n.x-v.nodes[0].x)>268))
  assert.ok(v.bounds[3]<800)
  assert.equal(v.edges.length,5)
  v.edges.forEach((edge,i)=>assert.ok(edge.path.includes(children[i].y===v.nodes[0].y?'H':'C')))
  v.w=460
  assert.equal(new Set(v.nodes.slice(1).map(n=>n.x)).size,1)
})

test('interleaved retries keep their lanes, curved paths and replay positions',()=>{
  const v=board([row('a','美术',1,'failed'),row('b','玩法',2,'failed'),
    row('c','玩法',4,'failed'),row('d','美术',6,'submitted'),row('e','玩法',8,'init')])
  const [root,a,b,c,d,e]=v.nodes
  assert.equal(a.x,b.x)
  assert.equal(c.x,d.x)
  assert.ok(root.x+268<a.x && a.x+268<c.x && c.x+268<e.x)
  assert.equal(a.y,d.y)
  assert.equal(b.y,c.y)
  assert.equal(c.y,e.y)
  assert.ok(v.edges.slice(0,2).every(edge=>edge.path.includes(' C')))
  assert.ok(v.edges.slice(2).every(edge=>edge.path.endsWith(' H'+edge.end.x)))
  const paths=v.edges.map(edge=>edge.path).join()
  assert.equal(v.edges[3].flow,'in')
  assert.equal(v.edges[4].flow,'out')
  assert.equal(v.edges.map(e=>e.flow).join(),'in,out,out,in,out')
  v.hovered=5
  assert.equal(v.edges.map(e=>e.color==='var(--ink)').join(),'false,true,true,false,true')
  v.seek(2)
  assert.equal(v.edges.map(edge=>edge.path).join(),paths)
  v.offsets={3:{x:550,y:120}}
  assert.ok(v.edges[4].path.startsWith('M818 199 '))
  v.layout()
  assert.equal(v.edges.map(edge=>edge.path).join(),paths)
})

test('node timeouts follow replay and never leak across attempts',()=>{
  const r=row('a','模型',1,'init','step','failed')
  r.events[1].timeout={idle_seconds:300,max_seconds:600,deadline_seconds:300}
  r.events[2].timeout={...r.events[1].timeout,deadline_seconds:410}
  const v=board([r,row('b','模型',6,'failed')])
  assert.equal(v.timeoutPolicy.deadline_seconds,410)
  v.seek(2)
  assert.equal(v.timeoutPolicy.deadline_seconds,300)
  v.seek(1)
  assert.equal(v.timeoutPolicy,undefined)
  v.latest()
  v.pick(2)
  assert.equal(v.timeoutPolicy,undefined)
})

test('silent live delegates keep time without moving the replay cursor',()=>{
  const view=board([row('a','design',100,'init')])
  const run=view.rows[0]
  run.events[1].timeout={controllable:true}
  view.live=true
  view.now=9100
  assert.equal(view.elapsed(run),9000)
  view.cursor=101
  assert.equal(view.elapsed(run),1)
})

test('late diagnosis cannot restore an obsolete strategy or apply over a draft',async()=>{
  let release
  const requests=[]
  const v=board([],undefined,{fetch:url=>{
    requests.push(url)
    return new Promise(resolve=>{release=resolve})
  }})
  v.strategy={optimization:{key:'old'}}
  const pending=v.optPost('diagnose')
  const fresh={optimization:{key:'new'}}
  v.strategy=fresh
  let refreshed=false
  v.refresh=async manual=>{refreshed=manual}
  release({ok:true,json:async()=>({ok:true})})
  await pending
  assert.equal(v.strategy,fresh)
  assert.equal(refreshed,true)
  assert.match(v.optMessage,/历史/)
  v.$refs={timeoutEditor:{isDirty:true},modelEditor:{dirty:true}}
  await v.optPost('apply',{profile:'review'})
  await v.optPost('apply',{stage:'small'})
  assert.deepEqual(requests,['/diagnose'])
})

test('optimization orders active failures first and collapses data gaps only in All',()=>{
  const v=board([])
  const items=[['data','faint'],['incident','faint'],['process','warn'],['incident','bad']]
  v.strategy={optimization:{local:items.map(([kind,tone],id)=>({kind,tone,id}))}}
  assert.equal(v.visibleItems.map(i=>i.id).join(),'3,1,2')
  assert.equal(v.optFilters.map(i=>i.count).join(),'4,2,1,1')
  v.optFilter='data'
  assert.equal(v.visibleItems[0].id,0)
  v.optFilter='all'
  v.dataOpen=true
  assert.equal(v.visibleItems.length,4)
  v.optFilter='incident'
  assert.equal(v.visibleItems.length,2)
})
