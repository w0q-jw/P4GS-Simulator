#!/usr/bin/env python3
"""Build reports/P4GS_WP3_k_Sensitivity_Experiments.docx from the analysis
output of analyze_results.py.

Usage:
    python3 wp3_k_sensitivity/build_report.py [--results-dir DIR] [--out PATH]
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
from collections import defaultdict

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ci_scenarios import (  # noqa: E402
    CI_CONFIG_LETTERS, CI_CONFIG_MATRIX, EXPECTED_TOTAL_JOBS, K_VALUES,
    MAX_DRAIN_TIME_S, ROUTING_POLICY, SEED, SIMULATION_LENGTH_S, TIMESTEP_S,
)

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TOOL_DIR)
DEFAULT_RESULTS_DIR = os.path.join(TOOL_DIR, "results")
DEFAULT_OUT = os.path.join(REPO_ROOT, "reports", "P4GS_WP3_k_Sensitivity_Experiments.docx")

ACCENT = RGBColor(0x25, 0x7D, 0xE0)
MUTED = RGBColor(0x66, 0x66, 0x66)


def read_csv(path):
    if not os.path.isfile(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def to_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def add_heading(doc, text, level=1):
    return doc.add_heading(text, level=level)


def add_caption(doc, text):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.italic = True
    run.font.size = Pt(9)
    run.font.color.rgb = MUTED
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    return p


def add_image(doc, path, width_in=6.0, caption=None):
    if not os.path.isfile(path):
        doc.add_paragraph(f"[figure not found: {os.path.basename(path)} -- run analyze_results.py first]")
        return
    doc.add_picture(path, width=Inches(width_in))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    if caption:
        add_caption(doc, caption)


def add_table(doc, headers, rows, widths=None):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Light Grid Accent 1"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = str(h)
        for p in hdr[i].paragraphs:
            for r in p.runs:
                r.bold = True
    for row in rows:
        cells = table.add_row().cells
        for i, value in enumerate(row):
            cells[i].text = "" if value is None else str(value)
    return table


def detect_smoke(results_dir):
    for ci in CI_CONFIG_LETTERS:
        for k in K_VALUES:
            status_path = os.path.join(results_dir, ci, f"k{k if k != int(k) else int(k)}", "status.json")
            if os.path.isfile(status_path):
                try:
                    if json.load(open(status_path)).get("smoke"):
                        return True
                except (json.JSONDecodeError, OSError):
                    continue
    return False


def group_by(rows, *keys):
    out = defaultdict(list)
    for row in rows:
        out[tuple(row[k] for k in keys)].append(row)
    return out


def mean(values):
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def build(results_dir, out_path):
    analysis_dir = os.path.join(results_dir, "analysis")
    fig_dir = os.path.join(analysis_dir, "figures")
    results_rows = read_csv(os.path.join(analysis_dir, "results_summary.csv"))
    _STRING_COLUMNS = {"ci_configuration", "desyscot_scenario", "uom_scenario", "ral_scenario",
                        "mechanism", "drain_cap_reached", "drain_finish_reason", "run_dir"}
    for row in results_rows:
        for key in list(row.keys()):
            if key not in _STRING_COLUMNS:
                row[key] = to_float(row[key])

    runtime_rows = read_csv(os.path.join(analysis_dir, "experiment_runtimes_deduped.csv"))
    batch_dir = os.path.join(results_dir, "batch_runs")
    batch_summaries = []
    if os.path.isdir(batch_dir):
        for name in sorted(os.listdir(batch_dir)):
            if name.endswith(".json"):
                batch_summaries.append(json.load(open(os.path.join(batch_dir, name))))

    is_smoke = detect_smoke(results_dir)

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    title = doc.add_heading("P4GS WP3: Occupancy-Sensitivity (k) Experiments", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph("Spatial and Combinational Scheduling Mechanisms across the A-H regional "
                             "carbon-intensity configuration matrix")
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.runs[0].italic = True
    sub.runs[0].font.color.rgb = MUTED

    if is_smoke:
        warn = doc.add_paragraph()
        run = warn.add_run(
            "NOTICE: this document was generated from a short SMOKE TEST run (reduced simulation_length), "
            "produced to validate the config generator / parallel runner / analysis / report pipeline end "
            "to end before executing the real matrix. Figures and tables below are illustrative only -- "
            "re-run generate_configs.py + run_matrix.py (full duration) + analyze_results.py + build_report.py "
            "on the Azure VM to replace them with the real 168h/96h-drain results."
        )
        run.bold = True
        run.font.color.rgb = RGBColor(0xB0, 0x30, 0x30)
        doc.add_paragraph()

    # 1. Research objectives
    add_heading(doc, "1. Research objectives", level=1)
    doc.add_paragraph(
        "Previous WP3 work investigated eight regional carbon-intensity (CI) configurations (A-H) across "
        "DESYScot, UoM and RAL under the Spatial and Combinational scheduling mechanisms, with the "
        "occupancy-sensitivity routing parameter k fixed at 0. This phase repeats that matrix at "
        f"k = {', '.join(str(k) for k in K_VALUES)} to answer two questions:"
    )
    for bullet in (
        "Does increasing k (which makes CapacityAwareCIRouting's routing score "
        "carbon_intensity x occupancy^k weight site occupancy more heavily) reduce the concentration of "
        "work previously observed at DESYScot, and if so, at what cost (or benefit) to carbon savings and "
        "job completion time?",
        "How efficiently can the 32-core Azure VM execute this experiment matrix concurrently, and what is "
        "the measured relationship between worker count and throughput?",
    ):
        doc.add_paragraph(bullet, style="List Bullet")

    # 2. Methodology
    add_heading(doc, "2. Experimental methodology and configuration matrix", level=1)
    doc.add_paragraph(
        f"Routing policy: {ROUTING_POLICY} (routing_score = carbon_intensity * occupancy^k; no origin_bias "
        "term -- confirmed with the research owner that the README's description of origin_capacity_aware_CI "
        "as the policy used in basic testing is outdated for this study)."
    )
    add_table(doc, ["Parameter", "Value", "Unchanged from previous research?"], [
        ["Random seed", str(SEED), "Yes"],
        ["Workload", f"{EXPECTED_TOTAL_JOBS:,} generated jobs", "Yes (verified: 3 sites x (1750 initial + "
                                                                  f"{SIMULATION_LENGTH_S // TIMESTEP_S} x 80 arrivals))"],
        ["Nominal simulation duration", f"{SIMULATION_LENGTH_S / 3600:.0f} hours", "Yes"],
        ["Timestep", f"{TIMESTEP_S} seconds", "Yes"],
        ["Maximum drain duration", f"{MAX_DRAIN_TIME_S / 3600:.0f} hours", "Yes"],
        ["origin_bias", "n/a (capacity_aware_CI has no origin_bias term)", "n/a"],
        ["Occupancy sensitivity k", ", ".join(str(k) for k in K_VALUES), "New: previously k=0 only"],
    ])
    doc.add_paragraph()
    doc.add_paragraph("CI configuration matrix (A-H), reused unchanged from the previous research:")
    add_table(doc, ["Test", "DESYScot", "UoM", "RAL"],
              [[letter, *(CI_CONFIG_MATRIX[letter][s] for s in ("DESYScot", "UoM", "RAL"))]
               for letter in CI_CONFIG_LETTERS])
    doc.add_paragraph()
    doc.add_paragraph(
        "Each of the 8 configurations is run at each of the 4 k values for both Spatial and Combinational "
        "(8 x 4 x 2 = 64 Spatial/Combinational results). Because src/ExperimentRunner.py pins baseline and "
        "temporal to origin_site routing regardless of k, those two mechanisms are k-invariant and are only "
        "computed once per CI configuration (from the k=0 invocation), rather than being recomputed "
        "identically four times -- see wp3_k_sensitivity/ci_scenarios.py and the k-invariance discussion in "
        "section 3. No change was made to src/globalqueue/RoutingPolicies.py, src/ExperimentRunner.py, "
        "src/simulation/Simulation.py, src/jobs/*.py or any other Scheduling Mechanism algorithm; only new, "
        "additive tooling was written (wp3_k_sensitivity/)."
    )

    # 3. Comparison against previous k=0 experiments
    add_heading(doc, "3. Comparison against the previous k=0 experiments", level=1)
    doc.add_paragraph(
        "k only reaches the Spatial and Combinational mechanisms: ExperimentRunner.build_config() forces "
        "routing={\"policy\": \"origin_site\"} for baseline and temporal unconditionally, and "
        "RoutingPolicyFactory only reads routing.k for capacity_aware_CI / origin_capacity_aware_CI. So:"
    )
    for bullet in (
        "Baseline and Temporal do NOT need to be rerun per k -- they are identical (mod RNG, and the RNG is "
        "re-seeded identically before every mechanism) across all four k values for a given CI configuration. "
        "This was verified by diffing the baseline/temporal summary.txt of the k=0 and k=2 runs for the same "
        "CI letter during pipeline testing.",
        "Any previously completed k=0 Spatial/Combinational result remains directly comparable to the k=0 "
        "arm of this sweep, provided it used the same routing policy (capacity_aware_CI, no origin_bias), the "
        "same CI scenario CSVs (data/carbon_intensity/scenarios/{high,medium,low}/*.csv and "
        "data/carbon_intensity/original/*.csv, added on this branch), seed 101 and the unscaled default "
        "workload. wp3_k_sensitivity/generate_configs.py's k=0 config is byte-for-byte equivalent, in its "
        "effective routing settings, to the shipped configs/config.json default.",
        "run_matrix.py's --resume behaviour (DONE markers per (CI, k) unit) lets previously completed k=0 "
        "runs be dropped directly into wp3_k_sensitivity/results/<CI>/k0/ and be picked up by "
        "analyze_results.py without rerunning them, provided their directory layout matches (status.json + "
        "the run_dir printed by Main.py).",
    ):
        doc.add_paragraph(bullet, style="List Bullet")

    # 4. Results: job distribution, carbon emissions, utilisation
    add_heading(doc, "4. Job distribution, carbon emissions and utilisation", level=1)
    for mechanism in ("spatial", "combinational"):
        doc.add_heading(f"{mechanism.capitalize()}", level=2)
        add_image(doc, os.path.join(fig_dir, f"desyscot_share_vs_k_{mechanism}.png"),
                   caption=f"Share of finished jobs executed at DESYScot vs k ({mechanism}), one line per CI configuration.")
        add_image(doc, os.path.join(fig_dir, f"carbon_savings_vs_k_{mechanism}.png"),
                   caption=f"Carbon savings vs baseline vs k ({mechanism}).")

    mech_rows = group_by(results_rows, "mechanism")
    doc.add_heading("Average occupancy by mechanism", level=2)
    add_table(doc, ["Mechanism", "Mean average occupancy (%)", "Mean energy (kWh)", "Mean carbon (kg)"], [
        [m, f"{mean([r['average_occupancy_percent'] for r in rows]):.1f}" if mean([r['average_occupancy_percent'] for r in rows]) is not None else "n/a",
         f"{mean([r['energy_kwh'] for r in rows]):.1f}" if mean([r['energy_kwh'] for r in rows]) is not None else "n/a",
         f"{mean([r['carbon_kg'] for r in rows]):.1f}" if mean([r['carbon_kg'] for r in rows]) is not None else "n/a"]
        for m, rows in sorted(mech_rows.items())
    ])

    # 5. Drain and completion-time comparisons
    add_heading(doc, "5. Drain and completion-time comparisons", level=1)
    for mechanism in ("spatial", "combinational"):
        add_image(doc, os.path.join(fig_dir, f"completion_time_vs_k_{mechanism}.png"),
                   caption=f"Actual completion time (nominal 168h + drain) vs k ({mechanism}).")
    drain_cap_counts = defaultdict(lambda: [0, 0])
    for row in results_rows:
        if row["mechanism"] in ("spatial", "combinational"):
            key = (row["mechanism"], row["k"])
            drain_cap_counts[key][1] += 1
            if str(row.get("drain_cap_reached")).lower() == "true":
                drain_cap_counts[key][0] += 1
    add_table(doc, ["Mechanism", "k", "Runs that hit the 96h drain cap"],
              [[m, k, f"{hit}/{total}"] for (m, k), (hit, total) in sorted(drain_cap_counts.items())])

    # 6. Effect of different k values
    add_heading(doc, "6. Analysis of the effects of different k values", level=1)
    doc.add_paragraph(
        "Increasing k raises the weight CapacityAwareCIRouting gives to a site's current occupancy relative "
        "to its carbon intensity (routing_score = CI * occupancy^k). At k=0 the policy ignores occupancy "
        "entirely and routes purely on carbon intensity, which is what drove jobs toward DESYScot whenever "
        "its CI was favourable regardless of how full it already was. The figures in section 4 show, for "
        "each CI configuration, whether DESYScot's finished-job share falls as k increases from 0 to 2."
    )
    add_image(doc, os.path.join(fig_dir, "tradeoff_scatter.png"),
               caption="Carbon savings vs DESYScot concentration, coloured by k, across all CI configurations and both mechanisms.")
    doc.add_paragraph(
        "Where points for higher k sit to the left (lower DESYScot share) and at a similar or higher height "
        "(similar or better carbon savings) than k=0, raising k both balances load and preserves savings. "
        "Where higher-k points drop noticeably in carbon savings, more balanced utilisation is coming at a "
        "carbon cost for that CI configuration -- see the per-configuration lines in section 4 for which "
        "configurations (if any) show that trade-off."
    )

    # 7 & 8. Azure performance
    add_heading(doc, "7. Azure VM execution performance and parallelisation efficiency", level=1)
    if batch_summaries:
        add_table(doc, ["Batch start (UTC)", "Workers", "Results", "Succeeded", "Elapsed (s)",
                         "Sum of runtimes (s)", "Mean (s)", "Min (s)", "Max (s)", "Throughput (completed/hour)"],
                  [[b["batch_start_utc"], b["workers"], b["mechanism_results"], b["mechanism_results_successful"],
                    f'{b["batch_elapsed_seconds"]:.1f}', f'{b["sum_of_individual_runtimes_seconds"]:.1f}',
                    f'{b["average_runtime_seconds"]:.2f}' if b["average_runtime_seconds"] else "n/a",
                    f'{b["min_runtime_seconds"]:.2f}' if b["min_runtime_seconds"] else "n/a",
                    f'{b["max_runtime_seconds"]:.2f}' if b["max_runtime_seconds"] else "n/a",
                    f'{b["throughput_completed_per_hour"]:.1f}' if b["throughput_completed_per_hour"] else "n/a"]
                   for b in batch_summaries])
    else:
        doc.add_paragraph("No batch_runs/*.json found yet -- run run_matrix.py to populate this section.")
    doc.add_paragraph(
        "Each experiment's simulated duration (up to 168h nominal + 96h drain = 264h of modelled time) is "
        "reported separately from its measured wall-clock execution time in experiment_runtimes.csv "
        "(columns simulated_hours vs runtime_seconds/runtime_hours) -- the two are never conflated."
    )
    doc.add_paragraph(
        "To populate the 1-vs-2-vs-4-worker comparison, run run_matrix.py (with --force to repeat completed "
        "units) once each with --workers 1, --workers 2 and --workers 4 -- each invocation writes its own "
        "batch_runs/batch_<timestamp>_workers<N>.json and appends per-mechanism rows (tagged with their "
        "worker count) to experiment_runtimes.csv, which the table above and the figure below are built from."
    )
    add_image(doc, os.path.join(fig_dir, "runtime_vs_workers.png"),
               caption="Mean per-mechanism execution time vs worker count (populated once >1 worker count has been run).")

    # 8. Runtime tables and graphs
    add_heading(doc, "8. Measured experiment runtimes", level=1)
    add_image(doc, os.path.join(fig_dir, "runtime_by_mechanism.png"),
               caption="Mean execution wall-clock time per Scheduling Mechanism (vertical bar = observed min-max range).")
    by_mech_runtime = group_by([r for r in runtime_rows if r["scheduling_mechanism"] != "ALL_4_MECHANISMS_PROCESS"
                                 and r["completed_successfully"] == "True"], "scheduling_mechanism")
    add_table(doc, ["Mechanism", "n", "Mean runtime (s)", "Min (s)", "Max (s)"], [
        [mech, len(rows),
         f"{mean([to_float(r['runtime_seconds']) for r in rows]):.2f}",
         f"{min(to_float(r['runtime_seconds']) for r in rows):.2f}",
         f"{max(to_float(r['runtime_seconds']) for r in rows):.2f}"]
        for mech, rows in sorted(by_mech_runtime.items())
    ])
    doc.add_paragraph(
        "Full per-experiment timing (start/finish timestamps, runtime in seconds/minutes/hours, CI "
        "configuration, k, mechanism, success, jobs simulated/completed, worker count) is in "
        "experiment_runtimes.csv alongside this report's source data."
    )

    # 9. Conclusions
    add_heading(doc, "9. Conclusions and recommendations", level=1)
    if is_smoke:
        doc.add_paragraph(
            "This run used smoke-test (short-duration) data only, so no scientific conclusion is drawn here. "
            "Re-run the full matrix on the Azure VM and regenerate this report (build_report.py) to fill in "
            "this section with real findings about: (a) whether increasing k reduces DESYScot concentration "
            "across the A-H matrix, (b) the carbon-savings cost or benefit of doing so, (c) whether more "
            "balanced utilisation changes completion times or drain behaviour, and (d) the measured "
            "worker-count throughput curve on the 32-core VM (expected to be sub-linear past the number of "
            "CPU-bound mechanisms that can usefully run at once)."
        )
    else:
        doc.add_paragraph(
            "See sections 4-7 above for the measured effects of k on DESYScot concentration, carbon savings "
            "and completion time, and section 7 for the measured parallelisation efficiency on the Azure VM."
        )

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    doc.save(out_path)
    print(f"wrote {out_path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args()
    build(args.results_dir, args.out)


if __name__ == "__main__":
    main()
