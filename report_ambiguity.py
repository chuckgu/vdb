"""Render a standalone, offline inspector from the paired benchmark."""
import json
from bench_ambiguity import OUTPUT, check

data = json.loads(OUTPUT.read_text())
p = data["policies"]
check(p["proof"]["requests"] == sum(len(c["gold"]) for c in data["cases"]), "session count")
check(all(c["report"]["status"] in ("resolved", "clarify") for c in data["cases"]), "status")
html = r'''<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 업무 목적과 모호성 검증</title>
<style>
*{box-sizing:border-box}
:root{--ink:#102f37;--muted:#50676d;--edge:#d7e0dd;--green:#00695c;--mint:#98e6c6;--amber:#944807;--wash:#f0f5f2}
body{margin:0;background:#f6f7f4;color:var(--ink);font:15px/1.6 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1130px;padding:24px 32px 50px;margin:auto}
header,.row,nav{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
header{font-size:13px;color:var(--muted);padding-bottom:15px;border-bottom:1px solid var(--edge)}
header b{background:var(--ink);color:white;letter-spacing:.075em;padding:5px 10px;border-radius:6px;margin-right:10px}
h1,h2,h3,p{margin:0}h1,h2,h3,strong{line-height:1.4;letter-spacing:-.04em}
h1{font-size:clamp(28px,3.35vw,40px);margin:27px 0 7px}h2{font-size:22px}h3{font-size:18px}
p,small,footer{color:var(--muted)}small{font-size:13px}b{font-weight:650}
.hero{display:grid;grid-template-columns:1fr 1fr 1fr;gap:20px;background:#103b40;color:white;border-radius:16px;padding:22px 27px;margin:21px 0}
.hero div+div{border-left:1px solid #376065;padding-left:24px}
.hero strong{display:block;font-size:clamp(27px,3.25vw,36px);margin:4px 0}
.hero em{font-style:normal;color:var(--mint)}.hero small{display:block;color:#c2dedc}
article{background:white;border-radius:16px;border:1px solid var(--edge);padding:24px;margin:18px 0}
nav{justify-content:start;gap:6px;margin:15px 0 12px}
button,select{background:white;color:var(--ink);border:1px solid #c7d7d4;border-radius:8px;font:inherit;font-size:14px;padding:8px 12px;max-width:100%;cursor:pointer}
button:hover,select:hover{border-color:var(--green)}
button[aria-pressed=true]{background:var(--green);color:white;border-color:var(--green)}
button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #e6a643;outline-offset:2px}
select{width:100%;min-width:0;text-overflow:ellipsis}#request{font-weight:650;flex:1;font-size:16px;padding:10px}
nav button{font-size:13px;padding:5px 10px}.status{background:#e0f5eb;color:#00654e;border-radius:6px;padding:4px 9px;font-size:13px;font-weight:650}
.status.ask{color:var(--amber);background:#fff0d9}.context{margin:8px 1px 15px;display:block}
.duo{display:grid;grid-template-columns:1fr 1fr;gap:14px}.duo>*{min-width:0}
.pane{padding:18px 20px;background:var(--wash);border-radius:12px}
.pane h3{margin:8px 0 10px}.pane p{font-size:14px}.kicker{font-size:13px;color:var(--green);font-weight:650}
#choices{display:grid;gap:7px;margin:12px 0}#choices button{text-align:left}
#choices button:before{content:"○";margin-right:8px}#choices button[aria-pressed=true]:before{content:"●"}
#out{border-top:1px solid #cadbd6;padding-top:11px}
#result{display:block;font-size:23px;color:var(--green);margin:2px 0 4px;letter-spacing:-.025em}
#result.long{font-size:15px}#pair{margin:9px 0 5px;font-size:13px}#pair[hidden], [hidden]{display:none!important}
#values{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:11px 0 10px}
#values div{background:white;border:1px solid var(--edge);border-radius:9px;padding:10px 12px;min-width:0}
#values b{display:block;font-size:17px;margin-top:3px}
#events{margin:6px 0;font-size:14px;line-height:1.8}
#note{margin-top:8px;color:var(--amber)}
details{margin-top:12px}summary{cursor:pointer;color:var(--green);font-size:14px;font-weight:650}
pre{white-space:pre-wrap;overflow-wrap:anywhere;color:#e2faf2;background:#14383f;padding:13px 14px;border-radius:8px;max-height:360px;overflow:auto;font:13px/1.6 ui-monospace,monospace}
table{width:100%;border-collapse:collapse;text-align:right;margin:13px 0}th,td{border-bottom:1px solid #e4ece8;padding:10px}
th{font-size:13px;color:var(--muted)}td:first-child,th:first-child{text-align:left}
tr:last-child td{background:#e3f6ef;color:var(--green);font-weight:650}
tbody td:nth-child(2){width:25%}.gauge{display:flex;align-items:center;gap:12px;justify-content:flex-end}
.gauge i{flex:1;height:9px;background:#e8eeeb;border-radius:3px;overflow:hidden}.gauge span{display:block;height:100%;background:#7c9aa1}
tr:last-child .gauge span{background:#008572}.gauge b{width:2ch;text-align:right}
.detail{font-size:14px;margin-top:10px}
footer{font-size:13px;padding:0 4px}
@media(max-width:760px){
main{padding:17px 13px 32px}article{padding:16px 14px}header{font-size:12px}
.duo{grid-template-columns:1fr}.hero{gap:12px;padding:18px;grid-template-columns:1fr 1fr}
.hero div+div{padding-left:13px}.hero div:last-child{grid-column:1/-1;border-top:1px solid #376065;border-left:none;padding:10px 0 0}
.hero strong{font-size:25px}.hero div:last-child strong{display:inline-block;margin-left:8px;font-size:21px}
.hero small{font-size:12px}.hero{font-size:14px}.pane{padding:14px}
th,td{font-size:12px;padding:8px 3px}th{word-break:normal}tbody td:nth-child(2){width:auto}
.gauge i{display:none}.gauge b{width:auto}#request{flex-basis:100%;order:-1;font-size:14px}
#values div{padding:8px}#values b{font-size:15px}h2{font-size:19px}
}
</style></head>
<body><main>
<header><span><b>VDB</b>검증 컴파일러 연구</span><span>전자상거래 · 업무 목적 검증</span></header>
<h1>해석에 따라 답이 달라질 때만 묻기</h1>
<p id="lead"></p>
<section class="hero">
<div>잘못된 목적 선택<strong id="wrong"></strong><small>첫 후보 자동 선택과 비교</small></div>
<div>불필요한 질문<strong id="extra"></strong><small>후보가 여럿이면 질문하는 방식과 비교</small></div>
<div>전체 질문<strong id="asked"></strong><small id="savings"></small></div>
</section>
<article>
<div class="row"><h2>요청별 검증 결과</h2><span id="status" class="status"></span></div>
<nav id="examples" aria-label="대표 요청"></nav>
<div class="row"><select id="request" aria-label="전체 요청 선택"></select><small id="position"></small>
<div><button id="prev" aria-label="이전 요청">←</button> <button id="next" aria-label="다음 요청">→</button></div></div>
<small class="context" id="context"></small>
<div class="duo">
<section class="pane"><div class="kicker">01 &nbsp; 사용자에게 보이는 결정</div>
<h3 id="question"></h3><p id="hint"></p>
<div id="choices"></div>
<div id="out" aria-live="polite"><small id="selection"></small><strong id="result"></strong>
<details id="queryBox"><summary>검증된 쿼리 보기</summary><pre id="query"></pre></details></div>
</section>
<section class="pane"><div class="kicker">02 &nbsp; 컴파일 시점의 근거</div>
<select id="pair" aria-label="검사할 후보 쌍"></select>
<h3 id="verdict"></h3><p id="explain"></p><div id="events"></div><div id="values"></div><p id="note"></p>
<details id="rawBox"><summary id="rawTitle"></summary><pre id="raw"></pre></details>
</section></div>
</article>
<article><h2>같은 요청을 다섯 방식으로 처리하면</h2>
<p class="detail">질문을 받은 사용자가 정확한 선택지를 고른다고 가정했다. 한 번에 한 가지 기준을 고르는 질문 한 건으로 집계했다.</p>
<table><thead><tr><th>선택 방식</th><th>전체 질문</th><th>불필요한 질문</th><th>필요한 질문 누락</th><th>잘못된 선택</th></tr></thead><tbody id="rows"></tbody></table>
<p class="detail" id="coverage"></p>
<p class="detail" id="checks"></p>
<details><summary>실험의 기준과 한계</summary>
<p class="detail">온톨로지에 등록한 한국어 표현을 조합해 만든 합성 실험이다. 요청마다 서로 다른 결과를 낼 수 있는 해석 묶음 하나당 한 명의 사용자를 배정했다. 의미가 같은 후보끼리는 어느 쪽을 선택해도 정답으로 인정했다. 정답 묶음과 기간, 그룹, 대상은 실험 코드에 미리 지정했다.</p>
<p class="detail">기존 의도 검증기는 이미 선택한 목적을 입력받는다. 앞의 네 방식은 목적을 고르는 단계를 비교하기 위해 추가한 정책이다. ‘현재 결과 비교’는 예제 주문 16건에서 모든 후보의 값이 같으면 첫 후보를 고른다. 나머지 세 비교 방식과 증명 방식은 운영 데이터가 필요 없다.</p>
<p class="detail">동등성은 임의 행과 키별 합계 불변조건으로 검사한다. 차이는 테이블당 최대 한 행인 상태에서 선언한 트랜잭션 경로를 따라 찾는다. 어느 쪽도 증명되지 않으면 실행을 보류한다. 등록되지 않은 표현이나 기간 누락 등 별도 점검 6개는 비교 분모에서 제외했다.</p>
</details></article>
<footer>이 페이지는 저장된 실험 결과를 재생한다. 예제 데이터로 계산한 값과 컴파일러가 만든 가상 반례는 별개의 데이터다. 일자는 실험용 논리 날짜다.</footer>
</main>
<script>
const data=__DATA__, cases=data.cases, policies=data.policies, proof=policies.proof
const $=id=>document.getElementById(id)
const put=(id,t)=>$(id).textContent=t
const make=(where,tag,txt)=>{let node=document.createElement(tag);node.textContent=txt;where.append(node);return node}
const dump=o=>JSON.stringify(o,null,2)
const stat=(id,x,y)=>{put(id,x+' → ');make($(id),'em',y+'건')}
stat('wrong',policies.first.wrong,proof.wrong)
stat('extra',policies.multiple.unnecessary,proof.unnecessary)
stat('asked',policies.multiple.questions,proof.questions)
put('savings','후보가 여럿이면 질문할 때보다 '+((1-proof.questions/policies.multiple.questions)*100).toFixed(1)+'% 감소')
put('lead','한국어 요청 '+cases.length+'개 · 사용자 의도별 '+proof.requests+'건의 합성 실험 · 질문에 정확히 답한다고 가정')
const names={first:'첫 후보 자동 선택',multiple:'복수 후보면 질문',syntax:'쿼리 구조 비교',snapshot:'현재 결과 비교',proof:'온톨로지 증명'}
for (const [key,s] of Object.entries(policies)){
  const tr=make($('rows'),'tr','')
  make(tr,'td',names[key])
  const g=make(make(tr,'td',''),'div','')
  g.className='gauge'
  make(make(g,'i',''),'span','').style.width=(100*s.questions/s.requests)+'%'
  make(g,'b',s.questions)
  for(const k of ['unnecessary','missed','wrong'])make(tr,'td',s[k])
}
put('coverage','사용자가 응답하지 않으면 '+proof.automatic+'건만 자동 처리하고 나머지 '+proof.pending_without_reply+'건은 답변을 기다린다. 이 상태에서는 쿼리가 설치되지 않는다.')
put('checks','후보 결과 '+data.outputs+'개를 별도 계산과 대조했다. 동등성 증명 '+data.equalities+'건을 확인하고, 결과가 달라지는 반례 '+data.witnesses+'건은 별도 DB에서 실제로 재생했다.')
const fields={buyer:'고객',product:'상품',day:'일자',state:'상태'}
const unit=k=>['freeStock','stockOnHand','unitSales','orderUnits'].includes(k)?'개':['ordersPlaced','paidOrders'].includes(k)?'건':'원'
const tags={place:'주문',reserve:'예약',pay:'결제',ship:'배송',cancelPaid:'결제 후 취소',refundPart:'부분 환불'}
let i=0, c, r, labels
function showRows(k,rows){
  if(!rows.length)return '해당 행 없음'
  return rows.map(row=>[...row.slice(0,-1).map((v,j)=>fields[c.slots.by[j]]+' '+v),row.at(-1).toLocaleString('ko-KR')+unit(k)].join('  ')).join(' · ')
}
function choose(key){
  for(const b of $('choices').children)b.setAttribute('aria-pressed',b.dataset.key===key)
  $('queryBox').hidden=!key
  put('selection',key?'예제 DB 조회 결과 · '+labels[key]:'답변 대기 중')
  const s=key?showRows(key,c.results[key]):'선택하면 예제 결과가 표시됩니다.'
  $('result').classList.toggle('long',s.length>15)
  put('result',s)
  put('query',key?dump(c.queries[key]):'')
}
function evidence(){
  const pair=r.comparisons[+$('pair').value]
  const diff=pair&&pair.verdict==='different'
  const single=!pair
  $('values').replaceChildren()
  put('events','');put('note','')
  put('verdict',single?'조건을 만족하는 목적이 하나입니다':diff?'결과가 달라지는 거래가 있습니다':'모든 허용 상태에서 결과가 같습니다')
  if(single){
    put('explain','요청에 명시된 업무 기준을 적용하면 ‘'+r.candidates[0].label+'’만 남습니다. 해당 목적에 대해 집계 쿼리를 검증했습니다.')
  }else if(diff){
    put('explain','아래는 컴파일러가 만든 가상의 거래입니다. 두 해석에 같은 거래를 적용했습니다.')
    put('events',pair.witness.actions.map(s=>(s.args.day?s.args.day+'일 ':'')+tags[s.plan]+(s.args.cash?' '+s.args.cash+'원':'')).join(' → '))
    if(!c.asks.snapshot)put('note','예제 데이터에서는 모든 후보의 조회 결과가 우연히 같습니다. 이 거래에서는 달라지므로 질문이 필요합니다.')
  }else{
    put('explain',pair.proof.reused.length?'주문별 배송 수량 일치 규칙과 키 제약으로 대상과 수량이 같음을 증명했습니다.':'기간 제한과 일별 그룹이 없어 날짜 기준을 바꿔도 집계 대상, 그룹 키, 행별 기여액이 같습니다.')
    put('events','아래는 예제 DB에서 두 후보를 각각 실행한 값입니다.')
  }
  if(pair)for(const side of ['left','right']){
    const id=pair[side], div=make($('values'),'div','')
    make(div,'small',labels[id])
    make(div,'b',showRows(id,diff?pair.witness[side].map(row=>[...(c.slots.by||[]).map(k=>row[k]),row.value]):c.results[id]))
  }
  put('rawTitle',single?'목적과 쿼리 검증 내역':diff?'초기 상태와 거래 반례':'동등성 증명 내역')
  put('raw',dump(pair||{intent:r.intent,proof:r.proof}))
}
function render(index){
  i=(index+cases.length)%cases.length
  c=cases[i];r=c.report
  const ask=r.status==='clarify', slots=c.slots
  labels=Object.fromEntries(r.candidates.map(x=>[x.intent.goal,x.label]))
  $('request').value=i
  put('position',(i+1)+' / '+cases.length)
  for(const b of $('examples').children)b.setAttribute('aria-pressed',+b.dataset.idx===i)
  $('status').classList.toggle('ask',ask)
  put('status',ask?'추가 질문 1회':r.reason==='equivalent'?'동등성 증명 · 자동 처리':'목적 확정 · 자동 처리')
  const context=[slots.period?slots.period[0]+'일부터 '+(slots.period[1]-1)+'일까지':unit(r.candidates[0].intent.goal)==='개'&&r.candidates[0].intent.goal.includes('Stock')?'현재 시점':'전체 기간']
  if(slots.scope)context.push(...Object.entries(slots.scope).map(([k,v])=>fields[k]+' '+v))
  if(slots.by)context.push(slots.by.map(k=>fields[k]+'별').join(' '))
  context.push('후보 '+r.candidates.length+'개','결과 유형 '+r.classes.length+'개')
  put('context',context.join('  ·  '))
  put('question',ask?r.question:'추가 질문 없이 조회할 수 있습니다')
  put('hint',ask?'답변을 선택해 예제 결과를 비교하세요.':r.reason==='unique'?r.candidates[0].label:r.candidates.map(x=>x.label).join(' / '))
  $('choices').replaceChildren()
  for(const o of r.choices||[]){
    let b=make($('choices'),'button',o.label)
    b.dataset.key=o.answer.goal;b.onclick=()=>choose(b.dataset.key)
  }
  $('queryBox').open=false;$('rawBox').open=false
  choose(ask?null:r.intent.goal)
  $('pair').replaceChildren()
  r.comparisons.forEach((p,j)=>$('pair').add(new Option(labels[p.left]+' ↔ '+labels[p.right],j)))
  $('pair').hidden=r.comparisons.length<=1
  evidence()
}
cases.forEach((c,i)=>$('request').add(new Option(c.text,i)))
for(const [idx,label] of [[0,'기간 한정 환불액'],[1,'전체 환불액'],[2,'판매 수량'],[3,'매출 기준 4가지'],[5,'우연히 같은 결제액']]){
  const b=make($('examples'),'button',label)
  b.dataset.idx=idx;b.onclick=()=>render(idx)
}
$('prev').onclick=()=>render(i-1);$('next').onclick=()=>render(i+1)
$('request').onchange=()=>render(+$('request').value);$('pair').onchange=evidence
render(0)
</script></body></html>'''
OUTPUT.with_suffix(".html").write_text(html.replace("__DATA__", json.dumps(
    data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")))
