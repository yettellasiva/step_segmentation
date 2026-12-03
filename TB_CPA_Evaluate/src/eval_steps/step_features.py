"""
step_features.py  —  TB_CPA_Evaluate / src/eval_steps
=======================================================
Per-step summary feature extraction from a processed cell DataFrame.
Each row in the output represents one Step_id_calc.

Call extract_step_features() after Step_id_calc / Mode_calc, corrected
capacity (Capacity_Ah), Q_std / SOC_dch_reset and SOC_PV are assigned.
Then run step_enrich.enrich_steps() for the standard post-processing.

row_start / row_end : positional row range of the step in cell_df, [start, end)
                      → raw rows of a step = cell_df.iloc[row_start:row_end]
cycler_stepid_*     : first / last test-institute Step_id inside the step
                      (one Step_id_calc can span several institute steps, e.g. CC + CV)
t_{xx}_SOC          : Unix time at which SOC_PV first reaches xx % within the step
                      (crossing from either side, linearly interpolated; see _time_at_soc)
"""
import numpy as np
import pandas as pd
import logging
from scipy.interpolate import interp1d
from .step_phases import phase_features

logger = logging.getLogger(__name__)

_ELAPSED_MAIN = [0.01, 0.1, 1, 2, 10, 18, 30, 60, 180]
_ELAPSED_VOLTAGE_EXTRA = [900, 1800, 3600]
# end-of-step tolerance (s): a step ending at most this much before the target
# (e.g. 17.9 s for 18 s) returns its last value instead of NaN
_ELAPSED_TOL = {10: 0.1, 18: 0.1, 180: 1.0}
_MAIN_SIGNAL_COLS = ['Voltage_V', 'Current_A', 'Capacity_step_Ah', 'Energy_step_Wh']
_CALC_SIGNAL_COLS = ['Q_Tot_Cha_calc', 'Q_Tot_Dch_calc', 'E_Tot_Cha_calc', 'E_Tot_Dch_calc',
                     'FCE_calc', 'Capacity_Ah', 'SOC_dch_reset', 'SOC_PV']
_CELL_TEMP_COLS = ['T_Cell_degC', 'T_Anode_degC', 'T_Cathode_degC', 'T_cold_degC']
_CHAMBER_TEMP_COL = 'T_Chamber_degC'

# SOC_PV levels (%) for the t_{xx}_SOC columns; NaN if the two samples around the
# crossing are more than _SOC_MAX_GAP_S apart
_SOC_TIME_COL   = 'SOC_PV'
_SOC_LEVELS     = [8, 10, 20, 80, 100]
_SOC_MAX_GAP_S  = 120.0

_INST_STEP_COL = 'Step_id'
_MODE_COL      = 'Mode_calc'
_CAP_JUMP_COL  = 'Cap_jump_unexplained'
_QSTD_COL      = 'Q_std'


def extract_step_features(
    cell_df: pd.DataFrame,
    time_col: str = "Unix_time",
    step_col: str = "Step_id_calc",
    phase_kw: dict | None = None,
) -> pd.DataFrame:
    """
    Extract a per-step summary table from a processed cell DataFrame.

    Parameters
    ----------
    cell_df  : DataFrame with step_col assigned. All other columns are
               optional — missing ones produce NaN.
    time_col : Column name holding Unix epoch time in seconds.
    step_col : Step key; output column 'step_id_calc' holds its values.

    Returns
    -------
    pd.DataFrame — one row per step.
    """
    if step_col not in cell_df.columns:
        raise ValueError(f"'{step_col}' column not found.")
    if time_col not in cell_df.columns:
        raise ValueError(f"Time column '{time_col}' not found in DataFrame.")

    available_cols = set(cell_df.columns)
    pos = pd.Series(np.arange(len(cell_df)), index=cell_df.index)
    rows = []

    for step_id, grp in cell_df.groupby(step_col, sort=True):
        try:
            row = _extract_step_row(grp, step_id, time_col, available_cols, phase_kw)
        except Exception as e:
            logger.warning(f"Step {step_id}: feature extraction failed — {e}")
            row = {'step_id_calc': step_id}
        p = pos.loc[grp.index]
        row['row_start'], row['row_end'] = int(p.min()), int(p.max()) + 1
        rows.append(row)

    return pd.DataFrame(rows)


def _extract_step_row(grp: pd.DataFrame, step_id, time_col: str, cols: set,
                      phase_kw: dict | None = None) -> dict:
    row = {}

    row['step_id_calc'] = step_id
    row['mode']         = _safe_first(grp, _MODE_COL)
    row['cycle_number'] = _safe_first(grp, 'Cycle')
    row['n_rows']       = len(grp)
    row['step_name']    = _safe_first(grp, 'Step_name')

    if _INST_STEP_COL in cols:
        s = grp[_INST_STEP_COL]
        row['cycler_stepid_start'] = s.iloc[0]
        row['cycler_stepid_end']   = s.iloc[-1]
        row['n_cycler_steps']       = s.nunique()
    else:
        row['cycler_stepid_start'] = row['cycler_stepid_end'] = row['n_cycler_steps'] = np.nan

    t = grp[time_col]
    t_valid = t.dropna()
    if not t_valid.empty:
        row['time_start_s']           = t_valid.iloc[0]
        row['time_end_s']             = t_valid.iloc[-1]
        row['time_duration_s']        = t_valid.iloc[-1] - t_valid.iloc[0]
        row['time_median_interval_s'] = t_valid.diff().dropna().median() if len(t_valid) > 1 else np.nan
    else:
        row['time_start_s']           = np.nan
        row['time_end_s']             = np.nan
        row['time_duration_s']        = np.nan
        row['time_median_interval_s'] = np.nan

    for col in _MAIN_SIGNAL_COLS:
        elapsed = _ELAPSED_MAIN + (_ELAPSED_VOLTAGE_EXTRA if col == 'Voltage_V' else [])
        if col not in cols:
            row[f'{col}_start'] = np.nan
            row[f'{col}_end']   = np.nan
            row[f'{col}_mean'] = np.nan
            for e in elapsed:
                row[f'{col}_at_{e}s'] = np.nan
            continue
        sig = grp[col]
        sig_valid = sig.dropna()
        row[f'{col}_mean'] = sig_valid.mean() if not sig_valid.empty else np.nan
        row[f'{col}_start'] = sig.iloc[0]  if not sig.empty else np.nan
        row[f'{col}_end']   = sig.iloc[-1] if not sig.empty else np.nan
        for e in elapsed:
            row[f'{col}_at_{e}s'] = _val_at_elapsed(t, sig, e)

    for col in _CALC_SIGNAL_COLS:
        if col not in cols:
            row[f'{col}_start'] = row[f'{col}_end'] = np.nan
            continue
        sig = grp[col]
        row[f'{col}_start'] = sig.iloc[0]  if not sig.empty else np.nan
        row[f'{col}_end']   = sig.iloc[-1] if not sig.empty else np.nan

    for lvl in _SOC_LEVELS:
        row[f't_{lvl:02d}_SOC'] = (_time_at_soc(t, grp[_SOC_TIME_COL], lvl)
                                   if _SOC_TIME_COL in cols else np.nan)

    row['Cap_jump_in_step'] = bool(grp[_CAP_JUMP_COL].any()) if _CAP_JUMP_COL in cols else False
    row[_QSTD_COL]          = _safe_first(grp, _QSTD_COL)

    if 'Current_A' in cols:
        i = grp['Current_A'].dropna()
        row['Current_A_median'] = i.median() if not i.empty else np.nan
        row['Current_A_std']    = i.std()    if len(i) > 1 else np.nan
    else:
        row['Current_A_median'] = np.nan
        row['Current_A_std']    = np.nan

    for col in _CELL_TEMP_COLS:
        if col not in cols:
            row[f'{col}_mean']  = np.nan
            row[f'{col}_start'] = np.nan
            row[f'{col}_end']   = np.nan
            continue
        s = grp[col]
        s_valid = s.dropna()
        row[f'{col}_mean']  = s_valid.mean() if not s_valid.empty else np.nan
        row[f'{col}_start'] = s.iloc[0]  if not s.empty else np.nan
        row[f'{col}_end']   = s.iloc[-1] if not s.empty else np.nan

    if _CHAMBER_TEMP_COL not in cols:
        row[f'{_CHAMBER_TEMP_COL}_start']  = np.nan
        row[f'{_CHAMBER_TEMP_COL}_end']    = np.nan
        row[f'{_CHAMBER_TEMP_COL}_mean']   = np.nan
        row[f'{_CHAMBER_TEMP_COL}_unique'] = '[]'
    else:
        ch = grp[_CHAMBER_TEMP_COL]
        ch_valid = ch.dropna()
        row[f'{_CHAMBER_TEMP_COL}_start']  = ch.iloc[0]  if not ch.empty else np.nan
        row[f'{_CHAMBER_TEMP_COL}_end']    = ch.iloc[-1] if not ch.empty else np.nan
        row[f'{_CHAMBER_TEMP_COL}_mean']   = ch_valid.mean() if not ch_valid.empty else np.nan
        row[f'{_CHAMBER_TEMP_COL}_unique'] = str(_unique_chamber_temps(ch_valid))

    row.update(phase_features(grp, time_col, **(phase_kw or {})))

    return row


def _val_at_elapsed(
    grp_time: pd.Series,
    grp_val: pd.Series,
    elapsed_s: float,
    rel_gap_factor: float = 2.0,
    max_gap_s: float = 60.0,
):
    """
    Value elapsed_s after the step start, linearly interpolated.

    NaN if:
      - no valid samples
      - step ends before the target (beyond _ELAPSED_TOL)
      - the bracketing sample interval is too large
        (> min(rel_gap_factor * elapsed_s, max_gap_s))

    If the step ends within _ELAPSED_TOL[elapsed_s] before the target
    (e.g. 17.9 s step, 18 s target), the last valid value is returned.
    """
    valid_mask = (~grp_time.isna()) & (~grp_val.isna())
    t_valid = grp_time[valid_mask].values
    val_valid = grp_val[valid_mask].values
    if t_valid.size == 0:
        return np.nan

    t_target = t_valid[0] + elapsed_s

    # step ends before target: accept last value if within tolerance
    if t_valid[-1] < t_target:
        tol = _ELAPSED_TOL.get(elapsed_s, 0.0)
        return float(val_valid[-1]) if t_target - t_valid[-1] <= tol else np.nan

    # reject interpolation across large sample gaps
    idx = np.searchsorted(t_valid, t_target)
    if 0 < idx < len(t_valid):
        interp_gap = t_valid[idx] - t_valid[idx - 1]
        if interp_gap > min(rel_gap_factor * elapsed_s, max_gap_s):
            return np.nan

    f_at_elap = interp1d(t_valid, val_valid, bounds_error=False, fill_value=np.nan)
    return float(f_at_elap(t_target))


def _time_at_soc(grp_time: pd.Series, grp_soc: pd.Series, level: float,
                 max_gap_s: float = _SOC_MAX_GAP_S) -> float:
    """
    Time at which SOC first reaches `level` within the step, linearly interpolated.

    A crossing is a sample pair (k, k+1) with soc[k] < level <= soc[k+1] (rising)
    or soc[k] > level >= soc[k+1] (falling). A step that only sits at the level
    (e.g. a rest at exactly 100 % after the full-charge anchor) has no crossing.
    NaN if there is no crossing, or the pair is more than max_gap_s apart.
    """
    m = grp_time.notna() & grp_soc.notna()
    t = grp_time[m].to_numpy(float)
    s = grp_soc[m].to_numpy(float)
    if t.size < 2:
        return np.nan
    a, b = s[:-1], s[1:]
    hit = np.flatnonzero(((a < level) & (b >= level)) | ((a > level) & (b <= level)))
    if hit.size == 0:
        return np.nan
    k = hit[0]
    if t[k + 1] - t[k] > max_gap_s:
        return np.nan
    return float(t[k] + (level - a[k]) / (b[k] - a[k]) * (t[k + 1] - t[k]))


def _safe_first(grp: pd.DataFrame, col: str):
    """Return first value of col if the column exists, else NaN."""
    if col in grp.columns and not grp[col].empty:
        return grp[col].iloc[0]
    return np.nan


def _unique_chamber_temps(series: pd.Series, round_to: int = 5, min_freq: float = 0.05) -> list:
    """
    Return a sorted list of representative chamber temperatures.
    Rounds each value to the nearest multiple of round_to, then keeps only
    those rounded values whose relative frequency is >= min_freq.
    """
    if series.empty:
        return []
    rounded = (series / round_to).round() * round_to
    freq = rounded.value_counts(normalize=True)
    return sorted(freq[freq >= min_freq].index.tolist())