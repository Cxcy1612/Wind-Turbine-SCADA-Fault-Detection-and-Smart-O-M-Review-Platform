<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {type HistoryWindow,type Frozen,type Reveal,fmt} from './forecast'
import {toTime,short} from './data'
const props=defineProps<{history:HistoryWindow;prediction?:Frozen;reveal?:Reveal}>()
const box=ref<HTMLElement>(),width=ref(850),cursor=ref(-1)
let observer:ResizeObserver
onMounted(()=>{
  observer=new ResizeObserver(entries=>{width.value=Math.max(270,entries[0].contentRect.width)})
  observer.observe(box.value!)
})
onUnmounted(()=>observer.disconnect())
const cut=computed(()=>Math.round(width.value*(width.value<480?.56:.69)))
const extent=computed(()=>{
  const vals=[...props.history.values,...(props.prediction?.points.flatMap(p=>[p.baseline,p.ridge])??[]),
    ...(props.reveal?.scores.map(p=>p.actual)??[])].filter((v):v is number=>v!=null)
  if(!vals.length)return [0,1]
  const lo=Math.min(...vals),hi=Math.max(...vals),pad=Math.max(.005,(hi-lo)*.12)
  return [lo-pad,hi+pad]
})
const y=(n:number)=>222-(n-extent.value[0])/(extent.value[1]-extent.value[0])*186
const x=(i:number)=>cut.value-(props.history.values.length-1-i)*(cut.value-48)/143
const future=(i:number)=>cut.value+(width.value-cut.value-5)*(i+.72)/3.25
const path=computed(()=>props.history.values.map((v,i,a)=>v==null?'':((!i||a[i-1]==null)?'M':'L')+x(i)+' '+y(v)).join(' '))
const hover=computed(()=>props.history.values[cursor.value])
function move(e:PointerEvent){
  const pos=e.clientX-box.value!.getBoundingClientRect().left
  cursor.value=pos<47||pos>cut.value+1?-1:Math.round((pos-cut.value)*143/(cut.value-48))+props.history.values.length-1
}
</script>
<template>
<div ref="box" class="m3chart" @pointermove="move" @pointerleave="cursor=-1">
<svg :viewBox="'0 0 '+width+' 258'" aria-label="历史功率与三个独立预测点" role="img">
  <rect :x="cut" y="28" :width="width-cut" height="202" rx="4" fill="#f1f5fa"/>
  <g v-for="i in [0,1,2,3,4]" :key="i">
    <path :d="'M46 '+(222-i*46.5)+'H'+width" stroke="#e1e9ee" stroke-width="1"/>
    <text x="40" :y="226-i*46.5" text-anchor="end">{{(extent[0]+(extent[1]-extent[0])*i/4).toFixed(2)}}</text>
  </g>
  <text x="48" y="15">历史功率</text><text :x="cut-6" y="15" text-anchor="end" style="fill:#07796f">截止 T</text>
  <text :x="(cut+width)/2" y="15" text-anchor="middle">{{reveal?'实测与预测':prediction?'冻结预测':'待预测'}}</text>
  <path :d="path" stroke="#087d79" stroke-width="1.95" fill="none" stroke-linejoin="round"/>
  <circle v-for="(v,i) in history.values" :key="i" :cx="x(i)" :cy="v==null?0:y(v)" :r="v==null?0:i===history.values.length-1?4:(!history.values[i-1]||!history.values[i+1])?1.9:0" fill="#087d79"/>
  <path :d="'M'+cut+' 24V230'" stroke="#0b736c" stroke-dasharray="5 4" stroke-width="1.5"/>
  <g v-for="n in width<460?[108,54,0]:[132,108,72,36,0]" :key="n">
    <text :x="cut-n*(cut-48)/143" y="248" text-anchor="middle">{{n?'−'+n/6+'h':'T'}}</text>
  </g>
  <g v-for="(min,i) in [10,30,60]" :key="min" :transform="'translate('+future(i)+',0)'">
    <text y="248" text-anchor="middle">+{{min}}m</text>
    <path d="M0 28V230" stroke="#cad7e3" stroke-width="1" stroke-dasharray="3 4"/>
    <template v-if="prediction">
      <rect x="-10" :y="y(prediction.points[i].baseline)-4" width="8" height="8" fill="#fff" stroke="#be720e" stroke-width="2"><title>持久性 {{fmt(prediction.points[i].baseline)}}</title></rect>
      <path v-if="prediction.points[i].ridge!=null" :transform="'translate(6,'+y(prediction.points[i].ridge!)+')'" d="M0 -6L6 0L0 6L-6 0Z" fill="#5b54bd"><title>Ridge {{fmt(prediction.points[i].ridge)}}</title></path>
      <circle v-if="reveal && reveal.scores[i].actual!=null" :cy="y(reveal.scores[i].actual!)" r="5" fill="#10364d" stroke="#fff" stroke-width="1.5"><title>实测 {{fmt(reveal.scores[i].actual)}}</title></circle>
    </template>
  </g>
  <path v-if="cursor>=0" :d="'M'+x(cursor)+' 26V230'" stroke="#98b8bd" stroke-width="1"/>
</svg>
<div class="m3tip" v-if="cursor>=0" :style="{left:Math.min(width-165,Math.max(0,x(cursor)-50))+'px'}">{{short(toTime(history.start,10*cursor))}}　{{hover==null?'缺测':fmt(hover)}}</div>
</div>
</template>
<style scoped>
.m3chart{position:relative;margin:20px 0 10px;min-width:0}
.m3chart svg{width:100%;height:auto;display:block;font-size:11px;fill:#586f80;overflow:visible}
.m3tip{position:absolute;top:18px;pointer-events:none;background:#143047;color:white;border-radius:6px;font-size:12px;padding:5px 8px}
</style>
