"""Generate an offline explorer. Show the compiler output, never approximate it."""

import json

from bench_domains import OUTPUT, summarize

data = json.loads(OUTPUT.read_text())
for row in data["domains"].values():
    assert all(v == row["summary"][k] for k, v in summarize(row["plans"]).items())

html = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 다섯 도메인의 컴파일 검증</title>
<style>
*{box-sizing:border-box}
:root{--ink:#142f3a;--text:#516571;--border:#d9e2e4;--green:#067769;--blue:#5276be;--gold:#efb868;--bg:#f2f6f5}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.58 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1120px;margin:auto;padding:24px 30px 38px}
header,.line,.legend,.stats{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
header{font-size:13px;color:var(--text);padding-bottom:16px;border-bottom:1px solid #cad8d9}
header b{letter-spacing:.1em;background:var(--ink);color:white;border-radius:5px;padding:5px 10px;margin-right:10px}
h1,h2,h3,p{margin:0}
h1,h2,h3,strong{letter-spacing:-.04em;line-height:1.38}
h1{font-size:clamp(28px,3.45vw,39px);margin:26px 0 8px;text-wrap:balance}
p,small,footer,.muted{color:var(--text)}
h2{font-size:21px}h3{font-size:17px}small,footer{font-size:13px}
section,.stats{border:1px solid var(--border);padding:22px 26px;background:white;border-radius:15px;margin:17px 0}
.stats{background:#133943;color:white;border:0;display:grid;grid-template-columns:1.1fr 1.1fr 1fr;gap:18px}
.stats div+div{border-left:1px solid #47646b;padding-left:24px}
.stats strong{display:block;font-size:clamp(26px,3.1vw,36px);margin:5px 0;color:#9be4ce}
.stats small{color:#d4e5e6}
.legend{gap:14px;font-size:13px;justify-content:start}
.legend b:before{content:"";display:inline-block;width:10px;height:10px;background:var(--green);border-radius:2px;margin-right:5px}
.legend b:nth-child(2):before{background:var(--blue)}.legend b:last-child:before{background:var(--gold)}
button,select{font:inherit;color:inherit;cursor:pointer}
button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #5185b8;outline-offset:3px}
#chart{display:grid;gap:4px;margin:16px 0 9px}
#chart button{border:1px solid transparent;border-radius:8px;background:#f6f9f9;padding:10px 14px;display:grid;grid-template-columns:156px 1fr 138px;align-items:center;gap:16px;text-align:left}
#chart button[aria-pressed=true]{border-color:var(--green);background:#e4f4ef}
#chart button:hover{border-color:#779d95}
#chart button>span:last-child{text-align:right;font-size:14px}
.bar{display:flex;gap:2px;color:white;overflow:hidden;border-radius:4px;line-height:23px;font-size:13px;text-align:center}
.bar b:nth-child(1){background:var(--green)}.bar b:nth-child(2){background:var(--blue)}.bar b:nth-child(3){background:var(--gold);color:#52330c}
#facts{font-size:14px;line-height:1.75;color:var(--ink);margin-top:14px}
select{max-width:100%;background:white;color:var(--ink);border:1px solid #b1c8c9;padding:7px 10px;border-radius:7px;font-weight:600;font-size:14px}
.note{font-size:14px;margin-top:10px}
#checks{display:grid;gap:6px;margin:15px 0}
#checks button{border:1px solid var(--border);background:white;border-radius:7px;display:grid;grid-template-columns:110px minmax(145px,1fr) 1.6fr;align-items:center;gap:12px;text-align:left;padding:10px 14px;font-size:14px}
#checks button[aria-pressed=true],#checks button:hover{border-color:#709a99;background:#f4faf7}
.badge{font-size:12px;text-align:center;border-radius:5px;background:#d9f0ea;color:#066054;font-weight:650;padding:4px 9px}
.guarded{background:#e5ecfd;color:#244b91}.runtime{background:#fff0da;color:#824614}
.detail{background:#f2f6f5;border-left:3px solid #86a7a6;padding:15px 18px;border-radius:6px;font-size:14px;margin:10px 0}
#reason{margin-top:7px}
pre{font:13px/1.6 ui-monospace,monospace;color:#d8f7ee;white-space:pre-wrap;overflow-wrap:anywhere;background:#12343c;padding:14px;border-radius:8px;margin:10px 0;max-height:410px;overflow:auto}
summary{cursor:pointer;font-weight:600;color:var(--green);font-size:14px}details{margin-top:12px}
#limits{margin-top:13px;font-size:14px;padding:12px 15px;border-radius:8px;background:#fff6e9;color:#704715}
#lower{display:grid;grid-template-columns:1fr 1fr;gap:20px}#lower>div{min-width:0}
#lower h3{margin-bottom:8px}
.rule{padding:8px 0;border-bottom:1px solid var(--border);font-size:14px}
.rule b{font-size:13px;margin-right:9px;color:var(--green)}
footer{padding:0 2px}
@media(max-width:750px){
 main{padding:17px 12px 32px}header{font-size:12px}section{padding:17px 13px}.stats{padding:15px;grid-template-columns:1fr 1fr;gap:11px}
 .stats div+div{padding-left:12px}.stats div:nth-child(2){border:0;padding-left:0}.stats div:first-child{grid-column:1/-1;padding-bottom:11px;border-bottom:1px solid #47646b}.stats small{font-size:12px}
 #chart button{grid-template-columns:1fr auto;gap:4px;font-size:14px;padding:9px}#chart button>span:last-child{font-size:13px}
 .bar{grid-row:2;grid-column:1/-1;line-height:21px;font-size:12px}.legend{gap:10px;font-size:12px}
 #checks button{grid-template-columns:88px 1fr;padding:8px;gap:6px}#checks button>span:last-child{grid-column:1/-1}
 #lower{grid-template-columns:minmax(0,1fr)}h2{font-size:19px}.note{font-size:13px}
}
</style></head>
<body><main>
<header><span><b>VDB</b>검증 컴파일러 연구</span><span>VDL 1 · 도메인 독립성</span></header>
<h1>업무 규칙을 어디까지 미리 증명할 수 있을까?</h1>
<p>다섯 도메인의 JSON 선언을 하나의 컴파일러로 검증했습니다. 도메인을 추가할 때 엔진과 컴파일러의 소스 변경은 0줄입니다.</p>
<div class="stats" id="stats"></div>
<section>
<div class="line"><h2>도메인별 업무 검증</h2><div class="legend"><b>기본 증명</b><b>조건부 증명</b><b>실행 검사</b></div></div>
<div id="chart" aria-label="도메인 선택"></div>
<p class="note">각 막대의 숫자는 연산별로 적용되는 검증 건수입니다. 오른쪽은 두 종류의 증명을 합산한 비율입니다. 도메인을 선택하면 아래에서 판정 근거를 볼 수 있습니다.</p>
<p id="facts">기본 증명은 입력 타입과 기존 불변조건을 전제로 합니다. 조건부 증명은 해당 요청의 실행 조건을 통과해야 성립합니다. 실행 검사는 실제 입력값이나 저장된 행에 따라 결과가 달라집니다.</p>
</section>
<section>
<div class="line"><h2 id="domain"></h2><select aria-label="업무 연산" id="action"></select></div>
<p id="summary" class="note"></p>
<div id="checks"></div>
<div id="detail" class="detail" aria-live="polite"><h3 id="rule"></h3><p id="reason"></p><pre id="proof"></pre></div>
<p class="note" id="bounds"></p>
<details><summary>실제 연산 선언과 필드 범위 검사</summary><pre id="source"></pre></details>
</section>
<section id="lower"><div>
<h3 id="catalog"></h3><div id="list"></div><div id="limits"></div>
</div><div>
<h3>실행과 반례 검증</h3>
<p id="cases" class="note"></p>
<details><summary>컴파일에서 거절한 변형 2건</summary><pre id="bad"></pre></details>
<details><summary>실행 입력과 기대한 결과</summary><pre id="steps"></pre></details>
<details><summary>전체 JSON 선언</summary><pre id="model"></pre></details>
</div></section>
<footer>범위 확인용으로 도메인별 6개 요구를 직접 골랐습니다. 이 표본의 지원 비율은 일반적인 업무 규칙 전체의 지원율을 추정하지 않습니다. 같은 규칙도 여러 연산에서 확인하므로 검증 건수와 고유 규칙 수는 다릅니다. 48건의 필드 범위 검사와 입력 타입, 키 존재 여부, 참조 무결성 검사는 업무 검증 분모에서 제외했습니다. 모든 실행은 메모리 DB에서 이루어졌습니다.</footer>
</main>
<script>
const D=__DATA__, $=id=>document.getElementById(id),put=(id,x)=>$(id).textContent=x
const pretty=x=>JSON.stringify(x,null,2)
const names={invariants:'기본 증명',guarded:'조건부 증명',runtime:'실행 검사'}
const kinds={require:'사전조건',ensure:'사후조건',scope:'테넌트 범위',each:'행 조건',link:'테이블 간 관계',sum:'그룹별 합계',pairs:'행 간 조건'}
const actions={reserve:'예약 등록',reschedule:'시간 이동',cancel:'예약 취소',resize:'용량 조정',purge:'기록 삭제',submit:'휴가 신청',approve:'휴가 승인',withdraw:'휴가 철회',setQuota:'한도 변경',record:'방문 기록',prescribe:'처방 기록',extend:'기간 연장',stop:'기록 비활성화',correctDate:'방문일 수정',ship:'출고',returnGoods:'반품',restock:'입고',createFolder:'폴더 생성',upload:'문서 등록',move:'문서 이동',rename:'이름 변경',deleteFile:'문서 삭제',resizePlan:'요금제 한도 변경'}
const first={reservation:'reserve',hr:'approve',health:'prescribe',logistics:'ship',saas:'upload'}
const primary={reservation:'noDoubleBooking',hr:'withinQuota',health:'samePatient',logistics:'dispatched',saas:'sameOwner'}
const pct=t=>(t.static/t.business*100).toFixed(1)+'%'
const t=D.totals
$('stats').innerHTML=[
 ['검토한 요구 중 선언 가능',t.catalog+' / '+(t.catalog+t.outside),'도메인별 5개 지원 · 1개 범위 밖'],
 ['컴파일에서 증명',t.static+' / '+t.business+'건',pct(t)+' · 조건부 '+t.guarded+'건 포함'],
 ['실행 검사로 남은 업무 조건',t.runtime+'건',t.actions+'개 연산 · '+t.named+'개 이름 붙인 규칙']
].map(([a,b,c])=>'<div>'+a+'<strong>'+b+'</strong><small>'+c+'</small></div>').join('')
let key
function toggle(id,selected){
 Array.from($(id).children).forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.key===selected)))
}
function button(id,k,fn){
 const b=document.createElement('button');b.dataset.key=k;b.onclick=fn;$(id).append(b);return b
}
function definition(domain,op,c){
 const rule=c.rule.split('.')[0],source=domain.declaration
 return source.rules[rule]||source.actions[op][c.kind]?.[rule]
}
function render(){
 const d=D.domains[key],op=$('action').value,plan=d.plans[op],checks=plan.checks.filter(c=>c.kind!=='range'),ranges=plan.checks.filter(c=>c.kind==='range')
 const n=checks.filter(c=>c.stage==='static').length
 put('summary',checks.length+'건 중 '+n+'건을 컴파일할 때 증명했습니다. 조건을 선택하면 선언과 판정 근거가 표시됩니다.')
 $('checks').replaceChildren()
 for(const c of checks){
   const stage=c.basis||'runtime'
   const b=button('checks',c.rule,()=>{
     toggle('checks',c.rule)
     put('rule',kinds[c.kind]+' · '+c.rule)
     const msg=stage==='invariants'?'기존 불변조건과 타입을 지키는 상태에서 이 연산을 수행하면 조건이 보존됩니다.':
         stage==='guarded'?c.assumptions.join(', ')+' 검사가 통과하면 이 조건도 성립합니다.':
         '컴파일러가 아래 가정에서 위반 가능성을 찾았습니다. 실제로 도달 가능한 거래인지는 별도 문제이므로 실행할 때 값을 검사합니다.'
     put('reason',msg);put('proof',pretty({[c.rule]:definition(d,op,c),...c}))
   })
   const badge=document.createElement('span');badge.className='badge '+stage;badge.textContent=names[stage]
   const id=document.createElement('b');id.textContent=c.rule
   const label=document.createElement('span');label.className='muted';label.textContent=d.rules[c.rule]||d.rules[op+'.'+c.rule]||d.rules[c.rule.split('.')[0]]||kinds[c.kind]
   b.append(badge,id,label)
 }
 const bs=Array.from($('checks').children)
 ;(bs.find(x=>x.dataset.key===primary[key])||bs[0]).click()
 put('bounds','별도 필드 범위 검사 '+ranges.length+'건 중 '+ranges.filter(c=>c.stage==='runtime').length+'건이 실행 시점에 남습니다. 키와 참조는 실제 데이터에서 확인합니다.')
 put('source',pretty({[op]:d.declaration.actions[op],ranges}))
}
function select(k){
 key=k;toggle('chart',key)
 const d=D.domains[key],s=d.summary
 put('domain',d.name+' · 연산별 판정')
 $('action').replaceChildren(...Object.keys(d.plans).map(op=>new Option(actions[op]+' · '+op,op)))
 $('action').value=first[k];render()
 put('catalog',d.name+'에서 선언한 요구 5개')
 $('list').replaceChildren(...Object.entries(d.rules).map(([key,x])=>{
    const v=document.createElement('div');v.className='rule'
    const label=document.createElement('b');label.textContent=key;v.append(label,x);return v
 }))
 put('limits','지원 범위 밖 · '+d.outside)
 put('cases','정상 '+s.committed+'건을 커밋하고 오류 '+s.rejected+'건을 거절했습니다. 매번 전체 상태를 검사하고 거절된 거래가 데이터를 바꾸지 않았는지 대조했습니다.')
 put('bad',pretty(d.mutants));put('steps',pretty(d.scenarios));put('model',pretty(d.declaration))
}
for(const [k,d] of Object.entries(D.domains)){
 const s=d.summary,b=button('chart',k,()=>select(k))
 b.innerHTML='<b>'+d.name+'</b><span class="bar">'+[s.invariants,s.guarded,s.runtime].map(n=>'<b style="flex:'+n+'">'+n+'</b>').join('')+'</span><span>'+s.static+' / '+s.business+'건 · <b>'+pct(s)+'</b></span>'
}
$('action').onchange=render
select('reservation')
</script></body></html>"""
OUTPUT.with_suffix(".html").write_text(
    html.replace(
        "__DATA__",
        json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
    )
)
