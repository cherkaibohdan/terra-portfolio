"""Manual edits are bound to the plan, inert, reversible and reproducible."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from cavemap.map_editing import plan_context, validate_annotations, validate_review
from test_draft_review import SVG, page, run_logic


def annotation(**changes):
    value = {'id': 'manual-test', 'kind': 'flow', 'x': 2., 'y': 1., 'rotation': 0., 'size': .6,
             'text': '', 'status': 'unreviewed', 'provenance': 'manual',
             'created_at': '2026-09-28T12:00:00Z', 'changed_at': '2026-09-28T12:00:00Z'}
    return value | changes


def test_bounds_follow_plan_geometry_and_shared_transform():
    context = plan_context(SVG)
    assert context == {'enabled': True, 'bounds': [-.5, -.5, 4.5, 2.5],
                       'transform': 'translate(30,200) scale(28,-28)', 'pixels_per_m': 28.}
    assert plan_context(SVG.replace('scale(28,-28)', 'scale(28,28)')) == {'enabled': False}
    assert plan_context(SVG.replace('id="walls"', 'id="profile2"')) == {'enabled': False}
    assert plan_context(SVG.replace('M 0,0 L 4,0 L 4,2', 'M 0,0 C 4,0 4,2 1,1')) == {'enabled': False}


@pytest.mark.parametrize('changes', [
    {'x': float('nan')}, {'y': float('inf')}, {'x': True}, {'x': 1000}, {'y': -1000},
    {'rotation': 181}, {'size': 0}, {'size': 21}, {'kind': 'station'},
    {'status': 'surveyed'}, {'provenance': 'automatic'}, {'id': '__proto__'},
    {'text': 'water?'} , {'kind': 'label', 'text': 'x'*201},
    {'created_at': '2026-02-30T12:00:00Z'}, {'changed_at': 'invalid'},
    {'kind': 'label', 'text': '\x00'}, {'geometry': '<script>'},
])
def test_untrusted_annotation_rejected(changes):
    with pytest.raises(ValueError):
        validate_annotations([annotation(**changes)], plan_context(SVG))


def test_annotation_duplicates_and_resource_limits():
    context = plan_context(SVG)
    for items in ([annotation(), annotation()], [annotation()] * 2001):
        with pytest.raises(ValueError):
            validate_annotations(items, context)
    with pytest.raises(ValueError):
        validate_annotations([annotation()], context, ['manual-test'])
    with pytest.raises(ValueError):
        validate_annotations([annotation()], {'enabled': False})
    value = annotation(kind='label', text='</text><script>danger</script>')
    result = validate_annotations([value], context)
    assert result[0]['text'] == value['text']
    result[0]['x'] = 0
    assert value['x'] == 2


def test_python_review_binding_and_legacy(tmp_path):
    _, _, binding = page(tmp_path)
    review = {key: deepcopy(binding[key]) for key in ('source_sha256','draft_sha256','features_sha256','config_sha256','config')}
    review.update(schema='terra-review-2', features=[dict(f, status='accepted', changed_at=None) for f in binding['features']], annotations=[annotation()])
    result = validate_review(review, binding, binding['plan'])
    assert not result['complete'] and result['annotations'] == [annotation()]
    result['annotations'][0]['status'] = 'rejected'
    assert review['annotations'][0]['status'] == 'unreviewed'
    with pytest.raises(ValueError):
        validate_review(review | {'draft_sha256': 'b'*64}, binding, binding['plan'])
    legacy = dict(review, schema='terra-review-1')
    del legacy['annotations']
    assert validate_review(legacy, binding, binding['plan'])['annotations'] == []


def test_js_manual_roundtrip_rejections_history_and_inverse_transform(tmp_path):
    _, _, data = page(tmp_path)
    run_logic(tmp_path, data, '''
const item=''' + json.dumps(annotation()) + ''';
const states=Object.fromEntries(DATA.features.map(f=>[f.id,'accepted']));
const review=makeReview(states,{},'start','now',[item]);
assert.equal(review.schema,'terra-review-2');assert.equal(review.complete,false);
assert.deepEqual(validateReview(review).annotations,[item]);
const legacy={...review,schema:'terra-review-1'};delete legacy.annotations;
assert.deepEqual(validateReview(legacy).annotations,[]);
for(const patch of [{x:NaN},{x:Infinity},{x:true},{y:200},{rotation:181},{size:21},{id:'__proto__'},{kind:'station'},
 {status:'certified'},{provenance:'detected'},{created_at:'2026-02-30T12:00:00Z'},{text:'not a label'},{geometry:'oops'}]){
 assert.throws(()=>validateAnnotations([{...item,...patch}]));
}
assert.throws(()=>validateAnnotations([item,item]),/duplicate/);
assert.throws(()=>validateAnnotations(Array(2001).fill(item)),/2,000/);
assert.throws(()=>validateReview({...review,annotations:null}));
const history=makeHistory(2), state={annotations:[item]};history.push(state);state.annotations[0].x=3;
let previous=history.undo(state);assert.equal(previous.annotations[0].x,2);
let restored=history.redo(previous);assert.equal(restored.annotations[0].x,3);
history.push(restored);assert.equal(history.canRedo,false);
// An arbitrary rotated/scaled/translated screen matrix, including view changes.
const matrix={a:0,b:56,c:56,d:0,e:300,f:100};
assert.deepEqual(modelPoint(matrix,356,212),{x:2,y:1});
assert.throws(()=>modelPoint({...matrix,a:0,b:0,c:0,d:0},1,2));
''')


def test_full_reviewer_dom_edit_save_load_and_export(tmp_path):
    """Run the production application against a real offline DOM, with only layout mocked.

    linkedom is optional test tooling; it is not included or needed by the app.
    A local installed copy may be specified through CAVEMAP_TEST_LINKEDOM.
    """
    node = shutil.which('node')
    library = os.environ.get('CAVEMAP_TEST_LINKEDOM', '/usr/local/lib/node_modules/openclaw/node_modules/linkedom')
    if not node or not Path(library, 'package.json').is_file():
        pytest.skip('Offline DOM test requires Node and a local linkedom installation')
    html, parsed, _ = page(tmp_path)
    code = r'''
const assert=require('node:assert/strict');
const {parseHTML,DOMParser}=require(LIBRARY);
const {document,window}=parseHTML(HTML);
const app=APP;
function matrix(a=1,b=0,c=0,d=1,e=0,f=0){return {a,b,c,d,e,f,inverse(){const q=a*d-b*c;return matrix(d/q,-b/q,-c/q,a/q,(c*f-d*e)/q,(b*e-a*f)/q)},multiply(o){return matrix(a*o.a+c*o.b,b*o.a+d*o.b,a*o.c+c*o.d,b*o.c+d*o.d,a*o.e+c*o.f+e,b*o.e+d*o.f+f)}};}
const proto=window.Element.prototype;
Object.defineProperty(proto,'viewBox',{get(){const [x,y,width,height]=(this.getAttribute('viewBox')||'0 0 800 500').split(' ').map(Number);return {baseVal:{x,y,width,height}}}});
Object.defineProperty(proto,'width',{get(){return {baseVal:{value:800}}}});
Object.defineProperty(proto,'height',{get(){return {baseVal:{value:500}}}});
proto.getBBox=function(){return {x:0,y:0,width:4,height:2}};
proto.getCTM=function(){const t=this.getAttribute('transform')||'';return t.startsWith('translate(30,200)')?matrix(28,0,0,-28,30,200):matrix()};
proto.getScreenCTM=function(){return this.getCTM()};
proto.createSVGPoint=function(){return {x:0,y:0,matrixTransform(m){return {x:m.a*this.x+m.c*this.y+m.e,y:m.b*this.x+m.d*this.y+m.f}}}};
proto.scrollIntoView=function(){};
const storage=[];
const URLmock={createObjectURL(blob){storage.push(blob);return 'blob:local'},revokeObjectURL(){}};
const serializer=class {serializeToString(element){return element.toString()}};
// Browser-global semantics, actual app closures and actual DOM event listeners.
const context={document,window,DOMParser,TextDecoder,Uint8Array,atob,Blob,URL:URLmock,XMLSerializer:serializer,setTimeout:fn=>fn(),console};
const vm=require('node:vm');vm.createContext(context);vm.runInContext(app,context);
const $=id=>document.getElementById(id);
const click=id=>$(id).dispatchEvent(new window.Event('click',{bubbles:true}));
const mapClick=(x,y)=>{const event=new window.Event('click',{bubbles:true});event.clientX=x;event.clientY=y;document.querySelector('#map svg').dispatchEvent(event)};
const state=()=>JSON.parse(vm.runInContext('JSON.stringify(currentReview())',context));
const fireChange=async id=>{const event=new window.Event('change');$(id).dispatchEvent(event);await new Promise(resolve=>setImmediate(resolve));};
(async()=>{
 // Linkedom select.value is read-only; defining it emulates browser user input.
 Object.defineProperty($('symbol-kind'),'value',{value:'flow',writable:true,configurable:true});
 click('add-symbol');mapClick(86,172); // model (2,1), screen Y is inverted.
 assert.equal(state().annotations.length,1);assert.equal(state().annotations[0].x,2);assert.equal(state().annotations[0].y,1);
 assert.match($('counts').textContent,/2 detected candidates · 1 manual/);
 click('move-annotation');mapClick(114,158);assert.equal(state().annotations[0].x,3);assert.equal(state().annotations[0].y,1.5);
 $('annotation-rotation').value='90';$('annotation-size').value='1.2';click('apply-annotation');assert.equal(state().annotations[0].rotation,90);
 click('undo');assert.equal(state().annotations[0].rotation,0);click('redo');assert.equal(state().annotations[0].rotation,90);
 const beforeInvalid=JSON.stringify(state().annotations);$('annotation-size').value='99';click('apply-annotation');assert.equal(JSON.stringify(state().annotations),beforeInvalid);
 document.querySelector('[data-set-status="accepted"]').dispatchEvent(new window.Event('click'));assert.equal(state().annotations[0].status,'accepted');
 const saved=state();click('save-json');assert.equal(JSON.parse(await storage.at(-1).text()).annotations[0].status,'accepted');
 click('delete-annotation');assert.equal(state().annotations.length,0);click('undo');assert.equal(state().annotations.length,1);
 // A failed import cannot erase edits or change history. A matching import is undoable.
 const input=$('review-file');input.files=[{size:100,text:async()=>JSON.stringify({...saved,draft_sha256:'wrong'})}];await fireChange('review-file');assert.equal(state().annotations.length,1);
 click('delete-annotation');input.files=[{size:100,text:async()=>JSON.stringify(saved)}];await fireChange('review-file');assert.deepEqual(state().annotations,saved.annotations);
 click('undo');assert.equal(state().annotations.length,0);click('redo');assert.equal(state().annotations.length,1);
 // Text is an inert text node in the exported SVG, including XML delimiters.
 $('symbol-kind').value='label';click('add-symbol');mapClick(58,186);$('annotation-text').value='<script>alert(1)</script>';click('apply-annotation');
 click('export-svg');const exported=await storage.at(-1).text();
 assert.ok(exported.includes('data-provenance="manual"'));assert.ok(exported.includes('rotate(90)'));assert.ok(exported.includes('terra-review-2'));
 assert.ok(exported.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));assert.ok(!exported.includes('<script>alert'));
 assert.ok(exported.includes('id="profile"'));assert.ok(exported.includes('id="sections"'));assert.ok(exported.includes('translate(30,200) scale(28,-28)'));
 // Profile view cannot receive a pending plan annotation.
 $('symbol-kind').value='flow';click('add-symbol');document.querySelector('[data-map-view="profile"]').dispatchEvent(new window.Event('click'));mapClick(86,172);assert.equal(state().annotations.length,2);
 // Reject manual feature: JSON retained, geometry omitted on export.
 document.querySelector('[data-set-status="rejected"]').dispatchEvent(new window.Event('click'));const rejected=state().annotations.find(a=>a.status==='rejected').id;
 click('export-svg');const rejectedSvg=await storage.at(-1).text();assert.ok(!rejectedSvg.includes('id="'+rejected+'"'));assert.ok(rejectedSvg.includes('data-rejected-count="1"'));
 console.log('reviewer DOM workflow passed');
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    script = tmp_path / 'dom.cjs'
    script.write_text('const LIBRARY=' + json.dumps(library) + ';const HTML=' + json.dumps(html) + ';const APP=' + json.dumps(parsed.scripts[1]['text']) + ';\n' + code)
    result = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_export_bound_review_preserves_geometry_scale_and_keeps_edits_inert(tmp_path):
    import xml.etree.ElementTree as ET
    from cavemap.map_editing import export_reviewed_svg, annotation_sheet_bounds
    from test_draft_review import inputs

    # Non-1:1 physical sizing must preserve units per model length when sheet expands.
    source = SVG.replace('width="800" height="500"', 'width="400" height="250"')
    _, _, binding = page(tmp_path, svg=source)
    review = {key: deepcopy(binding[key]) for key in ('source_sha256','draft_sha256','features_sha256','config_sha256','config')}
    annotations = [annotation(id='manual-flow', x=-.5, size=20, rotation=135, status='accepted'),
                   annotation(id='manual-label', kind='label', text='<script>& a label', x=4.5, size=20, status='accepted'),
                   annotation(id='manual-rejected', kind='boulder', status='rejected')]
    review.update(schema='terra-review-2', features=[dict(f, status='rejected' if f['kind']=='breakdown' else 'accepted', changed_at=None) for f in binding['features']], annotations=annotations)
    features, manifest = inputs()
    exported = export_reviewed_svg(source, features, manifest, review)
    root = ET.fromstring(exported)
    ids = {n.get('id'): n for n in root.iter() if n.get('id')}
    old_ids = {n.get('id'): n for n in ET.fromstring(source).iter() if n.get('id')}
    assert 'manual-rejected' not in ids and 'breakdown-def' not in ids
    assert ids['manual-flow'].get('data-review-status') == 'accepted'
    assert ids['manual-flow'].get('data-provenance') == 'manual'
    for identity in ('walls', 'profile', 'sections'):
        assert ET.tostring(ids[identity]) == ET.tostring(old_ids[identity])
    assert not list(root.iter('{http://www.w3.org/2000/svg}script'))
    text_nodes = [n.text for n in root.iter('{http://www.w3.org/2000/svg}text')]
    assert '<script>& a label' in text_nodes
    box = list(map(float, root.get('viewBox').split()))
    expected = annotation_sheet_bounds(annotations, binding['plan'], [0,0,800,500])
    assert box == pytest.approx(expected)
    assert box[0] < 0 and box[2] > 800
    assert float(root.get('width')) / box[2] == pytest.approx(.5)
    assert float(root.get('height')) / box[3] == pytest.approx(.5)
    metadata = root.find('{http://www.w3.org/2000/svg}metadata')
    saved = json.loads(metadata.text)
    assert len(saved['annotations']) == 3
    assert next(a for a in saved['annotations'] if a['id']=='manual-rejected')['status']=='rejected'
    with pytest.raises(ValueError, match='does not match'):
        export_reviewed_svg(source.replace('L 4,2', 'L 5,2'), features, manifest, review)


@pytest.mark.parametrize('text', ['', ' \t\n', '\ud800', '\ufffe', '\uffff'])
def test_label_requires_visible_xml_legal_text(text, tmp_path):
    with pytest.raises(ValueError):
        validate_annotations([annotation(kind='label', text=text)], plan_context(SVG))
    _, _, data = page(tmp_path)
    run_logic(tmp_path, data, 'assert.throws(()=>validateAnnotations(['+json.dumps(annotation(kind='label', text=text))+']));')


def test_huge_integer_rejected_as_value_error():
    with pytest.raises(ValueError):
        validate_annotations([annotation(x=10**400)], plan_context(SVG))
