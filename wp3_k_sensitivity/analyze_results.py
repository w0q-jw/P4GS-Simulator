#!/usr/bin/env python3
"""Build the consolidated CSVs and figures for the WP3 k-sensitivity report from
a completed (or partially completed) wp3_k_sensitivity/results/ tree.

Reads each unit's status.json + its run_dir's summary/carbon-savings/routing
text files (via parse_results.py); writes everything under
<results-dir>/analysis/.

Usage:
    python3 wp3_k_sensitivity/analyze_results.py [--results-dir DIR] [--out DIR]
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mticker  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ci_scenarios import CI_CONFIG_LETTERS, CI_CONFIG_MATRIX, K_VALUES  # noqa: E402
from parse_results import (  # noqa: E402
    parse_carbon_savings,
    parse_mechanism_summary,
    parse_routing_summary,
)

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RESULTS_DIR = os.path.join(TOOL_DIR, "results")

# Dataviz-skill reference categorical palette (light mode), adjacent-pair
# CVD-validated -- one fixed hue per CI configuration, never reassigned.
CI_COLOURS = {
    "A": "#257de0", "B": "#f47230", "C": "#00b894", "D": "#f2a600",
    "E": "#ee7fac", "F": "#008a17", "G": "#6a4ce2", "H": "#ec4647",
}
# Sequential blue ramp (reference palette), light -> dark, for the ordinal k axis.
K_SEQUENTIAL = {0: "#cce3fd", 0.5: "#6aabf1", 1: "#2370cd", 2: "#0e3d7e"}
MECHANISM_MARKERS = {"spatial": "o", "combinational": "^"}
GRID_COLOUR = "#e5e5e5"
TEXT = "#191919"
TEXT_SECONDARY = "#666666"


def discover_units(results_dir):
    """Walk <results_dir>/<ci>/k<k>/status.json for every completed unit."""
    units = []
    for ci in CI_CONFIG_LETTERS:
        ci_dir = os.path.join(results_dir, ci)
        if not os.path.isdir(ci_dir):
            continue
        for k_dir in sorted(os.listdir(ci_dir)):
            status_path = os.path.join(ci_dir, k_dir, "status.json")
            if os.path.isfile(status_path):
                units.append(json.load(open(status_path)))
    return units


def build_results_rows(units):
    rows = []
    for unit in units:
        if not unit.get("success") or not unit.get("run_dir"):
            continue
        run_dir = unit["run_dir"]
        ci = unit["ci_configuration"]
        k = unit["k"]
        for mechanism in unit["canonical_mechanisms"]:
            summary = parse_mechanism_summary(run_dir, mechanism)
            if summary is None:
                continue
            savings = parse_carbon_savings(run_dir, mechanism)  # None for baseline
            routing = parse_routing_summary(run_dir, mechanism)

            row = {
                "ci_configuration": ci,
                "desyscot_scenario": CI_CONFIG_MATRIX[ci]["DESYScot"],
                "uom_scenario": CI_CONFIG_MATRIX[ci]["UoM"],
                "ral_scenario": CI_CONFIG_MATRIX[ci]["RAL"],
                "k": k,
                "mechanism": mechanism,
                "jobs_generated": summary["jobs_generated"],
                "jobs_started": summary["jobs_started"],
                "jobs_finished": summary["jobs_finished"],
                "jobs_unfinished_at_end": summary["jobs_unfinished_at_end"],
                "average_occupancy_percent": summary["average_occupancy_percent"],
                "energy_kwh": summary["energy_kwh"],
                "carbon_kg": summary["carbon_kg"],
                "nominal_end_hours": summary["nominal_end_hours"],
                "actual_completion_hours": summary["actual_completion_hours"],
                "drain_duration_hours": summary["drain_duration_hours"],
                "drain_cap_reached": summary["drain_cap_reached"],
                "carbon_saved_kg": savings["carbon_saved_kg"] if savings else None,
                "carbon_saved_percentage": savings["carbon_saved_percentage"] if savings else None,
                "energy_saved_kwh": savings["energy_saved_kwh"] if savings else None,
                "percentage_of_baseline_jobs_completed": savings["percentage_of_baseline_jobs_completed"] if savings else None,
                "avg_wait_hours": savings["avg_wait_actual_hours"] if savings else None,
            }
            for site in ("DESYScot", "UoM", "RAL"):
                for stage, key in (("generated", "generated_by_site"), ("started", "started_by_site"),
                                   ("finished", "finished_by_site")):
                    info = summary.get(key, {}).get(site)
                    row[f"{site.lower()}_{stage}_pct"] = info["percent"] if info else None
                    row[f"{site.lower()}_{stage}_count"] = info["count"] if info else None
                if routing and site in routing:
                    row[f"{site.lower()}_moved_to_another_site"] = routing[site]["moved_to_another_site"]
                    row[f"{site.lower()}_executed_locally"] = routing[site]["executed_locally"]
            rows.append(row)
    rows.sort(key=lambda r: (r["ci_configuration"], r["mechanism"] != "baseline",
                              r["mechanism"] != "temporal", r["k"], r["mechanism"]))
    return rows


def write_csv(rows, path):
    if not rows:
        print(f"WARN: no rows for {path}")
        return
    fieldnames = list(rows[0].keys())
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {path} ({len(rows)} rows)")


def _style_axes(ax):
    ax.grid(True, axis="y", linestyle="-", linewidth=0.8, color=GRID_COLOUR, zorder=0)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(GRID_COLOUR)
    ax.tick_params(colors=TEXT_SECONDARY, labelsize=9)


def k_sensitivity_lines(rows, mechanism, value_key, ylabel, title, out_path, pct_axis=True):
    """One line per CI configuration, value_key vs k, for a single mechanism."""
    fig, ax = plt.subplots(figsize=(7.5, 5))
    by_ci = {}
    for row in rows:
        if row["mechanism"] != mechanism or row[value_key] is None:
            continue
        by_ci.setdefault(row["ci_configuration"], {})[row["k"]] = row[value_key]

    for ci in CI_CONFIG_LETTERS:
        series = by_ci.get(ci)
        if not series:
            continue
        xs = sorted(series)
        ys = [series[x] for x in xs]
        ax.plot(xs, ys, marker="o", markersize=5, linewidth=2, color=CI_COLOURS[ci], label=ci, zorder=3)

    ax.set_xlabel("Occupancy sensitivity k", color=TEXT, fontsize=10)
    ax.set_ylabel(ylabel, color=TEXT, fontsize=10)
    ax.set_title(title, color=TEXT, fontsize=12, loc="left", pad=12)
    ax.set_xticks(list(K_VALUES))
    if pct_axis:
        ax.yaxis.set_major_formatter(mticker.PercentFormatter(decimals=0))
    _style_axes(ax)
    legend = ax.legend(title="CI configuration", loc="center left", bbox_to_anchor=(1.01, 0.5),
                        frameon=False, fontsize=9)
    legend.get_title().set_fontsize(9)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {out_path}")


def tradeoff_scatter(rows, out_path):
    """Carbon savings vs DESYScot finished-job share: does spreading work off
    DESYScot (lower share) cost carbon savings? Colour = k (ordinal/sequential),
    marker shape = mechanism.
    """
    fig, ax = plt.subplots(figsize=(7, 5.5))
    for row in rows:
        if row["mechanism"] not in MECHANISM_MARKERS:
            continue
        x = row.get("desyscot_finished_pct")
        y = row.get("carbon_saved_percentage")
        if x is None or y is None:
            continue
        ax.scatter(x, y, s=60, marker=MECHANISM_MARKERS[row["mechanism"]],
                   color=K_SEQUENTIAL.get(row["k"], "#999999"),
                   edgecolor="white", linewidth=0.6, zorder=3)

    ax.set_xlabel("Jobs finished at DESYScot (%)", color=TEXT, fontsize=10)
    ax.set_ylabel("Carbon saved vs baseline (%)", color=TEXT, fontsize=10)
    ax.set_title("Concentration at DESYScot vs. carbon savings", color=TEXT, fontsize=12, loc="left", pad=12)
    _style_axes(ax)

    from matplotlib.lines import Line2D
    k_handles = [Line2D([0], [0], marker="o", color="none", markerfacecolor=col, markeredgecolor="white",
                         markersize=8, label=f"k={k}") for k, col in K_SEQUENTIAL.items()]
    mech_handles = [Line2D([0], [0], marker=m, color=TEXT_SECONDARY, linestyle="none", markersize=8, label=mech)
                     for mech, m in MECHANISM_MARKERS.items()]
    leg1 = ax.legend(handles=k_handles, title="k", loc="upper left", bbox_to_anchor=(1.01, 1.0), frameon=False, fontsize=9)
    ax.add_artist(leg1)
    ax.legend(handles=mech_handles, title="mechanism", loc="upper left", bbox_to_anchor=(1.01, 0.55), frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {out_path}")


def read_runtimes_csv(path):
    if not os.path.isfile(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def dedupe_runtime_rows(rows):
    """Keep only the latest row per (ci, k, mechanism, workers) -- re-running or
    resuming the matrix can append the same cached row more than once."""
    latest = {}
    for row in rows:
        key = (row["ci_configuration"], row["k_value"], row["scheduling_mechanism"], row["workers"])
        latest[key] = row
    return list(latest.values())


def runtime_performance_figures(runtime_rows, out_dir):
    rows = dedupe_runtime_rows(runtime_rows)
    mech_rows = [r for r in rows if r["scheduling_mechanism"] != "ALL_4_MECHANISMS_PROCESS"
                 and r["completed_successfully"] == "True"]
    if not mech_rows:
        print("WARN: no successful rows in experiment_runtimes.csv -- skipping performance figures")
        return

    # Runtime by scheduling mechanism (box-less mean +/- range bar), one bar per mechanism.
    by_mech = {}
    for r in mech_rows:
        by_mech.setdefault(r["scheduling_mechanism"], []).append(float(r["runtime_seconds"]))
    mechs = [m for m in ("baseline", "spatial", "temporal", "combinational") if m in by_mech]
    means = [sum(by_mech[m]) / len(by_mech[m]) for m in mechs]

    fig, ax = plt.subplots(figsize=(6, 4.5))
    bars = ax.bar(mechs, means, color=["#257de0", "#f47230", "#00b894", "#f2a600"][:len(mechs)], zorder=3, width=0.55)
    for bar, m in zip(bars, mechs):
        lo, hi = min(by_mech[m]), max(by_mech[m])
        ax.plot([bar.get_x() + bar.get_width() / 2] * 2, [lo, hi], color=TEXT, linewidth=1.2, zorder=4)
    ax.set_ylabel("Execution wall-clock time (s)", color=TEXT, fontsize=10)
    ax.set_title("Mean execution time per Scheduling Mechanism (range bar = min-max)",
                 color=TEXT, fontsize=11, loc="left", pad=12)
    _style_axes(ax)
    fig.tight_layout()
    path = os.path.join(out_dir, "runtime_by_mechanism.png")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {path}")

    # Throughput vs workers (only meaningful once the matrix has been run at >1 worker count).
    by_workers = {}
    for r in mech_rows:
        by_workers.setdefault(r["workers"], []).append(r)
    if len(by_workers) > 1:
        fig, ax = plt.subplots(figsize=(6, 4.5))
        worker_counts = sorted(by_workers, key=lambda w: int(w))
        avg_runtimes = [sum(float(r["runtime_seconds"]) for r in by_workers[w]) / len(by_workers[w])
                        for w in worker_counts]
        ax.plot([int(w) for w in worker_counts], avg_runtimes, marker="o", color="#257de0", linewidth=2, zorder=3)
        ax.set_xlabel("Concurrent workers", color=TEXT, fontsize=10)
        ax.set_ylabel("Mean per-mechanism runtime (s)", color=TEXT, fontsize=10)
        ax.set_title("Execution time vs. worker count", color=TEXT, fontsize=11, loc="left", pad=12)
        _style_axes(ax)
        fig.tight_layout()
        path = os.path.join(out_dir, "runtime_vs_workers.png")
        fig.savefig(path, dpi=150, bbox_inches="tight")
        plt.close(fig)
        print(f"wrote {path}")
    else:
        print("NOTE: only one worker-count present in experiment_runtimes.csv; "
              "run_matrix.py with --workers 1,2,4,8 on Azure to populate the worker-scaling comparison.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--out", default=None, help="Default: <results-dir>/analysis")
    args = parser.parse_args()

    out_dir = args.out or os.path.join(args.results_dir, "analysis")
    fig_dir = os.path.join(out_dir, "figures")
    os.makedirs(fig_dir, exist_ok=True)

    units = discover_units(args.results_dir)
    print(f"Found {len(units)} completed/attempted units under {args.results_dir}")
    rows = build_results_rows(units)
    for row in rows:
        row["desyscot_finished_pct"] = row.get("desyscot_finished_pct")  # already present
    write_csv(rows, os.path.join(out_dir, "results_summary.csv"))

    for mechanism in ("spatial", "combinational"):
        k_sensitivity_lines(
            rows, mechanism, "desyscot_finished_pct",
            "Jobs finished at DESYScot (%)",
            f"DESYScot concentration vs k -- {mechanism}",
            os.path.join(fig_dir, f"desyscot_share_vs_k_{mechanism}.png"),
        )
        k_sensitivity_lines(
            rows, mechanism, "carbon_saved_percentage",
            "Carbon saved vs baseline (%)",
            f"Carbon savings vs k -- {mechanism}",
            os.path.join(fig_dir, f"carbon_savings_vs_k_{mechanism}.png"),
        )
        k_sensitivity_lines(
            rows, mechanism, "actual_completion_hours",
            "Actual completion time (hours)",
            f"Completion time vs k -- {mechanism}",
            os.path.join(fig_dir, f"completion_time_vs_k_{mechanism}.png"),
            pct_axis=False,
        )

    tradeoff_scatter(rows, os.path.join(fig_dir, "tradeoff_scatter.png"))

    runtimes_csv = os.path.join(args.results_dir, "experiment_runtimes.csv")
    runtime_rows = read_runtimes_csv(runtimes_csv)
    if runtime_rows:
        write_csv(dedupe_runtime_rows(runtime_rows), os.path.join(out_dir, "experiment_runtimes_deduped.csv"))
        runtime_performance_figures(runtime_rows, fig_dir)
    else:
        print(f"NOTE: no {runtimes_csv} found yet -- run run_matrix.py first.")

    print(f"\nAnalysis complete: {out_dir}")


if __name__ == "__main__":
    main()
