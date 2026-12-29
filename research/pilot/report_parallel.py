"""A self-contained Korean view of the measured data and proof certificates."""
import json
from html import escape
from pathlib import Path

from report import CSS

CASES = {
    "fan_in": ("수취인 공유", "서로 다른 계좌에서 한 곳으로 보냅니다. 수취인의 잔액이 달라져도 승인 조건이 유지되므로 최신 잔액에 입금액을 더합니다."),
    "fan_out": ("출금 계좌 공유", "한 계좌에서 여러 곳으로 보냅니다. 보류액을 제외하고 진행 중인 출금액을 전부 감당할 수 있을 때 함께 계산합니다."),
    "same_pair": ("두 계좌 모두 공유", "같은 두 계좌 사이에서 같은 방향으로 보냅니다. 출금액을 예약하고 입금액을 최신 잔액에 더합니다."),
    "independent": ("계좌가 모두 다름", "각 에이전트가 자기 계좌 두 개를 사용합니다. 두 방식 모두 다른 송금의 계좌를 건드리지 않습니다."),
    "opposite": ("양방향 송금", "두 에이전트가 서로에게 보냅니다. 한쪽 입금이 다른 쪽의 승인 여부를 바꿀 수 있어 자동 방식에서는 앞선 송금을 기다립니다."),
    "mixed": ("16개 계좌 혼합", "출금·입금 계좌와 금액을 고정 시드로 정합니다. 순서에 따라 승인 건수가 달라질 수 있어 각 실행의 거절과 영수증을 따로 검산했습니다."),
}
SCHEDULES = {
    "native": ("일반 실행", "시작할 때만 스레드를 맞추고 각자 다음 요청을 보냅니다. 인메모리 기본 성능을 보는 조건입니다."),
    "snapshot": ("같은 상태에서 시작", "매 라운드 첫 계산이 모두 끝난 뒤 커밋합니다. 재시도 횟수를 비교하기 위한 단일 실험으로, 동기화 비용이 포함되어 속도 비교에서는 제외합니다."),
    "yield": ("경합 유도", "매 계산 뒤 양쪽 모두 time.sleep(0)으로 스레드 전환을 유도합니다. 재시도에도 같은 비용이 들며 일반 환경의 속도로 해석할 수 없습니다."),
}
PLAN = {"pay": "총액 상한 있음", "no_cap": "총액 상한 없음", "limited": "추가 조건 · 입금 전 150원 미만"}
LABEL = {"disjoint": "독립", "same_destination": "수취인 공유", "same_source": "출금 계좌 공유",
         "same_pair": "두 계좌 공유", "forward": "연쇄", "backward": "역방향 연쇄", "opposite": "양방향"}
STATUS = {"proved": "증명", "counterexample": "반례", "unknown": "미결정", "unreachable": "불가능"}
STYLE = """
body{font-size:15px}header{color:var(--green)}main{max-width:980px}
h1{margin:26px 0 10px}.intro{max-width:760px}.filters{display:flex;gap:16px;flex-wrap:wrap;margin:26px 0 12px}
.filters label{display:flex;align-items:center;gap:10px}select{padding:7px 16px 7px 10px}
[hidden]{display:none!important}.ratio{white-space:nowrap}.lead{padding-bottom:25px}
.lead small{color:#8ce7cb;margin-bottom:6px}.scale{display:grid;grid-template-columns:90px 1fr 102px;gap:12px;align-items:center;padding:5px 0;font-size:14px}
.track{height:16px;background:#eef3f2;border-radius:4px}.fill{background:#8ba3ad;height:100%;border-radius:4px}
.scale b{text-align:right;font-size:17px}.new .fill{background:var(--green)}.new b{color:var(--green)}
h2.section{margin:32px 0 9px}td{text-align:right}summary{font-weight:650}
.note{margin:10px 0 17px}.applied{margin:0 0 17px;padding:12px 15px;border-left:3px solid #16aa80;background:#ecf8f2}
.verified{font-size:13px;color:var(--green);margin-bottom:0}.scroll{margin:5px 0 12px}
.case details{margin:14px 0 0}.links{display:flex;gap:10px;flex-wrap:wrap}footer{border-top:1px solid #bfcfca;padding-top:14px}
.rate{margin-top:22px}.proof small{margin:5px 0 10px}.proof .ob{padding:9px 2px}
@media(max-width:620px){.filters{gap:10px}.filters label{justify-content:space-between;width:100%}
.filters select{width:71%;font-size:14px}.scale{grid-template-columns:69px 1fr 74px;gap:6px;font-size:12px}.scale b{font-size:14px}
.ratio{font-size:32px}.ratio span{font-size:12px}.lead small{margin-bottom:0}header{letter-spacing:0}
th,td{padding:7px 5px}.pad{padding:18px 13px}.proof select{font-size:14px}.proof .selector{margin-top:4px}}
"""


def comparison(schedule, case, data):
    old, new = (data["summary"][k] for k in ("occ", "auto"))
    s = data["summary"]
    n = len(data["orders"])
    timed = schedule != "snapshot"
    metric = "requests_s" if timed else "retries"
    title = "초당 처리 요청" if timed else "다시 계산한 횟수"
    if timed:
        focus = f'{(s["ratio"]-1)*100:+.1f}%<span>초당 요청 수 변화</span>'
        note = f'{n}회 중앙값입니다. 자동 방식이 {n}회 중 {s["faster_trials"]}회 더 빨랐습니다.'
    else:
        focus = f'{old["retries"]-new["retries"]:,}회<span>줄어든 재시도</span>'
        note = '모든 에이전트가 같은 버전을 읽도록 한 뒤 실제로 충돌한 횟수를 셉니다.'
    bars = ""
    maximum = max(old[metric], new[metric], 1)
    for name, run, cls in (("기존 OCC", old, ""), ("자동 선택", new, "new")):
        bars += f'<div class="scale {cls}"><span>{name}</span><div class="track"><div class="fill" style="width:{run[metric]/maximum*100:.3f}%"></div></div><b>{run[metric]:,.0f}</b></div>'
    metrics = [("버전 불일치", "mismatches"), ("계산을 폐기한 충돌", "conflicts"), ("재시도", "retries"),
               ("최신 잔액에 반영", "rebased"), ("대기한 요청", "blocked"), ("승인", "committed"), ("거절", "rejected")]
    if timed:
        metrics += [("초당 승인", "commits_s")]
    rows = "".join(f'<tr><th>{label}</th><td>{old[k]:,.0f}</td><td>{new[k]:,.0f}</td></tr>' for label, k in metrics)
    raw = ""
    if timed:
        body = ""
        for i, (a, b) in enumerate(zip(data["runs"]["occ"], data["runs"]["auto"]), 1):
            body += f'<tr><th>{i}회</th><td>{a["requests_s"]:,.0f}</td><td>{b["requests_s"]:,.0f}</td><td>{a["retries"]:,}</td><td>{b["blocked"]:,}</td></tr>'
        raw = f"""<details><summary>회차별 처리량과 경합</summary><div class="scroll"><table>
        <thead><tr><th>회차</th><td>기존 요청/초</td><td>자동 요청/초</td><td>기존 재시도</td><td>자동 대기 요청</td></tr></thead>
        <tbody>{body}</tbody></table></div><small>각 열의 중앙값을 따로 구했습니다. 한 행의 수치가 모두 중앙값인 회차는 없을 수 있습니다.</small></details>"""
    return f"""<section class="case" data-schedule="{schedule}" data-case="{case}" hidden>
    <div class="lead"><div><small>에이전트 {data['agents']}명　·　회당 {data['requests']:,}건</small>
    <h2>{CASES[case][0]}</h2><p>{CASES[case][1]}</p></div><div class="ratio">{focus}</div></div>
    <div class="pad"><p class="applied">{SCHEDULES[schedule][1]}</p>
    <h3>{title}</h3>{bars}<p class="note">{note}</p>
    <div class="scroll"><table><thead><tr><th>측정 항목</th><td>기존 OCC</td><td>자동 선택</td></tr></thead>
    <tbody>{rows}</tbody></table></div>
    <small>버전이 달라져도 기존 계산을 쓸 수 있으면 재시도하지 않습니다. 대기는 계산을 시작하기 전에 발생하며 요청당 한 번만 셉니다.</small>
    {raw}<p class="verified">✓ 모든 실행에서 총액과 보류액 조건을 확인하고 영수증과 거절 시점을 재검산했습니다.</p></div></section>"""


def proofs(key, plan):
    rows = ""
    for name, item in plan["cases"].items():
        a, b = item["keys"]
        edges = " · ".join(f"{'ABCD'[i]}→{'ABCD'[j]}" for i, j in (a, b))
        status = item["commutes"]["status"]
        extra = STATUS[item["funded"]["status"]] if "funded" in item else "—"
        rows += f'<tr><th>{LABEL[name]}</th><td>{edges}</td><td class="{"good" if status=="proved" else "keep"}">{STATUS[status]}</td><td>{extra}</td></tr>'
    enabled = plan["permissions"]
    msg = ("수취인의 잔액이 변해도 판정이 같아 입금액을 합칠 수 있습니다." if enabled["credit"]
           else "수취인 잔액이 승인 여부를 바꿀 수 있어 동시 입금을 보류합니다.")
    msg += (" 출금 계좌가 같으면 진행 중인 금액의 합을 예약합니다." if enabled["budget"]
            else " 출금 여력만으로 두 건의 성공을 보장할 수 없습니다.")
    witness = plan["cases"]["same_source"]["commutes"]["values"]
    funds = witness["row0.balance"] - witness["row0.held"]
    label = lambda v: "승인" if v == -1 else "거절"
    return f"""<div data-plan="{key}" hidden><p>{msg}</p><div class="scroll"><table>
    <thead><tr><th>관계</th><td>두 요청</td><td>항상 교환</td><td>합계 충당 시¹</td></tr></thead>
    <tbody>{rows}</tbody></table></div>
    <small>¹ 출금 계좌가 같을 때 두 금액의 합이 가용액 이하면 두 건 모두 승인되고 순서까지 바꿀 수 있는지 검사합니다. 한 번의 추가 증명에 {plan['compile_ns']/1e6:.1f} ms가 걸렸습니다.</small>
    <details><summary>출금 계좌를 공유하는 반례 보기</summary>
    <p>가용액 {funds:,}원에서 A가 B에게 {witness["amount_A"]:,}원, C에게 {witness["amount_B"]:,}원을 보냅니다.</p>
    <p>B에게 먼저 보내면 B 건 {label(witness["AB_A"])}, C 건 {label(witness["AB_B"])}입니다.
    C에게 먼저 보내면 B 건 {label(witness["BA_A"])}, C 건 {label(witness["BA_B"])}입니다.</p>
    <pre>{escape(json.dumps(witness, indent=2))}</pre>
    <small>AB는 첫 요청부터, BA는 두 번째 요청부터 실행한 결과입니다. 요청별 결과에서 −1은 승인, 0 이상은 처음 실패한 조건의 번호입니다.</small></details></div>"""


def render(report, dest):
    schedules = report["schedules"]
    content = "".join(comparison(s, c, item) for s, data in schedules.items() for c, item in data.items())
    choices = lambda d: "".join(f'<option value="{k}">{v}</option>' for k, v in d.items())
    overview = []
    for c, data in schedules["native"].items():
        s = data["summary"]
        overview.append(f'<tr><th>{CASES[c][0]}</th><td>{s["occ"]["requests_s"]:,.0f}</td><td>{s["auto"]["requests_s"]:,.0f}</td><td class="{"keep" if s["ratio"]<1 else "good"}">{(s["ratio"]-1)*100:+.1f}%</td></tr>')
    dest.write_text(f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>VDB · 병렬 송금 실험</title>
<style>{CSS}{STYLE}</style><main><header><strong>VDB / 04</strong><span>트랜잭션 검증　·　병렬 실행</span></header>
<h1>송금 순서를 바꿔도 될까?</h1>
<p class="intro">기존 방식은 두 계좌 중 하나라도 바뀌면 송금을 다시 계산합니다. 자동 방식은 컴파일할 때 증명한 규칙으로 함께 처리할 요청과 기다릴 요청을 골라냅니다.</p>
<div class="filters"><label>실행 조건<select id="schedule">{choices({k:v[0] for k,v in SCHEDULES.items()})}</select></label>
<label>송금 유형<select id="case">{choices({k:v[0] for k,v in CASES.items()})}</select></label></div>
<div aria-live="polite">{content}</div>
<h2 class="section">일반 실행에서의 처리량</h2>
<section class="pad"><div class="scroll"><table><thead><tr><th>유형</th><td>기존 요청/초</td><td>자동 요청/초</td><td>변화</td></tr></thead>
<tbody>{''.join(overview)}</tbody></table></div>
<p class="note">각 조건에서 한 번 예열한 뒤 실행 순서를 번갈아 {report['trials']}회 측정했습니다. 비율은 두 중앙값으로 계산했습니다. 스레드 전환과 잠금 비용 때문에 재시도가 줄어도 느려질 수 있습니다.</p></section>
<h2 class="section">스키마를 바꾸면 증명도 달라집니다</h2>
<section class="pad proof"><div class="selector"><label for="plan">송금 조건</label><select id="plan">{choices(PLAN)}</select></div>
{''.join(proofs(k, p) for k, p in report['plans'].items())}
<p class="foot">두 실행 순서에서 최종 잔액, 요청별 승인과 거절 사유를 비교합니다. 도중의 잔액과 영수증 순번은 실제 커밋 순서로 정합니다.</p></section>
<footer><p>실험 환경 · CPython {report["python"]} · Z3 {report["z3"]} · 인메모리 원장</p>
<small>같은 입력을 두 방식에 전달했습니다. 스레드 시작 전 준비, 컴파일, 종료 후 검산은 측정에서 제외했습니다.
계산 구간은 겹칠 수 있고 커밋은 한 번에 한 건씩 처리합니다. 파일 동기화와 분산 실행은 포함하지 않았습니다.</small></footer>
</main><script>
const byId=id=>document.getElementById(id), all=q=>Array.from(document.querySelectorAll(q));
const schedule=byId("schedule"), workload=byId("case"), plan=byId("plan");
function update(){{
 const sections=all(".case"), matching=sections.filter(el=>el.dataset.schedule===schedule.value);
 for(const opt of workload.options)opt.disabled=!matching.some(el=>el.dataset.case===opt.value);
 if(workload.selectedOptions[0].disabled)workload.value="fan_in";
 for(const el of sections)el.hidden=el.dataset.schedule!==schedule.value||el.dataset.case!==workload.value;
 for(const el of all("[data-plan]"))el.hidden=el.dataset.plan!==plan.value;
}}
for(const el of all("select"))el.onchange=update;update();
</script></html>""")


if __name__ == "__main__":
    path = Path(__file__).resolve().parent / "results/parallel.json"
    render(json.loads(path.read_text()), path.with_suffix(".html"))
