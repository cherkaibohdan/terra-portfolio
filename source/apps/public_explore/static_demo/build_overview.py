"""Pack nearby records of the same type and access with a real representative location."""
import gzip
import hashlib
import json
import math
from pathlib import Path


def build_overview(directory):
    directory = Path(directory)
    def read(path):
        return json.loads(gzip.decompress(path.read_bytes()))

    strings = read(directory / "map-index.bin")["strings"]
    access = list(strings["access"])
    overrides = directory.parent / "austin_pin_data.js"
    cards = {}
    if overrides.is_file():
        cards = json.loads(overrides.read_text(encoding="utf-8").split("window.TerraAustinPinData = ", 1)[1].strip().rstrip(";"))
    groups = {}
    depth = 12
    step = 90 / 2**depth
    for path in directory.glob("map-[0-9]*.bin"):
        for row in read(path):
            level = cards.get(row[0], {}).get("access") or strings["access"][row[6]]
            if level not in access:
                access.append(level)
            west = min(4 * 2**depth - 1, math.floor((row[3] + 180) / step))
            south = min(2 * 2**depth - 1, math.floor((row[2] + 90) / step))
            key = west, south, row[4], access.index(level)
            if key not in groups:
                groups[key] = [0, round(row[2]*100000), round(row[3]*100000)]
            groups[key][0] += 1
    data = {"depth": depth, "access": access, "cells": [[*key, *values] for key, values in sorted(groups.items())]}
    raw = json.dumps(data, separators=(",", ":")).encode()
    name = "overview-" + hashlib.sha256(raw).hexdigest()[:16]
    (directory / (name + ".bin")).write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    return name
