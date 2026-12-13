'use strict';
const $ = id => document.getElementById(id);
const icons = {
 grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
 clock:'M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l3 2',
 download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
 settings:'M3 7h3m4 0h11M3 17h11m4 0h3M6 5h4v4H6zM14 15h4v4h-4z'
};
for(const el of document.querySelectorAll('[data-icon]')){
 el.insertAdjacentHTML('afterbegin','<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+icons[el.dataset.icon]+'"/></svg>');
}
const names={v0:'小市值策略 V0',demo:'双均线策略'};
const labels={stress:'2015 年 6–7 月 · 压力测试',jan:'2012 年 1 月',feb:'2012 年 2 月',demo:'2024 年 · 合成行情'};
const strategy=id=>id==='demo'?'demo':'v0';
const title=r=>names[strategy(r.sample)]+(r.sample==='demo'?'（合成）':r.pool?' · 换池实验':'');
const fmt=(v,n=2)=>v==null?'—':Number(v).toLocaleString('zh-CN',{minimumFractionDigits:n,maximumFractionDigits:n});
const pct=v=>(v>0?'+':'')+fmt(v*100)+'%';
const color=v=>v>0?'up':v<0?'down':'';
const esc=v=>String(v??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const row=(values,tag='td')=>'<tr>'+values.map(v=>'<'+tag+'>'+v+'</'+tag+'>').join('')+'</tr>';
const header=cols=>'<thead>'+row(cols,'th')+'</thead>';
let samples, runs, result, points, mode=0, tab=0, page=0, rows, cols, hover=-1, pools={};
const select=(id,values,label=x=>x)=>$(id).replaceChildren(...values.map(v=>new Option(label(v),v)));
function warn(message=''){
 $('error').textContent=message;
 $('error').hidden=!message;
 if(message) window.scrollTo(0,0);
}
async function api(path,data){
 const res=await fetch(path,data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{});
 const body=await res.json();
 if(!res.ok) throw Error(body.error);
 return body;
}
function configure(r){
 const type=$('strategy').value, demo=type==='demo';
 select('sample',Object.keys(samples).filter(k=>strategy(k)===type),k=>labels[k]);
 if(r) $('sample').value=r.sample;
 $('ma').hidden=!demo;
 $('poolLabel').hidden=demo;
 $('inspect').hidden=demo;
 $('pool').disabled=demo;
 select('pool',['',...Object.keys(pools)],k=>k?pools[k].source+' · '+k.slice(0,6):'全市场（V0 原始范围）');
 if(r?.pool){
  if(!pools[r.pool])$('pool').add(new Option('历史版本已移除',r.pool));
  $('pool').value=r.pool;
 }
 for(const id of ['fast','slow']){
  $(id).disabled=!demo;
  if(r?.[id]) $(id).value=r[id];
 }
 const rules=demo?['模拟单股','次日开盘','0.05%']:['池内最小市值 120 只','09:35','0.123%'];
 $('rules').innerHTML=['选股范围','撮合时间','佣金','单边滑点'].map((k,i)=>'<dt>'+k+'</dt><dd>'+[rules[0],rules[1],'万三 · 最低 5 元',rules[2]][i]+'</dd>').join('');
 dates(r);
}
function dates(r){
 const days=samples[$('sample').value];
 select('start',days);
 if(r) $('start').value=r.summary.start;
 endDates(r?.summary.end||days.at(-1));
}
function endDates(last){
 const days=samples[$('sample').value];
 select('end',days.slice($('start').selectedIndex));
 $('end').value=last>=$('start').value?last:days.at(-1);
 count();
}
function count(){
 $('count').textContent=($('end').selectedIndex+1)+' 个交易日';
 const key=$('pool').value,p=pools[key];
 const outside=p&&($('start').value<p.start||$('end').value>p.end);
 const issue=!key?'':!p?'请重新选择可用股票池':p.issue||(outside?'所选日期超出覆盖范围':'');
 $('pool').setCustomValidity(issue);
 $('coverage').textContent=p?(issue||'成分覆盖')+' · '+p.start+' 至 '+p.end:issue;
}
$('pool').onchange=count;
$('strategy').onchange=()=>configure();
$('sample').onchange=()=>dates();
$('start').onchange=()=>endDates($('end').value);
$('end').onchange=count;
$('settings').oninput=$('settings').onchange=()=>{
 if(!result)return;
 const s=result.summary;
 $('dirty').hidden=$('pool').value===(result.pool||'')&&$('sample').value===result.sample&&$('start').value===s.start&&$('end').value===s.end&&
  +$('cash').value===+s.initial_cash&&(!result.fast||(+$('fast').value===result.fast&&+$('slow').value===result.slow));
};
function show(r){
 result=r;
 const s=r.summary;
 $('title').textContent=title(r);
 $('range').textContent=s.start+' 至 '+s.end+'  ·  '+s.days+' 个交易日';
 $('save').disabled=false;
 $('audit').hidden=r.sample==='demo'||!!r.pool;
 $('audit').disabled=false;
 $('dirty').hidden=true;
 $('source').textContent=r.sample==='demo'?'合成行情 · 双均线 '+r.fast+' / '+r.slow+' 日 · 仅供演示':
 '聚宽样本 · 非 ST 且 PB 为正 · 每次从空仓开始'+(r.sample==='stress'?' · 含开盘五分钟成交量与公司行动':' · 未校验开盘五分钟成交量');
 if(r.research)$('source').textContent='聚宽研究导入 · '+r.research+' · '+r.sample.slice(9,17)+
  (s.sha256.dividends?' · 附公司行动':' · 未附公司行动，分红送转待核实')+(s.sha256.factors?' · 附复权因子':'');
 if(r.pool)$('source').textContent=s.universe.source+' · '+s.universe.decision_time+' · '+r.pool.slice(0,12)+' · '+$('source').textContent;
 if(samples[r.sample]){
  $('strategy').value=strategy(r.sample);
  $('cash').value=s.initial_cash;
  configure(r);
 }
 const metrics=[['累计收益率',pct(s.net_return),color(s.net_return)],['最大回撤',fmt(100*s.max_drawdown)+'%'],
  ['期末资产（元）',fmt(s.closing_equity)],['累计费用（元）',fmt(s.fees)],['成交笔数',s.fills]];
 $('metrics').innerHTML=metrics.map(([k,v,c])=>'<div class="metric">'+k+'<strong class="'+(c||'')+'">'+v+'</strong></div>').join('');
 let peak=1;
 points=r.days.map(d=>{
  const nav=d.total_value/s.initial_cash;
  peak=Math.max(peak,nav);
  return [nav-1,nav,nav/peak-1];
 });
 select('day',['',...r.days.map(d=>d.date).reverse()],x=>x||'全部日期');
 $('search').value='';
 $('tabs').lastElementChild.hidden=r.sample==='demo';
 hover=-1;
 choose(0);
 view(false);
}
function view(past){
 $('past').hidden=!past;
 $('workspace').hidden=past;
 $('home').classList.toggle('active',!past);
 $('history').classList.toggle('active',past);
 if(past){
  $('records').innerHTML=header(['对比','运行时间','策略','回测区间','初始资金','收益率','最大回撤','成交笔数','操作'])+'<tbody>'+runs.map((r,i)=>{
   const s=r.summary;
   return row(['<button class="pick" data-pick="'+i+'" aria-label="选择第 '+(i+1)+' 次运行">+</button>',esc(r.created?.replace('T',' ')||'预存结果'),title(r)+(r.research?' · '+esc(r.research):'')+(r.pool?' · '+esc(s.universe.source):'')+(r.fast?' '+Number(r.fast)+' / '+Number(r.slow):''),
    esc(s.start+' 至 '+s.end),fmt(s.initial_cash),'<span class="'+color(s.net_return)+'">'+pct(s.net_return)+'</span>',fmt(s.max_drawdown*100)+'%',Number(s.fills),
    '<button class="link" data-index="'+i+'">查看结果</button>']);
  }).join('')+'</tbody>';
  updatePair();
 }else draw();
}
$('home').onclick=()=>view(false);
$('history').onclick=async()=>{
 try{runs=(await api('/catalog')).history;view(true)}catch(e){warn(e.message)}
};
$('records').onclick=async e=>{
 if(e.target.dataset.pick!=null){
  const id=runs[Number(e.target.dataset.pick)].id;
  if(pair.includes(id))pair=pair.filter(k=>k!==id);
  else if(pair.length<2)pair.push(id);
  updatePair();return;
 }
 if(e.target.dataset.index==null)return;
 try{warn();show(await api('/runs/'+runs[e.target.dataset.index].id))}
 catch(err){warn(err.message)}
};
$('settings').onsubmit=async e=>{
 e.preventDefault();
 const data=Object.fromEntries(['sample','start','end','cash','pool'].map(k=>[k,$(k).value]));
 if(data.sample==='demo') Object.assign(data,{fast:+$('fast').value,slow:+$('slow').value});
 warn();
 $('run').disabled=true;
 $('run').lastElementChild.textContent='计算中…';
 try{
  const r=await api('/run',data);
  runs.unshift({...r,days:undefined});
  show(r);
 }catch(err){warn('回测失败，原结果已保留。'+err.message)}
 finally{$('run').disabled=false;$('run').lastElementChild.textContent='运行回测'}
};

const canvas=document.querySelector('canvas'), ctx=canvas.getContext('2d');
const left=62, right=24;
const chartValue=(v,axis=false)=>mode===1?fmt(v,axis?2:4):axis?fmt(v*100,1)+'%':pct(v);
function draw(){
 const w=canvas.clientWidth,h=canvas.clientHeight;
 if(!w||!points)return;
 const scale=window.devicePixelRatio||1;
 canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
 ctx.scale(scale,scale);
 const values=points.map(p=>p[mode]), n=values.length;
 const base=mode===1?1:0, top=18,bottom=h-34;
 const low=Math.min(base,...values),high=Math.max(base,...values);
 const rough=Math.max((high-low)/5,0.001), power=10**Math.floor(Math.log10(rough));
 const step=[1,1.5,2,2.5,3,4,5,6,8,10].find(x=>x*power>=rough)*power;
 const min=low===high?base-2*step:base+Math.floor((low-base)/step)*step;
 const max=low===high?base+2*step:base+Math.ceil((high-base)/step)*step;
 const x=i=>left+(w-left-right)*(n===1?.5:i/(n-1));
 const y=v=>bottom-(bottom-top)*(v-min)/(max-min);
 function line(x1,y1,x2,y2,c,dash=[]){
  ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.strokeStyle=c;ctx.lineWidth=1;ctx.setLineDash(dash);ctx.stroke();ctx.setLineDash([]);
 }
 ctx.font='12px "Segoe UI",sans-serif';ctx.fillStyle='#79869c';ctx.textAlign='right';
 for(let i=0;i<=Math.round((max-min)/step);i++){
  const v=min+i*step, zero=Math.abs(v-base)<1e-9;
  line(left,y(v),w-right,y(v),zero?'#a8b5ce':'#e4eaf3',zero?[4,4]:[3,3]);
  ctx.fillText(chartValue(zero?base:v,true),left-11,y(v)+4);
 }
 ctx.textAlign='center';
 const ticks=Math.min(n,Math.max(2,Math.floor((w-left-right)/83)+1));
 for(let i=0;i<ticks;i++){
  const k=Math.round(i*(n-1)/Math.max(1,ticks-1));
  ctx.fillText(result.days[k].date.slice(5),x(k),h-8);
 }
 const fill=ctx.createLinearGradient(0,top,0,bottom);
 fill.addColorStop(0,'#3067ff30');fill.addColorStop(1,'#3067ff03');
 ctx.beginPath();values.forEach((v,i)=>ctx.lineTo(x(i),y(v)));
 ctx.lineWidth=2.5;ctx.lineJoin='round';ctx.strokeStyle='#2961f6';ctx.stroke();
 ctx.lineTo(x(n-1),bottom);ctx.lineTo(x(0),bottom);ctx.closePath();ctx.fillStyle=fill;ctx.fill();
 const selected=result.days.findIndex(d=>d.date===$('day').value);
 const k=hover>=0?hover:selected>=0?selected:n-1;
 const px=x(k),py=y(values[k]);
 if(hover>=0||selected>=0)line(px,top,px,bottom,'#8aabfa',[4,3]);
 ctx.beginPath();ctx.arc(px,py,4.5,0,Math.PI*2);ctx.fillStyle='#285df5';ctx.fill();ctx.strokeStyle='white';ctx.lineWidth=2;ctx.stroke();
 const tip=$('tip');
 tip.hidden=hover<0;
 if(hover>=0){
  const d=result.days[k];
  tip.textContent=d.date+'\n'+$('legend').textContent+'   '+chartValue(values[k])+'\n总资产   '+fmt(d.total_value)+' 元\n成交   '+d.requests.filter(o=>o.filled).length+' 笔';
  tip.style.left=Math.max(0,px+tip.offsetWidth+16>w?px-tip.offsetWidth-12:px+12)+'px';
  tip.style.top=Math.max(0,Math.min(py-40,h-tip.offsetHeight))+'px';
 }
}
new ResizeObserver(draw).observe(canvas);
function indexAt(e){
 const ratio=(e.clientX-canvas.getBoundingClientRect().left-left)/(canvas.clientWidth-left-right);
 return Math.round(Math.max(0,Math.min(1,ratio))*(points.length-1));
}
canvas.onpointermove=e=>{if(points){hover=indexAt(e);draw()}};
canvas.onpointerleave=()=>{hover=-1;draw()};
function drill(i){
 $('day').value=result.days[i].date;
 $('search').value='';
 hover=-1;
 if(tab===0&&!result.days[i].requests.some(o=>o.filled))choose(2);
 else refresh();
 $('detail').scrollIntoView({behavior:'smooth',block:'nearest'});
}
canvas.onclick=e=>{if(points)drill(indexAt(e))};
canvas.onkeydown=e=>{
 if(!points)return;
 if(e.key==='Enter'&&hover>=0)drill(hover);
 if(['ArrowRight','ArrowLeft'].includes(e.key)){
  e.preventDefault();
  hover=Math.max(0,Math.min(points.length-1,hover+(e.key==='ArrowRight'?1:-1)));draw();
 }
};
function activate(id,k){Array.from($(id).children).forEach((b,i)=>b.classList.toggle('active',i===k))}
Array.from($('modes').children).forEach((b,i)=>b.onclick=()=>{
 mode=i;activate('modes',i);
 $('legend').textContent=['累计收益率','单位净值','历史峰值回撤'][mode];draw();
});

const statusText={filled:'已成交',below_lot:'不足一手',canceled_no_volume:'无成交量撤单',protection:'超出保护价',
 partial_cash:'资金不足 · 部分成交',insufficient_cash:'资金不足',partial_sellable:'可卖不足 · 部分成交',not_sellable:'不可卖',
 suspended:'停牌',no_open:'缺开盘价',buy_at_upper_limit:'涨停',sell_at_lower_limit:'跌停',missing_price_limits:'缺涨跌停价',
 open_outside_price_limits:'开盘价越界',insufficient_cash_for_fees:'费用不足'};
function choose(i){
 tab=i;activate('tabs',i);$('search').hidden=i===3;refresh();
}
Array.from($('tabs').children).forEach((b,i)=>b.onclick=()=>choose(i));
$('search').oninput=$('day').onchange=refresh;
function refresh(){
 if(!result)return;
 draw();
 page=0;rows=[];
 cols=[
  ['交易日期','证券代码','方向','成交价','成交股数','成交金额','费用','成交后现金'],
  ['交易日期','证券代码','方向','委托股数','成交股数','成交价','费用','状态'],
  ['交易日期','证券代码','持仓股数','可卖股数','平均成本','收盘价','持仓市值','资产占比'],
  ['交易日期','总资产','可用现金','持仓市值','现金分红','单日盈亏','累计收益率','回撤'],
  ['交易日期','证券代码','候选排名','期初股数','收盘股数','委托笔数','净买入股数']][tab];
 const query=$('search').value.trim().toLowerCase();
 const match=code=>code.toLowerCase().includes(query);
 for(let i=result.days.length-1;i>=0;i--){
  const d=result.days[i], date=d.date;
  if($('day').value&&$('day').value!==date) continue;
  if(tab<=1){
   for(const o of d.requests){
    if(!match(o.security)||(!tab&&!o.filled)) continue;
    const side=o.requested>0?'买入':o.requested<0?'卖出':'—';
    rows.push([date,o.security,side,...(tab?
     [Math.abs(o.requested),Math.abs(o.filled),fmt(o.price),fmt(o.fee,3),statusText[o.status]||o.status]:
     [fmt(o.price),Math.abs(o.filled),fmt(Math.abs(o.filled)*o.price),fmt(o.fee,3),fmt(o.cash_after??d.available_cash)])]);
   }
  }else if(tab===2){
   for(const [code,p] of Object.entries(d.positions).sort((a,b)=>b[1].value-a[1].value)){
    if(match(code))rows.push([date,code,p.total_amount,p.closeable_amount,fmt(p.avg_cost,4),fmt(p.price),fmt(p.value),fmt(p.value/d.total_value*100)+'%']);
   }
  }else if(tab===3){
   const prev=i?result.days[i-1].total_value:result.summary.initial_cash;
   const dividends=Object.values(d.dividends||{}).reduce((a,b)=>a+Number(b.cash),0);
   rows.push([date,fmt(d.total_value),fmt(d.available_cash),fmt(d.total_value-d.available_cash),fmt(dividends),fmt(d.total_value-prev),pct(points[i][0]),pct(points[i][2])]);
  }else{
   (d.candidates||[]).forEach((code,j)=>{
    if(!match(code))return;
    const orders=d.requests.filter(o=>o.security===code);
    rows.push([date,code,j+1,d.opening_shares[code]||0,d.positions[code]?.total_amount||0,orders.length,orders.reduce((n,o)=>n+o.filled,0)]);
   });
  }
 }
 render();
}
function render(){
 const pages=Math.max(1,Math.ceil(rows.length/12));
 const data=rows.slice(page*12,page*12+12).map(r=>row(r.map((v,i)=>{
  if(i===0)return '<button class="link" data-date="'+esc(v)+'">'+esc(v)+'</button>';
  if(i===2&&tab<=1&&v!=='—')return '<span class="'+(v==='买入'?'buy':'sell')+'">'+v+'</span>';
  return esc(v);
 }))).join('');
 $('table').innerHTML=header(cols)+'<tbody>'+(data||'<tr><td colspan="'+cols.length+'">没有符合条件的记录</td></tr>')+'</tbody>';
 $('total').textContent='共 '+rows.length+' 条';
 $('page').textContent=(page+1)+' / '+pages;
 $('prev').disabled=!page;$('next').disabled=page+1===pages;$('csv').disabled=!rows.length;
}
$('table').onclick=e=>{if(e.target.dataset.date){$('day').value=e.target.dataset.date;refresh()}};
$('prev').onclick=()=>{page--;render()};
$('next').onclick=()=>{page++;render()};
function download(text,file,type,prefix=result.id){
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([text],{type}));a.download=prefix+'-'+file;
 a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
}
$('csv').onclick=()=>download('\ufeff'+[cols,...rows].map(r=>r.map(v=>'"'+String(v??'').replaceAll(',','').replaceAll('"','""')+'"').join(',')).join('\r\n'),$('tabs').children[tab].textContent+'.csv','text/csv');
$('ledger').onclick=()=>download(JSON.stringify(result,null,2),'完整账本.json','application/json');
$('save').onclick=()=>{
 const s=result.summary;
 const values=result.days.map((d,i)=>row([esc(d.date),fmt(d.total_value),fmt(d.available_cash),
  fmt(d.total_value-d.available_cash),pct(points[i][0]),pct(points[i][2]),d.requests.filter(o=>o.filled).length]));
 const doc='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>'+title(result)+' · 回测报告</title>'+
  '<style>body{max-width:1000px;margin:40px auto;color:#162239;font:14px/1.7 sans-serif}.metrics{display:flex;justify-content:space-between;margin:24px 0}strong{display:block;font-size:20px}table,img{width:100%}th,td{text-align:right;padding:6px;border-bottom:1px solid #ddd}th{background:#eff4fc}</style>'+
  '<h1>'+title(result)+'</h1><p>'+esc($('range').textContent)+' · 初始资金 '+fmt(s.initial_cash)+' 元</p><p>'+esc($('source').textContent)+'</p>'+
  '<div class="metrics">'+$('metrics').innerHTML+'</div><h2>'+esc($('legend').textContent)+'</h2><img alt="策略表现" src="'+canvas.toDataURL()+'">'+
  '<h2>每日账户</h2><table>'+header(['交易日','总资产','可用现金','持仓市值','累计收益率','回撤','成交笔数'])+values.join('')+'</table></html>';
 download(doc,'回测报告.html','text/html');
};
async function init(){
 try{
  const data=await api('/catalog');
  samples=data.samples;runs=data.history;pools=data.pools||{};
  for(const [key,name] of Object.entries(data.research||{}))labels[key]='研究 · '+name+' · '+key.slice(9,17);
  select('strategy',[...new Set(Object.keys(samples).map(strategy))],k=>names[k]);
  if(Object.keys(samples).length){configure();$('run').disabled=false}
  if(runs.length)show(await api('/runs/'+runs[0].id));
  else warn(Object.keys(samples).length?'请点击运行回测生成第一份报告。':'尚无可用数据，请先按 README 创建本地样本。');
 }catch(err){warn('无法加载工作台。'+err.message)}
}
const stages={rank:'候选名次',quote:'决策报价',trade:'委托成交',account:'账户持仓'};
let inspection=0;
$('inspect').onclick=async()=>{
 if(!$('pool').reportValidity())return;
 const ticket=++inspection;
 const config=Object.fromEntries(['sample','start','end','cash','pool'].map(k=>[k,$(k).value]));
 $('auditTitle').textContent='行情覆盖与缺口';
 $('comparison').showModal();
 $('auditFile').hidden=true;
 $('outcome').textContent='正在核对当前配置的交易日、候选和行情…';
 $('diffs').replaceChildren();
 $('diffs').onclick=null;
 try{
  const a=await api('/inspect',config);
  if(ticket!==inspection)return;
  const first=a.quote_examples[0];
  const messages=[labels[config.sample]+' · '+a.start+' 至 '+a.end,
   '检查范围为当日候选。调出后仍持有的证券需在回测时核实。',...a.warnings];
  if(first)messages.push('首处报价异常 '+first.date+' · '+first.code+' · '+first.issue);
  if(a.valuation_examples.length)messages.push('估值缺失示例 '+a.valuation_examples.slice(0,5).map(v=>v.code+'（'+v.days+' 天）').join('、'));
  $('outcome').innerHTML='<b>'+(a.has_gaps?'发现行情缺口':'未发现候选报价异常')+'</b><br>'+messages.map(esc).join('<br>');
  $('diffs').innerHTML=header(['年份','交易日','候选证券数','候选证券日','停牌','报价异常','成交量未知','估值不全'])+
   '<tbody>'+a.annual.map(y=>row([y.year,y.sessions,y.active_symbols,y.candidates,y.paused,y.quote_issues,y.volume_unknown,y.incomplete_valuations])).join('')+'</tbody>';
 }catch(e){if(ticket===inspection)$('outcome').textContent='检查失败。'+e.message}
};
$('audit').onclick=async()=>{
 const ticket=++inspection;
 $('auditTitle').textContent='聚宽对账';
 const current=result;
 $('comparison').showModal();
 $('outcome').textContent='正在校验聚宽导出、行情快照与当前账本…';
 $('diffs').replaceChildren();
 $('auditFile').hidden=true;
 try{
  const a=await api('/audit/'+current.id);
  if(result!==current||ticket!==inspection)return;
  const s=current.summary;
  const title=a.matched?'已检查的字段均一致':Object.entries(a.counts).filter(([,n])=>n)
   .map(([k,n])=>stages[k]+'差异 '+n+' 处').join(' · ');
  $('outcome').innerHTML='<b>'+esc(title)+'</b><br>'+esc(s.start+' 至 '+s.end)+' · '+a.days+' 个交易日 · '+a.prices+
   ' 条非停牌报价 · 本地 '+a.requests+' 笔委托 / '+a.fills+' 笔成交<p>候选集合不同 '+a.changed_sets+
   ' 天，市值并列的名次差异 '+a.tied+' 处。收盘总资产最大绝对差 '+esc(a.max_abs_delta)+' 元，金额容差 '+esc(a.tolerance)+
   ' 元。</p>'+(current.research?'使用聚宽研究导入的行情。':'行情快照部分来自同份聚宽导出。')+'点击日期查看本地记录。';
  if(a.examples.length){
   const shown=a.examples.slice();
   for(const d of Object.values(a.first)){
    if(!shown.some(x=>x.stage===d.stage))shown.push(d);
   }
   $('diffs').innerHTML=header(['日期','阶段','证券 / 名次','字段','聚宽','本地','当日资产差（元）'])+
    '<tbody>'+shown.map((d,i)=>row(['<button class="link" data-i="'+i+'">'+esc(d.date)+'</button>',stages[d.stage],
     d.rank?'第 '+d.rank+' 名':esc(d.security),d.tied?'同市值 '+esc(d.local_cap):esc(d.field),
     esc(d.reference),esc(d.local),esc(d.closing_delta)])).join('')+'</tbody>';
   if(shown.length< Object.values(a.counts).reduce((x,y)=>x+y,0))$('outcome').append(' 仅展示前 100 处及各阶段首差。');
   $('diffs').onclick=e=>{
    const d=shown[e.target.dataset.i];
    if(!d)return;
    $('comparison').close();
    $('day').value=d.date;
    $('search').value=d.rank?d.local||'':d.security||'';
    choose(d.rank?4:d.stage==='trade'?1:d.stage==='account'&&!d.security?3:2);
    $('detail').scrollIntoView({block:'start'});
   };
  }
  $('auditFile').hidden=false;
  $('auditFile').onclick=()=>download(JSON.stringify(a,null,2),'聚宽对账.json','application/json');
 }catch(e){if(ticket===inspection)$('outcome').textContent='未完成对账。'+e.message}
};
let pair=[], pairTicket=0;
function updatePair(){
 pair=pair.filter(id=>runs.some(r=>r.id===id));
 for(const button of $('records').querySelectorAll('.pick')){
  const r=runs[Number(button.dataset.pick)], i=pair.indexOf(r.id);
  button.textContent=i<0?'+':'AB'[i];
  button.setAttribute('aria-pressed',String(i>=0));
  button.closest('tr').classList.toggle('selected',i>=0);
  button.disabled=pair.length===2&&i<0;
 }
 const [a,b]=pair.map(id=>runs.find(r=>r.id===id));
 const mismatch=b&&(a.summary.start!==b.summary.start||a.summary.end!==b.summary.end||
  strategy(a.sample)!==strategy(b.sample));
 $('compare').disabled=!b||!!mismatch;
 $('pairHint').textContent=mismatch?'请选择相同策略类型和日期区间':b?'差额按 B 减 A 计算，点击字母可取消选择':
  a?'已选 A，请选择同区间的 B':'按顺序选择两条记录作为 A 和 B';
}
const stageName={rank:'候选',opening:'开盘账户',orders:'委托',fills:'成交',positions:'持仓',account:'收盘账户'};
const fieldName={initial_cash:'初始资金',sample:'数据样本',pool:'股票池',universe:'成分版本',members:'成分文件',
 engine:'引擎版本',account:'记账版本',manifest:'行情版本',fast:'短周期',slow:'长周期',dividends:'公司行动',factors:'复权因子',
 candidates:'证券',security:'证券',operation:'操作',requests:'委托',fills:'成交',target:'目标值',protection:'保护价',
 requested:'委托股数',filled:'成交股数',price:'价格',fee:'费用',status:'状态',cash_before:'委托前现金',cash_after:'委托后现金',
 opening_shares:'开盘股数',opening_cost:'开盘成本',opening_sellable:'开盘可卖',starting_cash:'开盘现金',target_position_value:'目标仓位金额',
 blocked_exits:'退出受阻',skipped_trims:'跳过减仓',positions:'持仓',total_amount:'持仓股数',closeable_amount:'可卖股数',
 avg_cost:'持仓成本',value:'持仓市值',positions_value:'持仓总市值',available_cash:'余额',total_value:'总资产'};
function pairValue(v){
 if(v==null)return '—';
 if(typeof v==='object')return esc(v.security?v.security+' · 成交 '+v.filled+' 股':v.total_amount!=null?v.total_amount+' 股':JSON.stringify(v));
 return esc(/^[0-9a-f]{64}$/.test(String(v))?String(v).slice(0,12):v);
}
function section(label,cols,data){
 return '<h3>'+label+'</h3><div class="scroll"><table>'+header(cols)+'<tbody>'+data.join('')+'</tbody></table></div>';
}
function pairReport(data,records){
 const [a,b]=records.map(r=>r.summary);
 const summary=[['记录',...records.map(r=>esc(r.created?.replace('T',' ')||r.id))],
  ['初始资金',fmt(a.initial_cash),fmt(b.initial_cash)],['期末资产',fmt(a.closing_equity),fmt(b.closing_equity)],
  ['累计收益率',pct(a.net_return),pct(b.net_return)],['最大回撤',fmt(100*a.max_drawdown)+'%',fmt(100*b.max_drawdown)+'%'],
  ['成交笔数',a.fills,b.fills],['累计费用',fmt(a.fees),fmt(b.fees)]];
 for(const d of data.parameters)if(d.field!=='initial_cash')summary.push([esc(fieldName[d.field]||d.field),pairValue(d.left),pairValue(d.right)]);
 let html=section('运行概览',['指标','A','B'],summary.map(r=>row(r)));
 html+='<p>期末资产差 '+fmt(data.final_delta)+' 元 · 最大单日收盘资产绝对差 '+fmt(data.max_abs_delta)+' 元'+
  (Number(a.initial_cash)!==Number(b.initial_cash)?' · 本金不同，请结合收益率比较。':'')+'</p>';
 if(!data.first.length)return html+'<p>所比较的逐日账本字段相同。</p>';
 const cells=(d,i,side)=>{
  const code=d[side+'_code'], label=side==='left'?'A':'B';
  const v=d.field==='status'?statusText[d[side]]||d[side]:d[side];
  return pairValue(v)+'<button class="link" data-side="'+side+'" data-diff="'+i+'">查看 '+label+(code?' · '+esc(code):'')+'</button>';
 };
 html+=section('各阶段首次差异',['交易日','阶段','字段','A','B','当日资产差'],data.first.map((d,i)=>row([
  esc(d.date),stageName[d.stage]+(d.ordinal?' #'+d.ordinal:''),esc(fieldName[d.field]||d.field),
  cells(d,i,'left'),cells(d,i,'right'),fmt(d.closing_delta)])));
 const details=[];
 for(const side of ['left','right']){
  const evidence=data.evidence[side],label=side==='left'?'A':'B';
  if(evidence?.error)html+='<p>'+label+' 的行情不可用。'+esc(evidence.error)+'</p>';
  if(!Array.isArray(evidence))continue;
  for(const item of evidence){
   const q=item.quote;
   const state=item.blocked_exit?({paused:'停牌',upper_limit:'涨停',lower_limit:'跌停'}[item.blocked_exit]||item.blocked_exit):
    item.skipped_trim?'跳过减仓':q.paused?'停牌':item.requests.map(o=>statusText[o.status]||o.status).join('、')||'无委托';
   details.push(row([label,esc(item.date),esc(item.code),item.rank??'未入选',fmt(q.market_cap,4),fmt(q.pb,4),
    fmt(q.last_price),esc(state),item.opening_shares+' → '+item.closing_shares]));
  }
 }
 if(details.length)html+=section('相关证券与成交状态',['记录','日期','证券','排名','前日市值','前日 PB','09:35','执行状态','股数'],details);
 return html;
}
$('compare').onclick=async()=>{
 const ticket=++pairTicket;
 const records=pair.map(id=>runs.find(r=>r.id===id));
 $('pairView').showModal();
 $('pairBody').replaceChildren();$('pairFile').hidden=true;
 $('pairStatus').textContent='正在逐日核对两份账本…';
 try{
  const data=await api('/compare',{left:pair[0],right:pair[1]});
  if(ticket!==pairTicket)return;
  $('pairStatus').textContent=records[0].summary.start+' 至 '+records[0].summary.end+' · '+data.days+' 个交易日中 '+data.differing_days+
   ' 天有差异 · 差额为 B 减 A';
  $('pairBody').innerHTML=pairReport(data,records);
  $('pairBody').onclick=async e=>{
   const d=data.first[e.target.dataset.diff],side=e.target.dataset.side;
   if(!d||!side)return;
   try{
    const r=await api('/runs/'+data[side]);
    if(ticket!==pairTicket||!$('pairView').open)return;
    $('pairView').close();show(r);
    $('day').value=d.date;
    const code=d[side+'_code'];
    $('search').value=code||'';
    choose(({rank:4,opening:3,orders:1,fills:0,positions:2,account:3})[d.stage]);
    $('detail').scrollIntoView({block:'start'});
   }catch(err){$('pairStatus').textContent=err.message}
  };
  $('pairFile').hidden=false;
  $('pairFile').onclick=()=>download(JSON.stringify({records:records.map(({days,...info})=>info),...data},null,2),
   '运行对比.json','application/json',data.left+'-'+data.right);
 }catch(err){if(ticket===pairTicket)$('pairStatus').textContent=err.message}
};
init();
