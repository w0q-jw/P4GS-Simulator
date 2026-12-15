# ExperimentConfig - the experiment-facing configuration layer.

import json
import os
from datetime import datetime, timedelta

# Names accepted by RoutingPolicyFactory / TemporalShiftingFactory (kept in step by a validation test).
ROUTING_POLICIES = ("origin_site", "capacity_aware_CI", "origin_capacity_aware_CI")
TEMPORAL_POLICIES = ("submit_immediately", "sustainable_queue")
SAVINGS_POLICIES = ("none", "cd", "cdcd", "cd1721", "cdcd1721", "highforecast")

# Workload level = multiplier on each site's own initial and regular job counts.
# For the shipped site files (1750 initial, 80 per 600 s) this gives the harness presets
# low 875/40, medium 1750/80, high 3500/160.
WORKLOAD_LEVELS = {"low": 0.5, "medium": 1.0, "high": 2.0}
WORKLOAD_SOURCES = ("synthetic", "parquet")
IMPLEMENTED_WORKLOAD_SOURCES = ("synthetic",)

TIME_FORMAT = "%Y-%m-%d %H:%M"
CI_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
MAX_SEED = 2**32 - 1


def config_path(project_dir):
    """Global config file to use: $ORACLE_CONFIG if set, otherwise configs/config.json."""
    path = os.environ.get("ORACLE_CONFIG") or os.path.join(project_dir, "configs", "config.json")
    return os.path.abspath(path)


def has_experiment(config):
    return isinstance(config.get("experiment"), dict)


def configured_seed(config):
    """The fixed seed from the experiment block, or None."""
    if not has_experiment(config):
        return None
    seed = config["experiment"].get("seed")
    return None if seed is None else int(seed)


def _scale_mix(mix, factor):
    if factor == 1.0:
        return dict(mix)
    return {vo: int(round(count * factor)) for vo, count in mix.items()}


def apply_experiment(config, cluster_configs):
    """Copy experiment-block settings into the per-site configs (in place).

    Returns a summary of what was applied. With no experiment block this is a no-op.
    """
    if not has_experiment(config):
        return {"experiment_block": False}
    exp = config["experiment"]
    applied = {"experiment_block": True}

    temporal = exp.get("temporal_policy")
    if temporal:
        for cc in cluster_configs:
            cc["temporal_shifting"] = {"policy": temporal}
        applied["temporal_policy"] = temporal

    workload = exp.get("workload", {})
    applied["workload_source"] = workload.get("source", "synthetic")

    level = workload.get("level")
    if level:
        factor = WORKLOAD_LEVELS[level]
        for cc in cluster_configs:
            jobs = dict(cc["jobs"])
            jobs["initial_mix"] = _scale_mix(jobs.get("initial_mix", {}), factor)
            jobs["regular_incoming_mix"] = _scale_mix(jobs.get("regular_incoming_mix", {}), factor)
            cc["jobs"] = jobs
        applied["workload_level"] = level
        applied["workload_multiplier"] = factor
    return applied


def _ci_range(path):
    """First and last timestamp in a carbon-intensity CSV."""
    first = last = None
    with open(path) as f:
        next(f, None)  # header
        for line in f:
            stamp = line.split(",", 1)[0].strip()
            if stamp:
                first = first or stamp
                last = stamp
    if first is None:
        return None, None
    return datetime.strptime(first, CI_TIME_FORMAT), datetime.strptime(last, CI_TIME_FORMAT)


def validate(config, config_dir, data_dir=None, for_launch=True):
    """Check a global config. Returns (errors, warnings) as lists of plain-English strings.

    config_dir: folder holding the site JSON files. data_dir: folder data paths are relative to
    (ORACLE-D opens them relative to the working directory, normally the project folder).
    """
    errors, warnings = [], []
    data_dir = data_dir or os.getcwd()
    sim = config.get("Simulation", {})

    start = None
    try:
        start = datetime.strptime(str(sim.get("desired_starttime")), TIME_FORMAT)
    except ValueError:
        errors.append(f"Start time must look like 2026-01-05 16:00 (got {sim.get('desired_starttime')!r}).")

    length, step = sim.get("simulation_length"), sim.get("timestep")
    # Optional drain / completion period after simulation_length (absent or 0 = hard stop at simulation_length).
    max_drain_time = sim.get("max_drain_time")
    if not isinstance(length, int) or length <= 0:
        errors.append("Simulation length must be a whole number of seconds greater than 0.")
    if not isinstance(step, int) or step <= 0:
        errors.append("Timestep must be a whole number of seconds greater than 0.")
    elif isinstance(length, int) and length < step:
        errors.append("Simulation length must be at least one timestep.")

    if max_drain_time is not None:
        if not isinstance(max_drain_time, int) or isinstance(max_drain_time, bool) or max_drain_time < 0:
            errors.append(
                "Maximum drain time must be a whole number of seconds greater than or equal to 0."
            )
        elif (
            max_drain_time > 0
            and isinstance(step, int)
            and step > 0
            and max_drain_time < step
        ):
            errors.append(
                "Maximum drain time must be at least one timestep when enabled."
            )

    routing = sim.get("routing", {})
    if routing.get("policy") not in ROUTING_POLICIES:
        errors.append(f"Spatial routing policy must be one of {', '.join(ROUTING_POLICIES)}.")
    for key, minimum in (("k", 0.0), ("origin_bias", 0.0)):
        if key in routing:
            value = routing[key]
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < minimum:
                errors.append(f"Routing '{key}' must be a number >= {minimum}.")

    

# --- REMOVE ---

    
 # --- REMOVE --- 
    sites = config.get("sites", [])
    if not sites:
        errors.append("Enable at least one site.")
    if len(set(sites)) != len(sites):
        errors.append("A site is listed more than once.")

    if not str(config.get("output", {}).get("run_label", "")).strip():
        errors.append("Run label must not be empty.")

    exp = config.get("experiment", {}) if has_experiment(config) else {}
    if exp:
        temporal = exp.get("temporal_policy")
        if temporal is not None and temporal not in TEMPORAL_POLICIES:
            errors.append(f"Temporal policy must be one of {', '.join(TEMPORAL_POLICIES)}.")
        seed = exp.get("seed")
        if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= MAX_SEED):
            errors.append(f"Seed must be blank or a whole number from 0 to {MAX_SEED}.")
        workload = exp.get("workload", {})
        if workload.get("level", "medium") not in WORKLOAD_LEVELS:
            errors.append(f"Workload level must be one of {', '.join(WORKLOAD_LEVELS)}.")
        source = workload.get("source", "synthetic")
        if source not in WORKLOAD_SOURCES:
            errors.append(f"Workload source must be one of {', '.join(WORKLOAD_SOURCES)}.")
        elif source not in IMPLEMENTED_WORKLOAD_SOURCES:
            msg = (f"Workload source '{source}' is experimental and not implemented yet; "
                   "the config can be saved but not run.")
            (errors if for_launch else warnings).append(msg)

    end = start + timedelta(seconds=length) if start and isinstance(length, int) and length > 0 else None
    for name in sites:
        path = os.path.join(config_dir, name)
        try:
            with open(path) as f:
                site = json.load(f)
        except (OSError, ValueError) as exc:
            errors.append(f"Site file {name} could not be read ({exc.__class__.__name__}).")
            continue
        missing = [k for k in ("site_id", "cluster", "carbon_intensity", "jobs") if k not in site]
        if missing:
            errors.append(f"Site file {name} is missing: {', '.join(missing)}.")
            continue
        if site.get("savings_policy", "none") not in SAVINGS_POLICIES:
            errors.append(f"{name}: savings_policy {site.get('savings_policy')!r} is not valid "
                          f"(use one of {', '.join(SAVINGS_POLICIES)}).")
        incoming = site["jobs"].get("incoming_timestep")
        if site["jobs"].get("regular_incoming_mix") and isinstance(step, int) and step > 0 \
                and isinstance(incoming, (int, float)) and incoming % step != 0:
            warnings.append(f"{name}: jobs arrive every {incoming} s, which is not a multiple of the "
                            f"{step} s timestep, so some arrival batches will be skipped.")
        ci = site["carbon_intensity"]
        ci_path = os.path.join(data_dir, ci.get("folder", ""), ci.get("filename", ""))
        if not os.path.isfile(ci_path):
            errors.append(f"{name}: carbon-intensity file not found: {ci_path}")
        elif start and end:
            first, last = _ci_range(ci_path)
            if first is None or start < first or end > last:
                errors.append(f"{name}: carbon-intensity data covers {first} to {last}, "
                              f"but the simulation runs {start} to {end}.")
            elif _is_int(max_drain_time) and max_drain_time > 0 and last and end + timedelta(seconds=max_drain_time) > last:
                warnings.append(f"{name}: carbon-intensity data ends at {last}, before the longest possible drain "
                                f"end {end + timedelta(seconds=max_drain_time)}; later drain steps reuse the last value.")
    return errors, warnings


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)
