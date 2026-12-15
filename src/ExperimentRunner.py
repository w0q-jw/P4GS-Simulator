import copy
import os
import random

import numpy as np

from simulation.Simulation import Simulation
from util import Logging

logger = Logging.get_logger()


class ExperimentRunner:
    """Runs the same workload under each scheduling mechanism.

    baseline      - origin-site routing,            submit_immediately
    spatial       - configured routing policy,      submit_immediately
    temporal      - origin-site routing,            sustainable_queue
    combinational - configured routing policy,      sustainable_queue
    """

    MECHANISMS = (
        "baseline",
        "spatial",
        "temporal",
        "combinational",
    )

    BASELINE_ROUTING = {"policy": "origin_site"}
    TEMPORAL_OFF = "submit_immediately"
    TEMPORAL_ON = "sustainable_queue"

    def __init__(self, config, cluster_configs, run_dir, seed):
        # config: global config (config.json) with "Simulation" and "output" blocks.
        # cluster_configs: per-site configs (Scot.json, UoM.json, ...) as built in Main.py.
        self.config = config
        self.cluster_configs = cluster_configs
        self.run_dir = run_dir
        self.seed = seed

        if self.config["Simulation"].get("routing", {}).get("policy") == "origin_site":
            logger.warning("Configured routing policy is 'origin_site': the spatial and "
                           "combinational mechanisms will not differ from baseline/temporal.")

    def run_all(self):
        simulations = {}

        for mechanism in self.MECHANISMS:
            print(f"\nRunning {mechanism} Scheduling Mechanism...")
            logger.info(f"Running {mechanism} scheduling mechanism")

            mechanism_config, mechanism_cluster_configs = self.build_config(mechanism)

            # Reset random generation so each mechanism receives the same random workload.
            random.seed(self.seed)
            np.random.seed(self.seed)

            simulation = Simulation(mechanism_config, mechanism_cluster_configs)
            simulation.start()

            simulations[mechanism] = simulation

        return simulations

    def build_config(self, mechanism):
        if mechanism not in self.MECHANISMS:
            raise ValueError(f"Unknown Scheduling Mechanism: {mechanism}")

        config = copy.deepcopy(self.config)
        cluster_configs = copy.deepcopy(self.cluster_configs)

        spatial = mechanism in ("spatial", "combinational")
        temporal = mechanism in ("temporal", "combinational")

        self._set_spatial(config, spatial)
        self._set_temporal(cluster_configs, temporal)

        if mechanism == "baseline":
            # Match Simulation.baseline_config: no site-level savings policy.
            config["Simulation"]["savings_policy"] = "none"
            for cluster_config in cluster_configs:
                cluster_config["savings_policy"] = "none"

        # Each mechanism writes its logs to its own subdirectory of the run.
        mechanism_dir = os.path.join(self.run_dir, mechanism)
        os.makedirs(mechanism_dir, exist_ok=True)
        config["output"]["run_dir"] = mechanism_dir
        config["output"]["mechanism"] = mechanism
        config["output"]["mechanism_detail"] = self.describe(mechanism, config, cluster_configs)

        return config, cluster_configs

    @staticmethod
    def describe(mechanism, config, cluster_configs):
        """One-line description of what a mechanism does, written at the top of its summary files."""
        routing = config["Simulation"]["routing"]
        extras = ", ".join(f"{k}={v}" for k, v in routing.items() if k != "policy")
        temporal = sorted({cc["temporal_shifting"]["policy"] for cc in cluster_configs})
        return (f"routing={routing['policy']}{f' ({extras})' if extras else ''}, "
                f"temporal={'/'.join(temporal)}")

    def _set_spatial(self, config, enabled):
        if enabled:
            # Use the routing settings from config.json (Simulation.routing).
            config["Simulation"]["routing"] = copy.deepcopy(
                self.config["Simulation"]["routing"]
            )
        else:
            config["Simulation"]["routing"] = dict(self.BASELINE_ROUTING)

    def _set_temporal(self, cluster_configs, enabled):
        # The temporal policy is per site (site JSON "temporal_shifting.policy").
        policy = self.TEMPORAL_ON if enabled else self.TEMPORAL_OFF
        for cluster_config in cluster_configs:
            cluster_config["temporal_shifting"] = {"policy": policy}
