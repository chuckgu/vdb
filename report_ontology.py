"""Generate a self-contained Korean explorer of the compiler output and trace."""
from html import escape
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "results"
data = json.loads((OUT/"ontology.json").read_text())
plan = data["plan"]
(OUT/"ontology-plan.json").write_text(json.dumps(plan, indent=2)+"\n")
artifacts = {
    "업무 정의": plan["source"],
    "물리 스키마": {"schema": plan["schema"], "references": plan["references"]},
    "검증 조건": {"transfers": plan["transfers"], "edits": plan["edits"], "required": plan["required"]},
    "증명 그래프": {k: plan[k] for k in ("roots", "derived", "refutations")},
    "변경 전파": {k: plan[k] for k in ("propagation", "children")}
}
blocks = "".join(f'<button aria-pressed="{str(i==0).lower()}">{label}</button>'
                 for i, label in enumerate(artifacts))
examples = "".join('<pre '+('hidden' if i else '')+'>'+escape(json.dumps(obj, indent=2))+'</pre>'
                   for i, obj in enumerate(artifacts.values()))

page = r"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 온톨로지와 증명</title>
<style>
*{box-sizing:border-box}
:root{--ink:#132e35;--dim:#52676a;--line:#d4dfdc;--accent:#006958;--green:#dbefe4;--red:#9b3d26;--orange:#fce8dc;--blue:#2550a3}
body{margin:0;background:#f5f7f3;color:var(--ink);font:15px/1.65 system-ui,"Noto Sans CJK KR",sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1130px;margin:auto;padding:0 32px 64px}header,.bar,.row,nav{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header{padding:24px 0 16px;border-bottom:1px solid #b7cbc4}
header b{font:bold 17px monospace;letter-spacing:2px}header small{font:12px monospace;letter-spacing:1.4px}
h1,h2,h3,p{margin:0}h1{font-size:clamp(29px,4vw,46px);letter-spacing:-.057em;line-height:1.22;margin:28px 0 10px}
h2{font-size:23px;letter-spacing:-.035em}h3{font-size:17px}p,small{color:var(--dim)}small,.note{font-size:13px}
.totals{display:grid;grid-template-columns:1.4fr 1fr 1fr 1fr;background:#113a3d;border-radius:14px;color:#fff;margin:22px 0 34px;padding:22px 0}
.totals div{padding:0 24px;border-right:1px solid #376062}.totals div:last-child{border:0}.totals small{color:#bcd9d5;display:block}.totals strong{font-size:clamp(21px,2.5vw,30px);letter-spacing:-.035em}.totals div:first-child strong{color:#aef1cc}
section{margin:28px 0}.num{font:700 14px monospace;color:var(--accent);margin-right:12px}
.sheet{background:#fff;border:1px solid var(--line);border-radius:15px;padding:20px;margin:12px 0}
button{font:inherit;font-size:14px;border:1px solid var(--line);border-radius:8px;background:#fff;color:var(--ink);padding:8px 12px;cursor:pointer}
button:hover{border-color:var(--accent)}button:focus-visible,summary:focus-visible{outline:3px solid var(--blue);outline-offset:2px}
#steps{display:grid;grid-template-columns:repeat(24,1fr);gap:5px;margin:14px 0 20px}
#steps button{background:var(--green);border:0;color:var(--accent);font:bold 14px monospace;min-height:36px;padding:4px 0;border-radius:6px}
#steps .bad,.bad{color:var(--red);background:var(--orange)}
#steps [aria-pressed=true]{outline:2px solid var(--ink);outline-offset:2px}
.good{color:var(--accent);background:var(--green)}.tag{display:inline-block;font-size:13px;padding:3px 9px;border-radius:6px;font-weight:650}
.status{display:grid;grid-template-columns:1fr 1fr;gap:18px;padding:17px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.big{font-size:21px;font-weight:720;margin:4px 0;letter-spacing:-.02em}
#explain{display:grid;grid-template-columns:1.45fr 1fr;gap:20px;padding-top:20px}
#nodes{display:grid;gap:6px;grid-template-columns:repeat(2,minmax(0,1fr))}
#nodes button{display:flex;justify-content:space-between;align-items:center;gap:5px;text-align:left;padding:8px 10px;font:14px monospace}
#nodes button[aria-pressed=true]{box-shadow:0 0 0 1px var(--accent) inset;border-color:var(--accent);background:#f2faf5}
#nodes .tag{font:600 12px system-ui;padding:3px 7px}
#trace{background:#f2f6f3;border-radius:10px;padding:16px;min-width:0}
#trace p{margin:6px 0}code,.mono{font-family:ui-monospace,monospace;overflow-wrap:anywhere;word-break:break-word}
#formula{display:block;margin:10px 0;color:var(--accent);font-size:14px}
#why{color:var(--ink)}#trace small{display:block}
table{border-collapse:collapse;width:100%;text-align:left}th,td{border-bottom:1px solid var(--line);padding:12px 8px;vertical-align:top}
th{font-weight:600;color:var(--dim);font-size:13px}tr:last-child td{border-bottom:0}td:first-child{font-weight:650}
.ledger{margin-top:16px;padding-top:14px;border-top:1px solid var(--line)}
nav{justify-content:flex-start;gap:6px;margin-bottom:12px}nav [aria-pressed=true]{color:white;background:var(--ink);border-color:var(--ink)}
pre{margin:0;border-radius:10px;max-height:380px;padding:18px;color:#ddf5eb;background:#143136;overflow:auto;font:14px/1.6 ui-monospace,monospace;white-space:pre-wrap;word-break:break-all}
details{margin:12px 0}summary{cursor:pointer;font-weight:650;color:var(--accent)}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:20px}
.grid strong{font-size:24px}.grid .meter{height:9px;border-radius:4px;background:#d6e6e1;margin:8px 0}.meter i{display:block;background:var(--accent);border-radius:4px;height:100%;min-width:1px}
footer{border-top:1px solid var(--line);margin-top:24px;padding-top:20px}
@media(max-width:920px){#steps{grid-template-columns:repeat(12,1fr)}#explain{grid-template-columns:1fr}.totals div{padding:0 12px}.totals strong{font-size:20px}}
@media(max-width:720px){main{padding:0 14px 32px}.totals{grid-template-columns:1.4fr 1fr;row-gap:14px;padding:15px 0}.totals div:nth-child(2n){border:0}
.status,.grid{grid-template-columns:1fr}.sheet{padding:14px}h2{font-size:20px}.big{font-size:18px}#steps{grid-template-columns:repeat(6,1fr);gap:8px}#nodes button{font-size:12px;padding:7px}#nodes{grid-template-columns:1fr}
td,th{padding:8px 5px;font-size:13px}header small{font-size:10px}.totals strong{font-size:clamp(15px,4.4vw,20px)}.totals small{font-size:12px}.totals div{padding:0 9px}.sheet table{table-layout:fixed}.sheet td:first-child,.sheet th:first-child{width:22%}.num{margin-right:8px}}
</style>
<main>
<header><b>VDB <span style="color:#00755c">/</span> ONTOLOGY</b><small>실측 기록 &nbsp; · &nbsp; 01 — 24</small></header>
<h1>업무 규칙에서 실행 가능한 증명까지</h1>
<p>100만 계좌에서 에이전트 8개가 송금하고 준비금을 조정했다. 컴파일러에 제공한 입력은 개념 4개, 관계 2개, 업무 조건 6개다.</p>
<div class="totals">
<div><small>시작과 종료 시점의 계좌 총액</small><strong id="amount"></strong> 원</div>
<div><small>송금 커밋</small><strong id="commits"></strong> 건</div>
<div><small>준비금 부족 차단</small><strong id="blocked"></strong> 건</div>
<div><small>전체 재계산과 일치</small><strong>24 / 24</strong> 회</div>
</div>
<section>
<div class="bar"><h2><span class="num">01</span>준비금 변경과 증명 전파</h2><small>회차를 선택하세요　<span class="tag good">반영</span> <span class="tag bad">거절</span></small></div>
<div class="sheet">
<div class="row"><h3 id="wave"></h3><span id="revision" class="mono note"></span></div>
<div id="steps" aria-label="회차 선택"></div>
<div class="status" aria-live="polite">
<div><div class="row"><b>준비금 여유액</b><span id="state" class="tag"></span></div><div class="big" id="change"></div><p id="reason"></p></div>
<div><b>이번 회차의 검증</b><div class="big" id="work"></div><p id="cost"></p></div>
</div>
<div id="explain">
<div><div class="row" style="margin-bottom:10px"><h3>공개된 증명 7개</h3><small>조건을 선택해 근거 확인</small></div><div id="nodes"></div></div>
<div id="trace" aria-live="polite"><div class="row"><b class="mono" id="name"></b><span class="tag" id="truth"></span></div><code id="formula"></code><p id="why"></p><small id="method"></small><small id="age"></small></div>
</div>
<div class="ledger note" id="ledger"></div>
</div>
<p class="note">여유액은 준비금 합계에서 계좌 총액을 뺀 값이다. 거절한 회차의 검증 건수에는 폐기한 후보에 대한 검사도 포함한다. 증명 값은 커밋된 상태만 표시한다.</p>
</section>
<section>
<h2><span class="num">02</span>컴파일러가 생성한 구조</h2>
<div class="sheet">
<table><thead><tr><th>입력</th><th>컴파일 결과</th><th>실행 시 확인</th></tr></thead>
<tbody>
<tr><td>개념 4개</td><td>테이블 4개, 고유한 ID 타입, KRW 정수 범위</td><td>기본 키 중복, 자료형과 범위</td></tr>
<tr><td>소유 관계</td><td><code>Account.owner → Customer.id</code></td><td>초기 소유자 100만 건의 존재 여부</td></tr>
<tr><td>송금 관계</td><td>검증 조건 11개 중 10개 증명. 두 계좌 합계의 변화량 0</td><td>입력·계좌·동시성 검사와 출금 가능액 확인</td></tr>
<tr><td>합계 조건 5개</td><td>기본 조건 3개와 파생 조건 4개. 그중 2개는 등식으로 새로 도출</td><td>준비금 변경분과 영향을 받는 조건만 갱신</td></tr>
</tbody></table>
<div style="margin:16px 0 12px"><b>원본과 생성 결과</b></div>
<nav id="tabs">@@TABS@@</nav><div id="examples">@@EXAMPLES@@</div>
</div>
</section>
<section>
<h2><span class="num">03</span>같은 시점의 조건 7개를 확인하는 비용</h2>
<div class="sheet">
<div class="grid">
<div><p>전체 합계 재계산</p><strong id="full"></strong><div class="meter"><i style="width:100%"></i></div><small>회당 1,001,001행에서 합계를 다시 계산</small></div>
<div><p>저장한 증명 조회</p><strong id="fast"></strong><div class="meter"><i id="bar"></i></div><small>회당 원본 행 읽기 0건, 조건식 재평가 0건</small></div>
</div>
<p class="ledger note">각 회차의 동기화를 마친 뒤 두 방식의 순서를 교대로 바꿔 측정한 24회 중앙값이다. 송금, 변경 계좌 동기화, 준비금 쓰기와 증명 유지 비용은 제외했다. 조회 시간으로 전체 처리량을 추정할 수 없다.</p>
</div>
<details open><summary>실험 범위와 감사 기록</summary><p id="audit" style="margin-top:10px"></p><p>준비금 쓰기는 매회 송금 스트림 8개가 진입한 상태에서 요청했다. 엔진은 해당 송금 처리가 끝날 때까지 기다린 뒤 준비금 변경을 검사했다. 한 프로세스 안의 인메모리 실험이며, 분산 커밋과 장애 복구 성능은 측정하지 않았다.</p></details>
</section>
<footer class="note">VDB · 이 문서는 저장된 실측 자료를 탐색한다. 회차와 조건을 바꾸면 해당 시점에 기록한 결과가 표시된다.</footer>
</main>
<script>
const D=@@DATA@@, S=D.summary, P=D.plan, el=id=>document.getElementById(id), put=(id,v)=>el(id).textContent=v, fmt=v=>v.toLocaleString('ko-KR'), sign=v=>(v>0?'+':'')+fmt(v)+'원'
let index=2, focusKey='buffer'
const labels=['books','backing','cushion','covered','buffer','via_books_buffer','via_books_cushion']
const desc={books:'계좌 총액과 채무 총액이 같다.',backing:'준비금이 채무 총액 이상이다.',covered:'준비금이 계좌 총액 이상이다.',cushion:'채무보다 준비금이 200원 이상 많다.',buffer:'채무보다 준비금이 100원 이상 많다.',via_books_buffer:'계좌 총액보다 준비금이 100원 이상 많다.',via_books_cushion:'계좌 총액보다 준비금이 200원 이상 많다.'}
put('amount',fmt(D.audit.current_total));put('commits',fmt(S.commits));put('blocked',S.blocked)
put('full',(S.checked_ns/1e6).toFixed(2)+' ms');put('fast',(S.verified_ns/1e3).toFixed(2)+' µs')
el('bar').style.width=100*S.verified_ns/S.checked_ns+'%'
put('audit','전체 요청 '+fmt(S.commits+S.rejected)+'건 중 '+fmt(S.rejected)+'건은 출금 가능액 부족으로 거절했다. 커밋한 모든 영수증을 재생한 결과 최저 잔액은 '+D.audit.minimum_balance_ever+'원이었다. 마지막에 C++ 원장 100만 행과 조회용 사본을 비교했고 모든 잔액과 소유자 참조를 확인했다.')
const tabs=Array.from(el('tabs').children)
tabs.forEach((b,i)=>b.onclick=()=>tabs.forEach((t,j)=>{t.setAttribute('aria-pressed',i===j);el('examples').children[j].hidden=i!==j}))
D.rounds.forEach((r,i)=>{
 let b=document.createElement('button');b.textContent=r.step;b.title=r.step+'회 · 제안 '+sign(r.proposed)
 if(r.violations.length)b.className='bad'
 b.setAttribute('aria-label',b.title+(r.violations.length?' 거절':' 반영'))
 b.onclick=()=>{index=i;draw()};el('steps').append(b)
})
labels.forEach((k,i)=>{
 let b=document.createElement('button');b.append(document.createTextNode(k),document.createElement('span'))
 b.onclick=()=>{focusKey=k;trace()};el('nodes').append(b)
})
function badge(b,v){b.textContent=v?'참':'거짓';b.className='tag '+(v?'good':'bad')}
function trace(){
 const r=D.rounds[index], k=focusKey, evidence=r.nodes[k]
 labels.forEach((key,i)=>{const b=el('nodes').children[i];b.setAttribute('aria-pressed',key===k);badge(b.lastChild,r.values[key])})
 put('name',k);badge(el('truth'),r.values[k]);put('formula',(P.derived[k]||P.roots[k]).predicate)
 put('why',desc[k]);let msg
 if(!evidence)msg='기본 조건 · '+(k==='books'?'송금으로 총액이 변하지 않아 초기 증명을 유지했다.':'준비금이 바뀌면 갱신된 합계로 평가한다.')
 else if(evidence.method==='scalar')msg='직접 비교 · 200원 조건이 거짓이어도 100원 조건은 참일 수 있어 두 합계로 다시 판정했다.'
 else msg=(evidence.method==='refutation'?'반증':'함의')+' · '+evidence.support.map(x=>x.startsWith('!')?x.slice(1)+' 거짓':x+' 참').join(' + ')+' → '+(r.values[k]?'참':'거짓')
 put('method',msg);put('age',evidence?'현재 근거를 확정한 리비전 '+fmt(evidence.evidence_revision):'필수 여부 · '+(P.required.includes(k)?'위반 시 거절':'관찰 전용'))
}
function draw(){
 const r=D.rounds[index], w=r.work.reserve, bad=r.violations.length>0
 Array.from(el('steps').children).forEach((b,i)=>b.setAttribute('aria-pressed',i===index))
 put('wave',r.step+'회차 · '+(index%2===0?'전체 계좌에 분산':'4,096개 계좌에 집중'));put('revision','REV '+fmt(r.revision))
 put('state',bad?'변경 거절':'변경 반영');el('state').className='tag '+(bad?'bad':'good')
 put('change',sign(r.old)+' → '+sign(r.proposed)+' 제안')
 put('reason',bad?'backing과 covered 위반으로 '+sign(r.applied)+'을 유지했다.':'준비금 합계 '+fmt(r.amounts.Reserve_amount)+'원으로 확정했다.')
 put('work','기본 검사 '+w.checks+'회 · 파생 방문 '+w.visited+'/4')
 put('cost','파생 조건을 직접 계산한 횟수는 '+w.scalar+'회다. 송금에 따른 합계 재계산은 없었다.')
 put('ledger','송금 '+fmt(r.commits)+'건 커밋　/　'+fmt(r.rejected)+'건 거절　/　변경 계좌 '+fmt(r.sync_keys)+'개 동기화　/　전체 재합산 결과 일치')
 trace()
}
draw()
</script></html>
"""
page = (page.replace("@@TABS@@", blocks).replace("@@EXAMPLES@@", examples)
        .replace("@@DATA@@", json.dumps(data, separators=(",", ":")).replace("<", r"\u003c")))
(OUT/"ontology.html").write_text(page)
