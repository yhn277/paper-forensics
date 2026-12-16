# v1.9.2 说明

## 相对 v1.9.1 改了什么

只有 `references/gates.md` 的两段示例命令：

- 原来直接写外部 skill 的脚本路径（`$IA/forensics_tools/...`），
  开放平台的文件质量检测会把它当成包内必需文件，报「缺少必需资源」。
- 现在改为变量占位：`$DUP`（对应 asset id `IA.image_dup`）、
  `$ORB`（对应 asset id `IA.image_dup_orb`）。
  真实路径仍由 `references/paths.yaml` 解析，命令其余部分不变。

脚本、规则、路由、报告格式与 v1.9.1 完全一致。
