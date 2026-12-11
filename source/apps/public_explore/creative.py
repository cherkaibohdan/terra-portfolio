"""Square SVG image ad drawn from a reviewed campaign brief.

Fixed shapes plus the brief's offer, message and call to action. Not AI output.
No fonts, images, scripts, links, filters or gradients, so a browser can rasterise
it through a canvas. Nothing here can measure the font that will render the text,
so widths are estimated from Arial Bold metrics with a safety margin and text is
wrapped and shrunk to fit, never truncated.
"""
import hashlib
import re
import unicodedata
from collections.abc import Mapping
from xml.sax.saxutils import escape

CREATIVE_VERSION = 1
SIZE = 1200
MARGIN = 80
WIDTH = SIZE - 2 * MARGIN
# Must match marketing.DISCLOSURE; copied so this module needs only the standard library.
DISCLOSURE = 'Terra is a free beta. There is no payment or order.'
FIELDS = {'offer': ('Offer', 120), 'message': ('Message', 300), 'cta': ('Call to action', 80)}
URL_LIMIT = 1000
FONT = 'Arial, Helvetica, Liberation Sans, sans-serif'
BLUE, INK, BODY, MUTED, FAINT, PAPER, WALL = '#245d91', '#1f2a35', '#3b4752', '#5b6670', '#8a949e', '#fbfaf7', '#c3d1de'
TEXT_TOP, TEXT_TOP_SKETCH, TEXT_BOTTOM, FOOTER_RULE = 170, 436, 1056, 1088
ZWJ = 0x200D
# Line/paragraph separators, plus bidi embeddings, overrides and isolates that could reorder the ad.
REJECTED = {0x2028, 0x2029, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069, 0xFFFE, 0xFFFF}

# Helvetica/Arial Bold advance widths (1/1000 em) for ASCII 32..126. Bold is used for
# all text so regular-weight estimates err wide.
_ASCII = (
    [278, 333, 474, 556, 556, 889, 722, 278, 333, 333, 389, 584, 278, 333, 278, 278]
    + [556] * 10
    + [333, 333, 584, 584, 584, 611, 975]
    + [722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611]
    + [333, 278, 333, 584, 556, 333]
    + [556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500]
    + [389, 280, 389, 584]
)
assert len(_ASCII) == 95
# Margins for fallback fonts that are wider than Arial (DejaVu Sans is the usual one).
BOLD_SAFETY, REGULAR_SAFETY = 1.25, 1.12


def _zero(c):
    """Characters that attach to the previous one instead of advancing."""
    o = ord(c)
    return bool(unicodedata.combining(c)) or unicodedata.category(c) in ('Mn', 'Me') or o == ZWJ \
        or 0xFE00 <= o <= 0xFE0F or 0x1F3FB <= o <= 0x1F3FF


def _em(text, bold):
    total = 0.0
    for c in text:
        o = ord(c)
        if 32 <= o < 127: total += _ASCII[o - 32] / 1000
        elif _zero(c): continue
        elif unicodedata.east_asian_width(c) in ('W', 'F'): total += 1.1  # CJK, most emoji
        else: total += 1.0
    return total * (BOLD_SAFETY if bold else REGULAR_SAFETY)


def _clusters(word):
    """Characters with their accents and emoji joiners, so splits never separate them."""
    out = []
    for c in word:
        if out and (_zero(c) or ord(out[-1][-1]) == ZWJ): out[-1] += c
        else: out.append(c)
    return out


def _pack(pieces, limit, size, sep, bold):
    """Greedy line fill. A piece wider than a line is split between characters."""
    limit_em, sep_em = limit / size, _em(sep, bold)
    lines, line, used = [], '', 0.0
    for piece in pieces:
        width = _em(piece, bold)
        if line and used + sep_em + width <= limit_em:
            line, used = line + sep + piece, used + sep_em + width
            continue
        if line: lines.append(line); line, used = '', 0.0
        for cluster in _clusters(piece):
            width = _em(cluster, bold)
            if line and used + width > limit_em:
                lines.append(line); line, used = '', 0.0
            line, used = line + cluster, used + width
    if line: lines.append(line)
    return lines


def _words(text): return re.split(' +', text)


def _url_pieces(url):
    # Break after URL punctuation where possible; the pieces concatenate back to the URL.
    return re.findall(r'[^/?&=#.\-_~]*[/?&=#.\-_~]|[^/?&=#.\-_~]+', url)


def _n(value):
    text = f'{value:.2f}'.rstrip('0').rstrip('.')
    return '0' if text in ('', '-0') else text


def _height(lines, size, leading): return (lines - 1) * size * leading + 1.2 * size


def _text(lines, x, top, size, leading, fill, cls, bold=False, anchor=''):
    base = top + 0.95 * size
    spans = ''.join(f'<tspan x="{_n(x)}" y="{_n(base + i * size * leading)}">{escape(line)}</tspan>' for i, line in enumerate(lines))
    weight = ' font-weight="bold"' if bold else ''
    anchor = f' text-anchor="{anchor}"' if anchor else ''
    return f'<text class="{cls}" font-size="{_n(size)}" fill="{fill}"{weight}{anchor}>{spans}</text>'


def _clean(value, label, limit):
    raw = value if isinstance(value, str) else ''
    value = value.strip() if isinstance(value, str) else ''
    if not value or len(value) > limit: raise ValueError(f'{label}: required, up to {limit} characters')
    stacked = 0
    for c in raw:
        o = ord(c)
        # C0/C1 controls and lone surrogates are invalid in XML or would break the layout.
        if o < 32 or 127 <= o < 160 or 0xD800 <= o < 0xE000 or o in REJECTED:
            raise ValueError(f'{label}: remove control, direction or invalid characters')
        stacked = stacked + 1 if _zero(c) else 0
        if stacked > 4: raise ValueError(f'{label}: too many stacked marks on one character')
    return value


BADGE_SIZE = 26
BADGE_W = _em('Free beta', True) * BADGE_SIZE + 44
HEADER = (
    f'<rect width="{SIZE}" height="{SIZE}" fill="{PAPER}"/>'
    f'<text class="ad-brand" x="{MARGIN}" y="124" font-size="52" font-weight="bold" fill="{BLUE}">Terra</text>'
    f'<rect x="{_n(SIZE - MARGIN - BADGE_W)}" y="86" width="{_n(BADGE_W)}" height="46" rx="23" fill="none" stroke="{BLUE}" stroke-width="2.5"/>'
    + _text(['Free beta'], SIZE - MARGIN - BADGE_W / 2, 118 - 0.95 * BADGE_SIZE, BADGE_SIZE, 1, BLUE, 'ad-badge', True, 'middle')
)
# Schematic passage: entrance, waypoint, exit. Not a measured route.
SKETCH = (
    f'<g class="ad-sketch" fill="none" stroke-linecap="round">'
    f'<path d="M150 296C300 296 360 205 560 205S860 262 1050 266" stroke="{WALL}" stroke-width="4"/>'
    f'<path d="M150 364C300 364 360 285 560 285S860 338 1050 334" stroke="{WALL}" stroke-width="4"/>'
    f'<path d="M120 330C300 330 360 245 560 245S860 300 1080 300" stroke="{BLUE}" stroke-width="4" stroke-dasharray="2 14"/>'
    f'</g>'
    f'<circle cx="120" cy="330" r="13" fill="{PAPER}" stroke="{BLUE}" stroke-width="4"/>'
    f'<circle cx="560" cy="245" r="9" fill="{BLUE}"/>'
    f'<circle cx="1080" cy="300" r="13" fill="{PAPER}" stroke="{BLUE}" stroke-width="4"/>'
    f'<circle cx="1080" cy="300" r="4" fill="{BLUE}"/>'
    f'<text class="ad-sketch-label" x="100" y="400" font-size="22" fill="{MUTED}">Entrance</text>'
    f'<text class="ad-sketch-label" x="560" y="186" font-size="22" fill="{MUTED}" text-anchor="middle">Waypoint</text>'
    f'<text class="ad-sketch-label" x="1080" y="356" font-size="22" fill="{MUTED}" text-anchor="middle">Exit</text>'
    f'<text class="ad-sketch-note" x="1120" y="404" font-size="18" fill="{FAINT}" text-anchor="end">Illustrative sketch</text>'
)
FOOTER = (
    f'<line x1="{MARGIN}" y1="{FOOTER_RULE}" x2="{SIZE - MARGIN}" y2="{FOOTER_RULE}" stroke="#dcd9d0" stroke-width="2"/>'
    + _text([DISCLOSURE], MARGIN, 1136 - 0.95 * 24, 24, 1, MUTED, 'ad-disclosure')
)


def _steps(low): return [round(1 - i * 0.05, 2) for i in range(int(round((1 - low) / 0.05)) + 1)]


# Preference order: keep the sketch and large text; shrink the URL label before the
# main text; drop the sketch before going small; tiny URL sizes only as a last resort.
PLANS = [(True, _steps(0.8), (26, 22, 18)), (False, _steps(0.5), (26, 22, 18)), (False, _steps(0.5), (15, 12))]


def _layout(offer, message, cta, url, sketch, scale, url_size):
    head, body, button, padx, pady = 72 * scale, 38 * scale, 36 * scale, 34 * scale, 22 * scale
    offer_lines = _pack(_words(offer), WIDTH, head, ' ', True)
    message_lines = _pack(_words(message), WIDTH, body, ' ', False)
    cta_lines = _pack(_words(cta), WIDTH - 2 * padx, button, ' ', True)
    url_lines = _pack(_url_pieces(url), WIDTH, url_size, '', False)
    button_h = _height(len(cta_lines), button, 1.2) + 2 * pady
    gaps = (30 * scale, 48 * scale, 22 * scale)
    total = _height(len(offer_lines), head, 1.18) + _height(len(message_lines), body, 1.35) + button_h \
        + _height(len(url_lines), url_size, 1.3) + sum(gaps)
    top = TEXT_TOP_SKETCH if sketch else TEXT_TOP
    free = TEXT_BOTTOM - top - total
    if free < 0: return None
    y = top + free / 2
    parts = [SKETCH] if sketch else []
    parts.append(_text(offer_lines, MARGIN, y, head, 1.18, INK, 'ad-offer', True))
    y += _height(len(offer_lines), head, 1.18) + gaps[0]
    parts.append(_text(message_lines, MARGIN, y, body, 1.35, BODY, 'ad-message'))
    y += _height(len(message_lines), body, 1.35) + gaps[1]
    button_w = min(WIDTH, max(_em(line, True) for line in cta_lines) * button + 2 * padx)
    parts.append(f'<rect class="ad-button" x="{MARGIN}" y="{_n(y)}" width="{_n(button_w)}" height="{_n(button_h)}" rx="{_n(12 * scale)}" fill="{BLUE}"/>')
    parts.append(_text(cta_lines, MARGIN + button_w / 2, y + pady, button, 1.2, '#ffffff', 'ad-cta', True, 'middle'))
    y += button_h + gaps[2]
    parts.append(_text(url_lines, MARGIN, y, url_size, 1.3, BLUE, 'ad-url'))
    return ''.join(parts)


def visual_ad(brief, public_url):
    """Deterministic 1200x1200 SVG ad. Only offer, message, cta and the URL are shown."""
    if not isinstance(brief, Mapping): raise ValueError('Brief: expected campaign fields')
    offer, message, cta = (_clean(brief.get(key), label, limit) for key, (label, limit) in FIELDS.items())
    url = _clean(public_url, 'Public URL', URL_LIMIT)
    if any(c.isspace() for c in url): raise ValueError('Public URL: remove spaces')
    body = next((b for sketch, scales, url_sizes in PLANS for scale in scales for size in url_sizes
                 if (b := _layout(offer, message, cta, url, sketch, scale, size))), None)
    if body is None: raise ValueError('Ad text is too long to fit a 1200x1200 image')
    alt = f'Terra free beta ad: {offer}. Call to action: {cta}.'
    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SIZE}" height="{SIZE}" viewBox="0 0 {SIZE} {SIZE}" role="img" font-family="{FONT}">'
        f'<title>{escape(alt)}</title><desc>{escape(f"{message} {cta}: {url}")}</desc>'
        + HEADER + body + FOOTER + '</svg>\n'
    )
    return {'format': 'svg', 'width': SIZE, 'height': SIZE, 'generator_version': CREATIVE_VERSION, 'svg': svg,
            'sha256': hashlib.sha256(svg.encode('utf-8')).hexdigest(), 'alt': alt}
