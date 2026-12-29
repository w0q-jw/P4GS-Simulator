# WP3 k-sensitivity experiments

Tooling to repeat the previous Spatial/Combinational Scheduling Mechanism
experiments (8 regional CI configurations, A-H, across DESYScot/UoM/RAL) at
occupancy-sensitivity values **k = 0, 0.5, 1, 2**, and to measure how long they
take on a multi-core VM.

Everything here is additive: **no file under `src/` is modified.** This
directory only generates config.json/site-JSON inputs for the unmodified
`src/Main.py`, runs it as a subprocess, and parses its (unmodified) text
output.

## 1. Findings from inspecting the simulator

- **Where k is configured / how it affects routing.** `routing.k` in
  `config.json`'s `Simulation.routing` block, read by
  `src/globalqueue/RoutingPolicies.py`'s `RoutingPolicyFactory`
  (`routing_config.get("k", 0.0)`). `CapacityAwareCIRouting` (config name
  `capacity_aware_CI`, used here) scores each site as
  `carbon_intensity * occupancy ** k` once per timestep and routes each job to
  the lowest-scoring site; k=0 makes occupancy irrelevant (pure CI routing),
  larger k penalises already-busy sites more heavily. We confirmed with the
  project owner that `origin_capacity_aware_CI` (the policy the README
  documents as "used in basic testing", with an `origin_bias` term) is **not**
  the policy to use here -- the README is outdated; this sweep uses
  `capacity_aware_CI`, which has no `origin_bias` term at all.
- **Whether k affects Spatial and Combinational.** Yes, exclusively.
  `src/ExperimentRunner.py`'s `build_config()` sets
  `routing = {"policy": "origin_site"}` unconditionally for `baseline` and
  `temporal`, and only copies `config.json`'s configured routing (the one with
  `k`) for `spatial` and `combinational`. So **baseline and temporal never
  depend on k** -- see point 2 below.
- **Whether Baseline and Temporal need to be rerun per k.** No. Because they
  always use `origin_site` routing regardless of `config.json`'s `routing.k`,
  and `ExperimentRunner.run_all()` re-seeds `random`/`np.random` identically
  before every mechanism, their output for a given CI configuration is
  identical (mod floating point, which is in practice reproducible with a
  fixed seed) across all four k values. `run_matrix.py` only ever treats the
  k=0 invocation of each CI configuration as the canonical source of
  baseline/temporal results (see `ci_scenarios.K_INVARIANT_MECHANISMS`), so
  they are computed once per CI configuration, not once per k.
- **Whether existing k=0 results remain comparable.** Yes, provided they used
  the same routing policy (`capacity_aware_CI`, no `origin_bias`), the same CI
  scenario CSVs, seed 101 and the unscaled default workload.
  `generate_configs.py`'s k=0 config is byte-for-byte equivalent, in its
  effective routing settings, to the shipped `configs/config.json` default
  (k=0 is simply omitted from the `routing` dict, matching
  `RoutingPolicyFactory`'s own default).
- **How CI CSVs are selected per site.** Each site's `configs/<Site>.json` has
  a `carbon_intensity: {folder, filename}` block; `Simulation.py` opens
  `folder + filename` directly (string concatenation, not `os.path.join`, so
  `folder` must end with a `/`). This branch already ships Low/Medium/High
  scenario variants and an "Original" copy identical to the default file,
  under `data/carbon_intensity/{original,scenarios/{high,medium,low}}/`.
  `ci_scenarios.scenario_ci_path()` maps a (site, level) pair to the right
  `{folder, filename}`.
- **How experiment configs are generated.** `generate_configs.py` builds one
  self-contained `config.json` + 3 site JSONs per (CI letter, k) combination
  under `wp3_k_sensitivity/configs/<letter>/k<k>/`, by copying the shipped
  `configs/{Scot,UoM,RAL}.json` templates and only overwriting their
  `carbon_intensity` block per the A-H matrix, plus `Simulation.routing` with
  the swept k. All other simulation parameters (seed via `ORACLE_SEED` at run
  time, workload, timestep, simulation length, drain cap) are left at the
  shipped defaults, which reproduce the required 247,170-job workload exactly
  (verified: 3 sites x (1750 initial + 604800/600 x 80 arrivals) = 247,170).
- **Where logs/CSVs/charts are saved.** Each `src/Main.py` invocation creates
  its own timestamped run directory (via the unmodified
  `src/util/Logging.create_run_directory`, pointed at
  `wp3_k_sensitivity/results/<letter>/k<k>/logs/` by the generated config's
  `output.log_dir`), containing `simulation.log`, and a subfolder per
  mechanism (`baseline/`, `spatial/`, `temporal/`, `combinational/`) each with
  a global `summary.txt`, `routing_summary.txt`, a `carbon_savings_summary.txt`
  (absent for baseline), one subfolder per site, and a `charts/` folder of
  per-site/all-sites comparison PNGs. `run_matrix.py` additionally writes
  `stdout.txt`, `stderr.txt`, `status.json` and a `DONE` marker next to each
  unit's config.

## 2. Installing dependencies

```bash
# from the repo root
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt               # numpy (the simulator's own declared dependency)
python3 -m pip install -r wp3_k_sensitivity/requirements.txt  # + matplotlib (undeclared repo-wide gap) + python-docx
```

## 3. Generating the experiment configs

```bash
python3 wp3_k_sensitivity/generate_configs.py
```

Writes 32 `config.json` + site-JSON sets (8 CI letters x 4 k values) under
`wp3_k_sensitivity/configs/`. Re-run with `--force` to regenerate after
changing `ci_scenarios.py`.

## 4. Running the matrix (Azure VM)

```bash
# default: 4 concurrent workers, the full 8x4 matrix, all four mechanisms
# (baseline/temporal only actually computed once per CI letter -- see above)
python3 wp3_k_sensitivity/run_matrix.py --workers 4

# other worker counts, to populate the worker-scaling comparison in the report
python3 wp3_k_sensitivity/run_matrix.py --workers 1 --force
python3 wp3_k_sensitivity/run_matrix.py --workers 2 --force
python3 wp3_k_sensitivity/run_matrix.py --workers 8 --force
```

Notes:

- **Resuming**: re-running the same command skips any (CI, k) unit whose
  `results/<letter>/k<k>/DONE` marker already exists. Pass `--force` to redo
  anyway (used above so each worker-count pass re-measures the same units).
- **Filtering**: `--ci A,B,H`, `--k 0,2`, `--mechanisms spatial,combinational`
  restrict which units run. If a mechanism filter asks for `baseline` or
  `temporal` and the k filter excludes 0, the k=0 unit is pulled in anyway
  (printed as a `NOTE:` line) since that is the only place they are computed.
  `--dry-run` lists the selected units without launching anything.
- **No GUI**: this only invokes `python src/Main.py` as a subprocess with
  `MPLBACKEND=Agg`; nothing here touches `src/ExperimentLauncher.py` (the
  Tkinter GUI).
- **Concurrency safety**: each unit has its own config directory and output
  directory; a `RUNNING.pid` claim file prevents two overlapping invocations
  of `run_matrix.py` from racing on the same unit (a stale claim, e.g. after a
  crash, is retried automatically after an hour, or immediately with
  `--force`).
- **Timeouts**: `--timeout <seconds>` applies per invocation (per (CI, k)
  pair, i.e. covering all 4 mechanisms); a timed-out unit is recorded as
  failed, not left half-written.
- Every experiment's per-mechanism timing, job counts and success status is
  appended to `wp3_k_sensitivity/results/experiment_runtimes.csv` as it
  completes (one row per mechanism result, plus one `ALL_4_MECHANISMS_PROCESS`
  row per invocation for whole-process accounting), and a batch-level JSON
  summary (elapsed time, sum/mean/min/max runtime, throughput) is written to
  `wp3_k_sensitivity/results/batch_runs/` after each `run_matrix.py` call.

## 5. Smoke-testing (already done in this PR; safe to repeat)

```bash
python3 wp3_k_sensitivity/run_matrix.py --ci A --k 0 --workers 1 --smoke
```

`--smoke` (or `--smoke-seconds N`) overrides `simulation_length`/
`max_drain_time` to a short duration (default 1 hour simulated, ~10s
wall-clock) so the whole generate -> run -> parse -> analyse -> report
pipeline can be exercised without the ~hours-scale cost of a real 168h+96h
run. **Do not use `--smoke` for the real results** -- it changes the science
(shorter simulated window), it only exists to validate the tooling.

## 6. Analysis and report

```bash
python3 wp3_k_sensitivity/analyze_results.py     # -> results/analysis/{results_summary.csv, figures/*.png}
python3 wp3_k_sensitivity/build_report.py        # -> ../reports/P4GS_WP3_k_Sensitivity_Experiments.docx
```

`build_report.py` detects (via each unit's `status.json`) whether any result
came from a `--smoke` run and, if so, prints a prominent warning banner at the
top of the document saying so -- make sure it does **not** appear once you
have run the real matrix (if it still does, some units under `results/` are
stale smoke-test output; delete `wp3_k_sensitivity/results/` and rerun the
full matrix).

## Directory layout

```
wp3_k_sensitivity/
  ci_scenarios.py       CI configuration matrix (A-H), k sweep, routing policy, experiment constants
  generate_configs.py   writes wp3_k_sensitivity/configs/<letter>/k<k>/{config.json,*.json}
  run_matrix.py         parallel runner: launches src/Main.py per unit, timing + resume + filtering
  parse_results.py      text parsers for simulation.log / summary.txt / carbon_savings_summary.txt / routing_summary.txt
  analyze_results.py    builds results_summary.csv + figures from a results/ tree
  build_report.py       builds reports/P4GS_WP3_k_Sensitivity_Experiments.docx
  requirements.txt      extra Python dependencies (see section 2)
  configs/              generated by generate_configs.py (gitignored)
  results/              generated by run_matrix.py / analyze_results.py (gitignored)
```
