"""
run_evaluate.py  —  TB_CPA_Evaluate
======================================
Per cell: load harmonized data → Step_id_calc / Mode_calc → cumulative and
corrected capacity (Capacity_Ah) → Q_std / SOC_dch_reset / SOC_PV → step features →
export parquet, step features CSV, overview HTML and meta.

Run via:
    python TB_CPA_Evaluate/run_config.py
"""
import json
import logging
import socket
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from src.paths import PATHS_OBJ, long_path
from src.cleaning import fix_step_series_generic, check_time_gap
from src.interpolation import dynamic_resampling
from src.plotting import plot_cell_data, plot_capacity_correction, DEBUG_EVENTS
from src.eval_steps import extract_step_features, enrich_steps, phase_params, EVAL_STEPS_VERSION
from src.meta import read_meta, write_meta, sources_changed, params_changed, build_gaps_info
from src.data_io import read_harm_cell_data, write_parquet, source_file_segments
from src.step_id import add_step_id_calc, step_id_calc_params, split_steps_at_gaps
from src.soc_calc_v2 import ZeroReset, correct_capacity, cumulative_capacity
from src.q_std import compute_q_std_soc, compute_soc_pv, q_std_params, N_STD_CYCLE, STD_C_RATE, COL_QSTD, COL_SOC, COL_SOC_PV

logger = logging.getLogger(__name__)

STEP_GAP_S = 900 #seconds          # Start a new step wherever the time between two rows exceeds gap_s

ZERO_RESET_DV_V  = 0.002                              # cut-off: V <= V_min + this
ZERO_RESET_I_TOL = 0.05                               # ±5 % around the std discharge current
ZERO_RESET_TEMPS = ("T_Cell_degC", "T_Chamber_degC")
TIME_GAP_WARN_S  = 3600

# raw capacity + reliability flags: needed in memory, exported only in debug mode
EXPORT_DEBUG_ONLY = ["Q_Ah_cap", "Q_Ah_I",
                     "Time_gap", "Cap_jump_unexplained", "Data_invalid",
                     "Cap_break", "Cap_anchor", "Q_backref", "SOC_PV_anchor", "SOC_PV_backref"]


def _jsonable(d):
    """JSON round-trip (tuples → lists) so the params comparison against meta is stable."""
    return json.loads(json.dumps(d))


def run_evaluate(
    base_path,
    nominal_capacity: float,
    max_cell_volt: float,
    min_cell_volt: float,
    standard_temperature: float = 25,
    temperature_tolerance: float = 5.0,
    nominal_energy: float | None = None,
    skip_rerun: bool = True,
    skip_rerun_except_ids: list | None = None,
    run_cell_ids: list | None = None,
    log_path=None,
    source_size_change_threshold_kb: float = 100,
    plot_voltage_threshold_v: float = 0.002,
    plot_current_threshold_a: float | None = None,
    plot_min_interval_s: int = 60,
    plot_every_n: int | None = 100,
    exclude_export_columns: list | None = None,
    column_map: dict | None = None,
    plot_cols: dict | None = None,
    debug: bool = False,
) -> dict:
    """
    Batch preprocessing pipeline.

    Parameters
    ----------
    base_path             : Project root (contains 03_Harmonized_Data/, 04_Evaluated_Data/)
    nominal_capacity      : Nominal cell capacity in Ah
    max_cell_volt         : Upper voltage cutoff (V) — full-charge detection
    min_cell_volt         : Lower voltage cutoff (V) — full-discharge detection
    standard_temperature  : Std temperature (degC) for the capacity zero reference
    temperature_tolerance : ± tolerance (degC) around standard_temperature
    skip_rerun            : True → skip cells whose sources and params are unchanged
    skip_rerun_except_ids : Cell IDs to force-rerun even when skip_rerun=True
    run_cell_ids          : Restrict to these cell IDs; None/[] = all cells
    log_path              : Folder for the debug log; None = BASE_PATH/06_Logs/debug_logs/
    exclude_export_columns: Columns not written to the parquet
    column_map            : {canonical_name: name_in_harmonized_file} for this project
    plot_cols             : Overrides for plotting.DEFAULT_PLOT_COLS
    debug                 : True → also export raw capacity and reliability flags

    Returns
    -------
    dict with keys: processed, skipped, failed, total
    """
    cell_config = {"nominal_capacity": nominal_capacity, "nominal_energy": nominal_energy}
    skip_rerun_except_ids  = skip_rerun_except_ids or []
    run_cell_ids           = run_cell_ids or []
    exclude_export_columns = exclude_export_columns or []

    paths = PATHS_OBJ(base_path=base_path)
    harmonized_path = long_path(paths.harmonized_path)
    evaluated_path  = long_path(paths.evaluated_path)
    evaluated_path.mkdir(parents=True, exist_ok=True)

    # ── Logging ───────────────────────────────────────────────────────────────
    _setup_logging(log_path or paths.debug_path)
    logger.info(f"\n>>>>>>>>>> TB_CPA_Evaluate  —  run started at {time.strftime('%Y-%m-%d %H:%M:%S')} <<<<<<<<<<\n")
    logger.info(f"Harmonized path  : {harmonized_path}")
    logger.info(f"Evaluated path   : {evaluated_path}")
    logger.info(
        f"skip_rerun={skip_rerun}  |  except={skip_rerun_except_ids}  |  debug={debug}  |  "
        f"nominal_cap={nominal_capacity} Ah  |  V_max={max_cell_volt} V  |  V_min={min_cell_volt} V"
    )

    # ── Discover cell IDs ─────────────────────────────────────────────────────
    if run_cell_ids:
        cell_ids = [c for c in run_cell_ids if (harmonized_path / c).is_dir()]
    else:
        cell_ids = sorted(d.name for d in harmonized_path.iterdir() if d.is_dir())
    logger.info(f"Found {len(cell_ids)} cell(s) to consider.")
    counts = dict(processed=0, skipped=0, failed=0, total=len(cell_ids))

    # ── Settings shared by all cells ──────────────────────────────────────────
    i_std = abs(nominal_capacity) * STD_C_RATE
    zero_reset = ZeroReset(
        volt=min_cell_volt + ZERO_RESET_DV_V,
        current_range=(-(1 + ZERO_RESET_I_TOL) * i_std, -(1 - ZERO_RESET_I_TOL) * i_std),
        temp_range=(standard_temperature - temperature_tolerance,
                    standard_temperature + temperature_tolerance),
        temp_cols=ZERO_RESET_TEMPS,
        anchor="last",
        q_ref=0.0,
    )
    phase_kw = phase_params(nominal_capacity)
    params = _jsonable({
        "nominal_capacity_Ah":   nominal_capacity,
        "max_cell_volt_V":       max_cell_volt,
        "min_cell_volt_V":       min_cell_volt,
        "step_features_version": EVAL_STEPS_VERSION,
        "std_Temp_degC":         standard_temperature,
        "std_Temp_tol_degC":     temperature_tolerance,
        "phase_kw":              phase_kw,
        "step_id_calc_kw":       step_id_calc_params(nominal_capacity),
        "zero_reset_kw":         asdict(zero_reset),
        "q_std_kw":              q_std_params(),
        "column_map":            column_map or {},
        "debug":                 debug,
    })

    # ── Main loop ─────────────────────────────────────────────────────────────
    for CELLID in cell_ids:
        out_path           = long_path(evaluated_path / CELLID)
        processed_parquet  = out_path / f"{CELLID}_processed_data.parquet"
        overview_html      = out_path / f"{CELLID}_Full_Test_overview_resampled_plot.html"
        step_features_name = f"{CELLID}_step_features.csv"
        step_features_csv  = out_path / step_features_name
        debug_html         = out_path / f"{CELLID}_capacity_correction_debug.html"

        if (
            skip_rerun
            and CELLID not in skip_rerun_except_ids
            and processed_parquet.exists()
            and overview_html.exists()
            and step_features_csv.exists()
        ):
            meta = read_meta(out_path, CELLID)
            if meta is None:
                logger.info(f"  RERUN {CELLID}  (no meta found — legacy run)")
            else:
                src_changed, src_reason = sources_changed(
                    meta, harmonized_path / CELLID,
                    threshold_bytes=int(source_size_change_threshold_kb * 1024),
                )
                par_changed, par_reason = params_changed(meta, params)
                if not src_changed and not par_changed:
                    logger.info(f"  SKIP  {CELLID}  (sources and params unchanged)")
                    counts["skipped"] += 1
                    continue
                logger.info(f"  RERUN {CELLID}  — {src_reason or par_reason}")

        logger.info(f"\n-------------- Running evaluation for {CELLID} --------------")
        t0 = time.perf_counter()

        try:
            # ── 1. Load ───────────────────────────────────────────────────────
            logger.info(f"  >> loading harmonized data for {CELLID}")
            cell_df = read_harm_cell_data(harmonized_path, CELLID, column_map=column_map)
            if cell_df.empty:
                raise ValueError(f"No data loaded for cell {CELLID}")
            source_names = cell_df.attrs.get("source_files", [])

            gap_flag, gap_indx, gap_time = check_time_gap(cell_df, threshold=TIME_GAP_WARN_S)
            if gap_flag:
                logger.warning(f"  !! Time gaps detected in {CELLID}: "
                               f"{np.round(gap_time / 60, 1)} min — check overview plot")
            gaps_info = build_gaps_info(cell_df, gap_indx, gap_time) if gap_flag else []

            # ── 2. Steps ──────────────────────────────────────────────────────
            if "Step" in cell_df:                       # institute step, kept for reference only
                cell_df["Step_id"] = fix_step_series_generic(cell_df["Step"])
            cell_df = add_step_id_calc(cell_df, nominal_capacity)
            cell_df = split_steps_at_gaps(cell_df)
            n_inst = cell_df["Step_id"].nunique() if "Step_id" in cell_df else "n/a"
            logger.info(f"  >> Step_id_calc: {int(cell_df['Step_id_calc'].iloc[-1]) + 1} steps "
                        f"(institute Step_id: {n_inst}, source: {cell_df.attrs.get('step_source')})")

            # ── 3. Capacity ───────────────────────────────────────────────────
            logger.info("  >> cumulative + corrected capacity")
            cell_df = cumulative_capacity(cell_df)
            cell_df["FCE_calc"] = cell_df["Q_Tot_Dch_calc"] / nominal_capacity
            cell_df = correct_capacity(cell_df, method=zero_reset)

            # ── 4. Q_std + SOC ────────────────────────────────────────────────
            logger.info(f"  >> {COL_QSTD} and {COL_SOC}, {COL_SOC_PV}")
            cell_df, q_steps = compute_q_std_soc(
                cell_df, nominal_capacity, min_cell_volt, max_cell_volt,
                temp_range=zero_reset.temp_range, temp_cols=ZERO_RESET_TEMPS,
            )
            cell_df = compute_soc_pv(cell_df, q_steps, nominal_capacity, max_cell_volt)

            q_refs = q_steps.loc[q_steps["Q_std_ref"], COL_QSTD]
            if q_refs.empty:
                logger.warning(f"  !! no std cycle >= {N_STD_CYCLE} found — {COL_QSTD} / {COL_SOC} are NaN")
            else:
                logger.info(f"  >> {COL_QSTD} refs (step: Ah): {q_refs.round(3).to_dict()}")

            # ── 5. Step features ──────────────────────────────────────────────
            step_df = None
            try:
                logger.info("  >> extracting step features")
                step_df = extract_step_features(cell_df, time_col="Unix_time",
                                                step_col="Step_id_calc", phase_kw=phase_kw)
                step_df = enrich_steps(step_df, cell_config)
                step_df["Q_std_ref"] = step_df["step_id_calc"].map(q_steps["Q_std_ref"]).fillna(False)
                # E_std: same reference steps as Q_std, energy instead of capacity
                ref = step_df["Q_std_ref"].astype(bool)
                # delta_E = current E_end - previous step's E_end
                step_df["E_std"] = (step_df["delta_E_Tot_Dch_calc"].where(ref).ffill().bfill()
                                    if "delta_E_Tot_Dch_calc" in step_df else np.nan)
            except Exception as e:
                logger.warning(f"  !! Step feature extraction failed for {CELLID}: {e}")
                step_df = None

            # ── 6. Export ─────────────────────────────────────────────────────
            # debug columns are dropped only here: steps 4-5 still need them
            out_path.mkdir(parents=True, exist_ok=True)
            n_rows = len(cell_df)
            if not debug:
                cell_df.drop(columns=[c for c in EXPORT_DEBUG_ONLY if c in cell_df], inplace=True)

            logger.info(f"  >> exporting processed_data.parquet  ({round(n_rows / 1e6, 1)}M rows"
                        f"{', debug' if debug else ''})")
            write_parquet(cell_df, processed_parquet,
                          columns=[c for c in cell_df.columns if c not in exclude_export_columns])

            n_steps = None
            if step_df is not None:
                step_df.to_csv(step_features_csv, index=False)
                n_steps = len(step_df)
                logger.info(f"  >> step features saved  ({n_steps} steps → {step_features_name})")

            # ── 7. Overview plot ──────────────────────────────────────────────
            source_segments = source_file_segments(cell_df, source_names)
            dyn_cell_df = dynamic_resampling(
                cell_df,
                time_col="Unix_time",
                change_thresholds={
                    "Voltage_V":    {"threshold": plot_voltage_threshold_v, "include_previous": False},
                    "Current_A":    {"threshold": plot_current_threshold_a, "include_previous": False},
                    "Step_id_calc": {"threshold": 1,                        "include_previous": True},
                },
                min_interval_seconds=plot_min_interval_s,
                keep_every_n=plot_every_n,
                keep_flag_cols=[c for c, _, _ in DEBUG_EVENTS] + ["SOC_PV_anchor"],
            )

            logger.info(f"  >> overview plot: {n_rows} → {len(dyn_cell_df)} rows  "
                        f"(compression {round(n_rows / max(len(dyn_cell_df), 1))}x)")

            fig = plot_cell_data(dyn_cell_df, skip_points=1, title=f"Test Overview : {CELLID}",
                                 source_segments=source_segments, cols=plot_cols)
            with open(overview_html, "w", encoding="utf-8") as f:
                f.write(fig.to_html(full_html=False, config={"scrollZoom": False, "displaylogo": False},
                                    include_mathjax="cdn", include_plotlyjs="cdn"))

            if debug:
                fig_dbg = plot_capacity_correction(dyn_cell_df, title=f"Capacity correction : {CELLID}")
                with open(debug_html, "w", encoding="utf-8") as f:
                    f.write(fig_dbg.to_html(full_html=False,
                                            config={"scrollZoom": False, "displaylogo": False},
                                            include_plotlyjs="cdn"))
                logger.info(f"  >> debug plot saved  → {debug_html.name}")

            # ── 8. Meta ───────────────────────────────────────────────────────
            write_meta(
                out_path=out_path,
                cell_id=CELLID,
                harm_cell_path=harmonized_path / CELLID,
                params=params,
                stats={
                    "n_input_rows":     n_rows,
                    "n_steps":          n_steps,
                    "n_resampled_rows": len(dyn_cell_df),
                    "n_q_std_refs":     int(len(q_refs)),
                },
                time_gaps=gaps_info,
                output_files=[processed_parquet.name, step_features_name, overview_html.name]
                             + ([debug_html.name] if debug else []),
            )

            logger.info(f"  OK    {CELLID}  [{time.perf_counter() - t0:.1f}s]")
            counts["processed"] += 1

        except Exception as exc:
            logger.error(f"  FAIL  {CELLID}  —  {exc}")
            counts["failed"] += 1

    logger.info(
        f"\n[Done]  processed={counts['processed']}  skipped={counts['skipped']}  "
        f"failed={counts['failed']}  total={counts['total']}\n"
    )
    logging.shutdown()
    return counts


def _setup_logging(log_path):
    handlers = [logging.StreamHandler()]
    if log_path is not None:
        log_path = Path(log_path)
        log_path.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_path / f"evaluate_debug_{socket.gethostname()}.log", encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        handlers.append(fh)
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s  %(levelname)-8s  %(message)s",
                        handlers=handlers)