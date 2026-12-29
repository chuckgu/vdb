"""Portable, offline report for the paired objective-synthesis benchmark."""
import json
from pathlib import Path
from bench_resolution import check

out = Path(__file__).resolve().parent/"results"
data = json.loads((out/"resolution.json").read_text())
check(data)
trials = [data, *data.pop("replicas", [])]
for item in trials:
    del item["histories"]
page = r"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 충돌한 업무 규칙의 해법</title>
<style>
:root{--ink:#112f3c;--muted:#506572;--line:#d3dddf;--green:#006952;--mint:#dcf3ea;--amber:#90471a;--pale:#f0f4f6}
*{box-sizing:border-box}
body{margin:0;background:#f6f8f9;color:var(--ink);font:15px/1.6 system-ui,"Noto Sans CJK KR",sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1170px;margin:auto;padding:20px 35px 50px}
h1,h2,h3,p{margin:0}h1{font-size:clamp(26px,3.6vw,40px);line-height:1.31;letter-spacing:-.045em;margin:22px 0 8px}
h2{font-size:22px;letter-spacing:-.04em}h3{font-size:19px;letter-spacing:-.02em}p,small,.note,footer{color:var(--muted)}small,.note,footer{font-size:13px}
header,.row{display:flex;align-items:center;flex-wrap:wrap;justify-content:space-between;gap:8px}
header{border-bottom:1px solid var(--line);padding-bottom:13px}header b{font:700 16px monospace;letter-spacing:1px}
select,button{background:white;cursor:pointer;font:inherit;font-size:13px;color:inherit;border:1px solid #c5d0d4;padding:6px 9px;border-radius:7px}
button:hover,select:hover{border-color:var(--green)}
button:focus-visible,select:focus-visible{outline:3px solid #1565ca;outline-offset:2px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;background:var(--ink);color:white;padding:17px 24px;border-radius:14px;margin:20px 0 26px}
.stats small{color:#c7d9df}.stats strong{display:block;font-size:clamp(21px,2.3vw,28px);line-height:1.45;letter-spacing:-.02em}
.stats div:first-child strong{color:#a2f1ce}.stats div+div{padding-left:20px;border-left:1px solid #476270}
nav{display:grid;grid-template-columns:repeat(7,1fr);gap:7px;margin:12px 0}
nav button{display:flex;flex-direction:column;align-items:start;font-size:14px;font-weight:650;padding:9px 11px;line-height:1.35}
nav button small{font:600 12px monospace;margin:1px 0 6px}
nav button[aria-pressed=true]{color:var(--green);background:var(--mint);border-color:var(--green);box-shadow:0 0 0 1px inset}
.panel{background:white;border-radius:14px;border:1px solid var(--line);padding:19px 23px}
.split{display:grid;grid-template-columns:1.16fr 1fr;gap:22px;margin-top:14px}.split>*{min-width:0}
#why{margin-top:4px}#version{font-size:13px;color:var(--green);font-weight:bold}
.agent{border-top:1px solid var(--line);padding:9px 0}.agent:last-child{padding-bottom:0}.agent p{font-size:13px;margin-top:2px}
.agent b{font:700 14px/1.6 monospace}.status{background:var(--mint);color:var(--green);font-size:13px;font-weight:600;padding:2px 9px;border-radius:5px}
.held{background:#ffebda;color:var(--amber)}.exact{background:var(--pale);color:#354e5a}
#cost{background:#f4f7f8;border-radius:10px;padding:14px 16px}
#switch{display:flex;gap:4px;flex-wrap:wrap}#switch button{font-size:12px;padding:4px 8px}
#switch button[aria-pressed=true]{color:white;background:var(--ink);border-color:var(--ink)}
.metric{display:grid;grid-template-columns:65px minmax(0,1fr) 102px;align-items:center;gap:10px;font-size:13px;margin-top:14px}
.metric strong{text-align:right}.rail,i{height:12px;display:block;border-radius:3px}.rail{background:#e0e7eb}i{background:#8296a2}#newBar{background:#098168}
#costNote{margin:10px 0 13px}#proof{border-top:1px solid var(--line);padding-top:11px}#proof b{color:var(--ink)}
.results{margin-top:26px}table{border-collapse:collapse;width:100%;font-size:14px;text-align:right}th,td{padding:9px 5px;border-bottom:1px solid var(--line)}
th{font-size:13px;color:var(--muted)}td:first-child,th:first-child{text-align:left}td:last-child{font-weight:bold;color:var(--green)}td.up{color:var(--amber)}
.results .note{margin-top:12px}.results .panel{margin-top:10px}footer{padding-top:14px;border-top:1px solid var(--line);margin-top:21px}
@media(max-width:960px){nav{grid-template-columns:repeat(4,1fr)}.stats div+div{padding-left:10px}.split{grid-template-columns:1fr;gap:15px}}
@media(max-width:730px){main{padding:15px 12px 30px}.stats{grid-template-columns:repeat(2,1fr);gap:14px 6px;padding:14px}
.stats div:nth-child(3){padding-left:0;border:0}.stats strong{font-size:20px}nav{grid-template-columns:repeat(3,1fr);gap:5px}nav button{font-size:12px;padding:7px}
.panel{padding:15px}.results .panel{padding:10px}h2,h3{font-size:18px}.metric{grid-template-columns:57px 1fr 92px;font-size:12px;gap:6px}
th,td{font-size:12px;padding:8px 3px}td:first-child{max-width:95px}small,.note,footer{font-size:12px}#cost{padding:11px}}
@media(max-width:370px){.stats small{font-size:11px}.stats strong{font-size:18px}th,td{font-size:11px}nav{grid-template-columns:repeat(2,1fr)}}
</style>
<main>
<header><b>VDB / VERIFY</b><small id="setup"></small><label><small>측정 선택 </small><select id="trial"></select></label></header>
<h1>기존에 보류한 12건 중 10건을 조정해 반영했습니다</h1>
<p>에이전트가 허용한 범위에서 선호값을 바꾸고, 새 규칙이 필수 목적과 기존 불변조건을 모두 보장하는지 검증했습니다.</p>
<div class="stats">
<div><small>자동 병합률 변화</small><strong id="gain"></strong><small id="rates"></small></div>
<div><small>재검증 시간 절감</small><strong id="faster"></strong><small id="times"></small></div>
<div><small>계좌 총액 유지</small><strong id="balance"></strong><small id="minimum"></small></div>
<div><small>방식별 송금 커밋</small><strong id="commits"></strong><small id="rejected"></small></div>
</div>
<section>
<div class="row"><h2>회차별 조정 근거</h2><small>여유액은 준비금 합계에서 채무 합계를 뺀 금액입니다.</small></div>
<nav id="steps" aria-label="변경 회차"></nav>
<article class="panel" aria-live="polite">
<div class="row"><h3 id="title"></h3><span id="version"></span></div>
<p id="why"></p>
<div class="split">
<div id="agents"></div>
<div id="cost">
<div class="row"><b>비용 비교</b><div id="switch"><button>재검증</button><button>전체 변경</button><button>행 방문</button></div></div>
<div class="metric">기존 병합<span class="rail"><i id="oldBar"></i></span><strong id="oldValue"></strong></div>
<div class="metric">목적 반영<span class="rail"><i id="newBar"></i></span><strong id="newValue"></strong></div>
<p id="costNote" class="note"></p><div id="proof" class="note"></div>
</div>
</div></article>
</section>
<section class="results"><div class="row"><h2>7회 합계</h2><small id="accepted"></small></div>
<div class="panel"><table><thead><tr><th>지표</th><th>기존 병합</th><th>목적 반영</th><th>차이</th></tr></thead><tbody id="totals"></tbody></table>
<p class="note" id="tradeoff"></p>
<p class="note" id="repeat"></p></div></section>
<footer>
두 DB에 같은 송금과 선호값을 입력했습니다. 새 방식에는 허용 범위와 필수 목적을 추가했습니다. 병합률의 분모는 변경 제안 21건이며, 10건은 선호값이 달라졌습니다. 범위가 겹치지 않은 2건은 보류했습니다.<br>
재검증 시간에는 실패한 시도, 현재 데이터에 따른 재탐색과 극값 확인을 포함했습니다. 전체 변경 시간에는 정적 컴파일과 정책 게시도 들어갑니다. 송금 동기화와 사후 감사는 두 지표에서 제외했습니다. 정책을 바꿀 때는 진행 중인 송금이 끝날 때까지 기다립니다.<br>
행 방문은 기존 행 검증과 극값 확인의 합입니다. 두 방식 모두 변경 검증 중 전체 SUM 재계산이 없었습니다. 매 회차 별도 감사로 전체 합계를 확인하고 마지막에 거래 기록을 재생했습니다. 의도적으로 충돌을 구성한 실험이며 운영 환경의 평균을 나타내지 않습니다.
</footer>
</main>
<script>
const trials=__DATA__;
const el=id=>document.getElementById(id), fmt=n=>n.toLocaleString('ko-KR'), pct=n=>n.toFixed(2)+'%', sec=n=>(n/1e9).toFixed(3)+'초', ms=n=>(n/1e6).toFixed(2)+' ms';
const cases=[
 ['공통 기준','240원과 280원의 중간인 260원을 채택했습니다','두 허용 범위가 겹칩니다. 가장 크게 양보하는 쪽의 조정액을 20원으로 줄이고 두 필수 하한을 모두 증명했습니다.'],
 ['실제 준비금','선호한 500원을 현재 허용 가능한 300원으로 조정했습니다','기존 병합기는 계좌를 검사한 뒤 여유액 부족을 발견해 다시 검사했습니다. 목적을 반영한 병합기는 저장된 합계로 먼저 해결했습니다.'],
 ['반례 발견','중간값 340원이 허용하는 반례를 찾아 360원으로 높였습니다','현재 여유액이 충분해도 340원 규칙은 여유액 359원을 허용합니다. 안전 담당자가 요구한 하한 360원을 앞으로도 보장하도록 조정했습니다.'],
 ['합의 불가','두 제안을 보류하고 독립적인 관찰 규칙만 적용했습니다','한쪽은 최대 410원, 다른 쪽은 최소 550원을 요구합니다. 어느 쪽도 임의로 완화하지 않고 컴파일 단계에서 두 제안을 분리했습니다.'],
 ['행별 상한','준비금 행의 최댓값에 맞춰 상한을 다시 계산했습니다','첫 후보가 기존 행과 충돌했습니다. 준비금 테이블 전체에서 최댓값을 구하고 새 상한으로 다시 검사했습니다. 이 경로에는 추가 비용이 듭니다.'],
 ['중복 검사','여유액 하한을 600원에서 400원으로 낮췄습니다','필수 하한 380원을 지키며 현재 여유액을 반영했습니다. 함께 제출된 계좌별 동결액 검사와 준비금 검사를 한 번씩만 수행했습니다.'],
 ['상·하한 충돌','서로 다른 두 규칙을 함께 풀어 상한과 하한을 400원으로 맞췄습니다','두 목적을 모두 보장하지만 여유액은 정확히 400원이어야 합니다. 이후 여유액 자체를 바꾸는 거래는 거절됩니다.']
];
let D=trials[0], index=0, mode=0;
function text(id,s){el(id).textContent=s}
function buttons(root,selected){[...el(root).children].forEach((b,i)=>b.setAttribute('aria-pressed',i===selected))}
function savings(a,b){return (1-b/a)*100}
function cost(){
 const r=D.rounds[index], runs=[r.merge,r.resolve], vals=runs.map(x=>[x.validation_ns+(x.live_solver_ns||0),x.elapsed_ns,x.work.validated_rows+(x.objective_rows||0)][mode]);
 buttons('switch',mode);
 ['old','new'].forEach((k,i)=>{
   el(k+'Bar').style.width=100*vals[i]/Math.max(1,...vals)+'%';
   text(k+'Value',mode===2?fmt(vals[i])+'행':ms(vals[i]))
 });
 const diff=vals[1]-vals[0], gap=mode===2?fmt(Math.abs(diff))+'행':ms(Math.abs(diff));
 text('costNote',diff===0?'두 방식의 비용이 같습니다.':'목적 반영 방식에서 '+gap+(diff>0?' 증가했습니다.':' 감소했습니다.'));
}
function show(){
 const r=D.rounds[index], a=r.merge,b=r.resolve, p=b.resolution;
 buttons('steps',index);text('title',cases[index][1]);text('why',cases[index][2]);text('version','v'+(b.version-1)+' → v'+b.version+' · 여유액 '+fmt(r.margin)+'원');
 el('agents').replaceChildren();
 for(const s of r.proposals){
  const node=document.createElement('div'), head=document.createElement('div'), who=document.createElement('b'), status=document.createElement('span'), detail=document.createElement('p');
  node.className='agent';head.className='row';who.textContent=s.agent+' / '+s.label;
  const g=s.objective, rule=s.rule.assert||s.rule.observe, item=p.settings[s.label], present=b.selected.includes(s.agent);
  const asText=t=>t.replaceAll('sum(Reserve.amount) - sum(Claim.amount)','여유액').replace('amount','준비금 행 금액').replace('held','동결액').replace('>=','≥').replace('<=','≤');
  status.className='status'+(!present?' held':g?'':' exact');
  status.textContent=!present?'보류':g?fmt(+rule.split(' ').at(-1))+' → '+fmt(item.chosen)+'원':'원안 적용';
  detail.textContent=g?'허용 '+fmt(g.min)+'~'+fmt(g.max)+'원 · 필수 '+g.must.map(asText).join(', ')+'원':(s.rule.observe?'관찰 조건  ':'필수 조건  ')+asText(rule)+'원';
  head.append(who,status);node.append(head,detail);el('agents').append(node);
 }
 const x=p.refinements||[];
 el('proof').innerHTML='<b>제안 반영 '+a.selected.length+'건 → '+b.selected.length+'건</b><br>기존 보장 '+p.preserved+'개 유지 · 추가 목적 '+p.proved_goals+'개 증명<br>실데이터 검증 '+a.attempts.length+'회 → '+b.attempts.length+'회 · 합계 재계산 '+b.work.sum_rows+'행'+
 (x.length?'<br>제외한 후보 '+Object.values(x[0].rejected).join(', ')+'원 · 반례 '+(x[0].witness['sum.Reserve.amount']-x[0].witness['sum.Claim.amount'])+'원':'')+
 (b.objective_rows?'<br>최댓값 확인에 '+fmt(b.objective_rows)+'행 추가 방문':'');
 cost()
}
function totals(){
 const a=D.summary.merge,b=D.summary.resolve,n=b.selected+b.withheld,u=D.audits.resolve.replay,c=D.config;
 text('setup','계좌 '+fmt(c.accounts)+'개  ·  송금 에이전트 '+c.agents+'개  ·  파티션 '+c.partitions+'개');
 text('gain','+'+((b.selected-a.selected)*100/n).toFixed(2)+'%p');text('rates',pct(a.selected*100/n)+' → '+pct(b.selected*100/n));
 text('faster',pct(savings(a.recheck_ns,b.recheck_ns)));text('times',sec(a.recheck_ns)+' → '+sec(b.recheck_ns));
 text('balance',u.current_total===1e9?'10억 원':fmt(u.current_total)+'원');text('minimum','기록상 최저 잔액 '+fmt(u.minimum_balance_ever)+'원');
 text('commits',fmt(b.commits)+'건');text('rejected',fmt(b.rejected)+'건 거절 · 거래 재생 일치');text('accepted','제안 '+n+'건 중 '+a.selected+'건 → '+b.selected+'건 반영');
 el('totals').replaceChildren();
 for(const [name,k,render] of [['기존 행 검사','validated_rows',fmt],['극값 확인','objective_rows',fmt],['전체 행 방문','row_visits',fmt],['데이터 검증','validation_ns',sec],['현재 상태 재탐색','live_solver_ns',sec],['재검증 합계','recheck_ns',sec],['전체 변경 시간','elapsed_ns',sec]]){
   const row=el('totals').insertRow(),d=b[k]-a[k];
   const diff=a[k]?(d>0?'+':'−')+pct(Math.abs(savings(a[k],b[k]))):'+'+render(d);
   for(const t of [name,render(a[k]),render(b[k]),diff])row.insertCell().textContent=t;
   if(d>0)row.lastChild.className='up';
 }
 const slower=D.rounds.filter(r=>r.resolve.elapsed_ns>r.merge.elapsed_ns).length;
 text('tradeoff','7회 중 '+slower+'회는 목적 탐색 때문에 전체 변경 시간이 길어졌습니다. 2회차와 6회차에서 대규모 중복 검사를 피한 효과가 합계에 크게 작용했습니다.');
 const gains=trials.map(t=>savings(t.summary.merge.recheck_ns,t.summary.resolve.recheck_ns));
 text('repeat',trials.length+'회 반복한 재검증 시간 절감률 범위는 '+pct(Math.min(...gains))+'~'+pct(Math.max(...gains))+'입니다. 처음에는 절감률이 중앙값인 실행을 표시합니다.');
 show();
}
cases.forEach(([name],i)=>{const b=document.createElement('button');b.innerHTML='<small>0'+(i+1)+'</small>'+name;b.onclick=()=>{index=i;show()};el('steps').append(b)});
[...el('switch').children].forEach((b,i)=>b.onclick=()=>{mode=i;cost()});
[...trials].sort((a,b)=>a.config.trial-b.config.trial).forEach(t=>el('trial').add(new Option(t.config.trial+'차 실행'+(t===trials[0]?' · 중앙값':''),t.config.trial)));
el('trial').value=D.config.trial;
el('trial').onchange=e=>{D=trials.find(t=>t.config.trial===+e.target.value);totals()};
totals();
</script></html>"""
(out/"resolution.html").write_text(page.replace("__DATA__",json.dumps(
    trials, ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")))
