"""
_gui_runner.py  —  Subprocess shim for evaluate_gui.py
========================================================
Reads a JSON config file passed as argv[1], calls run_evaluate(**kwargs).
stdout/stderr are captured by the parent GUI process.
Keys not accepted by run_evaluate are ignored (with a warning).
Exit code: 0 = all cells ok/skipped, 1 = error or at least one failed cell.
DO NOT run this file directly.
"""
import inspect
import json
import sys
import traceback
from pathlib import Path

_ROOT = Path(__file__).parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from run_evaluate import run_evaluate

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("[ERROR] Usage: _gui_runner.py <config_json_path>", flush=True)
        sys.exit(1)
    config_path = Path(sys.argv[1])
    if not config_path.exists():
        print(f"[ERROR] Config file not found: {config_path}", flush=True)
        sys.exit(1)
    with open(config_path, "r", encoding="utf-8") as f:
        kwargs = json.load(f)

    name = kwargs.pop("name", "?")
    print(f"[GUI Runner] Starting evaluation: {name}", flush=True)
    print(f"[GUI Runner] Base path: {kwargs.get('base_path', '?')}", flush=True)

    accepted = inspect.signature(run_evaluate).parameters
    unknown = sorted(k for k in kwargs if k not in accepted)
    if unknown:
        print(f"[GUI Runner] Ignoring unknown config key(s): {unknown}", flush=True)
    kwargs = {k: v for k, v in kwargs.items() if k in accepted}

    try:
        result = run_evaluate(**kwargs)
    except Exception as e:
        print(f"[GUI Runner] ERROR: {e}", flush=True)
        print(traceback.format_exc(), flush=True)
        sys.exit(1)

    print(
        f"[GUI Runner] processed={result['processed']}  skipped={result['skipped']}  "
        f"failed={result['failed']}  total={result['total']}",
        flush=True,
    )
    if result.get("failed"):
        print(f"[GUI Runner] {result['failed']} cell(s) failed — see log.", flush=True)
        sys.exit(1)
    print("[GUI Runner] Finished successfully.", flush=True)
    sys.exit(0)