"""Read selected columns of a SAS transport (XPORT v5) file, keeping SAS's missing-value codes.

pandas reads XPORT too, but turns every missing value into NaN, so `.` and the
special missing values `.A`-`.Z` and `._` can't be told apart. This reader keeps
them: a missing numeric cell becomes `pdt.data.Code(".")`, `Code(".D")` and so on,
as SAS prints them. It reads the file in chunks straight from the CDC's zip, and
decodes only the columns asked for.

    read_xport(path, columns, member=None) -> (DataFrame, {name: label})

`path` is an .xpt file or a zip holding one (`member` picks it, by regex; default:
the only .xpt). Proposed for pdt.readers (PublicDataToolkit Task 30).
"""

import re
import struct
import zipfile

import numpy as np
import pandas as pd

from pdt.data import Code

RECORD = 80
CHUNK_ROWS = 50_000
MISSING_BYTES = {0x2E: "."} | {c: "." + chr(c) for c in range(0x41, 0x5B)} | {0x5F: "._"}


def _open(path, member=None):
    path = str(path)
    if path.lower().endswith(".zip"):
        z = zipfile.ZipFile(path)
        names = [n for n in z.namelist() if re.search(member or r"\.xpt\s*$", n, re.I)]
        if len(names) != 1:
            raise KeyError(f"{path}: {len(names)} members match: {names[:5]}")
        return z.open(names[0])
    return open(path, "rb")


def _header(f):
    """Parse the headers; return the variables [(name, label, is_numeric, length, position)]."""
    lib = f.read(3 * RECORD)
    if not lib.startswith(b"HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!"):
        raise ValueError("not a SAS XPORT v5 file")
    member = f.read(RECORD)
    if b"MEMBER  HEADER RECORD" not in member:
        raise ValueError("no member header")
    namestr_len = int(member[74:78])
    f.read(RECORD)            # DSCRPTR header
    f.read(2 * RECORD)        # member descriptor: name, dates, label
    namestr_hdr = f.read(RECORD)
    if b"NAMESTR HEADER RECORD" not in namestr_hdr:
        raise ValueError("no NAMESTR header")
    nvars = int(namestr_hdr[54:58])
    raw = f.read(nvars * namestr_len)
    pad = (-nvars * namestr_len) % RECORD
    f.read(pad)
    obs_hdr = f.read(RECORD)
    if b"OBS     HEADER RECORD" not in obs_hdr:
        raise ValueError("no OBS header (several members, or XPORT v8, aren't supported)")
    out = []
    for i in range(nvars):
        ns = raw[i * namestr_len:(i + 1) * namestr_len]
        ntype, _, nlng = struct.unpack(">hhh", ns[0:6])
        name = ns[8:16].decode("latin-1").strip()
        label = ns[16:56].decode("latin-1").strip()
        npos = struct.unpack(">i", ns[84:88])[0]
        out.append((name, label, ntype == 1, nlng, npos))
    return out


def _ibm_to_float(cells):
    """(n, length) uint8 big-endian IBM floats -> float64 values and missing codes (None if a value)."""
    n, length = cells.shape
    b = np.zeros((n, 8), dtype=np.uint8)
    b[:, :length] = cells
    rest_zero = (b[:, 1:] == 0).all(axis=1)
    first = b[:, 0]
    is_missing = rest_zero & np.isin(first, list(MISSING_BYTES))
    sign = np.where(first & 0x80, -1.0, 1.0)
    exponent = (first & 0x7F).astype(np.int64) - 64
    mantissa = np.zeros(n)
    for k in range(1, 8):
        mantissa = mantissa * 256.0 + b[:, k]
    values = sign * mantissa / 2.0 ** 56 * np.power(16.0, exponent)
    values[(first == 0) & rest_zero] = 0.0
    codes = np.full(n, None, dtype=object)
    for byte, code in MISSING_BYTES.items():
        codes[is_missing & (first == byte)] = code
    return values, codes


def read_xport(path, columns, member=None):
    with _open(path, member) as f:
        variables = _header(f)
        by_name = {v[0].upper(): v for v in variables}
        missing = [c for c in columns if c.upper() not in by_name]
        if missing:
            raise KeyError(f"{path}: no column(s) {missing}")
        wanted = [by_name[c.upper()] for c in columns]
        row_len = sum(v[3] for v in variables)
        parts = {v[0]: [] for v in wanted}
        tail = b""
        while True:
            block = f.read(CHUNK_ROWS * row_len)
            data = tail + block
            nrows = len(data) // row_len
            tail = data[nrows * row_len:]
            if nrows:
                rows = np.frombuffer(data[:nrows * row_len], dtype=np.uint8).reshape(nrows, row_len)
                if not block:     # the last rows may be the blank padding of the final 80-byte record
                    keep = ~(rows == 0x20).all(axis=1)
                    rows = rows[keep]
                for name, _, numeric, length, pos in wanted:
                    cells = rows[:, pos:pos + length]
                    if numeric:
                        values, codes = _ibm_to_float(cells)
                        col = values.astype(object)
                        has = codes != None  # noqa: E711
                        col[has] = [Code(c) for c in codes[has]]
                        parts[name].append(col)
                    else:
                        parts[name].append(np.array([bytes(r).decode("latin-1").rstrip() for r in cells],
                                                    dtype=object))
            if not block:
                break
    frame = pd.DataFrame({name: np.concatenate(parts[name]) if parts[name] else np.array([], dtype=object)
                          for name, *_ in wanted})
    frame.columns = [v[0] for v in wanted]
    return frame, {v[0]: v[1] for v in wanted}


def xport_columns(path, member=None):
    """[(name, label, is_numeric, length)] of every variable in the file."""
    with _open(path, member) as f:
        return [(n, l, num, ln) for n, l, num, ln, _ in _header(f)]
