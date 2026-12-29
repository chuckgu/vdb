"""Render a local, offline comparison from measured results."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "results"
PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 저장한 증명의 재사용</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f3;color:#183334;font:15px/1.6 system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1080px;margin:auto;padding:30px 24px 60px}header,section{padding:24px 28px;border-radius:14px;background:white;border:1px solid #d9e1df;margin-bottom:14px}
header{background:#103939;color:#fff}h1,h2,h3,p{margin:0}h1{font-size:clamp(24px,3.6vw,36px);line-height:1.35;margin:6px 0 12px;letter-spacing:-.04em}
h2{font-size:20px;letter-spacing:-.03em}h3{font-size:15px}.eyebrow{font-size:13px;letter-spacing:1.4px;color:#92ddc8;font-weight:750}
header p{color:#cce7de;font-size:14px}nav,.top{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.top{justify-content:space-between}nav{margin:22px 0 14px}button,select{font:inherit;color:inherit;font-weight:650;background:white;border:1px solid #b9ceca;border-radius:8px;cursor:pointer;padding:7px 16px}
button[aria-pressed=true]{color:white;background:#066e60;border-color:#066e60}button:hover,select:hover{border-color:#06594f}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.cards section{padding:17px 22px}
.big{font-size:30px;font-weight:700;letter-spacing:-.04em;margin:4px 0}
.good{color:#007561}.bad{color:#b14718}small,.muted,footer{font-size:13px;color:#526c69}.muted{margin-top:10px}
table{width:100%;border-collapse:collapse;margin-top:10px}th,td{padding:8px 5px;text-align:right;border-bottom:1px solid #e5ecea;font-size:14px}
th{color:#4b6866;font-size:13px}td:first-child,th:first-child{text-align:left}
tbody tr:last-child td{border-bottom:none}#results tbody tr:last-child{background:#eef6f3;font-weight:700}
#results td:first-child{width:17%}.bar{height:9px;position:relative;background:#eaf0ed;border-radius:5px;margin-top:4px}.bar:after{content:"";position:absolute;left:50%;height:100%;background:#a0b6b0;width:1px}
.bar span{position:absolute;height:100%;border-radius:4px}.ratio{min-width:105px;width:22%}
.block{margin-top:16px;padding:14px 16px;background:#f1f6f4;border-radius:9px}
summary{cursor:pointer;font-weight:650;font-size:14px;margin-top:14px}#nodes th,#nodes td{text-align:left;vertical-align:top}
code{font:13px ui-monospace,monospace;word-break:break-all}footer{padding:4px}footer p+p{margin-top:6px}
#graph{display:grid;grid-template-columns:1fr 1fr;gap:12px}.proof{padding:13px;border:1px solid #dce8e4;border-radius:10px}.proof b{font-size:14px}.proof p{font-size:13px;margin:4px 0;color:#385d5a}
#graph .proof:last-child{background:#e9f4ef;border-color:#e9f4ef}
@media(max-width:760px){main{padding:14px}header,section{padding:18px}.cards{gap:6px}.cards section{padding:12px}.big{font-size:24px}.cards h3{font-size:14px}.cards small{font-size:12px}th,td{font-size:13px;padding:7px 4px}}
@media(max-width:540px){main{padding:9px}header,section{padding:14px}.cards{grid-template-columns:1fr;gap:6px;margin-bottom:10px}.cards section{margin-bottom:0;display:grid;grid-template-columns:1fr 1fr;align-items:center}.big{grid-column:2;grid-row:1/3;text-align:right;font-size:25px}button,select{font-size:14px;padding:6px 9px}#graph{grid-template-columns:1fr}h2{font-size:18px}th,td{font-size:12px;padding:7px 3px}code{font-size:11px}.ratio{min-width:65px}#results td:first-child{width:15%}#results .optional{display:none}.top{align-items:flex-start}#nodes td:first-child{width:27%}.cards small{white-space:nowrap}}
</style></head>
<body><main>
<header><div class="eyebrow">VDB &nbsp; / &nbsp; RUST &nbsp; · &nbsp; REDB</div>
<h1>저장한 증명을 어디까지 다시 쓸 수 있나</h1>
<p id="headline"></p></header>
<nav id="sizes" aria-label="초기 업무 행 수"><b>초기 업무 행</b></nav>
<div class="cards" id="cards"></div>
<section>
<div class="top"><h2>도메인별 처리량</h2><small>초당 커밋 수 · 6회 중앙값</small></div>
<table id="results"><thead><tr><th>분야</th><th>기존</th><th>재사용</th><th>처리량 변화</th><th class="optional">우세 회차</th><th>증명 유지율</th></tr></thead><tbody></tbody></table>
<div class="muted" id="reuse"></div>
<details><summary>재검증과 재시작 시간 비교</summary><table id="cost"><thead><tr><th>분야</th><th>거래당 재검증 μs<br>기존 → 재사용</th><th>DB 열기 ms<br>기존 → 재사용</th><th>파일 크기 KiB<br>기존 → 재사용</th></tr></thead><tbody></tbody></table></details>
</section>
<section>
<div class="top"><h2>증명 의존성 그래프</h2><select id="domain" aria-label="분야"></select></div>
<p id="scope" class="muted"></p>
<table id="nodes"><thead><tr><th>규칙</th><th>참조 필드</th><th>그룹 기준</th><th>증명 수</th></tr></thead><tbody></tbody></table>
<p class="muted">아래 결론은 연결된 규칙이 모두 유효할 때 성립한다. 변경된 필드에 의존하는 경로만 갱신한다.</p>
<div id="graph" style="margin-top:12px"></div>
<div class="block" id="why"></div>
<details><summary>반복별 처리량과 재시작 시간</summary><table id="trials"><thead><tr><th>회차</th><th>처리량 TPS<br>기존 → 재사용</th><th>재시작 ms<br>기존 → 재사용</th></tr></thead><tbody></tbody></table></details>
</section>
<section>
<h2>강제 종료 후 복구</h2>
<p class="muted">초기 768행 실험에서 완료된 512건 위에 4개 스레드가 동시에 다음 거래를 시도했다. 커밋 직전과 직후에 프로세스를 각각 강제 종료했다. 독립된 기존 실행 경로로 기대 상태를 만들고 재개방 후 전체 행 해시와 버전을 대조했다.</p>
<table id="kills"><thead><tr><th>분야</th><th>커밋 직전</th><th>커밋 직후</th><th>전체 감사</th></tr></thead><tbody></tbody></table></section>
<footer>
<p>초기 업무 행은 예약, 휴가, 처방, 출고, 문서 테이블의 행 수다. 매회 에이전트 4개가 각각 128건을 보냈다. 양쪽 모두 redb에서 한 번에 하나씩 즉시 커밋했다. 회차별 합산 처리량은 2,560건을 다섯 분야의 총 시간으로 나눈 값이다.</p>
<p>재검증 시간은 남은 행·관계 검사와 증명 갱신 준비, 메모리 인덱스 반영을 포함한다. 디스크 동기화와 작성자 대기는 처리량에 포함한다. 재시작은 새 프로세스에서 DB 열기까지 측정했으며 OS 파일 캐시를 비우지 않았다. 통합 재시작 시간은 도메인별 평균을 낸 뒤 회차 중앙값을 구했다.</p>
<p>측정된 데이터와 로컬 DB 파일을 신뢰하는 조건에서만 유효하다. 저장한 판정은 외부에 제출하는 독립적인 수학 증명서로 사용할 수 없다.</p>
<p id="env"></p>
</footer></main>
<script>
const data=__DATA__,$=id=>document.getElementById(id)
const labels={reservation:'예약',hr:'인사',health:'의료',logistics:'물류',saas:'SaaS'}
const explanation={reservation:'회의실이 다르면 중복 예약 규칙이 성립하고, 이용자가 다르면 이용자 중복 규칙이 성립한다. 같은 그룹에 속한 예약끼리만 비교한다.',hr:'휴가 승인 시 이전 합계에 승인 일수를 더하고, 철회하면 해당 일수를 뺀다. 승인 기간의 중복 검사는 같은 직원으로 제한한다.',health:'처방은 같은 환자의 다른 기록과 비교한다. 방문일을 정정하면 그 방문을 참조하는 처방을 다시 확인한다.',logistics:'기존 방식도 출고와 재고의 변화량이 일치함을 정적으로 증명한다. 합계 재계산을 이미 생략하므로 증명 저장 비용의 영향이 크다.',saas:'문서 이름을 바꿔도 사용량은 변하지 않는다. 폴더별 제목 중복은 다시 검사하고 테넌트별 사용량은 기존 합계를 이용한다.'}
const num=n=>Math.round(n).toLocaleString('ko-KR'),pct=n=>(n>0?'+':'')+n.toFixed(1)+'%'
const span=(a,b,digits)=>a.toFixed(digits)+' → '+b.toFixed(digits)
function put(el,tag,text,cls){
 const child=document.createElement(tag)
 if(text!=null)child.textContent=text
 if(cls)child.className=cls
 el.append(child)
 return child
}
function rows(id){
 const body=$(id).tBodies[0]
 body.replaceChildren()
 return (...items)=>{const r=body.insertRow();return items.map(v=>put(r,'td',v))}
}
let size='3072'
function detail(){
 const d=$('domain').value,p=data.graphs[size][d],r=data.summary[size][d]
 $('scope').textContent='첫 회차 재시작 시 저장된 증명 '+num(p.certificates)+'개를 복구했다. Z3 질의 '+num(p.solver_queries)+'개의 판정을 재사용해 정적 조건 '+p.static_checks+'건을 복원했다.'
 const node=rows('nodes')
 for(const item of p.rules){
  const cells=node(null,null,item.group_by||'전체',num(item.certificates))
  put(cells[0],'code',item.rule)
  for(const [t,fields] of Object.entries(item.inputs))put(cells[1],'div',t+' · '+fields.join(', '))
 }
 $('graph').replaceChildren()
 for(const conclusion of p.derived){
  const card=put($('graph'),'div',null,'proof')
  put(card,'b',conclusion.name)
  put(card,'p',conclusion.requires.join(' + '))
  put(card,'small','마지막 갱신 버전 '+conclusion.last_change)
 }
 $('why').textContent=explanation[d]+' 거래당 비교 후보 행 수는 '+span(r.baseline.candidate_rows,r.reuse.candidate_rows,1)+'개였다.'
 const trial=rows('trials')
 r.baseline.trials.forEach((a,i)=>{
  const b=r.reuse.trials[i]
  trial(i+1,span(a.tps,b.tps,0),span(a.open_ms,b.open_ms,2))
 })
}
function show(n){
 size=n
 for(const b of $('sizes').querySelectorAll('button'))b.setAttribute('aria-pressed',String(b.value===size))
 const result=data.summary[n],all=result.combined
 $('cards').replaceChildren()
 for(const [label,metric,delta,digits,unit] of [
    ['거래당 재검증','verify_us',-all.verify_saved,2,'μs'],
    ['재시작','open_ms',-all.open_saved,2,'ms'],
    ['전체 처리량','tps',all.tps_delta,0,'TPS']]){
   const card=put($('cards'),'section')
   put(card,'h3',label)
   put(card,'div',pct(delta),'big '+((metric==='tps'?delta:-delta)>0?'good':'bad'))
   put(card,'small',span(all.baseline[metric],all.reuse[metric],digits)+' '+unit)
 }
 const line=rows('results'),cost=rows('cost')
 const bound=Math.max(...Object.values(result).map(r=>Math.abs(r.tps_delta)),1)
 for(const [d,r] of Object.entries(result)){
  const a=r.baseline,b=r.reuse,title=labels[d]||'전체'
  const cells=line(title,num(a.tps),num(b.tps),pct(r.tps_delta),r.tps_wins+' / 6',b.retained_pct.toFixed(2)+'%')
  cells[4].className='optional'
  cells[3].className='ratio '+(r.tps_delta>0?'good':'bad')
  const bar=put(put(cells[3],'div',null,'bar'),'span')
  const w=49*Math.abs(r.tps_delta)/bound
  bar.style.width=w+'%'
  bar.style.left=(r.tps_delta<0?50-w:50)+'%'
  bar.style.backgroundColor=r.tps_delta<0?'#cc672c':'#087568'
  if(d!=='combined')cost(title,span(a.verify_us,b.verify_us,2),span(a.open_ms,b.open_ms,2),span(a.kb,b.kb,0))
 }
 $('reuse').textContent='증명 유지율은 매 거래 직전의 행·그룹 증명 중 갱신 없이 남은 비율이다. 같은 증명은 여러 거래에서 반복해서 집계된다. 엔티티별 결론과 전체 결론의 유지율은 '+all.reuse.derived_pct.toFixed(1)+'%였다.'
 detail()
}
for(const n of Object.keys(data.summary)){
 const b=put($('sizes'),'button',num(+n)+'행')
 b.value=n;b.onclick=()=>show(n)
}
const kill=rows('kills')
for(const [d,title] of Object.entries(labels)){
 put($('domain'),'option',title).value=d
 const ver=phase=>'버전 '+data.crashes.find(r=>r.domain===d&&r.phase===phase).audit.revision
 kill(title,ver('staged'),ver('committed'),'일치')
}
$('domain').onchange=detail
$('headline').textContent='5개 도메인 · 4개 에이전트 · '+num(data.commits)+'건 커밋 · '+data.restartCount+'회 재개방 · '+data.crashes.length+'회 강제 종료'
$('env').textContent=Object.values(data.environment).join('  ·  ')
show('3072')
</script></body></html>
"""


def main():
    full = json.loads((ROOT / "rust_proofs.json").read_text())
    data = {k: full[k] for k in ("environment", "summary", "crashes")}
    samples = full["samples"]
    data["commits"] = sum(s["run"]["operations"] for s in samples)
    data["restartCount"] = len(samples)
    data["graphs"] = {n: {} for n in full["summary"]}
    for s in samples:
        if s["round"] == 1 and s["mode"] == "reuse":
            data["graphs"][str(s["groups"] * s["per_group"])][s["domain"]] = s["restart"]["proofs"]
    content = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    (ROOT / "rust_proofs.html").write_text(PAGE.replace("__DATA__", content))


if __name__ == "__main__":
    main()
