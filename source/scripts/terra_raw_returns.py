#!/usr/bin/env python3
"""Build a small private Terra raw-evidence batch from local LAS/LAZ files."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cavemap.leads.raw_returns import Cloud, MAX_CROP_POINTS, ScanSettings, detect_returns


VERSION = '1'
MAX_INPUT_POINTS = 30_000_000
MAX_INPUT_BYTES = 2 * 1024 ** 3
MAX_JSON_BYTES = 512 * 1024
UNIT_METRES = {'m': 1.0, 'ft': 0.3048, 'us_survey_ft': 1200 / 3937}


def packed(payload):
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')


def bounds_value(values):
    if len(values) != 4 or any(type(value) not in (int, float) or not -180 <= value <= 180
                               for value in values):
        raise ValueError('Bounds must be four finite WGS84 numbers: west south east north')
    west, south, east, north = values
    if not (-180 <= west < east <= 180 and -85 <= south < north <= 85):
        raise ValueError('WGS84 bounds must be ordered and cannot cross the antimeridian or enclose a pole')
    return tuple(values)


def parse_bounds_file(path):
    with path.open('rb') as source:
        data = source.read(4097)
    if len(data) > 4096:
        raise ValueError('Bounds file may not exceed 4 KB')
    payload = json.loads(data)
    keys = ('west', 'south', 'east', 'north')
    if not isinstance(payload, dict) or payload.keys() != set(keys):
        raise ValueError('Bounds file must contain exactly west, south, east and north')
    return bounds_value(tuple(payload[key] for key in keys))


def _optional_dependencies(real_scan):
    try:
        import pyproj
        if real_scan:
            import laspy
            return pyproj, laspy
    except ImportError as exc:
        raise ValueError('Install optional readers: python -m pip install "laspy[lazrs]>=2.5,<3" "pyproj>=3.6,<4"') from exc
    return pyproj, None


def _crs_parts(crs):
    if not crs:
        return None, None
    if crs.is_compound:
        horizontal = [part for part in crs.sub_crs_list if part.is_projected]
        vertical = [part for part in crs.sub_crs_list if part.is_vertical]
        if len(horizontal) != 1 or len(vertical) != 1:
            raise ValueError('Only one projected horizontal CRS and one optional vertical CRS are supported')
        return horizontal[0], vertical[0]
    if not crs.is_projected:
        raise ValueError('A projected horizontal LAS CRS with a known linear unit is required')
    return crs, None


def _unit_factor(axis):
    factor = axis.unit_conversion_factor
    if not any(math.isclose(factor, known, rel_tol=1e-10, abs_tol=0) for known in UNIT_METRES.values()):
        raise ValueError('Projected and vertical units must be metres, international feet, or US survey feet')
    return factor


def _project_bounds(crs, bounds, pyproj):
    if (len(crs.axis_info) != 2 or
            [axis.direction.lower() for axis in crs.axis_info] not in
            (['east', 'north'], ['north', 'east'])):
        raise ValueError('Expected a projected CRS with easting and northing axes')
    xy_unit = _unit_factor(crs.axis_info[0])
    if not math.isclose(xy_unit, _unit_factor(crs.axis_info[1]), rel_tol=1e-10, abs_tol=0):
        raise ValueError('Projected axes must use the same unit')
    authority = crs.to_authority()
    if not authority or authority[0] != 'EPSG':
        raise ValueError('Terra evidence requires a projected EPSG authority code')
    west, south, east, north = bounds
    tol = 1e-5
    area = crs.area_of_use
    if area and area.west < area.east and not (
        west >= area.west - tol and east <= area.east + tol and
        south >= area.south - tol and north <= area.north + tol
    ):
        raise ValueError('The WGS84 rectangle falls outside the input projection’s area of use')
    forward = pyproj.Transformer.from_crs(4326, crs, always_xy=True)
    inverse = pyproj.Transformer.from_crs(crs, 4326, always_xy=True)
    projected = forward.transform_bounds(*bounds, densify_pts=21, errcheck=True)
    limits_m = tuple(value * xy_unit for value in projected)
    if not (limits_m[0] < limits_m[2] and limits_m[1] < limits_m[3] and
            limits_m[2] - limits_m[0] <= 1500 and limits_m[3] - limits_m[1] <= 1500):
        raise ValueError('Select a WGS84 rectangle no more than 1.5 km across')
    return limits_m, xy_unit, 'EPSG:' + authority[1], inverse


def _load_headers(paths, laspy, pyproj, explicit, vertical_unit, vertical_datum, maximum_input_points):
    if not 1 <= len(paths) <= 4 or len({path.resolve() for path in paths}) != len(paths):
        raise ValueError('Provide one to four distinct input files')
    if not 1 <= maximum_input_points <= MAX_INPUT_POINTS:
        raise ValueError(f'Maximum input points must be between 1 and {MAX_INPUT_POINTS:,}')
    size = 0
    expected_input = 0
    crs = None
    vertical = None
    explicit_crs = None
    if explicit:
        match = re.fullmatch(r'EPSG:([1-9][0-9]{2,6})', explicit, re.IGNORECASE)
        if not match:
            raise ValueError('Use an EPSG code such as EPSG:26914 for --source-crs')
        explicit_crs, explicit_vertical = _crs_parts(pyproj.CRS.from_epsg(int(match[1])))
        if explicit_vertical:
            raise ValueError('Use the projected horizontal EPSG code for --source-crs')
    seen_missing_vertical = False
    for path in paths:
        if not path.is_file() or path.suffix.lower() not in {'.las', '.laz'}:
            raise ValueError('Inputs must be existing local LAS or LAZ files')
        size += path.stat().st_size
        if size > MAX_INPUT_BYTES:
            raise ValueError('Combined input files exceed 2 GB. Use a smaller local crop.')
        with laspy.open(path) as source:
            expected_input += source.header.point_count
            if expected_input > maximum_input_points:
                raise ValueError(f'Input headers exceed the {maximum_input_points:,} point limit. Crop the tile first.')
            horizontal, vertical_part = _crs_parts(source.header.parse_crs())
            if horizontal is None:
                if explicit_crs is None:
                    raise ValueError('Input lacks an embedded projected CRS. Supply a verified --source-crs EPSG code.')
                horizontal = explicit_crs
            if explicit_crs and not explicit_crs.equals(horizontal, ignore_axis_order=True):
                raise ValueError('--source-crs conflicts with embedded LAS metadata')
            if crs and not crs.equals(horizontal, ignore_axis_order=True):
                raise ValueError('All selected inputs must use the same projected CRS')
            crs = horizontal
            if vertical_part:
                if vertical and not vertical.equals(vertical_part, ignore_axis_order=True):
                    raise ValueError('Cannot mix distinct embedded vertical CRS metadata')
                vertical = vertical_part
            else:
                seen_missing_vertical = True
    if not expected_input:
        raise ValueError('The chosen files contain no LiDAR returns')
    if vertical and not math.isclose(
        _unit_factor(vertical.axis_info[0]), UNIT_METRES[vertical_unit], rel_tol=1e-10, abs_tol=0
    ):
        raise ValueError('--vertical-unit conflicts with embedded LAS metadata')
    if not vertical_datum and (not vertical or seen_missing_vertical):
        raise ValueError('Supply --vertical-datum for any file without embedded vertical datum metadata')
    # Display embedded provenance when present. Preserve the operator-supplied
    # description in the run record for files with missing metadata as well.
    data_datum = vertical.name if vertical and not seen_missing_vertical else vertical_datum
    return crs, data_datum, expected_input


def _load_cloud(paths, laspy, bounds_m, xy_unit, vertical_unit, halo, maximum_input_points):
    west, south, east, north = bounds_m
    xyz_parts = []
    classifications = []
    source_numbers = []
    withheld_parts = []
    scanned = 0
    retained = 0
    input_files = []
    for path in paths:
        before = path.stat()
        with laspy.open(path) as source:
            for points in source.chunk_iterator(200_000):
                scanned += len(points)
                if scanned > maximum_input_points:
                    raise ValueError('Point stream exceeded the configured limit')
                x = np.asarray(points.x) * xy_unit
                y = np.asarray(points.y) * xy_unit
                use = (
                    (x >= west - halo) & (x <= east + halo) &
                    (y >= south - halo) & (y <= north + halo) &
                    ~np.asarray(points.synthetic, dtype=bool)
                )
                retained += int(np.count_nonzero(use))
                if retained > MAX_CROP_POINTS:
                    raise ValueError(f'Crop exceeds {MAX_CROP_POINTS:,} points. Draw a smaller area.')
                if not np.any(use):
                    continue
                z = np.asarray(points.z)[use] * UNIT_METRES[vertical_unit]
                xyz_parts.append(np.column_stack((x[use], y[use], z)))
                classifications.append(np.asarray(points.classification)[use])
                source_numbers.append(np.asarray(points.point_source_id)[use])
                withheld_parts.append(np.asarray(points.withheld, dtype=bool)[use])
        # Hash the unchanged input rather than relying on filenames or mtimes.
        digest = sha256()
        with path.open('rb') as source_file:
            for block in iter(lambda: source_file.read(1024 ** 2), b''):
                digest.update(block)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('An input file changed during the scan. Retry with an unchanged local copy.')
        input_files.append({'tile': path.name, 'sha256': digest.hexdigest()})
    if not xyz_parts:
        raise ValueError('No original (non-synthetic LAS) returns in the selected area or its support margin')
    cloud = Cloud(*(np.concatenate(parts) for parts in (xyz_parts, classifications, source_numbers, withheld_parts)))
    return cloud, input_files, scanned


def fixture_cloud(x0=500_000.0, y0=20_000.0):
    """Generated points with sloped ground, a cluster, a single and a deep ghost."""
    xx, yy = np.meshgrid(np.arange(-14, 14.5, 0.5), np.arange(-14, 14.5, 0.5))
    x, y = xx.ravel(), yy.ravel()
    z = 100 + 0.18 * x - 0.09 * y + 0.03 * np.sin(x * 2 + y)
    ground = np.column_stack((x + x0, y + y0, z))
    anomaly = np.array([[1.0, 1.0, 3.5], [1.4, 0.8, 3.25], [1.0, 1.0, 3.5],
                        [-5.0, 3.0, 1.7], [4.0, -4.0, 280]])
    ax, ay, depths = anomaly.T
    extra = np.column_stack((ax + x0, ay + y0, 100 + 0.18 * ax - 0.09 * ay - depths))
    return Cloud(
        np.concatenate((ground, extra)),
        np.concatenate((np.full(len(ground), 2), [7, 7, 1, 1, 7])),
        np.concatenate((np.ones(len(ground), dtype=int), [11, 12, 13, 11, 12])),
        np.zeros(len(ground) + len(extra), dtype=bool),
    )


def _prepare_batch(sites, kind, dataset, vertical_datum, source_crs, xy_unit, inverse, request, tile_ids):
    if not dataset.strip() or len(dataset) > 120 or not vertical_datum.strip() or len(vertical_datum) > 120:
        raise ValueError('Dataset and vertical datum must contain 1 to 120 characters')
    run_id = 'raw-' + sha256(packed(request)).hexdigest()[:20]
    source = {
        'dataset': dataset,
        'run_id': run_id,
        'processor': 'Terra raw returns ' + VERSION,
        'kind': kind,
        'source_crs': source_crs,
        'horizontal_unit': 'm',
        'vertical_unit': 'm',
        'vertical_datum': vertical_datum,
        'reference_surface': 'Residual from the fitted local class-2 ground plane',
        'tile_ids': tile_ids,
    }
    west, south, east, north = request['bounds_wgs84']
    records = []
    for site in sites:
        x = site['x_m'] / xy_unit
        y = site['y_m'] / xy_unit
        lon, lat = inverse.transform(x, y, errcheck=True)
        if not (west <= lon <= east and south <= lat <= north):
            continue
        coordinate_key = f'{source_crs}:{x:.3f}:{y:.3f}'
        site_id = 'return-' + sha256(coordinate_key.encode()).hexdigest()[:16]
        record = {key: value for key, value in site.items() if key not in ('x_m', 'y_m')}
        record.update({'id': site_id, 'lat': lat, 'lon': lon, 'source_x': x, 'source_y': y})
        records.append(record)
    batch = {'schema_version': 1, 'source': source, 'sites': records}
    while records and len(packed(batch)) > MAX_JSON_BYTES:
        records.pop()
    return batch


def run_fixture():
    pyproj, _ = _optional_dependencies(real_scan=False)
    x0, y0 = 500_000.0, 20_000.0
    inverse = pyproj.Transformer.from_crs(32631, 4326, always_xy=True)
    projected = (x0 - 8, y0 - 8, x0 + 8, y0 + 8)
    bounds = inverse.transform_bounds(*projected, densify_pts=21, errcheck=True)
    settings = ScanSettings()
    sites, report = detect_returns(fixture_cloud(x0, y0), projected, settings)
    request = {'bounds_wgs84': bounds, 'fixture': 'synthetic-sloped-ground-v1', 'settings': asdict(settings)}
    batch = _prepare_batch(sites, 'synthetic', 'Synthetic raw-return test', 'Synthetic datum',
                           'EPSG:32631', 1.0, inverse, request, [])
    return batch, {**request, **report}


def run_scan(args):
    bounds = bounds_value(args.bounds) if args.bounds else parse_bounds_file(args.bounds_file)
    paths = args.input
    pyproj, laspy = _optional_dependencies(real_scan=True)
    settings = ScanSettings(
        minimum_depth_m=args.min_depth,
        maximum_depth_m=args.max_depth,
        maximum_sites=args.max_sites,
    )
    settings.validate()
    try:
        crs, datum, expected_input = _load_headers(
            paths, laspy, pyproj, args.source_crs, args.vertical_unit,
            args.vertical_datum, args.max_input_points,
        )
        projected, xy_unit, crs_label, inverse = _project_bounds(crs, bounds, pyproj)
        cloud, input_files, scanned = _load_cloud(
            paths, laspy, projected, xy_unit, args.vertical_unit,
            settings.outer_radius_m, args.max_input_points,
        )
    except laspy.errors.LaspyException as exc:
        raise ValueError(f'LAS/LAZ could not be read. Check the file and LAZ decoder. {exc}') from exc
    if scanned != expected_input:
        raise ValueError(f'Point stream contained {scanned:,} records. The headers declared {expected_input:,}.')
    sites, report = detect_returns(cloud, projected, settings)
    request = {
        'bounds_wgs84': bounds,
        'source_crs': crs_label,
        'input_vertical_unit': args.vertical_unit,
        'input_vertical_datum': datum,
        'asserted_vertical_datum': args.vertical_datum,
        'detector_version': VERSION,
        'settings': asdict(settings),
        'inputs': input_files,
    }
    tile_ids = [path.name if len(path.name) <= 120 else path.name[:100] + '-' + data['sha256'][:16]
                for path, data in zip(paths, input_files)]
    batch = _prepare_batch(
        sites, 'synthetic' if args.synthetic_input else 'precomputed', args.dataset, datum,
        crs_label, xy_unit, inverse, request, tile_ids,
    )
    return batch, {**request, **report, 'scanned_input_points': scanned}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='mode', required=True)
    fixture = commands.add_parser('fixture', help='Generate a labelled synthetic Terra evidence fixture')
    scan = commands.add_parser('scan', help='Scan a bounded local LAS/LAZ crop and export evidence')
    for cmd in (fixture, scan):
        cmd.add_argument('--output', required=True, type=Path, help='New private JSON file for Terra evidence')
        cmd.add_argument('--report', type=Path, help='New private JSON file for run settings and diagnostic counts')
    scan.add_argument('--input', type=Path, action='append', required=True, help='Local LAS/LAZ path; repeat at most four times')
    selector = scan.add_mutually_exclusive_group(required=True)
    selector.add_argument('--bounds', nargs=4, type=float, metavar=('WEST', 'SOUTH', 'EAST', 'NORTH'))
    selector.add_argument('--bounds-file', type=Path, help='Terra Discover WGS84 rectangle JSON')
    scan.add_argument('--dataset', required=True, help='Source dataset name')
    scan.add_argument('--source-crs', help='Verified projected EPSG code if missing from the header')
    scan.add_argument('--vertical-unit', required=True, choices=UNIT_METRES)
    scan.add_argument('--vertical-datum', help='Verified input datum if missing from the header')
    scan.add_argument('--min-depth', type=float, default=ScanSettings.minimum_depth_m, help='Minimum below-reference offset in metres')
    scan.add_argument('--max-depth', type=float, default=ScanSettings.maximum_depth_m, help='Maximum below-reference offset in metres')
    scan.add_argument('--max-sites', type=int, default=ScanSettings.maximum_sites)
    scan.add_argument('--max-input-points', type=int, default=MAX_INPUT_POINTS)
    scan.add_argument('--synthetic-input', action='store_true', help='Label these inputs as synthetic and disable field export in Terra')
    args = parser.parse_args(argv)
    if any(path.suffix.lower() != '.json' or path.exists() for path in (args.output, args.report) if path):
        parser.error('Output and optional report must be new .json files')
    if args.report and args.output.resolve() == args.report.resolve():
        parser.error('Choose different output and report paths')
    try:
        batch, report = run_fixture() if args.mode == 'fixture' else run_scan(args)
        report['importable_sites'] = len(batch['sites'])
        if args.report:
            with args.report.open('xb') as handle:
                handle.write(packed(report))
        if batch['sites']:
            with args.output.open('xb') as handle:
                handle.write(packed(batch))
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f'Scan could not finish: {exc}\n')
    print(
        f"Ground supported {report['anomalous_returns']} anomalous returns across "
        f"{report['clustered_sites']} sites. Wrote {report['importable_sites']} sites for import."
    )
    if not batch['sites']:
        print('No evidence batch created. Review the scan report before changing the search area or thresholds.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
