"""Render the measured, per-trial VDB migration report without any network requests."""
import json
from pathlib import Path
from statistics import median

from report import CSS
from report_commits import table

CASES = {
    "drift": ("계좌 번호별로 변경", "초기 그룹을 해체하고 계좌 번호를 8로 나눈 나머지가 같은 계좌끼리 묶었습니다."),
    "reshuffle": ("무작위로 재편", "초기 그룹을 섞어 16개 계좌씩 새로운 8개 그룹에 배정했습니다."),
    "stable": ("그룹 유지 · 대조군", "처음의 그룹으로 계속 송금했습니다. 같은 시점에서 구간을 나눠 관측 비용과 실행 편차를 확인합니다."),
}
STAGES = {"post": "기준점 이후 전체", "change": "기준점 직후", "tail": "후반부",
          "before": "기준점 이전", "whole": "시작부터 종료까지"}
STYLE = """
header{color:var(--green)}main{max-width:980px}.filters{display:flex;gap:20px;flex-wrap:wrap;margin:20px 0 14px}
select{margin-left:8px;padding:7px 12px}.lead{padding-bottom:24px}.lead small{color:#a9edda}
.ratio{white-space:nowrap}.down{color:#ffb67d}.pad{padding:20px 26px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);border-bottom:1px solid var(--rule)}
.grid>div{padding:17px 24px;border-right:1px solid var(--rule)}.grid>div:last-child{border:0}
.grid b{display:block;font-size:21px;letter-spacing:-.04em}.grid small{font-size:13px}
.key:before{display:inline-block;content:"";height:10px;width:10px;background:#8da1ad;margin-right:5px;border-radius:2px}
.key.auto:before,.auto .fill{background:#07836b}.key{margin-left:10px}
.phases{display:grid;grid-template-columns:repeat(3,1fr);gap:25px;margin:8px 0 16px}
.track{margin:8px 0 0;display:grid;grid-template-columns:1fr 66px;gap:6px;align-items:center;text-align:right;font-size:14px}
.rail{height:14px;background:#eff3f3;border-radius:2px}.fill{height:100%;border-radius:2px;background:#8da1ad}
.auto b{color:var(--green)}.phase{border-top:2px solid #acbfb9;padding-top:8px}
.scroll{margin:10px 0}.scroll table{font-size:14px}.scroll td{padding:7px 9px}
pre{white-space:pre-wrap}details{margin-top:14px;margin-bottom:0}.timeline{margin-top:15px}
.trace{display:flex;gap:2px;height:110px;align-items:end;margin-top:8px;position:relative;background:#f1f6f4;border-bottom:1px solid #bbcfca}
.trace:after{position:absolute;top:75%;width:100%;content:"";border-top:1px dashed #617e7c;pointer-events:none}
.sample{flex:1;border:0;min-width:0;padding:0;min-height:3px;background:#169478;border-radius:2px 2px 0 0;cursor:pointer}
.sample.high{background:#cb7134}.sample:hover,.sample:focus-visible{outline:2px solid #152b35}
.ruler{display:flex;justify-content:space-between;margin-bottom:6px}.detail{background:#f1f6f4;padding:8px 11px;border-radius:5px;font-size:14px}
.audit{background:#e2f2ec;border-color:#badbce}.audit p{color:#254f46}.note{margin-bottom:0}.headrow{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px}
.headrow h3{margin:0}.headrow label{font-size:14px}footer{border-top:1px solid #a2b4af;padding-top:14px;font-size:14px}
[hidden]{display:none!important}
@media(max-width:740px){.grid{display:block;padding:10px 15px}.grid>div{padding:4px 0;display:flex;align-items:baseline;justify-content:space-between;border:0;flex-wrap:wrap}
.grid b{font-size:16px}.phases{grid-template-columns:1fr;gap:12px}.pad{padding:17px 13px}.filters{gap:10px}
.filters label{display:flex;align-items:center;justify-content:space-between;width:100%}.filters select{width:70%;font-size:14px}
header{letter-spacing:0}header span{text-align:right}.ratio{font-size:32px}.scroll td,.scroll th{font-size:12px;padding:7px 6px}
.lead{gap:12px}.headrow .key{margin-left:0;margin-right:10px}.sample{border-radius:0}.trace{gap:1px}}
"""


def delta(a, b):
    return f"{(b/a-1)*100:+.1f}%" if a else "—"


def moves(run):
    return [e for e in run["monitor"]["events"] if "generation" in e]


def metrics(case, stage):
    old, new = [case["summary"][k][stage] for k in ("fixed", "adaptive")]
    a, b = old["requests_s"], new["requests_s"]
    rows = []
    for key, label, fmt in [
            ("requests_s", "입력부터 응답까지 · 건/초", ",.0f"),
            ("apply_s", "실행 구간 · 건/초", ",.0f"),
            ("cross_rate", "파티션 간 송금률", ".2%"),
            ("blocked_rate", "파티션 잠금 경합률", ".2%"),
            ("blocked", "잠금 획득 지연 · 회", ",.0f"),
            ("wait_per_request_ns", "건당 잠금 대기 · ns", ",.0f"),
            ("elapsed_ns", "경과 시간 · ms", ".2f")]:
        scale = 1e6 if key == "elapsed_ns" else 1
        x, y = old[key]/scale, new[key]/scale
        rows.append((label, format(x, fmt), format(y, fmt), delta(x, y)))
    waits = []
    for mode in ("fixed", "adaptive"):
        items = [r["stages"][stage] for r in case["runs"][mode]]
        waits.append(median((p["wait"]+p["id_wait"]+p["gate_wait"])/p["requests"] for p in items))
    rows.insert(-1, ("ID·전환 포함 건당 대기 · ns", *(f"{x:,.0f}" for x in waits), delta(*waits)))
    wins = sum(v["stages"][stage]["requests_s"] > u["stages"][stage]["requests_s"]
               for u, v in zip(case["runs"]["fixed"], case["runs"]["adaptive"]))
    return f"""
    <section data-stage="{stage}" {'' if stage=='post' else 'hidden'}>
      <div class="lead"><div><small>{old['requests']:,}건 · {STAGES[stage]}</small>
        <h2>초당 {a:,.0f} → {b:,.0f}건</h2>
        <p>입력 검사부터 응답 생성까지 측정했습니다. 이 구간에 발생한 관측, 계획 계산, 대기와 데이터 이동 시간이 모두 들어갑니다.</p></div>
        <div class="ratio {'down' if b<a else ''}">{delta(a,b)}<span>고정 배치 대비 처리량</span></div></div>
      <div class="grid">
        <div><small>파티션 간 송금</small><b>{old['cross_rate']:.1%} → {new['cross_rate']:.1%}</b></div>
        <div><small>잠금 경합률</small><b>{old['blocked_rate']:.2%} → {new['blocked_rate']:.2%}</b></div>
        <div><small>건당 잠금 대기</small><b>{old['wait_per_request_ns']/1000:.2f} → {new['wait_per_request_ns']/1000:.2f} μs</b></div>
      </div>
      <div class="pad"><b>자동 재배치의 처리량이 더 높았던 회차는 {len(case['orders'])}회 중 {wins}회입니다.</b>
        <details><summary>선택 구간의 세부 지표</summary>
        {table(['측정 항목', '고정', '자동', '상대 변화'], rows)}
        <small>실행 구간에는 관측과 재배치가 포함됩니다. 입력 변환과 응답 생성은 제외합니다. 경합률은 파티션 잠금 시도 중 즉시 획득하지 못한 비율입니다.</small></details>
      </div>
    </section>"""


def phases(case):
    modes = ("fixed", "adaptive")
    names = ("before", "change", "tail")
    peak = max(case["summary"][m][k]["requests_s"] for k in names for m in modes)
    content = ""
    for stage in names:
        count = case["summary"]["fixed"][stage]["requests"]
        content += f'<div class="phase"><b>{STAGES[stage]}</b> · {count:,}건'
        for m in modes:
            value = case["summary"][m][stage]["requests_s"]
            content += f"""<div class="track {'auto' if m=='adaptive' else ''}">
              <div class="rail"><div class="fill" style="width:{value/peak:.2%}"></div></div><b>{value:,.0f}</b></div>"""
        content += "</div>"
    f, a = [case["summary"][m] for m in modes]
    return f"""<section class="pad">
    <div class="headrow"><h3>구간별 처리량 · 건/초</h3><small><span class="key">고정 배치</span><span class="key auto">자동 재배치</span></small></div>
    <div class="phases">{content}</div>
    <p>각 방식의 기준점 이전 처리량을 100%로 두면 후반부는 고정 배치에서 {f['tail']['requests_s']/f['before']['requests_s']:.1%}, 자동 재배치에서 {a['tail']['requests_s']/a['before']['requests_s']:.1%}입니다.</p>
    </section>"""


def trace(run, i):
    samples = run["monitor"]["windows"]
    buttons = ""
    for w in samples:
        share = w["cross"]/w["requests"]
        label = (f"관측 {w['seen']:,}건 · 배치 {w['epoch']} · 교차 {share:.1%} · "
                 f"경합 {w['blocked']/max(1,w['locks']):.1%}")
        buttons += f'<button class="sample {"high" if w["high"] else ""}" style="height:{share:.2%}" aria-label="{label}" title="{label}"></button>'
    if buttons:
        chart = f"""<div class="trace">{buttons}</div>
        <div class="ruler"><small>누적 {samples[0]['seen']:,}건</small><small>교차 기준 25% · 점선</small><small>{samples[-1]['seen']:,}건</small></div>
        <div class="detail" aria-live="polite">막대를 선택하면 관측 건수와 해당 시점의 배치, 교차율, 경합률이 표시됩니다.</div>"""
    else:
        chart = "<p>완료된 관측 구간이 없습니다.</p>"
    base = run["stages"]["before"]["requests"]
    for event in moves(run):
        chart += (f'<p class="note">기준점에서 {event["detected_after"]-base:+,}건 관측 후 후보 계산 시작 · '
                  f'{event["revision"]-1-base:+,}건 커밋 후 배치 {event["generation"]} 적용 · '
                  f'계좌 {event["moved"]}개 이동</p>')
    return f'<div data-trial="{i}" {"" if i==1 else "hidden"}>{chart}</div>'


def costs(case):
    trials = case["runs"]["adaptive"]
    events = [e for r in trials for e in moves(r)]
    n = len(events)
    message = f"전체 {len(trials)}회 실행에서 {n}번 재배치했습니다."
    if n:
        med = lambda key: median(e[key] for e in events)
        message += (f" 한 번에 소유 파티션이 바뀐 계좌는 중앙값 {med('moved'):g}개입니다. "
                    f"후보 계산부터 전환까지 {med('total_ns')/1e6:.2f} ms가 걸렸습니다. "
                    f"이 중 새 커밋 묶음의 진입을 막은 시간은 중앙값 {med('pause_ns')/1e3:,.2f} μs, "
                    f"최대 {max(e['pause_ns'] for e in events)/1e3:,.2f} μs입니다.")
    rows = []
    for i, (fixed, auto) in enumerate(zip(case["runs"]["fixed"], trials), 1):
        pair = [r["stages"]["post"]["requests_s"] for r in (fixed, auto)]
        evs = moves(auto)
        start = auto["stages"]["before"]["requests"]
        cut = ", ".join(f"{e['revision']-1-start:+,}" for e in evs)
        cost = sum(e["total_ns"] for e in auto["monitor"]["events"])/1e6
        pause = sum(e["pause_ns"] for e in evs)/1e3
        rows.append((str(i), *(f"{v:,.0f}" for v in pair), f"{100*(pair[1]/pair[0]-1):+.2f}%",
                     cut or "—", f"{cost:.2f}", f"{pause:,.2f}", str(auto["stages"]["whole"]["gate_blocks"])))
    return f"""<section class="pad"><h3>실제 전환 비용</h3><p>{message}</p>
    <div class="timeline"><div class="headrow"><b>관측 구간별 파티션 간 송금률</b>
    <label>자동 재배치 <select class="trial">{''.join(f'<option value="{i}">{i}회차</option>' for i in range(1,len(trials)+1))}</select></label></div>
    {''.join(trace(r,i) for i,r in enumerate(trials,1))}
    <small class="note">주황색은 교차율 25% 이상 또는 경합률 6% 이상입니다. 계획 계산 중에 끝난 구간은 감지에 다시 사용하지 않습니다. 가장 최근 64개 관측 구간까지 표시합니다.</small></div>
    <details><summary>회차별 처리량과 전환 시점</summary>
    {table(['회차','고정 · 건/초','자동 · 건/초','변화','전환 · 건','계획 포함 · ms','진입 중지 · μs','대기 묶음'], rows)}
    <small>처리량은 기준점 이후 전체 구간 기준입니다. 전환 시점은 기준점부터 교체 직전까지 커밋한 건수입니다. 계획 비용과 진입 중지 시간은 각 실행의 합계입니다. 대기 묶음은 전환과 겹쳐 지연된 네이티브 호출 수입니다.</small></details></section>"""


def render(data, dest):
    panels = ""
    runs = []
    for key, (label, description) in CASES.items():
        case = data["cases"][key]
        runs += [run for series in case["runs"].values() for run in series]
        panels += f"""<article data-case="{key}" {'' if key=='drift' else 'hidden'}>
          <p style="margin:0 0 18px">{description}</p>
          {''.join(metrics(case,k) for k in STAGES)}{phases(case)}{costs(case)}</article>"""
    count = sum(r["audit"]["commits"] for r in runs)
    balance = runs[0]["audit"]["opening_total"]
    changes = [e for r in runs for e in moves(r)]
    if not all(r["audit"]["opening_total"] == r["audit"]["current_total"] == balance and
               r["audit"]["replay_ok"] and r["replays_ok"] and r["audit"]["minimum_balance_ever"] >= 0
               for r in runs) or not all(m["before"] == m["after"] == balance for m in changes):
        raise ValueError("audit failed")
    content = f"""<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>VDB · 실행 중 자동 재배치</title>
    <style>{CSS}{STYLE}</style><main><header><strong>VDB</strong><span>동시 송금 실험 · 인메모리 원장</span></header>
    <h1>송금 패턴이 바뀐 뒤의 처리량</h1>
    <p>에이전트 {data['agents']}개가 128개 계좌에 동시에 송금합니다. 두 방식은 같은 배치로 시작합니다. 처음 {data["rounds"]*data["agents"]:,}건을 처리한 시점을 비교 기준으로 삼았습니다. DB에는 변경 시점을 알려주지 않았습니다.</p>
    <div class="filters"><label>접근 패턴<select id="case">{''.join(f'<option value="{k}">{v[0]}</option>' for k,v in CASES.items())}</select></label>
    <label>비교 구간<select id="stage">{''.join(f'<option value="{k}">{v}</option>' for k,v in STAGES.items())}</select></label></div>
    {panels}
    <section class="pad audit"><h3>전체 {len(runs)}회 · {count:,}건 검산 완료</h3>
    <p>각 실행의 총액은 시작부터 종료까지 {balance:,}으로 유지됐습니다. 전환 {len(changes)}건에서 모든 계좌의 잔액과 보류액을 대조했습니다. 영수증을 커밋 순서대로 재생해 개별 잔액과 최종 원장을 확인했습니다.</p></section>
    <footer><b>측정 방법</b><p>시나리오별로 같은 요청을 두 방식에 넣고 실행 순서를 번갈아 {data['trials']}회씩 측정했습니다. 각 지표는 중앙값이고 상대 변화는 중앙값의 비율입니다. 파티션 잠금 대기와 별도로 요청 ID 잠금과 전환 대기가 발생할 수 있습니다. 모든 대기는 처리량에 반영됩니다.</p>
    <p>초기 컴파일, 첫 전체 조회, 사후 검산 시간은 제외했습니다. 단일 프로세스에서 각 그룹 내부에 약 95%를 송금하는 합성 실험입니다. 관측 단위는 약 {data['window']:,}건입니다. 실행 편차가 있어 다른 부하에서 같은 개선 폭을 보장하지 않습니다.</p></footer></main>
    <script>
    const byId = id => document.getElementById(id);
    function show() {{
      for(const panel of document.querySelectorAll('article')) {{
        panel.hidden = panel.dataset.case !== byId('case').value;
        for(const section of panel.querySelectorAll('[data-stage]')) section.hidden=section.dataset.stage!==byId('stage').value;
        for(const item of panel.querySelectorAll('[data-trial]')) item.hidden=item.dataset.trial!==panel.querySelector('.trial').value;
      }}
    }}
    for(const sel of document.querySelectorAll('select')) sel.addEventListener('change',show);
    for(const bar of document.querySelectorAll('.sample')) {{
      const read = () => bar.closest('[data-trial]').querySelector('.detail').textContent=bar.getAttribute('aria-label');
      for(const event of ['click','focus','mouseenter']) bar.addEventListener(event,read);
    }}
    show();
    </script></html>"""
    Path(dest).write_text(content, encoding="utf-8")


if __name__ == "__main__":
    path = Path(__file__).resolve().parent/"results/adaptive.json"
    render(json.loads(path.read_text()), path.with_suffix(".html"))
