import pandas as pd
from pathlib import Path
import os
import numpy as np
import re
from typing import List, Tuple, Dict, Optional, Union
import sys
from pathlib import Path
import logging

file_dir = Path(__file__).resolve().parent

if str(file_dir) not in sys.path:
    sys.path.append(str(file_dir))
from columns import standardize_columns


NUMERIC_COLS = ['Unix_time', 'Voltage_V', 'Current_A', 'Power_W', 'T_Cell_degC', 'T_Anode_degC', 'T_Cathode_degC',
                'T_Chamber_degC', 'T_cold_degC']

def _coerce_numeric(df, cell_id=""):
    """Convert numeric columns; unparseable entries (e.g. '24.0.9') → NaN, logged."""
    for col in NUMERIC_COLS:
        if col not in df or pd.api.types.is_numeric_dtype(df[col]):
            continue
        num = pd.to_numeric(df[col], errors="coerce")
        bad = num.isna() & df[col].notna()
        if bad.any():
            examples = df.loc[bad, col].astype(str).unique()[:5].tolist()
            logging.warning(f"!! {cell_id}: {bad.sum()} non-numeric value(s) in {col} → NaN, e.g. {examples}")
        df[col] = num
    return df


def read_harm_cell_data(harm_path, cellid, suffixes=None, tol_s=0, min_gap_fill_s=1800,
                        column_map=None):
    '''
    1. file with high duration takes high priority - retained, while others are delta additions
    2. Other files can ONLY contribute data where:
         a. Gap in priority file > min_gap_fill_s → fill it
         b. Data extends BEYOND priority file → append it
    3. Small gaps (< min_gap_fill_s) → only priority file is retained, gap is not filled
    4. file_idx based on alphabetical order of input files to track origin of data
    '''

    cell_path = Path(harm_path) / cellid
    cell_df = pd.DataFrame()
    cell_files_paths = []

    if not cell_path.exists():
        print("Cell does not exist")
        return cell_df

    if suffixes:
        for suffix in suffixes:
            temp = list(cell_path.rglob(fr"*{cellid}*{suffix}*.csv"))
            cell_files_paths.extend(temp)
    else:
        cell_files_paths = list(cell_path.rglob(fr"*.csv"))

    if not cell_files_paths:
        return cell_df

    # Sort alphabetically → defines file index
    cell_files_paths = sorted(cell_files_paths)

    # Read all files
    dfs = []
    for idx, file in enumerate(cell_files_paths):
        temp = pd.read_csv(file)
        temp = standardize_columns(temp, column_map, source=file.name)
        temp = temp.dropna(subset=['Unix_time', 'Current_A', 'Voltage_V'],axis=0)
        temp['file_idx'] = idx
        dfs.append(temp)

    # Sort by duration (widest first = highest priority)
    dfs = sorted(
        dfs,
        key=lambda df: df['Unix_time'].iloc[-1] - df['Unix_time'].iloc[0],
        reverse=True
    )

    # Greedy merge: widest first, others fill gaps
    accepted = [dfs[0]]
    for i in range(1, len(dfs)):
        curr_df = remove_covered_rows(dfs[i], accepted, tol_s=tol_s, min_gap_fill_s=min_gap_fill_s)
        if len(curr_df) > 0:
            accepted.append(curr_df)

    # Combine
    cell_df = pd.concat(accepted, axis=0, ignore_index=True)
    cell_df = cell_df.reset_index(drop=True)
    cell_df['_merge_order'] = range(len(cell_df))
    cell_df = cell_df.sort_values(by=['Unix_time', '_merge_order'])
    cell_df = cell_df.drop(columns='_merge_order')

    cell_df['Unix_datetime'] = pd.to_datetime(cell_df['Unix_time'], unit='s')
    cell_df['Unix_total_time'] = (
        cell_df['Unix_datetime'] - cell_df['Unix_datetime'].min()
    ).dt.total_seconds()
    cell_df = cell_df.drop_duplicates(
        subset=['Unix_time', 'Current_A', 'Voltage_V'], keep='last', ignore_index=True
    )
    cell_df = cell_df.reset_index(drop=True)

    cell_df.attrs["source_files"] = [p.name for p in cell_files_paths]
    cell_df = _coerce_numeric(cell_df, cellid)
    return cell_df


def remove_covered_rows(curr_df, accepted_dfs, time_col='Unix_time',
                        tol_s=0, min_gap_fill_s=1800):
    covered_times = np.sort(
        np.concatenate([df[time_col].values for df in accepted_dfs])
    )

    if len(covered_times) == 0:
        return curr_df.copy()

    # Find gaps in covered timeline
    gaps = find_gaps(covered_times, min_gap_s=min_gap_fill_s)

    # Keep only rows that fall inside a qualifying gap
    curr_times = curr_df[time_col].values
    mask = np.zeros(len(curr_times), dtype=bool)

    for gap_start, gap_end in gaps:
        mask |= (curr_times > gap_start + tol_s) & (curr_times < gap_end - tol_s)

    # Also keep rows that extend beyond all covered data
    mask |= curr_times < (covered_times[0] - tol_s)
    mask |= curr_times > (covered_times[-1] + tol_s)

    return curr_df[mask].copy()


def find_gaps(covered_times, min_gap_s):
    if len(covered_times) < 2:
        return []

    deltas = np.diff(covered_times)
    gap_indices = np.where(deltas > min_gap_s)[0]

    gaps = []
    for idx in gap_indices:
        gap_start = covered_times[idx]
        gap_end = covered_times[idx + 1]
        gaps.append((gap_start, gap_end))

    return gaps

def export_to_excel(data_dict, output_path):
    """Export dictionary of DataFrames to multi-sheet Excel file.

    Parameters:
    - data_dict: dict of {sheet_name: DataFrame}
    - output_path: Path or str to output .xlsx file
    """
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        for sheet_name, df in data_dict.items():
            df.to_excel(writer, sheet_name=sheet_name, index=True)


def extract_2D_table_from_excel(
    excel_path: str,
    sheet_name: Union[str, int],
    heading_substrings: List[str],
    match_mode: str = "any",
    case_insensitive: bool = True,
    value_map: Optional[Dict[str, float]] = None,
    clean_headers_and_index: bool = False,
    skip_rows: Optional[List[int]] = None,
) -> Optional[pd.DataFrame]:

    # ---------- Helpers ----------
    def _norm(s):
        if pd.isna(s): return ""
        s = str(s).strip()
        return s.lower() if case_insensitive else s

    def _matches(cell):
        cv = _norm(cell)
        subs = [_norm(s) for s in heading_substrings]
        return all(ss in cv for ss in subs) if match_mode == "all" else any(ss in cv for ss in subs)

    def _strip_units(x):
        if pd.isna(x): return x
        s = str(x).strip().replace("−", "-")
        s = re.sub(r'(?<=\d),(?=\d{3}(\D|$))', "", s)
        cleaned = re.sub(r"[^0-9.\-]+", "", s)
        return np.nan if cleaned in {"", "-", ".", "-.", ".-"} else cleaned

    def _preclean(dfblock):
        if value_map:
            vm = {str(k).strip(): v for k, v in value_map.items()}
            dfblock = dfblock.map(lambda x: vm.get(str(x).strip(), x) if not pd.isna(x) else x)
        return dfblock.map(_strip_units)

    # ---------- Load sheet ----------
    df = pd.read_excel(excel_path, sheet_name=sheet_name, header=None, engine="openpyxl")

    # ---------- Remove skipped rows ----------
    if skip_rows:
        df = df.drop(index=skip_rows).reset_index(drop=True)

    # ---------- Find heading ----------
    hits = [
        (r, c)
        for r in range(df.shape[0])
        for c in range(df.shape[1])
        if _matches(df.iat[r, c])
    ]
    if not hits:
        print("No heading found that matches the given substrings.")
        return None

    start_row, start_col = hits[0]
    header_row_index = start_row + 1

    # ---------- Detect table vertical bounds ----------
    end_row = header_row_index
    while end_row < df.shape[0] and not df.iloc[end_row].isna().all():
        end_row += 1

    # ---------- Detect horizontal bounds ----------
    end_col = start_col + 1
    while end_col < df.shape[1] and not pd.isna(df.iat[header_row_index, end_col]):
        end_col += 1

    # Extract block
    raw = df.iloc[header_row_index:end_row, start_col:end_col].copy()
    if raw.shape[0] < 1 or raw.shape[1] < 2:
        print("Detected table is too small or malformed.")
        return None

    # ---------- Pre-clean (mapping + strip units) ----------
    pre = _preclean(raw)

    # ---------- Create header ----------
    header_clean = pre.iloc[0]
    header_orig = raw.iloc[0]

    header = (
        [("" if pd.isna(x) else str(x).strip()) for x in header_clean]
        if clean_headers_and_index
        else [("" if pd.isna(x) else str(x).strip()) for x in header_orig]
    )

    # ---------- Build body ----------
    table = pre.iloc[1:].copy()
    table.columns = header

    # ---------- Index ----------
    idx_col = table.columns[0]

    if clean_headers_and_index:
        table[idx_col] = table[idx_col].map(lambda x: "" if pd.isna(x) else str(x).strip())
    else:
        table[idx_col] = raw.iloc[1:, 0].map(lambda x: "" if pd.isna(x) else str(x).strip())

    table = table.set_index(idx_col)

    # ---------- Convert data to float ----------
    table = table.apply(lambda col: pd.to_numeric(col, errors="coerce"))

    # Try numeric index
    try:
        table.index = pd.to_numeric(table.index, errors="coerce")
    except:
        pass

    return table


def write_parquet(df: pd.DataFrame, path: Path, columns: list | None = None) -> None:
    """Write df to parquet atomically (tmp file + rename), so a crash never leaves a half-written file."""
    path = Path(path)
    out = df if columns is None else df[columns]
    tmp = path.with_name(path.name + ".tmp")
    try:
        try:
            out.to_parquet(tmp, index=False, engine="pyarrow", compression="snappy")
        except (TypeError, ValueError):
            # pyarrow rejects object columns with mixed types (e.g. str + float) -> store those as text
            out = out.copy()
            for col in out.select_dtypes(include="object").columns:
                out[col] = out[col].map(lambda v: v if pd.isna(v) else str(v))
            out.to_parquet(tmp, index=False, engine="pyarrow", compression="snappy")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()

def source_file_segments(df: pd.DataFrame, source_names: list, idx_col: str = "file_idx",
                         time_col: str = "Unix_datetime") -> pd.DataFrame:
    """One row per source file: first and last timestamp of the rows with that file_idx."""
    seg = (df.dropna(subset=[time_col, idx_col])
             .groupby(idx_col)[time_col]
             .agg(start="min", end="max")
             .reset_index())
    seg["source_file"] = [source_names[int(i)] for i in seg[idx_col]]
    return seg[["source_file", "start", "end"]]