"""Self-contained, offline human review of an existing editable candidate SVG.

The reviewer preserves source geometry and adds separate manual annotations. A saved review binds those
choices to the input hash, exact draft, feature data and configuration. Acceptance
here is a user's cartographic decision, not an accuracy certification.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import numpy as np

from .map_editing import plan_context
from .cartography import symbol_library

SVG_NS = 'http://www.w3.org/2000/svg'
_ID = re.compile(r'^[A-Za-z_][A-Za-z0-9_.:-]*$')
_SAFE_TAGS = {'svg', 'g', 'path', 'polyline', 'polygon', 'rect', 'line', 'circle',
              'ellipse', 'text', 'tspan', 'title', 'desc', 'defs', 'clipPath',
              'marker', 'linearGradient', 'radialGradient', 'stop', 'metadata'}


def _json_default(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer, np.floating, np.bool_)):
        return value.item()
    raise TypeError(f'Unsupported JSON value: {type(value).__name__}')


def _canonical(value):
    return json.dumps(value, default=_json_default, ensure_ascii=False,
                      allow_nan=False, sort_keys=True, separators=(',', ':'))


def _digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _safe_svg(svg_text):
    if not isinstance(svg_text, str):
        raise ValueError('svg_text must be a string')
    if '<!DOCTYPE' in svg_text.upper() or '<!ENTITY' in svg_text.upper():
        raise ValueError('SVG document types and entities are not permitted')
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as error:
        raise ValueError('The draft must be valid SVG XML') from error
    if root.tag != f'{{{SVG_NS}}}svg':
        raise ValueError('The draft must have an SVG namespace and root')
    ids = {}
    for node in root.iter():
        if not isinstance(node.tag, str) or not node.tag.startswith(f'{{{SVG_NS}}}'):
            raise ValueError('Only inert SVG elements are permitted')
        tag = node.tag.split('}', 1)[-1]
        if tag not in _SAFE_TAGS:
            raise ValueError(f'Unsupported active or external SVG element: {tag}')
        for attribute, value in node.attrib.items():
            local = attribute.split('}', 1)[-1].lower()
            if local.startswith('on') or local in {'href', 'src'} or attribute == '{http://www.w3.org/XML/1998/namespace}base':
                raise ValueError('SVG scripts, event handlers and external references are not permitted')
            if local == 'style':
                raise ValueError('Inline SVG CSS is not permitted; use presentation attributes')
            if re.search(r'url\s*\(', value, re.I):
                # Internal paint/clip references are inert. External URLs are not.
                if not re.fullmatch(r'url\(\s*#[A-Za-z_][A-Za-z0-9_.:-]*\s*\)', value):
                    raise ValueError('External SVG paint references are not permitted')
        identity = node.get('id')
        if identity:
            if not _ID.fullmatch(identity) or identity in ids:
                raise ValueError('SVG IDs must be unique, valid identifiers')
            ids[identity] = node
    return ids


# Kept separate from the DOM application so import/export decisions can be
# regression-tested without a browser or a second implementation of the rules.
_REVIEW_LOGIC = r'''
const VALID_STATUSES = new Set(['unreviewed', 'accepted', 'rejected']);
const MANUAL_KINDS = new Set(['boulder','water','sump','flow','slope','label']);
const MAX_ANNOTATIONS = 2000;
function canonical(value) {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (value && typeof value === 'object') return '{' + Object.keys(value).sort().map(k => JSON.stringify(k) + ':' + canonical(value[k])).join(',') + '}';
  return JSON.stringify(value);
}
function validDate(value) {
  return typeof value === 'string' && value.length <= 40 && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(value) && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0,19) === value.slice(0,19);
}
function validateAnnotations(items) {
  if (!Array.isArray(items) || items.length > MAX_ANNOTATIONS) throw new Error('At most 2,000 manual annotations are supported.');
  if (items.length && !DATA.plan.enabled) throw new Error('This draft has no supported plan for manual annotations.');
  const ids = new Set(DATA.svg_ids || DATA.features.map(f=>f.id));
  const keys = ['id','kind','x','y','rotation','size','text','status','provenance','created_at','changed_at'].sort().join(',');
  return items.map(a => {
    if (!a || typeof a !== 'object' || Object.keys(a).sort().join(',') !== keys) throw new Error('Invalid manual annotation fields.');
    if (typeof a.id !== 'string' || !/^manual-[A-Za-z0-9_-]{1,72}$/.test(a.id) || ids.has(a.id)) throw new Error('Invalid or duplicate manual annotation ID.');
    if (!MANUAL_KINDS.has(a.kind) || !VALID_STATUSES.has(a.status) || a.provenance !== 'manual') throw new Error('Invalid manual annotation kind, status or provenance.');
    if (!['x','y','rotation','size'].every(k => typeof a[k] === 'number' && Number.isFinite(a[k]))) throw new Error('Manual annotation coordinates must be finite numbers.');
    const [x0,y0,x1,y1] = DATA.plan.bounds;
    if (a.x<x0 || a.x>x1 || a.y<y0 || a.y>y1) throw new Error('Choose a point within the plan area.');
    if (a.rotation < -180 || a.rotation > 180 || a.size < .02 || a.size > 20) throw new Error('Symbol size or rotation is out of range.');
    if (typeof a.text !== 'string' || [...a.text].length > 200 || /[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]/.test(a.text) || [...a.text].some(c=>c.codePointAt(0)>=0xd800&&c.codePointAt(0)<=0xdfff) || (a.kind==='label'&&!a.text.trim()) || (a.kind !== 'label' && a.text)) throw new Error('Use a label of at most 200 characters.');
    if (!validDate(a.created_at) || !validDate(a.changed_at)) throw new Error('Invalid manual annotation timestamp.');
    ids.add(a.id); return {...a};
  });
}
function makeReview(states, changedAt, startedAt, now, annotations=[]) {
  const features = DATA.features.map(f => ({id:f.id, kind:f.kind, status:states[f.id], changed_at:changedAt[f.id] || null}));
  const manual = validateAnnotations(annotations);
  return {schema:'terra-review-2', status_definition:'User cartographic decisions; not validated survey accuracy.',
    source_sha256:DATA.source_sha256, draft_sha256:DATA.draft_sha256,
    features_sha256:DATA.features_sha256, config_sha256:DATA.config_sha256, config:DATA.config,
    review_started_at:startedAt, saved_at:now,
    complete:[...features,...manual].every(f => f.status !== 'unreviewed'), features,annotations:manual};
}
function validateReview(value) {
  if (!value || !['terra-review-1','terra-review-2'].includes(value.schema)) throw new Error('Choose a Terra review JSON file.');
  for (const key of ['source_sha256','draft_sha256','features_sha256','config_sha256']) {
    if (value[key] !== DATA[key]) throw new Error('This review does not match this source and draft.');
  }
  if (canonical(value.config) !== canonical(DATA.config)) throw new Error('The saved review uses a different configuration.');
  if (!Array.isArray(value.features) || value.features.length !== DATA.features.length) throw new Error('The saved review has a different feature set.');
  const known = new Map(DATA.features.map(f => [f.id, f.kind]));
  const found = new Set();
  const decisions = Object.create(null), dates = Object.create(null);
  for (const f of value.features) {
    if (!f || !known.has(f.id) || found.has(f.id) || known.get(f.id) !== f.kind || !VALID_STATUSES.has(f.status)) throw new Error('The saved review contains invalid or duplicate decisions.');
    if (f.changed_at !== null && !validDate(f.changed_at)) throw new Error('The saved review contains an invalid decision timestamp.');
    found.add(f.id); decisions[f.id] = f.status; dates[f.id] = f.changed_at;
  }
  const annotations = validateAnnotations(value.schema==='terra-review-2' ? value.annotations : []);
  for (const a of annotations) {decisions[a.id]=a.status;dates[a.id]=a.changed_at;}
  return {decisions, dates, annotations};
}
function rejectedIds(states) {
  return DATA.features.filter(f => states[f.id] === 'rejected').map(f => f.id);
}
function annotationSheetBounds(items, originalBox){
  let [x,y,width,height]=originalBox, left=x,top=y,right=x+width,bottom=y+height;
  if(!items.length)return originalBox.slice();
  const [tx,ty,sx,sy]=DATA.plan.transform.match(/[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?/g).map(Number);
  for(const item of items){
    if(item.status==='rejected')continue;
    const [l,b,r,t]=item.kind==='label'?[-.1,-.2,[...item.text].length+.2,.7]:[-.7,-.7,.7,.7];
    const angle=item.rotation*Math.PI/180,c=Math.cos(angle),s=Math.sin(angle);
    for(const [u,v] of [[l,b],[l,t],[r,b],[r,t]]){
      const px=tx+sx*(item.x+item.size*(c*u-s*v)),py=ty+sy*(item.y+item.size*(s*u+c*v));
      left=Math.min(left,px-10);top=Math.min(top,py-10);right=Math.max(right,px+10);bottom=Math.max(bottom,py+10);
    }
  }
  return [left,top,right-left,bottom-top];
}
function makeHistory(limit=100) {
  const undo=[],redo=[];
  const copy=v=>JSON.parse(JSON.stringify(v));
  return {push(value){undo.push(copy(value));if(undo.length>limit)undo.shift();redo.length=0;},
    undo(current){if(!undo.length)return null;redo.push(copy(current));return undo.pop();},
    redo(current){if(!redo.length)return null;undo.push(copy(current));return redo.pop();},
    get canUndo(){return !!undo.length;},get canRedo(){return !!redo.length;}};
}
function modelPoint(matrix, x, y) {
  const determinant=matrix.a*matrix.d-matrix.b*matrix.c;
  if (![matrix.a,matrix.b,matrix.c,matrix.d,matrix.e,matrix.f,x,y].every(Number.isFinite) || Math.abs(determinant)<1e-12) throw new Error('The plan transform is unavailable.');
  return {x:(matrix.d*(x-matrix.e)-matrix.c*(y-matrix.f))/determinant,
          y:(-matrix.b*(x-matrix.e)+matrix.a*(y-matrix.f))/determinant};
}
'''

_APP = r'''
const $ = id => document.getElementById(id);
const parser = new DOMParser();
const originalSvg = new TextDecoder().decode(Uint8Array.from(atob(DATA.svg_base64), c => c.charCodeAt(0)));
function parseSvg() { return parser.parseFromString(originalSvg, 'image/svg+xml').documentElement; }
const svg = document.importNode(parseSvg(), true);
$('map').appendChild(svg);
const elements = new Map(Array.from(svg.querySelectorAll('[id]')).map(e => [e.id,e]));
const states = Object.create(null), changedAt = Object.create(null);
const startedAt = new Date().toISOString();
let annotations=[];
const history=makeHistory();
let selected = DATA.features.length ? DATA.features[0].id : null;
let placement=null;
let manualSerial=0;
let zoom = 1, dirty = false;
let mapView = 'sheet';
const vb = svg.viewBox.baseVal;
const originalBox = vb.width > 0 && vb.height > 0 ? [vb.x,vb.y,vb.width,vb.height] :
  [0,0,svg.width.baseVal.value || 800,svg.height.baseVal.value || 500];
const originalDimensions=[svg.width.baseVal.value||originalBox[2],svg.height.baseVal.value||originalBox[3]];
for (const f of DATA.features) {
  states[f.id] = 'unreviewed'; changedAt[f.id] = null;
  const element = elements.get(f.id);
  element.dataset.reviewId = f.id;
  element.setAttribute('aria-label', f.kind + ' candidate ' + f.id);
}
const kinds = [...new Set([...DATA.features.map(f => f.kind),...MANUAL_KINDS])].sort();
for (const kind of kinds) { const option = document.createElement('option'); option.value = kind; option.textContent = labelKind(kind); $('kind').appendChild(option); }
$('source').textContent = DATA.source_sha256.slice(0,12) + '…';
function labelKind(kind) { if(DATA.symbols[kind])return DATA.symbols[kind].label; return kind.replace(/[-_]/g,' ').replace(/^./, c => c.toUpperCase()); }
function allFeatures(){return [...DATA.features,...annotations];}
function visibleFeatures() {
  return allFeatures().filter(f => (!$('kind').value || f.kind === $('kind').value) && (!$('status-filter').value || states[f.id] === $('status-filter').value));
}
function renderList() {
  const focused = document.activeElement && document.activeElement.dataset.feature;
  const fragment = document.createDocumentFragment();
  for (const f of visibleFeatures()) {
    const li = document.createElement('li'), button = document.createElement('button');
    button.type = 'button'; button.className = 'feature-row'; button.dataset.feature = f.id;
    button.setAttribute('aria-pressed', String(f.id === selected));
    const dot = document.createElement('span'); dot.className = 'dot ' + states[f.id]; dot.setAttribute('aria-hidden','true');
    const detail = document.createElement('span'), name = document.createElement('strong'), identity = document.createElement('small');
    name.textContent = labelKind(f.kind); identity.textContent = (f.provenance==='manual' ? 'Manual · ' : 'Detected · ') + f.id;
    detail.append(name,identity);
    const status = document.createElement('span'); status.className = 'row-status'; status.textContent = states[f.id];
    button.append(dot,detail,status); button.addEventListener('click', () => selectFeature(f.id,true));
    li.appendChild(button); fragment.appendChild(li);
  }
  $('features').replaceChildren(fragment);
  $('empty-list').hidden = visibleFeatures().length > 0;
  $('shown').textContent = visibleFeatures().length + ' shown';
  if (focused) for (const button of $('features').querySelectorAll('button')) if (button.dataset.feature === focused) button.focus({preventScroll:true});
}
function render() {
  renderManual();
  let accepted=0, rejected=0;
  for (const f of allFeatures()) {
    const element = elements.get(f.id);
    element.dataset.decision = states[f.id];
    element.classList.toggle('review-selected',f.id === selected);
    if (states[f.id] === 'accepted') accepted++;
    if (states[f.id] === 'rejected') rejected++;
  }
  const total=allFeatures().length, reviewed=accepted+rejected;
  $('count').textContent = reviewed + ' / ' + total;
  $('progress').max = Math.max(1,total); $('progress').value = reviewed;
  $('counts').textContent = accepted + ' accepted · ' + rejected + ' rejected · ' + (total-reviewed) + ' unreviewed. ' + DATA.features.length + ' detected candidates · ' + annotations.length + ' manual annotations.';
  $('save-state').textContent = dirty ? 'Changes in this tab — download JSON to keep them.' : 'Decisions stay on this device. Download JSON to keep them.';
  const feature = allFeatures().find(f => f.id === selected);
  const manual=annotations.find(a=>a.id===selected);
  $('manual-editor').hidden=!manual;
  if(manual){$('annotation-size').value=manual.size;$('annotation-rotation').value=manual.rotation;$('annotation-text').value=manual.text;$('annotation-text-row').hidden=manual.kind!=='label';}
  $('undo').disabled=!history.canUndo;$('redo').disabled=!history.canRedo;
  $('placement-cancel').hidden=!placement;
  $('add-symbol').disabled=!DATA.plan.enabled;
  $('selected-origin').textContent=manual?'MANUAL ANNOTATION':'DETECTED CANDIDATE';
  $('selected-title').textContent = feature ? labelKind(feature.kind) : 'No plan candidates';
  $('selected-id').textContent = feature ? (manual?'Added by reviewer · ':'Detected · ') + feature.id : 'The map, profile and sections remain available for inspection.';
  $('selected-status').textContent = feature ? states[feature.id] : 'View only';
  for (const button of document.querySelectorAll('[data-set-status]')) {
    button.disabled = !feature;
    button.setAttribute('aria-pressed',String(!!feature && states[feature.id] === button.dataset.setStatus));
  }
  $('locate').disabled = !feature;
  renderList();
}
function selectFeature(id, locate=false) {
  selected=id; render();
  if (locate) { if (mapView !== 'plan' && mapView !== 'sheet') setMapView('plan'); elements.get(id).scrollIntoView({block:'center',inline:'center',behavior:'smooth'}); }
}
function decide(status) {
  if (!selected || !VALID_STATUSES.has(status)) return;
  remember();
  states[selected]=status; changedAt[selected]=new Date().toISOString();
  const manual=annotations.find(a=>a.id===selected);if(manual){manual.status=status;manual.changed_at=changedAt[selected];}
  dirty=true; render();
  $('message').textContent = labelKind(status) + ' selected feature.';
}
function navigate(direction) {
  const list=visibleFeatures(); if (!list.length) return;
  const index=list.findIndex(f => f.id === selected);
  const next=index < 0 ? 0 : Math.max(0,Math.min(list.length-1,index+direction));
  selectFeature(list[next].id,true);
}
svg.addEventListener('click',event => {
  if(placement && mapView==='plan'){
    try {
      const layer=elements.get(DATA.plan_layer_id), matrix=layer.getScreenCTM();
      const point=modelPoint(matrix,event.clientX,event.clientY), now=new Date().toISOString();
      if(placement==='move'){
        const current=annotations.find(a=>a.id===selected);if(!current)return;
        const next={...current,...point,status:'unreviewed',changed_at:now};
        const result=validateAnnotations(annotations.map(a=>a.id===selected?next:a));
        remember();annotations=result;states[selected]='unreviewed';changedAt[selected]=now;
      } else {
        let id;do{id='manual-'+Date.now().toString(36)+'-'+(++manualSerial);}while(elements.has(id));
        const item={id,kind:placement,...point,rotation:0,size:placement==='label'?.4:.6,text:placement==='label'?'Label':'',status:'unreviewed',provenance:'manual',created_at:now,changed_at:now};
        const result=validateAnnotations([...annotations,item]);
        remember();annotations=result;selected=id;states[id]='unreviewed';changedAt[id]=now;
      }
      placement=null;dirty=true;render();setMapView('plan');$('message').textContent='Manual annotation added or moved. Review its meaning and placement.';
    }catch(error){$('message').textContent=error.message;}
    return;
  }
  const hit=event.target.closest('[data-review-id]');if(hit)selectFeature(hit.dataset.reviewId);
});
for (const button of document.querySelectorAll('[data-set-status]')) button.addEventListener('click',() => decide(button.dataset.setStatus));
$('kind').addEventListener('change',renderList); $('status-filter').addEventListener('change',renderList);
$('previous').addEventListener('click',() => navigate(-1)); $('next').addEventListener('click',() => navigate(1));
$('locate').addEventListener('click',() => { if (selected) selectFeature(selected,true); });
function setZoom(value) { zoom=Math.max(0.5,Math.min(4,value)); svg.style.width=(zoom*100)+'%'; $('zoom-value').textContent=Math.round(zoom*100)+'%'; }
function setMapView(view) {
  if(view!=='plan'){placement=null;$('placement-cancel').hidden=true;}
  const ids={plan:['walls','observed-extent','low-clearance','very-low-clearance','unresolved-roof','section-locations','plan-annotations',DATA.plan_layer_id],
    profile:['profile','profile-annotations'],sections:['sections','section-annotations']};
  let box=originalBox.slice();
  if (view !== 'sheet') {
    const points=[];
    for (const id of ids[view]) {
      const element=elements.get(id); if (!element || !element.children.length) continue;
      const b=element.getBBox();
      const matrix=svg.getCTM().inverse().multiply(element.getCTM());
      for (const [x,y] of [[b.x,b.y],[b.x+b.width,b.y],[b.x,b.y+b.height],[b.x+b.width,b.y+b.height]]) {
        const p=svg.createSVGPoint(); p.x=x; p.y=y; points.push(p.matrixTransform(matrix));
      }
    }
    if (points.length) {
      const left=Math.min(...points.map(p=>p.x))-30, top=Math.min(...points.map(p=>p.y))-30;
      box=[left,top,Math.max(...points.map(p=>p.x))-left+30,Math.max(...points.map(p=>p.y))-top+55];
    }
  }
  svg.setAttribute('viewBox',box.join(' ')); svg.setAttribute('width',box[2]); svg.setAttribute('height',box[3]);
  mapView=view; setZoom(1);
  for (const button of document.querySelectorAll('[data-map-view]')) button.setAttribute('aria-pressed',String(button.dataset.mapView===view));
}
for (const button of document.querySelectorAll('[data-map-view]')) button.addEventListener('click',()=>setMapView(button.dataset.mapView));
$('zoom-in').addEventListener('click',() => setZoom(zoom*1.25));
$('zoom-out').addEventListener('click',() => setZoom(zoom/1.25));
$('fit').addEventListener('click',() => setZoom(1));
window.addEventListener('keydown',event => {
  if ((event.ctrlKey||event.metaKey) && event.key.toLowerCase()==='z' && !/^(INPUT|TEXTAREA)$/.test(event.target.tagName)){restoreHistory(event.shiftKey?'redo':'undo');event.preventDefault();return;}
  if(event.key==='Escape'){placement=null;render();}
  if (event.ctrlKey || event.metaKey || event.altKey || /^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName)) return;
  const key=event.key.toLowerCase();
  if (key==='a') { decide('accepted'); event.preventDefault(); }
  if (key==='r') { decide('rejected'); event.preventDefault(); }
  if (key==='u') { decide('unreviewed'); event.preventDefault(); }
  if (key==='arrowdown') { navigate(1); event.preventDefault(); }
  if (key==='arrowup') { navigate(-1); event.preventDefault(); }
});
function download(text,name,type) {
  const url=URL.createObjectURL(new Blob([text],{type}));
  const link=document.createElement('a'); link.href=url; link.download=name; link.hidden=true;
  document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url),1000);
}
function currentReview() { return makeReview(states,changedAt,startedAt,new Date().toISOString(),annotations); }
$('save-json').addEventListener('click',() => {
  download(JSON.stringify(currentReview(),null,2)+'\n','terra-review.json','application/json');
  dirty=false; render(); $('message').textContent='Review JSON download requested. Keep the file to resume later.';
});
$('export-svg').addEventListener('click',() => {
  const output=parseSvg();
  const nodes=new Map(Array.from(output.querySelectorAll('[id]')).map(e => [e.id,e]));
  for (const f of DATA.features) {
    const element=nodes.get(f.id);
    if (states[f.id]==='rejected') element.remove();
    else {element.setAttribute('data-review-status',states[f.id]);element.setAttribute('data-provenance','inferred');}
  }
  output.appendChild(makeManualLayer(annotations.filter(a=>a.status!=='rejected')));
  if(annotations.length){const box=annotationSheetBounds(annotations,originalBox);output.setAttribute('viewBox',box.join(' '));output.setAttribute('width',box[2]*originalDimensions[0]/originalBox[2]);output.setAttribute('height',box[3]*originalDimensions[1]/originalBox[3]);}
  const metadata=document.createElementNS('http://www.w3.org/2000/svg','metadata');
  metadata.setAttribute('data-terra-review','terra-review-2'); metadata.textContent=JSON.stringify(currentReview());
  output.insertBefore(metadata,output.firstChild);
  const text='<?xml version="1.0" encoding="UTF-8"?>\n'+new XMLSerializer().serializeToString(output);
  download(text,'terra-reviewed.svg','image/svg+xml');
  $('message').textContent='SVG download requested. Rejected features omitted; manual and unreviewed features identified in the file.';
});
$('load-json').addEventListener('click',() => $('review-file').click());
$('review-file').addEventListener('change',async event => {
  const input=event.target,file=input.files[0]; if (!file) return;
  try {
    if (file.size > 10*1024*1024) throw new Error('Review files must be smaller than 10 MB.');
    const loaded=validateReview(JSON.parse(await file.text()));
    remember();
    for(const key of Object.keys(states))delete states[key];for(const key of Object.keys(changedAt))delete changedAt[key];
    Object.assign(states,loaded.decisions); Object.assign(changedAt,loaded.dates);annotations=loaded.annotations;placement=null;selected=allFeatures()[0]?.id||null;
    dirty=false; render(); $('message').textContent='Matching review loaded.';
  } catch(error) { $('message').textContent=error instanceof SyntaxError ? 'The selected file is not valid JSON.' : error.message; }
  input.value='';
});
function snapshot(){return {states:{...states},dates:{...changedAt},annotations,selected};}
function remember(){history.push(snapshot());}
function restoreHistory(direction){
  const previous=history[direction](snapshot());if(!previous)return;
  for(const key of Object.keys(states))delete states[key];for(const key of Object.keys(changedAt))delete changedAt[key];
  Object.assign(states,previous.states);Object.assign(changedAt,previous.dates);annotations=previous.annotations;selected=previous.selected;placement=null;dirty=true;render();
  $('message').textContent=direction==='undo'?'Last change undone.':'Change restored.';
}
function makeManualLayer(items){
  const ns='http://www.w3.org/2000/svg',layer=document.createElementNS(ns,'g');
  layer.setAttribute('id',DATA.plan_layer_id);layer.setAttribute('data-provenance','manual');
  layer.setAttribute('aria-label','Manual annotations');
  if(DATA.plan.enabled)layer.setAttribute('transform',DATA.plan.transform);
  layer.setAttribute('data-unreviewed-count',String(items.filter(a=>a.status==='unreviewed').length));
  layer.setAttribute('data-rejected-count',String(annotations.filter(a=>a.status==='rejected').length));
  for(const a of items){
    const group=document.createElementNS(ns,'g');group.setAttribute('id',a.id);group.setAttribute('transform',`translate(${a.x},${a.y}) rotate(${a.rotation}) scale(${a.size})`);
    group.setAttribute('data-annotation-kind',a.kind);group.setAttribute('data-provenance','manual');group.setAttribute('data-review-status',a.status);group.setAttribute('data-symbol-kind',a.kind);group.setAttribute('data-review-id',a.id);
    const symbol=DATA.symbols[a.kind];
    for(const [key,value] of Object.entries({...symbol.base_style,...symbol.style_by_status[a.status]}))group.setAttribute(key,String(value));
    // Rejected annotations stay selectable in the reviewer; export omits them.
    group.removeAttribute('display');
    group.setAttribute('stroke-width',String(symbol.stroke_width_px/(DATA.plan.pixels_per_m*a.size)));
    const title=document.createElementNS(ns,'title');title.textContent=labelKind(a.kind)+' · manual · '+a.status;group.appendChild(title);
    for(const child of DATA.symbols[a.kind].children){
      const node=document.createElementNS(ns,child.tag);
      for(const [key,value] of Object.entries(child.attrs))node.setAttribute(key,String(value));
      if(child.tag==='text')node.textContent=a.text;
      group.appendChild(node);
    }
    layer.appendChild(group);
  }
  return layer;
}
function renderManual(){
  const previous=elements.get(DATA.plan_layer_id);if(previous){for(const node of previous.querySelectorAll('[id]'))elements.delete(node.id);previous.remove();}
  const layer=makeManualLayer(annotations);svg.appendChild(layer);elements.set(DATA.plan_layer_id,layer);
  for(const node of layer.querySelectorAll('[id]')){elements.set(node.id,node);node.dataset.reviewId=node.id;}
}
$('undo').addEventListener('click',()=>restoreHistory('undo'));$('redo').addEventListener('click',()=>restoreHistory('redo'));
$('add-symbol').addEventListener('click',()=>{setMapView('plan');placement=$('symbol-kind').value;render();$('message').textContent='Click the plan to place '+labelKind(placement).toLowerCase()+'. Escape cancels.';});
$('move-annotation').addEventListener('click',()=>{setMapView('plan');placement='move';render();$('message').textContent='Click the new position on the plan.';});
$('placement-cancel').addEventListener('click',()=>{placement=null;render();$('message').textContent='Placement cancelled.';});
$('delete-annotation').addEventListener('click',()=>{if(!annotations.some(a=>a.id===selected))return;remember();annotations=annotations.filter(a=>a.id!==selected);delete states[selected];delete changedAt[selected];selected=allFeatures()[0]?.id||null;placement=null;dirty=true;render();});
$('apply-annotation').addEventListener('click',()=>{
  const item=annotations.find(a=>a.id===selected);if(!item)return;
  try{
    const next={...item,size:Number($('annotation-size').value),rotation:Number($('annotation-rotation').value),text:item.kind==='label'?$('annotation-text').value:'',status:'unreviewed',changed_at:new Date().toISOString()};
    const result=validateAnnotations(annotations.map(a=>a.id===selected?next:a));
    remember();annotations=result;states[selected]='unreviewed';changedAt[selected]=next.changed_at;dirty=true;render();setMapView('plan');$('message').textContent='Manual annotation updated; review it again.';
  }catch(error){$('message').textContent=error.message;}
});
for(const [kind,symbol] of Object.entries(DATA.symbols)){const option=document.createElement('option');option.value=kind;option.textContent=symbol.label;$('symbol-kind').appendChild(option);}
render(); setMapView('plan');
'''

_STYLE = r'''
.manual-tools{padding:12px 20px;border-bottom:1px solid #dce4df}.manual-tools>button{margin:6px 0}.manual-tools .actions{margin-top:5px}.manual-tools p{margin:7px 0 0}.edit-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}input{width:100%;padding:7px;border:1px solid #dce4df;border-radius:6px;font:inherit}#manual-editor .actions{margin:9px 0}.sidebar{overflow:auto!important}.selection{flex-shrink:0}.feature-list{min-height:110px!important}.map-surface [data-provenance=manual]{cursor:pointer}:root{color-scheme:light;--ink:#16352f;--muted:#65746f;--line:#dce4df;--green:#17634d;--pink:#b84270;--paper:#f5f7f3}*{box-sizing:border-box}body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:var(--ink);background:var(--paper)}button,select{font:inherit}button,select{border:1px solid var(--line);border-radius:8px;background:white;color:var(--ink);padding:9px 12px}button{cursor:pointer}button:hover{border-color:var(--green);background:#f2f7f3}button:disabled{opacity:.5;cursor:default}button:focus-visible,select:focus-visible{outline:3px solid #b84270;outline-offset:2px}.top{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:18px 24px;background:#fff;border-bottom:1px solid var(--line)}.brand{font-size:22px;font-weight:760;letter-spacing:.15em}.eyebrow{text-transform:uppercase;font-size:10px;letter-spacing:.16em;color:var(--muted)}.subtitle{font-size:12px;color:var(--muted);margin-top:3px}.actions{display:flex;gap:8px;flex-wrap:wrap}.primary{background:var(--green);color:#fff;border-color:var(--green)}.primary:hover{background:#114f3d;color:#fff}.workspace{display:grid;grid-template-columns:320px minmax(0,1fr);height:calc(100vh - 87px);min-height:540px}.sidebar{background:#fff;display:flex;flex-direction:column;border-right:1px solid var(--line);overflow:hidden}.summary{padding:20px;border-bottom:1px solid var(--line)}.progress-heading{display:flex;justify-content:space-between;font-weight:650}.progress-heading strong{font-size:20px}progress{width:100%;height:6px;border:0;appearance:none;display:block;margin:11px 0}progress::-webkit-progress-bar{background:#e9ede9;border-radius:5px}progress::-webkit-progress-value{background:var(--green);border-radius:5px}progress::-moz-progress-bar{background:var(--green)}.muted{font-size:12px;color:var(--muted)}.filters{padding:14px 20px;display:grid;grid-template-columns:1fr 1fr;gap:8px}label span{font-size:11px;color:var(--muted);display:block;margin-bottom:4px}select{width:100%;padding:8px 6px;font-size:12px}.list-header{padding:0 20px 7px;display:flex;justify-content:space-between;align-items:center}.list-header button{font-size:12px;padding:5px 9px}.feature-list{list-style:none;margin:0;padding:0 10px 10px;overflow:auto;flex:1;min-height:80px}.feature-row{width:100%;display:flex;gap:9px;align-items:center;text-align:left;padding:10px 8px;border:1px solid transparent;border-radius:6px}.feature-row[aria-pressed=true]{background:#ecf4ef;border-color:#aac9b7}.feature-row strong{display:block;font-size:12px}.feature-row small{display:block;font-size:10px;color:var(--muted);max-width:160px;overflow:hidden;text-overflow:ellipsis}.row-status{margin-left:auto;font-size:9px;color:var(--muted)}.dot{width:7px;height:7px;border-radius:50%;background:#99a4a0;flex-shrink:0}.dot.accepted{background:var(--green)}.dot.rejected{background:var(--pink)}.selection{padding:18px 20px;border-top:1px solid var(--line);background:#fafcf9}.selection h2{font-size:16px;margin:4px 0}.selected-meta{display:flex;justify-content:space-between;gap:8px;margin-bottom:12px}.selected-meta code{font-size:10px;overflow-wrap:anywhere}.status-tag{font-size:10px;color:var(--muted)}.decision-buttons{display:flex;gap:6px;flex-wrap:wrap}.decision-buttons button{font-size:12px;padding:8px 10px}.decision-buttons [aria-pressed=true]{box-shadow:inset 0 0 0 1px currentColor}.reject{color:var(--pink)}.map-pane{display:flex;flex-direction:column;min-width:0;overflow:hidden}.map-toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:11px 20px;border-bottom:1px solid var(--line);background:#f8faf6}.map-toolbar button{padding:5px 10px}.map-toolbar strong{font-size:12px}.zoom{display:flex;align-items:center;gap:6px}.zoom output{font-size:11px;min-width:39px;text-align:center}.viewport{overflow:auto;flex:1;padding:24px;scroll-behavior:smooth}.map-surface{background:white;box-shadow:0 3px 24px #17352f0c;min-width:260px}.map-surface svg{display:block;width:100%;height:auto;max-width:none}.map-surface [data-review-id]{cursor:pointer;pointer-events:all}.map-surface [data-decision=accepted]{stroke:#17634d}.map-surface [data-decision=rejected]{opacity:.23;stroke:#b84270}.map-surface .review-selected{stroke:#c03b75!important;filter:drop-shadow(0 0 2px #c03b75aa);opacity:1!important}.map-foot{padding:9px 20px;background:white;border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:15px;font-size:11px;color:var(--muted)}#message{min-height:1.45em}#empty-list{padding:20px;color:var(--muted);font-size:12px}.local-note{max-width:450px}.kbd{font-size:11px;margin:12px 0 0;color:var(--muted)}.review-note{font-size:11px;color:var(--muted);margin:10px 0 0}@media(max-width:850px){.top{padding:14px;align-items:flex-start}.workspace{grid-template-columns:280px minmax(0,1fr)}.sidebar .summary,.selection{padding:14px}.map-toolbar,.map-foot{padding:10px}.viewport{padding:12px}.local-note{display:none}.actions button{font-size:12px;padding:7px}}@media(max-width:620px){.top{display:block}.actions{margin-top:10px}.workspace{height:auto;min-height:0;display:flex;flex-direction:column-reverse}.map-pane{height:65vh;min-height:380px}.sidebar{height:520px;border-top:1px solid var(--line)}.map-toolbar .muted{display:none}.map-foot{display:block}.feature-list{min-height:120px}}
'''


def write_review_html(path, svg_text, feature_data, manifest_summary):
    """Write a dependency-free review page for an already anonymized draft SVG.

    Candidate IDs must identify complete SVG groups, including associated ticks
    and holes. Non-candidate map layers are preserved. The manifest is whitelisted:
    paths, titles, warnings and private source names are never embedded. Config is
    retained as provenance but not rendered in the UI. Opening the page performs
    no network requests or automatic saves/downloads.
    """
    ids = _safe_svg(svg_text)
    if not isinstance(feature_data, dict) or not isinstance(feature_data.get('features'), list):
        raise ValueError('feature_data must contain a features list')
    features = []
    seen = set()
    for feature in feature_data['features']:
        if not isinstance(feature, dict):
            raise ValueError('Each feature must be an object')
        identity, kind = feature.get('id'), feature.get('kind')
        if not isinstance(identity, str) or not _ID.fullmatch(identity) or identity in seen:
            raise ValueError('Feature IDs must be unique, valid identifiers')
        if identity not in ids or ids[identity].tag != f'{{{SVG_NS}}}g':
            raise ValueError('Each candidate ID must identify a complete SVG group')
        if not isinstance(kind, str) or not kind or len(kind) > 120:
            raise ValueError('Each feature requires a short kind label')
        seen.add(identity)
        features.append({'id': identity, 'kind': kind})
    # A candidate must not contain another candidate: removing a rejected parent
    # must not silently remove an independently accepted feature.
    for identity in seen:
        if any(node.get('id') in seen for node in list(ids[identity].iter())[1:]):
            raise ValueError('Candidate groups must not contain other candidates')
    if not isinstance(manifest_summary, dict):
        raise ValueError('manifest_summary must be an object')
    source_sha = manifest_summary.get('source_sha256')
    config = manifest_summary.get('config')
    if not isinstance(source_sha, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', source_sha):
        raise ValueError('A full source SHA-256 is required for traceable review')
    if not isinstance(config, dict):
        raise ValueError('The generating configuration is required for traceable review')
    canonical_config = _canonical(config)
    context = plan_context(svg_text)
    manual_layer = 'terra-manual-annotations'
    while manual_layer in ids:
        manual_layer += '-new'
    data = {'plan': context, 'plan_layer_id': manual_layer, 'svg_ids': list(ids),
            'symbols': symbol_library(), 'source_sha256': source_sha.lower(), 'draft_sha256': _digest(svg_text),
            'features_sha256': _digest(_canonical(feature_data)),
            'config_sha256': _digest(canonical_config),
            'config': json.loads(canonical_config), 'features': features,
            'svg_base64': base64.b64encode(svg_text.encode('utf-8')).decode('ascii')}
    payload = _canonical(data).replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    html = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>Terra · Local map review</title><style>''' + _STYLE + '''</style></head><body>
<header class="top"><div><div class="eyebrow">LOCAL MAP REVIEW</div><div class="brand">TERRA</div><div class="subtitle">Your scan. Your cartographic decisions.</div></div>
<div class="actions"><button id="load-json" type="button">Load review</button><button id="save-json" type="button">Download review JSON</button><button id="export-svg" class="primary" type="button">Export reviewed SVG</button></div></header>
<main class="workspace"><aside class="sidebar" aria-label="Candidate review">
<div class="summary"><div class="progress-heading"><span>Review progress</span><strong id="count">0 / 0</strong></div><progress id="progress" value="0" max="1" aria-label="Candidates reviewed"></progress><div id="counts" class="muted" aria-live="polite"></div></div>
<div class="manual-tools"><label><span>Add to plan</span><select id="symbol-kind"></select></label><button id="add-symbol" type="button">Place symbol</button><button id="placement-cancel" type="button" hidden>Cancel</button><div class="actions"><button id="undo" type="button">Undo</button><button id="redo" type="button">Redo</button></div><p class="muted">Manual marks need your knowledge of the cave. Size is a drawing size, not a measured dimension.</p></div>
<div class="filters"><label><span>Candidate type</span><select id="kind"><option value="">All types</option></select></label><label><span>Decision</span><select id="status-filter"><option value="">All decisions</option><option value="unreviewed">Unreviewed</option><option value="accepted">Accepted</option><option value="rejected">Rejected</option></select></label></div>
<div class="list-header"><span id="shown" class="muted"></span><div><button id="previous" type="button" aria-label="Previous candidate">↑</button> <button id="next" type="button" aria-label="Next candidate">↓</button></div></div>
<ul id="features" class="feature-list" aria-label="Candidates"></ul><p id="empty-list" hidden>No candidates match this filter. Profile and sections are available in the map.</p>
<section class="selection" aria-labelledby="selected-title"><div class="eyebrow" id="selected-origin">DETECTED CANDIDATE</div><h2 id="selected-title"></h2><div class="selected-meta"><code id="selected-id"></code><span id="selected-status" class="status-tag"></span></div>
<div id="manual-editor" hidden><div class="edit-grid"><label><span>Drawing size (model units)</span><input id="annotation-size" type="number" min="0.02" max="20" step="0.05"></label><label><span>Rotation (degrees)</span><input id="annotation-rotation" type="number" min="-180" max="180" step="5"></label></div><label id="annotation-text-row"><span>Label text</span><input id="annotation-text" type="text" maxlength="200"></label><div class="actions"><button id="apply-annotation" type="button">Apply</button><button id="move-annotation" type="button">Move</button><button id="delete-annotation" type="button">Delete</button></div></div>
<div class="decision-buttons"><button type="button" data-set-status="accepted">Accept</button><button type="button" data-set-status="rejected" class="reject">Reject</button><button type="button" data-set-status="unreviewed">Reset decision</button></div><p class="kbd">Keys: A accept · R reject · U reset · ↑ ↓ move</p><p class="review-note">These are your draft decisions. Accepting a feature does not validate its accuracy.</p></section></aside>
<section class="map-pane" aria-label="Editable draft preview"><div class="map-toolbar"><div class="view-buttons" role="group" aria-label="Map view"><button type="button" data-map-view="plan">Plan</button><button type="button" data-map-view="profile">Profile</button><button type="button" data-map-view="sections">Sections</button><button type="button" data-map-view="sheet">Full sheet</button></div><div class="zoom"><button id="locate" type="button">Find selected</button><button id="zoom-out" type="button" aria-label="Zoom out">−</button><output id="zoom-value">100%</output><button id="zoom-in" type="button" aria-label="Zoom in">+</button><button id="fit" type="button">Fit width</button></div></div>
<div class="viewport"><div id="map" class="map-surface"></div></div><footer class="map-foot"><div><div id="message" role="status" aria-live="polite">Unreviewed candidates remain in the exported SVG.</div><div id="save-state"></div></div><div class="local-note">Offline · Source <code id="source"></code><br>Source geometry and scale preserved · Manual annotations remain separate.</div></footer></section></main>
<input id="review-file" type="file" accept="application/json,.json" hidden>
<script id="review-data" type="application/json">''' + payload + '''</script>
<script>"use strict";
const DATA = JSON.parse(document.getElementById('review-data').textContent);
''' + _REVIEW_LOGIC + _APP + '''</script></body></html>'''
    Path(path).write_text(html, encoding='utf-8')
