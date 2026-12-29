"""Standalone interactive report generated from bench_migration measurements."""
import json
from pathlib import Path

from report import CSS
from report_commits import table

BASE = Path(__file__).resolve().parent/"results"
NAMES = dict(quiet="이동 계좌 비활성", dense="이동 계좌 활성", single="한 쌍만 이동",
             pairs="두 쌍 이동", large="큰 원장 · 두 쌍", wide="네 쌍 동시 이동")
MODES = {"global":"전역","staged":"단계별","parallel":"병렬","auto":"자동 선택"}
STYLE = """
header{color:var(--green)}main{max-width:1020px}h1{margin-top:26px}h3{margin:0 0 9px}
.lead{padding-bottom:24px}.lead small{color:#b0eddc}.lead h2{margin:5px 0}.ratio{white-space:nowrap}
.filters,.small{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.filters{margin:20px 0 14px;justify-content:flex-start;gap:24px}select{margin-left:10px;padding:7px 13px}
.grid{display:grid;grid-template-columns:1fr 1fr 1fr;border-bottom:1px solid var(--rule)}
.grid>div{padding:16px 23px;border-right:1px solid var(--rule)}.grid>div:last-child{border:0}
.grid b{display:block;font-size:21px;letter-spacing:-.04em;margin:3px 0}.bad{color:#a14b15}
.pad{padding:22px 25px}.small h3{margin:0}.small label{font-size:14px}
.scroll{margin:13px 0}.scroll table{font-size:14px}.scroll td{padding:8px 10px}
.rail{min-width:68px;background:#ebf0f1;height:13px;overflow:hidden;border-radius:2px}.rail i{display:block;background:#8ca0ac;height:100%}
tr.pick{background:#eaf6f1}tr.pick th{font-weight:bold}tr.pick i{background:#007863}
details{margin-top:15px;margin-bottom:0}.ratio.worse{color:#ffbe92}td:last-child{color:inherit}
.decisions{display:flex;gap:6px;flex-wrap:wrap;margin:14px 0}button{font:inherit;font-size:13px;padding:6px 9px;cursor:pointer;border:1px solid #acbdb8;border-radius:5px;background:white;color:var(--ink)}
button[aria-pressed=true]{background:var(--ink);color:white;border-color:var(--ink)}
.insight{background:#f0f6f3;padding:12px 15px;border-radius:7px;margin:12px 0}
.insight small{margin-top:6px}.audit{background:#e3f3ed;border-color:#c0e1d2}.audit p{color:#275248}
footer{border-top:1px solid #a5bbb3;font-size:14px;padding-top:10px}.note{margin:10px 0 0}
@media(max-width:720px){.pad,.lead{padding:17px 13px}.filters{gap:9px}.filters label{display:flex;justify-content:space-between;align-items:center;width:100%}.filters select{width:70%;font-size:14px}
.grid{grid-template-columns:1fr;padding:9px 12px}.grid>div{border:0;padding:5px 0;display:flex;gap:7px;align-items:baseline;justify-content:space-between;flex-wrap:wrap}.grid b{font-size:16px}
.grid small{font-size:12px}.ratio{font-size:31px}.scroll td,.scroll th{font-size:12px;padding:7px 6px}.small{gap:5px}
header{letter-spacing:0}header span{text-align:right}.small select{font-size:13px;margin-left:6px}
.decisions{gap:4px}button{padding:5px 8px;font-size:12px}.rail{min-width:40px}.scroll .bars{display:none}}
"""

BODY = """
<div class="filters">
<label>실험 조건<select id="case">__CASES__</select></label>
<label>비교 기준<select id="baseline"><option value="staged">단계별 전환</option><option value="global">전역 전환</option><option value="parallel">병렬 전환</option></select></label>
</div>
<section aria-live="polite"><div id="lead" class="lead"></div><div class="grid" id="grid"></div>
<div class="pad"><h3>같은 송금과 이동 계획에서 네 방식 비교</h3><div class="scroll" id="comparison"></div>
<div class="insight" id="finding"></div>
<small>각 방식에 같은 초기 잔액과 송금 목록을 주고 순서를 바꿔 측정했습니다. 자동 선택은 전환 시점에 비용을 계산합니다. 병렬로 지정해도 독립적인 쌍이 하나뿐이면 작업자 한 명만 사용합니다.</small>
<details><summary>회차별 자동 선택과 비교 기준의 차이</summary><div class="scroll" id="trials"></div></details>
</div></section>
<section class="pad"><div class="small"><h3>컴파일러가 선택한 이유</h3><label>실행 회차<select id="trial"></select></label></div>
<p id="distribution"></p><div id="buttons" class="decisions"></div>
<div id="decision"></div>
<small>비용 점수는 예상 전환 시간과 송금 작업자가 기다릴 것으로 예상한 시간을 더한 값입니다. 점수가 가장 낮은 방식을 택했습니다. 이 추정치는 전환이 끝난 후 측정한 시간과 다를 수 있습니다.</small></section>
"""

SCRIPT = """
const data=__DATA__, modes=__MODES__;
const el=id=>document.getElementById(id);
const num=x=>Math.round(x).toLocaleString('ko-KR'), ms=x=>(x/1e6).toFixed(3);
const diff=(x,y)=>(y>=x?'+':'')+((y/x-1)*100).toFixed(1)+'%';
const tbody=(head,rows)=>'<table><thead><tr>'+head.map((h,i)=>i===0?'<th>'+h+'</th>':'<td>'+h+'</td>').join('')+
  '</tr></thead><tbody>'+rows.map(([key,...values])=>'<tr class="'+(key?'pick':'')+'">'+values.map((v,i)=>i===0?'<th>'+v+'</th>':'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
const scenario=()=>data[el('case').value];
const cases=Object.keys(modes);
function show() {
 const c=scenario(), b=el('baseline').value, old=c.summary[b], now=c.summary.auto;
 el('lead').innerHTML='<div><small>계좌 '+num(c.accounts)+'개 중 '+num(c.moving)+'개 이동</small>'+
    '<h2>초당 '+num(old.apply_s)+' → '+num(now.apply_s)+'건</h2><p>'+modes[b]+' 전환에서 자동 선택으로 바꾼 결과입니다. 사전 배치 계획을 실행하는 시간과 동시 송금 시간을 함께 쟀습니다.</p></div>'+
    '<div class="ratio '+(now.apply_s<old.apply_s?'worse':'')+'">'+diff(old.apply_s,now.apply_s)+'<span>커밋 처리량 변화</span></div>';
 const stats=[['건당 커밋 대기','commit_wait_ns',num,'ns'],['재배치 한 번당 시간','migration_ns',ms,'ms'],['커밋 처리량','apply_s',num,'건/초']];
 el('grid').innerHTML=stats.map(([title,k,fmt,unit])=>'<div><small>'+title+' · '+unit+'</small><b>'+fmt(old[k])+' → '+fmt(now[k])+'</b><small class="'+((k==='apply_s'?now[k]<old[k]:now[k]>old[k])?'bad':'good')+'">'+diff(old[k],now[k])+'</small></div>').join('');
 const best=cases.slice(0,3).sort((a,b)=>c.summary[b].apply_s-c.summary[a].apply_s)[0];
 const max=Math.max(...cases.map(k=>c.summary[k].apply_s));
 el('comparison').innerHTML=tbody(['방식','대기 ns','이동 ms','최대 동시 쌍','처리량 건/초',''],cases.map(k=>{
    const r=c.summary[k];return [k==='auto',modes[k],num(r.commit_wait_ns),ms(r.migration_ns),c.peak[k]||"—",num(r.apply_s),'<div class="rail"><i style="width:'+r.apply_s/max*100+'%"></i></div>'];
 }));
 const log=c.runs.auto.flatMap(x=>x.phases);
 const wins=c.runs.auto.filter((r,i)=>r.apply_s>c.runs[b][i].apply_s).length;
 el('finding').innerHTML='<b>자동 선택이 '+c.runs.auto.length+'회 중 '+wins+'회 더 빨랐습니다.</b> 고정 방식 중 처리량이 가장 높았던 '+modes[best]+' 전환과 비교한 자동 선택의 처리량 변화는 '+diff(c.summary[best].apply_s,now.apply_s)+'입니다.'+
 '<small>자동 선택의 전환 '+log.length+'번 중 '+log.filter(p=>p.overlap_ns>0).length+'번에서 두 쌍 이상의 잠금 보유 시간이 겹쳤습니다. 표의 동시 쌍 수는 전체 회차의 최댓값입니다.</small>';
 el('trials').innerHTML=tbody(['회차','기준 건/초','자동 건/초','대기 변화','이동 변화','처리량 변화'],c.runs.auto.map((r,i)=>{
   const x=c.runs[b][i];return [false,i+1,num(x.apply_s),num(r.apply_s),diff(x.commit_wait_ns,r.commit_wait_ns),diff(x.migration_ns,r.migration_ns),diff(x.apply_s,r.apply_s)];
 }));
 el('distribution').textContent='자동 선택 결과는 '+Object.entries(now.selected).map(([k,v])=>modes[k]+' '+v+'회').join(', ')+'입니다.';
 el('trial').innerHTML=c.runs.auto.map((r,i)=>'<option value="'+i+'">'+(i+1)+'회차</option>').join('');
 showTrial();
}
function showTrial(){
 const phases=scenario().runs.auto[+el('trial').value].phases;
 el('buttons').innerHTML='';
 phases.forEach((p,i)=>{
    const button=document.createElement('button');
    button.innerText=(i+1)+'차 전환 · '+modes[p.selected];button.onclick=()=>selectMove(p,i);
    el('buttons').appendChild(button);
 });
 selectMove(phases[0],0);
}
function selectMove(phase,index){
 Array.from(el('buttons').children).forEach((b,i)=>b.setAttribute('aria-pressed',i===index));
 const d=phase.decision;
 el('decision').innerHTML='<div class="insight">관측 '+num(d.observed)+'건 · 잠금 경합률 '+(100*d.blocked_rate).toFixed(2)+'% · 독립 쌍 최대 '+d.width+'개'+
   '<small>선택한 작업자 '+d.workers+'명 · '+(phase.selected==='global'?'전체 원장 교체':'실측 최대 동시 쌍 '+phase.peak+'개')+' · 실측 전환 시간 '+ms(phase.migration_ns)+' ms</small></div>'+
   '<div class="scroll">'+tbody(['후보','작업자','예상 전환 ms','예상 대기 ms','비용 점수 ms'],Object.entries(d.costs).map(([key,v])=>[key===d.selected,modes[key],v.workers,ms(v.publication_ns),ms(v.service_loss_ns),ms(v.cost_ns)]))+'</div>';
}
el('trial').onchange=showTrial;el('case').onchange=el('baseline').onchange=show;
show();
"""


def render(path=BASE/"migration.json"):
    path = Path(path)
    data = json.loads(path.read_text())
    scenarios = data["cases"]
    count = 0
    for case in scenarios.values():
        case["peak"] = {}
        for mode,runs in case["runs"].items():
            case["peak"][mode] = max((p["peak"] for r in runs for p in r["phases"]
                                      if p["selected"] != "global"), default=0)
            for r in runs:
                for p in r["phases"]:
                    if not p["replay_ok"] or p["total"] != case["accounts"]*10000000 or p["minimum"] < 100:
                        raise ValueError("audit failed")
                    if mode=="auto":
                        d = p["decision"]
                        if p["selected"] != min(d["costs"],key=lambda k:d["costs"][k]["cost_ns"]):
                            raise ValueError("optimizer mismatch")
                if mode!="auto":
                    del r["phases"]
                count += r["requests"]
    opts = "".join(f'<option value="{k}" {"selected" if k=="wide" else ""}>{NAMES[k]} · {v["accounts"]:,}개</option>'
                   for k,v in scenarios.items())
    body = BODY.replace("__CASES__",opts) if scenarios else ""
    script = (SCRIPT.replace("__DATA__",json.dumps(scenarios,separators=(",",":")))
              .replace("__MODES__",json.dumps(MODES,ensure_ascii=False))) if scenarios else ""
    if "live" in data:
        live = data["live"]
        for runs in live["runs"].values():
            for r in runs:
                a = r["audit"]
                if a["opening_total"]!=a["current_total"] or not a["replay_ok"] or a["minimum_balance_ever"]<500:
                    raise ValueError("live ledger mismatch")
                count += a["commits"]
        rows = [[MODES[k],f'{s["commit_wait_ns"]:,.0f}',f'{s["planning_and_move_ns"]/1e6:.3f}',
                 f'{s["requests_s"]:,.0f}'] for k,s in live["summary"].items()]
        body += f"""<section class="pad"><h3>자동 감지부터 응답까지 · 128개 계좌</h3>
        <p>이 실험에서는 에이전트의 담당 그룹을 예고 없이 바꿨습니다. 변경 후 {data['rounds']*data['agents']*3:,}건을 대상으로 입력 변환, 감지, 계획, 전환과 응답 생성을 포함했습니다.</p>
        {table(['방식','건당 대기 ns','계획과 전환 ms','응답 건/초'],rows)}
        <small>계획과 전환은 한 실행에 발생한 모든 계획 계산과 이동 시간의 합계입니다. 원장이 작을 때 병렬 작업자를 준비하고 동기화하는 비용도 함께 반영됩니다.</small></section>"""
    page = f"""<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>VDB · 병렬 재배치와 비용 기반 선택</title>
    <style>{CSS}{STYLE}</style><main><header><strong>VDB</strong><span>동시 송금 실험 · 비용 기반 재배치</span></header>
    <h1>어떤 방식으로 계좌를 옮기는 게 유리할까</h1>
    <p>에이전트 {data['agents']}개가 동시에 송금합니다. 컴파일러는 안전하게 실행할 수 있는 방식 중에서 이동량과 잠금 경합을 고려해 전환 방식을 고릅니다.</p>
    {body}<section class="pad audit"><h3>{count:,}건 검산 · 총액 보존 확인</h3>
    <p>커밋 순서대로 송금 내역을 재생해 개별 잔액과 보류액 하한을 확인했습니다. 각 원장의 시작 총액과 종료 총액이 일치했습니다.</p></section>
    <footer><b>측정 방법</b><p>조건과 방식별 {data['trials']}회 중앙값입니다. 같은 계획을 비교할 때는 한 실행의 전환 {data['periods']}번에 걸린 평균 시간을 구한 뒤 중앙값을 계산했습니다. 건당 대기는 파티션 잠금, 요청 ID 잠금, 전역 진입 대기를 합쳐 요청 수로 나눈 값입니다.</p>
    <p>미리 준비한 계획의 실행과 자동 감지를 포함한 실험은 측정 범위가 다릅니다. 단일 프로세스의 인메모리 결과이며 처리량은 실행 환경과 스레드 배정에 따라 달라집니다.</p></footer></main>
    <script>{script}</script></html>"""
    path.with_suffix(".html").write_text(page,encoding="utf-8")


if __name__=="__main__":
    render()
