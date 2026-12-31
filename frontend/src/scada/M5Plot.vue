<script setup lang="ts">
import {computed} from 'vue'
type V=number|null
type Track={label:string;color:string;y:V[];lo?:V[];hi?:V[];dash?:boolean}
const props=defineProps<{tracks:Track[];ticks:string[];shade?:boolean[];unit:string;zero?:boolean}>()
const span=computed(()=>{
 const a=props.tracks.flatMap(t=>[...t.y,...t.lo||[],...t.hi||[]]).filter((v):v is number=>v!=null)
 if(props.zero||!a.length)a.push(0)
 const min=Math.min(...a),max=Math.max(...a),pad=(max-min||1)*.08
 return {min:min-pad,max:max+pad}
})
const w=computed(()=>606/Math.max(1,props.ticks.length))
const x=(i:number)=>65+(i+.5)*w.value
const y=(v:number)=>166-151*(v-span.value.min)/(span.value.max-span.value.min)
function segments(t:Track){
 const parts:number[][]=[]
 t.y.forEach((v,i)=>{if(v!=null){if(!i||t.y[i-1]==null)parts.push([]);parts[parts.length-1].push(i)}})
 return parts
}
const points=(ids:number[],v:V[])=>ids.map(i=>x(i)+','+y(v[i]!)).join(' ')
</script>
<template>
<figure>
<svg viewBox="0 0 687 200" role="img" :aria-label="unit">
<g v-for="(_,i) in ticks"><rect v-if="shade?.[i]" :x="x(i)-w/2" y="15" :width="w+.2" height="151" fill="#e3f5ef"/></g>
<g v-for="k in [0,1,2,3,4]">
<line x1="65" x2="671" :y1="15+k*37.75" :y2="15+k*37.75" stroke="#c9d9df" stroke-dasharray="3 3"/>
<text x="59" :y="19+k*37.75" text-anchor="end">{{(span.max-(span.max-span.min)*k/4).toFixed(3)}}</text>
</g>
<path v-if="zero" :d="'M65 '+y(0)+'H671'" stroke="#7a93a6"/>
<g v-for="t in tracks">
<g v-for="ids in segments(t)">
<polygon v-if="t.lo&&t.hi" :points="points(ids,t.lo)+' '+points([...ids].reverse(),t.hi)" :fill="t.color" opacity=".14"/>
<polyline :points="points(ids,t.y)" fill="none" stroke-width="2.4" :stroke="t.color" :stroke-dasharray="t.dash?'6 4':undefined"/>
</g>
<template v-for="(v,i) in t.y"><circle v-if="v!=null" :cx="x(i)" :cy="y(v)" :r="ticks.length<80?2.6:1.3" :fill="t.color">
<title>{{t.label}} · {{ticks[i]}} · {{v.toFixed(5)}}</title></circle></template>
</g>
<template v-for="(t,i) in ticks"><text v-if="i%Math.ceil(ticks.length/7)===0" :x="x(i)" y="186" text-anchor="middle">{{t}}</text></template>
</svg>
<figcaption>{{unit}} <span v-for="t in tracks" :style="{color:t.color}">{{t.dash?'┄':'━'}} {{t.label}}</span></figcaption>
</figure>
</template>
