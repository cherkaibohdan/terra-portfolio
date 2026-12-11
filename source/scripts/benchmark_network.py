"""Replay branched extraction against the frozen single-passage references.

A graph with branches does not establish correct cave topology. This replay
checks serialized station connectivity and compares all returned geometry with
unchanged synthetic reference curves; branched field truth remains missing.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import types

import networkx as nx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cavemap.network import extract_network
from cavemap.evaluate import centerline_error
from cavemap.io import voxel_downsample
from cavemap.synthetic import make_cave
from cavemap.validation import pipeline_fingerprint
from benchmark_accuracy import CASES, TARGETS


def baseline_extractor(ref):
    package_name = '_network_benchmark_baseline'
    package = types.ModuleType(package_name)
    package.__path__ = []
    sys.modules[package_name] = package
    for name in ('centerline', 'network'):
        source = subprocess.check_output(['git', 'show', f'{ref}:src/cavemap/{name}.py'], cwd=ROOT, text=True)
        module = types.ModuleType(f'{package_name}.{name}')
        module.__package__ = package_name
        sys.modules[module.__name__] = module
        exec(compile(source, f'<baseline {name}>', 'exec'), module.__dict__)
    return sys.modules[f'{package_name}.network'].extract_network


def score(extractor, points, reference):
    started = time.perf_counter()
    try:
        result = extractor(points, voxel=.4, station_spacing=5.)
        metrics = centerline_error([b.xyz for b in result.branches], reference)
        stations = result.station_list()  # rejects inconsistent shared coordinates
        exported = nx.MultiGraph()
        for branch in result.branches:
            names = branch.station_names()
            exported.add_edges_from(zip(names[:-1], names[1:]))
        graph = result.graph
        rank = lambda g: g.number_of_edges() - g.number_of_nodes() + nx.number_connected_components(g)
        topology_retained = nx.is_connected(exported) and rank(exported) == rank(graph)
        passed = (metrics['symmetric_mean_dist_m'] <= TARGETS['symmetric_mean_dist_m_max']
                  and metrics['symmetric_p95_dist_m'] <= TARGETS['symmetric_p95_dist_m_max']
                  and metrics['ref_coverage_pct_within_1m'] >= TARGETS['ref_coverage_pct_within_1m_min']
                  and abs(metrics['length_error_pct']) <= TARGETS['abs_length_error_pct_max']
                  and topology_retained)
        return {'status': 'completed', 'gate_pass': bool(passed), 'metrics': metrics,
                'branches': len(result.branches), 'stations': len(stations),
                'skeleton_cycle_rank': rank(graph), 'station_cycle_rank': rank(exported),
                'skeleton_topology_retained': topology_retained,
                'pruned_skeleton_m': result.dropped_m, 'diagnostics': getattr(result, 'diagnostics', {}),
                'warnings': result.warnings, 'seconds': time.perf_counter() - started}
    except (ValueError, RuntimeError) as error:
        return {'status': 'failed', 'gate_pass': False, 'error': str(error)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--baseline-ref')
    args = parser.parse_args()
    baseline = baseline_extractor(args.baseline_ref) if args.baseline_ref else None
    report = {'schema': 'terra-network-accuracy-1', 'scope': 'four frozen synthetic single passages; not branched survey truth',
              'navigation': 'not_validated', 'targets': TARGETS, 'pipeline_sha256': pipeline_fingerprint(),
              'baseline_ref': args.baseline_ref, 'cases': []}
    for length, seed in CASES:
        cave = make_cave(length_m=length, seed=seed, n_points=400_000)
        points = voxel_downsample(cave.points, .1)
        row = {'length_parameter_m': length, 'seed': seed, 'current': score(extract_network, points, cave.centerline)}
        if baseline:
            row['baseline'] = score(baseline, points, cave.centerline)
        report['cases'].append(row)
        print(json.dumps(row, allow_nan=False), flush=True)
    # The pre-existing scripts/test_network.py construction, evaluated against
    # the union of BOTH true branches rather than one branch at a time.
    main_cave = make_cave(length_m=120, n_points=300_000, seed=1, wiggle=.6)
    side = make_cave(length_m=60, n_points=150_000, seed=7, wiggle=.4)
    angle = np.radians(70)
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    offset = main_cave.centerline[len(main_cave.centerline)//2]
    side_points = (side.points-side.centerline[0]) @ rotation.T + offset
    side_line = (side.centerline-side.centerline[0]) @ rotation.T + offset
    points = voxel_downsample(np.vstack([main_cave.points, side_points]), .1)
    reference = [main_cave.centerline, side_line]
    branch_case = {'scope': 'existing composite main-plus-side synthetic fixture; overlapping sampled surfaces',
                   'current': score(extract_network, points, reference)}
    if baseline:
        branch_case['baseline'] = score(baseline, points, reference)
    report['branch_case'] = branch_case
    print(json.dumps({'branch_case': branch_case}, allow_nan=False), flush=True)
    report['all_gates_pass'] = all(r['current']['gate_pass'] for r in report['cases']) and branch_case['current']['gate_pass']
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    return 0 if report['all_gates_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
