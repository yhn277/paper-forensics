# paper-forensics

**论文打假取证总则** · v1.0.0

给一篇已发表论文，按 slot 路由调度 `integrity-auditor` 等 skill 的取证脚本，
产出**带定量证据**的 HTML 质疑材料。三种模式：`quick` 单点质疑 / `full` 全文体检 / `defense` 应诉自证。

> **只调度，不执行。** 本 skill 不实现任何取证算法：不自己比对图片、不自己算 p 值、不自己下判定。
> 它只负责：环境自检 → 选对工具 → 组装命令 → 解析输出 → 按门禁出报告。

---

## 它解决什么问题

PubPeer 式的发表后质疑，难点不在"看出可疑"，而在**让质疑站得住**：

- 每个结论都要能指回一个**可复算的数**（dHash 距离、ORB 匹配数、尾数签名、单元格地址）；
- 每个"查不了"都要**明说查不了**，而不是写成"未见异常"；
- 每个"疑似"都不许偷偷升格成"确认"。

这套 skill 把这三点做成硬门禁，而不是写成建议。

## 四条硬门禁

| 门禁 | 判据 | 违反后果 |
|---|---|---|
| **G1 判别力** | `kp ≥ 50`（管 ORB）+ 灰度 `std ≥ 3` 且灰阶 `≥ 5`（管 dHash） | 该工具结论作废，转人工 |
| **G2 灰区升级** | dHash 16–60 必须自动跑 ORB；`>60` 不等于清白（同图旋转实测 107） | 本次输出无效 |
| **G3 双数组隔离** | `candidates[]`（L1）与 `findings[]`（L2+ 带定量证据）物理分离 | **整份作废** |
| **G4 等级不升格** | 写"确认"只允许：两次独立来源 / 作者承认 / 原始元数据仍无法解释 | 自动改回"疑似" |

## 安装

本 skill **只是调度器**，取证脚本在另外五个 skill 里。三步装完：

```bash
# 1) 装本 skill
git clone https://github.com/yhn277/paper-forensics.git ~/.workbuddy/skills/paper-forensics
#    （或用 zip：unzip paper-forensics-1.0.0.zip -d ~/.workbuddy/skills/）

# 2) 拉依赖（默认 dry-run，先看一眼计划）
python ~/.workbuddy/skills/paper-forensics/scripts/fetch_deps.py
python ~/.workbuddy/skills/paper-forensics/scripts/fetch_deps.py --yes

# 3) 自检
python ~/.workbuddy/skills/paper-forensics/scripts/check_env.py
```

- `fetch_deps.py` 会 clone 下面五个仓库到 `$PF_SKILLS_ROOT`（默认 `<skill>/_deps`），
  用 `--depth 1` + sparse-checkout，不拖整仓。
- 自检退出码 `0` = 可进入取证流程；`2` = 有阻塞项（缺解释器 / poppler / 核心包），停。
- Python 包缺失：`python scripts/install_deps.py`（同样默认 dry-run）。

### 前置依赖（不随本仓库分发）

| key | 仓库 | 提供什么 | 缺了会怎样 |
|---|---|---|---|
| `IA` | [ai4s-research/ai4s-skills](https://github.com/ai4s-research/ai4s-skills)（`skills/integrity-auditor`） | 7 个取证脚本（图片/数字主力） | 图片与数字轨全不可用 |
| `RIA` | [cylqwe7855-alt/research-integrity-auditor](https://github.com/cylqwe7855-alt/research-integrity-auditor) | 数字取证备用（云端，未发表稿禁用） | 数字轨少一条互证 |
| `GENG` | [wooly99/geng-academic-fraud-detector](https://github.com/wooly99/geng-academic-fraud-detector) | 前置筛查（L1，只圈候选） | 少一层候选筛选 |
| `FC` | [Lego1997/fact-checker-skill](https://github.com/Lego1997/fact-checker-skill) | 引用存在性（需联网） | `ref.existence` 不可用 |
| `SA` | [Boom5426/Nature-Paper-Skills](https://github.com/Boom5426/Nature-Paper-Skills)（`skills/core/submission-audit`） | 图号引用归集 | `figure.citation` 不可用 |

**目录怎么找**：`references/paths.yaml` 不写死绝对路径，只登记相对布局。解析顺序：

1. `references/paths.local.yaml`（`setup_paths.py --write` 生成，优先）
2. 环境变量 `PF_SKILLS_ROOT`
3. `search_roots`：`~/.workbuddy/skills-src`、`<skill>/_deps` 等
4. 每个 skill 独立搜索，允许散落在不同目录

依赖放在别处时，两种办法二选一：

```bash
# A. 临时：设环境变量
export PF_SKILLS_ROOT=/data/skills-src          # PowerShell: $env:PF_SKILLS_ROOT="D:\skills-src"

# B. 固化：写本地覆盖（不改 paths.yaml）
python scripts/setup_paths.py --root /data/skills-src --write
python scripts/setup_paths.py --remove          # 想回到自动探测
```

## 依赖

| 层 | 要求 | 缺失影响 |
|---|---|---|
| Python | 3.13.x（≥3.10 可跑，降级） | 全阻塞 |
| poppler | `pdftotext` / `pdfimages` / `pdftoppm` ≥ 25 | 取料全阻塞 |
| Python 包 | `cv2` `numpy` `Pillow` `openpyxl`（`scipy` 可选） | 对应 slot 不可用 |
| 外部 skill | `integrity-auditor`（主力）、`research-integrity-auditor`、`geng-academic-fraud-detector`、`fact-checker-skill`、`submission-audit` | 对应 slot 不可用 |
| R（可选） | `R` + `statcheck` | `num.grim_pvalue` 无法批量 |

依赖位置不写死：`references/paths.yaml` 只登记相对布局，由 `PF_SKILLS_ROOT` / `search_roots` / `paths.local.yaml` 解析；找不到的项在自检里逐条标 `MISSING`，不会假装可用。

## 用法

```
quick   只有一处可疑（一张图 / 一个数 / 一条引文）→ 10–20 min，1 张 issue card
full    投稿前自查 → 半天，完整 ledger + report-full/report-lite
defense 我被质疑了 → 1–2 天，反方向：先看对方指哪一处，再选能出"差异量化"的工具
```

典型调用：

```bash
python scripts/check_env.py --out runs/<id>/env.json
# 按 references/routing.yaml 的 pipelines.<mode> 逐步走
python scripts/render_report.py --ledger runs/<id>/ledger.json --out-dir runs/<id>
```

`render_report.py` **先 lint 后渲染**：10 条检查任一 FAIL 就不写 HTML（退出码 2）。

## 报告里有什么

- **页头**：文章信息 + 环境快照；有降级能力时挂红色横幅。
- **四个分节**：逻辑 / 图片 / 数据 / 其他。**没有疑点也写"无"，并注明检查范围**。
- **人工复查区**：工具没能力的项目（条带级 / 拼接 / 流式 / 图号存在性），把**原图、原数据表、自查清单**摆出来，判断权交读者。
- **存疑标签**：`kp<150` 或已知有盲区的条目，标题旁固定挂 **（存疑，需人工判断）**。宁可错杀，不许漏标。
- **候选清单**：L1 线索单独列，标题写"不构成疑点"，不计入统计。
- **单文件、无外链、可离线、可打印**；图片标注是叠加层，原图字节不动。

示例报告见 `docs/quick-report.html`（样例：ORB 变换复用，381 matches / orient=mirror）。

## 目录

```
paper-forensics/
├── SKILL.md                     调度入口（≤150 行）
├── scripts/
│   ├── check_env.py             六层环境自检（退出码 2 = 阻塞）
│   ├── fetch_deps.py            拉取五个依赖 skill（默认 dry-run）
│   ├── setup_paths.py           生成/删除 paths.local.yaml
│   ├── install_deps.py          Python 包安装（默认 dry-run，带护栏）
│   └── render_report.py         ledger → 单文件 HTML（先 lint 后渲染）
├── references/
│   ├── routing.yaml             15 条 route + 三模式流水线 + 参数漂移
│   ├── paths.yaml               逻辑名 → 真路径（每条实测）
│   ├── gates.md                 四条硬门禁的可执行判定
│   ├── evidence-grading.md      L0–L3 / 疑似与确认 / defense 三段
│   ├── gaps.md                  三处硬缺口的人工清单与话术边界
│   ├── redlines.md              10 条红线 + 10 条 lint
│   ├── report-spec.md           HTML 骨架、人工复查区、存疑标签
│   └── tone-spec.md             R1–R5 语体（照抄，不许意译）
├── templates/                   ledger.schema.json / report.html / issue-card.md
├── assets/                      style.css / handoff-schema.json
├── examples/                    两份真实 ledger（quick / full）
└── docs/                        回归与边界 + 示例报告
```

## 已知边界（摘自 docs/REGRESSION.md）

**不能做**：WB 条带级（仅 L1）、背景拼接/接缝（0 覆盖）、流式图异常（0 覆盖）、非等比拉伸、图表数值提取、跨论文检索。

**会给出假安全感**（更要紧）：kp=0 的 ORB 静默通过、dHash>60 当独立、空白图 dHash=0 当强复用、panel_split 只切 1 块、没跑却写"无异常"。

完整 14 条见 `docs/REGRESSION.md`。

## 参考

- 取证脚本来自 `integrity-auditor`（本地 skill，含 7 个 `forensics_tools` 脚本）
- 图号归集来自 [Nature-Paper-Skills · submission-audit](https://github.com/Boom5426/Nature-Paper-Skills)

## License

MIT，见 [LICENSE](LICENSE)。
