"""Recheck the experiment and generate a standalone Korean report."""
import json
from bench_robust import analyze, OUTPUT, MODES

raw=json.loads(OUTPUT.read_text())
if analyze(raw)!=raw["summary"]:
    raise ValueError("Mismatched benchmark results")
cfg=raw["config"]
summary=raw["summary"]
rows=[]
for mode in MODES:
    arm=raw["arms"][mode]
    rows.append([dict(denied=sum(s.count("0") for s in r["normal"]),
                      normal=sum(map(len,r["normal"])),peak=max(r["peaks"]),
                      failed=sum(s.count("0") for s in r["payments"]),
                      total=r["totals"]["Account_balance"]) for r in arm["rounds"]])
data=dict(rows=rows,summary=summary,cfg=cfg,minimum=raw["arms"]["robust"]["replay"]["minimum_balance_ever"])
html=r'''<!doctype html>
<html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>VDB · 불확실한 급여와 입금 검증</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f6f3;color:#192d37;font:15px/1.65 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1090px;margin:auto;padding:30px 28px 54px}header,section,aside,.top,.labels{display:flex;justify-content:space-between;align-items:center;gap:14px}
header{border-bottom:1px solid #d4dddc;padding:0 0 16px;color:#465b64;font-size:13px}header b{background:#133945;color:white;border-radius:6px;padding:4px 9px;margin-right:9px;letter-spacing:.06em}
h1,h2,h3,p{margin:0}h1{font-size:clamp(27px,4vw,41px);letter-spacing:-.05em;line-height:1.3;margin:31px 0 9px}h2{font-size:21px;letter-spacing:-.035em}h3{font-size:16px}p,small{color:#51666e}
section{margin-top:23px;align-items:stretch;display:grid;grid-template-columns:1fr 1fr 1fr}
section div,article{background:white;border:1px solid #dfe6e5;border-radius:14px;padding:20px 23px}
section div:first-child{background:#0b4b4c;color:white}section strong{display:block;font-size:30px;letter-spacing:-.04em;line-height:1.3;margin:6px 0}
section div:first-child small{color:#bee5df}small{font-size:13px}article{margin-top:16px;padding:24px 26px}
.top{align-items:flex-start;flex-wrap:wrap}.tabs{display:flex;gap:4px;flex-wrap:wrap}button,select{font:inherit;font-size:13px;cursor:pointer;color:#304852;border:1px solid #d9e2e2;background:#fff;border-radius:7px;padding:5px 10px}
button[aria-pressed=true]{background:#193f4c;color:white;border-color:#193f4c}button:hover{border-color:#17877c}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:32px;margin-top:21px}.chart h3{margin-bottom:10px}.bar{display:grid;grid-template-columns:99px 1fr 118px;gap:10px;align-items:center;font-size:14px;margin:11px 0}.bar b{text-align:right;font-size:13px}.bar:last-child{color:#006e5f;font-weight:750}
.track{display:flex;height:12px;background:#edf1f1;border-radius:3px;overflow:hidden}.track i{background:#a85b33}.bar:nth-child(3) i{background:#6c8493}.bar:last-child i{background:#008576}
aside{border-top:1px solid #e1e7e6;padding-top:14px;margin-top:12px;font-size:13px;color:#4b6368;flex-wrap:wrap}
.note{margin-top:16px;background:#eef6f3;padding:13px 16px;border-radius:9px;color:#245852;font-size:14px}
label{font-size:14px;font-weight:600}.controls{display:grid;gap:13px;align-items:center}select{padding:8px 9px;max-width:100%;width:100%;font-size:14px}.selects{display:grid;grid-template-columns:1fr 1fr;gap:12px}
input{width:100%;accent-color:#007166;margin:3px 0;cursor:pointer}output{color:#006e60;font-weight:bold}.formula{padding:18px 21px;background:#f4f7f7;border-radius:10px}
.formula strong{font-size:23px;letter-spacing:-.03em}.formula p{font-size:14px;margin-top:8px}.split{margin:16px 0 7px;height:20px;border-radius:4px;overflow:hidden;display:flex;background:#008576}.split i{background:#8396a0}
#decision{font-weight:bold;border-top:1px solid #d7e3e3;padding-top:11px;margin-top:16px}.warn{color:#a24b22}.ok{color:#006e5f}
footer{padding:18px 4px 0;color:#566d76;font-size:13px}footer p{margin-bottom:8px}
@media(max-width:850px){.grid{grid-template-columns:1fr;gap:19px}section strong{font-size:25px}section div{padding:15px}section{gap:8px}}
@media(max-width:620px){body{font-size:14px}main{padding:18px 13px}header{font-size:12px}header b{margin-right:4px}h1{margin-top:23px}section{grid-template-columns:1fr}section div{display:grid;grid-template-columns:1fr auto;align-items:center;padding:10px 14px}section small{grid-column:1/-1;font-size:12px}section strong{font-size:22px;margin:0}article{padding:17px 14px}h2{font-size:18px}.bar{grid-template-columns:77px 1fr 98px;gap:6px;font-size:12px}.bar b{font-size:11px}.tabs{gap:3px}button{padding:4px 8px}.formula{padding:14px}.selects{grid-template-columns:1fr}aside{gap:4px;font-size:12px}.note{font-size:13px}}
</style>
<main>
<header><span><b>VDB</b> 지급 일정 검증</span><span id="config"></span></header>
<h1>급여가 늘고 입금이 늦어질 때</h1>
<p id="intro"></p>
<section>
<div>필수 업무 실패<strong id="failed"></strong><small id="jobs"></small></div>
<div>정상 송금 거절률<strong id="rate"></strong><small id="difference"></small></div>
<div>계좌 총액 변동<strong>0원</strong><small id="total"></small></div>
</section>
<article>
<div class="top"><div><h2>같은 거래를 세 방식으로 실행한 결과</h2><small id="denominator"></small></div><div class="tabs" id="tabs" aria-label="측정 회차"></div></div>
<div class="grid" aria-live="polite"><div class="chart" id="miss"></div><div class="chart" id="denied"></div></div>
<aside><span id="audit"></span><span id="peak"></span></aside>
<div class="note" id="tradeoff"></div>
</article>
<article>
<div class="top"><div><h2>오늘 얼마까지 송금할 수 있을까?</h2><p>가용액 960원인 지급 계좌를 예로 들어 보세요. 급여와 수당은 2차에, 추가 급여 100원과 준비금 120원은 3차에 지급합니다.</p></div></div>
<div class="grid">
<div class="controls">
<div class="selects"><label>240원 입금<select id="cash"><option value="unknown">취소 가능 · 미확정</option><option value="early">2차까지 보장</option><option value="late">3차 도착 확정</option><option value="cancel">취소 확정</option></select></label>
<label>추가 지급 의무<select id="bonus"><option value="140">수당 70~140원</option><option value="0">추가 전</option></select></label></div>
<div><div class="labels"><label for="wage">급여 상한</label><output id="salary"></output></div><input id="wage" type="range" min="260" max="460" value="460"></div>
<div><div class="labels"><label for="spend">오늘의 송금 요청</label><output id="request"></output></div><input id="spend" type="range" min="1" max="960" value="240"></div>
<div class="tabs"><button id="limit">한도만큼 송금</button><button id="over">한도보다 1원 더</button><button id="reset">처음으로</button></div>
</div>
<div class="formula" aria-live="polite">
<div class="labels"><span>지금 보호할 금액</span><strong id="hold"></strong></div>
<p id="math"></p>
<div class="split"><i id="portion"></i></div>
<div class="labels"><small>회색은 보호액</small><output id="free"></output></div>
<div id="decision"></div><p id="reason"></p>
</div>
</div>
</article>
<article>
<h2>입금이 취소된 그룹에서 실패가 가장 많았습니다</h2>
<p id="why"></p>
<div class="grid"><div><h3>컴파일할 때</h3><p>급여는 최대 지출과 최소 수입을 따로 계산합니다. 입금은 지급 계좌에 가장 늦게 도착해도 쓸 수 있는 금액만 인정합니다. 한 번의 일반 송금으로 남은 지급 일정이 불가능해지는 경계가 거절 기준입니다.</p></div>
<div><h3>실행할 때</h3><p>새 의무가 들어오면 남은 일정과 현재 잔액을 함께 검사합니다. 날짜나 금액이 좁혀지면 보호액을 갱신합니다. 범위를 벗어난 값은 거부하고, 만기에 필요한 정보가 없으면 지급을 보류합니다.</p></div></div>
</article>
<footer>
<p>예상값 방식은 기존 확정 일정 컴파일러에 예상 급여와 가장 이른 입금일을 대입한 비교 실험입니다. 실제 조건이 달라지면 가용액 안에서 개별 지급을 시도합니다. 전액 보호는 모든 예정 입금을 미리 인정하지 않습니다. 새 방식은 지급 전에 보장되는 금액만 반영합니다.</p>
<p id="bound"></p>
<p>이 실험은 같은 장부의 계좌 간 송금과 순서가 정해진 만기를 다룹니다. 선언한 범위 안의 결과가 제때 전달돼야 합니다. 장부 밖 자금의 실제 입금이나 현실 시간의 지급 완료는 보장하지 않습니다.</p>
</footer></main>
<script>
const data=__PAYLOAD__, {forecast:f,robust:r,robust_gross:g}=data.summary;
const el=id=>document.getElementById(id), fmt=n=>n.toLocaleString("ko-KR"), pct=x=>(100*x).toFixed(2)+"%";
const write=(id,v)=>el(id).textContent=v;
write("config",fmt(data.cfg.accounts)+"계좌 · 에이전트 "+data.cfg.agents+"개");
write("intro","송금 중 수당 "+fmt(r.additions)+"건을 추가하고, 입금 지연 "+fmt(r.delayed)+"건과 취소 "+fmt(r.cancelled)+"건을 반영했습니다.");
write("failed",fmt(f.failed)+" → "+r.failed+"건");write("jobs","급여·수당·준비금 "+fmt(r.mandatory)+"건 기준");
write("rate",pct(r.denied/r.normal));write("difference","전액 보호보다 "+fmt(g.denied-r.denied)+"건 덜 거절");
write("total",fmt(data.cfg.accounts*1000)+"원 유지 · 최저 잔액 "+data.minimum+"원");
const labels=["예상값 적용","전액 보호","새 방식"];
const chart=(target,title,values,den)=>{const max=Math.max(...values,1);el(target).innerHTML="<h3>"+title+"</h3>"+values.map((v,i)=>
'<div class="bar"><span>'+labels[i]+'</span><div class="track"><i style="width:'+v/max*100+'%"></i></div><b>'+fmt(v)+' · '+pct(v/den)+'</b></div>').join("")};
function display(index){
 const selected=data.rows.map(rows=>index<0?rows:[rows[index]]);
 const sum=k=>selected.map(rows=>rows.reduce((a,v)=>a+v[k],0));
 const normal=sum("normal")[0],jobs=selected[0].length*data.cfg.groups*4;
 chart("miss","필수 업무 실패",sum("failed"),jobs);chart("denied","정상 송금 거절",sum("denied"),normal);
 write("denominator","필수 업무 "+fmt(jobs)+"건과 정상 송금 "+fmt(normal)+"건 · 막대 길이는 각 항목의 최댓값 기준");
 write("audit","세 방식 모두 총액 "+fmt(selected[2][0].total)+"원 보존");
 write("peak","새 방식 동시 커밋 최대 "+Math.max(...selected[2].map(x=>x.peak))+"개");
 Array.from(el("tabs").children).forEach((b,i)=>b.setAttribute("aria-pressed",String(i-1===index)));
}
for(let i=-1;i<data.rows[0].length;i++){const b=document.createElement('button');b.textContent=i<0?"전체":(i+1)+"회";b.onclick=()=>display(i);el("tabs").appendChild(b)}
display(-1);
write("tradeoff","전체 실험에서 새 방식은 예상값을 적용했을 때보다 정상 송금을 "+fmt(r.denied-f.denied)+"건 더 거절했습니다. 필수 업무 실패가 없었던 두 방식끼리 비교하면 전액 보호보다 거절 건수가 "+pct(1-r.denied/g.denied)+" 적었습니다.");
write("why","예상값 방식의 실패 "+fmt(f.failed)+"건 가운데 취소 그룹이 "+fmt(f.failures_by_arrival.cancelled)+"건을 차지했습니다. 실패 업무별로 보면 급여·수당 "+fmt(f.wage_failed+f.fixed_failed+f.bonus_failed)+"건과 준비금 "+fmt(f.reserve_jobs_failed)+"건입니다. 취소 자체는 실패로 세지 않았습니다.");
write("bound","추가 전 승인은 유지하고 이후 정상 요청을 모두 미리 아는 경우를 계산했습니다. 같은 보호 조건에서 최소 거절은 "+fmt(data.summary.offline_floor)+"건으로 새 방식보다 "+fmt(r.denied-data.summary.offline_floor)+"건 적습니다. 현재 규칙은 요청이 들어온 시점에 안전한 송금을 모두 허용합니다.");
function update(){
 const w=+el("wage").value, b=+el("bonus").value, x=+el("spend").value, state=el("cash").value;
 const credit={unknown:0,early:240,late:220,cancel:0}[state],hold=w+b+220-credit,free=960-hold;
 write("salary",w+"원");write("request",x+"원");write("hold",hold+"원");
 write("math",w+" + "+b+" + 220 − "+credit+" = "+hold+"원");
 el("portion").style.width=100*hold/960+"%";write("free","송금 가능 "+free+"원");
 write("decision",x<=free?"승인 · 한도 "+(free-x)+"원 남음":"거절 · 보호액 "+(x-free)+"원 부족");
 el("decision").className=x<=free?"ok":"warn";
 write("reason",{unknown:"취소될 수 있는 입금은 지급 재원에서 제외합니다.",early:"2차 지급 전에 240원이 모두 들어옵니다. 보내는 계좌도 이 금액을 보호합니다.",late:"2차 급여에는 쓸 수 없습니다. 3차 의무에 필요한 220원까지만 반영합니다.",cancel:"입금이 취소돼도 급여와 준비금에 필요한 금액은 이미 보호하고 있습니다."}[state]);
 return free
}
for(let k of ["cash","bonus","wage","spend"])el(k).oninput=update;
el("limit").onclick=()=>{el("spend").value=update();update()};
el("over").onclick=()=>{el("spend").value=update()+1;update()};
el("reset").onclick=()=>{el("cash").value="unknown";el("bonus").value=140;el("wage").value=460;el("spend").value=240;update()};
update();
</script></html>'''
OUTPUT.with_suffix(".html").write_text(html.replace("__PAYLOAD__",json.dumps(data,ensure_ascii=False)))
