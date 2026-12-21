app.component('model-editor',{
  props:['policy','live'],emits:['saved'],
  data:()=>({base:null,draft:{},busy:'',message:'',proposal:null}),
  computed:{
    dirty(){return this.base&&Object.keys(this.draft).some(k=>this.draft[k]!==this.base.routes[k])},
    dirtyCount(){return this.base?Object.keys(this.draft).filter(k=>this.draft[k]!==this.base.routes[k]).length:0},
    conflict(){return this.base.version!==this.policy.version},
    catalog(){return this.policy.catalog},
    disabled(){return !this.live||this.conflict||!!this.busy},
    changes(){return Object.keys(this.draft).filter(k=>this.proposal.routes[k]!==this.policy.routes[k])}
  },
  watch:{
    'policy.version':{immediate:true,handler(){if(!this.dirty)this.reset()}}
  },
  methods:{
    reset(){
      this.base=this.policy
      this.draft={...this.policy.routes}
      this.proposal=null
      this.message=''
    },
    restore(item){
      this.draft={...item.routes}
      this.proposal=null
      this.message='已填入草稿，确认保存后生效'
    },
    title(value){
      const [agent,model]=value.split('/')
      return {codex:'GPT',agy:'Antigravity',claude:'Claude Code'}[agent]+' · '+(model==='current'?'沿用当前会话':model)
    },
    async post(action){
      const version=this.base.version
      this.busy=action
      this.message=''
      try{
        const body=action==='routes'?{version,routes:this.draft}:{version}
        const response=await fetch('/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Board-Action':'1'},body:JSON.stringify(body)})
        const data=await response.json()
        if(!response.ok){this.message=data.error;return}
        if(action==='suggest'){
          if(version!==this.policy.version){this.message='策略已更新，请重新生成建议';return}
          this.proposal=data
        }else{
          this.$emit('saved',data)
          this.base=data
          this.proposal=null
          await this.$nextTick()
          this.message='已保存为 v'+data.version+'，新委派生效'
        }
      }catch{this.message='未收到有效响应，请刷新核对版本'}
      finally{this.busy=''}
    }
  },
  template:`<section class="models-edit">
    <div class="line"><b>阶段分工 · v{{policy.version}}</b><small v-if="dirty">已修改 {{dirtyCount}} 项</small>
      <button class="push pe-btn" :disabled="disabled||dirty||!catalog.claude.includes('qwen3.8-flash')" @click="post('suggest')">{{busy==='suggest'?'生成中…':'AI 推荐'}}</button>
      <button class="pe-btn" :disabled="busy||(!dirty&&!conflict)" @click="reset">{{conflict?'重载最新':'撤销修改'}}</button>
      <button class="pe-btn pe-btn-primary" :disabled="disabled||!dirty" @click="post('routes')">确认保存</button>
    </div>
    <p role="status" v-if="message||conflict">{{conflict?'其他窗口已保存新版本，请重载最新策略':message}}</p>
    <div class="model-advice" v-if="proposal">
      <b>千问建议 · {{changes.length?changes.length+' 项调整':'保留现有分工'}}</b>
      <p>{{proposal.reason}}</p>
      <div v-for="k in changes">{{policy.labels[k]}}　{{title(policy.routes[k])}} → {{title(proposal.routes[k])}}</div>
      <button v-if="changes.length" class="pe-btn" :disabled="disabled||dirty" @click="restore(proposal)">填入草稿</button>
      <button @click="proposal=null">关闭</button>
    </div>
    <div class="model-grid">
      <label v-for="(name,k) in policy.labels" :key="k"><span>{{name}}</span>
        <select v-model="draft[k]" :aria-label="name" :disabled="disabled" @change="message='';proposal=null">
          <option disabled v-if="!policy.options[k].includes(draft[k])" :value="draft[k]">{{title(draft[k])}} · 待核对</option>
          <option v-for="v in policy.options[k]" :value="v">{{title(v)}}</option>
        </select>
      </label>
    </div>
    <details class="sources"><summary>模型目录 · GPT {{catalog.codex.length}} / Gemini {{catalog.agy.length}} / 千问映射 {{catalog.claude.length}}　{{catalog.at?new Date(catalog.at).toLocaleString('zh-CN'):'正在读取'}}</summary>
      <div v-for="(source,k) in {codex:catalog.codexSource||'Codex 本地缓存',agy:'agy models',claude:'Claude Code 本机映射'}">
        <b>{{source}}</b><small v-if="catalog.errors[k]">{{catalog.errors[k]}}</small><p>{{catalog[k].join(' · ')}}</p>
      </div>
      <p>目录或映射可见不代表订阅当前有额度，CLI 可能使用缓存。</p>
    </details>
    <details class="sources"><summary>模型变更历史 · {{policy.history.length}}</summary>
      <div v-for="h in policy.history"><b>v{{h.version}}</b>
        <button v-if="h.version!==policy.version" :disabled="disabled||dirty" @click="restore(h)">恢复到草稿</button>
        <p>{{Object.keys(h.routes).map(k=>policy.labels[k]+' · '+h.routes[k]).join('　')}}</p>
      </div>
    </details>
  </section>`
})
