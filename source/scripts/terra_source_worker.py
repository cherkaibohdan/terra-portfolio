"""Run a time-boxed Terra collection campaign against a durable public frontier."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import tempfile
import time

from terra_source_collect import atomic_write, collect, exclusive_state, Refused


def now_iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def write_status(path, status):
    atomic_write(path, (json.dumps(status, sort_keys=True) + '\n').encode())
    print(json.dumps(status, sort_keys=True), flush=True)


def export_clues(state, extract):
    manifest = state / 'evidence.jsonl'
    count = 0
    with manifest.open(encoding='utf8') as source, tempfile.NamedTemporaryFile(
            dir=state, mode='w', encoding='utf8', newline='\n', delete=False) as output:
        temporary = Path(output.name)
        try:
            for line in source:
                for clue in extract(json.loads(line)):
                    output.write(json.dumps(clue, ensure_ascii=False) + '\n')
                    count += 1
            output.close()
            temporary.replace(state / 'distance-clues.jsonl')
        finally:
            temporary.unlink(missing_ok=True)
    return count


def run(seeds_path, state, duration_hours, one_batch=False):
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    # This standalone worker has no NumPy/SciPy dependency. Loading this
    # standard-library-only module directly keeps the web app dependencies out.
    module = Path(__file__).resolve().parents[1] / 'src/cavemap/leads/distance_clues.py'
    extract = runpy.run_path(str(module))['extract_distance_clues']
    runner = state / 'runner'
    runner.mkdir(mode=0o700, exist_ok=True)
    status_path = runner / 'status.json'
    with exclusive_state(runner):
        status = (json.loads(status_path.read_text(encoding='utf8')) if status_path.exists() else
                  {'end_epoch': time.time() + duration_hours * 3600, 'requests': 0, 'batches': 0,
                   'phase': 'starting', 'evidence_records': 0, 'frontier': {}})
        status['ends_at_utc'] = now_iso(status['end_epoch'])
        write_status(status_path, status)
        while (remaining := status['end_epoch'] - time.time()) >= 1:
            if status['requests'] >= 7500 or status.get('stopped') == 'Private cache byte limit reached':
                break
            seeds = json.loads(seeds_path.read_text(encoding='utf8'))
            result = collect(seeds, state, min(60, 7500 - status['requests']), min(210, remaining), 3,
                             public_seeds=True, discover_links=True, request_interval=1.5,
                             max_cache_bytes=2 * 1024 ** 3)
            current = result['requests_this_run']
            status.update(phase='collecting' if current else 'waiting_for_eligible_urls',
                          requests=status['requests'] + current, batches=status['batches'] + 1,
                          seeds=len(seeds), last_batch_utc=now_iso(time.time()),
                          evidence_records=result['evidence_records'], frontier=result['frontier'],
                          stopped=result['stopped'], distance_clues=export_clues(state, extract))
            write_status(status_path, status)
            if one_batch:
                return
            delay = 30 if current and result['frontier'].get('queued') else 600
            time.sleep(max(0, min(delay, status['end_epoch'] - time.time())))
        status['phase'] = 'complete'
        status['completed_at_utc'] = now_iso(time.time())
        write_status(status_path, status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=Path, required=True)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--hours', type=float, default=72)
    parser.add_argument('--one-batch', action='store_true')
    args = parser.parse_args()
    if not 0.1 <= args.hours <= 96:
        parser.error('Run for 0.1–96 hours')
    try:
        run(args.seeds, args.state, args.hours, args.one_batch)
    except (OSError, ValueError, Refused) as error:
        parser.exit(1, f'Terra collection job did not start or resume: {error}\n')


if __name__ == '__main__':
    main()
