"""Standalone Korean proof explorer, plus the graph at registration as JSON-LD."""
from pathlib import Path
import json

from vdb.proofs import as_jsonld

OUT = Path(__file__).resolve().parent/"results"
data = json.loads((OUT/"proofs.json").read_text())
(OUT/"proofs.jsonld").write_text(json.dumps(as_jsonld(data["initial"]), indent=2)+"\n")

page = r"""<!doctype html>
<html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 증명 의존성 그래프</title>
<style>
:root{--ink:#152e35;--muted:#4b646c;--line:#d5e1df;--teal:#096d64;--blue:#244c8d;--paper:#f3f6f4;--red:#9c4018}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);word-break:keep-all;overflow-wrap:anywhere;
font:16px/1.6 system-ui,"Malgun Gothic",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1090px;margin:auto;padding:28px 24px}p,h1,h2,h3{margin:0;letter-spacing:-.02em}
p,small{color:var(--muted)}small{font-size:13px;display:block}
header,footer,.row{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
header,footer{font-size:13px;color:var(--muted);padding:12px 0}
header{border-bottom:1px solid var(--line)}header b{font-size:18px;color:var(--teal);letter-spacing:.055em}
h1{font-size:clamp(28px,4vw,43px);line-height:1.24;letter-spacing:-.055em;margin:28px 0 10px}h2{font-size:22px;line-height:1.4}
h3{font-size:18px}.lead{font-size:17px;max-width:880px}.hero,.panel{margin:18px 0;border-radius:17px;padding:23px 26px}
.hero{background:#12383b;color:#fff;margin-top:24px;display:grid;grid-template-columns:1fr 1fr 1fr;gap:22px}
.hero small{color:#cde3df}.hero strong{display:block;font-size:clamp(27px,3.8vw,40px);line-height:1.26;margin:5px 0;color:#9fefd5;letter-spacing:-.04em}
.hero>div+div{border-left:1px solid #476364;padding-left:23px}
.panel{background:white;border:1px solid var(--line)}
.panel>p{margin:8px 0}.index{font-size:13px;color:var(--teal);letter-spacing:.07em;margin-right:12px}
button,select{background:white;color:var(--ink);border:1px solid #c8d9d6;border-radius:8px;font:inherit;font-size:14px;
font-weight:620;cursor:pointer;padding:8px 10px}button:hover{border-color:var(--teal)}
:focus-visible{outline:3px solid #c28039;outline-offset:2px}button[aria-pressed=true]{background:var(--teal);color:white;border-color:var(--teal)}
#steps{display:grid;grid-template-columns:repeat(12,1fr);gap:5px;margin:14px 0 8px}
#steps button{padding:6px 0}#steps button span{display:block;font-size:11px;font-weight:500}
#steps button.low{color:var(--red);background:#fff2e9}#steps button.low[aria-pressed=true]{background:var(--red);color:white;border-color:var(--red)}
.info{display:flex;gap:10px 24px;align-items:center;flex-wrap:wrap;color:var(--muted);font-size:14px;padding:9px 0 16px;border-bottom:1px solid var(--line)}
.info strong{color:var(--ink)}.panes{display:grid;grid-template-columns:1fr 1.12fr;gap:20px;margin-top:20px}
#nodes{display:grid;grid-template-columns:1fr 1fr;gap:7px;margin:10px 0 12px}
#nodes button{text-align:left;padding:10px 12px;line-height:1.5;min-width:0}
#nodes small{font-size:12px;margin-top:4px;font-weight:500}
#nodes button[aria-pressed=true]{border-color:#244c8d;background:#edf4ff;color:var(--ink);box-shadow:inset 0 0 0 1px var(--blue)}
.yes{color:var(--teal)}.no{color:var(--red)}.direct{color:var(--blue);font-weight:700}
.trace{display:flex;flex-direction:column;align-items:stretch;justify-content:center;background:#f1f6f4;border-radius:12px;padding:16px 16px}
.trace h3{color:var(--teal)}code{font-size:14px;color:var(--ink);overflow-wrap:anywhere}
.tree,.branch{display:flex;justify-content:center;align-items:flex-end}
.tree{margin:16px 0;min-height:120px}.branch{gap:0}.vertex{display:flex;align-items:center;flex-direction:column;position:relative;padding:0 3px;min-width:0}
.vertex .box{background:#fff;border:1px solid #bad6ce;border-radius:7px;font-size:13px;padding:5px 8px;font-weight:650;text-align:center}
.vertex .no{background:#fff2e9;border-color:#e5b291}.vertex .direct{background:#e5edff;border-color:#98b8ef}
.vertex .begin{background:#12383b;color:#fff;border-color:#12383b}
.branch>.vertex:after{content:"";width:1px;height:11px;background:#91aaa7}
.branch>.vertex:before{content:"";position:absolute;height:1px;bottom:0;background:#91aaa7;left:0;right:0}
.branch>.vertex:first-child:before{left:50%}.branch>.vertex:last-child:before{right:50%}
.stem{height:14px;width:1px;background:#91aaa7;position:relative}.stem:after{content:"";position:absolute;bottom:0;left:-3px;
border-style:solid;border-width:5px 3px 0;border-color:#527b77 transparent transparent}
#basis{font-size:14px}.columns{display:grid;grid-template-columns:1fr 1fr;gap:18px}.columns .panel{margin:0}
table{width:100%;border-collapse:collapse;font-size:14px;margin:14px 0;white-space:nowrap}
th,td{padding:8px 3px;border-bottom:1px solid var(--line);text-align:right}
td:first-child,th:first-child{text-align:left}th{font-size:13px;color:var(--muted);font-weight:550}
.flow{overflow-x:auto}.total{font-weight:700;color:var(--teal)}a,summary{color:var(--teal)}
summary{cursor:pointer;font-weight:650}details{margin-top:15px}.check{background:#e5f4ee;border-radius:9px;padding:13px 15px;margin:16px 0 6px}
.check b{font-size:22px;color:var(--teal)}.check small{margin-top:4px}.trace>small{margin-top:5px}
@media(max-width:870px){.panes,.columns{grid-template-columns:1fr}#steps{grid-template-columns:repeat(6,1fr)}.trace{min-height:250px}}
@media(max-width:580px){main{padding:12px}body,.lead{font-size:15px}h2{font-size:20px}.panel,.hero{padding:15px}
.hero{grid-template-columns:1fr 1fr;gap:13px}.hero>div:last-child{grid-column:1/-1;border-left:0;border-top:1px solid #476364;padding:10px 0 0}
.hero>div+div{padding-left:10px}.hero>div:last-child{padding-left:0}.hero strong{font-size:25px}
#nodes button{font-size:13px;padding:8px}.trace{padding:10px}.vertex .box{font-size:12px;padding:4px}
.vertex{padding:0 2px}.info{gap:4px 10px;font-size:13px}td,th{font-size:12px;padding:7px 2px}.panes,.columns{gap:12px}
header{font-size:12px}header b{font-size:16px}}
</style>
<main>
<header><b>VDB / PROOFS</b><span>증명 의존성 그래프</span></header>
<h1>준비금이 줄어도 어떤 증명이 남을까?</h1>
<p class="lead" id="intro"></p>
<div class="hero">
<div><small>파생 조건 직접 계산</small><strong id="checks"></strong><small>기존 독립 저장 → 의존성 그래프</small></div>
<div><small>증명 유지 시간 감소</small><strong id="reduction"></strong><small>같은 변경 기록을 재생해 비교</small></div>
<div><small>계좌 총액의 변화</small><strong id="change"></strong><small id="amount"></small></div>
</div>
<section class="panel">
<div class="row"><h2><span class="index">01</span>이번 회차의 판정 근거</h2><select id="cycle" aria-label="비교 구간"></select></div>
<p>각 버튼은 준비금 합계에서 예금 총액을 뺀 금액이다. 회차와 파생 조건을 선택하면 현재 유효한 증명 경로를 볼 수 있다.</p>
<div id="steps" role="group" aria-label="회차별 여유액"></div>
<div id="info" class="info"></div>
<div class="panes">
<div><h3>에이전트가 공유하는 결론 8개</h3>
<div id="nodes" role="group" aria-label="파생 조건 선택"></div>
<small id="affected" aria-live="polite"></small></div>
<div class="trace" aria-live="polite">
<div class="row"><h3 id="focus"></h3><small id="owner"></small></div>
<code id="formula"></code>
<div class="tree" id="trace"></div><p id="basis"></p>
<small id="age"></small>
</div>
</div>
</section>
<div class="columns">
<section class="panel"><h2><span class="index">02</span>판정이 바뀌는 경계</h2>
<p>준비금과 부채를 비교하는 기준은 200원, 100원, 0원이다. 예금과 부채가 같으면 이 관계를 예금 기준으로도 옮길 수 있다.</p>
<div class="check"><small>선택한 시점의 준비금</small><b id="cash"></b><small id="payout"></small></div>
<p>준비금이 예금보다 1원 적으면 전액 보장 조건은 거짓이다. 그래도 준비금 자체가 1만 원 이상일 수 있다. 이 경우는 저장된 합계로 직접 판정한다.</p>
<small>용어 대응 · deposits = 예금 합계, claims = 부채 합계, cash = 준비금 합계</small></section>
<section class="panel"><h2><span class="index">03</span>기존 합계 캐시와 비교</h2>
<div class="flow"><table><thead><tr><th>유지 비용</th><th>독립 저장</th><th>그래프</th><th>감소율</th></tr></thead><tbody id="cost"></tbody></table></div>
<p id="method"></p>
<small>단위는 µs다. 송금 실행, 영수증 정렬, 데이터 동기화와 최초 컴파일 시간은 제외했다. 합계 행은 각 반복의 전체 시간을 먼저 더한 후 중앙값을 구했다.</small></section>
</div>
<section class="panel">
<h2><span class="index">04</span>동시 실행과 독립 검산</h2><p id="audit"></p>
<small id="control"></small>
<details><summary>전체 회차별 기록</summary>
<div class="flow"><table><thead><tr><th>회차</th><th>여유액</th><th>커밋</th><th>거절</th><th>방문한 결론</th><th>직접 계산</th><th>전액 보장</th></tr></thead><tbody id="all"></tbody></table></div>
</details>
</section>
<footer><span>VDB · 인메모리 실험</span><span><a href="../PROOFS.md">설계 문서</a> &nbsp; <a href="proofs.json">실측 자료</a> &nbsp; <a href="proofs.jsonld">초기 그래프 JSON-LD</a></span></footer>
</main>
<script>
const D=__DATA__, S=D.summary, C=D.config, G=D.initial, $=id=>document.getElementById(id),
n=v=>v.toLocaleString('ko-KR'), put=(id,v)=>$(id).textContent=v, won=v=>n(v)+'원',
pct=x=>(x*100).toFixed(1)+'%', row=a=>'<tr>'+a.map(x=>'<td>'+x+'</td>').join('')+'</tr>'
const titles={books:'예금 = 부채',claimFloor:'부채 1만 원 이상',cushion:'부채 +200원 충족',buffer:'부채 +100원 충족',floor:'부채 전액 충족',
large:'예금 1만 원 이상',positive:'예금 양수',extra:'여유 200원 이상',guarded:'여유 100원 이상',covered:'예금 전액 보장',
noDeficit:'부족액 없음',liquid:'준비금 1만 원 이상',cashPositive:'준비금 양수'}
const short={books:'장부 일치',claimFloor:'부채 ≥ 1만',cushion:'부채 +200',buffer:'부채 +100',floor:'부채 충족',
large:'예금 ≥ 1만',positive:'예금 > 0',extra:'여유 ≥ 200',guarded:'여유 ≥ 100',covered:'전액 보장',noDeficit:'부족 없음',
liquid:'준비금 ≥ 1만',cashPositive:'준비금 > 0'}
const cycleSize=D.steps.length/C.cycles
let step=6, focus='covered'
put('intro',n(C.accounts)+'개 계좌에서 에이전트 '+C.agents+'개가 동시에 송금했다. 준비금을 '+D.steps.length+'회 바꾸며 기존 증명이 유지되거나, 다른 근거로 바뀌거나, 직접 확인이 필요해지는 순간을 기록했다.')
put('checks',S.flat_checks+' → '+S.graph_checks+'회');put('reduction',pct(S.combined.reduction))
put('change',won(D.audit.current_total-D.audit.opening_total));put('amount','시작과 종료 모두 '+won(D.audit.current_total))
for(let i=0;i<C.cycles;i++)$('cycle').add(new Option((i*cycleSize+1)+'~'+(i+1)*cycleSize+'회차',String(i)))
function tree(k,v,top=false){
 const r=D.steps[step],node=r.nodes[k],box=document.createElement('div')
 box.className='vertex'
 if(node && node.support.length){
   const b=document.createElement('div'); b.className='branch'
   for(const p of node.support)b.append(tree(p.replace('!',''),!p.startsWith('!')))
   let stem=document.createElement('div');stem.className='stem';box.append(b,stem)
 }
 const title=document.createElement('span')
 title.className='box '+(top?'begin':node?.method==='scalar'?'direct':v?'yes':'no')
 title.textContent=short[k]+' · '+(v?'참':'거짓')
 title.title=G.nodes[k]?.predicate || G.roots[k].predicate
 box.append(title);return box
}
function details(){
 let r=D.steps[step], node=r.nodes[focus], rule=G.nodes[focus]
 for(let b of $('nodes').children)b.setAttribute('aria-pressed',b.dataset.id===focus)
 put('focus',titles[focus]);put('owner',rule.agent+' 에이전트');put('formula',rule.predicate)
 $('trace').replaceChildren(tree(focus,node.value,true))
 let msg=node.method==='scalar'?'기존 전제만으로 결론을 낼 수 없어 저장된 합계를 직접 비교했다.':
 node.method==='refutation'?'빨간 전제가 거짓일 때 이 결론도 거짓이라는 별도 규칙이 증명돼 있다.':
 node.method==='unchanged_inputs'?'근거가 바뀌었지만 결론에 쓰는 값은 그대로다.':
 node.support.join()===rule.premises.join()?'표시된 전제들이 참이면 이 결론도 참임을 컴파일 시점에 증명했다.':
 '첫 번째 증명 경로가 끊겨도 다른 전제들이 같은 결론을 보장한다.'
 put('basis',msg);put('age','현재 근거를 얻은 버전 '+n(node.evidence_revision)+' · 현재 데이터 버전 '+n(r.revision))
}
function display(){
 const r=D.steps[step], stats=r.live
 for(let b of $('steps').children)b.setAttribute('aria-pressed',Number(b.dataset.id)===step)
 $('info').innerHTML=['여유액 <strong>'+won(r.margin)+'</strong>','송금 커밋 <strong>'+n(r.commits)+'건</strong>',
 '방문한 결론 <strong>'+stats.visited+' / 8</strong>','직접 계산 <strong>'+stats.scalar+' / 8</strong>'].map(t=>'<span>'+t+'</span>').join('')
 for(const k of Object.keys(G.nodes)){
   const node=r.nodes[k], b=$('node-'+k)
   const how=stats.affected.includes(k)?({scalar:'직접 계산',refutation:'거짓 증명',implication:'경로 갱신',unchanged_inputs:'입력 유지'})[node.method]:'기존 근거 유지'
   b.innerHTML=titles[k]+'<small><b class="'+(node.value?'yes':'no')+'">'+(node.value?'참':'거짓')+'</b> · '+how+'</small>'
 }
 put('affected',stats.scalar?'직접 계산한 조건은 준비금 1만 원 이상이다. 나머지는 증명으로 판정했다.':'저장된 근거만으로 여덟 조건을 모두 판정했다.')
 put('cash',won(D.audit.current_total+r.margin));put('payout',r.nodes.covered.value?'전액 보장이 필요한 조회를 허용했다.':'전액 보장이 필요한 조회를 차단했다. 계좌 간 송금은 계속했다.')
 details()
}
function showCycle(){
 let start=Number($('cycle').value)*cycleSize
 $('steps').replaceChildren()
 for(let i=start;i<start+cycleSize;i++){
   const b=document.createElement('button'), r=D.steps[i]
   b.dataset.id=i;b.className=r.margin<0?'low':''
   b.innerHTML='<span>'+r.step+'회</span>'+(r.margin>0?'+':'')+r.margin+'원'
   b.onclick=()=>{step=i;display()};$('steps').append(b)
 }
 display()
}
for(const k of Object.keys(G.nodes)){
 const b=document.createElement('button');b.id='node-'+k;b.dataset.id=k;b.onclick=()=>{focus=k;details()};$('nodes').append(b)
}
$('cycle').onchange=()=>{step=Number($('cycle').value)*cycleSize+step%cycleSize;showCycle()};showCycle()
$('cost').innerHTML=[['송금 반영','transfer'],['준비금 변경','reserve'],['합계','combined']].map(([label,k])=>{
 const x=S[k];return row([label,(x.flat/1000).toFixed(1),(x.graph/1000).toFixed(1),pct(x.reduction)])}).join('')
$('cost').lastElementChild.className='total'
put('method',D.steps.length+'회차의 변경 내역을 두 방식으로 '+C.repeats+'번씩 재생했다. 각 방식의 실제 증명 갱신 코드에 걸린 누적 시간의 중앙값이다.')
put('audit','총 '+n(S.commits+S.rejected)+'건 중 '+n(S.commits)+'건이 커밋됐다. '+S.overlapping+'회차 모두 커밋이 겹쳤으며, 준비금 변경은 각 회차의 진행 중인 송금이 끝난 후 반영됐다. 영수증을 순서대로 다시 적용한 결과 최저 잔액은 '+won(D.audit.minimum_balance_ever)+'이었다.')
put('control','매 회차 별도 검산에서 세 테이블의 '+n(C.accounts+C.reserves+1)+'행을 합산했다. 모든 판정이 일치했다. 이 시간은 유지 비용 비교에서 제외했다.')
$('all').innerHTML=D.steps.map(r=>row([r.step,won(r.margin),n(r.commits),n(r.rejected),r.live.visited,r.live.scalar,r.nodes.covered.value?'참':'거짓'])).join('')
</script></html>"""
(OUT/"proofs.html").write_text(page.replace("__DATA__", json.dumps(data).replace("<",r"\u003c")))
