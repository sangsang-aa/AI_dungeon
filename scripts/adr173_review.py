"""Render the verified ADR-173 report as a standalone Chinese review."""
import argparse
from hashlib import sha256
from html import escape
import json
from pathlib import Path

ARMS = {"inherit": "继承方向", "independent": "独立八向"}
MODES = {"train": "训练", "det": "确定性评估", "sample": "随机评估"}
STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f3f6f8;color:#182e41;font:15px/1.68 system-ui,"Microsoft Yahei",sans-serif}
main{max-width:1120px;margin:auto;padding:32px 18px 68px}h1{font-size:clamp(24px,4vw,34px);margin:8px 0}
h2{font-size:19px;margin:25px 0 5px}h3{font-size:16px}p{max-width:870px;margin:8px 0 15px}
small{color:#176761;font-weight:700;letter-spacing:.05em}section,details{background:#fff;border:1px solid #dce5ed;
border-radius:12px;padding:15px 18px;margin:12px 0;overflow:auto}summary{cursor:pointer;font-weight:700}
table{width:100%;font-variant-numeric:tabular-nums;border-collapse:collapse;white-space:nowrap}
td,th{padding:8px;text-align:right;border-bottom:1px solid #e3ebf1}td:first-child,th:first-child{text-align:left}
th{color:#486178;font-size:13px}tr:hover td{background:#f4f9fc}
.bar{display:flex;overflow:hidden;border-radius:5px;height:18px;background:#edf2f7;margin-top:4px}
i{display:inline-block;width:12px;height:12px;border-radius:2px;margin-right:6px}.bar i{height:100%;margin:0}
.gate{background:#506784}.spread{background:#e6ad51}.selected{background:#1f897b}
strong{color:#065d58}a{color:#12606d}footer{color:#486178;font-size:13px;margin-top:24px}
"""


def table(headers, rows):
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>"+"".join(f"<td>{escape(str(v))}</td>" for v in row)+"</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def line(name, s):
    return [name, s["hint"], s["hint_roll"], s["starts"], s["threatened"], s["idle"], s["crossed"],
            s["matched"], s["effective"], s["contacts"], s["stop_hits"], s["damage"]]


def render(folder):
    source = folder/"run/final.json"
    records = json.loads(source.read_text(encoding="utf8"))
    report = json.loads((folder/"report.json").read_text(encoding="utf8"))
    if report["source"] != sha256(source.read_bytes()).hexdigest() or len(records) != 24:
        raise ValueError("Inconsistent source")
    before = json.loads((folder/"before.json").read_text(encoding="utf8"))
    arms = report["arms"]
    page = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<title>双红实机 · 翻滚方向对照</title><style>'+STYLE+'</style><main>',
            '<small>ADR-173　/　双红固定房　/　24 局</small><h1>翻滚方向从零学习，能主动穿弹吗？</h1>',
            '<p>两组冻结同一份步行策略。继承组沿用旧翻滚方向概率，独立组从每向 12.5% 起步。每组训练 8 局，冻结后确定性和随机各 2 局，每局上限 30 游戏秒。</p>',
            '<section><h2>关闭探索后的表现</h2>']
    highlights = []
    for arm, label in ARMS.items():
        item = arms[arm]
        d, s = item["det"], item["sample"]
        highlights.append([label, "通过" if item["candidate"] else "未通过", f'{d["full"]+s["full"]}/4',
                           d["effective"], s["effective"], d["damage"]+s["damage"],
                           d["contacts"]+s["contacts"], d["stop_hits"]+s["stop_hits"]])
    page.append(table(["方案", "行为初筛", "满时", "确定性有效", "随机有效", "失血", "接触", "停步受伤"], highlights))
    page.append('</section><section><h2>有相交提示时，为什么没有滚？</h2>'
                '<p>只看确定性评估里可选方向的提示帧。提示只代表有一条路径可能遇弹，继续走也可能安全。</p>'
                '<i class="gate"></i>起滚总概率不够　<i class="spread"></i>八向分摊后落后　<i class="selected"></i>选滚')
    for arm, label in ARMS.items():
        decisions = arms[arm]["decisions"].values()
        counts = [sum(d[k] for d in decisions) for k in ("gate", "spread", "selected")]
        total = sum(counts)
        page.append(f'<h3>{label} · {total} 帧　{" / ".join(map(str, counts))}</h3><div class="bar">')
        for cls, count in zip(("gate", "spread", "selected"), counts):
            page.append(f'<i class="{cls}" style="width:{100*count/max(total,1):.5f}%"></i>')
        page.append('</div>')
    page.append('</section><h2>逐局核对</h2><p>展开任一组查看每局。提示与提示起滚按动作前画面计数，威胁以实际起滚回执为准。有效要求匹配同一威胁弹并通过完整安全窗口。</p>')
    labels = ["方案", "提示", "提示起滚", "起滚", "威胁", "空滚", "穿弹", "匹配", "有效", "接触", "停步受伤", "失血"]
    for mode in ("det", "sample", "train"):
        page.append(f'<section><h3>{MODES[mode]}</h3>')
        page.append(table(labels, [line(label, arms[arm][mode]) for arm, label in ARMS.items()]))
        for arm, label in ARMS.items():
            rows = [line(k.split("/")[1], r["stats"]) for k, r in records.items() if k.startswith(arm+"/"+mode)]
            page.append(f'<details><summary>{label} · {len(rows)} 局</summary>'+table(["局次"]+labels[1:], rows)+'</details>')
        page.append('</section>')
    page.append('<section><h2>同一批历史画面上的变化</h2><p>只读推理，1,727 个无方向锁画面。首选方向占比是已决定翻滚时，八个方向中最高概率的平均值。</p>')
    rows = []
    for arm, label in ARMS.items():
        for when, data in (("初始", before[arm]), ("末次", report["fixed"][arm])):
            rows.append([label+" · "+when, f'{data["top_direction_mean"]:.3%}', data["rolls"],
                         data["threat"]["rolls"], data["threat"]["stops"], data["quiet"]["rolls"]])
    page.append(table(["策略", "首选方向占比", "选滚", "威胁选滚 / 45", "威胁停步 / 45", "无威胁选滚 / 1635"], rows))
    page.append('</section><footer>固定房的样本有限，软重置不保证两组弹幕相同。'
                '<a href="report.json">汇总数据</a> · <a href="run/final.json">逐局数据</a></footer></main></html>')
    return "\n".join(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    html = render(args.folder)
    with args.output.open("x", encoding="utf8") as f:
        f.write(html)
