"""Replay the real reverse graph and embed it alongside the recorded timings."""
import json
from statistics import median

from bench_context_graph import OUTPUT, PREVIOUS, totals, request
from examples.context_graph import Database, model, scenarios

data = json.loads(OUTPUT.read_text())
for mode, summary in data["totals"].items():
    assert summary == totals(data["runs"], mode)
rows = json.loads(PREVIOUS.read_text())["sessions"]
data["labels"] = model["workflow"]["language"]["labels"]
data["plans"] = {}
with Database(ontology=model) as db:
    for i, row in enumerate(rows):
        if not row["decisions"]["history"]["asked"]:
            key = f"p{i}"
            actual = db.prepare_request(key, **request(row))
            data["plans"][key] = dict(id=i, text=row["text"], binding=row["binding"],
                                      old=actual["intent"]["goal"])
    data["nodes"] = db.proof_graph()["context"]["nodes"]
    for name, patch in scenarios().items():
        run = data["runs"][name]
        preview = db.update_context(patch, 1, dry_run=True)
        assert dict(preview, status="published") == run["incremental"]["update"]
        for case in run.values():
            case["ms"] = round(median(x["total_ns"] for x in case["samples"])/1e6, 1)
data["edits"] = scenarios()
html = r'''<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 업무 맥락 증명 의존성</title>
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
#matrix{display:grid;grid-template-columns:repeat(30,1fr);gap:4px;margin:13px 0 17px}
#matrix button{background:#b3e3d2;border-color:transparent;border-radius:4px;font-size:0;padding:0;height:24px}
#matrix button.hit{background:#f2b375}#matrix button.ask{background:#9e480d}
#matrix button[aria-pressed=true],#matrix button:hover{box-shadow:inset 0 0 0 2px #18343a,inset 0 0 0 4px white}
#legend{display:flex;gap:15px;flex-wrap:wrap;margin-top:13px;font-size:13px}
#legend b:before{content:"";display:inline-block;background:#a7dfcb;width:10px;height:10px;margin-right:6px;border-radius:2px}
#legend b:nth-child(2):before{background:#f2b375}#legend b:last-child:before{background:#9e480d}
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
nav button{font-size:13px;padding:6px 9px}#matrix{grid-template-columns:repeat(12,1fr);gap:4px}#matrix button{height:21px}
#legend{gap:6px 12px}select{flex-basis:100%;width:100%;font-size:14px}
.panel{padding:13px}#path{flex-direction:column;gap:4px}#path span{line-height:1;transform:rotate(90deg)}
#path div{padding:7px 10px}th,td{font-size:12px;padding:7px 3px}th{word-break:normal}
}
</style></head><body><main>
<header><span><b>VDB</b>검증 컴파일러 연구</span><span>업무 맥락 · 증명 의존성 그래프</span></header>
<h1>업무 규칙이 바뀌면 어디까지 다시 검증할까?</h1>
<p>변경 5종을 각각 같은 초기 상태에 적용했다. 한 번에 75건씩 총 375건을 비교했다.</p>
<section class="hero">
<div>재검증 시간<strong id="time"></strong><small id="speed"></small></div>
<div>변경으로 생긴 질문<strong id="extra"></strong><small id="total"></small></div>
<div>잘못된 목적 선택<strong id="wrong"></strong><small id="kept"></small></div>
</section>
<article>
<div class="row"><h2>변경이 전파되는 경로</h2><small>각 칸은 기존 자동 처리 계획 한 개</small></div>
<nav id="edits" aria-label="변경 유형"></nav>
<p id="desc"></p>
<div id="legend"></div><div id="matrix" aria-label="검증 계획 선택"></div>
<div class="row"><select id="plan" aria-label="사용자와 요청"></select><span id="tag"></span></div>
<div class="panel" aria-live="polite">
<div id="path"></div><h3 id="conclusion"></h3><p id="why"></p><p id="compare"></p>
<details id="raw"><summary>변경 내용과 실제 의존성 보기</summary><pre id="code"></pre></details>
</div>
</article>
<article><h2>전체 재검증과 선택적 재검증</h2>
<table><thead><tr><th>변경 유형</th><th>다시 검증한 계획</th><th>새 질문</th><th>전체 시간</th><th>선택적 시간</th></tr></thead><tbody id="records"></tbody></table>
<p id="costs"></p>
<p class="note" id="method"></p>
<details><summary>측정 범위와 한계</summary>
<p class="note">전체 방식은 맥락에 의존하는 계획과 이전 답변을 모두 무효화하고 모든 보고서를 검증한다. 선택적 방식은 역할과 주제, 조직과 적용 기간, 보고서, 이전 답변에 연결된 노드만 무효화한다. 새 규칙의 적용 범위도 확인한다. 양쪽 모두 같은 쿼리 분석 캐시로 시작한다.</p>
<p class="note">타이머에는 변경 검증과 반영, 영향받은 요청의 해석과 자동 처리 계획 재등록, 질문 생성이 들어간다. 예제 데이터 입력과 조회, 모의 사용자 답변 이후 작업, 디스크 기록은 제외했다. 각 변경의 시간은 반복 측정의 중앙값이고 합계는 회차별 다섯 시간 합의 중앙값이다.</p>
<p class="note">기존 역할과 의도를 수작업으로 배정한 한국어 합성 실험이다. 질문에 정확히 답한다고 가정했다. 두 방식의 최종 목적이 일치하는지 확인하고, 실행 결과를 별도 계산과 대조했다. 실제 사용자가 등록된 업무 기준과 다른 의도를 갖는 경우까지 보장하지 않는다.</p>
</details>
</article>
<footer>저장된 실험 결과를 재생하는 오프라인 보고서다. 한 요청에 여러 근거가 있으면 대표 경로를 표시한다.</footer>
</main><script>
const d=__DATA__,f=d.totals.full,s=d.totals.incremental
const $=id=>document.getElementById(id),put=(id,t)=>$(id).textContent=t
const add=(id,tag,t)=>{const el=document.createElement(tag);el.textContent=t;(typeof id==='string'?$(id):id).append(el);return el}
const stat=(k,a,b)=>{put(k,a+' → ');add(k,'em',b)}
const pct=(a,b)=>((1-b/a)*100).toFixed(1)+'%'
const sec=x=>(x/1000).toFixed(2)+'초'
stat('time',sec(f.median_ms),sec(s.median_ms))
put('speed',pct(f.median_ms,s.median_ms)+' 감소 · '+d.repeats+'회 중앙값')
stat('extra',f.extra,s.extra+'건')
put('total','기존 질문 포함 '+f.questions+' → '+s.questions+'건')
stat('wrong',f.wrong,s.wrong+'건')
put('kept','계획 '+f.plans+'건 중 '+s.retained+'건 유지')
const changes={
 assignment:['사용자 역할 이동','sora의 역할을 배송에서 상품 기획으로 변경했다. 주문 건수의 기본 기준이 사라져 두 요청은 다시 물어야 한다.',15],
 role:['역할 기본값 변경','분석팀 재고의 기본값을 예약분을 포함한 실물 재고로 지정했다. 기존 가용 재고 답변을 무효화한다.',14],
 policy:['조직 정책 수정','재무팀 매출 정책을 환불 차감 후 순액에서 차감 전 총액으로 바꿨다.',7],
 newPolicy:['새 정책 추가','40일부터 분석팀 매출에는 배송 완료 기준을 적용한다. 이전에는 없던 규칙이므로 새 적용 대상까지 확인한다.',41],
 report:['보고서 정의 변경','고객별 매출 보고서의 기간 기준을 주문일에서 배송일로 바꿨다. 새 지표와 쿼리의 일치 여부를 검증한다.',5]}
const human={user:'역할 배정',role:'역할 기본값',policy:'조직 정책',lookup:'정책 적용 범위',definition:'보고서 정의',certificate:'보고서 증명',report:'지정 보고서',answer:'이전 답변',decision:'목적 결정',plan:'실행 계획'}
const label=k=>d.labels[k]
function info(k){
 const [type,...rest]=k.split(':'), id=rest.join(' · ')
 if(type==='lookup')return [human[type],rest.slice(-2).join(' · ')]
 if(type==='decision')return [human[type],d.plans[rest[0]].binding.user]
 return [human[type]||type,id]
}
let active
function lineage(node,bad){
 if(!d.nodes[node])return [node]
 const paths=d.nodes[node].premises.filter(k=>bad.includes(k)).map(k=>lineage(k,bad))
 return [...(paths.sort((a,b)=>b.length-a.length)[0]||[]),node]
}
function show(key){
 const run=d.runs[active], r=run.incremental, u=r.update, p=d.plans[key]
 const hit=u.plans.includes(key), ask=r.extra.includes(p.id), after=r.intents[p.id]
 $('plan').value=key
 for(const b of $('matrix').children)b.setAttribute('aria-pressed',b.dataset.id===key)
 put('tag',ask?'재질문':hit?'재검증 후 자동 처리':'기존 계획 재사용')
 $('tag').classList.toggle('hit',hit)
 const deps=d.nodes['decision:'+key].premises
 const chain=hit?lineage('plan:'+key,[...u.roots,...u.invalidated]):[deps.find(k=>k.startsWith('answer:'))||deps.find(k=>k.startsWith('report:'))||deps.find(k=>k.startsWith('role:'))||'user:'+p.binding.user,'decision:'+key,'plan:'+key]
 $('path').replaceChildren()
 chain.forEach((item,n)=>{
  if(n)add('path','span','→')
  const box=add('path','div',''),[type,value]=info(item)
  if(hit)box.className='hit'
  add(box,'small',type);add(box,'b',value)
 })
 put('conclusion',p.old===after?label(after):label(p.old)+' → '+label(after))
 put('why',ask?'기존 근거가 효력을 잃었습니다. 표시된 결과는 모의 사용자가 다시 선택한 기준입니다.':
   hit?p.old===after?'의존 근거가 바뀌어 다시 검증했고 같은 기준을 확정했습니다.':'바뀐 근거에 따라 새 기준으로 쿼리를 등록했습니다.':
   '변경된 조건이 이 계획의 유효한 근거에 닿지 않습니다. 이전 계획을 다시 컴파일하지 않았습니다.')
 put('compare','이 변경 전체에서 새로 물은 횟수는 전체 재검증 '+run.full.extra.length+'건, 선택적 재검증 '+r.extra.length+'건입니다.')
 $('raw').open=false
 put('code',JSON.stringify({changes:d.edits[active],roots:u.roots,binding:p.binding,dependencies:deps,invalidated:u.invalidated,retained:u.retained_plans},null,2))
}
function render(k){
 active=k
 const r=d.runs[k].incremental, u=r.update
 for(const b of $('edits').children)b.setAttribute('aria-pressed',b.dataset.id===k)
 put('desc',changes[k][1])
 $('legend').replaceChildren()
 for(const t of ['재사용 '+u.retained_plans+'건','재검증 후 자동 '+(u.plans.length-r.extra.length)+'건','재질문 '+r.extra.length+'건'])add('legend','b',t)
 $('matrix').replaceChildren()
 for(const [id,p] of Object.entries(d.plans)){
  const b=add('matrix','button','')
  b.dataset.id=id
  b.className=r.extra.includes(p.id)?'ask':u.plans.includes(id)?'hit':''
  b.title=id+' · '+p.binding.user+' · '+p.text
  b.setAttribute('aria-label',b.title)
  b.onclick=()=>show(id)
 }
 show('p'+changes[k][2])
}
function row(items){const tr=add('records','tr','');for(const x of items)add(tr,'td',x)}
for(const [k,[title]] of Object.entries(changes)){
 const b=add('edits','button',title);b.dataset.id=k;b.onclick=()=>render(k)
 const {full:a,incremental:b2}=d.runs[k]
 row([title,a.update.plans.length+' → '+b2.update.plans.length,a.extra.length+' → '+b2.extra.length,sec(a.ms),sec(b2.ms)])
}
row(['합계',f.plans+' → '+s.plans,f.extra+' → '+s.extra,sec(f.median_ms),sec(s.median_ms)])
put('costs','Z3 Solver.check 호출 '+f.checks.toLocaleString()+' → '+s.checks+'회  ·  보고서 검증 '+f.reports+' → '+s.reports+'건  ·  새 질문 '+pct(f.extra,s.extra)+' 감소')
put('method','각 실험의 기존 질문 '+d.pending+'건씩 총 '+d.pending*5+'건은 새 질문에서 제외했다. 이를 포함하면 전체 질문은 '+f.questions+'건에서 '+s.questions+'건으로 '+pct(f.questions,s.questions)+' 줄었다.')
for(const [k,p] of Object.entries(d.plans))$('plan').add(new Option(p.text+' · '+p.binding.user+' ('+k+')',k))
$('plan').onchange=()=>show($('plan').value)
render('newPolicy')
</script></body></html>'''
OUTPUT.with_suffix(".html").write_text(html.replace("__DATA__",json.dumps(
    data, ensure_ascii=False, separators=(",",":")).replace("<",r"\u003c")))
