import os
import torch
if torch.cuda.is_available():
    _ = torch.zeros(1, device="cuda")
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

MODEL_PATH = "best_model.pth"
NUM_CLASSES = 10


class BearingCNN(torch.nn.Module):
    def __init__(self, in_channels=1, num_classes=NUM_CLASSES):
        super().__init__()
        self.conv1 = torch.nn.Sequential(
            torch.nn.Conv1d(in_channels, 16, kernel_size=64, stride=8, padding=32),
            torch.nn.BatchNorm1d(16),
            torch.nn.ReLU(),
            torch.nn.MaxPool1d(kernel_size=2, stride=2)
        )
        self.conv2 = torch.nn.Sequential(
            torch.nn.Conv1d(16, 32, kernel_size=16, stride=2, padding=8),
            torch.nn.BatchNorm1d(32),
            torch.nn.ReLU(),
            torch.nn.MaxPool1d(kernel_size=2, stride=2)
        )
        self.conv3 = torch.nn.Sequential(
            torch.nn.Conv1d(32, 64, kernel_size=3, stride=1, padding=1),
            torch.nn.BatchNorm1d(64),
            torch.nn.ReLU(),
            torch.nn.AdaptiveAvgPool1d(16)
        )
        self.fc = torch.nn.Sequential(
            torch.nn.Linear(64 * 16, 100),
            torch.nn.ReLU(),
            torch.nn.Dropout(0.3),
            torch.nn.Linear(100, num_classes)
        )

    def forward(self, x):
        x = self.conv1(x)
        x = self.conv2(x)
        x = self.conv3(x)
        x = x.view(x.size(0), -1)
        x = self.fc(x)
        return x


def plot_filters(weights, title, save_path, ncols=4):
    out_ch, in_ch, ksize = weights.shape
    nrows = (out_ch + ncols - 1) // ncols
    fig, axes = plt.subplots(nrows, ncols, figsize=(4 * ncols, 3 * nrows))
    if nrows == 1:
        axes = axes.reshape(1, -1)
    for i in range(out_ch):
        ax = axes[i // ncols][i % ncols]
        w = weights[i, 0, :].numpy()
        ax.plot(w, color="#2196F3", linewidth=1.5)
        ax.axhline(0, color="gray", linewidth=0.5)
        ax.set_title(f"Filter {i}", fontsize=10)
        ax.set_xlim(0, ksize - 1)
    for j in range(out_ch, nrows * ncols):
        axes[j // ncols][j % ncols].axis("off")
    fig.suptitle(title, fontsize=14, fontweight="bold", y=1.01)
    plt.tight_layout()
    plt.savefig(save_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  ✓ {save_path}")


def plot_filter_groups(weights, title, save_path, groups, sr=12000):
    out_ch, in_ch, ksize = weights.shape
    fig, axes = plt.subplots(1, len(groups), figsize=(5 * len(groups), 4))
    if len(groups) == 1:
        axes = [axes]
    for ax, (group_name, indices) in zip(axes, groups):
        for idx in indices:
            w = weights[idx, 0, :].numpy()
            t = np.arange(ksize) / sr * 1000
            ax.plot(t, w, linewidth=1.2, alpha=0.8, label=f"F{idx}")
        ax.axhline(0, color="gray", linewidth=0.5)
        ax.set_title(f"{group_name}", fontsize=12, fontweight="bold")
        ax.set_xlabel("时间 (ms)")
        ax.set_ylabel("权重")
        ax.legend(fontsize=8)
    fig.suptitle(title, fontsize=14, fontweight="bold")
    plt.tight_layout()
    plt.savefig(save_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  ✓ {save_path}")


def analyze_filters(weights, layer_name):
    out_ch, in_ch, ksize = weights.shape
    print(f"\n{'='*55}")
    print(f"分析: {layer_name}  (output={out_ch}, kernel={ksize}, in_ch={in_ch})")
    print(f"{'='*55}")
    print(f"  频谱分析:")
    for i in range(out_ch):
        w = weights[i, 0, :].numpy()
        freq = np.abs(np.fft.rfft(w))
        peak_idx = np.argmax(freq[1:]) + 1
        peak_freq_ratio = peak_idx / ksize
        energy = np.sum(w ** 2)
        zero_crossings = np.sum(np.diff(np.signbit(w)))
        tag = ""
        if zero_crossings >= ksize / 4:
            tag = "[振荡型 ← 冲击敏感]"
        elif zero_crossings <= 2:
            tag = "[平滑型 ← 趋势/背景]"
        else:
            tag = "[混合型]"
        print(f"  Filter {i:2d}: 零交叉={zero_crossings:2d}, 能量={energy:.4f}, 主频={peak_freq_ratio:.3f}  {tag}")


if __name__ == "__main__":
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = BearingCNN().to(device)
    model.load_state_dict(torch.load(MODEL_PATH, map_location=device, weights_only=True))
    model.eval()
    print(f"模型已加载: {MODEL_PATH}")

    w1 = model.conv1[0].weight.detach().cpu()
    w2 = model.conv2[0].weight.detach().cpu()
    w3 = model.conv3[0].weight.detach().cpu()

    print("\n[1/4] 绘制各层卷积核权重...")
    plot_filters(w1, "Conv1 Filters (kernel=64, stride=8)", "conv1_filters.png", ncols=4)
    plot_filters(w2[:16], "Conv2 Filters (前16个, kernel=16, stride=2)", "conv2_filters.png", ncols=4)
    plot_filters(w3[:16], "Conv3 Filters (前16个, kernel=3, stride=1)", "conv3_filters.png", ncols=4)

    print("\n[2/4] 按类型分组可视化 Conv1...")
    analyze_filters(w1, "Conv1")
    zero_cross = [np.sum(np.diff(np.signbit(w1[i, 0, :].numpy()))) for i in range(16)]
    oscillatory = [i for i, zc in enumerate(zero_cross) if zc >= 10]
    smooth = [i for i, zc in enumerate(zero_cross) if zc <= 4]
    mixed = [i for i, zc in enumerate(zero_cross) if 5 <= zc <= 9]

    groups = []
    if oscillatory:
        groups.append(("振荡型 (冲击敏感)", oscillatory))
    if smooth:
        groups.append(("平滑型 (背景/趋势)", smooth))
    if mixed:
        groups.append(("混合型", mixed))

    plot_filter_groups(w1, "Conv1 滤波器按类型分组 (12kHz采样下的时间轴)",
                       "conv1_groups.png", groups, sr=12000)

    print("\n[3/4] 权重统计分布...")
    fig, axes = plt.subplots(1, 3, figsize=(15, 4))
    for ax, (name, w) in zip(axes, [("Conv1", w1), ("Conv2", w2), ("Conv3", w3)]):
        flat = w.numpy().flatten()
        ax.hist(flat, bins=50, color="#2196F3", edgecolor="white", alpha=0.8)
        ax.axvline(0, color="red", linestyle="--", linewidth=0.8)
        ax.set_title(f"{name} 权重分布 (mean={flat.mean():.4f}, std={flat.std():.4f})")
        ax.set_xlabel("权重值")
        ax.set_ylabel("频次")
    plt.tight_layout()
    plt.savefig("filter_distributions.png", dpi=150, bbox_inches="tight")
    plt.close()
    print("  ✓ filter_distributions.png")

    print("\n[4/4] 频谱分析...")
    fig, axes = plt.subplots(4, 4, figsize=(16, 12))
    for i in range(16):
        ax = axes[i // 4][i % 4]
        w = w1[i, 0, :].numpy()
        freq = np.abs(np.fft.rfft(w))
        freqs = np.fft.rfftfreq(len(w), d=1 / 12000)
        ax.plot(freqs / 1000, freq, color="#FF5722", linewidth=1.2)
        ax.set_title(f"Filter {i}", fontsize=10)
        ax.set_xlabel("频率 (kHz)", fontsize=8)
        ax.set_ylabel("幅度", fontsize=8)
        ax.tick_params(labelsize=7)
    fig.suptitle("Conv1 16个滤波器的频谱分析 (12kHz 采样)", fontsize=14, fontweight="bold")
    plt.tight_layout()
    plt.savefig("conv1_spectra.png", dpi=150, bbox_inches="tight")
    plt.close()
    print("  ✓ conv1_spectra.png")

    print(f"\n完成！共生成 6 张图，保存在 {os.path.abspath('.')}")