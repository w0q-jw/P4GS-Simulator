#!/usr/bin/env python3
"""Generate the config.json + site JSON files for every (CI configuration, k)
combination in the k-sensitivity experiment matrix.

Does not touch configs/ (the simulator's own shipped configs) or any src/ file.
Each generated config is self-contained: config.json lists its site files by
absolute path, so src/Main.py can be pointed at it from any working directory
via the ORACLE_CONFIG environment variable, with CWD set to the repo root (so
the "data/carbon_intensity/..." paths inside each site file still resolve).

Usage:
    python3 wp3_k_sensitivity/generate_configs.py [--out DIR] [--force]
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ci_scenarios import (  # noqa: E402
    CI_CONFIG_MATRIX,
    DESIRED_STARTTIME,
    K_VALUES,
    MAX_DRAIN_TIME_S,
    ROUTING_POLICY,
    SEED,
    SIMULATION_LENGTH_S,
    SITE_TEMPLATE_FILE,
    TIMESTEP_S,
    build_experiment_plan,
    format_k,
    scenario_ci_path,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIPPED_CONFIGS_DIR = os.path.join(REPO_ROOT, "configs")
DEFAULT_OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "configs")


def load_site_template(site_id):
    path = os.path.join(SHIPPED_CONFIGS_DIR, SITE_TEMPLATE_FILE[site_id])
    with open(path) as f:
        return json.load(f)


def build_site_config(site_id, level):
    site = load_site_template(site_id)
    site["carbon_intensity"] = {
        **site["carbon_intensity"],
        **scenario_ci_path(site_id, level),
    }
    # temporal_shifting / routing are overridden per-mechanism at runtime by
    # ExperimentRunner (unmodified); what we ship here is only ever read as the
    # starting per-site template, matching configs/<Site>.json's own defaults.
    return site


def build_global_config(ci_letter, k, out_dir, log_dir):
    sites_order = ["DESYScot", "UoM", "RAL"]
    site_paths = []
    for site_id in sites_order:
        level = CI_CONFIG_MATRIX[ci_letter][site_id]
        site_cfg = build_site_config(site_id, level)
        site_filename = f"{site_id}.json"
        with open(os.path.join(out_dir, site_filename), "w") as f:
            json.dump(site_cfg, f, indent=2)
            f.write("\n")
        site_paths.append(os.path.join(out_dir, site_filename))

    routing = {"policy": ROUTING_POLICY}
    if k != 0:
        routing["k"] = k
    # k == 0 is left implicit (capacity_aware_CI defaults k to 0.0), so this is
    # byte-for-byte the same effective routing config as the shipped
    # configs/config.json default -- i.e. k=0 here *is* directly comparable with
    # any previously completed k=0 run that used that same default.

    run_label = f"{ci_letter}_k{format_k(k)}"
    config = {
        "Simulation": {
            "desired_starttime": DESIRED_STARTTIME,
            "simulation_length": SIMULATION_LENGTH_S,
            "max_drain_time": MAX_DRAIN_TIME_S,
            "timestep": TIMESTEP_S,
            "routing": routing,
        },
        "sites": site_paths,
        "output": {
            "verbosity": "medium",
            "debug": False,
            "log_dir": log_dir,
            "run_label": run_label,
        },
        "_meta": {
            "generated_by": "wp3_k_sensitivity/generate_configs.py",
            "ci_configuration": ci_letter,
            "ci_configuration_detail": CI_CONFIG_MATRIX[ci_letter],
            "k": k,
            "seed": SEED,
            "note": "seed is applied at run time via the ORACLE_SEED environment "
                    "variable, not stored here; see run_matrix.py.",
        },
    }
    config_path = os.path.join(out_dir, "config.json")
    with open(config_path, "w") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
    return config_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=DEFAULT_OUT_DIR,
                         help=f"Directory to write generated configs under (default: {DEFAULT_OUT_DIR})")
    parser.add_argument("--results-root", default=None,
                         help="output.log_dir base for generated configs (default: <out>/../results/<ci>/k<k>/logs)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing generated configs")
    args = parser.parse_args()

    out_root = os.path.abspath(args.out)
    results_root = os.path.abspath(args.results_root) if args.results_root else os.path.join(
        os.path.dirname(out_root), "results")

    plan = build_experiment_plan()
    written = []
    for unit in plan:
        unit_dir = os.path.join(out_root, unit.ci_letter, f"k{format_k(unit.k)}")
        if os.path.exists(unit_dir) and not args.force:
            print(f"SKIP  (exists) {unit_dir}")
            written.append(os.path.join(unit_dir, "config.json"))
            continue
        os.makedirs(unit_dir, exist_ok=True)
        log_dir = os.path.join(results_root, unit.ci_letter, f"k{format_k(unit.k)}", "logs")
        config_path = build_global_config(unit.ci_letter, unit.k, unit_dir, log_dir)
        written.append(config_path)
        print(f"WROTE {config_path}")

    assert len(set(written)) == len(CI_CONFIG_MATRIX) * len(K_VALUES)
    print(f"\n{len(written)} experiment configs ready under {out_root}")
    print(f"K values: {K_VALUES}")
    print(f"CI configurations: {sorted(CI_CONFIG_MATRIX)}")


if __name__ == "__main__":
    main()
