# HTML 报告规范

## v1.10.1 · 数据补件

数字轨未执行或部分完成时，在完整版和精简版顶部链接到数据疑点处的补件清单。最终聊天回复也要说明限制并请求全部相关表格。见 [实测与补件说明](../docs/RELEASE-1.10.1.md)。

## v1.10.0 · 对照证据就地复查

逻辑、图片、数据及其他疑点均需人工复查。每条先展示原文或证据，再写所需材料、核查步骤和判断边界。精简版保留同一组操作。过滤记录、待核线索与正式证据分别统计。新增可选的 OpenCV 空间定位和 R 统计复核适配器。

详见 [使用说明和输入契约](../docs/RELEASE-1.10.0.md)。测试命令为 python -m unittest discover -s scripts -p "test_*.py"。

复查说明就近挂在每条证据、表格或逻辑环节下。独立材料缺口按 slot 放入对应章节。候选索引链接回原卡片。旧版布局与本节冲突时采用本节。


> 原 `{{FORMAT_SPEC}}` 占位作废，以此版为准。
> 实现方：`scripts/render_report.py`（ledger.json → 单文件 HTML）+ `templates/report.html` + `assets/style.css`。
> 原则：**单文件、离线可开、可打印、标注不烧图**。

---

## 一、顶层骨架（顺序固定）

```
① 页头    文章标题 + 基础信息
          期刊 / DOI / 作者 / 发表日期 / 检测时间 / 使用的 skill 与版本 / 环境快照
①' 覆盖度 本次覆盖度摘要（见 §1.1，2026-12-08 新增）
② 目录总览 锚点列表，点击平滑跳转（覆盖度为第一项）
③ 分节    逻辑疑点 / 图片疑点 / 数据疑点 / 其他疑点（可扩展）
④ 汇总    按类型与严重度的统计图（内联 SVG 或纯 CSS，不引图表库）
⑤ 页脚    证据等级图例 + 免责声明 + 自检结果 + 语体边界 + 环境与安装日志
```

**分节里没有疑点时必须写"无"，不许省略整节。** 省略会让读者以为没查；写"无"但不说范围，会让读者以为查全了。正确写法见 `gaps.md` 末节。

**页头必须挂的三样**
- **红色横幅**：有任何 `degraded` 能力时置顶（例："本次未做几何变换检测：cv2 不可用"）；
- **环境快照**：`check_env.py` 的 JSON 摘要（解释器版本、poppler、四个包、7 个脚本在位情况）；
- **覆盖度摘要**：见下 §1.1，**零结论时必挂**。

### 1.1 覆盖度摘要（防「静默跳过」）

实测教训：一次 full 跑完 14 个 slot 只执行了 6 个、0 条 L2 结论，报告四个分节都写"无"、
lint 10 条全 PASS（因为 1–10 号检查全对 `findings[]` 生效，空集真值）。读者会读成"全篇已排除"。

规则：

| 项 | 要求 |
|---|---|
| 数据来源 | `ledger.slot_status[]`（优先，逐 slot `status` + `reason`）；旧 ledger 可从 `run.degraded[]` 反推 |
| 汇总行 | "N 个检测 slot：X 完整执行 / Y 部分执行 / Z 未执行；本次 W 条达到 L2 的疑点"（v1.2 起把 PARTIAL 单列，不再混进"未执行"） |
| 未执行表 | 逐条列 slot / 状态 / 原因 / 证据指针，不许只写一句"存在降级能力" |
| 零结论提示 | 固定一句"0 条 L2 结论不等于'已排除'；未执行的能力见下表，判断权归读者" |
| lite 版 | 同样要有「本次覆盖」段（最多列 8 项 + 指向完整版），不许把未跑的 slot 藏在两行"无"后面 |
| 门禁 | lint 第 11 条：`slots_run + slots_skipped == slots_planned`；`slots_skipped>0` 不许既无 `slot_status[]` 又无 `run.degraded[]` |

实现：`render_report.py:render_coverage()` / `coverage_brief()`；样式 `.coverage` / `.cov-warn` / `table.cov`。

---

## 二、单条疑点的结构（严格按此顺序，不许调换）

```
N.M  一句话精准概括（例：图 2A 与 5C 疑似复用）
  · 原始材料
      文本 → 原文片段，可疑句加红色下划线（<mark>，不破坏原文）
      图片 → 原图 + 叠加标注层（框选 / 圈点 / 箭头）
      数据 → 原始表格，异常单元格高亮
  · 使用的 skill        （名称 + 链接到本地路径）
  · skill 做了什么       （一句话：用了什么能力、分析了什么、得出什么结论）
  · 判定为疑点的原因    （说清哪条证据触发、阈值是多少）
  · 【实测】大折叠       → 米黄套娃条，内嵌参数 / 原始输出 / 比对图 / kp 数
```

### 2.1 图片标注：必须是叠加层

| 要求 | 判定 |
|---|---|
| 原图字节不可改 | 渲染前后对原图算 sha256，必须一致 |
| 标注数据独立存 | `findings[].annotations[]`，字段 `{type, x, y, w, h, label}` 或 `{type:"arrow", x1,y1,x2,y2}` |
| 可撤销、可再渲染 | 关掉标注 = 只渲染原图 `<img>`；开 = 在原图上叠一层 `<svg>` |
| 报告可切换 | "原图 / 标注图"两个按钮，默认显示标注图 |

**为什么**：被标注过的图不能当证据原件——对方一句"你自己画上去的"就能推翻。所以叠加层与原件必须物理分离。

实现：`<figure class="annot">` 内放 `<img>`（原图）+ `<svg viewBox="0 0 W H">`（绝对定位，`pointer-events:none`），SVG 坐标 = 原图像素坐标。

**标注色固定用蓝 `#1f5fbf`，不用红色。** 理由（实测踩到）：荧光 Merge 图本身常含红通道，红色标注会与图像内容混淆；本机样例 1 的源图就自带红框，红色叠加层完全分不清哪条是本次标注。蓝色同时满足打印可辨。

### 2.2 折叠条

```html
<details class="probe">           <!-- 外层固定标题【实测】，米黄 #FBF3E4，左侧 4px 竖条 -->
  <summary>【实测】</summary>
  <details><summary>参数</summary>…</details>
  <details><summary>原始输出</summary><pre>…</pre></details>
  <details><summary>比对图</summary>…</details>
  <details><summary>kp 与守卫</summary>…</details>
</details>
```

- 默认只展开第一层标题，其余折叠；
- 折叠内的等宽输出必须是 `<pre>` 文本，**不许贴成图片**（要可复制）；
- 套娃层数固定三层（外层 + 四个内层），不再往下套。

### 2.3 人工复查区（工具没有能力的项目）

位置：四个分节之后、候选清单之前。标题固定为 **「人工复查（本工具无能力，请自行判断）」**。

原则一句话：**能分析的分析；分析不了的，把原图/原数据原样摆出来，让读者自己校验。**

每个条目包含四项，顺序固定：

```
M.001  slot 名                        [存疑，需人工判断]
  · 为什么工具答不了   （具体到"没有 ELA / 条带级低于哈希分辨率"这种程度，不许写"能力有限"）
  · 原图               （不裁剪、不标注、原分辨率；多图并列，带图注）
  · 原数据表           （需要读者核对的数值，逐行列全，不许节选后不给说明）
  · 你可以这样看       （3–5 步，纯人工可执行：拉 profile / 比肩部 / 对坐标轴刻度）
```

**禁止**：在这一区写"未见异常""未发现明显问题"——那是结论，本区没有结论能力。也**不计入**汇总统计图。

### 2.4 存疑标签（假安全感的显式标记）

触发条件（任一）：

- `evidence.kp < 150`（低纹理黄区，弱纹理可能漏检）；
- `evidence.kp_status == "NO-DISCRIMINATIVE-POWER"`；
- `human_judgement_required: true`（人工判定该条依赖的方法有已知漏检特性）。

呈现：finding 标题右侧挂 **`存疑，需人工判断`**（虚线琥珀色边框），TOC 子项后加"存疑"二字；人工复查区每条默认带此标签。

**原则：宁可错杀不放过。** 标签不改变证据等级，也不撤回结论，只提示"这条依赖的方法有已知盲区，请结合原图自己看"。漏标比多标危险得多。

---

## 三、技术约束

| 约束 | 要求 | 检查方式 |
|---|---|---|
| 渲染前必填校验 | `templates/ledger.schema.json` 的 `required` 逐个到位；`findings` 缺键即拒（0 条也要写 `[]`） | `validate_schema()`，退出码 2，见 `redlines.md` D 节 |
| 覆盖度留痕 | `slot_status[]` 逐 slot `status` + `reason`；零结论时渲染覆盖度摘要 | lint 第 11 条 + `render_coverage()`，见 §1.1 |
| 单文件自包含 | CSS/JS 全内联；图片默认 base64 内嵌（`--no-embed` 可改相对路径） | lint 第 9 条：无 `https?://`、无外链 `link/script` |
| 无 CDN | 图表用内联 SVG 或纯 CSS 条 | 同上 |
| 锚点稳定 | `id="F-003"` 与 ledger 的 `finding.id` 一一对应；正文 `[F-003 · 高]` 可点回 | 渲染后 grep 每个 id |
| 打印友好 | `@media print` 下展开所有 `<details>`、隐藏按钮、去阴影 | 目测 + `print` 预览 |
| 体积可控 | 图片 base64 后单份 ≤ 25 MB；超了改 `--no-embed` 并给出目录 | 渲染后报体积 |

**离线性验证**（必做一次）：断网打开，或用 `curl -s file:///... | grep -c "http"` 确认无外部引用。

---

## 四、三个版本

| 版本 | 载体 | 内容 | 语体 |
|---|---|---|---|
| `report-full` | HTML | 上述完整骨架，7.2 全部字段 | R1–R5 全量 |
| `report-lite` | HTML | **只有四段**：必须改的 3 处 / 建议查的 3 处 / 一句话结论（**必须保留"疑似"**）/ 下一步 | R2、R3 必守；R1/R4/R5 豁免；可加术语解释 |
| `issue-card` | Markdown | `quick` 模式只出这个（`templates/issue-card.md`） | R2、R3 必守 |

**lite 的硬约束**
- 每条带 `[F-003 · 高]` 锚点，点回 full 版；
- 一句话结论不许出现"确认/造假/篡改/伪造"，除非对应 finding 是 L3 且有升格依据（lint 第 6 条）；
- **必须带「本次覆盖」段**（`coverage_brief()`）；零结论时两行"无"下面不许藏住未执行的 slot；
- lite 不是"删减版 full"，是"给不熟悉该领域的人看的决策版"——所以可以解释术语，但不许省证据。

---

## 五、ledger → HTML 的字段映射

| ledger 字段 | 报告位置 |
|---|---|
| `run.paper.*` | 页头基础信息 |
| `run.env` | 页头环境快照 + 页脚链接 |
| `run.degraded[]` | 页头红色横幅 + 覆盖度摘要的旧版兜底 |
| `counts` | ④ 汇总统计 + 覆盖度汇总行 |
| `slot_status[]` | ①' 覆盖度摘要：逐 slot 状态 / 原因 / 证据指针（lint 第 11 条） |
| `findings[].id` | 锚点 `id` 与正文 `[F-003 · 高]` |
| `findings[].claim` | N.M 标题 |
| `findings[].evidence` | "判定为疑点的原因"（数值 + 阈值） |
| `findings[].skill` | "使用的 skill" + "skill 做了什么" |
| `findings[].details` | 【实测】四个内层 |
| `findings[].annotations` | 图片叠加层 |
| `findings[].defense` | 每条 finding 末尾的"预期反驳 / 我拿什么顶 / 我在哪失效" |
| `candidates[]` | 单独一节"候选（未达证据等级）"，措辞必须是"候选"，不许叫"疑点" |
| `lint` | 页脚自检行 |

**`candidates` 的呈现规则**：列出但**不计入**统计图，标题写"候选清单（不构成疑点）"，每条注明来源（`pre.image_candidates` / `manual_checklist` / kp 守卫剔除）。

**切片伪影容差（v1.4.6）**：`filter-adjacent --slice-tolerance`（默认 16）把「同图小图元/相邻切片
且 `dHash < 16`」标为 `noise: true`。这类是切图与压缩的像素误差，不是跨图复用，**不进 `candidates[]`**，
只在 `guards.md` 留档；老 ledger 里已有的这类条目，渲染器折叠成「另有 N 条切片伪影」。
阈值可调：调小更严（只折叠极近的），调大折叠更多。

**说明列（`note`）的写法（v1.4.5）**：先写一句人能读的话，技术参数放括号里。
渲染器会把已知模式改写成自然语言、原文收进「技术细节」折叠——

| 模式 | 改写成 |
|---|---|
| `dHash=N 强候选；同父图 … 小图元` | 「同一幅图里切出来的两小块，每块只有 A×B 像素…像素差 N」 |
| `ORB matches=… 一侧 kp<50` | 「镜像翻转后能对上 N 个特征点，但一侧只认得出 K 个…不作数」 |
| `查询方向 / query` | 「匹配数是拿另一侧查询算的，不代表两边真有这么多共同点」 |
| `OUT-OF-DOMAIN / channel_check` | 「这张是平板照片，不是荧光显微图，通道检查不适用」 |

**但不要把改写当兜底**：认不出的句式会原样显示。写 `note` 时就该写成人话，
别让读者先撞上一串 `matches=56 / kp=3 / SAME-SOURCE-ADJACENT`。

**位置列可点看图（v1.4.3）**：`candidates[].images[]` 里每张图渲染成缩略图（约 96 px），点开是
原生 `<dialog>`，跨图对 A/B 左右并排；弹窗里写文件名、`kp`、`dHash`/`matches`/`guard_status`（能拿到哪个写哪个）、
原样 `note`，并提供「原尺寸 / 下载原图」。图片来源三类，按优先级：
① `panels/` 或 `figures/` 里已有的资产（**必须是工具比对过的那份像素**）；
② 资产缺失时按文件名坐标从 `figures/<parent>.png` 重裁，标「重裁（非比对原件）」；
③ 都失败 → 「无可用图（资产缺失）」，报告照常出。
`location.panel` 的 `"A × B"` 拼接串**保留原样**，`images[]` 由 `scripts/backfill_candidate_images.py` 回填；
渲染器不 `split(" × ")`。

---

## 六、命名与目录

一次运行一个 `run_dir`：

```
runs/<run_id>/
├── ledger.json
├── report-full.html
├── report-lite.html
├── issue-card.md
├── extracted/        # pdftotext 文本、按页图
├── panels/           # panel_split 子块
├── findings/image/   # 每个 slot 的原始 stdout
└── install.log       # 由 install_deps.py 追加
```

`run_id` 格式：`YYYYMMDD-HHMM_<paper-slug>`（例 `20261205-2210_oscerk1`）。

---

## 七、证据对照块（A/B 并排 + 表格标红）

> 2026-12-11 新增。起因：报告里出现"图片疑似复用"，但只放了一张图、只写一句
> "24/24 逐位相等"，读者知道有问题却对不上号——**知道有重合，看不出哪个对哪个**。
> 分值再精确也没用：对不上号，就无法自己复核。

### 7.1 什么时候必须出对照块

| slot | 必须 A/B 并排？ | 理由 |
|---|---|---|
| `image.duplicate` / `image.geometric` / `image.local_region` / `image.wb_band` | **是** | 天生是"两处相比"，缺一侧等于没给证据 |
| `image.channel_mislabel` | 否（单图即可） | G/B 比值本身就能定性 |
| `image.splice` | 否 | 无算法，只能人工看 |
| `num.*` / `table.text_mismatch` 且有重复值 | **是，出逐行对照表** | 只说"相等"看不出是哪些格；整列搬移必须逐行可见 |

**找不到配对时不许沉默**：写 `pair_missing`，明确说"该面板无配对记录，分值无从复核"。
拿单图冒充"对照"，比不放图更坏。

### 7.2 `pair` 结构（渲染依据）

```json
"pair": {
  "a": {"path": "panels/EDFig2_p15/EDFig2_p15_panel_026_y1586-1840_x377-631.png",
        "figure": "EDFig2", "page": 15, "panel": "026", "box": "y1586-1840 x377-631"},
  "b": {"path": "panels/EDFig12_p34/EDFig12_p34_panel_011_....png",
        "figure": "EDFig12", "page": 34, "panel": "011", "box": "y1172-1499 x329-421"},
  "metric": {"name": "ORB 匹配", "value": 31, "threshold": ">=30 判变换后复用"},
  "aux": {"orient": "same"},
  "pick": {"cross_figure": true, "from": "orb_batch", "n_candidates": 37},
  "note": "跨图对照：两侧来自不同大图，非同源切片——这类最值得看。"
}
```

渲染出的标题固定为：`A ↔ B 对照` + 分值 + 方向；每侧 `figcaption` 写
`图号 · p.页 · 面板 N · 坐标 …`。**这四样缺一不可**——只写图号，读者仍要在原图里找半天。

### 7.3 表格标红

`table.hit_cells` 用 `"行:列"`（0-based）；命中格加 `class="hit"`（浅红底 + 加粗）。
caption 必须写清：两侧各多少个值、多少个相等、来源文件与列名。
**禁止把对照组渲染成截图**——数字要能选中、能复制、能自己拉去核对。

### 7.4 跨图条目不许被"低价值"折叠掉

`_is_low_value_candidate()` 会按 note 里的关键词（同图 / 同父图 / 文字标签…）折叠候选。
但**跨图配对且分值过线**的必须保留：

```python
if pick["cross_figure"] and metric.value >= threshold:  return False   # 不折叠
```

原因：这类条目的 note 里常带着"同图"字样，描述的只是 A 侧自身的来源，
配对对象其实来自另一张大图。按关键词折掉，就会把真复用埋了。

### 7.5 生成方式

```bash
python scripts/attach_evidence.py --ledger <run>/ledger.json --run-dir <run> \
       --out <run>/ledger.evidence.json
python scripts/render_report.py --ledger <run>/ledger.evidence.json --out-dir <run>
```

`attach_evidence.py` **只搬运已算出的结果**（orb_batch / dhash_parsed / g1c-filtered /
fig1c_vs_1f），不重跑工具、不改判定、不新增结论。
