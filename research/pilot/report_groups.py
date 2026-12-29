"""Render the measured joins and aggregate proofs, with exact integer formatting."""
import json
from html import escape
from pathlib import Path

from report import CSS

LABELS = {
    "direct": ("기본키로 세 테이블 연결", "주문 한 건은 상점과 요율에 각각 최대 한 건씩 연결된다. 필터를 통과한 주문마다 최소 5,000원이 남고, 상점당 한 번 차감할 유보액은 최대 5,000원이다."),
    "copy": ("같은 집계를 JSON으로 재입력", "결과 행은 동일하다. 재입력 시 금액 타입은 확인하지만 기존 조회에서 증명한 매출과 수수료의 관계는 사라진다. 재입력 검사도 전체 횟수에 포함했다."),
    "no_filter": ("주문별 최소 금액 조건 제거", "기본키 덕분에 합계의 상한은 유지된다. 수수료와 유보액을 감당할 수 있는지는 각 그룹에서 확인해야 한다."),
    "wide": ("주문 ID의 범위 확대", "입력값과 쿼리는 기본 실험과 같다. 주문 ID 상한만 100만에서 64비트 양의 정수 최댓값으로 늘렸다. 정산액의 64비트 범위를 보장할 수 없게 된다."),
    "many": ("상점별 태그를 그대로 조인", "상점마다 태그가 두 개여서 주문 한 건이 두 행이 된다. 매출과 수수료가 모두 두 배로 집계된다. 주문과 태그의 가능한 조합까지 고려하면 합계 상한이 커진다."),
    "many_raw": ("태그 조인과 최소 금액 조건 제거", "그룹당 가능한 행 수가 많고 각 행에 얼마가 남을지 알 수 없다. 정산 가능 여부와 64비트 범위를 모두 실행할 때 검사한다."),
    "having": ("태그 조인 후 HAVING 적용", "집계 후 행 수가 100만 이하인 그룹만 사용한다. 두 검사 모두 증명되지만 HAVING을 평가하는 비용은 남는다. 중복된 매출도 그대로 남는다."),
    "dedup": ("태그를 상점별로 먼저 집계", "태그를 먼저 상점당 한 행으로 줄이고 at_most_one 조건을 걸어 조인했다. 모든 상점에 태그가 있는 이 데이터에서는 기본 실험과 결과가 같다."),
}
EXTRA = """
section.case{overflow:hidden}
.selector select{width:350px}
.trace{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--rule);border-bottom:1px solid var(--rule)}
.trace div{background:#f9fbfa;padding:18px 10px;text-align:center}
.trace strong{display:block;font:700 23px/1.4 system-ui;color:var(--ink)}
.ratio{white-space:nowrap}.ratio span{letter-spacing:-.02em}
span.proved,span.runtime{font-weight:700;white-space:nowrap}
.proved{color:#007863}.runtime{color:#a24608}
.wrap{overflow-wrap:anywhere}.sub{border-bottom:1px solid #e1e7e4;margin:14px 0 18px;padding-bottom:18px}
.facts{padding:10px 14px;background:#f2f6f4;color:var(--ink);margin-bottom:20px}
.facts small{font-size:13px;margin:5px 0}
table td:last-child{color:inherit}tr td.positive{color:#007863}
@media(max-width:650px){.trace{grid-template-columns:repeat(2,1fr)}.trace div{padding:8px}.trace strong{font-size:19px}
.selector{align-items:stretch;flex-direction:column;gap:8px}.selector select{width:100%;font-size:13px}.ratio{font-size:27px}.ratio span{font-size:12px}
table{font-size:12px}th,td{padding:8px 4px}.ob{overflow-wrap:anywhere}details{padding:8px}header span{font-size:11px}}
"""


def fmt_pct(a, b):
    return f"{100*(a-b)/a:.2f}".rstrip("0").rstrip(".") + "%" if a else "—"


def status(site):
    return '<span class="proved">증명</span>' if site["status"] == "proved" else '<span class="runtime">실행</span>'


def panel(k, case):
    title, note = LABELS[k]
    plan = case["plans"]["totals"]
    trace = case["verified"]["totals"]
    info = trace["aggregate"]
    result = case["plans"]["settle"]
    before, after = case["counts"]["settle"]
    number = sum(site["status"] == "proved" for site in result["sites"])
    flow = [(trace["joins"][0]["probes"], "입력 주문"), (info["input_rows"], "조인 결과"),
            (info["members"], "합산한 행"), (trace["rows"], "정산 그룹")]
    figures = "".join(f'<div><small>{label}</small><strong>{v:,}</strong></div>' for v, label in flow)
    metric = ""
    for name, label in [("settle", "정산 계산만"), ("post", "정산과 저장"), ("total", "입력부터 전체")]:
        a, b = case["counts"][name]
        metric += f'<tr><th>{label}</th><td>{a:,}</td><td>{b:,}</td><td class="positive">{fmt_pct(a,b)}</td></tr>'
    reasons = ""
    for i, site in enumerate(result["sites"]):
        runtime = case["verified"]["settle"]["hits"][i]
        reasons += f'<div class="ob"><div><small>{["유보액 차감 가능", "정산액 범위"][i]}</small><code>{escape(site["condition"])}</code></div><b>{status(site)} · {runtime:,}회</b></div>'
    bounds = plan["types"]["lines"]["range"]
    tops = plan["types"]["revenue"]["range"]
    max_rows = f"{bounds[1]:,}" if bounds else "미결정"
    cap = f"{tops[1]:,}" if tops else "미결정"
    example = case["example"]
    receipt = (f'상점 {example["shop"]}의 합산 행은 {example["lines"]}개다. 매출 {example["revenue"]:,}원에서 '
               f'수수료 {example["fees"]:,}원과 유보액 {example["s_reserve"]:,}원을 빼면 '
               f'<b>{example["revenue"]-example["fees"]-example["s_reserve"]:,}원</b>이다.') if example else ""
    code = "".join(f'<p>{title}</p><pre>{escape(result["kernels"][mode])}</pre>'
                   for title, mode in [("모두 검사", "checked"), ("증명 적용", "verified")])
    return f"""
    <section class="case" id="{k}" {'hidden' if k!='direct' else ''}>
      <div class="lead"><div><h2>{title}</h2><p>{note}</p></div>
      <div class="ratio">{number} / 2<span>정산 조건 사전 증명</span></div></div>
      <div class="trace">{figures}</div>
      <div class="pad">
      <h3>집계 결과를 받은 다음 연산 <em>검사 {before:,} → {after:,}회</em></h3>
      {reasons}
      <details><summary>생성한 정산 코드 비교</summary>{code}</details>
      <h3>검사 횟수 <em>각 행은 누적 범위</em></h3>
      <div class="scroll"><table><thead><tr><th>범위</th><td>모두 검사</td><td>증명 적용</td><td>감소율</td></tr></thead>
      <tbody>{metric}</tbody></table></div>
      <p class="note">저장 시 열 타입 2개는 증명했고, 기본키 중복은 그룹마다 검사했다. 조인 조회, 필터, 합산 연산은 이 횟수에서 제외했다.</p>
      <h3>그룹당 상한과 실제 데이터</h3>
      <div class="facts"><small>컴파일러가 추론한 최대 행 수　{max_rows}</small><small>추론한 매출 상한　{cap}원</small>
      <small>관측한 최대 행 수　{info['largest_group']:,}</small></div>
      <p class="wrap">{receipt}</p>
      </div></section>"""


def render(metrics, dest):
    cases = metrics["cases"]
    opts, panels, summary = "", "", ""
    for i, (k, c) in enumerate(cases.items(), 1):
        opts += f'<option value="{k}">{i:02d}　{LABELS[k][0]}</option>'
        panels += panel(k, c)
        sites = c["plans"]["settle"]["sites"]
        summary += f'<tr><th>{i:02d} {LABELS[k][0]}</th><td>{status(sites[0])}</td><td>{status(sites[1])}</td><td>{c["counts"]["settle"][1]:,}</td></tr>'
    t = metrics["median_ms"]
    timing = "".join(f'<tr><th>{name}</th><td>{t["checked"][k]:.3f} ms</td><td>{t["verified"][k]:.3f} ms</td></tr>'
                     for k, name in [("compile","준비 · 별도 측정"), ("ingest","외부 입력"), ("totals","조인과 집계"),
                                     ("settle","정산 계산"), ("save","저장"), ("post","정산과 저장"), ("execution","전체 실행")])
    dest.write_text(f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>VDB · 조인과 집계의 증명</title>
<style>{CSS}{EXTRA}</style>
<main><header><strong>VDB</strong><span>조인과 집계　/　합성 주문 {metrics['input_rows']['orders']:,}건</span></header>
<h1>합계를 다음 계산에 써도 안전할까?</h1>
<p>주문과 상점, 요율을 조인한 뒤 상점별 매출과 수수료를 합산했다. 유보액을 한 번 차감하는 다음 계산에 어떤 검사가 남는지 비교한다.</p>
<div class="selector"><label for="case">실험 선택</label><select id="case">{opts}</select></div>
<div aria-live="polite">{panels}</div>
<section class="pad"><h3>여덟 가지 실험의 정산 검사</h3>
<div class="scroll"><table><thead><tr><th>실험</th><td>차감 가능</td><td>금액 범위</td><td>실행 횟수</td></tr></thead><tbody>{summary}</tbody></table></div>
<p class="foot">모든 실험에서 두 실행 모드의 집계와 정산 결과를 비교하고 SQLite로 계산한 값과 대조했다. 조인에서 매칭되지 않은 주문은 제외했다.</p></section>
<section class="pad"><h3>실험 01의 시간 <em>{metrics['pairs']}회씩 중앙값</em></h3>
<table><thead><tr><th>단계</th><td>모두 검사</td><td>증명 적용</td></tr></thead><tbody>{timing}</tbody></table>
<p class="foot">메모리 실행 시간에서 준비·컴파일과 계측은 제외했다. 두 모드가 같은 컴파일러를 사용한다. 단계별 중앙값의 합은 전체 중앙값과 다를 수 있다. 전체 시간은 입력과 조인 비용 및 실행 환경의 영향을 받는다.</p></section>
<section class="pad foot"><h3>측정 기준</h3>
<p>정산 검사마다 실행한 분기를 직접 세었다. 외부 입력 타입, 키 검사는 성공한 행 수와 규칙 수를 곱했다. 검사 하나는 CPU 명령 하나와 다르다. 합계는 임의 정밀도로 계산하며 64비트 정수 범위는 정산 결과의 계약이다.</p>
<p>각 실험의 집계에는 서로 다른 행이 포함될 수 있다. 특히 태그를 직접 조인하면 매출이 중복된다. 숫자 범위를 증명해도 중복 정산이 방지되지는 않는다.</p>
<p>Python {metrics['python']} · Z3 {metrics['z3']} · SQLite {metrics['sqlite']} · 단일 프로세스</p></section></main>
<script>
const select=document.querySelector('select');
function choose(){{for(const p of document.querySelectorAll('.case'))p.hidden=p.id!==select.value}}
select.addEventListener('change',choose);choose()
</script></html>""", encoding="utf-8")


if __name__ == "__main__":
    dest = Path(__file__).resolve().parent/"results"
    render(json.loads((dest/"groups.json").read_text()), dest/"groups.html")
