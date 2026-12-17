// LaunchGate playground: exact rational arithmetic for score comparison.
export const DIMENSIONS = [
  {key:'quality_delta', label:'Quality delta', description:'Candidate pass rate vs. baseline'},
  {key:'safety_incident_rate', label:'Safety incidents', description:'Flagged evaluations / total'},
  {key:'cost_per_request', label:'Cost per request', description:'Mean request cost vs. budget'},
  {key:'p95_latency', label:'p95 latency', description:'Nearest-rank p95 vs. SLA'},
  {key:'rollback_ready', label:'Rollback ready', description:'Documented rollback plan'}
];
export const DEFAULTS = Object.freeze({threshold:'75', baseline:'85', cost:'0.02', latency:'2000',
  weights:['30','25','15','15','15'], required:'rollback_plan'});
export const READY_BODY = '## Rollback plan\nDisable the feature flag, restore the last known-good model version, and run smoke tests.';
export const MISSING_BODY = '## Rollback plan\nTBD';
const FIELDS=['task_id','model','passed','latency_ms','cost_usd','safety_flag','category'];
export class GateError extends Error {}
const abs = n => n < 0n ? -n : n;
const gcd = (a,b) => { a=abs(a); b=abs(b); while(b){const r=a%b;a=b;b=r;}return a||1n; };
class Q {
  constructor(n,d=1n){if(d===0n)throw new GateError('Division by zero.');if(d<0n){n=-n;d=-d;}const g=gcd(n,d);this.n=n/g;this.d=d/g;}
  static of(raw,label='Value'){
    const str=String(raw).trim().replace(/^([+-]?)\./,(_,sign)=>sign+'0.');
    const m=/^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(str) || /^([+-]?)(0)\.(\d+)$/.exec(str);
    if(!m||str.length>160)throw new GateError(label+' must be a valid finite decimal.');
    const fraction=m[3]||'';const exp=Number(m[4]||0)-fraction.length;
    if(!Number.isInteger(exp)||Math.abs(exp)>1000)throw new GateError(label+' has unsupported numeric precision.');
    let n=BigInt(m[2]+fraction);if(m[1]==='-')n=-n;
    return exp>=0?new Q(n*10n**BigInt(exp)):new Q(n,10n**BigInt(-exp));
  }
  add(o){return new Q(this.n*o.d+o.n*this.d,this.d*o.d)}
  sub(o){return new Q(this.n*o.d-o.n*this.d,this.d*o.d)}
  mul(o){return new Q(this.n*o.n,this.d*o.d)}
  div(o){return new Q(this.n*o.d,this.d*o.n)}
  cmp(o){const n=this.n*o.d-o.n*this.d;return n<0n?-1:n>0n?1:0}
  decimal(places=12){const sign=this.n<0n?'-':'';let n=abs(this.n);const whole=n/this.d;let rest=n%this.d;let frac='';for(let i=0;i<places&&rest;i++){rest*=10n;frac+=(rest/this.d).toString();rest%=this.d;}return sign+whole.toString()+(frac?'.'+frac:'')}
}
const Z=new Q(0n), ONE=new Q(1n), HUNDRED=new Q(100n), BOUND=Q.of('1000000000000');
const min=(a,b)=>a.cmp(b)<0?a:b;const max=(a,b)=>a.cmp(b)>0?a:b;
const clamp=x=>min(ONE,max(Z,x));
function number(raw,label,upper=null,positive=false){
  const v=Q.of(raw,label);
  if(v.cmp(Z)<0 || (positive&&v.cmp(Z)===0) || (upper&&v.cmp(upper)>0))throw new GateError(label+' is outside the permitted range.');
  return v;
}
function parseRow(line,lineNo) {
  let parsed;
  try {parsed=JSON.parse(line);}catch{throw new GateError('Line '+lineNo+': invalid JSON.');}
  if(!parsed||Array.isArray(parsed)||typeof parsed!=='object')throw new GateError('Line '+lineNo+': expected a JSON object.');
  const keys=Object.keys(parsed);
  if(keys.length!==FIELDS.length||FIELDS.some(k=>!Object.hasOwn(parsed,k)))throw new GateError('Line '+lineNo+': missing or unknown fields.');
  const token=/"(?:[^"\\]|\\.)*"/g;
  const seen=new Set(),lexemes={};let m;
  // Row fields are scalar. A decoded JSON string followed by ":" denotes a key.
  while((m=token.exec(line))) {
    const tail=line.slice(token.lastIndex);
    if(!/^\s*:/.test(tail))continue;
    const key=JSON.parse(m[0]);
    if(seen.has(key))throw new GateError('Line '+lineNo+': duplicate JSON key.');
    seen.add(key);
    if(key==='cost_usd'||key==='latency_ms'){
      const match=/^\s*:\s*(-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/.exec(tail);
      if(match)lexemes[key]=match[1];
    }
  }
  for(const k of ['task_id','model','category'])if(typeof parsed[k]!=='string'||!parsed[k].trim())throw new GateError('Line '+lineNo+': '+k+' must be a nonempty string.');
  for(const k of ['passed','safety_flag'])if(typeof parsed[k]!=='boolean')throw new GateError('Line '+lineNo+': '+k+' must be a boolean.');
  for(const k of ['cost_usd','latency_ms']){
    if(typeof parsed[k]!=='number'||!lexemes[k]||!Number.isFinite(parsed[k]))throw new GateError('Line '+lineNo+': '+k+' must be a finite number.');
    parsed[k]=number(lexemes[k],'Line '+lineNo+': '+k,BOUND);
  }
  return parsed;
}
export function parseResults(text){
  if(!text.trim()||new TextEncoder().encode(text).length>1_000_000)throw new GateError('Eval results are empty or exceed 1 MB.');
  const rows=[];
  text.split(/\r?\n/).forEach((line,i)=>{if(line.trim()){if(rows.length>=10000)throw new GateError('Eval results exceed 10,000 rows.');rows.push(parseRow(line,i+1));}});
  if(!rows.length)throw new GateError('No evaluation rows were supplied.');
  return rows;
}
export function parsePolicy(raw){
  const required=raw.required.split(',').map(s=>s.trim()).filter(Boolean);
  if(required.some(s=>!(/^[a-z][a-z0-9_]{0,63}$/).test(s))||new Set(required).size!==required.length)throw new GateError('Required PR fields must be unique snake_case names.');
  const weights=raw.weights.map((w,i)=>number(w,DIMENSIONS[i].label+' weight',HUNDRED));
  if(weights.reduce((s,w)=>s.add(w),Z).cmp(HUNDRED)!==0)throw new GateError('The five weights must total exactly 100%.');
  return {threshold:number(raw.threshold,'Threshold',HUNDRED),baseline:number(raw.baseline,'Baseline pass rate',HUNDRED).div(HUNDRED),cost:number(raw.cost,'Cost budget',null,true),latency:number(raw.latency,'Latency SLA',null,true),weights:weights.map(w=>w.div(HUNDRED)),required};
}
export function prFields(body,names){
  body=body.replace(/<!--[\s\S]*?(?:-->|$)/g,'');let field=null,fence=null;const sections=new Map();
  for(const line of body.split(/\r?\n/)){
    const s=line.trim(),marker=/^(`{3,}|~{3,})/.exec(s);
    if(marker){const token=marker[1];if(!fence)fence=token;else if(token[0]===fence[0]&&token.length>=fence.length)fence=null;continue;}
    if(fence)continue;
    const heading=/^#{1,6}\s+(.+?)\s*#*$/.exec(s),colon=/^(?:\*\*)?([A-Za-z][A-Za-z0-9_ -]*?)\s*:(?:\*\*)?\s*(.*)$/.exec(s);
    if(heading||colon){const label=(heading||colon)[1].trim().replace(/^\*+|\*+$/g,'').toLowerCase().replaceAll(' ','_');if(names.includes(label)){field=label;if(!sections.has(field))sections.set(field,[]);sections.get(field).push(colon?colon[2].trim():'');}else field=null;}
    else if(field&&s&&!s.startsWith('>'))sections.get(field).push(s);
  }
  const placeholders=new Set(['','none','n/a','na','tbd','todo','pending','not applicable','not ready','fill in','placeholder','no','null','false','-']);
  return Object.fromEntries(names.map(name=>[name,(sections.get(name)||[]).some(item=>{const v=item.replace(/^[\s*\-]+/,'').trim().replace(/^[`*_\[\]().! ]+|[`*_\[\]().! ]+$/g,'').toLowerCase();return v&&!placeholders.has(v)&&!/^(?:todo|tbd|placeholder|fill in)(?:\b|:)/.test(v)&&!/^\[[ x]\]\s*/i.test(item);})]));
}
export function evaluate(text,raw,body){
  const rows=parseResults(text),p=parsePolicy(raw),n=new Q(BigInt(rows.length)),
    passed=rows.filter(r=>r.passed).length,flags=rows.filter(r=>r.safety_flag).length,
    pass=new Q(BigInt(passed)).div(n),incident=new Q(BigInt(flags)).div(n),delta=pass.sub(p.baseline),
    mean=rows.reduce((a,r)=>a.add(r.cost_usd),Z).div(n),
    p95=rows.map(r=>r.latency_ms).sort((a,b)=>a.cmp(b))[Math.ceil(0.95*rows.length)-1],
    present=prFields(body,[...new Set(['rollback_plan',...p.required])]),rollback=present.rollback_plan?ONE:Z,
    scores=[p.baseline.cmp(Z)===0?ONE:clamp(ONE.add(delta.div(p.baseline))),ONE.sub(incident),mean.cmp(Z)===0?ONE:min(ONE,p.cost.div(mean)),p95.cmp(Z)===0?ONE:min(ONE,p.latency.div(p95)),rollback],
    observed=[delta,incident,mean,p95,rollback],target=[Z,Z,p.cost,p.latency,ONE],
    points=scores.map((v,i)=>v.mul(p.weights[i]).mul(HUNDRED)),score=points.reduce((a,v)=>a.add(v),Z);
  const reasons=[];if(score.cmp(p.threshold)<0)reasons.push('Readiness score below threshold.');
  const missing=p.required.filter(k=>!present[k]);if(missing.length)reasons.push('Missing required PR fields: '+missing.join(', ')+'.');
  return {decision:reasons.length?'BLOCK':'PASS',score:score.decimal(40),threshold:p.threshold.decimal(40),reasons,
    evidence:{total:rows.length,passed,safety_flags:flags,pass_rate:pass.decimal(40),baseline_pass_rate:p.baseline.decimal(40)},
    required_pr_fields_present:present,dimensions:Object.fromEntries(DIMENSIONS.map(({key},i)=>[key,{observed:observed[i].decimal(40),target:target[i].decimal(40),weight:p.weights[i].decimal(40),normalized:scores[i].decimal(40),points:points[i].decimal(40)}]))};
}
export function policyYaml(raw){
  const p=parsePolicy(raw);
  return 'threshold: '+p.threshold.decimal(1000)+'\nweights:\n'+DIMENSIONS.map(({key},i)=>'  '+key+': '+p.weights[i].decimal(1000)).join('\n')+'\nbudgets:\n  cost_per_request_usd: '+p.cost.decimal(1000)+'\n  p95_latency_ms: '+p.latency.decimal(1000)+'\nbaseline:\n  pass_rate: '+p.baseline.decimal(1000)+'\nrequired_pr_fields: ['+p.required.join(', ')+']\n';
}
const asciiString=s=>JSON.stringify(s).replace(/[\u007f-\uffff]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
function canonical(value){if(typeof value==='string')return asciiString(value);if(Array.isArray(value))return '['+value.map(canonical).join(',')+']';if(value&&typeof value==='object')return '{'+Object.keys(value).sort().map(k=>asciiString(k)+':'+canonical(value[k])).join(',')+'}';return JSON.stringify(value);}
export async function sha256(text){const bytes=new TextEncoder().encode(text),digest=await globalThis.crypto.subtle.digest('SHA-256',bytes);return [...new Uint8Array(digest)].map(n=>n.toString(16).padStart(2,'0')).join('');}
export async function decisionRecord(result,text,policy,body){
  const payload={schema_version:'1.0',gate_version:'1.0.0',context:{mode:'playground',source:'browser simulation; not a CI approval'},inputs:{eval_sha256:await sha256(text),policy_sha256:await sha256(policy),pr_body_sha256:await sha256(body)},...result};
  return {decision_id:await sha256(canonical(payload)),...payload};
}
