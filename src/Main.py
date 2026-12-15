#!/usr/bin/env python3

# SPDX-License-Identifier: Apache-2.0
# ========================================================================
# Copyright 2023-2026 Deutsches Elektronen Synchrotron DESY 
#                     and the University of Glasgow
# Authors: Dwayne Spiteri and Gordon Stewart.
# 
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# 
#     http://www.apache.org/licenses/LICENSE-2.0
# 
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# The main repository houses LICENSE and NOTICE files for your infromation 
# ========================================================================

import contextlib
import sys

from simulation.Simulation import Simulation
from util import Logging
from util import ExperimentConfig
import json
import os
import logging
import numpy as np
import random

from ExperimentRunner import ExperimentRunner # Runs baseline, and all other scheduling mechanisms sequentially
from datalogger.MechanismCharts import plot_mechanism_comparison

# Main.py - entry point for a paired ORACLE-D run.
#   1. Generates a random seed.
#   2. Loads configs/config.json and the individual site configurations it lists.
#      The default config simulates one week with 600-second (10-minute) timesteps and enables three
#      sites: Scotland (Scot.json), University of Manchester (UoM.json) and Rutherford Appleton
#      Laboratory (RAL.json).
#   3. Runs a baseline simulation using immediate job submission and origin-site routing.
#   4. Runs a policy simulation using the configured scheduling settings.
#   5. Uses the same random seed for both runs so they generate comparable (identical) workloads.
#   6. Compares the baseline and policy results, then writes a carbon-savings summary.
logger = Logging.get_logger()

if __name__ == '__main__':
    
    project_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # Load the main configuration (simulation window, timestep, routing policy, list of site files, output).
    # Default is configs/config.json; the ORACLE_CONFIG environment variable can name another file
    # (the experiment GUI uses this). Site files are looked up next to the global config file.
    config_file = ExperimentConfig.config_path(project_dir)
    with open(config_file) as f:
        config = json.load(f)

    # Configs with an optional "experiment" block (e.g. from the GUI) are validated before anything runs.
    if ExperimentConfig.has_experiment(config):
        errors, warnings = ExperimentConfig.validate(config, os.path.dirname(config_file))
        for warning in warnings:
            print(f"WARNING: {warning}")
        if errors:
            for error in errors:
                print(f"CONFIG ERROR: {error}", file=sys.stderr)
            sys.exit(2)

    # Generate this run's random seed. It is reused for both the baseline and policy simulations and is
    # written to carbon_savings_summary.txt. Precedence: ORACLE_SEED, then experiment.seed, then random.
    seed_override = os.environ.get("ORACLE_SEED")
    config_seed = ExperimentConfig.configured_seed(config)
    if seed_override is not None:
        run_seed, seed_source = int(seed_override), "ORACLE_SEED"
    elif config_seed is not None:
        run_seed, seed_source = config_seed, "experiment.seed"
    else:
        run_seed, seed_source = random.randint(0, 2**32 - 1), "random"

    logger.info(f"Run seed: {run_seed}")

    output_cfg = config.setdefault("output", {})
    verbosity_raw = output_cfg.get("verbosity")
    config["output"]["verbosity"] = Logging.normalize_verbosity(verbosity_raw)

    if config["output"].get("debug", False):
        logging_level = logging.DEBUG
    else:
        logging_level = logging.INFO

    run_dir = Logging.create_run_directory(config)
    with open(os.path.join(run_dir, 'multi_site_config.json'), 'w') as outfile:
        json.dump(config, outfile, indent=4)
        outfile.write('\n')

    Logging.configure_logger(logger, logging_level, run_dir)
    logger.info(f'Writing run output to {run_dir}')
    print(f'Run output directory: {run_dir}')

    if verbosity_raw != config["output"]["verbosity"]:
        logger.warning(f"Invalid verbosity value '{verbosity_raw}', defaulting to 'high'")


    # Load the individual site configurations (cluster hardware, carbon-intensity file, jobs, temporal policy).
    config_dir = os.path.dirname(config_file)
    resolved_sites = []
    for site_path in config["sites"]:
        with open(os.path.join(config_dir, site_path)) as site_file:
            resolved_sites.append(json.load(site_file))
    config["sites"] = resolved_sites
 
    # Reshape each site into the per-cluster config dict Simulation expects.
    cluster_configs = []
    for site in config["sites"]:
        cluster_configs.append({
            "site_id": site["site_id"],
            "cluster": site["cluster"],
            "carbon_intensity": site["carbon_intensity"],
            # WP3 future extension: this already carries the complete jobs object,
            # including any future generation_profile, into both simulation runs.
            "jobs": site["jobs"],
            "savings_policy": site.get("savings_policy", "none"),
            "temporal_shifting": site.get("temporal_shifting", config["Simulation"].get("temporal_shifting", {"policy": "none"}))
        })
    # Apply the optional experiment block (temporal policy, workload level) to every site. No-op without it.
    applied = ExperimentConfig.apply_experiment(config, cluster_configs)

    # Record exactly what this run uses: settings, seed and the final per-site configuration.
    with open(os.path.join(run_dir, 'effective_config.json'), 'w') as outfile:
        json.dump({
            "config_file": config_file,
            "seed": run_seed,
            "seed_source": seed_source,
            "applied_experiment_settings": applied,
            "Simulation": config["Simulation"],
            "output": config["output"],
            "experiment": config.get("experiment"),
            "sites": cluster_configs,
        }, outfile, indent=4)
        outfile.write('\n')

    # Run the baseline simulation (its console output is suppressed).
    """
    logger.info("Running baseline simulation with no carbon savings policy") 
    print(f"Running baseline simulation with no carbon savings policy")
    random.seed(run_seed)
    np.random.seed(run_seed)
    with open(os.devnull, 'w') as devnull:
        with contextlib.redirect_stdout(devnull):
            baseline_sim = Simulation(baseline_config, baseline_cluster_configs)
            baseline_sim.start()

    # Run the policy simulation with the configured routing / temporal-shifting settings. Re-seeding with the
    # same seed reproduces the baseline's job stream, so the two runs are comparable.
    logger.info("Running actual simulation")
    print(f"Running actual simulation")
    random.seed(run_seed)
    np.random.seed(run_seed)
    sim = Simulation(config, cluster_configs)
    sim.start()
"""
    runner = ExperimentRunner(config, cluster_configs, run_dir, run_seed)
    simulations = runner.run_all()
    print("All Scheduling Mechanisms Completed.")

    # Compare every mechanism with the baseline; each summary goes in that mechanism's directory.
    baseline_sim = simulations["baseline"]
    for mechanism, sim in simulations.items():
        if mechanism == "baseline":
            continue
        print(f"\n=== {mechanism} vs baseline ===")
        comparison = sim.compare_to_baseline(baseline_sim, run_seed)
        sim.print_comparison(comparison, os.path.join(run_dir, mechanism))

    # Per-site bar charts (carbon emitted, jobs completed vs baseline) -> <run_dir>/charts/
    chart_paths = plot_mechanism_comparison(simulations, run_dir, ExperimentRunner.MECHANISMS)
    print(f"Mechanism charts written to {os.path.join(run_dir, 'charts')}")
    print(f'Simulation Finished. Check logs directory for output')

    sys.exit(0)
    #sim2 = Simulation('eveningclock') # Clock down the node at 5pm and up at 9pm
    #sim2.start()


