"""Reproducible synthetic e-commerce source system.

Produces three sequential CSV batches (plus manifest.json each) that mimic incremental
extracts from an operational database:

* batch 1 - history up to 2026-01-01 (all reference data, customers, products, orders)
* batch 2 - Q1 2026: new customers/products/orders, SCD changes (segment moves, relocations,
            price changes), status updates of earlier orders, item corrections and
            late-arriving offline orders dated in batch 1's period
* batch 3 - Q2 2026: more of the same plus deliberately injected data-quality defects whose
            exact counts are recorded in the manifest (`expected_rejections`)

Everything is driven by one `random.Random(seed)`; the same (profile, seed) always produces
byte-identical files. All data is SYNTHETIC.
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from etl.generator import reference as ref

IST = timezone(timedelta(hours=5, minutes=30))
CENT = Decimal("0.01")
HISTORY_START = date(2024, 1, 1)
CUTOFFS = [datetime(2026, 1, 1, tzinfo=IST), datetime(2026, 4, 1, tzinfo=IST), datetime(2026, 7, 1, tzinfo=IST)]
WINDOW_STARTS = [datetime(2022, 1, 1, tzinfo=IST), CUTOFFS[0], CUTOFFS[1]]
EXTRACT_DELAY = timedelta(hours=2)

PROFILES: dict[str, dict[str, int]] = {
    "small": {"customers": 400, "products": 80, "suppliers": 12, "target_items": 4_000},
    "standard": {"customers": 9_000, "products": 600, "suppliers": 40, "target_items": 100_000},
    "large": {"customers": 80_000, "products": 3_000, "suppliers": 120, "target_items": 1_000_000},
}
AVG_ITEMS_PER_ORDER = 2.05

FILE_COLUMNS: dict[str, list[str]] = {
    "regions": ["state_code", "state_name", "region_name", "country", "updated_at"],
    "channels": ["channel_code", "channel_name", "channel_category", "updated_at"],
    "categories": ["category_id", "category_name", "parent_category_id", "updated_at"],
    "suppliers": ["supplier_id", "supplier_name", "country", "updated_at"],
    "customers": ["customer_id", "full_name", "email", "segment", "city", "state_code",
                  "registration_date", "updated_at"],
    "products": ["product_id", "product_name", "category_id", "supplier_id", "unit_cost", "list_price",
                 "created_at", "updated_at"],
    "orders": ["order_id", "customer_id", "order_ts", "channel_code", "ship_state_code", "status",
               "shipping_fee", "updated_at"],
    "order_items": ["order_item_id", "order_id", "product_id", "quantity", "unit_price", "discount_amount",
                    "updated_at"],
}
FILE_ORDER = ["regions", "channels", "categories", "suppliers", "customers", "products", "orders", "order_items"]


def money(value: float | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


def ts(value: datetime) -> str:
    return value.astimezone(IST).isoformat(timespec="seconds")


def price_point(value: float) -> Decimal:
    """Retail price points: 49, 199, 1,299, 24,999 ..."""
    if value < 100:
        return money(max(9, round(value / 10) * 10 - 1))
    if value < 1000:
        return money(round(value / 50) * 50 - 1)
    if value < 10000:
        return money(round(value / 100) * 100 - 1)
    return money(round(value / 1000) * 1000 - 1)


def batch_of(moment: datetime) -> int:
    """1-based batch whose extraction window contains `moment`."""
    for i, cutoff in enumerate(CUTOFFS):
        if moment < cutoff:
            return i + 1
    raise ValueError(f"{moment} is after the last cutoff")


# ------------------------------------------------------------------------- model
@dataclass(eq=False)
class Customer:
    customer_id: str
    first: str
    last: str
    email: str
    segment: str
    city: str
    state: str
    reg_date: date
    propensity: float
    active_until: date
    changes: list[tuple[datetime, dict[str, str]]] = field(default_factory=list)

    def attrs_at(self, moment: datetime) -> dict[str, str]:
        a = {"full_name": f"{self.first} {self.last}", "email": self.email, "segment": self.segment,
             "city": self.city, "state_code": self.state}
        for when, change in self.changes:
            if when <= moment:
                a.update(change)
        return a

    @property
    def created(self) -> datetime:
        return datetime(self.reg_date.year, self.reg_date.month, self.reg_date.day, 10, 0, tzinfo=IST)


@dataclass(eq=False)
class Product:
    product_id: str
    name: str
    category_id: str
    supplier_id: str
    created_at: datetime
    popularity: float
    # (effective_from, list_price, unit_cost, name)
    versions: list[tuple[datetime, Decimal, Decimal, str]] = field(default_factory=list)

    def version_at(self, moment: datetime) -> tuple[datetime, Decimal, Decimal, str]:
        idx = bisect.bisect_right([v[0] for v in self.versions], moment) - 1
        return self.versions[max(idx, 0)]


@dataclass(eq=False)
class Item:
    item_id: str
    product_id: str
    quantity: int
    unit_price: Decimal
    discount: Decimal
    updated_at: datetime
    correction: tuple[datetime, Decimal] | None = None  # (when, new discount)


@dataclass(eq=False)
class Order:
    order_id: str
    customer: Customer
    placed: datetime
    channel: str
    ship_state: str
    shipping_fee: Decimal
    events: list[tuple[datetime, str]]
    items: list[Item]
    first_batch: int = 0

    def status_at(self, moment: datetime) -> tuple[str, datetime]:
        current = self.events[0]
        for ev in self.events:
            if ev[0] <= moment:
                current = ev
        return current[1], current[0]


# ------------------------------------------------------------------- generator
class SyntheticSource:
    def __init__(self, profile: str = "small", seed: int = 42) -> None:
        if profile not in PROFILES:
            raise ValueError(f"unknown profile {profile!r}; choose from {sorted(PROFILES)}")
        self.profile = profile
        self.seed = seed
        self.cfg = PROFILES[profile]
        self.rng = random.Random(f"datapulse:{profile}:{seed}")
        self.customers: list[Customer] = []
        self.products: list[Product] = []
        self.suppliers: list[dict[str, str]] = []
        self.supplier_renames: list[tuple[datetime, str, str]] = []
        self.orders: list[Order] = []
        self.late_orders: set[str] = set()

    # -- helpers --------------------------------------------------------------
    def _weighted(self, pairs):
        values, weights = zip(*pairs, strict=True)
        return self.rng.choices(values, weights=weights, k=1)[0]

    def _poisson(self, lam: float) -> int:
        if lam > 30:
            return max(0, round(self.rng.gauss(lam, math.sqrt(lam))))
        limit, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= self.rng.random()
            if p <= limit:
                return k
            k += 1

    def _uniform_ts(self, start: datetime, end: datetime) -> datetime:
        span = (end - start).total_seconds()
        return (start + timedelta(seconds=int(self.rng.random() * span))).replace(microsecond=0)

    # -- master data ----------------------------------------------------------
    def build_suppliers(self) -> None:
        n = self.cfg["suppliers"]
        for i in range(1, n + 3):  # two extra suppliers are onboarded in batch 2
            name = f"{self.rng.choice(ref.SUPPLIER_PREFIXES)} {self.rng.choice(ref.SUPPLIER_SUFFIXES)}"
            created = datetime(2021, 6, 1, 9, tzinfo=IST) if i <= n else self._uniform_ts(CUTOFFS[0], CUTOFFS[0] + timedelta(days=20))
            self.suppliers.append({"supplier_id": f"S{i:03d}", "supplier_name": f"{name} {i:03d}",
                                   "country": self._weighted(ref.SUPPLIER_COUNTRIES), "created": created})
        # one supplier is renamed during batch 3 (SCD1 propagation to dim_product)
        when = self._uniform_ts(CUTOFFS[1] + timedelta(days=5), CUTOFFS[1] + timedelta(days=40))
        target = self.suppliers[0]
        self.supplier_renames.append((when, target["supplier_id"], target["supplier_name"] + " Pvt Ltd"))

    def build_customers(self) -> None:
        n = self.cfg["customers"]
        regions = [(r, r[4]) for r in ref.REGIONS]
        rows = []
        early_end, late_start, late_end = date(2023, 12, 31), date(2024, 1, 1), date(2026, 6, 25)
        for _ in range(n):
            if self.rng.random() < 0.3:
                reg = date(2022, 1, 1) + timedelta(days=self.rng.randrange((early_end - date(2022, 1, 1)).days))
            else:  # acquisition accelerates over time
                span = (late_end - late_start).days
                reg = late_start + timedelta(days=int(span * math.sqrt(self.rng.random())))
            region = self._weighted(regions)
            segment = self._weighted(ref.SEGMENTS)
            loyal = self.rng.random() < 0.3
            life = 3650 if loyal else int(self.rng.expovariate(1 / 520)) + 45
            rows.append((reg, region, segment, life))
        rows.sort(key=lambda r: r[0])
        for i, (reg, region, segment, life) in enumerate(rows, start=1):
            first, last = self.rng.choice(ref.FIRST_NAMES), self.rng.choice(ref.LAST_NAMES)
            local = f"{first}.{last}".lower().replace("'", "")
            self.customers.append(Customer(
                customer_id=f"C{i:06d}", first=first, last=last, email=f"{local}.{i}@example.com",
                segment=segment, city=self.rng.choice(region[3]), state=region[0], reg_date=reg,
                propensity=self.rng.lognormvariate(0, 0.9) * ref.SEGMENT_PROPENSITY[segment],
                active_until=reg + timedelta(days=life)))

    def build_products(self) -> None:
        n = self.cfg["products"]
        leaves = [c for c in ref.CATEGORIES if c[3] is not None]
        base_leaves = [(c, c[4]) for c in leaves if c[5] == 1]
        b2_leaves = [(c, c[4] * (4 if c[5] == 2 else 1)) for c in leaves]
        n_suppliers = self.cfg["suppliers"]
        specs = []
        for _ in range(n):
            r = self.rng.random()
            if r < 0.86:
                created = self._uniform_ts(datetime(2022, 6, 1, tzinfo=IST), datetime(2025, 9, 30, tzinfo=IST))
                leaf = self._weighted(base_leaves)
                supplier = f"S{self.rng.randint(1, n_suppliers):03d}"
            elif r < 0.95:
                created = self._uniform_ts(CUTOFFS[0] + timedelta(days=21), CUTOFFS[1] - timedelta(days=15))
                leaf = self._weighted(b2_leaves)
                supplier = f"S{self.rng.randint(1, n_suppliers + 2):03d}"
            else:
                created = self._uniform_ts(CUTOFFS[1], CUTOFFS[2] - timedelta(days=15))
                leaf = self._weighted(b2_leaves)
                supplier = f"S{self.rng.randint(1, n_suppliers + 2):03d}"
            specs.append((created, leaf, supplier))
        specs.sort(key=lambda s: s[0])
        for i, (created, leaf, supplier) in enumerate(specs, start=1):
            lo, hi = leaf[3]
            price = price_point(math.exp(self.rng.uniform(math.log(lo), math.log(hi))))
            cost = money(float(price) * self.rng.uniform(0.55, 0.78))
            name = (f"{self.rng.choice(ref.BRANDS)} {self.rng.choice(ref.PRODUCT_NOUNS[leaf[0]])} "
                    f"{self.rng.choice('AEKMRSTVXZ')}{self.rng.randint(1, 99)}")
            p = Product(product_id=f"P{i:05d}", name=name, category_id=leaf[0], supplier_id=supplier,
                        created_at=created, popularity=self.rng.lognormvariate(0, 1.0))
            p.versions.append((created, price, cost, name))
            self.products.append(p)

    def build_dimension_changes(self) -> None:
        """SCD events inside batch-2 and batch-3 windows (at most one per customer overall)."""
        changed: set[str] = set()
        regions = [(r, r[4]) for r in ref.REGIONS]
        for window in (1, 2):  # index into CUTOFFS: window (CUTOFFS[w-1], CUTOFFS[w]]
            start, end = CUTOFFS[window - 1], CUTOFFS[window]
            eligible = [c for c in self.customers if c.created < start and c.customer_id not in changed]
            for c in eligible:
                r = self.rng.random()
                when = self._uniform_ts(start + timedelta(days=1), end - timedelta(days=3))
                if r < 0.035:
                    moves = {"Standard": [("Premium", 0.85), ("Business", 0.15)],
                             "Premium": [("Standard", 0.6), ("Business", 0.4)],
                             "Business": [("Premium", 0.7), ("Standard", 0.3)]}[c.segment]
                    c.changes.append((when, {"segment": self._weighted(moves)}))
                elif r < 0.045:
                    region = self._weighted([x for x in regions if x[0][0] != c.state])
                    c.changes.append((when, {"state_code": region[0], "city": self.rng.choice(region[3])}))
                elif r < 0.05:
                    c.changes.append((when, {"email": c.email.replace("@example.com", ".new@example.com")}))
                else:
                    continue
                changed.add(c.customer_id)
            for p in self.products:
                if p.created_at >= start:
                    continue
                r = self.rng.random()
                when = self._uniform_ts(start + timedelta(days=1), end - timedelta(days=20))
                _, price, cost, name = p.versions[-1]
                if r < (0.12 if window == 1 else 0.07):
                    factor = self.rng.choice([0.9, 0.95, 1.05, 1.08, 1.1, 1.15])
                    new_price = price_point(float(price) * factor)
                    new_cost = money(float(cost) * self.rng.uniform(0.98, 1.06))
                    p.versions.append((when, new_price, min(new_cost, new_price), name))
                elif r < (0.13 if window == 1 else 0.08):
                    p.versions.append((when, price, cost, name + " (Refreshed)"))  # SCD1-only rename

    # -- transactions ---------------------------------------------------------
    def _day_weight(self, d: date, festivals: list[date]) -> float:
        years = (d - HISTORY_START).days / 365.0
        w = (1 + 0.32 * years) * ref.MONTH_SEASONALITY[d.month] * ref.WEEKDAY_FACTOR[d.weekday()]
        if any(-10 <= (d - f).days <= 2 for f in festivals):
            w *= 1.55
        if (d.month, d.day) >= (12, 24):
            w *= 1.12
        if d.month == 1 and 20 <= d.day <= 26 or d.month == 8 and 10 <= d.day <= 15:
            w *= 1.2
        return w

    def build_orders(self) -> None:
        festivals = [date.fromisoformat(x) for x in ref.FESTIVAL_DATES]
        last_day = (CUTOFFS[-1] - timedelta(days=1)).date()
        days = [HISTORY_START + timedelta(days=i) for i in range((last_day - HISTORY_START).days + 1)]
        weights = [self._day_weight(d, festivals) for d in days]
        base = (self.cfg["target_items"] / AVG_ITEMS_PER_ORDER) / sum(weights)

        cust_dates = [c.reg_date for c in self.customers]
        cust_cum = list(_cumsum([c.propensity for c in self.customers]))
        prod_created = [p.created_at for p in self.products]
        prod_cum = list(_cumsum([p.popularity for p in self.products]))
        hour_weights = [0.3, 0.15, 0.1, 0.1, 0.1, 0.2, 0.5, 0.9, 1.2, 1.4, 1.5, 1.6,
                        1.7, 1.6, 1.5, 1.5, 1.6, 1.8, 2.0, 2.3, 2.5, 2.3, 1.6, 0.8]
        items_dist = [(1, 0.45), (2, 0.27), (3, 0.14), (4, 0.08), (5, 0.04), (6, 0.02)]
        drafts: list[tuple[datetime, Customer, str, str, list[tuple[Product, int, Decimal, Decimal]]]] = []

        for d, w in zip(days, weights, strict=True):
            n_cust = bisect.bisect_right(cust_dates, d)
            if n_cust == 0:
                continue
            day_start = datetime(d.year, d.month, d.day, tzinfo=IST)
            years = (d - HISTORY_START).days / 365.0
            channel_w = [(c, max(0.01, c[3] + c[4] * years)) for c in ref.CHANNELS]
            festive = any(-10 <= (d - f).days <= 2 for f in festivals)
            for _ in range(self._poisson(base * w)):
                placed = day_start + timedelta(hours=self.rng.choices(range(24), hour_weights)[0],
                                               minutes=self.rng.randrange(60), seconds=self.rng.randrange(60))
                cust = None
                for _attempt in range(6):  # churned customers rarely come back
                    idx = bisect.bisect_left(cust_cum, self.rng.random() * cust_cum[n_cust - 1])
                    cust = self.customers[min(idx, n_cust - 1)]
                    if cust.active_until >= d:
                        break
                n_prod = bisect.bisect_right(prod_created, placed)
                if n_prod == 0:
                    continue
                attrs = cust.attrs_at(placed)
                channel = self._weighted(channel_w)[0]
                ship_state = attrs["state_code"] if self.rng.random() > 0.07 else self._weighted(
                    [(r[0], r[4]) for r in ref.REGIONS])
                n_items = min(self._weighted(items_dist), n_prod)
                chosen: list[Product] = []
                while len(chosen) < n_items:
                    j = bisect.bisect_left(prod_cum, self.rng.random() * prod_cum[n_prod - 1])
                    prod = self.products[min(j, n_prod - 1)]
                    if prod not in chosen:
                        chosen.append(prod)
                lines = []
                for prod in chosen:
                    _, price, _cost, _ = prod.version_at(placed)
                    if price < 500:
                        qty = self._weighted([(1, 0.5), (2, 0.25), (3, 0.12), (4, 0.07), (6, 0.06)])
                    elif price < 3000:
                        qty = self._weighted([(1, 0.75), (2, 0.18), (3, 0.07)])
                    else:
                        qty = self._weighted([(1, 0.93), (2, 0.07)])
                    if attrs["segment"] == "Business" and self.rng.random() < 0.3:
                        qty *= self.rng.choice([2, 3, 5])
                    pct = self._weighted([(0, 0.40), (5, 0.18), (10, 0.18), (15, 0.12), (20, 0.08), (30, 0.04)]
                                         if festive else
                                         [(0, 0.58), (5, 0.16), (10, 0.14), (15, 0.07), (20, 0.04), (30, 0.01)])
                    lines.append((prod, qty, price, money(price * qty * pct / 100)))
                drafts.append((placed, cust, channel, ship_state, lines))

        drafts.sort(key=lambda x: (x[0], x[1].customer_id))
        item_seq = 0
        for n, (placed, cust, channel, ship_state, lines) in enumerate(drafts, start=1):
            gross = sum((price * qty for _, qty, price, _ in lines), Decimal(0))
            fee = {"APP": Decimal(0) if gross >= 999 else Decimal(49),
                   "WEB": Decimal(0) if gross >= 999 else Decimal(49),
                   "MKT": Decimal(0) if gross >= 499 else Decimal(40),
                   "STORE": Decimal(0),
                   "CALL": Decimal(0) if gross >= 1499 else Decimal(79)}[channel]
            events = [(placed, "PENDING")]
            r = self.rng.random()
            if channel == "STORE":
                events.append((placed + timedelta(minutes=5), "DELIVERED"))
                if r < 0.03:
                    events.append((placed + timedelta(days=self.rng.uniform(2, 12)), "REFUNDED"))
            elif r < 0.065:
                events.append((placed + timedelta(hours=self.rng.uniform(1, 20)), "CANCELLED"))
            else:
                shipped = placed + timedelta(hours=self.rng.uniform(6, 40))
                delivered = shipped + timedelta(days=self.rng.uniform(1, 5))
                events += [(shipped, "SHIPPED"), (delivered, "DELIVERED")]
                if r < 0.12:
                    events.append((delivered + timedelta(days=self.rng.uniform(3, 20)), "REFUNDED"))
            events = [(t.replace(microsecond=0), s) for t, s in events]
            items = []
            for prod, qty, price, discount in lines:
                item_seq += 1
                items.append(Item(f"I{item_seq:09d}", prod.product_id, qty, price, discount, placed))
            order = Order(f"O{n:08d}", cust, placed, channel, ship_state, money(fee), events, items)
            order.first_batch = batch_of(placed)
            self.orders.append(order)

    def assign_late_arrivals_and_corrections(self) -> None:
        """Offline orders synced late (next batch) and a few discount corrections in batch 2."""
        changed_b2 = {c.customer_id for c in self.customers
                      if any(CUTOFFS[0] <= t < CUTOFFS[1] for t, _ in c.changes)}
        for k in (0, 1):
            cutoff = CUTOFFS[k]
            cands = [o for o in self.orders
                     if o.channel in ("STORE", "CALL") and cutoff - timedelta(days=12) <= o.placed < cutoff]
            # prefer customers whose SCD2 version changes in the next batch (historical attribution demo)
            cands.sort(key=lambda o: (o.customer.customer_id not in changed_b2 if k == 0 else True, o.order_id))
            preferred = [o for o in cands if k == 0 and o.customer.customer_id in changed_b2][:5]
            preferred_ids = {o.order_id for o in preferred}
            rest = [o for o in cands if o.order_id not in preferred_ids]
            n_late = max(3, len(cands) // 6)
            chosen = preferred + self.rng.sample(rest, min(len(rest), max(0, n_late - len(preferred))))
            for o in chosen:
                o.first_batch = k + 2
                self.late_orders.add(o.order_id)
        dec = [o for o in self.orders if o.first_batch == 1 and o.placed >= CUTOFFS[0] - timedelta(days=31)]
        for o in self.rng.sample(dec, max(2, len(dec) // 300)):
            item = o.items[0]
            when = self._uniform_ts(CUTOFFS[0] + timedelta(days=2), CUTOFFS[1] - timedelta(days=5))
            new_disc = Decimal(0) if item.discount > 0 else money(item.unit_price * item.quantity * Decimal("0.05"))
            item.correction = (when, new_disc)

    # -- output -----------------------------------------------------------------
    def generate(self, out_dir: Path) -> list[Path]:
        self.build_suppliers()
        self.build_customers()
        self.build_products()
        self.build_dimension_changes()
        self.build_orders()
        self.assign_late_arrivals_and_corrections()
        root = out_dir / self.profile
        paths = []
        for k in (1, 2, 3):
            rows, expected, notes = self._batch_rows(k)
            paths.append(self._write_batch(root / f"batch_{k:03d}", k, rows, expected, notes))
        return paths

    def _batch_rows(self, k: int):
        start, cutoff = WINDOW_STARTS[k - 1], CUTOFFS[k - 1]
        prev_cutoff = CUTOFFS[k - 2] if k > 1 else None
        rows: dict[str, list[list[str]]] = {name: [] for name in FILE_ORDER}
        expected: dict[str, dict[str, int]] = {}
        notes: dict[str, int] = {}
        ref_ts = ts(datetime(2021, 1, 1, 9, tzinfo=IST))

        if k == 1:
            rows["regions"] = [[c, n, r, "India", ref_ts] for c, n, r, _, _ in ref.REGIONS]
            rows["channels"] = [[c, n, cat, ref_ts] for c, n, cat, _, _ in ref.CHANNELS]
        new_cats = [c for c in ref.CATEGORIES if c[5] == k]
        cat_ts = ref_ts if k == 1 else ts(CUTOFFS[0] + timedelta(days=3))
        rows["categories"] = [[c[0], c[1], c[2] or "", cat_ts] for c in new_cats]
        for s in self.suppliers:
            if start <= s["created"] < cutoff or (k == 1 and s["created"] < cutoff):
                rows["suppliers"].append([s["supplier_id"], s["supplier_name"], s["country"], ts(s["created"])])
        for when, sid, new_name in self.supplier_renames:
            if start <= when < cutoff and k > 1:
                s = next(x for x in self.suppliers if x["supplier_id"] == sid)
                rows["suppliers"].append([sid, new_name, s["country"], ts(when)])
                notes["supplier_renames"] = notes.get("supplier_renames", 0) + 1

        # customers: new registrations + SCD changes in this window
        for c in self.customers:
            if (k == 1 and c.created < cutoff) or (k > 1 and start <= c.created < cutoff):
                a = c.attrs_at(c.created)
                rows["customers"].append(self._customer_row(c, a, c.created))
            for when, _change in c.changes:
                if k > 1 and start <= when < cutoff and c.created < start:
                    rows["customers"].append(self._customer_row(c, c.attrs_at(when), when))
                    notes["customer_changes"] = notes.get("customer_changes", 0) + 1

        for p in self.products:
            if (k == 1 and p.created_at < cutoff) or (k > 1 and start <= p.created_at < cutoff):
                rows["products"].append(self._product_row(p, p.versions[0], p.created_at))
            for v in p.versions[1:]:
                if k > 1 and start <= v[0] < cutoff:
                    rows["products"].append(self._product_row(p, v, v[0]))
                    notes["product_changes"] = notes.get("product_changes", 0) + 1

        for o in self.orders:
            status, when = o.status_at(cutoff)
            if o.placed >= cutoff:
                continue
            if o.first_batch == k:
                rows["orders"].append(self._order_row(o, status, when))
                rows["order_items"] += [self._item_row(o, it) for it in o.items]
                if o.order_id in self.late_orders:
                    notes["late_arriving_orders"] = notes.get("late_arriving_orders", 0) + 1
            elif o.first_batch < k and prev_cutoff is not None:
                prev_status, _ = o.status_at(prev_cutoff)
                if prev_status != status:
                    rows["orders"].append(self._order_row(o, status, when))
                    notes["order_status_updates"] = notes.get("order_status_updates", 0) + 1
            if k == 2:
                for it in o.items:
                    if it.correction and o.first_batch == 1:
                        rows["order_items"].append(self._item_row(o, it, corrected=True))
                        notes["item_corrections"] = notes.get("item_corrections", 0) + 1

        if k == 3:
            expected = self._inject_quality_issues(rows, notes)
        return rows, expected, notes

    def _customer_row(self, c: Customer, a: dict[str, str], when: datetime) -> list[str]:
        return [c.customer_id, a["full_name"], a["email"], a["segment"], a["city"], a["state_code"],
                c.reg_date.isoformat(), ts(when)]

    def _product_row(self, p: Product, v, when: datetime) -> list[str]:
        return [p.product_id, v[3], p.category_id, p.supplier_id, f"{v[2]:.2f}", f"{v[1]:.2f}",
                ts(p.created_at), ts(when)]

    def _order_row(self, o: Order, status: str, when: datetime) -> list[str]:
        return [o.order_id, o.customer.customer_id, ts(o.placed), o.channel, o.ship_state, status,
                f"{o.shipping_fee:.2f}", ts(when)]

    def _item_row(self, o: Order, it: Item, corrected: bool = False) -> list[str]:
        disc, when = (it.correction[1], it.correction[0]) if corrected and it.correction else (it.discount, it.updated_at)
        return [it.item_id, o.order_id, it.product_id, str(it.quantity), f"{it.unit_price:.2f}", f"{disc:.2f}", ts(when)]

    def _inject_quality_issues(self, rows: dict[str, list[list[str]]], notes: dict[str, int]) -> dict[str, dict[str, int]]:
        """Deterministic, countable defects for batch 3. Each injected row has exactly one defect."""
        rng = self.rng
        exp: dict[str, dict[str, int]] = {"customers": {}, "orders": {}, "order_items": {}}

        def bump(entity: str, category: str, n: int = 1) -> None:
            exp[entity][category] = exp[entity].get(category, 0) + n

        win_start, cutoff = CUTOFFS[1], CUTOFFS[2]
        t = lambda: ts(self._uniform_ts(win_start + timedelta(days=2), cutoff - timedelta(days=2)))  # noqa: E731
        # --- customers
        new_cust = [r for r in rows["customers"] if r[7] >= ts(win_start) and r[6] >= win_start.date().isoformat()]
        for r in new_cust[:2]:
            rows["customers"].append(list(r))
            bump("customers", "DUPLICATE")
        for i in range(3):
            rows["customers"].append([f"C9{i:06d}", "Test Missingsegment", f"bad.segment.{i}@example.com", "",
                                      "Pune", "MH", "2026-04-01", t()])
            bump("customers", "MISSING_REQUIRED_FIELD")
        for i in range(2):
            rows["customers"].append([f"C9{i + 10:06d}", "Test Unknownstate", f"bad.state.{i}@example.com",
                                      "Standard", "Atlantis", "ZZ", "2026-04-01", t()])
            bump("customers", "MISSING_FOREIGN_KEY")
        # registered well before the stale timestamp, so the ONLY defect is the ordering
        changed_b2 = [c for c in self.customers
                      if c.created < CUTOFFS[0] - timedelta(days=40)
                      and any(CUTOFFS[0] <= w < CUTOFFS[1] for w, ch in c.changes if "segment" in ch)]
        for c in changed_b2[:3]:
            a = c.attrs_at(CUTOFFS[1])
            stale = dict(a, segment=next(s for s, _ in ref.SEGMENTS if s != a["segment"]))
            rows["customers"].append(self._customer_row(c, stale, CUTOFFS[0] - timedelta(days=20)))
            bump("customers", "LATE_ARRIVING_CHANGE")

        # --- orders: bogus orders, each with two items that are then orphaned
        old_customer = self.customers[0]
        prod_ids = [p.product_id for p in self.products if p.created_at < CUTOFFS[0]][:2]
        bad_orders = [("INVALID_DATE", {"order_ts": v}) for v in
                      ("2026-02-30T10:00:00+05:30", "2026-13-01T10:00:00+05:30", "not-a-date", "2026/05/01 10:00")]
        bad_orders += [("UNSUPPORTED_VALUE", {"status": "LOST"})] * 3
        bad_orders += [("MISSING_FOREIGN_KEY", {"customer_id": "C9999999"})] * 3
        bad_orders += [("MISSING_REQUIRED_FIELD", {"channel_code": ""})] * 2
        bad_orders += [("MALFORMED_NUMERIC", {"shipping_fee": "4O.00"})] * 2
        bad_orders += [("NEGATIVE_AMOUNT", {"shipping_fee": "-49.00"})] * 2
        cols = FILE_COLUMNS["orders"]
        for i, (category, override) in enumerate(bad_orders):
            placed = self._uniform_ts(win_start + timedelta(days=2), cutoff - timedelta(days=3))
            row = {"order_id": f"O9{i:07d}", "customer_id": old_customer.customer_id, "order_ts": ts(placed),
                   "channel_code": "WEB", "ship_state_code": old_customer.state, "status": "DELIVERED",
                   "shipping_fee": "0.00", "updated_at": ts(placed + timedelta(hours=1))}
            row.update(override)
            rows["orders"].append([row[c] for c in cols])
            bump("orders", category)
            for j, pid in enumerate(prod_ids):
                rows["order_items"].append([f"I98{i:04d}{j}", row["order_id"], pid, "1", "499.00", "0.00",
                                            row["updated_at"]])
                bump("order_items", "MISSING_FOREIGN_KEY")

        # --- order items attached to VALID batch-3 orders
        valid_items = [r for r in rows["order_items"] if r[0].startswith("I0")]
        b3_items = [r for r in valid_items if r[6] >= ts(win_start)]
        for r in rng.sample(b3_items, 25):
            rows["order_items"].append(list(r))
            bump("order_items", "DUPLICATE")
        host = b3_items[0]
        seq = iter(range(1, 1000))

        def bad_item(**over: str) -> list[str]:
            base = {"order_item_id": f"I99{next(seq):07d}", "order_id": host[1], "product_id": host[2],
                    "quantity": "1", "unit_price": host[4], "discount_amount": "0.00", "updated_at": host[6]}
            base.update(over)
            return [base[c] for c in FILE_COLUMNS["order_items"]]

        for q in ["0"] * 6 + ["-2"] * 4:
            rows["order_items"].append(bad_item(quantity=q))
            bump("order_items", "INVALID_QUANTITY")
        for _ in range(5):
            rows["order_items"].append(bad_item(unit_price="-499.00"))
            bump("order_items", "NEGATIVE_AMOUNT")
        for _ in range(3):
            rows["order_items"].append(bad_item(discount_amount="-10.00"))
            bump("order_items", "NEGATIVE_AMOUNT")
        for _ in range(4):
            rows["order_items"].append(bad_item(unit_price="12,50"))
            bump("order_items", "MALFORMED_NUMERIC")
        for _ in range(4):
            rows["order_items"].append(bad_item(quantity="two"))
            bump("order_items", "MALFORMED_NUMERIC")
        for _ in range(6):
            rows["order_items"].append(bad_item(product_id="P9999999"))
            bump("order_items", "MISSING_FOREIGN_KEY")
        for _ in range(3):
            rows["order_items"].append(bad_item(product_id=""))
            bump("order_items", "MISSING_REQUIRED_FIELD")
        for _ in range(3):
            rows["order_items"].append(bad_item(discount_amount=f"{Decimal(host[4]) + 100:.2f}"))
            bump("order_items", "BUSINESS_RULE_VIOLATION")
        # two physically malformed CSV lines (wrong column count) - caught in Python extraction
        rows["order_items"].append(["I9900000998", "O00000001"])
        rows["order_items"].append(["I9900000999", "O00000001", "P00001", "1", "10.00", "0.00", ts(win_start), "extra"])
        bump("order_items", "MALFORMED_ROW", 2)

        # --- idempotent re-deliveries: unchanged batch-2 rows sent again (overlapping extract)
        b2_orders = [o for o in self.orders if o.first_batch == 2 and o.status_at(CUTOFFS[1]) == o.status_at(CUTOFFS[2])]
        for o in b2_orders[:20]:
            status, when = o.status_at(CUTOFFS[1])
            rows["orders"].append(self._order_row(o, status, when))
        for o in b2_orders[20:35]:
            rows["order_items"].append(self._item_row(o, o.items[0]))
        notes["unchanged_redeliveries"] = min(20, len(b2_orders)) + max(0, min(15, len(b2_orders) - 20))
        return {e: dict(sorted(v.items())) for e, v in exp.items()}

    def _write_batch(self, path: Path, k: int, rows, expected, notes) -> Path:
        path.mkdir(parents=True, exist_ok=True)
        files = {}
        for name in FILE_ORDER:
            fp = path / f"{name}.csv"
            with fp.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, lineterminator="\n")
                w.writerow(FILE_COLUMNS[name])
                w.writerows(rows[name])
            files[f"{name}.csv"] = {"sha256": sha256_file(fp), "rows": len(rows[name])}
        manifest = {
            "batch_id": f"{self.profile}-b{k:03d}",
            "sequence_no": k,
            "profile": self.profile,
            "seed": self.seed,
            "synthetic": True,
            "description": "SYNTHETIC data generated by DataPulse; not real customers, products or companies.",
            "extracted_at": ts(CUTOFFS[k - 1] + EXTRACT_DELAY),
            "window_end": ts(CUTOFFS[k - 1]),
            "currency": "INR",
            "timezone": "Asia/Kolkata",
            "files": files,
            "content_checksum": content_checksum({n: f["sha256"] for n, f in files.items()}),
            "expected_rejections": expected,
            "notes": dict(sorted(notes.items())),
        }
        (path / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return path


def _cumsum(values):
    total = 0.0
    for v in values:
        total += v
        yield total


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def content_checksum(file_hashes: dict[str, str]) -> str:
    """Batch identity: sha256 over 'name:sha256' lines of every data file, sorted by name."""
    payload = "\n".join(f"{name}:{file_hashes[name]}" for name in sorted(file_hashes))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def generate(profile: str = "small", seed: int = 42, out_dir: Path | str = "data/generated") -> list[Path]:
    return SyntheticSource(profile, seed).generate(Path(out_dir))
