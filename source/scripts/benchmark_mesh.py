"""Run every private mesh in separate processes and write a reproducible ledger.

This measures robustness/runtime/stability, not survey accuracy. Input identities
and all derived maps remain in the specified local output directory.
"""
from pathlib import Path
import argparse
import json
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def _stability(scan, cell_values):
    sys.path.insert(0, str(ROOT / 'src'))
    import numpy as np
    from cavemap.mesh_geometry import load_mesh, sample_mesh_surface
    from cavemap.io import voxel_downsample
    from cavemap.outline import plan_outlines
    from cavemap.draft import _grid_guard
    mesh = load_mesh(scan)
    points, _ = sample_mesh_surface(mesh, min(500_000, max(10_000, int(mesh.face_areas.sum() * 400))), seed=0)
    points -= mesh.vertices.min(0)
    points = voxel_downsample(points, 0.04)
    records = []
    for cell in cell_values:
        _grid_guard(points, cell, 2_000_000)
        po = plan_outlines(points, cell=cell)
        records.append({'cell': cell, 'wall_area': po.stats['wall_area_m2'],
                        'vertical': 'vertical' in po.stats})
    verticals = [r['vertical'] for r in records]
    areas = np.array([r['wall_area'] for r in records])
    spread = float(np.ptp(areas) / areas.mean() * 100) if areas.mean() else None
    return {'cases': records, 'spread_pct': spread,
            'stable_view_classification': len(set(verticals)) == 1,
            'gate_pass': (all(verticals) or (not any(verticals) and spread is not None and spread < 20))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scans', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--timeout', type=float, default=180)
    parser.add_argument('--stability-only', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.stability_only:
        print(json.dumps(_stability(args.scans, (0.08, 0.10, 0.12))))
        return
    scans = sorted(p for p in args.scans.iterdir() if p.suffix.lower() in ('.glb', '.gltf', '.obj', '.stl'))
    if not scans:
        parser.error('no supported mesh inputs')
    args.out.mkdir(parents=True, exist_ok=True)
    mapping, rows = {}, []
    for i, scan in enumerate(scans, 1):
        case = f'case-{i:02d}'
        mapping[case] = str(scan.resolve())
        out = args.out / case
        row = {'case': case, 'status': 'failed'}
        started = time.perf_counter()
        try:
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/run_mesh_draft.py'), str(scan), str(out)],
                                 text=True, capture_output=True, timeout=args.timeout)
            if run.returncode:
                row['error'] = run.stderr[-2000:]
            else:
                manifest = json.loads((out / 'manifest.json').read_text())
                stability_run = subprocess.run([sys.executable, __file__, '--scans', str(scan), '--out', str(out),
                                                '--stability-only'], text=True, capture_output=True,
                                               timeout=args.timeout)
                stability = json.loads(stability_run.stdout) if stability_run.returncode == 0 else {
                    'gate_pass': False, 'error': stability_run.stderr[-2000:]}
                row.update(status='completed', source_sha256=manifest['source_sha256'],
                           pipeline_sha256=manifest.get('pipeline_sha256'),
                           revision=manifest['revision'], working_tree_dirty=manifest['working_tree_dirty'],
                           config=manifest['config'], faces=manifest['source_geometry']['face_count'],
                           seconds=manifest['timings']['total_seconds'],
                           peak_rss_mb=manifest['process_peak_rss_mb'],
                           candidates=manifest['candidates'], sections=manifest['section_count'],
                           closed_sections=manifest['closed_section_count'],
                           warnings=manifest['warnings'], stability=stability,
                           runtime_gate=manifest['timings']['total_seconds'] < 60,
                           memory_gate=manifest['process_peak_rss_mb'] < 2048)
        except (subprocess.TimeoutExpired, ValueError, OSError) as error:
            row['error'] = str(error)
        row['benchmark_wall_seconds'] = time.perf_counter() - started
        rows.append(row)
        (args.out / 'results.json').write_text(json.dumps(rows, indent=2) + '\n')
        (args.out / 'inputs.private.json').write_text(json.dumps(mapping, indent=2) + '\n')
        print(json.dumps({k: row[k] for k in ('case', 'status', 'seconds', 'peak_rss_mb', 'runtime_gate', 'memory_gate') if k in row}), flush=True)
    completed = [r for r in rows if r['status'] == 'completed']
    success = len(completed) == len(rows) and all(r['runtime_gate'] and r['memory_gate'] and r['stability']['gate_pass'] for r in completed)
    print(json.dumps({'completed': len(completed), 'total': len(rows), 'robustness_gates_pass': success,
                      'independent_accuracy': 'unvalidated', 'same_scan_annotation_score': 'not_measured'}))
    return 0 if success else 1


if __name__ == '__main__':
    sys.exit(main())
