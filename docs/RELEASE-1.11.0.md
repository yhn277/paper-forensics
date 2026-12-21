# 1.11.0 数字轨运行说明

使用单独的新目录保存每篇论文。先运行环境检查。若没有 R，联网模式会从 CRAN 下载 R，下载完成后告知安装位置和安装状态。使用者要求离线时添加 --offline 并略过联网步骤。

```sh
python scripts/plan_routes.py --mode full --out run/plan.json
python scripts/fetch_source_data.py --doi "$DOI" --run-dir run
python scripts/source_data_scan.py --run-dir run --out run/work/source_scan.json --precision-csv run/work/precision.csv
Rscript adapters/precision.R run/work/precision.csv run/work/precision.json
```

期刊页也可以使用 --url。先检查数据可用性声明，发现公开原始表格直链时，在同一条下载命令追加一个或多个 --raw-url URL。下载器识别静态页面中的表格链接，最多尝试 40 个，优先处理指定直链。支持公开 HTTPS、XLSX、UTF-8 CSV/TSV 和含这些表的 ZIP。下载、解压各限 128 MiB。不会递归抓取仓库或解释专用测序格式。保留 source_data_index.json 里的来源、最终地址、SHA-256 和失败原因。签名链接及原始数据仅供本地处理。手工提供的表放入 source_data/。请勿在相同目录混放多篇论文。

扫描器可追加 --magnitude-log run/work/magnitude.log，输入为 IA.magnitude_consistency 的标准输出。magnitude 数组保留原始上下文，实体缺失或表头单位不吻合时记录 guards。review=true 仍需核对同一变量、分母和换算关系。比较前先确认输入工具版本及日志格式。沿用 IA.decimal_match 的独立筛查，避免将两条尾数路线叠加成证据。

## 如何读结果

- inventory 保存列位置、表头、分类、非空数值坐标与精度分布。分层表头按邻近文字推测，跨空行或纵向堆叠的表应核对边界。只读取 Excel 数值及公式缓存。日期、布尔、文本数字及无缓存公式不在 Excel 数值分母中。workbook_formulas 是工作簿总数，不能在工作表间相加。
- 区分列中样本编号、时间轴、低多样性、二元编码、规则网格和短列。测量列至少四个不同值。两侧均有唯一 ID 时仅比较共同 ID，否则只比较等长非空序列。不同队列的 ID 可能重名。精确相同、同列高精度值至少三次、重排、局部相同（至少六对且达到 85%）、固定差或比例均只进入候选。成对遍历最多考虑 20 万对，达到候选上限时停止后续比较，未穷尽时标明 PARTIAL。使用 work/source_scan.json 全量复查，报告显示前五项，每项最多三十行。
- 精度分析使用 14 位有效数字去除常见浮点存储噪声，原始匹配值不变。R 通过 jsonlite 输出按 audit_id 和小数位数（2 至 8 位）分层的描述性尾数计数。按不同值计，同一尾数至少八次，且达到 90 种非零末位组合平均频次的三倍才记录。量化、均值和舍入都能产生峰值。该阈值未经总体校准，不能推断显著性。precision.csv 含观测值，禁止随代码公开。
- 脚本退出 3 时查看状态文件。下载成功或表扫描 OK 只说明对应步骤完成。根据图号、原始记录、样本键和分析输出另行填写 numeric_track 和 slot_status。运行 attach_evidence.py 再用 render_report.py 生成两版报告。材料不足时，在疑点旁说明缺什么、如何核查，并要求提供全部相关表格。对伦理或终点类问题，另核对批准文件、逐个体记录、测量时间和停止记录。
- 盲测按相同输入与规则评估。公开说明未提及的线索保留未定，未获得可靠阴性分母时不估算论文误报率。用 python -m unittest discover -s scripts -p "test_*.py" 运行测试。
