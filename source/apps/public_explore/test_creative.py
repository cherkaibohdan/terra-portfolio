import hashlib
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import creative
from creative import CREATIVE_VERSION, visual_ad

NS='{http://www.w3.org/2000/svg}'
URL='https://terra.example/join.html?campaign=club-beta'
BRIEF={'name':'Club beta','segment':'Caving club members','offer':'Free Terra beta','message':'Find public cave sites and keep private notes.','cta':'Create a free account','channel':'Club newsletter','details':''}
ALLOWED_TAGS={'svg','title','desc','g','rect','path','circle','line','text','tspan'}
# Invisible characters spelled by code point so the source stays readable.
ACUTE,ZWJ,LINE_FEED=chr(0x301),chr(0x200D),chr(10)
SHALOM=''.join(map(chr,[0x5E9,0x5DC,0x5D5,0x5DD]))

def parse(ad): return ET.fromstring(ad['svg'].encode('utf-8'))

def block(root,cls):
    [el]=[e for e in root.iter(NS+'text') if e.get('class')==cls]
    return el

def lines(root,cls): return [t.text or '' for t in block(root,cls).iter(NS+'tspan')]

def size(root,cls): return float(block(root,cls).get('font-size'))

def extent(root,cls):
    """Top and bottom of a text block, matching the layout's line-box model."""
    el=block(root,cls);s=float(el.get('font-size'));ys=[float(t.get('y')) for t in el.iter(NS+'tspan')]
    return ys[0]-0.95*s,ys[-1]+0.25*s

def button(root):
    [rect]=[e for e in root.iter(NS+'rect') if e.get('class')=='ad-button']
    return {k:float(rect.get(k)) for k in ('x','y','width','height')}

def has_sketch(root): return any(e.get('class')=='ad-sketch-note' for e in root.iter(NS+'text'))

def test_contract_hash_and_root():
    ad=visual_ad(BRIEF,URL)
    assert set(ad)=={'format','width','height','generator_version','svg','sha256','alt'}
    assert (ad['format'],ad['width'],ad['height'],ad['generator_version'])==('svg',1200,1200,CREATIVE_VERSION) and CREATIVE_VERSION==1
    assert ad['sha256']==hashlib.sha256(ad['svg'].encode('utf-8')).hexdigest()
    root=parse(ad)
    assert root.tag==NS+'svg' and root.get('width')=='1200' and root.get('height')=='1200' and root.get('viewBox')=='0 0 1200 1200'
    assert root.find(NS+'title').text==ad['alt'] and 'free beta' in ad['alt'].lower()
    assert '<' not in ad['alt'] and BRIEF['offer'] in ad['alt']

def test_exact_brief_text_disclosure_and_sketch_label():
    root=parse(visual_ad(BRIEF,URL))
    assert ' '.join(lines(root,'ad-offer'))==BRIEF['offer']
    assert ' '.join(lines(root,'ad-message'))==BRIEF['message']
    assert ' '.join(lines(root,'ad-cta'))==BRIEF['cta']
    assert ''.join(lines(root,'ad-url'))==URL
    assert lines(root,'ad-disclosure')==['Terra is a free beta. There is no payment or order.']
    assert lines(root,'ad-badge')==['Free beta'] and block(root,'ad-brand').text=='Terra'
    assert has_sketch(root) and block(root,'ad-sketch-note').text=='Illustrative sketch'

def test_disclosure_matches_campaign_materials():
    pytest.importorskip('fastapi')
    from marketing import DISCLOSURE
    assert creative.DISCLOSURE==DISCLOSURE

def test_user_text_is_escaped_and_unicode_exact():
    brief={**BRIEF,'offer':'Tom & Jerry <b>"beta"</b> ünïcode 洞窟 🙂',
           'message':"</text><script>alert('x')</script> ]]> &amp; café e"+ACUTE+' '+SHALOM,
           'cta':'Join → now <a href="https://evil.example">'}
    url='https://terra.example/join.html?campaign=a&x=<y>'
    ad=visual_ad(brief,url);root=parse(ad)
    assert ' '.join(lines(root,'ad-offer'))==brief['offer']
    assert ' '.join(lines(root,'ad-message'))==brief['message']
    assert ' '.join(lines(root,'ad-cta'))==brief['cta']
    assert ''.join(lines(root,'ad-url'))==url
    assert root.find(NS+'desc').text==f"{brief['message']} {brief['cta']}: {url}"
    for raw in ['<b>','<script','<a ']:
        assert raw not in ad['svg']
    assert '&amp;amp;' in ad['svg']

@pytest.mark.parametrize('brief,url',[
    (BRIEF,URL),
    ({**BRIEF,'offer':'<image href="https://x.example/a.png"/>','message':'onload=alert(1) javascript:alert(1) data:text/html,x url(https://x.example)','cta':'<foreignObject>'},'javascript:alert(1)'),
])
def test_no_external_resources_scripts_or_handlers(brief,url):
    root=parse(visual_ad(brief,url))
    for el in root.iter():
        assert el.tag.startswith(NS) and el.tag[len(NS):] in ALLOWED_TAGS,el.tag
        for name,value in el.attrib.items():
            local=name.split('}')[-1].lower()
            assert not local.startswith('on') and local not in {'href','src','style'},name
            for bad in ['url(','data:','javascript:','http']:
                assert bad not in value.lower(),(name,value)
    svg=visual_ad(BRIEF,URL)['svg']
    for bad in ['<!DOCTYPE','<!ENTITY','foreignObject','Gradient','<filter','<image','<style','<script','<a ','xlink','@import']:
        assert bad not in svg

def test_same_input_is_deterministic_and_internal_fields_do_not_appear():
    first=visual_ad(BRIEF,URL)
    assert first==visual_ad(dict(BRIEF),URL)
    internal={'name':'SECRET-NAME-41','segment':'SECRET-SEGMENT-7731','channel':'SECRET-CHANNEL-9','details':'SECRET-DETAILS-3','slug':'secret-slug'}
    changed=visual_ad({**BRIEF,**internal},URL)
    assert changed==first
    for value in internal.values():
        assert value not in changed['svg'] and value not in changed['alt']
    for value in [BRIEF['segment'],BRIEF['channel'],BRIEF['name']]:
        assert value not in first['svg']

@pytest.mark.parametrize('field',['offer','message','cta'])
def test_changing_public_content_changes_svg_and_hash(field):
    first=visual_ad(BRIEF,URL);second=visual_ad({**BRIEF,field:BRIEF[field]+' now'},URL)
    assert second['svg']!=first['svg'] and second['sha256']!=first['sha256']
    assert visual_ad(BRIEF,URL+'-2')['sha256']!=first['sha256']

CASES={
    'unbroken-wide':('W'*120,'W'*300,'W'*80,'https://'+'W'*992),
    'cjk':('洞'*120,'窟'*300,'探'*80,'https://terra.example/join.html?campaign='+'a'*958),
    'emoji':('🙂'*120,('👩'+ZWJ+'🔬')*100,'🧭'*80,'https://terra.example/'+'a/'*489),
    'long-words':(('Supercalifragilistic '*7)[:120].strip(),('Pneumonoultramicroscopicsilicovolcanoconiosis '*7)[:300].strip(),('Unbelievably-long-call-to-action '*3)[:80].strip(),'https://terra.example/join.html?campaign='+'x-'*479),
    'mixed':(' '.join(['MMMM']*24)[:120],' '.join(['ab']*100)[:300],'Go '*26+'Go','https://t.example/?'+'&'.join(['q=1']*245)),
    'accents':(('e'+ACUTE)*60,'Ш'*300,'Ä'*80,'https://terra.example/'+'%E6'*326),
}

@pytest.mark.parametrize('name',sorted(CASES))
def test_maximum_length_inputs_fit_without_overlap_or_truncation(name):
    offer,message,cta,url=CASES[name]
    assert len(offer)<=120 and len(message)<=300 and len(cta)<=80 and len(url)<=1000
    ad=visual_ad({**BRIEF,'offer':offer,'message':message,'cta':cta},url);root=parse(ad)
    squash=lambda s:s.replace(' ','')
    for cls,value in [('ad-offer',offer),('ad-message',message),('ad-cta',cta)]:
        assert squash(''.join(lines(root,cls)))==squash(value)
    assert ''.join(lines(root,'ad-url'))==url
    # Every line fits its box by the module's conservative width estimate.
    for cls,bold in [('ad-offer',True),('ad-message',False),('ad-url',False)]:
        for line in lines(root,cls): assert creative._em(line,bold)*size(root,cls)<=creative.WIDTH+1e-6,(cls,line)
    b=button(root)
    assert b['x']==creative.MARGIN and b['width']<=creative.WIDTH+1e-6
    for line in lines(root,'ad-cta'): assert creative._em(line,True)*size(root,'ad-cta')<=b['width']+1e-6
    # Blocks stack in order inside the text area, above the footer, with no overlap.
    top=creative.TEXT_TOP_SKETCH if has_sketch(root) else creative.TEXT_TOP
    cta_box=extent(root,'ad-cta')
    assert b['y']<=cta_box[0] and cta_box[1]<=b['y']+b['height']+1e-6
    edges=[top,*extent(root,'ad-offer'),*extent(root,'ad-message'),b['y'],b['y']+b['height'],*extent(root,'ad-url'),creative.TEXT_BOTTOM]
    # Coordinates are written with two decimals, so allow rounding slack only.
    assert all(a<=b+0.02 for a,b in zip(edges,edges[1:])),edges
    assert edges[-2]<creative.FOOTER_RULE
    assert size(root,'ad-offer')>=36 and size(root,'ad-message')>=19 and size(root,'ad-cta')>=18 and size(root,'ad-url')>=12

def test_typical_brief_stays_readable_at_400px_preview():
    root=parse(visual_ad(BRIEF,URL));px=lambda cls:size(root,cls)*400/1200
    assert px('ad-offer')>=20 and px('ad-message')>=12 and px('ad-cta')>=12
    assert px('ad-url')>=7 and px('ad-disclosure')>=8 and has_sketch(root)
    assert creative._em(creative.DISCLOSURE,False)*size(root,'ad-disclosure')<=creative.WIDTH

def test_long_text_drops_sketch_and_keeps_headline_size_floor():
    root=parse(visual_ad({**BRIEF,'offer':'O'*120,'message':'m '*150},URL))
    assert not has_sketch(root) and size(root,'ad-offer')>=36

@pytest.mark.parametrize('changes,url,match',[
    ({'offer':''},URL,'Offer'),
    ({'offer':'   '},URL,'Offer'),
    ({'offer':None},URL,'Offer'),
    ({'offer':7},URL,'Offer'),
    ({'offer':'o'*121},URL,'Offer'),
    ({'message':'m'*301},URL,'Message'),
    ({'cta':'c'*81},URL,'Call to action'),
    ({'offer':'bad'+chr(0)},URL,'control'),
    ({'message':'bell'+chr(7)},URL,'control'),
    ({'message':'line'+LINE_FEED+'break'},URL,'control'),
    ({'cta':'c1'+chr(0x85)},URL,'control'),
    ({'offer':'lone '+chr(0xD800)},URL,'invalid'),
    ({'offer':'non'+chr(0xFFFE)},URL,'invalid'),
    ({'offer':'flip '+chr(0x202E)+'gnp.exe'},URL,'direction'),
    ({'message':'para'+chr(0x2029)+'graph'},URL,'control'),
    ({'offer':'e'+ACUTE*5},URL,'stacked'),
    ({},'','Public URL'),
    ({},'https://x.example/a b','Public URL'),
    ({},'https://x.example/'+'a'*1000,'Public URL'),
    ({},None,'Public URL'),
])
def test_invalid_input_raises_clear_value_error(changes,url,match):
    with pytest.raises(ValueError,match=match): visual_ad({**BRIEF,**changes},url)

def test_brief_must_be_a_mapping():
    with pytest.raises(ValueError,match='Brief'): visual_ad([('offer','x')],URL)

def test_wrapping_helpers_preserve_text():
    link='https://terra.example/join.html?campaign=a-b_c&x=1#top'
    assert ''.join(creative._url_pieces(link))==link
    assert creative._pack(creative._words('one two  three'),creative.WIDTH,72,' ',True)==['one two three']
    split=creative._pack([('e'+ACUTE)*200],300,40,'',False)
    assert len(split)>1 and ''.join(split)==('e'+ACUTE)*200 and all(not line.startswith(ACUTE) for line in split)
