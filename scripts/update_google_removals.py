"""Build the dashboard from Google's full, current-format CSV in its ZIP download."""
import csv
import io
import json
from pathlib import Path
import sys
import re
from urllib.request import urlopen
from zipfile import ZipFile

INDEX = "https://transparencyreport.google.com/transparencyreport/api/v3/shareddata/pdf/allfilepaths?report_id=2"


def latest():
    """Resolve the latest English ZIP using Google's published download list."""
    with urlopen(INDEX, timeout=60) as response:
        data = json.loads(response.read().decode().removeprefix(")]}'"))
    records = data[0][1]
    urls = [(end, url) for _, end, lang, url, *_ in records if lang == "en" and re.fullmatch(
        r"https://storage\.googleapis\.com/transparencyreport/report-downloads/"
        r"government-removals_[0-9-]+_[0-9-]+_en_v[0-9]+\.zip", url)]
    end, url = max(urls)
    print("Google removals:", url)
    with urlopen(url, timeout=120) as response:
        result = build(io.BytesIO(response.read()))
    if not result["periods"][-1].endswith(str(end[0])) or (
            result["periods"][-1].startswith("July") != (end[1] == 12)):
        raise ValueError("ZIP does not match published reporting period")
    return result


FIELDS = "time_period country_name cldr_territory requestor product reason number_of_requests items_requested items_removed_legal items_removed_policy items_content_not_found items_not_enough_info items_no_action_taken items_content_already_removed".split()
SCHEMA = "period country requestor product reason num_requests items_requested removed_legal removed_policy not_found not_enough_info no_action already_removed".split()


def build(archive):
    with ZipFile(archive) as z:
        [file] = [p for p in z.namelist() if p.split("/")[-1] == "google-government-removal-requests.csv" and "historical" not in p and "__MACOSX" not in p]
        rows = csv.reader(io.StringIO(z.read(file).decode("utf-8-sig")))
        if next(rows) != FIELDS:
            raise ValueError("Unexpected Google CSV schema")
        data = list(rows)
    periods = sorted({r[0] for r in data}, key=lambda p: (int(p[-4:]), p.startswith("July")))
    if len(periods) < 31 or len(data) < 30040:
        raise ValueError("Incomplete release")
    out = dict(periods=periods, countries=[], country_names=[], requestors=[], products=[], reasons=[], rows=[], schema=SCHEMA)
    names = {"EUROPOL": "Europol", "INTERPOL": "Interpol", "UK": "Unknown (UK code)"}
    seen = set()
    for period, name, code, agency, product, reason, *measures in data:
        if len(measures) != 8 or not all(n.isdigit() for n in measures):
            raise ValueError(measures)
        if name == "UNKNOWN":
            name = names.get(code, f"Unknown ({code})")
        if code not in out["countries"]:
            out["country_names"].append(name)
        key = []
        for values, value in zip(("periods", "countries", "requestors", "products", "reasons"),
                                 (period, code, agency, product or "Unspecified", reason)):
            if value not in out[values]:
                out[values].append(value)
            key.append(out[values].index(value))
        if out["country_names"][key[1]] != name or tuple(key) in seen:
            raise ValueError(key)
        seen.add(tuple(key))
        out["rows"].append(key + list(map(int, measures)))
    return out


if __name__ == "__main__":
    result = latest() if sys.argv[1] == "--download" else build(sys.argv[1])
    target = Path(__file__).resolve().parents[1] / "data/google-government-removals.json"
    target.write_text(json.dumps(result, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
