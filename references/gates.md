# 五条硬门禁 · 可执行判定

> 这五条**不可协商**：任何一条不满足，本次输出无效（不是"降级"，是"作废"）。
> 每条的写法：判定式 → 触发条件 → 动作 → 反例 → 落地命令。
> 门禁由 `scripts/render_report.py` 的 lint 复核（见 `redlines.md`），不靠"我记得检查了"。

约定：`$PF` = 本 skill 根目录，`$IA` = `paths.yaml` 里 `roots.IA`，`$RUN` = 本次运行目录。

---

## G0 · 论证链（每次必跑）

不是守卫，是**前置描述**：读完全文后，先把这篇论文的论证链写下来，再谈疑点。

| 字段 | 写什么 |
|---|---|
| `question` | 论文要回答的问题，一句话 |
| `method` | 用了什么手段，一句话 |
| `claims[]` | 每条主张 + 对应证据 + 强度（strong / partial / weak） |
| `weak_links[]` | 最薄的环节；没有就空数组，报告写「未发现明显断链」 |
| `summary` | 整链一段话，**必填** |

**为什么每次都要**：读者先要知道「这篇想证明什么、证据够不够」，后面的图片/数字疑点才有落点。
即使一条逻辑疑点都没有，也要写——「未发现断链」本身是有信息量的结论。

**红线**：只读摘要不算数（摘要会藏掉断链）；「未发现明显断链」≠「论证成立」；不替作者改稿。

落盘 `ledger.logic_chain`，报告渲染在「本次覆盖度」之后、「四个分节」之前。

## G1 · 判别力守卫（kp + 平坦度 + 同源相邻 + 适用域）

**判定式**：一张图要进入 `image.*` 比对，必须过四道判别力检查；任一道不过，**对应工具的结论作废**，
条目写 `candidates[]` 并在报告里挂「存疑，需人工判断」。

| 检查 | 判据 | 不过时标 | 管什么 |
|---|---|---|---|
| **G1.a 纹理**（管 ORB） | 逐图 `kp ≥ 50` | `NO-DISCRIMINATIVE-POWER` | 低纹理图 ORB 静默给 0 matches |
| **G1.b 平坦度**（管 dHash/aHash） | 灰度 `std ≥ 3` 且灰阶数 `≥ 5` | `FLAT-IMAGE / NO-DISCRIMINATIVE-POWER` | 空白图 dHash 恒 0 |
| **G1.c 同源相邻切片 / 小图元**（管 panel_split → G2 队列） | 同父图 + 两轴间隙 ≤ `2·min_gutter_px + 2`（默认 14 px）、长宽比 > 8、或同父图两小块长边 ≤ 200 px | `SAME-SOURCE-ADJACENT` | 连续图纵切相邻条 / 刻度图例重复，必然高 ORB 或低 dHash |
| **G1.d 适用域 / kp 饱和**（管整图 ORB 与 channel_check） | `kp < max_features`；面板属荧光显微图才用 G/B 阈值 | `KP-SATURATED` / `OUT-OF-DOMAIN` | 拼版整图与非荧光面板越域 |

**为什么是硬门禁**：

- **G1.a**：两张**内容完全相同**的低纹理图，ORB 输出 `kp=0`、0 matches、`EXIT=0`（#A-1，`01-打假卷.md` §2.2）。退出码 0 与"扫过、没问题"无法区分。
- **G1.b**：PDF 里常有**纯白占位图元/蒙版**。空白图的 dHash **恒为 0**，会被判成"★★★ strong duplicate"——这不是复用，是**哈希对平坦图没有定义**。本机实测（2026-12-05）：Nature 论文第 5 页两个图元 std=0.0、各只有 1 个灰阶、3.5 KB，dHash/aHash 全为 0，两图其实都是白板。
- **G1.c**：`panel_split` 会把**一张连续图纵切成相邻窄条**。实测（2026-12-08，COP1/Cell）：Fig 3B 热图被切成三列 124 px 宽、幼苗照片被切成两行，ORB 在相邻切片间给 55–78 matches、`kp=273–421`，看起来像"变换复用"，实际是同一张图共享边缘纹理。G2 强制灰区补跑 ORB，结果 150 对里 135 对 `kp<50` 作废、5 对命中**全部**是切片伪影 → 202 秒买回 0 条有效证据。**过滤必须前置到 G2 之前**，事后靠人工降级不算门禁生效。
- **G1.d**：两个越域场景。① **整图级 ORB**：7 张结构完全不同的主图，`--max-dim 1024` + `max_features=500` 把逐图 kp 全部截到上限 500，21 对里 9 对（43%）★★★，匹配的是拼版共享的版式/白底/字体，不是图像内容。② **channel_check 适用域**：182 个面板里 136 个被贴 `blue+green`，包括箱线图、示意图、WB、热图——G/B 阈值只在荧光显微图上有意义，对非荧光面板给标签等于噪声。R-IMG-05 原 `gates: []` 且 `outputs_to: findings`，是本轮最危险的一处。

**触发条件**：`image.duplicate` / `image.geometric` / `image.local_region` / `image.channel_mislabel` 任一次执行；
`G1.c` 额外在 **G2 生成 `pending_orb` 队列之前**执行，`G1.d` 在**决定 `outputs_to` 之前**执行。

**动作**
1. 逐图算 kp 与平坦度，落 ledger：`evidence.kp`（int）、`evidence.flatness_std`（float）、`evidence.flatness_levels`（int）；
2. 从 stdout 逐行抓 `kp=(\d+)`，得到 `{文件名: kp}`；
3. `kp < 50` → 该图的 **ORB 结果**作废：不得引用 `matches`、不得引用 `orient`、不得用"0 matches"支持"无复用"；
4. `std < 3` 或 `levels < 5` → 该图的 **dHash/aHash 结果一并作废**（空白图的 0 距离没有信息量），写 `candidates[]`，`note: "FLAT-IMAGE / NO-DISCRIMINATIVE-POWER"`；
5. `50 ≤ kp < 150` → 允许出结论，但 `defense.cannot_answer` 必须追加"该图 kp=N 偏低，弱纹理可能导致漏检"；
6. 所有 kp / std / levels 都必须落 ledger，报告【实测】折叠里原样展示；
7. `G1.c` 命中 → 该图对**不进 `pending_orb` 队列**，写 `candidates[]`，`source: "kp_guard"`，`note: "SAME-SOURCE-ADJACENT / 同一连续图的相邻切片"`；
8. `G1.d` 命中 → 标 `KP-SATURATED` 或 `OUT-OF-DOMAIN`，**该工具输出不得进 `findings[]`**；`evidence.guard_status` 落 ledger，lint 第 4 条会拦。

**边界（2026-12-05 回归后两次修正，必须照此执行）**

判别力守卫约束的是**对应工具**，不是"这张图什么都不能说"。同一对图若另有**不依赖该工具的独立定量证据**，仍可出 finding，但必须同时满足：

- `evidence.kp_status`（或 `flat_status`）= `NO-DISCRIMINATIVE-POWER`；
- `skill.tool` 不是被废掉的那个工具（如 `image_dup_orb.py`）；
- `evidence` 里**不出现**被废工具的输出（`orient` / `matches`）；
- `details.kp_note` 写明"该工具对此图无判别力"。

反例（本机实测）：第 5 页两个图元 dHash=0、逐像素差 0，但两图 `std=0`（纯白）。这时**连 dHash 也不能用**——正确做法是判 `FLAT-IMAGE`，转人工确认"这是不是占位图元"。我第一版判成"疑似同一图像重复嵌入"，是假阳性，已撤回。

**反例**
- ❌ "0 matches → 无复用"（kp=0 时这个推理完全无效）
- ❌ "dHash=0 → 同一张图"（空白图、纯色图、大面积单色背景都给 0）
- ❌ "EXIT=0 → 通过"（`image_dup.py` **恒**返回 0；`image_dup_orb.py` 只在有 flag 时返回 1）
- ❌ 只看组内最小 kp，不看逐图 kp（一张 381 一张 0，取小组最小值得 0 就会误杀整组）
- ❌ "整图级 ORB 9 对 ★★★ → 有复用"（7 张无关主图共享版式，kp 全被截到 500 上限；43% 假阳性）
- ❌ "channel_check 说 136 个面板 blue+green → 通道错标"（多数是箱线图/示意图，越域）
- ❌ "相邻热图列 78 matches 是复用"（同一张连续图被纵切，G1.c 必须前置拦掉）

**落地命令**

```bash
# 脚本路径不要写死：按 references/paths.yaml 的 asset id 解析出真实路径
#   IA.image_dup_orb → image_dup_orb 脚本（在外部 skill 里，不在本包内）
# 下面用 $ORB 代指解析出的路径（$DUP 同理 = IA.image_dup）
ORB="${ORB:-<解析得到的 image_dup_orb 脚本路径>}"

# 1) 先跑一遍，落原始输出（不要只留 grep 结果，报告要贴全文）
python "$ORB" fig2A.png fig5C.png \
    --strong 30 --weak 12 > "$RUN/orb_fig2A_fig5C.txt" 2>&1

# 2) kp 守卫：逐图抓，任一 <50 就出局
python - "$RUN/orb_fig2A_fig5C.txt" <<'PY'
import re, sys
txt = open(sys.argv[1], encoding="utf-8", errors="replace").read()
kp = {m.group(1): int(m.group(2))
      for m in re.finditer(r"(\S+\.(?:png|jpg|jpeg|tif|tiff))\s+kp=(\d+)", txt, re.I)}
bad = {k: v for k, v in kp.items() if v < 50}
print("kp:", kp)
if bad:
    print("NO-DISCRIMINATIVE-POWER:", bad, "→ 这些图的 ORB 结果作废，转人工")
    sys.exit(3)
PY

# 3) 平坦度守卫：dHash 之前先跑，空白图直接出局（否则 dHash 恒为 0）
python - "$RUN/panels" <<'PY'
import sys, pathlib
from PIL import Image
import numpy as np
for p in sorted(pathlib.Path(sys.argv[1]).glob("*.png")):
    a = np.asarray(Image.open(p).convert("L")).astype(float)
    std, levels = a.std(), len(np.unique(a.astype(np.uint8)))
    if std < 3 or levels < 5:
        print(f"FLAT-IMAGE: {p.name} std={std:.2f} levels={levels} → dHash/aHash 结果作废")
PY
```

> 说明：kp 抓取用"文件名 + kp=" 配对，不用行号，因为脚本会先打印逐图清单再打印配对表。
> 平坦度阈值 3 / 5 是保守取值，不是标定结果：std=0 的纯白图必须拦，接近 3 的图宁可疑勿放。

---

## G1.c · 同源相邻切片过滤（2026-12-08 新增）

**判定式**：候选图对 `(a, b)` 满足以下任一条 → 标 `SAME-SOURCE-ADJACENT`，**不进 G2 的 ORB 队列**：

| 条件 | 判据 | 依据 |
|---|---|---|
| 同父图且坐标相邻 | `a.parent_figure == b.parent_figure` 且 x、y 两轴间隙均 ≤ `2·min_gutter_px + 2`（默认 14 px） | `panel_split` 标称 gutter=6，但实测相邻面板间隙可达 9 px（幼苗两行）；阈值取 2 倍 gutter + 容差才兜得住 |
| 极端窄条 | 任一切片 `max(w,h)/min(w,h) > 8` | 热图列 124×1172、幼苗行 998×77 都是纵切产物 |
| 同父图小图元 | 两块长边都 ≤ 200 px | 实测 dHash 有 **5 对 <16 的 ★★★ 强候选**（3/5/9/14/15），全是 Fig 3 内重复的刻度/图例小条（51×195、65×63 等），不是跨图复用 |

`panel_split` 的输出文件名自带坐标（`Fig3_p6_panel_027_y59-1231_x1416-1540.png`），父图与边界可直接从文件名解析，不需要额外元数据：
`parent_figure = Fig3_p6`，`x=(1416,1540)`，`y=(59,1231)`。

**动作**：`scripts/run_tool.py filter-adjacent --pairs <pairs.txt> --out <filtered.json>` 一次性输出
`keep[]` / `dropped[]`，`dropped[]` 逐条给 `reason`。`keep[]` 才交给 G2。
**喂给它的队列必须包含 `dHash<16` 的强候选**，不只是 `16–60` 灰区——强候选原先直接进
`findings[]`，比灰区更危险；实测 5 对 ★★★ 全是同图小图元，一条都不该进报告。
**不许**：先把 150 对全跑完 ORB 再人工把 5 对命中降级——那不是门禁，是事后补救，且浪费 202 秒并触发工具层 120 s 超时。

**反例**：❌ "Fig3_027 / Fig3_028 有 78 matches、orient=mirror，疑似复用" —— 两栏是同一张热图被纵切出的相邻条纹，相位连续，不构成复用。

---

## G1.d · 适用域与 kp 饱和守卫（2026-12-08 新增，2026-12-09 收紧）

**判定式 A（KP-SATURATED）**：逐图 `kp >= max_features`（默认 500）→ ORB 特征被 `--max-dim` / `nfeatures` 截断，
`matches` 不再单调反映内容重合度。**该次 ORB 结果作废**，标 `KP-SATURATED`，整图级比较尤其必查。
实测：7 张主图逐图 kp 全为 500（上限），21 对里 9 对 ★★★，全部为假阳性。

**判定式 B（OUT-OF-DOMAIN）**：`channel_check` 的 G/B 阈值只在**荧光显微图**上校准（Wang Ping Fig 2f 单例）。
非荧光面板（箱线图 / 示意图 / WB / 热图 / 照片）→ 标 `OUT-OF-DOMAIN`，分类标签**不得进 `findings[]`**。
四道粗筛任一不过即判越域：

| 道 | 判据 | 拦什么 |
|---|---|---|
| 1 尺度 | `min(w,h) >= 80` | 140×57 这类条带/切片 |
| 2 形状 | `max(w,h)/min(w,h) <= 4` | 长条视野、纵切产物 |
| 3 背景 | 暗像素（灰度<60）占比 `>= 20%` | **平板照片 / 示意图 / 彩色照片**（酵母平板实测 dark_ratio=0.0） |
| 4 通道 | 三通道均值差 `spread >= 25`（15–25 标 `WEAK`） | 中性色图（箱线图、灰度图、WB） |

第 3 道是 v1.3 补的：v1.2 只看 spread 与尺寸，把 Fig3C 的酵母平板（-LW+X-α-Gal，spread 25.95）
判成了 FLUORESCENCE。荧光显微图背景接近黑，平板/示意图背景是亮的——这一条比 spread 更能区分。
拿不准一律 `OUT-OF-DOMAIN`（宁可错杀）。

**并且**：`R-IMG-05` 的 `outputs_to` 已降为 `candidates_only`。域判定是颜色启发式，再准也可能错；
让标签只进 `candidates[]`，就不赌判据不出错。

**动作**：`scripts/run_tool.py guard-domain --panels <dir> --out <domain.json>` 输出
`{panel: FLUORESCENCE|WEAK|OUT-OF-DOMAIN|UNKNOWN}`；`guard-kp --stdout <orb.txt> --max-features 500`
输出饱和图清单。两个结果都写进 `ledger.slot_status[].evidence_ref` 或 `candidates[].note`。

**关联改动**：`R-IMG-02.never` 增加"整图级（未经 panel_split）ORB 不作复用证据"；
`R-IMG-05.gates` 由 `[]` 改为 `[G1, G1d]`，`outputs_to` 改为 `candidates_only`，并加适用域前置条件。

---

## G2 · 灰区升级

**判定式**：`16 ≤ dHash ≤ 60` 的图对，**必须**有一条对应的 ORB 记录；没有 = 本次输出无效。

**为什么**：dHash 对旋转/翻转全漏（同图 rot90=107、flipH=135、rot180=125）；16–60 这一段既不够"强候选"也不够"独立"，是唯一还能救回来的区间。`>60` 也不等于清白。

**触发条件**：`image.duplicate` 出结果后。

**动作**
1. 解析 `image_dup.py` 表格，取 `dHash` 列；
2. 对每对 `16 ≤ d ≤ 60`，**先过 G1.c 同源相邻切片过滤**，被拦的写 `candidates[]`；剩下的才登记 `pending_orb`；
3. 逐对跑 ORB（推荐 `scripts/run_tool.py orb-batch --resume`，一次加载特征、可断点续跑），结果写回同一 finding 的 `evidence.orb`；
4. lint 检查：`pending_orb` 里每一对都能在 ledger 找到 `slot: image.geometric` 的记录，缺一条就 FAIL；
5. `d > 60` 的图对，若人工判断"视觉上可疑"，同样跑 ORB，并在 `never` 里注明"dHash>60 不构成清白证明"。

**反例**
- ❌ "dHash 都在 60 以上，图片没问题"——同图旋转就是 107。
- ❌ 只对"看起来像"的跑 ORB——那就是人工目测在当过滤器，等于没有门禁。

**落地命令**

```bash
# $DUP = image_dup 脚本路径、$ORB = image_dup_orb 脚本路径（asset id 见 references/paths.yaml）
DUP="${DUP:-<解析得到的 image_dup 脚本路径>}"
ORB="${ORB:-<解析得到的 image_dup_orb 脚本路径>}"

# dHash 全比 → 取灰区 → 逐对 ORB（示例为两两）
python "$DUP" "$RUN"/panels/*.png > "$RUN/dhash_pairs.txt"
awk 'NR>2 && $3>=16 && $3<=60 {print $1, $2, $3}' "$RUN/dhash_pairs.txt" > "$RUN/gray_pairs.txt"
while read -r a b d; do
  python "$ORB" "$RUN/panels/$a" "$RUN/panels/$b" \
      --strong 30 --weak 12 | tail -n +3
done < "$RUN/gray_pairs.txt"
```

**`matches` 不是对称度量（2026-12-09 实测）**

`image_dup_orb.py:match_pair` 用 `knnMatch(des_a, des_b)`，**以第一个参数为查询**。
同一对图 (kp148, kp3)：正向 56 matches，反向 0。`orb-batch` 按文件名排序传图，
所以单次运行的 `matches` 取决于命名顺序——同一批数据改个文件名就换个结论。

- `orb-batch` **默认双向**（正序 + 逆序各跑一次，取 max），`--one-way` 可关闭；
- 单向结果只能写「不少于 N」，不能写「只有 N」；
- 报告里写 matches 必须同时写两侧 kp（kp 低的一侧说明匹配是噪声凑出来的）。

**域判据的方向验证（合成样本，2026-12-09）**

| 样本 | dark_ratio | spread | 判定 |
|---|---|---|---|
| 荧光风（黑底 + 绿通道亮斑，合成） | **0.859** | 36.0 | FLUORESCENCE ✅ |
| 平板风（米白底 + 彩色菌落，合成） | **0.000** | 25.9 | OUT-OF-DOMAIN ✅ |
| 真实荧光图 × 4（Wikimedia，CC BY） | 0.322–0.971 | 16.0–116.4 | 3 FLUORESCENCE / 1 WEAK / **0 OUT** ✅ |

**边界样本（合成，2026-12-09）**

| 样本 | dark_ratio | spread | 判定 | 说明 |
|---|---|---|---|---|
| 明场叠加（亮底 + 灰细胞轮廓） | 0.000 | 6.6 | OUT-OF-DOMAIN | 正确：明场不是荧光 |
| 弱荧光（幅度 45/255） | 1.000 | 8.1 | OUT-OF-DOMAIN | **已知代价**：信号太弱，`channel_check` 本就测不出 G/B 差异 |
| 中等荧光（幅度 110/255） | 0.981 | 21.0 | WEAK | 待人工确认，不自动作废也不放行 |
| 强荧光（幅度 220/255） | 0.827 | 43.2 | FLUORESCENCE | 正常放行 |

判定随信号强度**单调变化**（OUT → WEAK → FLUORESCENCE），没有乱杀。弱荧光被判 OUT 不是误判，
是「这个工具对弱信号本来就无效」的诚实记录；`reason` 里会写明 `spread 8.1 < 15`，读者能看见边界。

合成样本的 spread 几乎相同（36.0 vs 25.9），**只有 dark_ratio 能分开**——这解释了为什么 v1.2
只看 spread 会把酵母平板判成荧光：不是阈值松，是判据维度不够。真实样本证明阈值 0.20 没有误杀
（真实荧光图最低 0.322，平板 0.000）。

---

## G3 · 双数组隔离

**判定式**：`candidates[]` 与 `findings[]` **物理分离**，且 `findings[]` 每条的 `evidence_level ≥ L2` 且 `quant` 非空。

| 数组 | 允许装什么 | 禁止装什么 |
|---|---|---|
| `candidates[]` | L1 / L1ᵖ / `manual_checklist` 产出 / 前置筛查圈出的图号 / kp<50 被剔除的图 | 任何带分值的配对 |
| `findings[]` | L2+，且 `quant` 里至少一项是"数值 + 阈值" | 任何 `evidence_level: L1` 的条目 |

**判定式落地**：`len([f for f in findings if f.evidence_level == "L1" or not f.quant]) == 0`，否则**本次输出无效**（不是这条 finding 无效，是整份作废）。

**为什么是"整份作废"而不是"删掉那条"**：L1 进了 findings，说明调度层没有把"候选"和"证据"分开，那么其他 finding 的等级同样不可信。

**反例**
- ❌ 把 geng 的"这图看着可疑"直接写成 finding（那是 L1ᵖ，只能进 candidates）。
- ❌ 给某条 finding 补一句"目测也像"来凑 `quant`——`quant` 必须是脚本产出的数值，不是形容词。

---

## G4 · 等级不升格

**判定式**：`status: 确认` ⇒ `upgrade_basis ∈ {repeat_source, author_admitted, raw_metadata}` 且附证据指针。

**触发条件**：写报告前。

**动作**
1. 扫所有 `findings[].status`；
2. 命中 `确认` 的，检查 `upgrade_basis` 三选一 + `upgrade_evidence` 非空；
3. 任一缺失 → 改回 `疑似`，并在 `lint` 里记一条"已降级"；
4. `report-lite` 版额外检查：出现"确认/造假/篡改"等定性词而对应 finding 非 L3 → 直接 FAIL（见 `redlines.md` 第 6 条）。

**反例**
- ❌ "ORB 381 matches，可以确认是同一张图"——381 只支持"高度重合"，`确认` 需要三种情形之一。
- ❌ "作者没回应，所以确认"——沉默不是证据。

---

## G5 · 调用级状态（2026-12-09 新增）

**为什么单独一条**：G1–G4 管的是"结果能不能用"，G5 管的是"这次调用到底跑没跑成"。
两者混在一起，就会出现最危险的一种报告——**把"没跑成"写成"没命中"**。

**判定式**：每次外部脚本调用产出一个 `status`，五态之一：

| status | 触发条件 | 含义 | 允许写"无命中"吗 |
|---|---|---|---|
| `OK` | 有 kp 行 / 有配对行，无加载失败 | 跑成了 | 可以 |
| `PARTIAL` | 部分图加载失败，或 `coverage.missing > 0` | 跑了一部分 | **不可以** |
| `LOAD_FAILED` | stdout 含 `could not load ... (cv2.imread returned None)` | 图没读进来 | **不可以** |
| `NO_INPUT` | stdout 里没有任何 kp 行 | 守卫无输入 | **不可以** |
| `UNPARSED-DOMINANT` | 坐标解析失败占比 > `max_unparsed_ratio`（0.5） | G1.c 等于没跑 | **不可以** |

**三个真实成因（都是 2026-12-09 实测，不是预防性提醒）**

1. **非 ASCII 路径**：Windows 下 `cv2.imread("C:/.../任务1-打假/...png")` 返回 `None`，
   `image_dup_orb.py` 只往 stderr 写一行 `could not load`，然后 **exit 0**、打印空表。
   → `run_tool.py` 检测到非 ASCII 目录会先复制到 `%TEMP%/pf_ascii_*` 再跑，跑完清理。
2. **跨块漏配**：`orb-batch` 按图分块，每块单独调脚本，跨块的目标对从不比较。
   → 分块后按 `coverage.missing` 补跑；`missing > 0` 退出码 3，不许当阴性。
3. **阈值以下无输出**：ORB 只打印 `>= weak` 的配对，低于阈值的对根本不在 stdout 里。
   → "比较过"必须由调用入参记录（`mark_compared`），不能从输出反推；
   否则 89 对真阴性会被误报成"未比较"（v1.2 修复前就踩了这个坑）。

**动作**

1. 每次调用后把 `status` 写进 `evidence.tool_status`；
2. `status != OK` → 该 slot 标 `PARTIAL`，`slot_status[].reason` 写明是哪种失败；
3. 修完路径 / 命名后**重跑**，不许拿失败那次的结果出报告；
4. `run_tool.py` 退出码：`0` 完成无 flag / `1` 有 flag / `2` 输入或加载失败 / `3` 守卫拦下或不完整。

**反例**

- ❌ "ORB 输出 0 行，说明没有复用"——先看 `status`；`LOAD_FAILED` 下的 0 行什么都不是。
- ❌ "90 对灰区全阴性"——先看 `coverage.missing`；跨块漏配的 57 对根本没比过。

---

## 门禁与模式的对应

| 模式 | G1 | G2 | G3 | G4 | G5 | 说明 |
|---|---|---|---|---|---|---|
| `quick` | 必过 | 单点可比时必过（只比一对也要过） | 必过 | 必过 | 必过 | 只出 1 张 issue card，但守卫一条不少 |
| `full` | 必过 | 必过（全量灰区） | 必过 | 必过 | 必过 | 唯一允许 `--yes` 自动装环境的模式 |
| `defense` | 必过 | 只对"对方指出的那一处"过 | 必过 | 必过 | 必过 | 路由方向是反的：先看指控，再选能出"差异量化"的工具 |

**任何模式下，五条门禁的失败都是"整份输出无效"，没有"部分通过"。**
`G1.c` / `G1.d` 是 G1 的组成部分，**三种模式一律必过**：`quick` 只比一对也要先判是不是同源相邻切片，
`defense` 对方指的那一张整图也要先查 kp 饱和。
`G5` 更靠前：调用本身没跑成时，G1–G4 判的都是一份空结果。

---

## 附 · 本机命令陷阱（四条都是实测踩过的，不是预防性提醒）

| # | 现象 | 原因 | 正确写法 |
|---|---|---|---|
| 1 | bash 里写的 `/tmp/x`，Python 找不到 | Git Bash 把 `/tmp` 映射到 `C:/Users/<u>/AppData/Local/Temp`；Python 的 `Path("/tmp")` 是 `C:/tmp` | 交叉调用时用 `cygpath -m /tmp/x` 取 Windows 形式，或全程写 Windows 绝对路径 |
| 2 | `while read p; do pdfimages -f "$p" ...; done` 一个文件都不出，且不报错 | Python 写出的文本默认 CRLF，`read` 带回 `\r`，`-f "1\r"` 静默失败 | `tr -d '\r' < list.txt \| while read -r p; do ...; done` |
| 3 | `cmd \| tee out.txt; echo $?` 永远是 0 | `$?` 是管道最后一个命令（tee）的退出码 | 用 `${PIPESTATUS[0]}`，或先重定向再 `cat` |
| 4 | 灰区 150 对逐对起 CLI，第 94 对被 120 s 超时 SIGTERM | ORB 每对都重新加载 cv2 与图片；累积 202 s | `scripts/run_tool.py orb-batch --resume`，进程内复用特征 + 断点续跑；并把 G1.c 过滤前置，队列本身就变短 |
| 5 | ORB 在中文目录下「0 命中」且 exit 0 | `cv2.imread` 读不了非 ASCII 路径，返回 None 只写 stderr，脚本继续跑空表 | 用 `run_tool.py orb-batch`（自动暂存到 `%TEMP%`）；直接调脚本时先把图复制到纯 ASCII 目录，并用 `parse-orb` 检查 `LOAD_FAILED` |
| 6 | 分块 ORB 报「全部无命中」 | 跨块的目标对从未比较，`missing` 被静默当成 0 | 看 `coverage.missing`；v1.2 已自动补漏，`missing > 0` 退出码 3 |
| 7 | `pdftotext -bbox` 写中文目录报 `I/O Error`、exit 2 | poppler 在 Windows 下对非 ASCII 输出路径支持差（与 cv2 同源） | run_dir 一律纯 ASCII；`run_tool.py` 的暂存只覆盖 cv2，覆盖不到 poppler |

第 3 条直接关系到 G1：`image_dup_orb.py` 有 flag 时返回 1，但加了 `| tee` 就看不到。**退出码不可信，只读 stdout**——这条本来就是门禁的立场，现在有了机器层面的第二个理由。
第 4 条是 G1.c 的执行理由：不是"跑慢点也能忍"，而是长队列会在无头调度里直接被超时杀掉、且失败点难以续跑。
