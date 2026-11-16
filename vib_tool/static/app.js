/* CWRU 振动信号分析台 —— 前端
 * 自绘 Canvas 图表，支持频谱上拖拽选带、滚轮缩放、悬停读数。
 */

/* ============================ 基础工具 ============================ */
const $ = (s) => document.querySelector(s);
const FAM = {
  N:  { cn: '正常', color: '#4ade80', cls: 'n' },
  IR: { cn: '内圈', color: '#4ea8ff', cls: 'ir' },
  OR: { cn: '外圈', color: '#fbbf24', cls: 'or' },
  B:  { cn: '滚动体', color: '#a78bfa', cls: 'b' },
};
const FCOL = { FTF: '#94a3b8', BSF: '#fbbf24', BPFO: '#4ade80', BPFI: '#f472b6' };
const FNAME = { FTF: 'FTF 保持架', BSF: 'BSF 滚动体', BPFO: 'BPFO 外圈', BPFI: 'BPFI 内圈' };

function b64f32(str) {
  const bin = atob(str), n = bin.length, u8 = new Uint8Array(n);
  for (let i = 0; i < n; i++) u8[i] = bin.charCodeAt(i);
  return new Float32Array(u8.buffer);
}
async function api(path, params) {
  const q = params ? '?' + new URLSearchParams(params).toString() : '';
  const r = await fetch(path + q);
  if (!r.ok) throw new Error((await r.text()).slice(0, 200) || r.statusText);
  return r.json();
}
const fmtHz = (v) => (v >= 1000 ? (v / 1000).toFixed(v % 1000 === 0 ? 0 : 2) + 'k' : String(Math.round(v)));
const fmtNum = (v, d = 3) => (Math.abs(v) >= 1000 ? v.toFixed(0) : v.toFixed(d));
const fmtDb = (v) => v.toFixed(0);
const khz = (v) => (v >= 1000 ? (v / 1000).toFixed(2) + ' kHz' : Math.round(v) + ' Hz');
const fmtAmp = (v) => (Math.abs(v) < 0.01 ? v.toFixed(4) : v.toFixed(3));
function toast(msg, ms = 2200) {
  const t = $('#toast');
  t.textContent = msg; t.classList.add('show');
  clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove('show'), ms);
}

function niceTicks(min, max, count) {
  if (!(max > min)) return [min];
  const span = max - min;
  const raw = span / Math.max(1, count);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
  const out = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-6; v += step) out.push(v);
  return out;
}
function nearestIdx(arr, v) {
  let lo = 0, hi = arr.length - 1;
  if (v <= arr[0]) return 0;
  if (v >= arr[hi]) return hi;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] <= v) lo = mid; else hi = mid;
  }
  return v - arr[lo] < arr[hi] - v ? lo : hi;
}

/* ============================ 绘图基类 ============================ */
class Plot {
  constructor(id, opts = {}) {
    this.cv = document.getElementById(id);
    this.ctx = this.cv.getContext('2d');
    this.o = Object.assign({
      ml: 54, mr: 16, mt: 14, mb: 30,
      xfmt: fmtHz, yfmt: (v) => fmtNum(v, 2),
      xlabel: '', ylabel: '', empty: '加载中…',
      selectable: false, onBand: null, onWheel: null,
      hoverFmt: null, zeroBase: false,
    }, opts);
    this.series = []; this.markers = []; this.band = null; this.hover = null;
    this.xr = [0, 1]; this.yr = [-1, 1];
    this.w = 1; this.h = 1;
    this._xAt = null;
    this._bind();
  }
  area() {
    return { x: this.o.ml, y: this.o.mt, w: Math.max(20, this.w - this.o.ml - this.o.mr), h: Math.max(20, this.h - this.o.mt - this.o.mb) };
  }
  px(v) { const a = this.area(); return a.x + (v - this.xr[0]) / (this.xr[1] - this.xr[0] || 1) * a.w; }
  py(v) { const a = this.area(); return a.y + a.h - (v - this.yr[0]) / (this.yr[1] - this.yr[0] || 1) * a.h; }
  valX(px) { const a = this.area(); return this.xr[0] + (px - a.x) / a.w * (this.xr[1] - this.xr[0]); }

  resize() {
    const r = this.cv.getBoundingClientRect();
    const d = Math.min(2, window.devicePixelRatio || 1);
    this.w = Math.max(1, r.width); this.h = Math.max(1, r.height);
    const W = Math.round(this.w * d), H = Math.round(this.h * d);
    if (this.cv.width !== W || this.cv.height !== H) { this.cv.width = W; this.cv.height = H; }
    this.ctx.setTransform(d, 0, 0, d, 0, 0);
  }

  setSeries(s) { this.series = s; }
  setMarkers(m) { this.markers = m || []; }
  setBand(b) { this.band = b; }

  autoY() {
    let lo = Infinity, hi = -Infinity;
    for (const s of this.series) {
      if (s.ymin) { for (let i = 0; i < s.ymin.length; i++) { if (s.ymin[i] < lo) lo = s.ymin[i]; if (s.ymax[i] > hi) hi = s.ymax[i]; } }
      else if (s.y) { for (let i = 0; i < s.y.length; i++) { const v = s.y[i]; if (v < lo) lo = v; if (v > hi) hi = v; } }
    }
    if (!isFinite(lo)) { lo = 0; hi = 1; }
    const pad = (hi - lo) * 0.1 || 0.5;
    return [lo - pad, hi + pad];
  }

  draw() {
    this.resize();
    const ctx = this.ctx, { w, h } = this;
    const a = this.area();
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#111721'; ctx.fillRect(0, 0, w, h);

    if (!this.series.length) {
      ctx.fillStyle = '#4d5b6d'; ctx.font = '12px Segoe UI, Microsoft YaHei';
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(this.o.empty, w / 2, h / 2);
      ctx.textAlign = 'left';
      return;
    }

    const yt = niceTicks(this.yr[0], this.yr[1], 5);
    const xt = niceTicks(this.xr[0], this.xr[1], 7);

    // 网格
    ctx.strokeStyle = '#1a2431'; ctx.lineWidth = 1; ctx.setLineDash([]);
    ctx.font = '10px "SF Mono", Consolas, monospace'; ctx.textBaseline = 'middle';
    for (const v of yt) {
      const y = Math.round(this.py(v)) + .5;
      if (y < a.y - 1 || y > a.y + a.h + 1) continue;
      ctx.strokeStyle = '#19222e';
      ctx.beginPath(); ctx.moveTo(a.x, y); ctx.lineTo(a.x + a.w, y); ctx.stroke();
      ctx.fillStyle = '#6f7f93'; ctx.textAlign = 'right';
      ctx.fillText(this.o.yfmt(v), a.x - 8, y);
    }
    ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    for (const v of xt) {
      const x = Math.round(this.px(v)) + .5;
      if (x < a.x - 1 || x > a.x + a.w + 1) continue;
      ctx.strokeStyle = '#161e29';
      ctx.beginPath(); ctx.moveTo(x, a.y); ctx.lineTo(x, a.y + a.h); ctx.stroke();
      ctx.fillStyle = '#6f7f93';
      ctx.fillText(this.o.xfmt(v), x, a.y + a.h + 7);
    }

    // 选带高亮
    if (this.band) {
      const b = this.band;
      const x1 = Math.max(a.x, Math.min(a.x + a.w, this.px(b.lo)));
      const x2 = Math.max(a.x, Math.min(a.x + a.w, this.px(b.hi)));
      if (x2 > x1) {
        const g = ctx.createLinearGradient(0, a.y, 0, a.y + a.h);
        g.addColorStop(0, 'rgba(78,168,255,.16)');
        g.addColorStop(1, 'rgba(78,168,255,.045)');
        ctx.fillStyle = g; ctx.fillRect(x1, a.y, x2 - x1, a.h);
        ctx.strokeStyle = 'rgba(78,168,255,.75)'; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(Math.round(x1) + .5, a.y); ctx.lineTo(Math.round(x1) + .5, a.y + a.h); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(Math.round(x2) + .5, a.y); ctx.lineTo(Math.round(x2) + .5, a.y + a.h); ctx.stroke();
        // 手柄
        ctx.fillStyle = 'rgba(78,168,255,.9)';
        ctx.fillRect(x1 - 2, a.y + a.h / 2 - 9, 4, 18);
        ctx.fillRect(x2 - 2, a.y + a.h / 2 - 9, 4, 18);
      }
    }

    // 曲线
    ctx.save();
    ctx.beginPath(); ctx.rect(a.x, a.y, a.w, a.h); ctx.clip();
    for (const s of this.series) this._drawSeries(ctx, s, a);
    ctx.restore();

    // 频率标注
    if (this.markers.length) this._drawMarkers(ctx, a);

    // 悬停十字线
    if (this.hover) this._drawHover(ctx, a);

    // 坐标轴
    ctx.strokeStyle = '#26313f'; ctx.lineWidth = 1; ctx.setLineDash([]);
    ctx.beginPath();
    ctx.moveTo(a.x + .5, a.y); ctx.lineTo(a.x + .5, a.y + a.h);
    ctx.moveTo(a.x, a.y + a.h + .5); ctx.lineTo(a.x + a.w, a.y + a.h + .5);
    ctx.stroke();

    if (this.o.xlabel) {
      ctx.fillStyle = '#4d5b6d'; ctx.font = '9.5px Segoe UI'; ctx.textAlign = 'right'; ctx.textBaseline = 'bottom';
      ctx.fillText(this.o.xlabel, a.x + a.w, h - 1);
    }
    if (this.o.ylabel) {
      ctx.fillStyle = '#4d5b6d'; ctx.font = '10px Segoe UI'; ctx.textAlign = 'left'; ctx.textBaseline = 'top';
      ctx.fillText(this.o.ylabel, a.x + 2, 2);
    }
  }

  _drawSeries(ctx, s, a) {
    const y0 = this.py(Math.max(this.yr[0], Math.min(this.yr[1], 0)));
    ctx.lineWidth = s.width || 1.2;
    ctx.strokeStyle = s.color;
    ctx.setLineDash(s.dash || []);
    if (s.kind === 'mm') {
      ctx.beginPath();
      const step = Math.max(1, Math.floor(s.x.length / (a.w * 1.6)));
      for (let i = 0; i < s.x.length; i += step) {
        const x = this.px(s.x[i]);
        ctx.moveTo(x, this.py(s.ymin[i]));
        ctx.lineTo(x, this.py(s.ymax[i]));
      }
      ctx.stroke();
      ctx.setLineDash([]);
      return;
    }
    if (!s.y || !s.y.length) return;
    const n = s.x.length;
    const step = Math.max(1, Math.floor(n / (a.w * 2.2)));
    ctx.beginPath();
    for (let i = 0; i < n; i += step) {
      const x = this.px(s.x[i]), y = this.py(s.y[i]);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    if ((n - 1) % step !== 0) ctx.lineTo(this.px(s.x[n - 1]), this.py(s.y[n - 1]));
    ctx.stroke();
    ctx.setLineDash([]);
    if (s.fill) {
      const grad = ctx.createLinearGradient(0, a.y, 0, a.y + a.h);
      grad.addColorStop(0, s.fill);
      grad.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.lineTo(this.px(s.x[n - 1]), y0);
      ctx.lineTo(this.px(s.x[0]), y0);
      ctx.closePath();
      ctx.fillStyle = grad; ctx.fill();
    }
  }

  _drawMarkers(ctx, a) {
    const rows = {};
    ctx.font = '9.5px "SF Mono", Consolas, monospace';
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    const lastInRow = {};
    for (const m of this.markers) {
      const x = this.px(m.x);
      if (x < a.x - 1 || x > a.x + a.w + 1) continue;
      ctx.strokeStyle = m.color;
      ctx.globalAlpha = m.alpha || 0.5;
      ctx.setLineDash(m.dash || [2, 3]);
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(Math.round(x) + .5, a.y); ctx.lineTo(Math.round(x) + .5, a.y + a.h); ctx.stroke();
      ctx.globalAlpha = 1; ctx.setLineDash([]);
      if (!m.label) continue;
      const row = m.row || 0;
      if (lastInRow[row] !== undefined && x - lastInRow[row] < 34) continue;
      lastInRow[row] = x;
      const ty = a.y + 4 + row * 12;
      ctx.fillStyle = m.color;
      ctx.fillText(m.label, x + 2, ty);
    }
  }

  _drawHover(ctx, a) {
    const hv = this.hover;
    if (hv.xp == null) return;
    const x = Math.round(hv.xp) + .5;
    ctx.strokeStyle = '#5d738c';
    ctx.globalAlpha = .75; ctx.setLineDash([3, 3]); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x, a.y); ctx.lineTo(x, a.y + a.h); ctx.stroke();
    ctx.setLineDash([]); ctx.globalAlpha = 1;
    if (hv.text) {
      ctx.font = '11px "SF Mono", Consolas, monospace';
      const tw = ctx.measureText(hv.text).width + 14;
      const bw = tw, bh = 20;
      let bx = x + 10; if (bx + bw > a.x + a.w) bx = x - bw - 10;
      const by = a.y + 8;
      ctx.fillStyle = 'rgba(13,20,29,.94)'; ctx.strokeStyle = '#2c3d51';
      ctx.beginPath(); ctx.rect(bx, by, bw, bh); ctx.fill(); ctx.stroke();
      ctx.fillStyle = '#dbe6f3'; ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
      ctx.fillText(hv.text, bx + 7, by + bh / 2 + .5);
    }
  }

  _bind() {
    const cv = this.cv;
    cv.addEventListener('pointermove', (e) => {
      const r = cv.getBoundingClientRect();
      const mx = e.clientX - r.left;
      const a = this.area();
      if (this._dragging) {
        this._dragTo = this.valX(Math.max(a.x, Math.min(a.x + a.w, mx)));
        const lo = Math.min(this._dragFrom, this._dragTo), hi = Math.max(this._dragFrom, this._dragTo);
        this.band = { lo, hi };
        this.draw();
        return;
      }
      if (mx < a.x || mx > a.x + a.w) { this.hover = null; this.draw(); return; }
      const v = this.valX(mx);
      this.hover = { xp: mx, text: this.o.hoverFmt ? this.o.hoverFmt(v, this) : null };
      this.draw();
    });
    cv.addEventListener('pointerleave', () => { this.hover = null; this.draw(); });
    if (this.o.selectable) {
      cv.addEventListener('pointerdown', (e) => {
        const r = cv.getBoundingClientRect();
        const a = this.area();
        const mx = e.clientX - r.left;
        if (mx < a.x || mx > a.x + a.w) return;
        this._dragging = true; this._dragFrom = this.valX(mx);
        cv.setPointerCapture(e.pointerId);
        cv.style.cursor = 'ew-resize';
      });
      cv.addEventListener('pointerup', (e) => {
        if (!this._dragging) return;
        this._dragging = false; cv.style.cursor = '';
        const a = this.area();
        let lo = Math.min(this._dragFrom, this._dragTo ?? this._dragFrom);
        let hi = Math.max(this._dragFrom, this._dragTo ?? this._dragFrom);
        lo = Math.max(this.xr[0], lo); hi = Math.min(this.xr[1], hi);
        if (hi - lo < Math.max(8, (this.xr[1] - this.xr[0]) * 0.004)) { this.draw(); return; }
        this.band = { lo, hi };
        this.draw();
        this.o.onBand && this.o.onBand(lo, hi);
      });
    }
    cv.addEventListener('wheel', (e) => {
      if (!this.o.onWheel) return;
      e.preventDefault();
      const r = cv.getBoundingClientRect();
      const a = this.area();
      const mx = Math.max(a.x, Math.min(a.x + a.w, e.clientX - r.left));
      this.o.onWheel(this.valX(mx), e.deltaY > 0 ? 1.35 : 1 / 1.35);
    }, { passive: false });
  }
}

/* ============================ 缩略图 ============================ */
class MiniMap {
  constructor(id, onClick, onDrag) {
    this.cv = document.getElementById(id);
    this.ctx = this.cv.getContext('2d');
    this.ov = null; this.start = 0; this.n = 1; this.total = 1;
    this.onSeek = onClick;
    this._drag = false;
    this.cv.addEventListener('pointerdown', (e) => {
      this._drag = true; this.cv.setPointerCapture(e.pointerId); this._seek(e);
    });
    this.cv.addEventListener('pointermove', (e) => { if (this._drag) this._seek(e); });
    this.cv.addEventListener('pointerup', () => { this._drag = false; });
    this.cv.addEventListener('pointercancel', () => { this._drag = false; });
  }
  _seek(e) {
    const r = this.cv.getBoundingClientRect();
    const pad = 8, w = r.width - pad * 2;
    const frac = Math.max(0, Math.min(1, (e.clientX - r.left - pad) / w));
    this.onSeek(Math.round(frac * this.total) - Math.round(this.n / 2));
  }
  draw() {
    const r = this.cv.getBoundingClientRect();
    const d = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(1, r.width), h = Math.max(1, r.height);
    if (this.cv.width !== Math.round(w * d) || this.cv.height !== Math.round(h * d)) {
      this.cv.width = Math.round(w * d); this.cv.height = Math.round(h * d);
    }
    const ctx = this.ctx;
    ctx.setTransform(d, 0, 0, d, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#0f151e'; ctx.fillRect(0, 0, w, h);
    if (!this.ov) return;
    const pad = 8, iw = w - pad * 2, ih = h - 12;
    const mid = pad + ih / 2 + 2;
    let lo = Infinity, hi = -Infinity;
    const vals = this.ov.mode === 'minmax' ? [this.ov.ymin, this.ov.ymax] : [this.ov.y];
    for (const arr of vals) for (let i = 0; i < arr.length; i++) { if (arr[i] < lo) lo = arr[i]; if (arr[i] > hi) hi = arr[i]; }
    const span = (hi - lo) || 1;
    const yOf = (v) => mid - (v - (hi + lo) / 2) / span * ih;

    ctx.strokeStyle = '#2f6d9e'; ctx.lineWidth = 1; ctx.globalAlpha = .85;
    ctx.beginPath();
    const n = this.ov.mode === 'minmax' ? this.ov.ymin.length : this.ov.y.length;
    if (this.ov.mode === 'minmax') {
      for (let i = 0; i < n; i++) {
        const x = pad + (i / (n - 1 || 1)) * iw;
        ctx.moveTo(x, yOf(this.ov.ymin[i])); ctx.lineTo(x, yOf(this.ov.ymax[i]));
      }
    } else {
      for (let i = 0; i < n; i++) {
        const x = pad + (i / (n - 1 || 1)) * iw;
        i === 0 ? ctx.moveTo(x, yOf(this.ov.y[i])) : ctx.lineTo(x, yOf(this.ov.y[i]));
      }
    }
    ctx.stroke(); ctx.globalAlpha = 1;

    // 视窗（按采样点比例定位，与 ov 的 x 无关）
    const total = this.total || 1;
    const x1 = pad + (this.start / total) * iw;
    const x2 = pad + ((this.start + this.n) / total) * iw;
    ctx.fillStyle = 'rgba(78,168,255,.13)';
    ctx.fillRect(x1, 3, Math.max(2, x2 - x1), h - 6);
    ctx.strokeStyle = 'rgba(78,168,255,.85)'; ctx.lineWidth = 1;
    ctx.strokeRect(Math.round(x1) + .5, 3.5, Math.max(2, x2 - x1), h - 7);
  }
}

function makePlot(id, opts) {
  const p = new Plot(id, opts);
  new ResizeObserver(() => p.draw()).observe(p.cv.parentElement);
  return p;
}

/* ============================ 状态 ============================ */
const S = {
  files: [], byId: {}, cur: null, ch: 'DE', fs: 12000,
  start: 0, winN: 4096,
  band: { lo: 2000, hi: 4000 }, order: 4,
  db: false,
  wave: null, spec: null, env: null, ov: null,
  specView: null, envView: null,
  faults: { fr: 30, BPFO: 107, BPFI: 162, BSF: 70, FTF: 12 },
  reqSeq: 0,
};

let plotWave, plotSpec, plotEnv, plotEnvSpec, mini;

/* ============================ 渲染 ============================ */
function renderWave() {
  const d = S.wave; if (!d) return;
  const fs = d.fs;
  let xs, series;
  if (d.mode === 'raw') {
    const y = b64f32(d.y), xi = b64f32(d.x);
    xs = new Float32Array(y.length);
    for (let i = 0; i < y.length; i++) xs[i] = (d.start + xi[i]) / fs;
    series = [{ kind: 'line', x: xs, y, color: '#4ea8ff', width: 1.1 }];
  } else {
    const xc = b64f32(d.x), ymin = b64f32(d.ymin), ymax = b64f32(d.ymax);
    xs = new Float32Array(xc.length);
    for (let i = 0; i < xc.length; i++) xs[i] = (d.start + xc[i]) / fs;
    series = [{ kind: 'mm', x: xs, ymin, ymax, color: '#4ea8ff', width: 1 }];
  }
  plotWave.series = series;
  plotWave.xr = [d.start / fs, (d.start + d.count) / fs];
  let lo = Infinity, hi = -Infinity;
  for (const s of series) {
    if (s.kind === 'mm') { for (const v of s.ymin) lo = Math.min(lo, v); for (const v of s.ymax) hi = Math.max(hi, v); }
    else { for (const v of s.y) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }
  }
  const m = Math.max(Math.abs(lo), Math.abs(hi)) * 1.12 || 1;
  plotWave.yr = [-m, m];
  plotWave.draw();
  mini.start = d.start; mini.n = d.count; mini.total = d.total; mini.draw();
}

function renderSpec() {
  const d = S.spec; if (!d) return;
  const f = b64f32(d.f), a = b64f32(d.a);
  if (!S.specView) S.specView = [0, Math.max(...f)];
  const amax = Math.max(...a) || 1;
  let y = a;
  if (S.db) { y = new Float32Array(a.length); for (let i = 0; i < a.length; i++) y[i] = Math.max(-90, 20 * Math.log10((a[i] + 1e-12) / amax)); }
  plotSpec.xr = S.specView;
  plotSpec.series = [{ kind: 'line', x: f, y, color: '#a78bfa', width: 1 }];
  plotSpec.yr = S.db ? [-90, 4] : [0, amax * 1.12];
  plotSpec.o.yfmt = S.db ? fmtDb : (v) => fmtNum(v, 2);
  plotSpec.band = { lo: S.band.lo, hi: S.band.hi };
  plotSpec.draw();
}

function renderEnv() {
  const d = S.env; if (!d) return;
  const env = b64f32(d.env.y), xi = b64f32(d.env.x), fs = d.fs;
  const xs = new Float32Array(env.length);
  for (let i = 0; i < env.length; i++) xs[i] = (d.start + xi[i]) / fs;
  let hi = 0;
  for (const v of env) hi = Math.max(hi, v);
  const plot = [{ kind: 'line', x: xs, y: env, color: '#fbbf24', width: 1.1, fill: 'rgba(251,191,36,.20)' }];
  plotEnv.series = plot;
  plotEnv.xr = [d.start / fs, (d.start + d.count) / fs];
  plotEnv.yr = [0, hi * 1.18 || 1];
  plotEnv.draw();
  $('#envBandTag').textContent = `${khz(d.band.flo)}–${khz(d.band.fhi)} · ${d.band.order} 阶`;
}

function renderEnvSpec() {
  const d = S.env; if (!d) return;
  const f = b64f32(d.envspec.f), a = b64f32(d.envspec.a);
  const ny = d.fs / 2;
  if (!S.envView) S.envView = [0, Math.min(1000, ny)];
  const amax = Math.max(...a) || 1;
  let y = a;
  if (S.db) { y = new Float32Array(a.length); for (let i = 0; i < a.length; i++) y[i] = Math.max(-90, 20 * Math.log10((a[i] + 1e-12) / amax)); }
  plotEnvSpec.xr = S.envView;
  plotEnvSpec.series = [{ kind: 'line', x: f, y, color: '#fb7185', width: 1.15 }];
  plotEnvSpec.yr = S.db ? [-90, 4] : [0, amax * 1.15];
  plotEnvSpec.o.yfmt = S.db ? fmtDb : (v) => fmtNum(v, 3);

  // 故障频率标注：按族分行，避免文字重叠
  const fams = ['FTF', 'BSF', 'BPFO', 'BPFI'];
  const rowOf = { FTF: 0, BSF: 1, BPFO: 2, BPFI: 3 };
  const mk = [];
  for (const fam of fams) {
    const base = d.faults[fam];
    for (let k = 1; k <= 6; k++) {
      const fk = base * k;
      if (fk > ny * 0.98) break;
      mk.push({
        x: fk, color: FCOL[fam], row: rowOf[fam], alpha: k === 1 ? .8 : .35,
        label: k <= 3 ? `${fam}${k}×` : null,
        dash: k === 1 ? [3, 3] : [1, 4],
      });
    }
  }
  plotEnvSpec.markers = mk;
  plotEnvSpec.o.hoverFmt = (v, p) => `${v.toFixed(1)} Hz · ${(function () {
    const i = nearestIdx(p.series[0].x, v);
    const val = p.series[0].y[i];
    return S.db ? val.toFixed(1) + ' dB' : fmtNum(val, 4) + ' g';
  })()}`;
  plotEnvSpec.draw();

  // 图例
  const el = $('#envLegend');
  el.innerHTML = ['FTF', 'BSF', 'BPFO', 'BPFI'].map((fam) =>
    `<span><i style="background:${FCOL[fam]}"></i>${fn(fam)} <b>${d.faults[fam].toFixed(1)} Hz</b></span>`
  ).join('');
  function fn(fam) { return { FTF: 'FTF 保持架', BSF: 'BSF 滚动体', BPFO: 'BPFO 外圈', BPFI: 'BPFI 内圈' }[fam]; }
}

function renderStats() {
  const d = S.spec, e = S.env;
  if (!d) return;
  const s = d.stats, es = e ? e.env_stats : null;
  const ratio = e && e.raw_rms ? (e.env_stats.rms / e.raw_rms * 100) : null;
  const cards = [
    ['RMS', fmtNum(s.rms, 3), 'g'],
    ['峭度', fmtNum(s.kurt, 2), ''],
    ['峰值', fmtNum(s.peak, 2), 'g'],
    ['峰值因子', fmtNum(s.crest, 2), ''],
    ['包络峭度', es ? fmtNum(es.kurt, 2) : '—', ''],
    ['包络 / 原始 RMS', ratio != null ? ratio.toFixed(0) : '—', '%'],
  ];
  $('#statBox').innerHTML = cards.map(([k, v, u]) =>
    `<div class="stat"><span>${k}</span><b>${v}<em>${u}</em></b></div>`).join('');
}

function renderFaultTable() {
  const e = S.env; if (!e) return;
  const rows = ['FTF', 'BSF', 'BPFO', 'BPFI'];
  const maxRatio = Math.max(0.0001, ...rows.map((fam) => {
    const h = e.harmonics.find((r) => r.family === fam && r.k === 1);
    return h ? h.ratio : 0;
  }));
  let html = '<thead><tr><th>特征</th><th>理论 1×</th><th>实测幅值</th><th>占比</th></tr></thead><tbody>';
  for (const fam of rows) {
    const h = e.harmonics.find((r) => r.family === fam && r.k === 1);
    const fth = e.faults[fam];
    const hit = e.dominant === fam;
    const pct = h ? (h.ratio * 100) : 0;
    const bw = h ? Math.max(2, Math.min(100, h.ratio / maxRatio * 100)) : 0;
    html += `<tr class="${hit ? 'hit' : ''}">
      <td>${fam}<span class="fam-tag" style="background:${FCOL[fam]}22;color:${FCOL[fam]}">${FAM_CN(fam)}</span></td>
      <td>${fth.toFixed(1)}</td>
      <td>${h ? fmtNum(h.amp, 4) : '—'}</td>
      <td>${h ? pct.toFixed(0) + '%' : '—'}
        <div class="bar"><i style="width:${bw}%;background:${FCOL[fam]}"></i></div></td>
    </tr>`;
  }
  html += '</tbody>';
  $('#faultTable').innerHTML = html;

  function FAM_CN(f) { return { FTF: '保持架', BSF: '滚动体', BPFO: '外圈', BPFI: '内圈' }[f]; }
}

function renderConclusion() {
  const e = S.env, meta = S.cur;
  if (!e || !meta) return;
  const dom = e.dominant;
  const h1 = e.harmonics.find((r) => r.family === dom && r.k === 1);
  if (!h1) { $('#conclusionText').textContent = '该频带下没有明显的故障特征频率成分。'; return; }
  const pct = (h1.ratio * 100).toFixed(0);
  const fileFam = { N: 'N', IR: 'BPFI', OR: 'BPFO', B: 'BSF' }[meta.family];
  let verdict;
  if (meta.family === 'N') {
    verdict = h1.ratio < 0.12
      ? '基线样本本就不该有故障谱线，符合预期 —— 这就是模型眼里的「正常」。'
      : '基线里出现较强成分，多半是残余不平衡或电磁干扰，可当作噪声底参考。';
  } else if (fileFam === dom) {
    verdict = `与标注「${meta.family_cn}」一致 ✓ 这正是 CNN 该抓住的那根谱线。`;
  } else {
    verdict = `与标注「${meta.family_cn}」不一致，说明这个频带没凸显真实故障特征，换个频带再看。`;
  }

  $('#conclusionText').innerHTML =
    `包络谱最强线 <b>${dom} 1×</b>：理论 ${h1.f_theory.toFixed(1)} Hz / 实测 ${h1.f_peak.toFixed(1)} Hz，` +
    `幅值 <b>${fmtNum(h1.amp, 4)} g</b>，占包络 RMS <span class="hl">${pct}%</span>` +
    `（${khz(e.band.flo)}–${khz(e.band.fhi)}，${e.band.order} 阶）。<br>${verdict}`;
}

function renderMeta() {
  const m = S.cur; if (!m) return;
  const dur = m.n / S.fs;
  $('#metaBox').innerHTML = `
    <dt>文件</dt><dd>${m.file}</dd>
    <dt>标注</dt><dd>${m.label}</dd>
    <dt>类别号</dt><dd>${m.class_id == null ? '未纳入 10 分类' : 'class ' + m.class_id}</dd>
    <dt>转速</dt><dd>${m.rpm.toFixed(0)} rpm · fr ${(m.rpm / 60).toFixed(2)} Hz</dd>
    <dt>采样</dt><dd>${(S.fs / 1000).toFixed(0)} kHz · ${m.n.toLocaleString()} 点 · ${dur.toFixed(2)} s</dd>
    <dt>通道</dt><dd>${S.ch} 驱动端加速度</dd>`;
  const fam = FAM[m.family] || FAM.N;
  const cb = $('#classBadge');
  cb.className = 'badge ' + fam.cls;
  cb.textContent = (m.class_id == null ? '未分类' : `类别 ${m.class_id}`) + ' · ' + m.label;
  $('#rpmBadge').textContent = `${m.rpm.toFixed(0)} rpm · fr ${(m.rpm / 60).toFixed(2)} Hz`;
}

/* ============================ 数据加载 ============================ */
async function loadAll(opts = {}) {
  const seq = ++S.reqSeq;
  const id = S.cur.id;
  const fs = S.fs;
  try {
    const [ov, spec, wave] = await Promise.all([
      api('/api/overview', { id, ch: S.ch, fs }),
      api('/api/spectrum', { id, ch: S.ch, fs }),
      api('/api/wave', { id, ch: S.ch, fs, start: S.start, n: S.winN }),
    ]);
    if (seq !== S.reqSeq) return;
    S.ov = ov; S.spec = spec; S.wave = wave;

    // 视窗越界修正
    const total = wave.total;
    if (S.start > total - 64) S.start = Math.max(0, total - S.winN);
    if (wave.start !== S.start) {
      S.wave = await api('/api/wave', { id, ch: S.ch, fs, start: S.start, n: S.winN });
    }
    if (seq !== S.reqSeq) return;

    S.specView = [0, Math.max(...b64f32(S.spec.f))];
    S.envView = [0, Math.min(1000, fs / 2)];

    mini.ov = ov.mode === 'minmax'
      ? { mode: 'minmax', ymin: b64f32(ov.ymin), ymax: b64f32(ov.ymax) }
      : { mode: 'raw', y: b64f32(ov.y) };
    mini.total = total;
    renderMeta();
    renderSpec();
    renderWave();
    renderStats();
    await loadEnvelope(seq);
  } catch (err) {
    toast('加载失败：' + err.message, 4000);
    console.error(err);
  }
}

async function loadEnvelope(seq = S.reqSeq) {
  const id = S.cur.id;
  try {
    const d = await api('/api/envelope', {
      id, ch: S.ch, fs: S.fs, flo: S.band.lo, fhi: S.band.hi,
      order: S.order, start: S.start, n: S.winN,
    });
    if (seq !== S.reqSeq) return;
    S.env = d;
    S.faults = d.faults;
    renderEnv();
    renderEnvSpec();
    renderFaultTable();
    renderConclusion();
    renderStats();
    $('#envBandTag').textContent = `${khz(d.band.flo)}–${khz(d.band.fhi)} · ${d.band.order} 阶`;
  } catch (err) {
    toast('包络计算失败：' + err.message, 4000);
  }
}

async function loadWindow() {
  const seq = ++S.reqSeq;
  const id = S.cur.id;
  try {
    const [wave, env] = await Promise.all([
      api('/api/wave', { id, ch: S.ch, fs: S.fs, start: S.start, n: S.winN }),
      api('/api/envelope', {
        id, ch: S.ch, fs: S.fs, flo: S.band.lo, fhi: S.band.hi,
        order: S.order, start: S.start, n: S.winN,
      }),
    ]);
    if (seq !== S.reqSeq) return;
    S.wave = wave; S.env = env; S.faults = env.faults;
    mini.start = wave.start; mini.n = wave.count; mini.draw();
    renderWave(); renderEnv();
  } catch (err) { toast('平移失败：' + err.message, 3000); }
}

async function applyBand(lo, hi, order) {
  S.band = { lo: Math.max(1, Math.round(lo)), hi: Math.round(hi) };
  if (order) S.order = order;
  $('#inLo').value = S.band.lo; $('#inHi').value = S.band.hi;
  syncPresets();
  plotSpec.setBand({ lo: S.band.lo, hi: S.band.hi });
  plotSpec.draw();
  await loadEnvelope();
}

/* ============================ 交互 ============================ */
function buildFileSelect() {
  const sel = $('#fileSel');
  const groups = {};
  for (const f of S.files) {
    const key = f.family_cn + (f.class_id == null ? '（扩展）' : '');
    (groups[key] = groups[key] || []).push(f);
  }
  sel.innerHTML = '';
  const order = ['正常基线', '内圈故障', '外圈故障', '滚动体故障', '内圈故障（扩展）', '外圈故障（扩展）', '滚动体故障（扩展）', '正常基线（扩展）'];
  for (const k of order) {
    if (!groups[k]) continue;
    const g = document.createElement('optgroup');
    g.label = k;
    for (const f of groups[k]) {
      const o = document.createElement('option');
      o.value = f.id;
      o.textContent = `${f.id} — ${f.label}${f.class_id == null ? '' : '  [class ' + f.class_id + ']'}`;
      g.appendChild(o);
    }
    sel.appendChild(g);
  }
}

async function selectFile(id) {
  const meta = S.byId[id];
  if (!meta) return;
  S.cur = meta;
  S.fs = meta.fs;
  $('#fsSel').value = String(meta.fs);
  S.start = 0;
  S.specView = null; S.envView = null;
  buildChannelSelect();
  buildWinSelect();
  renderMeta();
  await loadAll();
}

function buildChannelSelect() {
  const sel = $('#chSel');
  const chs = Object.keys(S.cur.channels);
  sel.innerHTML = chs.map((c) => `<option value="${c}">${c}</option>`).join('');
  if (!chs.includes(S.ch)) S.ch = chs[0];
  sel.value = S.ch;
}

function buildWinSelect() {
  const sel = $('#winSel');
  const opts = [1024, 2048, 4096, 8192, 16384, 32768, 65536];
  sel.innerHTML = opts.map((n) => {
    const ms = (n / S.fs * 1000);
    return `<option value="${n}">${n} 点 · ${ms >= 1000 ? (ms / 1000).toFixed(2) + ' s' : ms.toFixed(0) + ' ms'}</option>`;
  }).join('');
  if (!opts.includes(S.winN)) S.winN = 4096;
  sel.value = String(S.winN);
}

function syncPresets() {
  document.querySelectorAll('#presets button').forEach((b) => {
    const on = +b.dataset.lo === S.band.lo && +b.dataset.hi === S.band.hi;
    b.classList.toggle('on', on);
  });
}

let bandTimer = null;
function scheduleEnv() {
  clearTimeout(bandTimer);
  bandTimer = setTimeout(() => loadEnvelope(), 180);
}

function initEvents() {
  $('#fileSel').addEventListener('change', (e) => selectFile(e.target.value));
  $('#chSel').addEventListener('change', (e) => { S.ch = e.target.value; S.start = 0; loadAll(); });
  $('#fsSel').addEventListener('change', (e) => {
    S.fs = +e.target.value; S.start = 0;
    S.specView = null; S.envView = null;
    buildWinSelect(); loadAll();
  });
  $('#winSel').addEventListener('change', (e) => {
    S.winN = +e.target.value;
    S.start = Math.min(S.start, Math.max(0, S.cur.n - S.winN));
    loadWindow();
    mini.n = S.winN; mini.draw();
  });

  $('#btnApply').addEventListener('click', () => {
    const lo = +$('#inLo').value, hi = +$('#inHi').value;
    if (!(hi > lo + 5)) return toast('上限必须大于下限');
    applyBand(lo, hi, +$('#ordSel').value);
  });
  $('#ordSel').addEventListener('change', () => applyBand(S.band.lo, S.band.hi, +$('#ordSel').value));
  document.querySelectorAll('#presets button').forEach((b) => {
    b.addEventListener('click', () => applyBand(+b.dataset.lo, +b.dataset.hi));
  });
  $('#btnSuggest').addEventListener('click', async () => {
    if (!S.cur) return;
    $('#suggestNote').textContent = '正在扫描候选频带…';
    try {
      const d = await api('/api/suggestband', { id: S.cur.id, ch: S.ch, fs: S.fs });
      if (!d.best) return toast('未能给出建议频带');
      await applyBand(d.best.lo, d.best.hi);
      $('#suggestNote').innerHTML = `建议 <b style="color:#b7dcff">${fmtHz(d.best.lo)}–${fmtHz(d.best.hi)} Hz</b>（中心 ${fmtHz(d.best.fc)} Hz，带通峭度 ${d.best.kurt.toFixed(2)}，越高冲击性越强）。已应用。`;
    } catch (err) { toast('选带失败：' + err.message); }
  });
  $('#btnDb').addEventListener('click', () => {
    S.db = !S.db;
    $('#btnDb').classList.toggle('on', S.db);
    renderSpec(); renderEnvSpec();
  });
  $('#btnFull').addEventListener('click', () => {
    S.specView = [0, Math.max(...b64f32(S.spec.f))];
    renderSpec();
  });
  $('#btnEnvFull').addEventListener('click', () => {
    const full = S.envView && S.envView[1] > 1200;
    S.envView = full ? [0, Math.min(1000, S.fs / 2)] : [0, S.fs / 2];
    $('#btnEnvFull').textContent = full ? '0–1 kHz' : '全频段';
    renderEnvSpec();
  });

  document.querySelectorAll('[data-png]').forEach((b) => {
    b.addEventListener('click', () => {
      const cv = document.getElementById(b.dataset.png);
      const a = document.createElement('a');
      a.download = `${S.cur ? S.cur.id : 'cwru'}_${b.dataset.png}.png`;
      a.href = cv.toDataURL('image/png');
      a.click();
    });
  });

  $('#btnCompare').addEventListener('click', openCompare);
  $('#btnClose').addEventListener('click', () => $('#modal').classList.remove('show'));
  $('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') $('#modal').classList.remove('show'); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') $('#modal').classList.remove('show');
    if (!S.cur) return;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      const step = e.shiftKey ? S.winN : Math.round(S.winN / 4);
      const dir = e.key === 'ArrowLeft' ? -1 : 1;
      S.start = Math.max(0, Math.min(S.cur.n - S.winN, S.start + dir * step));
      loadWindow();
    }
  });
}

async function openCompare() {
  const modal = $('#modal'), body = $('#modalBody');
  body.innerHTML = '<p style="padding:24px;color:#6f7f93">正在用同一频带计算全部文件…</p>';
  $('#modalSub').textContent = `${fmtHz(S.band.lo)}–${fmtHz(S.band.hi)} Hz 带通 · ${S.order} 阶 · ${S.ch} 通道 · 包络谱在故障频率处的幅值`;
  modal.classList.add('show');
  try {
    const d = await api('/api/compare', { ch: S.ch, flo: S.band.lo, fhi: S.band.hi, order: S.order });
    const rows = d.rows.filter((r) => !r.error);
    const maxA = Math.max(...rows.map((r) => Math.max(r.a_bpfo, r.a_bpfi, r.a_bsf, r.a_ftf))) || 1;
    const famCn = { FTF: '保持架', BSF: '滚动体', BPFO: '外圈', BPFI: '内圈' };
    const bar = (v, c) => `<span class="dombar"><i style="width:${Math.max(2, v / maxA * 100)}%;background:${c}"></i></span>`;
    body.innerHTML = `
      <table class="cmp">
        <thead><tr>
          <th>文件</th><th>标注</th><th>类号</th><th>RMS</th><th>峭度</th><th>包络峭度</th>
          <th class="col-bpfo">BPFO</th><th class="col-bpfi">BPFI</th><th class="col-bsf">BSF</th><th class="col-ftf">FTF</th><th>最强族</th>
        </tr></thead>
        <tbody>${rows.map((r) => `
          <tr data-id="${r.id}">
            <td>${r.id}</td>
            <td style="color:${(FAM[r.family] || FAM.N).color}">${r.label}</td>
            <td>${r.class_id == null ? '—' : r.class_id}</td>
            <td>${fmtNum(r.rms, 3)}</td>
            <td>${fmtNum(r.kurt, 2)}</td>
            <td>${fmtNum(r.env_kurt, 2)}</td>
            <td class="col-bpfo">${fmtAmp(r.a_bpfo)}${bar(r.a_bpfo, FCOL.BPFO)}</td>
            <td class="col-bpfi">${fmtAmp(r.a_bpfi)}${bar(r.a_bpfi, FCOL.BPFI)}</td>
            <td class="col-bsf">${fmtAmp(r.a_bsf)}${bar(r.a_bsf, FCOL.BSF)}</td>
            <td class="col-ftf">${fmtAmp(r.a_ftf)}${bar(r.a_ftf, FCOL.FTF)}</td>
            <td style="color:${FCOL[r.dominant]}">${r.dominant} · ${famCn[r.dominant]}</td>
          </tr>`).join('')}
        </tbody>
      </table>
      <p style="padding:8px 12px 0;color:#6f7f93;font-size:11px">
        点击任意一行可切换到该文件。同一频带下，能靠某根故障谱线区分开的类别，CNN 才更容易学；
        若某两类的主导族相同、幅值接近，那这两类对模型来说就天生难分。
      </p>`;
    body.querySelectorAll('tr[data-id]').forEach((tr) => {
      tr.addEventListener('click', () => {
        $('#modal').classList.remove('show');
        $('#fileSel').value = tr.dataset.id;
        selectFile(tr.dataset.id);
      });
    });
  } catch (err) {
    body.innerHTML = `<p style="padding:24px;color:#fb7185">计算失败：${err.message}</p>`;
  }
}

/* ============================ 启动 ============================ */
async function boot() {
  plotWave = makePlot('cvWave', {
    xlabel: '时间 (s)', ylabel: '加速度 (g)',
    xfmt: (v) => v.toFixed(3),
    yfmt: (v) => fmtNum(v, 2),
    hoverFmt: (v, p) => {
      const s = p.series[0];
      const i = nearestIdx(s.x, v);
      const val = s.kind === 'mm' ? (s.ymin[i] + s.ymax[i]) / 2 : s.y[i];
      return `${v.toFixed(4)} s · ${fmtNum(val, 3)} g`;
    },
  });
  plotSpec = makePlot('cvSpec', {
    xlabel: '频率 (Hz)', ylabel: '幅值 (g)',
    selectable: true,
    xfmt: fmtHz,
    hoverFmt: (v, p) => {
      const i = nearestIdx(p.series[0].x, v);
      const val = p.series[0].y[i];
      return `${v.toFixed(1)} Hz · ${S.db ? val.toFixed(1) + ' dB' : fmtNum(val, 3) + ' g'}`;
    },
    onBand: (lo, hi) => { applyBand(lo, hi); },
    onWheel: (anchor, k) => {
      if (!S.spec || !S.specView) return;
      const [lo, hi] = S.specView;
      const span = hi - lo, ny = Math.max(...b64f32(S.spec.f));
      let nlo = anchor - (anchor - lo) * k, nhi = anchor + (hi - anchor) * k;
      nlo = Math.max(0, nlo); nhi = Math.min(ny, nhi);
      if (nhi - nlo < 20) return;
      S.specView = [nlo, nhi];
      renderSpec();
    },
  });
  plotEnv = makePlot('cvEnv', {
    xlabel: '时间 (s)', ylabel: '包络 (g)',
    xfmt: (v) => v.toFixed(3),
    yfmt: (v) => fmtNum(v, 3),
    hoverFmt: (v, p) => {
      const s = p.series[0];
      const i = nearestIdx(s.x, v);
      return `${v.toFixed(4)} s · ${fmtNum(s.y[i], 3)} g`;
    },
  });
  plotEnvSpec = makePlot('cvEnvSpec', {
    xlabel: '频率 (Hz)', ylabel: '幅值 (g)',
    xfmt: fmtHz,
    onWheel: (anchor, k) => {
      if (!S.env) return;
      const [lo, hi] = S.envView || [0, 1000];
      const ny = S.fs / 2;
      let nlo = anchor - (anchor - lo) * k, nhi = anchor + (hi - anchor) * k;
      nlo = Math.max(0, nlo); nhi = Math.min(ny, nhi);
      if (nhi - nlo < 1.5) return;
      S.envView = [nlo, nhi];
      renderEnvSpec();
    },
  });

  mini = new MiniMap('cvMini', (start) => {
    S.start = Math.max(0, Math.min((S.cur ? S.cur.n : 0) - S.winN, start));
    mini.start = S.start; mini.draw();
    loadWindow();
  });
  new ResizeObserver(() => mini.draw()).observe(mini.cv.parentElement);

  try {
    const d = await api('/api/files');
    S.files = d.files;
    S.byId = Object.fromEntries(d.files.map((f) => [f.id, f]));
    buildFileSelect();
    initEvents();
    const first = S.files.find((f) => f.id === 'OR007_0') || S.files[0];
    $('#fileSel').value = first.id;
    await selectFile(first.id);
  } catch (err) {
    toast('初始化失败：' + err.message, 6000);
    console.error(err);
  }
}

document.addEventListener('DOMContentLoaded', boot);
