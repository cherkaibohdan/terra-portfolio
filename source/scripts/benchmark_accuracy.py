"""Frozen synthetic scope with symmetric coverage and explicit failing gates.

These targets are prototype engineering checks, not field safety tolerances.
An optional baseline is scored with the SAME current evaluator and inputs.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import types

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cavemap.centerline import extract_centerline
from cavemap.evaluate import centerline_error
from cavemap.io import voxel_downsample
from cavemap.synthetic import make_cave
from cavemap.validation import pipeline_fingerprint

CASES = [(60, 0), (120, 1), (120, 7), (150, 3)]
TARGETS = {'symmetric_mean_dist_m_max': .5, 'symmetric_p95_dist_m_max': 1.,
           'ref_coverage_pct_within_1m_min': 95., 'abs_length_error_pct_max': 3.}


def score(extractor, points, reference):
    started = time.perf_counter()
    try:
        result = extractor(points, voxel=.4, station_spacing=5.)
        metrics = centerline_error(result.paths, reference)
        passed = (metrics['symmetric_mean_dist_m'] <= .5 and metrics['symmetric_p95_dist_m'] <= 1
                  and metrics['ref_coverage_pct_within_1m'] >= 95 and abs(metrics['length_error_pct']) <= 3
                  and not getattr(result, 'diagnostics', {}).get('smoothed_segments_outside_volume', 0))
        return {'status': 'completed', 'gate_pass': passed, 'metrics': metrics,
                'diagnostics': getattr(result, 'diagnostics', {}),
                'seconds': time.perf_counter() - started}
    except (ValueError, RuntimeError) as error:
        return {'status': 'failed', 'gate_pass': False, 'error': str(error)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'data/processed/accuracy/benchmark.json')
    parser.add_argument('--baseline-ref', help='optional local Git revision of centerline.py; never fetched')
    args = parser.parse_args()
    baseline = None
    if args.baseline_ref:
        source = subprocess.check_output(['git', 'show', f'{args.baseline_ref}:src/cavemap/centerline.py'],
                                         cwd=ROOT, text=True)
        module = types.ModuleType('_accuracy_baseline')
        sys.modules[module.__name__] = module
        exec(compile(source, '<baseline centerline>', 'exec'), module.__dict__)
        baseline = module.extract_centerline
    report = {'schema': 'terra-synthetic-accuracy-1', 'scope': 'four declared synthetic single passages',
              'navigation': 'not_validated', 'targets': TARGETS, 'pipeline_sha256': pipeline_fingerprint(),
              'baseline_ref': args.baseline_ref, 'cases': []}
    for length, seed in CASES:
        cave = make_cave(length_m=length, seed=seed, n_points=400_000)
        points = voxel_downsample(cave.points, .1)
        row = {'length_parameter_m': length, 'seed': seed, 'voxel_m': .4, 'spacing_m': 5.,
               'generated_points': len(cave.points), 'current': score(extract_centerline, points, cave.centerline)}
        if baseline:
            row['baseline'] = score(baseline, points, cave.centerline)
        report['cases'].append(row)
        print(json.dumps({'length': length, 'seed': seed, 'gate_pass': row['current']['gate_pass'],
                          'metrics': row['current'].get('metrics')}, allow_nan=False), flush=True)
    report['all_gates_pass'] = all(r['current']['gate_pass'] for r in report['cases'])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    return 0 if report['all_gates_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
