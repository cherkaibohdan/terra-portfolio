/** Class presentation. Native editable text and tables; approved public example images. */
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createRequire } from 'node:module';

const workspaceDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const outputDir = path.join(workspaceDir, 'outputs/01a0ea6b-b26a-7ec1-94e0-706edc8f0a50');
const deckDir = path.join(outputDir, 'september29-deck');
const buildDir = path.join(deckDir, 'build');
const previewDir = path.join(deckDir, 'previews');
const sourceDir = path.join(deckDir, 'sources');
const checkedDir = path.join(deckDir, 'checked');
for (const p of [buildDir, previewDir, sourceDir, checkedDir]) await fs.mkdir(p, {recursive:true});
const runtime = '/Users/bohdancherkai/.cache/codex-runtimes/codex-primary-runtime/dependencies';
process.env.RUNTIME_NODE_MODULES = path.join(runtime,'node/node_modules');
process.env.RUNTIME_NODE = path.join(runtime,'node/bin/node');
const skill = '/Users/bohdancherkai/.codex/plugins/cache/openai-primary-runtime/presentations/26.915.20218/skills/presentations';
try { await fs.symlink(path.join(runtime,'node/node_modules'), path.join(buildDir,'node_modules')); }
catch (e) { if (e.code !== 'EEXIST') throw e; }
await fs.writeFile(path.join(deckDir,'.gitignore'),'build/\nchecked/\nspeaker-script.md\n');
const require = createRequire(path.join(buildDir,'package.json'));
const {Presentation, PresentationFile, FileBlob} = require('@oai/artifact-tool');
const {resolvePresentationFont, makeNativeBulletParagraphs, finalizePresentation} = await import(pathToFileURL(path.join(skill,'container_tools/artifact_tool_utils.mjs')).href);
const display = resolvePresentationFont({fontFamily:'Barlow Condensed'});
const body = resolvePresentationFont({fontFamily:'IBM Plex Sans'});
const fontPolicy = {basis:'design',families:[display,body]};
const P = Presentation.create({slideSize:{width:1280,height:720}});
const C = {bg:'#0D1012',ink:'#E6EAE8',muted:'#A3ACB1',pink:'#F2709F',cyan:'#4FC4D0',rule:'#283035',row:'#151A1D'};
const slides = [], scripts = [];
const financial = 'https://github.com/cherkaibohdan/cave-mapping/blob/main/docs/26-september-29-business-decision.md';
const vision = 'https://github.com/cherkaibohdan/cave-mapping/blob/main/docs/27-explorer-platform-vision.md';
const checkpoint = 'https://github.com/cherkaibohdan/cave-mapping/blob/main/docs/25-native-sections-and-network.md';
const publicSite = 'https://cave-mapping.cherkaibohdan.chatgpt.site';
const usd = n => n<0 ? `($${Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})})` : `$${n.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})}`;
const fees=900*.029+2*.30, contribution=900-fees-90-600-300;
const revenue=8*900, cash=8*(900-fees-90)-6300, economic=cash-(144+480)*50;
if(Math.abs(contribution+116.7)>1e-8 || Math.abs(cash+33.6)>1e-8 || Math.abs(economic+31233.6)>1e-8) throw new Error('Financial source reconciliation failed');

function text(slide, str, x,y,w,h,size=28,color=C.ink,bold=false,font=body) {
  const box=slide.shapes.add({geometry:'textbox',position:{left:x,top:y,width:w,height:h},fill:'none',line:{fill:'none',width:0}});
  box.text=str;
  box.text.style={typeface:font,fontSize:size,bold,color,alignment:'left',verticalAlignment:'top',autoFit:'none',wrap:'square',insets:{top:0,right:0,bottom:0,left:0}};
  return box;
}
function base(title,number,backup=false){
  const s=P.slides.add(); s.background.fill=C.bg; slides.push(s);
  text(s,title,64,42,1152,84,56,C.ink,true,display);
  text(s,backup?'Backup':String(number).padStart(2,'0'),backup?1117:1172,672,backup?100:48,24,18,C.muted,false,body);
  return s;
}
function notes(slide,number,seconds,speech,sources=[]){
  const value=`SPEAKER NOTES (${seconds} seconds)\n\n${speech}\n\nSOURCES\n${sources.join('\n')}`;
  slide.speakerNotes.textFrame.setText(value);
  scripts.push({slide:number,seconds,speech,sources});
}
async function picture(slide,name,x,y,w,h,alt){
  const from=path.join(workspaceDir,'site',name);
  const to=path.join(sourceDir,name); await fs.copyFile(from,to);
  slide.images.add({blob:new Uint8Array(await fs.readFile(to)),contentType:'image/png',alt,fit:'contain',position:{left:x,top:y,width:w,height:h}});
}
function bullets(slide,items,x,y,w,h,size=27){
  const box=text(slide,'',x,y,w,h,size);
  box.text=makeNativeBulletParagraphs(items,{marginLeftPoints:16,hangingPoints:8,spaceAfterPoints:14});
  box.text.style={typeface:body,fontSize:size,color:C.ink,autoFit:'none',wrap:'square',insets:{left:0,right:0,top:0,bottom:0}};
}
function table(slide,values,x,y,width,height,colWidths,{totalRows=[],fontSize=27}={}){
  const t=slide.tables.add({rows:values.length,columns:values[0].length,left:x,top:y,width,height,columnWidths:colWidths,values});
  t.styleOptions={headerRow:false,bandedRows:false};
  t.borders.assign({fill:C.rule,width:1,style:'solid'});
  for(let r=0;r<values.length;r++){
    t.rows[r].height=height/values.length;
    for(let c=0;c<values[r].length;c++){
      const cell=t.getCell(r,c); cell.fill=r===0?C.rule:(totalRows.includes(r)?'#311B25':C.bg);
      cell.text.style={typeface:body,fontSize:r===0?23:fontSize,color:totalRows.includes(r)?C.pink:C.ink,bold:r===0||totalRows.includes(r),alignment:c===values[r].length-1?'right':'left',verticalAlignment:'middle',autoFit:'none',insets:{left:16,right:16,top:8,bottom:8}};
    }
  }
  return t;
}

// 1. Product direction: later phases remain plans, not demonstrated capabilities.
{
  const s=P.slides.add(); s.background.fill=C.bg; slides.push(s);
  text(s,'Terra',64,40,590,118,112,C.pink,true,display);
  text(s,'A platform for\nunderground explorers',64,192,560,138,49,C.ink,true,display);
  text(s,'Mapping is the core.',64,352,560,44,32,C.cyan,true);
  text(s,'Planned: expedition notes and shared records.\nResearch: surface LiDAR and geology leads.',64,430,570,105,27,C.muted);
  await picture(s,'scan-3d.png',678,117,538,350,'Approved public example of a real cave scan used by the mapping prototype');
  text(s,'Real scan, current prototype',680,489,530,40,24,C.muted);
  text(s,'September 29, 2026\nFinancial model and go/no-go decision',64,607,1000,72,24,C.ink);
  notes(s,1,30,'Terra is a planned platform for underground explorers, with mapping at its core. The prototype turns scans into editable map drafts. Later phases would add checkpoints, field notes and route history, then shared cave and underground urbex records with owner-controlled access. Surface LiDAR and geology could eventually suggest exploration leads, but that remains research. Today’s business model tests only the mapping service. We have not validated demand or pricing for the wider platform.',[vision,`${publicSite}/scan-3d.png`]);
}
// 2. The brief demo uses approved comparison evidence unchanged.
{
  const s=base('Maps we can produce today',2);
  text(s,'Top: human reference\nBottom: earlier software draft',64,144,738,67,25,C.cyan);
  await picture(s,'draft-vs-hand.png',64,227,738,437,'Approved public comparison image predating the checkpoint: human reference above earlier software draft');
  text(s,'Editable output',847,158,365,44,32,C.pink,true);
  bullets(s,['Outlines and centerlines','Profiles and cross-sections','Therion drawings','Manual symbol placement'],847,220,355,225,25);
  text(s,'Independent accuracy\nunvalidated',847,480,365,77,28,C.ink,true);
  text(s,'Full finishing time\nunmeasured',847,582,365,70,28,C.muted);
  notes(s,2,30,'Here is the short demo. This public comparison predates the latest checkpoint: a human reference above an earlier software draft. The missing finishing detail is obvious. Alongside it are current capabilities: editable Therion drawings, profiles, cross-sections and manual symbol placement. We reran eight scans for the five-map review. Independent geometric measurements and the full human finishing-time comparison are still missing. A rendered map is not proof of field readiness.',[checkpoint,`${publicSite}/draft-vs-hand.png`]);
}
// 3. Customer evidence is missing rather than fabricated as traction.
{
  const s=base('Users and potential buyers',3);
  text(s,'Users',64,169,610,46,31,C.cyan,true);
  text(s,'Cavers, surveyors and\nunderground explorers',64,225,610,108,37,C.ink,true,display);
  text(s,'Potential buyers',64,365,610,46,31,C.cyan,true);
  text(s,'Organizations with a funded\nmapping task',64,421,610,110,37,C.ink,true,display);
  text(s,'0',854,160,295,156,142,C.pink,true,display);
  text(s,'recorded independent\npaid accepted pilots',785,333,400,95,29,C.ink);
  text(s,'First offer to test: a scoped mapping job.\nWider platform pricing remains undecided.',64,577,1130,83,29,C.ink);
  text(s,'No recorded outside interviews\nor timed end-to-end jobs',785,471,400,87,25,C.muted);
  notes(s,3,35,'Ian’s experience and data make the problem credible, but he is a founder, not an independent buyer. The user may be a cartographer while the budget owner is a consultant, cave operator or agency with a funded task. We have no recorded independent buyer interviews, paid accepted pilots or timed end-to-end jobs. That means willingness to pay is unknown. The first test is a tightly scoped mapping deliverable. Community membership would not automatically establish subscription demand.',[financial,'https://github.com/cherkaibohdan/cave-mapping/blob/main/notes/outreach-log.md',vision]);
}
// 4. Native table retains editable, individually auditable financial evidence.
{
  const s=base('$900 job economics',4);
  text(s,'Assumptions, including founder time at $50/hour',64,132,1140,43,28,C.cyan);
  table(s,[['Per job','Assumed basis','USD'],['Revenue','Proposed price',usd(900)],['Card fees','2.9% + 2 × $0.30',usd(-fees)],['Other direct cost','Allowance',usd(-90)],['Delivery and corrections','12 hours × $50',usd(-600)],['Acquisition','6 hours × $50',usd(-300)],['Contribution','Before fixed costs',usd(contribution)]],64,199,1152,392,[566,346,240],{totalRows:[6],fontSize:27});
  text(s,'−13.0% contribution margin',64,627,640,50,36,C.pink,true,display);
  text(s,'Price and human workload remain unvalidated.',695,632,520,58,22,C.muted);
  notes(s,4,45,'Our old experimental price was nine hundred dollars for a bounded job. This is an assumption, not an accepted customer quote. We assume twelve hours for preparation, correction, quality review and delivery, plus six hours of acquisition. Valuing founder time at fifty dollars an hour gives nine hundred dollars of labor. Add ninety dollars in direct costs and twenty-six dollars seventy in card fees, and the job loses one hundred sixteen dollars seventy before fixed costs. The contribution margin is negative thirteen percent. Increasing volume at that workload makes the economic loss larger.',[financial,'https://stripe.com/us/pricing','Model source: Terra-Business-Model-2026-09-29.xlsx, Model!C44:C49. Card benchmark checked 2026-09-28.']);
}
// 5. Annual capacity and fixed labor are distinct from unit contribution.
{
  const s=base('First-year model: eight jobs',5);
  text(s,'40 leads × 20% conversion × 1 job = 8 jobs',64,135,1140,49,36,C.cyan,true,display);
  text(s,'Service assumptions only. Future platform revenue is excluded.',64,191,1140,34,24,C.muted);
  table(s,[['First 12 months','USD'],['Revenue',usd(revenue)],['Direct costs and card fees',usd(-8*(90+fees))],['Fixed cash overhead',usd(-6300)],['Cash result, founders unpaid',usd(cash)],['Economic result, founder labor valued',usd(economic)]],64,246,1152,288,[880,272],{totalRows:[4,5],fontSize:26});
  text(s,'Economic result includes 144 job/sales hours and 480 fixed\ndevelopment/admin hours, all valued at $50/hour.',64,551,1132,66,25,C.muted);
  text(s,'Cash break-even: 9 jobs with founders unpaid',64,630,1120,38,29,C.ink,true,display);
  text(s,'No economic break-even at $900 and 18 hours/job',64,673,1030,32,27,C.pink,true,display);
  notes(s,5,50,'The assumed funnel is forty qualified leads, twenty percent conversion and one job per customer. That gives eight jobs and seventy-two hundred dollars of revenue. Our assumed fixed cash overhead is sixty-three hundred dollars. After direct costs, we are still thirty-three dollars sixty short before paying the founders. Valuing all job and sales time, plus four hundred eighty development and administration hours, gives a thirty-one-thousand-two-hundred-thirty-three-dollar economic loss. Nine jobs cover cash overhead with unpaid founders. There is no economic break-even at the base unit loss. These are model outputs, not historical business results.',[financial,'Model source: Terra-Business-Model-2026-09-29.xlsx, Model!C6:C11 and C17:C40. Assumptions as of 2026-09-28.']);
}
// 6. Decision and proposed experiment, followed by one minute for questions.
{
  const s=base('Decision: change the next investment',6);
  text(s,'Customer and cost evidence',64,145,1150,63,48,C.pink,true,display);
  text(s,'No-go for commercial launch or scaling on current evidence.',64,215,1140,44,29,C.ink);
  text(s,'Proposed experiment',64,280,560,45,30,C.cyan,true);
  text(s,'40 founder hours and $250\n2026-09-29 to 2026-10-13\nSubject to founder approval',64,340,567,158,29,C.ink);
  text(s,'Continue when',704,280,508,45,30,C.cyan,true);
  bullets(s,['Two independent buyers pay and accept.','Measured contribution margin ≥40%; feasible capacity.','Repeat demand and a credible pipeline.'],704,340,500,227,27);
  text(s,'Revise after 3 qualified refusals. Park after 3 further refusals.',64,598,1150,46,29,C.muted);
  text(s,'Questions',64,664,1100,39,30,C.ink,true,display);
  notes(s,6,50,'Our recommendation is to change the next investment toward customer and cost evidence, with no-go for launch or scaling yet. We propose a learning cap of forty combined founder hours and two hundred fifty dollars over the next two weeks, subject to founder approval. We need independent organizations to pay for and accept scoped work, measured contribution of at least forty percent, and a credible capacity and customer pipeline. Repeat work must be demonstrated before we assume recurring demand. After three qualified refusals, revise the offer. After three more, park that path. Pending procurement is not a refusal. I’ll leave the remaining minute for questions.',[financial,'https://github.com/cherkaibohdan/cave-mapping/blob/main/docs/10-commercial-validation.md']);
}
// 7. Optional financial backup, outside the four-minute main script.
{
  const s=base('A higher price still has to fit capacity',7,true);
  text(s,'Illustrative $1,750 job. All workload and funnel inputs unchanged.',64,136,1152,43,27,C.cyan);
  table(s,[['Metric','At $1,750'],['Contribution per job',usd(708.65)],['Contribution margin','40.5%'],['Jobs needed for economic break-even','43 / year'],['Job capacity after fixed development','26 / year'],['Qualified leads required','215 / year'],['Founder hours needed / available','1,254 / 960']],64,211,1152,389,[833,319],{totalRows:[3,4],fontSize:28});
  text(s,'A viable quoted price must also cover fixed work and fit a real sales pipeline.',64,632,1150,58,30,C.ink,true,display);
  notes(s,7,0,'Optional answer if asked about raising price. At seventeen hundred fifty dollars, the modeled job contributes seven hundred eight dollars sixty-five, or forty point five percent. But company economic break-even still needs forty-three jobs, two hundred fifteen qualified leads and twelve hundred fifty-four founder hours. Our current assumed capacity is only twenty-six jobs and nine hundred sixty hours. A profitable unit is necessary, but the complete company model must work too. The minimum price for forty percent contribution is $1,734.85 at the assumed workload. Neither number is demonstrated willingness to pay.',[financial,'Model verification: 1750_price case in business-model-verification.json.']);
}

await fs.writeFile(path.join(deckDir,'speaker-script.json'),JSON.stringify(scripts,null,2));
await fs.writeFile(path.join(deckDir,'speaker-notes.md'),scripts.map(s=>`# Slide ${s.slide}${s.seconds?` (${s.seconds} seconds)`: ' (backup)'}\n\n${s.speech}\n\nSources:\n${s.sources.map(u=>`- ${u}`).join('\n')}`).join('\n\n'));
await fs.writeFile(path.join(deckDir,'arithmetic-check.json'),JSON.stringify({job:{revenue:900,fees,direct:90,delivery:600,acquisition:300,contribution,margin:contribution/900},annual:{jobs:8,revenue,cash,economic},main_script_seconds:scripts.reduce((n,s)=>n+s.seconds,0)},null,2));
const revision=process.env.DECK_REVISION||'v1';
const candidatePath=path.join(buildDir,`candidate-${revision}.pptx`);
await (await PresentationFile.exportPptx(P)).save(candidatePath);
// Each validation run uses a new checked final path, never overwriting an earlier final.
const checkedPath=path.join(checkedDir,`Terra-September-29-Presentation-${revision}.pptx`);
const finalResult=await finalizePresentation({workspaceDir,candidatePath,finalPath:checkedPath,
  pythonExecutable:path.join(runtime,'python/bin/python3'),
  integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),
  layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),
  layoutArgs:['--expected-slide-size-emu','12192000,6858000','--validate-bullet-geometry','--validate-heading-fit','--require-native-table-slide','4','--require-native-table-slide','5','--require-native-table-slide','7'],
  explicitTotalSlideCount:7, requiredNativeTableOwnerSlides:[4,5,7], requiredNativeChartOwnerSlides:[],fontPolicy,verifyArtifactToolImport:true,
  receiptPath:path.join(buildDir,`validation-${revision}.json`),
});
console.log(JSON.stringify({checkedPath,finalResult},null,2));
const final=await PresentationFile.importPptx(await FileBlob.load(checkedPath));
for(let i=0;i<7;i++){
  const slide=final.slides.getItem(i);
  const png=await final.export({slide,format:'png',scale:1.5});
  await fs.writeFile(path.join(previewDir,`slide-${i+1}.png`),new Uint8Array(await png.arrayBuffer()));
  const layout=await slide.export({format:'layout'});
  await fs.writeFile(path.join(buildDir,`slide-${i+1}.layout.json`),await layout.text());
}
const contact=await final.export({format:'png',montage:true,scale:.45});
await fs.writeFile(path.join(previewDir,'contact-sheet.png'),new Uint8Array(await contact.arrayBuffer()));
await fs.writeFile(path.join(buildDir,'final-inspect.ndjson'),(await final.inspect({kind:'slide,textbox,table,image,notes',maxChars:100000})).ndjson);
console.log(JSON.stringify({checkedPath,previewDir,mainScriptSeconds:240,fonts:[display,body]},null,2));
