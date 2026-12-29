"""Offline report of matched costs and the no-rescan run."""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "results"
data = json.loads((OUT / "totals.json").read_text())
page = r"""<!doctype html>
<html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 전체 합계를 다시 구하지 않고 총액 검증하기</title>
<style>
:root{--ink:#122f33;--muted:#476167;--line:#d5dfd8;--sea:#006c61;--lime:#97efd2;--bg:#f4f6f1}
*{box-sizing:border-box}body{margin:0;background:var(--bg);font:16px/1.6 system-ui,"Malgun Gothic",sans-serif;
color:var(--ink);word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1060px;margin:auto;padding:32px 24px}h1,h2,h3,p{margin:0;letter-spacing:-.022em}
h1{font-size:clamp(29px,4vw,44px);letter-spacing:-.052em;margin:26px 0 8px;line-height:1.26}
h2{font-size:23px;line-height:1.36}p,small{color:var(--muted)}small{display:block;font-size:13px}
.row,header,footer{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
header,footer{color:var(--muted);font-size:13px;padding:10px 0;border-bottom:1px solid var(--line)}
header b{color:var(--sea);letter-spacing:.05em;font-size:18px}.lead{font-size:17px;max-width:850px}
.hero{margin:26px 0 18px;background:#103739;color:white;border-radius:18px;padding:24px 28px}
.hero p,.hero small{color:#d3e7e5}.hero h2{color:var(--lime);font-size:clamp(27px,4vw,41px)}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0 0;padding-top:15px;border-top:1px solid #486765}
.metrics b{font-size:24px}.hero .tag{color:var(--lime);font-weight:650}.panel{background:white;border:1px solid var(--line);border-radius:16px;padding:24px 26px;margin:16px 0}
label,button,select{font:inherit;font-size:14px}button,select{border-radius:8px;cursor:pointer;padding:8px 12px;color:var(--ink);
background:white;border:1px solid #c7d7d4;font-weight:600}button[aria-pressed=true]{background:var(--sea);color:white;border-color:var(--sea)}
:focus-visible{outline:3px solid #d08339;outline-offset:2px}
.buttons{display:flex;gap:6px;flex-wrap:wrap}.mainstat{display:grid;grid-template-columns:1fr 2.3fr;gap:20px;align-items:center;margin:20px 0}
.mainstat b{font-size:clamp(40px,5vw,58px);line-height:1.13;letter-spacing:-.045em;color:var(--sea)}
.bar{height:13px;border-radius:3px;background:#e7efec;margin:5px 0 12px;overflow:hidden}
.bar i{display:block;background:#088674;height:100%}.bar.gray i{background:#82969b}
.copy{border-top:1px solid var(--line);padding-top:14px}.panel small{margin-top:8px}
.twocol{display:grid;grid-template-columns:1fr 1fr;gap:16px}.twocol .panel{margin:0}
.twocol h2{font-size:21px}.twocol p{margin:9px 0}
.formula{background:#e8f4ef;color:#045449;font-weight:650;padding:12px 14px;margin:14px 0;border-radius:10px}
table{border-collapse:collapse;width:100%;font-size:14px;white-space:nowrap;margin:12px 0}
td,th{border-bottom:1px solid var(--line);padding:8px 4px;text-align:right}th{color:var(--muted);font-weight:500}
td:first-child,th:first-child{text-align:left}.scroll{overflow-x:auto}.explore{background:#eff5f2;padding:14px;border-radius:10px;margin-top:16px}
#rounds{display:grid;grid-template-columns:repeat(16,minmax(0,1fr));gap:5px;margin-top:16px}
#rounds button{padding:6px 0;font-size:13px}#rounds i{display:block;margin:5px 12%;height:6px;background:#83ccb4;border-radius:2px}
#rounds button[aria-pressed=true] i{background:var(--lime)}.explore .metrics{border-color:var(--line);margin-top:8px}.explore b{font-size:20px}
details{padding-top:14px}summary{cursor:pointer;color:var(--sea);font-weight:600}
footer{border:0}a{color:var(--sea)}.ordinal{font-size:13px;color:var(--sea);letter-spacing:.08em;margin-right:9px}
@media(max-width:790px){.twocol{display:block}.twocol .panel{margin:16px 0}.metrics{grid-template-columns:1fr 1fr}#rounds{grid-template-columns:repeat(8,1fr)}}
@media(max-width:560px){main{padding:12px}body,.lead{font-size:15px}.mainstat{display:block}.mainstat>div:first-child{margin-bottom:14px}
.panel,.hero{padding:17px}.metrics b{font-size:20px}.explore b{font-size:17px}
button,select{padding:7px 9px;font-size:13px}h2{font-size:20px}.buttons{gap:4px}table{font-size:13px}td,th{padding:7px 2px}}
</style>
<main>
<header><b>VDB / TOTALS</b><span>여러 테이블의 합계 검증</span></header>
<h1>송금할 때마다 잔액을 다시 더해야 할까?</h1>
<p class="lead" id="lead"></p>
<section class="hero">
<div class="row"><div><small>최초 총액과 최종 총액</small><h2 id="amount"></h2></div><div class="tag" id="match"></div></div>
<div id="top" class="metrics"></div>
</section>
<section class="panel">
<div class="row"><h2><span class="ordinal">01</span>재검증 비용 비교</h2>
<div class="buttons" role="group" aria-label="측정 범위">
<button data-scope="verify">증명 갱신과 확인</button><button data-scope="with_sync">데이터 동기화 포함</button></div></div>
<div class="mainstat" aria-live="polite"><div><small id="caption"></small><b id="saving"></b></div>
<div><div class="row"><span>두 테이블 전체 합산</span><strong id="before"></strong></div><div class="bar gray"><i></i></div>
<div class="row"><span>증명 재사용</span><strong id="after"></strong></div><div class="bar"><i id="ratio"></i></div></div></div>
<p class="copy" id="scope"></p><small id="setup"></small>
</section>
<div class="twocol">
<section class="panel"><h2><span class="ordinal">02</span>보존 증명의 근거</h2>
<p>첫 합계가 일치하는지 확인한 뒤, 컴파일러가 모든 승인된 송금에서 두 계좌의 잔액 변화량이 상쇄됨을 증명한다.</p>
<div class="formula">출금(−a) &nbsp; + &nbsp; 입금(+a) &nbsp; = &nbsp; 0원</div>
<p id="noScan"></p>
<small>한 계좌의 잔액이 충분한지는 송금 시 계속 확인한다. 준비금 장부가 바뀌면 해당 행의 차액만 반영하고, 등식이 깨지면 이를 요구하는 송금은 중단된다.</small></section>
<section class="panel"><h2><span class="ordinal">03</span>어떤 작업이 남았나</h2>
<div class="scroll"><table><thead><tr><th>작업</th><th>중앙값</th></tr></thead><tbody id="times"></tbody></table></div>
<small>일반 SUM 쿼리와 두 장부의 등식 검증은 별개 실험이다. 각 작업을 같은 스냅샷에서 한 번씩 실행했다.</small></section>
</div>
<section class="panel">
<div class="row"><h2><span class="ordinal">04</span>구간별 실행 기록</h2>
<select id="phase" aria-label="실험 구간"><option value="paired">동일 스냅샷 비교</option><option value="reuse">전체 스캔 차단</option></select></div>
<small>회차를 선택하면 해당 시점에 읽은 계좌와 검사 시간을 볼 수 있다. 작은 막대는 동기화한 키 수의 상대적인 크기다.</small>
<div id="rounds" role="group" aria-label="회차 선택"></div>
<div class="explore" aria-live="polite"><div class="row"><strong id="wave"></strong><span id="revision"></span></div>
<div id="detail" class="metrics"></div></div>
<small id="dist"></small>
<details><summary>선택한 구간의 전체 기록</summary><div class="scroll">
<table><thead><tr><th>회차</th><th>커밋</th><th>거절</th><th>동기화한 키</th><th>전체 합산</th><th>증명 갱신과 확인</th></tr></thead><tbody id="history"></tbody></table>
</div></details>
</section>
<section class="panel"><h2><span class="ordinal">05</span>마지막에 독립적으로 검산한 결과</h2>
<p id="audit" style="margin-top:12px"></p><small id="limits"></small></section>
<footer><span id="version"></span><span><a href="../TOTALS.md">설계와 재현</a> &nbsp; <a href="totals.json">실측 데이터</a></span></footer>
</main>
<script>
const d=__DATA__,c=d.config,s=d.summary,b=d.base,el=k=>document.getElementById(k),
put=(k,v)=>el(k).textContent=v,n=x=>x.toLocaleString('ko-KR'),ms=t=>(t/1e6).toLocaleString('ko-KR',{minimumFractionDigits:3,maximumFractionDigits:3})+' ms',
row=a=>'<tr>'+a.map(v=>'<td>'+v+'</td>').join('')+'</tr>',
metrics=a=>a.map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join(''),
sum=(a,k)=>a.reduce((total,r)=>total+r[k],0)
put('lead',n(c.accounts)+'개 계좌의 잔액 합계와 준비금 장부 '+n(c.reserves)+'행의 합계가 같은지 확인했다. 에이전트 '+c.agents+'개가 동시에 송금하는 동안 그 등식을 저장하고 다시 사용했다.')
put('amount',n(c.initial)+'원')
put('match','두 장부의 차액 '+n(d.last.values.backing-d.last.values.deposits)+'원')
el('top').innerHTML=metrics([['요청',n(s.requests)+'건'],['커밋',n(s.commits)+'건'],['거절',n(s.rejected)+'건'],['최소 잔액',n(d.audit.minimum_balance_ever)+'원']])
function scope(key){
 document.querySelectorAll('[data-scope]').forEach(x=>x.setAttribute('aria-pressed',x.dataset.scope===key))
 const t=s[key]
 put('caption',c.waves+'회 누적 시간 감소율')
 put('saving',(100*t.reduction).toFixed(2)+'%')
 put('before',ms(t.full_ns));put('after',ms(t.reuse_ns));el('ratio').style.width=(100*t.reuse_ns/t.full_ns)+'%'
 put('scope',key==='verify'?'같은 스냅샷에서 두 테이블을 다시 합산하는 시간과, 송금 후 증명을 갱신하고 확인하는 시간을 비교했다. 총 '+n(c.waves*(c.accounts+c.reserves))+'행을 다시 읽고 합산하는 작업을 생략했다.':'영수증 정렬과 변경 계좌 동기화까지 양쪽에 반영했다. 동기화에 포함된 증명 갱신 시간은 전체 합산 쪽에서 뺐다. 송금 실행 자체에 걸린 시간은 제외했다.')
}
document.querySelectorAll('[data-scope]').forEach(x=>x.onclick=()=>scope(x.dataset.scope))
put('setup','최초 '+n(b.initial_reads)+'행 합산 '+ms(b.build_ns)+'와 규칙 컴파일 '+ms(b.compile_ns)+'는 한 번 드는 준비 비용으로 분리했다.')
put('noScan','첫 '+c.waves+'회차에서 전체 합산 경로를 차단했다. 송금 '+n(sum(d.reuse,'commits'))+'건을 커밋했고 총액 검증과 SUM 쿼리에서 전체 스캔이 발생하지 않았다.')
el('times').innerHTML=[['두 장부 재합산',s.median_checked_ns],['증명 갱신',s.median_proof_ns],['저장된 증명 확인',s.median_verified_ns],['변경 계좌 동기화 등',s.median_sync_ns],['기존 잔액 SUM 쿼리',s.median_checked_query_ns],['증명을 쓴 SUM 쿼리',s.median_verified_query_ns]].map(([k,t])=>row([k,ms(t)])).join('')
function choose(i){
 let r=d[el('phase').value][i]
 document.querySelectorAll('#rounds button').forEach((x,j)=>x.setAttribute('aria-pressed',i===j))
 put('wave',r.wave+'회차 · '+(r.wave%2?'전체 계좌 접근':'일부 계좌 집중'))
 put('revision','데이터 버전 '+n(r.revision))
 el('detail').innerHTML=metrics([['커밋',n(r.commits)+'건'],['거절',n(r.rejected)+'건'],['동기화한 키',n(r.read_keys)+'개'],['최대 동시 커밋 그룹',r.peak+'개'],['증명 갱신과 확인',ms(r.verified_ns+r.proof_ns)],['두 장부 재합산',r.checked_ns?ms(r.checked_ns):'차단'],['동기화 포함 확인',ms(r.sync_ns+r.verified_ns)],['SUM 쿼리 입력',n(r.verified_query_rows)+'행']])
}
function phase(){
 let list=d[el('phase').value], max=Math.max(...list.map(r=>r.read_keys))
 el('rounds').replaceChildren()
 list.forEach((r,i)=>{let x=document.createElement('button');x.innerHTML=r.wave+'<i style="width:'+76*r.read_keys/max+'%"></i>';x.setAttribute('aria-label',r.wave+'회차');x.onclick=()=>choose(i);el('rounds').appendChild(x)})
 el('history').innerHTML=list.map(r=>row([r.wave,n(r.commits),n(r.rejected),n(r.read_keys),r.checked_ns?ms(r.checked_ns):'차단',ms(r.verified_ns+r.proof_ns)])).join('')
 choose(0)
}
put('dist','한 회차에 '+n(c.agents*c.per_agent)+'건씩 요청했다. 전체 계좌와 첫 '+n(Math.min(c.accounts,4096))+'개 계좌에 집중하는 패턴을 번갈아 실행했다.')
put('audit','네이티브 저장소의 '+n(d.native_audit.rows)+'개 잔액을 모두 읽어 조회용 데이터와 대조했다. 커밋 영수증 '+n(d.audit.commits)+'건을 최초 잔액부터 다시 적용한 결과도 '+n(d.audit.current_total)+'원으로 일치했다.')
put('limits','이 최종 검산은 위 시간에서 제외했다. C++ 커밋과 Python 조회를 사용하는 인메모리 실험이다. 디스크에서 다시 열 때는 저장된 증명을 전체 데이터와 대조한다.')
put('version','VDB · Python '+d.python+' · Z3 '+d.z3+' · '+c.partitions+'개 파티션')
el('phase').onchange=phase;phase();scope('verify')
</script></html>"""
(OUT / "totals.html").write_text(page.replace("__DATA__", json.dumps(data).replace("<", r"\u003c")))
