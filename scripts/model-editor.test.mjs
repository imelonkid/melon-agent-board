import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'

const source=readFileSync(new URL('../ui/model-editor.js',import.meta.url),'utf8')

function options(){
  let captured=null
  const sandbox={app:{component(name,def){captured=def}}}
  vm.createContext(sandbox)
  vm.runInContext(source,sandbox,{filename:'model-editor.js'})
  return captured
}

function policy(){
  return {
    version:1,
    routes:{plan:'codex/current',code:'claude/current'},
    labels:{plan:'规划',code:'编码'},
    options:{plan:['codex/current','codex/gpt-5'],code:['claude/current','agy/gemini']},
    catalog:{codex:['current'],agy:['gemini'],claude:['qwen3.8-flash'],errors:{}},
    history:[]
  }
}

function mount({reset=true}={}){
  const def=options()
  const state=def.data()
  const instance={...state,policy:policy(),live:true}
  for(const [k,fn] of Object.entries(def.methods)) instance[k]=fn.bind(instance)
  for(const [k,fn] of Object.entries(def.computed)) Object.defineProperty(instance,k,{get:fn.bind(instance),configurable:true})
  if(reset) instance.reset()
  return {def,instance}
}

test('base 为 null 时计数为 0',()=>{
  const {instance}=mount({reset:false})
  assert.equal(instance.base,null)
  assert.equal(instance.dirtyCount,0)
  assert.ok(!instance.dirty)
})

test('初始无修改',()=>{
  const {def,instance}=mount()
  assert.equal(instance.dirtyCount,0)
  assert.ok(!instance.dirty)
  assert.ok(def.template.includes('已修改 {{dirtyCount}} 项'))
  assert.ok(!def.template.includes('草稿未保存'))
})

test('修改两项计数为 2',()=>{
  const {instance}=mount()
  instance.draft.plan='codex/gpt-5'
  instance.draft.code='agy/gemini'
  assert.equal(instance.dirtyCount,2)
  assert.ok(instance.dirty)
})

test('改回原值不计数',()=>{
  const {instance}=mount()
  instance.draft.plan='codex/gpt-5'
  instance.draft.code='agy/gemini'
  instance.draft.plan='codex/current'
  assert.equal(instance.dirtyCount,1)
  instance.draft.code='claude/current'
  assert.equal(instance.dirtyCount,0)
  assert.ok(!instance.dirty)
})

test('重置后回到 base',()=>{
  const {instance}=mount()
  instance.draft.plan='codex/gpt-5'
  instance.draft.code='agy/gemini'
  instance.reset()
  assert.equal(instance.dirtyCount,0)
  assert.ok(!instance.dirty)
  assert.equal(instance.draft.plan,instance.base.routes.plan)
  assert.equal(instance.draft.code,instance.base.routes.code)
  assert.equal(instance.proposal,null)
  assert.equal(instance.message,'')
})
