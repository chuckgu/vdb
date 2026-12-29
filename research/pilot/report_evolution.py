"""Self-contained comparison of validation work at each ontology boundary."""
from pathlib import Path
import json

from bench_evolution import check

out = Path(__file__).resolve().parent / "results"
data = json.loads((out/"evolution.json").read_text())
check(data)
names = [
    ("준비금 여유 200원 의무화", "기존 관찰 조건이 이미 참이다. 필수 조건으로 바꾸면서 현재 합계와 판정을 재사용했다."),
    ("준비금 여유 400원 의무화", "이름은 cushion으로 같지만 임계값이 달라졌다. 저장한 합계로 비교한 결과 160원이 부족해 거절했다."),
    ("준비금 여유 100원으로 완화", "여유액이 200원 이상이면 반드시 100원 이상이다. 200원 조건은 다시 관찰용으로 남긴다."),
    ("준비금 항목별 상한 추가", "준비금 행의 금액 범위만 좁아졌다. 계좌와 고객은 건너뛰고 준비금 1,000행을 검증했다."),
    ("보증 개념과 참조 추가", "보증 64건을 추가하고 각 보증이 가리키는 준비금 항목을 확인했다. 새로 필요한 합계는 보증액뿐이다."),
    ("보류액 합계 관찰", "계좌의 보류액을 합산한 적이 없어 처음 한 번 전부 읽었다. 기존 잔액 합계와 행 검증 결과는 재사용했다."),
    ("계좌별 보류액 상한 19원", "계좌별 조건은 보류액 합계만으로 확인할 수 없다. 전체 계좌를 검사해 모두 19원 이하임을 확인했다."),
    ("계좌별 보류액 상한 10원", "11번 계좌의 보류액이 11원이다. 두 방식 모두 첫 위반에서 검사를 멈추고 기존 19원 규칙을 유지했다."),
    ("계좌별 보류액 상한 99원", "기존 19원 상한이 새 99원 상한을 보장한다. 계좌를 읽지 않고 모든 행의 유효성을 인정했다."),
    ("준비금 여유 200원 재요청", "첫 회차와 같은 제안이다. 이번에는 기존 관찰 조건이 거짓이다. 현재 여유액 140원을 근거로 전환을 막았다.")
]
for r, (title, why) in zip(data["rounds"], names):
    r["title"], r["why"] = title, why
    r["trials"] = {k: {**v["report"]["work"], "elapsed_ns": v["elapsed_ns"],
                       "validation_ns": v["report"]["validation_ns"]} for k,v in r["trials"].items()}
    r["live"] = r["live"]["report"]
data.pop("history")
html = r"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VDB · 온톨로지 변경 검증</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f5f0;color:#17283a;font:15px/1.65 system-ui,"Noto Sans CJK KR",sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
:root{--line:#dce1e4;--teal:#006d5b;--ink:#192e43;--muted:#56677a;--blue:#414fac}
main{max-width:1130px;margin:auto;padding:22px 28px 60px}h1,h2,h3,p{margin:0}p,small{color:var(--muted)}header,.row,.title{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
header{font-weight:700;font-size:13px;padding:0 0 16px;border-bottom:1px solid #c1cbd2}
header span{font:bold 16px monospace;letter-spacing:1.2px}header i{color:var(--teal);font-style:normal}
h1{font-size:clamp(28px,4vw,46px);letter-spacing:-.055em;line-height:1.28;margin:28px 0 8px}
h2{font-size:22px;letter-spacing:-.03em}h3{font-size:17px}small{font-size:13px}
.headline{background:#192e43;color:white;display:grid;grid-template-columns:repeat(4,1fr);border-radius:16px;padding:22px 0;margin:22px 0 32px}
.headline div{border-right:1px solid #415265;padding:0 22px}.headline div:last-child{border:0}
.headline strong{font-size:clamp(20px,2.6vw,30px);display:block;line-height:1.45}.headline div:first-child strong{color:#9aedd2}
.headline small{color:#c9d5e1}section{margin-top:28px}.box{border:1px solid var(--line);background:#fff;border-radius:14px;padding:20px;min-width:0}
.split{display:grid;grid-template-columns:minmax(305px,0.94fr) minmax(0,1.7fr);gap:16px;margin-top:14px}
button{font:inherit;font-size:14px;color:inherit;background:#fff;border:1px solid var(--line);border-radius:9px;padding:8px 12px;cursor:pointer;text-align:left}
button:focus-visible{outline:3px solid var(--blue);outline-offset:2px}button:hover{border-color:var(--teal)}
nav{display:grid;gap:6px;align-content:start}nav button{display:grid;align-items:center;grid-template-columns:22px 1fr auto;gap:10px;min-height:46px}
nav button[aria-pressed=true]{background:#eaf6f0;border-color:var(--teal);box-shadow:inset 3px 0 var(--teal);font-weight:650}
nav span:first-child{font:13px monospace;color:var(--muted)}.tag{font-size:12px;font-weight:650;padding:2px 8px;border-radius:5px;white-space:nowrap;display:inline-block}
.ok{background:#d4f3e6;color:#006344}.no{background:#fee4d8;color:#963720}
#case{font-size:21px;letter-spacing:-.03em;margin:8px 0 4px}
#reason{min-height:52px}.stripe{margin:18px 0;padding:14px 0;border-block:1px solid var(--line);display:grid;gap:10px;grid-template-columns:repeat(3,1fr)}
.stripe strong{display:block;font-size:20px}.sectionLabel{color:var(--blue);font-size:13px;font-weight:bold}
#timing{display:flex;gap:5px;flex-wrap:wrap}#timing button{font-size:13px;padding:4px 9px}#timing [aria-pressed=true]{background:var(--ink);color:white;border-color:var(--ink)}
.metric{display:grid;grid-template-columns:80px 1fr 92px;align-items:center;gap:10px;font-size:13px;margin:12px 0}
.metric b{text-align:right}.rail{height:12px;border-radius:4px;background:#edf1f3}.rail i{height:100%;display:block;background:#8092a7;border-radius:4px;min-width:1px}.rail .green{background:var(--teal)}
#proofs{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}#proofs span{font-size:12px;border-radius:5px;padding:3px 7px;background:#f1f3f6}
#proofs .reuse{color:var(--teal);background:#e8f6f1}#proofs .calc{color:var(--blue);background:#ebedfe}
#proofs .negative{color:#943b29;background:#fcece4}
table{border-collapse:collapse;width:100%;font-size:14px;text-align:right}td,th{padding:10px 6px;border-bottom:1px solid var(--line)}
td:first-child,th:first-child{text-align:left}th{color:var(--muted);font-weight:500}td:last-child{color:var(--teal);font-weight:650}
aside{font-size:13px;color:var(--muted);margin-top:12px}footer{border-top:1px solid #bdcbd3;margin-top:24px;padding-top:14px;font-size:14px}
@media(max-width:850px){.split{grid-template-columns:1fr}nav{grid-template-columns:repeat(2,minmax(0,1fr))}.headline{grid-template-columns:repeat(2,1fr);row-gap:16px}.headline div:nth-child(2){border:none}}
@media(max-width:560px){main{padding:16px 12px 32px}.headline{padding:16px 0}.headline div{padding:0 10px}.headline small{font-size:12px}
nav button{font-size:12px;padding:6px;grid-template-columns:16px 1fr;gap:3px}nav .tag{grid-column:2;justify-self:start;font-size:11px;padding:0 6px}
.box{padding:13px}.stripe{gap:5px}.stripe strong{font-size:16px}.stripe small{font-size:12px}.metric{gap:5px;grid-template-columns:70px 1fr 86px}
h2{font-size:20px}td,th{font-size:12px;padding:8px 3px}td:first-child{max-width:90px}.title small{font-size:12px}}
</style>
<main>
<header><span>VDB <i>/</i> EVOLUTION</span><small>온톨로지 변경 실험</small></header>
<h1>규칙이 바뀌면 어디까지 다시 검증할까?</h1>
<p id="lead"></p>
<div class="headline">
<div><small>컴파일 포함 검증 시간 감소</small><strong id="reduction"></strong></div>
<div><small>전체 방식과 판정 일치</small><strong>10 / 10건</strong></div>
<div><small>정책 전환 · 거절</small><strong>7건 · 3건</strong></div>
<div><small>최종 계좌 총액</small><strong id="money"></strong></div>
</div>
<div class="title"><h2>변경 요청별 검증 기록</h2><small>회차를 선택해 판정 근거와 비용을 확인하세요.</small></div>
<div class="split">
<nav id="steps" aria-label="변경 회차"></nav>
<div class="box" aria-live="polite">
<div class="row"><span class="sectionLabel" id="version"></span><small id="revision"></small></div>
<h3 id="case"></h3>
<p id="reason"></p>
<div class="stripe">
<div><small>기존 행 검사</small><strong id="rows"></strong></div>
<div><small>합산한 행</small><strong id="sums"></strong></div>
<div><small>참조 검사</small><strong id="refs"></strong></div>
</div>
<div class="row"><b>검증 시간</b><div id="timing"><button aria-pressed="true">컴파일 포함</button><button aria-pressed="false">데이터 검사만</button></div></div>
<div class="metric">전체 검사<div class="rail"><i id="fullBar"></i></div><b id="fullTime"></b></div>
<div class="metric">증명 재사용<div class="rail"><i id="incBar" class="green"></i></div><b id="incTime"></b></div>
<small id="baseline"></small>
<div style="margin-top:18px"><b>변경 후보의 합계 조건</b>　<small id="retained"></small></div>
<div id="proofs"></div>
</div>
</div>
<aside>행 검사와 합계 읽기는 별개 작업이다. 거절된 후보의 판정은 현재 증명에 반영되지 않는다. 색상 막대는 각 회차 안에서 긴 시간을 기준으로 표시했다.</aside>
<section><h2>10회 누적 검증 비용</h2>
<div class="box" style="margin-top:12px"><table><thead><tr><th>검증 항목</th><th>전체 검사</th><th>증명 재사용</th><th>감소율</th></tr></thead><tbody id="totals"></tbody></table>
<aside>동일한 리비전에서 두 방식의 사전 검사를 번갈아 먼저 실행했다. 전체 방식은 기존 행과 참조를 검사하고 중복을 제거한 합계를 다시 계산한다. 첫 위반이 나오면 양쪽 모두 검사를 멈춘다. 새로 입력한 보증 64행은 두 방식 모두 검증했다.</aside>
</div></section>
<footer><b>동시성 및 측정 범위</b><p id="audit"></p>
<p>각 전환 전에 진행 중인 송금들을 마치고 공개 잠금을 유지했다. 검증 시간에는 송금, 동기화 대기, 실제 정책 게시, 별도 감사 시간이 포함되지 않는다. 단일 프로세스의 인메모리 실측값이다.</p></footer>
</main>
<script>
const D=@@DATA@@, S=D.summary, F=S.full, I=S.incremental
const el=id=>document.getElementById(id), put=(id,v)=>el(id).textContent=v, fmt=n=>n.toLocaleString('ko-KR')
const pct=(a,b)=>((1-b/a)*100).toFixed(2)+'%', ms=n=>(n/1e6).toLocaleString('ko-KR',{minimumFractionDigits:2,maximumFractionDigits:2})+' ms'
const money=n=>fmt(n)+'원'
put('lead','계좌 '+fmt(D.config.accounts)+'개에서 8개 에이전트가 송금하는 동안 준비금 정책, 보증 개념, 보류액 규칙을 변경했다.')
put('money',D.audit.current_total%1e8===0?fmt(D.audit.current_total/1e8)+'억 원':money(D.audit.current_total))
put('reduction',pct(F.elapsed_ns,I.elapsed_ns))
put('audit','송금 '+fmt(S.commits)+'건을 커밋하고 '+fmt(S.rejected)+'건을 거절했다. 모든 커밋을 재생한 결과 최저 잔액은 '+money(D.audit.minimum_balance_ever)+'이었다. 매 회차 전체 재합산과 대조했고 최종 원장도 전수 검사했다.')
let index=0, timing=0
const paths=['elapsed_ns','validation_ns']
const methods={reuse:'유지',unchanged_inputs:'입력 유지',entailed:'이전 규칙',scalar:'직접 계산',implication:'함의',refutation:'반증'}
D.rounds.forEach((r,i)=>{
 const b=document.createElement('button')
 b.innerHTML='<span>'+String(i+1).padStart(2,'0')+'</span><span>'+r.title+'</span><span class="tag '+(r.live.applied?'ok">반영':'no">거절')+'</span>'
 b.onclick=()=>{index=i;draw()};el('steps').append(b)
})
Array.from(el('timing').children).forEach((b,i)=>b.onclick=()=>{timing=i;draw()})
function draw(){
 const r=D.rounds[index], w=r.live.work, a=r.trials.full,b=r.trials.incremental,k=paths[timing]
 Array.from(el('steps').children).forEach((btn,i)=>btn.setAttribute('aria-pressed',index===i))
 Array.from(el('timing').children).forEach((btn,i)=>btn.setAttribute('aria-pressed',timing===i))
 put('version',r.step+'회차 · '+(r.live.applied?'v'+(r.version-1)+' → v'+r.version:'v'+r.version+' 유지'))
 put('revision','준비금 여유 '+money(r.margin)+' · 리비전 '+fmt(r.revision))
 put('case',r.title);put('reason',r.why)
 put('rows',fmt(w.validated_rows));put('sums',fmt(w.sum_rows));put('refs',fmt(w.references))
 put('fullTime',ms(a[k]));put('incTime',ms(b[k]))
 const m=Math.max(a[k],b[k])
 el('fullBar').style.width=100*a[k]/m+'%';el('incBar').style.width=100*b[k]/m+'%'
 put('baseline','전체 방식은 기존 '+fmt(a.validated_rows)+'행을 검사하고 '+fmt(a.sum_rows)+'행을 합산했다.')
 const entries=Object.entries(r.live.proofs)
 put('retained',entries.length?w.retained+' / '+entries.length+'개 판정 유지':'행 검증에서 중단')
 el('proofs').replaceChildren()
 for(const [key,p] of entries){
   const t=document.createElement('span')
   t.className=!p.value?'negative':p.method==='reuse'?'reuse':'calc'
   t.textContent=key+' · '+methods[p.method]+' · '+(p.value?'참':'거짓')
   el('proofs').append(t)
 }
}
for(const [k,label] of [['validated_rows','기존 행 검사'],['references','참조 검사'],['sum_rows','합계 기여분 읽기'],['scalar','조건 직접 계산'],['validation_ns','데이터 검사'],['elapsed_ns','컴파일 포함']]){
 const val=x=>k.endsWith('_ns')?(x/1e9).toFixed(3)+'초':fmt(x)
 const tr=document.createElement('tr')
 for(const v of [label,val(F[k]),val(I[k]),k==='references'?'>99.99%':pct(F[k],I[k])]){
   const td=document.createElement('td');td.textContent=v;tr.append(td)
 }
 el('totals').append(tr)
}
draw()
</script>
</html>"""
(out/"evolution.html").write_text(html.replace("@@DATA@@",json.dumps(
    data, ensure_ascii=False, separators=(",", ":")).replace("<",r"\u003c")))
