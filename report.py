"""Self-contained comparison of measured cases. No external assets or network calls."""
import json
from html import escape as esc
from pathlib import Path

CASES = {
    "typed": ("조회 결과를 직접 전달", "가용액이 10,000원 이상인 행만 조회했다. 수수료가 1~5,000원이므로 순지급액은 최소 5,000원이다. 이 관계는 금액 열의 이름을 바꿔도 다음 연산에 전달된다."),
    "copy": ("JSON으로 내보낸 뒤 재입력", "첫 실험과 행과 값이 같다. 외부 JSON을 새 테이블에 넣으면 원래 조회의 조건은 사라진다. 가져온 행과 수수료를 감당할 수 있는지 다시 검사한다."),
    "all": ("조회 조건 없이 전부 처리", "실험 데이터는 모두 수수료를 감당한다. 그러나 스키마상 가용액이 0원인 행도 적법하다. 실행 시 이 조건을 확인하면 뒤따르는 순지급액 검사는 생략할 수 있다."),
    "refund": ("전체 결제에 환불 적용", "유효한 양수 환불이라도 현재 누계에 더하면 정수 범위나 원금을 초과할 수 있다. 두 검사를 모두 남긴다. 한 건이라도 위반하면 단계 전체를 취소한다."),
    "guarded": ("한도가 남은 결제만 환불", "WHERE가 남은 한도를 확인하므로 그 뒤의 두 검사는 증명된다. 필터는 여전히 실행된다. 한도가 부족한 행을 제외하므로 일괄 환불과 실패 시 동작이 다르다."),
    "credit": ("계좌에 입금", "양수를 더하면 보류액 이상이라는 조건은 보존된다. 합이 64비트 정수 범위를 벗어날 수 있으므로 금액 범위 검사는 실행한다."),
}
TITLES = {"ingest":"외부 입력", "eligible":"계좌 조회", "quote":"수수료 차감",
          "save":"지급액 저장", "reimport":"JSON 재입력", "refund":"누계 갱신",
          "credit":"입금", "execution":"전체 실행", "prepare":"준비 및 컴파일"}


def panel(key, result, idx):
    total, live = result["counts"]
    name, note = CASES[key]
    ratio = (total - live) * 100 / total
    stages, details = "", ""
    filters = 0
    for stage, row in result["verified"].items():
        filters += row.get("filter_rows", 0)
        a = result["checked"][stage]["checks"]
        b = row["checks"]
        stages += f'<tr><th>{TITLES[stage]}</th><td>{row["rows"]:,}</td><td>{a:,}</td><td>{b:,}</td><td>{a-b:,}</td></tr>'
    for plan, data in result["plans"].items():
        if not data["sites"]:
            continue
        for i, site in enumerate(data["sites"]):
            c = esc(site["condition"])
            proved = site["status"] == "proved"
            desc = "증명 완료" if proved else "실행 시 검사"
            witness = site.get("counterexample")
            counter = ""
            if witness:
                fields = " · ".join(f"{k} = {v:,}" for k, v in witness.items())
                counter = f'<small>가능한 반례 &nbsp; {esc(fields)}</small>'
            details += f'<div class="ob"><div><small>{TITLES[plan]}</small><code>{c}</code>{counter}</div><b class="{"good" if proved else "keep"}">{desc}</b></div>'
        before, after = [esc(data["kernels"][m]) for m in ("checked", "verified")]
        details += f'<details><summary>{TITLES[plan]}에서 생성된 코드 비교</summary><p>모든 검사를 실행할 때</p><pre>{before}</pre><p>증명한 검사를 생략할 때</p><pre>{after}</pre></details>'
    return f"""
    <section id="{key}" class="case" {'hidden' if idx else ''}>
      <div class="lead"><div><h2>{name}</h2><p>{note}</p></div>
        <div class="ratio">{ratio:.2f}%<span>전체 검사 감소율</span></div></div>
      <div class="bar"><div style="width:{100-ratio:.5f}%"></div></div>
      <div class="legend"><span>실행한 검사 <b>{live:,}</b>회</span><span>생략한 검사 <b>{total-live:,}</b>회</span></div>
      <div class="pad">
      <h3>단계별 검사 횟수</h3>
      <div class="scroll"><table><thead><tr><th>단계</th><td>결과 행</td><td>모두 검사</td><td>증명 적용</td><td>생략</td></tr></thead>
      <tbody>{stages}</tbody><tfoot><tr><th>합계</th><td></td><td>{total:,}</td><td>{live:,}</td><td>{total-live:,}</td></tr></tfoot></table></div>
      <p class="note">별도로 WHERE 필터를 {filters:,}개 행에 적용했다. 두 실행 모드의 모든 단계 결과와 저장된 행이 일치했다.</p>
      <h3>컴파일러의 판단 <em>{result['proved']} / {result['sites']}개 증명</em></h3>
      {details}</div>
    </section>"""


CSS = """
:root{--ink:#172f38;--green:#007863;--rule:#dae2df;--muted:#4d636a}
*{box-sizing:border-box}body{margin:0;background:#f2f5f2;color:var(--ink);font:15px/1.65 system-ui,'Noto Sans CJK KR',sans-serif;word-break:keep-all;font-variant-numeric:tabular-nums}
main{max-width:940px;margin:0 auto;padding:36px 24px 70px}
header,.selector,.lead,.legend,.ob,h3{display:flex;align-items:center;justify-content:space-between;gap:14px}
header{border-bottom:1px solid #a2b4af;padding:0 0 12px;letter-spacing:.06em;font-size:13px}strong{font:800 23px monospace}header span{font-size:12px}
h1{font-size:clamp(26px,4.4vw,40px);line-height:1.35;margin:29px 0 4px;letter-spacing:-.045em}
p{margin:6px 0;color:var(--muted)}.selector{margin:22px 0 14px}label{font-weight:700}select{font:inherit;padding:9px 28px 9px 11px;color:var(--ink);border:1px solid #a4b7b2;border-radius:6px;background:white;max-width:100%}
section{border-radius:12px;border:1px solid var(--rule);background:white;overflow:hidden;margin-bottom:22px}
.lead{background:var(--ink);color:#fff;padding:28px 30px 18px;gap:40px}h2{margin:0;font-size:22px;letter-spacing:-.03em}.lead p{color:#dbe7e9;max-width:565px;font-size:14px}
.ratio{color:#85f0c7;font-size:43px;line-height:1.25;font-weight:700;letter-spacing:-.04em;text-align:right}
.ratio span{display:block;font-size:13px;letter-spacing:0;color:#dbe7e9;font-weight:400}
.bar{background:#85f0c7;height:12px;border-left:30px solid var(--ink);border-right:30px solid var(--ink)}
.bar div{height:100%;background:#94aab1}.legend{padding:10px 30px 21px;background:var(--ink);color:white;font-size:14px}
.legend span:last-child{color:#85f0c7}.pad{padding:24px 30px}h3{font-size:18px;margin:0 0 12px;letter-spacing:-.025em}
table{border-collapse:collapse;width:100%;text-align:right;white-space:nowrap}td,th{padding:9px 12px;border-bottom:1px solid var(--rule)}
th{text-align:left;font-weight:500}td:last-child{color:var(--green);font-weight:650}
thead{font-size:13px;background:#f0f5f3}tfoot{font-weight:700}tfoot th{font-weight:700}
.note,small{font-size:13px;color:var(--muted)}.note{margin:10px 0 28px}.ob{border-top:1px solid var(--rule);padding:12px 4px}
em,.ob b{font-size:13px;font-style:normal;white-space:nowrap}.good,em{color:var(--green)}.keep{color:#9b5005}
small{display:block;overflow-wrap:anywhere}code,pre{font:14px/1.55 ui-monospace,monospace;overflow-wrap:anywhere}
details{background:#f2f6f4;border-radius:6px;padding:10px 14px;font-size:14px;margin-bottom:12px}summary{cursor:pointer;color:var(--green);font-weight:600}
pre{overflow:auto;background:#17313b;color:#e4fff5;padding:14px;border-radius:6px;font-size:13px}
.scroll{overflow-x:auto}.foot{font-size:14px}.foot b{color:var(--ink)}
@media(max-width:620px){main{padding:20px 12px}.lead,.pad{padding:20px 15px}.lead,.selector{align-items:stretch;flex-direction:column;gap:8px}.ratio{text-align:left;font-size:36px}.ratio span{display:inline;margin-left:12px}.bar{border-width:15px}.legend{padding:10px 15px 16px;font-size:12px;gap:4px}
td,th{padding:8px 6px;font-size:12px}.ob{align-items:flex-start}h3{font-size:16px}code{font-size:12px}}
"""


def render(m, dest):
    cases = m["results"]
    options = "".join(f'<option value="{k}">{i:02d}　{CASES[k][0]}</option>' for i, k in enumerate(cases, 1))
    content = "".join(panel(k, v, i) for i, (k, v) in enumerate(cases.items()))
    timing = m["median_ms"]
    times = "".join(f'<tr><th>{TITLES[k]}</th><td>{timing["checked"][k]:.2f} ms</td><td>{timing["verified"][k]:.2f} ms</td></tr>'
                    for k in ("ingest","eligible","quote","save","execution"))
    prep = timing["verified"]["prepare"]
    dest.write_text(f"""<!doctype html>
<html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>VDB · 검증 실험 보고서</title><style>{CSS}</style>
<main><header><strong>VDB</strong><span>실험 보고서　/　입력 {m["n"]:,}행</span></header>
<h1>어떤 검사를 미리 끝낼 수 있을까?</h1>
<p>같은 계약을 두 방식으로 실행해 검사 횟수와 생성 코드를 비교했다. 여섯 가지 실험을 선택해 볼 수 있다.</p>
<div class="selector"><label for="case">실험 선택</label><select id="case">{options}</select></div>
<div aria-live="polite">{content}</div>
<section class="pad"><h3>실험 01의 실행 시간 <em>{m['pairs']}회씩 측정한 중앙값</em></h3>
<table><thead><tr><th>단계</th><td>모두 검사</td><td>증명 적용</td></tr></thead><tbody>{times}</tbody></table>
<p class="foot">컴파일과 계측을 제외한 메모리 실행 시간이다. 컴파일러가 두 방식의 코드와 검사 계측용 코드를 한 번에 생성한다. 증명 적용 실험의 준비 시간 중앙값은 {prep:.2f} ms였다. 단계별 중앙값의 합과 전체 중앙값은 다를 수 있다. 입력 비용과 측정 변동 때문에 검사 감소율과 전체 속도 개선율은 다르다.</p></section>
<section class="pad foot"><h3>측정 범위</h3>
<p><b>검사 한 번</b>은 필드 타입과 범위, 행 제약, 키 중복, 매개변수 또는 사전·사후조건 하나를 확인한 횟수다. 성공한 입력과 키·인수 검사는 처리 개수로 집계했고 행별 계약은 계측 코드로 셌다.</p>
<p>증명 비율의 분모는 컴파일러에 등록된 행별 계약이다. 전체 검사 감소율은 입력과 키, 인수까지 포함한다. 필터와 객체 구조 검사, 버전 확인, JSON 해석, 파일 입출력은 검사 횟수에서 제외했다.</p>
<p>Python {m["python"]} · Z3 {m["z3"]} · {m["system"]} · 단일 프로세스 · 고정 합성 데이터</p></section></main>
<script>
const select = document.querySelector('select');
function choose() {{
  for (const p of document.querySelectorAll('.case')) p.hidden = p.id !== select.value;
}}
select.addEventListener('change', choose);choose()
</script></html>""", encoding="utf-8")


if __name__ == "__main__":
    results = Path(__file__).resolve().parent/"results"
    render(json.loads((results/"metrics.json").read_text()), results/"report.html")
