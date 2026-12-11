"""Extract review candidates from a Terra collector JSONL manifest."""
import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cavemap.leads.distance_clues import extract_distance_clues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', required=True, type=Path, help='New private JSONL review file')
    args = parser.parse_args()
    try:
        count = 0
        with args.manifest.open(encoding='utf-8-sig') as source, args.output.open('x', encoding='utf-8') as out:
            for line in source:
                if not line.strip():
                    continue
                for candidate in extract_distance_clues(json.loads(line)):
                    out.write(json.dumps(candidate, ensure_ascii=False) + '\n')
                    count += 1
        print(f'{count} distance clues for review')
    except (OSError, ValueError) as error:
        parser.exit(2, f'Cannot extract distance clues: {error}\n')


if __name__ == '__main__':
    main()
