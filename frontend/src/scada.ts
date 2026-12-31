import { createApp } from 'vue'
import Workbench from './scada/Workbench.vue'
import './scada/workbench.css'

// 盲回放使用独立页面生命周期。刷新时不挂载完整历史页，也不预取档案。
const mode = new URLSearchParams(location.search).get('mode')
if(mode&&['review','reports','approvals','orders','traces','models'].includes(mode)){
  import('./scada/Operations.vue').then(({default:Operations})=>createApp(Operations,{mode}).mount('#app'))
} else if(mode==='profiles'||mode==='virtual'){
  import('./scada/M5.vue').then(({default:Page})=>createApp(Page,{mode}).mount('#app'))
} else if(mode==='similarity'){
  import('./scada/Similarity.vue').then(({default:Similarity})=>createApp(Similarity).mount('#app'))
} else if (mode==='blind'||mode==='evaluation') {
  import('./scada/Replay.vue').then(({default:Replay})=>createApp(Replay,{mode}).mount('#app'))
} else createApp(Workbench).mount('#app')
