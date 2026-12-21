# v1.10.1 · R 环境与缺失数据处理

## 使用时会发生什么

每次运行 plan_routes.py 时先查找 Rscript。若系统中找不到 R，Skill 会自动从 CRAN 下载 R，保存在计划文件同级的 r-downloads 目录。Windows 下载 64 位安装程序，macOS 按芯片下载 pkg，Linux 下载 R 源码包。下载不会启动安装程序、修改 PATH 或上传论文。plan.json 的 r_runtime 记录状态、文件路径、来源和 SHA-256。需要离线运行时，在 plan_routes.py 后加 --offline。

下载后请核实安装包来源、系统兼容性及签名，安装完成后重跑计划。网络或权限不足时，记录下载失败，继续能独立完成的核查。check_env.py 仅检测环境，不会联网安装。也可单独运行 python scripts/download_r.py --out-dir run/r-downloads。

在 R 控制台可按需补齐用户库中的缺失包。

```r
pkgs <- c("jsonlite", "statcheck", "nlme", "readxl", "emmeans", "effectsize", "metafor")
missing <- pkgs[!vapply(pkgs, requireNamespace, logical(1), quietly = TRUE)]
if (length(missing)) install.packages(missing, repos = "https://cloud.r-project.org")
```

## 缺少原始数据表时

数字轨未运行、缺失或只完成部分核查时，完整版、精简版与命令行都会明确说明范围。报告顶部可直接跳转到数据疑点处。最终回复也要请求用户补充以下材料。

> 请提供本篇论文所有相关数据表格，包括正文与补充材料每张图表的源数据、逐样本记录、分组与批次对应表、独立重复编号、处理后的汇总表及统计检验输出。请保留全部工作表、列名、单位、公式和缺失值标记，并注明对应图号和面板。优先提交 XLSX 或 CSV，也可提供可访问的下载链接。涉及个人信息时请先去标识化。

若拿不到表格，记录 numeric_track.status 为 UNAVAILABLE，reason 写明具体原因和已尝试的数据来源。只有部分表时用 PARTIAL 并列出缺少的表。PDF 的 statcheck 或图注核对不能替代源表核验。纯图片单点检查未计划数字轨时不索要无关材料。补充后在新的运行目录重做受影响的路线，更新账本与报告。

## 测试

在 Windows、R 4.6.2 上运行 python -m unittest discover -s scripts -p "test_*.py" -v。读取含中文表名的合成 XLSX，检查条件均值差、Tukey 校正、Hedges g 和 REML。包缺失时测试可能跳过，验收时需检查 skipped。以下均为合成数据，不能当作论文的数值结果。

|模块|输入与独立对照|实测|
|---|---|---|
|readxl 1.6.0|每组 5 个单位，每单位 2 次观测，指定非首个工作表|两组 10 单位 / 20 行，三组 15 单位 / 30 行|
|emmeans 2.0.5|三组单位均值 3、5、7|A−B、A−C、B−C 分别为 −2、−4、−2，A−C 的 Tukey p 约 0.004634|
|effectsize 1.0.3|两组单位均值差 −2，合并方差 2.5，8 个自由度的小样本校正|Hedges g = −1.141839|
|metafor 5.2.1|三个效应 1、2、3，采样方差均为 0.25|REML 估计 2，τ² = 0.75，Knapp–Hartung 95% 区间约 [−0.4841, 4.4841]|

四个模块实测输出无警告。R JSON 中 execution_status=OK 表示进程成功，status=PARTIAL 表示当前工具结果仍需人工复查。模拟 R 缺失时实测下载 Windows 安装包并在本机单独核对数字签名。macOS、Linux 仅测试下载地址选择，未在相应平台安装。
