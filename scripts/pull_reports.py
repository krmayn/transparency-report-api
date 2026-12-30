#!/usr/bin/env python3
"""Run due collectors in isolation. Only publish validated additions on a dedicated branch."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import fcntl
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from .report_sources import SOURCES, Source
else:
    from report_sources import SOURCES, Source

ROOT = Path(__file__).resolve().parents[1]
REMOVALS = "google-government-removals"


def write_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


def observations(name: str, obj: dict) -> Counter:
    """Compare observations, including duplicates, not mutable dictionary indices."""
    if name == "brazil-eca":
        return Counter((table, json.dumps(row, sort_keys=True))
                       for table in ("reports", "metrics") for row in obj[table])
    if name in (REMOVALS, "apple-transparency"):
        keys = (["periods", "countries", "requestors", "products", "reasons"]
                if name == REMOVALS else ["periods", "countries", "request_types"])
        def decode(row, indexes):
            return tuple(obj[key][index] for key, index in zip(indexes, row)) + tuple(row[len(indexes):])
        result = Counter(("rows", *decode(row, keys)) for row in obj["rows"])
        result.update(("ns_rows", *decode(row, keys[:2])) for row in obj.get("ns_rows", []))
        return result
    if not obj["columns"] or any(len(r) != len(obj["columns"]) for r in obj["rows"]):
        raise ValueError("Unexpected column count")
    return Counter(tuple(r) for r in obj["rows"])


def additions(name: str, before: dict, after: dict) -> int:
    for key in ("columns", "schema", "measures"):
        if before.get(key) != after.get(key):
            raise ValueError(f"Review changed {key}")
    old, new = observations(name, before), observations(name, after)
    if not old or not new or not old <= new:
        raise ValueError(f"Review {sum((old - new).values())} removed or revised historical rows")
    extra = new - old
    if any(k in old or n != 1 for k, n in extra.items()):
        raise ValueError("Review duplicate observations")
    if extra and "columns" in after:
        dims = [i for i, key in enumerate(after["columns"])
                if key not in ("value", "value_low", "value_high", "count_low", "count_high")]
        keys = {tuple(r[i] for i in dims) for r in old}
        for row in extra:
            key = tuple(row[i] for i in dims)
            if key in keys:
                raise ValueError("Review conflicting values for one observation")
            keys.add(key)
    return len(extra)


def collect(source: Source, upstream: Path, state: Path) -> Path:
    # Retain the last accepted raw archives so rolling feeds survive between runs.
    # Only execute the installed collector, never a file from a download.
    name = source.name
    candidate = state / "incoming" / name
    if candidate.exists():
        shutil.rmtree(candidate)
    args = source.command.split()
    if name == REMOVALS:
        (candidate / "data").mkdir(parents=True)
        (candidate / "scripts").mkdir()
        script = candidate / "scripts" / args[0]
        shutil.copyfile(ROOT / "scripts" / args[0], script)
        output = candidate / "data" / f"{name}.json"
    else:
        baseline = state / "accepted" / name
        src = upstream / name
        shutil.copytree(baseline if baseline.exists() else src, candidate,
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        script = candidate / args[0]
        shutil.copyfile(src / args[0], script)
        output = candidate / f"{name}.json"
    output.unlink(missing_ok=True)
    subprocess.run([sys.executable, str(script), *args[1:]], cwd=candidate,
                   timeout=1200, check=True)
    if not output.is_file() or output.is_symlink():
        raise ValueError("Collector produced no regular snapshot")
    return output


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def publish(changes: dict[str, Path], production: Path) -> None:
    """Test the entire proposed snapshot before changing the local release branch."""
    if git("branch", "--show-current") != "automatic/snapshots" or git("status", "--porcelain"):
        raise RuntimeError("Publication requires a clean dedicated automatic/snapshots worktree")
    previous = git("rev-parse", "HEAD")
    files = [f"data/{name}.json" for name in changes]
    try:
        for name, path in changes.items():
            shutil.copyfile(path, ROOT / "data" / f"{name}.json")
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "seed.py", "--db", f"{tmp}/test.db"], cwd=ROOT, check=True)
            subprocess.run([sys.executable, "-m", "pytest", "-q", "test_api.py",
                            "test_refresh.py"], cwd=ROOT, check=True)
        git("add", "--", *files)
        git("commit", "-m", "Refresh " + ", ".join(changes), "--", *files)
        subprocess.run(["bash", "scripts/deploy_snapshot.sh", str(production), previous[:12]],
                       cwd=ROOT, check=True)
    except BaseException:
        # This worktree is exclusively for the timer. Leave any failed commit in
        # the reflog and restore only the snapshot files owned by this run.
        if git("rev-parse", "HEAD") != previous:
            git("reset", "--soft", previous)
        git("restore", "--staged", "--worktree", "--", *files)
        raise


def run(args) -> int:
    state = args.state.resolve()
    status_file = state / "status.json"
    status = json.loads(status_file.read_text()) if status_file.exists() else {}
    today = date.today()
    changes: dict[str, Path] = {}
    failed = False
    for source in SOURCES:
        name = source.name
        item = status.setdefault(name, {})
        if args.only and name not in args.only:
            continue
        if not args.force and not source.due(item.get("success"), today):
            continue
        print(f"Checking {name} ({source.cadence})", flush=True)
        item["checked"] = datetime.now(timezone.utc).isoformat()
        try:
            output = collect(source, args.data_repo.resolve(), state)
            old = json.loads((ROOT / "data" / output.name).read_text())
            new = json.loads(output.read_text())
            n = additions(name, old, new)
            item.update(added=n, result="pending" if n else "unchanged")
            if n:
                changes[name] = output
            else:
                item["success"] = str(today)
            print(f"{name}: {n} additions", flush=True)
        except Exception as exc:
            failed = True
            item.update(result="review", error=str(exc))
            print(f"{name}: {exc}", file=sys.stderr, flush=True)
        if item["result"] != "review":
            item.pop("error", None)
        write_json(status_file, status)
    if changes and args.production:
        publish(changes, args.production.resolve())
        (state / "accepted").mkdir(exist_ok=True)
        for name in changes:
            accepted = state / "accepted" / name
            if accepted.exists():
                shutil.rmtree(accepted)
            (state / "incoming" / name).rename(accepted)
            status[name].update(result="published", success=str(today), commit=git("rev-parse", "HEAD"))
        write_json(status_file, status)
    return int(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-repo", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--production", type=Path, help="Compose directory. Omit for collection only.")
    parser.add_argument("--only", nargs="+", choices=[s.name for s in SOURCES])
    parser.add_argument("--force", action="store_true", help="Ignore last successful check")
    args = parser.parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    with (args.state / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run(args)


if __name__ == "__main__":
    sys.exit(main())
