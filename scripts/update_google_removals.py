"""Build the dashboard from Google's full, current-format CSV in its ZIP download."""
import csv
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile

SOURCE = "https://storage.googleapis.com/transparencyreport/report-downloads/government-removals_2026-1-1_2026-6-30_en_v1.zip"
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
    result = build(sys.argv[1])
    target = Path(__file__).resolve().parents[1] / "data/google-government-removals.json"
    target.write_text(json.dumps(result, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
