#!/usr/bin/env python3
"""Build the Terra portfolio site (portfolio/index.html and portfolio/memo.html).

Run:  python3 scripts/build_final_memo.py && python3 scripts/build_portfolio.py
Tables come from portfolio/data/*.csv and the memo text comes from the memo
.docx, so the page and the records cannot drift apart.
"""
import re
import csv
import html
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_final_memo import paragraphs as memo_paragraphs  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
P = ROOT / "portfolio"
REPO = "https://github.com/cherkaibohdan/cave-mapping"
BR = "claude/final-package"
APP = "https://terra-underground-map.cherishedmanta16.chatgpt.site/"
OLD = "https://cave-mapping.cherkaibohdan.chatgpt.site/"


def e(s):
    return html.escape(str(s))


def blob(path, text=None):
    return f'<a href="{REPO}/blob/{BR}/{path}">{e(text or path)}</a>'


def commit(h):
    return f'<a class="hash" href="{REPO}/commit/{h}">{h}</a>'


def pr(n):
    return f'<a href="{REPO}/pull/{n}">PR #{n}</a>'


def rows_of(name):
    return list(csv.DictReader(open(P / "data" / f"{name}.csv", newline="")))


def table(name, heads, cls="", empty="No rows."):
    rows = rows_of(name)
    out = [f'<div class="scroll"><table class="{cls}"><thead><tr>']
    out += [f"<th>{e(h)}</th>" for h in heads.values()]
    out.append("</tr></thead><tbody>")
    if not rows:
        out.append(f'<tr><td colspan="{len(heads)}" class="empty">{e(empty)}</td></tr>')
    for r in rows:
        out.append("<tr>" + "".join(f"<td>{e(r[k])}</td>" for k in heads) + "</tr>")
    out.append("</tbody></table></div>")
    out.append(f'<p class="src">Record: <a href="data/{name}.csv">data/{name}.csv</a>, {len(rows)} rows</p>')
    return "".join(out)


CSS = r"""
:root{--bg:#0c171c;--panel:#13232a;--panel2:#193038;--line:#28414b;--text:#e9f0ed;--mute:#93a9a7;
--teal:#4cc3a4;--amber:#f0a92b;--red:#ec7f68;--s1:#00a888;--s2:#d28e05;--base:#9c9c9c}
*{box-sizing:border-box}
html{scroll-behavior:smooth;scroll-padding-top:4.5rem}
body{margin:0;background:var(--bg);color:var(--text);font:16.5px/1.62 "Archivo","Helvetica Neue",Arial,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--teal);text-decoration-thickness:1px;text-underline-offset:3px}
a:hover{color:#8fe3cc}
a:focus-visible,summary:focus-visible{outline:3px solid var(--amber);outline-offset:3px;border-radius:4px}
header.bar{position:sticky;top:0;z-index:5;background:rgba(12,23,28,.9);backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
header.bar .in{max-width:1180px;margin:0 auto;padding:.7rem 1.5rem;display:flex;align-items:center;gap:1.5rem}
.brand{font-weight:800;font-stretch:118%;font-size:1.2rem;color:#fff;text-decoration:none;letter-spacing:-.01em;display:flex;align-items:center;gap:.6rem}
.brand i{width:11px;height:11px;border:2.5px solid var(--teal);transform:rotate(45deg);display:inline-block}
header.bar nav{display:flex;gap:1.15rem;flex:1;overflow-x:auto;scrollbar-width:none}
header.bar nav a{color:var(--mute);text-decoration:none;font-size:.88rem;font-weight:500;white-space:nowrap;padding:.3rem 0;border-bottom:2px solid transparent}
header.bar nav a:hover,header.bar nav a.on{color:#fff;border-bottom-color:var(--amber)}
.btn{display:inline-block;background:var(--teal);color:#06261f;font-weight:700;padding:.62rem 1.05rem;border-radius:8px;text-decoration:none;font-size:.93rem;white-space:nowrap}
.btn:hover{background:#74d6bc;color:#06261f}
.btn.quiet{background:transparent;border:1.5px solid var(--line);color:var(--text)}
.btn.quiet:hover{border-color:var(--teal);background:transparent;color:#fff}
.wrap{max-width:1180px;margin:0 auto;padding:0 1.5rem}
section{padding:5.5rem 0;border-bottom:1px solid var(--line)}
section p,section li{max-width:43rem}
h1{font-weight:800;font-stretch:122%;font-size:clamp(2.3rem,4.3vw,3.7rem);line-height:1.02;letter-spacing:-.03em;margin:0 0 1.5rem}
h2{font-weight:800;font-stretch:116%;font-size:clamp(1.9rem,3.6vw,2.9rem);line-height:1.05;letter-spacing:-.022em;margin:0 0 .7rem}
h3{font-weight:700;font-size:1.22rem;margin:3rem 0 .6rem;letter-spacing:-.008em}
h4{font-weight:700;font-size:.98rem;margin:0 0 .45rem}
.ask{color:var(--mute);font-size:.95rem;margin:0 0 2.2rem;max-width:44rem}
.lede{font-family:"Newsreader",Georgia,serif;font-size:1.42rem;line-height:1.45;max-width:35rem;color:#d6e2de}
.hero{position:relative;overflow:hidden;min-height:min(92vh,920px);display:flex;align-items:flex-end;padding:7rem 0 4.2rem;background:#05090c;border-bottom:1px solid var(--line)}
.wall{position:absolute;inset:0;overflow:hidden;background:#05090c}
.track{display:grid;grid-template-columns:repeat(6,1fr);column-gap:2px;animation:roll 70s linear infinite;will-change:transform}
.track .site{margin-bottom:2px}
@keyframes roll{from{transform:translateY(-50%)}to{transform:translateY(0)}}
.sweep{position:absolute;top:0;bottom:0;left:0;width:22vw;pointer-events:none;background:linear-gradient(90deg,rgba(255,255,255,0) 0%,rgba(255,255,255,.05) 70%,rgba(255,255,255,.22) 99%,#fff 100%);mix-blend-mode:screen;animation:sweep 7s linear infinite}
@keyframes sweep{from{transform:translateX(-22vw)}to{transform:translateX(100vw)}}
.site::before{content:"";position:absolute;inset:0;background:#fff;opacity:0;pointer-events:none;animation:glint 7s linear infinite;animation-delay:calc(var(--c) * 0.96s + 0.55s)}
@keyframes glint{0%{opacity:0}2%{opacity:.5}12%{opacity:0}100%{opacity:0}}
.site{display:grid;grid-template-columns:1fr 1fr;gap:2px;position:relative;filter:brightness(.2) contrast(1.2);transition:filter 1.1s ease}
.site[data-i]{cursor:pointer;filter:brightness(.5) contrast(1.12)}
.site img{display:block;width:100%;height:auto;aspect-ratio:1}
.site[data-i]:hover{filter:brightness(.75) contrast(1.08)}
.site.on,.site.on:hover,.site.peek{filter:brightness(1.02) contrast(1.05)}
.site.on{outline:1px solid rgba(255,255,255,.75);outline-offset:-1px;z-index:1}
.site.on::after{content:"";position:absolute;left:0;right:0;top:0;height:2px;background:#fff;box-shadow:0 0 18px 4px rgba(255,255,255,.55);animation:scan 1.6s ease-in-out infinite}
@keyframes scan{0%{top:0;opacity:0}12%{opacity:1}88%{opacity:1}100%{top:100%;opacity:0}}
.site:focus-visible{outline:2px solid #fff;outline-offset:-2px}
.hero .shade{position:absolute;inset:0;pointer-events:none;background:linear-gradient(90deg,rgba(5,9,12,.95) 0%,rgba(5,9,12,.86) 40%,rgba(5,9,12,.1) 52%,rgba(5,9,12,0) 82%,rgba(5,9,12,.75) 100%),linear-gradient(0deg,rgba(5,9,12,.85) 0%,rgba(5,9,12,0) 26%)}
.hero .wrap{position:relative;flex:1 1 auto;min-width:0;box-sizing:border-box;pointer-events:none}
.hero .wrap a{pointer-events:auto}
.hero h1{font-size:clamp(2.5rem,4.45vw,4.2rem);line-height:1;max-width:8.6em;margin-bottom:1.6rem;text-shadow:0 2px 40px rgba(5,9,12,.9)}
.hero .lede{max-width:22em;text-shadow:0 1px 20px rgba(5,9,12,.9)}
.hero .actions{display:flex;flex-wrap:wrap;gap:.7rem;margin-top:2rem}
.hero .lightnote{font-size:.78rem;color:var(--mute);margin:2.2rem 0 0;max-width:34em}
.readout{position:absolute;right:0;top:50%;transform:translateY(-50%);width:calc(16.666% - 1.4rem);min-width:190px;margin:0 .7rem;border-radius:10px;overflow:hidden;background:#0a1114;border:1px solid rgba(255,255,255,.22);box-shadow:0 24px 70px rgba(0,0,0,.7);transition:opacity .25s}
.readout.swap{opacity:.25}
.readout .px.draw{animation:plot .9s ease-out both}
@keyframes plot{from{clip-path:inset(0 100% 0 0)}to{clip-path:inset(0 0 0 0)}}
.readout .px{aspect-ratio:309/273;background-size:200% 100%;background-repeat:no-repeat;filter:invert(.93) hue-rotate(180deg) saturate(1.25)}
.readout .px.we{background-position:left top}.readout .px.sn{background-position:right top}
.readout figcaption{border-top:1px solid rgba(255,255,255,.14);padding:.7rem .9rem .8rem;font-size:.8rem;color:#b8c6c8;line-height:1.45}
.readout figcaption b{display:block;font-weight:800;font-stretch:118%;font-size:1.7rem;color:#fff;letter-spacing:-.01em}
.readout figcaption span{color:var(--mute)}
.readout .rn{display:block;font-size:.74rem;color:var(--mute);margin-bottom:.2rem}
@media (prefers-reduced-motion:reduce){.track,.sweep,.site::before,.site.on::after,.readout .px.draw{animation:none}.sweep{display:none}}
.finds{display:grid;gap:.9rem;margin:1.4rem 0 0}
.finds figure{margin:0;background:#fff;border-radius:8px;overflow:hidden}
.finds img{display:block;width:100%;height:auto}
.finds figcaption{background:var(--panel);color:var(--ink,#e9f0ed);border-top:0;font-size:.84rem;padding:.6rem .9rem}
.intro{padding:4rem 0 4.5rem;border-bottom:1px solid var(--line)}
.intro .verdict{margin-top:0}
.intro .shot{margin-top:3rem}
.shot{margin:0;border-radius:12px;overflow:hidden;border:1px solid var(--line);box-shadow:0 30px 80px -20px rgba(0,0,0,.75),0 0 0 6px rgba(76,195,164,.07);background:var(--panel)}
.shot img{display:block;width:100%;height:auto}
figcaption{font-size:.8rem;color:var(--mute);padding:.6rem .9rem;border-top:1px solid var(--line)}
.verdict{display:grid;grid-template-columns:minmax(0,4fr) minmax(0,8fr);gap:2.5rem;margin-top:4rem;padding:2rem 2.2rem;border-radius:14px;background:linear-gradient(135deg,#1c3138,#13232a);border:1px solid var(--line);border-left:5px solid var(--amber);align-items:center}
.verdict .call{font-size:.9rem;color:var(--mute);margin:0 0 .3rem}
.verdict strong{display:block;font-weight:800;font-stretch:120%;font-size:clamp(2.2rem,4.5vw,3.4rem);line-height:1;color:var(--amber);letter-spacing:-.02em}
.verdict p{margin:0 0 .7rem;max-width:none}.verdict p:last-child{margin:0}
.key{font-size:.84rem;color:var(--mute);margin:1.4rem 0 0;max-width:none}
.chip{display:inline-block;font-size:.7rem;font-weight:700;padding:.1rem .5rem;border-radius:99px;border:1px solid;vertical-align:.1em;white-space:nowrap;letter-spacing:.01em}
.chip.rec{color:var(--teal);border-color:#2f7f6c;background:rgba(76,195,164,.08)}
.chip.asm{color:var(--amber);border-color:#8a6520;background:rgba(240,169,43,.08)}
.chip.open{color:var(--red);border-color:#8d4a3c;background:rgba(236,127,104,.08)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(12rem,1fr));gap:1rem;margin:1.6rem 0}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:1.15rem 1.25rem}
.stat b{display:block;font-weight:800;font-stretch:112%;font-size:2.05rem;line-height:1.1;letter-spacing:-.025em;font-variant-numeric:tabular-nums;color:#fff}
.stat span.t{display:block;font-size:.86rem;line-height:1.4;color:var(--mute);margin:.35rem 0 .55rem}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(19rem,1fr));gap:1.2rem}
.stack>.viz{max-width:46rem}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:1.4rem 1.5rem}
.card ul{margin:0;padding-left:1.1rem}.card li{margin:.4rem 0;max-width:none}
.card p{max-width:none;margin:.3rem 0 0}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:12px;background:var(--panel);margin:1rem 0 .5rem}
table{border-collapse:collapse;width:100%;font-size:.86rem;line-height:1.45}
th{text-align:left;font-weight:600;color:var(--mute);font-size:.78rem;padding:.75rem 1rem;white-space:nowrap;border-bottom:1px solid var(--line);background:var(--panel2)}
td{padding:.72rem 1rem;border-top:1px solid rgba(40,65,75,.6);vertical-align:top}
tbody tr:first-child td{border-top:0}
tbody tr:hover td{background:rgba(76,195,164,.035)}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td.empty{color:var(--mute);font-style:italic;padding:1.2rem 1rem}
td strong{color:#fff;font-weight:600}
table.wide td{min-width:9rem}
.src{font-size:.8rem;color:var(--mute);margin:.3rem 0 1.5rem;max-width:none}
.hash,code{font-family:ui-monospace,Menlo,monospace;font-size:.86em;background:var(--panel2);padding:.08em .35em;border-radius:4px}
.funnel{margin:1rem 0 .4rem}
.funnel .r{display:grid;grid-template-columns:2.6rem 1fr;gap:1rem;align-items:center;margin:.6rem 0}
.funnel b{font-weight:800;font-size:1.5rem;text-align:right;font-variant-numeric:tabular-nums;color:#fff}
.funnel .bar{height:20px;border-radius:0 4px 4px 0;background:var(--s1)}
.funnel .lab{font-size:.9rem;color:var(--text);margin-bottom:.25rem}
.funnel .lab small{color:var(--mute);font-size:.82rem;margin-left:.4rem}
.funnel .zero .bar{background:transparent;border:1.5px dashed var(--red);width:20px!important;border-radius:4px}
.note{background:rgba(240,169,43,.07);border:1px solid #6e5320;border-left:4px solid var(--amber);padding:1rem 1.2rem;border-radius:8px;max-width:46rem;margin:1.5rem 0}
.note.red{background:rgba(236,127,104,.07);border-color:#7a4337;border-left-color:var(--red)}
.note.teal{background:rgba(76,195,164,.07);border-color:#2f6f60;border-left-color:var(--teal)}
.viz{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:1.3rem 1.4rem 1rem;margin:1.2rem 0;max-width:52rem}
.viz h4{margin-bottom:.15rem}.viz .sub{font-size:.84rem;color:var(--mute);margin:0 0 .8rem;max-width:none}
.viz svg{width:100%;height:auto;display:block;overflow:visible}
.viz svg text{font-family:"Archivo",Arial,sans-serif}
.legend{display:flex;gap:1.2rem;font-size:.82rem;color:var(--mute);margin:.2rem 0 .4rem}
.legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:.4rem}
.tl{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:0;margin:3.2rem 0 0;position:relative}
.tl::before{content:"";position:absolute;left:0;right:0;top:6px;height:2px;background:var(--line)}
.tl div{position:relative;padding:1.5rem .9rem 0 0;font-size:.8rem;line-height:1.4;color:var(--mute)}
.tl div::before{content:"";position:absolute;left:0;top:0;width:14px;height:14px;border-radius:50%;background:var(--bg);border:2.5px solid var(--teal)}
.tl div.turn::before{border-color:var(--amber);background:var(--amber)}
.tl b{display:block;color:#fff;font-size:.86rem;margin-bottom:.15rem}
.pull{font-family:"Newsreader",Georgia,serif;font-size:clamp(1.4rem,2.6vw,2rem);line-height:1.32;max-width:38rem!important;margin:1rem 0 1.4rem;color:#fff;border-left:4px solid var(--amber);padding-left:1.3rem}
details{border:1px solid var(--line);border-radius:12px;background:var(--panel);margin:1rem 0}
details>summary{cursor:pointer;padding:.9rem 1.2rem;font-weight:600;font-size:.95rem;list-style:none}
details>summary::-webkit-details-marker{display:none}
details>summary::before{content:"+";display:inline-block;width:1.2rem;color:var(--teal);font-weight:800}
details[open]>summary::before{content:"\2212"}
details>.scroll{border:0;border-top:1px solid var(--line);border-radius:0;margin:0}
details>.src{padding:.6rem 1.2rem 0}
.memo{background:#f7f8f4;color:#13232a;border-radius:12px;padding:2.4rem clamp(1.3rem,4vw,3.2rem);max-width:50rem;font-family:"Newsreader",Georgia,serif;font-size:1.06rem;line-height:1.6}
.memo h3{font-family:"Archivo",sans-serif;font-stretch:112%;font-size:1.5rem;margin:0 0 1rem;color:#0c171c}
.memo p{max-width:none;margin:0 0 .95rem}
.memo .mine{border-left:3px solid #d28e05;padding-left:1rem;margin-left:-1rem}

.flow{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:1.6rem;margin:1.8rem 0 2rem}
.flow .step{position:relative;background:var(--panel);border:1px solid var(--line);border-top:3px solid var(--line);border-radius:10px;padding:1rem 1.05rem 1.1rem}
.flow .step.ai{border-top-color:var(--teal)}.flow .step.person{border-top-color:var(--amber)}
.flow .step:not(:last-child)::after{content:"";position:absolute;right:-1.25rem;top:50%;width:.9rem;height:2px;background:var(--mute)}
.flow small{display:block;font-size:.74rem;color:var(--mute);margin-bottom:.3rem}
.flow .ai small{color:var(--teal)}.flow .person small{color:var(--amber)}
.flow b{display:block;font-size:.95rem;color:#fff;line-height:1.25;margin-bottom:.35rem}
.flow span{display:block;font-size:.8rem;line-height:1.4;color:var(--mute)}
.card.pic{padding:0;overflow:hidden}.card.pic img{display:block;width:100%;height:auto;border-bottom:1px solid var(--line)}
.card.pic .in{padding:1.1rem 1.5rem 1.3rem}
@media (max-width:900px){.flow{grid-template-columns:1fr;gap:.9rem}.flow .step:not(:last-child)::after{display:none}}
footer{padding:2.6rem 0 4rem;font-size:.84rem;color:var(--mute)}
footer p{max-width:46rem}
@media (max-width:900px){.verdict{grid-template-columns:1fr;gap:1.6rem}.tl{grid-template-columns:1fr 1fr;row-gap:1.4rem}.tl::before{display:none}
section{padding:3.6rem 0}header.bar .btn{display:none}.hero{min-height:86vh;padding-bottom:3rem}.track{grid-template-columns:repeat(3,1fr)}.sweep{width:40vw}.readout{display:none}.hero .shade{background:linear-gradient(0deg,rgba(5,9,12,.97) 0%,rgba(5,9,12,.72) 55%,rgba(5,9,12,.25) 100%)}}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
@media print{header.bar{display:none}}
"""

FONTS = '<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@100..125,400..800&family=Newsreader:ital,opsz,wght@0,6..72,400..600;1,6..72,400&display=swap" rel="stylesheet">'

REC = '<span class="chip rec">Record</span>'
ASM = '<span class="chip asm">Assumption</span>'
OPN = '<span class="chip open">Open</span>'


FINDS = [(21.6, 3), (14.2, 9), (5.0, 2), (5.1, 2), (13.9, 9), (5.9, 4), (6.6, 3), (5.5, 2), (7.4, 3), (5.3, 6), (5.7, 2), (6.4, 18), (4.3, 33), (4.3, 26)]


def hero_wall():
    """Mosaic of LiDAR hillshade tiles. Sites 1-14 have a cross-section readout."""
    rest = list(range(14, 41))
    order, q = [], 0
    for r in range(7):
        row = []
        for c in range(6):
            if c in (3, 4):
                row.append(2 * r + (c - 3))
            else:
                row.append(rest[q % len(rest)])
                q += 1
        order.append(row)
    out = []
    for row in order:
        for c, n in enumerate(row):
            k = f"{n + 1:02d}"
            data = f' data-i="{n}" tabindex="0" role="button" aria-label="Show flagged site {n + 1}"' if n < 14 else ""
            out.append(f'<div class="site" style="--c:{c}"{data}><img src="assets/hero/s{k}-a.jpg" alt="" width="220" height="220"><img src="assets/hero/s{k}-b.jpg" alt="" width="220" height="220"></div>')
    one = "".join(out)
    two = re.sub(r' tabindex="0" role="button" aria-label="[^"]*"', ' tabindex="-1"', one)
    return f'<div class="track">{one}{two}</div>'


HERO_JS = r"""
var F=%s,wall=document.getElementById('wall');if(!wall)return;
var sites=[].slice.call(wall.querySelectorAll('.site[data-i]')),rx=document.getElementById('rx'),rx2=document.getElementById('rx2'),rd=document.getElementById('rd'),rp=document.getElementById('rp'),rn=document.getElementById('rn'),box=document.getElementById('readout');
var cur=-1,timer,still=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
function show(i){if(i===cur)return;sites.forEach(function(el){el.classList.toggle('on',+el.dataset.i===i);});cur=i;
var k=('0'+(i+1)).slice(-2);box.classList.add('swap');setTimeout(function(){rx.style.backgroundImage=rx2.style.backgroundImage='url(assets/hero/s'+k+'-x.jpg)';count(F[i][0]);rp.textContent=F[i][1]+(F[i][1]===1?' laser pulse':' laser pulses')+' reached it.';rn.textContent='Site '+(i+1)+' of 14';box.classList.remove('swap');[rx,rx2].forEach(function(el){el.classList.remove('draw');void el.offsetWidth;el.classList.add('draw');});},still?0:260);}
function count(v){if(still){rd.textContent=v.toFixed(1)+' ft';return;}var t0=performance.now();(function step(now){var a=Math.max(0,Math.min(1,(now-t0)/700));rd.textContent=(v*(1-Math.pow(1-a,3))).toFixed(1)+' ft';if(a<1)requestAnimationFrame(step);})(t0);}
function next(){var i;do{i=(Math.random()*14)|0;}while(i===cur);show(i);}
function run(){clearInterval(timer);if(!still)timer=setInterval(next,3000);}
wall.addEventListener('click',function(ev){var el=ev.target.closest('.site');if(!el)return;if(el.dataset.i){show(+el.dataset.i);run();}else{el.classList.add('peek');setTimeout(function(){el.classList.remove('peek');},1800);}});
wall.addEventListener('keydown',function(ev){if((ev.key==='Enter'||ev.key===' ')&&ev.target.dataset&&ev.target.dataset.i){ev.preventDefault();show(+ev.target.dataset.i);run();}});
for(var n=0;n<14;n++){new Image().src='assets/hero/s'+('0'+(n+1)).slice(-2)+'-x.jpg';}
show(0);run();
"""


def hero_script():
    import json
    return "<script>(function(){" + HERO_JS % json.dumps(FINDS) + "})();</script>"


def contours():
    """Topographic contour lines with one closed depression, the thing Terra looks for."""
    out = ['<svg class="contours" viewBox="0 0 1400 700" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><g fill="none" stroke="#223a43" stroke-width="1.2">']
    for k in range(11):
        pts = []
        for i in range(0, 29):
            x = i * 50
            y = 60 + k * 62 + 34 * math.sin(i / 3.1 + k * 0.55) + 16 * math.sin(i / 1.3 + k)
            pts.append(f"{x},{y:.0f}")
        out.append(f'<polyline points="{" ".join(pts)}"/>')
    out.append('</g><g fill="none" stroke="#2f5b54" stroke-width="1.2">')
    for r in (70, 48, 28, 11):
        out.append(f'<ellipse cx="250" cy="560" rx="{r * 1.5:.0f}" ry="{r}" transform="rotate(-14 250 560)"/>')
    out.append("</g></svg>")
    return "".join(out)


def chart_scenarios():
    vals = [("Conservative", -4288, "10 individuals, 5 grottos"), ("Base", -2159, "48 individuals, 15 grottos"), ("Bullish", 11149, "200 individuals, 30 grottos")]
    w = 380
    zero = 190 + w * 5000 / 17000
    out = ['<svg viewBox="0 0 700 176" role="img" aria-label="Bar chart of year-one cash result by scenario: conservative minus 4,288 dollars, base minus 2,159 dollars, bullish plus 11,149 dollars.">']
    out.append(f'<line x1="{zero:.1f}" y1="8" x2="{zero:.1f}" y2="150" stroke="#93a9a7" stroke-width="1"/>')
    out.append(f'<text x="{zero:.1f}" y="168" font-size="11" fill="#93a9a7" text-anchor="middle">$0</text>')
    for i, (name, v, note) in enumerate(vals):
        y = 20 + i * 46
        length = max(abs(v) / 17000 * w, 2)
        x = zero if v >= 0 else zero - length
        out.append(f'<text x="0" y="{y + 12}" font-size="13.5" fill="#e9f0ed" font-weight="600">{name}</text>')
        out.append(f'<text x="0" y="{y + 28}" font-size="11" fill="#93a9a7">{note}</text>')
        out.append(f'<rect x="{x:.1f}" y="{y}" width="{length:.1f}" height="20" rx="{4 if length > 10 else 1}" fill="#00a888"><title>{name}: {"-" if v < 0 else "+"}${abs(v):,} year-one cash result</title></rect>')
        lx = zero + length + 8 if v >= 0 else zero + 8
        out.append(f'<text x="{lx:.1f}" y="{y + 15}" font-size="13.5" fill="#e9f0ed" font-weight="700">{"-" if v < 0 else "+"}${abs(v):,}</text>')
    out.append("</svg>")
    return "".join(out)


def chart_share():
    w = 700
    need = 0.275 * w
    return f"""<svg viewBox="0 0 700 104" role="img" aria-label="Of about 10,000 organized US cavers, break-even needs about 2,750 free accounts, 27 percent, of which 110 pay.">
<text x="0" y="14" font-size="12.5" fill="#e9f0ed" font-weight="600">2,750 free accounts needed (27%)</text>
<text x="{w}" y="14" font-size="12.5" fill="#93a9a7" text-anchor="end">about 10,000 organized US cavers</text>
<rect x="0" y="26" width="{w}" height="20" rx="4" fill="#193038" stroke="#28414b"><title>About 10,000 organized US cavers (National Speleological Society membership)</title></rect>
<rect x="0" y="26" width="{need:.0f}" height="20" rx="4" fill="#00a888"><title>2,750 free accounts needed at 4% conversion: 27% of organized cavers</title></rect>
<rect x="0" y="26" width="8" height="20" fill="#d28e05"><title>110 paying individuals</title></rect>
<text x="0" y="70" font-size="12" fill="#93a9a7">The thin amber line at the left edge is the 110 who would need to pay.</text>
<text x="0" y="90" font-size="12" fill="#93a9a7">Today: 9 people have tried it and 3 use it.</text>
</svg>"""


def chart_model():
    data = [("Virginia, central", 0.74, 0.85), ("Virginia, north", 0.57, 0.75), ("Virginia, southwest", 0.62, 0.76), ("Kentucky, version 2", 0.78, 0.89)]
    x0, w = 170, 470

    def sx(v):
        return x0 + (v - 0.5) / 0.5 * w

    out = ['<svg viewBox="0 0 700 214" role="img" aria-label="Dumbbell chart of average precision, hand-written score versus trained model, in four held-out regions. The model is higher in all four.">']
    for t in (0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
        out.append(f'<line x1="{sx(t):.0f}" y1="8" x2="{sx(t):.0f}" y2="176" stroke="#28414b" stroke-width="1"/><text x="{sx(t):.0f}" y="192" font-size="11" fill="#93a9a7" text-anchor="middle">{t:.1f}</text>')
    for i, (name, a, b) in enumerate(data):
        y = 30 + i * 42
        out.append(f'<text x="0" y="{y + 4}" font-size="13" fill="#e9f0ed">{name}</text>')
        out.append(f'<line x1="{sx(a):.1f}" y1="{y}" x2="{sx(b):.1f}" y2="{y}" stroke="#4a626a" stroke-width="2"/>')
        out.append(f'<circle cx="{sx(a):.1f}" cy="{y}" r="6" fill="#9c9c9c" stroke="#13232a" stroke-width="2"><title>{name}: hand-written score {a}</title></circle>')
        out.append(f'<circle cx="{sx(b):.1f}" cy="{y}" r="6" fill="#00a888" stroke="#13232a" stroke-width="2"><title>{name}: trained model {b}</title></circle>')
        out.append(f'<text x="{sx(b) + 12:.1f}" y="{y + 4}" font-size="12.5" fill="#e9f0ed" font-weight="700">{b:.2f}</text>')
        out.append(f'<text x="{sx(a) - 12:.1f}" y="{y + 4}" font-size="12" fill="#93a9a7" text-anchor="end">{a:.2f}</text>')
    out.append(f'<text x="{x0}" y="210" font-size="11" fill="#93a9a7">Average precision on held-out regions. 1.0 is a perfect ranking.</text></svg>')
    return "".join(out)


def chart_profile():
    dots = []
    for i in range(0, 108):
        x = 56 + i * 6
        y = 58 + 6 * math.sin(i / 9.0) + 3 * math.sin(i / 2.3) + (i % 3) * 1.2
        if 228 < x < 246 or 500 < x < 518:
            continue
        dots.append(f'<circle cx="{x}" cy="{y:.1f}" r="2"/>')
    return f"""<svg viewBox="0 0 700 214" role="img" aria-label="Schematic cross-section of the ground. Ground points follow the surface. Two clusters of LiDAR returns sit below it, 14.2 feet and 21.6 feet down.">
<g stroke="#28414b"><line x1="54" y1="60" x2="700" y2="60"/><line x1="54" y1="120" x2="700" y2="120"/><line x1="54" y1="180" x2="700" y2="180"/></g>
<g font-size="11" fill="#93a9a7"><text x="0" y="64">surface</text><text x="0" y="124">-10 ft</text><text x="0" y="184">-20 ft</text></g>
<g fill="#9c9c9c">{"".join(dots)}</g>
<g fill="#d28e05" stroke="#13232a" stroke-width="1.5">
<circle cx="236" cy="128" r="5"/><circle cx="241" cy="139" r="5"/><circle cx="233" cy="143" r="5"/><circle cx="239" cy="145.2" r="5"><title>Return 14.2 ft below the surrounding ground</title></circle>
<circle cx="508" cy="150" r="5"/><circle cx="513" cy="171" r="5"/><circle cx="505" cy="184" r="5"/><circle cx="511" cy="189.6" r="5"><title>Return 21.6 ft below the surrounding ground</title></circle></g>
<g font-size="13" font-weight="700" fill="#e9f0ed"><text x="256" y="149">14.2 ft below</text><text x="528" y="194">21.6 ft below</text></g>
<g font-size="11.5" fill="#93a9a7"><circle cx="60" cy="207" r="3" fill="#9c9c9c"/><text x="69" y="211">ground points</text><circle cx="170" cy="207" r="4.5" fill="#d28e05"/><text x="180" y="211">returns from below the surface</text></g>
</svg>"""


def page():
    funnel = '<div class="funnel">' + "".join(
        f'<div class="r{" zero" if r["count"] == "0" else ""}"><b>{e(r["count"])}</b><div><div class="lab">{e(r["stage"])}<small>{e(r["of_previous"])}</small></div><div class="bar" style="width:{max(3, int(r["count"]) * 11)}%"></div></div></div>'
        for r in rows_of("funnel")) + "</div>"
    match = rows_of("live_vs_repo")
    n_match = sum(1 for r in match if r["live_matches_team_branch"] == "yes")

    S = []
    S.append(f"""
<div class="hero" id="top"><div class="wall" id="wall">{hero_wall()}</div><div class="sweep" aria-hidden="true"></div><div class="shade"></div><div class="wrap">
<h1>A map for people who go underground.</h1>
<p class="lede">Terra puts LiDAR terrain, karst geology, 262,221 public cave and mine records, and a caver's own private pins on one map.</p>
<div class="actions"><a class="btn" href="{APP}">Open the live map</a><a class="btn quiet" href="#memo">Read the memo</a><a class="btn quiet" href="files/Terra-Financial-Model.xlsx">Get the model</a></div>
<p class="lightnote">Behind this text: real LiDAR terrain from a private ranch survey. Each red cross is a spot our scanner flagged. Click a tile to see its cross-section. Coordinates are removed.</p>
</div>
<figure class="readout" id="readout" role="img" aria-label="Cross-sections of LiDAR points through the lit site. Ground returns form the surface line and a few returns sit well below it."><div class="px we" id="rx"></div><div class="px sn" id="rx2"></div>
<figcaption><span class="rn" id="rn">Site 1 of 14</span><b id="rd">21.6 ft</b>below the surrounding ground. <span id="rp">3 laser pulses reached it.</span></figcaption></figure>
</div>
<div class="intro"><div class="wrap">
<div class="verdict"><div><p class="call">Our call</p><strong>Close.</strong></div>
<div><p>Terra works, and three cavers still keep their pins in it. We are closing it anyway. The cavers most worth serving oppose publishing cave locations, the whole market is about 10,000 people, and breaking even would take 27% of them.</p>
<p>This site is the full company package: what we built, what the records show, and what someone would need to pick it up.</p></div></div>
<p class="key">How to read this site: {REC} a file, commit or log backs the claim. {ASM} our estimate, not a result. {OPN} broken, unverified or missing, and we say so. The main repository is private, so the <a href="evidence.html">evidence index</a> quotes the exact line behind each key claim.</p>
<figure class="shot"><a href="{APP}"><img src="assets/terra-map.png" width="1400" height="875" alt="The Terra map of North America. Round teal markers count catalog records by region, such as 41,917 in the Southwest and 22,067 in the Appalachians. Amber diamonds mark pins that users added."></a>
<figcaption>The live app on December 10, 2026. Teal circles count public records. Amber diamonds are pins users chose to share.</figcaption></figure>
{hero_script()}
</div></div>""")

    # ---------------- memo
    paras = memo_paragraphs()
    mine = set((P / "data" / "memo_financial_section.txt").read_text().strip().split("\n"))
    memo_html = "".join(f'<p class="{"mine" if t in mine else ""}">{e(t)}</p>' for t in paras[1:])
    S.append(f"""
<section id="memo"><div class="wrap">
<h2>Investor memo</h2>
<p class="ask">The brief: two pages. The company, traction, economics, who built what, and the call.</p>
<p style="margin:1.6rem 0 1.2rem;max-width:none;display:flex;flex-wrap:wrap;gap:.7rem"><a class="btn" href="files/Terra-Investor-Memo.docx">Download the memo (Word)</a><a class="btn quiet" href="files/Terra-Investor-Memo.pdf">PDF, two pages</a><a class="btn quiet" href="memo.html">Print view</a></p>
<div class="memo"><h3>{e(paras[0])}</h3>{memo_html}</div>
<p class="src" style="margin-top:.8rem">Ian wrote the memo. The two paragraphs marked with an amber line are Bohdan's financial section. The rest is Ian's text, unchanged. Ian's original: <a href="records/Terra-Investor-Memo-Ian-draft.docx">records/Terra-Investor-Memo-Ian-draft.docx</a>.</p>
<h3>Who built what</h3>
<div class="scroll"><table><thead><tr><th>Who</th><th>What they did</th><th>Record</th></tr></thead><tbody>
<tr><td><strong>Ian</strong></td><td>The caver, surveyor and technical lead. Brought the customer problem, the caving network and all nine reviewers. Found the public cave databases and imported them into the catalog. Directed the public map, the sourced search areas and the server through AI coding agents. Judged what is safe to publish. Wrote the memo and the traction and experiments accounts.</td><td>{pr(7)}, {pr(13)} to {pr(16)}, {blob("docs/terra_class_final_20261127.md")}</td></tr>
<tr><td><strong>Bohdan</strong></td><td>The technical lead. Built the scan-to-map pipeline, the LiDAR lead finder and its trained sinkhole model, the Terra field app, the company website, the financial model and this site.</td><td>{pr(1)} to {pr(6)} (merged), {pr(8)}, {pr(17)}, {blob("docs/31-lead-model-pilot.md")}</td></tr>
<tr><td><strong>Claude Code and Codex</strong></td><td>Wrote most of the code and tests, ran the research, reviewed each other's work, and deployed releases. A person approved direction, publication and anything touching a private location.</td><td>281 commits, 17 pull requests, agent messages in {blob("comms/messages", "comms/messages/")}</td></tr>
</tbody></table></div>
<p class="src">Commit authorship: 179 under Bohdan's name, 92 under Codex, 3 under Ian. Ian's work was mostly committed by the agents he directed, so the count understates it.</p>
</div></section>""")

    # ---------------- model
    S.append(f"""
<section id="model"><div class="wrap">
<h2>Financial model</h2>
<p class="ask">The brief: an editable spreadsheet. Assumptions apart from actuals. What a customer costs to acquire, margin per sale, AI cost per transaction, and break-even.</p>
<p><a class="btn" href="files/Terra-Financial-Model.xlsx">Download the spreadsheet (.xlsx)</a></p>
<p>Every result is a live formula. Change the scenario in one cell and all sheets recalculate. Assumptions and actuals sit on separate sheets. The numbers here were checked by recalculating the workbook independently in Python. Generator: {blob("scripts/build_final_model.py")}.</p>
<div class="stack" style="margin-top:1.6rem">
<div class="viz"><h4>What breaking even would take</h4><p class="sub">Base case, cash costs only {ASM}</p>{chart_share()}</div>
<div class="viz"><h4>Year-one cash result by scenario</h4><p class="sub">Revenue less card fees, hosting, AI subscriptions, server and marketing {ASM}</p>{chart_scenarios()}</div>
</div>
<div class="note">This is why we are closing. The margins are fine: a membership keeps 90 cents of each dollar. The problem is the count. Covering $521 a month needs 15 paying grottos and 110 paying individuals, drawn from a community of about 10,000, most of whom guard their locations. Paying ourselves $25 an hour raises it to 314 paying individuals.</div>
<h3>Unit economics</h3>
<div class="scroll"><table><thead><tr><th>Measure</th><th class="num">Conservative</th><th class="num">Base</th><th class="num">Bullish</th><th>Status</th></tr></thead><tbody>
<tr><td>Individual membership, per year</td><td class="num">$29</td><td class="num">$39</td><td class="num">$59</td><td>{ASM} Gaia GPS Premium lists near $40</td></tr>
<tr><td>Grotto plan, per year</td><td class="num">$120</td><td class="num">$180</td><td class="num">$300</td><td>{ASM} never offered</td></tr>
<tr><td><strong>Margin per individual sale</strong></td><td class="num">$25.22 (87%)</td><td class="num">$34.93 (90%)</td><td class="num">$54.35 (92%)</td><td>Formula: price less card fee, storage, AI</td></tr>
<tr><td><strong>Cost to acquire an individual</strong></td><td class="num">$0</td><td class="num">$25.00</td><td class="num">$15.00</td><td>{ASM} Actual to date: $0, all word of mouth {REC}</td></tr>
<tr><td>Cost to acquire a grotto (founder time)</td><td class="num">$100</td><td class="num">$75</td><td class="num">$50</td><td>{ASM} hours at $25</td></tr>
<tr><td><strong>AI cost per transaction, at run time</strong></td><td class="num">$0.00</td><td class="num">$0.00</td><td class="num">$0.00</td><td>{REC} the app calls no AI model</td></tr>
<tr><td>AI cost to build one reviewed search area</td><td class="num">$0.25</td><td class="num">$0.25</td><td class="num">$0.25</td><td>Two $200-a-month memberships for three months, over 4,781 areas</td></tr>
<tr><td>Lifetime value of an individual</td><td class="num">$63</td><td class="num">$116</td><td class="num">$272</td><td>{ASM} churn was never measured</td></tr>
<tr><td>Paying individuals in year one</td><td class="num">10</td><td class="num">48</td><td class="num">200</td><td>{ASM}</td></tr>
<tr><td>Paying grottos in year one</td><td class="num">5</td><td class="num">15</td><td class="num">30</td><td>{ASM} of about 250 grottos</td></tr>
<tr><td>Year-one revenue</td><td class="num">$890</td><td class="num">$4,572</td><td class="num">$20,800</td><td>Formula</td></tr>
<tr><td>Year-one cash result</td><td class="num">-$4,288</td><td class="num">-$2,159</td><td class="num">$11,149</td><td>Formula</td></tr>
<tr><td>Result if founders are paid $25 an hour</td><td class="num">-$10,788</td><td class="num">-$9,284</td><td class="num">$3,649</td><td>Formula</td></tr>
<tr><td><strong>Break-even, paying individuals</strong> on top of the grottos above</td><td class="num">180</td><td class="num">110</td><td class="num">0</td><td>Formula, cash costs only</td></tr>
</tbody></table></div>
<h3>Actuals</h3>
<div class="scroll"><table><thead><tr><th>Actual</th><th class="num">Value</th><th>Record</th></tr></thead><tbody>
<tr><td>Revenue and paid orders</td><td class="num">$0 and 0</td><td>{REC} {blob("notes/ian/company-readiness-20261028/cost-and-evidence-record.json", "cost-and-evidence-record.json")}</td></tr>
<tr><td>Marketing spend</td><td class="num">$0</td><td>{REC} Same record. No paid campaign ran.</td></tr>
<tr><td>What we paid for AI</td><td class="num">$200 a month each</td><td>{ASM} Stated by the founders. No receipts were kept, so this is our word, not a record.</td></tr>
<tr><td>What the server and domain cost</td><td class="num">Not known</td><td>{OPN} Not in the records. The spreadsheet leaves these cells blank instead of guessing.</td></tr>
<tr><td>Claude Code usage measured on Bohdan's Mac, December only</td><td class="num">13.6M tokens</td><td>{REC} <a href="data/ai_usage.csv">data/ai_usage.csv</a>. Earlier months are not on this machine.</td></tr>
<tr><td>AI model calls made by the app per customer action</td><td class="num">0</td><td>{REC} {blob("apps/public_explore/requirements.txt")} has no model client</td></tr>
</tbody></table></div>
<p class="src">Earlier models are kept on the History sheet. The September mapping-service model lost $116.70 per $900 job once labor was counted: {blob("docs/26-september-29-business-decision.md")}. Market size and price sources are listed with URLs on the Assumptions sheet.</p>
</div></section>""")

    # ---------------- traction
    S.append(f"""
<section id="traction"><div class="wrap">
<h2>Traction records</h2>
<p class="ask">The brief: customer and order logs, campaign data, and conversion at each stage. Show the leads, do not count them.</p>
<p>We have nine. Each one is a row below, with names removed. The source is Ian's written account of his calls and texts with them. The original messages are on his phone.</p>
<p style="margin:1.2rem 0 1.6rem;max-width:none;display:flex;flex-wrap:wrap;gap:.7rem"><a class="btn" href="traction.html">Read the traction narrative</a><a class="btn quiet" href="records/Terra-Traction-Evidence.docx">Download it (Word)</a></p>
<div class="viz"><h4>Conversion at each stage</h4><p class="sub">People, mid to late November 2026 {REC}</p>{funnel}</div>
<p class="src">Record: <a href="data/funnel.csv">data/funnel.csv</a></p>
<h3>The nine cavers</h3>
{table("reviewers", {"id": "Caver", "how_reached": "How they reached Terra", "referred_by": "Referred by", "period": "When", "feedback_channel": "Feedback by", "uploaded_pins": "Uploaded pins", "still_storing_pins_privately": "Still using it", "paid": "Paid"})}
<p>Three of the nine hold leadership roles in three different grottos. We did not record which row is which, or each person's answer on public versus private sharing, so those cells say "not recorded" instead of a guess. A slight majority preferred to keep locations private.</p>
<h3>Orders</h3>
{table("orders", {"order_id": "Order", "date": "Date", "customer_id": "Customer", "product": "Product", "amount_usd": "Amount", "status": "Status", "note": "Note"}, empty="No rows. Nobody was ever charged, so there are no orders to log.")}
<p>The sales flow in {pr(9)} takes an inquiry through proposal, a $19 test checkout and delivery. It is a local simulator that never charges a card, so its test orders are not listed as orders.</p>
<h3>Campaigns</h3>
{table("campaigns", {"campaign": "Campaign", "channel": "Channel", "status": "Status", "date": "Date", "invitations_sent": "Invitations sent", "page_visit_rows": "Page visits logged", "responses": "Responses", "qualified_responses": "Qualified", "spend_usd": "Spend ($)"}, "wide")}
<div class="note red">What this shows: the campaign software works and was demonstrated in class, but the prepared caver campaign was never sent. Every real response came from Ian texting people he knows.</div>
<h3>What they asked for and what we shipped</h3>
{table("feedback", {"what_cavers_asked_for": "What cavers asked for", "status": "Status", "what_we_did": "What we did", "record": "Record"}, "wide")}
<h3>What the app holds</h3>
<div class="stats">
<div class="stat"><b>262,221</b><span class="t">public catalog records, 83,530 of them caves</span>{REC}</div>
<div class="stat"><b>4,781</b><span class="t">reviewed search areas, each with a source and a stated radius</span>{REC}</div>
<div class="stat"><b>568</b><span class="t">source documents kept by the November crawl</span>{REC}</div>
<div class="stat"><b>1 city</b><span class="t">Austin: one contributor's records cover nearly every cave there</span>{REC}</div>
</div>
<p class="src">Records: {blob("docs/terra_class_final_20261127.md")}, {blob("docs/terra_hundreds_release_20261128.md")}. Live counts of accounts, pins and files sit in the hosted database under Ian's account and were not read for this package. {OPN}</p>
</div></section>""")

    # ---------------- system map
    def row(fn, tool, ai, person, rec):
        return f"<tr><td><strong>{fn}</strong></td><td>{tool}</td><td>{ai}</td><td>{person}</td><td>{rec}</td></tr>"

    rows = [
        row("Market research", "Claude Code research reports with sourced notes", "Reads and summarizes about 300 sources. Every claim needs a URL", "Founders pick the customer and the offer", blob("research", "research/") + ", " + blob("docs/03-market-map.md")),
        row("Product and code", "Claude Code, Codex, GitHub pull requests, automated tests", "Writes code and tests. One agent reviews the other's work", "A founder approves each feature and each merge to main", "Git history, " + f'<a href="{REPO}/pulls?q=is%3Apr">17 pull requests</a>'),
        row("Public catalog", blob("apps/public_explore/catalog_import.py", "catalog_import.py") + " from OpenStreetMap, USGS, Wikidata, National Park Service", "Writes importers and finds duplicates", "Founders approve each source and its license. Sites whose terms forbid copying are never scraped", blob("docs/34-open-underground-sources.md") + ". The built database is on the server and is rebuilt by script"),
        row("Sourced search areas", "Crawler and circle tools, " + blob("scripts", "scripts/terra_*.py"), "Finds distance clues in documents and drafts a search circle with a radius", "A reviewer approves every circle before it is public. Author and reviewer are separate accounts", blob("notes/ian/public-source-pilot", "notes/ian/public-source-pilot/")),
        row("The customer app", "Map site on ChatGPT hosting with a small server program, " + blob("apps/public_explore/static_demo/hosted/worker.mjs", "worker.mjs"), "Nothing at run time. No AI model is called when a customer uses the map", "The customer decides whether each pin is private or public", "Hosted database and file storage: accounts, pins, private files"),
        row("LiDAR lead finding", blob("apps/lead_review", "apps/lead_review/") + ", " + blob("src/cavemap/leads", "src/cavemap/leads/") + ", " + blob("scripts/terra_raw_returns.py", "raw-return scanner"), "A trained model ranks terrain dips. A scanner flags LiDAR returns below ground", "A caver accepts or rejects each lead and checks it in the field", blob("docs/31-lead-model-pilot.md") + ". Review data stays on the caver's own machine"),
        row("Marketing", "Campaign studio in the app, " + blob("apps/public_explore/marketing.py", "marketing.py") + " and " + blob("apps/public_explore/creative.py", "creative.py"), "Templates for the ad image and copy, built by Claude Code", "The owner reviews each version and chooses to publish or send", "Campaign tables in the app database, plus exported bundles"),
        row("Sales and onboarding", "Inquiry-to-checkout flow, " + blob("apps/public_explore/sales.py", "sales.py") + ", off by default", "Nothing at run time", "The operator approves each proposal. No real charge exists", "Test-only sales tables, " + blob("docs/34-sales-onboarding-2026-10-28.md")),
        row("Delivery and support", "The app, account export, recovery code", "Nothing at run time", "The operator handles support, data requests, takedowns and recovery", blob("docs/terra_launch_readiness.md")),
        row("Finance", '<a href="files/Terra-Financial-Model.xlsx">Financial model</a> and the cost record', "Builds the spreadsheet and rechecks its formulas", "Founders enter real bills and choose prices", blob("notes/ian/company-readiness-20261028/cost-and-evidence-record.json", "cost-and-evidence-record.json")),
        row("Hosting and releases", "ChatGPT hosting for the map, a rented server for the full app and crawler, GitHub Actions for tests", "Deploys a release after backing up the previous one", "Ian authorizes each deployment", blob("docs/terra_hundreds_release_20261128.md") + ". Backups are on the server"),
        row("Management", "A written mailbox between agents, a decision log, one to-do list", "Agents hand work to each other in writing", "A founder confirms every decision before it counts", blob("comms/decisions.md") + ", " + blob("TODO.md")),
        row("Privacy and safety", "Private by default, review before publishing, photo location data stripped", "Tests enforce the rules on every change", "A reviewer approves anything public. Sensitive records cannot be submitted", blob("CLAUDE.md") + ", " + blob("apps/public_explore/test_observations.py", "tests")),
    ]
    S.append(f"""
<section id="system"><div class="wrap">
<h2>System map</h2>
<p class="ask">The brief: every function of the business, the tool behind it, what AI does, where a person decides, and where each record lives.</p>
<p class="pull">AI does the work. A person decides anything that reaches a customer or reveals a location.</p>
<div class="flow" aria-label="How work moves through the company">
<div class="step"><small>Sources</small><b>Public records and documents</b><span>OpenStreetMap, USGS, park service pages, survey PDFs</span></div>
<div class="step ai"><small>AI</small><b>Collects and drafts</b><span>Imports records, finds distance clues, drafts each search area</span></div>
<div class="step person"><small>Person</small><b>Reviews and approves</b><span>Nothing goes public until a reviewer signs off</span></div>
<div class="step"><small>Product</small><b>The live map</b><span>262,221 records and 4,781 search areas, no AI at run time</span></div>
<div class="step person"><small>Customer</small><b>Chooses private or public</b><span>Each pin stays private unless its owner shares it</span></div>
</div>
<div class="scroll"><table class="wide"><thead><tr><th>Function</th><th>Tool</th><th>What AI does</th><th>Where a person decides</th><th>Where the record lives</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<h3>Where it runs</h3>
<div class="scroll"><table><thead><tr><th>Piece</th><th>Runs on</th><th>Holds</th><th>Who controls it</th></tr></thead><tbody>
<tr><td><strong>Public map and private files</strong></td><td>ChatGPT hosting, <a href="{APP}">live</a></td><td>Accounts, pins, uploaded files, recovery codes</td><td>Ian's account</td></tr>
<tr><td><strong>Full app, crawler and catalog</strong></td><td>A rented server</td><td>Catalog database, 193 MB source cache, backups</td><td>Ian</td></tr>
<tr><td><strong>Field app and LiDAR lead review</strong></td><td>The caver's own computer</td><td>Private leads, reviews, photos</td><td>Each user</td></tr>
<tr><td><strong>Code, tests, decisions, this package</strong></td><td>GitHub, private repository</td><td>All source and history</td><td>Bohdan (owner), Ian (collaborator)</td></tr>
</tbody></table></div>
<div class="note teal">The live site matches the repository. On December 10 we downloaded {len(match)} files from the live map and compared them with the <code>team/class-map-dec2</code> branch: {n_match} of {len(match)} are identical once Windows line endings are normalized. Record: <a href="data/live_vs_repo.csv">data/live_vs_repo.csv</a>.</div>
<h3>Taking it over on Monday</h3>
<div class="cols">
<div class="card"><h4>What you get</h4><ul><li>All source, tests and history in one repository</li><li>A live map with 262,221 records and 4,781 sourced search areas</li><li>Written run instructions and release notes for every deploy</li><li>This package: memo, model, records</li></ul></div>
<div class="card"><h4>What you must get from Ian</h4><ul><li>The ChatGPT hosting project that serves the live map</li><li>The server login, with the catalog database and backups</li><li>Introductions to the three cavers who still use it</li></ul></div>
<div class="card"><h4>First week</h4><ul><li>Merge the team branch to main: ten pull requests are still open</li><li>Rewrite the last three failing browser-code tests</li><li>Move hosting to an account the company owns</li><li>Enter the server bill in the model's Actuals sheet</li></ul></div>
</div>
</div></section>""")

    # ---------------- experiments
    S.append(f"""
<section id="experiments"><div class="wrap">
<h2>Experiments, failures and fixes</h2>
<p class="ask">The brief: the frontier experiment and what it showed, what broke and how we fixed it, and the assumption reality challenged most.</p>
<h3>The assumption reality challenged most</h3>
<p class="pull">We assumed cavers wanted a public database of caves. Most of the cavers we asked want the opposite: a private place for their own locations.</p>
<p>Protecting cave locations is a strong norm in caving, and the people most worth having as customers hold it most firmly. We changed the product in response: pins are private by default and sharing is the customer's choice. But the conflict runs deeper than a setting. A public database needs contributions, and the experts who could contribute are the ones who object to it. That conflict is the main reason we are closing.</p>
<p style="margin:1.2rem 0 1.6rem;max-width:none;display:flex;flex-wrap:wrap;gap:.7rem"><a class="btn" href="experiments.html">Read the experiments narrative</a><a class="btn quiet" href="records/Terra-Experiments-Failures-and-Fixes.docx">Download it (Word)</a></p>
<h3>Frontier experiment: can AI find cave leads in LiDAR?</h3>
<p>An experienced caver we work with scans terrain maps by hand for depressions and pins the promising ones. We tested whether a model could rank them for him.</p>
<div class="stack">
<div class="viz"><h4>A trained model beats hand-written rules</h4><p class="sub">Ranking mapped sinkholes in regions the model never saw {REC}</p>
<div class="legend"><span><i style="background:#9c9c9c"></i>Hand-written score</span><span><i style="background:#00a888"></i>Trained model</span></div>{chart_model()}</div>
<div class="viz"><h4>Raw LiDAR returns show holes the terrain image hides</h4><p class="sub">A schematic drawn from the two depths in our review sheets, not a plot of the original points. Four of the real sheets are below.</p>{chart_profile()}</div>
<div class="finds">
<figure><img src="assets/lidar-find-1.jpg" width="1200" height="275" loading="lazy" alt="Review sheet: two terrain images with a red cross on a small pit, and two cross-sections where red points drop to about 22 feet below the ground line."><figcaption>21.6 ft below the surrounding ground, 3 laser pulses. The terrain image shows a faint dimple; the raw returns show the depth.</figcaption></figure>
<figure><img src="assets/lidar-find-2.jpg" width="1200" height="275" loading="lazy" alt="Review sheet: red points about 14 feet below a nearly flat ground line."><figcaption>14.2 ft below, 9 pulses.</figcaption></figure>
<figure><img src="assets/lidar-find-3.jpg" width="1200" height="275" loading="lazy" alt="Review sheet: red points about 14 feet below flat ground near a cliff edge."><figcaption>13.9 ft below, 9 pulses. The reviewer noted this one is visible on satellite imagery.</figcaption></figure>
<figure><img src="assets/lidar-find-4.jpg" width="1200" height="275" loading="lazy" alt="Review sheet: red points about 9 feet below ground beside a ledge."><figcaption>6.6 ft below, 3 pulses. The reviewer's note: a great find.</figcaption></figure>
</div>
<p class="src">From the reviewer's sheets for a private ranch survey. In the plots, brown points are ground returns and red points are returns classified as below ground. The left title on each sheet held coordinates and is blanked.</p>
</div>
<details><summary>All five tests, with baselines and limits</summary>
<div class="scroll"><table><thead><tr><th>Test</th><th>Baseline</th><th>Result</th><th>What it does not show</th></tr></thead><tbody>
<tr><td>Virginia: 60 map squares, 2,249 dips. Train on two regions, test on the third</td><td>Hand-written score: average precision 0.74, 0.57, 0.62</td><td>Trained model: 0.85, 0.75, 0.76. Better in all three regions</td><td>Labels are mapped sinkholes, not caves</td></tr>
<tr><td>Kentucky: 90 squares, 3,393 dips, labels from the state LiDAR sinkhole map</td><td>Hand score 0.78. Top-10 lists 56% real</td><td>Version two: 0.89. Top-10 lists 64% real</td><td>How it transfers to other geology</td></tr>
<tr><td>Blind check on aerial photos of top-ranked dips missing from the state inventory</td><td>None</td><td>About 60 to 75% look like real sinkholes</td><td>A photo is not a field visit</td></tr>
<tr><td>1-metre versus 3-metre elevation data on 24 Kentucky squares</td><td>3 m: 77% recall</td><td>1 m: 79% recall but worse top-10 lists. We kept 3 m</td><td></td></tr>
<tr><td>Individual LiDAR returns below the ground surface</td><td>The processed terrain image, where these holes are invisible</td><td>Points 14.2 ft and 21.6 ft below the surrounding ground</td><td>No field labels. A public Maryland sample returned zero candidates</td></tr>
</tbody></table></div>
<p class="src">Records: {blob("docs/31-lead-model-pilot.md")}, commits {commit("7901eb2")}, {commit("016e628")}, {commit("c68b67a")}, {commit("bb75865")}, {blob("docs/terra_raw_detector.md")}.</p></details>
<p><strong>What it showed.</strong> A trained model beats hand rules at ranking mapped sinkholes, and raw LiDAR returns reveal depth the standard terrain image hides. <strong>What it did not show:</strong> that either one finds new caves. We had no nearby sites to check in person, so we kept the finder out of the public app instead of shipping an unproven claim.</p>
<h3>Second experiment: can a crawler locate caves from public documents?</h3>
<p>A three-day crawl kept 568 documents from 355 starting links and found 2,946 mentions of caves. Only 7 held an explicit distance clue we could turn into a search area, about 1.2%. A better parser found 15 in the same documents. More pages do not produce a map by themselves. The review step is the real cost. {REC} {blob("docs/terra_class_final_20261127.md")}</p>
<h3>What broke and how we fixed it</h3>
<div class="scroll"><table class="wide"><thead><tr><th>What broke</th><th>How we found it</th><th>The fix</th><th>Record</th></tr></thead><tbody>
<tr><td><strong>Lead pins sat up to about 200 m off</strong>, north to south, near property edges</td><td>Checking pins against the elevation source</td><td>Corrected the map extent, moved saved pins in place, kept every review</td><td>{commit("685d6b7")}, {commit("40499ec")}</td></tr>
<tr><td><strong>The first model ranked small pits low</strong></td><td>Older sinkhole inventories hold only 4 to 7% small dips. The LiDAR-era map holds 45%</td><td>Retrained on the LiDAR-era map</td><td>{commit("016e628")}</td></tr>
<tr><td><strong>A shared photo could leak its GPS location</strong> and original file name</td><td>Review by the second agent</td><td>Shared photos are re-rendered as clean copies with generic names. Tests cover it</td><td>{pr(11)}</td></tr>
<tr><td><strong>Imported pin notes could inject code</strong> into the page</td><td>Code review</td><td>Notes are escaped before display</td><td>{commit("901d830")}</td></tr>
<tr><td><strong>Large areas failed</strong> with a USGS server error</td><td>A 4 km test box failed while a 2 km box worked</td><td>Requests are split into tiles, retried and timed out. 10 km by 10 km now runs in about 3 minutes</td><td>{pr(3)}</td></tr>
<tr><td><strong>Water hints vanished</strong> when the USGS service was down</td><td>A live outage</td><td>OpenStreetMap is the backup source</td><td>{pr(5)}</td></tr>
<tr><td><strong>Account export left out newer records</strong>, and deleting an account could remove other people's work</td><td>Review before the class release</td><td>Export includes everything owned. Deletion keeps other contributors' data</td><td>{pr(13)}</td></tr>
<tr><td><strong>Map tiles failed during a live rehearsal</strong></td><td>Browser check on the deployed site</td><td>Tile address aligned with the allowed host. Cached terrain used for wide views</td><td>{blob("docs/32-class-launch-2026-10-19.md")}</td></tr>
<tr><td><strong>29 of 79 browser-code tests were failing</strong> and GitHub's automatic checks had been red since December 2</td><td>Running the tests for this package</td><td>The test setup lacked the new map-overview feature. Added it: 76 of 79 now pass</td><td>{pr(17)}, <a href="records/test-run-2026-12-10.txt">test run</a></td></tr>
<tr><td><strong>Selling mapping jobs at $900 lost $116.70 a job</strong></td><td>The September financial model, once labor was counted</td><td>Stopped selling mapping jobs and moved to the explorer map</td><td>{blob("docs/26-september-29-business-decision.md")}</td></tr>
</tbody></table></div>
<h3>Still broken</h3>
<div class="scroll"><table class="wide"><thead><tr><th>Problem</th><th>Detail</th></tr></thead><tbody>
<tr><td>{OPN} <strong>Three browser-code tests still fail</strong></td><td>Two assert the old wide-zoom grouping that the December 2 overview feature replaced. One needs a generated export folder. Python tests: 297 of 297 pass</td></tr>
<tr><td>{OPN} <strong>LiDAR tiles load slowly</strong></td><td>Reviewers reported long waits when zoomed in. Not fixed</td></tr>
<tr><td>{OPN} <strong>Private grotto sharing was never built</strong></td><td>It was the top request from reviewers</td></tr>
<tr><td>{OPN} <strong>The scan-to-map pipeline misses its accuracy targets</strong></td><td>All four benchmark cases fail, with 11 known volume failures. Parked in September</td></tr>
<tr><td>{OPN} <strong>Ten pull requests were never merged to main</strong></td><td>Main still holds the October 5 code. The live site runs from the team branch</td></tr>
<tr><td>{OPN} <strong>Actual costs were never reconciled</strong></td><td>AI memberships are founder-stated at $200 a month each, with no receipts. The server bill is not in the records</td></tr>
</tbody></table></div>
</div></section>""")

    # ---------------- code
    S.append(f"""
<section id="code"><div class="wrap">
<h2>Code and live links</h2>
<p class="ask">The brief: repository access with source, tests and version history, plus links to the full working system.</p>
<div class="cols">
<div class="card"><h4>Use it</h4><ul>
<li><a href="{APP}">Terra live map</a>: browse, search, add a private pin, keep private files</li>
<li><a href="{OLD}">Original project website</a> from September, with a 3D cave scan you can turn</li>
<li><a href="files/Terra-Financial-Model.xlsx">Financial model</a> and <a href="files/Terra-Investor-Memo.docx">investor memo</a></li>
<li>Records: <a href="data/reviewers.csv">reviewers</a>, <a href="data/funnel.csv">funnel</a>, <a href="data/orders.csv">orders</a>, <a href="data/campaigns.csv">campaigns</a>, <a href="data/feedback.csv">feedback</a>, <a href="data/ai_usage.csv">AI usage</a>, <a href="data/live_vs_repo.csv">live versus repository</a></li></ul></div>
<div class="card"><h4>Inspect it</h4><ul>
<li><a href="evidence.html">Evidence index</a>: the quoted line behind each key claim, readable without repository access</li>
<li><a href="https://github.com/cherkaibohdan/terra-portfolio/tree/main/source">Source code and tests</a> (public): the apps, the pipeline, the test suites and the build scripts</li>
<li><a href="{REPO}">Full GitHub repository</a>. It stays private because its history holds cave survey data and private locations, so links into it need an invitation from Bohdan</li>
<li><a href="{REPO}/commits/{BR}">Version history</a>: 281 commits from September 18 to December 3, 2026. Readable without access: the <a href="records/commit-log.csv">full commit log</a>, with place names withheld</li>
<li><a href="{REPO}/pulls?q=is%3Apr">All 17 pull requests</a>: 6 merged, 11 open</li>
<li><a href="{REPO}/actions">Automated test runs</a> and the <a href="records/test-run-2026-12-10.txt">December 10 test run</a> and <a href="records/verification-2026-12-10.txt">verification notes</a></li>
<li><a href="https://github.com/cherkaibohdan/terra-portfolio">This site's source, records and build scripts</a> (public)</li></ul></div>
</div>
<div class="stats">
<div class="stat"><b>281</b><span class="t">commits in eleven weeks</span>{REC}</div>
<div class="stat"><b>38,000</b><span class="t">lines of Python across apps, pipeline, scripts and tests</span>{REC}</div>
<div class="stat"><b>297</b><span class="t">Python tests passing on the public app</span>{REC}</div>
<div class="stat"><b>76 of 79</b><span class="t">browser-code tests passing</span>{REC}</div>
</div>
<h3>The work we are proud of</h3>
<div class="cols">
<div class="card pic"><a href="{APP}"><img src="assets/terra-map.png" width="1400" height="875" alt="The Terra live map, zoomed out over North America." loading="lazy"></a><div class="in"><h4>Terra public map</h4><p>Accounts, private pins and files, 262,221 records, 4,781 sourced search areas, karst and terrain layers.</p><p class="src">{blob("apps/public_explore", "apps/public_explore/")}, {blob("class-map", "class-map/")}, <a href="{APP}">live</a></p></div></div>
<div class="card"><h4>Sinkhole lead model</h4><p>Ranks terrain dips from public elevation data, and learns from each caver's accept and reject decisions.</p><p class="src">{blob("src/cavemap/leads", "src/cavemap/leads/")}, {pr(1)}, {pr(2)}, {pr(4)}</p></div>
<div class="card"><h4>Terra field app</h4><p>Trips with flood watch and call-out time, survey entry with loop closure, route out, offline use, export to Gaia.</p><p class="src">{blob("apps/lead_review", "apps/lead_review/")}</p></div>
<div class="card"><h4>Scan-to-map pipeline</h4><p>Turns a cave LiDAR scan into a centerline, cross-sections and an editable survey drawing in Therion and Survex formats.</p><p class="src">{blob("src/cavemap", "src/cavemap/")}, {blob("docs/29-registered-maps-and-topology.md")}</p></div>
<div class="card"><h4>Raw LiDAR return scanner</h4><p>Finds laser returns that came back from below the ground surface.</p><p class="src">{blob("scripts/terra_raw_returns.py")}, {blob("docs/terra_raw_detector.md")}</p></div>
<div class="card"><h4>Source crawler and search circles</h4><p>Collects public documents, extracts distance clues, and drafts a search area with a stated radius for review.</p><p class="src">{blob("notes/ian/public-source-pilot", "notes/ian/public-source-pilot/")}, {pr(12)}, {pr(16)}</p></div>
<div class="card"><h4>Two AI agents that check each other</h4><p>Claude Code and Codex hand off work through a written mailbox. Decisions wait for a person.</p><p class="src">{blob("comms", "comms/")}</p></div>
<div class="card pic"><a href="{OLD}"><img src="assets/terra-site.png" width="1400" height="875" alt="The September 2026 project website for scan-to-survey software." loading="lazy"></a><div class="in"><h4>Where we started</h4><p>The September site: software that turns cave scans into survey maps, with a real scan beside a hand-drawn map.</p><p class="src"><a href="{OLD}">cave-mapping.cherkaibohdan.chatgpt.site</a></p></div></div>
</div>
<h3>Run it yourself</h3>
<div class="scroll"><table><thead><tr><th>To do this</th><th>Run this from the repository folder</th></tr></thead><tbody>
<tr><td>Start the public app</td><td><code>pip install -r apps/public_explore/requirements.txt</code> then <code>python apps/public_explore/server.py</code> and open http://127.0.0.1:8781/</td></tr>
<tr><td>Start the field app and lead finder</td><td><code>python apps/lead_review/server.py</code> and open http://127.0.0.1:8765/</td></tr>
<tr><td>Run the tests</td><td><code>python -m pytest apps/public_explore -q</code> and <code>node --test apps/public_explore/test_*.cjs</code></td></tr>
<tr><td>Rebuild this site, the memo and the model</td><td><code>python3 scripts/build_final_model.py</code>, <code>python3 scripts/build_final_memo.py</code>, <code>python3 scripts/build_portfolio.py</code></td></tr>
</tbody></table></div>
</div></section>
<footer><div class="wrap"><p>Terra, BUS 3221 Managing AI, Washington and Lee University, fall 2026. Built by Bohdan and Ian with Claude Code and Codex. Cave coordinates and reviewer names are withheld on purpose. Page built December 10, 2026 from the records in the repository.</p></div></footer>""")

    nav = [("memo", "Investor memo"), ("model", "Financial model"), ("traction", "Traction records"), ("system", "System map"),
           ("experiments", "Experiments and fixes"), ("code", "Code and live links")]
    navhtml = "".join(f'<a href="#{i}">{t}</a>' for i, t in nav)
    js = """<script>
const links=[...document.querySelectorAll('header.bar nav a')];
const io=new IntersectionObserver(es=>{es.forEach(x=>{if(x.isIntersecting){links.forEach(l=>l.classList.toggle('on',l.getAttribute('href')==='#'+x.target.id))}})},{rootMargin:'-25% 0px -65% 0px'});
document.querySelectorAll('section[id]').forEach(s=>io.observe(s));
</script>"""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Terra Portfolio</title>
<meta name="description" content="Terra company package: investor memo, financial model, traction records, system map, experiments, code and live links.">
<meta name="color-scheme" content="dark"><meta name="robots" content="noindex"><meta property="og:title" content="Terra Portfolio"><meta property="og:description" content="The full company package: memo, model, traction records, system map, experiments, code."><meta property="og:image" content="assets/terra-map.png"><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%276%27 fill=%27%230c171c%27/%3E%3Crect x=%2710%27 y=%2710%27 width=%2712%27 height=%2712%27 fill=%27none%27 stroke=%27%234cc3a4%27 stroke-width=%273%27 transform=%27rotate(45 16 16)%27/%3E%3C/svg%3E">
{FONTS}<style>{CSS}</style></head><body>
<header class="bar"><div class="in"><a class="brand" href="#top"><i></i>Terra</a><nav aria-label="Sections">{navhtml}</nav><a class="btn" href="{APP}">Open the live map</a></div></header>
<main>{"".join(S)}</main>{js}</body></html>"""


MEMO_CSS = r"""
@page{size:letter;margin:.85in .95in}
body{font:11pt/1.42 "Newsreader",Georgia,serif;color:#111;max-width:6.6in;margin:2rem auto;padding:0 1rem}
h1{font:800 17pt/1.1 "Archivo",Arial,sans-serif;font-stretch:112%;margin:0 0 .7rem}
p{margin:0 0 .62rem}
.back{font:10pt "Archivo",Arial,sans-serif}a{color:#1d6f63}
@media print{.back{display:none}body{margin:0;padding:0;max-width:none}}
"""


def memo():
    paras = memo_paragraphs()
    body = "".join(f"<p>{e(t)}</p>" for t in paras[1:])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(paras[0])}</title>{FONTS}<style>{MEMO_CSS}</style></head><body>
<p class="back"><a href="index.html">Back to the Terra package</a></p><h1>{e(paras[0])}</h1>{body}</body></html>"""


def narrative(docx):
    """Ian's written account as a readable page, text unchanged."""
    import zipfile
    xml = zipfile.ZipFile(P / "records" / docx).read("word/document.xml").decode()
    paras = []
    for para in re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S):
        t = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", para)).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
        if t.strip():
            paras.append(t)
    body = "".join(f"<p>{e(t)}</p>" for t in paras[1:])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>{e(paras[0])}</title>{FONTS}<style>{MEMO_CSS}</style></head><body>
<p class="back"><a href="index.html">Back to the Terra package</a> &nbsp; <a href="records/{docx}">Download the original (Word)</a></p><h1>{e(paras[0])}</h1><p class="back">Written by Ian. Text unchanged.</p>{body}</body></html>"""


if __name__ == "__main__":
    (P / "traction.html").write_text(narrative("Terra-Traction-Evidence.docx"), encoding="utf-8")
    (P / "experiments.html").write_text(narrative("Terra-Experiments-Failures-and-Fixes.docx"), encoding="utf-8")
    (P / "index.html").write_text(page(), encoding="utf-8")
    (P / "memo.html").write_text(memo(), encoding="utf-8")
    print("wrote", P / "index.html", "and memo.html")
