"""Render a private, offline gallery of fitted 2D footprint comparisons.

The caller supplies the results and review assets. ``render_comparison`` creates
the comparison PNGs and ``contact_sheet`` creates a visual index. Scores
are descriptive footprint agreement, never surveyed accuracy or a safety grade.
All assets must have relative paths inside the report directory. No network
resources are loaded. Import ``render_gallery`` or run::

    python scripts/render_cave_report.py results.json --outdir path/to/report
"""

from __future__ import annotations

import argparse
import html
import json
import math
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from urllib.parse import quote, urlsplit


def _text(value: Any) -> str:
    """Escape every caller-provided value, including attributes."""
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False)
    return html.escape(str(value if value is not None else ""), quote=True)


def _asset(value: Any) -> str:
    """Accept local relative asset paths, without remote or executable URLs."""
    value = str(value)
    parsed = urlsplit(value)
    path = PurePosixPath(value)
    if (
        not value
        or parsed.scheme
        or parsed.netloc
        or parsed.query
        or parsed.fragment
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in value
        or any(ord(char) < 32 for char in value)
    ):
        raise ValueError(f"Report asset must be a local relative path: {value!r}")
    return _text(quote(value, safe="/.-_~"))


def _number(value: Any, *, fraction: bool = False) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result) or result < 0:
        return None
    if fraction and result > 1:
        return None
    return result


def _score(metrics: Mapping[str, Any] | None) -> str:
    value = _number((metrics or {}).get("iou"), fraction=True)
    return f"{value * 100:.1f}<span class='score-unit'> / 100</span>" if value is not None else "Not scored"


def _metrics(metrics: Mapping[str, Any] | None) -> str:
    if not metrics:
        return ""
    cells = [f"<div class='metric primary'><dt>Footprint overlap · IoU</dt><dd>{_score(metrics)}</dd></div>"]
    for key, label, fraction in (
        ("precision", "Footprint precision", True),
        ("recall", "Footprint recall", True),
        ("f1", "Footprint F1", True),
        ("boundary_mean_m", "Mean fitted edge distance · nominal scale", False),
        ("boundary_p95_m", "95th-percentile fitted edge distance · nominal scale", False),
    ):
        value = _number(metrics.get(key), fraction=fraction)
        if value is None:
            continue
        formatted = f"{value * 100:.1f}%" if fraction else f"{value:.2f}<span class='metric-unit'> m</span>"
        cells.append(f"<div class='metric'><dt>{label}</dt><dd>{formatted}</dd></div>")
    return "<dl class='metrics'>" + "".join(cells) + "</dl>"


def _image_viewer(images: Mapping[str, Any] | None, identifier: str, label: str) -> str:
    images = images or {}
    choices = [(key, title) for key, title in (
        ("comparison", "Comparison"),
        ("plan", "2D map with features"),
        ("draft", "Software draft"),
        ("reference", "Reference map"),
        ("overlay", "Overlay"),
        ("reference_original", "Original reference crop"),
    ) if images.get(key)]
    if not choices:
        return "<p class='empty-state'>No comparison image is available for this view.</p>"
    first_key, first_title = choices[0]
    buttons = ""
    if len(choices) > 1:
        buttons = "<div class='image-controls' role='group' aria-label='Choose comparison image'>" + "".join(
            f"<button type='button' class='image-button{' selected' if key == first_key else ''}' "
            f"data-target='{identifier}' data-src='{_asset(images[key])}' "
            f"data-caption='{_text(title)}' data-label='{_text(label)}' "
            f"aria-pressed='{'true' if key == first_key else 'false'}'>{_text(title)}</button>"
            for key, title in choices
        ) + "</div>"
    return (
        "<div class='viewer'>" + buttons
        + f"<figure><a class='image-link' id='{identifier}-link' href='{_asset(images[first_key])}' "
        + "target='_blank' rel='noopener' title='Open image at full resolution'>"
        + f"<img id='{identifier}' src='{_asset(images[first_key])}' "
        + f"alt='{_text(label)} — {_text(first_title)}' loading='lazy'></a>"
        + f"<figcaption><span id='{identifier}-caption'>{_text(first_title)}</span>"
        + "<span>Open the image for full resolution</span></figcaption></figure></div>"
    )


def _notes(notes: list[Any] | None, *, class_name: str = "notes") -> str:
    if not notes:
        return ""
    return f"<ul class='{class_name}'>" + "".join(f"<li>{_text(note)}</li>" for note in notes) + "</ul>"


def _placements(placements: list[Mapping[str, Any]] | None) -> str:
    """Keep each independent scan fit visible without treating it as a grade."""
    if not placements:
        return ""
    rows = []
    for placement in placements:
        metrics = placement.get("metrics") or {}
        values = []
        for key in ("precision", "recall"):
            value = _number(metrics.get(key), fraction=True)
            values.append(f"{value * 100:.1f}%" if value is not None else "Not recorded")
        angle = _number((placement.get("pose") or {}).get("angle_deg"))
        rotation = f"{angle:.1f}°" if angle is not None else "Not recorded"
        label = placement.get("label") or placement.get("case") or "Scan"
        rows.append(
            f"<tr><th scope='row'>{_text(label)}</th><td>{_score(metrics)}</td>"
            f"<td>{values[0]}</td><td>{values[1]}</td><td>{rotation}</td></tr>"
        )
    return (
        "<section class='placements'><h3>Independently fitted scans</h3>"
        "<p>Each scan is fitted independently to this reference view. Separate fits do not establish alignment between scans.</p>"
        "<div class='table-wrap'><table><thead><tr><th scope='col'>Scan</th>"
        "<th scope='col'>Overlap · IoU</th><th scope='col'>Precision</th>"
        "<th scope='col'>Recall</th><th scope='col'>Rotation</th></tr></thead><tbody>"
        + "".join(rows) + "</tbody></table></div></section>"
    )


def render_gallery(results: Mapping[str, Any], outdir: str | Path) -> Path:
    """Write ``index.html`` and return its path; never mutate supplied results.

    ``iou``, ``precision``, ``recall`` and ``f1`` must be fractions in [0, 1].
    Missing metrics are shown as unscored rather than zero. A cave with several
    views retains each view's score without inventing a combined average.
    """
    caves = results.get("caves", [])
    title = results.get("title", "Cave map review")
    rows: list[str] = []
    sections: list[str] = []
    nav: list[str] = []
    for index, cave in enumerate(caves, start=1):
        anchor = f"cave-{index}"
        name = cave.get("name") or cave.get("id") or f"Map {index}"
        metrics = cave.get("metrics")
        views = cave.get("views") or []
        nav.append(f"<a href='#{anchor}'><span>{index:02}</span>{_text(name)}</a>")
        if metrics:
            summary_score = _score(metrics)
        elif views:
            summary_score = "<div class='view-scores'>" + "".join(
                f"<div><span>{_text(view.get('label', 'View'))}</span><strong>{_score(view.get('metrics'))}</strong></div>"
                for view in views
            ) + "</div>"
        else:
            summary_score = "Not scored"
        rows.append(
            f"<tr><th scope='row'><a href='#{anchor}'><span class='row-number'>{index:02}</span>{_text(name)}</a></th>"
            f"<td class='summary-score'>{summary_score}</td>"
            f"<td>{_text(cave.get('score_kind', 'Fitted footprint agreement'))}</td></tr>"
        )
        view_sections = []
        duplicate_single_view = (len(views) == 1 and bool(cave.get("images", {}).get("comparison"))
                                 and cave["images"]["comparison"] == views[0].get("images", {}).get("comparison"))
        for view_index, view in enumerate(views, start=1):
            view_label = view.get("label", f"View {view_index}")
            details = _notes(view.get("notes")) + _placements(view.get("placements"))
            if duplicate_single_view:
                view_sections.append("<div class='view-details'>" + details + "</div>")
                continue
            view_sections.append(
                "<section class='subview'>"
                f"<h3>{_text(view_label)}</h3>"
                + _metrics(view.get("metrics"))
                + _image_viewer(view.get("images"), f"{anchor}-view-{view_index}", f"{name}: {view_label}")
                + details
                + "</section>"
            )
        downloads = []
        for scan in cave.get("scans") or []:
            links = []
            for key, link_label in (("draft_svg", "Editable SVG"), ("review_html", "Scan reviewer")):
                if scan.get(key):
                    links.append(f"<a href='{_asset(scan[key])}' target='_blank' rel='noopener'>{link_label}<span aria-hidden='true'> ↗</span></a>")
            if links:
                downloads.append(
                    f"<div class='download-row'><span>{_text(scan.get('label', 'Scan'))}</span>"
                    + "<div>" + "".join(links) + "</div></div>"
                )
        source = cave.get("provenance")
        sections.append(
            f"<article class='cave-section' id='{anchor}'>"
            f"<header class='cave-heading'><span class='section-number'>{index:02}</span><div>"
            f"<p class='eyebrow'>{_text(cave.get('score_kind', 'Fitted footprint comparison'))}</p>"
            f"<h2>{_text(name)}</h2></div><a class='back-link' href='#overview'>Back to overview ↑</a></header>"
            + (f"<p class='provenance'><strong>Evidence:</strong> {_text(source)}</p>" if source else "")
            + _notes(cave.get("notes"))
            + _metrics(metrics)
            + ("<p class='unscored-note'>No single cave score is assigned. Review the separate views below.</p>" if not metrics and views else "")
            + (_image_viewer(cave.get("images"), f"{anchor}-image", str(name)) if cave.get("images") else "")
            + "".join(view_sections)
            + ("<div class='downloads'><h3>Open the working files</h3>" + "".join(downloads) + "</div>" if downloads else "")
            + "</article>"
        )

    document = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>__TITLE__</title>
<style>
:root{--paper:#f6f5f1;--white:#fff;--ink:#202e33;--muted:#56676e;--line:#d8e0df;--accent:#155f65;--tint:#eaf3f1;--warm:#f9f0df}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:24px}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}a{color:var(--accent);text-underline-offset:3px}a:hover{color:#0b4247}button,a{-webkit-tap-highlight-color:transparent}button:focus-visible,a:focus-visible{outline:3px solid #d58c1a;outline-offset:4px}main{max-width:1420px;margin:auto;padding:0 40px 64px}.masthead{padding:56px 0 32px;border-bottom:1px solid var(--line)}.topline{display:flex;justify-content:space-between;gap:16px;align-items:center}.privacy{font-size:11px;font-weight:750;letter-spacing:.13em;border:1px solid #a6bfbc;padding:6px 10px;border-radius:4px;color:var(--accent)}.run-meta{font-size:13px;color:var(--muted);text-align:right}.run-meta code{font-size:12px}h1{font-size:clamp(32px,4.5vw,56px);font-weight:680;line-height:1.12;letter-spacing:-.045em;margin:26px 0 16px;max-width:1050px}.subtitle{font-size:20px;line-height:1.45;max-width:920px;margin:0;color:var(--muted)}.method{background:var(--tint);border-left:4px solid var(--accent);padding:19px 22px;margin:26px 0 0;border-radius:0 5px 5px 0}.method p{margin:0}.method p+p{margin-top:8px}.method strong{color:var(--accent)}.fit-note{font-size:14px;color:var(--muted)}.global-limits{margin:20px 0 0;padding-left:20px;color:var(--muted);font-size:14px}.global-limits li+li{margin-top:7px}.overview{padding:30px 0 16px}.overview-heading{display:flex;align-items:baseline;justify-content:space-between;gap:20px;margin-bottom:16px}.overview-heading h2{font-size:24px;letter-spacing:-.025em;margin:0}.overview-heading p{font-size:13px;color:var(--muted);margin:0}.table-wrap{overflow-x:auto;background:var(--white);border:1px solid var(--line);border-radius:8px}table{border-collapse:collapse;text-align:left;width:100%}th,td{padding:17px 22px;border-bottom:1px solid var(--line);vertical-align:middle}thead th{font-size:11px;text-transform:uppercase;letter-spacing:.09em;font-weight:700;background:#eff3f2;color:var(--muted)}tbody tr:last-child th,tbody tr:last-child td{border-bottom:0}tbody th{font-size:16px;font-weight:650;min-width:210px}tbody th a{text-decoration:none;display:flex;align-items:center;gap:14px}.row-number{font-size:12px;font-variant-numeric:tabular-nums;color:var(--muted)}tbody td:last-child{font-size:13px;color:var(--muted);max-width:350px}.summary-score{font-size:23px;font-weight:650;font-variant-numeric:tabular-nums;min-width:210px}.score-unit{font-size:.58em;font-weight:450;color:var(--muted);white-space:nowrap}.view-scores{font-size:17px}.view-scores>div{display:flex;gap:14px;justify-content:space-between}.view-scores>div+div{margin-top:7px}.view-scores>div>span{font-size:12px;font-weight:450;color:var(--muted);align-self:center}.view-scores strong{font-size:17px;font-weight:650;white-space:nowrap}.jump-nav{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0 0}.jump-nav a{font-size:12px;text-decoration:none;padding:6px 10px;border:1px solid var(--line);border-radius:4px}.jump-nav a span{margin-right:7px;color:var(--muted)}.cave-section{padding:42px 0 36px;border-bottom:1px solid var(--line)}.cave-heading{display:flex;align-items:center;gap:17px;margin-bottom:16px}.section-number{display:flex;align-items:center;justify-content:center;flex:0 0 44px;height:44px;border:1px solid #aac4c1;border-radius:50%;font-size:14px;color:var(--accent);font-weight:650}.eyebrow{margin:0 0 3px;color:var(--accent);font-size:11px;text-transform:uppercase;letter-spacing:.085em;font-weight:700}.cave-heading h2{margin:0;font-size:30px;line-height:1.2;letter-spacing:-.03em}.back-link{font-size:12px;text-decoration:none;margin-left:auto;white-space:nowrap}.provenance{color:var(--muted);font-size:14px;margin:18px 0}.provenance strong{color:var(--ink);font-weight:600}.notes{padding:15px 20px 15px 38px;margin:18px 0;background:var(--warm);border:1px solid #e9ddc3;border-radius:6px;color:#62563e;font-size:14px}.notes li+li{margin-top:5px}.metrics{display:grid;grid-template-columns:1.6fr repeat(5,1fr);border:1px solid var(--line);border-radius:6px;margin:20px 0;background:var(--white);overflow:hidden}.metric{padding:17px 15px;border-left:1px solid var(--line)}.metric:first-child{border-left:0}.metric.primary{background:var(--tint)}.metric dt{color:var(--muted);font-size:11px;line-height:1.4;min-height:30px}.metric dd{margin:6px 0 0;font-size:23px;line-height:1.2;font-variant-numeric:tabular-nums;white-space:nowrap;letter-spacing:-.02em}.metric.primary dd{color:var(--accent);font-size:30px;font-weight:650}.metric-unit{font-size:.6em;color:var(--muted)}.viewer{margin:22px 0}.image-controls{display:flex;gap:4px;flex-wrap:wrap;margin:0 0 10px}.image-button{font:inherit;font-size:12px;padding:8px 13px;border:1px solid var(--line);background:var(--white);border-radius:4px;cursor:pointer;color:var(--muted)}.image-button:hover{border-color:#729e9c}.image-button.selected{background:var(--accent);border-color:var(--accent);color:white}.viewer figure{margin:0;background:var(--white);border:1px solid var(--line);border-radius:7px;overflow:hidden}.image-link{display:block;padding:10px;background:var(--white)}.viewer img{display:block;width:100%;height:auto}.viewer figcaption{display:flex;justify-content:space-between;gap:14px;padding:10px 16px;border-top:1px solid var(--line);color:var(--muted);font-size:11px;background:#fafbfa}.viewer figcaption span:first-child{font-weight:650}.subview{padding-top:22px;margin-top:26px;border-top:1px dashed #bdcbca}.subview h3{font-size:21px;font-weight:650;margin:0;letter-spacing:-.02em}.unscored-note,.empty-state{font-size:14px;color:var(--muted)}.downloads{padding:20px 24px;background:#edf1f0;border-radius:6px;margin-top:22px}.downloads h3{margin:0 0 13px;font-size:12px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted)}.download-row{display:flex;justify-content:space-between;align-items:baseline;gap:20px;font-size:13px;padding:8px 0}.download-row+.download-row{border-top:1px solid #d7dfdd}.download-row>div{display:flex;gap:24px;white-space:nowrap}.download-row a{text-decoration:none;font-weight:600}.footer{padding-top:28px;font-size:12px;color:var(--muted);display:flex;justify-content:space-between;gap:24px}.footer p{margin:0;max-width:750px}
@media(max-width:1050px){.metrics{grid-template-columns:repeat(3,1fr)}.metric:nth-child(4){border-left:0}.metric:nth-child(n+4){border-top:1px solid var(--line)}}
@media(max-width:650px){main{padding:0 16px 35px}.masthead{padding-top:28px}.topline{align-items:flex-start}.run-meta{font-size:11px}.privacy{font-size:9px;padding:5px 7px}.subtitle{font-size:17px}.method{padding:15px 16px}.overview-heading{display:block}.overview-heading p{margin-top:6px}th,td{padding:13px 14px}tbody th{min-width:160px;font-size:14px}.summary-score{font-size:20px;min-width:180px}.cave-heading{gap:11px;flex-wrap:wrap}.cave-heading h2{font-size:25px}.section-number{flex-basis:35px;height:35px;font-size:12px}.back-link{flex-basis:100%;margin-left:46px}.metrics{grid-template-columns:repeat(2,1fr)}.metric{padding:13px 12px}.metric:nth-child(3),.metric:nth-child(5){border-left:0}.metric:nth-child(4){border-left:1px solid var(--line)}.metric:nth-child(n+3){border-top:1px solid var(--line)}.metric dd{font-size:22px}.metric.primary dd{font-size:27px}.viewer figcaption{font-size:10px}.download-row{display:block}.download-row>div{margin-top:6px;gap:18px}.downloads{padding:17px}.footer{display:block}.footer>a{display:inline-block;margin-top:12px}}
@media print{body{background:white}main{padding:0;max-width:none}.masthead{padding-top:0}.image-controls,.jump-nav,.back-link,.footer>a{display:none}.cave-section{break-before:page;border:0;padding-top:20px}.viewer,.metrics,.notes{break-inside:avoid}.image-link{padding:0}.viewer figcaption span:last-child{display:none}.downloads a{color:black}a{text-decoration:none;color:inherit}.overview{padding-top:20px}}
.placements{margin:22px 0}.placements h3{font-size:16px;margin:0 0 6px;font-weight:650}.placements>p{font-size:13px;color:var(--muted);margin:0 0 13px}.placements table{min-width:580px}.placements th,.placements td{padding:11px 15px}.placements tbody th{font-size:13px;font-weight:600;min-width:180px}.placements tbody td{font-size:14px;font-variant-numeric:tabular-nums;white-space:nowrap}.placements thead th{font-size:10px}.placements tbody td:last-child{font-size:14px;color:var(--ink)}.placements .score-unit{font-size:.8em}
</style>
</head>
<body>
<main>
<header class="masthead" id="top">
  <div class="topline"><span class="privacy">PRIVATE LOCAL REVIEW</span><span class="run-meta">__DATE__<br>Pipeline <code>__REVISION__</code></span></div>
  <h1>__TITLE__</h1>
  <p class="subtitle">__COUNT__ cave maps, side by side with the software’s current 2D drafts.</p>
  <div class="method"><p><strong>Fitted 2D footprint agreement, not surveyed accuracy.</strong> __SCORE_DEFINITION__</p><p class="fit-note">Scale is fixed. Rotation and translation are fitted per scan. No mirroring. Scores describe agreement with the supplied reference footprint; they do not establish navigation safety.</p></div>
  __LIMITATIONS__
</header>
<section class="overview" id="overview" aria-labelledby="overview-title">
  <div class="overview-heading"><h2 id="overview-title">Comparison at a glance</h2><p>IoU overlap score · higher means more shared footprint</p></div>
  <div class="table-wrap"><table><thead><tr><th scope="col">Cave map</th><th scope="col">Footprint overlap</th><th scope="col">Comparison basis</th></tr></thead><tbody>__ROWS__</tbody></table></div>
  <nav class="jump-nav" aria-label="Jump to a cave map">__NAV__</nav>
</section>
__SECTIONS__
<footer class="footer"><p>Private source data and local review assets. No overall average or pass/fail threshold is assigned. Independent matched survey measurements are required to assess physical accuracy.</p><a href="#top">Back to top ↑</a></footer>
</main>
<script>
document.querySelectorAll('.image-button').forEach(function(button){
  button.addEventListener('click',function(){
    var id=button.dataset.target;
    var img=document.getElementById(id);
    img.src=button.dataset.src;
    img.alt=button.dataset.label+' — '+button.dataset.caption;
    document.getElementById(id+'-link').href=button.dataset.src;
    document.getElementById(id+'-caption').textContent=button.dataset.caption;
    button.parentElement.querySelectorAll('button').forEach(function(peer){
      var selected=peer===button;
      peer.classList.toggle('selected',selected);
      peer.setAttribute('aria-pressed',String(selected));
    });
  });
});
</script>
</body>
</html>
"""
    replacements = {
        "__TITLE__": _text(title),
        "__DATE__": _text(results.get("date", "Date not recorded")),
        "__REVISION__": _text(results.get("pipeline_revision", "Not recorded")),
        "__COUNT__": str(len(caves)),
        "__SCORE_DEFINITION__": _text(results.get("score_definition", "The overlap score is the intersection of the two footprints divided by their union, multiplied by 100.")),
        "__LIMITATIONS__": _notes(results.get("limitations"), class_name="global-limits"),
        "__ROWS__": "".join(rows),
        "__NAV__": "".join(nav),
        "__SECTIONS__": "".join(sections),
    }
    # Replace in one pass so supplied strings cannot act as template tokens.
    import re

    document = re.sub(r"__[A-Z_]+__", lambda match: replacements[match.group()], document)
    target = Path(outdir) / "index.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document, encoding="utf-8")
    return target


def _raster_font(size: int, *, bold: bool = False):
    from PIL import ImageFont

    candidates = (
        ["DejaVuSans-Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]
        if bold else ["DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"]
    )
    for font in candidates:
        try:
            return ImageFont.truetype(font, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _wrap_raster_text(draw, value: Any, font, width: int) -> list[str]:
    """Wrap ordinary labels for raster output without silently truncating them."""
    lines: list[str] = []
    for paragraph in str(value).splitlines() or [""]:
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}".strip()
            if line and draw.textlength(candidate, font=font) > width:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
    return lines


def render_comparison(
    reference_image_crop,
    reference_mask,
    M_canvas,
    D_canvas,
    origin,
    ppm: float,
    title: str,
    outdir: str | Path,
    stem: str,
) -> dict[str, str]:
    """Render equally scaled reference, draft and agreement panels as PNGs.

    ``reference_image_crop`` is a PIL image. ``reference_mask`` is its boolean
    scored footprint. ``M_canvas`` and ``D_canvas`` are equally shaped boolean
    arrays of the fitted reference and draft masks. ``origin=(row, column)`` is
    the reference crop's top-left pixel in that canvas. ``ppm`` is pixels per
    metre at the canvas resolution. No fitting or geometric change occurs here.

    The three panels share the padded bounding box of the mask union, retaining
    draft pixels outside the reference crop. The unaltered full crop is also
    saved. Returned paths are relative to ``outdir`` and can go directly into a
    gallery's ``images`` entry. Keys: comparison, reference, draft, overlay,
    reference_original. ``stem`` may include a relative subdirectory.
    """
    import numpy as np
    from PIL import Image, ImageDraw

    reference = reference_image_crop.convert("RGB")
    ref_mask = np.asarray(reference_mask, dtype=bool)
    M = np.asarray(M_canvas, dtype=bool)
    D = np.asarray(D_canvas, dtype=bool)
    if M.ndim != 2 or M.shape != D.shape or not all(M.shape):
        raise ValueError("Reference and draft canvases must be equally shaped 2D masks")
    if ref_mask.shape != (reference.height, reference.width):
        raise ValueError("Reference mask must have the same pixel dimensions as the reference crop")
    if len(origin) != 2 or any(float(value) != int(value) for value in origin):
        raise ValueError("origin must be an integer (row, column) pair")
    ppm = float(ppm)
    if not math.isfinite(ppm) or ppm <= 0:
        raise ValueError("ppm must be a finite positive pixels-per-metre value")
    _asset(f"{stem}_comparison.png")
    outdir = Path(outdir)
    files = {key: f"{stem}_{key}.png" for key in (
        "comparison", "reference", "draft", "overlay", "reference_original",
    )}
    for filename in files.values():
        (outdir / filename).parent.mkdir(parents=True, exist_ok=True)

    ys, xs = np.nonzero(M | D)
    if len(xs):
        left, top, right, bottom = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    else:
        left, top, right, bottom = 0, 0, M.shape[1], M.shape[0]
    padding = max(16, round(max(right - left, bottom - top) * 0.04))
    Mc = np.pad(M[top:bottom, left:right], padding)
    Dc = np.pad(D[top:bottom, left:right], padding)
    width, height = Mc.shape[1], Mc.shape[0]

    # Build just the visible crop, avoiding a full RGB allocation for a large
    # padded fit canvas. PIL clips the reference image at the common extent.
    ref_view = Image.new("RGB", (width, height), "white")
    paste_at = (int(origin[1]) - left + padding, int(origin[0]) - top + padding)
    ref_view.paste(reference, paste_at)
    tint_mask = Image.new("L", (width, height), 0)
    tint_mask.paste(Image.fromarray((ref_mask * 56).astype(np.uint8)), paste_at)
    ref_view = Image.composite(Image.new("RGB", ref_view.size, (25, 139, 134)), ref_view, tint_mask)

    scale = min(1000 / width, 1000 / height)
    view_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    ref_view = ref_view.resize(view_size, Image.Resampling.LANCZOS)
    Md = np.asarray(Image.fromarray(Mc).resize(view_size, Image.Resampling.NEAREST), dtype=bool)
    Dd = np.asarray(Image.fromarray(Dc).resize(view_size, Image.Resampling.NEAREST), dtype=bool)
    # A visible dark boundary retains islands, holes and disconnected pieces.
    padded = np.pad(Dd, 1, constant_values=False)
    inside = (padded[1:-1, 1:-1] & padded[:-2, 1:-1] & padded[2:, 1:-1]
              & padded[1:-1, :-2] & padded[1:-1, 2:])
    edge = Dd & ~inside
    draft_pixels = np.full(Dd.shape + (3,), 255, dtype=np.uint8)
    draft_pixels[Dd] = (176, 214, 210)
    draft_pixels[edge] = (23, 76, 81)
    draft_view = Image.fromarray(draft_pixels)
    matched, extra, missed = (29, 139, 132), (195, 61, 116), (199, 147, 46)
    overlap_pixels = np.full(Dd.shape + (3,), 255, dtype=np.uint8)
    overlap_pixels[Md & Dd] = matched
    overlap_pixels[Dd & ~Md] = extra
    overlap_pixels[Md & ~Dd] = missed
    overlay_view = Image.fromarray(overlap_pixels)

    panel_width = 1080
    content_height = max(320, view_size[1] + 34)
    heading_height, footer_height = 104, 110
    panel_height = heading_height + content_height + footer_height
    ink, muted, line = (32, 46, 51), (83, 101, 109), (217, 225, 223)
    font_title, font_note, font_small = _raster_font(29, bold=True), _raster_font(21), _raster_font(18)

    def make_panel(label, subtitle, view, kind):
        panel = Image.new("RGB", (panel_width, panel_height), "white")
        draw = ImageDraw.Draw(panel)
        draw.text((28, 19), label, font=font_title, fill=ink)
        draw.text((28, 61), subtitle, font=font_note, fill=muted)
        draw.line((28, heading_height - 1, panel_width - 28, heading_height - 1), fill=line, width=1)
        view_x = (panel_width - view.width) // 2
        view_y = heading_height + (content_height - view.height) // 2
        panel.paste(view, (view_x, view_y))
        legend_y = heading_height + content_height + 7
        if kind == "overlay":
            x = 28
            for color, label_text in ((matched, "Matched"), (extra, "Draft only"), (missed, "Reference only")):
                draw.rectangle((x, legend_y + 3, x + 18, legend_y + 21), fill=color)
                draw.text((x + 28, legend_y), label_text, font=font_note, fill=ink)
                x += 28 + int(draw.textlength(label_text, font=font_note)) + 35
        else:
            draw.text((28, legend_y), "Tint marks the scored reference footprint" if kind == "reference"
                      else "Filled footprint with its extracted boundary", font=font_note, fill=muted)
        # Each panel has an identical map-scale bar; it remains correct after
        # the common pixel resize (no scale fitting is introduced).
        desired_m = min(220, max(80, view_size[0] * 0.3)) / (ppm * scale)
        power = 10 ** math.floor(math.log10(desired_m))
        metres = max(step * power for step in (1, 2, 5) if step * power <= desired_m)
        bar_length = max(1, round(metres * ppm * scale))
        bar_y = legend_y + 60
        draw.line((28, bar_y, 28 + bar_length, bar_y), fill=ink, width=3)
        draw.line((28, bar_y - 6, 28, bar_y + 6), fill=ink, width=2)
        draw.line((28 + bar_length, bar_y - 6, 28 + bar_length, bar_y + 6), fill=ink, width=2)
        draw.text((43 + bar_length, bar_y - 12), f"{metres:g} m · map scale", font=font_small, fill=muted)
        return panel

    panels = {
        "reference": make_panel("Reference map", "Original drawing + scored-mask tint", ref_view, "reference"),
        "draft": make_panel("Current software draft", "Fitted footprint · disconnected pieces retained", draft_view, "draft"),
        "overlay": make_panel("Footprint agreement", "Shared extent and scale across all three panels", overlay_view, "overlay"),
    }
    for kind, panel in panels.items():
        panel.save(outdir / files[kind], optimize=True)
    reference.save(outdir / files["reference_original"], optimize=True)
    comparison_width = panel_width * 3 + 4
    heading_font = _raster_font(36, bold=True)
    dummy = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    title_lines = _wrap_raster_text(dummy, title, heading_font, comparison_width - 64)
    header_height = 44 * len(title_lines) + 48
    comparison = Image.new("RGB", (comparison_width, panel_height + header_height), "white")
    draw = ImageDraw.Draw(comparison)
    for i, title_line in enumerate(title_lines):
        draw.text((28, 17 + 44 * i), title_line, font=heading_font, fill=ink)
    draw.text((28, header_height - 29), "FIXED SCALE  ·  ROTATION + TRANSLATION FIT  ·  NO MIRRORING", font=_raster_font(18), fill=muted)
    for i, key in enumerate(("reference", "draft", "overlay")):
        comparison.paste(panels[key], (i * (panel_width + 2), header_height))
        if i:
            draw.line((i * (panel_width + 2) - 1, header_height + 15,
                       i * (panel_width + 2) - 1, comparison.height - 15), fill=line, width=2)
    comparison.save(outdir / files["comparison"], optimize=True)
    return files


def contact_sheet(results: Mapping[str, Any], outdir: str | Path) -> Path:
    """Write ``contact_sheet.png`` from all cave comparisons and return its path.

    Caves with a top-level comparison occupy one row. Caves with per-view
    comparisons instead retain one row per view; no combined score is invented.
    The sheet is a concise visual index, while index.html has full-size assets.
    """
    from PIL import Image, ImageDraw

    outdir = Path(outdir)
    content_width, margin = 1620, 36
    rows = []
    for cave in results.get("caves", []):
        name = cave.get("name") or cave.get("id") or "Cave map"
        views = cave.get("views") or []
        if (cave.get("images") or {}).get("comparison"):
            candidates = [(str(name), cave.get("metrics"), cave["images"]["comparison"])]
        else:
            candidates = [(f"{name} · {view.get('label', 'View')}", view.get("metrics"),
                           (view.get("images") or {}).get("comparison")) for view in views]
        for label, metrics, filename in candidates:
            if not filename:
                continue
            _asset(filename)
            with Image.open(outdir / filename) as source:
                source = source.convert("RGB")
                # The full-resolution asset remains available in the gallery.
                row = source.resize((content_width, max(1, round(source.height * content_width / source.width))),
                                    Image.Resampling.LANCZOS)
            value = _number((metrics or {}).get("iou"), fraction=True)
            score = f"Footprint overlap {value * 100:.1f} / 100" if value is not None else "No combined score"
            rows.append((label, score, row))
    title_font, text_font = _raster_font(34, bold=True), _raster_font(21)
    row_title_font = _raster_font(26, bold=True)
    header_height, row_gap, label_height, footer_height = 135, 25, 54, 54
    full_height = header_height + sum(label_height + row.height + row_gap for _, _, row in rows) + footer_height
    sheet = Image.new("RGB", (content_width + margin * 2, full_height), (245, 246, 243))
    draw = ImageDraw.Draw(sheet)
    ink, muted = (32, 46, 51), (83, 101, 109)
    draw.text((margin, 22), str(results.get("title", "Cave map comparisons")), font=title_font, fill=ink)
    draw.text((margin, 73), "PRIVATE LOCAL REVIEW · Fitted 2D footprint agreement, not surveyed accuracy", font=text_font, fill=muted)
    y = header_height
    for label, score, row in rows:
        draw.text((margin, y + 6), label, font=row_title_font, fill=ink)
        score_width = draw.textlength(score, font=text_font)
        draw.text((sheet.width - margin - score_width, y + 10), score, font=text_font, fill=muted)
        y += label_height
        sheet.paste(row, (margin, y))
        y += row.height + row_gap
    draw.text((margin, full_height - 41), "Open index.html for the full-resolution views, limits and editable working files.", font=text_font, fill=muted)
    target = outdir / "contact_sheet.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, optimize=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="JSON results supplied by the comparison pipeline")
    parser.add_argument("--outdir", type=Path, help="Report directory (defaults to the JSON parent)")
    args = parser.parse_args()
    data = json.loads(args.results.read_text(encoding="utf-8"))
    print(render_gallery(data, args.outdir or args.results.parent))
