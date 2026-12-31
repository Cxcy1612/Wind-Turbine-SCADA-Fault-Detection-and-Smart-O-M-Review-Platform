<script setup lang="ts">
import {ref, computed, onUnmounted, nextTick} from 'vue'
import {MessagesSquare, ArrowUp, LoaderCircle, BadgeCheck, RefreshCcw} from 'lucide-vue-next'
import {friendly, request, type Detail, type Reply} from './api'

const props = defineProps<{event: Detail}>()
const question = ref('')
const session = crypto.randomUUID()
const transcript = ref<{question:string, reply:Reply}[]>([])
const report = ref<HTMLElement>()
const latest = computed(() => transcript.value.at(-1)?.reply)
const busy = ref(false)
const error = ref('')
const ctrl = new AbortController()
const prompts = computed(() => [
  props.event.model_conflict ? '为什么需要人工复核？' : '对比三路检测结果',
  props.event.gaps?.some(g => g.inside_interval) ? '数据间断能证明停机吗？' : '查看提前预警',
  '重构误差能确认设备故障吗？'
])
// 父组件按事件重建本组件。请求中途离开时，旧回答不可能写回另一个事件。
onUnmounted(() => ctrl.abort())
async function ask(text: string) {
  const q = text.trim()
  if (!q || busy.value) return
  busy.value = true
  error.value = ''
  question.value = q
  const e = props.event
  try {
    const reply = await request<Reply>('/api/chat', ctrl.signal,
      {event_id: e.event_id, query:q, session_id:session})
    if (ctrl.signal.aborted) return
    if (reply.event_id !== e.event_id || reply.asset_id !== e.asset_id || reply.farm_id !== e.farm_id ||
        reply.source !== e.source || (e.source === 'archive' && !reply.validation_passed)) {
      throw new Error('本轮报告与当前事件不一致，请刷新页面。')
    }
    transcript.value.push({question:q,reply})
    question.value = ''
    await nextTick()
    report.value?.lastElementChild?.scrollIntoView({block:'nearest'})
    if (report.value) report.value.scrollTop = (report.value.lastElementChild as HTMLElement).offsetTop
  } catch (e) { if (!ctrl.signal.aborted) error.value = friendly(e) }
  finally { busy.value = false }
}
</script>

<template>
  <section class="panel chat">
    <div class="section-head">
      <h2><MessagesSquare/>事件问答</h2>
      <span class="agent-state" data-testid="agent-state">本轮 Agent 建议
        <strong>{{busy?'核对中':error?'未取得结果':event.source==='example'?'未调用 Agent':!latest?'未提问':latest.requires_human_review?'需要人工复核':'本轮未要求复核'}}</strong>
      </span>
    </div>
    <div v-if="transcript.length" ref="report" class="transcript" aria-live="polite">
      <article v-for="(turn, idx) in transcript" :key="idx">
        <b>{{turn.question}}</b>
        <div class="validated"><BadgeCheck v-if="turn.reply.validation_passed"/>
          {{turn.reply.validation_passed?'Mock · 结构化报告已校验':'合成示例 · 本地规则'}}
          <span v-if="turn.reply.evidence_status==='insufficient_evidence'">依据不足</span>
          <span v-else-if="turn.reply.evidence_status==='conflicting_evidence'">证据冲突</span>
        </div>
        <div class="answer">{{turn.reply.answer}}</div>
        <div class="citations">
          <span v-for="(source,key) in turn.reply.citations" :key="key">{{key}} · {{source}}</span>
        </div>
      </article>
    </div>
    <div v-if="error" role="alert" class="chat-error">{{error}}<button @click="ask(question)"><RefreshCcw/>重试</button></div>
    <div class="prompts"><button v-for="q in prompts" :key="q" :disabled="busy" @click="ask(q)">{{q}}</button></div>
    <form class="composer" @submit.prevent="ask(question)">
      <input aria-label="事件问题" v-model="question" maxlength="1800" :disabled="busy"
        :placeholder="busy ? '正在核对事件证据…' : '围绕事件 ' + event.event_id + ' 追问检测依据…'"/>
      <button type="submit" aria-label="发送问题" :disabled="!question.trim() || busy">
        <LoaderCircle v-if="busy" class="spin"/><ArrowUp v-else/>
      </button>
    </form>
  </section>
</template>
