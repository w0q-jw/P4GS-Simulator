# ExperimentLauncher - a small Tkinter form for setting up and starting an ORACLE-D experiment.
#   It is a thin configuration layer only: it collects settings, validates them with
#   util.ExperimentConfig, writes a global config JSON, and runs the normal entry point

import glob
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SRC_DIR)
CONFIG_DIR = os.path.join(PROJECT_DIR, "configs")
DEFAULT_TEMPLATE = os.path.join(CONFIG_DIR, "config.json")
DEFAULT_OUTPUT = os.path.join(CONFIG_DIR, "gui_experiment.json")
sys.path.insert(0, SRC_DIR)

from util import ExperimentConfig as EC  # noqa: E402

MECHANISM_NOTE = ("All four run on the same seed, then each is compared with baseline:\n"
                  "baseline = origin_site + submit_immediately    spatial = chosen routing + submit_immediately\n"
                  "temporal = origin_site + sustainable_queue      combinational = chosen routing + sustainable_queue")
MECHANISMS = ("baseline", "spatial", "temporal", "combinational")

PARQUET_LABEL = "parquet (experimental, not runnable yet)"


def discover_sites():
    """Site files in configs/ = JSON files that define a site_id. Returns [(filename, site_id)]."""
    found = []
    for path in sorted(glob.glob(os.path.join(CONFIG_DIR, "*.json"))):
        try:
            with open(path) as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and "site_id" in data:
            found.append((os.path.basename(path), data["site_id"]))
    return found


def build_config(values, template):
    """Turn form values into a global config dict (legacy layout + optional experiment block)."""
    config = json.loads(json.dumps(template))  # deep copy keeps any extra keys from the template
    config.pop("experiment", None)
    sim = config.setdefault("Simulation", {})
    sim["desired_starttime"] = values["start"]
    sim["simulation_length"] = values["length_s"]
    sim["timestep"] = values["timestep_s"]
    # Optional drain period after simulation_length (0 / absent = hard stop). Unfinished jobs are reported.
    if values.get("drain_s"):
        sim["max_drain_time"] = values["drain_s"]
    else:
        sim.pop("max_drain_time", None)
    routing = {"policy": values["routing"]}
    if values["routing"] != "origin_site":
        routing["k"] = values["k"]
    if values["routing"] == "origin_capacity_aware_CI":
        routing["origin_bias"] = values["origin_bias"]
    sim["routing"] = routing
    config["sites"] = values["sites"]
    output = config.setdefault("output", {})
    output.setdefault("verbosity", "medium")
    output.setdefault("debug", False)
    output.setdefault("log_dir", "logs/runs")
    output["run_label"] = values["run_label"]
    config["experiment"] = {
        "generated_by": "src/ExperimentLauncher.py",
        # The temporal policy is NOT chosen here: ExperimentRunner sets it per mechanism
        # (submit_immediately for baseline/spatial, sustainable_queue for temporal/combinational).
        "seed": values["seed"],
        "workload": {"level": values["level"], "source": values["source"]},
    }
    return config


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ORACLE-D experiment launcher")
        self.minsize(760, 640)
        with open(DEFAULT_TEMPLATE) as f:
            self.template = json.load(f)
        self.sites = discover_sites()
        self.process = None
        self.lines = queue.Queue()
        self.run_dir = None
        self._build_form()
        self._load_defaults()

    # ---------- layout ----------
    def _build_form(self):
        form = ttk.Frame(self, padding=12)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        row = 0

        def label(text, r):
            ttk.Label(form, text=text).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))

        self.v = {name: tk.StringVar() for name in
                  ("routing", "k", "origin_bias", "start", "hours", "timestep", "drain",
                   "seed", "label", "level", "source", "outfile")}

        label("Spatial routing policy", row)
        cb = ttk.Combobox(form, textvariable=self.v["routing"], values=EC.ROUTING_POLICIES, state="readonly")
        cb.grid(row=row, column=1, sticky="ew")
        cb.bind("<<ComboboxSelected>>", lambda e: self._toggle_routing_params())
        row += 1
        params = ttk.Frame(form)
        params.grid(row=row, column=1, sticky="w")
        ttk.Label(params, text="k").pack(side="left")
        self.k_entry = ttk.Entry(params, textvariable=self.v["k"], width=8)
        self.k_entry.pack(side="left", padx=(4, 16))
        ttk.Label(params, text="origin_bias").pack(side="left")
        self.ob_entry = ttk.Entry(params, textvariable=self.v["origin_bias"], width=8)
        self.ob_entry.pack(side="left", padx=4)
        row += 1

        label("Mechanisms run", row)
        ttk.Label(form, text=MECHANISM_NOTE, justify="left").grid(row=row, column=1, sticky="w")
        row += 1

        label("Enabled sites", row)
        site_box = ttk.Frame(form)
        site_box.grid(row=row, column=1, sticky="w")
        self.site_vars = {}
        for i, (fname, site_id) in enumerate(self.sites):
            var = tk.BooleanVar()
            ttk.Checkbutton(site_box, text=f"{site_id}  ({fname})", variable=var).grid(
                row=i // 2, column=i % 2, sticky="w", padx=(0, 18))
            self.site_vars[fname] = var
        row += 1

        for key, text in (("start", "Start time (YYYY-MM-DD HH:MM)"), ("hours", "Simulation duration (hours)"),
                          ("timestep", "Timestep (seconds)"),
                          ("drain", "Max drain time (hours, 0 = hard stop)"), ("seed", "Fixed seed (blank = random)"),
                          ("label", "Run label")):
            label(text, row)
            ttk.Entry(form, textvariable=self.v[key]).grid(row=row, column=1, sticky="ew")
            row += 1

        label("Workload level", row)
        ttk.Combobox(form, textvariable=self.v["level"], values=list(EC.WORKLOAD_LEVELS),
                     state="readonly").grid(row=row, column=1, sticky="ew")
        row += 1
        label("Workload source", row)
        ttk.Combobox(form, textvariable=self.v["source"], values=["synthetic", PARQUET_LABEL],
                     state="readonly").grid(row=row, column=1, sticky="ew")
        row += 1
        label("Save config as", row)
        ttk.Entry(form, textvariable=self.v["outfile"]).grid(row=row, column=1, sticky="ew")
        row += 1

        buttons = ttk.Frame(form)
        buttons.grid(row=row, column=0, columnspan=2, sticky="w", pady=10)
        ttk.Button(buttons, text="Validate", command=self.on_validate).pack(side="left")
        ttk.Button(buttons, text="Save config", command=self.on_save).pack(side="left", padx=6)
        self.run_button = ttk.Button(buttons, text="Save and run", command=self.on_run)
        self.run_button.pack(side="left")
        ttk.Button(buttons, text="Show effective config", command=self.on_show_effective).pack(side="left", padx=6)
        ttk.Button(buttons, text="Show results", command=self.on_show_results).pack(side="left")
        row += 1

        self.status = tk.StringVar(value="Ready.")
        ttk.Label(form, textvariable=self.status, foreground="#1F5C4D", wraplength=720).grid(
            row=row, column=0, columnspan=2, sticky="w")
        row += 1
        self.text = tk.Text(form, height=16, wrap="none", font=("Monospace", 9))
        self.text.grid(row=row, column=0, columnspan=2, sticky="nsew", pady=(6, 0))
        form.rowconfigure(row, weight=1)

    def _load_defaults(self):
        sim = self.template.get("Simulation", {})
        routing = sim.get("routing", {})
        exp = self.template.get("experiment", {}) or {}
        self.v["routing"].set(routing.get("policy", "origin_site"))
        self.v["k"].set(str(routing.get("k", 0)))
        self.v["origin_bias"].set(str(routing.get("origin_bias", 1.0)))
        self.v["start"].set(sim.get("desired_starttime", "2026-01-05 16:00"))
        self.v["hours"].set(f'{sim.get("simulation_length", 604800) / 3600:g}')
        self.v["timestep"].set(str(sim.get("timestep", 600)))
        self.v["drain"].set(f'{sim.get("max_drain_time", 0) / 3600:g}')
        self.v["seed"].set("" if exp.get("seed") is None else str(exp["seed"]))
        self.v["label"].set(self.template.get("output", {}).get("run_label", "gui_experiment"))
        self.v["level"].set(exp.get("workload", {}).get("level", "medium"))
        self.v["source"].set("synthetic")
        self.v["outfile"].set(os.path.relpath(DEFAULT_OUTPUT, PROJECT_DIR))
        enabled = set(self.template.get("sites", []))
        for fname, var in self.site_vars.items():
            var.set(fname in enabled)
        self._toggle_routing_params()

    def _toggle_routing_params(self):
        policy = self.v["routing"].get()
        self.k_entry.configure(state="normal" if policy != "origin_site" else "disabled")
        self.ob_entry.configure(state="normal" if policy == "origin_capacity_aware_CI" else "disabled")

    # ---------- form -> config ----------
    def collect(self):
        """Read the form. Returns (config, errors); type errors are reported here, the rest by validate()."""
        errors = []

        def number(key, cast, name):
            try:
                return cast(self.v[key].get().strip())
            except ValueError:
                errors.append(f"{name} must be a number.")
                return None

        hours = number("hours", float, "Duration")
        timestep = number("timestep", int, "Timestep")
        drain_h = number("drain", float, "Max drain time")
        k = number("k", float, "k") if self.v["routing"].get() != "origin_site" else 0.0
        ob = number("origin_bias", float, "origin_bias") \
            if self.v["routing"].get() == "origin_capacity_aware_CI" else 1.0
        seed_text = self.v["seed"].get().strip()
        seed = None
        if seed_text:
            try:
                seed = int(seed_text)
            except ValueError:
                errors.append("Seed must be blank or a whole number.")
        length_s = int(round(hours * 3600)) if hours is not None else None
        values = {
            "routing": self.v["routing"].get(), "k": k, "origin_bias": ob,
            "drain_s": int(round(drain_h * 3600)) if drain_h is not None else None, "start": self.v["start"].get().strip(),
            "length_s": length_s, "timestep_s": timestep, "seed": seed,
            "run_label": self.v["label"].get().strip(), "level": self.v["level"].get(),
            "source": "parquet" if self.v["source"].get() == PARQUET_LABEL else "synthetic",
            "sites": self.enabled_sites(),
        }
        return build_config(values, self.template), errors

    def enabled_sites(self):
        """Ticked sites, keeping config.json's order first: site order fixes the random job stream,
        so the same seed gives the same jobs as a hand-written config with the same sites."""
        order = [f for f in self.template.get("sites", []) if f in self.site_vars]
        order += [f for f in self.site_vars if f not in order]
        return [f for f in order if self.site_vars[f].get()]

    def check(self, for_launch):
        config, errors = self.collect()
        if errors:
            return config, errors, []
        more_errors, warnings = EC.validate(config, CONFIG_DIR, data_dir=PROJECT_DIR, for_launch=for_launch)
        if config["Simulation"]["routing"]["policy"] == "origin_site":
            warnings.append("Routing policy is origin_site: spatial and combinational will be identical to "
                            "baseline and temporal. Choose capacity_aware_CI or origin_capacity_aware_CI to test spatial shifting.")
        return config, more_errors, warnings

    def show(self, text):
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)

    def _report(self, errors, warnings):
        lines = [f"ERROR: {e}" for e in errors] + [f"WARNING: {w}" for w in warnings]
        return "\n".join(lines)

    # ---------- buttons ----------
    def on_validate(self):
        config, errors, warnings = self.check(for_launch=True)
        report = self._report(errors, warnings)
        self.show((report + "\n\n" if report else "") + json.dumps(config, indent=4))
        self.status.set("Valid: ready to run." if not errors else f"{len(errors)} problem(s) found; see below.")

    def save(self, for_launch):
        config, errors, warnings = self.check(for_launch)
        if errors:
            self.show(self._report(errors, warnings))
            self.status.set("Not saved: please fix the problems listed below.")
            return None
        if warnings and not messagebox.askokcancel("Warnings", self._report([], warnings) + "\n\nContinue?"):
            return None
        path = os.path.join(PROJECT_DIR, self.v["outfile"].get().strip())
        if os.path.abspath(path) == os.path.abspath(DEFAULT_TEMPLATE):
            messagebox.showerror("Not saved", "Choose a different file name: configs/config.json is the "
                                              "default ORACLE-D config and is not overwritten by the GUI.")
            return None
        if os.path.dirname(os.path.abspath(path)) != CONFIG_DIR:
            messagebox.showerror("Not saved", "Save the config inside the configs/ folder "
                                              "(site files are looked up next to it).")
            return None
        with open(path, "w") as f:
            json.dump(config, f, indent=4)
            f.write("\n")
        self.show(json.dumps(config, indent=4))
        self.status.set(f"Saved {os.path.relpath(path, PROJECT_DIR)}")
        return path

    def on_save(self):
        self.save(for_launch=False)

    def on_run(self):
        if self.process is not None:
            return
        path = self.save(for_launch=True)
        if path is None:
            return
        self.run_dir = None
        # Keep the exact config on screen above the run output, so the user sees what is being run.
        with open(path) as f:
            header = f"# Config being run: {os.path.relpath(path, PROJECT_DIR)}\n{f.read()}\n"
        if "ORACLE_SEED" in os.environ:
            header += (f"# NOTE: ORACLE_SEED={os.environ['ORACLE_SEED']} is set in your shell; it is ignored here "
                       "so the seed field above is used.\n")
        self.show(header + "# ORACLE-D output:\n")
        self.status.set("Running... (baseline, spatial, temporal, combinational, one after another)")
        self.run_button.configure(state="disabled")
        self.process = start_main(path)
        threading.Thread(target=self._pump, daemon=True).start()
        self.after(200, self._poll)

    def _pump(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _poll(self):
        done = False
        while not self.lines.empty():
            line = self.lines.get()
            if line is None:
                done = True
                break
            self.text.insert("end", line)
            self.text.see("end")
            mech = parse_mechanism(line)
            if mech:
                self.status.set(f"Running {mech} mechanism ({MECHANISMS.index(mech) + 1} of {len(MECHANISMS)})...")
            found = parse_run_dir(line)
            if found:
                self.run_dir = found
        if not done:
            self.after(200, self._poll)
            return
        code = self.process.wait()
        self.process = None
        self.run_button.configure(state="normal")
        where = self.run_dir or "(not reported)"
        self.status.set(f"{'Finished' if code == 0 else f'Failed (exit code {code})'}. Run output directory: {where}")

    def on_show_results(self):
        """Show every mechanism's carbon_savings_summary.txt (each starts with its mechanism name)."""
        if not self.run_dir:
            self.status.set("No finished run yet.")
            return
        parts = []
        for mech in MECHANISMS[1:]:   # baseline is the reference, so it has no comparison file
            path = os.path.join(self.run_dir, mech, "carbon_savings_summary.txt")
            if os.path.isfile(path):
                with open(path) as f:
                    parts.append(f.read())
        self.show("\n\n".join(parts) or "No carbon_savings_summary.txt files found in this run.")
        self.status.set(f"Comparison summaries of {self.run_dir} (charts are in its charts/ folder)")

    def on_show_effective(self):
        if not self.run_dir:
            self.status.set("No finished run yet. Use 'Validate' to preview the config that will be written.")
            return
        with open(os.path.join(self.run_dir, "effective_config.json")) as f:
            self.show(f.read())
        self.status.set(f"Effective configuration of {self.run_dir}")


def start_main(config_path):
    """Launch the normal ORACLE-D entry point with ORACLE_CONFIG pointing at config_path.

    ORACLE_SEED is removed from the child's environment: in the GUI the seed field is the only seed
    setting (blank = random), so a leftover shell variable cannot silently override it.
    """
    env = dict(os.environ, ORACLE_CONFIG=config_path, PYTHONUNBUFFERED="1")
    env.pop("ORACLE_SEED", None)
    return subprocess.Popen([sys.executable, os.path.join(SRC_DIR, "Main.py")], cwd=PROJECT_DIR, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def parse_mechanism(line):
    """'Running spatial Scheduling Mechanism...' -> 'spatial' (else None)."""
    line = line.strip()
    if line.startswith("Running ") and line.endswith(" Scheduling Mechanism..."):
        name = line[len("Running "):-len(" Scheduling Mechanism...")]
        return name if name in MECHANISMS else None
    return None


def parse_run_dir(line):
    prefix = "Run output directory: "
    if not line.startswith(prefix):
        return None
    return os.path.join(PROJECT_DIR, line.strip()[len(prefix):])  # no-op if Main printed an absolute path


if __name__ == "__main__":
    Launcher().mainloop()
