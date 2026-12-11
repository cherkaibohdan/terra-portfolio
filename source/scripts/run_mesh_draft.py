"""Local mesh -> editable candidate map, exact sections, profile and evidence.

Example: .venv/bin/python scripts/run_mesh_draft.py input.glb data/processed/draft
Source data and output are private. Nothing is uploaded.
"""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from cavemap.draft import DraftConfig, build_mesh_draft
from cavemap.mesh_registration import read_controls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scan', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--cell', type=float, default=0.10)
    parser.add_argument('--candidate-cell', type=float, default=0.08)
    parser.add_argument('--unit-scale', type=float, default=1.0, help='multiply source coordinates by this factor')
    parser.add_argument('--scale-confirmed', action='store_true', help='record that physical scale was independently checked')
    parser.add_argument('--max-samples', type=int, default=500_000)
    parser.add_argument('--sections', type=int, default=3)
    parser.add_argument('--profile-heading', type=float, help='profile horizontal axis clockwise from local scan +Y (degrees)')
    parser.add_argument('--up-axis', choices=('auto', 'y', 'z'), default='auto',
                        help='auto means Y-up for GLB/glTF, Z-up for other meshes')
    parser.add_argument('--prominence', type=float, default=0.12, help='minimum candidate relief in nominal metres')
    parser.add_argument('--reference-window', type=float, default=1.5, help='local floor reference width in nominal metres')
    parser.add_argument('--controls', type=Path, help='explicit terra-controls-1 JSON; fit and check stations remain separate')
    parser.add_argument('--fit-scale', action='store_true', help='allow uniform scale in explicit control registration')
    args = parser.parse_args()
    config = DraftConfig(cell=args.cell, candidate_cell=args.candidate_cell, unit_scale=args.unit_scale,
                         scale_confirmed=args.scale_confirmed, max_samples=args.max_samples,
                         section_count=args.sections, profile_heading=args.profile_heading,
                         y_up={'auto': None, 'y': True, 'z': False}[args.up_axis],
                         candidate_prominence=args.prominence, candidate_window=args.reference_window,
                         registration_scale=args.fit_scale)
    try:
        if args.fit_scale and args.controls is None:
            raise ValueError('--fit-scale requires explicit --controls')
        controls = read_controls(args.controls) if args.controls else None
        manifest = build_mesh_draft(args.scan, args.out, config, controls=controls)
    except (ValueError, OSError) as error:
        parser.exit(2, f'Cannot build draft: {error}\n')
    print(json.dumps({'status': 'draft_requires_review', 'seconds': round(manifest['timings']['total_seconds'], 2),
                      'candidates': manifest['candidates'], 'sections': manifest['section_count'],
                      'warnings': manifest['warnings']}, indent=2))


if __name__ == '__main__':
    main()
