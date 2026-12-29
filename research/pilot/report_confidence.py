"""Render an offline decision inspector and matched timing comparisons."""
import json
from pathlib import Path
from report import CSS
from confidence_analysis import MODES, ROOT, summarize

CASES = {"bursts":"짧은 변화 반복", "lasting":"장기 패턴 반복", "mixed":"짧고 긴 변화 혼합",
         "switch":"짧은 변화 → 장기 → 짧은 변화"}
STYLE = """
main{max-width:1010px}header{color:var(--green)}h1{margin-top:23px}
.nav,.row,.nav label,.row label,.keys{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.nav,.row{justify-content:space-between}.nav{margin:18px 0 14px}.nav select,.row select{font-size:14px}
.lead{padding-bottom:23px}.lead h2{margin:5px 0}.lead small{color:#acddd0}.ratio{white-space:nowrap}
.pad{padding:20px 24px}.row h3{margin:0}.row{margin-bottom:12px}
.good,.bad{font-weight:700}.bad{color:#ab481c}.ratio.bad{color:#ffb889}td:last-child{color:inherit}
.scroll{margin:11px 0 15px}.scroll td,.scroll th{padding:8px 10px;font-size:14px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);border-bottom:1px solid var(--rule)}
.tiles>div{border-right:1px solid var(--rule);padding:15px 24px}.tiles>div:last-child{border:0}
.tiles b{display:block;font-size:23px;letter-spacing:-.03em}details{margin:16px 0 0}
.call{background:#edf6f1;border-radius:7px;margin:12px 0;padding:13px 16px}.call small{margin-top:4px}
.keys{font-size:13px;margin:12px 0;color:var(--muted)}.keys i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
#bars{display:flex;align-items:stretch;gap:5px;margin:8px 0 18px;overflow-x:auto;position:relative}
button{font:inherit;color:inherit;cursor:pointer;border:1px solid transparent;background:#f6f8f7;
border-radius:5px;min-width:26px;padding:6px 0;display:flex;align-items:center;flex-direction:column;flex:1}
button[aria-pressed=true]{border-color:var(--green);background:#e3f3ed}button:hover{border-color:var(--green)}
.barbox{height:110px;width:100%;display:flex;align-items:flex-end;justify-content:center;position:relative}
.barbox:after{content:'';position:absolute;left:0;right:0;bottom:66.6667%;border-top:1px dashed #887552}
.barbox i{width:58%;max-width:44px;border-radius:3px 3px 0 0}.trust{background:#007863}.back{background:#b45c23}
button span{font-size:12px;color:var(--muted);margin-top:4px}button b{font-size:12px}
#decision h3{margin-bottom:5px}#decision p{font-size:14px}.audit{background:#e3f3ed;border-color:#badfd0}
footer{font-size:13px;color:var(--muted);border-top:1px solid #acbebb;padding-top:14px}
@media(max-width:740px){header{letter-spacing:0}header span{text-align:right}.nav label{width:100%;justify-content:space-between}.nav{gap:7px}
.lead,.pad{padding:16px 12px}.tiles{grid-template-columns:1fr;padding:8px 12px}.tiles>div{display:flex;justify-content:space-between;align-items:center;gap:5px;padding:4px 0;border:0}
.tiles b{font-size:16px}.ratio{font-size:31px}.ratio span{font-size:12px}.scroll th,.scroll td{padding:7px 5px;font-size:12px}
.row select,.nav select{font-size:13px;padding:7px 10px}.keys{font-size:12px;gap:9px}
#bars{gap:3px}button span,button b{font-size:11px}.call{padding:10px 11px}h2{font-size:20px}.row{gap:9px}}
"""
PAGE = """
<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 재배치 판단의 신뢰도와 자동 복귀</title><style>__CSS__</style>
<main><header><strong>VDB</strong><span>재배치 시점 실험　/　8개 에이전트 · 계좌 128개</span></header>
<h1>언제 예측을 따르고 언제 복귀할까</h1>
<p>재배치를 기다리면 원래 배치가 다시 유리해질지 학습합니다. 근거가 약하면 기존 자동 선택이 계획을 계산합니다.</p>
<div class="nav"><label>접근 패턴<select id="case">__CASES__</select></label>
<small>동일 송금 목록 · 세 방식 순서 교대 · 각 __N__회</small></div>
<section aria-live="polite"><div id="lead" class="lead"></div><div id="tiles" class="tiles"></div>
<div class="pad"><h3>세 방식의 회차별 중앙값</h3><div id="metrics" class="scroll"></div>
<small>처리량은 입력부터 응답까지 측정했습니다. 누적 재배치는 계획 계산, 전환, 시점 판단과 학습을 포함합니다. 한 구간은 송금 2,048건입니다.</small>
<div id="interval" class="call"></div><div id="phases"></div>
<details><summary>회차별 처리량 보기</summary><div id="runs" class="scroll"></div></details></div></section>
<section class="pad"><div class="row"><h3>복귀 결정을 따라가기</h3><label>실행 회차<select id="trial"></select></label></div>
<p id="summary"></p><div class="keys"><span><i class="trust"></i>비용 회수 판단 채택</span><span><i class="back"></i>기존 방식 복귀</span><span>점선은 기준 66.7%</span></div>
<div id="bars" aria-label="시간순 신뢰도와 판단"></div><div id="decision" aria-live="polite"></div>
<small>막대를 선택해 판단 당시의 정보와 이후 관측을 대조하세요. 표본은 직전 배치의 최근 이용 이력이 비슷한 사례 중 결과가 나온 최대 6건입니다.</small></section>
<section class="pad"><h3>신뢰도가 높은 판단은 얼마나 맞았나</h3><div id="calibration" class="scroll"></div>
<p id="outcomes"></p><small>판단 뒤 두 번째 관측 구간의 송금 표본을 당시 배치에 다시 대입했습니다. 파티션 간 송금이 25% 미만이면 대기 제안이 맞았다고 분류합니다. 이 점수는 처리량 상승 확률과 다릅니다.</small>
</section>
<section class="pad audit"><h3>원장 검증</h3><p id="audit"></p><small>__AUDIT__</small></section>
<footer>각 회차는 빈 모델로 시작했습니다. 95% 구간은 회차별 세 방식을 묶어 10,000회 복원 추출한 결과입니다. 짧은 병렬 실험에서 스레드 실행 순서와 동시 경합은 회차마다 달라집니다. 구간이 0을 포함하면 효과의 방향을 확정하기 어렵습니다.</footer>
</main><script>const data=__DATA__;</script><script>__JS__</script></html>
"""
JS = """
const el=id=>document.getElementById(id), group=()=>data[el('case').value];
const modes=['eager','payback','confidence'],titles=['기존 자동','비용 회수','신뢰도 복귀'];
const num=n=>Math.round(n).toLocaleString('ko-KR'),ms=n=>(n/1e6).toFixed(2),us=n=>(n/1e3).toFixed(3);
const pct=x=>(x>0?'+':'')+x.toFixed(2)+'%', rate=x=>(x*100).toFixed(1)+'%';
const change=(x,pos=true)=>'<span class="'+(x===0?'':(pos?x>0:x<0)?'good':'bad')+'">'+pct(x)+'</span>';
function table(headers,rows){
 return '<table><thead><tr>'+headers.map((x,i)=>i?'<td>'+x+'</td>':'<th>'+x+'</th>').join('')+
 '</tr></thead><tbody>'+rows.map(([h,...row])=>'<tr><th>'+h+'</th>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
}
const intro={bursts:'그룹이 2~3개 구간 동안 바뀌었다가 원래대로 돌아옵니다.',
 lasting:'그룹을 바꾼 뒤 동일한 패턴을 16개 구간 동안 유지합니다.',
 mixed:'짧게 끝나는 변화와 새 그룹이 오래 지속되는 변화를 섞었습니다.',
 switch:'같은 원장에서 짧은 변화, 장기 패턴, 다시 짧은 변화로 전환했습니다. 중간에 학습 이력을 지우지 않았습니다.'};
function show(){
 const g=group(),s=g.summary,a=g.stats,t=a.throughput,k=el('case').value,v=t.confidence_pct;
 el('lead').innerHTML='<div><small>회차당 '+num(s.eager.requests)+'건 · 처리량 기준</small><h2>'+el('case').selectedOptions[0].text+'</h2><p>'+intro[k]+'</p></div>'+
 '<div class="ratio '+(v<0?'bad':'')+'">'+pct(v)+'<span>기존 자동 대비 신뢰도 복귀</span></div>';
 el('tiles').innerHTML=modes.map((m,i)=>'<div><small>'+titles[i]+'</small><b>'+num(s[m].throughput)+'</b>'+(i?change(i===1?t.payback_pct:v):'<small>건/초</small>')+'</div>').join('');
 const fields=[['송금 (건/초)','throughput',num],['커밋 대기 (µs/건)','commit_wait_ns',us],
 ['누적 재배치 (ms)','migration_ns',ms],['재배치 횟수','moves',x=>x],['파티션 간 송금','cross_rate',rate]];
 el('metrics').innerHTML=table(['지표',...titles,'복귀 vs 회수'],fields.map(([title,key,f],i)=>{
  const base=s.payback[key],x=s.confidence[key];
  return [title,...modes.map(m=>f(s[m][key])),base?change(100*(x/base-1),i===0):'—'];
 }));
 const bounds=t.intervals.vs_payback_pct;
 el('interval').innerHTML='비용 회수 대비 처리량 변화 '+change(t.vs_payback_pct)+' · 95% 구간 '+pct(bounds[0])+' ~ '+pct(bounds[1])+
 '<small>신뢰도 복귀가 '+g.series.length+'회 중 기존 자동보다 '+t.faster_eager+'회, 비용 회수보다 '+t.faster_payback+'회 빨랐습니다.</small>';
 const primary=t.intervals.confidence_pct;
 el('interval').innerHTML+='<small>기존 자동 대비 신뢰도 복귀의 처리량 변화는 '+pct(v)+'이며 95% 구간은 '+pct(primary[0])+' ~ '+pct(primary[1])+'입니다.</small>';
 const phaseNames={initial:'첫 짧은 변화',long:'장기 패턴',return:'다시 짧은 변화'};
 el('phases').innerHTML=a.phases?'<h3>이력 유지 시 구간별 처리량</h3><div class="scroll">'+table(['건/초',...titles],Object.entries(a.phases).map(([name,x])=>[phaseNames[name],...modes.map(m=>num(x[m]))]))+'</div>':'';
 el('runs').innerHTML=table(['회차',...titles,'복귀 vs 회수'],g.series.map(([x,y,z],i)=>[i+1,num(x),num(y),num(z),change(100*(z/y-1))]));
 el('trial').innerHTML=g.logs.map((_,i)=>'<option value="'+i+'">'+(i+1)+'회차</option>').join('');
 const b=a.groups;
 el('calibration').innerHTML=table(['제안 분류','전체','평가','평균 신뢰도','일치 비율'],['trusted','fallback'].map((m,i)=>{
   const h=b[m];return [i?'기존 복귀':'채택',h.calls,h.scored,h.scored?rate(h.mean_score):'—',h.scored?num(h.correct)+' / '+h.scored+' ('+rate(h.correct/h.scored)+')':'—'];
 }));
 el('outcomes').textContent='기존 방식에 맡긴 '+b.fallback.calls+'회 중 실제로 대기를 취소한 경우는 '+a.changes+'회입니다. 후속 관측이 부족한 '+(b.trusted.calls+b.fallback.calls-b.trusted.scored-b.fallback.scored)+'건은 평가에서 제외했습니다.';
 el('audit').textContent='세 방식에서 송금 '+num(modes.reduce((sum,m)=>sum+a.counts[m].requests,0))+'건을 승인 순서대로 재생했습니다. 모든 원장의 시작 및 종료 총액은 '+num(g.total)+'입니다.';
 showTrial();
}
const log=()=>group().logs[+el('trial').value];
function showTrial(){
 const r=log();
 el('summary').textContent='이 회차의 판단 '+r.decisions.length+'회 · 기존 방식 복귀 '+r.fallbacks+'회 · 실제 대기 취소 '+r.overrides+'회';
 el('bars').innerHTML='';
 r.decisions.forEach((d,i)=>{
   const b=document.createElement('button');
   b.setAttribute('aria-label',(i+1)+'차 신뢰도 '+rate(d.confidence));
   b.innerHTML='<b>'+(d.fallback?'복귀':d.action==='plan'?'계획':'대기')+'</b><div class="barbox"><i class="'+(d.fallback?'back':'trust')+'" style="height:'+100*d.confidence+'%"></i></div><span>'+(i+1)+'</span>';
   b.onclick=()=>select(i);el('bars').appendChild(b);
 });
 el('bars').scrollLeft=0;
 if(r.decisions.length)select(0);else el('decision').textContent='시점 판단이 발생하지 않았습니다.';
}
function select(i){
 const r=log(),d=r.decisions[i],o=r.outcomes.find(q=>q.at===d.at);
 const reason={cold:'비교할 과거 표본이 없습니다.',low_confidence:'신뢰도가 기준보다 낮습니다.',no_cross_signal:'교차 송금 신호가 약합니다.',trusted:'신뢰도 기준을 충족했습니다.'};
 const timing={confirm_pattern:'패턴 확인 대기',wait_for_savings:'비용 회수 대기',plan:'계획 계산'};
 Array.from(el('bars').children).forEach((b,j)=>b.setAttribute('aria-pressed',i===j));
 let after='아직 결과가 확정되지 않았습니다.';
 if(o)after=num(o.resolved)+'건 완료 후 평가 · 당시 배치에서 표본 '+o.sample+'건 중 '+o.cross+'건이 파티션을 넘었습니다. 원래 제안과 관측이 '+(o.correct?'일치했습니다.':'달랐습니다.');
 const result=r.events.find(q=>q.detected_after===d.at);
 el('decision').innerHTML='<h3>'+num(d.at)+'건 완료 · 신뢰도 '+rate(d.confidence)+'</h3>'+
 '<p>표본 '+d.support+'건 중 원래 배치로 회복한 사례는 '+d.rebounds+'건입니다. '+reason[d.reason]+'</p>'+
 '<div class="call">'+timing[d.proposal]+' → '+timing[d.action]+(result?result.generation?' · '+num(result.moved)+'개 계좌 이동':' · 배치 유지':'')+'<small>'+after+'</small></div>';
}
el('case').onchange=show;el('trial').onchange=showTrial;show();
"""


def render(path=ROOT/"confidence.json"):
    data = json.loads(Path(path).read_text())
    report = summarize(data)
    clean = {}
    for key in CASES:
        if key not in data["cases"]:
            continue
        c = data["cases"][key]
        group = c["runs"]
        logs = []
        for runs in group.values():
            for r in runs:
                a=r["audit"]
                if not a["replay_ok"] or a["opening_total"]!=a["current_total"] or a["minimum_balance_ever"]<500:
                    raise ValueError("audit failure")
        for r in group["confidence"]:
            p = r["policy"]
            conf = p["confidence"]
            events = [{k:e[k] for k in ("detected_after","generation","moved") if k in e} for e in r["events"]]
            logs.append(dict(decisions=p["decisions"],outcomes=conf["outcomes"],
                             fallbacks=conf["fallbacks"],overrides=conf["overrides"],events=events))
        series = list(zip(*[[r["throughput"] for r in group[m]] for m in MODES],strict=True))
        clean[key] = dict(summary=c["summary"],stats=report["cases"][key],series=series,logs=logs,
                          total=group["confidence"][0]["audit"]["current_total"])
    totals = report["totals"]
    audit = (f'전체 송금 {totals["requests"]:,}건과 전환 {totals["moves"]:,}회를 확인했습니다. '
             '계좌별 잔액과 보류액 하한, 영수증, 실제 커밋 시점의 파티션 경로를 검사했습니다.')
    options = "".join(f'<option value="{k}">{CASES[k]}</option>' for k in clean)
    return (PAGE.replace("__CSS__",CSS+STYLE).replace("__CASES__",options)
            .replace("__N__",str(data["trials"])).replace("__AUDIT__",audit).replace("__JS__",JS)
            .replace("__DATA__",json.dumps(clean,separators=(",",":")).replace("<","\\u003c")))


if __name__=="__main__":
    (ROOT/"confidence.html").write_text(render())
