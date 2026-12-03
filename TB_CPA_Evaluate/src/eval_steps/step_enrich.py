"""
step_enrich.py  —  TB_CPA_Evaluate / src/eval_steps
=====================================================
Standard post-processing of the per-step table (output of extract_step_features).
Run once per cell; the result is what gets written to *_step_features.csv.
    steps = extract_step_features(cell_df, phase_kw=phase_params(cap))
    steps = enrich_steps(steps)
Order (each step is also usable on its own):
  1. drop_artifact_steps   : remove 1-row / 0-s steps
  2. fill_elapsed_at_end   : *_at_{e}s NaN but step ended ~e s → take *_end
  3. add_step_change       : Capacity/Energy_step_*_change (counter-reset guess)
  4. add_delta_tot         : delta_{Q,E}_Tot_{Cha,Dch}_calc per step
  5. insert_gap_steps      : virtual 'Gap' rows for long pauses
"""
import numpy as np
import pandas as pd

from .step_features import _ELAPSED_MAIN, _MAIN_SIGNAL_COLS

EVAL_STEPS_VERSION = "4.1"          # bump on any logic/param change → triggers rerun downstream
_TOT_COLS = ("Q_Tot_Cha_calc", "Q_Tot_Dch_calc", "E_Tot_Cha_calc", "E_Tot_Dch_calc")

ENRICH_DEFAULTS = dict(
    gap_threshold_s = 900,         # insert_gap_steps
)

def enrich_steps(steps: pd.DataFrame, cell_config: dict, **kw) -> pd.DataFrame:
    """cell_config: per-cell settings (nominal_capacity, nominal_energy, ...),
    currently unused — kept for cell-dependent enrichment steps."""
    p = {**ENRICH_DEFAULTS, **kw}
    df = drop_artifact_steps(steps)
    df = add_step_change(df)
    df = add_delta_tot(df)
    df = insert_gap_steps(df, gap_threshold_s=p["gap_threshold_s"])
    df["eval_version"] = EVAL_STEPS_VERSION
    return df

def drop_artifact_steps(df: pd.DataFrame) -> pd.DataFrame:
    """1-row steps with zero duration carry no information.
    Safe because row_start/row_end are stored per step (no reconstruction from n_rows)."""
    mask = (df["n_rows"] == 1) & (df["time_duration_s"] == 0)
    return df.loc[~mask].reset_index(drop=True)


def add_step_change(df: pd.DataFrame) -> pd.DataFrame:
    """Net Ah / Wh per step. If |start| <= |I_start| * pause, the cycler likely
    reset its counter → use end; otherwise end - start."""
    df = df.copy()
    dt_h  = (df["time_start_s"] - df["time_end_s"].shift(1)) / 3600
    reset = df["Capacity_step_Ah_start"].abs() <= df["Current_A_start"].abs() * dt_h
    for sig in ("Capacity_step_Ah", "Energy_step_Wh"):
        df[f"delta_{sig}"] = np.where(reset, df[f"{sig}_end"],
                                       df[f"{sig}_end"] - df[f"{sig}_start"])
    return df

def add_delta_tot(df: pd.DataFrame) -> pd.DataFrame:
    """delta_{col} = {col}_end - previous step's {col}_end (first step: - own start).
    End-to-end, so nothing is lost at step boundaries or in dropped steps."""
    df = df.copy()
    for c in _TOT_COLS:
        if f"{c}_end" not in df:
            continue
        prev = df[f"{c}_end"].shift(1)
        prev.iloc[0] = df[f"{c}_start"].iloc[0]
        df[f"delta_{c}"] = df[f"{c}_end"] - prev
    return df

def insert_gap_steps(df: pd.DataFrame, gap_threshold_s: float = 1800) -> pd.DataFrame:
    """Virtual 'Gap' row wherever pause between steps > threshold.
    Gap rows: n_rows=0, row_start=row_end=prev.row_end → raw slicing stays valid."""
    gap_s = df["time_start_s"] - df["time_end_s"].shift(1)
    mask = (gap_s > gap_threshold_s).to_numpy()
    if not mask.any():
        return df
    prev, nxt = df.iloc[np.where(mask)[0] - 1], df.loc[mask]
    gaps = pd.DataFrame({
        "step_id_calc":      prev["step_id_calc"].to_numpy() + 0.5,
        "cycle_number":      prev["cycle_number"].to_numpy(),
        "step_name":         "Gap",
        "n_rows":            0,
        "time_start_s":      prev["time_end_s"].to_numpy(),
        "time_end_s":        nxt["time_start_s"].to_numpy(),
        "time_duration_s":   gap_s[mask].to_numpy(),
        "Voltage_V_start":   prev["Voltage_V_end"].to_numpy(),
        "Voltage_V_end":     nxt["Voltage_V_start"].to_numpy(),
        "T_Cell_degC_start": prev["T_Cell_degC_end"].to_numpy(),
        "T_Cell_degC_end":   nxt["T_Cell_degC_start"].to_numpy(),
        "delta_Capacity_step_Ah": 0.0,
        "delta_Energy_step_Wh":   0.0,
        "step_phase":        "GAP",
        "mode": "GAP",
        "Cap_jump_in_step": False,
        "Q_std": prev["Q_std"].to_numpy() if "Q_std" in prev else np.nan,
    })
    for c in (*_TOT_COLS, "FCE_calc"):
        if f"{c}_end" in df:
            gaps[f"{c}_start"] = gaps[f"{c}_end"] = prev[f"{c}_end"].to_numpy()
            if c in _TOT_COLS:
                gaps[f"delta_{c}"] = 0.0
    if "row_end" in df:
        gaps["row_start"] = gaps["row_end"] = prev["row_end"].to_numpy()

    out = (pd.concat([df, gaps], ignore_index=True)
             .sort_values("time_start_s", kind="stable").reset_index(drop=True))
    return out
