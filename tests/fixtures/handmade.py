"""Hand-verified fixture: three tiny batches whose financial results were calculated by hand.

All amounts INR. Recognized revenue = net sales of DELIVERED lines; shipping excluded.

Batch 1 (fixture-b001)
  O1  C1  2025-03-05  WEB    DELIVERED  shipping 100.00
      I1  P1 x1 @10000 disc 1000 -> gross 10000, net 9000, cogs 6000, profit 3000, shipping 83.33
      I2  P2 x2 @1000  disc 0    -> gross  2000, net 2000, cogs 1400, profit  600, shipping 16.67
  O2  C2  2025-04-10  STORE  DELIVERED  shipping 0
      I3  P2 x3 @1000  disc 300  -> gross  3000, net 2700, cogs 2100, profit  600
  O3  C1  2025-05-20  WEB    CANCELLED  shipping 50.00
      I4  P1 x1 @10000 disc 0    -> net 10000 (NOT recognized)
  => recognized revenue 13700, gross profit 4200, completed orders 2, AOV 6850, orders placed 3,
     recognized units 6, unique purchasing customers 2

Batch 2 (fixture-b002)
  C1 segment Standard -> Premium at 2025-06-01 (SCD2)        C2 email corrected (SCD1)
  P1 cost 6000 -> 6500, list price 10000 -> 11000 at 2025-06-15 (SCD2)
  O2 status DELIVERED -> REFUNDED (removes 2700 revenue / 600 profit)
  O4  C1  2025-07-01  WEB  DELIVERED  shipping 0
      I5  P1 x1 @11000 disc 500  -> net 10500, cogs 6500 (version-2 cost), profit 4000
  => recognized revenue 21500 (9000 + 2000 + 10500), gross profit 7600, completed orders 2, AOV 10750
     revenue by segment at order time: Standard 11000 (O1), Premium 10500 (O4)

Batch 3 (fixture-b003) — contains controlled defects
  O5  unknown customer C9        -> orders MISSING_FOREIGN_KEY
  O6  status 'LOST'              -> orders UNSUPPORTED_VALUE
  O7  C2  2025-08-01 DELIVERED   (valid)
      I9  P2 x1 @1000            -> valid (net 1000, cogs 700, profit 300); sent twice -> 1 DUPLICATE
      I10 unit_price 'abc'       -> order_items MALFORMED_NUMERIC
      I11 discount -5.00         -> order_items NEGATIVE_AMOUNT
  I8  O4 quantity 0              -> order_items INVALID_QUANTITY
  => recognized revenue 22500, gross profit 7900, completed orders 3
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from etl.generator.core import FILE_COLUMNS, FILE_ORDER, content_checksum, sha256_file

PROFILE = "fixture"
T0 = "2024-12-01T09:00:00+05:30"

REFERENCE = {
    "regions": [["KA", "Karnataka", "South", "India", T0], ["MH", "Maharashtra", "West", "India", T0]],
    "channels": [["WEB", "Website", "Online", T0], ["STORE", "Retail Store", "Offline", T0]],
    "categories": [["CAT100", "Electronics", "", T0], ["CAT110", "Phones", "CAT100", T0],
                   ["CAT200", "Home", "", T0], ["CAT210", "Kitchen", "CAT200", T0]],
    "suppliers": [["S001", "Acme Devices", "India", T0], ["S002", "HomeCo", "India", T0]],
}

BATCHES = {
    1: {
        "extracted_at": "2026-01-01T02:00:00+05:30",
        **REFERENCE,
        "customers": [
            ["C1", "Asha Rao", "asha@example.com", "Standard", "Bengaluru", "KA", "2025-01-10", "2025-01-10T10:00:00+05:30"],
            ["C2", "Ravi Shah", "ravi@example.com", "Premium", "Mumbai", "MH", "2025-02-01", "2025-02-01T10:00:00+05:30"],
        ],
        "products": [
            ["P1", "Phone X", "CAT110", "S001", "6000.00", "10000.00", T0, T0],
            ["P2", "Kettle", "CAT210", "S002", "700.00", "1000.00", T0, T0],
        ],
        "orders": [
            ["O1", "C1", "2025-03-05T10:00:00+05:30", "WEB", "KA", "DELIVERED", "100.00", "2025-03-07T10:00:00+05:30"],
            ["O2", "C2", "2025-04-10T12:00:00+05:30", "STORE", "MH", "DELIVERED", "0.00", "2025-04-12T12:00:00+05:30"],
            ["O3", "C1", "2025-05-20T09:00:00+05:30", "WEB", "KA", "CANCELLED", "50.00", "2025-05-21T09:00:00+05:30"],
        ],
        "order_items": [
            ["I1", "O1", "P1", "1", "10000.00", "1000.00", "2025-03-07T10:00:00+05:30"],
            ["I2", "O1", "P2", "2", "1000.00", "0.00", "2025-03-07T10:00:00+05:30"],
            ["I3", "O2", "P2", "3", "1000.00", "300.00", "2025-04-12T12:00:00+05:30"],
            ["I4", "O3", "P1", "1", "10000.00", "0.00", "2025-05-21T09:00:00+05:30"],
        ],
    },
    2: {
        "extracted_at": "2026-04-01T02:00:00+05:30",
        "regions": [], "channels": [], "categories": [], "suppliers": [],
        "customers": [
            ["C1", "Asha Rao", "asha@example.com", "Premium", "Bengaluru", "KA", "2025-01-10", "2025-06-01T00:00:00+05:30"],
            ["C2", "Ravi Shah", "ravi.shah@example.com", "Premium", "Mumbai", "MH", "2025-02-01", "2025-06-02T00:00:00+05:30"],
        ],
        "products": [["P1", "Phone X", "CAT110", "S001", "6500.00", "11000.00", T0, "2025-06-15T00:00:00+05:30"]],
        "orders": [
            ["O2", "C2", "2025-04-10T12:00:00+05:30", "STORE", "MH", "REFUNDED", "0.00", "2025-05-01T12:00:00+05:30"],
            ["O4", "C1", "2025-07-01T10:00:00+05:30", "WEB", "KA", "DELIVERED", "0.00", "2025-07-03T10:00:00+05:30"],
        ],
        "order_items": [["I5", "O4", "P1", "1", "11000.00", "500.00", "2025-07-03T10:00:00+05:30"]],
    },
    3: {
        "extracted_at": "2026-07-01T02:00:00+05:30",
        "regions": [], "channels": [], "categories": [], "suppliers": [], "customers": [], "products": [],
        "orders": [
            ["O5", "C9", "2025-08-01T10:00:00+05:30", "WEB", "KA", "DELIVERED", "0.00", "2025-08-02T10:00:00+05:30"],
            ["O6", "C2", "2025-08-01T11:00:00+05:30", "WEB", "MH", "LOST", "0.00", "2025-08-02T11:00:00+05:30"],
            ["O7", "C2", "2025-08-01T12:00:00+05:30", "STORE", "MH", "DELIVERED", "0.00", "2025-08-03T12:00:00+05:30"],
        ],
        "order_items": [
            ["I8", "O4", "P1", "0", "11000.00", "0.00", "2025-08-03T12:00:00+05:30"],
            ["I9", "O7", "P2", "1", "1000.00", "0.00", "2025-08-03T12:00:00+05:30"],
            ["I9", "O7", "P2", "1", "1000.00", "0.00", "2025-08-03T12:00:00+05:30"],
            ["I10", "O7", "P2", "1", "abc", "0.00", "2025-08-03T12:00:00+05:30"],
            ["I11", "O7", "P2", "1", "1000.00", "-5.00", "2025-08-03T12:00:00+05:30"],
        ],
    },
}

EXPECTED_REJECTIONS_B3 = {
    "orders": {"MISSING_FOREIGN_KEY": 1, "UNSUPPORTED_VALUE": 1},
    "order_items": {"INVALID_QUANTITY": 1, "DUPLICATE": 1, "MALFORMED_NUMERIC": 1, "NEGATIVE_AMOUNT": 1},
}


def write_batch(root: Path, k: int, overrides: dict | None = None) -> Path:
    """Write batch k (1..3) with a valid manifest. ``overrides`` replaces entity rows (for tamper tests)."""
    spec = {**BATCHES[k], **(overrides or {})}
    path = root / f"batch_{k:03d}"
    path.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in FILE_ORDER:
        fp = path / f"{name}.csv"
        with fp.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(FILE_COLUMNS[name])
            w.writerows(spec[name])
        files[f"{name}.csv"] = {"sha256": sha256_file(fp), "rows": len(spec[name])}
    manifest = {
        "batch_id": f"{PROFILE}-b{k:03d}", "sequence_no": k, "profile": PROFILE, "synthetic": True,
        "description": "Hand-verified SYNTHETIC test fixture.", "extracted_at": spec["extracted_at"],
        "currency": "INR", "timezone": "Asia/Kolkata", "files": files,
        "content_checksum": content_checksum({n: f["sha256"] for n, f in files.items()}),
        "expected_rejections": EXPECTED_REJECTIONS_B3 if k == 3 else {},
    }
    (path / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path


def write_all(root: Path) -> list[Path]:
    return [write_batch(root, k) for k in (1, 2, 3)]
