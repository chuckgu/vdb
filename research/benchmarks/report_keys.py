"""Render a standalone report of the five million-row experiments."""

import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"
HTML = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VDB · 행과 그룹별 증명 저장</title>
<style>
*{box-sizing:border-box}
body{margin:0;color:#183533;background:#f1f5f3;font:15px/1.6 system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1090px;padding:26px 22px 50px;margin:auto}
header,section,.card{background:white;border-radius:14px;border:1px solid #d5e3dc;padding:21px 26px;margin-bottom:15px}
header{background:#103937;color:#fff;padding:26px 28px}
h1,h2,h3,p{margin:0}h1{margin:7px 0;font-size:clamp(24px,3.7vw,37px);letter-spacing:-.05em;line-height:1.38}
h2{font-size:20px;letter-spacing:-.04em}h3{font-size:14px}
header p{color:#d3e8df;font-size:14px}header b{color:#91dfca;letter-spacing:.08em;font-size:13px}
.top,nav{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
nav{justify-content:flex-start;margin:18px 0 14px}
button,select{padding:7px 14px;font:600 14px/1.5 system-ui,sans-serif;border:1px solid #b5cdc6;color:inherit;border-radius:8px;background:#fff;cursor:pointer}
button[aria-pressed=true]{color:#fff;background:#076656;border-color:#076656}button:hover,select:hover{border-color:#076656}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.card{padding:16px 20px}.card b{font-weight:720;font-size:29px;display:block;letter-spacing:-.035em}
small,footer,.note{font-size:13px;color:#526d67}.note{margin-top:10px}
.good{color:#00735c}.bad{color:#af491f}
table{border-collapse:collapse;width:100%;font-size:14px;margin-top:12px}
td,th{padding:8px 6px;border-bottom:1px solid #e1eae6;text-align:right}
td:first-child,th:first-child{text-align:left}th{color:#4b6863;font-size:13px}
tbody tr:last-child td{border-bottom:0}#rates tbody tr:last-child,#storage tbody tr:last-child{background:#edf6f0;font-weight:700}
#rates td:nth-child(3){font-weight:700}.summary{display:grid;grid-template-columns:1fr 1fr;gap:22px;margin-top:15px;align-items:center}
.callout{background:#edf6f0;border-radius:9px;padding:15px;font-size:14px}
.bar{display:grid;grid-template-columns:76px 1fr 60px;align-items:center;gap:9px;font-size:14px}.bar+.bar{margin-top:8px}
.track{height:15px;background:#edf1f0;border-radius:4px}.fill{height:100%;background:#0b806c;border-radius:4px}
.bar:first-child .fill{background:#587287}.bar b{text-align:right}
#steps{display:grid;grid-template-columns:repeat(4,1fr);gap:9px;margin-top:14px}
.step{background:#f5f7f6;padding:12px 14px;border:1px solid transparent;border-radius:9px;font-size:13px}
.step.focus{background:#edf7f3;border-color:#85c3ac}
.step strong{display:block;font-size:21px;letter-spacing:-.035em;margin:6px 0;color:#08634f}
.step div{color:#3b5c58}.step b{font-size:14px}
details{margin-top:14px}summary{cursor:pointer;font-size:14px;font-weight:650}
footer{padding:4px}footer p+p{margin-top:5px}
@media(max-width:760px){main{padding:12px}.cards{gap:8px}header,section{padding:16px}.card{padding:12px}.card b{font-size:24px}
#steps{grid-template-columns:1fr 1fr}.extra{display:none}td,th{font-size:13px;padding:7px 4px}nav{gap:5px}button,select{padding:6px 9px}}
@media(max-width:580px){main{padding:8px}header,section{padding:14px}
.cards,.summary{grid-template-columns:1fr;gap:7px}.cards{margin-bottom:10px}.card{display:grid;grid-template-columns:1fr 110px;align-items:center;margin:0}
.card b{grid-column:2;grid-row:1/3;text-align:right;font-size:24px}.bar{margin:8px 0}
h2{font-size:18px}button,select{font-size:13px;padding:6px 8px}th,td{font-size:12px;padding:7px 2px}small,footer,.note{font-size:12px}
.top{align-items:flex-start}#steps{gap:6px}.step{padding:10px;font-size:12px}.step strong{font-size:19px}.step b{font-size:13px}
.slim{display:none}.callout{padding:12px}}
@media(max-width:360px){main{padding:5px}header,section{padding:11px}th,td{font-size:11px}button{font-size:12px;padding:5px 6px}.card b{font-size:22px}.card{grid-template-columns:1fr 94px}}
</style></head>
<body><main>
<header><b>VDB &nbsp; / &nbsp; RUST · REDB</b>
<h1>100만 행에서 어떤 증명을 남길까</h1>
<p>예약 · 인사 · 의료 · 물류 · SaaS &nbsp; / &nbsp; 도메인당 초기 업무 행 100만 건 · 동시 에이전트 4개</p>
</header>
<nav id="tabs" aria-label="측정 구간"></nav>
<div class="cards" id="cards" aria-live="polite"></div>
<section><div class="top"><h2>처리량과 재검증 비용</h2><small>규칙 단위 → 행·그룹 단위</small></div>
<div class="summary"><div id="bars"></div><div id="story" class="callout"></div></div>
<table id="rates"><thead><tr><th>도메인</th><th>규칙<br>TPS</th><th>행·그룹<br>TPS</th><th>처리량</th><th>재검증 μs/건<br>규칙 → 행·그룹</th><th class="extra">시간 변화</th><th class="extra">우세 블록</th></tr></thead><tbody></tbody></table>
<p class="note">TPS는 초당 커밋 수다. 각 구간에서 같은 요청 128건씩을 한 묶음으로 두 방식의 실행 순서를 번갈아 바꿨다. 우세 블록은 행·그룹 방식이 빨랐던 횟수다. 합산 처리량은 전체 건수를 총 처리 시간으로 나눈 값이다.</p></section>
<section><div class="top"><h2>접근이 옮겨 갈 때 저장한 증명</h2><select id="domain" aria-label="도메인"></select></div>
<p class="note" id="explain"></p><div id="steps"></div>
<p class="note">각 칸에는 구간 종료 시 남아 있는 증명 수와 실제 키를 표시했다. 같은 키가 여러 규칙에 쓰일 수 있다. 적중은 증명을 사용할 수 있었던 검사 요청 수다. 변경된 조건은 적중해도 다시 검사한다.</p>
<details><summary>선택한 도메인의 규칙별 저장량과 키</summary><table id="rules"><thead><tr><th>업무 규칙</th><th>규칙 단위</th><th>행·그룹</th><th>개별 키</th></tr></thead><tbody></tbody></table></details>
<details><summary>블록별 처리량과 검사 시간 보기</summary><table id="blocks"><thead><tr><th>구간</th><th>블록</th><th>TPS<br>규칙 → 행·그룹</th><th>μs/건<br>규칙 → 행·그룹</th></tr></thead><tbody></tbody></table></details>
</section>
<section><div class="top"><h2>디스크와 메모리</h2><small>선택 구간의 마지막 커밋 기준</small></div>
<table id="storage"><thead><tr><th>도메인</th><th>증명 수<br>규칙 → 행·그룹</th><th>증명 KiB<br>규칙 → 행·그룹</th><th class="extra">변화</th><th>DB 파일 MiB<br>규칙 → 행·그룹</th><th class="extra">개별 캐시 행</th></tr></thead><tbody></tbody></table>
<p class="note" id="memory"></p>
<p class="note">증명 크기는 저장된 사실과 모델 판정, 계획, 상태 등 증명 관련 키와 값의 바이트 합계다. redb 내부 인덱스와 여유 페이지가 포함된 파일 크기는 별도로 집계했다. 메모리 항목 수는 실제 사용 바이트와 다르다.</p></section>
<section><div class="top"><h2>재시작과 무결성</h2><small>네 구간을 모두 마친 후 별도 프로세스로 재개방</small></div>
<table id="opens"><thead><tr><th>도메인</th><th>규칙 단위</th><th>행·그룹</th><th>버전</th><th>행 해시</th></tr></thead><tbody></tbody></table>
<p class="note" id="integrity"></p></section>
<footer>
<p>초기 각 도메인에 125,000개 그룹과 그룹당 8개 업무 행을 만들었다. 부모 행은 별도이며 의료는 처방이 누적된다. 쓰기는 redb의 단일 작성자가 즉시 커밋한다. 작성자 대기와 동기화는 처리량에 포함했다. 재검증 시간은 잔여 검사와 증명·인덱스 갱신을 포함한다.</p>
<p>전체 실험은 장비 한 대에서 도메인별 한 번씩 실행했다. 연속 블록은 독립 반복 실험이 아니다. DB 열기 시간에는 운영체제의 파일 캐시가 남아 있으며 이후 별도 전체 감사는 제외했다.</p>
<p id="env"></p></footer></main>
<script>
const data=__DATA__, $=id=>document.getElementById(id)
const names={reservation:'예약',hr:'인사',health:'의료',logistics:'물류',saas:'SaaS',combined:'합산'}
const phases={total:'전체',hot_a:'A 집중',hot_b:'B 집중',spread:'분산',return_a:'A 복귀'}
const notes={reservation:'회의실과 이용자의 예약 중복을 검사한다.',hr:'휴가 승인 일수의 합계와 기간 중복을 검사한다.',health:'같은 환자의 처방 중복과 방문일 변경을 검사한다. 중단된 처방도 테이블에 남는다.',logistics:'출고와 반품을 처리하면서 별도 SKU에 같은 용량을 반복 설정한다. 용량 조건은 행별로 선택한다.',saas:'테넌트별 저장량과 폴더별 문서 제목을 확인한다.'}
const num=(n,d=0)=>n.toLocaleString('ko-KR',{minimumFractionDigits:d,maximumFractionDigits:d})
const pct=(n,d=1)=>(n>0?'+':'')+num(n,d)+'%',tone=(v,down=false)=>(down?v<0:v>0)?'good':'bad'
const pair=(r,k,d=0,n=1)=>num(r.auto[k]/n,d)+' → '+num(r.adaptive[k]/n,d)
const scores=(id,fn)=>$(id).tBodies[0].innerHTML=Object.keys(names).map(d=>'<tr><td>'+names[d]+'</td>'+fn(data.summary[d][phase])+'</tr>').join('')
let phase='total'
function detail(){
 let d=$('domain').value,src=data.domains[d],sub=src.phases.filter(p=>phase==='total'||phase===p.name)
 $('explain').textContent=notes[d]+' A와 B는 서로 겹치지 않는 네 그룹씩이다. 분산 구간은 256개 그룹을 한 차례씩 순회한다.'
 $('steps').innerHTML=src.phases.map(p=>{
   const r=data.summary[d][p.name].adaptive
   const keys=[...new Set(p.end[1].proofs.rules.flatMap(v=>v.sample_keys))]
   return '<div class="step '+(phase===p.name?'focus':'')+'"><b>'+phases[p.name]+'</b><strong>'+num(r.facts)+'개</strong><div>키 '+(keys.join(', ')||'없음')+'</div><div>적중 '+num(r.hits)+' / '+num(r.hits+r.misses)+'</div><div>퇴출 '+num(r.expired)+'개</div></div>'
 }).join('')
 const end=sub.at(-1).end
 $('rules').tBodies[0].innerHTML=end[1].proofs.rules.map((x,i)=>'<tr><td>'+x.rule+'</td><td>'+num(end[0].proofs.rules[i].certificates)+'</td><td>'+num(x.certificates)+'</td><td>'+(x.sample_keys.join(', ')||'—')+'</td></tr>').join('')
 $('blocks').tBodies[0].innerHTML=sub.map(p=>p.blocks[0].map((b,i)=>{
 const both=[b,p.blocks[1][i]]
 return '<tr><td>'+phases[p.name]+'</td><td>'+(i+1)+'</td><td>'+both.map(t=>num(t.operations*1e9/t.wall_ns)).join(' → ')+'</td><td>'+both.map(t=>num(t.verify_ns/1e3/t.operations,1)).join(' → ')+'</td></tr>'
 }).join('')).join('')
}
function show(id){
 phase=id
 for(const b of $('tabs').querySelectorAll('button'))b.setAttribute('aria-pressed',b.value===id)
 const r=data.summary.combined[id],c=r.change_pct
 const card=(key,title,caption,down=false,d=1)=>'<div class="card"><h3>'+title+'</h3><b class="'+tone(c[key],down)+'">'+pct(c[key],d)+'</b><small>'+caption+'</small></div>'
 $('cards').innerHTML=card('tps','합산 처리량',pair(r,'tps')+' TPS')+card('verify_us','거래당 재검증 시간',pair(r,'verify_us',1)+' μs',true)+card('proof_bytes','증명 저장량',pair(r,'proof_bytes',2,1048576)+' MiB',true,2)
 $('bars').innerHTML=[r.auto.tps,r.adaptive.tps].map((v,i)=>'<div class="bar">'+['규칙 단위','행·그룹'][i]+'<div class="track"><div class="fill" style="width:'+100*v/Math.max(r.auto.tps,r.adaptive.tps)+'%"></div></div><b>'+num(v)+'</b></div>').join('')
 $('story').innerHTML='<b>'+phases[id]+' · 방식별 '+num(r.auto.operations)+'건</b><br>행·그룹 방식이 '+r.block_count+'개 블록 중 '+r.wins+'개에서 빨랐다.<br>DB 파일 합계는 '+pair(r,'file_bytes',1,1048576)+' MiB였다.'
 scores('rates',x=>'<td>'+num(x.auto.tps)+'</td><td>'+num(x.adaptive.tps)+'</td><td class="'+tone(x.change_pct.tps)+'">'+pct(x.change_pct.tps)+'</td><td>'+pair(x,'verify_us',1)+'</td><td class="extra '+tone(x.change_pct.verify_us,true)+'">'+pct(x.change_pct.verify_us)+'</td><td class="extra">'+x.wins+' / '+x.block_count+'</td>')
 scores('storage',x=>'<td>'+pair(x,'facts')+'</td><td>'+pair(x,'proof_bytes',1,1024)+'</td><td class="extra '+tone(x.change_pct.proof_bytes,true)+'">'+pct(x.change_pct.proof_bytes,2)+'</td><td>'+pair(x,'file_bytes',1,1048576)+'</td><td class="extra">'+num(x.adaptive.cached_rows)+'</td>')
 $('memory').textContent='다섯 파일의 메모리 그룹 소속 항목 합계는 '+pair(r,'routed_members')+'개다. 행·그룹 방식은 여기에 자주 접근한 그룹의 행 '+num(r.adaptive.cached_rows)+'개를 캐시했다.'
 detail()
}
for (const [id,title] of Object.entries(phases)){
 const b=document.createElement('button');b.value=id;b.textContent=title;b.onclick=()=>show(id);$('tabs').append(b)
}
for (const d of Object.keys(data.domains))$('domain').add(new Option(names[d],d))
$('domain').onchange=detail
$('opens').tBodies[0].innerHTML=Object.entries(data.domains).map(([k,v])=>{
 const r=data.summary[k].total
 const [a,b]=v.opened.map(x=>x.audit)
 return '<tr><td>'+names[k]+'</td><td>'+num(r.auto.open_s,2)+'초</td><td>'+num(r.adaptive.open_s,2)+'초</td><td>'+a.revision+'</td><td class="good">'+(a.sha256===b.sha256?'일치':'불일치')+'</td></tr>'
}).join('')
$('integrity').textContent='두 방식 총 '+num(data.summary.combined.total.auto.operations*2)+'건이 커밋됐다. 네 구간마다 행 해시와 버전을 비교했고 재개방 후 모든 업무 규칙을 다시 감사했다. 별도 5,120행 실험에서는 커밋 전후 '+data.crashes.length+'회 강제 종료 후 모두 기대 상태로 복구됐다.'
$('env').textContent=[data.environment.platform,data.environment.rust,'redb '+data.environment.redb,data.environment.durability,data.environment.z3].join(' · ')
show('total')
</script></body></html>"""


def main():
    raw = json.loads((RESULTS / "rust_keys.json").read_text())
    payload = json.dumps(raw, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    (RESULTS / "rust_keys.html").write_text(HTML.replace("__DATA__", payload))


if __name__ == "__main__":
    main()
