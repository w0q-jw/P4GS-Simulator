"""Per-site bar charts comparing the scheduling mechanisms run by ExperimentRunner.

For every site (and for all sites combined) one PNG is written with two panels:
  left  - carbon emissions (kg CO2e) per mechanism
  right - jobs completed as a % of that site's baseline
"""

import os

import matplotlib.pyplot as plt

from util import Logging

logger = Logging.get_logger()

# Fixed colour per mechanism (categorical slots 1-4, colourblind-validated in order).
# Colour follows the mechanism, so it is the same in every chart.
MECHANISM_COLOURS = {
    "baseline": "#257de0",       # blue
    "spatial": "#f47230",        # orange
    "temporal": "#00b894",       # aqua
    "combinational": "#f2a600",  # yellow
}
TEXT = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e5e5e5"
ALL_SITES = "All sites"


def collect_site_metrics(simulations):
    """Returns {site_id: {mechanism: {"carbon_kg": float, "jobs_finished": int}}}.

    Values come from each site's DataLogger, i.e. what *ran at* that site
    (with spatial routing, jobs can run at a site other than their origin).
    """
    metrics = {}
    for mechanism, sim in simulations.items():
        for site in sim._site_list:
            dl = site.data_logger
            metrics.setdefault(site.site_id, {})[mechanism] = {
                "carbon_kg": dl._total_carbon_consumed / 1e3,
                "jobs_finished": dl._jobs_finished,
            }
        totals = metrics.setdefault(ALL_SITES, {})
        totals[mechanism] = {
            "carbon_kg": sum(m[mechanism]["carbon_kg"] for k, m in metrics.items() if k != ALL_SITES),
            "jobs_finished": sum(m[mechanism]["jobs_finished"] for k, m in metrics.items() if k != ALL_SITES),
        }
    return metrics


def _style_axis(ax):
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="x", colors=TEXT_SECONDARY, labelsize=8, length=0)
    ax.tick_params(axis="y", colors=TEXT, labelsize=9, length=0)
    ax.grid(True, axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.invert_yaxis()  # baseline at the top, as in the table layout


def _bar_panel(ax, labels, values, colours, title, fmt, xlim=None, reference=None):
    y = range(len(labels))
    bars = ax.barh(y, values, height=0.55, color=colours, edgecolor="white", linewidth=1)
    ax.set_yticks(list(y))
    ax.set_yticklabels([label.capitalize() for label in labels])
    ax.set_title(title, loc="left", fontsize=10, color=TEXT, pad=10)
    _style_axis(ax)

    top = max([v for v in values if v is not None] + [reference or 0, 1e-9])
    ax.set_xlim(0, xlim if xlim else top * 1.18)

    if reference is not None:
        ax.axvline(reference, color=TEXT_SECONDARY, linewidth=1, linestyle="--", zorder=3)

    # Value at the tip of each bar, in text colour (never the bar colour).
    for bar, value in zip(bars, values):
        ax.text(bar.get_width() + ax.get_xlim()[1] * 0.01, bar.get_y() + bar.get_height() / 2,
                fmt(value), va="center", ha="left", fontsize=8.5, color=TEXT)


def plot_site_chart(site_id, site_metrics, output_dir, mechanisms):
    labels = [m for m in mechanisms if m in site_metrics]
    colours = [MECHANISM_COLOURS.get(m, TEXT_SECONDARY) for m in labels]

    carbon = [site_metrics[m]["carbon_kg"] for m in labels]
    baseline_jobs = site_metrics.get("baseline", {}).get("jobs_finished", 0)
    jobs_pct = [(site_metrics[m]["jobs_finished"] / baseline_jobs * 100) if baseline_jobs else 0.0
                for m in labels]

    fig, (ax_carbon, ax_jobs) = plt.subplots(1, 2, figsize=(11, 3.4))
    fig.patch.set_facecolor("white")

    _bar_panel(ax_carbon, labels, carbon, colours,
               "Carbon emissions (kg CO₂e)", lambda v: f"{v:,.1f}")
    _bar_panel(ax_jobs, labels, jobs_pct, colours,
               "Jobs completed (% of baseline)", lambda v: f"{v:.1f}%",
               xlim=max(jobs_pct + [100]) * 1.18, reference=100)
    ax_jobs.set_yticklabels([])

    if not baseline_jobs:
        ax_jobs.text(0.5, 0.5, "No baseline jobs finished at this site",
                     transform=ax_jobs.transAxes, ha="center", color=TEXT_SECONDARY)

    fig.suptitle(site_id, x=0.01, ha="left", fontsize=12, fontweight="bold", color=TEXT)
    fig.tight_layout(rect=(0, 0, 1, 0.94))

    os.makedirs(output_dir, exist_ok=True)
    safe_name = site_id.replace(" ", "_").replace(os.sep, "_")
    path = os.path.join(output_dir, f"{safe_name}_mechanisms.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path, carbon, jobs_pct


def plot_mechanism_comparison(simulations, run_dir, mechanisms):
    """Writes one chart per site plus an all-sites chart and a CSV of the plotted values."""
    output_dir = os.path.join(run_dir, "charts")
    metrics = collect_site_metrics(simulations)

    rows = ["site,mechanism,carbon_kg,jobs_finished,jobs_pct_of_baseline"]
    paths = []
    for site_id in [s for s in metrics if s != ALL_SITES] + [ALL_SITES]:
        path, carbon, jobs_pct = plot_site_chart(site_id, metrics[site_id], output_dir, mechanisms)
        paths.append(path)
        for mechanism, c, pct in zip([m for m in mechanisms if m in metrics[site_id]], carbon, jobs_pct):
            rows.append(f"{site_id},{mechanism},{c:.3f},"
                        f"{metrics[site_id][mechanism]['jobs_finished']},{pct:.2f}")

    with open(os.path.join(output_dir, "mechanism_comparison.csv"), "w") as f:
        f.write("\n".join(rows) + "\n")

    logger.info(f"Mechanism comparison charts saved to {output_dir}")
    return paths
