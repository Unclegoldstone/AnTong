<template>
  <!-- 矢量场景只用于演示布局，不冒充真实摄像头画面。 -->
  <svg viewBox="0 0 1280 720" fill="none" xmlns="http://www.w3.org/2000/svg" aria-label="模拟工业车间场景">
    <defs>
      <linearGradient id="floor" x1="640" y1="285" x2="640" y2="720" gradientUnits="userSpaceOnUse"><stop stop-color="#74817d"/><stop offset="1" stop-color="#414e4c"/></linearGradient>
      <linearGradient id="wall" x1="0" y1="0" x2="1280" y2="500"><stop stop-color="#84928f"/><stop offset="1" stop-color="#4b5a58"/></linearGradient>
      <linearGradient id="roof" x1="640" x2="640" y2="280"><stop stop-color="#263836"/><stop offset="1" stop-color="#50625d"/></linearGradient>
      <linearGradient id="machine" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#91a5a0"/><stop offset="1" stop-color="#49615a"/></linearGradient>
      <pattern id="stripes" width="20" height="20" patternTransform="rotate(40)" patternUnits="userSpaceOnUse"><rect width="10" height="20" fill="#bba55e"/><rect x="10" width="10" height="20" fill="#3c4440"/></pattern>
      <pattern id="grain" width="5" height="5" patternUnits="userSpaceOnUse"><circle cx="1" cy="2" r=".6" fill="#eee" opacity=".12"/></pattern>
    </defs>
    <rect width="1280" height="720" fill="#3d504a"/>
    <path d="M0 0H1280L855 280H420Z" fill="url(#roof)"/>
    <path d="M0 0L420 280V380L0 610Z" fill="url(#wall)"/>
    <path d="M1280 0L855 280V380L1280 610Z" fill="#71837a"/>
    <path d="M0 610L420 350H855L1280 610V720H0Z" fill="url(#floor)"/>
    <path d="M420 280H855V373H420Z" fill="#8b9990"/>
    <path d="M568 282H711V368H568Z" fill="#c2cbc0"/>
    <path d="M576 294H701V366H576Z" fill="#6d7f71"/>
    <path d="M640 294V365M576 320H701M576 344H701" stroke="#a6b29e" stroke-width="3"/>
    <g stroke="#20342e" stroke-width="11"><path d="M30 0L450 280M260 0L510 280M500 0L580 280M780 0L700 280M1020 0L770 280M1250 0L830 280"/><path d="M90 47H1190M220 125H1060M345 210H935"/></g>
    <g stroke="#b8c4b2" stroke-width="5" opacity=".7"><path d="M195 90H401M505 90H754M852 90H1082"/><path d="M375 220H505M582 220H699M763 220H902"/></g>
    <g fill="#b1c3b0" opacity=".8"><path d="M39 185L169 241V330L39 295Z"/><path d="M223 263L303 296V358L223 338Z"/><path d="M1121 241L1245 186V294L1121 330Z"/><path d="M984 297L1064 265V337L984 358Z"/></g>
    <g stroke="#40574d" stroke-width="8"><path d="M102 208V312M262 280V349M1185 212V314M1021 281V348"/><path d="M11 109L418 281M1269 109L858 281"/></g>
    <g stroke="#344b41" stroke-width="14"><path d="M183 83V488M343 190V411M1101 84V492M941 191V412"/></g>
    <g stroke="#cbb778" stroke-width="3" opacity=".75"><path d="M525 365L283 720M751 365L1000 720"/><path d="M499 382L255 720M777 382L1029 720"/></g>
    <g stroke="#afc0b6" opacity=".13"><path d="M0 622H1280M139 530H1145M271 448H1005M370 390H915"/><path d="M0 700L500 365M1280 700L780 365M640 365V720"/></g>
    <g>
      <path d="M0 417L229 337L335 366L90 467Z" fill="#a7b8aa"/>
      <path d="M0 417L90 467V626L0 578Z" fill="#4c685a"/>
      <path d="M90 467L335 366V499L90 626Z" fill="url(#machine)"/>
      <path d="M116 476L293 401V446L116 529Z" fill="#2b4841"/>
      <path d="M123 547L301 457V485L123 580Z" fill="#b4b7a1" opacity=".7"/>
      <path d="M134 412L234 375L273 390L171 431Z" fill="#e4d5a0"/>
      <circle cx="242" cy="458" r="5" fill="#d3b357"/>
    </g>
    <g><path d="M974 348L1189 400L1280 485L1032 410Z" fill="#a9b7a1"/><path d="M1032 410L1280 485V621L1032 515Z" fill="#607565"/><path d="M974 348L1032 410V515L974 453Z" fill="#3c574b"/><path d="M1066 439L1232 489V562L1066 496Z" fill="#2a433a"/><path d="M1084 446L1093 506M1112 455L1121 516M1140 464L1149 527M1168 472L1177 538M1196 482L1205 548" stroke="#7d927e" stroke-width="6"/></g>
    <g fill="#a59b74" stroke="#635f48" stroke-width="2"><path d="M749 305L803 299L831 314L775 323Z"/><path d="M775 323L831 314V367L775 384Z"/><path d="M749 305L775 323V384L749 364Z"/><path d="M837 359L903 355L934 374L866 387Z"/><path d="M866 387L934 374V423L866 444Z"/><path d="M837 359L866 387V444L837 422Z"/></g>
    <g opacity=".65"><ellipse cx="452" cy="568" rx="39" ry="11" fill="#24362e"/><ellipse cx="845" cy="505" rx="30" ry="9" fill="#273e31"/></g>
    <g><path d="M430 459L428 507L422 560H439L452 512L462 560H480L471 505L466 459Z" fill="#273d3c"/><path d="M427 365L466 365L478 448L467 476H430L418 448Z" fill="#ca9e48"/><path d="M431 374L438 455M458 374L464 455" stroke="#dce1b3" stroke-width="8"/><path d="M426 421H471" stroke="#dce1b3" stroke-width="8"/><path d="M422 377L402 438L412 443L438 395M466 376L489 430L479 437L456 394" fill="#b89055"/><ellipse cx="447" cy="342" rx="18" ry="23" fill="#a98a6b"/><path d="M430 335Q429 312 447 316Q464 316 465 335Z" fill="#293c37"/><path d="M418 561H440V570H413ZM462 561H482L487 570H462Z" fill="#1d2e2e"/></g>
    <g><path d="M815 419L813 466L809 495H822L837 457L847 495H862L854 456L851 419Z" fill="#2f4549"/><path d="M811 324L849 324L859 405L849 431H815L804 406Z" fill="#a18b50"/><path d="M817 330L823 413M840 330L846 413M813 382H851" stroke="#d5ddb1" stroke-width="6"/><path d="M812 335L796 388L805 391L824 350M846 334L870 383L861 390L838 350" fill="#927a58"/><ellipse cx="832" cy="308" rx="15" ry="19" fill="#af9573"/><path d="M811 303Q815 281 833 284Q851 285 854 303Z" fill="#d9c060"/><path d="M809 496H825V504H806ZM847 496H863L867 504H847Z" fill="#273738"/></g>
    <path d="M0 690H1280V704H0Z" fill="url(#stripes)" opacity=".75"/>
    <rect width="1280" height="720" fill="url(#grain)"/>
    <rect width="1280" height="720" fill="#162c2a" opacity=".1"/>
  </svg>
</template>
