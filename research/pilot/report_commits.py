"""Offline comparison of partition counts, folding and observation boundaries."""
import json
from html import escape
from pathlib import Path

from report import CSS

CASE = {
    "independent": ("독립 계좌", "각 에이전트가 서로 다른 파티션 안에서 송금합니다. 두 계좌 쌍을 번갈아 써서 변화량이 병합되지 않습니다."),
    "cross": ("파티션 간 송금", "계좌는 겹치지 않지만 매번 이웃한 두 파티션을 잠급니다. 한쪽 파티션을 기다리는 동안 다른 쪽도 점유할 수 있습니다."),
    "fan_in": ("수취인 공유", "서로 다른 출금 계좌에서 한 계좌로 보냅니다. 모든 커밋이 수취인 파티션을 거치므로 입금액을 합쳐 쓰기 횟수를 줄입니다."),
    "fan_out": ("출금 계좌 공유", "여러 수취인에게 한 계좌에서 보냅니다. 누적 출금액을 감당할 수 있는지 확인하고 진행 중인 묶음의 변화량을 합칩니다."),
    "mixed": ("16개 계좌 혼합", "방향과 금액이 다른 송금을 고정된 난수 시드로 생성합니다. 실행 순서에 따라 승인과 거절 건수가 달라질 수 있습니다."),
}
SCOPE = {
    "kernel_s": ("커밋 구간", "입력 변환을 마친 첫 스레드가 네이티브 함수에 진입한 순간부터 마지막 함수의 작업이 끝날 때까지 측정했습니다."),
    "requests_s": ("입력부터 응답까지", "Python 입력 검사, 네이티브 호출, 단계 간 동기화와 응답 생성을 포함합니다. 기존 Python 엔진은 요청을 하나씩 처리합니다."),
    "ready_to_read_s": ("첫 전체 조회까지", "모든 응답을 만든 뒤 처음 계좌 전체를 조회할 때까지 측정했습니다. 네이티브 이력을 조회용 데이터에 반영하는 시간도 포함합니다."),
}
NAMES = {"global": "전역 잠금", "two": "2개", "four": "4개", "striped": "8개", "merge": "8개 + 병합",
         "previous": "이전 Python"}
STYLE = """
main{max-width:1000px}header{color:var(--green)}h1{letter-spacing:-.05em}.intro{max-width:760px}
.filters{display:flex;gap:14px;flex-wrap:wrap;margin:23px 0 12px}
.filters label{display:flex;align-items:center;gap:10px}select{padding:8px 14px}
.lead{padding-bottom:24px}.lead small{color:#94f0cd}.lead h2{margin:4px 0}.ratio{white-space:nowrap}
.compare{display:grid;grid-template-columns:100px 1fr 105px;align-items:center;gap:14px;margin:11px 0;font-size:14px}
.compare b{text-align:right;font-size:17px}.track{height:16px;border-radius:3px;background:#eef2f2}
.fill{height:100%;background:#97aeb7;border-radius:3px}.striped .fill{background:#256484}.merge .fill{background:var(--green)}
.previous .fill{background:#bc885d}.merge b{color:var(--green)}.striped b{color:#256484}
h2.part{margin:26px 0 10px}.foot{margin:8px 0 16px}small{font-size:13px}.note{margin:10px 0 16px}
.num{display:flex;gap:10px;margin:18px 0 12px;padding:15px;background:#e9f5ef;border-radius:6px}
.num div{flex:1}.num b{display:block;color:var(--green);font-size:22px}
.tag{padding:7px 13px;border-left:3px solid var(--green);margin-bottom:20px;background:#ecf8f3}
td{text-align:right}thead th{font-weight:650}.scroll{margin:6px 0 10px}details{margin-bottom:6px}
[hidden]{display:none!important}footer{border-top:1px solid #b7cbc5;padding:18px 0}
@media(max-width:620px){.filters{gap:10px}.filters label{width:100%;justify-content:space-between}
.filters select{width:71%;font-size:14px}.compare{grid-template-columns:72px 1fr 76px;gap:7px;font-size:12px}
.compare b{font-size:14px}.pad{padding:19px 12px}.num{padding:10px;gap:6px}.num b{font-size:17px}
.num small{font-size:11px}.ratio{font-size:30px}.ratio span{font-size:12px}td,th{padding:7px 5px}
header{letter-spacing:0}.tag{font-size:13px}.lead small{font-size:12px}}
"""


def table(headers, rows):
    head = "".join(f"<td>{v}</td>" for v in headers[1:])
    body = "".join("<tr><th>"+r[0]+"</th>"+"".join(f"<td>{v}</td>" for v in r[1:])+"</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr><th>{headers[0]}</th>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def panel(case, result):
    data = result["summary"]
    g, s, m = (data[k] for k in ("global", "striped", "merge"))
    # Compare unmerged partitions for layouts where folding is inapplicable.
    focus = "striped" if case in ("independent", "cross") else "merge"
    target = data[focus]
    views = ""
    for scope, (scope_name, note) in SCOPE.items():
        labels = [k for k in NAMES if k in data and scope in data[k]]
        maximum = max(data[k][scope] for k in labels)
        bars = ""
        for key in labels:
            v = data[key][scope]
            bars += f'<div class="compare {key}"><span>{NAMES[key]}</span><div class="track"><div class="fill" style="width:{100*v/maximum:.3f}%"></div></div><b>{v:,.0f}</b></div>'
        speed = target[scope] / g[scope]
        trials = list(zip(*(result["runs"][k] for k in ("global", "striped", "merge"))))
        rows = [[f"{i+1}회"]+[f"{item[scope]:,.0f}" for item in batch] for i,batch in enumerate(trials)]
        views += f"""<div class="view" data-scope="{scope}" hidden>
        <div class="lead"><div><small>회당 {g["requests"]:,}건　·　{len(trials)}회 중앙값</small>
        <h2>{CASE[case][0]}</h2><p>{CASE[case][1]}</p></div>
        <div class="ratio">{speed:.2f}배<span>전역 잠금 대비 {NAMES[focus]}</span></div></div>
        <div class="pad"><p class="tag">{note}</p><h3>{scope_name}<em>초당 요청 수</em></h3>{bars}
        <p class="note">전역 잠금과 파티션별 비교는 같은 C++ 엔진에서 측정했습니다. 이전 Python과의 차이에는 언어, 일괄 호출, 저장 구조의 효과도 포함됩니다.</p>
        <details><summary>회차별 처리량 보기</summary>{table(["회차","전역","8개","8개 + 병합"],rows)}</details></div></div>"""
    for v in (g,s,m):
        v["id_wait_per_request"] = v["id_wait"]/v["requests"]
    metrics = [
        ("계좌 잠금 대기 / 요청", "wait_per_request_ns", ",.0f", " ns"),
        ("요청 ID 잠금 대기 / 요청¹", "id_wait_per_request", ",.0f", " ns"),
        ("계좌 잠금 경합 횟수", "blocked", ",", ""), ("동시 점유 최대치", "peak", ",", "개"),
        ("둘 이상 겹친 시간 비중", "overlap", ".1%", ""),
        ("커밋 묶음", "groups", ",", ""), ("여러 파티션을 잠근 묶음", "multi", ",", ""),
        ("잔액 쓰기", "writes", ",", "회"), ("승인", "commits", ",", "건"),
        ("거절", "rejected", ",", "건"), ("커밋 구간 초당 승인", "commits_s", ",.0f", "건"),
    ]
    detail = [[label]+[format(v[key], fmt)+unit for v in (g,s,m)] for label,key,fmt,unit in metrics]
    return f"""<section class="case" data-case="{case}" hidden>{views}
    <div class="pad" style="border-top:1px solid var(--rule)"><h3>커밋 중 실제로 일어난 일</h3>
    {table(["측정 항목","전역","8개","8개 + 병합"],detail)}
    <small>점유 시간은 필요한 계좌 잠금을 모두 획득한 뒤 잔액과 영수증을 반영할 때까지입니다. 하나 이상 점유한 시간 중 둘 이상이 겹친 비중을 구했습니다. 잠금 대기는 즉시 획득하지 못한 경우만 측정했습니다. ¹ ID 대기는 전체 대기 시간의 중앙값을 요청 수로 나눈 값입니다.</small>
    </div></section>"""


def render(report, dest):
    def options(items):
        return "".join(f'<option value="{k}">{v[0]}</option>' for k, v in items.items())
    panels = "".join(panel(key, data) for key,data in report["cases"].items())
    runs = [r for data in report["cases"].values() for samples in data["runs"].values() for r in samples]
    verify = sum(r["requests"] for r in runs)
    dest.write_text(f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>VDB · 커밋 병렬화 실험</title><style>{CSS}{STYLE}</style>
<main><header><strong>VDB / 05</strong><span>파티션 잠금과 변화량 병합</span></header>
<h1>전역 커밋 잠금을 풀면 얼마나 빨라질까?</h1>
<p class="intro">에이전트 {report['agents']}명이 같은 입력을 여러 방식으로 송금했습니다. 측정 범위를 바꾸면 커밋 단계의 속도 향상이 실제 요청 처리량에 얼마나 반영되는지 확인할 수 있습니다.</p>
<div class="filters"><label>송금 유형<select id="case">{options(CASE)}</select></label>
<label>측정 범위<select id="scope">{options(SCOPE)}</select></label></div>
<div aria-live="polite">{panels}</div>
<h2 class="part">병합해도 영수증은 건별로 남습니다</h2>
<section class="pad"><p>예제에서 0원인 계좌에 30원, 50원, 100원을 차례로 입금합니다. 승인 순서대로 영수증을 만들고, 실제 수취 잔액에는 합계를 한 번 기록합니다.</p>
<div class="num"><div><small>첫 번째 영수증</small><b>30원</b></div><div><small>두 번째 영수증</small><b>80원</b></div>
<div><small>세 번째 영수증</small><b>180원</b></div></div>
<small>병합은 한 번에 제출한 요청 중 같은 수취인이나 같은 출금 계좌를 공유하는 연속 구간에 적용합니다. 최대 32건까지 묶으며 실제 금액과 가용액을 검사합니다.</small></section>
<footer><p class="foot">총 {len(runs):,}회 실행 · {verify:,}건 검산 · 인메모리 원장</p>
<small>각 측정값은 열별 중앙값입니다. 일반 송금의 최종 잔액을 비교했고, 혼합 송금은 각 실행의 승인과 거절을 해당 순서로 검산했습니다. 데이터 입력과 계획 컴파일, 최종 감사는 속도 측정에서 제외했습니다. 파일 동기화 및 분산 통신은 포함하지 않습니다.</small>
<small>Python {report['python']}　·　Z3 {report['z3']}　·　{escape(report['compiler'])}</small></footer></main>
<script>
const pick = id => document.getElementById(id);
function update(){{
  for(const el of document.querySelectorAll('.case')) el.hidden=el.dataset.case!==pick('case').value;
  for(const el of document.querySelectorAll('.view')) el.hidden=el.dataset.scope!==pick('scope').value;
}}
for(const el of document.querySelectorAll('select'))el.onchange=update;
update();
</script></html>""")


if __name__ == "__main__":
    path = Path(__file__).resolve().parent / "results/commits.json"
    render(json.loads(path.read_text()), path.with_suffix(".html"))
