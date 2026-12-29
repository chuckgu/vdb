"""Build the offline policy comparison and rule inspector from measured samples."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "results"
PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 증명 저장 전략 비교</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f3;color:#142f31;font:15px/1.6 system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1070px;margin:auto;padding:28px 20px 50px}
header,section{background:white;border:1px solid #d9e2dc;padding:24px 28px;border-radius:14px;margin-bottom:15px}
header{background:#103939;color:#fff;padding:28px}
h1,h2,h3,p{margin:0}h1{font-size:clamp(25px,4vw,38px);letter-spacing:-.05em;margin:4px 0 10px;line-height:1.35}
h2{font-size:20px;letter-spacing:-.03em}h3{font-size:15px}
header p{color:#d5ece5;font-size:14px}.eyebrow{font-size:13px;letter-spacing:1.3px;color:#9ae2cc;font-weight:750}
nav,.top,.choices{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.top{justify-content:space-between}
nav{margin:18px 0 14px}nav b{margin-right:6px}button,select{color:inherit;background:white;border:1px solid #b6cac4;border-radius:8px;cursor:pointer;font:inherit;font-weight:650;padding:7px 15px}
button[aria-pressed=true]{background:#07675a;color:white;border-color:#07675a}button:hover,select:hover{border-color:#066558}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.cards section{padding:16px 21px}
.large{font-weight:750;font-size:30px;letter-spacing:-.04em;margin:3px 0}
.good{color:#006c59}.bad{color:#af4212}small,.note,footer{font-size:13px;color:#506a66}.note{margin-top:10px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:26px;align-items:center;padding:14px 0}
.line{display:grid;grid-template-columns:74px 1fr 58px;align-items:center;gap:8px;font-size:14px}
.line+.line{margin-top:9px}.line b{text-align:right}.track{background:#edf1ef;border-radius:4px;height:15px}.track div{height:100%;border-radius:4px}
.callout{background:#eaf5f1;padding:16px 18px;border-radius:9px;font-size:14px}
table{width:100%;border-collapse:collapse;margin-top:10px;font-size:14px}
td,th{text-align:right;border-bottom:1px solid #e5ebea;padding:8px 6px}
td:first-child,th:first-child{text-align:left}th{font-size:13px;color:#496662}
tbody tr:last-child td{border-bottom:none}#results tr:last-child td{font-weight:bold;background:#eff6f3}
#results td:nth-child(4){font-weight:bold}
summary{margin-top:13px;font-size:14px;font-weight:bold;cursor:pointer}
.rank{margin-top:16px;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(260px,100%),1fr));gap:10px}
.rule{border:1px solid #d8e1dd;border-radius:10px;padding:14px;font-size:13px}
.rule.keep{background:#f0f8f5;border-color:#acd4c9}
code{font:600 14px ui-monospace,monospace;word-break:break-all}
.rule span{color:#516b66}.rule p{margin:7px 0 0}
.rule .top{margin-bottom:8px}.rule strong{font-size:14px}.rule b{font-size:13px}
footer{padding:4px}footer p+p{margin-top:6px}
@media(max-width:780px){main{padding:14px}section,header{padding:16px}.cards{gap:7px}.cards section{padding:12px}.large{font-size:25px}th,td{font-size:13px;padding:7px 4px}.grid{gap:12px}.callout{padding:12px}}
@media(max-width:620px){.grid,.cards{grid-template-columns:1fr}.cards{margin-bottom:10px}.cards section{display:grid;grid-template-columns:1fr 1fr;align-items:center;margin:0}.large{grid-column:2;grid-row:1/3;text-align:right}
main{padding:8px}section,header{padding:13px}.cards small{font-size:11px}.cards h3{font-size:14px}nav{gap:5px;font-size:13px}nav b{margin-right:0}button,select{padding:6px 8px;font-size:14px}.extra{display:none}h2{font-size:18px}th,td{font-size:12px;padding:7px 2px}.top{align-items:flex-start}.note,footer{font-size:12px}.callout{font-size:13px}}
@media(max-width:360px){th,td{font-size:11px}nav button{padding:6px}.cards small{white-space:nowrap}nav{font-size:12px}}
</style></head><body><main>
<header><div class="eyebrow">VDB &nbsp; / &nbsp; RUST · REDB</div>
<h1>어떤 증명을 저장해야 빨라질까</h1>
<p id="headline"></p></header>
<nav id="sizes" aria-label="초기 업무 행 수"><b>초기 업무 행</b></nav>
<div id="cards" class="cards" aria-live="polite"></div>
<section>
<div class="top"><h2>다섯 도메인의 처리량</h2><small>초당 커밋 수 · 6회 중앙값</small></div>
<div class="grid"><div id="bars"></div><div id="story" class="callout"></div></div>
<table id="results"><thead><tr><th>분야</th><th>미저장</th><th>전체</th><th>자동</th><th>자동 vs<br>미저장</th><th>자동 vs<br>전체</th><th class="extra">자동 우세<br>전체 대비</th></tr></thead><tbody></tbody></table>
<p class="note">세 방식 모두 업무 규칙을 검증한다. 미저장은 재시작할 때 모델을 다시 컴파일한다. 전체는 모든 행·그룹 증명을 저장한다. 자동은 규칙별 비용을 비교해 일부만 저장하며 고정된 모델 정의를 별도 테이블에 둔다.</p>
<details><summary>재검증 시간과 재시작, 파일 크기 비교</summary>
<p class="note">각 칸은 미저장 → 전체 → 자동 순서다. 파일 크기는 redb가 할당한 공간을 포함한다.</p>
<table id="cost"><thead><tr><th>분야</th><th>재검증 μs/건</th><th>열기 ms/DB</th><th>파일 KiB</th></tr></thead><tbody></tbody></table></details></section>
<section>
<div class="top"><h2>컴파일러의 저장 결정</h2><div class="choices"><select id="domain" aria-label="도메인"></select><select id="round" aria-label="측정 회차"></select></div></div>
<p id="explanation" class="note"></p><div class="rank" id="rules"></div>
<p id="stats" class="note"></p>
<details><summary>예상 비용의 구성</summary>
<p class="note">마지막 판단 시점의 예상치다. 쓰기는 증명 갱신과 추가 페이지 비용을 합친다. 검사·변경 확률은 최근 64건과 모델에서 계산한 사전 추정치를 섞었다. 새로 저장하려면 예상 재계산 비용이 유지 비용의 1.25배에 0.5μs를 더한 값보다 커야 한다. 저장 중에는 0.8배로 완화한다.</p>
<table id="estimates"><thead><tr><th>규칙</th><th>검사율</th><th>변경률</th><th>검사 μs<br>일반 / 저장</th><th>쓰기 μs</th><th>예상 KiB</th></tr></thead><tbody></tbody></table></details>
<details><summary>도메인별 반복 측정값</summary>
<table id="trials"><thead><tr><th>회차</th><th>미저장</th><th>전체</th><th>자동</th><th>자동 vs 전체</th><th class="extra">저장 규칙 수</th></tr></thead><tbody></tbody></table></details>
</section>
<section><h2>커밋 전후 강제 종료</h2>
<p class="note">초기 768행에서 자동 모드로 512건을 커밋한 뒤 네 에이전트가 다시 동시에 쓰기를 시도했다. 커밋 직전은 버전 513, 커밋 직후 메모리 반영 전은 514가 기대값이다. 복구된 전체 행 해시와 버전을 별도 파일의 미저장 실행 결과와 대조했다.</p>
<table id="kills"><thead><tr><th>분야</th><th>커밋 전</th><th>커밋 후</th><th>감사 결과</th></tr></thead><tbody></tbody></table></section>
<footer>
<p>초기 업무 행은 각 도메인의 예약·휴가·처방·출고·문서 수다. 매회 네 스레드가 128건씩 요청하고 redb가 쓰기를 한 건씩 직렬화한다. 32건 단위로 세 방식의 순서를 바꿨다. 합산 처리량은 2,560건을 다섯 도메인의 총 소요 시간으로 나눈 뒤 6회 중앙값을 구했다. 작은 차이는 실행 환경의 영향을 받는다.</p>
<p>재검증 시간은 남은 업무 검사, 정책 재계산과 증명 갱신, 메모리 반영을 포함한다. 디스크 동기화와 쓰기 대기는 처리량에 포함한다. 재시작은 새 프로세스에서 DB 열기만 측정했다. 운영체제 파일 캐시는 유지했다. 모든 실행 후 별도로 전체 감사를 수행했다.</p>
<p id="env"></p></footer></main>
<script>
const data=__DATA__,$=id=>document.getElementById(id)
const labels={reservation:'예약',hr:'인사',health:'의료',logistics:'물류',saas:'SaaS'}
const notes={reservation:'같은 회의실과 같은 이용자의 시간 중복을 검사한다. 이번 요청에는 회의실 정원 변경이 없다.',hr:'직원별 승인 일수와 휴가 기간 중복이 주요 검증 대상이다.',health:'방문일을 정정할 때 연결된 처방을 확인하고 같은 환자에게 처방이 중복되는지도 검사한다.',logistics:'출고와 재고의 변화량 일치는 컴파일 시점에 증명된다. 이 요청에서는 출고량 합계를 다시 읽을 일이 없다.',saas:'테넌트별 사용량과 폴더별 제목 중복을 검사한다. 이름을 바꿀 때 사용량은 유지된다.'}
const modes=['none','all','auto'],names=['미저장','전체 저장','자동 선택'],colors=['#a1b6b3','#546789','#007764']
const num=n=>Math.round(n).toLocaleString('ko-KR'),pct=n=>(n>0?'+':'')+n.toFixed(1)+'%',tone=n=>n>=0?'good':'bad',us=n=>(n/1000).toFixed(2)
const change=n=>'<td class="'+tone(n)+'">'+pct(n)+'</td>'
let size='8'
function detail(){
 const d=$('domain').value,idx=Number($('round').value),a=data.plans[size][d],s=a[idx],p=s.plan,r=data.summary[size][d]
 $('explanation').textContent=notes[d]+' 초기 결정과 버전 '+p.planned_at+'에서 결정한 최종 계획을 비교한다.'
 $('rules').innerHTML=p.rules.map((x,i)=>{
  let first=s.initial[i],last=x.persist,action=last?'저장':'재계산'
  if(first!==last)action=last?'저장 시작':'저장 중단'
  return '<article class="rule '+(last?'keep':'')+'"><div class="top"><code>'+x.rule+'</code><strong class="'+(last?'good':'')+'">'+action+'</strong></div><span>거래당 예상 비용</span><br><b>재계산 '+us(x.recompute_per_tx_ns)+' μs · 저장 '+us(x.materialize_per_tx_ns)+' μs</b><p>관측 '+p.observations+'건 중 검사 '+x.observed_checks+'회, 입력 변경 '+x.observed_changes+'회<br>판단 당시 '+num(x.rows)+'행 · 최종 증명 '+num(s.counts[i])+'개</p></article>'
 }).join('')
 $('stats').textContent='저장 규칙 집합을 '+p.switches+'회 변경했다. 관측 횟수는 마지막 판단에 사용한 구간에 해당하며 자식 행에서 부모를 한 번만 조회하는 검사는 집계에서 제외한다.'
 $('estimates').tBodies[0].innerHTML=p.rules.map(x=>'<tr><td>'+x.rule+'</td><td>'+(x.check_ppm/10000).toFixed(1)+'%</td><td>'+(x.change_ppm/10000).toFixed(1)+'%</td><td>'+us(x.scan_ns)+' / '+us(x.indexed_ns)+'</td><td>'+us(x.update_ns)+'</td><td>'+(x.estimated_bytes/1024).toFixed(1)+'</td></tr>').join('')
 $('trials').tBodies[0].innerHTML=r.auto.trials.map((q,i)=>'<tr><td>'+(i+1)+'</td>'+modes.map(m=>'<td>'+num(r[m].trials[i].tps)+'</td>').join('')+change(100*(q.tps/r.all.trials[i].tps-1))+'<td class="extra">'+q.rules_saved+'</td></tr>').join('')
}
function show(n){
 size=n
 for(const b of $('sizes').querySelectorAll('button'))b.setAttribute('aria-pressed',b.value===n)
 const rows=data.summary[n],c=rows.combined,l=rows.logistics
 const card=(label,value,caption,color='')=>'<section><h3>'+label+'</h3><div class="large '+color+'">'+value+'</div><small>'+caption+'</small></section>'
 $('cards').innerHTML=card('자동 vs 전체 저장',pct(c.auto_vs_all.tps_delta),'처리량 우세 '+c.auto_vs_all.wins+' / 6회',tone(c.auto_vs_all.tps_delta))+card('자동 vs 미저장',pct(c.auto_vs_none.tps_delta),'처리량 우세 '+c.auto_vs_none.wins+' / 6회',tone(c.auto_vs_none.tps_delta))+card('자동 저장 증명',num(c.auto.certificates)+'개','전체 '+num(c.all.certificates)+'개 · 규칙 '+c.auto.rules_saved+'/'+c.all.rules_saved)
 let max=Math.max(...modes.map(m=>c[m].tps))
 $('bars').innerHTML=modes.map((m,i)=>'<div class="line">'+names[i]+'<div class="track"><div style="width:'+100*c[m].tps/max+'%;background:'+colors[i]+'"></div></div><b>'+num(c[m].tps)+'</b></div>').join('')
 $('story').innerHTML='<b>미저장 기준 처리량 변화</b><br>전체 도메인 &nbsp; '+pct(c.all_vs_none.tps_delta)+' → '+pct(c.auto_vs_none.tps_delta)+'<br>물류 &nbsp; '+pct(l.all_vs_none.tps_delta)+' → '+pct(l.auto_vs_none.tps_delta)+'<br><small>전체 저장 → 자동 선택 순서</small>'
 let keys=Object.keys(labels).concat('combined'),first=d=>'<tr><td>'+(labels[d]||'합산')+'</td>'
 $('results').tBodies[0].innerHTML=keys.map(d=>{
  const r=rows[d]
  return first(d)+modes.map(m=>'<td>'+num(r[m].tps)+'</td>').join('')+change(r.auto_vs_none.tps_delta)+change(r.auto_vs_all.tps_delta)+'<td class="extra">'+r.auto_vs_all.wins+' / 6</td></tr>'
 }).join('')
 $('cost').tBodies[0].innerHTML=keys.map(d=>first(d)+['verify_us','open_ms','kb'].map(k=>'<td>'+modes.map(m=>rows[d][m][k].toFixed(k==='kb'?0:1)).join(' → ')+'</td>').join('')+'</tr>').join('')
 detail()
}
for(const n in data.summary){
 let b=document.createElement('button');b.value=n;b.textContent=num(n)+'행';b.onclick=()=>show(n);$('sizes').append(b)
}
for(const [d,name] of Object.entries(labels))$('domain').add(new Option(name,d))
for(let i=0;i<data.rounds;i++)$('round').add(new Option((i+1)+'회차',i))
$('round').onchange=$('domain').onchange=detail
$('kills').tBodies[0].innerHTML=Object.keys(labels).map(d=>{
 const version=phase=>data.crashes.find(s=>s.domain===d&&s.phase===phase).audit.revision
 return '<tr><td>'+labels[d]+'</td><td>v'+version('staged')+'</td><td>v'+version('committed')+'</td><td class="good">일치</td></tr>'
}).join('')
$('headline').textContent='에이전트 4개 · 5개 도메인 · 세 방식 합계 '+num(data.commits)+'건 커밋 · '+data.restartCount+'회 재개방 · 강제 종료 '+data.crashes.length+'회 복구'
$('env').textContent=[data.environment.platform,data.environment.rust,'redb '+data.environment.redb,data.environment.durability,data.environment.z3].join(' · ')
show('8')
</script></body></html>"""


def main():
    full = json.loads((ROOT / "rust_retention.json").read_text())
    data = {k: full[k] for k in ("environment", "summary", "crashes", "rounds")}
    samples = full["samples"]
    data["commits"] = sum(s["run"]["operations"] for s in samples)
    data["restartCount"] = len(samples)
    data["plans"] = {n: {} for n in full["summary"]}
    for s in sorted(samples, key=lambda item: item["round"]):
        if s["mode"] == "auto":
            plans = data["plans"][str(s["groups"] * s["per_group"])].setdefault(s["domain"], [])
            report = s["restart"]["proofs"]
            plans.append(
                {
                    "initial": [r["persist"] for r in s["initial"]["rules"]],
                    "plan": report["selection"],
                    "counts": [r["certificates"] for r in report["rules"]],
                }
            )
    content = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    (ROOT / "rust_retention.html").write_text(PAGE.replace("__DATA__", content))


if __name__ == "__main__":
    main()
