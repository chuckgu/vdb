"""Build a self-contained explorer for the exact submitted plans and witnesses."""
import json
from bench_commerce import OUTPUT, summarize, check

data=json.loads(OUTPUT.read_text())
check(data["summary"]==summarize(data),"invalid summary")
template=r'''<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB | 전자상거래 검증 실험</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#152941;font:15px/1.6 "Pretendard","Noto Sans CJK KR",system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}main{max-width:1120px;margin:auto;padding:28px 30px 60px}h1,h2,h3,p{margin:0}h1{font-size:clamp(26px,4vw,40px);line-height:1.35;letter-spacing:-.05em;margin:30px 0 8px}h2{font-size:21px;letter-spacing:-.03em}p,small{color:#536578}small{font-size:13px}
header,.row,nav,.legend,.bar{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}header{padding-bottom:17px;border-bottom:1px solid #d2dbe6;color:#435a72;font-size:13px}header b{background:#142f49;color:white;padding:4px 10px;border-radius:5px;letter-spacing:.08em;margin-right:10px}
article{padding:23px 25px;border:1px solid #dce3ec;background:#fff;border-radius:14px;margin-top:19px}
.hero{display:grid;grid-template-columns:1fr 2.2fr;gap:30px;background:#102e49;color:#fff;border:none;align-items:center}.hero strong{font-size:41px;letter-spacing:-.04em;line-height:1.25}.hero p,.hero small{color:#d5e2ed}.bar{height:15px;gap:0;flex-wrap:nowrap;border-radius:5px;overflow:hidden;margin-bottom:13px}.bar i{height:100%}.teal{background:#55d7c3}.sky{background:#8bb9ff}.gold{background:#ffb461}.legend{font-size:14px;margin-bottom:8px}.legend i{display:inline-block;width:10px;height:10px;margin-right:7px;border-radius:3px}
nav{gap:5px;justify-content:start;margin:17px 0 14px}button,select{background:#fff;font:inherit;font-size:13px;color:#253f59;border:1px solid #ccd8e4;border-radius:7px;padding:7px 12px;cursor:pointer}button[aria-pressed=true]{background:#143e59;color:white;border-color:#143e59}button:hover,select:hover{border-color:#116f75}select{display:block;width:100%;min-width:0;margin-top:6px;font-size:14px;padding:10px 7px}
.grid,.detail,.stats{display:grid;grid-template-columns:1fr 1fr;gap:15px}.grid>*{min-width:0}.detail{background:#f1f6fa;border-radius:9px;display:block;padding:16px 19px;min-width:0}.detail h3{font-size:17px;margin:5px 0}.detail p{font-size:14px}.detail b{color:#05675d;font-size:13px}.detail code{display:block;margin-top:12px;font:13px/1.55 ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere;padding:11px 13px;background:white;border:1px solid #dee5ed;border-radius:6px}.detail[data-state=miss] b{color:#98441c}pre{margin:8px 0 0;border-radius:8px;background:#172f45;color:#d9f1f7;font:12px/1.5 ui-monospace,Consolas,monospace;padding:14px;max-height:340px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.stats{grid-template-columns:repeat(4,1fr);margin:16px 0}.stats div{background:#f4f7fa;border-radius:8px;padding:12px}.stats strong{font-size:22px;display:block;letter-spacing:-.03em}.stats small{font-size:12px}.note{background:#e8f7f2;color:#195848;font-size:14px;padding:12px 15px;border-radius:7px;margin-top:13px}.info{border-top:1px solid #e0e5ed;padding-top:12px;margin-top:15px;font-size:13px}
table{border-collapse:collapse;width:100%;font-size:14px;margin:13px 0}td,th{border-bottom:1px solid #e1e8ef;padding:9px;text-align:right}td:first-child,th:first-child{text-align:left}th{color:#546b81;background:#f3f6f9}footer{margin:18px 5px;font-size:13px;color:#52687b}
@media(max-width:780px){.hero,.grid{grid-template-columns:1fr}.hero{gap:15px}.stats{grid-template-columns:1fr 1fr}main{padding:20px 14px}article{padding:18px 14px}.legend{font-size:12px;gap:6px}button{font-size:12px;padding:6px 8px}h2{font-size:18px}.stats strong{font-size:19px}td,th{font-size:12px;padding:8px 4px}body{font-size:14px}.row{gap:4px}.hero strong{font-size:34px}.stats{gap:8px}select{font-size:13px}.detail{padding:12px}.legend i{margin-right:4px;width:8px;height:8px}header{font-size:12px}}
</style></head>
<body><main>
<header><span><b>VDB</b> 전자상거래 검증 실험</span><span>온톨로지 6개 개념 · 12개 업무</span></header>
<h1>잘못된 주문과 결제는 언제 걸러질까?</h1>
<p>업무 규칙을 벗어난 쓰기, 중복 합산, 실재고 부족을 같은 검증 컴파일러로 검사했습니다.</p>
<article class="hero"><div><p>실행 전 차단</p><strong id="ratio"></strong><p id="base"></p></div>
<div><div class="bar" id="bar"></div><div class="legend" id="legend"></div><small id="correct"></small></div></article>
<article><div class="row"><h2>검증 사례 살펴보기</h2><small id="size"></small></div>
<nav aria-label="판정 결과" id="filters"></nav>
<div class="grid"><div><label for="case">업무 사례</label><select id="case"></select><pre id="proposal"></pre></div>
<div class="detail" id="card" aria-live="polite"><b id="tag"></b><h3 id="title"></h3><p id="why"></p><code id="proof"></code></div></div>
<p class="info">각 사례는 별도로 작성한 업무 의도 한 가지입니다. 실행 전 검사는 저장된 행에 접근하지 않았습니다. 실시간 호출 12건은 올바르게 컴파일된 계획에 현재 상태와 맞지 않는 인자를 넣은 경우입니다. 일반 서비스의 오류 분포를 추정한 수치는 아닙니다.</p>
</article>
<article><div class="row"><h2>8개 에이전트의 동시 CRUD</h2><small>공유 재고 4종 · 메모리 DB</small></div>
<div id="stats" class="stats"></div><p id="crud"></p><div class="note" id="money"></div>
<p class="info">각 작업은 읽었던 행을 커밋 직전에 대조합니다. 여러 행의 공개는 한 번에 한 작업씩 진행합니다. 최종 행 전체를 독립적으로 계산한 결과와 대조하고 상품별 예약·판매 수량, 주문별 결제액·배송량, 결제별 환불액을 전수 검사했습니다.</p></article>
<article><h2>같은 상태를 읽고 동시에 요청하면</h2><p id="race"></p>
<table><thead><tr><th>경쟁 상황</th><th>첫 시도 승인</th><th>충돌</th><th>재시도 차단</th></tr></thead><tbody id="races"></tbody></table>
<p id="winners"></p></article>
<footer>제약 범위는 정수 기반 업무 계약과 VDB 쿼리입니다. 단일 상품 주문과 결제 후 출고 전 취소를 다룹니다. 실제 결제 승인과 배송사 호출은 포함하지 않습니다. 코드와 측정 조건은 함께 제공된 COMMERCE.md에서 확인할 수 있습니다.</footer>
</main><script>
const d=__DATA__,s=d.summary,m=d.mixed,rows=d.diagnostics;
const get=k=>document.getElementById(k),write=(k,v)=>get(k).textContent=v,n=x=>x.toLocaleString("ko-KR");
const titles=["컴파일 차단","실행 중 차단","미탐지","정상 사례"],classes=["teal","sky","gold"];
const values=[s.compile,s.runtime,s.accepted,s.valid];
write("ratio",(100*s.compile/s.invalid).toFixed(1)+"%");
write("base","오류 "+s.invalid+"건 중 "+s.compile+"건");
write("size","전체 "+rows.length+"개 사례");
write("correct","정상 사례 "+s.valid+"건 중 오거절 "+s.false_rejection+"건 · 각 단계별로 아래에서 제출한 코드와 판정을 확인할 수 있습니다.");
for(let i=0;i<3;i++){
 get("bar").innerHTML+='<i class="'+classes[i]+'" style="width:'+100*values[i]/s.invalid+'%"></i>';
 get("legend").innerHTML+='<span><i class="'+classes[i]+'"></i>'+titles[i]+' '+values[i]+'건</span>';
}
const reason={
unsafe_action:"제안한 조건이 참이면서 업무 계약을 위반하는 입력이 존재합니다. 아래는 기호식에서 구한 반례입니다.",
write_set:"이 업무에서 반드시 함께 기록해야 하는 테이블이 빠졌습니다. 일부만 반영하는 계획을 거절합니다.",
unit:"두 값의 단위 또는 식별자 종류가 다릅니다. 숫자가 같아도 같은 의미의 값으로 취급할 수 없습니다.",
metric:"지표에 선언한 열과 필터 조건을 보장할 수 없습니다. 배송 완료 매출은 주문 상태가 3인 행의 total을 합산합니다.",
fanout:"서로 다른 두 조인 결과에 같은 원본 행이 반복될 수 있습니다. 아래의 열별 두 키를 비교해 보세요.",
sealed:"업무 테이블의 직접 수정을 차단합니다. 검증한 트랜잭션을 통해 관련 테이블을 함께 변경해야 합니다.",
precondition:"올바르게 컴파일된 업무입니다. 지금 읽은 행과 입력값을 대입하면 실행 조건을 만족하지 않습니다.",
duplicate:"현재 데이터에 같은 식별자가 있어 새 행을 추가하지 않았습니다.",
missing:"현재 데이터에 요청한 행이 존재하지 않습니다.",
referenced:"다른 행에서 이 고객을 참조하고 있습니다. 실제 참조 여부는 커밋 직전의 역방향 인덱스로 확인합니다."};
const classify=r=>r.valid?3:r.stage==="compile"?0:r.stage==="runtime"?1:2;
function show(){
 const r=rows[+get("case").value],i=classify(r),e=r.error;
 write("proposal",JSON.stringify(r.proposal,null,2));
 get("card").dataset.state=i===2?"miss":"ok";
 write("tag",titles[i]+" · "+(r.action||"조회 계획")+(e?" / "+e.code:""));
 write("title",r.label);
 let why=e?reason[e.code]:i===2?"배송 완료 매출을 원했지만 일반 합계로 요청했습니다. 전체 주문 합계 400원이 반환됐고 올바른 배송 매출은 100원이었습니다. shippedRevenue 지표를 지정해야 이 의미를 검사합니다.":r.action?"이 조건에서 모든 허용 입력이 업무 계약과 행 제약, 관련 합계 규칙을 지킵니다. 실행 시에는 현재 행과 조건을 확인합니다.":"이 조회의 타입과 선언된 집계 조건을 확인했습니다. 아래는 작은 검증용 데이터의 실제 조회 결과입니다.";
 write("why",why);
 if(e){let {message,code,...evidence}=e;write("proof",JSON.stringify(evidence,null,2))}
 else write("proof",r.rows?JSON.stringify(r.rows,null,2):"승인된 실행 계획  "+r.plan);
}
function select(i){
 const box=get("case");box.replaceChildren();
 rows.forEach((r,k)=>{if(classify(r)===i)box.add(new Option(r.label,String(k)))});
 if(!i)box.value=String(rows.findIndex(r=>r.error?.code==="fanout"));
 Array.from(get("filters").children).forEach((b,j)=>b.setAttribute("aria-pressed",i===j));
 show();
}
titles.forEach((text,i)=>{let b=document.createElement("button");b.textContent=text+" "+values[i];b.onclick=()=>select(i);get("filters").appendChild(b)});
get("case").onchange=show;select(0);
for(const [k,v] of [["주문 생성",d.orders],["쓰기 커밋",s.writes],["재고 조회",s.reads],["충돌 재시도",s.retries]])
 get("stats").innerHTML+='<div><small>'+k+'</small><strong>'+n(v)+'건</strong></div>';
write("crud","초안 삭제 "+n(m.counters.discard)+"건, 예약 취소 "+n(m.counters.cancelReserved)+"건, 결제 후 취소 및 환불 "+n(m.counters.cancelPaid)+"건, 배송 "+n(m.counters.ship)+"건을 처리했습니다. 최종 "+n(m.audit.rows)+"개 행이 모두 일치했습니다.");
write("money","총결제 "+n(s.gross)+"원 = 배송 매출 "+n(m.revenue)+"원 + 환불 "+n(m.refunded)+"원");
write("race","세 상황을 각각 "+n(d.rounds)+"번 반복했습니다. 매번 같은 상태를 읽은 8개 요청 중 한 건만 커밋했습니다.");
for(const [k,title] of [["lastUnit","마지막 재고"],["shipOrCancel","배송과 취소"],["lastRefund","최종 환불"]]){
 const x=d.races[k].stats;get("races").innerHTML+='<tr><td>'+title+'</td><td>'+n(x.committed)+'</td><td>'+n(x.conflict)+'</td><td>'+n(x.retry_blocked)+'</td></tr>';
}
let x=d.races.shipOrCancel.stats;write("winners","배송과 취소 경쟁에서 배송 "+(x.ship||0)+"건, 취소 "+(x.cancelPaid||0)+"건이 성공했습니다. 한 주문에 둘 다 적용된 경우는 없었습니다.");
</script></body></html>'''
OUTPUT.with_suffix(".html").write_text(template.replace("__DATA__",
    json.dumps(data,ensure_ascii=False).replace("<","\\u003c")))
