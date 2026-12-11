/** First-year service economics. Uses the Codex bundled artifact-tool runtime. */
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const outputDir = path.join(root, 'outputs/01a0ea6b-b26a-7ec1-94e0-706edc8f0a50');
await fs.mkdir(outputDir, { recursive: true });
const bundledModules = '/Users/bohdancherkai/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules';
try { await fs.symlink(bundledModules, path.join(outputDir, 'node_modules')); }
catch (error) { if (error.code !== 'EEXIST') throw error; }
const require = createRequire(path.join(outputDir, 'package.json'));
const { Workbook, SpreadsheetFile } = require('@oai/artifact-tool');
const wb = Workbook.create();
const model = wb.worksheets.add('Model');
const inputs = wb.worksheets.add('Inputs');
const USD = '$#,##0;($#,##0);"-"';
const USD2 = '$#,##0.00;($#,##0.00);"-"';
const NUM = '#,##0;(#,##0);"-"';
const DEC = '#,##0.00;(#,##0.00);"-"';
const PCT = '0.0%;(0.0%);"-"';
const navy = '#203A52', pale = '#E9EEF3', blue = '#0000FF', green = '#008000';
const set = (s, address, value) => { s.getRange(address).values = [[value]]; };
const formula = (s, address, f) => { s.getRange(address).formulas = [[f]]; };
const read = (s, address) => s.getRange(address).values[0][0];
function band(s, row, title, end = 'C') {
  set(s, `B${row}`, title);
  s.getRange(`B${row}:${end}${row}`).format = { fill: navy, font: { color: '#FFFFFF', bold: true }, rowHeight: 25 };
}
function line(row, label, f, note = '', fmt = NUM) {
  set(model, `B${row}`, label);
  formula(model, `C${row}`, f);
  model.getRange(`C${row}`).setNumberFormat(fmt);
  model.getRange(`C${row}`).format.font.color = f.includes("'Inputs'!") ? green : '#000000';
  if (note) set(model, `E${row}`, note);
}
// Only local numeric prerequisites are guarded; unavailable inputs never become zero.
const validInput = row => {
  const r = `'Inputs'!C${row}`;
  const tests = [`ISNUMBER(${r})`, `${r}>=0`];
  if ([9,15,18].includes(row)) tests.push(`${r}<=1`);
  if ([10,17,20].includes(row)) tests.push(`${r}>=1`, `${r}=INT(${r})`);
  return `AND(${tests.join(',')})`;
};
const calc = (refs, f) => {
  const guards = refs.filter(r=>r.startsWith("'Inputs'!C")).map(r=>validInput(Number(r.split('!C')[1])));
  return `=IF(AND(COUNT(${refs.join(',')})=${refs.length}${guards.length?','+guards.join(','):''}),${f},"n.a.")`;
};
const input = (row) => `=IF(${validInput(row)},'Inputs'!C${row},"n.a.")`;

for (const s of [model, inputs]) {
  s.showGridLines = false;
  s.getRange('A1:F75').format.font = { name: 'Arial', size: 10, color: '#1F2933' };
  s.getRange('A1:F75').format.rowHeight = 22;
  s.getRange('A1:A75').format.columnWidthPx = 24;
  s.getRange('B1:B75').format.columnWidthPx = 380;
  s.getRange('C1:C75').format.columnWidthPx = 145;
  s.getRange('D1:D75').format.columnWidthPx = 25;
  s.getRange('E1:E75').format.columnWidthPx = 640;
  s.getRange('C1:C75').format.horizontalAlignment = 'right';
  s.getRange('B1:F75').format.verticalAlignment = 'center';
  s.getRange('B2:E2').format.font = { name: 'Arial', size: 15, bold: true, color: navy };
  s.getRange('B3:E3').format.font.italic = true;
  s.getRange('B4:E4').format.borders = { bottom: { style: 'thin', color: '#B5C2CE' } };
}
model.tabColor = navy;
inputs.tabColor = '#64839C';
model.freezePanes.freezeRows(5);
inputs.freezePanes.freezeRows(5);
set(model, 'B2', 'Terra: first-year service economics');
set(model, 'B3', '2026-09-29 checkpoint. First 12 months of operations; assumptions, not a sales forecast.');
set(model, 'E3', 'USD. Evidence reviewed through 2026-09-28.');
set(inputs, 'B2', 'Inputs and evidence');
set(inputs, 'B3', 'Blue values are editable. Amber inputs drive the result. Unknown evidence is not zero.');
set(inputs, 'E3', 'Sources checked 2026-09-28; checkpoint 2026-09-29.');
inputs.getRange('D1:D75').format.columnWidthPx = 130;
inputs.getRange('E1:E75').format.columnWidthPx = 24;
inputs.getRange('F1:F75').format.columnWidthPx = 710;
inputs.getRange('B5:D5').values = [['Assumption', 'Value', 'Basis']];
inputs.getRange('B5:D5').format = { fill: navy, font: { color: '#FFFFFF', bold: true }, horizontalAlignment: 'center' };
set(inputs, 'F5', 'Source / definition');

const rows = [
  [4, 'Minimum acquisition hours per pursued lead', 1.2, 'Assumption', 'Acquisition hours = MAX(customers × hours/customer, pursued leads × hours/lead); failed outreach counted once.', DEC],
  [7, 'Price per bounded drafting job', 900, 'Assumption', 'Experimental quote; one supplied scan, up to 100 m of single passage. No buyer approval.', USD],
  [8, 'Qualified leads pursued per year', 40, 'Assumption', 'Attempted annual outreach to suitable budget owners; volume is unvalidated.', NUM],
  [9, 'Lead-to-customer conversion', .20, 'Assumption', 'Annual conversion hypothesis. Replace with actual offers and decisions.', PCT],
  [10, 'Jobs per new customer in first year', 1, 'Assumption', 'Whole jobs per customer; no opening customer base or subscription revenue assumed.', NUM],
  [11, 'Delivery hours per job', 12, 'Assumption', 'Includes preflight, correction, quality review, handoff, support and administration.', DEC],
  [12, 'Sales hours per new customer', 6, 'Assumption', 'Includes unsuccessful sales effort allocated across wins; all modeled customers are new.', DEC],
  [13, 'Founder labor value per hour', 50, 'Assumption', 'Opportunity-cost rate; founders unpaid in the cash result.', USD],
  [14, 'Direct cash cost per job', 90, 'Assumption', 'Incremental compute, storage and tools; excludes payment fees and fixed subscriptions.', USD],
  [15, 'Card processing percentage', .029, 'Research', 'Stripe US standard domestic online cards. https://stripe.com/pricing (2026-09-28).', PCT],
  [16, 'Card processing fixed fee per charge', .30, 'Research', 'Stripe US standard domestic online cards. https://stripe.com/pricing (2026-09-28).', USD2],
  [17, 'Charges per job', 2, 'Assumption', 'Deposit and balance; both collected in the modeled year. No refunds or cross-border fees.', NUM],
  [18, 'Target economic contribution margin', .40, 'Assumption', 'Contribution after delivery and acquisition labor; before fixed development and overhead.', PCT],
  [20, 'Founders', 2, 'Recorded fact', 'Two project founders. https://github.com/cherkaibohdan/cave-mapping/blob/main/docs/00-founding-brief.md', NUM],
  [21, 'Available hours per founder per week', 10, 'Assumption', 'Combined capacity is founders × weekly hours × working weeks.', DEC],
  [22, 'Working weeks in first year', 48, 'Assumption', 'Shared denominator for capacity and fixed development/admin labor.', NUM],
  [23, 'Fixed development/admin hours per week', 10, 'Assumption', 'Combined across founders; excludes job delivery and allocated sales hours above.', DEC],
  [25, 'Annual software, cloud and AI tools', 1800, 'Assumption', 'Fixed subscriptions. Incremental per-job usage belongs in direct cash cost.', USD],
  [26, 'Annual website, domain and email', 300, 'Assumption', 'Planning allowance; replace with contracted spend.', USD],
  [27, 'Annual legal and accounting', 1500, 'Assumption', 'First-year planning allowance; not a quote.', USD],
  [28, 'Annual insurance', 1200, 'Assumption', 'Planning allowance; coverage and pricing have not been quoted.', USD],
  [29, 'Annual field visits and travel', 1500, 'Assumption', 'Planning allowance; capture services and equipment are outside job scope.', USD],
  [35, 'Recorded outside buyer interviews', 0, 'Evidence gap', 'No completed outside-buyer interview located in reviewed project records.', NUM],
  [36, 'Recorded paid pilot organizations', 0, 'Evidence gap', 'No paid pilot organization located in reviewed project records.', NUM],
  [37, 'Measured end-to-end job hours', 'Unknown', 'Not measured', 'Machine runtime is not human fulfillment time.', DEC],
  [38, 'Recorded accepted paid pilot organizations', 0, 'Evidence gap', 'Acceptance must be documented by the paying organization.', NUM],
  [39, 'Lowest measured accepted-pilot margin', 'Unknown', 'Not measured', 'Needs actual price, cash costs and all allocated human time.', PCT],
  [40, 'Recorded paid repeat / funded follow-on', 0, 'Evidence gap', 'No repeat purchase or funded follow-on located in reviewed records.', NUM],
  [41, 'Independent measurement validation', 'Not supplied', 'Evidence gap', 'No matched independent survey measurements; field accuracy remains unvalidated.', '@'],
];
for (const [r, label, value, type, note, fmt] of rows) {
  inputs.getRange(`B${r}:D${r}`).values = [[label, value, type]];
  set(inputs, `F${r}`, note);
  inputs.getRange(`C${r}`).setNumberFormat(fmt);
  inputs.getRange(`C${r}`).format.font.color = blue;
  if (r < 30) inputs.getRange(`C${r}`).format.fill = '#FFF2CC';
}
band(inputs, 6, 'Job and customer assumptions', 'D');
band(inputs, 19, 'Founder capacity', 'D');
band(inputs, 24, 'Annual cash overhead', 'D');
band(inputs, 33, 'Customer evidence as of 2026-09-28', 'D');
set(inputs, 'F31', 'Inherited cost allowances: https://github.com/cherkaibohdan/cave-mapping/blob/main/scripts/build_financial_model.py');
set(inputs, 'F32', 'Offer and gates: https://github.com/cherkaibohdan/cave-mapping/blob/main/docs/10-commercial-validation.md');
set(inputs, 'F43', 'Evidence register: https://github.com/cherkaibohdan/cave-mapping/tree/main/notes');
set(inputs, 'F44', 'Recorded zeros mean none located, not a claim that every private conversation was captured.');
set(inputs, 'B46', 'Model scope');
set(inputs, 'B47', 'Unpaid founders; no payroll, debt, taxes, capital purchases, refunds or receivables timing.');
set(inputs, 'B48', 'Annual cash operating result assumes all charges and expenses settle in the year; it is not a monthly cash-flow plan.');
set(inputs, 'B49', 'No subscription demand or market-size revenue is assumed. Prices and human hours remain unvalidated.');
for (const r of [4,7,8,11,12,13,14,16,21,22,23,25,26,27,28,29]) inputs.getRange(`C${r}`).dataValidation = { rule: { type: 'decimal', operator: 'greaterThanOrEqual', formula1: 0 } };
for (const r of [9,15,18]) inputs.getRange(`C${r}`).dataValidation = { rule: { type: 'decimal', operator: 'between', formula1: 0, formula2: 1 } };
for (const r of [10,17,20]) inputs.getRange(`C${r}`).dataValidation = { rule: { type: 'whole', operator: 'greaterThanOrEqual', formula1: 1 } };

band(model, 5, 'First-year results');
line(6, 'Completed jobs', '=C27', '', NUM);
line(7, 'Revenue', '=C31', 'Planned jobs × price; all sales are assumptions.', USD);
line(8, 'Cash operating result, founders unpaid', '=C36', 'Revenue less direct costs, card fees and cash overhead.', USD);
line(9, 'Economic result, all founder labor valued', '=C40', 'Also charges fixed development/admin, delivery and sales time.', USD);
line(10, 'Economic contribution margin per job', '=C49', 'Before fixed development/admin and cash overhead.', PCT);
line(11, 'Price required for target contribution', '=C50', 'A cost-derived quote threshold, not demonstrated willingness to pay.', USD);
line(12, 'Commercial decision gate', '=IF(COUNT(C7:C9)<>3,"INVALID INPUT",IF(AND(\'Inputs\'!C36>=2,\'Inputs\'!C38>=2,ISNUMBER(\'Inputs\'!C37),ISNUMBER(\'Inputs\'!C39),\'Inputs\'!C39>=\'Inputs\'!C18,\'Inputs\'!C40>=1),"REVIEW GO","VALIDATE"))', 'Requires paid and accepted pilots, measured margin, and repeat work.', '@');
set(model, 'B14', 'Recommendation: continue a bounded customer-validation experiment.');
formula(model, 'B15', '=IF(C12="REVIEW GO","Recorded gate met; review business economics and scope before expansion.","No commercial GO is supported by the recorded evidence.")');
band(model, 16, 'Customer funnel and capacity');
line(17, 'Qualified leads pursued per year', input(8));
line(18, 'Customers supported by assumed demand', calc(['C17', "'Inputs'!C9"], "ROUNDDOWN(C17*'Inputs'!C9,0)"), 'Whole customers, rounded down.');
line(19, 'Jobs per new customer', input(10));
line(20, 'Jobs supported by assumed demand', calc(['C18','C19'], 'C18*C19'));
line(21, 'Available founder hours', calc(["'Inputs'!C20","'Inputs'!C21","'Inputs'!C22"], "'Inputs'!C20*'Inputs'!C21*'Inputs'!C22"));
line(22, 'Fixed development/admin hours', calc(["'Inputs'!C23","'Inputs'!C22"], "'Inputs'!C23*'Inputs'!C22"));
line(23, 'Hours remaining for sales and delivery', calc(['C21','C22'], 'MAX(0,C21-C22)'));
line(24, 'Sales + delivery hours per customer', calc(['C19',"'Inputs'!C11","'Inputs'!C12","'Inputs'!C4","'Inputs'!C9"], "IF('Inputs'!C9=0,\"n.a.\",C19*'Inputs'!C11+MAX('Inputs'!C12,'Inputs'!C4/'Inputs'!C9))"), 'Acquisition includes the outreach floor at the assumed conversion rate.', DEC);
line(25, 'Customer capacity', '=IF(C18=0,0,'+calc(['C23','C24','C17','C19',"'Inputs'!C4","'Inputs'!C11"], 'IF(OR(C24<=0,C19<=0),"n.a.",MIN(ROUNDDOWN(C23/C24,0),IF(\'Inputs\'!C11=0,ROUNDDOWN(C23/C24,0),ROUNDDOWN(MAX(0,C23-C17*\'Inputs\'!C4)/(C19*\'Inputs\'!C11),0))))').slice(1)+')', 'Reserves failed-outreach effort; then rounds to whole customer workloads.');
line(26, 'Customers served', calc(['C18','C25'], 'MIN(C18,C25)'));
line(27, 'Completed jobs', calc(['C26','C19'], 'C26*C19'));
line(28, 'Founder capacity utilization', calc(['C38','C21'], 'IF(C21=0,"n.a.",C38/C21)'), 'Includes fixed development/admin time.', PCT);
band(model, 30, 'Annual revenue, cost and labor');
line(31, 'Revenue', calc(['C27',"'Inputs'!C7"], "C27*'Inputs'!C7"), '', USD);
line(32, 'Card processing fees', calc(['C31','C27',"'Inputs'!C15","'Inputs'!C16","'Inputs'!C17"], "-C31*'Inputs'!C15-C27*'Inputs'!C16*'Inputs'!C17"), '', USD);
line(33, 'Direct job cash costs', calc(['C27',"'Inputs'!C14"], "-C27*'Inputs'!C14"), '', USD);
line(34, 'Cash contribution before overhead', calc(['C31','C32','C33'], 'SUM(C31:C33)'), '', USD);
line(35, 'Annual cash overhead', '=IF(AND(COUNT(\'Inputs\'!C25:C29)=5,MIN(\'Inputs\'!C25:C29)>=0),-SUM(\'Inputs\'!C25:C29),"n.a.")', '', USD);
line(36, 'Cash operating result, founders unpaid', calc(['C34','C35'], 'SUM(C34:C35)'), '', USD);
line(37, 'Sales + delivery hours', calc(['C27','C26','C17',"'Inputs'!C11","'Inputs'!C12","'Inputs'!C4"], "C27*'Inputs'!C11+MAX(C26*'Inputs'!C12,C17*'Inputs'!C4)"), 'Larger of customer acquisition allocation or pursued-lead effort, plus delivery.');
line(38, 'Total founder hours', calc(['C37','C22'], 'C37+C22'));
line(39, 'Value of all founder labor', calc(['C38',"'Inputs'!C13"], "-C38*'Inputs'!C13"), '', USD);
line(40, 'Economic result', calc(['C36','C39'], 'C36+C39'), 'Founder salary is not also subtracted.', USD);
band(model, 43, 'Job economics at assumed conversion');
line(44, 'Price', input(7), '', USD);
line(45, 'Card processing fees', calc(['C44',"'Inputs'!C15","'Inputs'!C16","'Inputs'!C17"], "-(C44*'Inputs'!C15+'Inputs'!C16*'Inputs'!C17)"), '', USD2);
line(46, 'Direct job cash cost', calc(["'Inputs'!C14"], "-'Inputs'!C14"), '', USD);
line(47, 'Allocated delivery + sales labor', calc(['C19',"'Inputs'!C11","'Inputs'!C12","'Inputs'!C13","'Inputs'!C4","'Inputs'!C9"], "IF(OR(C19<=0,'Inputs'!C9=0),\"n.a.\",-('Inputs'!C11+MAX('Inputs'!C12,'Inputs'!C4/'Inputs'!C9)/C19)*'Inputs'!C13)"), 'Includes the acquisition floor. Zero conversion has no per-customer economics.', USD);
line(48, 'Economic contribution', calc(['C44','C45','C46','C47'], 'SUM(C44:C47)'), 'Annual results also charge excess outreach when capacity limits sales.', USD2);
line(49, 'Economic contribution margin', calc(['C48','C44'], 'IF(C44=0,"n.a.",C48/C44)'), '', PCT);
line(50, 'Price required for target contribution', calc(['C46','C47',"'Inputs'!C15","'Inputs'!C16","'Inputs'!C17","'Inputs'!C18"], "IF(1-'Inputs'!C15-'Inputs'!C18<=0,\"n.a.\",(-C46-C47+'Inputs'!C16*'Inputs'!C17)/(1-'Inputs'!C15-'Inputs'!C18))"), 'Direct cash + fixed card fees + labor, divided by 1 − fee − target.', USD2);
line(51, 'Delivery-hour allowance at target margin', calc(['C44','C19',"'Inputs'!C15","'Inputs'!C16","'Inputs'!C17","'Inputs'!C18","'Inputs'!C14","'Inputs'!C13","'Inputs'!C12","'Inputs'!C4","'Inputs'!C9"], "IF(OR('Inputs'!C13=0,C19<=0,'Inputs'!C9=0),\"n.a.\",(C44*(1-'Inputs'!C15-'Inputs'!C18)-'Inputs'!C14-'Inputs'!C16*'Inputs'!C17)/'Inputs'!C13-MAX('Inputs'!C12,'Inputs'!C4/'Inputs'!C9)/C19)"), 'After acquisition time. A negative allowance means no feasible delivery hours.', DEC);
line(52, 'Contribution target', calc(['C49',"'Inputs'!C18"], 'IF(C49>=\'Inputs\'!C18,"Met","Below target")'), '', '@');
band(model, 54, 'Annual break-even and feasibility');
line(55, 'Cash contribution per job, founders unpaid', calc(['C44','C45','C46'], 'SUM(C44:C46)'), '', USD2);
line(56, 'Cash overhead + fixed founder labor', calc(['C35','C22',"'Inputs'!C13"], "-C35+C22*'Inputs'!C13"), '', USD);
line(57, 'Whole jobs for cash break-even', calc(['C35','C55','C19'], 'IF(OR(C55<=0,C19<=0),"n.a.",ROUNDUP(-C35/(C55*C19),0)*C19)'), 'Rounded up to complete customer workloads at the assumed frequency.');
line(58, 'Whole jobs for economic break-even', calc(['C56','C48','C19'], 'IF(OR(C48<=0,C19<=0),"n.a.",ROUNDUP(C56/(C48*C19),0)*C19)'), 'No finite break-even at nonpositive contribution; includes fixed labor.');
line(59, 'Whole customers for economic break-even', calc(['C58','C19'], 'IF(C19<=0,"n.a.",ROUNDUP(C58/C19,0))'));
line(60, 'Qualified leads needed at assumed win rate', calc(['C59',"'Inputs'!C9"], 'IF(\'Inputs\'!C9=0,"n.a.",ROUNDUP(C59/\'Inputs\'!C9,0))'));
line(61, 'Founder hours at economic break-even', calc(['C59','C60','C19','C22',"'Inputs'!C11","'Inputs'!C12","'Inputs'!C4"], 'C59*C19*\'Inputs\'!C11+MAX(C59*\'Inputs\'!C12,C60*\'Inputs\'!C4)+C22'), 'Uses whole customer workloads and whole required leads.');
line(62, 'Economic break-even capacity', '=IF(NOT(ISNUMBER(C48)),"n.a.",IF(C48<=0,"Impossible",IF(COUNT(C61,C21)<>2,"n.a.",IF(C61>C21,"Exceeds capacity","Within capacity"))))', 'Impossible = nonpositive contribution; price, scope or cost must change.', '@');
line(63, 'Economic break-even demand', '=IF(NOT(ISNUMBER(C48)),"n.a.",IF(C48<=0,"Impossible",IF(COUNT(C60,C17)<>2,"n.a.",IF(C60>C17,"More leads needed","Within funnel"))))', '', '@');
line(64, 'Full-cost price at planned job volume', calc(['C27','C35','C39','C33',"'Inputs'!C16","'Inputs'!C17","'Inputs'!C15"], "IF(OR(C27=0,'Inputs'!C15>=1),\"n.a.\",(-C35-C39-C33+C27*'Inputs'!C16*'Inputs'!C17)/(C27*(1-'Inputs'!C15)))"), 'Breaks even economically at planned volume; no target profit included.', USD2);
set(model, 'B67', 'n.a. means a required input or meaningful denominator is unavailable.');
set(model, 'B68', 'Change Inputs to test price, delivery time, acquisition effort, demand and development cost.');

model.getRange('B6:C12').format.rowHeight = 25;
model.getRange('C6:C12').format.font.color = '#1F2933';
for (const r of [7,8,9,11,27,34,36,40,48,50,57,58,64]) {
  model.getRange(`B${r}:C${r}`).format.font.bold = true;
  if (r >= 27) model.getRange(`B${r}:C${r}`).format.borders = { top: { style: 'thin', color: '#CAD4DD' } };
}
for (const r of [10,28,49]) model.getRange(`B${r}:C${r}`).format.font.italic = true;
for (const a of ['C8:C10','C36','C40','C48:C49','C51']) model.getRange(a).conditionalFormats.add('cellIs', { operator: 'lessThan', formula: 0, format: { fill: '#FCE8E6', font: { color: '#9C2525', bold: true } } });
model.getRange('C52').conditionalFormats.add('containsText', { text: 'Below', format: { fill: '#FFF2CC', font: { color: '#875A00' } } });
model.getRange('C62:C63').conditionalFormats.add('containsText', { text: 'Impossible', format: { fill: '#FCE8E6', font: { color: '#9C2525' } } });
model.getRange('C28').conditionalFormats.add('cellIs', { operator: 'greaterThan', formula: 1, format: { fill: '#FCE8E6', font: { color: '#9C2525' } } });

const close = (actual, expected, label) => {
  const differs = typeof expected === 'number'
    ? typeof actual !== 'number' || !Number.isFinite(actual) || Math.abs(actual - expected) > 1e-7
    : actual !== expected;
  if (differs) throw new Error(`${label}: ${actual} != ${expected}`);
};
const base = Object.fromEntries(rows.map(([r,,,]) => [r, read(inputs, `C${r}`)]));
const scenarios = [
  { name: 'base', changes: {}, expected: { C6:8, C7:7200, C8:-33.6, C9:-31233.6, C48:-116.7, C50:990.6/.571, C51:2.466, C58:'n.a.', C62:'Impossible' } },
  { name: 'higher_price', changes: {7:2500}, expected: { C7:20000, C48:1436.9, C58:22, C59:22, C60:110, C61:876, C62:'Within capacity', C63:'More leads needed' } },
  { name: '1750_price', changes: {7:1750}, expected: { C7:14000, C48:708.65, C49:708.65/1750, C58:43, C59:43, C60:215, C61:1254, C62:'Exceeds capacity', C63:'More leads needed' } },
  { name: 'long_delivery', changes: {11:60}, expected: { C25:7, C26:7, C27:7, C38:948 } },
  { name: 'no_demand', changes: {8:0}, expected: { C6:0, C7:0, C8:-6300, C9:-30300, C64:'n.a.' } },
  { name: 'zero_price', changes: {7:0}, expected: { C49:'n.a.', C57:'n.a.', C58:'n.a.', C62:'Impossible' } },
  { name: 'zero_labor_rate', changes: {13:0}, expected: { C51:'n.a.', C9:-33.6, C58:9 } },
  { name: 'zero_win_rate', changes: {9:0,7:2500}, expected: { C6:0, C37:48, C9:-32700, C48:'n.a.', C60:'n.a.', C63:'n.a.' } },
  { name: 'repeat_jobs', changes: {10:3}, expected: { C24:42, C25:11, C6:24, C47:-700, C38:816 } },
  { name: 'missing_price', changes: {7:null}, expected: { C44:'n.a.', C48:'n.a.', C7:'n.a.' } },
  { name: 'paid_only_is_not_go', changes: {36:2}, expected: { C12:'VALIDATE' } },
  { name: 'measured_evidence_gate', changes: {36:2,38:2,37:12,39:.4,40:1}, expected: { C12:'REVIEW GO' } },
  { name: 'no_target_price_possible', changes: {18:1}, expected: { C50:'n.a.' } },
  { name: 'negative_delivery_invalid', changes: {11:-1}, expected: { C24:'n.a.', C6:'n.a.', C12:'INVALID INPUT' } },
  { name: 'conversion_above_100_invalid', changes: {9:1.1}, expected: { C18:'n.a.', C6:'n.a.', C12:'INVALID INPUT' } },
];
const verification = [];
for (const test of scenarios) {
  for (const [r, value] of Object.entries(base)) set(inputs, `C${r}`, value);
  for (const [r, value] of Object.entries(test.changes)) set(inputs, `C${r}`, value);
  wb.recalculate();
  const actual = {};
  for (const [address, expected] of Object.entries(test.expected)) {
    actual[address] = read(model, address);
    close(actual[address], expected, `${test.name} ${address}`);
  }
  verification.push({ name: test.name, changes: test.changes, actual });
}
for (const [r, value] of Object.entries(base)) set(inputs, `C${r}`, value);
wb.recalculate();
const inspections = [];
for (const range of ['Model!B5:E12','Model!B43:E64','Inputs!B35:D41']) inspections.push((await wb.inspect({ kind:'table', range, include:'values,formulas', tableMaxRows:24, tableMaxCols:4, maxChars:16000 })).ndjson);
const errors = await wb.inspect({ kind:'match', searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!', options:{useRegex:true,maxResults:300}, summary:'Final formula error scan' });
await fs.writeFile(path.join(outputDir,'business-model-verification.json'),JSON.stringify({ tests:verification, inspections, errors:errors.ndjson },null,2));
for (const [sheetName, range, name] of [
  ['Model','A1:E41','model-results'],['Model','A43:E69','model-unit-economics'],
  ['Inputs','A1:F32','model-inputs'],['Inputs','A33:F50','model-evidence'],
]) {
  const image = await wb.render({ sheetName, range, scale:1.5, format:'png' });
  await fs.writeFile(path.join(outputDir,`${name}.png`),new Uint8Array(await image.arrayBuffer()));
}
const xlsx = await SpreadsheetFile.exportXlsx(wb);
await xlsx.save(path.join(outputDir,'Terra-Business-Model-2026-09-29.xlsx'));
console.log(JSON.stringify({ output:outputDir, tests:verification.length, errors:errors.ndjson, headlines:Object.fromEntries(['C6','C7','C8','C9','C10','C11','C12','C50','C51','C57','C58','C64'].map(a=>[a,read(model,a)])) },null,2));
