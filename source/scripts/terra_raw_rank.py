"""Train and compare a small raw-return ranker on separately field-reviewed properties."""

import argparse
import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.spatial import cKDTree
from scipy.special import expit


FEATURES = ('max_low_depth_m', 'low_positions', 'class_7_fraction', 'ground_samples')
UNIT_METERS = {'m': 1.0, 'ft': 0.3048, 'us_survey_ft': 1200 / 3937}
LABELS = {'confirmed_target': 1, 'confirmed_non_target': 0}


def read_json(path, ceiling=512 * 1024):
    with path.open('rb') as stream:
        raw = stream.read(ceiling + 1)
    if len(raw) > ceiling:
        raise ValueError('A training input exceeds the batch size limit')
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError('Expected a JSON object')
    return obj


def position(site):
    lat, lon = site['lat'], site['lon']
    if type(lat) not in (int, float) or type(lon) not in (int, float) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError('Training sites need valid WGS84 coordinates')
    lat, lon = math.radians(lat), math.radians(lon)
    return np.array([math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)]) * 6371000


def features(site, unit):
    low = {}
    ground = set()
    for point in site['points']:
        offsets = tuple(point[key] for key in ('east', 'north', 'dz'))
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in offsets):
            raise ValueError('Point offsets must be finite')
        if point['role'] == 'low' and offsets[2] < 0:
            low.setdefault(offsets, point['classification'])
        elif point['role'] == 'ground':
            ground.add(offsets)
    deepest = max((-offsets[2] for offsets in low), default=0) * unit
    noise = sum(value == 7 for value in low.values()) / len(low) if low else 0.0
    return (deepest, len(low), noise, len(ground))


def load_manifest(path, allow_synthetic=False):
    manifest = read_json(path)
    cases = manifest.get('properties')
    if manifest.get('schema_version') != 1 or not isinstance(cases, list) or not 3 <= len(cases) <= 40:
        raise ValueError('Use schema 1 with 3–40 distinct train/holdout properties')
    seen = set()
    kind = 'synthetic' if allow_synthetic else 'precomputed'
    groups = {'train': [], 'holdout': []}
    for property_spec in cases:
        name, partition = property_spec['property_id'], property_spec['partition']
        if not isinstance(name, str) or not name.strip() or name in seen or partition not in groups:
            raise ValueError('Each property must appear exactly once in train or holdout')
        seen.add(name)
        batch = read_json(path.parent / property_spec['batch'])
        labels = read_json(path.parent / property_spec['labels'])
        source = batch['source']
        unit = UNIT_METERS[source['vertical_unit']]
        if batch.get('schema_version') != 1 or source['kind'] != kind or not source['processor'].startswith('Terra raw returns '):
            raise ValueError('Use independent, matching Terra raw-return detector batches')
        expected_basis = 'synthetic_fixture' if allow_synthetic else 'field_review'
        if labels.get('basis') != expected_basis or labels.get('run_id') != source['run_id']:
            raise ValueError('Supply independent field review labels for this exact run')
        known = labels['labels']
        if not isinstance(known, dict) or any(value not in (*LABELS, 'unknown') for value in known.values()):
            raise ValueError('Unsupported field outcome')
        points = []
        site_ids = set()
        for site in batch['sites']:
            sid = site['id']
            if sid in site_ids:
                raise ValueError('Duplicate detector site ID')
            site_ids.add(sid)
            if site.get('stage') != 'raw' or site.get('letter') in ('S', '?'):
                if known.get(sid, 'unknown') != 'unknown':
                    raise ValueError('Reference or excluded sites cannot be training labels')
                continue
            baseline = site.get('score')
            if type(baseline) not in (int, float) or not math.isfinite(baseline):
                raise ValueError('Use detector outputs with a mechanical baseline score')
            points.append((position(site), features(site, unit), baseline, LABELS.get(known.get(sid))))
        if known.keys() - site_ids or not points:
            raise ValueError('Labels must match the exact detector batch and eligible sites must exist')
        groups[partition].append(points)
    if len(groups['train']) < 2 or not groups['holdout']:
        raise ValueError('Use at least two training properties and one whole holdout property')
    train_positions = np.vstack([row[0] for group in groups['train'] for row in group])
    holdout_positions = np.vstack([row[0] for group in groups['holdout'] for row in group])
    separation = float(np.min(cKDTree(train_positions).query(holdout_positions)[0]))
    if separation < 1000:
        raise ValueError('Training and held-out candidates must be at least 1 km apart')
    return groups, separation


def rank_metrics(score, labels, budget):
    order = sorted(range(len(score)), key=lambda i: (-score[i], i))[:budget]
    observed = [labels[i] for i in order if labels[i] is not None]
    positives = sum(label == 1 for label in labels)
    recovered = sum(observed)
    return {
        'list_size': len(order), 'field_reviewed': len(observed), 'unreviewed': len(order) - len(observed),
        'recovered_confirmed_targets': recovered, 'confirmed_targets_among_candidates': positives,
        'precision_among_reviewed': recovered / len(observed) if observed else None,
        'recall_among_reviewed_candidates': recovered / positives if positives else None,
    }


def train(groups, separation, budget, synthetic=False):
    fit = [(row[1], row[3]) for group in groups['train'] for row in group if row[3] is not None]
    positives = sum(y for _, y in fit)
    if len(fit) < 20 or min(positives, len(fit) - positives) < 5:
        raise ValueError('Training requires at least 20 field-reviewed candidates, including five of each outcome')
    held_labels = [row[3] for group in groups['holdout'] for row in group]
    if 0 not in held_labels or 1 not in held_labels:
        raise ValueError('Holdout review must include both confirmed outcomes')
    raw = np.array([x for x, _ in fit])
    mean, scale = raw.mean(axis=0), np.maximum(raw.std(axis=0), 0.1)
    x = np.column_stack([np.ones(len(fit)), (raw - mean) / scale])
    y = np.array([label for _, label in fit])

    def objective(weights):
        logits = x @ weights
        penalty = 0.2 * np.dot(weights[1:], weights[1:])
        loss = np.mean(np.logaddexp(0, logits) - y * logits) + penalty
        gradient = x.T @ (expit(logits) - y) / len(y) + 0.4 * np.append(0, weights[1:])
        return loss, gradient

    fit_result = minimize(objective, np.zeros(x.shape[1]), jac=True, method='L-BFGS-B')
    if not fit_result.success:
        raise ValueError('Ranker optimization did not converge')
    weights = fit_result.x
    evaluations = []
    for group in groups['holdout']:
        features_matrix = np.array([row[1] for row in group])
        scores = weights[0] + ((features_matrix - mean) / scale) @ weights[1:]
        labels = [row[3] for row in group]
        evaluations.append({'baseline': rank_metrics([row[2] for row in group], labels, budget),
                            'trained': rank_metrics(scores, labels, budget)})
    return {
        'status': 'synthetic_pipeline_check' if synthetic else 'experimental_property_holdout',
        'train_property_count': len(groups['train']), 'held_out_property_count': len(groups['holdout']),
        'train_field_labels': len(fit), 'min_train_holdout_candidate_separation_m': round(separation, 1),
        'review_budget_per_property': budget, 'held_out_metrics': evaluations,
        'model': {'features': FEATURES, 'mean': mean.tolist(), 'scale': scale.tolist(), 'weights': weights.tolist()},
        'limit': 'Metrics cover generated candidates with known outcomes. Candidate-generation misses need an independent reference survey.',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--budget', type=int, default=12, choices=range(1, 81), metavar='1–80')
    parser.add_argument('--synthetic-check', action='store_true')
    args = parser.parse_args()
    try:
        groups, separation = load_manifest(args.manifest, args.synthetic_check)
        result = train(groups, separation, args.budget, args.synthetic_check)
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(result, stream, indent=2)
            stream.write('\n')
    except (OSError, TypeError, ValueError, KeyError) as error:
        parser.exit(2, f'Cannot run ranker: {error}\n')


if __name__ == '__main__':
    main()
