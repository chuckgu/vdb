"""Build a portable trace viewer from the checked experiment, without live DB access."""
import json
from statistics import median

from bench_repair import OUTPUT, summary
from bench_context_graph import OVERRIDES
from examples.context_graph import model, scenarios

data = json.loads(OUTPUT.read_text())
runs = data["runs"]
policies = {k:r for k,r in runs.items() if k in ("newPolicy", "policy")}
data["policyTotals"] = {}
for mode, totals in data["totals"].items():
    assert totals == summary(runs,mode)
    data["policyTotals"][mode] = summary(policies,mode)
for k,run in runs.items():
    before, after = run["incremental"], run["repair"]
    proofs = after["update"]["repair"]["plans"]
    assert set(proofs) == set(before["update"]["plans"])
    assert before["intents"] == after["intents"]
    for label, proof in proofs.items():
        index = int(label[1:])
        kept = label not in after["update"]["plans"]
        assert kept == ("selected" in proof)
        if kept:
            assert proof["selected"] == after["intents"][index]
            assert set(proof["after"]) == set(proof["derived"] + proof["reused"])
    for case in run.values():
        case["ms"] = round(median(x["total_ns"] for x in case["samples"])/1e6,2)
data["edits"] = scenarios()
data["overrides"] = OVERRIDES
data["labels"] = model["workflow"]["language"]["labels"]
html = r'''<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 정책 변경과 증명 복구</title>
<style>
*{box-sizing:border-box}
:root{--ink:#14323b;--green:#086855;--line:#d6e2df;--mute:#506973;--pale:#f1f6f4;--orange:#944511}
body{margin:0;background:#f5f7f5;color:var(--ink);font:15px/1.6 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1140px;margin:auto;padding:24px 32px 42px}
header,.row,nav{display:flex;align-items:center;justify-content:space-between;gap:9px;flex-wrap:wrap}
header{font-size:13px;border-bottom:1px solid var(--line);padding-bottom:16px;color:var(--mute)}
header b{background:#153942;color:white;letter-spacing:.08em;padding:5px 10px;border-radius:5px;margin-right:10px}
h1,h2,h3,p{margin:0}h1,h2,h3,strong{line-height:1.4;letter-spacing:-.035em}h1{font-size:clamp(27px,3.3vw,38px);margin:25px 0 7px;text-wrap:balance}
h2{font-size:21px}h3{font-size:17px}p,small,footer{color:var(--mute)}small,footer{font-size:13px}
article,section.hero{background:white;border:1px solid var(--line);border-radius:15px;padding:22px 24px;margin:18px 0}
section.hero{display:grid;grid-template-columns:1.25fr 1fr .9fr;gap:22px;align-items:center;background:#103841;color:#fff;padding:22px 26px;border:0}
.hero div+div{border-left:1px solid #3c5e64;padding-left:22px}
.hero strong{display:block;font-size:clamp(24px,3.05vw,35px);margin:5px 0}
.hero em{color:#8de6bf;font-style:normal}.hero small{color:#c7dcda}
button,select{font:inherit;font-size:14px;padding:7px 12px;max-width:100%;cursor:pointer;border:1px solid #c9d9d4;border-radius:8px;background:white;color:var(--ink)}
button:hover,select:hover{border-color:var(--green)}button[aria-pressed=true]{background:var(--green);border-color:var(--green);color:white}
button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #efa544;outline-offset:2px}
nav{justify-content:start;gap:6px;margin:14px 0}select{font-weight:600;flex:1;min-width:0;text-overflow:ellipsis}
#desc{font-size:15px}.note{font-size:14px;margin-top:10px}
#tag{color:var(--green);background:#def4eb;border-radius:6px;padding:5px 10px;font-size:13px;font-weight:650}#tag.hit{color:var(--orange);background:#fff0dc}
.panel{margin-top:13px;background:var(--pale);border-radius:10px;padding:16px 18px}
#path{display:flex;align-items:stretch;gap:8px;margin-bottom:12px}
#path div{min-width:0;flex:1;padding:10px 12px;border:1px solid #d8e5df;background:white;border-radius:8px;font-size:14px}
#path div.hit{border-color:#efbd89;background:#fff7ed}#path b,#path small{display:block}
#path span{align-self:center;color:#587178;font-weight:bold}
#why{font-size:14px}#compare{font-size:14px;margin-top:5px}
details{margin-top:10px}summary{font-size:14px;color:var(--green);cursor:pointer;font-weight:650}
pre{white-space:pre-wrap;overflow-wrap:anywhere;color:#e1faf4;background:#163b42;padding:13px;border-radius:9px;max-height:350px;overflow:auto;font:13px/1.6 ui-monospace,monospace}
table{width:100%;border-collapse:collapse;text-align:right;margin:12px 0}th,td{border-bottom:1px solid #e0eae6;padding:9px 8px}
th{font-size:13px;color:var(--mute)}th:first-child,td:first-child{text-align:left}
tbody tr:last-child{background:#e2f6ee;color:var(--green);font-weight:650}
#costs{background:var(--pale);border-radius:10px;padding:13px 15px;font-size:14px}
@media(max-width:760px){
main{padding:17px 13px 34px}article{padding:16px 14px}header,small{font-size:12px}h2{font-size:19px}
section.hero{grid-template-columns:1fr 1fr;gap:13px;padding:17px;font-size:14px}
.hero strong{font-size:23px}.hero div:nth-child(1){grid-column:1/-1;border-bottom:1px solid #3c5e64;padding-bottom:10px}.hero div:nth-child(2){border:0;padding:0}.hero div+div{padding-left:10px}.hero small{font-size:12px}
nav button{font-size:13px;padding:6px 9px}
select{flex-basis:100%;width:100%;font-size:14px}
.panel{padding:13px}#path{flex-direction:column;gap:4px}#path span{line-height:1;transform:rotate(90deg)}
#path div{padding:7px 10px}th,td{font-size:12px;padding:7px 3px}th{word-break:normal}
}
#plans{display:flex;gap:6px;flex-wrap:wrap;margin:13px 0}
#plans button{padding:5px 10px;font-size:13px;font-weight:600}
#plans .hit:not([aria-pressed=true]){background:#fff3e6;border-color:#fed2a5;color:var(--orange)}
#plans .kept:not([aria-pressed=true]){background:#e6f6ee;color:var(--green);border-color:#c3e7d6}
#plans button[aria-pressed=true]{box-shadow:0 0 0 2px #fff,0 0 0 3px #086855}
.tagline{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:15px 0 10px}
#case{font-size:20px}#relation{margin-top:7px;color:var(--green);font-weight:600}
#answer{margin-top:10px;border-top:1px solid var(--line);padding-top:10px}
#bar{display:flex;gap:3px;height:9px;margin:8px 0 10px}
#bar i{background:#098166;border-radius:2px}#bar i+i{background:#70bba8}#bar i:last-child{background:#e8a061}
#context{font-size:13px;font-weight:500;color:var(--mute)}
#time td:nth-child(n+2){white-space:nowrap}#time tbody tr:last-child{background:transparent;color:inherit;font-weight:normal}
#time{font-size:14px}
#costs strong{color:var(--ink)}
.switch{display:flex;gap:5px}
@media(max-width:600px){
#time td:first-child{width:37%}.switch button{font-size:13px;padding:5px 9px}
#costs{padding:10px}#path div{overflow-wrap:anywhere}#case{font-size:18px}#tag{font-size:12px}
}
</style></head><body><main>
<header><span><b>VDB</b>검증 컴파일러 연구</span><span>업무 맥락 · 증명 복구</span></header>
<h1>규칙이 바뀌면 어떤 답변을 다시 쓸 수 있을까?</h1>
<div class="row"><p>이전 증명의 유효 범위와 새 정책이 허용한 해석을 비교했습니다.</p>
<div class="switch"><button id="all" aria-pressed="true">변경 5종</button><button id="two" aria-pressed="false">조직 정책 2종만</button></div></div>
<section class="hero" aria-live="polite">
<div>전체 재검증 시간<strong id="timing"></strong><small id="timed"></small></div>
<div>다시 설치할 계획<strong id="plansN"></strong><small id="retained"></small></div>
<div>변경으로 생긴 질문<strong id="extra"></strong><small id="wrong"></small></div>
</section>
<article>
<div class="row"><h2>변경별 증명 확인</h2><small>선택적 무효화 → 증명 복구</small></div>
<nav id="edits" aria-label="변경 시나리오"></nav>
<p id="desc"></p>
<div id="bar" aria-hidden="true"></div>
<small id="counts"></small>
<div id="plans" aria-label="영향을 받은 실행 계획"></div>
<div class="panel" aria-live="polite">
<div class="row"><h3 id="case"></h3><span id="tag"></span></div>
<div id="context"></div>
<div class="tagline"><b id="relation"></b></div>
<div id="path"></div>
<p id="why"></p><p id="answer"></p>
<details id="raw"><summary>함의 방향과 반례, 결정 근거 보기</summary><pre id="code"></pre></details>
</div>
</article>
<article>
<div class="row"><h2>재검증 비용은 어디서 바뀌었나</h2><small id="scope"></small></div>
<table id="time"><thead><tr><th>측정 항목</th><th>선택적 무효화</th><th>증명 복구</th></tr></thead>
<tbody id="totals"></tbody></table>
<div id="costs"></div>
<p class="note">변경을 반영하는 동안에는 DB 잠금을 유지합니다. 기존 계획을 살릴 수 없는 경우에도 검사를 시도하므로 반영 시간이 늘어날 수 있습니다. 전체 시간에는 잠금을 잡은 동안의 검증, 필요한 요청 재해석, 계획 재등록과 질문 생성이 포함됩니다.</p>
<details><summary>변경별 검사 횟수와 시간 비교</summary><table>
<thead><tr><th>변경</th><th>Z3 호출</th><th>전체 시간 (ms)</th></tr></thead><tbody id="costrows"></tbody></table>
<p class="note">변경별 시간은 각 변경의 중앙값입니다. 합계는 같은 회차의 시간을 합한 뒤 구한 중앙값입니다. Z3 횟수는 Solver.check 호출만 셉니다.</p></details>
</article>
<footer id="method"></footer>
</main><script>
const D=__DATA__, $=id=>document.getElementById(id), put=(id,text)=>$(id).textContent=text
const names={newPolicy:'매출 정책 추가',policy:'매출 정책 수정',assignment:'담당자 이동',role:'재고 기본값 변경',report:'보고서 변경'}
const initial={newPolicy:'p41',policy:'p7',assignment:'p70',role:'p14',report:'p5'}
const describe={
 newPolicy:'분석팀이 매출을 집계할 때 배송 완료액을 우선합니다. 배송일과 주문일 중 무엇을 쓸지는 아직 정하지 않았습니다.',
 policy:'재무팀의 매출 기본값을 환불 차감 후 순결제액에서 총결제액으로 바꿨습니다.',
 assignment:'배송 담당자가 상품 기획으로 이동했습니다. 매출 기준일이 바뀌고 주문 건수의 기본값이 사라졌습니다.',
 role:'분석 역할의 기본 재고 기준을 예약 물량을 포함한 실물 재고로 정했습니다.',
 report:'월간 고객별 매출 보고서에서 기간 필터의 기준을 주문일에서 배송일로 바꿨습니다.'}
const type={equivalent:'동치',strengthened:'강화',weakened:'완화',incomparable:'서로 함의하지 않음'}
const labels=goals=>goals.map(g=>D.labels[g]).join(' / ')||'허용된 해석 없음'
const diff=(a,b)=>((1-b/a)*100).toFixed(1)
const ms=n=>n.toLocaleString('ko-KR',{minimumFractionDigits:1,maximumFractionDigits:1})
const pairs=(a,b)=>a+' → '+b
const active=(element,state)=>element.setAttribute('aria-pressed',String(state))
function button(parent,key,text,fn){
 const b=document.createElement('button')
 b.textContent=text;b.dataset.key=key;b.onclick=()=>fn(key);$(parent).appendChild(b);return b
}
function mark(parent,key){
 for(const b of $(parent).children)active(b,b.dataset.key===key)
}
function outcome(key,label){
 const r=D.runs[key],x=r.repair,p=x.update.repair.plans[label],id=Number(label.slice(1))
 if(x.extra.includes(id))return '다시 질문'
 if(x.update.plans.includes(label))return '재설치'
 if(r.incremental.extra.includes(id))return '답변 유지'
 return p.derived.length?'증명 추가':'재사용'
}
function focusPlan(key,label){
 mark('plans',label)
 const id=Number(label.slice(1)),trial=D.runs[key],r=trial.repair,a=r.update.repair,
 p=a.plans[label],s=D.sessions[id],ctx=s.binding,status=outcome(key,label)
 const scope=a.scopes.find(x=>x.user===ctx.user&&x.window[0]<=ctx.day&&ctx.day<x.window[1]&&
  (key!=='assignment'||x.topic===(p.goal==='ordersPlaced'?'주문 건수':'매출')))
 const kept=!r.update.plans.includes(label)
 put('case',s.text)
 put('context',[ctx.user,ctx.task,'기준일 '+ctx.day,ctx.report,s.month?'조회 기간 ['+s.month.join(', ')+')':''].filter(Boolean).join('  ·  '))
 put('tag',status);$('tag').className=kept?'':'hit'
 const rel=p.implication
 const local=rel.old_implies_new?(rel.new_implies_old?'동치':'완화'):(rel.new_implies_old?'강화':'서로 함의하지 않음')
 put('relation',(scope?'주제의 기본 선택 규칙은 '+type[scope.choices.relation]:'보고서 정의 변경')+'  ·  이 요청의 후보 집합은 '+local)
 const parts=[['기존 계획이 보장한 목적',labels(p.coverage.known)],['변경 후 가능한 해석',labels(p.after)],['최종 목적'+(r.extra.includes(id)?' · 답변 후':''),labels([r.intents[id]])]]
 $('path').replaceChildren()
 parts.forEach(([title,text],i)=>{
   if(i){const arrow=document.createElement('span');arrow.textContent='→';$('path').append(arrow)}
   const cell=document.createElement('div'),head=document.createElement('small'),body=document.createElement('b')
   head.textContent=title;body.textContent=text;cell.append(head,body);$('path').append(cell)
   if(i===1&&!kept)cell.className='hit'
 })
 let why='기존 쿼리로 변경 후의 모든 해석을 충족한다는 증명이 있어 같은 실행 계획을 계속 사용합니다.'
 if(p.goal!==p.selected&&kept)why='이 요청은 날짜로 묶거나 기간을 제한하지 않습니다. 주문일과 배송일을 바꿔도 합계가 같아 기존 계획을 유지하고 목적 이름만 갱신했습니다. '+(p.derived.length?'빠진 동등성 증명 한 건을 새로 도출했습니다.':'같은 조건에서 검증해 둔 근거를 재사용했습니다.')
 if(!kept)why=r.extra.includes(id)?'전체 접수 건수와 결제 이력이 있는 주문 건수가 다를 수 있습니다. 어느 쪽을 원하는지 다시 물었습니다.':p.condition==='contribution'?'한 행이 합계에 기여하는 값이 달라질 수 있습니다. 바뀐 목적에 맞는 새 계획을 설치했습니다.':'주문일과 배송일이 다르면 조회 기간에 들어갈 주문도 달라질 수 있습니다. 새 기준일로 계획을 다시 설치했습니다.'
 put('why',why)
 const answer=key==='newPolicy'&&label==='p41'?a.answers.cohortRevenue:key==='role'&&label==='p14'?a.answers.reviewStock:null
 $('answer').hidden=!answer
 if(answer)put('answer',answer.windows.length?'사용자가 승인한 주문일 기준은 정책 적용 전후에 모두 유효합니다. 승인 기간 [32, 50)을 유지해 다시 묻지 않았습니다.':'이전에 승인한 가용 재고가 새 기본값과 충돌해 승인을 해제했습니다. 새 기본값으로 목적을 확정할 수 있습니다.')
 put('code',JSON.stringify({edit:D.edits[key],scope:scope||null,approval:answer,proof:p,accepted:D.overrides[key][id]?[D.overrides[key][id]]:s.acceptable},null,2))
}
function selectEdit(key){
 mark('edits',key)
 const trial=D.runs[key],r=trial.repair,p=r.update.repair.plans,ids=Object.keys(p).sort((a,b)=>a.slice(1)-b.slice(1))
 const derived=ids.filter(label=>p[label].reason==='extended').length,removed=r.update.plans.length
 const kept=ids.length-derived-removed
 put('desc',describe[key])
 $('bar').replaceChildren()
 for(const n of [kept,derived,removed]){
   const i=document.createElement('i');i.style.flex=n;i.hidden=!n;$('bar').append(i)
 }
 put('counts','영향받은 계획 '+ids.length+'건 중 기존 증명 재사용 '+kept+'건 · 증명 추가 '+derived+'건 · 재설치 대상 '+removed+'건')
 $('plans').replaceChildren()
 for(const label of ids){
   const b=button('plans',label,label.slice(1)+' · '+outcome(key,label),l=>focusPlan(key,l))
   b.className=r.update.plans.includes(label)?'hit':'kept'
   b.title=D.sessions[Number(label.slice(1))].text
 }
 focusPlan(key,initial[key])
}
function show(policy){
 active($('all'),!policy);active($('two'),policy)
 const {incremental:a,repair:b}=policy?D.policyTotals:D.totals
 const keys=Object.keys(names).slice(0,policy?2:5),n=keys.length*D.requests
 const metric=(id,x,y,unit)=>$(id).innerHTML=x+' → <em>'+y+unit+'</em>'
 metric('timing',ms(a.median_ms),ms(b.median_ms),' ms')
 put('timed','회차별 합계의 중앙값 · '+diff(a.median_ms,b.median_ms)+'% 감소')
 metric('plansN',a.plans,b.plans,'건');put('retained','기존 '+(b.retained+b.plans)+'건 중 '+b.retained+'건 유지')
 metric('extra',a.extra,b.extra,'건');put('wrong',n+'건 중 오선택 '+pairs(a.wrong,b.wrong)+'건')
 $('edits').replaceChildren()
 for(const key of keys)button('edits',key,names[key],selectEdit)
 selectEdit('newPolicy')
 put('scope','요청 '+D.requests+'건 × 변경 '+keys.length+'종')
 const row=(label,l,r)=>'<tr><td>'+label+'</td><td>'+l+'</td><td>'+r+'</td></tr>'
 $('totals').innerHTML=[['계획 재설치','plans'],['이전 승인 폐기','revoked'],['전체 질문','questions'],['추가 질문','extra'],['Z3 호출','checks'],['변경 반영 (ms)','publish_ms'],['전체 시간 (ms)','median_ms']].map(([label,k])=>row(label,...[a,b].map(t=>k.endsWith('_ms')?ms(t[k]):t[k]))).join('')
 put('costs','전체 시간은 '+diff(a.median_ms,b.median_ms)+'% 줄었고, 이 중 변경 반영 시간은 '+ms(a.publish_ms)+' ms에서 '+ms(b.publish_ms)+' ms로 늘었습니다. 전체 질문에는 변경 전에도 필요했던 '+D.pending*keys.length+'건이 포함됩니다.')
 $('costrows').innerHTML=keys.map(k=>{
   const {incremental:x,repair:y}=D.runs[k];return row(names[k],pairs(x.checks,y.checks),pairs(ms(x.ms),ms(y.ms)))
 }).join('')+row('합계',pairs(a.checks,b.checks),pairs(ms(a.median_ms),ms(b.median_ms)))
 put('method','합성 전자상거래 요청을 같은 초기 상태에서 변경별로 독립 실행했습니다. 동일한 쿼리 분석 캐시로 시작해 '+D.repeats+'회 반복했습니다. 데이터 적재와 조회, 파일 쓰기, 사용자 응답 대기 및 응답 후 처리는 시간에서 제외했습니다. 질문에는 정답을 주었고 각 요청의 최종 목적과 반환 행을 별도로 검증했습니다. 이 실험은 등록된 업무 규칙과 명시적 재사용 동의를 전제로 합니다.')
}
$('all').onclick=()=>show(false);$('two').onclick=()=>show(true);show(false)
</script></body></html>'''
encoded = json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
OUTPUT.with_suffix(".html").write_text(html.replace("__DATA__",encoded))
