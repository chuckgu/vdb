"""Build an offline Korean report from the checked paired ledger trace."""
from pathlib import Path
import json
from bench_freedom import check, MODES, HARD

out=Path(__file__).resolve().parent/"results"
data=json.loads((out/"freedom.json").read_text())
data["initial"]=check(data)["initial_only"]
for i,row in enumerate(data["rounds"]):
    row["goals"]=HARD[i]
    for mode in MODES:
        run=row[mode]
        bits=run["reserve"]["accepted"]
        run["range"]=[bits.index("1"),bits.rindex("1")]
        inv=data["histories"][mode][i+1]["ontology"]["invariants"]
        run["floor"]=int(inv["available"]["assert"].split()[-1])
        row[mode]={k:run[k] for k in ("range","floor","outcomes","selected","withheld","elapsed_ns")}
del data["histories"]
page=r"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 업무 규칙과 거래 가능성</title>
<style>
*{box-sizing:border-box}
:root{--ink:#102f3b;--dim:#4d6570;--green:#006652;--line:#d3dfe1;--mint:#dcf5ed;--brown:#954322;--old:#69879b;--bg:#f5f8f9}
body{margin:0;background:var(--bg);font:15px/1.64 system-ui,"Noto Sans CJK KR",sans-serif;color:var(--ink);font-variant-numeric:tabular-nums;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:1140px;margin:auto;padding:24px 30px 46px}
header,.row{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px}
header{border-bottom:1px solid #c6d4d7;padding-bottom:12px}
header b{font:700 16px monospace;letter-spacing:1.1px}h1,h2,h3,p{margin:0}
h1{font-size:clamp(27px,3.3vw,39px);line-height:1.35;letter-spacing:-.05em;margin:23px 0 6px}
h2{font-size:22px;letter-spacing:-.04em}h3{font-size:18px;letter-spacing:-.025em}
p,small,footer,.note{color:var(--dim)}small,.note,footer{font-size:13px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:24px;border-radius:14px;background:#123440;color:white;margin:20px 0 26px;padding:17px 24px}
.tiles small{color:#cde0e5}.tiles b{font-size:clamp(22px,2.5vw,30px);line-height:1.5;display:block;letter-spacing:-.02em}
.tiles div:nth-child(-n+2) b{color:#9af3cd}.tiles div+div{border-left:1px solid #49656d;padding-left:19px}
.panel{padding:20px 22px;border:1px solid var(--line);border-radius:14px;background:white}
nav{display:grid;grid-template-columns:repeat(8,1fr);gap:7px;margin:11px 0}
button{font:inherit;font-size:14px;line-height:1.4;font-weight:650;padding:10px 9px;cursor:pointer;color:var(--ink);border-radius:8px;background:white;border:1px solid #c6d4d7;text-align:left}
button small{display:block;font:600 12px monospace;color:var(--dim);margin-bottom:5px}
button[aria-pressed=true]{color:var(--green);background:var(--mint);box-shadow:0 0 0 1px inset}
button:hover,button[aria-pressed=true]{border-color:var(--green)}:focus-visible{outline:3px solid #2069ca;outline-offset:2px}
#version{font-size:13px;color:var(--green);font-weight:bold}
#explanation{margin:5px 0 18px}
.tools{display:grid;grid-template-columns:1fr 1fr;gap:19px}
.tool{padding:17px 19px;border-radius:10px;background:#f1f5f6}
output{color:var(--green);font-weight:700;font-size:21px}
input{width:100%;accent-color:var(--green);margin:12px 0 0;cursor:ew-resize}
.ends{display:flex;justify-content:space-between;font-size:12px;color:var(--dim)}
.track{display:grid;grid-template-columns:68px 1fr 60px;align-items:center;gap:8px;margin-top:15px;font-size:13px}
.range{height:14px;background:#dde6e9;position:relative;border-radius:4px}
.bar{position:absolute;top:0;bottom:0;background:var(--old);border-radius:4px;min-width:2px}
.marker{position:absolute;height:24px;width:2px;top:-5px;background:var(--ink)}
.track.new .bar{background:#0a8c71}.status{text-align:center;font-size:12px;font-weight:700;border-radius:5px;padding:3px}
.yes{color:#005a46;background:#c9f0df}.no{color:#8a3819;background:#ffe3d5}
.detail{margin-top:14px;padding-top:11px;border-top:1px solid #cedbdd;font-size:13px}
.metric{margin-top:13px}.metric b{color:var(--ink)}
section{margin-top:24px}.summary{margin-top:12px}
table{width:100%;text-align:right;border-collapse:collapse;font-size:14px}
th,td{border-bottom:1px solid var(--line);padding:9px 7px}th{font-size:13px;color:var(--dim)}
td:first-child,th:first-child{text-align:left}td:last-child{font-weight:700;color:var(--green)}td.up{color:var(--brown)}
footer{border-top:1px solid var(--line);margin-top:24px;padding-top:14px}footer p+p{margin-top:7px}
@media(max-width:965px){nav{grid-template-columns:repeat(4,1fr)}.tiles{gap:12px}.tiles div+div{padding-left:12px}}
@media(max-width:780px){main{padding:16px 13px 32px}.tools{grid-template-columns:1fr;gap:12px}.tiles{grid-template-columns:1fr 1fr;padding:14px;gap:12px 5px}.tiles div:nth-child(3){border:0;padding:0}.tiles b{font-size:21px}button{font-size:12px;padding:7px 5px}nav{gap:4px}
.panel{padding:14px}.tool{padding:12px}small,.note,.detail,footer{font-size:12px}h2,h3{font-size:18px}
.summary{padding:8px}td,th{font-size:12px;padding:8px 3px}td:first-child{max-width:100px}}
@media(max-width:390px){.tiles small{font-size:11px}.tiles b{font-size:19px}td,th{font-size:11px}.track{grid-template-columns:60px 1fr 44px;font-size:12px}button{font-size:11px}}
</style>
<main>
<header><b>VDB / VERIFY</b><small id="setup"></small></header>
<h1>같은 제안을 반영하면서 정상 거래를 얼마나 더 허용했을까?</h1>
<p id="intro"></p>
<div class="tiles">
<div><small>정상 송금 거절</small><b id="payCount"></b><small id="payTotal"></small></div>
<div><small>정상 준비금 변경 거절</small><b id="editCount"></b><small id="editTotal"></small></div>
<div><small>자동 병합률 유지</small><b id="mergeRate"></b><small id="selected"></small></div>
<div><small>보존된 계좌 총액</small><b id="total"></b><small>두 장부와 거래 기록 일치</small></div>
</div>
<div class="row"><h2>거래 금액별 승인 범위</h2><small>회차를 고르고 금액을 움직여 보세요.</small></div>
<nav id="steps" aria-label="규칙 변경 회차"></nav>
<article class="panel">
<div class="row"><h3 id="heading"></h3><span id="version"></span></div>
<p id="explanation"></p>
<div class="tools" id="tools"></div>
<p class="note metric" id="roundMetrics"></p>
</article>
<section>
<div class="row"><h2>8회 합계</h2><small>정상 거래는 기존 불변조건과 누적 필수 목적을 충족한 요청입니다.</small></div>
<div class="panel summary">
<table><thead><tr><th>검사 항목</th><th>선호값 우선</th><th>거래 가능성 보존</th><th>변화</th></tr></thead><tbody id="totals"></tbody></table>
<p class="note metric" id="overhead"></p><p class="note metric" id="initial"></p></div>
</section>
<footer>
<p>송금 예시는 잔액 1,000원, 동결액 0원인 계좌에 게시된 조건을 대입한 계산입니다. 준비금 구간은 매 회차 여유액 0~700원을 1원 단위로 실제 요청한 결과입니다. 여유액은 준비금 합계에서 채무 합계를 뺀 금액입니다.</p>
<p>송금 에이전트 8개가 매번 전환 직전까지 병렬로 송금했습니다. 진행 중인 요청을 동기화하고 정책을 게시한 뒤 평가용 요청을 실행했습니다. 각 평가용 송금은 새 계좌 쌍에서 시작하며 준비금 변경은 매 요청 후 기준 금액으로 복원했습니다. 규칙 변경 시간에서는 동기화와 사후 감사를 제외했습니다.</p>
<p>같은 상태에서 기존 규칙이 허용한 거래를 유지하는지 기호식으로 검증했습니다. 추가로 성공한 거래가 다음 거래의 잔액까지 바꾸는 연속 업무에서는 결과가 달라질 수 있습니다.</p>
</footer>
</main>
<script>
const D=__DATA__, el=id=>document.getElementById(id), text=(id,s)=>el(id).textContent=s, f=n=>n.toLocaleString("ko-KR"), pct=(x,n)=>(100*x/n).toFixed(2)+'%', sec=n=>(n/1e9).toFixed(3)+'초';
const A=D.summary.preference,B=D.summary.preserve;
const pages=[
 ['송금 하한','송금 후 남겨야 할 가용액을 240원에서 120원으로 낮췄습니다.','동결액을 뺀 잔액이 최소 120원이어야 한다는 두 작성자의 필수 조건을 모두 지킵니다.'],
 ['여유액 하한','준비금 여유액 하한을 260원에서 240원으로 낮췄습니다.','두 에이전트의 허용 범위가 겹치는 지점에서 가장 낮은 하한을 선택했습니다.'],
 ['현재 합계','여유액이 300원이어도 270원까지 내릴 수 있습니다.','현재 여유액과 같은 숫자를 하한으로 고정하면 다음 감액을 막게 됩니다. 필수 하한은 270원입니다.'],
 ['필수 조건','두 방식 모두 여유액 하한을 360원으로 정했습니다.','359원을 허용하면 안전 담당자의 필수 목적을 위반합니다. 이 경계는 더 내릴 수 없습니다.'],
 ['합의 불가','공통 해가 없는 두 제안을 모두 보류했습니다.','한쪽은 최대 410원, 다른 쪽은 최소 550원까지 조정을 허용했습니다. 독립적인 관찰 조건만 반영했습니다.'],
 ['행별 상한','준비금 한 행의 상한을 넓혀 여유액 480원까지 허용했습니다.','기존 방식은 현재 행 최댓값에 상한을 맞췄습니다. 다른 행을 고정하면 새 상한에서 준비금을 80원 더 늘릴 수 있습니다.'],
 ['감액 가능','여유액 400원에서 20원까지 감액할 수 있습니다.','선호값 우선 방식은 하한을 현재 여유액과 동일하게 설정합니다. 필수 하한 380원을 지키면서 감액 가능성을 남겼습니다.'],
 ['상·하한','400원에 고정됐던 여유액이 380~480원으로 넓어졌습니다.','새 집계 상한은 500원입니다. 이전에 게시한 준비금 한 행의 상한까지 적용하면 실제로 도달 가능한 최댓값은 480원입니다.']
];
let index=7;
const settings=[['pay','송금액',1,1000,820],['reserve','변경 후 여유액',0,700,420]];
function render(key){
 const r=D.rounds[index],x=+el(key).value, isPay=key==='pay';
 text(key+'Value',f(x)+'원');
 const endpoints=[];
 for (const mode of ['preference','preserve']){
  const v=r[mode], min=isPay?1:0,max=isPay?1000:700, span=max-min, bounds=isPay?[1,1000-v.floor]:v.range;
  const [lo,hi]=bounds,ok=lo<=x&&x<=hi, id=key+mode;
  el(id+'Bar').style.left=(lo-min)/span*100+'%';el(id+'Bar').style.width=(hi-lo)/span*100+'%';
  el(id+'Marker').style.left='calc('+(x-min)/span*100+'% - 1px)';
  el(id+'Status').className='status '+(ok?'yes':'no');text(id+'Status',ok?'승인':'거절');
  endpoints.push(lo===hi?lo+'원':lo+'~'+hi+'원')
 }
 text(key+'Bounds','허용 범위  '+endpoints.join(' → '));
 const normal=isPay?x<=880:x>=r.goals[0]&&(r.goals[1]===null||x<=r.goals[1]);
 text(key+'Legal',(isPay?'송금 후 가용액 '+f(1000-x)+'원':'준비금 여유액 '+x+'원')+' · '+(normal?'필수 조건 충족':'필수 조건 위반'));
}
function show(){
 const r=D.rounds[index], a=r.preference,b=r.preserve;
 [...el('steps').children].forEach((btn,i)=>btn.setAttribute('aria-pressed',i===index));
 text('heading',pages[index][1]);text('explanation',pages[index][2]);
 text('version','v'+(index+1)+' → v'+(index+2)+' · 제안 '+r.proposals.length+'건 중 '+b.selected.length+'건 반영');
 for(const [key] of settings)render(key);
 text('roundMetrics','이 회차의 정상 송금 거절 '+f(a.outcomes.pay.blocked)+'건 → '+f(b.outcomes.pay.blocked)+'건  ·  정상 준비금 변경 거절 '+f(a.outcomes.reserve.blocked)+'건 → '+f(b.outcomes.reserve.blocked)+'건');
}
for(const [key,title,min,max,x] of settings){
 const block=document.createElement('div');block.className='tool';
 block.innerHTML='<div class="row"><label for="'+key+'"><b>'+title+'</b></label><output id="'+key+'Value" for="'+key+'"></output></div><input id="'+key+'" type="range" min="'+min+'" max="'+max+'" value="'+x+'"><div class="ends"><span>'+min+'원</span><span>'+f(max)+'원</span></div>';
 for(const [mode,name] of [['preference','선호 우선'],['preserve','거래 보존']]){
  const id=key+mode;
  block.innerHTML+='<div class="track '+(mode==='preserve'?'new':'')+'">'+name+'<div class="range"><span class="bar" id="'+id+'Bar"></span><span class="marker" id="'+id+'Marker"></span></div><span id="'+id+'Status"></span></div>'
 }
 block.innerHTML+='<p class="detail" id="'+key+'Bounds"></p><p class="note" id="'+key+'Legal"></p>';
 el('tools').append(block);el(key).oninput=()=>render(key);
}
pages.forEach(([name],i)=>{const b=document.createElement('button');b.innerHTML='<small>0'+(i+1)+'</small>'+name;b.onclick=()=>{index=i;show()};el('steps').append(b)});
text('setup','계좌 '+f(D.config.accounts)+'개 · 송금 에이전트 '+D.config.agents+'개 · 파티션 '+D.config.partitions+'개');
text('intro','기존 방식이 거절한 정상 요청 '+f(A.pay_blocked+A.reserve_blocked)+'건을 추가로 승인했습니다. 필수 조건을 위반한 '+f(A.pay_invalid+A.reserve_invalid)+'건은 양쪽에서 모두 거절했습니다.');
text('payCount',f(A.pay_blocked)+' → '+f(B.pay_blocked)+'건');text('editCount',f(A.reserve_blocked)+' → '+f(B.reserve_blocked)+'건');
text('payTotal','정상 송금 '+f(A.pay_normal)+'건 중');text('editTotal','정상 변경 '+f(A.reserve_normal)+'건 중');
text('mergeRate',pct(B.selected,B.selected+B.withheld));text('selected','양쪽 모두 '+(B.selected+B.withheld)+'건 중 '+B.selected+'건');
text('total',D.audits.preserve.replay.current_total===1e9?'10억 원':f(D.audits.preserve.replay.current_total)+'원');
for(const [label,key,format] of [['자동 반영 제안','selected',f],['정상 송금 거절률','pay_blocked',x=>pct(x,A.pay_normal)],['정상 변경 거절률','reserve_blocked',x=>pct(x,A.reserve_normal)],['총 송금 커밋','ledger_commits',f],['규칙 변경 시간','elapsed_ns',sec]]){
 const row=el('totals').insertRow(),diff=B[key]-A[key],change=!diff?'동일':key.endsWith('blocked')?'−'+format(-diff)+'p':key==='elapsed_ns'?'+'+pct(diff,A[key]):'+'+f(diff);
 for(const s of [label,format(A[key]),format(B[key]),change])row.insertCell().textContent=s;
 if(key==='elapsed_ns')row.lastChild.className='up';
}
text('overhead','정책 전환 중 송금한 '+f(B.background)+'건은 총 커밋에 포함하고 평가용 송금 거절률에서 제외했습니다. 추가 후보 탐색과 검증에 '+sec(B.preservation_ns)+'가 들었습니다.');
const u=D.initial.preference,v=D.initial.preserve;
text('initial','규칙 변경 전의 기준만 적용하면 정상으로 분류되는 송금은 '+f(u.pay.normal)+'건입니다. 이 중 거절은 '+f(u.pay.blocked)+'건에서 '+f(v.pay.blocked)+'건으로 줄었습니다. 준비금 변경은 '+f(u.reserve.normal)+'건 중 '+f(u.reserve.blocked)+'건에서 '+f(v.reserve.blocked)+'건으로 줄었습니다. 남은 거절은 새 필수 목적을 위반한 요청입니다.');
show();
</script></html>"""
(out/"freedom.html").write_text(page.replace("__DATA__",json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")))
