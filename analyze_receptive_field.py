import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

SR = 12000
KERNELS = [64, 16, 3]
STRIDES = [8, 2, 1]
PADDINGS = [32, 8, 1]
INPUT_LEN = 1024


def compute_receptive_field(kernels, strides, paddings, input_len):
    layer_sizes = [input_len]
    for k, s, p in zip(kernels, strides, paddings):
        out = (layer_sizes[-1] + 2 * p - k) // s + 1
        layer_sizes.append(out)

    rf = 1
    for k, s in zip(reversed(kernels), reversed(strides)):
        rf = rf * s + (k - s)

    print(f"\n感受野逐层累积 (输入 {input_len} 点):")
    print(f"  Conv1: kernel={KERNELS[0]:2d}, stride={STRIDES[0]:2d} → 输出 {layer_sizes[1]:3d} 点, "
          f"单层感受野 = {KERNELS[0]:2d} 点 = {KERNELS[0]/SR*1000:.2f} ms")

    rf2 = KERNELS[0] + (KERNELS[1] - 1) * STRIDES[0]
    print(f"  Conv2: kernel={KERNELS[1]:2d}, stride={STRIDES[1]:2d} → 输出 {layer_sizes[2]:3d} 点, "
          f"累积感受野 = {rf2:3d} 点 = {rf2/SR*1000:.2f} ms")

    rf3 = rf2 + (KERNELS[2] - 1) * STRIDES[0] * STRIDES[1]
    print(f"  Conv3: kernel={KERNELS[2]:2d}, stride={STRIDES[2]:2d} → 输出 {layer_sizes[3]:3d} 点, "
          f"累积感受野 = {rf3:3d} 点 = {rf3/SR*1000:.2f} ms")

    print(f"\n最终 FC 层的总感受野 = {rf} 点 = {rf/SR*1000:.2f} ms "
          f"(覆盖 {rf/SR*1000:.1f} ms ≈ {rf/SR:.3f} 转)")

    return rf, layer_sizes


def simulate_impulse_train(freqs, sr, duration_ms):
    t = np.linspace(0, duration_ms / 1000, int(sr * duration_ms / 1000))
    signals = {}
    for name, freq in freqs.items():
        carrier = np.sin(2 * np.pi * 3000 * t)
        decay = np.exp(-t * 800)
        impulse_train = np.zeros_like(t)
        period = 1.0 / freq
        n_impulses = int(duration_ms / 1000 / period)
        for i in range(n_impulses):
            start = i * period
            idx = int(start * sr)
            width = int(0.002 * sr)
            if idx + width < len(t):
                envelope = np.exp(-np.arange(width) / (0.001 * sr))
                impulse_train[idx:idx + width] = envelope
        signal = impulse_train * carrier * decay
        signals[name] = (t, signal)
    return signals


def visualize_impulses(signals, window_size_points):
    fig, axes = plt.subplots(2, 2, figsize=(14, 8))
    ax = axes[0][0]
    for name, (t, s) in signals.items():
        ax.plot(t * 1000, s, linewidth=1.2, alpha=0.85, label=f"{name}")
    ax.set_title("轴承故障冲击模拟（3kHz载波 + 指数衰减）", fontsize=12)
    ax.set_xlabel("时间 (ms)")
    ax.legend(fontsize=9)
    ax.grid(True, alpha=0.3)

    ax2 = axes[0][1]
    window_ms = window_size_points / SR * 1000
    for name, (t, s) in signals.items():
        mid = len(t) // 2
        half_w = int(window_size_points / 2)
        start, end = max(0, mid - half_w), min(len(t), mid + half_w)
        ax2.plot(t[start:end] * 1000, s[start:end], linewidth=1.5, label=name)
    ax2.axvline(t[start] * 1000, color="red", linestyle="--", alpha=0.5, label=f"Conv1窗口={window_ms:.2f}ms")
    ax2.axvline(t[end - 1] * 1000, color="red", linestyle="--", alpha=0.5)
    ax2.set_title(f"Conv1 单层感受野 ({window_size_points}点 = {window_ms:.2f}ms) 能看到什么？", fontsize=11)
    ax2.set_xlabel("时间 (ms)")
    ax2.legend(fontsize=8)
    ax2.grid(True, alpha=0.3)

    ax3 = axes[1][0]
    rf2 = KERNELS[0] + (KERNELS[1] - 1) * STRIDES[0]
    w2_ms = rf2 / SR * 1000
    for name, (t, s) in signals.items():
        mid = len(t) // 2
        half_w = int(rf2 / 2)
        start, end = max(0, mid - half_w), min(len(t), mid + half_w)
        ax3.plot(t[start:end] * 1000, s[start:end], linewidth=1.5, label=name)
    ax3.axvline(t[start] * 1000, color="red", linestyle="--", alpha=0.5, label=f"Conv2累积={w2_ms:.2f}ms")
    ax3.axvline(t[end - 1] * 1000, color="red", linestyle="--", alpha=0.5)
    ax3.set_title(f"Conv2 累积感受野 ({rf2}点 = {w2_ms:.2f}ms) 能看到什么？", fontsize=11)
    ax3.set_xlabel("时间 (ms)")
    ax3.legend(fontsize=8)
    ax3.grid(True, alpha=0.3)

    ax4 = axes[1][1]
    rf3 = rf2 + (KERNELS[2] - 1) * STRIDES[0] * STRIDES[1]
    w3_ms = rf3 / SR * 1000
    for name, (t, s) in signals.items():
        mid = len(t) // 2
        half_w = int(rf3 / 2)
        start, end = max(0, mid - half_w), min(len(t), mid + half_w)
        ax4.plot(t[start:end] * 1000, s[start:end], linewidth=1.5, label=name)
    ax4.axvline(t[start] * 1000, color="red", linestyle="--", alpha=0.5, label=f"Conv3累积={w3_ms:.2f}ms")
    ax4.axvline(t[end - 1] * 1000, color="red", linestyle="--", alpha=0.5)
    ax4.set_title(f"Conv3 累积感受野 ({rf3}点 = {w3_ms:.2f}ms) 能看到完整冲击周期！", fontsize=11)
    ax4.set_xlabel("时间 (ms)")
    ax4.legend(fontsize=8)
    ax4.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig("receptive_field_analysis.png", dpi=150, bbox_inches="tight")
    plt.close()
    print("\n✓ receptive_field_analysis.png 已生成")


def plot_single_impulse_with_rf():
    t = np.linspace(0, 0.01, 120)
    carrier = np.sin(2 * np.pi * 3000 * t)
    decay = np.exp(-t * 1500)
    impulse = carrier * decay

    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(t * 1000, impulse, linewidth=2, color="#1976D2", label="单个冲击事件 (冲击尖峰 + 振铃)")

    k1_ms = KERNELS[0] / SR * 1000
    ax.axvspan(0, k1_ms, alpha=0.2, color="red", label=f"Conv1 单层窗口 = {k1_ms:.2f}ms")
    ax.axvline(k1_ms, color="red", linestyle="--", alpha=0.7)

    ax.fill_between(t * 1000, impulse, where=(t * 1000 < k1_ms),
                    alpha=0.4, color="orange", label="Conv1 实际能看到的部分")

    ax.set_title("关键认知：Conv1 看的不是「两个冲击的间隔」，而是「单个冲击的完整波形」\n"
                 "5.3ms 窗口 = 冲击尖峰 + 完整的振铃衰减 → 足够识别故障类型",
                 fontsize=12, fontweight="bold")
    ax.set_xlabel("时间 (ms)")
    ax.set_ylabel("幅度")
    ax.legend(loc="upper right", fontsize=9)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    plt.savefig("single_impulse_vs_rf.png", dpi=150, bbox_inches="tight")
    plt.close()
    print("✓ single_impulse_vs_rf.png 已生成")


if __name__ == "__main__":
    rf, sizes = compute_receptive_field(KERNELS, STRIDES, PADDINGS, INPUT_LEN)

    freqs = {
        "内圈故障 (162Hz)": 162,
        "外圈故障 (108Hz)": 108,
        "滚动体故障 (141Hz)": 141,
    }

    signals = simulate_impulse_train(freqs, SR, duration_ms=100)

    visualize_impulses(signals, KERNELS[0])

    plot_single_impulse_with_rf()

    print(f"\n结论:")
    print(f"  Conv1 单层感受野: {KERNELS[0]/SR*1000:.2f}ms → 只能看到 0~1 个相邻冲击")
    print(f"  Conv2 累积感受野: {(KERNELS[0] + (KERNELS[1]-1)*STRIDES[0])/SR*1000:.2f}ms → 可以看到 1~2 个冲击")
    rf3 = KERNELS[0] + (KERNELS[1] - 1) * STRIDES[0] + (KERNELS[2] - 1) * STRIDES[0] * STRIDES[1]
    print(f"  Conv3 累积感受野: {rf3/SR*1000:.2f}ms → 可以看到 2~3 个冲击的间隔模式")
    print(f"\n  Conv1 的职责 = 冲击波形检测器（波形形状/振铃频率区分故障类型）")
    print(f"  Conv2+ 的职责 = 间隔模式识别（多少ms来一次冲击 = 故障特征频率）")