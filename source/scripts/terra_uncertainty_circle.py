"""Estimate a candidate search circle from a blurry map and reviewed control points."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from cavemap.leads.uncertainty_circle import circle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='JSON containing the pin and its reviewed control points')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        raw = args.input.read_bytes()
        if len(raw) > 100_000:
            raise ValueError('Control file exceeds 100 KB')
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            raise ValueError('Control file must be a JSON object')
        result = json.dumps(circle(doc), indent=2, ensure_ascii=False) + '\n'
        if args.output:
            with args.output.open('x', encoding='utf-8') as output:
                output.write(result)
        else:
            print(result, end='')
    except (OSError, ValueError) as error:
        parser.exit(2, f'{error}\n')


if __name__ == '__main__':
    main()
