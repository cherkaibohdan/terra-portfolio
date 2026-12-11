const pptxgen = require("pptxgenjs");
const path = require("path");
const SITE = "/Users/bohdancherkai/Desktop/Cave Mapping/site/";
const OUT = "/Users/bohdancherkai/Desktop/Terra-Go-No-Go-Deck-2026-09-29.pptx";

const C = { ground: "0E1113", ground2: "141A1E", paper: "F4F2EC", paper2: "EAE7DE", ink: "15191C", ink2: "4B535A", ink3: "767E85",
  light: "EDEFEB", light2: "AEB6BB", light3: "7B848B", tape: "E8477F", tapeInk: "B0214F", rule: "252C32", rulePaper: "D3CFC3",
  ok: "2F7D4F", warn: "8A5F00" };
const F = { d: "Barlow Condensed SemiBold", b: "IBM Plex Sans", bm: "IBM Plex Sans Medium", bs: "IBM Plex Sans SemiBold", m: "IBM Plex Mono" };
const W = 13.333, H = 7.5, M = 0.7;

const p = new pptxgen();
p.layout = "LAYOUT_WIDE";
p.author = "Bohdan Cherkai"; p.title = "Terra Go/No-Go Deck";

let n = 0;
function slide(dark, opts = {}) {
  const s = p.addSlide(); n++;
  s.background = { color: dark ? C.ground : C.paper };
  if (opts.contours) s.addImage({ path: path.join(__dirname, "contours.png"), x: -0.5, y: -0.3, w: W + 1, h: H + 0.6 });
  s._dark = dark; s._n = n;
  return s;
}
function label(s, t, x, y, w, tape) {
  s.addText(t.toUpperCase(), { x, y, w, h: 0.3, fontFace: F.m, fontSize: 10, charSpacing: 3, color: tape ? (s._dark ? C.tape : C.tapeInk) : (s._dark ? C.light3 : C.ink3), margin: 0 });
}
function h2(s, t, x, y, w, size = 48, h = 1.5) {
  s.addText(t, { x, y, w, h, fontFace: F.d, fontSize: size, color: s._dark ? C.light : C.ink, lineSpacingMultiple: 0.95, margin: 0, valign: "top" });
}
function body(s, t, x, y, w, h, size = 14, color) {
  s.addText(t, { x, y, w, h, fontFace: F.b, fontSize: size, color: color || (s._dark ? C.light2 : C.ink2), lineSpacingMultiple: 1.25, margin: 0, valign: "top" });
}
function footer(s, note) {
  const t = `Terra · CES go/no-go · ${String(s._n).padStart(2, "0")}${note ? " · " + note : ""}`;
  s.addText(t, { x: M, y: H - 0.5, w: W - 2 * M, h: 0.25, fontFace: F.m, fontSize: 9, color: s._dark ? C.light3 : C.ink3, margin: 0 });
}
function rule(s, x, y, w, color) { s.addShape(p.ShapeType.line, { x, y, w, h: 0, line: { color: color || (s._dark ? C.rule : C.rulePaper), width: 0.75 } }); }
function point(s, x, y, w, title, text, hot, num) {
  rule(s, x, y, w, hot ? (s._dark ? C.tape : C.tapeInk) : undefined);
  let yy = y + 0.18;
  if (num) { label(s, num, x, yy, w); yy += 0.3; }
  s.addText(title, { x, y: yy, w, h: 0.5, fontFace: F.d, fontSize: 22, color: s._dark ? C.light : C.ink, margin: 0, valign: "top" });
  body(s, text, x, yy + 0.5, w, 1.3, 12.5);
}
function bigNum(s, t, x, y, w, size = 72, color) {
  s.addText(t, { x, y, w, h: size / 60, fontFace: F.d, fontSize: size, color: color || (s._dark ? C.tape : C.tapeInk), margin: 0, valign: "top" });
}
function chip(s, t, x, y, kind) {
  const col = kind === "now" ? (s._dark ? C.tape : C.tapeInk) : (s._dark ? C.light3 : C.ink3);
  s.addText(t.toUpperCase(), { x, y, w: 0.95, h: 0.24, fontFace: F.m, fontSize: 8, charSpacing: 2, color: col, align: "center", valign: "middle", margin: 0,
    line: { color: col, width: 0.75, dashType: kind === "research" ? "dash" : "solid" } });
}
function table(s, rows, x, y, w, colW, size = 12, opts = {}) {
  const dark = s._dark;
  const data = rows.map((r, i) => r.map((c, j) => {
    const isHead = i === 0; const v = typeof c === "object" ? c : { t: c };
    return { text: v.t, options: { fontFace: isHead ? F.m : (v.bold ? F.bs : F.b), fontSize: isHead ? 8.5 : size, charSpacing: isHead ? 2 : 0,
      color: v.color || (isHead ? (dark ? C.light3 : C.ink3) : (dark ? C.light : C.ink)), bold: !!v.bold, align: j === 0 ? "left" : (opts.leftAll ? "left" : "right"),
      valign: "middle", fill: v.fill ? { color: v.fill } : undefined,
      border: [{ type: "none" }, { type: "none" }, { type: "solid", color: dark ? C.rule : C.rulePaper, pt: 0.75 }, { type: "none" }] } };
  }));
  data[0].forEach(c => c.text = c.text.toUpperCase());
  s.addTable(data, { x, y, w, colW, rowH: opts.rowH || 0.42, margin: [0.04, 0.08, 0.04, 0.0] });
}
const neg = (t) => ({ t, color: C.tapeInk });

/* 1 cover */
{
  const s = slide(true, { contours: true });
  label(s, "CES checkpoint · Business model and go/no-go", M, 0.9, 8, true);
  s.addText([{ text: "The map of what's ", options: { color: C.light } }, { text: "underground.", options: { color: C.tape } }],
    { x: M, y: 1.5, w: 11.5, h: 3.4, fontFace: F.d, fontSize: 108, lineSpacingMultiple: 0.9, margin: 0, valign: "top" });
  body(s, "Terra is a platform for underground explorers, built on software that turns 3D scans into real survey maps. Can it make money?", M, 5.35, 8.2, 1, 20, C.light2);
  s.addText("Bohdan Cherkai & Ian Ehrlich · September 29, 2026", { x: M, y: H - 0.85, w: 9, h: 0.3, fontFace: F.m, fontSize: 11, color: C.light3, margin: 0 });
  s.addNotes("Terra: a platform for cavers, mine explorers and underground urban explorers. The core technology turns a phone or LiDAR scan into a real map. Today: the vision, how the business makes money first, and our go/no-go.");
}
/* 2 sheet 01 */
{
  const s = slide(false);
  s.addShape(p.ShapeType.rect, { x: 0.3, y: 0.3, w: W - 0.6, h: H - 0.6, line: { color: C.rulePaper, width: 0.75 }, fill: { type: "none" } });
  s.addText("Sheet 01 · One passage, two renderings", { x: M, y: 0.6, w: 7, h: 0.4, fontFace: F.d, fontSize: 22, color: C.ink, margin: 0 });
  s.addText("REAL PHONE SCAN     HAND-DRAFTED PLAN     IDENTITY WITHHELD", { x: 6.5, y: 0.68, w: W - M - 6.5, h: 0.3, fontFace: F.m, fontSize: 9, charSpacing: 2, color: C.ink3, align: "right", margin: 0 });
  rule(s, M, 1.12, W - 2 * M);
  const iw = (W - 2 * M - 0.4) / 2, ih = iw * 768 / 1440, iy = 1.4;
  s.addShape(p.ShapeType.rect, { x: M, y: iy, w: iw, h: ih, fill: { color: "F6F5F0" }, line: { color: C.rulePaper, width: 0.75 } });
  s.addImage({ path: SITE + "scan-3d.png", x: M, y: iy, w: iw, h: ih });
  s.addShape(p.ShapeType.rect, { x: M + iw + 0.4, y: iy, w: iw, h: ih, fill: { color: "FFFFFF" }, line: { color: C.rulePaper, width: 0.75 } });
  s.addImage({ path: SITE + "survey-reference.png", x: M + iw + 0.4, y: iy, w: iw, h: ih });
  const cy = iy + ih + 0.18;
  s.addText("3D scan", { x: M, y: cy, w: iw, h: 0.35, fontFace: F.d, fontSize: 18, color: C.ink, margin: 0 });
  s.addText("Real geometry and recorded colour, captured on a phone in minutes.", { x: M, y: cy + 0.35, w: iw, h: 0.3, fontFace: F.m, fontSize: 10, color: C.ink3, margin: 0 });
  s.addText("2D survey map", { x: M + iw + 0.4, y: cy, w: iw, h: 0.35, fontFace: F.d, fontSize: 18, color: C.ink, margin: 0 });
  s.addText("Interpreted and drawn by a person, from this scan. Days of skilled work.", { x: M + iw + 0.4, y: cy + 0.35, w: iw, h: 0.3, fontFace: F.m, fontSize: 10, color: C.ink3, margin: 0 });
  rule(s, M, cy + 0.85, W - 2 * M);
  s.addText([{ text: "The gap between these two is days of skilled drafting. ", options: { fontFace: F.bs, color: C.ink } }, { text: "Terra's first technology drafts the second from the first: editable walls, profiles and cross-sections a surveyor checks and finishes.", options: { color: C.ink2 } }],
    { x: M, y: cy + 1.0, w: 7.4, h: 0.8, fontFace: F.b, fontSize: 13, lineSpacingMultiple: 1.25, margin: 0, valign: "top" });
  s.addText("Same passage. The map was drafted by the survey team from this scan, so it shows the finished deliverable, not an independent accuracy test. Cave identity and location withheld.", { x: 8.5, y: cy + 1.0, w: W - M - 8.5, h: 0.8, fontFace: F.m, fontSize: 9, color: C.ink3, lineSpacingMultiple: 1.3, margin: 0, valign: "top" });
  s.addNotes("Demo moment. Left: a real phone scan of a passage. Right: the map the survey team drew from it by hand. The gap between them is days of skilled drafting. That gap is what our software closes. Say clearly: the map came from this scan, so it is not an independent accuracy test.");
}
/* 3 vision */
{
  const s = slide(true, { contours: true });
  label(s, "The vision", M, 0.7, 6);
  h2(s, "Going underground is a gated world.\nWe want to open it, safely.", M, 1.05, 11.5, 50, 1.9);
  body(s, "Caving, mine exploration and underground urbex run on private knowledge: club membership, word of mouth, maps in a drawer. Newcomers can't get in, and what's known gets lost. Terra builds outward from the map, one layer at a time.", M, 3.0, 8.6, 0.9, 14);
  const stations = [["Station 01", "Map", "Prototype", "now", "Turn a scan into an editable survey map: outlines, profiles, cross-sections, suggested symbols for review."],
    ["Station 02", "Record", "Planned", "plan", "Checkpoints, field notes and route history attached to your own maps."],
    ["Station 03", "Share", "Planned", "plan", "Cave and underground-urbex knowledge with contributor-controlled access and location precision."],
    ["Station 04", "Discover", "Research", "research", "Surface LiDAR, possible sinkholes and geology as evidence for where to look next."],
    ["Station 05", "Plan", "Research", "research", "Mapped features and geology inform exploration hypotheses, for expert review, with permission."]];
  const ly = 4.35, cw = (W - 2 * M - 4 * 0.3) / 5;
  s.addShape(p.ShapeType.line, { x: M, y: ly, w: W - 2 * M, h: 0, line: { color: "3A434A", width: 1.5, dashType: "dash" } });
  stations.forEach((st, i) => {
    const x = M + i * (cw + 0.3);
    s.addShape(p.ShapeType.ellipse, { x: x - 0.02, y: ly - 0.09, w: 0.18, h: 0.18, fill: { color: i === 0 ? C.tape : C.ground }, line: { color: i === 0 ? C.tape : C.light3, width: 1.5 } });
    s.addText(st[0].toUpperCase(), { x, y: ly + 0.25, w: 1.1, h: 0.24, fontFace: F.m, fontSize: 8.5, charSpacing: 2, color: C.light3, margin: 0, valign: "middle" });
    chip(s, st[2], x + 1.05, ly + 0.25, st[3]);
    s.addText(st[1], { x, y: ly + 0.58, w: cw, h: 0.5, fontFace: F.d, fontSize: 28, color: C.light, margin: 0 });
    body(s, st[4], x, ly + 1.1, cw, 1.2, 11.5);
  });
  footer(s, "Only Station 01 exists today. Stations 02–05 are a proposed direction with no release dates.");
  s.addNotes("Like iNaturalist for cavers, mine explorers and underground urban explorers. Mapping is the core technology and the only layer that works today; each later layer is built and tested in order.");
}
/* 4 access */
{
  const s = slide(false);
  label(s, "Why it can work: earned access", M, 0.7, 8, true);
  h2(s, "Gatekeeping protects fragile places.\nKeep the protection. Drop the gate.", M, 1.05, 11.8, 50, 1.9);
  body(s, "Cavers keep locations quiet for good reasons: vandalism, landowner closures, rescues, bat disease. Any shared layer we build has to do that job better than a locked drawer does. These are design principles, not shipped features.", M, 3.0, 8.6, 0.9, 14);
  const cw = (W - 2 * M - 3 * 0.35) / 4, y = 4.35;
  [["01", "Private by default", "Your maps, notes and routes are yours. Nothing is shared unless you choose to share it.", false],
   ["02", "Precision you control", "Owners and contributors decide who sees a record, and how precisely its location appears, if at all.", false],
   ["03", "Trust that builds", "Access should grow with verified trips and vouching by mentors or clubs, the way clubs already vet newcomers.", false],
   ["04", "Permission travels with the record", "Land status, closures and conservation notes stay attached. Legal access only; no safe-route or dig guarantees.", true]]
   .forEach((pt, i) => point(s, M + i * (cw + 0.35), y, cw, pt[1], pt[2], pt[3], pt[0]));
  footer(s, "Existing tools: caves.app logs trips; GrottoCenter is a cave database with disclosure controls. Neither drafts maps from scans.");
  s.addNotes("US federal law keeps federal cave locations confidential. A platform that publishes locations gets fought. Earned access does the job clubs already do, at scale, so clubs can support it.");
}
/* 5 core works */
{
  const s = slide(false);
  label(s, "The core works", M, 0.7, 6, true);
  h2(s, "A scan takes minutes.\nThe map still takes days.", M, 1.05, 5.2, 46, 1.9);
  const iw = 6.6, ih = iw * 952 / 1506, ix = W - M - iw, iy = 0.75;
  s.addShape(p.ShapeType.rect, { x: ix - 0.15, y: iy - 0.15, w: iw + 0.3, h: ih + 0.75, fill: { color: "FFFFFF" }, line: { color: C.rulePaper, width: 0.75 } });
  s.addImage({ path: SITE + "draft-vs-hand.png", x: ix, y: iy, w: iw, h: ih });
  s.addText([{ text: "Top: ", options: { fontFace: F.bs, color: C.ink } }, { text: "the survey team's hand-drawn map.  ", options: {} }, { text: "Bottom: ", options: { fontFace: F.bs, color: C.ink } }, { text: "our automatic draft of the same passage, same scale and orientation, unedited.", options: {} }],
    { x: ix, y: iy + ih + 0.1, w: iw, h: 0.5, fontFace: F.b, fontSize: 10.5, color: C.ink2, margin: 0, valign: "top" });
  s.addText("PLATE 01 · PLAN VIEW", { x: ix, y: iy + ih + 0.45, w: iw, h: 0.2, fontFace: F.m, fontSize: 8, charSpacing: 2, color: C.ink3, margin: 0 });
  const fy = 3.2, fw = 5.2;
  [["8 scans", "of five real caves, processed into editable drafts with profiles and cross-sections"],
   ["52–76", "out of 100: how much our plan walls overlap the hand-drawn maps, after fitting position and rotation"],
   ["Review", "every suggested symbol is a candidate a surveyor keeps or deletes; feature recognition is unvalidated"]]
   .forEach((f, i) => { rule(s, M, fy + i * 1.15, fw); bigNum(s, f[0], M, fy + i * 1.15 + 0.12, fw, 34, C.ink); body(s, f[1], M, fy + i * 1.15 + 0.6, fw, 0.5, 11); });
  footer(s, "Overlap with a drawing is fitted agreement, not survey accuracy");
  s.addNotes("Short demo here if time: open the five-cave report and show scan, hand map and draft side by side. The overlap score is fitted agreement with a drawing, not survey accuracy. Everything else on the platform attaches to these maps.");
}
/* 6 business model */
{
  const s = slide(true);
  label(s, "Business model", M, 0.7, 6);
  h2(s, "Maps pay first.\nThe platform grows on top.", M, 1.05, 11, 50, 1.9);
  const cw = (W - 2 * M - 3 * 0.3) / 4, y = 3.2, h = 2.9;
  [["Now", "Per-job maps", "Organizations with scans pay us to draft maps. The only part with numbers behind it.", true],
   ["Free", "Explorers", "Map a few of your own scans. Private log of trips.", false],
   ["Subscription", "Explorer Pro", "Unlimited maps, offline use, sinkhole leads. Hypothesis.", false],
   ["Groups + data", "Clubs, engineers", "Club tools; sinkhole data for karst engineers. Hypothesis.", false]]
   .forEach((c, i) => {
     const x = M + i * (cw + 0.3);
     s.addShape(p.ShapeType.rect, { x, y, w: cw, h, fill: { color: C.ground2 }, line: { color: c[3] ? C.tape : C.rule, width: c[3] ? 1.25 : 0.75 } });
     label(s, c[0], x + 0.3, y + 0.3, cw - 0.6, c[3]);
     s.addText(c[1], { x: x + 0.3, y: y + 0.65, w: cw - 0.6, h: 0.5, fontFace: F.d, fontSize: 26, color: C.light, margin: 0 });
     body(s, c[2], x + 0.3, y + 1.2, cw - 0.6, 1.5, 12.5);
   });
  body(s, "The next three slides model the \"Now\" column. Platform prices and demand are untested, so we don't project them yet.", M, 6.35, 11, 0.4, 12.5, C.light3);
  footer(s);
  s.addNotes("Only the per-job mapping service has numbers behind it, so that is what the financial model covers. Subscription and club revenue need user counts and conversion from interviews before we forecast them.");
}
/* 7 unit economics */
{
  const s = slide(false);
  label(s, "Unit economics · per-job mapping service", M, 0.7, 8, true);
  h2(s, "At $900, every job loses money today.", M, 1.05, 11.5, 50, 1.1);
  table(s, [["One job, estimate", "$"], ["Price (pilot hypothesis)", "900"], ["Payment fee, 3%", neg("−27")], ["Founder time, 18 h × $50", neg("−900")], ["Compute and tools", neg("−90")],
    [{ t: "Profit per job", bold: true, fill: C.paper2 }, { t: "−117", bold: true, color: C.tapeInk, fill: C.paper2 }]], M, 2.55, 6.2, [4.6, 1.6], 13, { rowH: 0.5 });
  bigNum(s, "−$117", 7.6, 2.4, 5.2, 110);
  body(s, "per job, a 13% loss, once our time is valued at $50 an hour. 18 hours = 12 review + 6 selling. Review hours are an estimate; we have not timed them yet.", 7.6, 4.45, 5.0, 1.4, 13.5);
  footer(s, "All figures are assumptions unless stated");
  s.addNotes("Founders are unpaid, but our time is not free. Valued at 50 dollars an hour, a 900 dollar job loses 117. The software runs in minutes; the cost is human review and selling.");
}
/* 8 pricing */
{
  const s = slide(false);
  label(s, "Pricing", M, 0.7, 6, true);
  h2(s, "Charge more, or cut review time.", M, 1.05, 11.5, 50, 1.1);
  const g = (t, ok) => ({ t, color: ok === 2 ? C.ok : ok === 1 ? C.warn : C.tapeInk, bold: ok === 2 });
  table(s, [["Margin per job", "12 h today", "8 h", "5 h goal"], ["$900", g("−13%", 0), g("9%", 1), g("26%", 1)], ["$1,500", g("31%", 1), g("44%", 2), g("54%", 2)], ["$2,000", g("48%", 2), g("58%", 2), g("65%", 2)]],
    M, 2.55, 6.8, [2.3, 1.5, 1.5, 1.5], 14, { rowH: 0.55 });
  body(s, "Columns = review hours per job; 6 selling hours and fees included in every cell. Green meets the 40% target.", M, 4.85, 6.6, 0.6, 11, C.ink3);
  bigNum(s, "$1,740", 8.1, 2.4, 4.8, 96, C.ink);
  body(s, "per job for our 40% margin target at today's hours. At $900 we would need about 2–3 review hours per job.", 8.1, 4.2, 4.6, 1.2, 13.5);
  footer(s);
  s.addNotes("The key insight from the model: price is set by human review time, not software cost. Near 1,500 to 2,000 dollars per job the business works even before automation.");
}
/* 9 break-even */
{
  const s = slide(false);
  label(s, "Break-even and 3-year plan", M, 0.7, 8, true);
  h2(s, "Cheap to run. Hard to pay ourselves.", M, 1.05, 11.5, 50, 1.1);
  const cw = (W - 2 * M - 2 * 0.4) / 3;
  [["9 jobs", "a year cover $6,300 of cash costs while founders are unpaid."], ["85 jobs", "a year to also pay two founders $30k each."], ["~10 h", "a week each to deliver 85 jobs at 5 review hours per job."]]
    .forEach((f, i) => { const x = M + i * (cw + 0.4); rule(s, x, 2.45, cw, C.ink); bigNum(s, f[0], x, 2.58, cw, 54); body(s, f[1], x, 3.5, cw, 0.6, 12); });
  table(s, [["Base case (assumed volumes)", "Year 1", "Year 2", "Year 3"], ["Revenue", "$18k", "$66k", "$135k"], ["Cash profit (Year 3 pays $60k salaries)", "$9k", "$51k", "$51k"], ["Profit with founder time valued", neg("−$1k"), "$28k", "$80k"]],
    M, 4.45, W - 2 * M, [6.4, 1.85, 1.85, 1.83], 13, { rowH: 0.48 });
  footer(s, "Base: 8 / 20 / 30 jobs, 2 / 6 / 12 projects, 0 / 2 / 5 licenses, 40 / 150 / 350 caver subs");
  s.addNotes("Fixed costs are tiny, about 6,300 a year, so cash break-even is 9 whole jobs (8 still lose 36 dollars). The hard part is paying ourselves: 85 jobs a year. Low and High scenarios are in the spreadsheet.");
}
/* subscription */
{
  const s = slide(false);
  label(s, "The platform question", M, 0.7, 6, true);
  h2(s, "Will cavers pay a subscription?\nSome will. Not enough, alone.", M, 1.05, 11.8, 46, 1.9);
  label(s, "Benchmarks", M, 3.15, 4);
  table(s, [["", ""], ["Outdoor map apps (Gaia, onX, AllTrails)", "~$36–100/yr"], ["iNaturalist", "Free, nonprofit"], ["Caving software today (Compass, Ariane)", "$0–50"], ["caves.app trip logs", "Free"]], M, 3.4, 4.6, [3.0, 1.6], 11, { rowH: 0.4 });
  body(s, "People pay for the app they open on every trip: offline maps, recorded tracks, layers they can't get elsewhere.", M, 5.5, 4.6, 0.8, 10.5, C.ink3);
  label(s, "The math", 5.75, 3.15, 3);
  bigNum(s, "2,000", 5.75, 3.4, 3.2, 64, C.ink);
  body(s, "subscribers at $40/yr = $80k/yr. About a quarter of the NSS's ~8,000 members. Gaia and onX convert single-digit shares of far larger markets.", 5.75, 4.55, 3.0, 1.6, 11.5);
  label(s, "What would earn it", 9.3, 3.15, 3.4);
  ["Your scans, turned into real maps", "Offline maps and trip records underground", "Layers no one else has: surface LiDAR, karst, land access", "Club plans, paid by the grotto"].forEach((t, i) => {
    rule(s, 9.3, 3.45 + i * 0.72, 3.33, i === 3 ? C.tapeInk : undefined);
    s.addText(t, { x: 9.3, y: 3.55 + i * 0.72, w: 3.33, h: 0.55, fontFace: F.d, fontSize: 17, color: C.ink, margin: 0, valign: "top" });
  });
  footer(s, "Subscription is a modest line and our distribution; per-job maps and data for engineers carry the company. App benchmarks approximate; caving prices verified.");
  s.addNotes("Yes, some cavers will pay, like they pay for Gaia or onX, but the pool is small and caving software has always been cheap. Treat the subscription as distribution plus a modest revenue line; the mapping service and data sales carry the company. We test willingness to pay with the waitlist price test and the club conversations.");
}
/* 10 market */
{
  const s = slide(true);
  label(s, "Market", M, 0.7, 6);
  h2(s, "Cave mapping alone is small.\nExplorers are the bigger bet.", M, 1.05, 11.5, 50, 1.9);
  bigNum(s, "$1.1M", M, 3.1, 5.6, 110, C.light);
  body(s, "a year for US cave mapping even if every agency, show cave, club and surveying caver bought. About $6–8M worldwide.", M, 5.0, 5.4, 1.2, 13.5);
  point(s, 7.3, 3.2, 5.3, "Explorers: size unknown", "~8,000 NSS members plus unaffiliated cavers, mine explorers and urbex. Measuring this is test #1.", true);
  point(s, 7.3, 5.05, 5.3, "Budgets next door", "Brazil mining licensing, karst engineering, old mines: larger, not yet measured.", false);
  footer(s, "Buyer counts from NSS, NPS, USFS, NCA and research sources; prices assumed");
  s.addNotes("Bottom-up sizing for cave mapping: 10 US segments. The explorer platform's audience is much larger but unmeasured, so it is a bet to test, not a number to claim.");
}
/* 11 evidence */
{
  const s = slide(false);
  label(s, "Customer evidence", M, 0.7, 6, true);
  h2(s, "What we know, and what we don't.", M, 1.05, 11.5, 50, 1.1);
  const st = (t, k) => ({ t, bold: true, color: k === "no" ? C.tapeInk : C.warn });
  table(s, [["Question", "Status", "Evidence as of Sept 28"],
    ["Is the problem real?", st("Partial", "p"), "Ian's team hand-drafts maps from scans; published cavers say drafting takes as long as surveying."],
    ["Does the product work?", st("Partial", "p"), "Walls overlap hand maps 52–76/100. Suggested symbols no better than chance."],
    ["Is it accurate?", st("Not yet", "no"), "No independent check measurements yet."],
    ["Will someone pay?", st("Not yet", "no"), "0 outside buyer interviews, 0 offers, $0 revenue."],
    ["Do the economics work?", st("Only if", "p"), "Priced near $1,500–2,000, or review cut to 2–3 hours."],
    ["Is the market big enough?", st("Risk", "no"), "Caves alone ~$1.1M/yr in the US; larger markets unmeasured."]],
    M, 2.5, W - 2 * M, [3.2, 1.5, 7.23], 12.5, { rowH: 0.5, leftAll: true });
  footer(s);
  s.addNotes("Be direct: the gap is paying-customer evidence. We have a working prototype and a founder who is the user, but no outside buyer has seen a price.");
}
/* 12 decision */
{
  const s = slide(true); s.background = { color: C.tapeInk };
  s.addText("OUR GO / NO-GO", { x: M, y: 0.8, w: 8, h: 0.3, fontFace: F.m, fontSize: 10, charSpacing: 3, color: "FBF3F6", margin: 0 });
  s.addText("Change direction.\nKeep going.", { x: M, y: 1.25, w: 12, h: 3.0, fontFace: F.d, fontSize: 108, color: "FBF3F6", lineSpacingMultiple: 0.88, margin: 0, valign: "top" });
  const cw = (W - 2 * M - 2 * 0.45) / 3, y = 4.7;
  [["From", "A cave-mapping tool with a small market."], ["To", "A platform for underground explorers. Per-job maps, priced near $1,500–2,000, fund the start."], ["Stop rules", "No shared pain in 30 explorer interviews, or no paid yes on 3 map offers by Nov 15: we rethink."]]
    .forEach((c, i) => { const x = M + i * (cw + 0.45);
      s.addShape(p.ShapeType.line, { x, y, w: cw, h: 0, line: { color: "FBF3F6", width: 1.25 } });
      s.addText(c[0], { x, y: y + 0.15, w: cw, h: 0.5, fontFace: F.d, fontSize: 26, color: "FBF3F6", margin: 0 });
      s.addText(c[1], { x, y: y + 0.65, w: cw, h: 1.4, fontFace: F.b, fontSize: 13, color: "FBF3F6", lineSpacingMultiple: 1.25, margin: 0, valign: "top" }); });
  s.addNotes("Not a full go, not a stop. We change what we are building and who it is for, keep the mapping core, and set dates that force the answers.");
}
/* 13 next */
{
  const s = slide(true);
  label(s, "Next four weeks", M, 0.7, 6);
  h2(s, "Replace assumptions with evidence.", M, 1.05, 11.5, 50, 1.1);
  table(s, [["Test", "What it settles", "By"],
    ["30 explorer interviews: caves, mines, urbex", "Real pain, audience size", "Oct 15"],
    ["Earned access shown to 3 caving clubs", "Will the community support it?", "Oct 15"],
    ["3 outside explorers map and log their own trip", "The product works for others", "Oct 15"],
    ["3 written map offers at $1,500–2,000", "Near-term revenue", "Nov 15"],
    ["Waitlist and price test on our site", "Willingness to pay", "Oct 22"],
    ["Sinkhole leads for one Texas county", "Does Discover find real features?", "Oct 22"]],
    M, 2.5, W - 2 * M, [6.0, 4.4, 1.53], 13, { rowH: 0.5, leftAll: true });
  footer(s, "Dates are our proposed targets");
  s.addNotes("Each test replaces one assumption. The interviews and the club test decide the platform; the map offers decide near-term revenue; the review-hours measurement inside the offers decides the price.");
}

p.writeFile({ fileName: OUT }).then(f => console.log("wrote", f, n, "slides"));
