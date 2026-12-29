"""Offline, self-contained report for paired cutovers and live traffic."""
import json
from pathlib import Path
from statistics import median

from report import CSS
from report_commits import table

BASE = Path(__file__).resolve().parent/"results"
CASES = dict(drift="계좌 번호별로 재편", reshuffle="무작위 재편", stable="그룹 유지")
STYLE = """
main{max-width:1000px}header{color:var(--green)}.selector{justify-content:start;gap:20px}
.lead{padding-bottom:26px}.lead small{color:#a4edcf}.lead h2{margin:6px 0}
.ratio{white-space:nowrap}.down{color:#ffba85}h3{margin:0 0 8px}.pad{padding:22px 26px}
.grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:24px;padding:22px 26px;border-bottom:1px solid var(--rule)}
.grid b{font-size:21px;letter-spacing:-.04em}.layout{display:grid;grid-template-columns:repeat(8,1fr);gap:4px;margin:15px 0}
.layout span{background:#e3f3ed;color:#115546;padding:10px 0;border-radius:5px;text-align:center;font-weight:650}
.layout .pin{background:#ffe6c7;color:#7e4614}.layout .other{background:#eaf0f5;color:#436170}
.scroll{margin:10px auto}.scroll table{font-size:14px}.scroll td{padding:8px 10px}
.details{padding-top:0}details{margin-top:16px;margin-bottom:0}.small{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.small h3{margin:0}select{margin-left:10px;padding:7px 12px}.caption{color:var(--muted);margin:10px 0}
.twin{display:grid;grid-template-columns:1fr 1fr;gap:32px;margin:15px 0}
.barline{display:grid;grid-template-columns:49px 1fr 79px;gap:6px;margin-top:8px;align-items:center;font-size:14px}.barline b{text-align:right}
.rail{height:15px;background:#eff3f4}.rail div{height:100%;background:#8699a6}.rail .local{background:#007963}
.audit{background:#e3f2ec;border-color:#bcdcca}footer{border-top:1px solid #a2b4af;padding-top:10px;font-size:14px}
[hidden]{display:none!important}
@media(max-width:750px){.lead,.pad{padding:18px 14px}.grid,.twin{grid-template-columns:1fr;gap:12px}
.grid{padding:14px}.grid>div{display:flex;align-items:baseline;justify-content:space-between;gap:4px;flex-wrap:wrap}.grid b{font-size:16px}
.scroll td,.scroll th{font-size:12px;padding:7px 6px}.selector{align-items:start;gap:10px}.ratio{font-size:33px}.layout{gap:2px;font-size:12px}
header{letter-spacing:0}header span{text-align:right}select{font-size:14px}h3{font-size:16px}.small{gap:5px}}
"""


def ratio(a,b):
    return f"{100*(b/a-1):+.1f}%"


def bars(label, a,b):
    inner = ""
    for name,v in (("전역",a),("단계별",b)):
        inner += f"""<div class="barline">{name}<div class="rail"><div class="{'local' if name=='단계별' else ''}"
        style="width:{v/max(a,b,1):.2%}"></div></div><b>{v:,.0f}</b></div>"""
    return f"<div><b>{label}</b>{inner}</div>"


def control(data, default):
    n = data["accounts"]
    x,y = (data["summary"][k] for k in ("global","staged"))
    old,new = (data["runs"][k] for k in ("global","staged"))
    a,b = x["apply_s"], y["apply_s"]
    wins = sum(r["apply_s"]<s["apply_s"] for r,s in zip(old,new))
    phases = [m for row in new for m in row["phases"]]
    base = [m for row in old for m in row["phases"]]
    overlap = sum(p["independent"]>0 for p in phases)
    commits = sum(p["independent"] for p in phases)
    grid = ""
    for key,title in (("commit_wait_ns","전체 건당 대기"),("isolated_wait_ns","이동과 무관한 4개 에이전트")):
        grid += f'<div><small>{title}</small><b>{x[key]:,.0f} → {y[key]:,.0f} ns</b><small>{ratio(x[key],y[key])}</small></div>'
    grid += f'<div><small>기존 방식의 전역 중지 중앙값</small><b>{median(p["global_pause_ns"] for p in base)/1e6:.2f} ms</b><small>단계별 전환 시 전역 중지 없음</small></div>'
    rows = []
    for i,(r,s) in enumerate(zip(old,new),1):
        rows.append([str(i),*[f'{v["commit_wait_ns"]:,.0f}' for v in (r,s)],
                     *[f'{v["apply_s"]:,.0f}' for v in (r,s)],ratio(r["apply_s"],s["apply_s"]),
                     str(s["retries"]),f'{s["independent"]:,}'])
    return f"""<section data-size="{n}" {'' if default else 'hidden'}>
    <div class="lead"><div><small>미리 계산한 동일 배치 · 계좌 {n:,}개</small>
    <h2>초당 {a:,.0f} → {b:,.0f}건</h2>
    <p>전환과 대기를 포함한 커밋 처리량입니다. 단계별 전환이 {data['trials']}회 중 {wins}회 더 빨랐습니다.</p></div>
    <div class="ratio {'down' if b<a else ''}">{ratio(a,b)}<span>전역 중지 대비 처리량</span></div></div>
    <div class="grid">{grid}</div><div class="pad">
    <h3>이동 중에도 다른 파티션은 커밋을 진행했습니다</h3>
    <div class="layout">{''.join(f'<span class="{("pin" if p<2 else "other" if p<4 else "")}">P{p}</span>' for p in range(8))}</div>
    <small>P0과 P1을 잠근 단계의 예시입니다. P2와 P3은 다른 단계에서 이동하고, P4~P7은 모든 이동에서 제외됩니다.</small>
    <p class="caption">단계별 전환 {len(phases)}번 중 {overlap}번에서 이동 파티션 쌍을 잠근 동안 다른 파티션이 총 <b>{commits:,}건</b>의 커밋 번호를 할당했습니다. 한 전환은 {phases[0]['steps']}단계입니다.</p>
    <div class="twin">{bars("건당 커밋 대기 · ns",x['commit_wait_ns'],y['commit_wait_ns'])}
    {bars("전환 작업 시간 중앙값 · μs",median(p['migration_ns'] for p in base)/1000,median(p['migration_ns'] for p in phases)/1000)}</div>
    <small>전환 작업 시간에는 이동 작업자가 잠금을 기다린 시간도 들어갑니다. 이 시간 동안 다른 파티션의 송금은 계속될 수 있습니다.</small>
    <details><summary>회차별 대기와 커밋 처리량</summary>
    {table(['회차','전역 ns','단계별 ns','전역 건/초','단계별 건/초','변화','경로 재확인','동시 승인'], rows)}
    <small>경로 재확인은 잠금 획득 후 계좌 소유자가 달라져 잠금을 다시 잡은 횟수입니다. 동시 승인은 단계별 전환의 두 잠금을 모두 보유한 동안 부여된 커밋 번호로 셉니다.</small></details></div></section>"""


def live_panel(name, case):
    x,y = [case["summary"][m]["post"] for m in ("global","staged")]
    rows = []
    for k,title in (("before","변경 전"),("change","변경 직후"),("tail","후반"),("post","변경 후 전체"),("whole","전 구간")):
        old,new = [case["summary"][m][k] for m in ("global","staged")]
        rows.append([title,*[f'{r["commit_wait_ns"]:,.0f}' for r in (old,new)],
                     *[f'{r["requests_s"]:,.0f}' for r in (old,new)],ratio(old["requests_s"],new["requests_s"])])
    changes = sum(r["monitor"]["epoch"] for r in case["runs"]["staged"])
    return f"""<div data-traffic="{name}" {'' if name=='drift' else 'hidden'}>
    <div class="twin">{bars("입력부터 응답까지 · 건/초",x['requests_s'],y['requests_s'])}
    {bars("건당 커밋 대기 · ns",x['commit_wait_ns'],y['commit_wait_ns'])}</div>
    <p>기준점 이후 처리량은 {ratio(x['requests_s'],y['requests_s'])}, 건당 대기는 {ratio(x['commit_wait_ns'],y['commit_wait_ns'])} 변했습니다. 단계별 방식에서 자동 재배치는 총 {changes}번 발생했습니다.</p>
    <details><summary>측정 구간별 결과</summary>{table(['구간','전역 ns','단계별 ns','전역 건/초','단계별 건/초','처리량 변화'],rows)}</details></div>"""


def render():
    controls = [json.loads((BASE/f).read_text()) for f in ("cutover-32768.json","cutover.json","cutover-262144.json")]
    live = json.loads((BASE/"staged.json").read_text())
    rows = []
    total = 0
    for d in controls:
        x,y = (d["summary"][m] for m in ("global","staged"))
        rows.append([f'{d["accounts"]:,}',ratio(x['commit_wait_ns'],y['commit_wait_ns']),
                     ratio(x['isolated_wait_ns'],y['isolated_wait_ns']),ratio(x["apply_s"],y["apply_s"])])
        for mode,series in d["runs"].items():
            for r in series:
                if not all(p["replay_ok"] and p["total"]==d["accounts"]*10000000 and p["minimum"]>=100
                           and p["moved"]==8192 for p in r["phases"]):
                    raise ValueError("invalid cutover")
                total += r["requests"]
    for case in live["cases"].values():
        for runs in case["runs"].values():
            for r in runs:
                a = r["audit"]
                if not (a["replay_ok"] and r["replays_ok"] and a["current_total"]==a["opening_total"]
                        and not r["monitor"]["failures"] and a["minimum_balance_ever"]>=500):
                    raise ValueError("invalid ledger")
                total += a["commits"]
    page = f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>VDB · 파티션별 재배치와 커밋 대기</title><style>{CSS}{STYLE}</style>
    <main><header><strong>VDB</strong><span>파티션별 재배치 · 동시 송금 실험</span></header>
    <h1>계좌를 옮기는 동안 송금은 얼마나 기다렸나</h1>
    <p>8개 에이전트가 동시에 송금합니다. 기존 방식은 전체 커밋 진입을 잠시 막고, 새 방식은 한 번에 출발·도착 파티션 두 개만 잠급니다.</p>
    <div class="selector"><label>전체 계좌 수<select id="size">{''.join(f'<option value="{d["accounts"]}" {"selected" if i==2 else ""}>{d["accounts"]:,}개</option>' for i,d in enumerate(controls))}</select></label>
    <small>회당 8,192개 이동 · 실행당 4회 전환 · 조건별 7회 중앙값</small></div>
    {''.join(control(d,i==2) for i,d in enumerate(controls))}
    <section class="pad"><h3>이동량이 같아도 원장 크기에 따라 효과가 달랐습니다</h3>
    {table(['전체 계좌','전체 대기','무관한 송금 대기','커밋 처리량'],rows)}
    <p>가장 작은 원장에서는 대기가 줄었지만 처리량은 감소했습니다. 위 비교에서는 동일한 배치 계획을 미리 준비해 네이티브 엔진에서 실제 송금과 전환에 걸린 시간을 쟀습니다. 패턴 감지와 Python 입력·응답 처리는 아래 실험에 포함합니다.</p></section>
    <section class="pad"><div class="small"><h3>자동 감지부터 응답까지</h3>
    <label>접근 패턴<select id="traffic">{''.join(f'<option value="{k}">{v}</option>' for k,v in CASES.items())}</select></label></div>
    <p>이전 실험과 같은 계좌 128개로, 첫 {live['agents']*live['rounds']:,}건을 기준점으로 잡았습니다. 이후 {3*live['agents']*live['rounds']:,}건에 대한 두 방식의 중앙값입니다. 그룹 유지 실험은 같은 기준점에서 측정합니다.</p>
    {''.join(live_panel(k,live['cases'][k]) for k in CASES)}</section>
    <section class="pad audit"><h3>두 실험 합계 {total:,}건 · 총액 보존 확인</h3>
    <p>커밋 순서대로 송금 결과를 재생해 보류액과 잔액, 최종 원장을 대조했습니다. 단계별 전환에서는 옮기는 각 계좌의 잔액과 보류액을 복사 전후로 확인합니다.</p></section>
    <footer><b>해석 기준</b><p>건당 대기는 작업자별 파티션 잠금, 요청 ID 잠금, 전역 진입 대기를 합산해 송금 건수로 나눴습니다. 각 지표는 7회 중앙값이며 변화율은 두 중앙값의 비율입니다. 마이너스는 대기 시간에서는 개선, 처리량에서는 감소를 뜻합니다.</p>
    <p>단일 프로세스의 인메모리 원장입니다. 측정값은 동시 실행 순서와 CPU 부하에 따라 달라집니다. 전환 중에도 이동 대상에 접근하는 송금은 해당 잠금을 기다릴 수 있습니다.</p></footer></main>
    <script>
    for (const name of ["size","traffic"]) {{
      const select = document.getElementById(name);
      const update = () => document.querySelectorAll("[data-"+name+"]").forEach(p => p.hidden=p.dataset[name]!==select.value);
      select.addEventListener("change",update); update();
    }}
    </script></html>"""
    (BASE/"staged.html").write_text(page,encoding="utf-8")


if __name__=="__main__":
    render()
