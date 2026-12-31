<script setup lang="ts">
import {computed,ref,onMounted,onUnmounted} from 'vue'
const props=defineProps<{lines:{values:(number|null)[],id:string,color:string}[],selected?:string,normalized?:boolean,follow?:boolean,brush?:number,offset?:number}>()
const emit=defineEmits<{pick:[number]}>()
const svg=ref<SVGSVGElement>()
const width=ref(700),height=computed(()=>props.brush?78:props.follow?177:202)
const resize=new ResizeObserver(e=>width.value=Math.max(200,e[0].contentRect.width))
onMounted(()=>resize.observe(svg.value!))
onUnmounted(()=>resize.disconnect())
const coords=computed(()=>props.lines.map(row=>{
  const v=row.values.filter((a):a is number=>a!==null)
  const mean=v.reduce((s,x)=>s+x,0)/v.length
  const sd=Math.sqrt(v.reduce((s,x)=>s+(x-mean)**2,0)/v.length)
  return {...row,v:row.values.map(x=>x===null?null:props.normalized?(sd>1e-10?(x-mean)/sd:0):x)}
}))
const lo=computed(()=>Math.min(...coords.value.flatMap(a=>a.v.filter((v):v is number=>v!=null)),0))
const hi=computed(()=>Math.max(...coords.value.flatMap(a=>a.v.filter((v):v is number=>v!=null)),lo.value+.001))
const steps=computed(()=>props.lines[0]?.values.length||1)
const x=(i:number)=>52+(width.value-78)*i/Math.max(steps.value-1,1)
const y=(v:number)=>10+(height.value-40)*(hi.value-v)/(hi.value-lo.value)
const d=(v:(number|null)[])=>v.map((p,i)=>p==null?'':(v[i-1]==null?'M':'L')+x(i)+' '+y(p)).join(' ')
function pick(e:PointerEvent){
 if(!props.brush||!svg.value)return
 const i=Math.round((e.clientX-svg.value.getBoundingClientRect().left-52)/(width.value-78)*(steps.value-1))
 emit('pick',Math.max(0,Math.min(steps.value-props.brush,i-Math.floor(props.brush/2))))
}
function down(e:PointerEvent){
 if(props.brush){svg.value!.setPointerCapture(e.pointerId);pick(e)}
}
</script>
<template>
<svg ref="svg" :class="{brush}" class="plot" :style="{height:height+'px'}" :aria-label="brush?'拖动圈选时间范围':'对齐曲线'" @pointerdown="down" @pointermove="e=>e.buttons&&pick(e)">
  <g v-for="k in (brush?[0,1]:[0,.25,.5,.75,1])">
    <line x1="52" :x2="width-26" :y1="y(lo+(hi-lo)*k)" :y2="y(lo+(hi-lo)*k)" stroke="#dfe8ee"/>
    <text x="45" :y="y(lo+(hi-lo)*k)+4" text-anchor="end">{{(lo+(hi-lo)*k).toFixed(2)}}</text>
  </g>
  <rect v-if="brush" :x="x(offset||0)" y="4" :width="x(brush-1)-52" :height="height-28" rx="3" stroke="#009380" fill="#00a18b24"/>
  <g v-for="line in [...coords].sort((a,b)=>Number(a.id===selected)-Number(b.id===selected))" :key="line.id"
    :opacity="!selected||line.id===selected||line.id==='Q'?1:.32">
    <path fill="none" :d="d(line.v)" :stroke="line.color" :stroke-width="brush?1.35:line.id==='Q'||line.id===selected?2.4:1.65" stroke-linejoin="round" />
    <template v-if="!brush"><template v-for="(v,i) in line.v"><circle v-if="v!=null" :cx="x(i)" :cy="y(v)" :r="follow?3:1.3" :fill="line.color"><title>{{line.id}} · 第 {{i+1}} 格 · {{v.toFixed(6)}}</title></circle></template></template>
  </g>
  <text v-for="i in (follow?[0,1,2,3,4,5]:[0,Math.floor((steps-1)/2),steps-1])" text-anchor="middle" :x="x(i)" :y="height-8">
    {{follow?'+'+10*(i+1)+'分':i===steps-1?'截止':i===0?'起点':'中点'}}
  </text>
</svg>
</template>
<style scoped>
.plot{display:block;width:100%;font-size:11px;fill:#576e83;font-variant-numeric:tabular-nums}
.brush{cursor:ew-resize;touch-action:none;user-select:none}
</style>
