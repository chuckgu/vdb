"""Render a standalone Korean report, with one observation per published move."""
import json
from pathlib import Path
from statistics import mean

from report import CSS

BASE = Path(__file__).resolve().parent / "results"
NAMES = {"live":"자동 감지 · 계좌 그룹 변경", "traffic":"계획 고정 · 접근 범위 변경",
         "width":"계획 고정 · 이동 규모 변경"}
STYLE = """
main{max-width:1020px}header{color:var(--green)}.lead{padding-bottom:24px}.lead small{color:#a0ddc9}
.pad{padding:22px 26px}.nav,.keys,.row{display:flex;align-items:center;flex-wrap:wrap;gap:14px}
.nav{justify-content:space-between;margin:21px 0 14px}.nav label,.row label{display:flex;align-items:center;gap:12px}
.row{justify-content:space-between;margin-bottom:12px}.row h3{margin:0}.row select{font-size:14px}
.ratio{white-space:nowrap}.ratio.bad{color:#ffb087}.bad{color:#a14a19}.good,.bad{font-weight:700}
td:last-child{color:inherit}tbody tr:last-child>*{border:0}.scroll{margin:10px 0 14px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);border-bottom:1px solid var(--rule)}
.tiles div{border-right:1px solid var(--rule);padding:16px 26px}.tiles div:last-child{border:none}
.tiles b{display:block;font-size:23px;letter-spacing:-.03em}details{margin:16px 0 0}
.keys{gap:18px;font-size:13px;color:var(--muted);margin:14px 0 0}.keys i{display:inline-block;width:14px;height:4px;vertical-align:middle;margin-right:6px}
button{cursor:pointer;background:#fff;border:1px solid #a9bcb8;color:var(--ink);font:inherit;font-size:13px;border-radius:5px;padding:4px 9px}
button[aria-pressed=true]{background:var(--ink);border-color:var(--ink);color:white}
button:hover{border-color:var(--green)}.moves{display:flex;flex-wrap:wrap;gap:5px;margin:9px 0 17px}
#chart svg{display:block;width:100%;height:auto}#chart{margin-bottom:0}
.focus{background:#eaf5ef}.focus th{font-weight:bold}.status{padding:12px 16px;border-radius:7px;background:#edf5f2;margin-top:10px}
.status small{margin-top:2px}.audit{background:#e3f3ed;border-color:#b9dccc}.audit p{color:#244d42}
footer{font-size:13px;color:var(--muted);border-top:1px solid #acbebb;padding-top:14px}
@media(max-width:720px){.nav label{width:100%;justify-content:space-between;gap:4px}.nav select{font-size:14px;max-width:73%}
.pad,.lead{padding:16px 12px}.tiles{grid-template-columns:1fr;padding:8px 12px}.tiles div{display:flex;gap:6px;align-items:center;justify-content:space-between;border:0;padding:4px 0}
.tiles b{font-size:16px}.ratio{font-size:31px}.ratio span{font-size:12px}.keys{gap:8px}#chart text{font-size:20px}
.row{gap:8px}.scroll td,.scroll th{padding:8px 5px;font-size:12px}header span{text-align:right}header{letter-spacing:0}
.movetext{font-size:13px}button{padding:4px 7px}.row select{padding:6px 10px}.status{padding:10px}}
"""
PAGE = """
<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VDB · 재배치 비용 모델의 온라인 보정</title><style>__CSS__</style>
<main><header><strong>VDB</strong><span>비용 모델 실험　/　에이전트 __AGENTS__개 동시 송금</span></header>
<h1>전환 비용을 학습하면 무엇이 달라질까</h1>
<p>기존 자동 선택과 실행 결과로 예측을 보정하는 자동 선택을 비교했습니다. 각 회차는 학습 이력이 없는 원장으로 시작합니다.</p>
<div class="nav"><label>실험 조건<select id="case">__OPTIONS__</select></label><small>__TRIALS__회 반복 · 두 방식의 실행 순서 교대</small></div>
<section aria-live="polite"><div class="lead" id="lead"></div><div class="tiles" id="tiles"></div>
<div class="pad"><h3>각 방식이 실제로 선택한 전략의 성능</h3><div id="metrics" class="scroll"></div>
<small id="scope"></small><details><summary>회차별 결과 보기</summary><div id="trials" class="scroll"></div>
<small>각 칸은 기존 → 보정 순입니다. 같은 회차 안에서는 두 방식에 똑같은 송금을 입력했습니다.</small></details></div></section>
<section class="pad"><div class="row"><h3>같은 전환을 두 모델로 예측하면</h3><label>보정 실행<select id="trial"></select></label></div>
<p id="shadow"></p><small>보정 모델이 선택해 실행한 전환만 모았습니다. 전환마다 두 예측을 같은 실측값과 대조하므로 선택한 전략의 차이가 사라집니다.</small>
<div class="keys"><span><i style="background:#182e3a"></i>실측 비용</span><span><i style="background:#c06620"></i>기존 예측</span><span><i style="background:#008469"></i>보정 예측</span></div>
<div id="chart" class="scroll"></div>
<small>세로축은 비용 점수(ms)입니다. 아래에서 전환 번호를 선택하면 당시의 후보와 실측값이 표시됩니다.</small>
<div id="moves" class="moves"></div><div id="focus"></div>
<small>예측은 전략별 전환 시간과 작업자당 대기 손실을 합한 값입니다. 완료한 전환에서만 두 항목을 따로 학습합니다. 표본은 해당 후보와 조건이 일치하는 최근 최대 9건입니다.</small></section>
<section class="audit pad"><h3>총액과 계좌별 잔액 검증</h3><p id="total"></p><small>__AUDIT__</small></section>
<footer>비용 모델은 증명이 끝난 전환 방식의 순위만 바꿉니다. 실행 중에는 실제 잔액과 보류액, 소유 파티션, 요청 ID를 확인합니다. 짧은 병렬 측정은 운영체제의 스레드 배치와 다른 송금의 영향도 받습니다. 이 결과로 모든 환경에서의 성능 향상을 보장할 수 없습니다.</footer></main>
<script>const data=__DATA__;</script><script>__SCRIPT__</script></html>
"""
SCRIPT = """
const el=id=>document.getElementById(id), mode={global:'전역',staged:'단계별',parallel:'병렬'};
const pattern={quiet:'비이동 계좌만 접근',dense:'전체 계좌 접근',single:'한 쌍',pairs:'두 쌍',wide:'네 쌍'};
const num=n=>Math.round(n).toLocaleString('ko-KR'), ms=n=>(n/1e6).toFixed(3), us=n=>(n/1e3).toFixed(3);
const diff=(a,b)=>100*(b/a-1);
function change(a,b,higher=false){
 const x=diff(a,b),v=(x>0?'+':'')+x.toFixed(2)+'%';
 return '<span class="'+((higher?x:-x)>=0?'good':'bad')+'">'+v+'</span>';
}
function table(labels,rows,focus=-1){
 return '<table><thead><tr>'+labels.map((x,i)=>i?'<td>'+x+'</td>':'<th>'+x+'</th>').join('')+
 '</tr></thead><tbody>'+rows.map(([h,...row],i)=>'<tr class="'+(i===focus?'focus':'')+'"><th>'+h+
 '</th>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
}
const current=()=>data[el('case').value], run=()=>current().learned[+el('trial').value];
function show(){
 const c=current(), k=el('case').value, a=c.summary.fixed,b=c.summary.learned;
 const intro={
  live:'매 구간 계좌 그룹을 다시 섞었습니다. DB가 송금 내역에서 변화를 감지해 배치와 전환 방식을 모두 결정했습니다.',
  traffic:'같은 896개 계좌를 옮겼습니다. 이동하지 않는 계좌만 쓸 때와 전체 계좌를 쓸 때를 네 번의 전환마다 교대했습니다.',
  width:'한 쌍에서 두 쌍, 네 쌍으로 이동 범위를 넓히는 순서를 두 번 반복했습니다. 전환당 이동량은 2,048개부터 32,768개까지입니다.'
 };
 const err=diff(a.mae_ns,b.mae_ns);
 el('lead').innerHTML='<div><small>계좌 '+num(c.accounts)+'개 · 회차당 '+num(a.requests)+'건</small><h2>'+el('case').selectedOptions[0].text+
 '</h2><p>'+intro[k]+'</p></div><div class="ratio '+(err>0?'bad':'')+'">'+(err>0?'+':'')+err.toFixed(1)+'%<span>방식별 평균 절대 오차 변화</span></div>';
 const metrics=[['예측 MAE (ms)','mae_ns',ms],['커밋 대기 (µs/건)','commit_wait_ns',us],
 ['누적 재배치 (ms)','migration_total_ns',ms],['처리량 (건/초)','throughput',num,true],['전환당 평균 (ms)','migration_ns',ms]];
 el('tiles').innerHTML=metrics.slice(1,4).map(([title,key,f,up])=>'<div><small>'+title+'</small><b>'+f(b[key])+'</b>'+change(a[key],b[key],up)+'</div>').join('');
 const wins=(key,up)=>c.fixed.filter((r,i)=>up?r[key]<c.learned[i][key]:r[key]>c.learned[i][key]).length;
 el('metrics').innerHTML=table(['지표','기존','보정','변화','개선 회차'],metrics.map(([t,key,f,up])=>[t,f(a[key]),f(b[key]),change(a[key],b[key],up),wins(key,up)+' / '+c.fixed.length]));
 el('scope').textContent='회차별 결과의 중앙값입니다. 커밋 대기는 계좌, 요청 ID, 전역 진입 대기를 합산했습니다. '+
 (k==='live'?'처리량은 입력 검증부터 응답까지 포함합니다. 누적 재배치는 배치 계획부터 전환과 학습까지 합한 시간입니다.':
 '처리량은 준비된 입력의 커밋 구간에서 측정했습니다. 누적 재배치에는 전략 선택과 전환, 학습이 포함됩니다. 사전 배치 계획은 제외했습니다.');
 el('trials').innerHTML=table(['회차','MAE (ms)','대기 (µs)','누적 (ms)','건/초','전환 수'],c.fixed.map((r,i)=>[i+1,...metrics.slice(0,4).map(([,key,f])=>f(r[key])+' → '+f(c.learned[i][key])),r.moves+' → '+c.learned[i].moves]));
 el('shadow').innerHTML='전체 '+num(c.observations)+'회에서 평균 절대 오차는 기존 '+ms(c.raw)+' ms, 보정 '+ms(c.adjusted)+' ms로 '+change(c.raw,c.adjusted)+' 변했습니다. 기존 모델의 1순위와 다른 전략을 '+c.changed+'회 선택했습니다.';
 el('trial').innerHTML=c.learned.map((r,i)=>'<option value="'+i+'">'+(i+1)+'회차</option>').join('');
 el('total').textContent='회차마다 시작과 종료 총액은 '+num(a.total)+'으로 같았습니다. 두 방식에서 송금 '+num(c.requests)+'건과 전환 '+num(c.moves)+'회를 검증했습니다.';
 chooseRun();
}
function chooseRun(){
 const phases=run().phases;
 el('moves').innerHTML='';
 phases.forEach((p,i)=>{
   const b=document.createElement('button');b.innerText=(i+1);b.setAttribute('aria-label',(i+1)+'차 '+mode[p.selected]+' 전환');
   b.onclick=()=>select(i);el('moves').appendChild(b);
 });
 select(0);
}
function select(index){
 const phases=run().phases, p=phases[index],d=p.decision,f=p.feedback;
 Array.from(el('moves').children).forEach((b,i)=>b.setAttribute('aria-pressed',i===index));
 const lines=[['#182e3a',r=>r.actual.cost_ns],['#c06620',r=>r.base_ns],['#008469',r=>r.predicted_ns]];
 const top=Math.ceil(Math.max(...lines.flatMap(([,read])=>phases.map(e=>read(e.feedback))))/1e5)*1e5;
 const x=i=>60+768*i/Math.max(1,phases.length-1), y=n=>192-168*n/top;
 const ticks=[0,.25,.5,.75,1].map(q=>'<path d="M60 '+y(q*top)+'H828" stroke="#d8e3df"/><text x="49" y="'+(4+y(q*top))+'" text-anchor="end">'+(q*top/1e6).toFixed(top>=1e7?1:2)+'</text>').join('');
 const points=lines.map(([color,read],j)=>{
  const pts=phases.map((p,i)=>[x(i),y(read(p.feedback))]);
  return '<polyline points="'+pts.join(' ')+'" fill="none" stroke="'+color+'" stroke-width="2.5" '+(j===1?'stroke-dasharray="6 4"':'')+'/>'+
    pts.map(([a,b],i)=>'<circle cx="'+a+'" cy="'+b+'" r="'+(i===index?5:2.6)+'" fill="'+color+'"/>').join('');
 }).join('');
 const labels=phases.map((_,i)=>'<text x="'+x(i)+'" y="216" text-anchor="middle">'+(i+1)+'</text>').join('');
 el('chart').innerHTML='<svg role="img" aria-label="전환별 실측 비용과 두 모델의 예측" viewBox="0 0 854 230" font-size="13" fill="#516470"><rect x="'+(x(index)-11)+'" width="22" y="12" height="186" fill="#dcefe8"/>'+ticks+labels+points+'</svg>';
 const context=p.pattern?pattern[p.pattern]:num(p.detected_after)+'건 관측 후';
 el('focus').innerHTML='<div class="status">'+(index+1)+'차 · '+context+' · '+num(d.moved)+'개 이동'+
 '<small>기존 1순위 '+mode[d.base_selected]+' → 선택 '+mode[d.selected]+' · 경합률 '+(100*d.blocked_rate).toFixed(1)+'% · 이전 학습 '+d.model_version+'회</small></div>'+
 '<div class="scroll">'+table(['후보','작업자','표본','기존 ms','보정 ms','실측 ms'],Object.keys(d.costs).map(k=>[mode[k],d.costs[k].workers,d.costs[k].samples,ms(d.base_costs[k].cost_ns),ms(d.costs[k].cost_ns),d.selected===k?ms(f.actual.cost_ns):'—']),Object.keys(d.costs).indexOf(d.selected))+'</div>'+
 '<p class="movetext">실측 전환 '+ms(f.actual.publication_ns)+' ms + 대기 손실 '+ms(f.actual.service_loss_ns)+' ms · 절대 오차 '+ms(f.base_abs_error_ns)+' → '+ms(f.abs_error_ns)+' ms</p>';
}
el('case').onchange=show;el('trial').onchange=chooseRun;show();
"""


def render(path=BASE/"calibration.json"):
    raw = json.loads(path.read_text())
    data = {}
    count = transitions = 0
    for key in NAMES:
        if key not in raw["cases"]:
            continue
        c = raw["cases"][key]
        all_runs = c["runs"]["fixed"]+c["runs"]["learned"]
        learn = c["runs"]["learned"]
        if not all(p["replay_ok"] and p["total"]==r["total"] for r in all_runs for p in r["phases"]):
            raise ValueError("audit failure")
        phases = [p for r in learn for p in r["phases"]]
        fields = ("moves","mae_ns","throughput","migration_total_ns","migration_ns","commit_wait_ns")
        item = dict(summary=c["summary"], accounts=c["accounts"], observations=len(phases),
                    requests=sum(r["requests"] for r in all_runs), moves=sum(r["moves"] for r in all_runs),
                    raw=mean(p["feedback"]["base_abs_error_ns"] for p in phases),
                    adjusted=mean(p["feedback"]["abs_error_ns"] for p in phases),
                    changed=sum(r["changed"] for r in learn))
        for mode, runs in c["runs"].items():
            item[mode] = [{k:r[k] for k in fields} for r in runs]
            if mode=="learned":
                for record, r in zip(item[mode], runs):
                    record["phases"] = [{k:p[k] for k in ("detected_after","pattern","decision","selected","feedback")
                                         if k in p} for p in r["phases"]]
        count += item["requests"]
        transitions += item["moves"]
        data[key] = item
    options = "".join(f'<option value="{k}">{NAMES[k]}</option>' for k in data)
    audit = (f"전체 실험에서 송금 {count:,}건과 재배치 {transitions:,}회를 검사했습니다. "
             "초기 잔액에서 승인 순서대로 송금을 다시 적용한 결과가 영수증 및 최종 원장과 일치했습니다.")
    return (PAGE.replace("__CSS__", CSS+STYLE).replace("__AGENTS__",str(raw["agents"]))
            .replace("__TRIALS__",str(raw["trials"])).replace("__OPTIONS__",options)
            .replace("__AUDIT__",audit).replace("__SCRIPT__",SCRIPT)
            .replace("__DATA__",json.dumps(data,separators=(",",":")).replace("<","\\u003c")))


if __name__=="__main__":
    (BASE/"calibration.html").write_text(render())
