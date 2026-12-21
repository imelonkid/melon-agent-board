app.component('model-editor',{
  props:['policy','live'],emits:['saved'],
  data:()=>({base:null,draft:{},busy:'',message:''}),
  computed:{
    dirty(){return this.base&&Object.keys(this.draft).some(k=>this.draft[k]!==this.base.routes[k])},
    dirtyCount(){return this.base?Object.keys(this.draft).filter(k=>this.draft[k]!==this.base.routes[k]).length:0},
    conflict(){return this.base.version!==this.policy.version},
    catalog(){return this.policy.catalog},
    disabled(){return !this.live||this.conflict||!!this.busy}
  },
  watch:{
    'policy.version':{immediate:true,handler(){if(!this.dirty)this.reset()}}
  },
  methods:{
    reset(){
      this.base=this.policy
      this.draft={...this.policy.routes}
      this.message=''
    },
    restore(item){
      this.draft={...item.routes}
      this.message='已填入草稿，确认保存后生效'
    },
    title(value){
      const [agent,model]=value.split('/')
      return {codex:'GPT',agy:'Antigravity',claude:'Claude Code'}[agent]+' · '+(model==='current'?'沿用当前会话':model)
    },
    async save(){
      const version=this.base.version
      this.busy='saving'
      this.message=''
      try{
        const body={version,routes:this.draft}
        const response=await fetch('/routes',{method:'POST',headers:{'Content-Type':'application/json','X-Board-Action':'1'},body:JSON.stringify(body)})
        const data=await response.json()
        if(!response.ok){this.message=data.error;return}
        this.$emit('saved',data)
        this.base=data
        await this.$nextTick()
        this.message='已保存为 v'+data.version+'，新委派生效'
      }catch{this.message='未收到有效响应，请刷新核对版本'}
      finally{this.busy=''}
    }
  },
  template:`<section class="models-edit">
    <div class="line"><b>阶段分工 · v{{policy.version}}</b><small v-if="dirty">已修改 {{dirtyCount}} 项</small>
      <small v-if="!live">离线只读</small>
      <button class="push pe-btn" :disabled="disabled||dirty" @click="restore({routes:policy.defaults})">恢复默认</button>
      <button class="pe-btn" :disabled="busy||(!dirty&&!conflict)" @click="reset">{{conflict?'重载最新':'撤销修改'}}</button>
      <button class="pe-btn pe-btn-primary" :disabled="disabled||!dirty" @click="save">确认保存</button>
    </div>
    <p role="status" v-if="message||conflict">{{conflict?'其他窗口已保存新版本，请重载最新策略':message}}</p>
    <p class="note">阶段配置用于新委派。显式选择和续接优先，Claude Code 仅处理文本材料，受控编码仍需独立审核。Codex 子会话需显式指定模型。</p>
    <div class="model-advice" v-if="dirty">
      <b>保存后生效</b>
      <div v-for="k in Object.keys(draft).filter(k=>draft[k]!==base.routes[k])">
        {{policy.labels[k]}}　{{title(base.routes[k])}} → {{title(draft[k])}}
        {{draft[k]===policy.defaults[k]?' · 继承默认':''}}
      </div>
    </div>
    <template v-for="lead in [false,true]">
      <p class="note" v-if="lead">主控偏好 · 供宿主参考，不能切换当前会话</p>
      <div class="model-grid">
      <label v-for="k in Object.keys(policy.labels).filter(k=>policy.lead.includes(k)===lead)" :key="k"><span>{{policy.labels[k]}}</span>
        <select v-model="draft[k]" :aria-label="policy.labels[k]" :disabled="disabled" @change="message=''">
          <option disabled v-if="!policy.options[k].includes(draft[k])&&draft[k]!==policy.defaults[k]" :value="draft[k]">{{title(draft[k])}} · 待核对</option>
          <option :value="policy.defaults[k]">{{title(policy.defaults[k])}} · 默认</option>
          <option v-for="v in policy.options[k].filter(v=>v!==policy.defaults[k])" :value="v">{{title(v)}}</option>
        </select>
      </label>
      </div>
    </template>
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
