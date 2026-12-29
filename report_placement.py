"""Interactive, offline placement comparison generated from measured trials."""
import json
from math import log1p
from pathlib import Path
from statistics import median

from report import CSS
from report_commits import table

CASES = {
    "communities": ("계좌 그룹 내 송금", "128개 계좌를 8개 그룹으로 나눴습니다. 각 에이전트는 약 95%를 자기 그룹 안에서 보내고, 나머지는 다른 그룹으로 보냅니다."),
    "cross": ("이웃 파티션으로 송금", "기존 배치에서는 두 계좌 쌍을 번갈아 쓸 때마다 이웃 파티션까지 잠가야 합니다. 각 에이전트가 사용하는 계좌는 서로 다릅니다."),
    "aliases": ("독립 송금의 잠금 경합", "이미 모든 송금이 한 파티션 안에서 끝납니다. 서로 다른 계좌를 쓰는 에이전트가 같은 파티션 잠금을 두고 경쟁하는 경우입니다."),
    "fan_in": ("한 계좌에 집중 입금", "수취 계좌가 같아 모든 입금이 한 파티션을 거칩니다. 병합 후 한 묶음에서 필요한 잠금 수도 확인합니다."),
    "mixed": ("16개 계좌 무작위 송금", "출금·입금할 계좌를 무작위로 선택합니다. 거절된 요청도 잠금을 잡으므로 교차 요청과 승인된 교차 송금을 따로 집계합니다."),
    "drift": ("접근 패턴 급변", "계좌 그룹 내 송금과 같은 과거 기록을 사용했습니다. 이후 에이전트가 담당하는 계좌가 기존 번호 배치에 유리하게 바뀌는 불리한 조건을 만들었습니다."),
}
PLAN = {"edges":"거래 빈도에 따라 묶기", "streams":"에이전트별로 묶기", "modulo":"기존 배치 유지"}
SCOPE = {"requests_s":"입력부터 응답까지", "kernel_s":"커밋 구간", "ready_to_read_s":"첫 전체 조회까지"}
STYLE = """
main{max-width:980px}header{color:var(--green)}.filters{display:flex;gap:14px;flex-wrap:wrap;margin:26px 0 12px}
.filters label{display:flex;align-items:center;gap:10px}select{padding:8px 13px}
.lead{padding-bottom:24px}.lead p{max-width:570px}.lead small{color:#94f0cd;margin-bottom:4px}
.ratio{white-space:nowrap}.ratio.down{color:#ffbb80}.data{display:grid;grid-template-columns:repeat(3,1fr);
border-bottom:1px solid var(--rule)}.data>div{padding:17px 25px;border-right:1px solid var(--rule)}
.data>div:last-child{border:0}.data b{font-size:21px;letter-spacing:-.035em}
.maps{display:grid;grid-template-columns:1fr 1fr;gap:30px;margin:14px auto;max-width:740px}
.map{text-align:center;min-width:0}.tiles{margin:5px auto;display:grid;grid-template-columns:repeat(9,1fr);gap:3px;align-items:center}
.tiles span{font-size:12px;color:var(--muted)}.tile{aspect-ratio:1;border-radius:3px;cursor:pointer;padding:0;border:0}
.tile:is(:focus-visible,:hover){outline:2px solid var(--ink);outline-offset:0}.readout{text-align:center;min-height:26px;background:#f0f5f3;border-radius:6px;color:var(--ink);padding:7px}
.key{display:inline-block;height:10px;width:10px;border-radius:2px;margin:0 4px 0 8px}
.map-title{display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap;align-items:baseline}.map-title h3{margin:0}
.info{padding:14px 16px;border-left:3px solid #1c947c;background:#edf7f2;margin:0 0 17px}.scroll{margin:8px 0 12px}
.detail{padding-top:0}td{text-align:right}details{margin:12px 0}.list{font-size:13px;white-space:normal;word-break:normal;text-align:left}
small{font-size:13px}footer{padding:15px 0;border-top:1px solid #a2b4af}footer p{font-size:14px}
[hidden]{display:none!important}
@media(max-width:680px){.filters{gap:10px}.filters label{width:100%;justify-content:space-between}.filters select{width:70%;font-size:14px}
.data{display:block;padding:10px 14px}.data>div{display:flex;align-items:baseline;justify-content:space-between;padding:4px 0;border:0}
.data b{font-size:16px}.maps{gap:10px}.map b{font-size:13px}.tiles{gap:2px}.tiles span{font-size:10px}
.map small{font-size:11px}.pad{padding:18px 13px}.detail{padding-top:0}.ratio{font-size:31px}.ratio span{font-size:12px}
td,th{padding:7px 6px}header{letter-spacing:0}.map-title small{font-size:12px}.readout{font-size:12px}}
"""


def heatmap(label, row, maximum, mode):
    bits = ['<span>↘</span>'] + [f'<span>{i}</span>' for i in range(8)]
    routes = mode == "routes"
    for i, counts in enumerate(row[mode]):
        bits.append(f'<span>{i}</span>')
        for j, count in enumerate(counts):
            color = ("0,119,98" if i == j else "196,86,21") if routes else "30,97,140"
            alpha = .2+.8*log1p(count)/log1p(maximum)
            bg = f'rgba({color},{alpha:.3f})' if count else "#eef2f1"
            source = f"P{i}" if routes else f"에이전트 {i}"
            text = f'{label} · {source} → P{j} · {count:,}건'
            bits.append(f'<button type="button" class="tile" aria-label="{text}" style="background:{bg}"></button>')
    active = sum(v>0 for line in row[mode] for v in line)
    caption = (f'파티션 간 요청 {row["cross_requests"]/row["requests"]:.1%}' if routes
               else f'인당 평균 {active/len(row[mode]):.1f}개 파티션')
    return f"""<div class="map"><b>{label}</b><div class="tiles">{''.join(bits)}</div>
    <small>{caption}</small></div>"""


def panel(case, data):
    a, b = (data["summary"][k] for k in ("modulo","auto"))
    layout = data["placements"]["auto"]
    base = layout["scores"]["modulo"]["check"]
    candidate = layout["scores"][layout["candidate"]]["check"]
    first = {k: median((row["compile_ns"] + row["duration_ns"])/1e6 for row in rows)
             for k, rows in data["runs"].items()}
    selection = PLAN[layout["algorithm"]]
    if layout["reason"] == "more_group_locks":
        decision = (f'검증 표본에서 병합 후 예상 잠금 횟수가 {base["group_locks"]:,}회에서 '
                    f'{candidate["group_locks"]:,}회로 늘어 후보를 제외했습니다.')
    elif layout["algorithm"] == "modulo":
        decision = "검증 표본에서 교체 기준을 충족하지 못했습니다."
    else:
        decision = (f'{len(layout["slots"])}개 계좌 중 {layout["moved"]}개의 소유 파티션이 달라졌습니다. '
                    f'한 파티션에 최대 {layout["candidate_capacity"]}개를 배치했습니다.')
    if layout["algorithm"] == "modulo":
        decision += " 두 방식의 물리적 배치가 같으므로 처리량 차이는 측정 변동입니다."
    if case == "drift":
        decision += " 설치 후 재배치는 하지 않았습니다. 과거의 접근 관계가 유지되지 않은 결과입니다."
    parts = ""
    for k, name in SCOPE.items():
        delta = b[k]/a[k]-1
        scale = f"{b[k]/a[k]:.2f}배" if k=="kernel_s" else f"{delta*100:+.1f}%"
        wins = sum(x[k] > y[k] for x,y in zip(data["runs"]["auto"],data["runs"]["modulo"]))
        parts += f"""<div data-scope="{k}" hidden>
        <div class="lead"><div><small>{selection}　·　회당 {a["requests"]:,}건</small>
        <h2>{CASES[case][0]}</h2><p>{CASES[case][1]}</p></div>
        <div class="ratio {'down' if delta < 0 else ''}">{scale}<span>{name} 처리량</span></div></div>
        <div class="data"><div><small>파티션 간 요청</small><b>{a["cross_requests"]:,} → {b["cross_requests"]:,}</b></div>
        <div><small>계좌 잠금 경합</small><b>{a["blocked"]:,} → {b["blocked"]:,}</b></div>
        <div><small>초당 요청 수</small><b>{a[k]:,.0f} → {b[k]:,.0f}</b></div></div>
        <small style="padding:10px 16px 0">기존 → 자동　·　{len(data["orders"])}회 중 자동 방식이 {wins}회 더 빨랐습니다.</small></div>"""
    def maps(mode):
        peak = max(max(row) for stat in (a,b) for row in stat[mode])
        return heatmap("기존 배치",a,peak,mode)+heatmap("자동 선택",b,peak,mode)

    metrics = [("파티션 간 요청","cross_requests"), ("파티션 간 승인","cross_committed"), ("전체 승인","committed"),
               ("전체 거절","rejected"), ("계좌 잠금 획득","acquisitions"), ("계좌 잠금 경합","blocked"),
               ("요청당 계좌 대기 (ns)","wait_per_request_ns"), ("요청당 ID 대기 (ns)","id_ns"),
               ("초당 요청 · 커밋 구간","kernel_s"), ("초당 요청 · 입력~응답","requests_s"),
               ("초당 요청 · 첫 조회까지","ready_to_read_s")]
    def value(stat, key):
        return stat["id_wait"]/stat["requests"] if key=="id_ns" else stat[key]
    evidence = [[label]+[f'{value(row, key):,.0f}' for row in (a,b)] for label,key in metrics]
    per_run = [[str(i+1)]+[f'{r[k]:,.0f}' for k in ("requests_s","kernel_s") for r in pair]
               for i,pair in enumerate(zip(data["runs"]["modulo"],data["runs"]["auto"]))]
    ids = [[str(key) for key, p in layout["slots"] if p==i] for i in range(8)]
    directory = "".join(f'<p class="list"><b>P{i}</b>　{", ".join(group) or "비어 있음"}</p>' for i,group in enumerate(ids))
    return f"""<section class="case" data-case="{case}" hidden>{parts}
    <div class="pad"><div data-mode="routes"><div class="map-title"><h3>파티션 간 송금 경로</h3>
    <small><i class="key" style="background:#007762"></i>같은 파티션
    <i class="key" style="background:#c45615"></i>다른 파티션</small></div>
    <small>행은 출금, 열은 입금 파티션입니다. 진한 칸일수록 요청이 많습니다.</small>
    <div class="maps">{maps("routes")}</div></div>
    <div data-mode="workers" hidden><div class="map-title"><h3>에이전트별 파티션 접근</h3></div>
    <small>행은 에이전트, 열은 파티션입니다. 해당 파티션을 거쳐야 하는 요청 수를 나타냅니다. 두 파티션에 걸친 요청은 양쪽에 포함됩니다.</small>
    <div class="maps">{maps("workers")}</div></div>
    <div class="readout" aria-live="polite">칸을 선택하면 해당 경로의 요청 수를 볼 수 있습니다.</div></div>
    <div class="pad detail"><p class="info">{decision}</p>
    <h3>실측값 비교</h3>{table(["항목","기존","자동"],evidence)}
    <small>배치 계획 생성에 {b["compile_ns"]/1e6:.2f} ms가 걸렸습니다. 위 처리량에서는 이 일회성 비용을 제외했습니다.
    각 회차에서 계획 생성과 입력부터 응답까지의 시간을 합친 중앙값은 기존 {first["modulo"]:.2f} ms, 자동 {first["auto"]:.2f} ms입니다.</small>
    <details><summary>회차별 초당 요청 수</summary>{table(["회차","기존 응답","자동 응답","기존 커밋 구간","자동 커밋 구간"],per_run)}</details>
    <details><summary>컴파일러가 선택한 계좌 배치</summary>{directory}</details></div></section>"""


def render(report, dest):
    options = lambda d: "".join(f'<option value="{k}">{v}</option>' for k,v in d.items())
    panels = "".join(panel(k,report["cases"][k]) for k in CASES)
    trials = [r for data in report["cases"].values() for rows in data["runs"].values() for r in rows]
    dest.write_text(f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>VDB · 접근 관계와 물리적 배치</title><style>{CSS}{STYLE}</style><main>
<header><strong>VDB / 06</strong><span>접근 관계 기반 자동 배치</span></header>
<h1>함께 송금하는 계좌를 어디에 둘까?</h1>
<p>에이전트 {report["agents"]}명의 과거 요청 {report["samples"]*report["agents"]:,}건으로 배치를 정한 뒤 별도의 송금 요청을 실행했습니다. 두 방식 모두 파티션은 8개이고 최대 32건씩 병합합니다.</p>
<div class="filters"><label>송금 유형<select id="case">{options({k:v[0] for k,v in CASES.items()})}</select></label>
<label>측정 범위<select id="scope">{options(SCOPE)}</select></label>
<label>비교 그림<select id="mode"><option value="routes">송금 경로</option><option value="workers">에이전트별 접근</option></select></label></div>{panels}
<footer><small>각 열은 {report["trials"]}회 중앙값입니다. 계좌 잠금 경합은 잠금을 즉시 얻지 못한 횟수입니다. 한 요청이 여러 잠금을 잡거나 여러 요청이 잠금을 공유할 수 있습니다.</small>
<p>총 {len(trials)}회 · {sum(r["requests"] for r in trials):,}건 검산 · 인메모리 DB</p>
<small>커밋 구간은 네이티브 실행을, 입력부터 응답까지는 Python 변환과 동기화까지 포함합니다. 첫 전체 조회에는 이력 반영 시간도 포함합니다. 측정 중 배치를 바꾸지 않았습니다.</small></footer>
</main><script>
const get=id=>document.getElementById(id);
function show(){{
  document.querySelectorAll('.case').forEach(s=>s.hidden=s.dataset.case!==get('case').value);
  document.querySelectorAll('[data-mode]').forEach(s=>s.hidden=s.dataset.mode!==get('mode').value);
  document.querySelectorAll('.readout').forEach(s=>s.textContent='칸을 선택하면 해당 경로의 요청 수를 볼 수 있습니다.');
  document.querySelectorAll('[data-scope]').forEach(s=>s.hidden=s.dataset.scope!==get('scope').value);
}}
document.querySelectorAll('select').forEach(s=>s.onchange=show);
for(const el of document.querySelectorAll('.tile')){{
 const display=()=>el.closest('.case').querySelector('.readout').textContent=el.getAttribute('aria-label');
 el.onclick=el.onfocus=el.onmouseenter=display;
}}
show();
</script></html>""")


if __name__ == "__main__":
    path = Path(__file__).resolve().parent/"results/placement.json"
    render(json.loads(path.read_text()), path.with_suffix(".html"))
