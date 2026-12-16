# v1.9.1 使用与回归记录

## 从 v1.9.0 升级

将压缩包解到新目录，保留原有的外部依赖目录。通过 PF_SKILLS_ROOT 指向它，或按 README 安装依赖。旧报告可以阅读。重建证据时使用同一轮工作目录中的 G1.c 清单和 ORB 输出，旧批次还需对应的 kp.json。新版本重新计算旧断点。不要把旧结果混入新论文。

## 标准模式中的调度命令

以下命令从仓库根目录执行，假设 run/work 已存在，run/paper.txt 来自 pdftotext，run/panels 是 panel_split 输出。先完成平坦度检查，将通过检查的面板送入上游 image_dup.py，保存标准输出到 run/work/dhash.txt。将 ORB_SCRIPT 替换成按 references/paths.yaml 定位的 image_dup_orb.py 文件路径。每条命令单独检查退出码。

```text
python scripts/figure_refs.py run/paper.txt --out-dir run/work/refs
python scripts/run_tool.py parse-dhash --stdout run/work/dhash.txt --out run/work/dhash_parsed.json --near-out run/work/near.json
python scripts/run_tool.py filter-adjacent --pairs run/work/near.json --out run/work/g1c-filtered.json --gray-out run/work/gray.json
python scripts/run_tool.py orb-batch --panels run/panels --tool "ORB_SCRIPT" --pairs run/work/gray.json --strong 30 --weak 12 --ratio 0.75 --max-features 500 --state run/work/orb-state.json --resume --out run/work/orb_batch.json
```

- figure_refs.py 的输出目录须为新目录。只改写同图重复编号区间和英文补图前缀，例如 Figures 4C–4E、Figure S4。返回 3 表示存在警告或部分失败，保留两轮输出并人工检查原文。编号归集无法证明子图引用正确。
- parse-dhash 的 near.json 含距离不超过 60 的配对。没有解析到任何配对时返回 2。过滤阶段的 3 表示有图对被拦下，检查 status 和 n_unparsed。坐标无法识别的图对不进入灰区队列。仅当灰区非空才调用 orb-batch。
- ORB 退出 1 表示原始强匹配，2 或 3 表示异常或覆盖不完整。不能只检查退出码。coverage.usable 是两端都满足 50 ≤ kp < max_features 的已比较图对数量。eligible_flagged 仅供人工复核。特征点合格无法排除字形、比例尺和示意图带来的相似性。检查图像内容后再编写账本。
- 先调用 attach_evidence.py，再调用 render_report.py。已有 pair 由执行者核实来源。默认不再调用 enrich_report.py。若旧报告同时含原生证据区和旧注入块，兼容脚本会移除带标记的重复块。更改账本需要重新渲染。

## COP1 复测

使用原版实测保存的 443 个裁块和 dHash 原始输出复跑相关步骤。440 块通过平坦度检查，96,580 对中 516 对进入 G1.c，162 对被拦截。余下 354 对全部执行双向 ORB，其中 11 对两端特征点合格。原始强匹配也是 11 对，两个集合仅有 6 对重合。清空原账本的 pair 后自动回填 6 组，双方文件、匹配数与关键点数均与人工核对记录一致。渲染通过 lint，兼容脚本连续执行两次后 HTML 哈希未变。

图号脚本原文返回 5 条区间警告，规范化后识别 7 个主图和 7 个补图编号，仍保留 PARTIAL 状态。v1.9.0 的恒定窗口修复和按图分组逻辑继续保留。此次测试没有重新获取统计源数据或完成联网引文核验。

运行 python scripts/test_regression.py 进行本地回归。测试使用合成数据与仓库示例，不需要 COP1 论文。
