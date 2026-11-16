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

# 驱动端轴承 SKF 6205-2RS JEM 几何参数（英寸）
GEOM = {"n": 9, "d": 0.3126, "D": 1.537}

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
        family = tag[:2].upper()
        size = int(tag[2:]) / 1000.0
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
        chans, rpm = {}, None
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
                try:
                    rpm = float(np.asarray(v).squeeze())
                except Exception:
                    pass
        if "DE" not in chans:            # 只保留有驱动端通道的文件
            continue
        n = int(np.asarray(mat[chans["DE"]]).squeeze().shape[0])
        # 采样率推断：CWRU 12k 集每档 10 s；正常基线 97 号文件是 48 kHz 的 5 s 记录
        fs = 48000 if n > 200000 else 12000
        meta.update({
            "path": os.path.join(DATA_DIR, path),
            "channels": {k: v for k, v in chans.items()},
            "n": n,
            "fs": fs,
            "rpm": rpm if rpm else 1797.0,
            "rpm_src": "文件内 RPM 字段" if rpm else "文件无 RPM，按 0 hp 标称 1797 rpm",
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


def fault_freqs(rpm):
    fr = rpm / 60.0
    r = GEOM["d"] / GEOM["D"]
    n = GEOM["n"]
    return {
        "fr": fr,
        "FTF": 0.5 * fr * (1 - r),
        "BSF": 0.5 * fr * (r ** -1) * (1 - r * r),
        "BPFO": 0.5 * n * fr * (1 - r),
        "BPFI": 0.5 * n * fr * (1 + r),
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


def get_spectrum(fid, ch, fs):
    key = (fid, ch, fs)
    if key not in _SPEC_CACHE:
        x = get_signal(fid, ch)
        nperseg = int(round(fs / 2.0))
        f, a = avg_amp_spectrum(x, fs, nperseg)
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


def harmonics_table(rpm, ef, ea, env_rms):
    """在理论故障频率处取包络谱峰值，判断哪一族故障特征最突出。"""
    fr = fault_freqs(rpm)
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
             "class_id", "label", "n", "fs", "rpm", "rpm_src", "channels")
        })
    out.sort(key=lambda m: (m["class_id"] is None, m["class_id"] or 0, m["name"]))
    return jsonify({
        "files": out,
        "geom": GEOM,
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
    f, a = get_spectrum(fid, ch, fs)
    x = get_signal(fid, ch)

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
        "peaks": picked, "stats": stats_of(x),
        "faults": fault_freqs(meta["rpm"]),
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
    n = min(len(get_signal(fid, ch)) - start, int(request.args.get("n", 4096)))

    bp, env, ef, ea, flo2, fhi2 = get_envelope(fid, ch, fs, flo, fhi, order)
    env_stats = stats_of(env)
    x = get_signal(fid, ch)
    raw_rms = float(np.sqrt(np.mean(x ** 2)))

    rows, scores, dominant = harmonics_table(meta["rpm"], ef, ea, env_stats["rms"])
    env_seg = env[start:start + n]
    band_seg = bp[start:start + n]

    return jsonify({
        "band": {"flo": flo2, "fhi": fhi2, "order": order},
        "env": series_payload(env_seg, 4000),
        "bp": series_payload(band_seg, 1200),
        "start": start, "count": int(n), "fs": fs,
        "env_stats": env_stats,
        "raw_rms": raw_rms,
        "envspec": {"f": b64(ef), "a": b64(ea)},
        "faults": fault_freqs(meta["rpm"]),
        "harmonics": rows, "family_scores": scores, "dominant": dominant,
    })


@app.route("/api/suggestband")
def api_suggestband():
    """谱峭度选带：在候选频带上算带通信号峭度，取峭度最大（冲击性最强）的共振带。"""
    fid = request.args["id"]
    ch = request.args.get("ch", "DE")
    meta = get_meta(fid)
    fs = int(request.args.get("fs", meta["fs"]))
    bw = float(request.args.get("bw", 1000))
    x = get_signal(fid, ch)
    ny = fs / 2.0
    grid = []
    best = None
    fc = bw / 2 + 100
    while fc + bw / 2 < ny * 0.95:
        lo, hi = fc - bw / 2, fc + bw / 2
        try:
            sos = butter(4, [lo, hi], btype="bandpass", fs=fs, output="sos")
            bp = sosfiltfilt(sos, x)
            k = kurtosis(bp)
        except Exception:
            fc += max(100.0, bw / 2)
            continue
        grid.append({"fc": round(fc, 0), "lo": round(lo, 0), "hi": round(hi, 0), "kurt": k})
        if best is None or k > best["kurt"]:
            best = {"fc": round(fc, 0), "lo": round(lo, 0), "hi": round(hi, 0), "kurt": k}
        fc += max(100.0, bw / 2)
    return jsonify({"bw": bw, "grid": grid, "best": best})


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
            hrows, scores, dom = harmonics_table(meta["rpm"], ef, ea, st_env["rms"])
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
