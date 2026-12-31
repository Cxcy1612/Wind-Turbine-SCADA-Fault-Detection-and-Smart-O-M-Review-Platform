<script setup lang="ts">
import {ref,computed} from 'vue'
import M5Plot from './M5Plot.vue'
type V=number|null
interface Metric{n:number;total:number;known:number;success:number;unavailable:number;coverage:V;mae:V;rmse:V;p95:V;improvement:V;interval_coverage:V;width:V;us:V}
interface Test{metrics:Record<string,Metric>;blocks:number;preview:{start:string;actual:V[];estimate:V[];mask:number[]};histogram:{edges:number[];n:number[]}}
interface Trial{experiments:Record<string,Test>;target:string;unit:string;counts:{missing:number;empty:number};features:string[];fields:Record<string,{field:string}>;evidence_id:string;model_version:string;scope:{plan:{train_cutoff:string;calibration_cutoff:string;evaluation_start:string}};gaps:{start:string;end:string;missing:number}[]}
const props=defineProps<{file:unknown}>()
const file=computed(()=>props.file as Trial)
const modes:Record<string,string>={scatter:'随机散点',hour:'连续 1 小时',day:'连续 24 小时',channel:'整段通道'}
const methods:Record<string,string>={median:'训练中位数',hold:'前值保持',pair:'功率 + 风速',multi:'多变量 Ridge'}
const current=ref('day'),test=computed(()=>file.value.experiments[current.value])
const view=computed(()=>test.value.preview),hist=computed(()=>test.value.histogram)
const data=computed(()=>[{label:'实测',color:'#125589',y:view.value.actual},{label:'多变量估计',color:'#d25c13',y:view.value.estimate,dash:true}])
const fmt=(x:V,k=1)=>x==null?'—':(x*k).toFixed(k===1?3:1)
</script>
<template>
<section :id="file.evidence_id" class="sheet">
<div class="m4row"><h2>{{file.target}} · {{file.unit}}</h2><strong>测试起点 {{file.scope.plan.evaluation_start.replace('T',' ')}}</strong></div>
<div class="m5row"><button v-for="(txt,k) in modes" :class="{go:k===current}" @click="current=String(k)">{{txt}}</button></div>
<div class="m5grid" v-if="view.start">
<div>
<p>展示窗从 {{view.start.replace('T',' ')}} 起，绿色为遮挡格</p>
<M5Plot :tracks="data" :ticks="view.actual.map((_,i)=>String(i*10))" :shade="view.actual.map((_,i)=>view.mask.includes(i))" unit="相对分钟"/>
</div>
<div class="m5side">
<b>绝对误差分布 · {{test.metrics.multi.n}} 个共同格</b>
<div class="hist"><div v-for="(n,i) in hist.n" :title="fmt(hist.edges[i])+' – '+fmt(hist.edges[i+1])+' · '+n" :style="{height:(100*n/Math.max(...hist.n,1))+'%'}"><span>{{n||''}}</span></div></div>
<div class="m4row">{{fmt(hist.edges[0])}}<span>{{fmt(hist.edges[10])}}</span></div>
<p>MAE {{fmt(test.metrics.multi.mae)}}　P95 {{fmt(test.metrics.multi.p95)}}</p>
</div>
</div>
<p v-else class="warning">没有足够连续且完整的片段，无法评分。</p>
<p>全文件原始目标缺失 {{file.counts.missing}} 格，其中全输入缺失 {{file.counts.empty}} 格，无法估计。缺测不能证明停机。</p>
<details v-if="file.gaps.length"><summary>查看真实断采区间</summary><p v-for="g in file.gaps">{{g.start}} 至 {{g.end}} · {{g.missing}} 格 · 无法评分</p></details>
</section>
<section class="sheet">
<h2>四种遮挡实验 · 同一模式按共同格评分</h2>
<p>区间来自校准段 90% 绝对残差分位数。改善相对训练中位数，耗时为批内每格均摊。— 表示不可用。</p>
<div class="m5table" style="max-height:none"><table>
<thead><tr><th v-for="t in ['遮挡','方法','共同格','成功 / 请求','不可估','覆盖 %','MAE','RMSE','P95','改善 %','区间覆盖 %','区间宽度','μs / 格']">{{t}}</th></tr></thead>
<tbody><template v-for="(name,k) in modes">
<tr v-for="(v,m) in file.experiments[k].metrics" :class="{good:m==='multi'}"><td>{{name}}</td><td>{{methods[m]}}</td><td>{{v.n}}</td><td>{{v.success}} / {{v.total}}</td><td>{{v.unavailable}}</td><td>{{fmt(v.coverage,100)}}</td><td>{{fmt(v.mae)}}</td><td>{{fmt(v.rmse)}}</td><td>{{fmt(v.p95)}}</td><td>{{fmt(v.improvement,100)}}</td><td>{{fmt(v.interval_coverage,100)}}</td><td>{{fmt(v.width)}}</td><td>{{fmt(v.us)}}</td></tr>
</template></tbody></table></div>
<p>训练截止 {{file.scope.plan.train_cutoff}} · 校准截止 {{file.scope.plan.calibration_cutoff}} · 模型 {{file.model_version.slice(0,12)}}</p>
<small>输入　{{file.features.map(k=>file.fields[k].field).join(' · ')}}</small>
</section>
</template>
<style scoped>
.hist{display:flex;gap:5px;height:124px;border-bottom:1px solid #8198ab;align-items:end;margin-top:28px}
.hist div{background:#167d77;flex:1;text-align:center;position:relative}
.hist span{position:absolute;top:-18px;left:50%;transform:translateX(-50%);font-size:11px}
</style>
