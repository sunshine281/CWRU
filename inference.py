import os
import torch
if torch.cuda.is_available():
    _ = torch.zeros(1, device="cuda")
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
import scipy.io as sio
import numpy as np
import joblib

MODEL_PATH = "best_model.pth"
SCALER_PATH = "scaler.pkl"
SAMPLE_LEN = 1024
OVERLAP = 512
NUM_CLASSES = 10

LABEL_MAP = {
    0: "正常",
    1: "内圈故障 0.007",
    2: "内圈故障 0.014",
    3: "内圈故障 0.021",
    4: "外圈故障 0.007",
    5: "外圈故障 0.014",
    6: "外圈故障 0.021",
    7: "滚动体故障 0.007",
    8: "滚动体故障 0.014",
    9: "滚动体故障 0.021",
}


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


def load_mat_signal(filepath):
    mat = sio.loadmat(filepath)
    de_key = [k for k in mat.keys() if 'DE_time' in k][0]
    return mat[de_key].squeeze()


def segment_signal(signal, sample_len=SAMPLE_LEN, overlap=OVERLAP):
    segments = []
    step = sample_len - overlap
    for i in range(0, len(signal) - sample_len, step):
        segments.append(signal[i:i + sample_len])
    return np.array(segments)


def predict(filepath, model, scaler, device):
    sig = load_mat_signal(filepath)
    segs = segment_signal(sig)
    if len(segs) == 0:
        raise ValueError(f"信号太短，无法切片: {filepath}")

    segs = scaler.transform(segs)
    segs = segs[:, np.newaxis, :]
    X = torch.FloatTensor(segs).to(device)

    model.eval()
    with torch.no_grad():
        logits = model(X)
        probs = torch.softmax(logits, dim=1)
        preds = logits.argmax(1).cpu().numpy()

    return preds, probs.cpu().numpy()


def print_report(filepath, preds, probs):
    file_name = os.path.basename(filepath)
    counts = np.bincount(preds, minlength=NUM_CLASSES)
    seg_total = len(preds)

    print(f"\n{'='*55}")
    print(f"文件: {file_name}")
    print(f"切片数: {seg_total}")
    print(f"{'='*55}")
    print(f"{'标签':<4} {'故障描述':<20} {'切片数':>6} {'占比':>8} {'平均置信度':>10}")
    print(f"{'-'*55}")

    avg_probs = probs.mean(axis=0)
    for label in range(NUM_CLASSES):
        cnt = counts[label]
        pct = cnt / seg_total * 100
        bar = "█" * int(pct / 2)
        print(f"{label:<4} {LABEL_MAP[label]:<20} {cnt:>6} {pct:>7.1f}% {avg_probs[label]:>10.4f}  {bar}")

    majority = np.argmax(counts)
    confidence = counts[majority] / seg_total * 100
    print(f"{'-'*55}")
    print(f"→ 诊断结果: 【{LABEL_MAP[majority]}】  (置信度 {confidence:.1f}%)")
    print(f"{'='*55}")


if __name__ == "__main__":
    import glob

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    model = BearingCNN().to(device)
    model.load_state_dict(torch.load(MODEL_PATH, map_location=device, weights_only=True))
    scaler = joblib.load(SCALER_PATH)
    print(f"模型已加载: {MODEL_PATH} ({sum(p.numel() for p in model.parameters()):,} 参数)")
    print(f"标准化器已加载: {SCALER_PATH}")

    test_files = [
        # os.path.join("CWRU", "Normal_0.mat"),
        # os.path.join("CWRU", "IR007_0.mat"),
        # os.path.join("CWRU", "OR014_0.mat"),
        os.path.join("CWRU", "B021_0.mat"),
    ]

    for f in test_files:
        preds, probs = predict(f, model, scaler, device)
        print_report(f, preds, probs)