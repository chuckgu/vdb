"""Self-contained Korean context inspector from recorded benchmark decisions."""
import json
from bench_context import OUTPUT, STAGES, tally
from examples.context import model

data = json.loads(OUTPUT.read_text())
for stage in (*STAGES,"unchecked"):
    assert tally(data["sessions"],stage) == data["scores"][stage]
data["labels"] = model["workflow"]["language"]["labels"]
html = r'''<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 업무 맥락 검증</title>
<style>
*{box-sizing:border-box}
:root{--ink:#142f39;--green:#006b59;--muted:#4d6670;--line:#d9e4e2;--pale:#eff5f3;--gold:#925011}
body{margin:0;color:var(--ink);background:#f6f7f4;font:15px/1.6 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1120px;padding:24px 32px 48px;margin:auto}
header,.line,nav{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:9px}
header{color:var(--muted);border-bottom:1px solid var(--line);font-size:13px;padding-bottom:16px}
header b{letter-spacing:.07em;background:var(--ink);color:white;border-radius:5px;padding:5px 10px;margin-right:10px}
h1,h2,h3,p{margin:0}h1,h2,h3,strong{line-height:1.35;letter-spacing:-.035em}h1{font-size:clamp(27px,3.3vw,38px);margin:24px 0 6px;text-wrap:balance}
h2{font-size:21px}h3{font-size:18px}p,small,footer{color:var(--muted)}small,footer{font-size:13px}article,.hero{margin:18px 0;border-radius:15px;padding:22px 24px;background:white;border:1px solid var(--line)}
.hero{display:grid;grid-template-columns:1fr 1.22fr;gap:27px;align-items:center;color:white;background:#103941;border:none;padding:22px 28px}
.hero strong{font-size:clamp(32px,4vw,46px);display:block;margin:3px 0}.hero em{color:#94efc3;font-style:normal}.hero small{color:#c6e0dd}
.meter{display:grid;grid-template-columns:120px 1fr 44px;gap:12px;align-items:center;font-size:14px;line-height:1.9}
.meter i{height:11px;overflow:hidden;border-radius:4px;background:#365d64}.meter span{height:100%;display:block;background:#b2cad0;border-radius:4px}
.meter b{text-align:right}.meter:last-child span{background:#8be4bd}.meter:last-child{color:#9ff1cf}
button,select{font:inherit;font-size:14px;max-width:100%;border:1px solid #c7d6d6;border-radius:8px;color:var(--ink);padding:7px 12px;background:white;cursor:pointer}
button:hover,select:hover{border-color:var(--green)}button[aria-pressed=true]{background:var(--green);color:white;border-color:var(--green)}button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #e9ac57;outline-offset:2px}
nav{justify-content:start;gap:6px;margin:15px 0 12px}nav button{font-size:13px;padding:6px 10px}
select{flex:1;min-width:0;text-overflow:ellipsis;font-size:16px;font-weight:600;padding:10px}
.badge{background:#daf5e9;color:#005b4f;border-radius:6px;padding:4px 9px;font-size:13px;font-weight:650}.badge.ask{background:#fff0d8;color:var(--gold)}
.duo{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}.duo>*{min-width:0}
.pane{border-radius:11px;padding:17px 19px;background:var(--pale)}.pane h3{margin:7px 0 9px}.pane p,.note{font-size:14px}.kicker{font-weight:650;color:var(--green);font-size:13px}
#facts div{background:white;padding:9px 12px;border:1px solid var(--line);border-radius:8px;margin-top:8px;font-size:14px}
#facts small{display:block;margin:0 0 1px}#facts .skip{color:var(--gold)}
#result{display:block;color:var(--green);margin:7px 0;font-size:17px;line-height:1.65}
#output{border-top:1px solid #c8d9d5;padding-top:9px;margin-top:12px}
#warning{color:var(--gold);margin-top:10px;font-size:14px}
#why{margin:0 0 10px}.steps{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-top:12px}
.steps div{padding:8px 10px;border-radius:8px;border:1px solid var(--line);font-size:13px}.steps b{display:block;color:var(--green)}.steps .ask{color:var(--gold)}
details{margin-top:12px}summary{font-size:14px;font-weight:650;cursor:pointer;color:var(--green)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;color:#e2fbf4;background:#183940;padding:14px;border-radius:8px;font:13px/1.65 ui-monospace,monospace;max-height:360px;overflow:auto}
table{width:100%;border-collapse:collapse;text-align:right;margin:13px 0}th,td{border-bottom:1px solid #e4ece8;padding:9px 10px}
th{font-size:13px;color:var(--muted)}td:first-child,th:first-child{text-align:left}tbody tr:nth-child(5){background:#e3f6ef;color:var(--green);font-weight:650}
tbody tr:last-child{color:var(--gold)}.note{margin-top:11px}#limits{background:var(--pale);padding:14px 16px;border-radius:9px;margin-top:15px;font-size:14px}
@media(max-width:740px){
 main{padding:18px 13px 35px}article{padding:16px 14px}.hero,.duo{grid-template-columns:1fr;gap:13px}.hero{padding:18px}
 header,small{font-size:12px}.meter{font-size:13px;grid-template-columns:104px 1fr 40px;gap:8px}
 .pane{padding:13px}h2{font-size:19px}h1{font-size:26px}select{flex-basis:100%;font-size:14px}
 .steps{grid-template-columns:repeat(2,1fr)}.steps div:last-child{grid-column:1/-1}
 th,td{font-size:12px;padding:8px 4px}th{word-break:normal}nav button{padding:5px 8px}
}
</style></head><body><main>
<header><span><b>VDB</b>검증 컴파일러 연구</span><span>전자상거래 · 업무 맥락 검증</span></header>
<h1>같은 요청에도 업무 맥락이 답을 바꾼다</h1>
<p>한국어 요청 48개 · 모의 사용자 의도 75건 · 질문에는 정확히 답한다고 가정</p>
<section class="hero">
<div>추가 질문 <em id="reduction"></em><strong id="score"></strong><small id="accuracy"></small></div>
<div id="bars" aria-label="맥락을 추가한 순서별 질문 건수"></div>
</section>
<article>
<div class="line"><h2>맥락에 따른 결정 살펴보기</h2><span id="status" class="badge"></span></div>
<nav id="demos" aria-label="대표 사례"></nav>
<div class="line"><select id="case" aria-label="요청과 업무 맥락"></select><small id="position"></small>
<div><button id="prev" aria-label="이전 요청">←</button> <button id="next" aria-label="다음 요청">→</button></div></div>
<div class="duo">
<section class="pane"><div class="kicker">01 &nbsp; 판단에 사용한 맥락</div>
<h3 id="profile"></h3><p id="meta"></p><div id="facts"></div>
<details id="sourceBox"><summary>맥락과 검증 근거 보기</summary><pre id="source"></pre></details></section>
<section class="pane" aria-live="polite"><div class="kicker">02 &nbsp; 컴파일러의 결정</div>
<h3 id="decision"></h3><p id="why"></p><p id="warning"></p>
<div id="output"><small id="chosen"></small><strong id="result"></strong></div>
<details id="queryBox"><summary>검증된 집계 쿼리 보기</summary><pre id="query"></pre></details>
</section></div>
<div id="steps" class="steps"></div>
</article>
<article><h2>맥락을 하나씩 추가한 효과</h2>
<table><thead><tr><th>사용한 근거</th><th>질문</th><th>추가 감소</th><th>자동 처리</th><th>오선택</th></tr></thead><tbody id="rows"></tbody></table>
<p class="note">마지막 행은 별도 비교다. 보고서까지 적용한 뒤 질문이 남으면 같은 사용자의 같은 주제에서 선택할 수 있는 가장 최근 등록 목적을 사용한다. 업무 일치, 유효 기간, 재사용 동의는 확인하지 않는다.</p>
<div id="limits"></div>
<p class="note" id="cost"></p>
<details><summary>비교 방법과 해석 범위</summary>
<p class="note">이전 실험과 같은 문장과 정답 묶음을 사용했다. 모의 사용자에게 역할, 조직, 보고서와 이전 질의를 수작업으로 배정했다. 정답은 자동 선택에 제공하지 않았다. 질문이 발생한 경우에만 해당 사용자의 정답으로 모의 응답했다.</p>
<p class="note">신뢰하는 호출자가 사용자와 업무, 기준일, 보고서를 지정한다. 역할별 기본값과 확인된 이력은 합의된 업무 규약이다. 기록되지 않은 의도 변경은 알아낼 수 없다. 영구적인 사용자 선호나 임의의 자연어를 예측하는 실험으로 일반화하기 어렵다.</p>
<p id="checked" class="note"></p>
</details>
<details><summary>만료·충돌 등 별도 경계 사례 13건</summary><ul id="guards"></ul></details>
</article>
<footer>이 페이지는 저장된 실험 결과를 재생한다. 자동 처리에 사용한 논리적 근거는 예제 DB의 현재 값과 독립적이다. 날짜는 실험용 논리 일자다.</footer>
</main><script>
const data=__DATA__, sessions=data.sessions, scores=data.scores, old=scores.previous, cur=scores.history
const $=k=>document.getElementById(k), put=(id,t)=>$(id).textContent=t
const add=(where,tag,t)=>{const el=document.createElement(tag);el.textContent=t;where.append(el);return el}
const stages={previous:'기존 검증',role:'역할',policy:'조직 정책',report:'보고서 정의',history:'이전 질의'}
const roles={analysis:'분석',dispatch:'배송',finance:'재무',merchandising:'상품 기획',cashier:'결제',settlement:'정산',review:'심사',warehouse:'창고',legacy:'이전 정책 적용 팀'}
const kinds={role:'역할',policy:'조직 정책',report:'보고서',history:'이전 질의'}
const states={applied:'적용',conflict:'기본값 충돌로 제외',observation:'재사용 미동의',inactive:'유효 기간 밖',other_scope:'조회 범위 불일치',changed_policy:'정책 변경',changed_definition:'정의 변경'}
const dims={buyer:'고객',product:'상품',day:'일자',state:'상태'}
const label=k=>data.labels[k], dump=o=>JSON.stringify(o,null,2)
put('score',old.questions+' → ');add($('score'),'em',cur.questions+'건')
put('reduction',((1-cur.questions/old.questions)*100).toFixed(1)+'% 감소')
put('accuracy','잘못된 선택 '+old.wrong+' → '+cur.wrong+'건  ·  자동 처리 '+old.automatic+' → '+cur.automatic+'건')
let last=old
for(const [key,title] of Object.entries({...stages,unchecked:'이력 조건 생략'})){
 const s=scores[key], tr=add($('rows'),'tr','')
 const name=key==='previous'||key==='unchecked'?title:'+ '+title
 if(key!=='unchecked'){
  const bar=add($('bars'),'div','')
  bar.className='meter'
  add(bar,'div',name)
  add(add(bar,'i',''),'span','').style.width=(100*s.questions/old.questions)+'%'
  add(bar,'b',s.questions+'건')
 }
 for(const x of [name,s.questions,['previous','unchecked'].includes(key)?'–':(last.questions-s.questions)+'건',s.automatic,s.wrong])add(tr,'td',x)
 last=s
}
const bounds=data.collisions
const cost=data.history_cost
put('cost','과거 질의 '+cost.prior+'건의 질문까지 포함하면 기존 '+cost.previous+'건에서 '+cost.bundled+'건으로 줄었다. 당시 답변과 함께 재사용 여부를 선택하는 조건이다. 매번 별도 동의 질문을 한 건씩 추가한다고 가정하면 '+cost.separate+'건이다.')
put('limits','남은 질문 '+cur.questions+'건 중 '+bounds.total+'건은 문장과 맥락이 같아도 정답이 달랐다. 이런 입력은 '+bounds.groups.length+'묶음이었다. 질문 없이 같은 입력마다 같은 답을 선택하면 이 표본에서 최소 '+bounds.min_errors+'건이 틀린다.')
put('checked','다섯 단계에서 설치한 계획 '+data.checked+'개를 실행해 별도 계산과 대조했다. 아래 경계 사례는 75건의 비교에서 제외했다.')
for(const [test,s] of Object.entries(data.safeguards))add($('guards'),'li',test+' · '+(s==='clarify'?'추가 질문':'실행 차단'))
const unit=k=>['stockOnHand','freeStock','unitSales','orderUnits'].includes(k)?'개':['ordersPlaced','paidOrders'].includes(k)?'건':'원'
function result(r,g){
 return r.result.map(line=>[...line.slice(0,-1).map((v,j)=>dims[r.slots.by[j]]+' '+v),line.at(-1).toLocaleString('ko-KR')+unit(g)].join('  ')).join(' · ')||'해당 행 없음'
}
let index=0
function render(n){
 index=(n+sessions.length)%sessions.length
 const r=sessions[index], c=r.context, d=r.decisions.history, earlier=r.decisions.previous, unsafe=r.decisions.unchecked
 $('case').value=index
 put('position',(index+1)+' / '+sessions.length)
 for(const b of $('demos').children)b.setAttribute('aria-pressed',+b.dataset.idx===index)
 put('status',d.asked?'추가 질문 필요':earlier.asked?'맥락으로 질문 생략':'기존에도 자동 처리')
 $('status').classList.toggle('ask',d.asked)
 put('profile',c.roles.map(k=>roles[k]).join(' · ')+' 담당')
 put('meta',r.binding.user+'  /  '+r.binding.task+'  /  기준일 '+r.binding.day+'일'+(r.slots.period?'  /  조회 '+r.slots.period[0]+'~'+(r.slots.period[1]-1)+'일':''))
 $('facts').replaceChildren()
 for(const e of c.evidence){
   const node=add($('facts'),'div','')
   const header=add(node,'small',kinds[e.kind]+' · '+e.id+' · '+(e.mode==='required'?'필수 · ':'')+states[e.state])
   if(e.state!=='applied')header.className='skip'
   add(node,'span',e.goals.map(label).join(' / '))
 }
 if(!c.evidence.length)add($('facts'),'div','이 주제에 적용할 업무 규칙이나 확인된 이력이 없습니다.')
 put('source',dump(c));put('query',dump(r.query))
 $('sourceBox').open=false;$('queryBox').open=false
 put('decision',d.asked?r.question:label(d.goal))
 const why=d.asked?'결과가 달라질 수 있는 기준이 '+d.options.length+'개 남았습니다. 사용자 답변이 있어야 실행합니다.':
   earlier.asked?'기존 방식에서는 '+earlier.options.length+'개 선택지를 제시했습니다. 업무 맥락을 적용하면 결과 유형이 하나만 남습니다.':
   (r.groups[0].length===1?'요청에서 업무 기준이 이미 정해졌습니다.':'후보들이 같은 결과를 낸다고 증명됐습니다.')
 put('why',why)
 const same=bounds.groups.find(g=>g.sessions.includes(index))
 const messages=[]
 if(same)messages.push('동일 입력 '+same.sessions.length+'건에서 서로 다른 답이 필요했습니다.')
 if(!r.acceptable.includes(unsafe.goal))messages.push('이력 조건을 생략하면 ‘'+label(unsafe.goal)+'’을 잘못 선택합니다.')
 put('warning',messages.join(' '))
 put('chosen',d.asked?'모의 사용자의 답변 · '+label(d.goal):'자동으로 선택한 목적의 예제 결과')
 put('result',result(r,d.goal))
 $('steps').replaceChildren()
 for(const [k,title] of Object.entries(stages)){
   const item=add($('steps'),'div',title)
   const s=r.decisions[k]
   const b=add(item,'b',s.asked?'질문 · 선택지 '+s.options.length+'개':'자동 처리')
   if(s.asked)b.className='ask'
 }
}
sessions.forEach((r,i)=>$('case').add(new Option(r.text+'  ·  '+r.binding.user+'  ('+(i+1)+')',i)))
for(const [i,t] of [[4,'배송팀 매출'],[7,'재무팀 매출'],[5,'주문일 보고서'],[1,'이전 답변 재사용'],[32,'대상 변경'],[66,'역할 충돌']]){
 const b=add($('demos'),'button',t)
 b.dataset.idx=i
 b.onclick=()=>render(i)
}
$('case').onchange=()=>render(+$('case').value)
$('prev').onclick=()=>render(index-1)
$('next').onclick=()=>render(index+1)
render(7)
</script></body></html>'''
OUTPUT.with_suffix(".html").write_text(html.replace("__DATA__", json.dumps(
    data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")))
