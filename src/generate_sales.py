"""Generate SYNTHETIC fuel sales anchored to real EIA spot prices.

All sales are fictitious: they do not represent any real company.
Output: Parquet partitioned by date (sale_date=YYYY-MM-DD/) + a customers table.

Usage:
    python src/generate_sales.py --rows 2500000 --seed 42
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

# (product, sales region) combinations that have a real EIA spot price.
COMBOS = [
    ("jet_fuel", "Gulf Coast"),
    ("diesel", "Gulf Coast"),
    ("diesel", "New York Harbor"),
    ("diesel", "Los Angeles"),
    ("gasoline", "Gulf Coast"),
    ("gasoline", "New York Harbor"),
]
COMBO_WEIGHT = np.array([0.10, 0.20, 0.15, 0.12, 0.25, 0.18])

# Customer segment -> (mean markup over spot in USD/gal, products it buys)
SEGMENTS = {
    "airline": (0.18, ["jet_fuel"]),
    "trucking_fleet": (0.14, ["diesel"]),
    "retail_station": (0.22, ["diesel", "gasoline"]),
    "wholesale_distributor": (0.07, ["jet_fuel", "diesel", "gasoline"]),
}
SEGMENT_SHARE = {"airline": 0.08, "trucking_fleet": 0.25, "retail_station": 0.47, "wholesale_distributor": 0.20}

# Volume seasonality per product (index for months 1..12)
SEASON = {
    "jet_fuel": [0.90, 0.90, 0.95, 1.00, 1.05, 1.15, 1.20, 1.20, 1.05, 1.00, 0.95, 0.90],
    "diesel": [1.10, 1.05, 1.00, 0.95, 0.95, 0.95, 0.95, 0.95, 1.00, 1.05, 1.10, 1.15],
    "gasoline": [0.90, 0.90, 0.95, 1.00, 1.05, 1.15, 1.20, 1.15, 1.05, 1.00, 0.90, 0.90],
}


def build_customers(rng, n=600):
    segs = rng.choice(list(SEGMENT_SHARE), size=n, p=list(SEGMENT_SHARE.values()))
    return pd.DataFrame({
        "customer_id": [f"C{i:04d}" for i in range(n)],
        "segment": segs,
        "customer_markup": np.round(rng.normal(0, 0.02, n), 4),  # per-customer negotiated markup
    })


def daily_price_table(prices_csv):
    """Pivot (calendar date x product/region), forward-filled over weekends."""
    p = pd.read_csv(prices_csv, parse_dates=["price_date"])
    p = p[~p["product"].str.startswith("crude")]
    pv = p.pivot_table(index="price_date", columns=["product", "region"], values="price_usd_gal")
    full = pd.date_range(pv.index.min(), pv.index.max(), freq="D")
    return pv.reindex(full).ffill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=3_000_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--prices", default="data/eia_prices.csv")
    ap.add_argument("--out", default="data/sales")
    ap.add_argument("--dirty", type=float, default=0.0005, help="fraction of duplicate rows and of null customers")
    a = ap.parse_args()

    rng = np.random.default_rng(a.seed)
    prices = daily_price_table(a.prices)
    dates = prices.index
    customers = build_customers(rng)

    n = a.rows
    combo_idx = rng.choice(len(COMBOS), size=n, p=COMBO_WEIGHT)
    day_idx = rng.integers(0, len(dates), size=n)
    sale_date = dates[day_idx]
    product = np.array([COMBOS[i][0] for i in combo_idx])
    region = np.array([COMBOS[i][1] for i in combo_idx])

    # Drop sales by seasonality (rejection sampling) without changing the total much
    month = sale_date.month.to_numpy()
    seas = np.array([SEASON[p][m - 1] for p, m in zip(product, month)])
    keep = rng.random(n) < seas / 1.2
    product, region, sale_date, day_idx, combo_idx = (x[keep] for x in (product, region, sale_date, day_idx, combo_idx))
    n = len(product)

    # Customer: random pick among segments that buy this product
    cust = customers.reset_index(drop=True)
    customer_id = np.empty(n, dtype=object)
    markup_seg = np.empty(n)
    markup_cust = np.empty(n)
    segment = np.empty(n, dtype=object)
    for prod in ("jet_fuel", "diesel", "gasoline"):
        mask = product == prod
        pool = cust[cust["segment"].map(lambda s: prod in SEGMENTS[s][1])]
        pick = rng.integers(0, len(pool), size=mask.sum())
        customer_id[mask] = pool["customer_id"].to_numpy()[pick]
        segment[mask] = pool["segment"].to_numpy()[pick]
        markup_cust[mask] = pool["customer_markup"].to_numpy()[pick]
    markup_seg = np.array([SEGMENTS[s][0] for s in segment])

    # Price = real spot of the day + segment markup + customer markup + noise
    col_of = np.array([list(prices.columns).index(c) for c in COMBOS])
    spot = prices.to_numpy()[day_idx, col_of[combo_idx]]
    unit_price = np.round(spot + markup_seg + markup_cust + rng.normal(0, 0.03, n), 4)

    # Volume in gallons: lognormal, larger for airlines and wholesalers
    scale = np.select([segment == "airline", segment == "wholesale_distributor", segment == "trucking_fleet"],
                      [6_000, 4_000, 800], default=300)
    volume = np.round(rng.lognormal(mean=0, sigma=0.5, size=n) * scale, 0).clip(min=50)

    df = pd.DataFrame({
        "sale_id": np.arange(1, n + 1),
        "sale_date": sale_date.date,
        "product": product,
        "region": region,
        "customer_id": customer_id,
        "volume_gal": volume.astype("int64"),
        "unit_price_usd_gal": unit_price,
    })

    # Controlled dirt so the staging layer has something to clean
    k = int(len(df) * a.dirty)
    dup = df.sample(k, random_state=a.seed)
    df.loc[df.sample(k, random_state=a.seed + 1).index, "customer_id"] = None
    df = pd.concat([df, dup], ignore_index=True)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    files = 0
    for d, g in df.groupby("sale_date"):
        part = out / f"sale_date={d}"
        part.mkdir(exist_ok=True)
        g.drop(columns="sale_date").to_parquet(part / "part-0000.parquet", index=False)
        files += 1
    customers.to_csv(out.parent / "customers.csv", index=False)

    rev = (df["volume_gal"] * df["unit_price_usd_gal"]).sum()
    print(f"{len(df):,} rows ({k} duplicates, {k} without customer) in {files} partitions -> {out}")
    print(f"Total synthetic revenue: ${rev:,.0f} | customers: {len(customers)}")
    print(df.groupby("product")["volume_gal"].sum().div(1e6).round(1).rename("Mgal"))


if __name__ == "__main__":
    main()
