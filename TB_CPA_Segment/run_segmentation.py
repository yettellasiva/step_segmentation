"""
run_segmentation.py  —  TB_CPA_Segmentation_v2
-----------------------------------------------
For every selected sample in samples.yaml:
    step features (TB_CPA_Evaluate) → base labels → merge → base labels → standard labels
    → patterns → segments → chains
    → <base_path>/04_Evaluated_Data/<cell_id>/<cell_id>_segments.parquet
      (steps + base_label, standard_label, pattern, segment, chain; rerun info in its metadata)
For continuous runs use run_seg_scheduler.py.
Each sample picks its definition folder with `definition: <folder>` (e.g. custom/c48t1_definitions).
Log: console + <base_path>/06_Logs/debug_logs/segmentation_debug_<host>.log per sample.
"""
import logging
import pandas as pd
from seg import DefinitionError, process_sample, read_samples, setup_logging
SAMPLES       = ["C25T1_B1"]
CELL_IDS      = ["D08CB00C25T1YG46C200001"]
SKIP_RERUN    = False
EXPORT_PLOT   = True
LOG_FOLDER    = None
CONSOLE_LEVEL = logging.INFO
logger = logging.getLogger("seg.run_segmentation")
if __name__ == "__main__":
    setup_logging(CONSOLE_LEVEL)
    samples = read_samples()
    sample_names = SAMPLES or list(samples)
    if unknown := [s for s in sample_names if s not in samples]:
        raise SystemExit(f"Not in samples.yaml: {unknown}")
    summaries = []
    for name in sample_names:
        try:
            summaries.append(process_sample(name, samples[name], CELL_IDS or None, SKIP_RERUN,
                                            log_folder=LOG_FOLDER, export_plot=EXPORT_PLOT))
        except (DefinitionError, ValueError) as exc:
            logger.error(f"{name}: not run\n{exc}")
            summaries.append(pd.DataFrame([{"sample": name, "status": "failed", "message": str(exc)}]))
    summary = pd.concat(summaries, ignore_index=True) if summaries else pd.DataFrame()
    if not summary.empty:                        # details per cell are in the per-sample debug log
        logger.info(f"All samples: {summary['status'].value_counts().to_dict()}")
        for row in summary[summary["status"] == "failed"].itertuples(index=False):
            cell = getattr(row, "cell_id", "")
            logger.warning(f"  failed: {row.sample} {cell if pd.notna(cell) else '(whole sample)'}  {row.message}")
