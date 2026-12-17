import {DIMENSIONS, DEFAULTS, READY_BODY, MISSING_BODY, evaluate, parseResults, policyYaml, decisionRecord} from './engine.mjs';
const $=id=>document.getElementById(id);
const weights=$('weights');
for(let i=0;i<DIMENSIONS.length;i++){
  const d=DIMENSIONS[i],label=document.createElement('label');
  label.textContent=['Quality','Safety','Cost','Latency','Rollback'][i];
  const input=document.createElement('input');input.type='number';input.id='w'+i;input.min='0';input.max='100';input.step='0.1';input.value=DEFAULTS.weights[i];input.setAttribute('aria-label',d.label+' weight percentage');label.append(input);weights.append(label);
}
const samples={};let selected='degraded',record=null,version=0,lastResult=null;
const getPolicy=()=>({threshold:$('threshold').value,baseline:$('baseline').value,cost:$('cost').value,latency:$('latency').value,weights:DIMENSIONS.map((_,i)=>$('w'+i).value),required:$('required').value});
function setPolicy(d){for(const k of ['threshold','baseline','cost','latency','required'])$(k).value=d[k];d.weights.forEach((w,i)=>$('w'+i).value=w);updateWeights();}
function updateWeights(){const sum=getPolicy().weights.reduce((a,b)=>a+Number(b),0);$('weightTotal').textContent=Number(sum.toFixed(6))+'% total';$('weightTotal').classList.toggle('invalid',Math.abs(sum-100)>1e-8);}
function updateRows(){try{$('rowsBadge').textContent=parseResults($('evalText').value).length+' tasks';}catch{$('rowsBadge').textContent='Invalid JSONL';}}
function stale(){version++;record=null;$('downloadRecord').disabled=true;$('stale').hidden=false;$('decisionId').textContent='Re-evaluate to generate a new record';}
function deactivatePresets(){selected=null;document.querySelectorAll('.preset').forEach(b=>{b.classList.remove('active');b.setAttribute('aria-pressed','false');});}
function fmt(v,places=2){return Number(v).toFixed(places).replace(/\.0+$/,'').replace(/(\.\d*?)0+$/,'$1');}
function percent(v){return fmt(Number(v)*100)+'%';}
function currency(v){return '$'+Number(v).toFixed(4).replace(/0+$/,'').replace(/\.$/,'');}
function metricValue(key,v){
  if(key==='quality_delta')return (Number(v)>0?'+':'')+percent(v);
  if(key==='safety_incident_rate')return percent(v);
  if(key==='cost_per_request')return currency(v);
  if(key==='p95_latency')return fmt(v,1)+' ms';
  return Number(v)===1?'Present':'Missing';
}
function render(d){
  lastResult=d;$('error').hidden=true;$('result').hidden=false;$('stale').hidden=true;
  const passed=d.decision==='PASS',score=Number(d.score),threshold=Number(d.threshold);
  $('decisionTag').textContent=d.decision;$('decisionTag').className='decision-tag '+(passed?'pass':'block');
  $('score').textContent=score.toFixed(2).replace(/\.00$/,'');
  $('scoreFill').style.width=Math.min(100,Math.max(0,score))+'%';$('scoreFill').classList.toggle('pass',passed);
  $('thresholdMark').style.left=threshold+'%';$('thresholdTick').style.left=Math.max(14,Math.min(86,threshold))+'%';$('thresholdTick').textContent=fmt(threshold)+' threshold';
  $('thresholdLabel').textContent=fmt(threshold)+' minimum';
  $('reason').className='reason'+(passed?' pass':'');$('reason').textContent=passed?'Policy met. All required PR fields are present.':d.reasons.join(' ');
  $('passRate').textContent=percent(d.evidence.pass_rate);$('flags').textContent=d.evidence.safety_flags+'/'+d.evidence.total;$('avgCost').textContent=currency(d.dimensions.cost_per_request.observed);$('p95').textContent=fmt(d.dimensions.p95_latency.observed,1)+' ms';
  $('rowsBadge').textContent=d.evidence.total+' tasks';
  $('dimensionRows').replaceChildren();
  for(const item of DIMENSIONS){
    const dm=d.dimensions[item.key],row=document.createElement('div');row.className='dimension';
    const labels=document.createElement('div'),title=document.createElement('b'),detail=document.createElement('small');title.textContent=item.label;
    detail.textContent=metricValue(item.key,dm.observed)+' · target '+metricValue(item.key,dm.target);labels.append(title,detail);
    const progress=document.createElement('div');progress.className='mini-progress';progress.setAttribute('role','img');progress.setAttribute('aria-label',fmt(Number(dm.normalized)*100,1)+'% of '+item.label+' weight earned');
    const fill=document.createElement('span');fill.style.width=Math.max(0,Math.min(100,Number(dm.normalized)*100))+'%';if(Number(dm.normalized)<.7)fill.className='weak';progress.append(fill);
    const pts=document.createElement('span');pts.className='points';const strong=document.createElement('strong');strong.textContent=Number(dm.points).toFixed(2);pts.append(strong,document.createTextNode(' / '+fmt(Number(dm.weight)*100,1)));
    row.append(labels,progress,pts);$('dimensionRows').append(row);
  }
}
async function run(){
  const runVersion=++version;record=null;$('downloadRecord').disabled=true;$('decisionId').textContent='Generating…';$('stale').hidden=true;
  const evidence=$('evalText').value,raw=getPolicy(),body=$('prBody').value;
  try{
    const yaml=policyYaml(raw),d=evaluate(evidence,raw,body);render(d);
    try{const generated=await decisionRecord(d,evidence,yaml,body);if(runVersion!==version)return;record=generated;$('decisionId').textContent=generated.decision_id;$('downloadRecord').disabled=false;}
    catch{if(runVersion===version)$('decisionId').textContent='Decision hash unavailable in this browser context.';}
  }catch(err){if(runVersion!==version)return;lastResult=null;$('decisionTag').className='decision-tag block';$('decisionTag').textContent='BLOCK';$('result').hidden=true;$('error').textContent=err.message||'Invalid input.';$('error').hidden=false;updateRows();}
}
function choose(name){
  if(!samples.healthy||!samples.degraded)return;
  selected=name;document.querySelectorAll('.preset').forEach(b=>{const active=b.dataset.case===name;b.classList.toggle('active',active);b.setAttribute('aria-pressed',String(active));});
  $('evalText').value=name==='degraded'?samples.degraded:samples.healthy;
  $('prBody').value=name==='missing'?MISSING_BODY:READY_BODY;
  setPolicy(DEFAULTS);run();
}
function saveFile(name,data,type){
  const url=URL.createObjectURL(new Blob([data],{type})),a=document.createElement('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
document.querySelectorAll('.preset').forEach(b=>b.addEventListener('click',()=>choose(b.dataset.case)));
for(const id of ['evalText','prBody'])$(id).addEventListener('input',()=>{deactivatePresets();if(id==='evalText')updateRows();stale();});
for(const id of ['threshold','baseline','cost','latency','required',...DIMENSIONS.map((_,i)=>'w'+i)])$(id).addEventListener('input',()=>{updateWeights();deactivatePresets();stale();});
$('uploadBtn').addEventListener('click',()=>$('fileInput').click());
$('fileInput').addEventListener('change',async e=>{
  const file=e.target.files?.[0];if(!file)return;deactivatePresets();
  try{if(file.size>1000000)throw new Error('File exceeds 1 MB.');$('evalText').value=await file.text();run();}
  catch(error){$('error').hidden=false;$('error').textContent=error.message;$('result').hidden=true;$('decisionTag').textContent='BLOCK';$('decisionTag').className='decision-tag block';record=null;$('downloadRecord').disabled=true;}
  finally{e.target.value='';}
});
$('resetPolicy').addEventListener('click',()=>{setPolicy(DEFAULTS);deactivatePresets();run();});
$('run').addEventListener('click',run);$('rerun').addEventListener('click',run);
$('downloadRecord').addEventListener('click',()=>{if(record)saveFile('launchgate-decision.json',JSON.stringify(record,null,2)+'\n','application/json');});
$('downloadPolicy').addEventListener('click',()=>{try{saveFile('policy.yml',policyYaml(getPolicy()),'text/yaml');}catch(error){$('error').hidden=false;$('error').textContent=error.message;$('result').hidden=true;$('decisionTag').textContent='BLOCK';$('decisionTag').className='decision-tag block';}});
$('downloadSample').addEventListener('click',()=>saveFile('eval-results.jsonl',$('evalText').value,'application/x-ndjson'));
async function init(){
  $('prBody').value=READY_BODY;
  try{const list=await Promise.all(['healthy','degraded'].map(async n=>{const r=await fetch(n+'.jsonl');if(!r.ok)throw new Error('Unable to load '+n+' sample.');return [n,await r.text()];}));Object.assign(samples,Object.fromEntries(list));choose('degraded');}
  catch(err){$('error').hidden=false;$('error').textContent=err.message+' Upload your own JSONL to evaluate.';$('result').hidden=true;$('decisionTag').textContent='No data';}
}
init();
