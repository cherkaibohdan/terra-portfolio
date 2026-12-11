"""Strict import of station coordinates and a deliberately small Survex subset.

Coordinates are metres, x east, y north, z up. This reader does not perform loop
adjustment. Unsupported geometry and inconsistent closures are rejected: resolve
such surveys with Survex (cavern) and import its station coordinates as CSV.
Format reference: https://survex.com/docs/manual/datafile.htm
"""
from __future__ import annotations

import csv
import math
import re
from pathlib import Path

import numpy as np


def _error(path, lineno, message):
    return ValueError(f"{path}:{lineno}: {message}")


def _finite(path, lineno, token):
    try:
        value = float(token)
    except (TypeError, ValueError) as error:
        raise _error(path, lineno, f"invalid numeric value {token!r}") from error
    if not math.isfinite(value):
        raise _error(path, lineno, "coordinates and readings must be finite")
    return value


def read_station_csv(path: str | Path) -> dict[str, np.ndarray]:
    """Read name/station,x,y,z in metres; optional remaining columns are ignored.

    Headerless comma- or whitespace-separated rows are also accepted. Empty
    fields, duplicate station IDs and malformed rows fail rather than dropping
    or overwriting controls. Station IDs preserve their input case.
    """
    out = {}
    saw_record = False
    for lineno, raw in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parts = next(csv.reader([line], strict=True)) if "," in line else line.split()
        except csv.Error as error:
            raise _error(path, lineno, "malformed station CSV") from error
        parts = [p.strip() for p in parts]
        if not saw_record and [p.lower() for p in parts[:4]] in (["name", "x", "y", "z"], ["station", "x", "y", "z"]):
            saw_record = True
            continue
        saw_record = True
        if len(parts) < 4 or not all(parts[:4]):
            raise _error(path, lineno, "expected nonempty station,x,y,z fields in metres")
        name = parts[0]
        if name in out:
            raise _error(path, lineno, f"duplicate station {name!r}")
        out[name] = np.array([_finite(path, lineno, token) for token in parts[1:4]])
    if not out:
        raise ValueError(f"{path}: no station coordinates found")
    return out


LENGTH_UNITS = {"metres": 1.0, "meters": 1.0, "metric": 1.0, "feet": 0.3048, "yards": 0.9144}
ANGLE_UNITS = {"degrees": 1.0, "degs": 1.0, "grads": 0.9, "mils": 0.9, "minutes": 1 / 60,
               "percent": None, "percentage": None, "quadrants": None, "quads": None}
QUANTITY = {"tape": "tape", "length": "tape", "compass": "compass", "bearing": "compass",
            "clino": "clino", "gradient": "clino", "dx": "dx", "easting": "dx",
            "dy": "dy", "northing": "dy", "dz": "dz", "altitude": "dz"}
OTHER_QUANTITIES = {"backtape", "backlength", "backcompass", "backbearing", "backclino", "backgradient",
                    "counter", "count", "depth", "left", "right", "up", "down", "ceiling", "floor",
                    "declination"}
DEFAULT_UNITS = {q: (1.0, "degrees" if q in ("compass", "clino") else "metres")
                 for q in ("tape", "compass", "clino", "dx", "dy", "dz")}
DEFAULT_COLS = ["from", "to", "tape", "compass", "clino"]
CARTESIAN_COLS = ["from", "to", "dx", "dy", "dz"]
COL_ALIAS = {k: v for k, v in QUANTITY.items() if k != v}
UNSUPPORTED = {"equate", "declination", "include", "case", "infer", "calibrate", "sd", "alias", "cs",
               "set", "prefix", "truncate", "solve"}
IGNORED = {"title", "date", "team", "instrument", "require", "ref", "flags", "export", "entrance", "copyright"}
NAME = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\Z")
ANONYMOUS = {".", "..", "..."}


def _unsupported(path, lineno, cmd, why="is not implemented by read_svx"):
    raise NotImplementedError(f"{path}:{lineno}: *{cmd} {why}; resolve coordinates with Survex "
                              "(cavern) and load them with read_station_csv instead")


def _station(path, lineno, prefix, name):
    if not NAME.fullmatch(name) or name == "-":
        raise _error(path, lineno, f"unsupported or invalid station name {name!r}")
    return ".".join([p for p in prefix if p] + [name]).lower()


def _parse_units(path, lineno, args, units):
    if args == ["default"]:
        units.update(DEFAULT_UNITS)
        return
    args = list(args)
    qs = []
    while args and args[0] in QUANTITY.keys() | OTHER_QUANTITIES:
        qs.append(args.pop(0))
    factor = _finite(path, lineno, args.pop(0)) if len(args) == 2 else 1.0
    if not qs or len(args) != 1 or factor == 0:
        raise _error(path, lineno, "invalid *units (factor must be finite and nonzero)")
    unit = args[0]
    if unit not in LENGTH_UNITS and unit not in ANGLE_UNITS:
        raise _error(path, lineno, f"unknown unit {unit!r}")
    for raw_q in qs:
        q = QUANTITY.get(raw_q, raw_q)
        angle = q in {"compass", "clino", "backcompass", "backbearing", "backclino", "backgradient", "declination"}
        if angle == (unit in LENGTH_UNITS):
            raise _error(path, lineno, f"unit {unit!r} does not apply to {q}")
        if unit in ("quads", "quadrants") or (unit in ("percent", "percentage") and q not in {"clino", "backclino", "backgradient"}):
            _unsupported(path, lineno, "units", f"{q} {unit} is not supported")
        if q in DEFAULT_UNITS:
            units[q] = (factor, unit)


def _angle(value, factor_unit):
    factor, unit = factor_unit
    if unit in ("percent", "percentage"):
        return math.degrees(math.atan(value * factor / 100))
    return value * factor * ANGLE_UNITS[unit]


def read_svx(path: str | Path, allow_disconnected: bool = False) -> tuple[dict[str, np.ndarray], list[tuple[str, str, float]]]:
    """Read normal foresights or unrotated cartesian legs, with scoped units/fixes.

    Back readings, coordinate systems, calibration, declination and loop solving
    require cavern. Normal data may omit clino (assumed level, not a measured
    elevation). Anonymous stations are omitted from the returned named network.
    Passage/nosurvey records do not determine station coordinates and are skipped.
    """
    legs, fixes, prefix, stack = [], {}, [], []
    units, cols, mode = dict(DEFAULT_UNITS), list(DEFAULT_COLS), "normal"
    for lineno, raw in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        parts = re.split(r"[\s,]+", line)
        if line.startswith("*"):
            cmd = parts[0][1:].lower()
            args = [p.lower() for p in parts[1:]]
            if cmd == "begin":
                if len(args) > 1 or (args and not NAME.fullmatch(args[0])):
                    raise _error(path, lineno, "invalid *begin survey name")
                stack.append((dict(units), list(cols), mode))
                prefix.append(args[0] if args else "")
            elif cmd == "end":
                if not stack or len(args) > 1 or (args and args[0] != prefix[-1]):
                    raise _error(path, lineno, "*end without matching *begin name")
                units, cols, mode = stack.pop()
                prefix.pop()
            elif cmd == "units":
                _parse_units(path, lineno, args, units)
            elif (cmd == "calibrate" and args == ["default"]) or (cmd == "case" and args == ["tolower"]):
                pass  # These reset commands match the only supported settings.
            elif cmd == "cartesian":
                if args not in (["true"], ["grid"]):
                    _unsupported(path, lineno, cmd, "rotation or magnetic alignment is not supported")
            elif cmd == "data":
                if not args:  # Survex resets current data state, not style/columns.
                    continue
                style = args[0]
                if style == "default":
                    if len(args) != 1:
                        raise _error(path, lineno, "*data default takes no columns")
                    mode, cols = "normal", list(DEFAULT_COLS)
                elif style in ("normal", "cartesian"):
                    defaults = DEFAULT_COLS if style == "normal" else CARTESIAN_COLS
                    candidate = [COL_ALIAS.get(c, c) for c in args[1:]] or list(defaults)
                    supported = set(defaults) | {"ignore", "ignoreall"}
                    if set(candidate) - supported:
                        _unsupported(path, lineno, "data", f"columns {sorted(set(candidate) - supported)!r} are unsupported")
                    required = set(defaults) - ({"clino"} if style == "normal" else set())
                    if not required.issubset(candidate) or any(candidate.count(c) != 1 for c in candidate if c != "ignore"):
                        raise _error(path, lineno, "missing or duplicate required *data columns")
                    if "ignoreall" in candidate[:-1]:
                        raise _error(path, lineno, "ignoreall must be the last column")
                    mode, cols = style, candidate
                elif style in ("passage", "nosurvey", "ignore"):
                    mode = style
                else:
                    _unsupported(path, lineno, "data", f"style {style!r} is not supported")
            elif cmd == "fix":
                if not args:
                    raise _error(path, lineno, "*fix requires a station")
                name = _station(path, lineno, prefix, args[0])
                values = args[1:]
                reference = bool(values and values[0] == "reference")
                if reference:
                    values = values[1:]
                if not values and not reference:
                    position = np.zeros(3)
                elif len(values) == 3:
                    position = np.array([_finite(path, lineno, v) for v in values])
                elif len(values) > 3:
                    _unsupported(path, lineno, "fix", "uncertain fixes require native adjustment")
                else:
                    raise _error(path, lineno, "*fix requires all three coordinates")
                if name in fixes and not np.array_equal(fixes[name], position):
                    raise _error(path, lineno, f"conflicting fixes for {name!r}")
                fixes[name] = position
            elif cmd in UNSUPPORTED:
                _unsupported(path, lineno, cmd)
            elif cmd not in IGNORED:
                _unsupported(path, lineno, cmd, "is not a command read_svx recognises")
            continue
        if mode not in ("normal", "cartesian"):
            continue
        required_count = len(cols) - int(cols[-1] == "ignoreall")
        if len(parts) < required_count or ("ignoreall" not in cols and len(parts) != required_count):
            raise _error(path, lineno, "data field count does not match *data columns")
        rec = dict(zip(cols, parts))
        if mode == "cartesian":
            delta = np.array([_finite(path, lineno, rec[q]) * units[q][0] * LENGTH_UNITS[units[q][1]]
                              for q in ("dx", "dy", "dz")])
            tape = float(np.linalg.norm(delta))
        else:
            tape = _finite(path, lineno, rec["tape"]) * units["tape"][0] * LENGTH_UNITS[units["tape"][1]]
            cl = rec.get("clino", "0").lower()
            clino = {"up": 90.0, "u": 90.0, "down": -90.0, "d": -90.0, "level": 0.0, "-": 0.0}.get(cl)
            if clino is None:
                clino = _angle(_finite(path, lineno, cl), units["clino"])
            if rec["compass"] == "-":
                if abs(clino) != 90 and tape != 0:
                    raise _error(path, lineno, "missing compass is only supported for plumb or zero-length legs")
                comp = 0.0
            else:
                comp = _angle(_finite(path, lineno, rec["compass"]), units["compass"])
            if tape < 0 or not -90 <= clino <= 90 or not 0 <= comp <= 360:
                raise _error(path, lineno, "tape, compass or clino is outside its physical range")
            delta = _vec(tape, comp, clino)
        if not math.isfinite(tape) or not np.isfinite(delta).all():
            raise _error(path, lineno, "converted readings exceed finite coordinate range")
        if rec["from"] in ANONYMOUS or rec["to"] in ANONYMOUS:
            continue
        frm = _station(path, lineno, prefix, rec["from"])
        to = _station(path, lineno, prefix, rec["to"])
        legs.append((frm, to, tape, delta, lineno))
    if stack:
        raise ValueError(f"{path}: unclosed *begin block")
    if not legs and not fixes:
        raise ValueError(f"{path}: no named station coordinates or legs found")
    coords = dict(fixes)
    if not coords and legs:
        coords[legs[0][0]] = np.zeros(3)
    changed = True
    while changed:
        changed = False
        for frm, to, _, delta, lineno in legs:
            if frm in coords and to not in coords:
                coords[to] = coords[frm] + delta
                changed = True
            elif to in coords and frm not in coords:
                coords[frm] = coords[to] - delta
                changed = True
            if frm in coords and to in coords and not np.allclose(coords[to] - coords[frm], delta, atol=1e-5, rtol=0):
                _unsupported(path, lineno, "closure", "inconsistent legs/fixes require native loop adjustment")
    unresolved = sorted({n for a, b, *_ in legs for n in (a, b)} - set(coords))
    if unresolved and not allow_disconnected:
        raise ValueError(f"{len(unresolved)} station(s) not connected to the survey's first/fixed station: "
                         f"{', '.join(unresolved[:10])}")
    if not all(np.isfinite(p).all() for p in coords.values()):
        raise ValueError(f"{path}: traverse exceeds finite coordinate range")
    return coords, [(a, b, t) for a, b, t, _, _ in legs]


def _vec(tape, compass_deg, clino_deg):
    h = tape * math.cos(math.radians(clino_deg))
    return np.array([h * math.sin(math.radians(compass_deg)), h * math.cos(math.radians(compass_deg)),
                     tape * math.sin(math.radians(clino_deg))])
