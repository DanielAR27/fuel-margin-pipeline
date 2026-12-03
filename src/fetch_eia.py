"""Download daily EIA spot prices (official XLS files) and save them as CSV."""
import io
import sys
import time
from pathlib import Path

import pandas as pd
import requests

XLS_URL = "https://www.eia.gov/dnav/pet/hist_xls/{series}d.xls"
SERIES = {
    "RWTC": ("crude_wti", "Cushing"),
    "RBRTE": ("crude_brent", "Europe"),
    "EER_EPJK_PF4_RGC_DPG": ("jet_fuel", "Gulf Coast"),
    "EER_EPD2DXL0_PF4_RGC_DPG": ("diesel", "Gulf Coast"),
    "EER_EPD2DXL0_PF4_Y35NY_DPG": ("diesel", "New York Harbor"),
    "EER_EPD2DC_PF4_Y05LA_DPG": ("diesel", "Los Angeles"),
    "EER_EPMRU_PF4_RGC_DPG": ("gasoline", "Gulf Coast"),
    "EER_EPMRU_PF4_Y35NY_DPG": ("gasoline", "New York Harbor"),
}


def _get(url: str, retries: int = 3) -> requests.Response:
    """GET with retries on transient errors."""
    for attempt in range(1, retries + 1):
        r = requests.get(url, timeout=60)
        if r.status_code == 200:
            return r
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            time.sleep(2 ** attempt)
            continue
        raise RuntimeError(f"EIA returned HTTP {r.status_code} for {url}")
    raise RuntimeError("EIA unavailable")


def fetch_prices(start: str = "2023-01-01") -> pd.DataFrame:
    start_date = pd.to_datetime(start).date()
    frames = []
    for series, (product, region) in SERIES.items():
        r = _get(XLS_URL.format(series=series))
        raw = pd.read_excel(io.BytesIO(r.content), sheet_name="Data 1", skiprows=2, engine="xlrd")
        raw = raw.iloc[:, :2].copy()
        raw.columns = ["period", "value"]
        raw["price_date"] = pd.to_datetime(raw["period"], errors="coerce").dt.date
        raw["price"] = pd.to_numeric(raw["value"], errors="coerce")
        raw = raw.dropna(subset=["price_date", "price"])
        raw = raw[raw["price_date"] >= start_date]
        raw["series"] = series
        raw["product"] = product
        raw["region"] = region
        # crude is quoted in USD/barrel; normalize to USD/gallon (42 gal/bbl)
        raw["price_usd_gal"] = raw["price"] / 42 if product.startswith("crude") else raw["price"]
        frames.append(raw[["price_date", "series", "product", "region", "price_usd_gal"]])

    df = pd.concat(frames, ignore_index=True)
    return df.sort_values(["series", "price_date"]).reset_index(drop=True)


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "data/eia_prices.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    df = fetch_prices()
    df.to_csv(out, index=False)
    print(f"{len(df)} rows -> {out}")
    print(df.groupby(["product", "region"]).agg(n=("price_date", "size"), first=("price_date", "min"), last=("price_date", "max")))
