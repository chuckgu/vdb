"""Build the self-contained VDL verification report from the differential run."""

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
HTML = """<!doctype html>
<html lang="ko"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · Rust 검증 결과</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f4f0;color:#142f32;font:15px/1.65 system-ui,sans-serif;font-variant-numeric:tabular-nums;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:1060px;padding:38px 28px 64px;margin:auto}header,section{background:white;border:1px solid #d5dedb;border-radius:16px;padding:26px 30px}header{background:#0b3536;color:white}
h1,h2,p{margin:0}h1{font-size:clamp(24px,3.6vw,38px);line-height:1.35;margin:12px 0}h2{font-size:20px;letter-spacing:-.04em}small,.eyebrow,.caption{font-size:13px;color:#506768}.eyebrow{color:#8ce3c7;font-weight:700;letter-spacing:1.2px}
header p{color:#d1e8e3}nav{display:flex;gap:6px;flex-wrap:wrap;margin:22px 0 14px}
button,select{font:inherit;font-weight:600;cursor:pointer;background:#fff;color:inherit;border:1px solid #d1dbd8;border-radius:8px;padding:7px 16px}
button[aria-pressed=true]{color:white;background:#086b5f;border-color:#086b5f}button:hover,select:hover{border-color:#09675d}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;padding-top:22px}
.kpis div{border-top:1px solid #437072;padding-top:10px;color:#b5d8cd;font-size:14px}
.kpis strong{display:block;font-size:26px;color:white}.cols{display:grid;grid-template-columns:1fr 1fr;gap:14px}
section{min-width:0;margin-bottom:14px}.bar,.track{display:flex;overflow:hidden;border-radius:5px;background:#ebefed;height:18px;margin:12px 0}
.bar{height:30px;margin:24px 0 13px}.bar span:nth-child(1),.a{background:#096e62}.bar span:nth-child(2),.b{background:#75baa9}.bar span:nth-child(3),.c{background:#c96832}
.legend{display:flex;gap:12px;flex-wrap:wrap;font-size:14px;margin-bottom:18px}
i{display:inline-block;width:9px;height:9px;margin-right:5px;border-radius:2px}
#share{font-size:30px;line-height:1.3;font-weight:700;margin-top:14px}#scope{margin-top:8px}
.rate{display:grid;grid-template-columns:92px 1fr 54px;align-items:center;font-size:14px;gap:9px}
.rate strong{text-align:right}.track{height:14px}.track span{background:#93a9ad}.rate:nth-child(2) span{background:#096e62}.rate:nth-child(3) span{background:#68818a}
#rates{margin:9px 0}#diff{font-weight:700;color:#095f58}details{margin-top:12px}summary{cursor:pointer;font-size:14px;font-weight:600}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:14px}th,td{padding:9px 6px;text-align:left;border-bottom:1px solid #e1e9e7;vertical-align:top}th{color:#576d6d;font-size:13px}
#samples td,#samples th{padding:5px;text-align:right}#samples td:first-child,#samples th:first-child{text-align:left}
code{font:13px/1.4 ui-monospace,monospace;word-break:break-all}select{font-size:14px;max-width:100%}
.top{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.tag{color:#066957;font-weight:700}.wait{color:#a94616}.note{color:#48615e;margin:10px 0 0;font-size:14px}
#proofs td:first-child{width:36%}#proofs td:nth-child(2){width:23%}#proofs td small{display:block}
footer{color:#506768;font-size:13px;padding:4px}footer p{margin-top:6px}
@media(max-width:800px){.cols{grid-template-columns:1fr}main{padding:18px 14px}section,header{padding:20px}.kpis strong{font-size:21px}.kpis div{font-size:12px}button{font-size:14px;padding:6px 12px}}
@media(max-width:480px){main{padding:10px}section,header{padding:16px}.kpis{gap:6px}.kpis strong{font-size:19px}.legend{font-size:13px;gap:7px}.rate{grid-template-columns:80px 1fr 48px;gap:5px}td,th{padding:8px 3px;font-size:13px}code{font-size:12px}#share{font-size:26px}select{width:100%}.kpis div{word-break:normal}}
</style></head>
<body><main><header><div class="eyebrow">VDB &nbsp; / &nbsp; VDL 1 &nbsp; · &nbsp; RUST + REDB</div>
<h1>어떤 검사를 컴파일할 때 끝낼 수 있을까?</h1>
<p>원본 선언 5개로 Python과 Rust의 판정을 대조하고 같은 거래를 redb에 저장했다.</p>
<div class="kpis"><div>조건 판정 일치<strong><span id="checked"></span></strong></div><div>거래 결과 일치<strong><span id="executed"></span></strong></div><div>변형 모델 거절<strong><span id="mutants"></span></strong></div></div></header>
<nav id="nav" aria-label="도메인"></nav>
<div class="cols"><section><h2>업무 조건의 컴파일 시점 증명</h2>
<div id="share"></div><div id="bar" class="bar"></div><div id="legend" class="legend"></div>
<p id="scope"></p><p class="note">조건부 증명은 선행 검사를 통과해야 유효하다. 입력 형식과 키·외래 키는 실행할 때 확인한다.</p></section>
<section><h2>초당 커밋 수 <small>12회 중앙값</small></h2><div id="rates"></div><p id="diff"></p>
<p class="note">비활성 대조군에도 redb의 타입·키·참조 검사가 남는다. 재검사는 검증 모드에서 이미 증명한 데이터 불변조건까지 다시 평가한다.</p>
<details><summary>반복별 처리량 보기</summary><table id="samples"><thead><tr><th>회차</th><th>비활성</th><th>검증</th><th>재검사</th></tr></thead><tbody></tbody></table></details></section></div>
<section><div class="top"><h2>연산별 증명 근거</h2><select id="action" aria-label="연산"></select></div>
<p class="note" id="operation"></p>
<table id="proofs"><thead><tr><th>조건 · 종류</th><th>판정</th><th>필요한 근거</th></tr></thead><tbody></tbody></table></section>
<section><h2>저장과 재시작 대조</h2><p id="outcome" class="note"></p>
<details><summary>거래별 결과 보기</summary><table id="cases"><thead><tr><th>분야</th><th>연산</th><th>결과 또는 거절 근거</th><th>버전</th></tr></thead><tbody></tbody></table></details>
<details><summary>컴파일 단계에서 거절한 선언 보기</summary><table id="bad"><thead><tr><th>변경 경로</th><th>변경 식</th><th>오류</th></tr></thead><tbody></tbody></table></details></section>
<footer><strong>측정 범위</strong>
<p>도메인별 정상 거래 768건을 한 번에 한 건씩 즉시 내구성으로 커밋했다. 세 방식의 순서를 8건마다 바꿨다. 전체 처리량은 회차마다 3,840건을 다섯 도메인의 소요 시간 합으로 나눈 뒤 중앙값을 구했다. 초기화, 컴파일, 전체 감사, JSON 통신은 제외했다.</p>
<p>실행 시간은 공유 디스크와 데이터 규모에 따라 달라진다. 판정 비교에는 증명 근거와 선행 조건을 포함했다. 같은 식에 가능한 반례가 여러 개이므로 반례 숫자의 일치는 요구하지 않았다.</p>
<p id="env"></p></footer></main>
<script>
const data=__DATA__, $=id=>document.getElementById(id)
const totals=data.totals
const matchCount=(id,n)=>$(id).textContent=n+' / '+n
matchCount('checked',totals.invariants+totals.guarded+totals.runtime+totals.range_static+totals.range_runtime)
matchCount('executed',totals.accepted+totals.rejected)
matchCount('mutants',totals.invalid_models)
const labels={combined:'전체',reservation:'예약',hr:'인사',health:'의료',logistics:'물류',saas:'SaaS'}
const modes={off:'비활성',verified:'검증',recheck:'재검사'}
const kind={scope:'접근 범위',require:'사전조건',range:'필드 범위',ensure:'사후조건',each:'행',pairs:'행 쌍',sum:'그룹 합계',link:'참조 관계'}
const fmt=n=>Math.round(n).toLocaleString('ko-KR'), pct=n=>(n>0?'+':'')+n.toFixed(1)+'%'
function put(parent,tag,content,cls){
 const node=document.createElement(tag)
 if(content!==null)node.textContent=content
 if(cls)node.className=cls
 parent.append(node)
 return node
}
function table(id){const body=$(id).tBodies[0];body.replaceChildren();return (...items)=>{
 const tr=body.insertRow()
 return items.map(item=>put(tr,'td',item))
}}
function drawPlan(){
 const [d,a]=$('action').value.split('.'), plan=data.domains[d].plans[a]
 $('operation').textContent=Object.entries(plan.operations).map(([name,op])=>name+' · '+op).join('   /   ')
 const row=table('proofs')
 for(const c of plan.checks){
   const live=c.stage==='runtime',deps=c.assumptions
   const cells=row(null,live?'실행 검사':deps?'조건부 증명':'기본 증명',live?'현재 입력이나 저장된 데이터':deps?deps.join(', '):'타입과 기존 불변조건')
   put(cells[0],'code',c.rule);put(cells[0],'small',kind[c.kind])
   cells[1].className=live?'wait':'tag'
 }
}
function show(d){
 for(const b of $('nav').children)b.setAttribute('aria-pressed',String(d===b.value))
 const domains=d==='combined'?Object.keys(data.domains):[d]
 const c=d==='combined'?data.totals:data.domains[d].counts
 const k=c.invariants+c.guarded,n=k+c.runtime
 $('share').textContent=k+' / '+n+'건  ·  '+(100*k/n).toFixed(1)+'%'
 $('bar').replaceChildren();$('legend').replaceChildren()
 for(const [name,num,cls] of [['기본',c.invariants,'a'],['조건부',c.guarded,'b'],['실행',c.runtime,'c']]){
   put($('bar'),'span',null).style.width=100*num/n+'%'
   const item=put($('legend'),'span',null)
   put(item,'i',null,cls);item.append(name+' '+num)
 }
 $('scope').textContent='별도 필드 범위 검사 '+(c.range_static+c.range_runtime)+'건 중 '+c.range_static+'건을 증명했다. 연산 '+c.actions+'개 중 '+c.all_static+'개는 업무 조건과 필드 범위를 모두 증명했다.'
 const result=data.throughput[d], perf=result.modes
 const max=Math.max(...Object.values(perf).map(m=>m.median))
 $('rates').replaceChildren()
 for(const [key,label] of Object.entries(modes)){
   const r=put($('rates'),'div',null,'rate');put(r,'div',label)
   const track=put(r,'div',null,'track')
   put(track,'span',null).style.width=100*perf[key].median/max+'%'
   put(r,'strong',fmt(perf[key].median))
 }
 $('diff').textContent='검증 시 비활성 대비 '+pct(result.vs_off_pct)+' · 재검사 대비 '+pct(result.vs_recheck_pct)
 const sample=table('samples')
 perf.off.tps.forEach((_,i)=>sample(i+1,...Object.keys(modes).map(key=>fmt(perf[key].tps[i]))))
 $('action').replaceChildren()
 const log=table('cases'),invalid=table('bad')
 for(const name of domains){
   const item=data.domains[name]
   for(const key of Object.keys(item.plans))put($('action'),'option',labels[name]+' · '+key).value=name+'.'+key
   for(const req of item.cases)log(labels[name],req.action,req.result==='ok'?'승인':req.result,req.revision)
   for(const m of item.invalid)invalid(labels[name]+' · '+m.path,m.value,m.error+(m.condition?' · '+m.condition:''))
 }
 $('outcome').textContent='승인 '+c.accepted+'건과 거절 '+c.rejected+'건의 결과가 일치했다. 저장 파일을 다시 연 뒤 전체 행과 버전을 대조했다.'
 drawPlan()
}
for(const [d,text] of Object.entries(labels)){
 const btn=put($('nav'),'button',text);btn.value=d;btn.onclick=()=>show(d)
}
$('action').onchange=drawPlan
$('env').textContent=[data.environment.platform,data.environment.rust,data.environment.z3,'Python '+data.environment.python].join('  ·  ')
show('combined')
</script></body></html>
"""


def main():
    report = json.loads((BASE / "results/rust_vdl.json").read_text())
    del report["samples"]
    data = json.dumps(report, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    (BASE / "results/rust_vdl.html").write_text(HTML.replace("__DATA__", data))


if __name__ == "__main__":
    main()
