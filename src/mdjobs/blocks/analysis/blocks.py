"""Block summary of an OPES COLVAR: opes_pipeline/helpers/blk.sh in Python. The columns come from the #! FIELDS line (the legacy
awk assumed the 1D layout) and the thresholds are options; the output lines are the legacy ones. `mdjobs analyse opes blocks`."""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Iterator


def _columns(path: str, cv: str | None) -> dict[str, int]:
    """Column indices from '#! FIELDS ...'; without it, the legacy 1D layout (time cv ee rg bias rct zed neff nker)."""
    with open(path) as fh:
        first = fh.readline().split()
    if first[:2] != ["#!", "FIELDS"]:
        return {"time": 0, "cv": 1, "rct": 5, "zed": 6, "neff": 7, "nker": 8}
    names = first[2:]
    wanted = {"time": "time", "cv": cv or names[1], "rct": "opes.rct", "zed": "opes.zed"}
    wanted |= {"neff": "opes.neff", "nker": "opes.nker"}
    missing = [v for v in wanted.values() if v not in names]
    if missing:
        raise SystemExit(f"{path} has no column(s) {', '.join(missing)} (columns: {', '.join(names)})")
    return {k: names.index(v) for k, v in wanted.items()}


def summary(
    rows: Iterable[list[float]],
    block_ns: float,
    col: dict[str, int],
    lo: float = 7,
    hi: float = 13,
    below: float = 8,
    above: float = 12,
) -> Iterator[str]:
    """One line per block of block_ns, as the legacy awk program (its crossing counter restarts in each block)."""
    kp = n = n_lo = n_hi = crossings = 0
    total = mx = 0.0
    state = 0
    last: list[float] = []
    t_last = 0.0

    def out() -> str:
        return (
            f"{kp * block_ns:6.1f}-{t_last:6.1f} ns  cv={total / n:5.2f}  <{below:g}:{100 * n_lo / n:3.0f}%  "
            f">{above:g}:{100 * n_hi / n:3.0f}%  max={mx:5.2f}  rct={last[col['rct']]:6.1f}  zed={last[col['zed']]:4.2f}  "
            f"neff={last[col['neff']]:7.1f}  nker={int(last[col['nker']]):3d}  crossings(<{lo:g}<->>{hi:g})={crossings}"
        )

    for number, row in enumerate(rows, 1):
        t = row[col["time"]] / 1000
        cv = row[col["cv"]]
        k = int(t / block_ns)
        if k != kp and n > 0:
            yield out()
            n = n_lo = n_hi = crossings = 0
            total = mx = 0.0
        kp = k
        n += 1
        total += cv
        n_lo += cv < below
        n_hi += cv > above
        last = row
        now = -1 if cv < lo else (1 if cv > hi else state)
        if now and state and now != state:
            crossings += 1
        if now:
            state = now
        if number == 1:
            state = 0  # legacy
        mx = max(mx, cv)
        t_last = t
    if n:
        yield out()


def read_rows(path: str, width: int) -> Iterator[list[float]]:
    """Data rows with at least `width` fields (the last line of a running COLVAR may be half written)."""
    with open(path) as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) < width:
                continue
            yield [float(x) for x in parts]


def main(argv=None, prog="blk") -> None:
    ap = argparse.ArgumentParser(prog=prog, description="Block summary of an OPES COLVAR (read-only, single core).")
    ap.add_argument("colvar", nargs="?", default="COLVAR")
    ap.add_argument("block_ns", nargs="?", type=float, default=10.0)
    ap.add_argument("--cv", default=None, help="column of the CV (default: the second column)")
    ap.add_argument("--lo", type=float, default=7.0, help="crossing counter: low state below this")
    ap.add_argument("--hi", type=float, default=13.0, help="crossing counter: high state above this")
    ap.add_argument("--below", type=float, default=8.0, help="percentage of frames below this")
    ap.add_argument("--above", type=float, default=12.0, help="percentage of frames above this")
    a = ap.parse_args(argv)
    col = _columns(a.colvar, a.cv)
    for line in summary(read_rows(a.colvar, max(col.values()) + 1), a.block_ns, col, a.lo, a.hi, a.below, a.above):
        print(line)


if __name__ == "__main__":
    main()
