"""Generate the offline payroll and liquidity explorer. No server or external dependencies."""
import json
from pathlib import Path
from bench_schedule import analyze, DEFAULT, MARGINS, MODES

data=json.loads(DEFAULT.read_text())
if analyze(data)!=data["summary"]:
    raise ValueError("Inconsistent measurements")
summary=data["summary"]
view=dict(summary=summary,config=data["config"],cycles=[],
          balance=data["arms"]["exact"]["replay"]["current_total"],
          holds=[data["arms"][m]["initial_hold"] for m in MODES[1:]])
for i,gap in enumerate(MARGINS):
    cycle={"gap":gap}
    for mode in MODES:
        a,b=data["arms"][mode]["rounds"][2*i:2*i+2]
        cycle[mode]=dict(denied=(a["ordinary"]+b["ordinary"]).count("0"),
            edits=(a["edits"]+b["edits"]).count("0"),funding=a["payments"].count("0"),
            payroll=(b["payments"][::3]+b["payments"][1::3]).count("0"),
            reserve=sum(x=="0" or y=="0" for x,y in zip(b["payments"][2::3],b["targets"])),
            actual=b["margin"])
    view["cycles"].append(cycle)
page=r"""<!doctype html>
<html lang="ko">
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 급여와 준비금을 보호하는 거래 규칙</title>
<style>
:root{--ink:#152f3d;--green:#006750;--mint:#dff6ea;--dim:#506675;--pale:#f2f6f7;--line:#d4dfe2;--rust:#923912}
*{box-sizing:border-box}body{margin:0;background:#f5f8fa;color:var(--ink);font:15px/1.62 system-ui,"Noto Sans CJK KR",sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
header,.line{display:flex;justify-content:space-between;gap:9px;flex-wrap:wrap;align-items:center}
header{border-bottom:1px solid #cbd7dc;padding-bottom:13px}header b{font:700 16px monospace;letter-spacing:1.5px}
main{max-width:1140px;margin:auto;padding:21px 30px 48px}h1,h2,h3,p{margin:0}
h1{font-size:clamp(26px,3.5vw,40px);line-height:1.32;letter-spacing:-.046em;margin:23px 0 8px}h2{font-size:22px;letter-spacing:-.04em}h3{font-size:17px;letter-spacing:-.02em}small,p,footer,.note{color:var(--dim)}small,.note,footer{font-size:13px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);background:#102f3d;color:white;padding:18px 22px;border-radius:15px;gap:18px;margin-top:19px}
.stats div+div{padding-left:19px;border-left:1px solid #486670}.stats b{font-size:clamp(20px,2.4vw,28px);line-height:1.56;display:block;letter-spacing:-.04em}.stats small{color:#c3dce2}.stats div:first-child b,.stats div:nth-child(2) b{color:#99f1ca}
section{margin-top:26px}.panel{padding:19px 22px;border:1px solid var(--line);background:white;border-radius:14px;margin-top:11px}
.actions{display:grid;grid-template-columns:1fr 1fr;gap:25px;align-items:center}
.slider{background:var(--pale);padding:13px 18px;border-radius:10px}output{font-size:23px;font-weight:bold;color:var(--green)}
input{accent-color:#017a61;display:block;width:100%;cursor:ew-resize;margin:13px 0 2px}
button{font:inherit;font-size:13px;font-weight:600;padding:5px 10px;background:white;color:var(--ink);border:1px solid #c7d4d9;border-radius:7px;cursor:pointer}
button:hover,button[aria-pressed=true]{color:var(--green);border-color:var(--green);background:var(--mint)}button[aria-pressed=true]{box-shadow:0 0 0 1px inset}
:focus-visible{outline:3px solid #2a6bd4;outline-offset:2px}
.buttons{display:flex;gap:7px;margin:11px 0 0;flex-wrap:wrap}
.flow{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:17px 0 10px}
.route{border-radius:10px;padding:13px 16px;border:1px solid var(--line)}
.route:last-child{border-color:#93cdbb;background:#f5fcf9}.route p{font-size:13px;padding:4px 0 10px}.item{display:flex;justify-content:space-between;gap:5px;align-items:center;border-top:1px solid #dfebed;padding:7px 0;font-size:14px}
.item:last-child{padding-bottom:1px}.pill{padding:2px 9px;border-radius:5px;font-weight:650;color:var(--green);background:var(--mint);font-size:13px}.no{color:var(--rust);background:#ffe7da}
.result{font-size:14px;color:var(--green);font-weight:650}
nav{display:flex;gap:5px;flex-wrap:wrap}nav button{font-size:13px;padding:6px 13px}
table{width:100%;text-align:right;border-collapse:collapse;margin-top:6px;font-size:14px}td,th{padding:9px 7px;border-bottom:1px solid var(--line)}th{color:var(--dim);font-size:13px}td:first-child,th:first-child{text-align:left}
td:last-child{font-weight:700;color:var(--green)}.foot{margin-top:12px}
footer{border-top:1px solid var(--line);margin-top:25px;padding-top:15px}
footer p+p{margin-top:7px}
@media(max-width:920px){.stats{gap:9px}.stats div+div{padding-left:12px}.actions{grid-template-columns:1fr 1fr;gap:14px}.route{padding:12px}.flow{gap:8px}.item{font-size:13px}}
@media(max-width:750px){main{padding:16px 13px 32px}.stats{grid-template-columns:1fr 1fr;gap:14px 4px;padding:14px}.stats div:nth-child(3){padding-left:0;border:0}.stats b{font-size:21px}.actions,.flow{grid-template-columns:1fr}.panel{padding:13px}.item{padding:5px 0}
h2{font-size:19px}small,footer,.note{font-size:12px}.statbox{padding:10px}th,td{font-size:12px;padding:8px 3px}td:first-child{max-width:106px}nav{gap:4px}nav button{padding:5px 8px}}
@media(max-width:380px){.stats small,th,td{font-size:11px}.stats b{font-size:18px}.statbox{padding:8px 6px}.slider{padding:11px}nav button{font-size:12px}}
</style>
<main>
<header><b>VDB / VERIFY</b><small id="setup"></small></header>
<h1>급여일 전까지 얼마를 송금할 수 있을까?</h1>
<p id="summary"></p>
<div class="stats">
<div><small>필수 업무 실패</small><b id="failures"></b><small id="tasks"></small></div>
<div><small>정상 송금 거절률</small><b id="rate"></b><small id="denied"></small></div>
<div><small>기존 방식보다 추가 거절</small><b id="extra"></b><small>급여와 준비금을 위한 보호</small></div>
<div><small>보존된 총액</small><b id="total"></b><small>세 장부의 거래 재생 일치</small></div>
</div>
<section>
<div class="line"><h2>한 계좌로 보는 계산 원리</h2><small>금액을 바꾸면 아래 세 경로가 함께 바뀝니다.</small></div>
<div class="panel">
<div class="actions">
<div><h3>가용액 960원 · 만기 전 확정 입금 240원</h3>
<p>다음 만기에 급여 300원과 260원, 준비금 120원이 필요합니다. 먼저 들어올 240원은 지급 계좌에서 보호하므로 지금은 440원만 남겨도 됩니다.</p>
<div class="buttons"><button data-v="280">280원</button><button data-v="520">520원</button><button data-v="521">521원</button><button data-v="750">750원</button></div>
</div>
<div class="slider"><div class="line"><label for="money"><b>지금 요청한 송금</b></label><output for="money" id="amount"></output></div>
<input type="range" id="money" min="1" max="960" step="1" value="500">
<div class="line"><small>1원</small><small>960원</small></div></div>
</div>
<div class="flow" id="flow" aria-live="polite"></div>
<p id="effect" class="result"></p>
</div></section>
<section>
<div class="line"><h2>실측한 거래 결과</h2>
<nav id="periods" aria-label="급여 주기"><button>전체</button><button>1주기</button><button>2주기</button><button>3주기</button><button>4주기</button></nav></div>
<div class="panel statbox">
<small id="caption"></small>
<table><thead><tr><th>항목</th><th>기존 방식</th><th>전액 보호</th><th>확정 입금 반영</th></tr></thead><tbody id="table"></tbody></table>
<p class="foot note" id="tradeoff"></p>
</div></section>
<section><h2>얼마나 더 줄일 수 있을까?</h2>
<div class="panel"><p id="oracle"></p><p class="foot note" id="principal"></p></div>
</section>
<footer><p>정상 송금은 일정 보호를 제외한 기존 업무 규칙을 통과하는 요청입니다. 전환 중의 왕복 송금과 예정된 지급은 거절률 분모에서 제외했습니다. 준비금 확보는 지정 이체와 수취 계좌의 가용액 기준을 모두 만족해야 성공입니다. 별도로 준비금 합계에서 채무 합계를 뺀 여유액도 검사합니다.</p>
<p>일정은 호출자가 만기를 순서대로 실행한다는 전제입니다. 일반 거래에서 나올 수 있는 입금은 미리 쓰지 않습니다. 위의 한 계좌 계산은 원리 설명용이며 표는 각 장부에서 실행한 결과입니다. 같은 요청도 이전 승인 이력에 따라 결과가 달라집니다.</p></footer>
</main>
<script>
const d=__DATA__, get=id=>document.getElementById(id),text=(id,s)=>get(id).textContent=s,f=n=>n.toLocaleString("ko-KR"),pct=(x,y)=>(100*x/y).toFixed(2)+'%';
const {single:a,gross:b,exact:c,offline_floor:lower}=d.summary;
text('setup','계좌 '+f(d.config.accounts)+'개 · 송금 에이전트 '+d.config.agents+'개 · 8회 정책 변경');
text('summary','확정 입금을 반영해 급여와 준비금 업무를 모두 완료했습니다. 예정 지출을 전액 묶는 방식보다 정상 송금 '+f(b.denied-c.denied)+'건을 더 승인했습니다.');
text('failures',f(a.failed)+' → '+c.failed+'건');text('tasks','필수 업무 '+f(a.mandatory)+'건 중');
text('rate',pct(c.denied,c.normal));text('denied',f(c.normal)+'건 중 '+f(c.denied)+'건');
text('extra',f(c.denied-a.denied)+'건');text('total',d.balance===1e9?'10억 원':f(d.balance)+'원');
text('oracle','모든 송금 요청을 미리 알고 승인할 요청을 고를 수 있다면, 이 실험에서 최소 '+f(lower)+'건은 거절해야 합니다. 온라인 방식은 요청 순서를 지키며 '+f(c.denied)+'건을 거절해 그 차이가 '+f(c.denied-lower)+'건이었습니다.');
text('principal','첫 만기 전에 보호한 가용액은 '+f(d.holds[0])+'원에서 '+f(d.holds[1])+'원으로 '+pct(d.holds[0]-d.holds[1],d.holds[0])+' 줄었습니다. 이 값에는 동결액과 공통 하한이 들어 있지 않습니다.');
function simulate(){
 const x=+get('money').value;text('amount',x+'원');
 get('flow').replaceChildren();
 for (const [title,limit] of [['기존 방식',960],['전액 보호',280],['확정 입금 반영',520]]){
  const box=document.createElement('div');box.className='route';
  const ok=x<=limit;let free=960-(ok?x:0);
  box.innerHTML='<h3>'+title+'</h3><p>지금 송금 가능한 금액 '+limit+'원</p>';
  function add(name,value,cls){
   const item=document.createElement('div');item.className='item';
   item.innerHTML='<span>'+name+'</span><span class="'+cls+'">'+value+'</span>';box.append(item)
  }
  add('일반 송금 '+x+'원',ok?'승인':'거절',ok?'pill':'pill no');
  free+=240;add('240원 입금 후 가용액',f(free)+'원','');
  for (const [name,amount] of [['급여 A',300],['급여 B',260],['준비금',120]]){
   const can=free>=amount;if(can)free-=amount;
   add(name+' '+amount+'원',can?'완료':'실패',can?'pill':'pill no')
  }
  add('마지막 가용액',f(free)+'원','');get('flow').append(box);
 }
 text('effect',x<=280?'세 방식 모두 지금 송금과 예정 업무를 처리할 수 있습니다.':x<=520?'확정 입금을 반영하면 전액 보호가 거절한 송금을 승인하고 예정 업무도 완료합니다.':'지금 송금하면 예정된 업무 중 하나 이상을 완료할 수 없습니다. 두 보호 방식 모두 이 요청을 거절합니다.');
}
get('money').oninput=simulate;
document.querySelectorAll('[data-v]').forEach(btn=>btn.onclick=()=>{get('money').value=btn.dataset.v;simulate()});
function table(index){
 [...get('periods').children].forEach((el,i)=>el.setAttribute('aria-pressed',i===index));
 const selected=index?[d.cycles[index-1]]:d.cycles;
 text('caption',index?'여유액 하한 '+selected[0].gap+'원 · 급여 '+f(d.config.groups*2)+'건 · 준비금 확보 '+f(d.config.groups)+'건':'4개 주기 합계 · 일반 송금 '+f(c.normal)+'건 · 준비금 변경 '+c.edits+'건');
 get('table').replaceChildren();
 const rows=[['정상 송금 거절','denied'],['준비금 변경 거절','edits'],['선행 입금 실패','funding'],['급여 실패','payroll'],['준비금 확보 실패','reserve'],['여유액 기준 미달','gap'],['필수 업무 실패 합계','failed']];
 if(index)rows.push(['만기 여유액','actual']);
 for(const [title,key] of rows){
  const tr=get('table').insertRow();tr.insertCell().textContent=title;
  for(const mode of ['single','gross','exact']){
   const total=selected.reduce((acc,q)=>{const r=q[mode],gap=+(r.actual<q.gap);return acc+(key==='gap'?gap:key==='failed'?gap+r.payroll+r.reserve:r[key])},0);
   tr.insertCell().textContent=f(total)+(key==='actual'?'원':'건');
  }
 }
 text('tradeoff','필수 업무 실패는 급여, 준비금 확보, 여유액 기준 미달을 더한 값입니다. 선행 입금은 별도 집계했습니다. 기존 방식은 지금 송금을 모두 허용했지만 만기에 필요한 자금이 부족했습니다.');
}
[...get('periods').children].forEach((el,i)=>el.onclick=()=>table(i));simulate();table(0);
</script></html>"""
DEFAULT.with_suffix(".html").write_text(page.replace("__DATA__",json.dumps(view,separators=(",",":"))))
