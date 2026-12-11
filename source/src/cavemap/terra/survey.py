"""Read cave survey data and reduce it to a plotted centerline with passage walls.

Supported inputs, the formats US and European cavers actually exchange:

* Survex `.svx` -- `*begin/*end` namespaces, `*data normal` in any field order,
  `*units`, `*declination`, `*equate`, `*fix`, `*flags splay/duplicate/surface`,
  anonymous splays (`-`/`..`), backsights, LRUD.
* Compass `.dat` -- the standard Compass survey book: feet and degrees, LRUD at
  the from-station, optional backsights, declination and `#|L#`-style flags.
* CSV shot lists (TopoDroid, spreadsheets): from,to,length,compass,clino[,l,r,u,d].

Loops are closed by weighted least squares (each leg weighted by 1/length), so
a network with closures plots consistently. This is a plotting reduction for
trip planning and review, not a replacement for a full Survex/Compass process.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

FEET = 0.3048


class SurveyError(ValueError):
    """The file could not be read as a survey."""


@dataclass
class Shot:
    frm: str
    to: Optional[str]          # None for an anonymous splay
    length_m: float
    compass: Optional[float]   # degrees true (declination applied); None for plumbs
    clino: float               # degrees, +up
    lrud: Optional[Tuple[float, float, float, float]] = None  # at the from station, metres
    splay: bool = False
    duplicate: bool = False
    surface: bool = False

    def vector(self) -> np.ndarray:
        clino = math.radians(self.clino)
        horizontal = self.length_m * math.cos(clino)
        vertical = self.length_m * math.sin(clino)
        if self.compass is None or abs(horizontal) < 1e-9:
            return np.array([0.0, 0.0, vertical])
        bearing = math.radians(self.compass)
        return np.array([horizontal * math.sin(bearing), horizontal * math.cos(bearing), vertical])


@dataclass
class ParsedSurvey:
    shots: List[Shot] = field(default_factory=list)
    fixes: Dict[str, Tuple[float, float, float]] = field(default_factory=dict)
    equates: List[Tuple[str, str]] = field(default_factory=list)
    entrances: List[str] = field(default_factory=list)
    title: str = ""
    warnings: List[str] = field(default_factory=list)


# --- Survex -----------------------------------------------------------------

_SVX_KNOWN_IGNORED = {
    "export", "title", "date", "team", "instrument", "require", "case", "sd",
    "infer", "set", "alias", "cs", "ref", "copyright", "solve", "truncate",
    "prefix", "default",
}
_SVX_DATA_FIELDS = {
    "from", "to", "tape", "length", "compass", "bearing", "clino", "gradient",
    "backcompass", "backbearing", "backclino", "backgradient", "left", "right",
    "up", "down", "ignore", "ignoreall", "station", "newline", "depth",
    "fromdepth", "todepth", "depthchange", "counter", "fromcount", "tocount",
    "dx", "dy", "dz", "northing", "easting", "altitude", "direction",
}
_CLINO_WORDS = {"up": 90.0, "u": 90.0, "+v": 90.0, "down": -90.0, "d": -90.0, "-v": -90.0, "level": 0.0}


def _tokenize(line: str) -> List[str]:
    tokens = []
    for match in re.finditer(r'"([^"]*)"|(\S+)', line):
        tokens.append(match.group(1) if match.group(1) is not None else match.group(2))
    return tokens


def _unit_factor(word: str, quantity: str) -> float:
    word = word.lower()
    if quantity == "length":
        table = {"metres": 1.0, "metre": 1.0, "meters": 1.0, "meter": 1.0, "m": 1.0,
                 "feet": FEET, "foot": FEET, "ft": FEET, "yards": 0.9144, "yard": 0.9144,
                 "centimetres": 0.01, "cm": 0.01}
    else:
        table = {"degrees": 1.0, "degree": 1.0, "deg": 1.0, "grads": 0.9, "gons": 0.9,
                 "mils": 0.05625, "minutes": 1 / 60.0, "percent": None, "percentage": None}
    if word not in table:
        raise SurveyError(f"unknown unit {word!r}")
    return table[word]


def parse_svx(text: str) -> ParsedSurvey:
    out = ParsedSurvey()
    prefix: List[str] = []
    # Settings stack so *begin/*end scope units, data order and flags like Survex.
    state = {
        "order": ["from", "to", "tape", "compass", "clino"],
        "tape": 1.0,
        "angle": 1.0,
        "clino_angle": 1.0,
        "clino_percent": False,
        "declination": 0.0,
        "splay": False,
        "duplicate": False,
        "surface": False,
    }
    stack: List[Dict] = []

    def name(station: str) -> str:
        station = station.strip()
        if station.startswith("\\"):
            return station[1:]
        parts = [p for p in prefix if p]
        return ".".join([*parts, station]) if parts else station

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        if line[0] in "*#":
            tokens = _tokenize(line[1:])
            if not tokens:
                continue
            cmd = tokens[0].lower()
            args = tokens[1:]
            if cmd == "begin":
                stack.append(dict(state))
                prefix.append(args[0] if args else "")
            elif cmd == "end":
                if stack:
                    state = stack.pop()
                if prefix:
                    prefix.pop()
            elif cmd == "data":
                if not args:
                    continue
                style = args[0].lower()
                fields = [a.lower() for a in args[1:]]
                if style not in ("normal", "default"):
                    raise SurveyError(f"line {lineno}: *data {style} is not supported yet")
                if style == "default" or not fields:
                    fields = ["from", "to", "tape", "compass", "clino"]
                unknown = [f for f in fields if f not in _SVX_DATA_FIELDS]
                if unknown:
                    raise SurveyError(f"line {lineno}: unknown *data field {unknown[0]!r}")
                state["order"] = ["tape" if f == "length" else
                                  "compass" if f == "bearing" else
                                  "clino" if f == "gradient" else
                                  "backcompass" if f == "backbearing" else
                                  "backclino" if f == "backgradient" else f for f in fields]
            elif cmd == "units":
                if len(args) < 2:
                    continue
                unit = args[-1]
                factor = 1.0
                if len(args) >= 3:
                    try:
                        factor = float(args[-2])
                    except ValueError:
                        factor = 1.0
                quantities = [a.lower() for a in args[:-2 if len(args) >= 3 and _is_number(args[-2]) else -1]]
                for quantity in quantities:
                    if quantity in ("tape", "length", "left", "right", "up", "down", "default"):
                        state["tape"] = factor * _unit_factor(unit, "length")
                    elif quantity in ("compass", "bearing", "backcompass", "backbearing"):
                        state["angle"] = factor * _unit_factor(unit, "angle")
                    elif quantity in ("clino", "gradient", "backclino", "backgradient"):
                        if unit.lower() in ("percent", "percentage"):
                            state["clino_percent"] = True
                        else:
                            state["clino_percent"] = False
                            state["clino_angle"] = factor * _unit_factor(unit, "angle")
            elif cmd == "declination":
                if args and args[0].lower() not in ("auto",):
                    try:
                        value = float(args[0])
                        unit = args[1] if len(args) > 1 else "degrees"
                        state["declination"] = value * _unit_factor(unit, "angle")
                    except ValueError:
                        out.warnings.append(f"line {lineno}: could not read *declination")
                elif args:
                    out.warnings.append(
                        f"line {lineno}: *declination auto needs a geomagnetic model; bearings left uncorrected"
                    )
            elif cmd == "equate":
                names = [name(a) for a in args]
                for other in names[1:]:
                    out.equates.append((names[0], other))
            elif cmd == "fix":
                if len(args) >= 4:
                    try:
                        coords = tuple(float(v) * state["tape"] for v in args[1:4])
                        out.fixes[name(args[0])] = coords  # type: ignore[assignment]
                    except ValueError:
                        out.warnings.append(f"line {lineno}: could not read *fix coordinates")
                elif args:
                    out.fixes.setdefault(name(args[0]), (0.0, 0.0, 0.0))
            elif cmd == "entrance":
                if args:
                    out.entrances.append(name(args[0]))
            elif cmd == "flags":
                value = True
                for arg in args:
                    word = arg.lower()
                    if word == "not":
                        value = False
                        continue
                    if word in ("splay", "duplicate", "surface"):
                        state[word] = value
                    value = True
            elif cmd == "include":
                out.warnings.append(f"line {lineno}: *include is not followed; upload the combined file")
            elif cmd == "calibrate":
                out.warnings.append(f"line {lineno}: *calibrate ignored")
            elif cmd in _SVX_KNOWN_IGNORED:
                if cmd == "title" and args and not out.title:
                    out.title = args[0]
            else:
                out.warnings.append(f"line {lineno}: *{cmd} ignored")
            continue

        tokens = _tokenize(line)
        order = state["order"]
        if "ignoreall" in order:
            order = order[: order.index("ignoreall")]
            tokens = tokens[: len(order)]
        # Be forgiving with trailing passage dimensions: splays and quick shots
        # often omit LRUD even when the *data line declares it.
        required = len(order)
        while required and order[required - 1] in ("left", "right", "up", "down", "ignore"):
            required -= 1
        if len(tokens) < required:
            raise SurveyError(f"line {lineno}: expected {len(order)} readings, found {len(tokens)}")
        values = dict(zip(order, tokens))
        frm = values.get("from")
        to = values.get("to")
        if frm is None or to is None:
            raise SurveyError(f"line {lineno}: shot needs from and to stations")
        anonymous = to in ("-", "..", ".") or frm in ("-", "..", ".")
        try:
            tape = float(values["tape"]) * state["tape"]
        except (KeyError, ValueError) as exc:
            raise SurveyError(f"line {lineno}: bad tape reading") from exc
        compass = _read_angle(values.get("compass"), state["angle"])
        back_compass = _read_angle(values.get("backcompass"), state["angle"])
        clino_word = (values.get("clino") or "").lower()
        if clino_word in _CLINO_WORDS:
            clino = _CLINO_WORDS[clino_word]
        else:
            clino = _read_clino(values.get("clino"), state)
        back_clino = _read_clino(values.get("backclino"), state)
        if compass is None and back_compass is not None:
            compass = (back_compass + 180.0) % 360.0
        elif compass is not None and back_compass is not None:
            compass = _mean_bearing(compass, (back_compass + 180.0) % 360.0)
        if clino is None and back_clino is not None:
            clino = -back_clino
        elif clino is not None and back_clino is not None:
            clino = (clino - back_clino) / 2.0
        if clino is None:
            clino = 0.0
        if compass is None and abs(abs(clino) - 90.0) > 1e-6:
            raise SurveyError(f"line {lineno}: compass reading missing on a non-vertical shot")
        if compass is not None:
            compass = (compass + state["declination"]) % 360.0
        lrud = None
        if all(k in values for k in ("left", "right", "up", "down")):
            parts = []
            for key in ("left", "right", "up", "down"):
                try:
                    parts.append(max(0.0, float(values[key]) * state["tape"]))
                except ValueError:
                    parts.append(float("nan"))
            lrud = tuple(parts)  # type: ignore[assignment]
        if anonymous:
            frm_name = name(frm) if frm not in ("-", "..", ".") else name(to)
            out.shots.append(
                Shot(frm_name, None, tape, compass, clino, None, splay=True)
            )
            continue
        out.shots.append(
            Shot(
                name(frm),
                name(to),
                tape,
                compass,
                clino,
                lrud,
                splay=state["splay"],
                duplicate=state["duplicate"],
                surface=state["surface"],
            )
        )
    if not out.shots:
        raise SurveyError("no survey shots found")
    return out


def _is_number(token: str) -> bool:
    try:
        float(token)
        return True
    except ValueError:
        return False


def _read_angle(token: Optional[str], factor: float) -> Optional[float]:
    if token is None or token in ("-", ""):
        return None
    try:
        return (float(token) * factor) % 360.0
    except ValueError:
        return None


def _read_clino(token: Optional[str], state: Dict) -> Optional[float]:
    if token is None or token in ("-", ""):
        return None
    word = token.lower()
    if word in _CLINO_WORDS:
        return _CLINO_WORDS[word]
    try:
        value = float(token)
    except ValueError:
        return None
    if state.get("clino_percent"):
        return math.degrees(math.atan(value / 100.0))
    return value * state.get("clino_angle", 1.0)


def _mean_bearing(a: float, b: float) -> float:
    x = math.sin(math.radians(a)) + math.sin(math.radians(b))
    y = math.cos(math.radians(a)) + math.cos(math.radians(b))
    return math.degrees(math.atan2(x, y)) % 360.0


# --- Compass ----------------------------------------------------------------

def parse_compass_dat(text: str) -> ParsedSurvey:
    """Parse a Compass survey book. Values in the file are always feet and degrees."""
    out = ParsedSurvey()
    surveys = [chunk for chunk in text.replace("\r", "").split("\x0c") if chunk.strip()]
    for chunk in surveys:
        lines = chunk.split("\n")
        declination = 0.0
        has_backsights = False
        header_seen = False
        for line in lines:
            stripped = line.strip()
            upper = stripped.upper()
            if not header_seen:
                if upper.startswith("SURVEY NAME:") and not out.title:
                    out.title = stripped.split(":", 1)[1].strip()
                if "DECLINATION:" in upper:
                    match = re.search(r"DECLINATION:\s*(-?[\d.]+)", upper)
                    if match:
                        declination = float(match.group(1))
                    fmt = re.search(r"FORMAT:\s*(\S+)", upper)
                    if fmt and len(fmt.group(1)) >= 12 and fmt.group(1)[11] == "B":
                        has_backsights = True
                if upper.startswith("FROM") and "TO" in upper and ("LEN" in upper or "LENGTH" in upper):
                    header_seen = True
                    if "AZM2" in upper or "INC2" in upper:
                        has_backsights = True
                continue
            if not stripped:
                continue
            flags = ""
            body = stripped
            flag_match = re.search(r"#\|([A-Za-z]*)#", body)
            if flag_match:
                flags = flag_match.group(1).upper()
                body = body[: flag_match.start()]
            tokens = body.split()
            if len(tokens) < 5:
                continue
            try:
                frm, to = tokens[0], tokens[1]
                length = float(tokens[2]) * FEET
                bearing = float(tokens[3])
                inc = float(tokens[4])
                lrud_raw = [float(v) for v in tokens[5:9]] if len(tokens) >= 9 else None
                if has_backsights and len(tokens) >= 11:
                    back_azm = float(tokens[9])
                    back_inc = float(tokens[10])
                    if back_azm > -900:
                        bearing = _mean_bearing(bearing, (back_azm + 180.0) % 360.0) if bearing > -900 else (back_azm + 180.0) % 360.0
                    if back_inc > -900:
                        inc = (inc - back_inc) / 2.0 if inc > -900 else -back_inc
            except ValueError:
                out.warnings.append(f"skipped unreadable Compass shot: {stripped[:60]}")
                continue
            compass = None if bearing < -900 or abs(abs(inc) - 90.0) < 1e-6 else (bearing + declination) % 360.0
            if compass is None and abs(abs(inc) - 90.0) > 1e-6:
                compass = 0.0
            lrud = None
            if lrud_raw is not None:
                # Compass order is LEFT UP DOWN RIGHT; negatives mean "not measured".
                left, up, down, right = lrud_raw
                lrud = tuple(
                    (v * FEET) if v >= 0 else float("nan") for v in (left, right, up, down)
                )
            out.shots.append(
                Shot(
                    frm,
                    to,
                    length,
                    compass,
                    inc,
                    lrud,  # type: ignore[arg-type]
                    splay="S" in flags,
                    duplicate="L" in flags,
                    surface="P" in flags,
                )
            )
    if not out.shots:
        raise SurveyError("no Compass shots found (expected a FROM TO LENGTH BEARING INC header)")
    return out


# --- CSV --------------------------------------------------------------------

_CSV_ALIASES = {
    "from": ("from", "station", "from_station", "fromstation"),
    "to": ("to", "to_station", "tostation"),
    "length": ("length", "tape", "distance", "dist", "len", "length_m"),
    "compass": ("compass", "azimuth", "bearing", "azm", "direction"),
    "clino": ("clino", "inclination", "inc", "dip", "gradient"),
    "left": ("left", "l"),
    "right": ("right", "r"),
    "up": ("up", "u"),
    "down": ("down", "d"),
}


def parse_csv_shots(text: str, length_unit: str = "m") -> ParsedSurvey:
    out = ParsedSurvey()
    factor = FEET if length_unit.lower() in ("ft", "feet") else 1.0
    sample = text[:2000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = [r for r in reader if r and not r[0].strip().startswith("#")]
    if not rows:
        raise SurveyError("empty CSV")
    header = [h.strip().lower() for h in rows[0]]
    columns: Dict[str, int] = {}
    for key, aliases in _CSV_ALIASES.items():
        for index, head in enumerate(header):
            if head in aliases:
                columns[key] = index
                break
    data_rows = rows[1:]
    if not {"from", "to", "length", "compass", "clino"} <= set(columns):
        columns = {"from": 0, "to": 1, "length": 2, "compass": 3, "clino": 4}
        if len(header) >= 9:
            columns.update({"left": 5, "right": 6, "up": 7, "down": 8})
        data_rows = rows if _is_number(rows[0][2] if len(rows[0]) > 2 else "") else rows[1:]
    for row in data_rows:
        try:
            frm = row[columns["from"]].strip()
            to = row[columns["to"]].strip()
            length = float(row[columns["length"]]) * factor
            compass_text = row[columns["compass"]].strip()
            clino = float(row[columns["clino"]])
        except (IndexError, ValueError):
            out.warnings.append(f"skipped CSV row: {','.join(row)[:60]}")
            continue
        compass = float(compass_text) % 360.0 if compass_text not in ("", "-") else None
        lrud = None
        if all(k in columns for k in ("left", "right", "up", "down")):
            try:
                lrud = tuple(float(row[columns[k]]) * factor for k in ("left", "right", "up", "down"))
            except (IndexError, ValueError):
                lrud = None
        splay = to in ("", "-", "..")
        out.shots.append(Shot(frm, None if splay else to, length, compass, clino, lrud, splay=splay))
    if not out.shots:
        raise SurveyError("no shots found in CSV")
    return out


def parse_survey(text: str, filename: str = "") -> Tuple[str, ParsedSurvey]:
    """Pick a parser from the file name or content."""
    lower = filename.lower()
    if lower.endswith(".svx"):
        return "survex", parse_svx(text)
    if lower.endswith(".dat"):
        return "compass", parse_compass_dat(text)
    if lower.endswith((".csv", ".txt")) and "*" not in text[:200]:
        return "csv", parse_csv_shots(text)
    head = text[:4000].upper()
    if "FROM" in head and "BEARING" in head and ("LENGTH" in head or "LEN" in head):
        return "compass", parse_compass_dat(text)
    if re.search(r"^\s*\*(begin|data|units|fix|equate)", text, re.IGNORECASE | re.MULTILINE):
        return "survex", parse_svx(text)
    try:
        return "csv", parse_csv_shots(text)
    except SurveyError:
        return "survex", parse_svx(text)


# --- reduction --------------------------------------------------------------

class _Union:
    def __init__(self):
        self.parent: Dict[str, str] = {}

    def find(self, item: str) -> str:
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def reduce_survey(parsed: ParsedSurvey, anchor: Optional[str] = None) -> Dict:
    """Least-squares station positions, legs, passage walls and statistics."""
    equal = _Union()
    for a, b in parsed.equates:
        equal.union(a, b)

    legs = [s for s in parsed.shots if s.to is not None and not s.splay]
    splays = [s for s in parsed.shots if s.to is None or s.splay]
    if not legs:
        raise SurveyError("the survey has splay shots only; no centerline legs")

    stations: List[str] = []
    index: Dict[str, int] = {}
    for leg in legs:
        for station in (equal.find(leg.frm), equal.find(leg.to)):  # type: ignore[arg-type]
            if station not in index:
                index[station] = len(stations)
                stations.append(station)

    # Connected components of the leg graph.
    comp = _Union()
    for leg in legs:
        comp.union(equal.find(leg.frm), equal.find(leg.to))  # type: ignore[arg-type]
    components: Dict[str, List[str]] = {}
    for station in stations:
        components.setdefault(comp.find(station), []).append(station)

    fixed: Dict[int, np.ndarray] = {}
    for name, xyz in parsed.fixes.items():
        key = equal.find(name)
        if key in index:
            fixed[index[key]] = np.array(xyz, dtype=float)
    anchor_name = None
    if anchor and equal.find(anchor) in index:
        anchor_name = equal.find(anchor)
    elif parsed.entrances and equal.find(parsed.entrances[0]) in index:
        anchor_name = equal.find(parsed.entrances[0])
    elif fixed:
        anchor_name = stations[min(fixed)]
    else:
        anchor_name = equal.find(legs[0].frm)

    warnings = list(parsed.warnings)
    # Every component needs at least one fixed point; extra components are laid
    # out beside the main one and reported, never silently merged.
    offset_x = 0.0
    for root, members in components.items():
        if any(index[m] in fixed for m in members):
            continue
        if anchor_name in members:
            fixed[index[anchor_name]] = np.zeros(3)
        else:
            fixed[index[members[0]]] = np.array([offset_x, 0.0, 0.0])
    if len(components) > 1:
        warnings.append(
            f"{len(components)} disconnected survey pieces; each is plotted from its own start point"
        )

    n = len(stations)
    free = [i for i in range(n) if i not in fixed]
    free_index = {s: k for k, s in enumerate(free)}
    positions = np.zeros((n, 3))
    for i, xyz in fixed.items():
        positions[i] = xyz
    if free:
        from scipy.sparse import coo_matrix
        from scipy.sparse.linalg import lsqr

        rows, cols, vals = [], [], []
        rhs = np.zeros((len(legs), 3))
        for r, leg in enumerate(legs):
            a = index[equal.find(leg.frm)]
            b = index[equal.find(leg.to)]  # type: ignore[arg-type]
            weight = 1.0 / math.sqrt(max(leg.length_m, 0.05))
            vector = leg.vector()
            target = vector.copy()
            if b in free_index:
                rows.append(r)
                cols.append(free_index[b])
                vals.append(weight)
            else:
                target -= positions[b]
            if a in free_index:
                rows.append(r)
                cols.append(free_index[a])
                vals.append(-weight)
            else:
                target += positions[a]
            rhs[r] = weight * target
        matrix = coo_matrix((vals, (rows, cols)), shape=(len(legs), len(free))).tocsr()
        for axis in range(3):
            solution = lsqr(matrix, rhs[:, axis], atol=1e-12, btol=1e-12, iter_lim=20000)[0]
            for k, i in enumerate(free):
                positions[i, axis] = solution[k]

    # Misclosure: residual of each leg after adjustment.
    residuals = []
    for leg in legs:
        a = index[equal.find(leg.frm)]
        b = index[equal.find(leg.to)]  # type: ignore[arg-type]
        residuals.append(float(np.linalg.norm(positions[b] - positions[a] - leg.vector())))
    loops = len(legs) - n + len(components)

    # Passage walls from LRUD at the from station of each leg.
    lrud_at: Dict[int, Tuple[float, float, float, float]] = {}
    heading_at: Dict[int, List[np.ndarray]] = {}
    for leg in legs:
        a = index[equal.find(leg.frm)]
        b = index[equal.find(leg.to)]  # type: ignore[arg-type]
        delta = positions[b] - positions[a]
        flat = np.array([delta[0], delta[1]])
        if np.linalg.norm(flat) > 1e-6:
            unit = flat / np.linalg.norm(flat)
            heading_at.setdefault(a, []).append(unit)
            heading_at.setdefault(b, []).append(unit)
        if leg.lrud and all(math.isfinite(v) for v in leg.lrud) and a not in lrud_at:
            lrud_at[a] = leg.lrud
    walls = []
    for i, dims in lrud_at.items():
        headings = heading_at.get(i)
        if not headings:
            continue
        mean = np.sum(headings, axis=0)
        if np.linalg.norm(mean) < 1e-6:
            mean = headings[0]
        mean = mean / np.linalg.norm(mean)
        left_normal = np.array([-mean[1], mean[0]])
        x, y, z = positions[i]
        left, right, up, down = dims
        walls.append(
            {
                "station": stations[i],
                "left": [round(float(x + left_normal[0] * left), 3), round(float(y + left_normal[1] * left), 3)],
                "right": [round(float(x - left_normal[0] * right), 3), round(float(y - left_normal[1] * right), 3)],
                "up": round(float(z + up), 3),
                "down": round(float(z - down), 3),
            }
        )

    splay_points = []
    for shot in splays:
        key = equal.find(shot.frm)
        if key not in index:
            continue
        start = positions[index[key]]
        end = start + shot.vector()
        splay_points.append([round(float(v), 3) for v in (*start, *end)])

    counted = [s for s in legs if not s.duplicate and not s.surface]
    length = float(sum(s.length_m for s in counted))
    z = positions[:, 2]
    anchor_index = index[anchor_name] if anchor_name in index else 0
    origin = positions[anchor_index].copy()

    # Profile: project onto the principal horizontal axis (a projected elevation).
    xy = positions[:, :2] - positions[:, :2].mean(axis=0)
    if n >= 2 and np.linalg.norm(xy) > 1e-9:
        _, _, vt = np.linalg.svd(xy, full_matrices=False)
        axis = vt[0]
    else:
        axis = np.array([1.0, 0.0])
    profile_azimuth = (math.degrees(math.atan2(axis[0], axis[1])) + 360.0) % 180.0

    return {
        "title": parsed.title,
        "anchor": anchor_name,
        "stations": [
            {
                "name": stations[i],
                "e": round(float(positions[i, 0] - origin[0]), 3),
                "n": round(float(positions[i, 1] - origin[1]), 3),
                "z": round(float(positions[i, 2] - origin[2]), 3),
                "fixed": i in fixed,
                "entrance": stations[i] in {equal.find(e) for e in parsed.entrances},
            }
            for i in range(n)
        ],
        "legs": [
            {
                "from": equal.find(leg.frm),
                "to": equal.find(leg.to),  # type: ignore[arg-type]
                "length_m": round(leg.length_m, 3),
                "duplicate": leg.duplicate,
                "surface": leg.surface,
            }
            for leg in legs
        ],
        "walls": [
            {
                **w,
                "left": [round(w["left"][0] - origin[0], 3), round(w["left"][1] - origin[1], 3)],
                "right": [round(w["right"][0] - origin[0], 3), round(w["right"][1] - origin[1], 3)],
                "up": round(w["up"] - origin[2], 3),
                "down": round(w["down"] - origin[2], 3),
            }
            for w in walls
        ],
        "splays": [
            [round(p[0] - origin[0], 3), round(p[1] - origin[1], 3), round(p[2] - origin[2], 3),
             round(p[3] - origin[0], 3), round(p[4] - origin[1], 3), round(p[5] - origin[2], 3)]
            for p in splay_points
        ],
        "stats": {
            "length_m": round(length, 1),
            "depth_m": round(float(z.max() - z.min()), 1),
            "highest_m": round(float(z.max() - origin[2]), 1),
            "lowest_m": round(float(z.min() - origin[2]), 1),
            "extent_m": round(float(np.ptp(positions[:, 0]) if n else 0.0), 1),
            "span_m": round(
                float(np.hypot(np.ptp(positions[:, 0]), np.ptp(positions[:, 1]))) if n else 0.0, 1
            ),
            "stations": n,
            "legs": len(legs),
            "splays": len(splays),
            "loops": int(max(loops, 0)),
            "pieces": len(components),
            "max_leg_misclosure_m": round(max(residuals) if residuals else 0.0, 3),
            "profile_azimuth": round(profile_azimuth, 1),
        },
        "warnings": warnings,
    }


def process_survey(text: str, filename: str = "", anchor: Optional[str] = None) -> Dict:
    fmt, parsed = parse_survey(text, filename)
    result = reduce_survey(parsed, anchor)
    result["format"] = fmt
    return result


def local_to_lonlat(e: float, n: float, lon0: float, lat0: float) -> Tuple[float, float]:
    """Place local survey metres (east, north) around an entrance coordinate."""
    lat = lat0 + n / 111_320.0
    lon = lon0 + e / (111_320.0 * max(0.05, math.cos(math.radians(lat0))))
    return lon, lat
