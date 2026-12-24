import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

API_URL = "https://web-api.tp.entsoe.eu/api"
DOMAIN_BE = "10YBE----------2"  # België (bidding zone)
TZ_BRUSSELS = ZoneInfo("Europe/Brussels")

RESOLUTION_SECONDS = {
    "PT60M": 3600,
    "PT30M": 1800,
    "PT15M": 900,
}


def format_utc_period(d: dt.date, tz: ZoneInfo) -> tuple[str, str]:
    start_local = dt.datetime(d.year, d.month, d.day, 0, 0, tzinfo=tz)
    end_local = start_local + dt.timedelta(days=1)
    start_utc = start_local.astimezone(dt.timezone.utc).strftime("%Y%m%d%H%M")
    end_utc = end_local.astimezone(dt.timezone.utc).strftime("%Y%m%d%H%M")
    return start_utc, end_utc


def fetch_xml(token: str, period_start: str, period_end: str) -> bytes:
    params = {
        "securityToken": token,
        "documentType": "A44",  # Price Document (Day-ahead)
        "in_Domain": DOMAIN_BE,
        "out_Domain": DOMAIN_BE,
        "periodStart": period_start,
        "periodEnd": period_end,
    }
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "echo-show-dashboard/1.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read()


def parse_prices_xml(xml_bytes: bytes) -> dict[int, float]:
    root = ET.fromstring(xml_bytes)
    ns = {"ns": root.tag.split("}")[0].strip("{")} if "}" in root.tag else {}

    def findall(elem, path):
        if not ns:
            return elem.findall(path)
        ns_path = "/".join(f"ns:{p}" for p in path.split("/"))
        return elem.findall(ns_path, ns)

    points_by_ts: dict[int, float] = {}

    for ts_elem in findall(root, "TimeSeries"):
        for period in findall(ts_elem, "Period"):
            resolution_elems = findall(period, "resolution")
            resolution = resolution_elems[0].text.strip() if resolution_elems else "PT60M"
            step = RESOLUTION_SECONDS.get(resolution, 3600)

            start_elems = findall(period, "timeInterval/start")
            if not start_elems or not start_elems[0].text:
                continue
            start_dt = dt.datetime.fromisoformat(
                start_elems[0].text.replace("Z", "+00:00")
            ).astimezone(dt.timezone.utc)

            for point in findall(period, "Point"):
                pos_elems = findall(point, "position")
                price_elems = findall(point, "price.amount")
                if not pos_elems or not price_elems:
                    continue
                pos = int(pos_elems[0].text.strip())
                price = float(price_elems[0].text.strip())
                ts = int((start_dt + dt.timedelta(seconds=(pos - 1) * step)).timestamp())
                points_by_ts[ts] = price

    return points_by_ts


def main() -> int:
    token = os.environ.get("ENTSOE_API_TOKEN", "").strip()
    if not token:
        print("ENTSOE_API_TOKEN ontbreekt", file=sys.stderr)
        return 1

    today = dt.datetime.now(TZ_BRUSSELS).date()
    tomorrow = today + dt.timedelta(days=1)

    merged: dict[int, float] = {}

    for target_day in (today, tomorrow):
        p_start, p_end = format_utc_period(target_day, TZ_BRUSSELS)
        try:
            xml_data = fetch_xml(token, p_start, p_end)
            day_points = parse_prices_xml(xml_data)
            merged.update(day_points)
            print(f"ENTSO-E OK voor {target_day}: {len(day_points)} punten")
        except Exception as exc:
            print(f"ENTSO-E waarschuwing voor {target_day}: {exc}", file=sys.stderr)

    if not merged:
        print("Geen ENTSO-E prijspunten gevonden", file=sys.stderr)
        return 1

    sorted_ts = sorted(merged.keys())
    payload = {
        "unix_seconds": sorted_ts,
        "price": [merged[ts] for ts in sorted_ts],
        "source": "entsoe",
    }

    os.makedirs("_site", exist_ok=True)
    with open("_site/prices.json", "w", encoding="utf-8") as f:
        json.dump(payload, f)

    print(f"Geschreven naar _site/prices.json ({len(sorted_ts)} punten)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
