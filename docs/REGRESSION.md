# 回归结果与能力边界（paper-forensics v1.2 · 含 COP1 阴性对照）

> 运行日期：2026-12-05 · 本机：Windows / Python 3.13.14 / poppler 25.02.0 / cv2 5.1.0
> 所有报告在 `samples/` 下，可直接双击打开（单文件、无外链、离线可看）。

## 一、三篇样例

| 样例 | 模式 | 实际调用的 slot / 脚本 | 结果 | 降级到人工 | lint |
|---|---|---|---|---|---|
| **1 · quick**<br>`/tmp/orbtest`（orig/rot90/flipH） | quick | `image.geometric` ×2（`image_dup.py` 全比 → `image_dup_orb.py` 确认） | 3 图 3 对：dHash 107/135/120（全 >60，哈希法全漏）；ORB 381 matches，`orient` 正确分出 mirror / same；kp 各 381 → **2 条 finding，不带存疑标签** | 无 | **PASS** |
| **2 · full**<br>Nature 2024 `10.1038/s41586-024-07418-9` | full | `image.duplicate`（19 图 / 171 对）、`image.geometric`、`image.local_region`、`num.decimal_signature`/`num.unit_scale`（人造 XLSX 验链路）、`figure.citation`（引用归集） | 筛图元 1066→20，实抽 19；dHash 唯一命中是**两张纯白占位图**（std=0）→ 判 `FLAT-IMAGE`，**0 finding**；3 条 candidate；2 项人工复查 | kp=0（ORB 无判别力）、panel_split 只切 1 块、图号存在性 | **PASS** |
| **3 · 必须失败**<br>低纹理 gray vs gray2 | quick | `image.geometric`（`image_dup_orb.py` + dHash） | kp=0、0 matches、EXIT=0；两文件 md5 相同、dHash=0。按 G1 判 `NO-DISCRIMINATIVE-POWER`，**findings 为空**，2 条 candidate + 1 项人工复查 | 全部转人工 | **PASS** |

### 样例 2 的关键实测数字

| 项 | 结果 |
|---|---|
| `pdftotext -layout` | 216,237 B / 0.5 s |
| `pdfimages -list` | **1066 个图元**，宽度 ≥500 的 **20** 个（复现 #A-2） |
| 按页抽图 | 1065 个 PNG，过滤后 19 个可用 |
| dHash 分布 | 强候选(<16) **1** 对 / 灰区(16–60) **0** 对 / >60 **170** 对 |
| 最小距离 | `p5-000` vs `p5-004` = **0**（aHash 也是 0） |
| **平坦度** | 两图 **std=0.00、灰阶=1、3.5 KB** → 纯白占位图元；19 个图元里只有这 2 个 std<3 |
| 该对 ORB | kp=0 / kp=0，0 matches，EXIT=0 → 无判别力 |
| `panel_split`（6/50） | 只切出 **1** 个面板，未检出白缝 |
| `decimal_match`（人造） | `sig='34' obs=10 ratio=100.0x *** FLAG ***` + B2–B11 全部单元格地址，EXIT=1 |
| `magnitude_consistency` | 29 个 XLSX 数值 vs 694 条文本数值 → 0 flag（人造数据，预期无命中） |

### 一次真实的假阳性（本次回归最重要的产出）

第一版 `R-IMG-01` 判定"第 5 页两图元 dHash=0 → 疑似同一图像重复嵌入"，写成 finding。
复核时把图打开才发现：**两张都是纯白占位图**（1362×644，3.5 KB，std=0，只有 1 个灰阶）。

- **为什么错**：dHash 是 64 位梯度符号，**平坦图的梯度全是 0**，任何两张空白图的距离都是 0。
- **教训**：kp 守卫管的是 ORB，管不了 dHash；dHash 也需要一道"平坦度"守卫。
- **修法**：G1 扩成"判别力守卫"——`kp ≥ 50`（管 ORB）+ `std ≥ 3 且灰阶 ≥ 5`（管 dHash）。
- **结果**：该 finding 已撤回，降为 candidate（`FLAT-IMAGE / NO-DISCRIMINATIVE-POWER`）。样例 2 最终是 **0 finding**。

## 二、负向测试（四条都过）

| 测试 | 做法 | 期望 | 实测 |
|---|---|---|---|
| 缺 cv2 | `PYTHONPATH` 放一个 `cv2.py` 抛 ImportError | `MISSING` + `blocking: true` + 退出码 2 | ✅ 判定 FAIL，EXIT=2 |
| 缺 poppler | PATH 去掉 `E:/miniconda3/Library/bin` | `MISSING` + `blocking: true` + 退出码 2 | ✅ 判定 FAIL，EXIT=2 |
| 自动安装护栏 | `install_deps.py`（不带 `--yes`） | 只打印计划、不安装、退出码 0 | ✅ 末行"未执行任何安装" |
| lint 拦截 | 故意违规 ledger（L1 进 findings、无 quant、`确认`无依据、R1 命中） | FAIL + 不写 HTML + 退出码 2 | ✅ 6 项 FAIL，`无 HTML 文件`，EXIT=2 |

## 二·补 · 环境基线、参数漂移、新增守卫

| 项 | 结论 |
|---|---|
| Python | 目录名是 `versions/3.13.12`，`python -V` 实际 **3.13.14**。看目录名判版本会错，只能读 `sys.version_info`。|
| 六层自检 | **5/5 root、7/7 脚本、17/17 路径在位**，判定 PASS。仅两项非阻塞：裸 pip 指向 conda（DEGRADED）、R/statcheck 未装（OPTIONAL_MISSING）。|
| `panel_split` 漂移 | 默认 18/80 → p17 **43** 面板、p19 **53**、p21 **50**；显式 6/50 → **85 / 106 / 83**。默认值会漏掉近一半子面板。|
| `channel_check` 漂移 | 脚本 `--pure-thresh` 默认 **0.30**，文档校准值 **0.20**；不显式传就不是那套校准。|
| G1.b 平坦度守卫 | 新增：`std < 3` 或 `灰阶 < 5` → dHash/aHash 结果作废，标 `FLAT-IMAGE`。阈值 3/5 是保守取值，不是标定结果。|
| 处置 | 不 fork 上游脚本；`routing.yaml:param_drift` 记录漂移，每条 route 参数显式写死，禁止依赖默认值。|
| 图号归集 | `-layout`：主图 10 + ED 12 = **22 行**（不是 24）；`-raw`：少 5 个图号且 exit 1。已知一处双栏粘连（`Fig. 9i` → ED Fig.9），已写进报告表注。|

## 三、已知不支持的场景

1. **WB 条带级复用**：仅 L1，整膜 L2 不可外推；无 template matching。
2. **背景拼接 / 局部 PS / 接缝**：0 覆盖，无 ELA、无噪声残差。
3. **流式图异常**（坐标轴、门控、双峰截断）：0 覆盖。
4. **非等比拉伸**：ORB 只对相似变换稳健，拉伸不在保证范围。
5. **图片语义**：不能判断"这张图是否应该出现在这里"。
6. **引用是否支持结论**：只查存在性（DOI/PubMed），不查论证关系。
7. **图号/面板存在性**：`check_figure_refs.py` 只做引用归集，不读图注；存在性靠人工对差。
8. **未发表稿的云端数字取证**：MinerU / RIA 禁用，只能本地工具。
9. **图表数值提取**：无 OCR 链路，散点/柱状图里的数取不出来。
10. **跨论文比对**：需人工提供另一篇 PDF，无自动跨库检索。
11. **表格语义**：只对齐数值，不理解表头含义与单位上下文。
12. **跨语种实体匹配**：需手工提供 `bilingual_cn_geography.json` 之类的映射。

## 四、会给出假安全感的场景（比能力清单更重要）

1. **kp=0 的 ORB 静默通过**：0 matches + EXIT=0 看起来像"扫过没问题"（#A-1，样例 3 复现）。
2. **dHash >60 被当成"独立"**：同一张图旋转 90° 就是 107（样例 1 实测）。
3. **空白/纯色图 dHash=0 被当成"强复用"**：本次真实踩到（样例 2 的假阳性）。平坦图没有梯度，0 距离不含信息。
4. **整膜 L2 外推到条带**：整膜抓到了，条带可能仍然是从别的膜剪来的。
5. **`panel_split` 只切出 1 块**：看起来"没有局部复用"，其实是图里没有白缝可切（样例 2 的 p5）。
6. **宽度 ≥500 过滤**：会丢掉小尺寸复用块；1066 个图元里 92% 被丢掉，其中可能有真证据。
7. **灰区 0 对就跳过 ORB**：本次灰区恰好 0 对；若因此认定"无需 ORB"，遇到 16–60 的图对就会漏。
8. **`EXIT=0` / 管道后的 `$?`**：`image_dup.py` 恒返回 0；加 `| tee` 后连 ORB 的 1 也看不到。
9. **没有源数据 XLSX 时数字轨"无异常"**：其实是没跑，不是没发现。
10. **只跑图号归集就报"图号无异常"**：脚本只告诉你"引用了哪些图号"，不告诉你"这些图是否存在"。
11. **低纹理图 dHash 落 30–60 + ORB kp=0**：两套工具同时失效，且 ORB 是沉默的。
12. **引用存在性通过**：被读成"引用支持结论"。
13. **一条 finding 都没有**：被读成"论文清白"。报告必须逐节写"查了什么、没查什么"，否则"无"等于误导。
14. **把 `-layout` 文本的图号归集当完整清单**：双栏排版会把左右栏粘成一行（实测主图 `Fig. 9i` 被算进 `Extended Data Fig. 9`）；`-raw` 更差（少 5 个图号、exit 1）。表只能当线索。

## 五、报告新增的两个机制（本轮按你的要求改）

| 机制 | 规则 | 落在哪 |
|---|---|---|
| **人工复查区** | 工具没能力的项目（条带级 / 拼接 / 流式 / 图号存在性）不写结论，把**原图、原数据表、3–5 步自查清单**摆进报告。禁止写"未见异常"。 | `ledger.manual_review[]`；报告第四节之后、候选清单之前 |
| **存疑标签** | `kp<150`、`kp_status=NO-DISCRIMINATIVE-POWER`、`human_judgement_required` 的条目，标题旁固定挂 **（存疑，需人工判断）**；TOC 子项也标"存疑"。宁可错杀，不许漏标。 | `render_report.py:needs_flag()`；lint 第 4 条强制 |

设计意图一句话：**能分析的分析；分析不了的，把材料原样摊开，判断权交读者。** 我们只对"我们给出的数"负责，不对"我们没能力看的东西"背书。

---

## 六、v1.1 阴性对照：COP1 / Cell（2026-12-08，full 模式）

**论文**：Zeng et al., *COP1 is a temperature-responsive switch in Arabidopsis*, Cell (2027) in-press, doi:10.1016/j.cell.2026.10.036，40 页校样。
**环境**：`check_env.py` PASS（OK=22 / DEGRADED=1 / OPTIONAL_MISSING=1），Python 3.13.14、poppler 25.02.0、cv2 5.1.0；R + statcheck 未装。
**结果**：full 跑通，约 25 min；`report-full.html` 1.6 MB（7 张原图内嵌）、`report-lite.html` 11 KB、lint 10 条全 PASS、**0 条 L2 结论**、4 条人工复查全挂「存疑，需人工判断」。报告结论本身合规，问题出在门禁没拦住、覆盖度没人核。

### 6.1 覆盖度（这次实测最该看的一列）

| 项 | 数值 |
|---|---|
| 14 个 slot | 6 完全执行 + 1 半执行（`image.local_region` 只切面板、未圈 ROI）+ 7 未执行 |
| 未执行原因 | 无源数据 XLSX（4）、R/statcheck 未装（1）、`primary: null` 无算法（2：条带级 / 拼接） |
| 人工复查 | 4 条（相邻切片、WB 条带、背景拼接、局部 ROI），7 张原图内嵌 |
| 定量底数 | 全文 202,774 B / 2,524 行；内嵌位图 240 个（≥500 px 127 个）；7 主图 → 182 子面板；dHash 16,471 对；整图 ORB 20 对；DOI 48 个解析 43 个 |

**两处原始 stdout 与结论卡不一致**（复核以 stdout 为准）：
- `dhash_all.txt` 实际 **16,471 对**（182 选 2），其中 `dHash<16` **5 对**（3/5/9/14/15，全是 Fig 3 内重复小图元）、`16–60` 164 对；结论卡记成 16,452 对 / `<16 = 0`。
- `orb_figures.txt` 实际 **20 对**（不是 21），9 对 ★★★；结论卡记 21 对。

→ 这正是"降级原因只写在散文里"的代价：v1.1 起用 `slot_status[]` 结构化留痕，数字不再靠人手抄。

### 6.2 四个「假装在干活」的场景（都已被 v1.1 拦住）

| # | 现象 | 实测数字 | v1.1 修法 |
|---|---|---|---|
| 1 | 整图级 ORB 在 7 张无关主图间狂报 ★★★ | 逐图 kp 全 = 500（`max_features` 上限），20 对里 9 对 ★★★（43%） | G1.d `KP-SATURATED`；R-IMG-02 `never` 补"整图级不作证据" |
| 2 | `channel_check` 对非荧光面板贴通道标签 | 182 面板 136 个 `blue+green`；域判定 156 个 `OUT-OF-DOMAIN`（86%） | R-IMG-05 `gates: []` → `[G1, G1d]`，`outputs_to: findings_if_quantified` |
| 3 | `panel_split` 纵切连续图，相邻切片必然高 ORB | Fig 3B 热图列 124 px、幼苗行间隙 9 px；5 对命中 55–78 matches 全是伪影；150 对灰区 ORB 花 202 s 且被 120 s 超时 SIGTERM 打断 | G1.c 前置过滤：169 对（5 强 + 164 灰区）→ 拦下 79 对，队列降到 90 对 |
| 4 | 零结论时 lint 10 条空集真值全 PASS | 8 个 slot 没跑，报告只写四个"无" + 一行横幅 | lint 第 11 条覆盖度守恒 + `slot_status[]` + full/lite 覆盖度摘要 |

### 6.3 另外两处工程问题

- **页→图映射**：`pdftotext` 按 `\f` 切页 off-by-one，Fig4/Fig7 首轮裁成正文段落，返工 6 min；且 `pdfimages` 裸抽拼不回矢量坐标轴/标注（测试 prompt 与 00 规划已写明，skill 文档没同步）。v1.1 把 `pipelines.full` 第 2/3 步改成 `pdftoppm -r 300` 整页渲染 + 按图区裁切，新增 `page_mapping`（用 `pdftotext -bbox` 的 page 属性）。
- **ledger 契约**：实测 `ledger.json` 缺 schema 必填的 `findings` 键，`render_report.py` 只用 `.get()`，照样出 1.6 MB 报告；结论卡"字段拼错即整份不写盘"的判断是反的。v1.1 渲染前先 `validate_schema()`，缺键退出 2；`lint` 从 `required` 移除（它是渲染器回填产物）。

### 6.4 修完后的回归验证（本机实跑）

| 检查 | 结果 |
|---|---|
| `render_report.py --ledger <实测 ledger> --lint-only` | 缺 `findings` → 退出码 2，未写 HTML ✅ |
| `examples/ledger-full.json` / `quick.json` | 11 条 lint 全 PASS；full 渲染出覆盖度区 + lite「本次覆盖」段 ✅ |
| `run_tool.py filter-adjacent`（实测 169 对） | 拦 79 / 留 90；5 对 `<16` 强候选全部拦下 ✅ |
| `run_tool.py guard-kp`（实测整图 ORB） | 7/7 图 kp 饱和 → `NO-DISCRIMINATIVE-POWER`，退出码 3 ✅ |
| `run_tool.py guard-domain`（实测 182 面板） | 荧光 26 / 越域 156 / 未知 0 ✅ |
| `run_tool.py parse-*` | ORB 20 对 / dHash 16,471 对，与原始 stdout 一致 ✅ |

**一句话**：这次实测没有找出论文的疑点，但找出了 skill 的四个洞；v1.1 把它们全部变成硬门禁，而不是靠"下次注意"。阴性对照的价值就在于：**0 条结论时，才最容易把没查的当成查过了。**

---

## 七、v1.2 第二次实测：同篇论文，调用级失败（2026-12-09，full 模式）

同一篇论文、同一 `full` 模式，用 GitHub Release v1.1.0 重跑。**四个洞全部修好**，
但暴露了一类新问题：**外部脚本「没跑成」与「跑了没命中」在 stdout 与退出码上完全同形**。

### 7.1 v1.1 四个洞的复核

| 洞 | 判据 | 实测 |
|---|---|---|
| G1.c | 169 对进 → 拦 79 / 留 90；`<16` 强候选 5/5 全拦 | ✅ 5 对全是轴碎片 / 重复轴标签，看图一致 |
| G1.d | 整图 7/7 `kp=500` → 作废；越域 156/182 只进 candidates | ✅ 12/21 对 ★★★ 全部作废 |
| schema | 删 `findings` → exit 2、0 HTML | ✅ |
| 覆盖度 | 14 条 `slot_status`、非 RUN 全有 reason、双版摘要 | ✅ |

耗时 11.5 min（v1.1 基线 26 min），报告 1.43 MB。

### 7.2 新暴露的调用级失败（v1.2 的由来）

| # | 现象 | 根因 | 影响 |
|---|---|---|---|
| 1 | ORB 在 `_run/任务1-打假-v11/` 下首轮 5 块全「0 对」，exit 0 | `image_dup_orb.py:74` `cv2.imread` 读不了非 ASCII 路径，`:161` 只写 stderr | 与真阴性同形；靠执行者对照复跑（相对路径 82 matches）才发现 |
| 2 | `orb-batch` 跨块对从不比较 | 按图分块、每块单独调脚本 | 有真命中就漏，静默记「无命中」 |
| 3 | 89 对真阴性被误报「未比较」 | 从 stdout 反推「比较过」，而 ORB 只打印 ≥weak 的配对 | 覆盖率统计失真 |
| 4 | 图全没加载时 `guard-kp` 判 OK | `kp={}` → `saturated={}` → `verdict=OK` | 守卫替一次失败调用背书 |
| 5 | 面板命名一变，G1.c 全放行 | `n_unparsed` 只计数不阻断 | 169 对未经任何过滤 |

### 7.3 v1.2 的修法与回归

| 修法 | 回归结果 |
|---|---|
| `parse-orb` 识别 `could not load` → `LOAD_FAILED` + exit 2 | 用实测 run.log 的失败输出 → exit 2 ✅ |
| `guard-kp` 空 `kp` → `NO_INPUT` + exit 2 | 同上 → exit 2 ✅ |
| `filter-adjacent` `unparsed/in > 0.5` → `UNPARSED-DOMINANT` + exit 2 | 构造 3 行非标准命名 → exit 2 ✅ |
| `orb-batch` 非 ASCII 自动暂存 `%TEMP%` | 中文目录直接跑通，块内出 0/1/4/3 对 ✅ |
| `orb-batch` 跨块补漏 + `mark_compared` | 90 对：块内覆盖 33，补漏 57，最终 **90/90、missing 0** ✅ |
| `guard-domain` 阈值 15→25 + 短边 ≥80 + aspect ≤4 + `WEAK` | 182 面板：可用 1 / 弱 4 / 越域 177（原 26 荧光）✅ |
| 覆盖度措辞「完整 / 部分 / 未执行」 | full + lite 均显示「3 完整 / 4 部分 / 7 未执行」✅ |

### 7.4 还没修的（写进口径，不改算法）

- **DOI 403 当不存在**：50 个 DOI 里 14 个被出版社 403（反爬）、10 个 404（括号截断）。
  403 应归 `UNVERIFIED`，404 先做括号平衡再重试。属外部 `ref_exists` 的语义问题，route 层先按"未验证"写。
- **面板级 ORB 判别力低**：47 图里 40 张 `kp<50`，最大 304。这是 `panel_split` 切碎的必然结果，
  不是 bug；报告应自动带「ORB 有效图 7/47」，别让读者以为面板级 ORB 查过了。
- **`figure.citation` exit 1**：`check_figure_refs.py` 解析不了 `S4C–S4E` 范围，标 `PARTIAL` 正确，
  报告不许写「图号齐全」。

**一句话**：v1.1 让「没查的 slot」可见，v1.2 让「没跑成的调用」可见。两者合起来，报告才敢说"这次到底查了什么"。

---

## 八、v1.3 第三次实测：G5 没接线（2026-12-09，full 模式）

同一篇论文、同一 full 模式，用 GitHub Release v1.2.0 重跑。v1.2 的七项改进里五项修好、两项部分，
但执行者用两张坏图做受控实验，证明了最要命的一条：**G5 的 `LOAD_FAILED` 在批量路径上是死代码**。

### 8.1 v1.2 七项复核

| 改进点 | 判定 | 证据 |
|---|---|---|
| G1.c | 修好 | 173 → 94 留 / 79 拦；5/5 强候选全拦 |
| G1.d 饱和 | 修好 | 整图 7/7 `kp=500` 作废 |
| G1.d 适用域 | 部分 | 178 越域被拦，但唯一放行面板是酵母平板照片 |
| schema | 修好 | 删 `findings` → exit 2 |
| 覆盖度 | 修好 | 14 条 = planned；2/5/7 措辞 |
| ASCII 暂存 | 修好 | 51/51 可读；直接调脚本同批全灭 |
| 跨块补漏 | 修好 | 94/94，`missing=0` |
| 失败态 | **部分** | 三个子命令 exit 2；`orb-batch` 坏图实验 exit 0 |

### 8.2 死代码的成因

`image_dup_orb.py:161` 把 `could not load ... (cv2.imread returned None)` 写到 **stderr**，
`run_tool.py:_orb_call()` 只把 `r.stdout` 传给 `parse_orb()`。所以：

- 正常路径（图都能读）：stderr 无内容，行为正确；
- 坏图路径：`n_load_failed` 恒为 0，`status` 恒为 OK，`coverage.missing` 也是 0。

受控实验（两张 `not a png`）：`exit=0 / status=OK / n_load_failed=0 / coverage={1,1,0}`。
这与「两张图比过了、没命中」完全同形——正是 G5 要修的原始病症。

### 8.3 v1.3 的修法与回归

| 修法 | 回归结果 |
|---|---|
| `_orb_call` 合并 stdout+stderr | 两张坏图 → `load_failed=2`、`status=PARTIAL`、**exit 2** ✅ |
| 输出前按 `pair_key` 去重 | 干净跑 6 对、`n_duplicates=0`；resume 叠加不再翻倍 ✅ |
| `guard-domain` 加暗背景判据 | 酵母平板 `dark_ratio=0.0` → OUT-OF-DOMAIN；183 面板 0 可用（论文确无荧光图）✅ |
| `R-IMG-05.outputs_to` 降为 `candidates_only` | 域判定再错，标签也进不了 findings ✅ |
| run_dir 纯 ASCII 硬约束 | SKILL.md 第 0 步 + gates.md 陷阱第 7 条 ✅ |
| lint 表头 / 页脚标注空集真值 | 零结论时明写「1–10 为空集真值」✅ |
| `install_deps.py --with-r` | 只打印 R + statcheck 安装计划，不执行 ✅ |

### 8.4 两个反向发现

- **`--resume` 的 state 可能污染**：v1.2 结论卡里「最接近的一条：ORB matches=56」在 v1.3 干净跑里
  没有复现（本次 6 对输出、0 flag）。差异来自 state 缓存：两次输入的对数相同（94）时，旧 `pairs`
  会被复用。建议 v1.4 给 state 加输入指纹（pairs 文件 sha256），不匹配就清空。
- **`pdftotext -bbox` 也读不了中文路径**：v1.2 实测里它写 `_run/任务1-打假-v12/` 直接
  `I/O Error, exit 2`，靠人工改到 `C:/pf_tmp_bbox` 再复制回来。poppler 与 cv2 是同一个病根，
  所以 v1.3 把「run_dir 必须纯 ASCII」提到启动第 0 步。

**一句话**：v1.1 让「没查的 slot」可见，v1.2 让「没跑成的调用」可见，
v1.3 才让「可见」这件事在**批量路径**上也成立。

---

## 九、v1.4 第四次实测：matches 不对称（2026-12-09，full 模式）

同一篇论文、同一 full 模式，用 GitHub Release v1.3.0 重跑。v1.3 三项全部生效，
但报告里「覆盖率语义」的指控引出了一个更底层的问题。

### 9.1 v1.3 三项复核

| 项 | 判定 | 证据 |
|---|---|---|
| stderr 合并 | 修好 | 坏图实验 `exit 2 / PARTIAL / load_failed=2` |
| 去重 | 修好 | `returned=6 / raw=8 / dup=2`，`flag=0` 为唯一对数 |
| 暗背景 | 修好 | 酵母平板 `dark_ratio=0.0` → OUT；FLUORESCENCE 1→0 |

### 9.2 指控与归因修正

报告说「`coverage.compared=94/94` 是输入成员关系，不是判定结果」。复现后确认差异存在，
但归因不对：不是 `mark_compared` 把输入当判定，而是 **`matches` 本身不对称**。

实测（同一对图）：

```
正向 a(kp=148) b(kp=3)  →  56 matches / mirror / ★★★
反向 b(kp=3)  a(kp=148) →  0（连输出行都没有）
```

`image_dup_orb.py:match_pair` 用 `knnMatch(des_a, des_b)`，**以第一个参数为查询**。
`orb-batch` 按文件名排序传图，`Fig3_p6_panel_036`（kp3）排在 `Fig4_p8_panel_017`（kp148）前，
所以 kp3 成了查询方，56 被压成 0。

### 9.3 v1.4 的修法与回归

| 修法 | 回归结果 |
|---|---|
| `orb-batch` 默认双向（正序+逆序取 max） | 51 图批量：单向 `output_pairs=0 / flagged=0`；双向 `output_pairs=1 / flagged=1`，争议对 (56, mirror) 出现 ✅ |
| `coverage` 拆三字段 | `input_covered=94 / output_pairs=1 / below_threshold=93 / missing=0` ✅ |
| `fetch_deps` 加 `must_files` | dry-run 能显示「部分缺失」；坏 `_deps` 不再被当「已存在」✅ |
| 域判据正负样本 | 荧光风 `dark=0.859/spread=36.0` → FLUORESCENCE；平板风 `dark=0.000/spread=25.9` → OUT ✅ |

### 9.4 三个需要记住的边界

- **`matches` 只能当「不少于」**：双向取 max 解决顺序依赖，但不解决「kp 低的一侧凑噪声」。
  一侧 kp<50 时整个 matches 作废（G1.a），这是 v1.1 就有的守卫，本轮再次证明必要。
- **`fetch_deps` 的 dry-run 不等于拉取**：v1.3 报告把 dry-run 的 exit 0 当成「拉取成功」，
  实际 `_deps` 只有目录没有文件。v1.4 的 dry-run 会标「部分缺失」，但**永远要看 `--yes` 的输出**。
- **`coverage` 三个数各有含义**：`input_covered` 是「进过比较」，`output_pairs` 是「有 ≥weak 输出」，
  `below_threshold` 是「比了但没到阈值」。三者都不是「判定为无复用」。

**一句话**：v1.1 查「有没有 slot」，v1.2 查「调用成没成」，v1.3 查「批量路径接没接」，
v1.4 查「这个数本身是不是稳定的」。

### 9.5 补测：真实荧光图与 state 指纹（v1.4.1）

**真实荧光图正样本**（Wikimedia Commons，CC BY 2.0 / 4.0，4 张）：

| 样本 | dark_ratio | spread | 判定 |
|---|---|---|---|
| DNA of oral cancer cells | 0.322 | 116.4 | FLUORESCENCE ✅ |
| Mitotic LLC-PK1 cells | 0.932 | 28.9 | FLUORESCENCE ✅ |
| Red fluorescence | 0.971 | 36.2 | FLUORESCENCE ✅ |
| SK8-18-2 cells | 0.936 | 16.0 | WEAK（单通道，待人工） |

**0 张被误判为 OUT-OF-DOMAIN**。真实荧光图的 dark_ratio 落在 0.32–0.97，平板是 0.00，
阈值 0.20 正好在两者之间，有余量。局限要说清：样本是 960 px 缩略图，不是原始显微图；
4 张里没有明场叠加或弱荧光背景的边界样本。

**state 指纹**（v1.4.1，`pairs_fingerprint`）：

| 场景 | 行为 |
|---|---|
| 同 pairs + `--resume` | 打印「指纹 `d2fffc8d…` 匹配，已完成 5/5 块」，0 秒复用，结果一致 |
| pairs 增一对（94→95）+ `--resume` | 打印「指纹不匹配（旧 `d2fffc8d` / 新 `6256ce6c`）→ 丢弃缓存」，重跑 95 对 |

v1.3 报告的「matches=56 在批量里消失」由此得到完整解释：不是漏比较，是 state 缓存了旧 pairs。
`n_requested` 相同（都是 94）时旧逻辑会误判为同一批输入，现在用内容指纹兜住。

**工具指纹**（v1.4.2，`tool_fingerprint`）：

| 场景 | 行为 |
|---|---|
| 同 pairs + 同 tool + `--resume` | 打印「指纹匹配（pairs `9c39cd14` / tool `0d66e7ad`）」，1/1 块复用 |
| 改了 `image_dup_orb.py` 再 `--resume` | 打印「旧 tool `0d66e7ad` / 新 `f3f6cf4d` → 丢弃缓存」，重跑 |

只认 pairs 不够：换了脚本版本，旧结果同样不可复用。

**域判据边界样本**（合成，2026-12-09）：

| 样本 | dark_ratio | spread | 判定 | 说明 |
|---|---|---|---|---|
| 明场叠加 | 0.000 | 6.6 | OUT | 正确：明场不是荧光 |
| 弱荧光（45/255） | 1.000 | 8.1 | OUT | 已知代价：信号太弱，工具本就测不出 |
| 中等荧光（110/255） | 0.981 | 21.0 | WEAK | 待人工 |
| 强荧光（220/255） | 0.827 | 43.2 | FLUORESCENCE | 正常放行 |

判定随信号强度单调变化（OUT → WEAK → FLUORESCENCE），没有乱杀。弱荧光被判 OUT 不是误判，
是「这个工具对弱信号无效」的诚实记录——`reason` 会写 `spread 8.1 < 15`，读者能看见边界。

### 9.6 第五次实测挖出的 9 条，v1.4.4 修了 4 条（2026-12-10）

同篇论文、v1.4.3、full 模式，9 条候选、0 条 findings。结论卡列了 9 条「假装在工作」，本版修 4 条。

| 缺陷 | 修法 | 回归 |
|---|---|---|
| 回填覆盖 A/B：`--write` 按 `location.panel` 重建，把手工补的 `side:"b"` 吃掉 | 已有可用 `images` 就跳过，`--force` 才重建 | 9 条全部「保留已有」，7 条成对没退化 |
| `guard-kp` 写 `verdict=OK` 却 `exit 3` | status/verdict 与退出码同向：有 `kp<50` → `DEGRADED / KP-LOW` | 实测 `DEGRADED / KP-LOW / exit 3` |
| `coverage` 日志算不平：8+56≠77 | 日志改打「块内覆盖 N 对（有输出 M）」 | 14+1+6+0 + 12+30+6+4+4 = **77** |
| `--resume` 重跑补漏 14.9 s | 补漏结果也 `save_state()` | **1,121 ms**，无补漏，结果一致 |

**未修（有意保留或属外部脚本）**：

- **低 kp 图仍出 ★★★**：`image_dup_orb.py` 不内建下限，靠 `guard-kp` 拦 + 报告写两侧 kp 兜。
  这是「只调度」的边界：不改外部脚本，就在报告层把不可用说清楚。
- **报告 5 MB**：缩略图直接嵌原分辨率。要降到 1 MB 级得转 JPEG 或降采样，
  会牺牲「嵌入图字节与原件一致」这条证据链，本版选择保证据。
- **DOI 无断点、`check_figure_refs` 无结构化**：外部脚本的接口问题，route 层只能标 `PARTIAL`。
