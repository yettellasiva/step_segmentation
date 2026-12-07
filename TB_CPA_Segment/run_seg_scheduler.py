"""
run_seg_scheduler.py  —  TB_CPA_Segment daily scheduler
=========================================================
Runs process_sample for several samples of samples.yaml on a daily schedule, with retry on
failure and a pop-up on errors. Same structure as TB_CPA_Evaluate/run_eval_scheduler.py;
schedule it AFTER the Evaluate scheduler, so new step features are segmented the same day.

Each run re-reads samples.yaml and the definitions, so edits apply without a restart.
With skip_rerun a cell is only re-segmented when its step-features file, the definition or the
sample config changed (fingerprint in <cell_id>_segments.parquet).

USAGE:
    python run_seg_scheduler.py

Keep this script running — it loops indefinitely. Edit the USER CONFIGURATION section below.
"""

# ============================================================
# USER CONFIGURATION
# ============================================================

# Each job is one sample of samples.yaml. Required key: sample.
# Optional per-job keys (omit to use the DEFAULT_* values below):
#   cell_ids     list[str]  — [] = all cells of the sample
#   skip_rerun   bool       — True: skip cells whose step file, definition and sample config are unchanged
#   export_plot  bool       — also write <cell_id>_segments_plot.html (slower)
#   definition   str        — use this definition folder instead of the sample's `definition:`
JOBS = [
    {"sample": "C25T1_B1"},
    {"sample": "C25T1_A1"},
    {"sample": "C48T1_C1-2-03S"},
    {"sample": "C48T1_C1-2"},
    {"sample": "C48T1_B2-2"},
    {"sample": "C48T1_B2-1"},
    {"sample": "C48T1_B3"},
    {"sample": "C48T1_B1"},
    {"sample": "C48T1_A1"},
    {"sample": "C48T1_A0"},
]

# ── Defaults — used for any key not specified in a job dict ───────────────────
DEFAULT_CELL_IDS    = []
DEFAULT_SKIP_RERUN  = True
DEFAULT_EXPORT_PLOT = False

# ── Parallel execution ────────────────────────────────────────────────────────
# Max number of samples run at the same time (one thread per sample).
# Keep 1: all samples log through the same 'seg' logger, so parallel samples would
# write into each other's per-sample log files.
MAX_WORKERS = 1

# ── Daily schedule ────────────────────────────────────────────────────────────
# Time-of-day to start the daily run (24-hour clock, local time). Set after the Evaluate run.
DAILY_RUN_TIMES = ["13:00"]

# ── Retry settings ────────────────────────────────────────────────────────────
# Attempts per job and day (1 = no retry). Definition / samples.yaml errors are not retried.
MAX_RETRIES = 1

# Seconds to wait between attempts.
RETRY_WAIT_SECONDS = 60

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
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from seg import DefinitionError, process_sample, read_samples, setup_logging

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "debug_logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, f"seg_scheduler_{datetime.now().strftime('%Y%m%d')}.log")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")     # e.g. cp1252 console: print ✓ / ✗ as '?', don't fail

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("seg_scheduler")


# ---------------------------------------------------------------------------
# Pop-up helper (runs in its own thread so it doesn't block the scheduler)
# ---------------------------------------------------------------------------

def show_popup(title: str, message: str) -> None:
    """Display a non-blocking PySide6 error popup (logged only if PySide6 is missing)."""
    def _show():
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            app = QApplication.instance()
            owns_app = app is None
            if owns_app:
                app = QApplication(sys.argv)
            msg = QMessageBox()
            msg.setIcon(QMessageBox.Critical)
            msg.setWindowTitle(title)
            msg.setText(message)
            msg.setStandardButtons(QMessageBox.Ok)
            msg.show()
            if owns_app:
                app.exec()
        except Exception as exc:
            log.warning(f"Could not show popup: {exc}")

    threading.Thread(target=_show, daemon=True).start()


# ---------------------------------------------------------------------------
# Single-job runner with retry logic
# ---------------------------------------------------------------------------

def run_job_with_retry(job: dict, samples: dict) -> dict:
    """Run one sample with up to MAX_RETRIES attempts. Returns a summary dict."""
    name = job["sample"]
    if name not in samples:
        msg = f"Sample '{name}' is not in samples.yaml."
        log.error(f"[{name}] ✗ {msg}")
        show_popup(f"TB_CPA_Segment — Error [{name}]", msg)
        return {"sample": name, "status": "failed", "error": msg, "attempts": 0}

    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        log.info(f"[{name}] Starting attempt {attempt}/{MAX_RETRIES} ...")
        try:
            summary = process_sample(
                name, samples[name],
                cell_ids=job.get("cell_ids", DEFAULT_CELL_IDS) or None,
                skip_rerun=job.get("skip_rerun", DEFAULT_SKIP_RERUN),
                definition_name=job.get("definition"),
                export_plot=job.get("export_plot", DEFAULT_EXPORT_PLOT),
            )
            counts = summary["status"].value_counts().to_dict() if not summary.empty else {}
            failed = summary.loc[summary["status"] == "failed", ["cell_id", "message"]] if counts else None
            log.info(f"[{name}] ✓ Done — {counts or 'no cells'}")
            if failed is not None and not failed.empty:
                for row in failed.itertuples(index=False):
                    log.warning(f"[{name}]   failed cell {row.cell_id}: {row.message}")
            return {"sample": name, "status": "ok", "cells": counts, "attempts": attempt}

        except (DefinitionError, ValueError) as exc:
            # configuration problem (definition or samples.yaml): retrying won't help
            log.error(f"[{name}] ✗ Not run — fix the definition / samples.yaml:\n{exc}")
            show_popup(f"TB_CPA_Segment — Definition error [{name}]", str(exc)[:2000])
            return {"sample": name, "status": "failed", "error": str(exc), "attempts": attempt}

        except Exception as exc:
            last_error = exc
            log.error(f"[{name}] ✗ Attempt {attempt} failed:\n{traceback.format_exc()}")
            retry = attempt < MAX_RETRIES
            show_popup(f"TB_CPA_Segment — Error [{name}]",
                       f"Sample '{name}' failed on attempt {attempt}/{MAX_RETRIES}.\n\nError: {exc}\n\n"
                       f"{'Retrying in ' + str(RETRY_WAIT_SECONDS) + ' s …' if retry else 'No more retries today.'}")
            if retry:
                log.info(f"[{name}] Waiting {RETRY_WAIT_SECONDS} s before retry …")
                time.sleep(RETRY_WAIT_SECONDS)

    log.error(f"[{name}] All {MAX_RETRIES} attempts exhausted.")
    return {"sample": name, "status": "failed", "error": str(last_error), "attempts": MAX_RETRIES}


# ---------------------------------------------------------------------------
# Run ALL jobs
# ---------------------------------------------------------------------------

def run_all_jobs() -> None:
    log.info(f"=== Starting run: {len(JOBS)} sample(s), up to {MAX_WORKERS} parallel ===")
    start = time.time()
    samples = read_samples()                     # re-read every run: edits apply without restart

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(run_job_with_retry, job, samples) for job in JOBS]
        for future in as_completed(futures):
            s = future.result()
            icon = "✓" if s["status"] == "ok" else "✗"
            log.info(f"{icon} [{s['sample']}] status={s['status']}  cells={s.get('cells', '-')}  "
                     f"attempts={s['attempts']}")

    log.info(f"=== All samples complete in {time.time() - start:.1f} s ===\n")


# ---------------------------------------------------------------------------
# Scheduler loop
# ---------------------------------------------------------------------------

def _next_run_datetime() -> datetime:
    """Next datetime of DAILY_RUN_TIMES."""
    now = datetime.now()
    candidates = []
    for run_time in DAILY_RUN_TIMES:
        hour, minute = map(int, run_time.split(":"))
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        candidates.append(candidate)
    return min(candidates)


def _safe_run_all(context: str) -> None:
    try:
        run_all_jobs()
    except Exception as exc:
        log.critical(f"Unexpected top-level error during {context} run:\n{traceback.format_exc()}")
        show_popup("TB_CPA_Segment — Critical Scheduler Error",
                   f"The scheduler itself crashed:\n\n{exc}\n\nIt will try again at the next scheduled time.")


def main() -> None:
    setup_logging(logging.INFO)                  # 'seg' package → console (+ per-sample log file)
    log.info("TB_CPA_Segment Scheduler started.")
    log.info(f"  Samples        : {[j['sample'] for j in JOBS]}")
    log.info(f"  Max workers    : {MAX_WORKERS}")
    log.info(f"  Daily run times: {DAILY_RUN_TIMES}")
    log.info(f"  Run on startup : {RUN_ON_STARTUP}")
    log.info(f"  Max attempts   : {MAX_RETRIES}  (wait {RETRY_WAIT_SECONDS} s between)")

    if RUN_ON_STARTUP:
        log.info("Running immediately on startup …")
        _safe_run_all("startup")

    while True:
        next_run = _next_run_datetime()
        log.info(f"Next scheduled run at {next_run:%Y-%m-%d %H:%M:%S} "
                 f"(in {(next_run - datetime.now()).total_seconds() / 3600:.1f} h)")
        while (remaining := (next_run - datetime.now()).total_seconds()) > 0:
            time.sleep(min(remaining, 30))       # small chunks so Ctrl-C is responsive
        _safe_run_all("scheduled")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Scheduler stopped by user.")
