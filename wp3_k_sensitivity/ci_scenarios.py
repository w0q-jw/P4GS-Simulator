"""Definitions shared by the k-sensitivity tooling: the 8-configuration CI scenario
matrix (A-H), the k sweep, and how each (site, scenario level) maps to a carbon
intensity CSV already shipped on this branch under data/carbon_intensity/.

Nothing here touches the simulator's own source (src/). It only describes how to
build configs/<site>.json-style files that the unmodified src/Main.py reads.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Site id (as used in configs/*.json / site_id) -> NESO region slug used in the
# scenario CSV filenames added in this branch's "Add Low/Medium/High regional
# carbon-intensity scenario CSVs and original copies" commit.
SITE_REGION = {
    "DESYScot": "south_scotland",
    "UoM": "north_west_england",
    "RAL": "southern_england",
}

# Site id -> the existing per-site config template shipped in configs/.
SITE_TEMPLATE_FILE = {
    "DESYScot": "Scot.json",
    "UoM": "UoM.json",
    "RAL": "RAL.json",
}

# The 8 regional CI configurations from the previous WP3 research (A-H), reused
# unchanged here. Levels are "Original", "High", "Medium" or "Low".
CI_CONFIG_MATRIX = {
    "A": {"DESYScot": "Original", "UoM": "Original", "RAL": "Original"},
    "B": {"DESYScot": "High", "UoM": "Original", "RAL": "Original"},
    "C": {"DESYScot": "High", "UoM": "Low", "RAL": "Low"},
    "D": {"DESYScot": "Medium", "UoM": "Low", "RAL": "Low"},
    "E": {"DESYScot": "Low", "UoM": "High", "RAL": "High"},
    "F": {"DESYScot": "Original", "UoM": "High", "RAL": "Original"},
    "G": {"DESYScot": "Original", "UoM": "Original", "RAL": "Low"},
    "H": {"DESYScot": "High", "UoM": "High", "RAL": "High"},
}

CI_CONFIG_LETTERS = tuple(CI_CONFIG_MATRIX.keys())

# Occupancy-sensitivity values under test (routing.k for capacity_aware_CI).
K_VALUES = (0, 0.5, 1, 2)

# Mechanisms implemented by src/ExperimentRunner.py. k only ever reaches "spatial"
# and "combinational" (both use the configured routing policy); "baseline" and
# "temporal" are hard-pinned to origin_site routing regardless of k, so they are
# k-invariant and only need to be produced once per CI configuration.
ALL_MECHANISMS = ("baseline", "spatial", "temporal", "combinational")
K_DEPENDENT_MECHANISMS = ("spatial", "combinational")
K_INVARIANT_MECHANISMS = ("baseline", "temporal")

# Routing policy used for the sweep (capacity_aware_CI: score = CI * occupancy**k,
# no origin_bias term -- confirmed with the user, who said not to rely on the
# README's origin_capacity_aware_CI description, which is outdated).
ROUTING_POLICY = "capacity_aware_CI"

# Experimental parameters preserved unchanged from the previous A-H research.
SEED = 101
SIMULATION_LENGTH_S = 604800     # 168 hours
MAX_DRAIN_TIME_S = 345600        # 96 hours
TIMESTEP_S = 600                 # 10 minutes
DESIRED_STARTTIME = "2026-01-05 16:00"
EXPECTED_TOTAL_JOBS = 247170     # 3 sites * (1750 initial + 1008 arrivals * 80)


def scenario_ci_path(site_id: str, level: str) -> dict:
    """Return the carbon_intensity {folder, filename} block for one site/level.

    Mirrors how configs/Scot.json etc. already point at data/carbon_intensity/;
    "Original" reuses the exact file the unmodified configs/*.json already use.
    """
    region = SITE_REGION[site_id]
    if level == "Original":
        return {"folder": "data/carbon_intensity/", "filename": f"{region}_intensity.csv"}
    level_dir = level.lower()
    if level_dir not in ("high", "medium", "low"):
        raise ValueError(f"Unknown CI scenario level: {level!r}")
    return {
        "folder": f"data/carbon_intensity/scenarios/{level_dir}/",
        "filename": f"{region}_{level_dir}.csv",
    }


@dataclass(frozen=True)
class ExperimentUnit:
    """One src/Main.py invocation: a CI configuration letter at a given k.

    Each invocation runs all four mechanisms (that is how ExperimentRunner.run_all
    works and we do not modify it), but only `canonical_mechanisms` are treated as
    this unit's authoritative result -- baseline/temporal are only canonical on the
    k=0 unit for a given CI letter, since they do not depend on k at all and would
    otherwise be recomputed identically (mod RNG re-seeding) on every k.
    """
    ci_letter: str
    k: float
    canonical_mechanisms: tuple = field(default_factory=tuple)

    @property
    def run_id(self) -> str:
        return f"{self.ci_letter}_k{format_k(self.k)}"


def format_k(k) -> str:
    """Filesystem/label-safe rendering of a k value: 0, 0.5, 1, 2 -> '0','0.5','1','2'."""
    if float(k) == int(k):
        return str(int(k))
    return str(float(k))


def build_experiment_plan():
    """All 32 Main.py invocations (8 CI letters x 4 k values) with their canonical
    mechanisms attached, per the k-invariance rule above.
    """
    plan = []
    for ci_letter in CI_CONFIG_LETTERS:
        for k in K_VALUES:
            canonical = list(K_DEPENDENT_MECHANISMS)
            if k == 0:
                canonical = list(K_INVARIANT_MECHANISMS) + canonical
            plan.append(ExperimentUnit(ci_letter=ci_letter, k=k, canonical_mechanisms=tuple(canonical)))
    return plan
