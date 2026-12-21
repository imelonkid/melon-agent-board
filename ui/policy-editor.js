app.component('policy-editor',{
  props:['policy','live'],
  emits:['saved'],
  data:()=>({
    profileMeta:[{key:'review',label:'只读复核'},{key:'implement',label:'普通编辑'},
      {key:'complex',label:'复杂任务'},{key:'assets',label:'素材生成'}],
    fieldMeta:[{key:'idle',label:'无进展时限'},{key:'limit',label:'总上限'},{key:'grace',label:'一次宽限'}],
    draft:null,baseProfiles:null,baseVersion:null,saving:false,error:'',notice:'',historyOpen:false,confirmVersion:null
  }),
  computed:{
    currentVersion(){return this.policy.version},
    hasConflict(){return this.currentVersion!==this.baseVersion},
    isDirty(){return this.profileMeta.some(({key})=>this.fieldMeta.some(f=>this.draft[key][f.key]!==this.baseProfiles[key][f.key]))},
    inputsDisabled(){return !this.live||this.saving||this.hasConflict},
    isValid(){return this.profileMeta.every(p=>this.fieldMeta.every(f=>this.isFieldValid(p.key,f.key)))},
    canSave(){return !this.inputsDisabled&&this.isDirty&&this.isValid},
    historyList(){return [...this.policy.history,{version:0,profiles:this.policy.defaults,source:'default'}]}
  },
  watch:{
    currentVersion:{immediate:true,handler(){
      if(!this.draft||(!this.isDirty&&!this.saving))this.reloadLatest()
    }}
  },
  methods:{
    isFieldValid(p,f){
      const row=this.draft[p], value=row[f]
      return Number.isInteger(value)&&value>=(f==='grace'?0:1)&&value<=1440&&
        (f==='limit'||row.idle+row.grace<=row.limit)
    },
    reloadLatest(){this.load(this.policy)},
    load(policy){
      this.baseProfiles=policy.profiles
      this.baseVersion=policy.version
      this.draft=JSON.parse(JSON.stringify(policy.profiles))
      this.onDraftEdit()
    },
    onDraftEdit(){this.notice=this.error='';this.confirmVersion=null},
    restoreDefaults(){
      this.onDraftEdit()
      this.draft=JSON.parse(JSON.stringify(this.policy.defaults))
      this.notice='已恢复默认值，保存后生效'
    },
    formatTime(at){return at?new Date(at).toLocaleString('zh-CN'):''},
    formatSource(source){return source==='default'?'初始默认':source==='update'?'手动保存':'回滚至 v'+source.split(':')[1]},
    formatSummary(profiles){
      return this.profileMeta.map(({key,label})=>{
        const row=profiles[key]
        return label+' '+[row.idle,row.limit,row.grace].join('/')
      }).join(' · ')
    },
    requestRollback(version){this.confirmVersion=version},
    cancelRollback(){this.confirmVersion=null},
    confirmRollback(rollback){this.submit({rollback})},
    saveDraft(){this.submit({profiles:this.draft})},
    async submit(change){
      this.saving=true
      this.notice=this.error=''
      try{
        const res=await fetch('/policy',{method:'POST',headers:{'Content-Type':'application/json','X-Board-Action':'1'},
          body:JSON.stringify({version:this.baseVersion,...change})})
        const next=await res.json()
        if(!res.ok){this.error=next.error;return}
        this.load(next)
        this.$emit('saved',next)
        this.$nextTick(()=>{this.notice='已保存为 v'+next.version+'，从下一轮委派开始生效'})
      }catch{this.error='未收到响应，请刷新核对版本'}
      finally{this.saving=false}
    }
  },
  template:`
<div class="pe-root">
  <div v-if="!draft" class="pe-empty">正在读取策略</div>
  <template v-else>
    <div class="pe-head">
      <div class="pe-meta">
        <span class="pe-ver">当前 v{{ currentVersion }}</span>
        <span class="pe-badge" :class="live ? 'pe-badge-live' : 'pe-badge-off'">{{ live ? '在线可编辑' : '离线只读' }}</span>
        <span v-if="isDirty && !hasConflict" class="pe-badge pe-badge-dirty">草稿未保存</span>
      </div>
      <p class="pe-hint">有效进展会重置计时。首次静默到期可宽限一次，填 0 关闭。自动续时不会超过总上限。</p>
    </div>
    <div v-if="hasConflict" class="pe-banner pe-banner-warn" role="alert">
      <span>外部版本已更新至 v{{ currentVersion }}（草稿基于 v{{ baseVersion }}），请重载后再编辑。</span>
      <button type="button" class="pe-btn pe-btn-sm" @click="reloadLatest">重载最新</button>
    </div>
    <div v-if="error" class="pe-banner pe-banner-err" role="alert">{{ error }}</div>
    <div v-if="notice && !error && !hasConflict" class="pe-banner pe-banner-ok" role="status">{{ notice }}</div>
    <div class="pe-table-wrap">
      <table class="pe-table">
        <thead>
          <tr>
            <th class="pe-col-name">档位</th>
            <th v-for="f in fieldMeta" :key="f.key">{{ f.label }}<span class="pe-unit">（分）</span></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="p in profileMeta" :key="p.key">
            <th scope="row" class="pe-row-name">
              <span>{{ p.label }}</span>
              <span class="pe-key">{{ p.key }}</span>
            </th>
            <td v-for="f in fieldMeta" :key="f.key">
              <input
                type="number"
                :min="f.key==='grace'?0:1" max="1440"
                step="1"
                inputmode="numeric"
                class="pe-input"
                :class="{ 'pe-input-bad': !isFieldValid(p.key, f.key) }"
                :data-profile="p.key"
                :data-field="f.key"
                :aria-label="p.label + ' ' + f.label + '（分钟）'"
                :disabled="inputsDisabled"
                v-model.number="draft[p.key][f.key]"
                @input="onDraftEdit"
              >
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="!isValid" class="pe-invalid">请填写整数分钟。无进展时限至少为 1，与宽限之和不得超过总上限（最多 1440 分钟）。</div>
    <div class="pe-actions">
      <button type="button" class="pe-btn" :disabled="inputsDisabled" @click="restoreDefaults">恢复默认</button>
      <button type="button" class="pe-btn pe-btn-primary" :disabled="!canSave" @click="saveDraft">{{ saving ? '保存中…' : '保存并生效' }}</button>
    </div>
    <div class="pe-history">
      <button type="button" class="pe-history-toggle" :aria-expanded="String(historyOpen)" @click="historyOpen = !historyOpen">
        <span class="pe-caret" :class="{ 'pe-caret-open': historyOpen }">▸</span>
        <span>变更历史（{{ historyList.length }}）</span>
      </button>
      <div v-if="historyOpen" class="pe-history-body">
        <div v-if="!historyList.length" class="pe-history-empty">暂无历史记录</div>
        <ul v-else class="pe-history-list">
          <li v-for="item in historyList" :key="item.version" class="pe-history-item">
            <div class="pe-history-info">
              <div class="pe-history-top">
                <span class="pe-ver">v{{ item.version }}</span>
                <span v-if="item.version === currentVersion" class="pe-badge pe-badge-cur">当前</span>
                <span v-if="item.source" class="pe-source">{{ formatSource(item.source) }}</span>
                <span v-if="item.at" class="pe-time">{{ formatTime(item.at) }}</span>
              </div>
              <div v-if="item.profiles" class="pe-summary">{{ formatSummary(item.profiles) }}</div>
            </div>
            <div v-if="item.version !== currentVersion" class="pe-history-ops">
              <template v-if="confirmVersion === item.version">
                <span class="pe-confirm-tip">确认回滚到 v{{ item.version }}？</span>
                <button type="button" class="pe-btn pe-btn-sm pe-btn-primary" :disabled="inputsDisabled || isDirty" @click="confirmRollback(item.version)">确认回滚</button>
                <button type="button" class="pe-btn pe-btn-sm" :disabled="saving" @click="cancelRollback">取消</button>
              </template>
              <button v-else type="button" class="pe-btn pe-btn-sm" :disabled="inputsDisabled || isDirty" @click="requestRollback(item.version)">回滚</button>
            </div>
          </li>
        </ul>
      </div>
    </div>
  </template>
</div>`
})
