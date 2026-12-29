"""Offline comparison and decision explorer for the VDB timing experiment."""
import json
from pathlib import Path
from report import CSS

ROOT = Path(__file__).resolve().parent/"results"
NAMES = dict(mixed="짧고 긴 변화 혼합", bursts="짧은 변화 반복", lasting="지속적인 변화")
STYLE = """
main{max-width:1000px}header{color:var(--green)}h1{margin-top:23px}
.nav,.row,.nav label,.row label,.key{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.nav,.row{justify-content:space-between}.nav{margin:20px 0 14px}.nav select,.row select{font-size:14px}
.lead{padding-bottom:26px}.lead h2{margin:4px 0}.lead small{color:#acddd0}.ratio{white-space:nowrap}
.pad{padding:20px 26px}.row h3{margin:0}.row{margin-bottom:13px}
.good,.bad{font-weight:700}.bad{color:#a64d16}.ratio.bad{color:#ffb889}td:last-child{color:inherit}
.scroll{margin:13px 0}.scroll td,.scroll th{padding:8px 10px;font-size:14px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);border-bottom:1px solid var(--rule)}
.tiles div{border-right:1px solid var(--rule);padding:15px 25px}.tiles div:last-child{border:0}
.tiles b{display:block;font-size:23px;letter-spacing:-.03em}details{margin:16px 0 0}
.call{background:#ecf5f1;border-radius:7px;margin:13px 0;padding:13px 16px}.call small{margin-top:5px}
.key{margin-top:14px;font-size:13px;color:var(--muted)}.key i{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:5px}
#bars{display:flex;align-items:stretch;gap:4px;height:164px;margin:8px 0 18px}
button{font:inherit;color:inherit;cursor:pointer;border:1px solid transparent;background:#f5f7f6;
border-radius:5px;min-width:0;padding:4px 2px;display:flex;align-items:center;flex-direction:column;flex:1}
button[aria-pressed=true]{border-color:var(--green);background:#e3f3ed}
button:hover{border-color:var(--green)}.bars{display:flex;align-items:flex-end;justify-content:center;gap:2px;flex:1;width:100%}
.bars i{width:36%;max-width:23px;min-height:1px}.bars .cost,.cost{background:#455f70}.save{background:var(--green)}
button span{font-size:12px;color:var(--muted);margin-top:4px}button b{font-size:12px;color:var(--green)}
#decision h3{margin-bottom:5px}#decision p{font-size:14px}.audit{background:#e3f3ed;border-color:#badfd0}
footer{font-size:13px;color:var(--muted);border-top:1px solid #acbebb;padding-top:14px}
@media(max-width:710px){header{letter-spacing:0}header span{text-align:right}.nav label{width:100%;justify-content:space-between}.nav{gap:7px}
.lead,.pad{padding:16px 12px}.tiles{grid-template-columns:1fr;padding:8px 12px}.tiles div{display:flex;justify-content:space-between;align-items:center;gap:5px;padding:4px 0;border:0}
.tiles b{font-size:16px}.ratio{font-size:31px}.ratio span{font-size:12px}.scroll th,.scroll td{padding:7px 5px;font-size:12px}
.row select,.nav select{font-size:13px;padding:7px 10px}.key{font-size:12px;gap:9px}
#bars{height:140px;gap:2px;overflow-x:auto}button{min-width:21px;padding:4px 0}button span,button b{font-size:10px}.bars{gap:1px}
.call{padding:10px 11px}h2{font-size:20px}.row{gap:9px}}
"""
PAGE = """
<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 재배치 시점과 비용 회수</title><style>__CSS__</style>
<main><header><strong>VDB</strong><span>재배치 시점 실험　/　에이전트 8개 · 계좌 128개</span></header>
<h1>언제 계좌를 옮겨야 이득일까</h1>
<p>미래 송금에서 아낄 시간과 배치 계획 및 이동에 드는 시간을 비교했습니다. 세 방식 모두 전환 전략의 비용을 학습합니다. 한 구간은 송금 2,048건입니다.</p>
<div class="nav"><label>접근 패턴<select id="case">__CASES__</select></label>
<label>비교 기준<select id="base"><option value="eager">기존 자동 선택</option><option value="extra">한 구간 더 확인</option></select></label></div>
<section aria-live="polite"><div id="lead" class="lead"></div><div class="tiles" id="tiles"></div>
<div class="pad"><h3>비용과 처리량 비교</h3><div class="scroll" id="metrics"></div>
<small id="scope"></small><div class="call" id="counts"></div>
<small>같은 후속 송금을 이전 배치와 새 배치에서 각각 대조했습니다. 파티션 간 송금을 줄이지 못한 전환을 불필요로 분류했습니다. 후속 송금이 없으면 별도로 집계했습니다.</small>
<details><summary>세 방식의 회차별 비교</summary><div id="trials" class="scroll"></div>
<small>각 칸은 기존 자동 선택 / 한 구간 더 확인 / 비용 회수 판단 순으로 표시합니다.</small></details>
</div></section>
<section class="pad"><div class="row"><h3>컴파일러가 기다리거나 이동한 이유</h3><label>비용 회수 판단<select id="trial"></select></label></div>
<p id="actions"></p>
<div class="key"><span><i class="save"></i>예상 절감 시간</span><span><i class="cost"></i>예상 계획비 + 이동비</span><span id="scale"></span></div>
<div id="bars" aria-label="결정별 예상 절감 시간과 비용"></div>
<div id="decision" aria-live="polite"></div>
<small>막대를 선택해 판단 당시의 예측을 확인하세요. 같은 접근 패턴이 최소 세 구간 지속돼야 계획을 검토합니다. 계산 후에는 남은 절감액과 전환 비용을 한 번 더 비교합니다.</small>
</section>
<section class="pad audit"><h3>원장 검증</h3><p id="audit"></p><small>__AUDIT__</small></section>
<footer>회차마다 빈 학습 이력에서 시작했습니다. 비용은 경합과 동시 실행의 영향을 받습니다. 예상 절감 시간은 관측된 잠금 대기와 송금 경로에서 추정한 값입니다. 같은 회차의 세 방식에 동일한 송금을 입력했습니다. 스레드 실행 순서와 감지 시점은 달라질 수 있습니다.</footer>
</main><script>const data=__DATA__;</script><script>__JS__</script></html>
"""
JS = """
const el=id=>document.getElementById(id), c=()=>data[el('case').value];
const num=n=>Math.round(n).toLocaleString('ko-KR'), ms=n=>(n/1e6).toFixed(2), us=n=>(n/1e3).toFixed(3);
const titles={eager:'기존',extra:'한 구간 더',payback:'비용 회수'};
const actions={confirm_pattern:'패턴 확인 중',wait_for_savings:'비용 회수까지 대기',plan:'계획 계산'};
const metrics=[['재배치 횟수','moves',num],['불필요한 전환','unnecessary',num],
 ['커밋 대기 (µs/건)','commit_wait_ns',us],['누적 재배치 (ms)','migration_ns',ms],['처리량 (건/초)','throughput',num,true],
 ['계획 계산 (ms)','plan_ns',ms],['전환 호출 (ms)','publication_ns',ms],['시점 판단 (ms)','controller_ns',ms]];
function delta(a,b){if(!a)return b?'—':'동일';const x=(b/a-1)*100;return (x>0?'+':'')+x.toFixed(1)+'%'}
function change(a,b,up){
 return '<span class="'+(a===b||!a?'':(up?b>a:b<a)?'good':'bad')+'">'+delta(a,b)+'</span>';
}
function table(labels,rows){
 return '<table><thead><tr>'+labels.map((x,i)=>i?'<td>'+x+'</td>':'<th>'+x+'</th>').join('')+
 '</tr></thead><tbody>'+rows.map(([h,...row])=>'<tr><th>'+h+'</th>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
}
function show(){
 const g=c(),base=el('base').value,k=el('case').value,a=g.summary[base],b=g.summary.payback;
 const intro={mixed:'기존 그룹으로 곧 돌아오는 변화와 새 그룹이 오래 유지되는 변화를 섞었습니다.',
 bursts:'접근 그룹이 2~3개 구간 동안 바뀐 뒤 원래 그룹으로 돌아옵니다.',
 lasting:'접근 그룹이 바뀌면 새 패턴이 16개 구간 동안 이어집니다.'};
 const n=g.runs.payback.length;
 el('lead').innerHTML='<div><small>회차당 '+num(a.requests)+'건 · 각 방식 '+n+'회 반복</small><h2>'+el('case').selectedOptions[0].text+
 '</h2><p>'+intro[k]+'</p></div><div class="ratio '+(b.migration_ns>a.migration_ns?'bad':'')+'">'+delta(a.migration_ns,b.migration_ns)+'<span>'+titles[base]+' 대비 누적 재배치</span></div>';
 el('tiles').innerHTML=metrics.slice(2,5).map(([t,key,f,up])=>'<div><small>'+t+'</small><b>'+f(b[key])+'</b>'+change(a[key],b[key],up)+'</div>').join('');
 const wins=(key,up)=>g.runs[base].filter((r,i)=>up?r[key]<g.runs.payback[i][key]:r[key]>g.runs.payback[i][key]).length;
 el('metrics').innerHTML=table(['지표',titles[base],'비용 회수','변화','개선 회차'],metrics.map(([t,key,f,up])=>[t,f(a[key]),f(b[key]),change(a[key],b[key],up),wins(key,up)+' / '+n]));
 el('scope').textContent='회차별 중앙값입니다. 누적 재배치에는 계획, 전환, 시점 판단, 학습과 부대 작업이 포함됩니다. 각 항목의 중앙값을 더한 값과 다를 수 있습니다. 처리량은 입력부터 응답까지 측정했습니다.';
 const sum=(m,key)=>g.runs[m].reduce((acc,r)=>acc+r[key],0);
 el('counts').innerHTML=n+'회 합계에서 불필요한 전환은 '+sum(base,'unnecessary')+'회 → '+sum('payback','unnecessary')+'회였습니다.'+
 '<small>전체 전환 '+sum(base,'moves')+'회 → '+sum('payback','moves')+'회 · 후속 송금 없음 '+sum(base,'unobserved')+'회 → '+sum('payback','unobserved')+'회</small>';
 el('trials').innerHTML=table(['회차','불필요','대기 (µs)','누적 (ms)','건/초'],g.runs.eager.map((r,i)=>[i+1,...metrics.slice(1,5).map(([,key,f])=>['eager','extra','payback'].map(m=>f(g.runs[m][i][key])).join(' / '))]));
 el('audit').textContent='세 방식에서 송금 '+num(a.requests*n*3)+'건을 승인 순서대로 재생했습니다. 모든 원장의 시작 및 종료 총액은 '+num(g.total)+'으로 같았습니다.';
 el('trial').innerHTML=g.runs.payback.map((_,i)=>'<option value="'+i+'">'+(i+1)+'회차</option>').join('');
 showTrial();
}
const current=()=>c().runs.payback[+el('trial').value];
function showTrial(){
 const r=current(),ds=r.decisions;
 el('actions').textContent='시점 검토 '+ds.length+'회 중 '+r.deferred+'회는 계획 계산을 미뤘습니다. 계획을 '+r.plans+'회 계산하고 '+r.moves+'회 이동했습니다.';
 const max=Math.max(1,...ds.flatMap(d=>[d.savings_ns,d.plan_ns+d.move_ns]));
 el('scale').textContent='최댓값 '+ms(max)+' ms';
 el('bars').innerHTML='';
 ds.forEach((d,i)=>{
  let button=document.createElement('button');
  button.setAttribute('aria-label',(i+1)+'차 '+actions[d.action]);
  button.innerHTML='<b>'+(d.publish?'이동':d.action==='plan'?'검토':'대기')+'</b><div class="bars"><i class="save" style="height:'+100*d.savings_ns/max+'%"></i><i class="cost" style="height:'+100*(d.plan_ns+d.move_ns)/max+'%"></i></div><span>'+(i+1)+'</span>';
  button.onclick=()=>select(i);el('bars').appendChild(button);
 });
 if(ds.length)select(0);else el('decision').textContent='시점 판단을 요청할 만큼 경합이 지속되지 않았습니다.';
}
function select(i){
 const r=current(),d=r.decisions[i],e=r.events.find(e=>e.detected_after===d.at);
 Array.from(el('bars').children).forEach((b,j)=>b.setAttribute('aria-pressed',i===j));
 let outcome='최소 관측 기간을 채우지 못했습니다.';
 if(d.action==='wait_for_savings')outcome='예상 절감액이 비용을 넘지 않아 '+d.retry_windows+'개 구간 뒤부터 다시 판단합니다.';
 if(e){
  outcome='계획 계산 실측 '+ms(e.plan_ns)+' ms. ';
  if(d.candidate_ns!==undefined)outcome+='계산 후 예상 절감 '+ms(d.candidate_savings_ns)+' ms, 후보 전환 비용 '+ms(d.candidate_ns)+' ms. ';
  if(e.review){
   const v=e.review;
   outcome+='실제 전환 호출 '+ms(e.publication_ns)+' ms. ';
   outcome+=v.requests?'후속 송금 '+num(v.requests)+'건에서 파티션 간 송금은 이전 배치 '+num(v.old_cross)+'건, 새 배치 '+num(v.new_cross)+'건입니다.':'후속 송금이 없어 효과 판정을 유보했습니다.';
  }else outcome+='배치를 유지했습니다.';
 }
 el('decision').innerHTML='<h3>'+num(d.at)+'건 완료 · '+actions[d.action]+'</h3><p>예상 절감 '+ms(d.savings_ns)+' ms · 계획 '+ms(d.plan_ns)+' ms + 이동 '+ms(d.move_ns)+' ms</p>'+
 '<div class="call">'+outcome+'<small>예상 잔여 송금 '+num(d.remaining)+'건 · 비용 회수에 필요한 송금 '+(d.break_even===null?'산출 불가':'약 '+num(d.break_even)+'건')+' · 계획 학습 '+d.plan_samples+'회 · 이동 학습 '+d.move_samples+'회</small></div>';
}
el('case').onchange=el('base').onchange=show;el('trial').onchange=showTrial;show();
"""


def render(path=ROOT/"payback.json"):
    data = json.loads(path.read_text())
    clean = {}
    count = moves = 0
    for name,c in data["cases"].items():
        item = clean[name] = dict(summary=c["summary"],runs={})
        for mode,group in c["runs"].items():
            records = item["runs"][mode] = []
            for r in group:
                a = r["audit"]
                if not a["replay_ok"] or a["opening_total"]!=a["current_total"] or a["minimum_balance_ever"]<500:
                    raise ValueError("audit failed")
                count += r["requests"]
                moves += r["moves"]
                item["total"] = a["current_total"]
                record = {k:r[k] for k in c["summary"][mode]}
                if mode=="payback":
                    record.update(decisions=r["policy"]["decisions"],events=r["events"])
                records.append(record)
    options = "".join(f'<option value="{k}">{NAMES[k]}</option>' for k in clean)
    audit = (f"세 조건에서 총 송금 {count:,}건과 전환 {moves:,}회를 검증했습니다. "
             "보류액 하한, 영수증, 계좌별 잔액과 전환 시점의 파티션 경로를 대조했습니다.")
    return (PAGE.replace("__CSS__",CSS+STYLE).replace("__CASES__",options)
            .replace("__AUDIT__",audit).replace("__JS__",JS)
            .replace("__DATA__",json.dumps(clean,separators=(",",":")).replace("<","\\u003c")))


if __name__=="__main__":
    (ROOT/"payback.html").write_text(render())
