"""
run.py
------
Run base labels → merge → base labels → standard labels → patterns → segments → chains
for one cell or a whole sample.
    labeled_steps, detections = segment_cell(steps, definition, cell_id)   # one cell, in memory
    summary = process_sample(sample_name, sample_config)                   # all cells → files
Files per cell, next to the step features (<base_path>/04_Evaluated_Data/<cell_id>/):
    <cell_id>_segments.parquet    one row per ORIGINAL step (same rows as the step-features file):
                                  all step features + base_label, standard_label, merge_group, bridged,
                                  pattern, segment, chain ('|'-joined detection tags, see steps_with_labels);
                                  schema metadata 'seg_meta' = fingerprint for skip/rerun
    <cell_id>_segments_plot.html  optional: current coloured by label + detections (seg/plot.py)
Read back with read_segments(path); detection_ranges(df) gives one row per detection with its row range.
Log per sample (like TB_CPA_Evaluate): <base_path>/06_Logs/debug_logs/segmentation_debug_<host>.log
"""
from __future__ import annotations
import hashlib
import json
import logging
import socket
import os
import time
from datetime import datetime
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from .chains import find_chains
from .definitions import load_definition
from .labeling import item_condition_masks, label_steps
from .patterns import find_patterns
from .segments import find_segments
from .merge import merge_steps
logger = logging.getLogger(__name__)
PACKAGE_LOGGER = logging.getLogger("seg")
LOG_FORMAT = "%(asctime)s  %(levelname)-8s  %(message)s"
SEG_V2_VERSION = "3.0"
SAMPLES_FILE = Path(__file__).resolve().parents[1] / "samples.yaml"
STEP_FILE_GLOB = "*step*feature*.csv"
REQUIRED_STEP_COLUMNS = ["step_id_calc", "row_start", "row_end", "eval_version"]
MIN_EVAL_VERSION = 4          # TB_CPA_Evaluate eval_steps 4.0: step_id → step_id_calc, t_xx_SOC
DETECTION_COLUMNS = ["cell_id", "level", "name", "variant", "instance", "part", "part_index", "part_kind",
                     "part_variant", "part_instance", "step_id_start", "step_id_end",
                     "row_start", "row_end", "n_steps", "step_pos_start", "step_pos_end"]
SEGMENTS_SUFFIX = "_segments.parquet"
SEG_META_KEY = b"seg_meta"
TAG_LEVELS = ("pattern", "segment", "chain")      # one tag column per detection level
LEGACY_SUFFIXES = ("_segments.csv", "_steps_labeled.csv", "_segments_meta.json")   # removed after a run
def setup_logging(console_level: int = logging.INFO) -> None:
    """Log the 'seg' package to the console (call once, e.g. in run_segmentation.py).
    Parameters
    ----------
    console_level : logging.INFO (default) or logging.DEBUG for per-pattern details
    The per-sample log file is added by process_sample (always at DEBUG level).
    """
    PACKAGE_LOGGER.setLevel(logging.DEBUG)
    PACKAGE_LOGGER.propagate = False
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
               for h in PACKAGE_LOGGER.handlers):
        console = logging.StreamHandler()
        console.setLevel(console_level)
        console.setFormatter(logging.Formatter(LOG_FORMAT))
        PACKAGE_LOGGER.addHandler(console)
def _open_log_file(log_folder: Path) -> logging.FileHandler | None:
    """Add a DEBUG file handler to the 'seg' logger; None (with a warning) if the folder is not writable."""
    try:
        log_folder.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_folder / f"segmentation_debug_{socket.gethostname()}.log", encoding="utf-8")
    except OSError as exc:
        logger.warning(f"cannot write log file in {log_folder}: {exc}")
        return None
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    PACKAGE_LOGGER.addHandler(handler)
    if PACKAGE_LOGGER.level == logging.NOTSET or PACKAGE_LOGGER.level > logging.DEBUG:
        PACKAGE_LOGGER.setLevel(logging.DEBUG)
    return handler
def read_samples(samples_file: Path | str = SAMPLES_FILE) -> dict:
    """Read samples.yaml.
    Returns
    -------
    {sample_name: {base_path, nominal_capacity, nominal_energy, max_volt, min_volt, vbc_volt, definition, ...}}
    """
    with open(samples_file, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}
def check_step_table(steps: pd.DataFrame) -> str:
    """Check that the step table comes from TB_CPA_Evaluate eval_steps >= MIN_EVAL_VERSION.
    Returns
    -------
    eval_version of the file (e.g. "4.0")
    Raises
    ------
    ValueError if required columns are missing or eval_version < MIN_EVAL_VERSION
    """
    if missing := [c for c in REQUIRED_STEP_COLUMNS if c not in steps.columns]:
        raise ValueError(f"step table misses {missing}; rerun TB_CPA_Evaluate (eval_steps >= {MIN_EVAL_VERSION}.0)")
    versions = steps["eval_version"].dropna()
    eval_version = str(versions.iloc[0]) if len(versions) else ""
    try:
        major = float(eval_version.split(".")[0])
    except ValueError:
        major = 0
    if major < MIN_EVAL_VERSION:
        raise ValueError(f"step file has eval_version '{eval_version}', needs >= {MIN_EVAL_VERSION}.0; "
                         f"rerun TB_CPA_Evaluate")
    return eval_version
def segment_cell(steps: pd.DataFrame, definition: dict, cell_id: str = "") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Base labels (pass 1) → merge → base labels (pass 2) → standard labels → patterns → segments
    → chains for one cell.
    Parameters
    ----------
    steps      : step-features table of one cell (TB_CPA_Evaluate, eval_steps >= MIN_EVAL_VERSION)
    definition : result of load_definition
    cell_id    : written into the 'cell_id' column
    Returns
    -------
    (labeled_steps, detections)
      labeled_steps : the MERGED step table (index 0..m-1) with 'base_label' (pass 2), 'standard_label'
                      and the merge columns
                      (orig_pos_start, orig_pos_end, n_merged, n_bridged, bridged_s, merged_step_ids)
      detections    : DataFrame with DETECTION_COLUMNS, one row per detection ('(whole)') and per part.
                      Positions refer to the ORIGINAL step file:
                      Steps of a row:    steps.reset_index(drop=True).iloc[step_pos_start : step_pos_end + 1]
                      Raw data of a row: processed_data parquet .iloc[row_start : row_end]
    Raises
    ------
    ValueError from check_step_table if the step table is too old or misses columns
    Example
    -------
        definition = load_definition("custom/c48t1_definitions", read_samples()["C48T1_B3"])
        labeled_steps, detections = segment_cell(pd.read_csv(step_file), definition, "FCA08J0011")
        detections[detections.part == "(whole)"]
    """
    check_step_table(steps)
    original = steps.reset_index(drop=True)
    first_pass = label_steps(original, definition, "base")
    merged = merge_steps(first_pass, definition["settings"]["merge"])
    is_bridge = merged.attrs.get("is_bridge", np.zeros(len(original), bool))
    labeled_steps = label_steps(label_steps(merged, definition, "base"), definition, "standard")
    missing_columns = set(labeled_steps.attrs.get("missing_columns") or [])
    item_masks = item_condition_masks(labeled_steps, definition, missing_columns)
    labeled_steps.attrs["missing_columns"] = sorted(missing_columns)
    rows = find_patterns(labeled_steps, definition, item_masks)
    segment_rows = find_segments(labeled_steps, definition, item_masks)
    rows += segment_rows + find_chains(labeled_steps, segment_rows, definition)
    step_ids = original["step_id_calc"].to_numpy(float)
    row_starts, row_ends = original["row_start"].to_numpy(), original["row_end"].to_numpy()
    orig_start, orig_end = labeled_steps["orig_pos_start"].to_numpy(), labeled_steps["orig_pos_end"].to_numpy()
    for row in rows:
        first, last = int(orig_start[row["step_pos_start"]]), int(orig_end[row["step_pos_end"]])
        row.update(cell_id=cell_id, step_id_start=step_ids[first], step_id_end=step_ids[last],
                   row_start=int(row_starts[first]), row_end=int(row_ends[last]), n_steps=last - first + 1,
                   step_pos_start=first, step_pos_end=last)
    detections = pd.DataFrame(rows, columns=DETECTION_COLUMNS)
    detections["part_instance"] = detections["part_instance"].astype("Int64")
    detections["part_variant"] = detections["part_variant"].fillna("")
    labeled_steps.attrs["pass1_base_label"] = first_pass["base_label"].to_numpy(object)
    labeled_steps.attrs["is_bridge"] = np.asarray(is_bridge, bool)
    return labeled_steps, detections
def _tag(level: str, name: str, variant, instance) -> str:
    """Detection tag: pattern NAME#i, segment / chain NAME.VARIANT#i (NAME#i if the variant is named
    like the segment / chain, i.e. its short form)."""
    variant = "" if pd.isna(variant) else str(variant)
    if level == "pattern" or variant in ("", name):
        return f"{name}#{int(instance)}"
    return f"{name}.{variant}#{int(instance)}"
def steps_with_labels(steps: pd.DataFrame, labeled_steps: pd.DataFrame, detections: pd.DataFrame) -> pd.DataFrame:
    """Original step table + labels and detection tags (the content of <cell_id>_segments.parquet).
    Parameters
    ----------
    steps, labeled_steps, detections : input and both results of segment_cell
    Returns
    -------
    steps (index 0..n-1, same rows and order) plus
      base_label, standard_label : of the merged row the step belongs to (pass 2); a dropped bridge keeps its
                                   own pass-1 base label and an empty standard label
      merge_group                : index of the merged row (equal values = merged into one row)
      bridged                    : True for a step dropped as a bridge
      pattern, segment, chain    : '|'-joined tags of every detection covering the step, '' if none:
                                   pattern NAME#instance, segment / chain NAME.VARIANT#instance
                                   (NAME#instance when the variant is named like the segment / chain)
    """
    out = steps.reset_index(drop=True).copy()
    n = len(out)
    group = np.zeros(n, dtype=np.int64)
    for g, (a, b) in enumerate(zip(labeled_steps["orig_pos_start"], labeled_steps["orig_pos_end"])):
        group[int(a):int(b) + 1] = g
    bridged = np.asarray(labeled_steps.attrs.get("is_bridge", np.zeros(n, bool)), bool)
    pass1 = labeled_steps.attrs.get("pass1_base_label")
    base = labeled_steps["base_label"].to_numpy(object)[group]
    standard = labeled_steps["standard_label"].fillna("").to_numpy(object)[group]
    if pass1 is not None and bridged.any():
        base = np.where(bridged, pass1, base)
        standard = np.where(bridged, "", standard)
    out["base_label"], out["standard_label"] = base, standard
    out["merge_group"], out["bridged"] = group, bridged
    tags = {level: [[] for _ in range(n)] for level in TAG_LEVELS}
    whole = detections[detections["part"] == "(whole)"]
    for row in whole.itertuples(index=False):
        tag = _tag(row.level, row.name, row.variant, row.instance)
        for pos in range(int(row.step_pos_start), int(row.step_pos_end) + 1):
            tags[row.level][pos].append(tag)
    for level in TAG_LEVELS:
        out[level] = ["|".join(t) for t in tags[level]]
    return out
def detection_ranges(labeled: pd.DataFrame) -> pd.DataFrame:
    """One row per detection from the tag columns of <cell_id>_segments.parquet.
    Returns
    -------
    DataFrame: level, name, variant, instance, step_pos_start, step_pos_end (positions in the step table,
    end inclusive), step_id_start, step_id_end, row_start, row_end (raw data: processed parquet
    .iloc[row_start:row_end]), sorted by step_pos_start
    """
    columns = ["level", "name", "variant", "instance", "step_pos_start", "step_pos_end",
               "step_id_start", "step_id_end", "row_start", "row_end"]
    rows = []
    for level in TAG_LEVELS:
        if level not in labeled:
            continue
        tags = labeled[level].fillna("").astype(str).str.split("|").explode()
        tags = tags[tags != ""]
        for tag, positions in tags.groupby(tags).groups.items():
            positions = labeled.index.get_indexer(positions)
            first, last = int(positions.min()), int(positions.max())
            head, _, instance = tag.rpartition("#")
            name, _, variant = head.partition(".") if level != "pattern" else (head, "", "")
            if level != "pattern" and not variant:
                variant = name                                     # short form: variant named like it
            rows.append({"level": level, "name": name, "variant": variant, "instance": int(instance),
                         "step_pos_start": first, "step_pos_end": last,
                         "step_id_start": labeled["step_id_calc"].iloc[first],
                         "step_id_end": labeled["step_id_calc"].iloc[last],
                         "row_start": int(labeled["row_start"].iloc[first]),
                         "row_end": int(labeled["row_end"].iloc[last])})
    return pd.DataFrame(rows, columns=columns).sort_values(["step_pos_start", "level", "name"],
                                                           ignore_index=True)
def _arrow_table(df: pd.DataFrame) -> pa.Table:
    """pyarrow table; object columns with mixed types (numbers and text) are written as text."""
    df = df.copy()
    for column in df.columns[df.dtypes == object]:
        kind = pd.api.types.infer_dtype(df[column], skipna=True)
        if kind not in ("string", "empty", "boolean"):
            df[column] = df[column].where(df[column].isna(), df[column].astype(str))
    return pa.Table.from_pandas(df, preserve_index=False)
def write_segments(path: Path, labeled: pd.DataFrame, meta: dict) -> None:
    """Write <cell_id>_segments.parquet with meta as JSON in the schema metadata (key 'seg_meta').
    Written to a temporary file first, so a failed write never leaves a broken file."""
    table = _arrow_table(labeled)
    table = table.replace_schema_metadata({**(table.schema.metadata or {}),
                                           SEG_META_KEY: json.dumps(meta, default=str).encode()})
    tmp = path.with_name(path.name + ".tmp")
    pq.write_table(table, tmp)
    os.replace(tmp, path)
def read_segments_meta(path: Path) -> dict | None:
    """seg_meta of a segments parquet from its footer only (no data read); None if missing / unreadable."""
    try:
        raw = (pq.read_schema(path).metadata or {}).get(SEG_META_KEY)
        return json.loads(raw) if raw else None
    except Exception:
        return None
def read_segments(path: Path | str) -> tuple[pd.DataFrame, dict | None]:
    """Read <cell_id>_segments.parquet → (labeled step table, seg_meta)."""
    path = Path(path)
    return pd.read_parquet(path), read_segments_meta(path)
def _md5(obj) -> str:
    return hashlib.md5(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()
def cell_fingerprint(step_file: Path, definition: dict, sample_config: dict) -> dict:
    """Everything that decides a cell's result; a cell is skipped when this is unchanged.
    Returns
    -------
    {step_file, step_file_mtime, definition, definition_hash, sample_hash, seg_v2_version}
    """
    return {"step_file": step_file.name,
            "step_file_mtime": step_file.stat().st_mtime,
            "definition": definition["name"], "definition_hash": definition["hash"],
            "sample_hash": _md5({k: v for k, v in sample_config.items() if k != "base_path"}),
            "seg_v2_version": SEG_V2_VERSION}
def find_step_files(base_path: Path | str, cell_ids: list | None = None) -> dict:
    """Step-features files of a sample: {cell_id: path} from <base_path>/04_Evaluated_Data/<cell_id>/.
    Parameters
    ----------
    base_path : sample base path
    cell_ids  : None / [] = all cells, else only these (missing ones are logged)
    Returns
    -------
    {cell_id: Path}; with several matching files in one folder the last in alphabetical order wins (warning)
    """
    evaluated_folder = Path(base_path) / "04_Evaluated_Data"
    step_files = {}
    for path in sorted(evaluated_folder.glob(f"*/{STEP_FILE_GLOB}")):
        if path.parent.name in step_files:
            logger.warning(f"{path.parent.name}: several step-features files, using {path.name} "
                           f"(not {step_files[path.parent.name].name})")
        step_files[path.parent.name] = path
    if cell_ids:
        if missing := sorted(set(cell_ids) - set(step_files)):
            logger.warning(f"no step-features file for {missing} in {evaluated_folder}")
        step_files = {c: p for c, p in step_files.items() if c in cell_ids}
    if not step_files:
        logger.warning(f"no step-features files found under {evaluated_folder}")
    return step_files
def process_sample(sample_name: str, sample_config: dict, cell_ids: list | None = None,
                   skip_rerun: bool = True,
                   definition_name: str | None = None, log_folder: Path | str | None = None,
                   export_plot: bool = False) -> pd.DataFrame:
    """Run all cells of one sample (or only `cell_ids`) and write the files.
    Parameters
    ----------
    sample_name     : key in samples.yaml (only used for messages)
    sample_config   : the sample's entry in samples.yaml (base_path, nominal_capacity, …, definition)
    cell_ids        : None / [] = all cells
    skip_rerun      : skip cells whose fingerprint (cell_fingerprint) is unchanged
    definition_name : use this definition instead of sample_config['definition']
    log_folder      : log file folder; None = <base_path>/06_Logs/debug_logs
    export_plot     : also write <cell_id>_segments_plot.html (needs plotly)
    Returns
    -------
    Summary, one row per cell: sample, cell_id, status (done / skipped / failed),
    patterns, segments, chains (instance counts), seconds, message
    Raises
    ------
    DefinitionError if the definition has problems (before any cell is processed)
    ValueError if the sample has no 'definition' or no 'base_path'
    """
    definition_name = definition_name or sample_config.get("definition")
    if not definition_name:
        raise ValueError(f"sample '{sample_name}' has no 'definition:' in samples.yaml")
    if not sample_config.get("base_path"):
        raise ValueError(f"sample '{sample_name}' has no 'base_path:' in samples.yaml")
    log_file = _open_log_file(Path(log_folder) if log_folder else
                              Path(sample_config["base_path"]) / "06_Logs" / "debug_logs")
    try:
        logger.info(f">>>>>>>>>> segmentation v2  {sample_name}  (definition {definition_name}) "
                    f"started {datetime.now():%Y-%m-%d %H:%M:%S}")
        definition = load_definition(definition_name, sample_config)
        step_files = find_step_files(sample_config["base_path"], cell_ids)
        logger.info(f"{len(step_files)} cell(s) to consider")
        summary = [_process_cell(sample_name, cell_id, step_file, definition, sample_config,
                                 skip_rerun, export_plot)
                   for cell_id, step_file in step_files.items()]
        summary = pd.DataFrame(summary)
        if not summary.empty:
            logger.info(f"[Done] {sample_name}: {summary['status'].value_counts().to_dict()}")
        return summary
    finally:
        if log_file is not None:
            PACKAGE_LOGGER.removeHandler(log_file)
            log_file.close()
def _process_cell(sample_name, cell_id, step_file, definition, sample_config, skip_rerun,
                  export_plot=False) -> dict:
    """One cell of process_sample: skip check, segment_cell, write files. Never raises."""
    output_folder = step_file.parent
    segments_file = output_folder / f"{cell_id}{SEGMENTS_SUFFIX}"
    plot_html = output_folder / f"{cell_id}_segments_plot.html"
    result = {"sample": sample_name, "cell_id": cell_id, "status": "", "patterns": 0, "segments": 0,
              "chains": 0, "seconds": 0.0, "message": ""}
    started = time.perf_counter()
    try:
        fingerprint = cell_fingerprint(step_file, definition, sample_config)
        if skip_rerun and segments_file.exists() and (plot_html.exists() or not export_plot):
            stored = read_segments_meta(segments_file) or {}
            if all(stored.get(k) == v for k, v in fingerprint.items()):
                logger.info(f"  SKIP  {cell_id}  (step file, definition and sample config unchanged)")
                return {**result, "status": "skipped"}
        logger.info(f"  RUN   {cell_id}")
        steps = pd.read_csv(step_file, encoding="utf-8-sig", low_memory=False)
        labeled_steps, detections = segment_cell(steps, definition, cell_id)
        counts = detections.loc[detections["part"] == "(whole)", "level"].value_counts()
        counts = {level: int(counts.get(level, 0)) for level in TAG_LEVELS}
        write_segments(segments_file, steps_with_labels(steps, labeled_steps, detections),
                       {**fingerprint, "eval_version": check_step_table(steps),
                        "written_at": datetime.now().isoformat(timespec="seconds"),
                        "counts": counts})
        for suffix in LEGACY_SUFFIXES:
            (output_folder / f"{cell_id}{suffix}").unlink(missing_ok=True)
        plot_problem = ""
        if export_plot:
            try:
                from .plot import plot_cell
                plot_cell(steps, labeled_steps, detections, plot_html,
                          title=f"{cell_id} · {sample_name} · {definition['name']}")
            except Exception as exc:
                plot_problem = f"plot failed: {type(exc).__name__}: {exc}"
                logger.warning(f"  {cell_id}  {plot_problem}")
                plot_html.unlink(missing_ok=True)
        missing = labeled_steps.attrs.get("missing_columns") or []
        seconds = round(time.perf_counter() - started, 2)
        logger.info(f"  OK    {cell_id}  patterns={counts['pattern']}  segments={counts['segment']}  "
                    f"chains={counts['chain']}  [{seconds}s]")
        return {**result, "status": "done", "patterns": counts["pattern"], "segments": counts["segment"],
                "chains": counts["chain"], "seconds": seconds,
                "message": "; ".join(m for m in (f"missing columns: {missing}" if missing else "", plot_problem) if m)}
    except Exception as exc:
        logger.error(f"  FAIL  {cell_id}  {type(exc).__name__}: {exc}")
        logger.debug("traceback", exc_info=True)
        return {**result, "status": "failed", "seconds": round(time.perf_counter() - started, 2),
                "message": f"{type(exc).__name__}: {exc}"}
