"""Compare page visits in fresh processes on the same GTK display."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PERF = ROOT / "scripts/performance"


def sample(source, mode="run"):
    env = dict(os.environ, GSETTINGS_BACKEND="memory", GTK_A11Y="none")
    for key in list(env):
        if key.startswith(("TMDB", "SERU_", "PYTHONPATH")):
            del env[key]
    with tempfile.TemporaryDirectory(prefix="seru-pages-") as directory:
        Path(directory, ".isolated").touch()
        for step in ("seed", mode):
            output = subprocess.check_output(
                [sys.executable, "-Bs", PERF / "worker.py", source, directory, step],
                cwd=source, env=env, text=True, timeout=120)
        return json.loads(output.splitlines()[-1])


def resolve(revision):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"],
        cwd=ROOT, text=True).strip()


def export(commit, directory):
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", commit], cwd=ROOT, stdout=archive, check=True)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as tree:
            tree.extractall(directory, filter="data")


def summarize(runs):
    keys = runs[0].keys()
    if not keys or any(row.keys() != keys for row in runs):
        raise ValueError("Incomplete page comparison")
    summary = {}
    for key in runs[0]:
        times = [row[key]["us"] for row in runs]
        summary[key] = dict(median_us=median(times), min_us=min(times), max_us=max(times),
                            sql_limit=max(row[key]["sql"] for row in runs))
    return summary


def regressions(previous, candidate):
    if candidate.keys() != previous.keys():
        raise ValueError("Different routes in candidate and release")
    return [key for key in previous
            if candidate[key]["median_us"] * 5 > previous[key]["median_us"] * 6]


def compare(previous, candidate):
    runs = {"release": [], "candidate": []}
    sources = {"release": previous, "candidate": candidate}
    loads = []
    for pair in range(5):
        for label, source in sources.items():
            print(f"Pair {pair + 1}/5, {label}", flush=True)
            loads.append(os.getloadavg())
            runs[label].append(sample(source))
    summaries = {name: summarize(values) for name, values in runs.items()}
    warnings = regressions(summaries["release"], summaries["candidate"])
    return dict(runs=runs, summaries=summaries, load_averages=loads, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", default="HEAD")
    parser.add_argument("--release", help="Override the reference revision for manual comparisons")
    parser.add_argument("--output", type=Path, default=ROOT / "dist/performance.json")
    args = parser.parse_args()
    baseline = json.loads((PERF / "baseline.json").read_text())
    marker = ROOT / "dist/last-rpm"
    previous = resolve(args.release or (marker.read_text().strip() if marker.exists()
                                        else baseline["commit"]))
    candidate = resolve(args.candidate)
    print(f"Comparing {previous} with {candidate}")
    with tempfile.TemporaryDirectory(prefix="seru-sources-") as temp:
        a, b = Path(temp, "release"), Path(temp, "candidate")
        export(previous, a)
        export(candidate, b)
        report = compare(a, b)
    report.update(release=previous, candidate=candidate,
                  timing="mapped idle" if os.getenv("GDK_BACKEND") == "broadway" else "after paint")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Median [range] in ms, release -> candidate. Full report in {args.output}")
    for key, old in report["summaries"]["release"].items():
        new = report["summaries"]["candidate"][key]
        change = 100 * (new["median_us"] / old["median_us"] - 1)
        flag = "WARNING >20% slower" if key in report["warnings"] else ""
        print(f"{key:30} {milliseconds(old)} -> {milliseconds(new)} {change:+.2f}% {flag}")


def milliseconds(row):
    return (f'{row["median_us"]/1000:.2f} '
            f'[{row["min_us"]/1000:.2f}–{row["max_us"]/1000:.2f}]')


if __name__ == "__main__":
    main()
