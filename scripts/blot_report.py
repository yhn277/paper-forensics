"""Attach L1 image candidates, quantitative checks and unresolved mappings."""

import json


def attach(led, root):
    path = root / "work" / "blot.json"
    if not path.is_file():
        return
    data = json.loads(path.read_text("utf8"))
    for bucket in ("candidates", "data_tables"):
        led[bucket] = [x for x in led.get(bucket, []) if x.get("source") != "blot"]
    strips = {r["id"]: r for r in data["mapping"]["strips"]}

    def source(name):
        obj = strips[name]
        where = obj["file"]
        if obj.get("page"):
            where += f" 第 {obj['page']} 页"
        if obj.get("index") is not None:
            where += f" 图像索引 {obj['index']}"
        return f"{name} · {where}"

    located = sum(t["status"] == "LOCATED" for t in data["traces"])
    summary = f"泳道扫描 {data['status']}。比较 {data['compared']} 对，跳过 {len(data['skipped'])} 对，待复核 {len(data['hits'])} 对。发表图定位 {located}/{len(data['traces'])}。"
    led["blot_summary"] = summary
    gaps = [str(k) + " · " + str(v) for k, v in data["gaps"]]
    if data["skipped"]:
        gaps.append("跳过的泳道及原因见 work/blot.json")
    led["data_tables"].append(
        dict(
            source="blot",
            claim=summary,
            note="。".join(gaps),
            review=dict(
                materials="未裁剪扫描件、原始曝光和泳道顺序表",
                steps=gaps or ["核对同胶复用、标注、背景和图像方向。"],
                decision="定位成功只说明图像相容。未覆盖的区域仍需原件。",
            ),
        )
    )
    for t in data["traces"]:
        if "box" not in t:
            continue
        name = t["id"]
        led["data_tables"].append(
            dict(
                source="blot",
                claim=f"{name} · 回溯 {t['status']} · 相关系数 {t['ncc']:.3f} · {t['flip']} · 参考框 {t['box']}",
                review=dict(
                    materials=source(name),
                    steps=[
                        f"对照发表区域 {strips[name]['published']['box']}，检查泳道顺序、尺寸和原图边界。"
                    ],
                    decision="候选位置有歧义时请求制图记录，不判为错配。",
                ),
            )
        )
    groups = {}
    for hit in data["hits"]:
        groups.setdefault((hit["a"], hit["b"]), []).append(hit)
    for j, items in enumerate(groups.values(), 1):
        item = max(items, key=lambda x: x["score"])
        other = "、".join(f"{x['lanes'][0]} ↔ {x['lanes'][1]}" for x in items)
        if len(items) > 20:
            other = "完整配对清单见 work/blot.json"
        rendered = any(
            strips[item[k]]["file"].lower().endswith(".pdf")
            and strips[item[k]].get("index") is None
            for k in "ab"
        )
        label = "整页渲染，先核对原像素" if rendered else "泳道相似"

        caps = [
            f"{source(item[k])} · 第 {item['lanes'][i]} 道 · {item['boxes'][i]}"
            for i, k in enumerate("ab")
        ]
        led["candidates"].append(
            dict(
                source="blot",
                slot="image.duplicate",
                id=f"WB-{j:04}",
                evidence_level="L1",
                images=[dict(path=p, caption=c) for p, c in zip(item["images"], caps)],
                note=f"{label} · {len(items)} 对，展示得分最高的一对 · 灰度相关 {item['raw']:.3f} · 细节相关 {item['texture']:.3f} · 错位后相关性降幅 {item['peak_drop']:.3f} · {item['flip']} × {item['scale']}",
                review=dict(
                    materials=" ↔ ".join(caps),
                    steps=[
                        "待复核泳道序号（左 ↔ 右）" + other,
                        "按原坐标核查两条泳道及周围背景，排除共用对照和重复曝光。",
                        "对照未裁剪底片、样本键与制图记录，确认是否披露复用。",
                    ],
                    decision="仅为相似线索，不能单独认定造假。",
                ),
            )
        )
    for q in data["density"]:
        m = next(x for x in data["mapping"]["density"] if x["id"] == q["id"])
        led["data_tables"].append(
            dict(
                source="blot",
                claim=f"{q['id']} · 灰度核对 {q['status']} · 超出容差 {q['outside']}",
                headers=["单元格", "灰度复算", "源表值"],
                rows=[
                    [o["cell"], round(x, 6), y]
                    for o, x, y in zip(m["observations"], q["computed"], q["reported"])
                ],
                review=dict(
                    materials=m["file"] + " / " + m["sheet"],
                    steps=[
                        str(m["basis"]),
                        f"核实线性曝光、背景框、归一化与绝对容差 {m['tolerance']}。",
                    ],
                    decision="只有复现相同定量口径后才评估偏差。",
                ),
            )
        )
