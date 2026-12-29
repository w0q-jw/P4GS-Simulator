#!/usr/bin/env python3
"""Parallel experiment runner for the WP3 k-sensitivity matrix.

Launches src/Main.py (unmodified) once per (CI configuration, k) combination,
concurrently across a configurable worker pool, and records per-mechanism
timing, job counts and exit status to experiment_runtimes.csv.

Each invocation runs all four Scheduling Mechanisms (that is how
ExperimentRunner.run_all works; it is not changed here). baseline and temporal
are always routed with origin_site and so never depend on k -- see
ci_scenarios.K_INVARIANT_MECHANISMS -- so only the k=0 invocation of each CI
configuration is treated as canonical for them. This means the 8x4 = 32
invocations below yield 8x4x2 = 64 canonical spatial/combinational results plus
8x2 = 16 canonical baseline/temporal results, matching the brief's "64
Spatial/Combinational runs" exactly while never recomputing k-invariant
mechanisms unnecessarily.

Usage examples:
    # generate configs first
    python3 wp3_k_sensitivity/generate_configs.py

    # smoke test: a single, short-duration run (see --smoke-seconds)
    python3 wp3_k_sensitivity/run_matrix.py --smoke --ci A --k 0 --workers 1

    # full matrix, 4 workers (default), resuming any already-completed runs
    python3 wp3_k_sensitivity/run_matrix.py --workers 4

    # only re-run combinational for CI config H at k=2
    python3 wp3_k_sensitivity/run_matrix.py --ci H --k 2 --mechanisms combinational --force
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ci_scenarios import (  # noqa: E402
    ALL_MECHANISMS,
    K_INVARIANT_MECHANISMS,
    SEED,
    build_experiment_plan,
    format_k,
)
from parse_results import (  # noqa: E402
    find_run_dir_in_stdout,
    parse_carbon_savings,
    parse_mechanism_summary,
    parse_mechanism_timing,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIGS_DIR = os.path.join(TOOL_DIR, "configs")
DEFAULT_RESULTS_DIR = os.path.join(TOOL_DIR, "results")

CSV_FIELDS = [
    "experiment_start_timestamp_utc", "experiment_finish_timestamp_utc",
    "runtime_seconds", "runtime_minutes", "runtime_hours",
    "ci_configuration", "k_value", "scheduling_mechanism",
    "is_canonical", "completed_successfully",
    "jobs_simulated", "jobs_completed",
    "simulated_hours", "workers", "process_exit_code", "run_dir",
]

_csv_lock = threading.Lock()


def select_units(plan, ci_filter, k_filter, mechanism_filter):
    """Filter the 32-unit plan by CI letter / k / mechanism.

    baseline and temporal do not depend on k (see module docstring), so if the
    mechanism filter asks for either of them, the k=0 unit for that CI letter is
    pulled in regardless of the k filter (there is nowhere else they could come
    from); this is reported to stdout so it is never a silent surprise.
    """
    mech_filter = set(mechanism_filter or ALL_MECHANISMS)
    selected = []
    for unit in plan:
        if ci_filter and unit.ci_letter not in ci_filter:
            continue
        wants_k_dependent = mech_filter & {"spatial", "combinational"}
        wants_k_invariant = mech_filter & set(K_INVARIANT_MECHANISMS)

        k_matches = (not k_filter) or (unit.k in k_filter)
        is_the_k0_source = unit.k == 0

        keep = False
        if wants_k_dependent and k_matches:
            keep = True
        if wants_k_invariant and is_the_k0_source:
            if not k_matches:
                print(f"NOTE: {unit.ci_letter} baseline/temporal requested but k={sorted(k_filter)} "
                      f"does not include 0 -- using the k=0 run anyway (baseline/temporal are k-invariant).")
            keep = True
        if keep:
            # Restrict which mechanisms of this unit we actually report as canonical,
            # intersected with what was asked for.
            reportable = tuple(m for m in unit.canonical_mechanisms if m in mech_filter) or unit.canonical_mechanisms
            selected.append(unit.__class__(ci_letter=unit.ci_letter, k=unit.k, canonical_mechanisms=reportable))
    # De-duplicate (an (ci,k) unit can be pulled in by both branches above).
    dedup = {}
    for u in selected:
        if u.run_id in dedup:
            merged = tuple(sorted(set(dedup[u.run_id].canonical_mechanisms) | set(u.canonical_mechanisms)))
            dedup[u.run_id] = u.__class__(ci_letter=u.ci_letter, k=u.k, canonical_mechanisms=merged)
        else:
            dedup[u.run_id] = u
    return list(dedup.values())


def unit_paths(unit, configs_dir, results_dir):
    config_path = os.path.join(configs_dir, unit.ci_letter, f"k{format_k(unit.k)}", "config.json")
    status_dir = os.path.join(results_dir, unit.ci_letter, f"k{format_k(unit.k)}")
    return config_path, status_dir


def run_one_unit(unit, configs_dir, results_dir, workers, python_exe, force, smoke_seconds, timeout):
    config_path, status_dir = unit_paths(unit, configs_dir, results_dir)
    os.makedirs(status_dir, exist_ok=True)
    done_marker = os.path.join(status_dir, "DONE")
    status_json = os.path.join(status_dir, "status.json")

    if os.path.exists(done_marker) and not force:
        print(f"SKIP  (already done) {unit.run_id}")
        return load_cached_rows(status_json)

    claim_path = os.path.join(status_dir, "RUNNING.pid")
    if os.path.exists(claim_path) and not force:
        # Another (possibly earlier, crashed) process claimed this unit.
        age = time.time() - os.path.getmtime(claim_path)
        if age < 3600:
            print(f"SKIP  (claimed {age:.0f}s ago, possibly still running) {unit.run_id}")
            return []
        print(f"WARN  stale claim for {unit.run_id} ({age:.0f}s old) -- re-running")

    with open(claim_path, "w") as f:
        f.write(f"{os.getpid()}\n{datetime.now(timezone.utc).isoformat()}\n")

    if not os.path.isfile(config_path):
        raise FileNotFoundError(
            f"No generated config for {unit.run_id} at {config_path}. "
            f"Run generate_configs.py first."
        )

    run_config_path = config_path
    if smoke_seconds:
        run_config_path = _write_smoke_config(config_path, status_dir, smoke_seconds)

    env = dict(os.environ)
    env.update({
        "ORACLE_SEED": str(SEED),
        "ORACLE_CONFIG": run_config_path,
        "MPLBACKEND": "Agg",
        "PYTHONDONTWRITEBYTECODE": "1",
    })

    stdout_path = os.path.join(status_dir, "stdout.txt")
    stderr_path = os.path.join(status_dir, "stderr.txt")

    start_dt = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [python_exe, os.path.join("src", "Main.py")],
            cwd=REPO_ROOT, env=env,
            stdout=open(stdout_path, "w"), stderr=open(stderr_path, "w"),
            timeout=timeout,
        )
        exit_code = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired:
        exit_code = None
        timed_out = True
    t1 = time.perf_counter()
    finish_dt = datetime.now(timezone.utc)

    os.remove(claim_path)

    run_dir = None
    if os.path.isfile(stdout_path):
        run_dir = find_run_dir_in_stdout(open(stdout_path, errors="replace").read())

    success = (exit_code == 0) and not timed_out and run_dir is not None
    rows = build_runtime_rows(unit, run_dir, start_dt, finish_dt, t1 - t0, workers, exit_code, success)

    status = {
        "run_id": unit.run_id, "ci_configuration": unit.ci_letter, "k": unit.k,
        "canonical_mechanisms": list(unit.canonical_mechanisms),
        "config_path": run_config_path, "run_dir": run_dir,
        "exit_code": exit_code, "timed_out": timed_out, "success": success,
        "wall_clock_seconds": t1 - t0,
        "start_utc": start_dt.isoformat(), "finish_utc": finish_dt.isoformat(),
        "workers": workers, "smoke": bool(smoke_seconds),
    }
    with open(status_json, "w") as f:
        json.dump(status, f, indent=2)

    if success:
        with open(done_marker, "w") as f:
            f.write(finish_dt.isoformat() + "\n")
        print(f"DONE  {unit.run_id} in {t1 - t0:.1f}s -> {run_dir}")
    else:
        print(f"FAIL  {unit.run_id} exit_code={exit_code} timed_out={timed_out} "
              f"(see {stderr_path})")

    return rows


def _write_smoke_config(config_path, status_dir, smoke_seconds):
    """A short-duration copy of a generated config, for --smoke testing only."""
    cfg = json.load(open(config_path))
    cfg = copy.deepcopy(cfg)
    cfg["Simulation"]["simulation_length"] = smoke_seconds
    cfg["Simulation"]["max_drain_time"] = min(cfg["Simulation"]["max_drain_time"], smoke_seconds // 2 or 600)
    cfg["output"]["log_dir"] = os.path.join(status_dir, "logs")
    smoke_path = os.path.join(status_dir, "smoke_config.json")
    with open(smoke_path, "w") as f:
        json.dump(cfg, f, indent=2)
    return smoke_path


def build_runtime_rows(unit, run_dir, start_dt, finish_dt, wall_seconds, workers, exit_code, success):
    rows = []
    mech_timing, last_log_ts = ({}, None)
    if run_dir:
        mech_timing, last_log_ts = parse_mechanism_timing(run_dir)

    for mechanism in unit.canonical_mechanisms:
        summary = parse_mechanism_summary(run_dir, mechanism) if run_dir else None
        timing = mech_timing.get(mechanism)
        if timing and timing["start"]:
            mech_start = timing["start"]
            mech_finish = timing["finish"] or last_log_ts or finish_dt.replace(tzinfo=None)
            mech_runtime_s = max((mech_finish - mech_start).total_seconds(), 0.0)
        else:
            mech_start, mech_finish, mech_runtime_s = start_dt.replace(tzinfo=None), finish_dt.replace(tzinfo=None), wall_seconds

        rows.append({
            "experiment_start_timestamp_utc": mech_start.isoformat(),
            "experiment_finish_timestamp_utc": mech_finish.isoformat(),
            "runtime_seconds": round(mech_runtime_s, 3),
            "runtime_minutes": round(mech_runtime_s / 60, 4),
            "runtime_hours": round(mech_runtime_s / 3600, 6),
            "ci_configuration": unit.ci_letter,
            "k_value": unit.k,
            "scheduling_mechanism": mechanism,
            "is_canonical": True,
            "completed_successfully": success and summary is not None,
            "jobs_simulated": summary["jobs_generated"] if summary else None,
            "jobs_completed": summary["jobs_finished"] if summary else None,
            "simulated_hours": summary["actual_completion_hours"] if summary else None,
            "workers": workers,
            "process_exit_code": exit_code,
            "run_dir": run_dir,
        })

    # Also log the whole-process row (sum of all 4 mechanisms in this invocation),
    # useful for batch-level "per Main.py invocation" throughput accounting.
    rows.append({
        "experiment_start_timestamp_utc": start_dt.isoformat(),
        "experiment_finish_timestamp_utc": finish_dt.isoformat(),
        "runtime_seconds": round(wall_seconds, 3),
        "runtime_minutes": round(wall_seconds / 60, 4),
        "runtime_hours": round(wall_seconds / 3600, 6),
        "ci_configuration": unit.ci_letter,
        "k_value": unit.k,
        "scheduling_mechanism": "ALL_4_MECHANISMS_PROCESS",
        "is_canonical": False,
        "completed_successfully": success,
        "jobs_simulated": None,
        "jobs_completed": None,
        "simulated_hours": None,
        "workers": workers,
        "process_exit_code": exit_code,
        "run_dir": run_dir,
    })
    return rows


def load_cached_rows(status_json):
    if not os.path.isfile(status_json):
        return []
    status = json.load(open(status_json))
    unit = type("U", (), {})()
    unit.ci_letter = status["ci_configuration"]
    unit.k = status["k"]
    unit.canonical_mechanisms = tuple(status["canonical_mechanisms"])
    unit.run_id = status["run_id"]
    return build_runtime_rows(
        unit, status["run_dir"],
        datetime.fromisoformat(status["start_utc"]), datetime.fromisoformat(status["finish_utc"]),
        status["wall_clock_seconds"], status["workers"], status["exit_code"], status["success"],
    )


def append_rows_csv(csv_path, rows):
    if not rows:
        return
    with _csv_lock:
        is_new = not os.path.exists(csv_path)
        os.makedirs(os.path.dirname(csv_path), exist_ok=True)
        with open(csv_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            if is_new:
                writer.writeheader()
            for row in rows:
                writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=4, help="Concurrent worker processes (default 4; try 1,2,4,8)")
    parser.add_argument("--ci", default=None, help="Comma-separated CI letters to run (default: all A-H)")
    parser.add_argument("--k", default=None, help="Comma-separated k values to run (default: 0,0.5,1,2)")
    parser.add_argument("--mechanisms", default=None,
                         help="Comma-separated subset of baseline,spatial,temporal,combinational (default: all)")
    parser.add_argument("--configs-dir", default=DEFAULT_CONFIGS_DIR)
    parser.add_argument("--results-dir", default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--runtimes-csv", default=None,
                         help="Default: <results-dir>/experiment_runtimes.csv")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--force", action="store_true", help="Re-run even if a DONE marker exists")
    parser.add_argument("--dry-run", action="store_true", help="List the units that would run and exit")
    parser.add_argument("--smoke", action="store_true", help="Shorthand for --smoke-seconds 3600")
    parser.add_argument("--smoke-seconds", type=int, default=None,
                         help="Run with this simulation_length instead of the full 604800s (168h); for testing the runner, not for real results")
    parser.add_argument("--timeout", type=float, default=None, help="Per-invocation timeout in seconds")
    args = parser.parse_args()

    if args.smoke and args.smoke_seconds is None:
        args.smoke_seconds = 3600

    ci_filter = set(args.ci.split(",")) if args.ci else None
    k_filter = {float(x) if "." in x else int(x) for x in args.k.split(",")} if args.k else None
    # Normalise ints vs floats (0 == 0.0) so filters match ci_scenarios.K_VALUES.
    if k_filter is not None:
        k_filter = {float(x) for x in k_filter} | {int(x) for x in k_filter if float(x) == int(x)}
    mechanism_filter = args.mechanisms.split(",") if args.mechanisms else None

    plan = build_experiment_plan()
    units = select_units(plan, ci_filter, k_filter, mechanism_filter)
    if not units:
        print("Nothing selected -- check --ci/--k/--mechanisms filters.")
        return 1

    print(f"Selected {len(units)} Main.py invocation(s) "
          f"({sum(len(u.canonical_mechanisms) for u in units)} canonical mechanism results) "
          f"with {args.workers} worker(s).")
    for u in units:
        print(f"  {u.run_id:<12} canonical={','.join(u.canonical_mechanisms)}")

    if args.dry_run:
        return 0

    runtimes_csv = args.runtimes_csv or os.path.join(args.results_dir, "experiment_runtimes.csv")
    batch_start = time.perf_counter()
    batch_start_dt = datetime.now(timezone.utc)

    all_rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(
                run_one_unit, unit, args.configs_dir, args.results_dir,
                args.workers, args.python, args.force, args.smoke_seconds, args.timeout,
            ): unit
            for unit in units
        }
        for future in as_completed(futures):
            unit = futures[future]
            try:
                rows = future.result()
            except Exception as exc:  # noqa: BLE001
                print(f"ERROR {unit.run_id}: {exc!r}")
                rows = []
            append_rows_csv(runtimes_csv, rows)
            all_rows.extend(rows)

    batch_elapsed = time.perf_counter() - batch_start
    write_batch_summary(args.results_dir, batch_start_dt, batch_elapsed, args.workers, all_rows)
    print(f"\nBatch complete in {batch_elapsed:.1f}s wall-clock. Runtimes: {runtimes_csv}")
    return 0


def write_batch_summary(results_dir, start_dt, elapsed_s, workers, rows):
    mechanism_rows = [r for r in rows if r["scheduling_mechanism"] != "ALL_4_MECHANISMS_PROCESS"]
    per_run = [r["runtime_seconds"] for r in mechanism_rows]
    successes = sum(1 for r in mechanism_rows if r["completed_successfully"])
    summary = {
        "batch_start_utc": start_dt.isoformat(),
        "batch_elapsed_seconds": elapsed_s,
        "workers": workers,
        "mechanism_results": len(mechanism_rows),
        "mechanism_results_successful": successes,
        "sum_of_individual_runtimes_seconds": sum(per_run) if per_run else 0,
        "average_runtime_seconds": (sum(per_run) / len(per_run)) if per_run else None,
        "min_runtime_seconds": min(per_run) if per_run else None,
        "max_runtime_seconds": max(per_run) if per_run else None,
        "throughput_completed_per_hour": (successes / (elapsed_s / 3600)) if elapsed_s > 0 else None,
    }
    out_dir = os.path.join(results_dir, "batch_runs")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"batch_{start_dt.strftime('%Y%m%dT%H%M%SZ')}_workers{workers}.json")
    with open(path, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"Batch summary: {path}")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
