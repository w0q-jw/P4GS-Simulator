"""Experiment launcher (src/ExperimentLauncher.py) and config layer (src/util/ExperimentConfig.py).

Unlike the other files here, these tests import the WORKING src/ (the launcher is new, so it is not in the
pristine copy). Run from the project folder:
    .venv/bin/python -m unittest discover -s experiments/validation_tests -p test_experiment_launcher.py -v
"""
import json
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(PROJECT, 'src')
if SRC not in sys.path:
    sys.path.insert(0, SRC)
os.environ.setdefault('MPLBACKEND', 'Agg')

import ExperimentLauncher as L                                   # noqa: E402
from util import ExperimentConfig as EC                          # noqa: E402
from globalqueue.RoutingPolicies import RoutingPolicyFactory     # noqa: E402
from jobs.TemporalShifting import TemporalShiftingFactory        # noqa: E402

TEMPLATE = {"Simulation": {"desired_starttime": "2026-01-05 16:00", "simulation_length": 604800, "timestep": 600,
                           "routing": {"policy": "origin_site"}},
            "sites": ["Scot.json", "UoM.json", "RAL.json"],
            "output": {"verbosity": "medium", "debug": False, "log_dir": "logs/runs", "run_label": "x"}}


def read(path):
    with open(path) as f:
        return f.read()


def values(**over):
    v = dict(routing="origin_site", k=0.0, origin_bias=1.0, temporal="submit_immediately",
             start="2026-01-05 16:00", length_s=3600, timestep_s=600, seed=None, run_label="t",
             level="medium", source="synthetic", sites=["Scot.json", "UoM.json", "RAL.json"])
    v.update(over)
    return v


def validate(config):
    return EC.validate(config, os.path.join(PROJECT, 'configs'), data_dir=PROJECT, for_launch=True)


class PolicyNamesMatchFactories(unittest.TestCase):
    """The GUI offers names from ExperimentConfig; they must stay in step with the real factories."""

    def factory_keys(self, path):
        return set(re.findall(r'^\s*"(\w+)": lambda', read(os.path.join(SRC, path)), re.M))

    def test_routing_names_match_factory(self):
        self.assertEqual(set(EC.ROUTING_POLICIES), self.factory_keys('globalqueue/RoutingPolicies.py'))
        for name in EC.ROUTING_POLICIES:
            RoutingPolicyFactory.create_routing_policy(name)

    def test_temporal_names_match_factory_except_none_alias(self):
        self.assertEqual(set(EC.TEMPORAL_POLICIES) | {"none"}, self.factory_keys('jobs/TemporalShifting.py'))
        ci = [['2026-01-05T16:00:00', '100', '100'], ['2026-01-05T16:30:00', '200', '200']]
        for name in EC.TEMPORAL_POLICIES:
            TemporalShiftingFactory.create_temporal_policy(name, site_id='T', carbon_intensity_data=ci)


class GeneratedConfig(unittest.TestCase):
    def test_spatial_policy_and_parameters(self):
        cases = {"origin_site": {"policy": "origin_site"},
                 "capacity_aware_CI": {"policy": "capacity_aware_CI", "k": 1.3},
                 "origin_capacity_aware_CI": {"policy": "origin_capacity_aware_CI", "k": 1.3, "origin_bias": 0.9}}
        for policy, expected in cases.items():
            cfg = L.build_config(values(routing=policy, k=1.3, origin_bias=0.9), TEMPLATE)
            self.assertEqual(cfg["Simulation"]["routing"], expected)

    def test_temporal_policy_is_left_to_the_runner(self):
        # ExperimentRunner sets the temporal policy per mechanism, so the GUI must not pin one.
        cfg = L.build_config(values(), TEMPLATE)
        self.assertNotIn("temporal_policy", cfg["experiment"])

    def test_drain_time_is_written_or_removed(self):
        self.assertEqual(L.build_config(values(drain_s=7200), TEMPLATE)["Simulation"]["max_drain_time"], 7200)
        self.assertNotIn("max_drain_time", L.build_config(values(drain_s=0), TEMPLATE)["Simulation"])

    def test_mechanism_progress_line(self):
        self.assertEqual(L.parse_mechanism("Running spatial Scheduling Mechanism...\n"), "spatial")
        self.assertIsNone(L.parse_mechanism("Running foo Scheduling Mechanism..."))

    def test_sites_and_timing(self):
        cfg = L.build_config(values(sites=["RAL.json"], length_s=7200, timestep_s=300), TEMPLATE)
        self.assertEqual(cfg["sites"], ["RAL.json"])
        self.assertEqual((cfg["Simulation"]["simulation_length"], cfg["Simulation"]["timestep"]), (7200, 300))

    def test_seed_blank_or_explicit(self):
        self.assertIsNone(L.build_config(values(seed=None), TEMPLATE)["experiment"]["seed"])
        self.assertEqual(L.build_config(values(seed=123), TEMPLATE)["experiment"]["seed"], 123)

    def test_template_not_modified(self):
        before = json.dumps(TEMPLATE, sort_keys=True)
        L.build_config(values(routing="capacity_aware_CI", sites=["RAL.json"]), TEMPLATE)
        self.assertEqual(json.dumps(TEMPLATE, sort_keys=True), before)


class Validation(unittest.TestCase):
    def test_valid_config_passes(self):
        self.assertEqual(validate(L.build_config(values(), TEMPLATE)), ([], []))

    def test_rejections(self):
        bad = {"no sites": values(sites=[]), "seed": values(seed=-1),
                              "outside CI data": values(start="2027-06-01 00:00")}
        for name, v in bad.items():
            with self.subTest(name):
                errors, _ = validate(L.build_config(v, TEMPLATE))
                self.assertTrue(errors, name)

    def test_invalid_savings_policy_in_site_file_rejected(self):
        # Self-contained: a temporary copy of RAL.json with a routing name in the savings_policy field.
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(PROJECT, "configs", "RAL.json")) as f:
                site = json.load(f)
            site["savings_policy"] = "capacity_aware_CI"
            with open(os.path.join(tmp, "Bad.json"), "w") as f:
                json.dump(site, f)
            errors, _ = EC.validate(L.build_config(values(sites=["Bad.json"]), TEMPLATE), tmp, data_dir=PROJECT)
        self.assertTrue(any("savings_policy" in e for e in errors), errors)

    def test_parquet_can_be_saved_but_not_launched(self):
        cfg = L.build_config(values(source="parquet"), TEMPLATE)
        errors, warnings = EC.validate(cfg, os.path.join(PROJECT, 'configs'), data_dir=PROJECT, for_launch=False)
        self.assertEqual(errors, [])
        self.assertTrue(warnings)

    def test_workload_levels_scale_site_counts(self):
        for level, expected in (("low", (875, 40)), ("medium", (1750, 80)), ("high", (3500, 160))):
            cfg = L.build_config(values(level=level), TEMPLATE)
            sites = [{"jobs": {"initial_mix": {"ATLAS": 1750}, "regular_incoming_mix": {"ATLAS": 80}}}]
            EC.apply_experiment(cfg, sites)
            self.assertEqual((sites[0]["jobs"]["initial_mix"]["ATLAS"],
                              sites[0]["jobs"]["regular_incoming_mix"]["ATLAS"]), expected)

    def test_legacy_config_untouched(self):
        sites = [{"jobs": {"initial_mix": {"ATLAS": 1}}, "temporal_shifting": {"policy": "x"}}]
        snapshot = json.dumps(sites)
        self.assertEqual(EC.apply_experiment(dict(TEMPLATE), sites), {"experiment_block": False})
        self.assertEqual(json.dumps(sites), snapshot)


class LaunchPath(unittest.TestCase):
    def test_runs_main_with_config_and_without_shell_seed(self):
        captured = {}

        class FakePopen:
            def __init__(self, args, **kw):
                captured.update(args=args, **kw)
        real = L.subprocess.Popen
        L.subprocess.Popen, os.environ["ORACLE_SEED"] = FakePopen, "5"
        try:
            L.start_main("/tmp/some_config.json")
        finally:
            L.subprocess.Popen = real
            del os.environ["ORACLE_SEED"]
        self.assertEqual(captured["args"], [sys.executable, os.path.join(SRC, "Main.py")])
        self.assertEqual(captured["cwd"], PROJECT)
        self.assertEqual(captured["env"]["ORACLE_CONFIG"], "/tmp/some_config.json")
        self.assertNotIn("ORACLE_SEED", captured["env"])

    def test_run_dir_parsed_from_main_output(self):
        self.assertEqual(L.parse_run_dir("Run output directory: logs/runs/abc\n"),
                         os.path.join(PROJECT, "logs/runs/abc"))
        self.assertIsNone(L.parse_run_dir("Simulation Started. Good Luck\n"))


class NoSchedulerLogicInGui(unittest.TestCase):
    def test_launcher_imports_no_simulation_modules(self):
        src = read(os.path.join(SRC, "ExperimentLauncher.py"))
        imports = set(re.findall(r'^(?:from|import)\s+([\w.]+)', src, re.M))
        forbidden = {"simulation", "cluster", "jobs", "globalqueue", "datalogger"}
        self.assertFalse({i.split('.')[0] for i in imports} & forbidden, imports)


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "needs a display")
class Window(unittest.TestCase):
    def setUp(self):
        self.app = L.Launcher()
        self.app.withdraw()

    def tearDown(self):
        self.app.destroy()

    def test_parameter_boxes_follow_policy(self):
        for policy, states in (("origin_site", ("disabled", "disabled")),
                               ("capacity_aware_CI", ("normal", "disabled")),
                               ("origin_capacity_aware_CI", ("normal", "normal"))):
            self.app.v["routing"].set(policy)
            self.app._toggle_routing_params()
            self.assertEqual((str(self.app.k_entry.cget("state")), str(self.app.ob_entry.cget("state"))), states)

    def test_site_ticks_keep_config_order(self):
        for f, var in self.app.site_vars.items():
            var.set(f in ("RAL.json", "QMUL.json", "Scot.json"))
        self.assertEqual(self.app.enabled_sites(), ["Scot.json", "RAL.json", "QMUL.json"])


if __name__ == "__main__":
    unittest.main()
