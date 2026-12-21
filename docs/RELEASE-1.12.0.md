# 图表反向核验与统计重建

## 使用顺序

先按上一版数字轨说明准备 run/source_data/ 和 run/work/source_scan.json。复核表格使用 openpyxl，R 需要 jsonlite，PDF 需要 PyMuPDF。配对连线另需 SciPy，栅格柱图需要 NumPy。只读取本地 XLSX 的数值和公式缓存。CSV、TSV、ZIP 可通过表格扫描，做复算前须保留原件并转成有坐标的工作簿副本。

```sh
python scripts/rebuild.py --run-dir run
python scripts/rebuild.py --run-dir run --manifest run/map.json --pdf paper.pdf
python scripts/attach_evidence.py --run-dir run --ledger run/ledger.json --out run/enriched.json
python scripts/render_report.py --ledger run/enriched.json --out-dir run/report
```

第一步按工作表列出候选范围到 work/panel-draft.json，返回 3 表示仅有草稿。代理核对原图后另存 map.json。不得原样提交带 missing 的草稿。expected 从论文独立建立，给每个比较单独的名字。required 按需列出必须提供的原始文件，可含 sheet。下例中 2b 缺少映射，将自动列为待补充。

```json
{
  "expected": ["2a", "2b"],
  "panels": [{
    "panel": "2a", "file": "values.xlsx", "sheet": "Fig2a",
    "basis": "图注明示五对独立生物样本，双侧配对 t 检验",
    "ranges": ["B3:B7", "D3:D7"], "n": [5,5],
    "required": [{"role": "逐样本测量记录", "file": "values.xlsx", "sheet": "Fig2a"}],
    "pair_basis": "两列样本 ID 同序", "keys": ["A3:A7","C3:C7"],
    "method": "paired", "p": "<0.05",
    "reported": [{"group": 0, "metric": "sem", "value": "1.20"}],
    "plot": {"page": 3, "shape": "points", "ticks": [[210,0],[110,100]],
             "bands": [[70,80],[120,130]], "connections": true, "tol_pt": 0.4}
  }]
}
```

## 复核协议

- ranges 为单行或单列的连续 A1 区间。每个区间代表一组独立观测。不得把技术重复当生物重复，不能跳过缺失值后直接配对。keys 为同序唯一键列。没有键时须提供 pair_basis，输出仅按行试算，标记 PARTIAL。时间点为行、重复为列时，可用 summary 和 replicate_axis=true 检查某一重复是否在至少三个时间点均等于其他重复的均值，容差为百万分之一乘以数值绝对值与 1 中的较大者。恒等关系须核查汇总列和舍入。
- 页码从 1 开始，坐标以 PDF 左上为原点，单位为点。ticks 为线性纵轴下、上刻度的 [y,数值]，bands 为从左至右的组内横坐标区间。先统一单位，原表比例对应图示百分数时把轴数值除以 100。禁止从源表均值推算轴或移动窗口来消除差异。
- points 提取填充圆点，按组排序比较。connections 用最小代价的一对一匹配核对线段两端，避免只核对边际分布。可加 caps 为横向端帽线宽度范围，如 [4.1,4.8]，error 选 sem 或 sd。只在每组恰好识别两个端帽时核验。bars 为从下刻度起始的矢量均值柱。raster_bars 用 72 dpi 渲染，按两侧连续填充识别零基线的实心均值柱，窗口取柱体内部接近全宽。低分辨率、散点盖住柱顶、浅色、纹理或误差线干扰须查原图。tol_pt 取正值且最大为 2。标尺、遮挡或图元数有疑问时保留缺口。曲线拟合、对数轴和任意位图散点未支持。
- method 可选 summary、student（等方差）、welch、paired、rank、signed、pearson、anova。alternative 默认 two.sided，方向以第一组相对第二组为准。rank 和 signed 必须明确 exact 与 correct 布尔值。警告或退化输入转为缺口。单因素普通方差分析支持用组内合并残差方差做 Bonferroni 对比，提供 family 为校正族大小和 contrasts 如 [{"groups":[1,2],"p":"=0.012"}]，此处组号从 1 开始。其他校正不得直接用原始 P 比较，设置 adjusted=true。复杂设计单独核对，不自动试多个模型择优。
- p 用字符串保留末位，支持 =、<、>、<=、>= 和科学计数法。等号允许末位半单位舍入误差。reported 的 group 从 0 起算，支持 mean、median、sd、sem 和 n，value 用字符串保留尾零。逐项核对统计结果与图上括号、表格文本的对应关系。统计复现只能说明当前表与报告相容。
- work/rebuild.json 记录 PDF、映射及输入文件的 SHA-256、图元坐标、比较误差、R 版本和结果。OK 指指定比较执行完成，不能代表整篇通过。返回 3 表示无输入或不完整。两版 HTML 在相应项目旁显示复查动作。禁止将匿名样本键、未公开原始数据或受限附件写入公开仓库。
