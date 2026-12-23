// JARVIS 粒子本體：幾萬顆粒子在 GPU 上沿著 curl noise 流場流動（WebGL2 transform feedback）。
// 平常聚成一團會呼吸的光（上暖下青）；在想、在講、做系統檢查時散開成一條條流動的光帶。
// 中心永遠在 JARVIS 核心節點上，大小跟著節點網路走；3D 球體模式時跟節點一起轉（共用 SPHERE 的旋轉矩陣），
// 所以原本所有的節點和連線都還在，只是包在粒子裡面。
(() => {
  const E = (window.ENTITY = { ok: false, on: false, energy: 0.1, boost: 0, voice: 0, t: 0 });
  const CFG = window.ENTITY_CFG || {};   // 手機版：粒子數、球的位置和角度由頁面決定
  const N = CFG.n || Math.min(170000, Math.max(80000, Math.round((screen.width * screen.height) / 12)));
  E.n = N;   // 實際畫幾顆（跑不動時頁面可以調小）
  let gl, cv, bg, bctx, pU, pR, vao = [], buf = [], tfo, cur = 0, last = performance.now(), t0 = last, starImg = null, raf = 0;
  let M2 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], yaw = 0, netR = 300, lastNet = 0;

  const NOISE = `
vec4 permute(vec4 x){return mod(((x*34.0)+1.0)*x,289.0);}
vec4 taylorInvSqrt(vec4 r){return 1.79284291400159-0.85373472095314*r;}
float snoise(vec3 v){
  const vec2 C=vec2(1.0/6.0,1.0/3.0); const vec4 D=vec4(0.0,0.5,1.0,2.0);
  vec3 i=floor(v+dot(v,C.yyy)); vec3 x0=v-i+dot(i,C.xxx);
  vec3 g=step(x0.yzx,x0.xyz); vec3 l=1.0-g; vec3 i1=min(g.xyz,l.zxy); vec3 i2=max(g.xyz,l.zxy);
  vec3 x1=x0-i1+C.xxx; vec3 x2=x0-i2+2.0*C.xxx; vec3 x3=x0-1.0+3.0*C.xxx;
  i=mod(i,289.0);
  vec4 p=permute(permute(permute(i.z+vec4(0.0,i1.z,i2.z,1.0))+i.y+vec4(0.0,i1.y,i2.y,1.0))+i.x+vec4(0.0,i1.x,i2.x,1.0));
  float n_=1.0/7.0; vec3 ns=n_*D.wyz-D.xzx;
  vec4 j=p-49.0*floor(p*ns.z*ns.z); vec4 x_=floor(j*ns.z); vec4 y_=floor(j-7.0*x_);
  vec4 x=x_*ns.x+ns.yyyy; vec4 y=y_*ns.x+ns.yyyy; vec4 h=1.0-abs(x)-abs(y);
  vec4 b0=vec4(x.xy,y.xy); vec4 b1=vec4(x.zw,y.zw);
  vec4 s0=floor(b0)*2.0+1.0; vec4 s1=floor(b1)*2.0+1.0; vec4 sh=-step(h,vec4(-1.0e-4));   // 不用 0：h 剛好是 0 的情況很多，GPU 和 JS 進位不同會算出相反的結果（網路節點要跟粒子用同一個外型）
  vec4 a0=b0.xzyw+s0.xzyw*sh.xxyy; vec4 a1=b1.xzyw+s1.xzyw*sh.zzww;
  vec3 p0=vec3(a0.xy,h.x); vec3 p1=vec3(a0.zw,h.y); vec3 p2=vec3(a1.xy,h.z); vec3 p3=vec3(a1.zw,h.w);
  vec4 norm=taylorInvSqrt(vec4(dot(p0,p0),dot(p1,p1),dot(p2,p2),dot(p3,p3)));
  p0*=norm.x; p1*=norm.y; p2*=norm.z; p3*=norm.w;
  vec4 m=max(0.6-vec4(dot(x0,x0),dot(x1,x1),dot(x2,x2),dot(x3,x3)),0.0); m=m*m;
  return 42.0*dot(m*m,vec4(dot(p0,x0),dot(p1,x1),dot(p2,x2),dot(p3,x3)));
}`;

  // 更新：位置 += 流場 + 往目標半徑拉；壽命到了在表面重生
  const UPD = `#version 300 es
precision highp float;
layout(location=0) in vec4 aPos;
layout(location=1) in vec4 aSeed;
uniform float uT, uDt, uE;
out vec4 vPos;
${NOISE}
vec3 P(vec3 q){ return vec3(snoise(q), snoise(q+vec3(31.4,7.1,-12.3)), snoise(q+vec3(-19.7,23.9,5.3))); }
vec3 curl(vec3 p){
  const float e=0.09;
  vec3 x0=P(p-vec3(e,0,0)), x1=P(p+vec3(e,0,0)), y0=P(p-vec3(0,e,0)), y1=P(p+vec3(0,e,0)), z0=P(p-vec3(0,0,e)), z1=P(p+vec3(0,0,e));
  return vec3((y1.z-y0.z)-(z1.y-z0.y), (z1.x-z0.x)-(x1.z-x0.z), (x1.y-x0.y)-(y1.x-y0.x))/(2.0*e);
}
vec3 gpsi(vec3 q){ const float e=0.08; return vec3(snoise(q+vec3(e,0,0))-snoise(q-vec3(e,0,0)), snoise(q+vec3(0,e,0))-snoise(q-vec3(0,e,0)), snoise(q+vec3(0,0,e))-snoise(q-vec3(0,0,e)))/(2.0*e); }
float hs(float n){ return fract(sin(n)*43758.5453); }
vec3 rdir(float s){ float u=hs(s)*2.0-1.0, a=hs(s*1.37+4.1)*6.2831853, r=sqrt(max(0.0,1.0-u*u)); return vec3(r*cos(a),u,r*sin(a)); }
float blobR(vec3 n){ return 0.475 + 0.040*snoise(n*1.3+vec3(0.0,uT*0.10,uT*0.08)) + 0.014*snoise(n*2.9-uT*0.18); }   // 主人要求（2026-12-22）：外型接近正球，只留一點起伏
void main(){
  vec3 p = aPos.xyz;
  float life = aPos.w - uDt*(0.035+0.07*aSeed.x)*(0.7+uE*2.6);
  if (life <= 0.0 || dot(p,p) > 1.0) {
    float k = hs(aSeed.z*53.1 + floor(uT*2.0));
    if (k < uE*0.92) {
      // 激動時：從幾十個慢慢移動的「噴口」冒出來，前後出生的粒子走同一條流線 → 一條條光帶
      float em = floor(aSeed.z*22.0);
      vec3 n = normalize(rdir(em*7.31+1.7) + 0.45*vec3(sin(uT*0.31+em), cos(uT*0.23+em*1.3), sin(uT*0.17+em*2.1)));
      vec3 tg = normalize(cross(n, normalize(vec3(sin(em*3.1), 1.0, cos(em*1.7)))));   // 噴口是一條短線 → 噴出來是一片寬的光帶
      p = n * (0.42 + 0.06*aSeed.y) + tg*(aSeed.y-0.5)*0.34 + rdir(aSeed.w*77.0+uT)*0.012;
      life = 0.45 + 0.55*aSeed.x;
    } else {
      vec3 n = rdir(aSeed.z*91.7 + floor(uT*4.0)*0.618 + aSeed.w*13.0);
      p = n * blobR(n) * (0.78 + 0.22*aSeed.y);
      life = 0.55 + 0.45*aSeed.x;
    }
  }
  float r = length(p); vec3 n = p / max(r, 1e-4);
  // 平靜：拉回會呼吸的表面；激動：只在超出外殼時拉回來，其餘讓它順著流場走
  // 打底（三成）：幾乎不跟流場走、均勻散在整團裡，流場掃空的地方才不會太疏
  float fill = step(hs(aSeed.y*71.3+aSeed.w*19.1), 0.3) * (1.0 - 0.6*uE);
  float idleT = blobR(n)*mix(0.87+0.13*aSeed.y, 0.25+0.8*sqrt(aSeed.x), fill);
  vec3 pull = n*(idleT-r)*3.2*(1.0-uE) + n*(min(0.0, 0.58-r)*3.6 + (0.47-r)*0.34)*uE;   // 激動時光帶也留在球的附近，不往外炸開
  // 平靜：沿著球面流（流函數 n×∇ψ：只在球面上繞，而且不會把粒子擠成一條一條），像大氣繞著球轉。
  // 激動（在想、在做）：換回 3D 的 curl 流場，才拉得出光帶；往裡往外的分量拿掉一半，光帶還是繞著球
  vec3 vc = curl(p*mix(1.05,0.95,uE) + vec3(uT*0.04, uT*0.06, -uT*0.03)); vc -= n*dot(vc,n)*0.45;
  vec3 vf = cross(n, gpsi(n*1.7 + vec3(uT*0.03, -uT*0.02, uT*0.025))) * 1.25;
  vec3 v = mix(vf, vc, smoothstep(0.12, 0.5, uE));
  v += uE*1.1*cross(vec3(0.0,1.0,0.25), p);   // 整體帶一點旋轉，光帶會被拉長、捲起來
  vec3 spin = cross(vec3(0.0,1.0,0.0), p) * (0.045 + 0.04*sin(n.y*3.4 + uT*0.05)) * (1.0-uE);   // 平靜時整顆慢慢自轉，緯度不同速度稍微不同（像行星的雲帶）
  p += (v*mix(0.045,0.11,uE)*(1.0-0.85*fill) + pull + spin) * uDt;
  vPos = vec4(p, life);
}`;
  const UPD_FS = `#version 300 es
precision mediump float; out vec4 o; void main(){ o = vec4(0.0); }`;

  // 畫：跟 3D 節點球一樣的旋轉和透視（F），上暖下青
  const REN = `#version 300 es
precision highp float;
layout(location=0) in vec4 aPos;
layout(location=1) in vec4 aSeed;
uniform mat3 uM; uniform vec2 uC, uRes; uniform float uR, uF, uS, uDpr, uT, uE, uRbk, uV;
out vec3 vCol; out float vA;
${NOISE}
void main(){
  vec3 pm = aPos.xyz;
  // 正在講話：整團跟著音量脹縮，表面再隨聲音起伏（哪裡鼓起來一直在流動）。網路節點的說話起伏用同一條公式（E.shapeAt），所以會貼著動
  if (uV > 0.003) pm *= 1.0 + uV*(0.05 + 0.045*snoise(pm/max(length(pm),1e-4)*2.3 + vec3(0.0, uT*0.9, 0.0)));
  vec3 q = (pm * uM) * 2.2;   // 平靜時那一團剛好包住所有節點
  float k = uF / (uF + q.z*uR);
  vec2 s = uC + q.xy * uR * k * uS;
  gl_Position = vec4(s.x/uRes.x*2.0-1.0, 1.0-s.y/uRes.y*2.0, 0.0, 1.0);
  float life = aPos.w;
  float fade = smoothstep(0.0,0.12,life) * (1.0 - smoothstep(0.9,1.0,life));
  gl_PointSize = max(1.0, (0.9 + aSeed.x*1.4) * k * uDpr * (0.9 + 0.2*uE + 0.10*uV));
  // 主人要求（2026-12-20）：Jarvis 模式全橘、Rebekah 模式全紫；各用深淺兩種，看得出漩渦
  float hsd = fract(sin(dot(aSeed, vec4(12.9898,78.233,37.719,4.581))) * 43758.5453);
  // 逐顆混雜遠看會糊成粉灰色 → 照畫面位置分成深、淺兩股慢慢旋轉的漩渦（對稱，所以還是各半），交界處才混在一起
  float ang = atan(q.y, q.x), rad = length(q.xy);
  float side = sin(ang + rad*2.4 - uT*0.10 + 0.5*snoise(vec3(q.xy*1.1, uT*0.05))) + (hsd-0.5)*0.9;
  vec3 colA = mix(vec3(1.0,0.50,0.06), vec3(0.80,0.62,1.0), uRbk), colB = mix(vec3(1.0,0.38,0.03), vec3(0.56,0.26,1.0), uRbk), spark = mix(vec3(1.0,0.66,0.25), vec3(0.93,0.89,1.0), uRbk);
  vCol = mix(mix(colA, colB, step(side, 0.0)), spark, step(0.95, aSeed.w)*0.5);
  vA = fade * clamp(0.55*k, 0.22, 0.85) * (0.72 + 0.35*uE + 0.12*uV);
}`;
  const REN_FS = `#version 300 es
precision mediump float;
in vec3 vCol; in float vA; out vec4 o;
void main(){ vec2 d = gl_PointCoord - 0.5; float r = dot(d,d); if (r > 0.25) discard; float a = vA*(1.0 - r*4.0); o = vec4(vCol*a, a); }`;

  function sh(type, src, gl) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  function prog(vs, fs, tf, gl) {
    const p = gl.createProgram();
    gl.attachShader(p, sh(gl.VERTEX_SHADER, vs, gl)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs, gl));
    if (tf) gl.transformFeedbackVaryings(p, [tf], gl.SEPARATE_ATTRIBS);
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const u = {}; const n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
    for (let i = 0; i < n; i++) { const nm = gl.getActiveUniform(p, i).name; u[nm] = gl.getUniformLocation(p, nm); }
    return { p, u };
  }

  let rbkMix = 0;
  function init() {
    const graph = document.getElementById("graph");
    bg = document.createElement("canvas"); bg.id = "entityBg";
    cv = document.createElement("canvas"); cv.id = "entity";
    for (const c of [bg, cv]) { Object.assign(c.style, { position: "fixed", inset: "0", width: "100%", height: "100%", pointerEvents: "none", display: "none" }); graph.before(c); }
    { const go = document.getElementById("gridOv"); if (go) bg.after(go); }   // 網格當背景：畫在星空上面、粒子球後面
    bctx = bg.getContext("2d");
    gl = cv.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false });
    if (!gl) throw new Error("沒有 WebGL2");
    pU = prog(UPD, UPD_FS, "vPos", gl); pR = prog(REN, REN_FS, null, gl);
    const pos = new Float32Array(N * 4), seed = new Float32Array(N * 4);
    for (let i = 0; i < N; i++) {
      const u = Math.random() * 2 - 1, a = Math.random() * Math.PI * 2, r = Math.sqrt(1 - u * u), rr = 0.4 + Math.random() * 0.1;   // 一開始就是平靜那一團（×2.2 = 包住所有節點）
      pos.set([r * Math.cos(a) * rr, u * rr, r * Math.sin(a) * rr, Math.random()], i * 4);
      seed.set([Math.random(), Math.random(), Math.random(), Math.random()], i * 4);
    }
    const sb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, sb); gl.bufferData(gl.ARRAY_BUFFER, seed, gl.STATIC_DRAW);
    for (let i = 0; i < 2; i++) {
      buf[i] = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf[i]); gl.bufferData(gl.ARRAY_BUFFER, pos, gl.DYNAMIC_COPY);
      vao[i] = gl.createVertexArray(); gl.bindVertexArray(vao[i]);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf[i]); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, sb); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 0, 0);
    }
    gl.bindVertexArray(null); gl.bindBuffer(gl.ARRAY_BUFFER, null);
    tfo = gl.createTransformFeedback();
    addEventListener("resize", resize); resize();
    E.ok = true;
  }
  function resize() {
    const d = Math.min(2, devicePixelRatio || 1);
    for (const c of [bg, cv]) { c.width = Math.round(innerWidth * d); c.height = Math.round(innerHeight * d); }
    // 星空畫一次存起來：淡淡的星雲、一條斜的銀河、亮度差很多的星星（大部分很暗，少數很亮、帶光暈）
    starImg = document.createElement("canvas"); starImg.width = bg.width; starImg.height = bg.height;
    const s = starImg.getContext("2d"), W = bg.width, H = bg.height, far = Math.hypot(W, H);
    const ang = -0.5 + Math.random() * 0.35, ca = Math.cos(ang), sa = Math.sin(ang), n = (innerWidth * innerHeight) / 2600;
    twk = [];
    for (let i = 0; i < n; i++) {
      let x = Math.random() * W, y = Math.random() * H;
      if (i % 3 === 0) { const u = (Math.random() - 0.5) * 1.2 * far, v = (Math.random() + Math.random() + Math.random() - 1.5) * 0.13 * H; x = W / 2 + u * ca - v * sa; y = H / 2 + u * sa + v * ca; }   // 銀河帶
      const b = Math.pow(Math.random(), 3.4), tc = Math.random(), col = tc < 0.6 ? "205,220,255" : tc < 0.86 ? "255,250,240" : "255,214,170";
      const r = (0.32 + b * 0.95) * d, al = 0.14 + b * 0.82;
      if (b > 0.6) { const g = s.createRadialGradient(x, y, 0, x, y, r * 4.5); g.addColorStop(0, `rgba(${col},${al * 0.26})`); g.addColorStop(1, `rgba(${col},0)`); s.fillStyle = g; s.fillRect(x - r * 5, y - r * 5, r * 10, r * 10); }
      s.fillStyle = `rgba(${col},${al})`; s.beginPath(); s.arc(x, y, r, 0, 6.2832); s.fill();
      if (b > 0.12 && twk.length < 70) twk.push({ x, y, r: r * 1.2, col, al, at: Math.random() * 16, len: 0 });   // at = 下一次什麼時候閃（秒）
    }
  }
  // 會閃的星星和流星：每一格畫在星空上面（粒子的下面）。星星各自不定時慢慢閃一下。流星不定時出現，4～18 秒一顆，偶爾兩顆
  let twk = [], met = [], metAt = performance.now() + 2500 + Math.random() * 3500;
  E.meteor = () => {
    const W = bg.width, H = bg.height, d = Math.min(2, devicePixelRatio || 1), left = Math.random() < 0.5, a = (0.3 + Math.random() * 0.5) * (left ? 1 : -1);
    const dir = left ? [Math.cos(a), Math.sin(Math.abs(a))] : [-Math.cos(a), Math.sin(Math.abs(a))];
    met.push({ x: W * (left ? Math.random() * 0.6 : 0.4 + Math.random() * 0.6), y: H * Math.random() * 0.45, dx: dir[0], dy: dir[1], v: (850 + Math.random() * 800) * d, len: (130 + Math.random() * 210) * d, life: 0.55 + Math.random() * 0.55, t: 0, w: (1.1 + Math.random() * 1.1) * d });
  };
  function sky(now, t, dt) {
    // 閃爍：不是全部一起一直閃。每顆星各自隨機等 5～30 秒，才慢慢亮起來再暗下去一次（一次 2.5～6 秒）
    for (const k of twk) {
      if (t < k.at) continue;
      if (!k.len) k.len = 2.5 + Math.random() * 3.5;
      const u = (t - k.at) / k.len;
      if (u >= 1) { k.at = t + 5 + Math.random() * 25; k.len = 0; continue; }
      const w = Math.sin(Math.PI * u), a = Math.min(1, k.al * 0.5 + 0.45) * w * w;
      bctx.fillStyle = `rgba(${k.col},${a})`; bctx.beginPath(); bctx.arc(k.x, k.y, k.r * (1 + 0.5 * w), 0, 6.2832); bctx.fill();
      const g = bctx.createRadialGradient(k.x, k.y, 0, k.x, k.y, k.r * 5); g.addColorStop(0, `rgba(${k.col},${a * 0.3})`); g.addColorStop(1, `rgba(${k.col},0)`); bctx.fillStyle = g; bctx.fillRect(k.x - k.r * 5, k.y - k.r * 5, k.r * 10, k.r * 10);
    }
    if (now > metAt) { metAt = now + 4000 + Math.random() * 14000; E.meteor(); if (Math.random() < 0.14) setTimeout(E.meteor, 180 + Math.random() * 500); }
    if (!met.length) return;
    bctx.lineCap = "round";
    met = met.filter((m) => {
      m.t += dt; if (m.t >= m.life) return false;
      const k = m.t / m.life, a = Math.pow(Math.sin(Math.PI * k), 0.7), hx = m.x + m.dx * m.v * m.t, hy = m.y + m.dy * m.v * m.t, L = m.len * Math.min(1, m.t / 0.16), tx = hx - m.dx * L, ty = hy - m.dy * L;
      const g = bctx.createLinearGradient(tx, ty, hx, hy); g.addColorStop(0, "rgba(190,215,255,0)"); g.addColorStop(0.75, `rgba(215,230,255,${0.5 * a})`); g.addColorStop(1, `rgba(255,255,255,${0.95 * a})`);
      bctx.strokeStyle = g; bctx.lineWidth = m.w; bctx.beginPath(); bctx.moveTo(tx, ty); bctx.lineTo(hx, hy); bctx.stroke();
      const h = bctx.createRadialGradient(hx, hy, 0, hx, hy, m.w * 5); h.addColorStop(0, `rgba(255,255,255,${0.75 * a})`); h.addColorStop(1, "rgba(200,220,255,0)"); bctx.fillStyle = h; bctx.fillRect(hx - m.w * 5, hy - m.w * 5, m.w * 10, m.w * 10);
      return true;
    });
  }

  // 縮小版的粒子團（session 對話視窗的語音按鈕）：跟主畫面同一套流場和配色，只有粒子、沒有網路。
  // 回傳 draw(dt, 激動 0～1, 音量 0～1)；不支援 WebGL2 回傳 null
  E.mini = (c, n = 2600) => {
    try {
      const g = c.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false }); if (!g) return null;
      const u = prog(UPD, UPD_FS, "vPos", g), r = prog(REN, REN_FS, null, g), pos = new Float32Array(n * 4), seed = new Float32Array(n * 4).map(Math.random), B = [], V = [], tf = g.createTransformFeedback();
      for (let i = 0; i < n; i++) { const y = Math.random() * 2 - 1, a = Math.random() * 6.2832, q = Math.sqrt(1 - y * y), k = 0.2 + Math.random() * 0.32; pos.set([q * Math.cos(a) * k, y * k, q * Math.sin(a) * k, Math.random()], i * 4); }
      const sb = g.createBuffer(); g.bindBuffer(g.ARRAY_BUFFER, sb); g.bufferData(g.ARRAY_BUFFER, seed, g.STATIC_DRAW);
      for (let i = 0; i < 2; i++) {
        B[i] = g.createBuffer(); g.bindBuffer(g.ARRAY_BUFFER, B[i]); g.bufferData(g.ARRAY_BUFFER, pos, g.DYNAMIC_COPY);
        V[i] = g.createVertexArray(); g.bindVertexArray(V[i]); g.enableVertexAttribArray(0); g.vertexAttribPointer(0, 4, g.FLOAT, false, 0, 0);
        g.bindBuffer(g.ARRAY_BUFFER, sb); g.enableVertexAttribArray(1); g.vertexAttribPointer(1, 4, g.FLOAT, false, 0, 0);
      }
      g.bindVertexArray(null); g.bindBuffer(g.ARRAY_BUFFER, null);
      let k = 0, t = Math.random() * 60, yw = 0, mix = 0;
      return (dt, e, v) => {
        t += dt; yw += dt * (0.12 + e * 0.5); mix += ((document.documentElement.classList.contains("rbk") ? 1 : 0) - mix) * Math.min(1, dt * 4);
        g.useProgram(u.p); g.uniform1f(u.u.uT, t); g.uniform1f(u.u.uDt, dt); g.uniform1f(u.u.uE, e);
        g.bindVertexArray(V[k]); g.bindTransformFeedback(g.TRANSFORM_FEEDBACK, tf); g.bindBufferBase(g.TRANSFORM_FEEDBACK_BUFFER, 0, B[1 - k]);
        g.enable(g.RASTERIZER_DISCARD); g.beginTransformFeedback(g.POINTS); g.drawArrays(g.POINTS, 0, n); g.endTransformFeedback(); g.disable(g.RASTERIZER_DISCARD);
        g.bindBufferBase(g.TRANSFORM_FEEDBACK_BUFFER, 0, null); g.bindTransformFeedback(g.TRANSFORM_FEEDBACK, null); k = 1 - k;
        g.viewport(0, 0, c.width, c.height); g.clearColor(0, 0, 0, 0); g.clear(g.COLOR_BUFFER_BIT); g.enable(g.BLEND); g.blendFunc(g.ONE, g.ONE_MINUS_SRC_ALPHA);
        const cs = Math.cos(yw), sn = Math.sin(yw), w = c.width; g.useProgram(r.p); g.uniformMatrix3fv(r.u.uM, false, [cs, 0, sn, 0, 1, 0, -sn, 0, cs]);
        g.uniform2f(r.u.uC, w / 2, w / 2); g.uniform2f(r.u.uRes, w, w); g.uniform1f(r.u.uR, 300); g.uniform1f(r.u.uF, 700); g.uniform1f(r.u.uS, w * 0.3 / 300); g.uniform1f(r.u.uDpr, w / 100);
        g.uniform1f(r.u.uT, t); g.uniform1f(r.u.uE, e); g.uniform1f(r.u.uRbk, mix); g.uniform1f(r.u.uV, v);
        g.bindVertexArray(V[k]); g.drawArrays(g.POINTS, 0, n); g.bindVertexArray(null);
      };
    } catch (x) { console.error("mini", x); return null; }
  };

  // 現在要多「激動」：0 = 平靜一團、1 = 全散開
  function wantEnergy() {
    let e = 0.1;
    try {
      if (typeof hudStatus !== "undefined" && ["thinking", "working", "waiting"].includes(hudStatus)) e = 0.42;
      if (typeof speakingNow !== "undefined" && speakingNow) e = Math.max(e, 0.2 + 0.06 * (E.voice || 0));   // 講話時不要散太開，才看得出外型跟著聲音動
    } catch {}
    return Math.max(e, E.boost);
  }
  // 現在念得多大聲（0～1）：跟著每個音節起伏。音量照最近的最大聲算比例，換聲音、調音量都一樣明顯
  let vPeak = 0.05;
  function voiceStep(dt) {
    let lv = 0;
    try {
      if (typeof speakingNow !== "undefined" && speakingNow) lv = typeof voiceLevel === "function" ? voiceLevel() : typeof playLevel === "function" ? playLevel() : 0;
    } catch {}
    vPeak = Math.max(0.02, vPeak * Math.exp(-dt / 8), lv);
    const x = Math.min(1, lv / (vPeak * 0.8)), v = E.voice || 0;
    E.voice = v + (x - v) * Math.min(1, dt * (x > v ? 15 : 5));   // 上升快、下降慢一點；太快會變成一直抖
    if (E.voice < 0.002) E.voice = 0;
  }
  // 跟 shader 裡一模一樣的 simplex noise：算網路節點要跟著粒子外型動多少
  const fl = Math.floor, m289 = (x) => x - 289 * fl(x / 289), perm = (x) => m289((x * 34 + 1) * x);
  function snoise(x, y, z) {
    const s = (x + y + z) / 3, i = fl(x + s), j = fl(y + s), k = fl(z + s), t = (i + j + k) / 6;
    const x0 = x - i + t, y0 = y - j + t, z0 = z - k + t;
    const gx = x0 >= y0 ? 1 : 0, gy = y0 >= z0 ? 1 : 0, gz = z0 >= x0 ? 1 : 0, lx = 1 - gx, ly = 1 - gy, lz = 1 - gz;
    const ox = [0, Math.min(gx, lz), Math.max(gx, lz), 1], oy = [0, Math.min(gy, lx), Math.max(gy, lx), 1], oz = [0, Math.min(gz, ly), Math.max(gz, ly), 1];
    const ii = m289(i), jj = m289(j), kk = m289(k);
    let out = 0;
    for (let c = 0; c < 4; c++) {
      const cx = x0 - ox[c] + c / 6, cy = y0 - oy[c] + c / 6, cz = z0 - oz[c] + c / 6;
      let m = 0.6 - (cx * cx + cy * cy + cz * cz); if (m <= 0) continue;
      const p = perm(perm(perm(kk + oz[c]) + jj + oy[c]) + ii + ox[c]);
      const q = p - 49 * fl(p / 49), a = fl(q / 7), b = fl(q - 7 * a);
      const px = a * (2 / 7) - 13 / 14, py = b * (2 / 7) - 13 / 14, h = 1 - Math.abs(px) - Math.abs(py), sh = h <= -1e-4 ? -1 : 0;
      const ux = px + (fl(px) * 2 + 1) * sh, uy = py + (fl(py) * 2 + 1) * sh;
      const nrm = 1.79284291400159 - 0.85373472095314 * (ux * ux + uy * uy + h * h);
      m *= m; out += m * m * nrm * (ux * cx + uy * cy + h * cz);
    }
    return 42 * out;
  }
  E._noise = snoise; E._NOISE = NOISE;   // 測試用：確認跟 shader 算出來一樣
  // ---- 粒子現在的外型：每秒約 12 次從 GPU 抽幾千顆的位置回來，算每個方向鼓出多少。
  // 粒子會被流場帶著跑，用公式猜不準（實測相關只有 0.3），所以直接量。用 fence 等 GPU 好了才讀，不會卡畫面 ----
  const SN = 4000, DN = 72, DIR = [], dev = new Float32Array(DN), hit = new Float32Array(SN * 4);
  for (let i = 0; i < DN; i++) { const y = 1 - 2 * (i + 0.5) / DN, a = i * 2.399963, q = Math.sqrt(1 - y * y); DIR.push([q * Math.cos(a), y, q * Math.sin(a)]); }
  const SIZE0 = 0.441;   // 平靜時的平均大小（改流場後重量過：0.4415）
  const FOLLOW = 2.3;    // 節點跟著外型動的倍率：1 = 跟粒子表面一樣多
  let rb = null, fence = null, askAt = 0, gotAt = 0, wantShape = 0, grow = 0;
  E.shapeStep = (now) => {
    if (fence) {
      const st = gl.getSyncParameter(fence, gl.SYNC_STATUS);
      if (st !== gl.SIGNALED) return;
      gl.deleteSync(fence); fence = null;
      gl.bindBuffer(gl.COPY_READ_BUFFER, rb); gl.getBufferSubData(gl.COPY_READ_BUFFER, 0, hit); gl.bindBuffer(gl.COPY_READ_BUFFER, null);
      const w = new Float32Array(DN), v = new Float32Array(DN), n = Math.min(SN, E.n);
      for (let i = 0; i < n; i++) {
        const x = hit[i * 4], y = hit[i * 4 + 1], z = hit[i * 4 + 2], q = x * x + y * y + z * z, k = 1 / Math.sqrt(q || 1e-9);
        for (let d = 0; d < DN; d++) { const D = DIR[d], c = (x * D[0] + y * D[1] + z * D[2]) * k - 0.88; if (c > 0) { w[d] += c; v[d] += c * q * q; } }   // 四次方平均：看的是外緣，不是中間
      }
      let m = 0; for (let d = 0; d < DN; d++) { v[d] = w[d] ? Math.pow(v[d] / w[d], 0.25) : SIZE0; m += v[d] / DN; }
      const a = gotAt ? 1 - Math.exp(-(now - gotAt) / 220) : 1; gotAt = now;
      for (let d = 0; d < DN; d++) dev[d] += (v[d] / m - 1 - dev[d]) * a;
      E._m = m; grow += (Math.max(-0.12, Math.min(0.2, m / SIZE0 - 1)) - grow) * a;
      return;
    }
    if (now - wantShape > 500 || now - askAt < 80) return;   // 沒有網路要帶（手機版、2D）就不用量
    askAt = now;
    if (!rb) { rb = gl.createBuffer(); gl.bindBuffer(gl.COPY_WRITE_BUFFER, rb); gl.bufferData(gl.COPY_WRITE_BUFFER, SN * 16, gl.STREAM_READ); }
    gl.bindBuffer(gl.COPY_READ_BUFFER, buf[cur]); gl.bindBuffer(gl.COPY_WRITE_BUFFER, rb);
    gl.copyBufferSubData(gl.COPY_READ_BUFFER, gl.COPY_WRITE_BUFFER, 0, 0, Math.min(SN, N) * 16);
    gl.bindBuffer(gl.COPY_READ_BUFFER, null); gl.bindBuffer(gl.COPY_WRITE_BUFFER, null);
    fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0); gl.flush();
  };
  const devAt = (x, y, z) => { let w = 0, s = 0; for (let d = 0; d < DN; d++) { const D = DIR[d], c = x * D[0] + y * D[1] + z * D[2] - 0.86; if (c > 0) { w += c; s += c * dev[d]; } } return w ? s / w : 0; };
  // 網路節點的伸縮比例：(x,y,z) = 節點的方向（單位向量）。粒子那一團在這個方向鼓出來，節點就跟著往外；凹進去就往裡
  E.shapeAt = (x, y, z, h = 0.5) => {
    wantShape = performance.now();
    const V = E.voice || 0;
    let f = 0.93 * E.breathAt() * (1 + grow + Math.max(-0.5, Math.min(0.5, FOLLOW * devAt(x, y, z))));   // 0.93：鼓出來時節點還留在粒子裡面
    if (V > 0.003) f *= 1 + V * (0.05 + 0.045 * snoise(x * 2.3, y * 2.3 + (E.t || 0) * 0.9, z * 2.3));
    return f + 0.012 * Math.sin((E._ph || 0) * 44 + h * 40);
  };
  E._devAt = devAt;
  function geom() {   // 中心（螢幕座標）、半徑（圖的單位）、縮放、旋轉矩陣
    if (CFG.geom) return CFG.geom();
    if (E.view && E.mode === "web") { const v = typeof E.view === "function" ? E.view() : E.view; if (v) return { cx: v.cx, cy: v.cy, z: 1, R: v.R, M: null }; }   // mercury 模式：球的位置和大小由版面決定，不跟節點圖
    let cx = innerWidth / 2, cy = innerHeight / 2, z = 1, R = netR, M = null;
    try {
      const core = nodeById("jarvis");
      if (core && Number.isFinite(core.x)) {
        const g = G.graph2ScreenCoords(core.x, core.y); cx = g.x; cy = g.y; z = G.zoom();
        const now = performance.now();
        if (now - lastNet > 700) {   // 2D：網路的大小 = 離核心最遠的節點
          lastNet = now; let m = 0;
          for (const n of data.nodes) if (Number.isFinite(n.x) && !hidden.has(n.type)) m = Math.max(m, Math.hypot(n.x - core.x, n.y - core.y));
          netR += (Math.max(160, m) - netR) * 0.5;
        }
      }
      const s = window._sph;
      if (s && s.on && s.M) { M = s.M; R = s.R * 1.02; } else R = netR;
    } catch {}
    return { cx, cy, z, R, M };
  }

  function step(t, dt) {   // 用 transform feedback 在 GPU 上推進一步
    gl.useProgram(pU.p);
    gl.uniform1f(pU.u.uT, t); gl.uniform1f(pU.u.uDt, dt); gl.uniform1f(pU.u.uE, E.energy);
    gl.bindVertexArray(vao[cur]);
    gl.bindTransformFeedback(gl.TRANSFORM_FEEDBACK, tfo);
    gl.bindBufferBase(gl.TRANSFORM_FEEDBACK_BUFFER, 0, buf[1 - cur]);
    gl.enable(gl.RASTERIZER_DISCARD);
    gl.beginTransformFeedback(gl.POINTS); gl.drawArrays(gl.POINTS, 0, E.n); gl.endTransformFeedback();
    gl.disable(gl.RASTERIZER_DISCARD);
    gl.bindBufferBase(gl.TRANSFORM_FEEDBACK_BUFFER, 0, null);
    gl.bindTransformFeedback(gl.TRANSFORM_FEEDBACK, null);
    gl.bindVertexArray(null);
    cur = 1 - cur;
  }
  E._sim = (n, dt = 1 / 60) => { const t = (performance.now() - t0) / 1000; for (let i = 0; i < n; i++) step(t + i * dt, dt); t0 -= n * dt * 1000; };   // 測試用：快轉
  function frame() {
    raf = requestAnimationFrame(frame);
    if (!E.on) return;
    const now = performance.now(), dt = Math.min(0.05, (now - last) / 1000), t = (now - t0) / 1000; last = now;
    E.t = t; voiceStep(dt);
    E.energy += (wantEnergy() - E.energy) * Math.min(1, dt * 1.6);
    // 呼吸：平靜時約 9 秒一次，在想／在講時變快變深
    E._ph = (E._ph || 0) + dt / (9.0 - 3.0 * Math.min(1, E.energy));
    E._amp = 0.07 + 0.05 * Math.min(1, E.energy);
    const d = Math.min(2, devicePixelRatio || 1), g = geom();
    let M = g.M;
    if (!M) { yaw += dt * 0.06; const c = Math.cos(yaw), s = Math.sin(yaw); M = [[c, 0, s], [0, 1, 0], [-s, 0, c]]; }
    rbkMix += ((document.documentElement.classList.contains("rbk") ? 1 : 0) - rbkMix) * Math.min(1, dt * 4);   // Rebekah 模式：橘的那一半慢慢變淡紫
    const mx = (a, b) => Math.round(a + (b - a) * rbkMix);
    // mercury：神經網不轉；訊號一直在神經元之間傳，所以一直畫，只是每秒最多 30 張（web.js 的 still）
    const wq = E.merc && E.mode === "web" ? E._webI : null;
    let talk = E.voice > 0.04; try { if (typeof speakingNow !== "undefined" && speakingNow) talk = true; } catch {}   // Jarvis 在講話
    if (wq && wq.still && wq.still({ g, d, e: E.energy, v: E.voice, talk, rbk: rbkMix, W: cv.width, H: cv.height, now })) return;
    if (!wq && E._webI) E._webI.dirty = true;
    // 背景：純黑、星星、中心一點光
    bctx.fillStyle = E.merc ? "#0a0a0a" : "#000"; bctx.fillRect(0, 0, bg.width, bg.height);
    if (!E.merc) { if (starImg) bctx.drawImage(starImg, 0, 0); sky(now, t, dt); }   // mercury 模式：純黑底，沒有星空和流星
    const rp = g.R * g.z * d, gr = bctx.createRadialGradient(g.cx * d, g.cy * d, 0, g.cx * d, g.cy * d, rp * 1.25);
    gr.addColorStop(0, `rgba(${mx(255, 170)},${mx(150, 125)},${mx(50, 255)},${0.07 + 0.06 * E.energy + 0.06 * E.voice})`); gr.addColorStop(0.5, `rgba(${mx(255, 130)},${mx(110, 80)},${mx(20, 255)},${0.025 + 0.03 * E.energy})`); gr.addColorStop(1, "rgba(0,0,0,0)");
    let web = null;
    if (E.mode === "web" && E._web) { try { web = E._webI || (E._webI = E._web(gl, prog)); } catch (x) { console.error("web", x); E._web = null; E.mode = ""; document.documentElement.classList.remove("webmode"); } }   // 開不起來就回到粒子，不要每一格都再試
    if (!web) { bctx.fillStyle = gr; bctx.fillRect(0, 0, bg.width, bg.height); }
    gl.viewport(0, 0, cv.width, cv.height);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    if (web) { web.draw({ g, M, t, dt, d, bctx, W: cv.width, H: cv.height, rbk: rbkMix, e: E.energy, v: E.voice, merc: !!E.merc, talk }); return; }
    // 粒子
    step(t, dt);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);   // 蓋上去而不是相加：橘加紫會變粉白
    gl.useProgram(pR.p);
    gl.uniformMatrix3fv(pR.u.uM, false, [...M[0], ...M[1], ...M[2]]);
    gl.uniform2f(pR.u.uC, g.cx * d, g.cy * d); gl.uniform2f(pR.u.uRes, cv.width, cv.height);
    gl.uniform1f(pR.u.uR, g.R * E.breathAt()); gl.uniform1f(pR.u.uF, 700); gl.uniform1f(pR.u.uS, g.z * d); gl.uniform1f(pR.u.uDpr, d);
    gl.uniform1f(pR.u.uT, t); gl.uniform1f(pR.u.uE, E.energy); gl.uniform1f(pR.u.uRbk, rbkMix); gl.uniform1f(pR.u.uV, E.voice);
    gl.bindVertexArray(vao[cur]); gl.drawArrays(gl.POINTS, 0, E.n);
    gl.bindVertexArray(null);
    E.shapeStep(now);
  }

  // 呼吸波形：-1～1，吸氣快、吐氣慢
  const wave = (ph) => { const x = ph - Math.floor(ph); const v = x < 0.42 ? 0.5 - 0.5 * Math.cos(Math.PI * x / 0.42) : 0.5 + 0.5 * Math.cos(Math.PI * (x - 0.42) / 0.58); return v * 2 - 1; };
  // 粒子團的大小：跟著網路中段一起脹縮
  E.breathAt = () => 1 + (E._amp || 0.04) * wave((E._ph || 0) - 0.3);
  // 一條連線的伸縮比例：dep = 第幾層（越外面越晚吸氣，一波一波往外傳）；h = 每條線自己一點點不同步，看起來比較像活的
  E.linkAt = (dep = 1, h = 0.5) => {
    const ph = E._ph || 0;
    return 1 + (0.28 + 0.17 * Math.min(1, E.energy)) * wave(ph - dep * 0.16 - h * 0.08) + 0.04 * Math.sin(ph * 7.0 + h * 40.0);   // 平常 ±28%，在想／在講 ±45%
  };
  E.set = (on) => {
    if (on && !E.ok) { try { init(); } catch (e) { console.error("entity", e); E.ok = false; return false; } }
    E.on = !!on && E.ok;
    for (const c of [bg, cv]) if (c) c.style.display = E.on ? "block" : "none";
    if (E.on && !raf) { last = performance.now(); frame(); }
    return E.on;
  };

  // ---------- 系統檢查：粒子全散開、清單一項一項出現，最後「All clear.」；字都是粒子化消失 ----------
  let ckBusy = false;
  function ui() {
    if (document.getElementById("sysck")) return;
    const st = document.createElement("style");
    st.textContent = `#sysck{position:fixed;z-index:25;width:230px;font:11px/1.55 var(--mono, monospace);color:#cfe9ef;pointer-events:none;opacity:0;transition:opacity .3s;
      transform-origin:0 0;user-select:none;touch-action:none}
      #sysck.on{opacity:1;pointer-events:auto;cursor:default}#sysck.adj{outline:1px dashed rgba(var(--ac),.45);outline-offset:6px}#sysck h4{margin:0 0 1px;font:700 12px var(--scifi, monospace);letter-spacing:.18em;color:var(--hot);text-shadow:0 0 8px rgba(var(--ac),.6)}
      #sysck .sub{color:#7f98a6;margin-bottom:6px}
      #sysck .it{display:flex;gap:8px;opacity:0;transform:translateX(-10px);filter:blur(3px);transition:opacity .35s,transform .35s,filter .35s;white-space:nowrap;overflow:hidden}
      #sysck .it.in{opacity:1;transform:none;filter:none}#sysck .ic{width:12px;text-align:center;font-weight:700}
      #sysck .ok .ic{color:#5fe3d2}#sysck .warn .ic{color:#f5c04a}#sysck .fail .ic{color:#ff5c5c}#sysck .skip{opacity:.45!important}
      #sysck .dt{color:#7f98a6;overflow:hidden;text-overflow:ellipsis}
      #sysCap{position:fixed;z-index:25;transform:translate(-50%,0);font-weight:700;font-family:var(--scifi, monospace);letter-spacing:.2em;color:var(--ac2);white-space:nowrap;
      text-shadow:0 0 8px rgba(var(--acc),.9),0 0 22px rgba(var(--acb),.55);pointer-events:none;opacity:0;transition:opacity .6s;user-select:none;touch-action:none}
      #sysCap.on{opacity:1;pointer-events:auto;cursor:default}#sysCap.adj{outline:1px dashed rgba(var(--ac),.5);outline-offset:6px}`;
    document.head.append(st);
    const p = document.createElement("div"); p.id = "sysck"; document.body.append(p);
    const c = document.createElement("div"); c.id = "sysCap"; c.title = "拖曳＝調位置，滾輪＝調大小（會記住）"; document.body.append(c);
    capCtl(c); listCtl(p); p.title = "拖曳＝調位置，滾輪＝調大小（會記住）";
  }
  // 字粒子化：把元素裡的每段字照原本的位置、顏色畫到畫布上取樣，變成一顆顆粒子往上飄散、淡出
  function dissolve(els, spread = 500) {
    const d = Math.min(2, devicePixelRatio || 1), leaves = [];
    for (const el of els) for (const n of [el, ...el.querySelectorAll("*")]) {
      const txt = [...n.childNodes].filter((c) => c.nodeType === 3).map((c) => c.textContent).join("").trim();
      if (!txt) continue;
      const r = n.getBoundingClientRect(); if (!r.width) continue;
      const cs = getComputedStyle(n); leaves.push({ txt, r, cs });
    }
    if (!leaves.length) { els.forEach((e) => e.classList.remove("on")); return; }
    let L = Infinity, T = Infinity, Rr = -Infinity, B = -Infinity;
    for (const { r } of leaves) { L = Math.min(L, r.left); T = Math.min(T, r.top); Rr = Math.max(Rr, r.right); B = Math.max(B, r.bottom); }
    L -= 6; T -= 6; const w = Math.ceil(Rr - L + 12), h = Math.ceil(B - T + 12);
    const off = document.createElement("canvas"); off.width = w * d; off.height = h * d;
    const o = off.getContext("2d"); o.scale(d, d); o.textBaseline = "middle";
    for (const { txt, r, cs } of leaves) {
      o.font = cs.font; o.fillStyle = cs.color; if ("letterSpacing" in o) o.letterSpacing = cs.letterSpacing;
      o.save(); o.beginPath(); o.rect(r.left - L, r.top - T, r.width + 2, r.height); o.clip();
      o.fillText(txt, r.left - L + parseFloat(cs.paddingLeft || 0), r.top - T + r.height / 2); o.restore();
    }
    const img = o.getImageData(0, 0, off.width, off.height).data, P = [], step = Math.max(1, Math.round(d * 1.1));
    for (let y = 0; y < off.height; y += step) for (let x = 0; x < off.width; x += step) {
      const k = (y * off.width + x) * 4; if (img[k + 3] < 100) continue;
      P.push({ x: L + x / d, y: T + y / d, c: [img[k], img[k + 1], img[k + 2]], vx: (Math.random() - 0.5) * 0.6, vy: -0.2 - Math.random() * 0.7, life: 1,
        dl: Math.random() * 300 + (x / off.width) * spread * 0.6 + (y / off.height) * spread * 0.4, s: 0.8 + Math.random() * 1.2 });
    }
    const c = document.createElement("canvas"); c.width = innerWidth * d; c.height = innerHeight * d;
    Object.assign(c.style, { position: "fixed", inset: "0", width: "100%", height: "100%", pointerEvents: "none", zIndex: 26 });
    document.body.append(c); const x = c.getContext("2d"); x.scale(d, d);
    for (const e of els) { e.style.transition = "none"; e.style.opacity = "0"; e.classList.remove("on"); setTimeout(() => { e.style.transition = ""; e.style.opacity = ""; }, 60); }
    const t0 = performance.now(); let lt = t0;
    (function tick(now) {
      const dt = Math.min(50, now - lt) / 16.7, el2 = now - t0; lt = now;
      x.clearRect(0, 0, innerWidth, innerHeight); x.globalCompositeOperation = "lighter"; let alive = 0;
      for (const p of P) {
        if (el2 >= p.dl) { p.vx += (Math.random() - 0.5) * 0.12 * dt; p.vy -= 0.012 * dt; p.x += p.vx * dt; p.y += p.vy * dt; p.life -= 0.012 * dt; }
        if (p.life <= 0) continue; alive++;
        x.fillStyle = `rgba(${p.c[0]},${p.c[1]},${p.c[2]},${p.life * 0.9})`; x.fillRect(p.x, p.y, p.s, p.s);
      }
      if (alive && el2 < 7000) requestAnimationFrame(tick); else c.remove();
    })(t0);
  }
  // 「All clear.」的位置和大小：上下拖曳調高度、滾輪調大小，記在 localStorage
  // 位置記成「視窗的百分比」，不跟關係圖的縮放、移動走（以前照圖的大小算，每次出現的地方都不一樣）；沒調過＝圓環正下方
  const CAPK = "jarvis_cap2";
  let cap = { x: null, y: null, fs: 17 }, capTimer = 0, capDue = 0;
  try { cap.fs = JSON.parse(localStorage.getItem("jarvis_cap") || "{}").fs || 17; Object.assign(cap, JSON.parse(localStorage.getItem(CAPK) || "{}")); } catch {}
  function capPlace(el) {
    el.style.fontSize = cap.fs + "px";
    let x = innerWidth / 2, y = innerHeight * 0.7;
    if (Number.isFinite(cap.x) && Number.isFinite(cap.y)) { x = cap.x * innerWidth; y = cap.y * innerHeight; }
    else { const h = document.getElementById("hud"), r = h && h.getBoundingClientRect(); if (r && r.width) { x = r.left + r.width / 2; y = r.bottom + 10; } }
    const half = el.offsetWidth / 2 + 8;
    el.style.left = Math.max(half, Math.min(innerWidth - half, x)) + "px";
    el.style.top = Math.max(8, Math.min(innerHeight - cap.fs * 2, y)) + "px";
  }
  function capArm(el, ms) { clearTimeout(capTimer); capDue = ms; capTimer = setTimeout(() => { el.classList.remove("adj"); dissolve([el]); }, ms); }
  function capCtl(el) {
    let drag = null;
    el.addEventListener("pointerenter", () => { if (el.classList.contains("on")) { clearTimeout(capTimer); el.classList.add("adj"); } });
    el.addEventListener("pointerleave", () => { if (el.classList.contains("on") && !drag) capArm(el, 2200); });
    el.addEventListener("pointerdown", (e) => { e.preventDefault(); el.setPointerCapture(e.pointerId); const r = el.getBoundingClientRect(); drag = { x: e.clientX - r.left - r.width / 2, y: e.clientY - r.top }; el.classList.add("lifted"); });
    el.addEventListener("pointermove", (e) => {
      if (!drag) return;
      cap.x = (e.clientX - drag.x) / innerWidth; cap.y = (e.clientY - drag.y) / innerHeight; capPlace(el);
    });
    const end = () => { el.classList.remove("lifted"); if (!drag) return; drag = null; localStorage.setItem(CAPK, JSON.stringify(cap)); };
    el.addEventListener("pointerup", end); el.addEventListener("pointercancel", end);
    el.addEventListener("dblclick", () => { cap.x = cap.y = null; localStorage.setItem(CAPK, JSON.stringify(cap)); capPlace(el); });   // 雙擊＝回到圓環正下方
    el.addEventListener("wheel", (e) => { e.preventDefault(); cap.fs = Math.max(10, Math.min(48, cap.fs * (e.deltaY < 0 ? 1.08 : 1 / 1.08))); capPlace(el); localStorage.setItem(CAPK, JSON.stringify(cap)); }, { passive: false });
  }
  // 清單的位置和大小：拖曳搬位置、滾輪縮放，記在 localStorage（沒調過＝放在 JARVIS 圓環左邊）
  const LSTK = "jarvis_sysck";
  let lst = null, lstTimer = 0, lstDone = null;
  try { lst = JSON.parse(localStorage.getItem(LSTK) || "null"); } catch {}
  function listPlace(box) {
    const sc = (lst && lst.s) || 1; box.style.transform = `scale(${sc})`;
    if (lst && Number.isFinite(lst.x)) {
      box.style.left = Math.max(0, Math.min(innerWidth - 60, lst.x)) + "px"; box.style.top = Math.max(0, Math.min(innerHeight - 40, lst.y)) + "px"; return;
    }
    const g = geom(), rr = g.R * g.z;
    const hr = (document.getElementById("hud") || document.body).getBoundingClientRect();
    Object.assign(box.style, hr.width ? { left: Math.max(10, hr.left - 250 * sc) + "px", top: Math.max(10, hr.top) + "px" }
      : { left: Math.min(innerWidth - 240, g.cx + rr * 0.95 + 24) + "px", top: Math.max(10, g.cy - rr * 0.6) + "px" });
  }
  function listArm(box, ms, done) { clearTimeout(lstTimer); if (done) lstDone = done; lstTimer = setTimeout(() => { box.classList.remove("adj"); const f = lstDone; lstDone = null; dissolve([box], 900); f && f(); }, ms); }
  function listCtl(box) {
    let drag = null;
    const save = () => localStorage.setItem(LSTK, JSON.stringify(lst));
    box.addEventListener("pointerenter", () => { if (box.classList.contains("on") && lstDone) { clearTimeout(lstTimer); box.classList.add("adj"); } });
    box.addEventListener("pointerleave", () => { if (box.classList.contains("on") && lstDone && !drag) listArm(box, 2200); });
    box.addEventListener("pointerdown", (e) => { e.preventDefault(); box.setPointerCapture(e.pointerId); const r = box.getBoundingClientRect(); drag = { x: e.clientX - r.left, y: e.clientY - r.top }; box.classList.add("adj", "lifted"); });
    box.addEventListener("pointermove", (e) => { if (!drag) return; lst = Object.assign(lst || {}, { x: e.clientX - drag.x, y: e.clientY - drag.y }); listPlace(box); });
    const end = () => { box.classList.remove("lifted"); if (!drag) return; drag = null; save(); };
    box.addEventListener("pointerup", end); box.addEventListener("pointercancel", end);
    box.addEventListener("dblclick", () => { lst = null; localStorage.removeItem(LSTK); listPlace(box); });   // 雙擊＝回到預設
    box.addEventListener("wheel", (e) => {
      e.preventDefault(); const r = box.getBoundingClientRect();
      lst = Object.assign(lst || {}, { x: r.left, y: r.top, s: Math.max(0.6, Math.min(2.2, ((lst && lst.s) || 1) * (e.deltaY < 0 ? 1.07 : 1 / 1.07))) });
      listPlace(box); save();
    }, { passive: false });
  }
  function showCap(text, ms) { ui(); const el = document.getElementById("sysCap"); el.textContent = text; capPlace(el); el.classList.add("on"); capArm(el, ms); }
  let lastItems = null;
  E.previewCaption = () => {   // 右鍵「系統檢查」：叫出清單和字來調位置大小（不會真的檢查）
    if (ckBusy) return; ui();
    const box = document.getElementById("sysck"), items = lastItems || [["Google auth", "ok"], ["Voice models", "ok"], ["Host server3", "ok"], ["Disk", "warn"], ["Claude quota", "ok"]].map(([name, status]) => ({ name, status, detail: "preview" }));
    box.innerHTML = `<h4>SYSTEM CHECK</h4><div class="sub">preview · 拖曳搬、滾輪縮放、雙擊回預設</div>` + items.map((it) =>
      `<div class="it in ${it.status}"><span class="ic">${{ ok: "✓", warn: "!", fail: "✗", skip: "–" }[it.status] || "?"}</span><span>${it.name.replace(/</g, "&lt;")}</span><span class="dt">${(it.detail || "").replace(/</g, "&lt;")}</span></div>`).join("");
    listPlace(box); box.classList.add("on"); listArm(box, 6000, () => {});
    showCap("All clear.", 6000);
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  E.systemCheck = async () => {
    if (ckBusy) return null;
    ckBusy = true; ui();
    const box = document.getElementById("sysck");
    clearTimeout(lstTimer); lstDone = null; listPlace(box);
    box.innerHTML = `<h4>SYSTEM CHECK</h4><div class="sub">running…</div>`;
    box.classList.add("on");
    E.boost = 1;
    let d = null;
    try { const r = await fetch("/api/system_check"); if (r.ok) d = await r.json(); } catch {}
    const items = (d && d.items) || [{ name: "System check", status: "fail", detail: "伺服器沒有回應" }];
    const sub = box.querySelector(".sub");
    let n = 0;
    for (const it of items) {   // 一項一項出現
      const row = document.createElement("div"); row.className = "it " + it.status; row.title = it.detail || "";
      row.innerHTML = `<span class="ic">${{ ok: "✓", warn: "!", fail: "✗", skip: "–" }[it.status] || "?"}</span><span>${it.name.replace(/</g, "&lt;")}</span><span class="dt">${(it.detail || "").replace(/</g, "&lt;")}</span>`;
      box.append(row); await sleep(40); row.classList.add("in");
      sub.textContent = `${++n} of ${items.length} checked`;
      await sleep(300);
    }
    lastItems = items;
    const bad = items.filter((x) => x.status === "fail" || x.status === "warn");
    await sleep(400);
    E.boost = 0;   // 慢慢收回成一團
    showCap(bad.length ? `${bad.length} item${bad.length > 1 ? "s" : ""} need attention.` : "All clear.", 4200);
    await new Promise((res) => listArm(box, bad.length ? 6000 : 2200, res));   // 清單不留太久（有問題的多留一下；滑鼠停在上面就先不消失）
    ckBusy = false;
    return { items, bad };
  };
})();
