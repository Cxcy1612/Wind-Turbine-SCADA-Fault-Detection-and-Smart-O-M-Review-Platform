<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted,watch,nextTick} from 'vue'
import {ChartSpline,ScanLine,MousePointer2,Maximize2} from 'lucide-vue-next'
import {color,short,when,toTime,num,reason,type Analysis,type Period,type Point,type Bin} from './data'
const props=defineProps<{m:Analysis;selected?:Period}>()
const emit=defineEmits<{range:[string,string];select:[Period];reset:[]}>()
const chart=ref<HTMLCanvasElement>(), timeline=ref<HTMLCanvasElement>(), box=ref<HTMLElement>()
const hover=ref<Point>(), pos=ref({x:0,y:0}), area=ref('')
const drag=ref<number>(), at=ref<number>()
const left=47, right=17
const bins=computed(()=>Object.values(props.m.reference.bins).sort((a,b)=>a.index-b.index))
const plotting=computed(()=>props.m.points.filter(p=>p.wind!==null && p.power!==null))
const step=computed(()=>props.m.quality.step_seconds/60)
const shown=computed(()=>props.m.points.length<props.m.counts.expected)
const span=computed(()=>props.m.counts.expected)
let cloud:{p:Point;x:number;y:number}[]=[]
let ro:ResizeObserver
function setup(c:HTMLCanvasElement){
  const w=c.clientWidth,h=c.clientHeight
  const scale=window.devicePixelRatio||1
  c.width=Math.round(w*scale);c.height=Math.round(h*scale)
  const ctx=c.getContext('2d')!
  ctx.scale(scale,scale);ctx.font='11px "Segoe UI", "Microsoft YaHei", sans-serif'
  return {w,h,ctx}
}
function draw(c:HTMLCanvasElement,scatter:boolean){
  const {w,h,ctx}=setup(c)
  if (w<90) return
  const inner=w-left-right, bottom=h-(scatter?30:49), top=10, band=bottom+8
  const points=props.m.points
  let min=0,max=0,wind=0
  for (const p of points){
    if(p.power!=null){min=Math.min(min,p.power);max=Math.max(max,p.power)}
    if (p.wind!=null) wind=Math.max(wind,p.wind)
  }
  if(scatter) for(const b of bins.value) if(b.p50!==null){
    wind=Math.max(wind,b.right); max=Math.max(max,b.p90!);min=Math.min(min,b.p10!)
  }
  wind=Math.max(5,5*Math.ceil(wind/5))
  const stride=Math.max(.05,Math.ceil((max-min)/4*20)/20)
  const y0=Math.floor(min/stride)*stride,y1=Math.ceil(max/stride)*stride||stride
  const X=(v:number)=>left+inner*v/(scatter?wind:span.value)
  const Y=(v:number)=>bottom-(bottom-top)*(v-y0)/(y1-y0)
  const line=(x1:number,y1:number,x2:number,y2:number,ink:string,lw=1)=>{
    ctx.beginPath();ctx.strokeStyle=ink;ctx.lineWidth=lw;ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke()
  }
  const rect=(a:number,b:number,y:number,height:number,ink:string)=>{
    ctx.fillStyle=ink;ctx.fillRect(X(a),y,Math.max(.7,X(b)-X(a)),height)
  }
  const text=(s:string,x:number,y:number,side:CanvasTextAlign='center')=>{
    ctx.fillStyle='#63758a';ctx.textAlign=side;ctx.fillText(s,x,y)
  }
  const ticks=scatter?Math.round((y1-y0)/stride):2
  for(let i=0;i<=ticks;i++){
    const v=y0+i*(y1-y0)/ticks,y=Y(v)
    line(left,y,w-right,y,'#e4eaf0');text(String(+v.toFixed(2)),left-9,y+4,'right')
  }
  if(scatter){
    const spacing=5*Math.ceil(wind/5/Math.max(3,Math.floor(inner/55)))
    for(let i=0;i<=wind;i+=spacing){
      line(X(i),top,X(i),bottom,'#eff2f5')
      text(String(i),X(i),bottom+17)
    }
    // 仅相邻且都有分位数时绘制，不能跨空箱。
    let prev:Bin|undefined
    ctx.beginPath()
    for(const b of bins.value){
      if(b.p50===null){prev=undefined;continue}
      rect(b.left,b.right,Y(b.p90!),Math.max(1,Y(b.p10!)-Y(b.p90!)),'#d2e2fb')
      ctx.moveTo(X(b.left),Y(b.p50));ctx.lineTo(X(b.right),Y(b.p50))
      if(prev && prev.index+1===b.index){
        ctx.moveTo(X(b.left),Y(prev.p50!));ctx.lineTo(X(b.left),Y(b.p50))
      }
      prev=b
    }
    ctx.strokeStyle='#3158aa';ctx.lineWidth=2.1;ctx.stroke()
    cloud=plotting.value.map(p=>({p,x:X(p.wind!),y:Y(p.power!)}))
    const active=props.selected
    for(const {p,x,y} of cloud){
      const focus=active && p.index>=active.first && p.index<active.stop
      ctx.fillStyle=focus?'#ad3b05':active?'#91aab377':p.reason?'#8192a46b':p.below?'#e9832ccd':'#08867888'
      ctx.beginPath();ctx.arc(x,y,focus?3.7:2.15,0,Math.PI*2);ctx.fill()
    }
  }else{
    const n=w>640?6:w>460?4:2
    const label=(i:number)=>{
      const s=toTime(props.m.scope.start,Math.round(span.value*i/n)*step.value)
      return short(s).slice(0,span.value<144?11:5)
    }
    for(let i=0;i<=n;i++)text(label(i),left+inner*i/n,h-7,i===0?'left':i===n?'right':'center')
    for(const p of props.m.values.windows)rect(p.first,p.stop,top,bottom-top,'#fff0d9')
    let prev:Point|undefined
    for(const p of points){
      if(prev){
        rect(prev.index,p.index,band,10,color(prev.state))
        if(prev.power!==null && p.power!==null){
          line(X(prev.index),Y(prev.power),X(p.index),Y(p.power),'#167d7a',1.15)
        }
        if(prev.state==='missing'||prev.state==='conflict'){
          rect(prev.index,p.index,top,bottom-top,'#ebeff3')
        }
      }
      prev=p
    }
    if(prev)rect(prev.index,span.value,band,10,color(prev.state))
    const s=props.selected
    if(s){
      rect(s.first,s.stop,top,band+10-top,'#ef903a40')
      for(const t of [s.first,s.stop])line(X(t),top,X(t),band+10,'#d06116',1.8)
    }
    if(hover.value)line(X(hover.value.index),top,X(hover.value.index),band+10,'#263b5f')
    if(drag.value!=null && at.value!=null){
      rect(Math.min(at.value,drag.value),Math.max(at.value,drag.value)+1,top,band+10-top,'#2563eb29')
    }
  }
}
function paint(){
  if(chart.value)draw(chart.value,true)
  if(timeline.value)draw(timeline.value,false)
}
function slot(e:PointerEvent){
  const r=timeline.value!.getBoundingClientRect()
  return Math.min(span.value-1,Math.max(0,Math.floor((e.clientX-r.left-left)*span.value/(r.width-left-right))))
}
function move(e:PointerEvent,kind:string){
  const el=e.currentTarget as HTMLElement, r=el.getBoundingClientRect()
  const x=e.clientX-r.left,y=e.clientY-r.top
  let best=kind==='time'?Infinity:110, p:Point|undefined
  if(kind==='time'){
    const i=slot(e);at.value=i
    for(const q of props.m.points){const d=Math.abs(q.index-i);if(d<best){p=q;best=d}}
  }else{
    for(const q of cloud){const d=(q.x-x)**2+(q.y-y)**2;if(d<best){p=q.p;best=d}}
  }
  pos.value={x:Math.max(0,Math.min(x+12,r.width-200)),y:Math.max(0,y-105)}
  area.value=kind;hover.value=p
  if(timeline.value)draw(timeline.value,false)
}
function begin(e:PointerEvent){
  if(e.button!==0)return
  timeline.value?.setPointerCapture(e.pointerId)
  drag.value=at.value=slot(e)
}
function end(e:PointerEvent){
  if(drag.value==null)return
  const i=slot(e),a=Math.min(drag.value,i),b=Math.max(drag.value,i)+1
  reset()
  if(b-a<3){
    const sel=props.m.values.windows.find(w=>w.first<=a && w.stop>a)
    if(sel)emit('select',sel)
    return
  }
  emit('range',toTime(props.m.scope.start,a*step.value),toTime(props.m.scope.start,b*step.value))
}
function reset(){drag.value=undefined;at.value=undefined;hover.value=undefined;paint()}
watch(()=>[props.m,props.selected],()=>nextTick(reset))
onMounted(()=>{ro=new ResizeObserver(paint);ro.observe(box.value!);paint()})
onUnmounted(()=>ro?.disconnect())
</script>

<template>
  <section ref="box" class="sheet charts" id="plots">
    <div class="head">
      <h2><ChartSpline/>风速与功率</h2>
      <div class="key">
        <span><i class="dot teal"/>可比点</span><span><i class="dot orange"/>低于 P10</span>
        <span><i class="dot grey"/>排除</span><span><i class="median"/>P50</span><span><i class="range"/>历史 P10–P90</span>
      </div>
    </div>
    <div class="axis">功率 · 原数据尺度<span>风速 {{m.unit.wind}} {{shown?' · 绘图抽样，统计用全量':''}}</span></div>
    <div class="canvas-box">
      <canvas ref="chart" aria-label="风速与功率散点和历史参照" @pointermove="move($event,'scatter')" @pointerleave="reset"/>
      <div v-if="!plotting.length" class="over">没有有效的风速与功率配对</div>
      <div v-if="!bins.length && plotting.length" class="no-ref">仅展示实测 · 参照不可用</div>
      <div v-if="hover && area==='scatter'" class="tip" :style="{left:pos.x+'px',top:pos.y+'px'}">
        {{when(hover.time)}}<br>风速 {{hover.wind}} · 功率 {{hover.power}}<br>
        {{hover.reason?reason(hover.reason,m):'参照 '+hover.reference?.toFixed(5)}}
      </div>
    </div>
    <div class="head time-head">
      <h2><ScanLine/>功率与状态</h2>
      <div class="hint"><MousePointer2/>拖选区间重新计算<button @click="emit('reset')"><Maximize2/>还原</button></div>
    </div>
    <div class="axis">功率 · 原数据尺度<span><i class="low"/>持续偏低<i class="gap"/>缺行</span></div>
    <div class="canvas-box">
      <canvas ref="timeline" class="timeline" aria-label="功率时间线与运行状态带" @pointerdown="begin" @pointerup="end"
        @pointermove="move($event,'time')" @pointercancel="reset" @pointerleave="drag==null && reset()"/>
      <div v-if="hover && area==='time'" class="tip" :style="{left:pos.x+'px',top:pos.y+'px'}">
        {{when(hover.time)}}<br>功率 {{hover.power??'未观测'}} · {{m.values.states.find(s=>s.code===hover?.state)?.label}}
        <br v-if="drag!=null">{{drag!=null?'选中 '+num(Math.abs(drag-(at??drag))+1)+' 格':''}}
      </div>
    </div>
    <div class="key states"><span v-for="s in m.values.states.filter(s=>s.count)" :key="s.code"><i :style="{background:color(s.code)}"/>{{s.label}}</span></div>
  </section>
</template>
