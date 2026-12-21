# 1.10.0 · 就地复查与可用覆盖率

## 报告如何写

执行者先写条目，再写与条目直接对应的核查方法。完整版把操作紧接在证据下方。精简版保留同一组步骤，点击标题回到对应位置。每个条目都需人审，L1 线索、材料缺口与 L2+ 证据分开计数。

```json
{
  "slot": "num.samplesize",
  "title": "图 6H · 核与幼苗的统计单位",
  "reason": "图注同时列出多个核和独立幼苗，尚缺检验输入表。",
  "review": {
    "materials": "逐核记录、幼苗编号、处理分配和检验输出",
    "steps": [
      "按幼苗编号汇总每组的独立植株数。",
      "核对检验自由度和重复观测的处理方式。"
    ],
    "decision": "若只有散点数，保留待核状态，不推断实际检验单位。"
  }
}
```

将上例作为 manual_review 的一项。已有 findings、candidates、data_tables 或 logic_chain.weak_links 对象时，直接在该对象上写 review。旧版字符串 weak_links 继续可读。单独补步骤也可写入 manual_review 的 target_id 和 checklist，目标 ID 必须唯一。没有目标 ID 时保留为所属 slot 下的待核材料。旧账本无步骤时渲染器提供通用提示，执行者应针对当前图号、表名和实验条件改写。未核实前不要把建议写成已完成。

## 调度与复现

保持原有依赖预检、三种模式和 15 项核查。以下命令从仓库根执行，运行目录按论文隔离。先执行原图与数据轨，保存账本与 work/orb_batch.json。可选模块缺失时跳过对应命令并记录原因。所有 R 结果只作为人工复核输入。

```sh
python scripts/r_check.py statcheck run/paper.pdf run/work/statcheck.json
python scripts/attach_evidence.py --ledger run/ledger.json --run-dir run --r-result run/work/statcheck.json --out run/ledger.evidence.json
python adapters/spatial.py run/ledger.evidence.json run/ledger.spatial.json
python scripts/render_report.py --ledger run/ledger.spatial.json --out-dir run
```

没有合格图对时直接渲染 ledger.evidence.json。没有 R 输出时去掉 --r-result。结果参数可重复。为 run.paper.sha256 写入 PDF 摘要以便跨论文校验。直接传 TXT 时，整份文件作为文本块，不声称页级定位。脚本拒绝覆盖已有的 R 和空间输出。每次执行使用新文件名和新运行目录，不能消费失败作业的旧输出。

### 图像

- ORB 执行状态与 coverage.coverage_status 独立。输入覆盖数和特征点合格数都以 requested 为分母。后者不足时 image.geometric 降为 PARTIAL。eligible 只统计通过门禁的强匹配，仍需核对是否得到完整图对。
- 低特征、饱和、相邻、平坦、通道域不适用等拦截记录放在 guard_events。它们不属于发现。若有独立证据，用独立记录保留证据来源。
- OpenCV 适配器要求 numpy、opencv-python，输入为运行目录内部、来自 orb_batch 的图对。保持 500 特征、比值 0.75 和双向互选，依照原方向比对。估计相似变换，RANSAC 容差 3 px，少于 4 个互选点不拟合。每条返回原切块坐标、内点布尔数组、摘要和定位图。REVIEW 只说明可复查，阈值未经学科标定。文字、标尺、相同结构域也会有内点。原切块不会被改写。
- 手动指定候选的 mask_boxes，例如 [[[0,0,80,25]],[]] 排除 A 的左上角特征中心。两侧均以原切块像素给出左、上、右、下，右下不含。掩膜只限制特征中心。另存一轮，对照遮挡前后的坐标，不自动删除候选。
- 用 pdftotext -bbox 生成页面索引，再运行 python scripts/page_map.py run/bbox.html run/reviewed-pages.json run/check.json。examples/cop1-pages.json 仅用于该版 PDF。图页与续页由人核实，程序只检查指定图注起页是否出现标题标记。另存 dpi 和原点，整页坐标等于切块坐标加原点。

### R

Rscript 可通过 --rscript 显式指定。核心包 jsonlite，统计表达式另需 statcheck，混合模型需 nlme。XLSX 另需 readxl 和 --sheet 表名。CSV 可直接读取。按需安装可选包，不自动安装系统依赖。

```sh
python scripts/r_check.py design observations.csv run/work/design.json
python scripts/r_check.py mixed observations.csv run/work/mixed.json
python scripts/r_check.py meta effects.csv run/work/meta.json
```

- statcheck 从 PDF 逐页取文本，核对兼容表达式。NO_EXTRACTABLE_TESTS 与 NO_INPUT 都不能算通过。error=true 才生成待核数据卡，不写 findings。核对原文片段、尾数、校正与舍入。
- design 表包含 experiment_id、unit_id、observation_id、condition、outcome。观测主键为前三列。把细胞所属植株等独立单位映射到 unit_id，不能把每个细胞都赋予不同的植株号。缺字段、缺值或键冲突时中止。先看逐单位均值和按实验分组的均值。
- mixed 仅用于经人工核实、组间独立且每个单位有重复观测的连续结局。条件作固定效应，多批次时加入实验固定效应，单位嵌套于批次并设置随机截距。配对、交叉、不同层级随机化或多个终点需要另定模型。每个实验与条件至少两个单位只是输入检查，不保证功效。若安装 emmeans，附 Tukey 对比。单实验两组时，若安装 effectsize，附按单位均值计算的 Hedges g。
- meta 只接受可比、相互独立的实验效应量表 experiment_id、yi、vi，vi 是采样方差。至少三行且方差为正。metafor 执行 REML 和 Knapp-Hartung。小样本须同时看逐实验结果，不能直接汇总细胞级散点。
- R 退出 3 表示仍需处理，2 表示依赖或执行失败。检查 JSON 中 execution_status、status、warnings 与 versions。未安装的扩展模块单独标记。复算的模型仅作敏感性检查，不替代作者真实分析。

### 数据访问与验证

fetch_source_data.py 会在独立目录留下索引，分开记录 PRIVATE、REDIRECT_PAGE、NO_LINK_FOUND、FETCH_FAILED、DOWNLOADED_UNVERIFIED、PARSE_FAILED 与 PARSED。按需提供的原始材料由执行者依据原文登记。失败与无链接均不表示不存在。勿用 HTTP 200 推断有可分析数据。

运行 python -m unittest discover -s scripts -p "test_*.py"。缺少可选依赖时部分测试会跳过。已知样本用于回归；留出集应按论文隔离，避免同一图版的不同切块同时出现在开发和评估中。逐图类报告已知阳性召回、每百负对误报、可用率和人工复核耗时。没有独立真值时不报准确率。
