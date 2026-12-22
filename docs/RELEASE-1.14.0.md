# 1.14.0 原始数据获取与补交

先用 plan_routes.py 规划路线。联网时如缺 R，规划器按既有流程下载 R 安装包并说明下一步。单独运行获取脚本只使用已有 Rscript 和 jsonlite。Python 需 beautifulsoup4、openpyxl，PDF 输入另需 PyMuPDF。离线任务跳过联网入口，对已有本地材料运行 source_data_scan.py，或使用下方离线补交命令。

## 获取与分析

```sh
python scripts/plan_routes.py --mode full --out audit/plan.json
python scripts/acquire_data.py --doi 10.1038/s41586-023-06900-0 --run-dir audit
python scripts/attach_evidence.py --run-dir audit --ledger basic.json --out audit/ledger.json
python scripts/render_report.py --ledger audit/ledger.json --out-dir audit/html
```

已有工作目录须换新目录，防止混入其他论文。basic.json 是本轮独立建立的报告台账。可改用 --url 或 --pdf，补充 --statement 声明文本文件、可重复的 --record 数据 DOI、仓库链接或登录号、--raw-url 公开表格直链。--no-search 仅关闭 DataCite 检索，仍会联网。默认查询前 25 条关联结果，仅接受关系类型符合且精确匹配论文 DOI 的数据集。人工核对标题、版本和样本来源，尤其注意论文引用的历史公共队列。

| 来源 | 适配范围 |
| --- | --- |
| 期刊、数据声明、表格直链 | 公开 HTTPS 表格和附件，扫描版 PDF、动态页面可能需要补充声明 |
| Zenodo、Figshare、Dryad、Mendeley Data | 记录清单、公开文件、服务端提供且支持的校验值 |
| GitHub、OSF | GitHub Contents、OSF 节点的 osfstorage，有限递归，不执行仓库脚本 |
| GEO、PRIDE | GSE 补充文件和矩阵清单、PXD 文件清单，下载可处理的表格，GEO series matrix 不自动解释 |
| SRA/ENA | 仅通过 ENA 列出运行编号与大小，最多 100 条，不分析序列 |
| EGA、dbGaP | 标出需核查访问权限的编号，不尝试登录或下载受控数据 |

默认最多 12 条仓库记录、40 个候选下载、单文件 32 MiB、总文件预算 128 MiB。参数为 --records、--limit、--file-mb、--total-mb。元数据、重试和网络开销另计。识别 XLSX、UTF-8 CSV/TSV、表格 ZIP、CSV.GZ/TSV.GZ 和 GEO 制表符 TXT。ZIP 仅解析其中支持的表格，包内其他内容未覆盖。解压、工作表、列对与信号均有限额。报告区分已接收但校验或解包未通过的文件与可用文件。跨数据集不自动比较。使用测量列筛查、重复模式与 R 尾数诊断，命中仅供复查。对统计结果另按 rebuild.py 流程核验。

## 完整性与受阻处理

可用 --expect expected.json 提交独立的文件需求清单。每项按数据集和原始文件名精确匹配。例子如下。

```json
[{"label":"花粉记录","dataset":"Zenodo:10080973","name":"Raw pollen data.xlsx"}]
```

文件有测量列不代表图、样本或分析步骤全部覆盖。须结合独立面板清单判定。source_data/source_data_index.json 记录来源与文件，work/acquisition.json 汇总结果，work/source_scan.json 保存坐标和比较覆盖，work/precision.json 保存成功的尾数诊断。退出码 0 表示本轮已识别范围的处理完成，3 表示存在缺口，仍须生成报告，2 表示参数或执行错误。未取得测量值时明确说明数字轨不可用并请求全部相关表格。

遇到无法联机访问、限流、登录要求或失效链接，说明具体记录和受影响的图表，未知原因如实写明。示例为「自动访问 GitHub 返回 HTTP 403，无法核验该队列的分组。下一轮可补交获准分享的去标识化分组表、图号对应关系或公开链接。」不索取账号、口令、令牌或可识别个人信息。

```sh
python scripts/acquire_data.py --previous audit --supplement "Zenodo:10080973=Raw pollen data.xlsx" --run-dir followup
```

补交时使用原记录的 dataset 标签，保留原文件名便于匹配已有校验值和需求项。多个文件重复传入 --supplement。离线复制并校验首轮有效文件，去重后重新扫描。新目录保留历史失败信息，按 PARTIAL 等待核实补交件来源与版本。未核实的补交件可单列为 User。重新生成台账与报告，按疑点说明补齐范围。新公开链接用 --raw-url 在独立目录联网复核。

## 验证边界

在三篇旧 Nature 样本上复查 40 份工作簿。另从巨猿灭绝论文 DOI 识别两个 Zenodo 记录并实测文件校验、表格扫描和 R。Dryad、Mendeley Data、GEO、PRIDE、ENA 已实测返回清单。Figshare、GitHub、OSF 的本次探测分别遇到 403、限流或空列表及服务错误，适配器另有模拟响应测试。各站点可用性和具体文件权限需逐次确认。
