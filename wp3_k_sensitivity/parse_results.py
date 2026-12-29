"""Parsing helpers for ORACLE-D run output. Pure text/JSON parsing; does not
import or call anything from src/, so it cannot affect simulation behaviour.

An ORACLE-D run directory (one src/Main.py invocation) looks like:

    <run_dir>/
      simulation.log               -- timestamped log, incl. "Running X scheduling mechanism"
      multi_site_config.json
      effective_config.json
      baseline/summary.txt         (+ routing_summary.txt, <site>/summary.txt, ...)
      spatial/summary.txt, carbon_savings_summary.txt, routing_summary.txt, <site>/...
      temporal/...
      combinational/...
      charts/*.png
"""

from __future__ import annotations

import os
import re
from datetime import datetime

MECHANISM_START_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s+INFO\s+\[ExperimentRunner\.py:run_all\]\s+"
    r"Running (?P<mechanism>\w+) scheduling mechanism"
)
LOG_LINE_TS_RE = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s")
RUN_OUTPUT_DIR_RE = re.compile(r"^Run output directory:\s*(?P<path>.+)$")


def _parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S,%f")


def find_run_dir_in_stdout(stdout_text: str):
    """Main.py prints 'Run output directory: <path>' right after creating it."""
    for line in stdout_text.splitlines():
        m = RUN_OUTPUT_DIR_RE.match(line.strip())
        if m:
            return m.group("path").strip()
    return None


def parse_mechanism_timing(run_dir: str, mechanisms_in_order=("baseline", "spatial", "temporal", "combinational")):
    """Per-mechanism wall-clock start/finish, derived from simulation.log's
    "Running <mechanism> scheduling mechanism" lines (ExperimentRunner.run_all),
    without modifying or instrumenting that code.

    Returns {mechanism: {"start": datetime, "finish": datetime|None}}; finish is
    the next mechanism's start, or None for the last one found (caller should
    fill that in from the last log line / process end time).
    """
    log_path = os.path.join(run_dir, "simulation.log")
    starts = {}
    last_ts = None
    if not os.path.isfile(log_path):
        return {}, None
    with open(log_path, errors="replace") as f:
        for line in f:
            m = MECHANISM_START_RE.match(line)
            if m:
                starts[m.group("mechanism")] = _parse_ts(m.group("ts"))
            ts_m = LOG_LINE_TS_RE.match(line)
            if ts_m:
                last_ts = _parse_ts(ts_m.group("ts"))

    ordered = [m for m in mechanisms_in_order if m in starts]
    timing = {}
    for i, mech in enumerate(ordered):
        finish = ordered[i + 1] and starts[ordered[i + 1]] if i + 1 < len(ordered) else None
        timing[mech] = {"start": starts[mech], "finish": finish}
    return timing, last_ts


_INT_RE = r"(-?\d[\d,]*)"


def _search_int(pattern, text, default=None):
    m = re.search(pattern, text)
    if not m:
        return default
    return int(m.group(1).replace(",", ""))


def _search_float(pattern, text, default=None):
    m = re.search(pattern, text)
    if not m:
        return default
    return float(m.group(1))


def parse_mechanism_summary(run_dir: str, mechanism: str):
    """Parse <run_dir>/<mechanism>/summary.txt (the all-sites DataLogger summary)."""
    path = os.path.join(run_dir, mechanism, "summary.txt")
    if not os.path.isfile(path):
        return None
    text = open(path, errors="replace").read()

    result = {
        "jobs_generated": _search_int(rf"Jobs Generated\s*:\s*{_INT_RE}", text),
        "jobs_started": _search_int(rf"Jobs Started\s*:\s*{_INT_RE}", text),
        "jobs_finished": _search_int(rf"Jobs Finished\s*:\s*{_INT_RE}", text),
        "simulated_hours": _search_float(r"Total Simulated-time Duration\s*:\s*([\d.]+)\s*hours", text),
        "real_minutes": _search_float(r"Total Real-time Duration\s*:\s*([\d.]+)\s*minutes", text),
        "average_occupancy_percent": _search_float(r"Average Occupancy of all clusters\s*:\s*([\d.]+)\s*%", text),
        "energy_kwh": _search_float(r"Total energy consumed by compute\s*:\s*([\d.]+)\s*kWh", text),
        "carbon_kg": _search_float(r"Estimated CO2e emissions\s*:\s*([\d.]+)\s*kg", text),
        # Drain / completion block (present whenever max_drain_time > 0).
        "nominal_end_hours": _search_float(r"Nominal end time\s*:\s*([\d.]+)\s*hours", text),
        "actual_completion_hours": _search_float(r"Actual completion time\s*:\s*([\d.]+)\s*hours", text),
        "drain_duration_hours": _search_float(r"Drain duration\s*:\s*([\d.]+)\s*hours", text),
        "drain_finish_reason": (re.search(r"Drain finish reason\s*:\s*(\S+)", text) or [None, None])[1]
            if re.search(r"Drain finish reason\s*:\s*(\S+)", text) else None,
        "jobs_unfinished_at_end": _search_int(rf"Jobs unfinished at end\s*:\s*{_INT_RE}", text),
    }
    result["drain_cap_reached"] = result["drain_finish_reason"] == "drain_limit_reached"

    # Per-site breakdown blocks ("Jobs generated/started/finished by site").
    for block_name, key in (
        ("Jobs generated by site", "generated_by_site"),
        ("Jobs started by site", "started_by_site"),
        ("Jobs finished by site", "finished_by_site"),
    ):
        block = re.search(rf"{re.escape(block_name)}\n-+\n(?:\([^\n]*\)\n)?((?:.+\n)+?)\n", text)
        per_site = {}
        if block:
            for line in block.group(1).splitlines():
                site_m = re.match(r"\s*(\S+)\s*:\s*(\d[\d,]*)\s+\S+\s+\(\s*([\d.]+)\s*%\)", line)
                if site_m:
                    per_site[site_m.group(1)] = {
                        "count": int(site_m.group(2).replace(",", "")),
                        "percent": float(site_m.group(3)),
                    }
        result[key] = per_site
    return result


def parse_carbon_savings(run_dir: str, mechanism: str):
    """Parse <run_dir>/<mechanism>/carbon_savings_summary.txt (absent for baseline)."""
    path = os.path.join(run_dir, mechanism, "carbon_savings_summary.txt")
    if not os.path.isfile(path):
        return None
    text = open(path, errors="replace").read()
    return {
        "percentage_of_baseline_jobs_completed": _search_float(
            r"Percentage of baseline jobs completed:\s*([\d.]+)\s*%", text),
        "carbon_saved_kg": _search_float(r"Carbon saved\s*:\s*(-?[\d.]+)\s*kg", text),
        "carbon_saved_percentage": _search_float(r"Carbon saved percentage\s*:\s*(-?[\d.]+)\s*%", text),
        "energy_saved_kwh": _search_float(r"Energy saved\s*:\s*(-?[\d.]+)\s*kWh", text),
        "avg_wait_actual_hours": _search_float(r"Actual average wait time per job:\s*([\d.]+)\s*hours", text),
        "avg_wait_baseline_hours": _search_float(r"Baseline average wait time per job:\s*([\d.]+)\s*hours", text),
    }


def parse_routing_summary(run_dir: str, mechanism: str):
    """Parse <run_dir>/<mechanism>/routing_summary.txt: per-origin local-vs-moved counts."""
    path = os.path.join(run_dir, mechanism, "routing_summary.txt")
    if not os.path.isfile(path):
        return None
    text = open(path, errors="replace").read()
    sites = {}
    for site_block in re.finditer(
        r"^\s{2}(\S+):\n\s+Jobs routed\s*:\s*(\d[\d,]*)\n\s+Executed locally\s*:\s*(\d[\d,]*)\n"
        r"\s+Moved to another site\s*:\s*(\d[\d,]*)",
        text, re.MULTILINE,
    ):
        site_id, routed, local, moved = site_block.groups()
        sites[site_id] = {
            "routed": int(routed.replace(",", "")),
            "executed_locally": int(local.replace(",", "")),
            "moved_to_another_site": int(moved.replace(",", "")),
        }
    return sites
