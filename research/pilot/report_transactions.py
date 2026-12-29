"""Offline, data-driven transaction report. All money is formatted as exact integers."""
import json
from html import escape
from pathlib import Path

from report import CSS

NAMES = {
    "duel": ("같은 잔액에서 동시 출금", "두 요청이 각각 7,000원을 송금할 수 있다고 판단했다. 먼저 커밋된 요청이 출금 계좌의 버전을 바꿨다. 두 번째 요청은 잔액을 다시 읽은 뒤 거절됐다."),
    "independent": ("서로 다른 계좌 쌍", "에이전트마다 다른 두 계좌를 사용했다. 다른 계좌가 변경돼도 읽은 두 계좌의 버전이 같으면 재시도하지 않는다."),
    "fan_in": ("수취 계좌 하나로 송금", "서로 다른 계좌에서 같은 계좌로 보냈다. 수취 계좌 버전이 바뀌면 최신 잔액으로 다시 계산해 앞선 입금액을 보존한다."),
    "opposite": ("두 계좌의 양방향 송금", "두 에이전트가 서로 반대 방향으로 10원씩 보냈다. 버전이 바뀐 제안은 폐기하고 두 잔액을 다시 읽는다."),
    "duplicate": ("같은 요청을 여덟 번 전달", "모든 에이전트가 같은 요청 ID와 같은 내용을 보냈다. 새 송금은 한 번이고 나머지 응답은 기존 영수증을 돌려준다."),
    "mixed": ("16개 계좌의 혼합 송금", "계좌별 초기 잔액은 10,000원이며 500원은 보류액이다. 1~5,000원 사이의 금액을 서로 다른 계좌로 보냈다. 도착 순서에 따라 거절 건수와 잔액이 달라진다.")
}
EXTRA = """
.lead{gap:20px;padding-bottom:26px}.ratio{white-space:nowrap}.figures{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--rule);border-bottom:1px solid var(--rule)}
.figures div{background:#fbfdfc;text-align:center;padding:16px 5px}.figures b{font-size:24px}
.flow{background:#f2f6f4;border-radius:7px;padding:18px}.balances{display:grid;grid-template-columns:repeat(3,1fr);gap:7px;margin:8px 0 14px}.balances div{background:white;border-radius:6px;text-align:center;padding:12px 4px;border:1px solid var(--rule)}
.balances b{font-size:20px}.tick{display:flex;align-items:center;gap:10px}
button{appearance:none;cursor:pointer;background:#fff;color:var(--ink);border:1px solid #c1d2cd;border-radius:4px;font:inherit;font-weight:600;padding:6px 16px}
button[aria-pressed=true]{background:#007863;color:white}button:focus-visible{outline:3px solid #0062af}
.step p{margin:0;min-height:3em}.bad{color:#9d4706}.pad h3:not(:first-child){margin-top:24px}
h4{margin:8px 0}.flat{margin:10px 0 4px}.legend{color:var(--ink);background:white;padding:14px 0}.legend span:last-child{color:#007863}
.bar{border:none;background:#acd6c7;border-radius:3px}.bar div{background:#17313b}
.keep{font-weight:700}code{line-height:1.6}summary{overflow-wrap:anywhere}.ob{overflow-wrap:anywhere}tfoot th{font-weight:700}
@media(max-width:620px){.figures{grid-template-columns:1fr 1fr}.figures div{padding:8px}.ratio{text-align:left;font-size:34px}.lead{gap:10px;padding:18px 15px}.balances b{font-size:15px}.tick{gap:5px}button{flex:1;padding:6px 3px;font-size:13px}.flow{padding:10px}.balances small{font-size:11px}.step p{font-size:14px}h3{flex-wrap:wrap;gap:3px}select{width:100%}}
"""


def walkthrough(case):
    winner = case["sample"][0]["destination"]
    loser = 5 - winner
    final = case["final"]
    steps = [
        ("두 에이전트가 같은 잔액 10,000원을 읽었다. 두 제안 모두 출금 후 잔액을 3,000원으로 계산했다.", [10000,0,0]),
        (f"계좌 {winner}로 보내는 요청이 먼저 커밋됐다. 출금 계좌와 계좌 {winner}의 버전이 바뀌었다.", final),
        (f"계좌 {loser}로 보내려던 요청은 버전 충돌로 다시 계산했다. 남은 3,000원으로 7,000원을 보낼 수 없어 거절됐다.", final),
        ("비교용 가상 실행이다. 이전 잔액으로 계산한 두 제안을 모두 덮어쓰면 7,000원이 새로 생긴다. 실제 엔진은 이 실행을 허용하지 않는다.", [3000,7000,7000])
    ]
    ui = '<div class="flow"><div class="tick">'
    for i, title in enumerate(["동시 조회", "첫 커밋", "재검사", "검사 생략"]):
        ui += f'<button type="button" aria-pressed="{str(i==2).lower()}" data-step="{i}">{title}</button>'
    ui += '</div><div aria-live="polite">'
    for i, (caption, values) in enumerate(steps):
        ui += f'<div class="step" {"" if i == 2 else "hidden"}><div class="balances">'
        for k, v in enumerate(values, 1):
            ui += f'<div><small>계좌 {k}</small><b>{v:,}원</b></div>'
        ui += f'</div><h4 class="{"bad" if i==3 else "good"}">총액 {sum(values):,}원</h4><p>{caption}</p></div>'
    return ui + '</div></div>'


def render(data, dest):
    cases, plans = data["cases"], data["plans"]
    total = sum(v["committed"] for v in cases.values())
    all_req = sum(v["requests"] for v in cases.values())
    options, panels, table = "", "", ""
    for i, (key,r) in enumerate(cases.items(),1):
        title, text = NAMES[key]
        a = r["audit"]
        options += f'<option value="{key}">{i:02d}　{title}</option>'
        figures = ''.join(f'<div><small>{label}</small><b>{r[field]:,}</b></div>'
                          for field,label in [("committed","커밋"),("rejected","거절"),("replayed","영수증 재사용"),("conflicts","충돌 후 재시도")])
        middle = ('<h3>두 송금의 처리 순서 <em>단계를 눌러 비교</em></h3>'+walkthrough(r)) if key == "duel" else ''
        balances = '　'.join(f"{k}번 {v:,}원" for k, v in enumerate(r["final"],1))
        panels += f"""
        <section class="case" id="{key}" {'' if i==1 else 'hidden'}>
        <div class="lead"><div><h2>{title}</h2><p>{text}</p></div>
        <div class="ratio">{r['requests']:,}<span>요청 수 · 에이전트 {r['agents']}개</span></div></div>
        <div class="figures">{figures}</div><div class="pad">{middle}
        <h3>원장 대조 <em>영수증 순서로 재계산한 결과 일치</em></h3>
        <table><tbody><tr><th>초기 총액</th><td>{a['opening_total']:,}원</td></tr>
        <tr><th>최종 총액</th><td>{a['current_total']:,}원</td></tr>
        <tr><th>전 구간 최저 잔액</th><td>{a['minimum_balance_ever']:,}원</td></tr>
        <tr><th>전 계좌를 검사한 커밋 수</th><td>{r['audited_commits']:,}건</td></tr></tbody></table>
        <details class="flat"><summary>계좌별 최종 잔액</summary><p>{balances}</p></details>
        <p class="foot">재시도를 포함해 송금안을 {r['attempts']:,}번 계산하고, 두 계좌의 버전 쌍을 {r['version_pairs']:,}번 확인했다. 이미 커밋된 요청은 같은 영수증을 반환한다.</p></div></section>"""
        table += f'<tr><th>{title}</th><td>{r["requests"]:,}</td><td>{r["committed"]:,}</td><td>{r["rejected"]:,}</td><td>{r["replayed"]:,}</td><td>{r["conflicts"]:,}</td></tr>'
    base = plans["bounded"]
    obligations = ""
    for bounded, wide in zip(base["sites"],plans["no_cap"]["sites"]):
        def result(site):
            return '<span class="good">증명</span>' if site["status"]=="proved" else '<span class="keep">실행</span>'
        obligations += f'<tr><th><code>{escape(bounded["condition"])}</code></th><td>{result(bounded)}</td><td>{result(wide)}</td></tr>'
    compare = ""
    for k,label in [("both","두 계좌 확인"),("source_only","출금 계좌만 확인"),("destination_only","입금 계좌만 확인"),("neither","확인 생략")]:
        result = base["validation"][k]
        if result["status"]=="proved":
            value = "보존 증명"
        else:
            w = result["values"]
            value = f'<span class="bad">반례　{w["total_before"]:,}원 → {w["total_after"]:,}원</span>'
        compare += f'<tr><th>{label}</th><td>{value}</td></tr>'
    before = data["checked"]["checks"]
    after = cases["independent"]["checks"]
    dest.write_text(f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 동시 송금과 트랜잭션 검증</title><style>{CSS}{EXTRA}</style>
<main><header><strong>VDB</strong><span>동시 송금 실험　/　6개 시나리오</span></header>
<h1>같은 잔액으로 두 번 송금할 수 있을까?</h1>
<p>총 {all_req:,}개 요청 중 {total:,}건이 커밋됐다. 모든 커밋 직후 전체 계좌를 읽어 음수 잔액과 총액 변동이 없음을 확인했다.</p>
<div class="selector"><label for="case">실험 선택</label><select id="case">{options}</select></div>
{panels}
<section class="pad"><h3>동시 실행 결과</h3>
<div class="scroll"><table><thead><tr><th>실험</th><td>요청</td><td>커밋</td><td>거절</td><td>재사용</td><td>충돌</td></tr></thead><tbody>{table}</tbody></table></div>
<p class="foot">충돌은 재시도 횟수로 집계했다. 각 요청의 최종 결과는 커밋, 거절, 영수증 재사용 중 하나다. 모든 클라이언트가 첫 시도에서 같은 상태를 읽도록 스레드 간 실행 순서를 맞췄다.</p></section>
<section class="pad"><h3>사전 증명으로 제거한 검사 <em>서로 다른 계좌 쌍 실험</em></h3>
<div class="bar"><div style="width:{100*after/before:.4f}%"></div></div>
<div class="legend"><span>남은 검사 <b>{after:,}</b>회</span><span>생략한 검사 <b>{before-after:,}</b>회</span></div>
<p>모든 계약을 실행하면 {before:,}회, 증명 후에는 {after:,}회다. 아래에서 원장 전체 잔액을 64비트 상한으로 제한할 때와 제한하지 않을 때를 비교한다.</p>
<div class="scroll"><table><thead><tr><th>송금 계약</th><td>총액 상한 있음</td><td>총액 상한 없음</td></tr></thead><tbody>{obligations}</tbody></table></div>
<details class="flat"><summary>생성된 실행 코드 두 버전 비교</summary><p>증명 적용</p><pre>{escape(base["kernels"]["verified"])}</pre>
<p>모두 검사</p><pre>{escape(base["kernels"]["checked"])}</pre></details>
<p class="foot">횟수는 송금 계약의 조건만 센다. 입력 타입, 키 존재, 계좌 구분, 요청 ID, 버전 확인, 동기화와 감사 비용은 제외했다. 속도 향상률과는 구분해야 한다.</p></section>
<section class="pad"><h3>두 버전이 모두 필요한 이유</h3>
<p>조회 이후 다른 송금이 총액을 보존하며 잔액을 바꿨다고 가정했다. Z3로 이전에 계산한 두 잔액을 지금 반영해도 총액이 유지되는지 검증했다.</p>
<table><tbody>{compare}</tbody></table>
<p class="foot">반례는 수학적 모델에서 찾은 가상 상태다. 실행 엔진은 두 버전 모두를 확인하고, 바뀌었으면 최신 잔액으로 재시도한다.</p>
<p class="foot">Python {data['python']} · Z3 {data['z3']} · 단일 프로세스 내 스레드 · 인메모리 합성 데이터</p></section></main>
<script>
const choice=document.querySelector('select');
function show(){{for(const p of document.querySelectorAll('.case'))p.hidden=p.id!==choice.value}}
choice.addEventListener('change',show);show()
const buttons=document.querySelectorAll('[data-step]');
for(const b of buttons)b.onclick=()=>{{
  buttons.forEach((x,i)=>{{const active=b===x;x.setAttribute('aria-pressed',active);document.querySelectorAll('.step')[i].hidden=!active}})
}}
</script></html>""",encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent/"results"
    render(json.loads((root/"transactions.json").read_text()), root/"transactions.html")
