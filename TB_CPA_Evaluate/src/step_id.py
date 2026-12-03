"""
step_id.py  —  TB_CPA_Evaluate / src

Step_id_v2: step boundaries from current (charge / rest / discharge),
independent of the test-institute Step column.
A new step starts whenever the current mode changes.
"""
import numpy as np
import pandas as pd
from eval_steps.step_enrich import ENRICH_DEFAULTS

# ============================== PARAMETERS ==============================
# Column
CURRENT_COL = "Current_A"

# Sign convention
CHARGE_POSITIVE = True        # True: charge current > 0

MAX_STEPS_PER_HOUR = 50      # above this limit: dynamic profile -> use institute Step_id
FALLBACK_STEP_COL  = "Step_id"
TIME_COL           = "Unix_time"

# Current thresholds
C_RATE_DIVISOR         = 200    # active threshold = C / C_RATE_DIVISOR ...
ACTIVE_THRESHOLD_MAX_A = 0.5    # ... capped at this value [A]
REST_TO_ACTIVE_RATIO   = 0.4    # 0.5*0.4 = 0.2A rest threshold

# Mode labels
CHARGE, REST, DISCHARGE = 1, 0, -1
# ========================================================================


def _change_ids(x: np.ndarray) -> np.ndarray:
    """Consecutive id that increments whenever the value changes."""
    if len(x) == 0:
        return np.array([], dtype=np.int64)
    return np.concatenate(([0], np.cumsum(x[1:] != x[:-1])))


def step_id_calc_params(nominal_capacity: float) -> dict:
    """Capacity-scaled thresholds: active = min(C/200, 0.5 A), rest = 0.4 * active."""
    active = min(float(nominal_capacity) / C_RATE_DIVISOR, ACTIVE_THRESHOLD_MAX_A)
    return dict(
        active_threshold=round(active, 4),
        rest_threshold=round(REST_TO_ACTIVE_RATIO * active, 4),
        max_steps_per_hour=MAX_STEPS_PER_HOUR,
    )

def calc_step_id(
        df: pd.DataFrame,
        current_col: str = CURRENT_COL,
        active_threshold: float = ACTIVE_THRESHOLD_MAX_A,
        rest_threshold: float = REST_TO_ACTIVE_RATIO * ACTIVE_THRESHOLD_MAX_A,
        charge_positive: bool = CHARGE_POSITIVE,
        max_steps_per_hour: float | None = MAX_STEPS_PER_HOUR,
        step_col: str = FALLBACK_STEP_COL,
        time_col: str = TIME_COL,
        gap_s: float = ENRICH_DEFAULTS["gap_threshold_s"],
) -> pd.DataFrame | None:
    """Return DataFrame (same index as df) with 'mode' (1/0/-1) and 'step_id'.
    Rows are assumed to be time-sorted."""
    if current_col not in df:
        return None
    if rest_threshold >= active_threshold:
        raise ValueError("rest_threshold must be smaller than active_threshold")
    if len(df) == 0:
        return pd.DataFrame({"mode": [], "step_id": []}, index=df.index)

    # 1. Current with sign convention
    i = pd.to_numeric(df[current_col], errors="coerce").to_numpy(dtype=float)
    if not charge_positive:
        i = -i

    # 2. Threshold labelling (NaN = unlabeled / transition)
    mode = np.full(i.shape, np.nan)
    mode[i >= active_threshold] = CHARGE
    mode[i <= -active_threshold] = DISCHARGE
    mode[np.abs(i) <= rest_threshold] = REST

    # 3. Resolve transitions from neighbouring labelled rows
    s = pd.Series(mode)
    prev, nxt = s.ffill().to_numpy(), s.bfill().to_numpy()
    unl = np.isnan(mode)
    resolved = np.where(
        prev == nxt, prev,                     # same on both sides
        np.where(np.isnan(prev), nxt,          # at start
        np.where(np.isnan(nxt), prev,          # at end
        np.where(prev == REST, nxt,            # rest -> active: take active
        np.where(nxt == REST, prev,            # active -> rest: take active
                 np.sign(i))))))               # charge <-> discharge: use sign
    mode[unl] = resolved[unl]
    mode = np.nan_to_num(mode, nan=REST)

    step_id = _change_ids(mode)
    source = "Current"

    # Dynamic profile: too many current-based steps per hour -> institute step id
    if max_steps_per_hour is not None and step_col in df and time_col in df:
        dt = np.diff(df[time_col].to_numpy(float))
        hours = dt[(dt > 0) & (dt <= gap_s)].sum() / 3600   # pauses not counted
        rate = (step_id[-1] + 1) / hours if hours > 0 else 0.0
        if rate > max_steps_per_hour:
            step_id = _change_ids(df[step_col].to_numpy())
            source = "DynProfile"
            print(f"{rate} per hour, {step_id} steps")

    out = pd.DataFrame(
        {"mode": mode.astype(np.int8),
         "step_id": step_id.astype(np.int32)},
        index=df.index,
    )
    out.attrs["step_source"] = source
    return out

def add_step_id_calc(
    cell_df: pd.DataFrame,
    nominal_capacity: float,
    current_col: str = CURRENT_COL,
) -> pd.DataFrame:
    """Add Step_id_calc and Mode_calc to cell_df."""

    res = calc_step_id(
        cell_df,
        current_col,
        **step_id_calc_params(nominal_capacity),
    )

    if res is None:
        raise ValueError(f"Step_id_calc: '{current_col}' missing")

    cell_df["Step_id_calc"] = res["step_id"].to_numpy()
    cell_df["Mode_calc"] = res["mode"].map({
        CHARGE: "CHARGE",
        REST: "REST",
        DISCHARGE: "DISCHARGE",
    }).to_numpy()
    cell_df.attrs["step_source"] = res.attrs["step_source"]
    return cell_df

def split_steps_at_gaps(df, step_col="Step_id_calc", time_col="Unix_time", gap_s=ENRICH_DEFAULTS["gap_threshold_s"]):
    """Start a new step wherever the time between two rows exceeds gap_s,
    so a pause always falls between steps (→ insert_gap_steps can see it)."""
    t, s = df[time_col].to_numpy(), df[step_col].to_numpy()
    new = np.r_[True, (s[1:] != s[:-1]) | (np.diff(t) > gap_s)]
    df[step_col] = np.cumsum(new) - 1
    return df
