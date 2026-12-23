// 神經網模式（主人給的參考影片，2026-12-22）：中間不是粒子，而是一顆細白線織成的球。
// 主人 2026-12-23 的說明：圓圈是神經元，線是神經元之間的連線，訊號沿著線從一個神經元傳到下一個 —— 不是一張不會動的圖。
// 所以這是一張真的網：每條線的兩頭都接在神經元上。一個神經元放電 → 訊號沿著線跑到另一頭 → 那個神經元亮一下，再往它別的線傳下去。
// 沒事的時候只有零星幾個訊號慢慢走；在想／在做事的時候訊號多、跑得快；講話時（mercury）跑到球邊的訊號會接著往外射出去。
// 訊號怎麼傳在這裡算（step），每一格把「每條線的訊號走到哪、每個神經元多亮」寫進一張小貼圖，shader 照著畫。
// mercury 模式（主人 2026-12-23）：球外面不畫圈，線改成一股一股繞著球纏的毛線（一團毛線球的感覺）；規則一樣——線還是神經元之間的連線，訊號沿著線走。
// 兩種樣子各有一張自己的網（net(false) = 原本的神經網，net(true) = 毛線球），用到才做。
// 掛在 entity.js 底下：能量（在想／在做）和音量（在講話）共用。線畫成有寬度的四邊形（邊緣淡出），不然 WebGL 的 1px 線會有鋸齒。
(() => {
  const E = window.ENTITY; if (!E) return;
  const VS = `#version 300 es
precision highp float;
layout(location=0) in vec3 aP;   // 這個頂點在球裡的位置（1 = 球面）
layout(location=1) in vec3 aQ;   // 同一段線的另一頭（算線的方向用）
layout(location=2) in vec4 aI;   // x = 沿著整條線的位置 0～1、z = 亮度、w = 往線的哪一側推（±1）；圓圈：w = 0 是線中間的神經元、2 是線兩頭的神經元
layout(location=3) in vec2 aE;   // x = 第幾條線（-1 = 這條線不傳訊號）、y = 線有多長；兩頭的神經元：x = 第幾個神經元、y = 大小
uniform mat3 uM; uniform vec2 uC, uRes; uniform float uR, uF, uS, uDpr, uV, uMq, uPt, uTail, uK; uniform highp sampler2D uSig;   // uMq = 1：mercury（平面）；uK = 球畫得多大（1 = 大，球小的時候訊號要細一點、暗一點才不會糊成一團）
out float vA; out float vS; out float vX; out vec2 vH;
vec2 scr(vec3 p, out float k, out float z){ vec3 q = p*uM; z = q.z; k = uF/(uF + q.z*uR); return uC + q.xy*uR*k*uS; }
// 這條線上現在的訊號：r = 訊號的頭走到哪（0～1 多一點；沒有訊號是負的）、g = 方向（1 = 從尾走回頭）、b = 強度
vec4 sig(){ return texelFetch(uSig, ivec2(int(aE.x + 0.5), 0), 0); }
void main(){
  float k, z, k2, z2; vec2 s = scr(aP, k, z), s2 = scr(aQ, k2, z2);
  float depth = mix(clamp(0.66 - 0.5*z, 0.16, 1.0), 0.8, uMq);   // 轉到後面的暗一點，看得出是一顆球（mercury 是平面：全部一樣亮）
  vA = aI.z * depth * (0.5 + 0.12*uV); vS = aI.w; vX = 0.0; vH = vec2(-1.0, 0.0);
  if (uPt > 0.0) {   // 神經元：g = 現在多亮（剛被訊號打到 = 1，之後慢慢暗下來）
    float g = 0.0, sz = 0.8;
    if (aI.w > 1.0) { g = texelFetch(uSig, ivec2(int(aE.x + 0.5), 1), 0).r; sz = aE.y; }
    else { vec4 sg = sig(); float d = (sg.r - (sg.g > 0.5 ? 1.0 - aI.x : aI.x)) * aE.y; if (sg.r >= 0.0 && d >= 0.0) g = exp(-d/(uTail*1.6)) * sg.b; }   // 線中間的：訊號的頭經過它的時候亮
    vH = vec2(g * (depth + 0.2) * (0.6 + 0.4*uK), 0.0);
    gl_PointSize = uPt * sz * k * uDpr * (1.0 + 0.45*g);
  } else {
    float pv = 0.0;
    if (aE.x >= 0.0) {
      vec4 sg = sig(); vX = (sg.g > 0.5 ? 1.0 - aI.x : aI.x) * aE.y;   // 從訊號出發的那一頭量過來的距離
      if (sg.r >= 0.0) { vH = vec2(sg.r * aE.y, sg.b * (depth + 0.2) * (0.55 + 0.45*uK)); float d = vH.x - vX; pv = smoothstep(-0.03, 0.0, d) * exp(-max(d, 0.0)/uTail) * sg.b; }
    }
    vec2 dir = s2 - s; float len = length(dir); vec2 nrm = len > 1e-4 ? vec2(-dir.y, dir.x)/len : vec2(0.0);
    s += nrm * aI.w * (0.7 + 0.7*aI.z) * uDpr * k * (1.0 + 0.8*pv*uK);   // 訊號經過的那一小段粗一點
  }
  gl_Position = vec4(s.x/uRes.x*2.0-1.0, 1.0-s.y/uRes.y*2.0, 0.0, 1.0);
}`;
  const FS = `#version 300 es
precision highp float;
in float vA; in float vS; in float vX; in vec2 vH; uniform vec3 uCol; uniform float uPt, uTail; out vec4 o;
void main(){
  float a;
  if (uPt > 0.0) { float r = length(gl_PointCoord - 0.5)*2.0, disc = 1.0 - smoothstep(0.82, 1.0, r); a = vA * disc * smoothstep(0.38, 0.6, r) + vH.x * disc * 1.2; }   // 神經元：空心的小圈；放電時整顆亮起來
  else {   // 線：平常很淡；訊號是一個亮的頭拖著一小段尾巴（一個像素一個像素算，走起來才順）
    float d = vH.x - vX, p = vH.x < 0.0 ? 0.0 : smoothstep(-0.012, 0.0, d) * exp(-max(d, 0.0)/uTail);
    a = (vA + p * vH.y * 1.5) * (1.0 - smoothstep(0.35, 1.0, abs(vS)));
  }
  o = vec4(uCol*a, a);
}`;

  E._web = (gl, prog) => {
    const P = prog(VS, FS, null, gl), rnd = Math.random;
    const unit = () => { const y = rnd() * 2 - 1, a = rnd() * 6.2832, q = Math.sqrt(1 - y * y); return [q * Math.cos(a), y, q * Math.sin(a)]; };
    const nrm = (v) => { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l]; };
    const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    const near = (c, sp) => nrm([c[0] + (rnd() - 0.5) * sp, c[1] + (rnd() - 0.5) * sp, c[2] + (rnd() - 0.5) * sp]);
    const far = (a) => { let b; do b = unit(); while (dot(a, b) < -0.75); return b; };   // 不要選到正對面：中間那一點方向不定
    // mercury：球不轉、平面，固定一個角度（側一點、往下看一點）。pj = 球裡的一點在這個角度下畫在哪（跟 shader 的 scr() 一樣，沒有遠近）
    const MQ = (() => { const a = 0.62, b = 0.34, ca = Math.cos(a), sa = Math.sin(a), cb = Math.cos(b), sb = Math.sin(b); return [[ca, 0, sa], [sb * sa, cb, -sb * ca], [-cb * sa, sb, cb * ca]]; })();
    const pj = (p) => [dot(p, MQ[0]), dot(p, MQ[1])];

    const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const TAIL = 0.075, TW = 1024;   // TAIL：訊號的尾巴多長（球半徑 = 1）；TW：貼圖一排幾格（一張網最多這麼多條線、這麼多個神經元）

    function net(yarn) {   // 一張網：yarn = 毛線球（mercury），不然是原本的神經網
    // ---- 網：神經元（NEU）和連線（EDG）----
    const V = [], PT = [], NEU = [], EDG = [];
    const vtx = (p, q, t, b, sd, id, len) => V.push(p[0], p[1], p[2], q[0], q[1], q[2], t, 0, b, sd, id, len);
    // 一段線 = 兩個三角形。每個頂點都帶「另一頭」，shader 才知道往哪邊推出寬度
    const quad = (p, q, t0, t1, b, id, len) => { vtx(p, q, t0, b, -1, id, len); vtx(p, q, t0, b, 1, id, len); vtx(q, p, t1, b, 1, id, len); vtx(q, p, t1, b, 1, id, len); vtx(q, p, t1, b, -1, id, len); vtx(p, q, t0, b, -1, id, len); };
    // 一個神經元：d = 方向、r = 離球心多遠（1 = 球面）、sz = 圓圈大小、hub = 是不是光纖束的中心
    const neu = (d, r = 1, sz = 1, hub = 0) => { const p = [d[0] * r, d[1] * r, d[2] * r]; return NEU.push({ d, p, p2: pj(p), r, sz, hub, ed: [], gl: 0, rf: 0 }) - 1; };
    // 一條線：從神經元 i 接到神經元 j，中間往球心彎多少（bow：0 = 貼著球面的弧、越大越往裡面穿）；mid = 線中間再放幾個神經元
    function link(i, j, bow, bright, seg, mid = 0) {
      const A = NEU[i], B = NEU[j], a = A.d, b = B.d, pts = [];
      for (let k = 0; k <= seg; k++) {
        const t = k / seg, d = nrm([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]), r = (A.r + (B.r - A.r) * t) * (1 - bow * Math.sin(Math.PI * t));
        pts.push([d[0] * r, d[1] * r, d[2] * r]);
      }
      wire(i, j, pts, bright, mid);
    }
    // 一條線，照給的點走（pts 的頭尾就是兩個神經元的位置）
    function wire(i, j, pts, bright, mid = 0) {
      const A = NEU[i], B = NEU[j], id = EDG.length, seg = pts.length - 1; let len = 0;
      for (let k = 1; k <= seg; k++) len += Math.hypot(pts[k][0] - pts[k - 1][0], pts[k][1] - pts[k - 1][1], pts[k][2] - pts[k - 1][2]);
      for (let k = 0; k < seg; k++) quad(pts[k], pts[k + 1], k / seg, (k + 1) / seg, bright, id, len);
      for (let m = 1; m <= mid; m++) { const k = Math.round(m / (mid + 1) * seg), p = pts[k]; PT.push(p[0], p[1], p[2], p[0], p[1], p[2], k / seg, 0, 0.95, 0, id, len); }
      const a2 = pj(pts[0]), a1 = pj(pts[1]), b2 = pj(pts[seg]), b1 = pj(pts[seg - 1]);   // 兩頭在畫面上的方向（訊號到了球邊要往外射的時候用）
      EDG.push({ a: i, b: j, len, ta: [a2[0] - a1[0], a2[1] - a1[1]], tb: [b2[0] - b1[0], b2[1] - b1[1]] }); A.ed.push(id); B.ed.push(id);
    }
    // 從 pool 裡挑一個接得上 i 的神經元：不要正對面（線中間方向不定），也不要太近
    const pick = (i, pool, hi = 0.93) => { for (let n = 0; n < 40; n++) { const j = pool[Math.floor(rnd() * pool.length)], c = dot(NEU[i].d, NEU[j].d); if (j !== i && c > -0.75 && c < hi) return j; } return -1; };
    const any = (pool) => pool[Math.floor(rnd() * pool.length)];
    if (yarn) {
      // 一團毛線：線一圈一圈繞著球纏。一「束」是同一段線連續繞的幾圈：幾乎平行，在球的兩頭收攏；束跟束方向都不一樣，外面一層、裡面還有幾層。
      // 每一圈上隔一段放一個神經元，圈跟圈交會的地方共用同一個神經元 —— 訊號就能從這一股跳到另一股。
      const TAU = 6.2832;
      const strand = (ax, r, bright, band) => {
        const u = nrm(cross(ax, Math.abs(ax[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0])), v = cross(ax, u), a0 = rnd() * TAU, full = rnd() < 0.4, span = full ? TAU : 3.0 + rnd() * 2.8;
        const at = (a) => [u[0] * Math.cos(a) + v[0] * Math.sin(a), u[1] * Math.cos(a) + v[1] * Math.sin(a), u[2] * Math.cos(a) + v[2] * Math.sin(a)];
        const cand = [];   // 別束的神經元剛好在這一圈旁邊的：拿來共用
        for (let i = 0; i < NEU.length; i++) { const N = NEU[i]; if (N.band === band || Math.abs(N.r - r) > 0.035 || Math.abs(dot(N.d, ax)) > 0.035) continue; const a = ((Math.atan2(dot(N.d, v), dot(N.d, u)) - a0) % TAU + TAU) % TAU; if (a <= span) cand.push([a, i]); }
        const nodes = [], end = full ? TAU - 0.55 : span;
        for (let a = full ? rnd() * 0.4 : 0; ; a += 1.1 + rnd() * 0.6) {
          const last = !full && a >= end - 0.45; if (last) a = end;
          const c = cand.find(([ca, ci]) => Math.abs(ca - a) < 0.26 && !nodes.includes(ci));
          if (c && rnd() < 0.85) nodes.push(c[1]); else { const n = neu(at(a0 + a), r, 0.55 + rnd() * 0.28); NEU[n].band = band; nodes.push(n); }
          if (last || a + 1.1 > end) break;
        }
        const lay = () => (rnd() - 0.5) * 0.05;   // 每一段鬆緊不一樣：有的貼著球、有的鼓出來一點（毛線不是鋼絲）
        for (let k = 1; k < nodes.length; k++) link(nodes[k - 1], nodes[k], lay(), bright, 20, 0);
        if (full && nodes.length > 2) link(nodes[nodes.length - 1], nodes[0], lay(), bright, 20, 0);
      };
      const NB = 14, ph0 = rnd() * TAU;
      for (let b = 0; b < NB; b++) {
        // 每一束繞的方向平均分開（不然會有一邊沒纏到，看起來不像一顆球），再各自歪一點
        const z = (b + 0.5) / NB, q = Math.sqrt(1 - z * z), ph = ph0 + b * 2.39996, ax = nrm([q * Math.cos(ph) + (rnd() - 0.5) * 0.25, q * Math.sin(ph) + (rnd() - 0.5) * 0.25, z + (rnd() - 0.5) * 0.25]);
        const pole = nrm(cross(ax, unit())), side = cross(pole, ax);   // 這一束的每一圈都經過 ±pole（收攏的地方）
        const outer = b % 3 !== 2, rb = outer ? 0.965 + rnd() * 0.06 : 0.92 - rnd() * 0.2, n = 6 + Math.floor(rnd() * 4), gap = 0.02 + rnd() * 0.014, br = outer ? 0.42 + rnd() * 0.26 : 0.28 + rnd() * 0.16;   // 外面十束（輪廓有點凹凸）、裡面四束暗一點
        for (let k = 0; k < n; k++) {
          const o = (k - (n - 1) / 2) * gap + (rnd() - 0.5) * 0.008, c = Math.cos(o), sn = Math.sin(o);
          strand(nrm([ax[0] * c + side[0] * sn, ax[1] * c + side[1] * sn, ax[2] * c + side[2] * sn]), rb * (1 + (rnd() - 0.5) * 0.012), br * (0.82 + rnd() * 0.36), b);
        }
      }
      // 線頭：一小段毛線從球的右下角鬆出來垂在外面（在畫面上是平的：mercury 的球不轉）。它也接在網上，訊號會沿著它跑到線頭
      const V2 = (x, y) => [x * MQ[0][0] + y * MQ[1][0], x * MQ[0][1] + y * MQ[1][1], x * MQ[0][2] + y * MQ[1][2]], bz = (t, p) => { const q = 1 - t; return q * q * q * p[0] + 3 * q * q * t * p[1] + 3 * q * t * t * p[2] + t * t * t * p[3]; };
      const X = [0.423, 0.70, 0.95, 1.34], Y = [0.906, 0.80, 1.12, 1.0], P3 = (t) => V2(bz(t, X), bz(t, Y)), mkn = (p, sz) => { const r = Math.hypot(p[0], p[1], p[2]); return neu([p[0] / r, p[1] / r, p[2] / r], r, sz); };
      const t0 = mkn(P3(0), 0.9), tm = mkn(P3(0.52), 0.8), te = mkn(P3(1), 1.15), seg = (a, b, i, j) => { const pts = []; for (let k = 0; k <= 20; k++) pts.push(P3(a + (b - a) * k / 20)); pts[0] = NEU[i].p; pts[20] = NEU[j].p; wire(i, j, pts, 0.6); };
      seg(0, 0.52, t0, tm); seg(0.52, 1, tm, te);
      const roots = NEU.map((N, i) => [dot(N.d, NEU[t0].d), i]).filter(([c, i]) => i !== t0 && i !== tm && i !== te && NEU[i].r > 0.97 && c < 0.995).sort((a, b) => b[0] - a[0]);
      for (const [, i] of roots.slice(0, 2)) link(t0, i, 0, 0.46, 14);   // 線頭的根接到球面上最近的兩個神經元
    } else {
    for (let i = 0; i < 12; i++) {   // 完整的大圓：最淡，讓它讀得出來是一顆球（不是連線，不傳訊號）
      const ax = unit(), u = nrm([ax[1], -ax[0], 0.001]), v = [ax[1] * u[2] - ax[2] * u[1], ax[2] * u[0] - ax[0] * u[2], ax[0] * u[1] - ax[1] * u[0]], n = 72, pt = (k) => { const a = k / n * 6.2832; return [u[0] * Math.cos(a) + v[0] * Math.sin(a), u[1] * Math.cos(a) + v[1] * Math.sin(a), u[2] * Math.cos(a) + v[2] * Math.sin(a)]; };
      for (let k = 0; k < n; k++) quad(pt(k), pt(k + 1), k / n, (k + 1) / n, 0.2, -1, 1);
    }
    const SURF = [], INNER = [], HUBS = [];   // 球面上的、球裡面的、光纖束中心的神經元
    for (let i = 0; i < 64; i++) SURF.push(neu(unit()));
    for (let i = 0; i < 34; i++) INNER.push(neu(unit(), 0.3 + rnd() * 0.55, 1.1));
    for (let i = 0; i < 10; i++) {   // 光纖束：中心一個大的神經元，一把線扇形散開，接到球面一小塊上的一群小神經元
      const hd = unit(), hub = neu(hd, 0.5 + rnd() * 0.45, 1.7, 1), to = far(hd), bow = 0.1 + rnd() * 0.4, sp = 0.2 + rnd() * 0.26, n = 12 + Math.floor(rnd() * 9);
      HUBS.push(hub);
      for (let j = 0; j < n; j++) { const tm = neu(near(to, sp), 1, 0.7); SURF.push(tm); link(hub, tm, bow + (rnd() - 0.5) * 0.1, 0.26 + rnd() * 0.3, 18); }
    }
    for (let i = 0; i < 250; i++) { const a = i < SURF.length ? SURF[i] : any(SURF), b = pick(a, SURF); if (b >= 0) link(a, b, rnd() * 0.16, 0.2 + rnd() * 0.3, 22, i % 13 === 0 ? 2 + (i % 3) : 0); }            // 貼著球面的弧線（球面上每個神經元至少一條）
    for (let i = 0; i < 110; i++) { const a = any(SURF), b = pick(a, SURF, 0.8); if (b >= 0) link(a, b, 0.25 + rnd() * 0.62, 0.16 + rnd() * 0.3, 22, i % 11 === 0 ? 2 + (i % 3) : 0); }                        // 穿過球裡面的弦
    for (let i = 0; i < 70; i++) { const a = i < INNER.length ? INNER[i] : any(INNER), b = pick(a, rnd() < 0.6 ? SURF : INNER); if (b >= 0) link(a, b, rnd() * 0.3, 0.16 + rnd() * 0.3, 22); }                 // 球裡面的神經元接出去
    for (const h of HUBS) for (let k = 0; k < 2; k++) { const b = pick(h, INNER); if (b >= 0) link(h, b, rnd() * 0.25, 0.2 + rnd() * 0.25, 18); }                                                            // 光纖束的中心也接進網裡
    }
    NEU.forEach((n, i) => PT.push(n.p[0], n.p[1], n.p[2], n.p[0], n.p[1], n.p[2], 0, 0, 0.95, 2, i, n.sz));
    const mk = (arr) => {
      const vao = gl.createVertexArray(), b = gl.createBuffer(); gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(arr), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 48, 0); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 48, 12);
      gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 4, gl.FLOAT, false, 48, 24); gl.enableVertexAttribArray(3); gl.vertexAttribPointer(3, 2, gl.FLOAT, false, 48, 40);
      gl.bindVertexArray(null); gl.bindBuffer(gl.ARRAY_BUFFER, null); return { vao, n: arr.length / 12 };
    };
    const LN = mk(V), BD = mk(PT);
    // 一張小貼圖，每一格更新：第 0 排 = 每條線的訊號（走到哪、方向、強度），第 1 排 = 每個神經元多亮
    const TEX = new Float32Array(TW * 2 * 4), tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, TW, 2, 0, gl.RGBA, gl.FLOAT, TEX);
    for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, k, gl.NEAREST);
    for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
    gl.bindTexture(gl.TEXTURE_2D, null);

    // ---- 訊號怎麼傳 ----
    const SIG = [], BM = [], busy = new Uint8Array(EDG.length);   // SIG：正在線上跑的訊號；BM：射出球外的光
    let lvl = 0, want = 12;   // lvl：現在多忙（0 = 沒事，1 = 在想／在講話）；want：線上同時大概要有幾個訊號
    let out = false, vNow = 0;                          // out：現在要不要往球外射（mercury 而且在講話）；vNow：現在的音量
    const RIM = []; NEU.forEach((n, i) => { if (n.r > 0.955 && Math.hypot(n.p2[0], n.p2[1]) > 0.72) RIM.push(i); });   // 畫面上靠近球邊的神經元
    // 神經元 n 放電：亮一下，再沿著它的幾條線把訊號傳出去（from = 訊號是從哪條線來的，不往回傳；tg = 那條線到這裡時在畫面上的方向）
    function fire(n, t, from, str, tg) {
      const N = NEU[n]; N.gl = Math.max(N.gl, str);
      if (t < N.rf) return;   // 剛放過電：只亮，不再傳（不然訊號會在兩個神經元之間來回彈）
      N.rf = t + (N.hub ? 1.6 : 0.5) / (0.6 + lvl);
      if (out) beam(n, tg);
      const free = N.ed.filter((e) => e !== from && !busy[e]); if (!free.length) return;
      // 傳給幾條線：看現在訊號夠不夠（full > 1 = 太多了）—— 不夠就多分幾條（越傳越多），太多就少傳（慢慢停下來）；光纖束的中心一次放一把
      const full = SIG.length / want;
      let k = N.hub ? Math.ceil(free.length * (0.3 + 0.7 * lvl) * (full > 1.3 ? 0.2 : 1)) : full < 1 ? 1 + (rnd() < 0.55) + (rnd() < 0.18) : rnd() < 0.9 / (full * full * full) ? 1 : 0;
      for (; k > 0 && free.length; k--) { const e = free.splice(Math.floor(rnd() * free.length), 1)[0]; busy[e] = 1; SIG.push({ e, dir: EDG[e].a === n ? 0 : 1, s: 0, hit: false, str }); }
    }
    // 講話時（mercury）：球邊的神經元放電 → 訊號接著往外射出去（細、短、越遠越淡，聲音越大射得越遠）。順著訊號來的那條線的方向；不是朝外的就直接往外
    function beam(n, tg) {
      const N = NEU[n], p = N.p2, rr = Math.hypot(p[0], p[1]); if (N.r < 0.955 || rr < 0.72 || BM.length > 240) return;
      const rx = p[0] / rr, ry = p[1] / rr; let ux = rx, uy = ry;
      if (tg) { const tl = Math.hypot(tg[0], tg[1]) || 1; if ((tg[0] * rx + tg[1] * ry) / tl > 0.35) { ux = tg[0] / tl; uy = tg[1] / tl; } }
      BM.push({ x: p[0], y: p[1], ux, uy, s: 0, len: (0.12 + Math.pow(rnd(), 1.6) * 0.36) * (0.6 + 0.7 * Math.min(1, vNow)), w: 0.45 + Math.pow(rnd(), 3) * 0.9, al: 0.55 + rnd() * 0.4, sp: (0.38 + 0.8 * lvl) * 1.15 });
    }
    function step(t, sdt, e, v, talk, merc, sk) {   // sk = 球畫得多大（0.3～1）：球小就少幾個訊號
      lvl = Math.min(1, Math.min(1, Math.max(0, (e - 0.12) / 0.3)) * 0.85 + (talk ? 0.4 : 0) + v * 0.4);
      want = Math.max(5, (12 + 70 * lvl) * sk); out = merc && talk; vNow = v; const speed = 0.38 + 0.8 * lvl, str = 0.6 + 0.4 * lvl;   // speed：每秒走幾個球半徑
      for (let i = SIG.length - 1; i >= 0; i--) {
        const s = SIG[i], ed = EDG[s.e]; s.s += sdt * speed / ed.len;
        if (!s.hit && s.s >= 1) { s.hit = true; const n = s.dir ? ed.a : ed.b; fire(n, t, s.e, s.str, s.dir ? ed.ta : ed.tb); }   // 到了：那一頭的神經元放電
        if ((s.s - 1) * ed.len > TAIL * 5) { busy[s.e] = 0; SIG[i] = SIG[SIG.length - 1]; SIG.pop(); }   // 尾巴也走完了：這條線空出來
      }
      const lack = want - SIG.length; if (lack > 0 && rnd() < Math.min(1, lack * sdt * 1.5)) fire(Math.floor(rnd() * NEU.length), t, -1, str);   // 訊號不夠：隨便一個神經元自己放電
      if (out) for (let k = Math.floor(sdt * (24 + 110 * v) + rnd()); k > 0; k--) fire(RIM[Math.floor(rnd() * RIM.length)], t, -1, str);   // 講話：球邊的神經元跟著聲音放電（聲音越大越多）
      const dk = Math.exp(-sdt / 0.4);
      for (let i = 0; i < EDG.length; i++) TEX[i * 4] = -1;
      for (const s of SIG) { const o = s.e * 4; TEX[o] = s.s; TEX[o + 1] = s.dir; TEX[o + 2] = s.str; }
      for (let i = 0; i < NEU.length; i++) { const n = NEU[i]; n.gl *= dk; TEX[(TW + i) * 4] = n.gl; }
    }
    if (EDG.length > TW || NEU.length > TW) console.warn("web.js: 網太大", EDG.length, NEU.length);
    return { LN, BD, tex, TEX, SIG, BM, NEU, EDG, step };
    }
    const NETS = [null, null]; let NT = null, lastT = 0, lastDraw = 0;   // NETS：[原本的神經網, 毛線球]；NT：現在畫的是哪一張
    const pickNet = (yarn) => NT = NETS[+yarn] || (NETS[+yarn] = net(yarn));

    // ---- 外面那一圈資料環：畫一次存起來，之後每一格只是轉一下貼上去 ----
    let ring = null, ringR = 0, ringA = 0, ringM = false;
    const HEX = "0123456789ABCDEF", WORDS = ["SYS", "NET", "MEM", "CPU", "GPU", "TASK", "NODE", "LINK", "SYNC", "CORE", "FLOW", "IDX", "RX", "TX", "ACK", "SEQ"];
    const word = () => rnd() < 0.4 ? WORDS[Math.floor(rnd() * WORDS.length)] : Array.from({ length: 2 + Math.floor(rnd() * 5) }, () => HEX[Math.floor(rnd() * 16)]).join("");
    function mkRing(R, merc) {   // R = 球的半徑（畫布像素）；merc = mercury 模式（純黑白灰）
      const r1 = R * 1.09, r2 = R * 1.37, S = Math.ceil(r2 * 2 + 24), c = document.createElement("canvas"); c.width = c.height = S;
      const x = c.getContext("2d"); x.translate(S / 2, S / 2);
      x.beginPath(); x.arc(0, 0, r2, 0, 6.2832); x.arc(0, 0, r1, 0, 6.2832, true); x.fillStyle = merc ? "rgba(9,9,9,.93)" : "rgba(7,9,13,.84)"; x.fill("evenodd");
      x.strokeStyle = "rgba(255,255,255,.5)"; x.lineWidth = Math.max(1, R * 0.006); x.beginPath(); x.arc(0, 0, r1, 0, 6.2832); x.stroke();
      x.strokeStyle = "rgba(255,255,255,.28)"; x.lineWidth = Math.max(1, R * 0.004); x.beginPath(); x.arc(0, 0, r2, 0, 6.2832); x.stroke();
      x.strokeStyle = "rgba(255,255,255,.4)"; x.lineWidth = Math.max(1, R * 0.003);   // 外緣的刻度
      for (let i = 0; i < 240; i++) { const a = i / 240 * 6.2832, l = i % 5 ? 0.012 : 0.028; x.beginPath(); x.moveTo(Math.cos(a) * r2, Math.sin(a) * r2); x.lineTo(Math.cos(a) * (r2 + R * l), Math.sin(a) * (r2 + R * l)); x.stroke(); }
      const fs = Math.max(4, R * 0.017), lh = fs * 1.25, band = r2 - r1, N = 30;
      x.font = `600 ${fs}px ui-monospace, Menlo, Consolas, monospace`; x.textBaseline = "top";
      for (let i = 0; i < N; i++) {   // 一格一格的資料塊：小字、長條、點陣三種
        const a = (i + 0.5) / N * 6.2832, wdt = r1 * (6.2832 / N) * 0.78, kind = rnd();
        x.save(); x.rotate(a + Math.PI / 2); x.translate(-wdt / 2, -r2 + band * 0.1);   // 這一格的左上角；字頭朝外
        const rows = Math.floor(band * 0.8 / lh);
        if (kind < 0.55) for (let r = 0; r < rows; r++) { if (rnd() < 0.12) continue; x.fillStyle = `rgba(255,255,255,${0.35 + rnd() * 0.5})`; let t = ""; while (x.measureText(t + " " + word()).width < wdt * (0.45 + rnd() * 0.55)) t += (t ? " " : "") + word(); x.fillText(t, 0, r * lh); }
        else if (kind < 0.8) for (let r = 0; r < rows; r++) { x.fillStyle = `rgba(255,255,255,${0.3 + rnd() * 0.5})`; x.fillRect(0, r * lh + lh * 0.2, wdt * (0.15 + rnd() * 0.85), lh * 0.5); }
        else { const u = lh * 0.55, cols = Math.floor(wdt / u); for (let r = 0; r < Math.floor(band * 0.8 / u); r++) for (let q = 0; q < cols; q++) if (rnd() < 0.42) { x.fillStyle = `rgba(255,255,255,${0.35 + rnd() * 0.55})`; x.fillRect(q * u, r * u, u * 0.62, u * 0.62); } }
        x.restore();
      }
      ring = c; ringR = R; ringM = merc;
    }
    // ---- 往外放射的光：分成幾叢，每一束的長短一直在變 ----
    const beams = []; { const cl = Array.from({ length: 11 }, () => rnd() * 6.2832); for (let i = 0; i < 96; i++) beams.push({ a: cl[i % cl.length] + (rnd() - 0.5) * 0.3, w: 1 + rnd() * rnd() * 7, l: 0.35 + rnd() * 0.9, b: 0.25 + rnd() * 0.75, f: 0.3 + rnd() * 1.6, p: rnd() * 6.2832 }); }

    return {
      dirty: true,   // entity.js：中間畫過別的（粒子、不是 mercury）就設 true，下一次一定重畫
      get n() { const N = NT || pickNet(false); return [N.SIG.length, N.BM.length, N.NEU.length, N.EDG.length]; },   // 檢查用：線上的訊號、射出去的光、神經元、連線各幾個
      // mercury：這一格可以不畫嗎？訊號一直在走，所以一直畫，只是最多每秒 30 張
      still({ now }) { if (!this.dirty && now - lastDraw < 31) return true; this.dirty = false; lastDraw = now; return false; },
      draw({ g, M, t, dt, d, bctx, W, H, rbk, e, v, merc, talk }) {
        const sdt = Math.min(0.1, lastT ? Math.max(0, t - lastT) : 0); lastT = t;   // 離上一次畫過了多久（mercury 不是每一格都畫，不能用 dt）
        const R = g.R * g.z * d * 0.8, cx = g.cx * d, cy = g.cy * d;   // 球比粒子團小一點，外面的環才不會整個壓到旁邊的框
        const sk = Math.min(1, Math.max(0.3, R / d / 380));
        const { LN, BD, tex, TEX, BM, step } = pickNet(!!merc);
        step(t, sdt, e, v, talk, merc, sk);
        const col = merc ? [0.93 + (0.9 - 0.93) * rbk, 0.93 + (0.89 - 0.93) * rbk, 0.91 + (0.97 - 0.91) * rbk]   // mercury：銀白（Rebekah 只偏一點點冷）
          : [1 + (0.93 - 1) * rbk, 0.94 + (0.89 - 0.94) * rbk, 0.86 + (1 - 0.86) * rbk];   // 幾乎是白的：Jarvis 帶一點暖色、Rebekah 帶一點紫
        const css = `${Math.round(col[0] * 255)},${Math.round(col[1] * 255)},${Math.round(col[2] * 255)}`, act = Math.min(1, e * 1.3 + v * 0.8);
        const r0 = R * 1.4;
        bctx.lineCap = "butt";
        if (merc) {   // 射出球外的光：一個亮的頭拖著尾巴往外飛，越遠越淡；講完話就不再有新的
          const Rv = R * (1 + 0.025 * v), A0 = 0.75 + 0.25 * Math.min(1, v);
          for (let i = BM.length - 1; i >= 0; i--) {
            const b = BM[i]; b.s += sdt * b.sp;
            const s0 = Math.max(0, b.s - 0.12), s1 = Math.min(b.s, b.len), fd = 1 - Math.max(0, b.s - b.len) / 0.2;   // fd：頭飛到底之後，走過的路慢慢淡掉
            if (fd <= 0) { BM[i] = BM[BM.length - 1]; BM.pop(); continue; }
            if (s1 * Rv < 0.5) continue;
            const ox = cx + b.x * Rv, oy = cy + b.y * Rv, x1 = ox + b.ux * s1 * Rv, y1 = oy + b.uy * s1 * Rv;
            bctx.lineWidth = b.w * d;
            let gr = bctx.createLinearGradient(ox, oy, x1, y1); gr.addColorStop(0, `rgba(${css},${(0.22 * b.al * fd).toFixed(3)})`); gr.addColorStop(1, `rgba(${css},${(0.05 * b.al * fd).toFixed(3)})`);
            bctx.strokeStyle = gr; bctx.beginPath(); bctx.moveTo(ox, oy); bctx.lineTo(x1, y1); bctx.stroke();   // 很淡的一條：訊號走過的路
            if (s0 >= b.len || (s1 - s0) * Rv < 0.5) continue;
            const x0 = ox + b.ux * s0 * Rv, y0 = oy + b.uy * s0 * Rv; gr = bctx.createLinearGradient(x0, y0, x1, y1);
            for (const f of [0, 0.6, 1]) { const q = s0 + (s1 - s0) * f; gr.addColorStop(f, `rgba(${css},${(A0 * b.al * (1 - 0.8 * q / b.len) * Math.exp(-(b.s - q) / 0.045)).toFixed(3)})`); }
            bctx.strokeStyle = gr; bctx.beginPath(); bctx.moveTo(x0, y0); bctx.lineTo(x1, y1); bctx.stroke();   // 亮的頭
          }
        } else {
        BM.length = 0;
        // 背景（2D 畫布，在星空上面）：球裡面壓暗、放射的光、資料環
        const dk = bctx.createRadialGradient(cx, cy, R * 0.2, cx, cy, R * 1.09); dk.addColorStop(0, "rgba(3,4,7,.78)"); dk.addColorStop(0.9, "rgba(3,4,7,.7)"); dk.addColorStop(1, "rgba(3,4,7,0)");
        bctx.fillStyle = dk; bctx.fillRect(cx - R * 1.1, cy - R * 1.1, R * 2.2, R * 2.2);
        ringA -= dt * (0.018 + 0.05 * act);
        for (const b of beams) {
          const a = b.a + ringA * 0.6, L = R * b.l * (0.35 + 0.65 * (0.5 + 0.5 * Math.sin(t * b.f + b.p))) * (0.75 + 1.1 * act), al = b.b * (0.18 + 0.3 * act) * (0.6 + 0.4 * Math.sin(t * b.f * 1.7 + b.p * 2));
          if (al < 0.02 || L < 4) continue;
          const c = Math.cos(a), s = Math.sin(a), x0 = cx + c * r0, y0 = cy + s * r0, x1 = cx + c * (r0 + L), y1 = cy + s * (r0 + L), gr = bctx.createLinearGradient(x0, y0, x1, y1);
          gr.addColorStop(0, `rgba(${css},${al})`); gr.addColorStop(0.35, `rgba(${css},${al * 0.55})`); gr.addColorStop(1, `rgba(${css},0)`);
          bctx.strokeStyle = gr; bctx.lineWidth = b.w * d; bctx.beginPath(); bctx.moveTo(x0, y0); bctx.lineTo(x1, y1); bctx.stroke();
        }
        if (!ring || ringM || Math.abs(R - ringR) > ringR * 0.03) mkRing(R, false);
        bctx.save(); bctx.translate(cx, cy); bctx.rotate(ringA); bctx.scale(R / ringR, R / ringR); bctx.globalAlpha = 0.9; bctx.drawImage(ring, -ring.width / 2, -ring.height / 2); bctx.restore();
        }
        if (!merc) { bctx.strokeStyle = `rgba(${css},${0.55 + 0.3 * act})`; bctx.lineWidth = 1.4 * d; bctx.beginPath(); bctx.arc(cx, cy, R * 1.035, 0, 6.2832); bctx.stroke(); }   // 球外面那一圈：mercury 不畫（毛線球的輪廓就是線自己）
        // 線和神經元（WebGL，疊加：線交錯的地方會比較亮）
        gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
        gl.useProgram(P.p);
        const Mx = merc ? MQ : M;   // mercury：固定角度，不轉
        gl.uniformMatrix3fv(P.u.uM, false, [...Mx[0], ...Mx[1], ...Mx[2]]);
        gl.uniform2f(P.u.uC, cx, cy); gl.uniform2f(P.u.uRes, W, H);
        gl.uniform1f(P.u.uR, g.R * 0.8 * (1 + 0.025 * v)); gl.uniform1f(P.u.uF, merc ? 1e6 : 700);   /* mercury：沒有遠近（平面） */ gl.uniform1f(P.u.uMq, merc ? 1 : 0); gl.uniform1f(P.u.uS, g.z * d); gl.uniform1f(P.u.uDpr, d);
        gl.uniform1f(P.u.uV, v); gl.uniform1f(P.u.uTail, TAIL); gl.uniform1f(P.u.uK, sk);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex); gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, TW, 2, gl.RGBA, gl.FLOAT, TEX); gl.uniform1i(P.u.uSig, 0);
        const lk = merc ? 0.66 : 1; gl.uniform3f(P.u.uCol, col[0] * lk, col[1] * lk, col[2] * lk);   // mercury：球比較大，線壓暗一點才不會整片白
        gl.uniform1f(P.u.uPt, 0); gl.bindVertexArray(LN.vao); gl.drawArrays(gl.TRIANGLES, 0, LN.n);
        gl.uniform3f(P.u.uCol, col[0], col[1], col[2]); gl.uniform1f(P.u.uPt, 6.5 * (0.55 + 0.45 * sk)); gl.bindVertexArray(BD.vao); gl.drawArrays(gl.POINTS, 0, BD.n);
        gl.bindVertexArray(null); gl.bindTexture(gl.TEXTURE_2D, null);
      },
    };
  };
})();
