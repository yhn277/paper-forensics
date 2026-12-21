# issue-card · {{CARD_ID}}

> `quick` 模式只出这一张卡。一句话、一条证据、三段 defense，不多写。
> 语体：R2（证据挂载）与 R3（评价词后置）必守；R1/R4/R5 可从简。

---

## 一句话

**{{CLAIM}}**

## 定位

| 项 | 值 |
|---|---|
| 图/表 | {{FIGURE}} |
| 面板 | {{PANEL}} |
| 页码 | {{PAGE}} |
| 证据等级 | {{EVIDENCE_LEVEL}}（{{EVIDENCE_LEVEL_MEANING}}） |
| 严重度 | {{SEVERITY}} |

## 定量证据

| 指标 | 数值 | 阈值 | 说明 |
|---|---|---|---|
{{QUANT_ROWS}}

## 用了什么

- **skill**：{{SKILL_NAME}} · `{{TOOL_NAME}}`
- **路径**：`{{TOOL_PATH}}`
- **命令**：`{{COMMAND}}`
- **它做了什么**：{{WHAT_IT_DID}}
- **为什么算疑点**：{{WHY_SUSPICIOUS}}

## defense 三段

| 段 | 内容 |
|---|---|
| 作者最可能说 | {{EXPECTED_REBUTTAL}} |
| 我拿什么顶住 | {{HOLD_WITH}} |
| 我在哪失效 | {{CANNOT_ANSWER}} |

## 状态

**{{STATUS}}**{{UPGRADE_NOTE}}

---

## 你可以这样复查

所需材料 {{REVIEW_MATERIALS}}

{{REVIEW_STEPS}}

判断边界 {{REVIEW_DECISION}}

<!-- 生成规则：
     1. CLAIM 必须含图号/单元格 + 动词 + 对象，例："Fig 2A 左图与 Fig 5C 右图经水平翻转后高度重合"。
     2. QUANT_ROWS 至少一行；没有定量证据就不许出卡，改出 candidates 清单。
     3. STATUS 只能是"疑似"或"确认"；写"确认"必须在 UPGRADE_NOTE 里写明三种升格情形之一。
     4. 不许出现"确认造假/篡改"，除非拿齐原始数据（见 evidence-grading.md 第三节）。
-->
