"""
run_config.py  —  TB_CPA_Evaluate
====================================
SINGLE ENTRY POINT — edit only the USER CONFIGURATION section below.

Run with:
    python TB_CPA_Evaluate/run_config.py

Outputs per cell (under 04_Evaluated_Data/{CELLID}/):
    {CELLID}_processed_data.parquet
    {CELLID}_Full_Test_overview_resampled_plot.html
    {CELLID}_step_features.csv
    {CELLID}_meta.json
    {CELLID}_capacity_correction_debug.html     (only when DEBUG = True)

Run log (auto-created):
    06_Logs/debug_logs/evaluate_debug_{hostname}.log
"""

# ============================================================
# USER CONFIGURATION — edit this section only
# ============================================================

# Path to the project root folder (contains 03_Harmonized_Data/, 04_Evaluated_Data/, ...)
BASE_PATH = r"P:\02_CPA\C1-2-03S_sample"

# ── Cell filter ───────────────────────────────────────────────────────────────
# List specific cell IDs to process. Leave empty [] to process ALL cells.
# Example: ["EYG1T4600583", "EYFC34605954"]
RUN_CELL_IDs = ["EYG5W1600838"]

# ── Skip / rerun control ──────────────────────────────────────────────────────
# True  → skip cells whose outputs exist and whose sources and parameters
#         (all settings above + DEBUG) are unchanged since the last run
# False → re-evaluate every cell
SKIP_RERUN = False

# ── Cell parameters ───────────────────────────────────────────────────────────
NOMINAL_CAPACITY = 213.2   # Ah — used for C-rates, step detection, Q_std and FCE
NOMINAL_ENERGY   = None  # Wh — None → FCE_Energy_thruput in step features stays empty
MAX_CELL_VOLT    = 3.8   # V  — upper cutoff (used for full-charge detection)
MIN_CELL_VOLT    = 2.5   # V  — lower cutoff (used for full-discharge detection)

# ── Export ────────────────────────────────────────────────────────────────────
# DEBUG = True → the parquet additionally contains the raw capacity (Q_Ah_cap,
#                Q_Ah_I) and reliability flags (Time_gap, Cap_jump_unexplained,
#                Cap_anchor, Q_valid, ...), and a capacity-correction debug
#                HTML is written per cell. Use for checking single cells.
# DEBUG = False → normal, smaller output.
# Changing DEBUG triggers a rerun of the affected cells.
DEBUG = True

# ── Capacity zero reference ───────────────────────────────────────────────────
# Capacity_Ah is set to 0 at the end of a full C/3 discharge to MIN_CELL_VOLT,
# but only if the cell/chamber temperature lies within
# STANDARD_TEMPERATURE ± TEMPERATURE_TOLERANCE. Discharges at other
# temperatures (e.g. 3 °C tests) are not used as reference.
STANDARD_TEMPERATURE  = 25.0   # degC
TEMPERATURE_TOLERANCE = 5.0    # ± degC

# ── Input column names ────────────────────────────────────────────────────────
# Only needed if the harmonized files of THIS project use different column names.
# Format: {name_used_by_Evaluate: name_in_harmonized_file}
# Example: {"Current_A": "I_A", "Unix_time": "timestamp_s"}
# Leave empty {} when files already use the standard names (normal case).
# Note: renames only — units (mA, ms, ...) are NOT converted.
COLUMN_MAP = {}

# Cell IDs listed here will be force-re-evaluated even when SKIP_RERUN = True.
# Leave empty [] to apply SKIP_RERUN to all cells.
SKIP_RERUN_EXCEPT_IDs = []

# ── Source change detection ───────────────────────────────────────────────────
# Minimum file size increase (KB) in a harmonized source CSV to trigger a
# re-evaluation when SKIP_RERUN = True. Avoids false reruns from metadata-only
# filesystem writes. Raise this if your files grow in very small increments.
SOURCE_SIZE_CHANGE_THRESHOLD_KB = 1

# Columns not written to the parquet file.
EXCLUDE_EXPORT_COLUMNS = ["Total_time_s", "Date_time"]

# ── Overview plot settings ────────────────────────────────────────────────────
# Dynamic resampling keeps a row whenever Voltage or Current changes by more
# than these thresholds, and always keeps at least one row per interval.
# Tighten thresholds (smaller values) for denser plots; loosen for faster rendering.
PLOT_VOLTAGE_THRESHOLD_V = 0.001   # V  — keep row on voltage change > this
PLOT_CURRENT_THRESHOLD_A = 1       # A  — keep row on current change > this
PLOT_MIN_INTERVAL_S      = 60      # s  — force-keep at least 1 row per this interval
PLOT_NTH_POINT           = 100     # int - keep every nth row irrespective of thresholds - for high freq log

# Column names shown in the overview plot. None → defaults
# (Capacity_step_Ah, SOC_PV, Q_std, Step_id_calc, ...).
# Only list keys you want to change, e.g. {"capacity": "Q_Ah_cap"}.
PLOT_COLS = None

# ============================================================
# DO NOT EDIT BELOW THIS LINE
# ============================================================

import sys
import os

# Ensure TB_CPA_Evaluate/ is on sys.path so src.* imports resolve
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from run_evaluate import run_evaluate

result = run_evaluate(
    base_path=BASE_PATH,
    nominal_capacity=NOMINAL_CAPACITY,
    nominal_energy=NOMINAL_ENERGY,
    max_cell_volt=MAX_CELL_VOLT,
    min_cell_volt=MIN_CELL_VOLT,
    standard_temperature=STANDARD_TEMPERATURE,
    temperature_tolerance=TEMPERATURE_TOLERANCE,
    column_map=COLUMN_MAP,
    skip_rerun=SKIP_RERUN,
    skip_rerun_except_ids=SKIP_RERUN_EXCEPT_IDs,
    run_cell_ids=RUN_CELL_IDs,
    source_size_change_threshold_kb=SOURCE_SIZE_CHANGE_THRESHOLD_KB,
    debug=DEBUG,
    exclude_export_columns=EXCLUDE_EXPORT_COLUMNS,
    plot_voltage_threshold_v=PLOT_VOLTAGE_THRESHOLD_V,
    plot_current_threshold_a=PLOT_CURRENT_THRESHOLD_A,
    plot_min_interval_s=PLOT_MIN_INTERVAL_S,
    plot_every_n=PLOT_NTH_POINT,
    plot_cols=PLOT_COLS,
)

print(
    f"\n[Done]  processed={result['processed']}  "
    f"skipped={result['skipped']}  "
    f"failed={result['failed']}\n"
)