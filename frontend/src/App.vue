<script setup lang="ts">
import {computed, ref, onUnmounted, onMounted, nextTick} from 'vue'
import {Wind, Database, CircleHelp, Search, RotateCcw, LoaderCircle, ChevronLeft, ChevronRight,
        ListFilter, TriangleAlert, ArrowRight, History, X, CircleAlert, ChevronDown, Gauge} from 'lucide-vue-next'
import {request, friendly, labels, type Row, type Detail, type Health, type Page} from './api'
import ChatPanel from './ChatPanel.vue'
import Evidence from './Evidence.vue'
import FarmScene from './FarmScene.vue'

const health = ref<Health>()
const fatal = ref('')
const page = ref(1)
const pageSize = 7
const rows = ref<Row[]>([])
const total = ref(0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const selected = ref<number>()
const asset = ref(''), fusion = ref(''), conflict = ref(''), id = ref('')
const event = ref<Detail>()
const info = ref<HTMLDialogElement>()
const focusArea = ref<HTMLElement>()
const loading = ref(false), reading = ref(false)
const listError = ref(''), detailError = ref('')
const example = computed(() => health.value?.source === 'example')
const totals = computed(() => {
  const s = health.value!.summary
  return [
    {title:'全部事件', count:s.total, f:'', c:''},
    {title:'待复核', count:s.review_required, f:'review_required', c:''},
    {title:'模型冲突', count:s.conflicts, f:'', c:'true'},
    {title:'待复核且无冲突', count:s.review_without_conflict, f:'review_required', c:'false'}
  ]
})
let healthCtrl: AbortController, listCtrl: AbortController, detailCtrl: AbortController
let timer: ReturnType<typeof setTimeout>

// 每次切换清空旧详情与对话；即使请求已到达服务端，也只接收本次选择的结果。
function clearDetail() {
  detailCtrl?.abort()
  event.value = undefined
  selected.value = undefined
  detailError.value = ''
  reading.value = false
}
async function selectRow(row: Row, scroll = false) {
  if (selected.value === row.event_id && !detailError.value) return
  clearDetail()
  selected.value = row.event_id
  const ctrl = detailCtrl = new AbortController()
  reading.value = true
  try {
    const data = await request<Detail>('/api/events/' + row.event_id, ctrl.signal)
    if (ctrl.signal.aborted) return
    if (data.source !== health.value?.source || data.event_id !== row.event_id ||
        data.farm_id !== row.farm_id || data.asset_id !== row.asset_id ||
        data.fusion_status !== row.fusion_status || data.model_conflict !== row.model_conflict) {
      throw new Error('事件归档发生变化，请刷新清单。')
    }
    event.value = data
    await nextTick()
    if (scroll && window.innerWidth < 860 && !ctrl.signal.aborted) focusArea.value?.scrollIntoView()
  } catch(e) { if (!ctrl.signal.aborted) detailError.value = friendly(e) }
  finally { if (!ctrl.signal.aborted) reading.value = false }
}
async function getRows(next = 1) {
  clearTimeout(timer)
  listCtrl?.abort()
  const ctrl = listCtrl = new AbortController()
  clearDetail()
  loading.value = true
  listError.value = ''
  page.value = next
  rows.value = []
  total.value = 0
  const params = new URLSearchParams({page:String(page.value), page_size:String(pageSize)})
  if (id.value) params.set('event_id', id.value)
  if (asset.value) params.set('asset_id', asset.value)
  if (fusion.value) params.set('fusion_status', fusion.value)
  if (conflict.value) params.set('model_conflict', conflict.value)
  try {
    const data = await request<Page>('/api/events?' + params, ctrl.signal)
    if (ctrl.signal.aborted) return
    if (data.source !== health.value?.source) throw new Error('数据来源已变更，请刷新页面。')
    rows.value = data.items
    total.value = data.total
    if (data.items.length) void selectRow(data.items[0])
  } catch(e) { if (!ctrl.signal.aborted) listError.value = friendly(e) }
  finally { if (!ctrl.signal.aborted) loading.value = false }
}
function search() {
  clearTimeout(timer)
  listCtrl?.abort()
  clearDetail()
  rows.value = []
  loading.value = true
  timer = setTimeout(() => getRows(), 250)
}
function preset(f = '', c = '') {
  fusion.value = f
  conflict.value = c
  asset.value = id.value = ''
  void getRows()
}
async function boot() {
  healthCtrl?.abort()
  const ctrl = healthCtrl = new AbortController()
  fatal.value = ''
  try {
    const data = await request<Health>('/api/health',ctrl.signal)
    if (ctrl.signal.aborted) return
    health.value = data
    await getRows()
  } catch(e) { if (!ctrl.signal.aborted) fatal.value = friendly(e) }
}
onMounted(boot)
onUnmounted(() => { clearTimeout(timer); healthCtrl?.abort(); listCtrl?.abort(); detailCtrl?.abort() })
</script>

<template>
  <header>
    <div class="wrap header">
      <div class="brand"><span><Wind/></span><h1>风机历史事件复核工作台</h1></div>
      <div class="header-tools">
        <span v-if="health" class="data-mode" :class="{sample:example}"><i/>{{example ? '合成示例' : '真实历史归档'}}</span>
        <span v-if="health" class="model-mode">{{example ? '示例规则' : 'Mock 推理'}}</span>
        <button class="icon" aria-label="使用说明" @click="info?.showModal()"><CircleHelp/></button>
      </div>
    </div>
  </header>
  <main class="wrap">
    <div v-if="fatal" class="panel empty" role="alert"><Database/><h2>无法载入历史归档</h2>{{fatal}}<button class="retry" @click="boot">重新检查</button></div>
    <div v-else-if="!health" class="panel empty"><LoaderCircle class="spin"/>正在读取本地历史归档…</div>
    <template v-else>
      <div v-if="example" class="banner" role="status"><TriangleAlert/>合成示例模式 · 数据均为虚构，问答仅用示例规则，未调用真实归档和 Agent</div>
      <section class="overview" aria-label="风场概览">
        <div class="farm">
          <FarmScene/>
          <h2>{{health.farms.join('、')}} 风场</h2>
          <span><History/>历史回放 <i/> {{health.summary.asset_count}} 台机组</span>
        </div>
        <button v-for="(item,k) in totals" :key="item.title" @click="preset(item.f,item.c)"
          :class="{picked:!asset && !id && fusion===item.f && conflict===item.c}" class="total">
          <span>{{item.title}}<ArrowRight/></span><b>{{item.count}}</b>
        </button>
      </section>

      <section class="filters" aria-label="筛选事件">
        <label class="search"><Search/><input type="search" inputmode="numeric" maxlength="18" aria-label="事件编号" placeholder="输入事件编号" v-model.trim="id" @input="search" @keydown.enter="getRows()"></label>
        <label v-for="field in ['asset','fusion','conflict']" :key="field">
          <select v-if="field==='asset'" v-model="asset" aria-label="机组" @change="getRows()">
            <option value="">全部机组</option>
            <option v-for="a in health.assets" :key="a" :value="a">{{a}} 号机组</option>
          </select>
          <select v-else-if="field==='fusion'" v-model="fusion" aria-label="Fusion 原状态" @change="getRows()">
            <option value="">全部融合状态</option>
            <option v-for="(title,key) in labels" :key="key" :value="key">{{title}}</option>
          </select>
          <select v-else v-model="conflict" aria-label="模型冲突" @change="getRows()">
            <option value="">全部冲突情况</option><option value="true">有模型冲突</option><option value="false">无模型冲突</option>
          </select>
          <ChevronDown/>
        </label>
        <button class="reset" @click="preset()"><RotateCcw/>重置</button>
      </section>

      <div class="workspace">
        <aside class="panel">
          <div class="section-head"><h2><ListFilter/>事件清单</h2><span class="muted">{{loading?'筛选中':'共 '+total+' 条'}}</span></div>
          <div v-if="loading" class="empty"><LoaderCircle class="spin"/>正在读取事件…</div>
          <div v-else-if="listError" class="empty" role="alert"><CircleAlert/>{{listError}}<button class="retry" @click="getRows()">重试</button></div>
          <div v-else-if="!rows.length" class="empty"><Search/>未找到匹配事件<button class="retry" @click="preset()">清除筛选</button></div>
          <template v-else>
            <div class="tab-head cols"><span>事件编号</span><span>机组</span><span>融合原判</span><span>冲突</span></div>
            <button v-for="row in rows" :key="row.event_id" class="event-row cols" :class="{selected:selected===row.event_id}"
              :aria-pressed="selected===row.event_id" @click="selectRow(row,true)">
              <b>#{{row.event_id}}</b><span>{{row.asset_id}} 号</span><span :class="['badge', row.fusion_status]">{{labels[row.fusion_status]}}</span>
              <span :class="{conflict:row.model_conflict}" :aria-label="row.model_conflict?'有模型冲突':'无冲突'"><TriangleAlert v-if="row.model_conflict"/><span v-else>—</span></span>
            </button>
            <nav class="pager" aria-label="事件分页">
              <button :disabled="page<=1" aria-label="上一页" @click="getRows(page-1)"><ChevronLeft/></button>
              <span>{{page}} / {{pages}}</span>
              <button :disabled="page>=pages" aria-label="下一页" @click="getRows(page+1)"><ChevronRight/></button>
            </nav>
          </template>
        </aside>
        <div class="right" ref="focusArea">
          <template v-if="event">
            <Evidence :key="'e'+event.event_id" :event="event"/>
            <ChatPanel :key="'c'+event.event_id" :event="event"/>
          </template>
          <div v-else-if="detailError" class="panel empty" role="alert"><CircleAlert/>{{detailError}}<button class="retry" @click="getRows(page)">重新载入</button></div>
          <div v-else class="panel empty"><template v-if="reading || loading"><LoaderCircle class="spin"/>正在核对检测证据…</template><template v-else><Gauge/>选择事件查看检测证据</template></div>
        </div>
      </div>
      <footer>仅供历史复核 · {{example?'独立示例数据':'LangGraph · llm_agent / mock / structured / bm25'}} · 本地只读</footer>
    </template>
  </main>
  <dialog ref="info" aria-label="使用说明" @click.self="info?.close()">
    <div class="drawer">
      <div class="section-head"><h2>复核工作台使用说明</h2><button class="icon" aria-label="关闭" @click="info?.close()"><X/></button></div>
      <h3>如何找到事件</h3><p>输入事件编号，或按机组、融合原判和模型冲突组合筛选。顶部各项为全风场统计，点击可独立筛选，类别有重叠。</p>
      <h3>三种判断分开看</h3><p>待复核来自原始 Fusion。模型冲突取决于归档中的证据关系。本轮人工复核仅指 Agent 对当次问题的建议，不会更改原判。</p>
      <h3>数据和推理</h3><p v-if="example">合成示例独立运行，不读取真实证据。</p><p v-else>工作台读取本机的历史检测结果。Mock 模拟工具选择，检索与证据核验均在本机执行。问答只展示通过结构化校验的报告。切换事件后清除当前问答。</p>
      <p>历史回放不代表实时预测。采样间断不能证明停机，未检出预警不能证明正常。</p>
    </div>
  </dialog>
</template>
