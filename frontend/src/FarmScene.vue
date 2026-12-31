<template>
  <!-- 归档概览的风场插画，不代表机组坐标或运行数据。 -->
  <svg class="scene" viewBox="0 0 410 152" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
    <defs>
      <linearGradient id="fade"><stop stop-color="white" stop-opacity="0"/><stop offset=".27" stop-color="white"/><stop offset=".84" stop-color="white"/><stop offset="1" stop-color="white" stop-opacity="0"/></linearGradient>
      <mask id="edges"><rect width="410" height="152" fill="url(#fade)"/></mask>
      <g id="turbine" fill="currentColor">
        <path d="M-1.4 1 1.4 1 2.8 89H-2.8Z"/>
        <path id="blade" d="M-0.5 -2 -2.6 -12Q-2.5 -24 0 -50Q2.8 -33 1.5 -11L0.5 -2Z"/>
        <use href="#blade" transform="rotate(120)"/><use href="#blade" transform="rotate(240)"/>
        <circle r="3.4"/>
      </g>
    </defs>
    <g mask="url(#edges)">
      <circle cx="245" cy="75" r="66" fill="#a0e3d7" opacity=".05"/>
      <circle cx="245" cy="75" r="66" fill="none" stroke="#9be0d3" stroke-opacity=".14"/>
      <circle cx="245" cy="75" r="89" fill="none" stroke="#9be0d3" stroke-opacity=".1"/>
      <path d="M0 122Q65 94 111 115T234 114Q337 68 410 94V152H0Z" fill="#347879"/>
      <g color="#8fbdb7" transform="translate(303 71) scale(.48)"><use href="#turbine"/></g>
      <g color="#a9d6cf" transform="translate(140 86) scale(.63)"><use href="#turbine"/></g>
      <path d="M0 143Q121 95 195 118T410 82V152H0Z" fill="#206566"/>
      <g color="#d6f7ef" transform="translate(223 63) scale(.90)"><use href="#turbine"/></g>
      <path d="M0 119Q68 105 147 129T290 123Q366 93 410 100V152H0Z" fill="#448581"/>
      <path d="M0 144Q76 113 170 140T353 130L410 126V152H0Z" fill="#1c585b"/>
      <g stroke="#b0e9df" stroke-linecap="round" fill="none" stroke-opacity=".48">
        <path d="M86 51h43m-26 6h39m153-27h24m-12 5h57M32 90h44"/>
        <path d="M0 119Q68 105 147 129T290 123Q366 93 410 100"/>
      </g>
    </g>
  </svg>
</template>
