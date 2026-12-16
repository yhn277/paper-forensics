"""Offline presentation for pdf_screen. All PDF-derived text is escaped."""
import base64
import io
from html import escape
from PIL import Image


def thumb(path):
    with Image.open(path) as im:
        im.thumbnail((600, 440))
        data = io.BytesIO()
        im.convert('RGB').save(data, 'JPEG', quality=90)
    return '<img alt="页面裁图" src="data:image/jpeg;base64,' + base64.b64encode(data.getvalue()).decode() + '">'


def render(meta, root):
    pages, scan = meta['pages'], meta['scan']
    labels = {s for p in pages for s in p['captions']}
    crops = sum(p['crops'] for p in pages)
    def join(values):
        return escape(' · '.join(values)) or '—'
    body = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Paper Forensics | PDF 初筛</title><style>
body{margin:3em auto;max-width:940px;padding:0 5%;font:16px/1.75 system-ui,"Microsoft YaHei";color:#193448}
h1,h2{line-height:1.35}h2{margin-top:1.6em;border-top:2px solid #14766f;padding-top:.65em}
b,strong,small{color:#076c63}aside{background:#edf6f5;padding:1em 1.4em;border-left:4px solid #14766f}
table{border-collapse:collapse;width:100%;font-size:.9em}td,th{padding:.45em;text-align:left;border-bottom:1px solid #d5e2e4}
th{background:#edf6f5}tr,figure,aside{break-inside:avoid}img{max-width:100%;max-height:430px}
figure{margin:1em 0}code,td{overflow-wrap:anywhere}section{display:grid;grid-template-columns:1fr 1fr;gap:1em}
@media(max-width:600px){section{display:block}table{font-size:12px}}@media print{body{margin:0;font-size:11pt}}
</style><body><small>PAPER FORENSICS　 /　 LOCAL SCREEN　 /　 1.9.1</small>
<h1>PDF 初筛记录</h1>''']
    body.append(f'<aside>共 {len(pages)} 页，识别 {len(labels)} 个不同图注编号，裁出 {crops} 个区域。仅做局部筛查，不能据此判断研究诚信或排除其他问题。</aside>')
    body.append('<h2>跨页图像比对</h2>')
    if scan:
        body.append(f'''<p>{scan["n_panels"]} 块通过筛选，完成 {scan["n_pairs"]:,} 对跨页整块比较。
包含搜索排队 {scan["contain_queued"]} 对，其中 {scan["contain_tested"]} 对至少有一个有效尺度。
共 {scan["total_hits"]} 条候选，省略 {scan["omitted"]} 条。候选仅代表相似性。</p>''')
        for hit in scan['hits']:
            body.append(f'<b>{escape(hit["kind"])} · NCC {hit["ncc"]}</b><section>')
            for side in ('a','b'):
                a = hit[side]
                body.append(f'<figure>{thumb(root/a["path"])}<figcaption>PDF {a["page"]} · {escape(a["box"])}</figcaption></figure>')
            body.append('</section>')
    else:
        body.append(f'<aside>图像比较未完成，退出码 {meta["exit_code"]}。请检查 screen.json。</aside>')
    body.append('''<p>PDFium 按 300 dpi 渲染整页，再依栅格对象的边界裁图。坐标以页面左上角为原点，单位为像素。跳过旋转页和非零页框原点，嵌套层数上限 12。裁图可能是整版、图标或局部，不能直接当作生物学面板。</p>
<p>短边至少 32 px，灰度标准差至少 5，平均梯度能量至少 4。整块缩至 32 × 32，相关阈值 0.94。包含搜索按面积启发式选取部分配对，面积比至少 1.6，五档宽度，相关阈值 0.96，窗口标准差至少 5。同页、纯矢量图和未搜索的尺度均可能漏检。</p>
<h2>图注与提及页</h2>只取英文 Figure / Fig. 后首个编号。范围、并列编号、子面板以及语义对应关系需人工核对。提及可来自其他图注。''')
    body.append(f'<p>提及但未识别到图注　{join(meta["unmatched"])}<br>有图注但未识别到直接提及　{join(meta["no_direct_mention"])}</p>')
    body.append('<table><tr><th>编号<th>图注所在 PDF 页<th>直接提及所在 PDF 页</tr>')
    for label in sorted(labels, key=lambda x: (x.startswith('S'), int(x.lstrip('S')))):
        loc = [join([str(p['page']) for p in pages if label in p[key]]) for key in ('captions','mentions')]
        body.append(f'<tr><td>{escape(label)}<td>{loc[0]}<td>{loc[1]}</tr>')
    body.append('</table><h2>逐页记录</h2><table><tr><th>PDF 页<th>字符<th>栅格对象<th>裁图<th>GEO 编号或跳过原因</tr>')
    for p in pages:
        msg = '页面几何未支持' if p.get('geometry_skipped') else join(p['accessions'])
        body.append(f'<tr><td>{p["page"]}<td>{p["chars"]}<td>{p["objects"]}<td>{p["crops"]}<td>{msg}</tr>')
    body.append('</table><p>PDF SHA-256　<code>'+meta['sha256']+'</code></p></body></html>')
    return ''.join(body)
