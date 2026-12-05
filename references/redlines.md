# 红线与输出自检 lint

> 本文件有两部分：**A 部分**是"做之前不许做的事"，**B 部分**是"出报告前必须跑过的检查"。
> B 部分全部由 `scripts/render_report.py` 自动执行，lint 不通过**不写文件**（退出码 2）。
> 写在文档里给人看的检查等于没检查，所以每一条都给了判定式与修复动作。

---

## A · 十条红线（违反即停手，不是"注意一下"）

| # | 红线 | 判定式 | 违反后怎么办 |
|---|---|---|---|
| 1 | **只调度不执行** | 是否出现"我直接看了两张图像不像""我心算了 p 值"这类叙述？ | 停。改调 `image_dup*.py` / 复算配方，把判断交给脚本 |
| 2 | **不读 `02-审稿卷.md`** | 本会话是否读过/引用过它？ | 停。它已封存，且会引入与本卷冲突的判定 |
| 3 | **不把 L1 写成 L2** | `findings[]` 里有 `evidence_level: L1` 吗？ | 整份作废，条目移入 `candidates[]` |
| 4 | **不为"要有个结论"升格** | 有 `status: 确认` 但无 `upgrade_basis` 吗？ | 改回"疑似"，宁可交"证据不足" |
| 5 | **未发表稿不送云端** | 是否准备对未发表稿调 `RIA.*` / MinerU / llm-review？ | 停。写进 routing 的 `never`，只能走本地工具 |
| 6 | **路径必须实测** | `paths.yaml` 里每条都 stat 过吗？ | 未 stat 的标 `MISSING`，不许"应该是这个路径" |
| 7 | **自动安装先 dry-run** | 有没有不带 `--yes` 就装？ | 停。`install_deps.py` 默认 dry-run，只有 `full` 模式可加 `--yes` |
| 8 | **标注不许烧进原图** | `images.annotated` 是否指向一张改过的图？ | 拆成叠加层（`annotations[]` + SVG overlay），原图字节不动 |
| 9 | **HTML 不许外链** | 输出里是否含 `http(s)://`、`//cdn`、外链字体？ | 改成内联/相对路径，lint 第 9 条会拦 |
| 10 | **语体不许意译** | `tone-spec.md` 的 R1 黑名单是否原样执行？ | 按原文重写，自检命中数写进页脚 |

**一条总口径（不属于上面十条，但同样不许违反）**：**"查不了"只能写成"查不了"。**
本工具没能力的项目，一律进「人工复查区」，把原图/原数据原样摆给读者；不许写"未见异常""未发现明显问题"。
判断权交给读者，是这套材料唯一站得住的立场——我们只对"我们给出的数"负责，不对"我们没能力看的东西"背书。

---

## B · 十条 lint（`render_report.py` 逐条执行）

输入：`ledger.json`；输出：lint 表 + 通过/不通过。

| # | 检查名 | 判定式（全部对 `findings[]` 生效） | 不通过的动作 |
|---|---|---|---|
| 1 | 定量证据 | `all(f.quant 非空)`；每项 `quant` 须含 `name/value/threshold` 三字段 | FAIL：该条降级到 `candidates[]`，重跑 |
| 2 | 升格合规 | `f.status == "确认"` ⇒ `f.upgrade_basis ∈ {repeat_source, author_admitted, raw_metadata}` 且 `f.upgrade_evidence` 非空 | FAIL：自动改回"疑似"并记入 lint detail |
| 3 | 数组隔离 | `findings` 里无 `evidence_level == "L1"`；无 `id` 同时出现在 candidates | FAIL：**整份作废** |
| 4 | kp + 平坦度 + 存疑标签 | `f.slot.startswith("image.")` ⇒ `f.evidence.kp` 为整数；若 `kp < 50`，须同时满足：`evidence.kp_status == "NO-DISCRIMINATIVE-POWER"`、`skill.tool` 不是 `image_dup_orb.py`、`evidence` 里无 `orient`；`image.duplicate` / `image.local_region` 还须有 `flatness_std ≥ 3` 且 `flatness_levels ≥ 5`；若 `kp < 150` 或带 `kp_status`，`human_judgement_required` 必须为 true | FAIL：补跑 G1；空白图改判 `FLAT-IMAGE`；漏挂标签则补 `human_judgement_required: true` |
| 5 | 外部工具标注 | `f.skill.kind == "external"` ⇒ `f.skill.invocation == "manual_run"` | FAIL：补 `manual_run` 与手动命令原文 |
| 6 | lite 定性词 | lite 版文本出现 `确认/造假/篡改/伪造` ⇒ 对应 finding 的 `evidence_level` 必须是 L3 且有 `upgrade_basis` | FAIL：删词或降级 |
| 7 | R1 黑名单 | 全文扫 `tone-spec.md` R1 的 7 组句式，命中数必须写进页脚 | 命中即改写；页脚缺命中数 = FAIL |
| 8 | 结论有据 | 每条 `claim` 与 `why_suspicious` 至少含一项：数字 / `Fig|Table|图|表` 编号 / `n=` 或 `p=` / DOI 或 `et al.` | FAIL：补证据或降为推测 |
| 9 | 零外链 | 渲染后的 HTML 不含 `https?://`（除非在 `<code>` 内的命令文本）、不含 `//cdn`、不含外链 `<link>`/`<script src>` | FAIL：改为内联，重渲染 |
| 10 | 标注分离 | `f.images.original` 存在且 `f.images.annotated != f.images.original`；`f.annotations` 为独立数组；原图 sha256 与抽取时一致 | FAIL：恢复原图、重建叠加层 |

**执行顺序**：1→3→4→2→5→8→6→7→9→10。第 3 条 FAIL 直接终止（后面的检查没有意义）。

### 第 7 条的实现细节（R1 黑名单正则）

```python
R1_PATTERNS = [
    r"不是一次简单的.{0,12}而是", r"不仅是.{0,12}更是", r"与其说.{0,12}不如说",
    r"从.{0,12}到.{0,12}的(跃迁|跨越|转变)",
    r"(标志着|意味着|折射出|昭示着|让我们看到)",
    r"为.{0,20}(奠定.{0,4}基础|提供.{0,6}范式|打开.{0,6}窗口)",
    r"(里程碑|重大突破|填补空白|首次实现)",
    r"(在当今.{0,10}背景下|随着.{0,20}的快速发展)",
    r"(值得关注的是|不难发现|显而易见|综上所述)",
]
```

命中后不是"建议改写"，是**必须改写**：改写完再跑一次，页脚写 `自检：命中 N 处，已改写。`

### 第 8 条的判定细则

"有据"不是"有字"。以下**不算**证据：
- "距离较大""高度相似""明显异常"（无数字）
- "如图 2 所示"（只有图号没有结论对象，必须写"Fig 2A 与 5C"）
- "文献报道"（无 DOI/作者年份）

---

## C · 页脚必须出现的四行

报告页脚固定四行，缺一行 lint FAIL：

```
证据等级：L2 = 定位 + 量化 + 可复现；L3 = 再加可交付证据链。本报告无 L3 结论时须写明。
免责声明：本报告为发表后质疑材料，不构成学术不端认定；所有结论默认"疑似"。
自检：命中 N 处 R1 句式，已改写。
环境：check_env 快照见附录；安装日志见 install.log；本报告生成于 <时间>。
```

外加一行（`tone-spec.md` §8.10 要求）：

```
语体边界：本报告语体适用于组会/结题/内部汇报，不适用于投稿正文。
```
