# 四条硬门禁 · 可执行判定

> 这四条**不可协商**：任何一条不满足，本次输出无效（不是"降级"，是"作废"）。
> 每条的写法：判定式 → 触发条件 → 动作 → 反例 → 落地命令。
> 门禁由 `scripts/render_report.py` 的 lint 复核（见 `redlines.md`），不靠"我记得检查了"。

约定：`$PF` = 本 skill 根目录，`$IA` = `paths.yaml` 里 `roots.IA`，`$RUN` = 本次运行目录。

---

## G1 · 判别力守卫（kp + 平坦度）

**判定式**：一张图要进入 `image.*` 比对，必须同时过两道判别力检查；任一道不过，**对应工具的结论作废**。

| 检查 | 判据 | 不过时标 |
|---|---|---|
| **G1.a 纹理**（管 ORB） | 逐图 `kp ≥ 50` | `NO-DISCRIMINATIVE-POWER` |
| **G1.b 平坦度**（管 dHash/aHash） | 灰度 `std ≥ 3` 且灰阶数 `≥ 5` | `FLAT-IMAGE / NO-DISCRIMINATIVE-POWER` |

**为什么是硬门禁**：

- **G1.a**：两张**内容完全相同**的低纹理图，ORB 输出 `kp=0`、0 matches、`EXIT=0`（#A-1，`01-打假卷.md` §2.2）。退出码 0 与"扫过、没问题"无法区分。
- **G1.b**：PDF 里常有**纯白占位图元/蒙版**。空白图的 dHash **恒为 0**，会被判成"★★★ strong duplicate"——这不是复用，是**哈希对平坦图没有定义**。本机实测（2026-12-05）：Nature 论文第 5 页两个图元 std=0.0、各只有 1 个灰阶、3.5 KB，dHash/aHash 全为 0，两图其实都是白板。

**触发条件**：`image.duplicate` / `image.geometric` / `image.local_region` / `image.channel_mislabel` 任一次执行。

**动作**
1. 逐图算 kp 与平坦度，落 ledger：`evidence.kp`（int）、`evidence.flatness_std`（float）、`evidence.flatness_levels`（int）；
2. 从 stdout 逐行抓 `kp=(\d+)`，得到 `{文件名: kp}`；
3. `kp < 50` → 该图的 **ORB 结果**作废：不得引用 `matches`、不得引用 `orient`、不得用"0 matches"支持"无复用"；
4. `std < 3` 或 `levels < 5` → 该图的 **dHash/aHash 结果一并作废**（空白图的 0 距离没有信息量），写 `candidates[]`，`note: "FLAT-IMAGE / NO-DISCRIMINATIVE-POWER"`；
5. `50 ≤ kp < 150` → 允许出结论，但 `defense.cannot_answer` 必须追加"该图 kp=N 偏低，弱纹理可能导致漏检"；
6. 所有 kp / std / levels 都必须落 ledger，报告【实测】折叠里原样展示。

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

**落地命令**

```bash
# 1) 先跑一遍，落原始输出（不要只留 grep 结果，报告要贴全文）
python "$IA/forensics_tools/image_dup_orb.py" fig2A.png fig5C.png \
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

## G2 · 灰区升级

**判定式**：`16 ≤ dHash ≤ 60` 的图对，**必须**有一条对应的 ORB 记录；没有 = 本次输出无效。

**为什么**：dHash 对旋转/翻转全漏（同图 rot90=107、flipH=135、rot180=125）；16–60 这一段既不够"强候选"也不够"独立"，是唯一还能救回来的区间。`>60` 也不等于清白。

**触发条件**：`image.duplicate` 出结果后。

**动作**
1. 解析 `image_dup.py` 表格，取 `dHash` 列；
2. 对每对 `16 ≤ d ≤ 60`，登记 `pending_orb`；
3. 逐对跑 ORB，结果写回同一 finding 的 `evidence.orb`；
4. lint 检查：`pending_orb` 里每一对都能在 ledger 找到 `slot: image.geometric` 的记录，缺一条就 FAIL；
5. `d > 60` 的图对，若人工判断"视觉上可疑"，同样跑 ORB，并在 `never` 里注明"dHash>60 不构成清白证明"。

**反例**
- ❌ "dHash 都在 60 以上，图片没问题"——同图旋转就是 107。
- ❌ 只对"看起来像"的跑 ORB——那就是人工目测在当过滤器，等于没有门禁。

**落地命令**

```bash
# dHash 全比 → 取灰区 → 逐对 ORB（示例为两两）
python "$IA/forensics_tools/image_dup.py" "$RUN"/panels/*.png > "$RUN/dhash_pairs.txt"
awk 'NR>2 && $3>=16 && $3<=60 {print $1, $2, $3}' "$RUN/dhash_pairs.txt" > "$RUN/gray_pairs.txt"
while read -r a b d; do
  python "$IA/forensics_tools/image_dup_orb.py" "$RUN/panels/$a" "$RUN/panels/$b" \
      --strong 30 --weak 12 | tail -n +3
done < "$RUN/gray_pairs.txt"
```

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

## 门禁与模式的对应

| 模式 | G1 | G2 | G3 | G4 | 说明 |
|---|---|---|---|---|---|
| `quick` | 必过 | 单点可比时必过（只比一对也要过） | 必过 | 必过 | 只出 1 张 issue card，但守卫一条不少 |
| `full` | 必过 | 必过（全量灰区） | 必过 | 必过 | 唯一允许 `--yes` 自动装环境的模式 |
| `defense` | 必过 | 只对"对方指出的那一处"过 | 必过 | 必过 | 路由方向是反的：先看指控，再选能出"差异量化"的工具 |

**任何模式下，四条门禁的失败都是"整份输出无效"，没有"部分通过"。**

---

## 附 · 本机命令陷阱（三条都是实测踩过的，不是预防性提醒）

| # | 现象 | 原因 | 正确写法 |
|---|---|---|---|
| 1 | bash 里写的 `/tmp/x`，Python 找不到 | Git Bash 把 `/tmp` 映射到 `C:/Users/<u>/AppData/Local/Temp`；Python 的 `Path("/tmp")` 是 `C:/tmp` | 交叉调用时用 `cygpath -m /tmp/x` 取 Windows 形式，或全程写 Windows 绝对路径 |
| 2 | `while read p; do pdfimages -f "$p" ...; done` 一个文件都不出，且不报错 | Python 写出的文本默认 CRLF，`read` 带回 `\r`，`-f "1\r"` 静默失败 | `tr -d '\r' < list.txt \| while read -r p; do ...; done` |
| 3 | `cmd \| tee out.txt; echo $?` 永远是 0 | `$?` 是管道最后一个命令（tee）的退出码 | 用 `${PIPESTATUS[0]}`，或先重定向再 `cat` |

第 3 条直接关系到 G1：`image_dup_orb.py` 有 flag 时返回 1，但加了 `| tee` 就看不到。**退出码不可信，只读 stdout**——这条本来就是门禁的立场，现在有了机器层面的第二个理由。
