"""Check local draft integrity and report the actual validation scope."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from cavemap.validation import inspect_draft


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('draft', type=Path)
    parser.add_argument('--require-navigation', action='store_true',
                        help='exit nonzero: this version cannot validate a map for navigation')
    args = parser.parse_args()
    try:
        report = inspect_draft(args.draft)
    except (OSError, ValueError, TypeError) as error:
        parser.exit(2, f'Cannot validate draft: {error}\n')
    print(json.dumps(report, indent=2, allow_nan=False))
    return 1 if report['status'] == 'blocked' or args.require_navigation else 0


if __name__ == '__main__':
    sys.exit(main())
