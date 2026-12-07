"""
scheduler.py  —  TB_CPA_Evaluate Parallel Scheduler
=====================================================
Runs run_evaluate across multiple BASE_PATHs in parallel threads,
on a daily schedule, with automatic retry on failure and a pop-up
notification on unexpected errors.

USAGE:
    python scheduler.py

Keep this script running — it will loop indefinitely.
Edit the USER CONFIGURATION section below.
"""

# ============================================================
# USER CONFIGURATION
# ============================================================

# Each job is a dict. Required keys: base_path, label.
# All other keys are optional — omit any to use the DEFAULT_* fallback below.
#
# Per-job keys (all optional):
#   run_cell_ids                     list[str]  — [] = all cells
#   nominal_capacity                 float  Ah
#   nominal_energy                   float  Wh  — None → no energy FCE
#   max_cell_volt                    float  V
#   min_cell_volt                    float  V
#   standard_temperature             float  degC — capacity zero reference temperature
#   temperature_tolerance            float  degC — ± window around standard_temperature
#   column_map                       dict   {name_used_by_Evaluate: name_in_file}; {} = standard names
#   skip_rerun                       bool
#   skip_rerun_except_ids            list[str]
#   source_size_change_threshold_kb  float
#   debug                            bool   — True → flags in parquet + debug HTML
#   exclude_export_columns           list[str]
#   plot_voltage_threshold_v         float  V
#   plot_current_threshold_a         float  A
#   plot_min_interval_s              int    s
#   plot_nth_point                   int
#   plot_cols                        dict   — overview plot column overrides; None = defaults

JOBS = [
    {
        "base_path": r"K:\02_CPA\preA_sample",
        "label": "C48T1_plus_preA",
        "run_cell_ids": [],
        "nominal_capacity": 215.93,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"L:\02_CPA\preA_sample",
        "label": "C25TLH_preA",
        "run_cell_ids": [],
        "nominal_capacity": 40,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\C1-2-03S_sample",
        "label": "C48T1_C1-2-03S",
        "run_cell_ids": [],
        "nominal_capacity": 213.2,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\B3_sample",
        "label": "C48T1_B3",
        "run_cell_ids": [],
        "nominal_capacity": 213.2,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\B5_sample",
        "label": "C48T1_B5",
        "run_cell_ids": [],
        "nominal_capacity": 213.2,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\C3_sample",
        "label": "C48T1_C3",
        "run_cell_ids": [],
        "nominal_capacity": 213.2,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\C1-2_sample",
        "label": "C48T1_C1-2",
        "run_cell_ids": [],
        "nominal_capacity": 213.2,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\B2-2_sample",
        "label": "C48T1_B2-2",
        "run_cell_ids": [],
        "nominal_capacity": 215.9,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\B2-1_sample",
        "label": "C48T1_B2-1",
        "run_cell_ids": [],
        "nominal_capacity": 215.9,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\B1_sample",
        "label": "C48T1_B1",
        "run_cell_ids": [],
        "nominal_capacity": 213.8,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\A1_sample",
        "label": "C48T1_A1",
        "run_cell_ids": [],
        "nominal_capacity": 215,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"P:\02_CPA\A0_sample",
        "label": "C48T1_A0",
        "run_cell_ids": [],
        "nominal_capacity": 215,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"N:\02_CPA\A1_Sample",
        "label": "C25T1_A1",
        "run_cell_ids": [],
        "nominal_capacity": 109,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"N:\02_CPA\B1_Sample",
        "label": "C25T1_B1",
        "run_cell_ids": [],
        "nominal_capacity": 107.15,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    {
        "base_path": r"N:\02_CPA\B2_Sample",
        "label": "C25T1_B2",
        "run_cell_ids": [],
        "nominal_capacity": 109,  # Ah
        "max_cell_volt": 3.8,  # V
        "min_cell_volt": 2.5,  # V
    },
    # Example with different cell chemistry and input column names:
    # {
    #     "base_path": r"C:\...\NMC_batch",
    #     "label": "NMC_batch",
    #     "run_cell_ids": [],          # [] = all cells
    #     "nominal_capacity": 100,     # Ah  — different cell!
    #     "nominal_energy":   370,     # Wh
    #     "max_cell_volt":    4.2,     # V
    #     "min_cell_volt":    2.8,     # V
    #     "column_map": {"Current_A": "I_A"},   # this project names current "I_A"
    #     "skip_rerun": True,
    # },
]

# ── Defaults — used for any key not specified in a job dict ───────────────────
DEFAULT_NOMINAL_CAPACITY             = 215     # Ah
DEFAULT_NOMINAL_ENERGY               = None    # Wh — None → FCE_Energy_thruput stays empty
DEFAULT_MAX_CELL_VOLT                = 3.8     # V
DEFAULT_MIN_CELL_VOLT                = 2.5     # V
DEFAULT_STANDARD_TEMPERATURE         = 25.0    # degC — capacity zero reference only at this temperature …
DEFAULT_TEMPERATURE_TOLERANCE        = 5.0     # ± degC — … within this window
DEFAULT_COLUMN_MAP                   = {}      # {} = harmonized files use standard column names
DEFAULT_SKIP_RERUN                   = False
DEFAULT_SKIP_RERUN_EXCEPT_IDs        = []
DEFAULT_SOURCE_SIZE_CHANGE_KB        = 1000
DEFAULT_DEBUG                        = False   # scheduled runs: normal output; use run_config.py for debug
DEFAULT_EXCLUDE_EXPORT_COLUMNS       = ["Total_time_s", "Date_time"]
DEFAULT_PLOT_VOLTAGE_THRESHOLD_V     = 0.001
DEFAULT_PLOT_CURRENT_THRESHOLD_A     = 1
DEFAULT_PLOT_MIN_INTERVAL_S          = 60
DEFAULT_PLOT_NTH_POINT               = 100
DEFAULT_PLOT_COLS                    = None    # None = overview plot default columns

# ── Parallel execution ────────────────────────────────────────────────────────
# Max number of jobs to run at the same time (one thread per job).
# Set to 1 to run sequentially.
MAX_WORKERS = 1

# ── Daily schedule ────────────────────────────────────────────────────────────
# Time-of-day to start the daily run (24-hour clock, local time).
DAILY_RUN_TIMES = ["06:30","11:30", "23:30"]

# ── Retry settings ────────────────────────────────────────────────────────────
# How many times to retry a failed job before giving up (for the day).
MAX_RETRIES = 1

# Seconds to wait between retries.
RETRY_WAIT_SECONDS = 60   # 10 minutes

# ── Run immediately on start ──────────────────────────────────────────────────
# True  → run all jobs right now, then also wait for the daily schedule.
# False → wait for the first scheduled time before running.
RUN_ON_STARTUP = False

# ============================================================
# DO NOT EDIT BELOW THIS LINE
# ============================================================

import sys
import os
import time
import logging
import threading
import traceback
from PySide6.QtWidgets import QApplication, QMessageBox
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "debug_logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, f"scheduler_{datetime.now().strftime('%Y%m%d')}.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("scheduler")


# ---------------------------------------------------------------------------
# Pop-up helper (runs in its own thread so it doesn't block the scheduler)
# ---------------------------------------------------------------------------

def show_popup(title: str, message: str) -> None:
    """Display a non-blocking PySide6 error popup."""
    def _show():
        try:
            app = QApplication.instance()
            owns_app = app is None
            if owns_app:
                app = QApplication(sys.argv)
            msg = QMessageBox()
            msg.setIcon(QMessageBox.Critical)
            msg.setWindowTitle(title)
            msg.setText(message)
            msg.setStandardButtons(QMessageBox.Ok)
            msg.setWindowFlag(msg.windowFlags() | msg.windowFlags())
            msg.show()
            if owns_app:
                app.exec()
        except Exception as exc:
            log.warning(f"Could not show popup: {exc}")

    threading.Thread(target=_show, daemon=True).start()


# ---------------------------------------------------------------------------
# Single-job runner with retry logic
# ---------------------------------------------------------------------------

def run_job_with_retry(job: dict) -> dict:
    """
    Run one job (one base_path) with up to MAX_RETRIES attempts.
    Returns a summary dict.
    """
    label = job.get("label", job["base_path"])
    attempt = 0
    last_error = None

    # Make sure TB_CPA_Evaluate is importable
    script_dir = os.path.dirname(os.path.abspath(__file__))
    evaluate_dir = os.path.join(script_dir, "TB_CPA_Evaluate")
    if evaluate_dir not in sys.path:
        sys.path.insert(0, evaluate_dir)

    while attempt < MAX_RETRIES:
        attempt += 1
        log.info(f"[{label}] Starting attempt {attempt}/{MAX_RETRIES} ...")

        try:
            from run_evaluate import run_evaluate  # import here so each thread gets a fresh import

            # Resolve each param: per-job value takes priority, else use DEFAULT_*
            def p(key, default):
                return job.get(key, default)

            result = run_evaluate(
                base_path=job["base_path"],
                nominal_capacity=p("nominal_capacity",                   DEFAULT_NOMINAL_CAPACITY),
                nominal_energy=  p("nominal_energy",                     DEFAULT_NOMINAL_ENERGY),
                max_cell_volt=   p("max_cell_volt",                      DEFAULT_MAX_CELL_VOLT),
                min_cell_volt=   p("min_cell_volt",                      DEFAULT_MIN_CELL_VOLT),
                standard_temperature= p("standard_temperature",          DEFAULT_STANDARD_TEMPERATURE),
                temperature_tolerance=p("temperature_tolerance",         DEFAULT_TEMPERATURE_TOLERANCE),
                column_map=      p("column_map",                         DEFAULT_COLUMN_MAP),
                skip_rerun=      p("skip_rerun",                         DEFAULT_SKIP_RERUN),
                skip_rerun_except_ids=p("skip_rerun_except_ids",         DEFAULT_SKIP_RERUN_EXCEPT_IDs),
                run_cell_ids=    p("run_cell_ids",                       []),
                source_size_change_threshold_kb=p("source_size_change_threshold_kb", DEFAULT_SOURCE_SIZE_CHANGE_KB),
                debug=           p("debug",                              DEFAULT_DEBUG),
                exclude_export_columns=p("exclude_export_columns",       DEFAULT_EXCLUDE_EXPORT_COLUMNS),
                plot_voltage_threshold_v=p("plot_voltage_threshold_v",   DEFAULT_PLOT_VOLTAGE_THRESHOLD_V),
                plot_current_threshold_a=p("plot_current_threshold_a",   DEFAULT_PLOT_CURRENT_THRESHOLD_A),
                plot_min_interval_s=     p("plot_min_interval_s",        DEFAULT_PLOT_MIN_INTERVAL_S),
                plot_every_n=            p("plot_nth_point",             DEFAULT_PLOT_NTH_POINT),
                plot_cols=               p("plot_cols",                  DEFAULT_PLOT_COLS),
            )

            log.info(
                f"[{label}] ✓ Done — "
                f"processed={result['processed']}  "
                f"skipped={result['skipped']}  "
                f"failed={result['failed']}"
            )
            return {"label": label, "status": "ok", "result": result, "attempts": attempt}

        except Exception as exc:
            last_error = exc
            tb = traceback.format_exc()
            log.error(f"[{label}] ✗ Attempt {attempt} failed:\n{tb}")

            msg = (
                f"Job '{label}' failed on attempt {attempt}/{MAX_RETRIES}.\n\n"
                f"Error: {exc}\n\n"
                f"{'Retrying in ' + str(RETRY_WAIT_SECONDS) + ' s …' if attempt < MAX_RETRIES else 'No more retries today.'}"
            )
            show_popup(f"TB_CPA_Evaluate — Error [{label}]", msg)

            if attempt < MAX_RETRIES:
                log.info(f"[{label}] Waiting {RETRY_WAIT_SECONDS} s before retry …")
                time.sleep(RETRY_WAIT_SECONDS)

    log.error(f"[{label}] All {MAX_RETRIES} attempts exhausted.")
    return {"label": label, "status": "failed", "error": str(last_error), "attempts": attempt}


# ---------------------------------------------------------------------------
# Run ALL jobs in parallel
# ---------------------------------------------------------------------------

def run_all_jobs() -> None:
    log.info(f"=== Starting run: {len(JOBS)} job(s), up to {MAX_WORKERS} parallel ===")
    start = time.time()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(run_job_with_retry, job): job for job in JOBS}
        for future in as_completed(futures):
            summary = future.result()
            status_icon = "✓" if summary["status"] == "ok" else "✗"
            log.info(
                f"{status_icon} [{summary['label']}] finished with status={summary['status']} "
                f"after {summary['attempts']} attempt(s)"
            )

    elapsed = time.time() - start
    log.info(f"=== All jobs complete in {elapsed:.1f} s ===\n")


# ---------------------------------------------------------------------------
# Scheduler loop
# ---------------------------------------------------------------------------

def _next_run_datetime() -> datetime:
    "Return the next datetime object for DAILY_RUN_TIMES."
    now = datetime.now()
    candidates = []

    for run_time in DAILY_RUN_TIMES:
        hour, minute = map(int, run_time.split(":"))
        candidate = now.replace(
            hour=hour,
            minute=minute,
            second=0,
            microsecond=0,
        )
        if candidate <= now:
            candidate += timedelta(days=1)
        candidates.append(candidate)

    return min(candidates)


def main() -> None:
    log.info("TB_CPA_Evaluate Scheduler started.")
    log.info(f"  Jobs          : {[j['label'] for j in JOBS]}")
    log.info(f"  Max workers   : {MAX_WORKERS}")
    log.info(f"  Daily run times: {DAILY_RUN_TIMES}")
    log.info(f"  Run on startup: {RUN_ON_STARTUP}")
    log.info(f"  Max retries   : {MAX_RETRIES}  (wait {RETRY_WAIT_SECONDS} s between)")

    if RUN_ON_STARTUP:
        log.info("Running immediately on startup …")
        try:
            run_all_jobs()
        except Exception as exc:
            log.critical(f"Unexpected top-level error during startup run: {exc}")
            show_popup("TB_CPA_Evaluate — Critical Error", str(exc))

    while True:
        next_run = _next_run_datetime()
        wait_s = (next_run - datetime.now()).total_seconds()
        log.info(f"Next scheduled run at {next_run.strftime('%Y-%m-%d %H:%M:%S')} "
                 f"(in {wait_s/3600:.1f} h)")

        # Sleep in small chunks so Ctrl-C is responsive
        while True:
            remaining = (next_run - datetime.now()).total_seconds()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 30))

        try:
            run_all_jobs()
        except Exception as exc:
            tb = traceback.format_exc()
            log.critical(f"Unexpected top-level error during scheduled run:\n{tb}")
            show_popup(
                "TB_CPA_Evaluate — Critical Scheduler Error",
                f"The scheduler itself crashed:\n\n{exc}\n\nIt will try again tomorrow.",
            )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Scheduler stopped by user (KeyboardInterrupt).")