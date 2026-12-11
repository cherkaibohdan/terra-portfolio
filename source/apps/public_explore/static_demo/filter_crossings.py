"""Drop reviewed trail crossings from an exported map, including its spatial and search indexes."""
import gzip
import json
import math
from collections import Counter
from pathlib import Path

# Both ways are current cycleways named for the trail on the old railway alignment.
TRAIL_CROSSINGS = {"osm:way/1119947948", "osm:way/39590923"}


def filter_crossings(directory):
    directory = Path(directory)

    def read(name):
        return json.loads(gzip.decompress((directory / (name + ".bin")).read_bytes()))

    def write(name, value):
        raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
        (directory / (name + ".bin")).write_bytes(gzip.compress(raw, compresslevel=7, mtime=0))

    index = read("map-index")
    removed = {}
    positions = {}
    for file in directory.glob("map-[0-9]*.bin"):
        part = int(file.stem[4:])
        rows = read(file.stem)
        keep = [r for r in rows if r[0] not in TRAIL_CROSSINGS]
        if len(keep) == len(rows):
            continue
        removed.update((r[0], r) for r in rows if r[0] in TRAIL_CROSSINGS)
        positions.update(((part, r[20]), i) for i, r in enumerate(keep))
        write(file.stem, keep)
        index["bounds"][part][4] = len(keep)
    if not removed:
        return
    write("map-index", index)
    names = read("names")
    removed_rids = {r[20] for r in removed.values()}
    names = [entry for entry in names if entry[5] not in removed_rids]
    for entry in names:
        entry[2] = positions.get((entry[1], entry[5]), entry[2])
    write("names", names)
    for file in directory.glob("ids-*.bin"):
        ids = read(file.stem)
        if ids.keys() & removed.keys():
            write(file.stem, {i: part for i, part in ids.items() if i not in removed})
    highlights = read("highlights")
    if any(r[0] in removed for r in highlights):
        write("highlights", [r for r in highlights if r[0] not in removed])
    for file in directory.glob("grid-*.bin"):
        step = 90 / 2**int(file.stem[5:])
        grid = read(file.stem)
        cells = {(r[0], r[1], r[2]): r for r in grid}
        for row in removed.values():
            lat, lng = row[2:4]
            cell = cells[math.floor((lng+180)/step), math.floor((lat+90)/step), row[4]]
            cell[3] -= 1
            cell[4] -= lat
            cell[5] -= lng
        write(file.stem, [r for r in grid if r[3]])
    sources = read("sources")
    strings = index["strings"]
    counts = Counter((strings["source"][r[7]], strings["type"][r[4]]) for r in removed.values())
    for src in sources["sources"]:
        for kind in src["by_type"]:
            n = counts[src["source"], kind]
            src["by_type"][kind] -= n
            src["count"] -= n
    sources["total"] -= len(removed)
    write("sources", sources)
