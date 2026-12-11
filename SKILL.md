---
name: paper-forensics
version: 1.8.2
display_name: "论文打假取证"
display_name_en: "Paper Forensics"
description_zh: "给一篇已发表论文做发表后质疑：按 15 个检测 slot 调度取证脚本，产出带定量证据的单文件 HTML 报告。三种模式：单点质疑 / 全文体检 / 应诉自证。只调度不执行。"
description_en: "Post-publication paper scrutiny: dispatch existing audit scripts across 14 forensic slots, then render a self-contained HTML report with quantitative evidence. Modes are quick, full and defense."
description: "论文打假取证总则。给一篇已发表论文，按 slot 路由调度 integrity-auditor 等 skill 的取证脚本，产出带定量证据的 HTML 质疑材料。三种模式：quick 单点质疑 / full 全文体检 / defense 应诉自证。只调度，不执行；不自己比对图片、不自己算 p 值。"
---

# paper-forensics · 打假取证总则

**只调度，不执行。** 本 skill 不实现任何取证算法：不自己比对图片、不自己算 p 值、不自己下判定。
发现自己在"看两张图像不像"或"心算 p 值"——停，那是 `integrity-auditor` 的活。

## 一、什么时候用

| 用 | 不用 |
|---|---|
| 已发表论文的发表后质疑（PubPeer 式） | 投稿前语言润色、审稿意见（那属审稿轨） |
| 需要"定位 + 量化 + 可复现"的证据 | 只需要"我觉得可疑"的提示（那连 L1 都算不上） |
| 图片复用/变换、数字重复、引用不存在、图号错位 | 文本抄袭、AI 生成痕迹（本卷未收，见 `02-审稿卷`，**已封存不读**） |

## 二、启动顺序（不可跳步）

```
0. **工作目录必须纯 ASCII**：`<run_dir>` 不许含中文、空格或任何非 ASCII 字符。
   Windows 下 poppler（`pdftotext` / `pdftoppm` / `pdfimages`）与 OpenCV（`cv2.imread`）都会在
   非 ASCII 路径上失败：前者 `I/O Error, exit 2`，后者返回 None 且 exit 0。
   `run_tool.py` 只能替 cv2 暂存，**替不了 poppler**。推荐 `_run/task1-forensics-v13/` 这类命名。
1. 依赖没齐先补：python scripts/fetch_deps.py --yes
   （五个取证 skill 不在本仓库里；默认 dry-run，先看计划）
2. python scripts/check_env.py --out <run_dir>/env.json
   → 退出码 2 = 有阻塞项，停。不许"先跑起来再说"。
3. 读 references/routing.yaml（只读它，不要把 references/ 全塞进上下文）
4. 定模式（quick / full / defense），只走 pipelines.<mode> 里的步骤
5. 每条 route 执行前，按 paths.yaml 把 asset id 解析成真路径；stat 不到 → 标 MISSING，不许猜
6. **取图**：一律 `pdftoppm -r 300` 整页渲染 + 按图区裁切，**不许 `pdfimages` 裸抽**（图内坐标轴/标注是矢量文字）；页→图映射用 `pdftotext -bbox` 的 page 属性，**不用 `\f` 切页**（off-by-one，实测返工 6 min；见 `routing.yaml:page_mapping`）
7. 出 ledger.json（**必须显式写 `findings: []`** 与逐 slot 的 `slot_status[]`）→ python scripts/render_report.py --ledger ... --out-dir ...
```

环境缺失时：`python scripts/install_deps.py`（**默认 dry-run**）→ 给人看计划 → 只有 `full` 模式可加 `--yes`。
quick / defense 不自动装环境。

## 三、三种模式

| 模式 | 场景 | 时限 | 产出 | 路由特征 |
|---|---|---|---|---|
| `quick` | 只有一处可疑 | 10–20 min | 1 张 issue card | 只跑该处对应 route；G1/G2 仍要过 |
| `full` | 投稿前自查 | 半天 | ledger + report-full/lite | 先图后数；第 2 步必须先筛图元 |
| `defense` | 我被质疑了 | 1–2 天 | 自证材料包 + 反证清单 | **方向相反**：先看对方指哪一处，再选能出"差异量化"的工具 |

`defense` 最容易写成"再查一遍全文"，那是错的。对方指"图 2A 复用"，就跑 R-IMG-01/02 给出两张图的
匹配数与 orient，不是重新体检。

## 四、五条硬门禁（不可协商，详见 references/gates.md）

1. **判别力守卫（四道）**：`image.*` 每次执行先查四样，任一不过 → **对应工具的结论作废**，条目进 `candidates[]`：
   - **G1.a 纹理**：逐图 `kp ≥ 50`，否则 ORB 结果作废（低纹理图会静默给 0 matches）；
   - **G1.b 平坦度**：灰度 `std ≥ 3` 且灰阶 ≥ 5，否则 **dHash 结果也作废**（空白图 dHash 恒为 0）；
   - **G1.c 同源相邻切片**：同父图且坐标相邻、或长宽比 > 8 → `SAME-SOURCE-ADJACENT`，**不进 G2 的 ORB 队列**（连续热图/幼苗行被纵切后必然高匹配）；
   - **G1.d 适用域 / kp 饱和**：`kp ≥ max_features` → `KP-SATURATED`（整图级 ORB 43% 假阳性）；
     非荧光面板 → `OUT-OF-DOMAIN`（四道粗筛：短边 ≥ 80、长宽比 ≤ 4、暗像素占比 ≥ 20%、通道 spread ≥ 25；
     `channel_check` 只在荧光显微图上校准）。
   若另有独立证据，须标 `kp_status`/`guard_status` 且不得出现被废工具的输出。
2. **灰区升级**：dHash 落 `16–60` 必须自动触发 ORB，不许停在 dHash；`>60` 也不等于清白（同图旋转实测 107）。
3. **双数组隔离**：`candidates[]`（L1/候选）与 `findings[]`（L2+，必带定量证据）物理分离。
   **L1 出现在 findings = 本次输出无效。**
4. **等级不升格**：工具输出一律"疑似"。写"确认"只允许三种情形：① 两次独立来源重复出现；
   ② 作者承认；③ 拿到原始图/元数据后仍无法解释。
5. **调用级状态（G5，v1.2 补）**：每次外部脚本调用都要落一个 `status`，五态
   `OK / PARTIAL / LOAD_FAILED / NO_INPUT / UNPARSED-DOMINANT`。
   后三种一律**不得写成"无命中"**——它们是"没跑成"，不是"跑了没有"：
   - `LOAD_FAILED`：图没读进来（Windows 下 `cv2.imread` 遇非 ASCII 路径返回 None 且 exit 0）；
   - `NO_INPUT`：stdout 里连 kp 行都没有，守卫无输入；
   - `UNPARSED-DOMINANT`：坐标解析失败占比过半，G1.c 等于没跑。
   `orb-batch` 另须给 `coverage{requested, compared, missing}`，`missing > 0` 同上处理。
   `run_tool.py` 会自动把非 ASCII 目录暂存到 `%TEMP%`；绕过它直接调脚本 = 结果不可信。

## 五、调度怎么做（这一步最容易越界）

对每条 route：

```
读 route.primary → 从 paths.yaml 取 path → 拼命令（params 必须用 routing.constants 的值显式传）
→ 执行 → 保存原始 stdout 到 findings/<type>/<id>.txt
→ 解析成 ledger 字段（evidence / quant / details.raw_output）
```

- **只解析，不计算。** 脚本输出 `matches=381`，就写 381；不要"四舍五入"或"综合判断"。
- **命令必须落在 ledger 里**，否则别人无法复现。
- **退出码不是结论。** `image_dup.py` 恒返回 0；`image_dup_orb.py` 有 flag 才返回 1。只读 stdout。
  要在无头队列里拿稳定作业状态，用 `python scripts/run_tool.py`（解析 stdout → JSON → 稳定退出码；
  `orb-batch --resume` 支持断点续跑，避开 120 s 超时）。
- **`matches` 不对称。** `image_dup_orb.py` 以第一个参数为查询：同一对图 (kp148, kp3)
  正向 56、反向 0。`orb-batch` 默认双向取 max；`--one-way` 的结论只能写「不少于 N」，
  报告里写 matches 必须同时写两侧 kp。
- `primary: null` 的 route 一律 `manual_checklist`，产出进 `candidates[]`（除非补齐 L2 配方证据）。

## 六、文件地图

| 文件 | 作用 | 什么时候读 |
|---|---|---|
| `references/routing.yaml` | 15 条 route + 三模式流水线 + 常量 + `guardrails` / `page_mapping` / `ledger_contract` | **每次必读** |
| `references/paths.yaml` | asset id → 相对布局；根目录由 env/搜索解析 | 解析路径时 |
| `scripts/fetch_deps.py` | 拉取五个依赖 skill（默认 dry-run） | 首次安装 / 依赖缺失 |
| `scripts/setup_paths.py` | 生成/删除 `paths.local.yaml` | 依赖不在默认搜索路径时 |
| `scripts/run_tool.py` | stdout 解析 / 稳定退出码 / G1.c 相邻过滤 / G1.d 饱和与适用域 / 调用级状态（LOAD_FAILED/NO_INPUT/UNPARSED）/ ASCII 暂存 / ORB 跨块补漏与断点续跑 | 调度外部脚本时 |
| `scripts/fetch_source_data.py` | 从 DOI/期刊页抓 Source Data（xlsx/zip）到 `source_data/`；Nature/Springer 的源数据就挂在期刊页上，不要直接判「无 XLSX」 | 数字轨开跑前 |
| `scripts/source_data_scan.py` | 源数据重复检测（`num.duplicate` 的降级版）：同列重复 / 跨表逐位相等 / 固定差值 / 固定比例 | 拿到 xlsx 后 |
| `scripts/image_scan.py` | 跨图「同源块」扫描：整块 32×32 相关 + **多尺度包含搜索**（小块被缩放/嵌进大图）。补 dHash 全比漏掉的一类——两处尺寸差得远、或一边整块一边被切成条时，整面板 dHash 永远对不上。自带 `--selftest` | dHash / ORB 跑完后补漏 |
| `scripts/backfill_candidate_images.py` | 从 `location.panel` 回填 `candidates[].images[]`，候选行才能点开看图（缺失时按坐标重裁） | 出报告前，候选清单要显示图时 |
| `scripts/attach_evidence.py` | 给图片候选补 `pair`（A/B 两侧 + 图号/页/面板/坐标 + 分值 + 方向）；把数值类线索搬进 `data_tables`（**数据疑点**用，逐行对照、相等格标红），不再留在候选清单。**只搬运 work/ 里已算出的结果，不重跑工具** | 出报告前必跑 |
| `references/gates.md` | 四条门禁的可执行判定 | 跑 image.* 前 |
| `references/evidence-grading.md` | L0–L3 / 疑似与确认 / defense 三段 | 写 finding 前 |
| `references/gaps.md` | 三处硬缺口的人工清单与话术边界 | 遇到条带/拼接/流式时 |
| `references/redlines.md` | 10 条红线 + 11 条 lint | 出报告前 |
| `references/report-spec.md` | HTML 骨架、叠加标注、打印 | 渲染报告时 |
| `references/tone-spec.md` | R1–R5 语体（照抄，不许意译） | 写任何文字前 |
| `templates/ledger.schema.json` | ledger 结构 | 组装 ledger 时 |
| `assets/handoff-schema.json` | 交接包结构（做了什么/没做什么/下一步） | 收尾时 |

`SKILL.md` 只做调度；细节全在 references。**不要一次性把 references 全读进来**——那会挤掉路由判断所需的上下文。

## 七、写报告

```
python scripts/render_report.py --ledger <run_dir>/ledger.json --out-dir <run_dir>
```

- 先校验 schema 必填、再 lint、后渲染：缺 `findings` / `candidates` 等必填键，或 11 条 lint 有 FAIL → **不写文件**，退出码 2。检查见 `redlines.md` B/D 两节。
- 产出 `report-full.html` + `report-lite.html`（单文件、无外链、可离线、可打印）。

### 7.1 证据对照（2026-12-11 新增，必做）

只出一张图、只写一句"24/24 逐位相等"是不够的：读者知道有问题，**看不出哪个对哪个**。
所以渲染完必须再走两步，把 A/B 两处并排放进报告：

```bash
python scripts/attach_evidence.py --ledger <run>/ledger.json --run-dir <run> \
       --out <run>/ledger.evidence.json      # 只搬运已算出的配对与分值
python scripts/render_report.py --ledger <run>/ledger.evidence.json --out-dir <run>
python scripts/enrich_report.py   --html <run>/report-full.html \
       --ledger <run>/ledger.evidence.json   # 注入「证据对照」一节
```

- `attach_evidence.py` **不重跑工具、不改判定**：数据来自 `work/orb_batch.json`、
  `dhash_parsed.json`、`g1c-filtered.json`、`fig1c_vs_1f.json`。
- 每侧必须带 **图号 + 页码 + 面板号 + 像素坐标**，只写图号仍要在原图里找半天。
- 找不到配对时写 `pair_missing` 明说"无配对记录、分值无从复核"，
  **不许拿单图冒充对照**——那比不放图更坏。
- `image.channel_mislabel` 单图即可判，不强行配对。
- 数值对照表禁止做成截图：数字要能选中、能复制、能自己核对。
- **人工复查区**：工具没能力的项目（条带级/拼接/流式/图号存在性）不写结论，把原图、原数据、
  "你可以这样看"三步清单摆进报告，判断权交读者（`ledger.manual_review[]`）。
- **存疑标签**：`kp<150`、`kp_status=NO-DISCRIMINATIVE-POWER`、或 `human_judgement_required`
  的条目，标题旁固定挂「存疑，需人工判断」。宁可错杀，不许漏标。
- 图片标注是**叠加层**（`annotations[]` + SVG），原图字节不动；报告可切"原图/标注图"。
- 分节无内容写"无"，**不许省略整节**；候选清单单独一节，标题必须写"不构成疑点"。

### 覆盖度守恒（2026-12-08 实测补，最容易被忽略的一条）

`findings[]` 为空时，1–10 号 lint 全是空集真值 → 全 PASS，但那不代表"查过了"。
所以 ledger 必须写 **`slot_status[]`**：15 个 slot 逐条给 `status`（`RUN` / `PARTIAL` /
`UNAVAILABLE` / `NO_CAPABILITY` / `MISSING_ASSET` / `OPTIONAL_MISSING`），非 `RUN` 必须有 `reason`。
渲染器据此在 full 版顶部与 lite 版都输出**覆盖度摘要**（执行几个 / 未执行几个 / 各自原因），
并附一句"0 条 L2 结论不等于已排除"。lint 第 11 条复核：`slots_run + slots_skipped == slots_planned`，
且 `slots_skipped > 0` 时不允许既无 `slot_status[]` 又无 `run.degraded[]`。

**写报告时禁止**：把"无"读成"已排除"；把未跑的 slot 静默跳过；把降级原因只写在散文里不进结构字段。

## 八、什么时候停手（转人工，不给结论）

| 情形 | 动作 |
|---|---|
| `kp < 50` | 标 `NO-DISCRIMINATIVE-POWER`，转人工；不写"无复用" |
| `SAME-SOURCE-ADJACENT` / `KP-SATURATED` / `OUT-OF-DOMAIN` | 标 `guard_status`，该工具输出降级到 `candidates[]`，不写 findings |
| 工作目录含非 ASCII | 先换到纯 ASCII 目录再跑；poppler 与 cv2 都会失败，`run_tool.py` 只兜得住 cv2 |
| `LOAD_FAILED` / `NO_INPUT` / `UNPARSED-DOMINANT` | 该次调用作废，slot 标 `PARTIAL`；先修路径或命名再重跑，**不许写"无命中"** |
| 需要整图级 ORB | 先过 G1.d；kp 被 `max_features` 截断或输入未经 `panel_split` → 不作复用证据 |
| 非荧光面板走了 `channel_check` | 标 `OUT-OF-DOMAIN`，分类标签只进 `candidates[]` |
| 条带级复用 / 背景拼接 / 流式异常 | 直接说"本工具答不了"，给 `gaps.md` 的人工清单 |
| 需要源数据 XLSX 但拿不到 | 数字轨全部标 `UNAVAILABLE`，报告顶部挂横幅 |
| 路径 `exists:false` | 该 route 标 `MISSING`，不许用"应该是这个路径"顶上 |
| 未发表稿 + 需要云端（RIA/MinerU） | 停。未发表稿禁用云端，只能本地工具 |

## 九、红线（违反即停）

1. 只调度不执行。2. 不读 `02-审稿卷.md`。3. 不把 L1 写成 L2。4. 不为"要有个结论"升格。
5. 未发表稿不送云端。6. 路径必须 `ls` 过。7. 自动安装先 dry-run。8. 标注不烧进原图。
9. HTML 不外链。10. 语体不许意译。
