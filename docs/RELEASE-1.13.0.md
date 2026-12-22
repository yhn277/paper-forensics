# v1.13.0　泳道复核说明

本路线处理已存在的图像和数值记录。需要 NumPy、OpenCV、Pillow。使用 PDF 时还需要 PyMuPDF，定量表需要 openpyxl。先按原流程运行 plan_routes.py。所有输入位于独立运行目录内，以下命令从项目根目录执行。

```sh
python scripts/blot_scan.py --run-dir run --manifest run/blot-map.json
python scripts/attach_evidence.py --run-dir run --ledger run/ledger.json --out run/enriched.json
python scripts/render_report.py --ledger run/enriched.json --out-dir run/report
```

### 映射

由代理查看原图和图注后填写。左上原点，矩形按左、上、右、下，单位像素，右下不包含。所有框须保留原始采样尺度，不做局部增强。泳道按原始顺序，禁止重叠。页码从 1 开始，index 从 0 开始，指 PyMuPDF get_image_info(xrefs=True) 的图像位置。指定 index 时直接读取嵌入图像，坐标相对该图，核对页面中的旋转和裁剪。未指定 index 时按 3 倍 PDF 点渲染整页，须检查插值、标签和边框影响。优先用无损、未标注的 8 位图。示例尺寸仅用于说明字段。

```json
{
  "strips": [
    {
      "id": "2b-A", "file": "scans.pdf", "page": 2, "index": 0,
      "lanes": [[0,0,60,64],[60,0,120,64],[120,0,180,64]],
      "published": {"file": "figure.png", "box": [10,20,100,52]}
    },
    {
      "id": "2b-B", "file": "control.png",
      "lanes": [[0,0,60,64],[60,0,120,64],[120,0,180,64]]
    }
  ],
  "cross": [["2b-A","2b-B"]],
  "density": []
}
```

同一条带行内枚举泳道对，跨行需在 cross 明确列出。最多处理 5,000 对。检查中央区域，以灰度和高通残差的模板相关寻找平移位置，包括水平或垂直翻转、180 度以及 0.85、0.925、1、1.075、1.15 倍。要求灰度相关至少 0.965、细节相关至少 0.59、四个子区至少三个细节相关超过 0.25，并要求拉普拉斯相关相对相邻像素错位平均值的降幅不低于 0.12。属于启发式筛查，无法排除共同形状、插值、压缩或复用对照的影响。小于 24 像素、信息不足或尺寸不兼容会跳过，结果里的 skipped 序号从 0 起，命中记录 lanes 从 1 起。

回溯在指定扫描件内搜索发表区域，宽度为扫描件的 25% 至 100%，保持长宽比。相关至少 0.88 且超过其他非重叠区域至少 0.05 才返回 LOCATED。没有唯一定位时检查不同裁剪、拉伸、旋转或缺少原图。位置相容不能证实扫描件未被改动。

### 定量口径

只在有独立依据确认线性、未饱和的灰度记录时设置 linear 为 true。不可将论文 JPEG 直接当成线性曝光，彩色通道、16 位图和非线性显示需另行复核。下例为 density 数组中的一个对象。单位与阈值须在对照结果前确定。至少三条独立的观测，reference 为从 1 开始的参考行。每条观测可添加与 band 同结构的 control 作为分母。直接积分应省略 reference 和 control。

```json
{
  "id":"2b-intensity", "basis":"记录表指定背景扣除后按首条归一化",
  "linear":true, "reference":1, "tolerance":0.05,
  "file":"source_data/measurements.xlsx", "sheet":"Fig2b",
  "observations":[
    {"cell":"B3","band":{"id":"2b-A","signal":[10,20,40,42],"background":[10,2,40,16]}},
    {"cell":"B4","band":{"id":"2b-A","signal":[70,20,100,42],"background":[70,2,100,16]}},
    {"cell":"B5","band":{"id":"2b-A","signal":[130,20,160,42],"background":[130,2,160,16]}}
  ]
}
```

对暗带逐像素累加背景中位数减信号灰度。重叠背景框、过小区域、超过 5% 的黑白端点像素和无正积分均停止复算。比较归一化后数值的绝对差。阈值只用于复查，不能诊断造假。运行目录的 work/blot.json 保存哈希、坐标、逐对信号、定位与缺口，work/blot 保存原像素裁剪。退出码 3 表示覆盖不完整，仍应附上可用结果。报告按来源组合展示最高分及同组泳道编号。不得公开原图、患者信息或受限文件。

### 独立对照

```sh
python scripts/blot_benchmark.py generate work/new-set --seed 49183 --stress
python scripts/blot_benchmark.py lock work/new-set
python scripts/blot_benchmark.py score work/new-set
```

不带 --stress 则生成常规对照。每组 60 个阳性、60 个阴性。选择未使用的随机种子，评分前不得打开 truth.json。lock 独立读取图像清单并锁定预测和适配器哈希。score 校验封存文件和标签哈希。开发者可访问本地标签，此过程不提供第三方保密或认证。开发集、重跑、独立集必须分开。真实样本先检查 references/blot-cases.json 并排除已公开原因的文章。对无阴性真值的文章报告候选和复查量，不估计总体误报率。
