const seed = JSON.parse(document.getElementById('payload').textContent)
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
const parse = rows => rows.map(r=>({...r,events:r.events.map(e=>({...e,ms:Date.parse(e.at),work:r.work}))}))
const done = r=>r.events.find(e=>['submitted','failed','unknown'].includes(e.kind))
const status = r=>r.events.at(-1).kind
const usage=r=>r && done(r)?.usage
const num=v=>v==null?'—':v.toLocaleString('en-US')
const duration=n=>[Math.floor(n/60000),Math.floor(n/1000)%60].map(v=>String(v).padStart(2,'0')).join(':')
const summarize=(task,runs)=>{
  const first=runs[0].events[0].ms
  const elapsed=Math.max(...runs.map(r=>r.events.at(-1).ms))-first
  const totals=runs.map(r=>usage(r)?.total_tokens).filter(v=>v!=null)
  const latest=[...new Map(runs.map(r=>[r.work,status(r)])).values()]
  const state=latest.every(k=>k==='accepted')?'已验收':latest.some(k=>['rejected','failed','unknown'].includes(k))?'需处理':latest.includes('submitted')?'待复核':'执行中'
  const color={'已验收':palette.accepted,'需处理':palette.failed,'待复核':palette.submitted,'执行中':palette.init}[state]
  return {task,runs,first,elapsed,state,color,covered:totals.length,
    tokens:totals.length?totals.reduce((a,b)=>a+b):null,report:runs[0].assessment}
}
const app=Vue.createApp({
  data:()=>({live:seed.live,offline:false,rows:parse(seed.runs),task:seed.runs.at(-1)?.task,
    lookup:'',theme:'Light',paused:false,showRecent:true,windowSize:20,
    modules:[['执行概况','查看任务评分、策略与每轮用量','pulse'],['节点画布','追踪委派关系与执行记录','tree'],['执行时间轴','对照并行执行与验收等待','bars'],['历史任务','按任务类型和评分状态筛选','clock']],
    policies:[['terminal','Codex','拆分任务，逐轮验收','主控'],['spark','Antigravity','执行已接入的委派','执行'],['audit','模型选择','按任务类型评分，主控确认','建议']],
    screen:'home',detail:false,collapsed:innerWidth<1080,filter:'',scope:'全部',ranks:seed.rankings,traceZoom:1,
    tokens:[['input_tokens','输入'],['output_tokens','输出'],['thinking_tokens','思考'],['cache_read_tokens','缓存读取'],['total_tokens','总计']],
    dimensions:[['quality','交付质量',50],['speed','时效',20],['rework','返工控制',15],['economy','用量节约',15]],
    view:0,panel:innerWidth>850,chosen:1,round:null,query:'',cursor:null,speed:4,playing:false,
    offsets:{},x:0,y:0,z:1,w:0,h:0,drag:null}),
  computed:{
    summaries(){
      const groups=new Map()
      for(const r of this.rows){
        if(!groups.has(r.task))groups.set(r.task,[])
        groups.get(r.task).push(r)
      }
      return [...groups].reverse().map(([name,rs])=>summarize(name,rs))
    },
    recent(){return this.summaries.slice(0,this.windowSize)},
    found(){return this.summaries.filter(a=>(a.task+' '+(a.report?.category||'')).toLowerCase().includes(this.lookup.trim().toLowerCase()))},
    coverage(){const runs=this.recent.flatMap(a=>a.runs);return runs.filter(r=>usage(r)?.total_tokens!=null).length/(runs.length||1)},
    trend(){
      const series=this.graded.slice().reverse()
      return series.map((a,i)=>({a,x:series.length===1?160:10+i*300/(series.length-1),y:54-a.report.score*.46}))
    },
    quick(){return [['clock',this.metrics[1][1],'平均跨度'],['audit',this.metrics[3][1],'零返工率'],['layers',this.recent.length,'任务数'],['tree',this.recent.reduce((v,a)=>v+a.runs.length,0),'委派轮次']]},
    graded(){return this.recent.filter(a=>a.report)},
    active(){return this.summaries.find(a=>a.task===this.task)},
    report(){return this.active?.report},
    shown(){
      if(this.screen==='home')return this.recent.slice(0,5)
      return this.summaries.filter(a=>(a.task+' '+(a.report?.category||'')).toLowerCase().includes(this.filter.trim().toLowerCase())&&
        (this.scope==='全部'||(a.report?'已评分':'待评分')===this.scope))
    },
    metrics(){
      const g=this.graded,n=g.length,rs=this.recent.flatMap(a=>a.runs)
      const count=rs.filter(r=>usage(r)?.total_tokens!=null).length
      const avg=f=>n?g.reduce((s,a)=>s+f(a),0)/n:null
      return [
        ['平均任务分',n?avg(a=>a.report.score).toFixed(1):'—',n+' 次主控评分'],
        ['平均任务跨度',n?duration(avg(a=>a.elapsed)):'—','仅已评分任务'],
        ['委派 token',count?num(this.recent.reduce((v,a)=>v+(a.tokens??0),0)):'—',count+' / '+rs.length+' 轮已上报'],
        ['零返工率',n?Math.round(avg(a=>Number(!a.report.rework_runs.length))*100)+'%':'—',n?g.reduce((s,a)=>s+a.report.rework_runs.length,0)+' 次返工':'暂无评分']
      ]
    },
    lanes(){
      const bars=(a,b,background)=>({left:this.pct(a),width:this.pct(this.first+b-a),background})
      const list=[{title:'Codex · 主控',sub:'已观测任务跨度',index:0,depth:0,bars:[bars(this.first,this.at,'var(--faint)')],events:[]}]
      this.nodes.slice(1).forEach((n,i)=>{
        list.push({title:n.name,sub:'Antigravity · '+n.label,index:i+1,depth:1,bars:n.bars,events:[]})
        n.rounds.forEach((r,j)=>{
          const finish=done(r),end=finish?.ms??this.at,decision=r.events.at(-1)
          const spans=[bars(r.events[0].ms,end,finish?.kind==='failed'?palette.failed:palette.init)]
          if(finish?.kind==='submitted')spans.push(bars(end,['accepted','rejected'].includes(status(r))?decision.ms:this.at,'#edb252'))
          list.push({title:'R'+(j+1)+' · '+duration(this.elapsed(r)),sub:num(usage(r)?.total_tokens)+' token',run:r.run,
            depth:2,index:i+1,bars:spans,events:r.events.filter(e=>e.kind==='step'||['accepted','rejected','failed'].includes(e.kind))})
        })
      })
      return list
    },
    tasks(){return [...new Set(this.rows.map(r=>r.task))].reverse()},
    runs(){return this.rows.filter(r=>r.task===this.task)},
    names(){return [...new Set(this.runs.map(r=>r.work))]},
    matches(){return this.names.filter(n=>n.toLowerCase().includes(this.query.toLowerCase()))},
    first(){return this.runs[0]?.events[0].ms??0},
    last(){return this.runs.reduce((m,r)=>Math.max(m,r.events.at(-1).ms),this.first)},
    at(){return this.cursor??this.last},
    visible(){return this.runs.map(r=>({...r,events:r.events.filter(e=>e.ms<=this.at)})).filter(r=>r.events.length)},
    total(){return this.visible.reduce((n,r)=>n+r.events.length,0)},
    nodes(){
      const children=this.names.map((name,i)=>{
        const rounds=this.visible.filter(r=>r.work===name),r=rounds.at(-1)
        const state=r?status(r):'future',tool=r?.events.findLast(e=>e.tool)?.tool
        const bars=[]
        for(const run of rounds){
          const start=run.events[0].ms,end=done(run)?.ms??this.at
          const percent=n=>100*n/(this.last-this.first||1)+'%'
          const add=(a,b,c)=>bars.push({left:percent(a-this.first),width:percent(b-a),background:c})
          add(start,end,palette.init)
          if(done(run)?.kind==='submitted')add(end,['accepted','rejected'].includes(status(run))?run.events.at(-1).ms:this.at,'#edb252')
        }
        return {name,rounds,round:rounds.length,state,label:labels[state],color:palette[state],bars,
          note:tool?'最近工具 · '+tool:r?this.eventName(r.events.at(-1)):'等待首次委派',
          count:r?.events.length??0,elapsed:r?this.elapsed(r):0,
          x:488,y:i*246,...this.offsets[i+1]}
      })
      const accepted=children.filter(n=>n.state==='accepted').length
      return [{name:'',label:'主控',color:'var(--ink)',note:accepted+' / '+children.length+' 项分工已验收',
        x:0,y:123*(children.length-1),...this.offsets[0]},...children]
    },
    stats(){
      return [['执行中',['start','step','init']],['待复核',['submitted']],['已验收',['accepted']],['需处理',['failed','rejected','unknown']]]
        .map(([label,keys])=>({label,color:palette[keys[0]],count:this.nodes.filter(n=>keys.includes(n.state)).length}))
    },
    node(){return this.nodes[this.chosen]},
    current(){return this.node?.rounds?.find(r=>r.run===this.round)??this.node?.rounds?.at(-1)},
    log(){return (this.chosen?[...(this.current?.events??[])]:this.visible.flatMap(r=>r.events)).reverse().sort((a,b)=>b.ms-a.ms)},
    bounds(){
      const X=this.nodes.map(n=>n.x),Y=this.nodes.map(n=>n.y)
      return [Math.min(...X)-14,Math.min(...Y)-12,Math.max(...X)-Math.min(...X)+296,Math.max(...Y)-Math.min(...Y)+182]
    },
    edges(){
      const root=this.nodes[0]
      return this.nodes.slice(1).map((n,i)=>{
        const forward=n.x>root.x,a=root.x+(forward?268:0),b=root.y+79,c=n.x+(forward?0:268),d=n.y+79,m=(a+c)/2
        return {path:'M'+a+' '+b+' C'+m+' '+b+' '+m+' '+d+' '+c+' '+d,end:{x:c,y:d},
          color:this.panel&&this.chosen===i+1?'var(--ink)':'var(--line2)',dash:n.round?'':'6 5'}
      })
    }
  },
  methods:{
    model:r=>r ? done(r)?.selected_model || (done(r)?'未记录':'待上报') : '—',
    usage,num,
    ordinal(r){return this.runs.filter(a=>a.work===r.work).indexOf(r)+1},
    pct(ms){return (ms-this.first)*100/(this.last-this.first||1)+'%'},
    traceSeek(e){const rect=e.currentTarget.getBoundingClientRect();this.seek(Math.round(this.first+(this.last-this.first)*(e.clientX-rect.left)/rect.width))},
    firstChoice(r){return this.ranks.find(x=>x.category===r.category&&x.eligible)===r},
    setTheme(v){
      this.theme=v
      document.documentElement.dataset.theme=v.toLowerCase()
    },
    searchTasks(){this.go('history');this.filter=this.lookup;this.lookup=''},
    navigate(k){
      if(k===3)return this.go('history')
      this.openTask(this.task)
      if(k>0){this.tab(true);this.view=k-1}
    },
    go(screen){if(innerWidth<=670)this.collapsed=true;this.filter='';this.scope='全部';this.latest();this.screen=screen;this.detail=false;this.query=''},
    openTask(task){this.go('task');this.task=task;this.reset();this.view=0;this.traceZoom=1},
    tab(open){this.latest();this.detail=open;this.query='';if(open)this.view=0},
    inspectRun(r){this.tab(true);this.pick(this.names.indexOf(r.work)+1);this.round=r.run},
    color:k=>palette[k],
    eventName:e=>({start:'开始委派',init:'会话初始化',step:e.tool||'步骤更新',submitted:'提交结果 · 待复核'}[e.kind]||labels[e.kind]),
    stamp:n=>new Date(n-new Date(n).getTimezoneOffset()*60000).toISOString().replace('T',' ').slice(0,23),
    duration,
    elapsed(r){return (done(r)?.ms??this.at)-r.events[0].ms},
    result:r=>done(r)?.kind==='submitted'?'脚本检查通过':labels[done(r)?.kind??status(r)],
    verdict:r=>done(r)?.kind==='submitted'?labels[status(r)]:'尚无结论',
    reset(){this.latest();this.round=null;this.chosen=1;this.query='';this.layout()},
    find(name){const i=this.names.indexOf(typeof name==='string'?name:this.matches[0]);if(i>=0){this.query='';this.pick(i+1);this.view=0;this.fit()}},
    pick(i){this.chosen=i;this.panel=true;this.round=null},
    layout(){this.offsets={};this.fit()},
    fit(){
      const [a,b,w,h]=this.bounds
      this.z=Math.max(.2,Math.min(1.18,(this.w-44)/w,(this.h-162)/h))
      this.x=this.w/2-(a+w/2)*this.z;this.y=this.h/2-(b+h/2)*this.z
    },
    scale(n,a=this.w/2,b=this.h/2){
      const q=Math.min(2,Math.max(.2,n))
      this.x=a+(this.x-a)*q/this.z;this.y=b+(this.y-b)*q/this.z;this.z=q
    },
    wheel(e){const r=this.$refs.area.getBoundingClientRect();this.scale(this.z*Math.exp(-e.deltaY*.002),e.clientX-r.left,e.clientY-r.top)},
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
    async refresh(manual=false){
      if(!manual && this.paused)return
      if(this.fetching)return
      this.fetching=true
      try{
        const res=await fetch('/events',{signal:AbortSignal.timeout(3000)})
        if(!res.ok)throw Error()
        const text=await res.text()
        this.offline=false
        if(text!==this.previous){
          const {runs,rankings}=JSON.parse(text)
          this.rows=parse(runs);this.ranks=rankings;this.previous=text
          if(!this.tasks.includes(this.task)){this.task=this.tasks[0];this.reset()}
        }
      }catch{this.offline=true}
      this.fetching=false
    }
  },
  watch:{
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
    this.setTheme(this.theme)
    document.addEventListener('keydown',e=>{
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){
        e.preventDefault();this.collapsed=false;this.$nextTick(()=>this.$refs.lookup.focus())
      }
    })
    if(this.live){this.refresh();setInterval(()=>this.refresh(),1000)}
  }
})
app.component('icon',{props:['name'],data:()=>({paths}),template:'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="paths[name]"/></svg>'})
app.component('brand',{props:['root'],template:`<svg width="23" height="23" viewBox="0 0 24 24">
<g v-if="root"><rect width="24" height="24" rx="7" fill="#253654"/><path d="m6 8 4 4-4 4m6 0h6" stroke="white" fill="none" stroke-width="2"/></g>
<g v-else fill="none"><path d="M2 19Q6 17 9 7T16 7Q19 16 22 19" stroke="#4a79eb" stroke-width="4"/><path d="M13 3Q17 6 18 13" stroke="#20b88b" stroke-width="3"/></g></svg>`})
app.mount('#app')
