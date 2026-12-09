import os
import torch
# 做的事情是：让 CUDA runtime 在 scipy/numpy 之前就完成初始化，抢占好 GPU 内存空间，之后 scipy 在 CPU 上怎么分配都不会干扰到 GPU 的内存布局了。
if torch.cuda.is_available(): #
    _ = torch.zeros(1, device="cuda")
    torch.cuda.synchronize()
    torch.cuda.empty_cache()
import scipy.io as sio
import numpy as np
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from torch.utils.data import Dataset, DataLoader
import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# ============ 参数配置 ============
DATA_DIR = "./CWRU"          # mat文件存放目录
SAMPLE_LEN = 1024            # 每段信号长度，约0.085秒，覆盖2.5个转
OVERLAP = 512                # 切片重叠，数据增强
CLASS_NUM = 10               # 10分类

# CWRU 10类数据文件名映射（0hp负载下）
# 你需要从CWRU官网下载对应文件，按这个字典整理
FILE_MAP = {
    0:  ["Normal_0.mat"],    # 正常
    1:  ["IR007_0.mat"],     # 内圈0.007
    2:  ["IR014_0.mat"],     # 内圈0.014
    3:  ["IR021_0.mat"],     # 内圈0.021
    4:  ["OR007_0.mat"],     # 外圈0.007
    5:  ["OR014_0.mat"],     # 外圈0.014
    6:  ["OR021_0.mat"],     # 外圈0.021
    7:  ["B007_0.mat"],      # 滚动体0.007
    8:  ["B014_0.mat"],      # 滚动体0.014
    9:  ["B021_0.mat"],      # 滚动体0.021
}

num_classes = 10

def load_mat_signal(filepath):
    """读取mat文件中的DE振动信号"""
    mat = sio.loadmat(filepath)
    # 找到DE通道的key，CWRU的key命名不规则，需要自动匹配
    de_key = [k for k in mat.keys() if 'DE_time' in k][0]
    return mat[de_key].squeeze()

def segment_signal(signal, sample_len=1024, overlap=512):
    """信号切片——这是振动信号建模最关键的一步"""
    segments = []
    step = sample_len - overlap
    for i in range(0, len(signal) - sample_len, step):
        seg = signal[i:i+sample_len]
        segments.append(seg)
    return np.array(segments)

# ============ 构建数据集 ============
def build_dataset():
    X_all, y_all = [], []
    for label, files in FILE_MAP.items():
        for f in files:
            path = os.path.join(DATA_DIR, f)
            sig = load_mat_signal(path)
            segs = segment_signal(sig, SAMPLE_LEN, OVERLAP)
            X_all.append(segs)
            y_all.append(np.full(len(segs), label))
    X = np.concatenate(X_all, axis=0)
    y = np.concatenate(y_all, axis=0)
    return X, y

X, y = build_dataset()
print(f"原始切片数: {X.shape}, 标签分布: {np.bincount(y)}")
# 期望每类约200~400段，总计2000~4000段

# 划分训练/测试集（分层抽样，保证类别比例）
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42, stratify=y
)

# 标准化（按训练集统计量）——振动信号幅度差异大，必须做
scaler = StandardScaler()
X_train = scaler.fit_transform(X_train)
X_test = scaler.transform(X_test)

# 转成PyTorch格式 (N, 1, L) —— 1D-CNN要求通道维
X_train = X_train[:, np.newaxis, :]
X_test = X_test[:, np.newaxis, :]


class BearingCNN(torch.nn.Module):
    def __init__(self, in_channels=1, num_classes=num_classes):
        super().__init__()
        # 卷积块1：大卷积核捕捉冲击脉冲（类似包络解调中的共振峰提取）
        self.conv1 = torch.nn.Sequential(
            torch.nn.Conv1d(in_channels, 16, kernel_size=64, stride=8, padding=32),
            torch.nn.BatchNorm1d(16),
            torch.nn.ReLU(),
            torch.nn.MaxPool1d(kernel_size=2, stride=2)
        )
        # 卷积块2：中等卷积核细化局部模式
        self.conv2 = torch.nn.Sequential(
            torch.nn.Conv1d(16, 32, kernel_size=16, stride=2, padding=8),
            torch.nn.BatchNorm1d(32),
            torch.nn.ReLU(),
            torch.nn.MaxPool1d(kernel_size=2, stride=2)
        )
        # 卷积块3：小卷积核提取精细特征
        self.conv3 = torch.nn.Sequential(
            torch.nn.Conv1d(32, 64, kernel_size=3, stride=1, padding=1),
            torch.nn.BatchNorm1d(64),
            torch.nn.ReLU(),
            torch.nn.AdaptiveAvgPool1d(16)  # 自适应池化，输出固定长度
        )
        # 分类头
        self.fc = torch.nn.Sequential(
            torch.nn.Linear(64 * 16, 100),
            torch.nn.ReLU(),
            torch.nn.Dropout(0.3),
            torch.nn.Linear(100, num_classes)
        )

    def forward(self, x):
        x = self.conv1(x)   # (B, 16, L1)
        x = self.conv2(x)   # (B, 32, L2)
        x = self.conv3(x)   # (B, 64, 16)
        x = x.view(x.size(0), -1)  # 展平
        x = self.fc(x)
        return x


class BearingDataset(Dataset):
    def __init__(self, X, y):
        self.X = torch.FloatTensor(X)
        self.y = torch.LongTensor(y)

    def __len__(self):
        return len(self.y)

    def __getitem__(self, idx):
        return self.X[idx], self.y[idx]


train_loader = DataLoader(BearingDataset(X_train, y_train), batch_size=64, shuffle=True)
test_loader = DataLoader(BearingDataset(X_test, y_test), batch_size=64, shuffle=False)

# ============ 训练 ============
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
# device = torch.device("cpu")
model = BearingCNN().to(device)
criterion = torch.nn.CrossEntropyLoss()
optimizer = torch.optim.Adam(model.parameters(), lr=1e-3, weight_decay=1e-4)

EPOCHS = 50
PATIENCE = 10
BEST_PATH = "best_model.pth"
best_test_acc = 0.0
patience_counter = 0
train_losses, test_losses, train_accs, test_accs = [], [], [], []

for epoch in range(EPOCHS):
    model.train()
    train_loss, correct = 0, 0
    for X_batch, y_batch in train_loader:
        X_batch, y_batch = X_batch.to(device), y_batch.to(device)
        optimizer.zero_grad()
        out = model(X_batch)
        loss = criterion(out, y_batch)
        loss.backward()
        optimizer.step()
        train_loss += loss.item() * len(y_batch)
        correct += (out.argmax(1) == y_batch).sum().item()

    train_loss /= len(y_train)
    train_acc = correct / len(y_train)

    model.eval()
    test_loss, test_correct = 0, 0
    with torch.no_grad():
        for Xb, yb in test_loader:
            Xb, yb = Xb.to(device), yb.to(device)
            out = model(Xb)
            test_loss += criterion(out, yb).item() * len(yb)
            test_correct += (out.argmax(1) == yb).sum().item()

    test_loss /= len(y_test)
    test_acc = test_correct / len(y_test)

    train_losses.append(train_loss)
    test_losses.append(test_loss)
    train_accs.append(train_acc)
    test_accs.append(test_acc)

    print(f"Epoch {epoch + 1:2d} | Loss: {train_loss:.4f}/{test_loss:.4f} | "
          f"Acc: {train_acc:.4f}/{test_acc:.4f}", end="")

    if test_acc > best_test_acc:
        best_test_acc = test_acc
        best_epoch = epoch + 1
        torch.save(model.state_dict(), BEST_PATH)
        patience_counter = 0
        print("  ★ 保存最佳模型")
    else:
        patience_counter += 1
        print(f"  (早停计数 {patience_counter}/{PATIENCE})")
        if patience_counter >= PATIENCE:
            print(f"\n早停触发！Epoch {epoch + 1} 后停止训练。")
            break

print(f"\n加载最佳模型 (Epoch {best_epoch})，测试精度: {best_test_acc:.4f}")
model.load_state_dict(torch.load(BEST_PATH, map_location=device, weights_only=True))
joblib.dump(scaler, "scaler.pkl")
print(f"模型已保存至: {os.path.abspath(BEST_PATH)}")
print(f"标准化器已保存至: {os.path.abspath('scaler.pkl')}")

# ============ 绘制训练曲线 ============
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4))
epochs = range(1, len(train_losses) + 1)

ax1.plot(epochs, train_losses, "b-", label="Train Loss", linewidth=2)
ax1.plot(epochs, test_losses, "r-", label="Test Loss", linewidth=2)
ax1.axvline(best_epoch, color="g", linestyle="--", label=f"Best Epoch={best_epoch}")
ax1.set_xlabel("Epoch")
ax1.set_ylabel("Loss")
ax1.set_title("Loss Curve")
ax1.legend()
ax1.grid(True, alpha=0.3)

ax2.plot(epochs, train_accs, "b-", label="Train Acc", linewidth=2)
ax2.plot(epochs, test_accs, "r-", label="Test Acc", linewidth=2)
ax2.axvline(best_epoch, color="g", linestyle="--", label=f"Best Epoch={best_epoch}")
ax2.set_xlabel("Epoch")
ax2.set_ylabel("Accuracy")
ax2.set_title("Accuracy Curve")
ax2.set_ylim(0.8, 1.02)
ax2.legend()
ax2.grid(True, alpha=0.3)

plt.tight_layout()
curve_path = "training_curves.png"
plt.savefig(curve_path, dpi=150)
print(f"训练曲线已保存至: {os.path.abspath(curve_path)}")