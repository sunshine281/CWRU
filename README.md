# CWRU Bearing Fault Diagnosis — 1D-CNN 轴承故障诊断

基于凯斯西储大学（CWRU）轴承数据集的十分类故障诊断，用 1D-CNN 直接吃原始振动信号。

## 任务定义

输入驱动端（DE）振动信号切片，判定轴承状态：

| 标签 | 状态 | 故障直径 |
|---|---|---|
| 0 | 正常 | — |
| 1 / 2 / 3 | 内圈 IR | 0.007 / 0.014 / 0.021 in |
| 4 / 5 / 6 | 外圈 OR | 0.007 / 0.014 / 0.021 in |
| 7 / 8 / 9 | 滚动体 B | 0.007 / 0.014 / 0.021 in |

统一取 0 hp 负载下的数据。

## 方法

```
原始信号 → 重叠切片(1024点, 步长512) → StandardScaler → 1D-CNN → 10分类
```

网络结构：三级卷积块（大核 64 抓冲击脉冲 → 中核 16 细化局部 → 小核 3 提精细），末端自适应池化到固定长度，接两层全连接分类头。卷积核尺寸递减的设计对应包络解调里"先找共振峰、再看细节"的思路。

关键实现细节见 `app.py` 顶部注释：CUDA 先于 scipy 初始化，避免 GPU 内存布局被 CPU 侧分配干扰。

## 目录

```
18_cwru_bearing/
├── app.py              # 主程序：数据处理 + 模型 + 训练
├── CWRU/               # 数据集目录（.mat 文件被 gitignore，不入库）
├── requirements.txt
├── .gitignore
└── README.md
```

## 数据准备

原始数据体积约 31 MB，不进 git 仓库。首次拿到代码后需自行补齐：

1. 从 CWRU 官方下载：https://engineering.case.edu/bearingdatacenter
2. 取 0 hp 负载下 12 kHz 驱动端（DE）数据
3. 按下表命名后放入 `CWRU/`

```
CWRU/
├── Normal_0.mat     # 正常基线
├── IR007_0.mat      # 内圈 0.007
├── IR014_0.mat
├── IR021_0.mat
├── OR007_0.mat      # 外圈 0.007
├── OR014_0.mat
├── OR021_0.mat
├── B007_0.mat       # 滚动体 0.007
├── B014_0.mat
└── B021_0.mat
```

文件名映射写在 `app.py` 的 `FILE_MAP` 里，要加新工况改那里即可。

## 运行

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
python app.py
```

有 GPU 会自动用，没有就退回 CPU（50 epoch 在 CPU 上会比较久）。

## 可调参数

`app.py` 顶部集中定义：

| 参数 | 默认 | 含义 |
|---|---|---|
| `SAMPLE_LEN` | 1024 | 每段信号长度，约 0.085 s，覆盖 2.5 个转周期 |
| `OVERLAP` | 512 | 切片重叠量，兼作数据增强 |
| `CLASS_NUM` | 10 | 分类数 |
| `EPOCHS` | 50 | 训练轮数 |

## 下一步可以做的

- 拆成 `src/data.py` / `src/model.py` / `src/train.py`，`app.py` 只留入口
- 加混淆矩阵和 t-SNE 可视化，看清哪两类容易混
- 换更强的基线对比：SVM + 手工特征（峭度、包络谱峰值）
- 加早停，别硬跑满 50 轮

## 更新记录

详见 `git log`。
