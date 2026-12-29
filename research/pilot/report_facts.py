"""Render the recorded runs as a self-contained, offline Korean report."""
from pathlib import Path
import json

OUT = Path(__file__).resolve().parent / "results"
data = json.loads((OUT / "facts.json").read_text())
page = r"""<!doctype html>
<html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 데이터가 바뀌어도 남는 증명</title>
<style>
:root{--paper:#f5f6f1;--ink:#142e32;--muted:#476266;--line:#d5dfd8;--sea:#087267;
 --mint:#c5ebda;--warm:#ce6c25;--dark:#102f32}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);
 font:16px/1.62 system-ui,"Apple SD Gothic Neo","Malgun Gothic",sans-serif;word-break:keep-all;
 font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
main{max-width:1060px;margin:auto;padding:40px 26px}
header,.flex,.row,.grid{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
header{border-bottom:1px solid var(--line);padding-bottom:14px;font-size:13px;letter-spacing:.06em}
header strong{font-size:19px;color:var(--sea);letter-spacing:.02em}
h1,h2,h3,p{margin:0}h1{margin:34px 0 9px;font-size:clamp(29px,4vw,45px);line-height:1.26;letter-spacing:-.05em}
h2{font-size:23px;letter-spacing:-.04em;line-height:1.4}h3{font-size:18px}p,.muted,small{color:var(--muted)}
.lead{max-width:800px;font-size:17px}.controls{margin:32px 0 12px}
button{cursor:pointer;border:1px solid var(--line);border-radius:8px;background:white;
 padding:9px 14px;color:var(--ink);font:inherit;font-size:14px;font-weight:650}
button[aria-pressed=true]{color:white;background:var(--sea);border-color:var(--sea)}
button:focus-visible{outline:3px solid var(--warm);outline-offset:2px}
.pick{display:flex;gap:6px;flex-wrap:wrap}.hero{background:var(--dark);border-radius:18px;padding:26px 30px;color:white}
.hero p,.hero small{color:#d0e2de}.hero .grid{gap:26px}
.hero .big{font-size:clamp(44px,6.8vw,70px);font-weight:680;line-height:1.2;letter-spacing:-.04em;color:#91efc7}
.hero .grid>div:first-child{flex:2;min-width:190px}.hero .grid>div:last-child{flex:5;min-width:260px}
.hero .row{font-size:14px;gap:4px}.bar{height:12px;background:#325155;border-radius:3px;overflow:hidden;display:flex;margin:6px 0 14px}
.bar i{display:block;background:#91efc7}#old{background:#9db4b8;width:100%}
.hero>p{margin-top:18px;padding-top:14px;border-top:1px solid #456160;font-size:14px}
.panel{margin-top:16px;background:white;border:1px solid var(--line);border-radius:16px;padding:24px 28px}
.panel p{margin-top:9px}.panel h2 span{font-size:14px;letter-spacing:.08em;color:var(--sea);margin-right:12px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:16px}
table{width:100%;border-collapse:collapse;margin-top:12px;font-size:15px}
td,th{text-align:right;padding:10px 4px;border-bottom:1px solid var(--line)}
td:first-child,th:first-child{text-align:left}th{color:var(--muted);font-size:13px;font-weight:580}
tfoot td{font-weight:bold;border-bottom:none;color:var(--sea)}
small{display:block;font-size:13px;margin-top:10px}
#steps{margin:18px 0}.detail{background:#eff5f0;border-radius:12px;padding:19px 22px}
.detail .bar{background:#8bd5b7;height:18px;margin-top:14px}
.detail .bar i{background:var(--warm)}
.kpi{font-size:28px;font-weight:660;letter-spacing:-.025em}.orange{color:#924410}
.grid.metrics{display:grid;grid-template-columns:repeat(3,1fr);margin:20px 0 14px;gap:12px}
.metrics div{border-top:2px solid var(--mint);padding-top:10px}.metrics small{margin:0}
details{margin:24px 0}summary{cursor:pointer;font-weight:650}details p{margin:12px 0}
a{color:var(--sea)}footer{border-top:1px solid var(--line);padding:16px 0;font-size:13px}
@media(max-width:780px){.cols{display:block}.grid.metrics{grid-template-columns:1fr 1fr}.panel{padding:20px}.kpi{font-size:23px}}
@media(max-width:560px){main{padding:16px 12px}.panel,.hero{padding:17px}.lead,body{font-size:15px}
h2{font-size:20px}.hero .grid>div:last-child{min-width:100%}.detail{padding:14px}td,th{padding:8px 2px;font-size:13px}
button{padding:8px 10px;font-size:13px}.controls small{margin:0}.kpi{font-size:21px}.hero .big{font-size:46px}}
</style>
<main>
<header><strong>VDB / FACTS</strong><span>검증 실험 &nbsp;·&nbsp; 행별 증명 재사용</span></header>
<h1>데이터가 바뀌어도 남는 증명</h1>
<p class="lead">계좌마다 ‘가용액이 100원 이상’인지 저장했다. 다음 조회에서는 해당 계좌를 고르고, 송금에서는 최대 100원까지 보낼 수 있는지 판단하는 데 썼다.</p>
<div class="flex controls"><div class="pick" id="cases" role="group" aria-label="시작 가용액">
<button data-id="mixed">기준선 부근 · 0~200원</button><button data-id="funded">잔액 충분 · 2,000원</button></div>
<small id="spec"></small></div>
<section class="hero" aria-live="polite">
<div class="grid"><div><p>조건 평가 감소율</p><div class="big" id="saving"></div></div>
<div><div class="row"><span>기존 검증 경로</span><b id="plain"></b></div><div class="bar"><i id="old"></i></div>
<div class="row"><span>증명 저장 · 생성과 갱신 포함</span><b id="stored"></b></div><div class="bar"><i id="new"></i></div>
<small id="tally"></small></div></div>
<p id="timing"></p></section>
<div class="cols">
<section class="panel"><h2><span>01</span>어디서 검사를 줄였나</h2>
<table><thead><tr><th>조건 평가 횟수</th><th>기존</th><th>증명 저장</th></tr></thead>
<tbody id="cost"></tbody><tfoot id="sum"></tfoot></table>
<p id="guard"></p><small>각 평가의 계산량은 다르다. 타입·키·버전 검사와 증명 인덱스 조회는 위 횟수에서 제외했다.</small></section>
<section class="panel"><h2><span>02</span>송금 후 어떤 행을 다시 봤나</h2>
<table><thead><tr><th>재검사 기준</th><th>조건 평가 횟수</th></tr></thead>
<tbody id="updates"></tbody></table><p id="reuse"></p>
<small>세 행은 동일한 커밋에 대한 별도 비교다. 위 합계에는 마지막 방식의 갱신 비용만 포함한다.</small></section>
</div>
<section class="panel"><h2><span>03</span>변경 종류별로 증명이 유지되는 범위</h2>
<p>아래 항목을 선택하면 실제 갱신 직후에 기록된 판단을 볼 수 있다. 주황색은 다시 평가한 행, 녹색은 평가를 생략한 행이다.</p>
<div class="pick" id="steps" role="group" aria-label="변경 종류"></div>
<div class="detail" aria-live="polite"><div class="row"><h3 id="change"></h3><div class="orange" id="fraction"></div></div>
<div class="bar"><i id="portion"></i></div><p id="why"></p><small id="delta"></small></div>
</section>
<section class="panel"><h2><span>04</span>같은 증명을 여러 에이전트가 읽으면</h2>
<p>별도 실험에서 에이전트 8개가 먼저 같은 계좌의 가용액 135원을 읽고 각각 80원 송금을 시도했다. 이후에도 32개 계좌에서 송금을 이어 갔다. 낙관적 동시성 제어로 충돌하면 최신 상태에서 다시 읽었다.</p>
<div class="grid metrics" id="concurrent"></div><p id="audit"></p>
<small>총액과 최소 가용액은 영수증을 순서대로 적용해 확인했다. 모든 거절도 해당 시점의 가용액과 대조했다. 동시 실행의 순서와 수치는 실행마다 달라질 수 있다.</small>
</section>
<details><summary>비교 기준과 측정 범위</summary>
<p id="scope"></p><p id="setup"></p>
<p>일반 경로와 증명 저장 경로를 번갈아 실행했다. 독립적인 정수 계산으로 모든 송금의 성공·거절, 조회 결과, 최종 잔액을 대조했다. 단일 프로세스의 Python 인메모리 경로이며 네이티브 커밋과 디스크 저장 성능은 측정하지 않았다.</p>
<p>병렬 커밋 엔진은 자체 잔액 검사를 유지한다. 파일을 다시 열 때는 현재 데이터에서 행별 사실을 재구성해 저장된 판정과 대조한다.</p>
<table><thead><tr><th>회차</th><th>기존 실행</th><th>증명 저장 실행</th></tr></thead><tbody id="runs"></tbody></table></details>
<footer class="flex"><span>VDB · 행 단위 정수 조건 · 로컬 실험</span><span><a href="../FACTS.md">설계와 재현</a> &nbsp; <a href="facts.json">실측 데이터</a></span></footer>
</main>
<script>
const D=__DATA__, $=id=>document.getElementById(id), num=n=>n.toLocaleString('ko-KR'),
pct=(n,m)=>(100*n/m).toFixed(1)+'%', txt=(id,s)=>$(id).textContent=s,
row=(...cells)=>'<tr>'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>',
ms=n=>(n/1e6).toFixed(2)+' ms',
med=(arr,k)=>{let a=arr.map(x=>x[k]).sort((a,b)=>a-b), n=a.length;return(a[n>>1]+a[(n-1)>>1])/2},
select=(id,k)=>$(id).querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.id===k))
const {accounts,requests,scan_period}=D.config
txt('spec',num(accounts)+'계좌 · 송금 '+num(requests)+'건 · 조회 '+requests/scan_period+'회')
function show(k){
 select("cases",k)
 const c=D.cases[k],a=c.counts.plain,b=c.counts.stored,m=b.maintenance,oa=c.oracle,r=c.runs
 txt("saving",pct(a.total-b.total,a.total))
 txt("plain",num(a.total)+'회');txt("stored",num(b.total)+'회');$("new").style.width=pct(b.total,a.total)
 txt("tally", '저장된 판정을 '+num(b.lookups)+'회 조회했다. 두 방식의 송금 결정, 조회 결과, 최종 잔액은 모두 같았다.')
 txt("timing",'실행 시간 중앙값은 '+ms(med(r.plain,"work_ns"))+'에서 '+ms(med(r.stored,"work_ns"))+'로 늘었다. 이 실험에서는 간단한 정수 비교를 줄여도 증명을 조회하고 갱신하는 비용이 더 컸다.')
 $("cost").innerHTML=row("조회 필터",num(a.query),num(b.query))+row("송금 가용액",num(a.guard),num(b.guard))+row("최초 증명 생성","0",num(b.build))+row("커밋 후 재검사","0",num(m.checked))
 $("sum").innerHTML=row("합계",num(a.total),num(b.total))
 txt("guard",num(b.reused)+'건의 송금에서 가용액 검사를 생략했다. '+(b.guard?'나머지 '+num(b.guard)+'건은 실제 금액과 비교해 '+num(b.audit.commits-b.reused)+'건을 승인했다.':'모든 송금이 승인됐다.'))
 $("updates").innerHTML=row("매 커밋 후 전체 행",num(oa.full))+row("송금한 두 행",num(oa.touched))+row("증명으로 판정할 수 없는 행",num(m.checked))
 txt("reuse",num(b.audit.commits)+'건을 커밋했다. 변경 행 중 '+num(m.preserved)+'회('+pct(m.preserved,m.touched)+')는 기존 판정을 유지했다. 기준을 새로 충족한 경우는 '+num(m.gained)+'회, 이탈한 경우는 '+num(m.lost)+'회였다.')
 txt("scope",D.trials+'회 반복 · Python '+D.python+' · Z3 '+D.z3+' · 난수 시드 '+D.config.seed+'. 매 '+scan_period+'건마다 계좌 전체에서 가용액 100원 이상인 행을 고르고 80원을 차감한 값을 계산했다. 두 경로 모두 반환 타입의 범위를 컴파일 시점에 증명했다.')
 txt("setup",'실행 시간에는 커밋 시 증명 갱신과 결과 생성이 포함된다. 준비 비용은 따로 측정했다. 최초 사실 등록 중앙값은 '+ms(med(r.stored,"build_ns"))+', 쿼리·송금 계획 컴파일 중앙값은 기존 '+ms(med(r.plain,"compile_ns"))+', 증명 사용 '+ms(med(r.stored,"compile_ns"))+'였다.')
 $('runs').innerHTML=r.plain.map((t,i)=>row(i+1,ms(t.work_ns),ms(r.stored[i].work_ns))).join('')
}
const labels={
 unrelated:['다른 열','표시용 태그만 변경','금액 조건이 읽는 열은 변하지 않았다. 기존 판정과 그 판정을 얻은 시점을 유지했다.'],
 increase:['금액 증가','모든 금액에 20원 추가','기존에 100원 이상이던 500행은 계속 기준을 충족한다. 미달이던 500행에서만 새로 기준을 넘었는지 확인했다.'],
 decrease:['금액 감소','모든 금액에서 20원 차감','100원 미만인 400행은 더 작아져도 미달이다. 직전 단계에서 기준을 충족한 600행만 다시 검사했다.'],
 output:['값 지정','100행의 금액을 120원으로 지정','컴파일러가 변경 후 금액이 반드시 100원 이상이라는 결론을 얻었다. 해당 행에 새 판정을 바로 기록했다.'],
 point:['한 행 출금','한 행에서 50원 차감','컴파일 시점에는 100원 기준을 계속 충족할지 알 수 없다. 해당 행만 다시 확인하자 금액이 70원으로 떨어져 있었다.'],
 equivalent:['차액 유지','총액과 수수료를 각각 20원 인상','별도 테이블에서 총액과 수수료의 차이가 500원 이상인지 추적했다. 두 값에 같은 금액을 더해도 차액이 같으므로 기존 참·거짓 판정을 모두 유지했다.']}
function step(k){
 select('steps',k)
 const e=D.edits.find(x=>x.label===k), t=labels[k]
 txt('change',t[1]);txt('fraction','재검사 '+num(e.checked)+' / '+num(e.touched)+'행')
 $('portion').style.width=pct(e.checked,e.touched);txt('why',t[2])
 txt('delta','미변경 '+num(e.untouched)+'행 · 새로 충족 '+num(e.gained)+'행 · 기준 이탈 '+num(e.lost)+'행 · 처리 후 충족 '+num(e.positive)+'행')
}
for(let item of D.edits){let b=document.createElement('button');b.textContent=labels[item.label][0];b.dataset.id=item.label;b.onclick=()=>step(item.label);$('steps').appendChild(b)}
$('cases').querySelectorAll('button').forEach(b=>b.onclick=()=>show(b.dataset.id))
const c=D.concurrent, a=c.audit
$('concurrent').innerHTML=[['송금 요청',num(c.requests)+'건'],['커밋 / 거절',num(a.commits)+' / '+num(c.requests-a.commits)],['재시도',num(c.attempts-c.requests)+'회'],['증명 재사용',num(c.reused)+'회'],['잔액 재검사',num(c.checked)+'회'],['최소 가용액',num(c.minimum_free)+'원']].map(([k,v])=>'<div><small>'+k+'</small><b class="kpi">'+v+'</b></div>').join('')
txt('audit','처음과 마지막 총액은 모두 '+num(a.current_total)+'원이었다. 재시도 포함 '+num(c.attempts)+'회 평가했고, 송금 결정과 최종 잔액은 독립 계산과 일치했다.')
show("mixed");step("increase")
</script></html>"""
(OUT / "facts.html").write_text(page.replace("__DATA__", json.dumps(data).replace("<", r"\u003c")))
