<script setup lang="ts">
import {computed} from 'vue'
import {Wrench,ChevronDown} from 'lucide-vue-next'
import {short,type Action,type Budget} from './data'
const props=defineProps<{rows:Action[];remaining?:Budget;stop?:string;connection?:string;pending?:boolean;forecast?:boolean}>()
const budget=computed(()=>props.remaining??props.rows.at(-1)?.remaining)
const states:Record<string,string>={queued:'等待执行',running:'执行中',completed:'执行成功',
  cached:'缓存复用',skipped:'重复跳过',failed:'执行失败',timeout:'执行超时',cancelled:'已取消',
  loop:'循环终止',budget:'预算耗尽',circuit_open:'熔断保护',insufficient:'证据不足',interrupted:'服务中断'}
const reasons:Record<string,string>={invalid_arguments:'参数错误',invalid_output:'输出校验失败',
  unsupported_state:'状态编码未经核实',scope_mismatch:'超出选区',source_changed:'数据版本已变化',
  tool_not_allowed:'无调用权限',unknown_tool:'未注册工具',file_not_found:'归档缺失',temporary_network:'网络不可用',
  missing_data:'可用样本不足',tool_timeout:'工具超时',cancelled:'已取消',interrupted:'服务重启，已中止',
  time_budget:'总时间用尽',step_budget:'步骤用尽',tool_budget:'调用次数用尽',supplement_budget:'补检额度用尽',
  repeat:'重复调用无增量',periodic:'工具循环',no_progress:'连续无进展',consecutive_errors:'连续失败',
  circuit_open:'熔断冷却中',tool_exception:'执行异常'}
const reason=(code?:string)=>code?(reasons[code]||code):''
</script>

<template>
  <details class="tool-detail" :open="pending">
    <summary><Wrench/>Agent 执行详情 <span>{{connection||rows.length+' 次调用'}}</span><ChevronDown/></summary>
    <div v-if="budget" class="allowance">
      <b>剩余预算</b> 工具 {{budget.tools}} · 补检 {{budget.supplements}} · 重试 {{budget.retries}}<br>
      {{budget.steps}} 步 · {{budget.seconds.toFixed(1)}} 秒 · {{forecast?'未调用大模型':'未调用模型'}}
    </div>
    <ol>
      <li v-for="(a,i) in rows" :key="a.tool_call_id">
        <div><Wrench/>{{i+1}}. {{a.action}} <strong :class="{caution:a.error_type}">{{states[a.status]||a.status}}</strong></div>
        <code>{{a.tool}}</code>
        <p v-if="a.evidence_ids?.length">证据 {{a.evidence_ids.join(' · ')}}</p>
        <p v-if="a.window">{{a.window.signal==='wind'?'风速':'功率'}} · {{short(a.window.start)}} – {{short(a.window.end)}}</p>
        <p>{{a.latency_ms==null?'计时中':a.latency_ms.toFixed(1)+' ms'}} · {{a.cache_hit?'缓存命中':'未命中'}} · 重试 {{a.retries}} 次</p>
        <p v-if="a.new_evidence!=null">新增 {{a.new_evidence}} 条有效证据<span v-if="a.samples"> · {{a.samples}} 个样本</span></p>
        <p class="caution" v-if="a.error_type||a.stop_reason||a.limitation">{{reason(a.stop_reason||a.error_type||a.limitation)}}</p>
      </li>
    </ol>
    <p v-if="stop" class="caution">停止原因 · {{reason(stop)}}</p>
  </details>
</template>

<style scoped>
:global(.assistant .messages:has(.tool-detail[open])){max-height:830px}
.tool-detail{color:#425b71;font-size:12px;margin:10px 0;line-height:1.65;border:1px solid #dbe6ec;border-radius:9px;overflow:hidden}
summary,li>div{display:flex;align-items:center;gap:6px;color:#193951;font-weight:600}
summary{cursor:pointer;padding:9px 10px;background:#f5f9fb}
svg{width:14px;height:14px;color:#137a70}
summary span,strong{margin-left:auto;color:var(--teal);font-weight:500}
details[open] summary svg:last-child{transform:rotate(180deg)}
.allowance{padding:8px 11px;background:#edf8f5;color:#225d54;font-variant-numeric:tabular-nums}
.allowance b{margin-right:4px}
ol{margin:0;padding:0 11px;list-style:none}
li{padding:9px 0}
li+li{border-top:1px solid #e6ecf1}
code{color:#537189;overflow-wrap:anywhere}
.caution{color:#9d5d12;margin:0}
details>p{padding:6px 10px}
</style>
