# -*- coding: utf-8 -*-
"""
CWRU 振动信号分析台 —— 本地服务端

职责：
  1. 扫描 CWRU/*.mat，解析文件名 → 故障类型 / 故障尺寸 / 负载 / 类别号
  2. 提供 API：波形、幅值谱、带通包络、包络谱、智能选带、全文件对比
  3. 托管前端静态页

运行：
    python vib_tool/server.py            # 默认 http://127.0.0.1:5175
    python vib_tool/server.py --port 6000 --no-browser

信号处理约定（与 app.py 的训练链路保持一致）：
  - 只用驱动端 DE 通道
  - 12 kHz 数据集（多数文件），Normal_0 为 48 kHz（243938 点 ≈ 5 s）
  - 单位按 g（CWRU 12k 驱动端数据的原始单位）
"""
import argparse
import base64
import os
import threading
import webbrowser

import numpy as np
import scipy.io as sio
from flask import Flask, jsonify, request, send_from_directory
from scipy.signal import butter, hilbert, sosfiltfilt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA_DIR = os.path.join(ROOT, "CWRU")
STATIC_DIR = os.path.join(HERE, "static")

# ---------------------------------------------------------------------------
# 轴承几何参数：mat 文件里没有这两个型号，来自 CWRU 轴承数据中心官方说明
#   - 驱动端 DE：SKF 6205-2RS JEM，9 颗滚珠，d=0.3126" D=1.537"，d/D≈0.2034
#   - 风扇端 FE：SKF 6203-2RS JEM，8 颗滚珠，d=0.2656" D=1.122"，d/D≈0.2367
# 尺寸单位英寸，d=滚珠直径，D=节圆直径；接触角按 0° 处理（CWRU 实验台标准）。
# ---------------------------------------------------------------------------
BEARINGS = {
    "DE": {"model": "SKF 6205-2RS JEM", "n": 9, "d": 0.3126, "D": 1.537,
           "src": "CWRU 官方说明 · 驱动端轴承"},
    "FE": {"model": "SKF 6203-2RS JEM", "n": 8, "d": 0.2656, "D": 1.122,
           "src": "CWRU 官方说明 · 风扇端轴承"},
}
GEOM = BEARINGS["DE"]

# 与 app.py 的 FILE_MAP 对齐的 10 分类编号
CLASS_ID = {
    "Normal": 0, "IR007": 1, "IR014": 2, "IR021": 3,
    "OR007": 4, "OR014": 5, "OR021": 6,
    "B007": 7, "B014": 8, "B021": 9,
}
FAMILY_CN = {"N": "正常", "IR": "内圈", "OR": "外圈", "B": "滚动体"}

app = Flask(__name__, static_folder=None)
app.config["JSON_AS_ASCII"] = False


# ----------------------------------------------------------------------------
# 数据装载
# ----------------------------------------------------------------------------
def parse_meta(path):
    """从 IR007_0.mat 这样的文件名里解析出结构化元信息。"""
    stem = os.path.splitext(os.path.basename(path))[0]
    parts = stem.split("_")
    tag = parts[0]
    load = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0

    if tag.lower().startswith("normal"):
        family, size, name_cn = "N", 0.0, "正常基线"
    else:
        # 前缀可能是两位（IR / OR）也可能是一位（B 滚动体）
        # 注意不能直接取 tag[:2]：B007 会被切成 "B0"
        if tag[:2].upper() in ("IR", "OR"):
            family, num = tag[:2].upper(), tag[2:]
        elif tag[:1].upper() in FAMILY_CN:
            family, num = tag[:1].upper(), tag[1:]
        else:
            family, num = "?", ""
        try:
            size = int(num) / 1000.0
        except ValueError:
            size = 0.0
        name_cn = f"{FAMILY_CN.get(family, family)}故障"

    return {
        "id": stem,
        "file": os.path.basename(path),
        "name": stem,
        "family": family,
        "family_cn": name_cn,
        "size": size,
        "load": load,
        "class_id": CLASS_ID.get(tag, None),
        "label": f"{name_cn} · {size:.3f} in" if size else f"{name_cn}（0 hp）",
    }


def build_index():
    files = {}
    if not os.path.isdir(DATA_DIR):
        return files
    for path in sorted(os.listdir(DATA_DIR)):
        if not path.lower().endswith(".mat"):
            continue
        meta = parse_meta(os.path.join(DATA_DIR, path))
        mat = sio.loadmat(os.path.join(DATA_DIR, path))
        chans, rpm, rpm_var = {}, None, None
        for k, v in mat.items():
            if k.startswith("__"):
                continue
            if k.endswith("_DE_time"):
                chans["DE"] = k
            elif k.endswith("_FE_time"):
                chans["FE"] = k
            elif k.endswith("_BA_time"):
                chans["BA"] = k
            elif "RPM" in k:
                rpm_var = k
                try:
                    rpm = float(np.asarray(v).squeeze())
                except Exception:
                    pass
        if "DE" not in chans:            # 只保留有驱动端通道的文件
            continue
        n = int(np.asarray(mat[chans["DE"]]).squeeze().shape[0])
        # 采样率：mat 里没有 fs 字段，只能按 CWRU 的两种记录规格反推
        #   12k 档：每段约 10 s（≈121k 点）
        #   48k 档：正常基线 97/98/99 号文件，约 5 s（≈244k 点）
        if n > 200000:
            fs = 48000
            fs_src = f"{n:,} 点 ÷ 48 kHz = {n / 48000:.2f} s（CWRU 48k 档正常基线）"
        else:
            fs = 12000
            fs_src = f"{n:,} 点 ÷ 12 kHz = {n / 12000:.2f} s（CWRU 12k 档 10 s 记录）"
        meta.update({
            "path": os.path.join(DATA_DIR, path),
            "channels": {k: v for k, v in chans.items()},
            "n": n,
            "fs": fs,
            "fs_src": fs_src + "；mat 内无采样率字段，按记录长度推断",
            "rpm": rpm if rpm else 1797.0,
            "rpm_var": rpm_var,
            "rpm_src": (f"mat 变量 {rpm_var}" if rpm
                        else "文件内无 RPM 字段，按 0 hp 标称 1797 rpm 兜底"),
        })
        meta.pop("path", None)
        meta["_path"] = os.path.join(DATA_DIR, path)
        files[meta["id"]] = meta
    return files


FILES = build_index()
_SIG_CACHE = {}
_SPEC_CACHE = {}
_ENV_CACHE = {}
_COMPARE_CACHE = {}


def get_meta(fid):
    if fid not in FILES:
        raise KeyError(f"未知文件: {fid}")
    return FILES[fid]


def get_signal(fid, ch="DE"):
    key = (fid, ch)
    if key not in _SIG_CACHE:
        meta = get_meta(fid)
        mat = sio.loadmat(meta["_path"])
        key_name = meta["channels"].get(ch)
        if key_name is None:
            raise KeyError(f"{fid} 没有通道 {ch}")
        _SIG_CACHE[key] = np.asarray(mat[key_name], dtype=np.float64).squeeze()
    return _SIG_CACHE[key]


# ----------------------------------------------------------------------------
# 信号处理
# ----------------------------------------------------------------------------
def b64(arr):
    return base64.b64encode(np.ascontiguousarray(arr, dtype=np.float32).tobytes()).decode("ascii")


def avg_amp_spectrum(x, fs, nperseg):
    """分段汉宁窗幅度谱平均 —— 输出直观的“幅值谱”，单位与原始信号一致。"""
    x = np.asarray(x, dtype=np.float64)
    nperseg = int(max(64, min(len(x), nperseg)))
    step = max(1, nperseg // 2)
    win = np.hanning(nperseg)
    cg = win.sum()
    acc, cnt = None, 0
    for s in range(0, len(x) - nperseg + 1, step):
        seg = x[s:s + nperseg]
        seg = (seg - seg.mean()) * win
        amp = np.abs(np.fft.rfft(seg)) * 2.0 / cg
        acc = amp if acc is None else acc + amp
        cnt += 1
    amp = acc / max(1, cnt)
    amp[0] *= 0.5
    if nperseg % 2 == 0:
        amp[-1] *= 0.5
    f = np.fft.rfftfreq(nperseg, 1.0 / fs)
    return f, amp


def band_envelope(x, fs, flo, fhi, order=4):
    ny = fs / 2.0
    flo = float(np.clip(flo, 0.5, ny * 0.98))
    fhi = float(np.clip(fhi, flo + 1.0, ny * 0.99))
    sos = butter(order, [flo, fhi], btype="bandpass", fs=fs, output="sos")
    bp = sosfiltfilt(sos, x)
    return bp, np.abs(hilbert(bp)), flo, fhi


def bearing_of(ch):
    return BEARINGS.get(ch, BEARINGS["DE"])


def fault_freqs(rpm, ch="DE"):
    """按通道对应的轴承几何推算故障特征频率（Hz）。"""
    b = bearing_of(ch)
    fr = rpm / 60.0
    r = b["d"] / b["D"]
    n = b["n"]
    return {
        "fr": fr,
        "FTF": 0.5 * fr * (1 - r),
        "BSF": 0.5 * fr * (r ** -1) * (1 - r * r),
        "BPFO": 0.5 * n * fr * (1 - r),
        "BPFI": 0.5 * n * fr * (1 + r),
        "model": b["model"],
    }


def kurtosis(x):
    x = np.asarray(x, dtype=np.float64)
    m2 = np.mean(x ** 2)
    return float(np.mean(x ** 4) / (m2 ** 2)) if m2 > 0 else 0.0


def stats_of(x):
    x = np.asarray(x, dtype=np.float64)
    rms = float(np.sqrt(np.mean(x ** 2)))
    peak = float(np.max(np.abs(x)))
    return {
        "rms": rms,
        "peak": peak,
        "p2p": float(np.max(x) - np.min(x)),
        "kurt": kurtosis(x),
        "crest": peak / rms if rms > 0 else 0.0,
        "mean": float(np.mean(x)),
        "n": int(len(x)),
    }


def series_payload(y, max_points=4000):
    """长序列做极值降采样（保留毛刺），短序列直接给原始点。"""
    n = len(y)
    if n <= max_points * 1.2:
        return {"mode": "raw", "x": b64(np.arange(n)), "y": b64(y)}
    buckets = max_points // 2
    edges = np.linspace(0, n, buckets + 1).astype(int)
    mins = np.empty(buckets)
    maxs = np.empty(buckets)
    centers = np.empty(buckets)
    for i in range(buckets):
        a, b = edges[i], max(edges[i] + 1, edges[i + 1])
        seg = y[a:b]
        mins[i] = seg.min()
        maxs[i] = seg.max()
        centers[i] = (a + b - 1) / 2.0
    return {"mode": "minmax", "x": b64(centers), "ymin": b64(mins), "ymax": b64(maxs)}


def get_spectrum(fid, ch, fs, start=0, count=None):
    """start/count 给定时只算这一段（跟随当前窗口），否则算整段记录。"""
    key = (fid, ch, fs, start, count)
    if key not in _SPEC_CACHE:
        x = get_signal(fid, ch)
        seg = x[start:start + count] if count else x[start:]
        nperseg = int(round(fs / 2.0))
        f, a = avg_amp_spectrum(seg, fs, nperseg)
        if len(_SPEC_CACHE) > 32:
            _SPEC_CACHE.clear()
        _SPEC_CACHE[key] = (f, a)
    return _SPEC_CACHE[key]


def get_envelope(fid, ch, fs, flo, fhi, order=4):
    key = (fid, ch, fs, round(flo, 1), round(fhi, 1), order)
    if key not in _ENV_CACHE:
        x = get_signal(fid, ch)
        bp, env, flo, fhi = band_envelope(x, fs, flo, fhi, order)
        nperseg = int(round(fs / 4.0))          # 包络谱分辨率约 4 Hz
        ef, ea = avg_amp_spectrum(env, fs, nperseg)
        if len(_ENV_CACHE) > 24:
            _ENV_CACHE.clear()
        _ENV_CACHE[key] = (bp, env, ef, ea, flo, fhi)
    return _ENV_CACHE[key]


def harmonics_table(rpm, ef, ea, env_rms, ch="DE"):
    """在理论故障频率处取包络谱峰值，判断哪一族故障特征最突出。"""
    fr = fault_freqs(rpm, ch)
    rows, best = [], {}
    for fam in ("FTF", "BSF", "BPFO", "BPFI"):
        base = fr[fam]
        fam_scores = []
        for k in range(1, 6):
            ft = base * k
            if ft >= ef[-1]:
                break
            tol = max(2.5, ft * 0.012)
            mask = (ef >= ft - tol) & (ef <= ft + tol)
            if not mask.any():
                continue
            idx = np.argmax(ea[mask])
            amp = float(ea[mask][idx])
            fpk = float(ef[mask][idx])
            ratio = amp / env_rms if env_rms > 0 else 0.0
            rows.append({
                "family": fam, "k": k, "f_theory": round(ft, 1),
                "f_peak": round(fpk, 1), "amp": amp, "ratio": ratio,
            })
            fam_scores.append(ratio)
        best[fam] = max(fam_scores) if fam_scores else 0.0
    dominant = max(best, key=best.get) if best else None
    return rows, best, dominant


# ----------------------------------------------------------------------------
# 路由
# ----------------------------------------------------------------------------
@app.route("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.route("/static/<path:p>")
def static_files(p):
    return send_from_directory(STATIC_DIR, p)


@app.route("/api/files")
def api_files():
    out = []
    for meta in FILES.values():
        out.append({
            k: meta[k] for k in
            ("id", "name", "file", "family", "family_cn", "size", "load",
             "class_id", "label", "n", "fs", "fs_src", "rpm", "rpm_var",
             "rpm_src", "channels")
        })
    out.sort(key=lambda m: (m["class_id"] is None, m["class_id"] or 0, m["name"]))
    return jsonify({
        "files": out,
        "geom": GEOM,
        "bearings": BEARINGS,
        "data_dir": DATA_DIR,
        "fault_freqs": fault_freqs(1797.0),
    })


@app.route("/api/overview")
def api_overview():
    fid = request.args["id"]
    ch = request.args.get("ch", "DE")
    meta = get_meta(fid)
    fs = int(request.args.get("fs", meta["fs"]))
    x = get_signal(fid, ch)
    payload = series_payload(x, 1600)
    payload.update({"fs": fs, "n": int(len(x)), "stats": stats_of(x)})
    return jsonify(payload)


@app.route("/api/wave")
def api_wave():
    fid = request.args["id"]
    ch = request.args.get("ch", "DE")
    meta = get_meta(fid)
    fs = int(request.args.get("fs", meta["fs"]))
    x = get_signal(fid, ch)
    start = max(0, int(request.args.get("start", 0)))
    n = min(len(x) - start, int(request.args.get("n", 4096)))
    seg = x[start:start + n]
    payload = series_payload(seg, 4000)
    payload.update({
        "start": start, "count": int(n), "fs": fs, "total": int(len(x)),
        "stats": stats_of(seg),
    })
    return jsonify(payload)


@app.route("/api/spectrum")
def api_spectrum():
    fid = request.args["id"]
    ch = request.args.get("ch", "DE")
    meta = get_meta(fid)
    fs = int(request.args.get("fs", meta["fs"]))
    x = get_signal(fid, ch)

    # 带 start/n 时只算当前窗口那一段，让幅值谱随视窗变化
    start = request.args.get("start", type=int)
    n = request.args.get("n", type=int)
    if start is None:
        start, count, scope = 0, len(x), "all"
    else:
        start = max(0, min(int(start), len(x) - 64))
        count = int(n) if n else len(x) - start
        count = max(64, min(len(x) - start, count))
        scope = "window"
    seg = x[start:start + count]
    f, a = get_spectrum(fid, ch, fs, start, count if scope == "window" else None)

    # 挑出显著谱峰，供“一键跳到共振带”使用
    order = np.argsort(a[1:])[::-1][:400] + 1
    picked = []
    for i in order:
        if all(abs(f[i] - p["f"]) > 60 for p in picked):
            picked.append({"f": float(f[i]), "a": float(a[i])})
        if len(picked) >= 6:
            break

    return jsonify({
        "f": b64(f), "a": b64(a), "fs": fs, "n": int(len(x)),
        "scope": scope, "start": start, "count": int(count),
        "peaks": picked, "stats": stats_of(seg),
        "faults": fault_freqs(meta["rpm"], ch),
    })


@app.route("/api/envelope")
def api_envelope():
    fid = request.args["id"]
    ch = request.args.get("ch", "DE")
    meta = get_meta(fid)
    fs = int(request.args.get("fs", meta["fs"]))
    flo = float(request.args.get("flo", 2000))
    fhi = float(request.args.get("fhi", 4000))
    order = int(request.args.get("order", 4))
    start = max(0, int(request.args.get("start", 0)))
    follow = request.args.get("follow", "1") != "0"
    x = get_signal(fid, ch)
    n = max(64, min(len(x) - start, int(request.args.get("n", 4096))))

    bp, env, ef_full, ea_full, flo2, fhi2 = get_envelope(fid, ch, fs, flo, fhi, order)
    env_seg = env[start:start + n]
    band_seg = bp[start:start + n]

    if follow:
        # 包络谱 / 指标都按当前窗口算，和上面画的包络波形对得上
        ef, ea = avg_amp_spectrum(env_seg, fs, int(round(fs / 4.0)))
        env_stats = stats_of(env_seg)
        raw_rms = float(np.sqrt(np.mean(x[start:start + n] ** 2)))
        scope = "window"
    else:
        ef, ea = ef_full, ea_full
        env_stats = stats_of(env)
        raw_rms = float(np.sqrt(np.mean(x ** 2)))
        scope = "all"

    rows, scores, dominant = harmonics_table(meta["rpm"], ef, ea, env_stats["rms"], ch)

    return jsonify({
        "band": {"flo": flo2, "fhi": fhi2, "order": order},
        "env": series_payload(env_seg, 4000),
        "bp": series_payload(band_seg, 1200),
        "start": start, "count": int(n), "fs": fs, "scope": scope,
        "env_stats": env_stats,
        "raw_rms": raw_rms,
        "envspec": {"f": b64(ef), "a": b64(ea)},
        "faults": fault_freqs(meta["rpm"], ch),
        "harmonics": rows, "family_scores": scores, "dominant": dominant,
    })


def env_fault_score(env, fs, ff):
    """包络谱里故障特征频率（BPFO/BPFI/BSF/FTF 前 10 阶谐波）平均幅值相对谱中位数的倍数。
    越大说明这条带解调出的周期冲击越清晰 —— 直接衡量"该带适不适合做轴承解调"。"""
    env = np.asarray(env, dtype=np.float64)
    ef, ea = avg_amp_spectrum(env - env.mean(), fs, max(64, int(round(fs / 4.0))))
    df = float(ef[1] - ef[0])
    w = max(1, int(round(3.0 / df)))  # ±3 Hz 容差，容忍转速波动
    med = float(np.median(ea)) or 1.0
    best_s, best_type = 0.0, None
    for key in ("BPFO", "BPFI", "BSF", "FTF"):
        f0 = ff[key]
        if f0 <= 0:
            continue
        amps, h = [], 1
        while h <= 10 and f0 * h < ef[-1] - 3 * df:
            c = int(round(f0 * h / df))
            lo, hi = max(0, c - w), min(len(ea), c + w + 1)
            amps.append(float(ea[lo:hi].max()))
            h += 1
        if len(amps) < 3:
            continue
        s = float(np.mean(amps)) / med
        if s > best_s:
            best_s, best_type = s, key
    return best_s, best_type


@app.route("/api/suggestband")
def api_suggestband():
    """智能选带，两种策略：
    - mode=kurt（默认，通用）：取带通信号峭度最高的候选带。不依赖任何轴承参数，
      适合没有型号/转速信息的场景；缺点是可能被个别随机尖峰误导。
    - mode=harmonic（精准）：逐条候选带做包络解调，按「包络谱故障谐波突出度」
      （BPFO/BPFI/BSF/FTF 前 10 阶谐波平均幅值 ÷ 谱中位数）选最优，
      直接对准"能否解调出轴承谱线"，需要轴承型号与转速。"""
    fid = request.args["id"]
    ch = request.args.get("ch", "DE")
    meta = get_meta(fid)
    fs = int(request.args.get("fs", meta["fs"]))
    bw = float(request.args.get("bw", 1000))
    mode = request.args.get("mode", "kurt")
    start = max(0, int(request.args.get("start", 0)))
    n = int(request.args.get("n", 0))
    x_all = get_signal(fid, ch)
    x = x_all[start:start + n] if n > 0 else x_all
    if len(x) < 256:  # 太短的窗口峭度估计不可靠，退回全记录
        x = x_all
        start, n = 0, len(x_all)
    ff = fault_freqs(meta["rpm"], ch)
    ny = fs / 2.0
    grid = []
    best = None
    best_val = None
    fc = bw / 2 + 100
    while fc + bw / 2 < ny * 0.95:
        lo, hi = fc - bw / 2, fc + bw / 2
        try:
            sos = butter(4, [lo, hi], btype="bandpass", fs=fs, output="sos")
            bp = sosfiltfilt(sos, x)
            k = kurtosis(bp)
            hs, htype = env_fault_score(np.abs(hilbert(bp)), fs, ff) \
                if mode == "harmonic" else (0.0, None)
        except Exception:
            fc += max(100.0, bw / 2)
            continue
        row = {"fc": round(fc, 0), "lo": round(lo, 0), "hi": round(hi, 0),
               "kurt": round(k, 3), "hscore": round(hs, 2), "htype": htype}
        grid.append(row)
        val = hs if mode == "harmonic" else k
        if best_val is None or val > best_val:
            best_val, best = val, row
        fc += max(100.0, bw / 2)
    return jsonify({"bw": bw, "mode": mode, "start": start, "n": len(x),
                    "grid": grid, "best": best})


@app.route("/api/compare")
def api_compare():
    """用当前选定频带批量跑全部文件，看这套特征能否把类别分开。"""
    ch = request.args.get("ch", "DE")
    flo = float(request.args.get("flo", 2000))
    fhi = float(request.args.get("fhi", 4000))
    order = int(request.args.get("order", 4))
    key = (ch, round(flo, 1), round(fhi, 1), order)
    if key in _COMPARE_CACHE:
        return jsonify(_COMPARE_CACHE[key])

    rows = []
    for meta in sorted(FILES.values(), key=lambda m: (m["class_id"] is None, m["class_id"] or 0)):
        if ch not in meta["channels"]:
            continue
        try:
            x = get_signal(meta["id"], ch)
            fs = meta["fs"]
            _, env, ef, ea, lo, hi = get_envelope(meta["id"], ch, fs, flo, fhi, order)
            st_env = stats_of(env)
            st_raw = stats_of(x)
            hrows, scores, dom = harmonics_table(meta["rpm"], ef, ea, st_env["rms"], ch)
            at1 = {r["family"]: r for r in hrows if r["k"] == 1}
            rows.append({
                "id": meta["id"], "label": meta["label"], "family": meta["family"],
                "class_id": meta["class_id"], "size": meta["size"], "rpm": meta["rpm"],
                "rms": st_raw["rms"], "kurt": st_raw["kurt"],
                "env_kurt": st_env["kurt"], "env_rms": st_env["rms"],
                "a_ftf": at1.get("FTF", {}).get("amp", 0.0),
                "a_bsf": at1.get("BSF", {}).get("amp", 0.0),
                "a_bpfo": at1.get("BPFO", {}).get("amp", 0.0),
                "a_bpfi": at1.get("BPFI", {}).get("amp", 0.0),
                "scores": scores, "dominant": dom,
            })
        except Exception as exc:                       # 单文件出错不影响整表
            rows.append({"id": meta["id"], "label": meta["label"], "error": str(exc)})

    payload = {"band": {"flo": flo, "fhi": fhi, "order": order}, "rows": rows}
    if len(_COMPARE_CACHE) > 8:
        _COMPARE_CACHE.clear()
    _COMPARE_CACHE[key] = payload
    return jsonify(payload)


def _free_port(host, port, span=20):
    """端口被占用时顺延找一个空的，避免二次启动直接报错退出。"""
    import socket

    for p in range(port, port + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    return port


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5175)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    print(f"数据集目录: {DATA_DIR}  已索引 {len(FILES)} 个文件")
    if not FILES:
        print("警告: 目录里没有可用的 .mat 文件")
    port = _free_port(args.host, args.port)
    if port != args.port:
        print(f"端口 {args.port} 已被占用，改用 {port}")
    args.port = port
    url = f"http://{args.host}:{args.port}"
    print(f"振动分析台已启动: {url}")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
