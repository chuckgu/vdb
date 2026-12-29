"""Standalone Korean report from the measured merge trace."""
from pathlib import Path
import json

from bench_merge import check

out = Path(__file__).resolve().parent/"results"
data = json.loads((out/"merge.json").read_text())
check(data)
data.pop("history")
page = r"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VDB · 온톨로지 자동 병합 실험</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#18333d;background:#f5f7f4;font:15px/1.68 system-ui,"Noto Sans CJK KR",sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
:root{--line:#d4dfdb;--dim:#536973;--teal:#006a58;--ink:#173a42;--tan:#9b4723;--purple:#524a92}
main{max-width:1120px;margin:auto;padding:22px 28px 58px}
header,.row{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}
header{padding-bottom:14px;border-bottom:1px solid #bdccc7}header b{font:bold 17px monospace;letter-spacing:1.6px}
small,p,.note{color:var(--dim)}small,.note{font-size:13px}h1,h2,h3,p{margin:0}h1{font-size:clamp(27px,4vw,45px);letter-spacing:-.05em;line-height:1.26;margin:25px 0 9px}
h2{font-size:22px;letter-spacing:-.035em}h3{font-size:18px;letter-spacing:-.02em}
section{margin-top:28px}.stats,.split{display:grid;gap:20px}.stats{grid-template-columns:repeat(4,1fr);border-radius:14px;background:var(--ink);color:white;margin:20px 0 30px;padding:19px 22px}
.stats small{color:#c8e2df}.stats strong{display:block;font-size:clamp(22px,2.5vw,30px);line-height:1.5}.stats div:first-child strong{color:#9ff3cc}
.stats div+div{padding-left:24px;border-left:1px solid #47656a}
button{border:1px solid var(--line);background:white;border-radius:8px;color:inherit;cursor:pointer;font:inherit;font-size:14px;padding:8px 10px}
button:hover{border-color:var(--teal)}button:focus-visible{outline:3px solid #1650b5;outline-offset:2px}
nav{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:8px;margin:13px 0}
nav button{text-align:left;font-weight:600;line-height:1.45;letter-spacing:-.025em}nav small{display:block;font:bold 12px monospace;margin:3px 0 6px}
nav button[aria-pressed=true]{border-color:var(--teal);box-shadow:0 0 0 1px inset var(--teal);background:#e0f4eb;color:var(--teal)}
.card{background:white;border-radius:14px;border:1px solid var(--line);padding:20px 22px;min-width:0}.split{grid-template-columns:1.1fr 1fr;margin-top:16px}
#title{font-size:21px}#why{margin-top:6px}.stage{display:grid;grid-template-columns:106px 1fr;align-items:baseline;gap:9px;padding:10px 0;border-top:1px solid var(--line)}
.stage b{font-size:14px}.stage div{display:flex;gap:6px;flex-wrap:wrap}
.stage span{font:13px/1.5 monospace;border-radius:5px;background:#e2f5ec;color:var(--teal);padding:3px 8px}
#static span{background:#f0edff;color:var(--purple)}#live span{color:var(--tan);background:#fff0e3}
#proof{font-size:13px;color:var(--dim);padding:8px 0}
#cost{padding:15px 18px;border-radius:10px;background:#f4f7f7;min-width:0}
#switch{display:flex;gap:4px}#switch button{font-size:12px;padding:5px 8px}
#switch button[aria-pressed=true]{color:white;background:var(--ink);border-color:var(--ink)}
.metric{display:grid;grid-template-columns:72px 1fr 98px;gap:9px;font-size:13px;margin-top:15px;align-items:center}
.metric strong{text-align:right}.rail,i{height:12px;display:block;border-radius:3px}.rail{background:#e2e8e9}i{background:#91a5ae;min-width:1px}#mergedBar{background:var(--teal)}
#timeNote{font-size:13px;margin-top:14px}
#meta{border-top:1px solid var(--line);padding-top:13px;margin-top:14px}
table{border-collapse:collapse;width:100%;text-align:right;font-size:14px}th,td{border-bottom:1px solid var(--line);padding:11px 6px}
th{font-size:13px;color:var(--dim)}td:first-child,th:first-child{text-align:left}td:last-child{font-weight:650;color:var(--teal)}td.up{color:var(--tan)}
#total{margin-top:12px}aside{margin-top:14px}footer{border-top:1px solid var(--line);padding-top:16px;margin-top:24px}
@media(max-width:900px){nav{grid-template-columns:repeat(3,1fr)}.split{grid-template-columns:1fr}.stats div+div{padding-left:12px}}
@media(max-width:660px){main{padding:15px 12px 30px}.stats{grid-template-columns:repeat(2,1fr);gap:13px 6px;padding:14px}.stats div:nth-child(3){padding-left:0;border:0}.stats strong{font-size:20px}
nav{grid-template-columns:repeat(2,1fr);gap:6px}nav button{font-size:13px;padding:7px}.card{padding:14px}.stage{grid-template-columns:1fr;gap:6px}h2,#title{font-size:19px}
.metric{gap:6px;grid-template-columns:67px 1fr 85px;font-size:12px}#cost{padding:11px}th,td{font-size:12px;padding:8px 3px}td:first-child{max-width:94px}header small{font-size:11px}.note{font-size:12px}}
@media(max-width:370px){#total{padding:12px 6px}td,th{font-size:11px}.stats small{font-size:11px}}
</style>
<main>
<header><b>VDB / MERGE</b><small>온톨로지 병합 실험 · 6회차</small></header>
<h1>여러 에이전트의 업무 규칙을 함께 검증하기</h1>
<p id="lead"></p>
<div class="stats">
<div><small>제안 반영</small><strong id="accepted"></strong></div>
<div><small>컴파일 단계 보류</small><strong>9건</strong></div>
<div><small>데이터 검사 후 보류</small><strong>1건</strong></div>
<div><small>정책 변경 시간 감소</small><strong id="faster"></strong></div>
</div>
<section>
<div class="row"><h2>회차별 병합 판정</h2><small>한 회차를 선택해 제안과 보류 사유를 확인하세요.</small></div>
<nav id="steps" aria-label="회차"></nav>
<div class="card" aria-live="polite">
<div class="row"><h3 id="title"></h3><small id="version"></small></div>
<p id="why"></p>
<div class="split">
<div>
<div class="stage"><b>반영한 제안</b><div id="selected"></div></div>
<div class="stage"><b>컴파일 보류</b><div id="static"></div></div>
<div class="stage"><b>데이터 보류</b><div id="live"></div></div>
<div id="proof"></div></div>
<div id="cost">
<div class="row"><b>순차 적용과 비교</b><div id="switch"><button>변경 시간</button><button>데이터 검사</button><button>기존 행</button></div></div>
<div class="metric">순차 적용<div class="rail"><i id="serialBar"></i></div><strong id="serialValue"></strong></div>
<div class="metric">자동 병합<div class="rail"><i id="mergedBar"></i></div><strong id="mergedValue"></strong></div>
<p id="timeNote"></p>
</div></div>
<div id="meta" class="note"></div>
</div></section>
<section>
<h2>6회 누적 비용</h2>
<div id="total" class="card">
<table><thead><tr><th>측정 항목</th><th>순차 적용</th><th>자동 병합</th><th>증감</th></tr></thead><tbody id="metrics"></tbody></table>
<aside class="note">순차 적용에는 충돌이 없고 중복을 제거한 19건을 미리 선별해 제공했다. 두 방식 모두 기존 증명을 재사용한다. 자동 병합 시간에는 제안 31건의 분석과 실패한 후보의 재검사 비용이 포함됐다. 변경 시간은 송금 동기화가 끝난 뒤부터 정책을 게시할 때까지다.</aside>
</div></section>
<footer><b>총액 보존 및 동시성</b><p id="audit"></p>
<p>인메모리 DB 두 개에 같은 요청을 보냈다. 매 회차 송금 스트림 8개가 진입한 뒤 정책 변경을 요청했고 엔진은 진행 중인 송금을 마친 후 정책을 전환했다. 중간 정책 버전 수는 다르며 회차가 끝날 때 두 DB의 데이터 전체와 모든 증명 값을 비교했다.</p></footer>
</main>
<script>
const D=@@DATA@@, S=D.summary, A=S.serial, B=S.merge
const el=id=>document.getElementById(id), put=(id,v)=>el(id).textContent=v, fmt=n=>n.toLocaleString('ko-KR')
const pct=(a,b)=>Math.abs((1-b/a)*100).toFixed(2)+'%', ms=n=>(n/1e6).toLocaleString('ko-KR',{maximumFractionDigits:2})+' ms'
const cases=[
['중복과 상한','계좌별 보류액 상한을 한 번에 검증','같은 20원 규칙을 두 에이전트가 제출했다. 두 제안의 출처를 기록하고 한 번만 반영했다. 세 개의 보류액 제약을 한 번의 계좌 검사로 확인했다.','held20 = echo20 · 같은 규칙'],
['동치와 충돌','같은 뜻의 수식은 합치고 다른 임계값은 보류','보류액 20원 이하와 21원 미만은 정수에서 동치다. 같은 준비금 조건을 240원과 280원으로 바꾸려는 두 제안은 모두 보류했다.','held < 21 ⇔ 21 > held · 동치 증명'],
['세 규칙의 모순','두 개씩은 가능하지만 셋은 함께 성립할 수 없다','보류액 합계가 400원 이상이고 준비금 여유액이 그 이상이면 여유액은 최소 400원이다. 여유액을 350원 이하로 제한하는 세 번째 규칙과 모순된다.','Z3 판정 · 세 조건의 논리곱은 충족 불가능'],
['실제 잔액 부족','논리적으로 가능해도 현재 준비금이 부족하다','준비금 여유 400원을 요구했지만 실제 여유는 150원이었다. 이 제안을 제외하고 보증 개념과 준비금 하한을 다시 검사했다. 보증 64건의 검사가 중복됐다.','전환 후보 2회 검증 · 첫 후보는 폐기'],
['행 조건 모순','모든 계좌의 보류액을 12원 이상, 8원 이하로 설정할 수 없다','두 행 조건이 함께 성립할 수 없어 계좌를 읽기 전에 보류했다. 보증, 준비금 항목, 관찰 조건에 관한 나머지 제안은 반영했다.','Z3 판정 · 유효한 행이 존재하지 않음'],
['기존 보장 소실','따로 삭제해도 괜찮은 두 규칙을 함께 삭제할 수 있을까?','20원 이하와 21원 미만 규칙 중 하나를 없애도 나머지가 기존 상한을 지킨다. 두 개를 함께 지우면 보류액 21원도 허용되므로 두 제안을 모두 보류했다.','컴파일러의 가상 반례 · 보류액 21원']
]
put('lead','계좌 '+fmt(D.config.accounts)+'개에서 송금하는 동안 31건의 제안을 검증했다. 중복과 동치를 정리한 변경 19건을 6개 버전으로 반영했다.')
put('accepted',S.selected+' / '+(S.selected+S.withheld)+'건')
put('faster',pct(A.elapsed_ns,B.elapsed_ns))
put('audit','각 DB에서 송금 '+fmt(B.commits)+'건이 커밋됐고 '+fmt(B.rejected)+'건이 거절됐다. 시작과 종료 시점의 총액은 모두 '+fmt(D.audits.merge.replay.current_total)+'원이었다. 각 회차의 전체 합산, 최종 C++ 원장 검사와 영수증 재생 결과가 일치했다.')
let index=2, mode=0
cases.forEach((item,i)=>{
 const b=document.createElement('button'), n=document.createElement('small')
 n.textContent='0'+(i+1);b.append(n,item[0]);b.onclick=()=>{index=i;draw()};el('steps').append(b)
})
Array.from(el('switch').children).forEach((t,i)=>t.onclick=()=>{mode=i;draw()})
function chips(id,list){
 const target=el(id);target.replaceChildren()
 if(!list.length){const t=document.createElement('small');t.textContent='없음';target.append(t)}
 for(const key of list){
   const chip=document.createElement('span');chip.textContent=key;target.append(chip)
 }
}
function draw(){
 const r=D.rounds[index],a=r.serial,b=r.merge,c=cases[index]
 Array.from(el('steps').children).forEach((t,i)=>t.setAttribute('aria-pressed',i===index))
 Array.from(el('switch').children).forEach((t,i)=>t.setAttribute('aria-pressed',i===mode))
 put('title',c[1]);put('why',c[2]);put('proof',c[3])
 put('version','자동 병합 v'+(b.version-1)+' → v'+b.version+' · 준비금 여유 '+r.margin+'원')
 chips('selected',b.selected)
 for(const [id,phase] of [['static','compile'],['live','data']])chips(id,b.conflicts.filter(x=>x.phase===phase).flatMap(x=>x.agents))
 const get=x=>[x.elapsed_ns,x.validation_ns,x.work.validated_rows][mode]
 const x=get(a),y=get(b),m=Math.max(x,y)
 for(const [p,val] of [['serial',x],['merged',y]]){
   put(p+'Value',mode===2?fmt(val)+'행':ms(val))
   el(p+'Bar').style.width=(m?val*100/m:0)+'%';el(p+'Bar').style.minWidth=val? '1px':'0'
 }
 put('timeNote',(x===y?'두 방식의 수치가 같다.':'자동 병합에서 '+pct(x,y)+(x>y?' 감소했다.':' 증가했다.'))+' 정책 게시는 '+a.publications+'회에서 1회로 줄었다.')
 put('meta','송금 '+fmt(b.commits)+'건 커밋　/　계좌 총액 '+fmt(b.totals.Account_balance)+'원　/　전체 행 및 증명 값 일치')
}
for(const [label,k] of [['정책 게시','publications'],['기존 행 검사','validated_rows'],['합계 기여분 읽기','sum_rows'],['참조 확인','references'],['데이터 검사 시간','validation_ns'],['전체 변경 시간','elapsed_ns']]){
 const a=A[k]??A.work[k],b=B[k]??B.work[k],tr=document.createElement('tr')
 const value=n=>k.endsWith('_ns')?(n/1e9).toFixed(3)+'초':fmt(n)
 const delta=k==='sum_rows'?'+64행':(b>a?'+':'−')+pct(a,b)
 for(const v of [label,value(a),value(b),delta]){
    const td=document.createElement('td');td.textContent=v;tr.append(td)
 }
 if(b>a)tr.lastChild.className='up'
 el('metrics').append(tr)
}
draw()
</script></html>"""
(out/"merge.html").write_text(page.replace("@@DATA@@",json.dumps(
    data,ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")))
