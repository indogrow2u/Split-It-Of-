// Generate a local, portable-with-the-output-folder review of a completed run.
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';

const job = path.resolve(process.argv[2]);
const state = JSON.parse(await readFile(path.join(job,'job.json'),'utf8'));
const analysis = JSON.parse(await readFile(state.notesPath,'utf8'));
const dir = path.dirname(analysis.selectionAuditPath);
const frames = JSON.parse(await readFile(analysis.selectionAuditPath,'utf8'));
const summary = await readFile(state.summaryPath,'utf8');
const captions = new Map();
for (const n of analysis.notes) {
  for (const time of [n.time,...n.repeatedAt ?? [],...n.sameDescriptionAt ?? []]) captions.set(time, n.visualDescription);
}
const text = new Map((analysis.groupedText?.observations ?? []).map(n => [n.time,n.text]));
for (const f of frames) {
  if (!/^frame_\d+\.jpg$/.test(f.file)) throw new Error('Unexpected frame path');
  f.caption = captions.get(f.time);
  f.ocr = text.get(f.time);
}
const elapsed = Math.round((Date.parse(state.updatedAt)-Date.parse(state.startedAt))/1000);
const data = JSON.stringify({summary, frames}).replaceAll('<','\\u003c');
const html = `<!doctype html><html lang="en"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>SIO | Coverage review</title>
<style>
body{margin:auto;padding:24px;max-width:1060px;color:#e1eafa;background:#101923;font:16px/1.55 system-ui}
h1{font-size:30px;margin:6px 0}small,label{color:#9ddad5}summary{cursor:pointer}
details{margin:22px 0;background:#192736;border-radius:10px;padding:16px}#notes{white-space:pre-wrap}
nav{display:flex;gap:10px;align-items:center;flex-wrap:wrap}button,select{font:inherit;border:1px solid #566b80;padding:8px;background:#192736;color:inherit;border-radius:6px}
button:disabled{opacity:0.45}input{accent-color:#51d6c6;width:100%;margin:24px 0}
main{display:grid;gap:12px;grid-template-columns:repeat(3,1fr)}
article{background:#192736;border-radius:8px;padding:12px}img{display:block;width:100%;margin:8px 0;background:#0b1119}
article:nth-child(2){outline:2px solid #55d2bf}p{margin:8px 0} @media(max-width:700px){main{grid-template-columns:1fr}}
</style>
<small>SIO &nbsp; / &nbsp; VISUAL ANALYSIS</small><h1>Coverage review</h1>
<p>${Math.floor(elapsed/60)}m ${elapsed%60}s elapsed · ${frames.length} candidates · ${analysis.uniqueFrameCount} analyzed images · ${analysis.coverage.observedMaximumGapSeconds}s largest gap</p>
<details><summary>Read the timestamped summary</summary><div id="notes"></div></details>
<nav><label for="filter">Review</label>
<select id="filter"><option value="grouped_out">Skipped by vision</option><option value="events">Protected changes</option>
<option value="ocr">Text on skipped images</option><option value="all">All candidates</option></select>
<button id="prev">Previous</button><button id="next">Next</button><span id="count"></span></nav>
<input id="slider" type="range" min="0" value="0" aria-label="Candidate index">
<main id="cards"></main><p>Compare the highlighted frame with the nearest visual observations before and after it. A skipped image may contain an event that the summary missed. OCR is unverified on-screen text.</p>
<script>
const {summary,frames}=${data};
const byId=id=>document.getElementById(id);
byId('notes').textContent=summary;
const slider=byId('slider'), filter=byId('filter');
let ids=[];
function update(){
  ids=frames.map((f,i)=>i).filter(i=>{
    const f=frames[i];
    if(filter.value==='all')return true;
    if(filter.value==='ocr')return !!f.ocr;
    if(filter.value==='events')return ['brief_insert','brief_local_change','clear_neighbor','strong_transition','local_event','distinct_insert','opening_detail'].includes(f.reason);
    return f.reason===filter.value;
  });
  slider.max=Math.max(0,ids.length-1);slider.value=0;show();
}
function show(){
  const n=Number(slider.value),i=ids[n],cards=byId('cards');
  cards.replaceChildren();
  byId('count').textContent=(ids.length?n+1:0)+' / '+ids.length;
  byId('prev').disabled=n===0;byId('next').disabled=n+1>=ids.length;
  if(!ids.length)return;
  let a=i-1,b=i+1;
  while(a>=0&&!frames[a].caption)a--;
  while(b<frames.length&&!frames[b].caption)b++;
  for(const j of [a,i,b]){
    const panel=document.createElement('article'),f=frames[j];cards.append(panel);
    if(!f)continue;
    const tag=document.createElement('small'),img=document.createElement('img'),p=document.createElement('p');
    tag.textContent=f.time+' · '+f.reason.replaceAll('_',' ');
    img.alt='Frame at '+f.time;img.src='frames/'+f.file;
    p.textContent=f.caption||(f.ocr?'OCR only · '+f.ocr:'No visual caption');
    panel.append(tag,img,p);
  }
}
filter.onchange=update;slider.oninput=show;
byId('prev').onclick=()=>{slider.stepDown();show()};
byId('next').onclick=()=>{slider.stepUp();show()};
update();
</script></html>`;
await writeFile(path.join(dir,'coverage.html'), html,'utf8');
console.log(path.join(dir,'coverage.html'));
