"""Render a local, dependency-free inspector for the paired query experiment."""
import json
from bench_intent import OUTPUT, check, summary

data=json.loads(OUTPUT.read_text())
check(summary(data["cases"])==data["summary"],"invalid results")
html=r'''<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 의도 기반 쿼리 검증</title>
<style>
*{box-sizing:border-box}body{background:#f3f5f6;color:#142d3a;margin:0;font:15px/1.6 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;font-variant-numeric:tabular-nums;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:1160px;padding:26px 32px 50px;margin:auto}header,.line,nav,.switches{display:flex;flex-wrap:wrap;align-items:center;gap:10px;justify-content:space-between}
header{padding:0 0 16px;border-bottom:1px solid #ccd9dd;color:#4c6270;font-size:13px}header b{background:#133d4a;color:white;padding:4px 10px;border-radius:5px;margin-right:8px;letter-spacing:.06em}
h1,h2,h3,p{margin:0}h1{font-size:clamp(27px,3.7vw,39px);line-height:1.35;margin:29px 0 9px;letter-spacing:-.05em}h2{font-size:21px;letter-spacing:-.03em}h3{font-size:17px}p,small,footer{color:#496271}small{font-size:13px}
article{background:#fff;border:1px solid #dae3e6;border-radius:14px;margin-top:18px;padding:22px 25px}
.hero{color:white;background:#112f42;border:none;display:grid;grid-template-columns:1fr 1.5fr;align-items:center;gap:30px}.hero strong{font-size:clamp(26px,3.4vw,39px);display:block;letter-spacing:-.035em;line-height:1.6}
.hero small,.hero p{color:#c6dce3}.hero em{color:#66e1c6;font-style:normal}
.meter{display:grid;grid-template-columns:80px 1fr 80px;align-items:center;gap:10px;margin:7px 0;font-size:14px}.meter b{text-align:right}.cells{display:grid;grid-template-columns:repeat(42,1fr);gap:2px;height:16px}.cells i{border-radius:2px;background:#385366}.cells .hit{background:#57d5b9}.cells .hold{background:#ffc273}
nav,.switches{justify-content:flex-start;gap:6px}nav{margin:16px 0 12px}button,select{font:inherit;font-size:13px;cursor:pointer;background:white;color:#29495b;border:1px solid #ccd9dd;border-radius:7px;padding:7px 13px;max-width:100%}button[aria-pressed=true]{background:#134458;color:white;border-color:#134458}button:hover{border-color:#00785d}select{flex:1;min-width:0;width:100%;font-size:15px;padding:10px}
.grid{display:grid;grid-template-columns:1.08fr 1fr;gap:16px;margin-top:16px}.grid>*{min-width:0}.card{background:#f2f6f8;border-radius:10px;padding:16px 18px}.card h3{margin:8px 0}.card p{font-size:14px}.pill{font-size:12px;background:#dde8ed;padding:4px 8px;border-radius:5px;color:#314d5b;display:inline-block}.pill.new{background:#d7efe9;color:#005c4a}.pill.hold{background:#f8e9d1;color:#794716}
pre{font:13px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace;margin:9px 0 0;padding:13px 15px;border-radius:8px;color:#dbf4fc;background:#142f40;white-space:pre-wrap;overflow-wrap:anywhere;max-height:360px;overflow:auto}
#purpose{background:white;color:#123748;border:1px solid #dae4e8;padding:10px 12px;font-size:13px}
.results{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:14px}.results div{border-top:1px solid #ccd9de;padding:8px 0 0}.results b{display:block;font-size:19px;white-space:pre-line}.results div:last-child b{color:#006851}
.info{margin-top:15px;border-top:1px solid #dce5e8;padding-top:14px;font-size:13px}.callout{margin-top:13px;padding:12px 14px;background:#e8f5f1;border-radius:8px;color:#16584c;font-size:14px}footer{font-size:13px;margin:18px 5px}
@media(max-width:800px){main{padding:18px 13px 36px}.hero,.grid{grid-template-columns:1fr;gap:14px}article{padding:17px 14px}.meter{grid-template-columns:64px 1fr 57px;gap:6px;font-size:12px}.cells{gap:1px}.card{padding:13px}button{padding:6px 8px;font-size:12px}header,small{font-size:12px}body{font-size:14px}h2{font-size:19px}.line{gap:5px}.results b{font-size:16px}select{font-size:13px;padding:9px 5px}.switches{gap:4px}#chooser label{display:none}}
</style></head><body><main>
<header><span><b>VDB</b> 의도 기반 쿼리 검증</span><span>전자상거래 · 66개 사례</span></header>
<h1>실행에 성공한 쿼리도 틀릴 수 있습니다</h1>
<p>같은 데이터와 같은 쿼리로 비교했습니다. 추가로 제공한 정보는 에이전트가 선언한 업무 목적입니다.</p>
<article class="hero">
<div><p>업무 오류의 실행 전 탐지율</p><strong id="score"></strong><small id="lift"></small></div>
<div>
<div class="meter"><span>기존 방식</span><div id="before" class="cells"></div><b id="bc"></b></div>
<div class="meter"><span>의도 검증</span><div id="after" class="cells"></div><b id="ac"></b></div>
<small>한 칸은 오류 쿼리 한 건입니다. 초록은 거절, 회색은 통과, 주황은 증명 보류입니다. 보류는 탐지에서 제외했습니다.</small>
</div></article>
<article>
<div class="line"><h2>쿼리와 검증 근거 비교</h2><small>아래에서 사례를 선택하세요.</small></div>
<nav id="filters" aria-label="판정별 사례"></nav>
<div class="line" id="chooser"><label for="case">사례</label><select id="case"></select><button id="next" type="button">다음 사례 →</button></div>
<div class="grid">
<div class="card" aria-live="polite">
<div><span class="pill" id="legacy"></span> <span class="pill new" id="now"></span></div>
<h3 id="name"></h3><pre id="purpose"></pre>
<div class="results"><div><small>제안 쿼리 실행값</small><b id="actual"></b></div><div><small>자동 생성 쿼리 실행값</small><b id="expected"></b></div></div>
<div class="info"><p id="why"></p></div>
</div>
<div><div class="switches" id="tabs" aria-label="검증 자료"></div>
<pre id="code"></pre><small id="hint"></small></div>
</div>
<p class="info">표시한 값은 같은 초기 데이터에서 기본 실행기와 검증된 계획을 각각 실행한 결과입니다. 그룹별 출력은 그룹 키와 집계값 순서입니다. 반례는 제약조건을 만족하는 가상 행이라 실제 저장된 행과 다를 수 있습니다.</p>
</article>
<article><h2>목적만 입력했을 때</h2>
<p id="synth"></p>
<div class="callout">결제 후 부분 환불이 여러 차례 발생하면 환불일 기준 환불액과 결제일 기준 순결제액은 서로 다른 값을 냅니다. 어떤 날짜와 금액을 쓸지는 온톨로지에서 정하고, 컴파일러가 필요한 관계를 따라 조인과 집계식을 만듭니다.</div>
<div class="grid"><div><h3>승인에 필요한 증명</h3><p>원본 한 건이 한 번만 반영되고, 빠지거나 섞인 행이 없으며, 그룹 키와 기여 금액이 일치해야 합니다. HAVING과 최종 출력도 검사합니다.</p></div>
<div><h3>보류한 한 건</h3><p>결제일 기준 순결제액을 구하면서 여러 환불 행을 연결한 경우입니다. 모든 결제가 정확히 한 번 기여한다는 증명이 없어 후보를 설치하지 않았습니다.</p></div></div>
</article><footer>개발 과정에서 작성한 비교 사례입니다. 실제 서비스의 탐지율을 추정한 결과는 아닙니다. 입력은 정형화된 업무 목적과 정수 기반 VDB 집계 쿼리이며 임의의 자연어나 SQL 전체를 해석하지 않습니다.</footer>
</main><script>
const data=__DATA__,s=data.summary,rows=data.cases,bad=rows.filter(r=>!r.valid);
const $=id=>document.getElementById(id),write=(k,v)=>$(k).textContent=v,pct=n=>(100*n/s.invalid).toFixed(1);
$("score").innerHTML=pct(s.old_caught)+'% → <em>'+pct(s.new_caught)+'%</em>';
write("lift","기존보다 "+(s.new_caught-s.old_caught)+"건 추가 탐지 · 정상 "+s.valid+"건 중 오거절 "+s.new_false+"건");
write("bc",s.old_caught+" / "+s.invalid);write("ac",s.new_caught+" / "+s.invalid);
for(const r of bad){
 for(const id of ["before","after"]){
  let i=document.createElement("i");
  i.className=id==="before"?(r.legacy?"hit":""):r.status==="rejected"?"hit":r.status==="unproved"?"hold":"";
  i.title=r.label;$(id).appendChild(i);
 }
}
write("synth",s.distinct_goals+"개 목적·조건 조합을 "+rows.length+"개 사례에 적용했습니다. 주문·배송·환불 상태가 바뀌는 세 시점에서 같은 계획을 다시 실행한 "+s.verified_snapshots+"개 결과가 모두 별도 계산과 일치했습니다.");
const reasons={extra_rows:"목적에 포함되지 않는 행도 통과합니다.",missing_rows:"목적에 필요한 일부 행이 필터에서 탈락합니다.",grain:"요청한 그룹 개수와 쿼리의 그룹 개수가 다릅니다.",dimension:"선택한 그룹 키가 목적과 다릅니다.",contribution:"원본 한 건이 집계에 더하는 금액이나 수량이 다릅니다.",projection:"최종 출력에서 이미 계산된 결과가 바뀝니다.",having:"HAVING이 목적에 필요한 그룹까지 제거할 수 있습니다.",aggregate:"요청한 집계 연산과 쿼리의 집계 연산이 다릅니다.",unit:"금액과 수량의 단위가 맞지 않습니다.",missing_join:"연결된 결제가 없는 주문도 집계해야 합니다. 내부 조인하면 이 주문이 사라집니다.",metric:"기존 보호 지표의 조건이나 원본 열을 만족하지 않습니다.",fanout:"한 원본 행이 두 번 이상 집계될 수 있습니다.",join_coverage:"환불이 없는 결제와 여러 번 환불된 결제를 모두 한 번씩 반영할 수 있다는 증명이 없습니다."};
const units={ordersPlaced:"건",unitSales:"개",freeStock:"개"};
const category=r=>r.valid?3:r.status==="unproved"?2:r.legacy?1:0;
const pressed=(id,k)=>Array.from($(id).children).forEach((b,i)=>b.setAttribute("aria-pressed",String(k===i)));
function buttons(id,names,callback){names.forEach((text,i)=>{let b=document.createElement("button");b.textContent=text;b.onclick=()=>callback(i);$(id).appendChild(b)})}
let tab=0;
function showCode(k){
 tab=k;pressed("tabs",k);
 const r=rows[+$("case").value],payload=[r.candidate,r.generated,r.diagnosis||r.proof][k];
 write("code",JSON.stringify(payload,null,2));
 write("hint",["비교 대상이 된 원래 VDB 쿼리입니다.","같은 목적에서 생성해 검증을 통과한 쿼리입니다.","검증기가 반환한 판정 근거입니다."][k]);
}
function show(){
 const r=rows[+$("case").value],e=r.diagnosis;
 write("name",r.label);write("purpose",JSON.stringify(r.intent,null,2).replace(/\[\s+([^\]]+)\s+\]/g,(_,a)=>"["+a.trim().replaceAll(/,\s+/g,", ")+"]"));
 write("legacy","기존 · "+(r.legacy?"거절":"승인"));write("now","의도 검증 · "+({rejected:"거절",proved:"승인",unproved:"보류"})[r.status]);
 $("now").className=r.status==="unproved"?"pill hold":"pill new";
 function result(vals){return vals.map(v=>v.length===1?v[0].toLocaleString("ko-KR")+(units[r.intent.goal]||"원"):"["+v.join(", ")+"]").join("\n")||"빈 결과"}
 write("actual",result(r.actual));write("expected",result(r.repair));
 write("why",e?(reasons[e.condition]||reasons[e.code]||e.message):(r.proof.reused.length?"기존 합계 규칙 "+r.proof.reused.join(", ")+"을 재사용해 같은 결과를 증명했습니다.":"필터, 그룹 기준, 기여값과 최종 출력이 모두 목적을 만족합니다."));
 showCode(tab);
}
function filter(i){
 pressed("filters",i);const box=$("case");box.replaceChildren();
 rows.forEach((r,j)=>{if(category(r)===i)box.add(new Option(r.label,String(j)))});
 if(i===0)box.value="9";show();
}
buttons("filters",["추가 탐지","기존에도 탐지","증명 보류","정상 승인"].map((t,i)=>t+" "+rows.filter(r=>category(r)===i).length),filter);
buttons("tabs",["제안 쿼리","자동 생성","검증 근거"],showCode);
$("case").onchange=show;$("next").onclick=()=>{let b=$("case");b.selectedIndex=(b.selectedIndex+1)%b.length;show()};filter(0);
</script></body></html>'''
OUTPUT.with_suffix(".html").write_text(html.replace("__DATA__",json.dumps(data,ensure_ascii=False).replace("<","\\u003c")))
