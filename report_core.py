"""Render the saved release-build measurements as a self-contained Korean report."""

import json
from pathlib import Path
from statistics import median

root = Path(__file__).resolve().parent / "results"
data = json.loads((root / "core.json").read_text())
data["recovery"] = json.loads((root / "core_recovery.json").read_text())
for case in data["cases"].values():
    for key, samples in case["samples"].items():
        assert len(samples) == data["repeats"]
        assert median(t["rows_per_second"] for t in samples) == case["median_rows_s"][key]
    assert len({t["sha256"] for s in case["samples"].values() for t in s}) == 1
trials = data["recovery"]["crashes"]
assert len(trials) == 20 and all(
    t["mode"] == "race" or t["committed"] == (t["mode"] == "after") for t in trials
)

html = r"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB Core · 영속성과 처리량</title>
<style>
*{box-sizing:border-box}
:root{--ink:#11363e;--soft:#536a71;--line:#d6e3e2;--green:#086e5e;--mint:#d9f2e8;--paper:#f1f6f4;--blue:#6682b1}
body{margin:0;font:15px/1.6 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;background:var(--paper);color:var(--ink);font-variant-numeric:tabular-nums;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:1110px;padding:24px 30px 40px;margin:auto}
header,.line,nav,.legend{display:flex;align-items:center;flex-wrap:wrap;gap:10px;justify-content:space-between}
header{padding-bottom:17px;border-bottom:1px solid #c5d8d5;color:var(--soft);font-size:13px}
header strong{background:var(--ink);color:white;letter-spacing:.08em;padding:5px 10px;margin-right:10px;border-radius:5px}
h1,h2,h3,p{margin:0}h1,h2,h3{line-height:1.38;letter-spacing:-.04em}h1{font-size:clamp(27px,3.6vw,39px);margin:23px 0 8px;text-wrap:balance}h2{font-size:21px}h3{font-size:17px}
small,p,footer{color:var(--soft)}small,footer{font-size:13px}
section{background:white;border:1px solid var(--line);border-radius:15px;padding:22px 25px;margin:17px 0}
#hero{display:grid;grid-template-columns:1fr 1fr 1fr;background:#123a43;color:#fff;border:0;gap:16px}
#hero div+div{padding-left:22px;border-left:1px solid #456369}#hero strong{display:block;font-weight:700;color:#9ceacd;font-size:34px;line-height:1.45;letter-spacing:-.03em}
#hero small{color:#d1e4e4}
.legend{justify-content:start;gap:15px;font-size:13px}
.legend span::before{content:"";display:inline-block;width:10px;height:10px;margin-right:6px;background:var(--blue);border-radius:2px}
.legend span+span::before{background:var(--green)}
button{color:inherit;font:inherit;cursor:pointer;background:white;border-radius:8px;border:1px solid var(--line);padding:6px 11px}
button[aria-pressed=true]{color:white;background:var(--green);border-color:var(--green)}
button:hover{border-color:var(--green)}button:focus-visible,summary:focus-visible{outline:3px solid #e99644;outline-offset:2px}
#chart{margin-top:15px;display:grid;gap:4px}
#chart button{display:grid;grid-template-columns:217px minmax(110px,1fr) 99px 99px 80px;text-align:right;gap:14px;align-items:center;padding:10px 13px;border:1px solid transparent;background:#f5f8f9;font-size:14px}
#chart button:hover,#chart button[aria-pressed=true]{background:#e8f6f1;border-color:var(--green);color:var(--ink)}
#chart b{text-align:left}#chart strong{color:var(--green);font-size:16px}
#chart span:nth-child(3){color:#486693}#chart span:nth-child(4){font-weight:650;color:var(--green)}
.bar{display:grid;gap:4px}.bar i{border-radius:1px 4px 4px 1px;height:7px;background:var(--blue)}.bar i+i{background:var(--green)}
.note{font-size:13px;margin-top:10px}
.panel{padding:16px 18px;background:var(--paper);border-radius:10px;margin-top:14px;font-size:14px}
.panel p{margin-top:6px}
#caseStats{color:var(--green);font-weight:600}nav{justify-content:start;gap:6px;font-size:13px}
table{width:100%;border-collapse:collapse;text-align:right;font-size:14px;margin-top:8px}td,th{padding:6px 9px;border-bottom:1px solid var(--line)}
th:first-child,td:first-child{text-align:left}th{font-size:13px}summary{cursor:pointer;font-size:14px;font-weight:600;color:var(--green)}details{margin-top:12px}
#crashes{display:grid;grid-template-columns:repeat(20,1fr);gap:5px;margin:14px 0}
#crashes button{padding:7px 0;font-size:13px;border-radius:5px;background:#e3eafa;color:#38588b;border-color:transparent}
#crashes .post{color:#08624d;background:#c6eddd}
#crashes button[aria-pressed=true],#crashes button:hover{box-shadow:inset 0 0 0 2px var(--ink)}
#fingerprint{font:12px/1.6 ui-monospace,monospace;color:var(--soft);margin-top:7px}
@media(max-width:780px){
 main{padding:16px 12px 30px}header{font-size:12px}section{padding:16px 13px}h2{font-size:19px}
 #hero{grid-template-columns:1fr 1fr;gap:10px;font-size:14px}#hero div:first-child{grid-column:1/-1;padding-bottom:7px;border-bottom:1px solid #456369}#hero div:nth-child(2){padding-left:0;border-left:0}#hero div+div{padding-left:10px}#hero strong{font-size:25px}#hero small{font-size:12px}
 #chart button{grid-template-columns:1fr 1fr auto;padding:8px;gap:2px 8px;font-size:13px}
 #chart b{grid-column:1/3}.bar{grid-row:3;grid-column:1/-1;margin-top:5px;gap:2px}.bar i{height:5px}
 #chart strong{grid-column:3;grid-row:1}#chart button span:nth-child(3),#chart button span:nth-child(4){text-align:left;grid-column:span 1}
 #crashes{grid-template-columns:repeat(10,1fr)}.panel{padding:13px}td,th{padding:5px 3px;font-size:12px}
}
</style></head><body><main>
<header><span><strong>VDB</strong>독립형 DB 코어</span><span id="build"></span></header>
<h1>강제 종료 후 복구와 디스크 처리량</h1>
<p>같은 계좌 데이터를 Python 파일 DB와 Rust 코어에 기록한 뒤 새 프로세스에서 모든 행과 버전을 대조했습니다.</p>
<section id="hero"></section>
<section>
<div class="line"><h2>작업별 처리량</h2><div class="legend"><span>Python · JSON 스냅샷</span><span>Rust · redb</span></div></div>
<div id="chart"></div>
<p class="note">단위는 초당 처리한 행 수입니다. 각 줄에서 더 빠른 쪽을 100%로 놓고 막대 길이를 비교했습니다. 기준 행 수와 커밋 단위는 작업마다 다릅니다.</p>
<div class="panel" aria-live="polite">
<div class="line"><h3 id="caseName"></h3><span id="caseStats"></span></div>
<p id="why"></p><p id="counts"></p>
<details id="samples"><summary>회차별 처리량과 재시작 시간</summary>
<table><thead><tr><th>회차</th><th>Python<br>행/초</th><th>Rust<br>행/초</th><th>Python<br>재시작 ms</th><th>Rust<br>재시작 ms</th></tr></thead><tbody id="raw"></tbody></table>
<p class="note">재시작은 프로세스 시작부터 첫 메타데이터 응답까지입니다. Python 모듈 로딩과 스키마 컴파일, Rust 파일 무결성 검사도 각각 포함합니다.</p>
</details></div>
</section>
<section>
<div class="line"><h2>강제 종료 20회 복구 내역</h2><div class="legend"><span>이전 상태</span><span>새 상태</span></div></div>
<p id="breakdown" class="note"></p><div id="crashes"></div>
<div class="panel" aria-live="polite"><h3 id="stage"></h3><p id="outcome"></p><div id="fingerprint"></div></div>
<p class="note">한 트랜잭션에서 출고 500건을 추가하고 재고를 500번 갱신했습니다. 매번 다시 열어 별도로 계산한 모든 행과 품목별 합계, 참조와 버전을 대조했습니다. SIGKILL 실험이며 전원 차단이나 저장 장치 고장은 재현하지 않았습니다.</p>
</section>
<section>
<h2>재시작한 샘플 DB</h2><p class="note" id="sample"></p>
<p class="note">이 샘플은 계좌 처리량 실험과 별개입니다. 초기 수량이 가용 수량과 출고량의 합인지, 품목마다 출고 기록의 합계가 재고 테이블의 출고량과 같은지 검사합니다.</p>
</section>
<footer id="method"></footer>
</main><script>
const D=__REPORT__, R=D.recovery, $=id=>document.getElementById(id), txt=(id,x)=>$(id).textContent=x
const fmt=v=>v.toLocaleString('ko-KR',{maximumFractionDigits:1})
const labels={single:'한 행씩 추가 · 빈 DB',append:'한 행씩 추가 · 초기 5천 행',batch:'100행씩 묶어서 추가',bulk:'1만 행 한 번에 추가',update:'기본 키로 한 행 갱신',get:'기본 키로 한 행 조회',records:'1만 행 전체 조회'}
const info={
single:'빈 파일에서 시작해 한 행마다 저장했습니다. 두 DB 모두 각 커밋이 끝난 뒤 다음 요청을 보냈습니다.',
append:'Python은 변경할 때 기존 데이터까지 JSON 파일로 다시 씁니다. Rust는 redb에서 변경된 키와 관련 페이지를 갱신합니다.',
batch:'한 커밋에 100행씩 넣어 디스크 동기화 비용을 여러 행이 나누어 부담합니다.',
bulk:'모든 행을 한 번에 넣어 커밋은 한 번만 수행합니다. 입력 해석과 필드 및 행 조건 검사 시간이 포함됩니다.',
update:'Python은 준비한 조건식으로 대상 행을 찾고 스냅샷을 교체합니다. Rust는 기본 키로 찾아 변경한 값을 기록합니다.',
get:'Python은 준비한 조건식으로 5천 행을 검사합니다. Rust는 redb 기본 키를 바로 조회합니다. 접근 경로의 차이가 반영됩니다.',
records:'행 전체를 읽어 JSON으로 반환합니다. Python은 메모리에 적재한 행을 순회하고 Rust는 redb의 일관된 스냅샷에서 읽습니다.'}
const mark=(id,key)=>{for(const b of $(id).children)b.setAttribute('aria-pressed',String(b.dataset.key===String(key)))}
function add(id,key,fn){
 const b=document.createElement('button');b.dataset.key=key;b.onclick=()=>fn(key);$(id).append(b);return b
}
txt('build','Rust · redb '+D.redb+'  /  Python '+D.python)
$('hero').innerHTML=[['강제 종료 후 무결성 확인','20 / 20회','부분 커밋 0건'],['100행씩 저장한 처리량',D.cases.batch.speedup.toFixed(2)+'배','초당 '+fmt(D.cases.batch.median_rows_s.rust)+'행'],['한 행 갱신 처리량',D.cases.update.speedup.toFixed(2)+'배','초기 데이터 5천 행']].map(([l,v,n])=>'<div>'+l+'<strong>'+v+'</strong><small>'+n+'</small></div>').join('')
function focusCase(k){
 mark('chart',k);const c=D.cases[k],r=c.samples.rust,p=c.samples.python
 txt('caseName',labels[k]);txt('why',info[k])
 txt('caseStats',fmt(c.requests)+'회 요청 × '+fmt(c.batch)+'행')
 txt('counts','재시작 후 '+fmt(r[0].rows)+'행 일치 · 버전 '+r[0].revision+' · 첫 회 파일 크기 '+fmt(p[0].bytes/1024)+' KiB → '+fmt(r[0].bytes/1024)+' KiB')
 $('raw').innerHTML=p.map((a,i)=>'<tr>'+[i+1,fmt(a.rows_per_second),fmt(r[i].rows_per_second),fmt(a.reopen_ns/1e6),fmt(r[i].reopen_ns/1e6)].map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')
}
for(const [k,c] of Object.entries(D.cases)){
 const v=c.median_rows_s,m=Math.max(v.python,v.rust)
 add('chart',k,focusCase).innerHTML='<b>'+labels[k]+'</b><span class="bar"><i style="width:'+100*v.python/m+'%"></i><i style="width:'+100*v.rust/m+'%"></i></span><span>'+fmt(v.python)+'</span><span>'+fmt(v.rust)+'</span><strong>'+c.speedup.toFixed(2)+'배</strong>'
}
focusCase('batch')
const modes={before:'커밋 요청 전',after:'커밋 성공 응답 직후',race:'커밋 요청 후 응답 미확인'}
function crash(i){
 mark('crashes',i);const trial=R.crashes[i],a=trial.audit
 txt('stage',(i+1)+'회차 · '+modes[trial.mode]+(trial.mode==='race'?' · 대기 설정 '+trial.delay_ms+' ms':''))
 txt('outcome',(trial.committed?'새 상태':'이전 상태')+' 복구 · 버전 '+a.revision+' · 재고 '+fmt(a.rows.Stock)+'행 · 출고 '+fmt(a.rows.Shipment)+'행 · 참조 '+fmt(a.references)+'건')
 txt('fingerprint','SHA-256  '+a.sha256)
}
R.crashes.forEach((t,i)=>{const b=add('crashes',i,crash);b.textContent=i+1;b.className=t.committed?'post':'';b.title=modes[t.mode]})
const applied=R.crashes.filter(t=>t.mode==='race'&&t.committed).length
txt('breakdown','커밋 요청 전 5회는 전부 이전 상태, 성공 응답 직후 5회는 전부 새 상태였습니다. 응답을 확인하지 않은 10회 중 '+applied+'회는 새 상태, '+(10-applied)+'회는 이전 상태였습니다.')
crash(10)
const ex=R.example
txt('sample','재고 '+fmt(ex.audit.rows.Stock)+'행과 출고 '+fmt(ex.audit.rows.Shipment)+'행을 저장했습니다. 초기 '+fmt(ex.initial)+'개 = 가용 '+fmt(ex.available)+'개 + 출고 '+fmt(ex.dispatched)+'개')
txt('method','동일한 로컬 파일 시스템에서 각 작업을 '+D.repeats+'번 교대로 실행한 중앙값입니다. JSONL 요청부터 응답 수신까지 측정했습니다. 시작과 초기 적재, 사후 대조를 제외했습니다. Python의 파일·디렉터리 동기화와 redb의 Immediate 커밋을 사용했습니다. 파일 구조와 접근 경로가 다르므로 수치를 언어 자체의 성능 차이로 해석할 수 없습니다.')
</script></body></html>"""
encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
(root / "core.html").write_text(html.replace("__REPORT__", encoded))
