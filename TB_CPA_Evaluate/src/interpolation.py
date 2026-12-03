import pandas as pd
import numpy as np
from scipy.interpolate import interp1d
from scipy.optimize import curve_fit
from scipy.signal import savgol_filter


def get_decimal_places(series):
    """Estimate the number of decimal places in a numeric pandas Series."""
    decimals = series.dropna().astype(str).str.split('.').str[1]
    decimals = decimals[decimals.notnull()]
    if not decimals.empty:
        return max(decimals.map(len).mode()[0], 2)
    return 2


def interpolate_dataframe_with_rounding(df, reference_col, new_values):
    """
    Interpolate all columns based on a reference column, preserving decimal precision.
    - If reference_col == "index", df.index is used as x-values
    - Output will also use new_values as index in that case
    """
    interpolated_data = {}
    for col in df.columns:
        if reference_col == 'index':
            f = interp1d(df.index, df[col], kind='linear', bounds_error=False, fill_value=np.nan)
        else:
            if col == reference_col:
                continue
            f = interp1d(df[reference_col], df[col], kind='linear', bounds_error=False, fill_value=np.nan)
        decimals = get_decimal_places(df[col])
        interpolated_data[col] = np.round(f(new_values), decimals)
    if reference_col == 'index':
        result = pd.DataFrame(interpolated_data, index=new_values)
        result.index.name = "index"
    else:
        interpolated_data[reference_col] = new_values
        result = pd.DataFrame(interpolated_data)
    return result


def arrhenius(T, A, Ea):
    """Arrhenius equation: k(T) = A * exp(-Ea / (R * T))
    Parameters:
    - T: temperature in Celsius (converted to Kelvin internally)
    - A: pre-exponential factor
    - Ea: activation energy (J/mol)
    """
    R = 8.314  # J/(mol*K)
    return A * np.exp(-Ea / (R * (T + 273.15)))


def fit_arrhenius(temperatures, values):
    """Fit Arrhenius model to all valid (non-NaN) data points.
    Returns: (fitted_values, popt) where popt = [A, Ea]
    """
    temperatures = np.array(temperatures, dtype=float)
    values = np.array(values, dtype=float)
    mask = ~np.isnan(values)
    T_fit = temperatures[mask]
    V_fit = values[mask]
    if len(T_fit) < 3:
        raise ValueError("Not enough data points to fit Arrhenius model.")
    popt, _ = curve_fit(arrhenius, T_fit, V_fit, maxfev=10000)
    fitted_values = arrhenius(temperatures, *popt)
    return fitted_values, popt


def fit_arrhenius_first_three(temperatures, values):
    """Fit Arrhenius on first 3 non-NaN points (low temperature extrapolation).
    Returns: (fitted_values, popt) where popt = [A, Ea]
    """
    temperatures = np.array(temperatures, dtype=float)
    values = np.array(values, dtype=float)
    mask = ~np.isnan(values)
    T_fit = temperatures[mask][:3]
    V_fit = values[mask][:3]
    if len(T_fit) < 3:
        raise ValueError("Not enough data points to fit Arrhenius model.")
    popt, _ = curve_fit(arrhenius, T_fit, V_fit, maxfev=10000)
    fitted_values = arrhenius(temperatures, *popt)
    return fitted_values, popt


def fit_arrhenius_last_three(temperatures, values):
    """Fit Arrhenius on last 3 non-NaN points (high temperature extrapolation).
    Returns: (fitted_values, popt) where popt = [A, Ea]
    """
    temperatures = np.array(temperatures, dtype=float)
    values = np.array(values, dtype=float)
    mask = ~np.isnan(values)
    T_fit = temperatures[mask][-3:]
    V_fit = values[mask][-3:]
    if len(T_fit) < 3:
        raise ValueError("Not enough data points to fit Arrhenius model.")
    popt, _ = curve_fit(arrhenius, T_fit, V_fit, maxfev=10000)
    fitted_values = arrhenius(temperatures, *popt)
    return fitted_values, popt


def _cap_points(df, mask, step_col, max_per_step=None, max_total=None,
                min_per_step=100, must_keep=None):
    """
    Thin rows in `mask` per step (every k-th row; first + last row of each step always kept).
      max_per_step : max rows per step
      max_total    : max rows overall -> per-step limit = budget // n_steps
      min_per_step : lower bound for the global limit
                     (global cap may be exceeded to respect it)
      must_keep    : boolean mask of rows that are always kept (e.g. flag rows)
    If step_col is missing, the whole selection is treated as one step.
    """
    idx = np.flatnonzero(mask)
    if len(idx) == 0 or (max_per_step is None and max_total is None):
        return mask
    if must_keep is None:
        must_keep = np.zeros(len(df), dtype=bool)

    # consecutive step groups among the kept rows
    if step_col in df.columns:
        s = df[step_col].to_numpy()[idx]
        g = np.r_[0, np.cumsum(s[1:] != s[:-1])]
    else:
        g = np.zeros(len(idx), dtype=np.int64)
    counts = np.bincount(g)
    n_steps = len(counts)

    # 1) per-step limit
    limit = int(max_per_step) if max_per_step is not None else int(counts.max())

    # 2) global cap: even share of the budget per step, floored at min_per_step
    if max_total is not None:
        budget = max_total - n_steps - int(must_keep.sum())
        if np.minimum(counts, limit).sum() > budget:
            limit = min(limit, max(int(min_per_step), budget // n_steps))

    limit = max(1, limit)

    # 3) every k-th row per step + last row of each step
    start = np.r_[0, np.cumsum(counts)[:-1]]
    pos = np.arange(len(idx)) - start[g]
    k = np.maximum(1, -(-counts // limit))                  # ceil(count / limit)
    keep = (pos % k[g] == 0) | (pos == counts[g] - 1)

    out = np.zeros(len(df), dtype=bool)
    out[idx[keep]] = True
    return out | must_keep


def dynamic_resampling(
    df,
    time_col,
    change_thresholds,
    min_interval_seconds=60,
    keep_every_n=None,
    keep_flag_cols=(),
    max_points_per_step=1e3,
    max_points=1e6,
    min_points_per_step=10,
    step_col="Step_id_calc",
):
    """
    Dynamic resampling with:
    - Per-column change detection
    - Optional inclusion of the previous point on change
    - Forced keep every min_interval_seconds
    - Optional keep every Nth point (index-based)
    - Optional keep of every row where a boolean flag column is True
      (missing columns are ignored)
    - Optional cap per step (max_points_per_step) and global cap (max_points),
      applied per step_col; global limit never below min_points_per_step
    """
    time = df[time_col].to_numpy()
    n_rows = len(df)

    # --------- 1) SIGNIFICANT CHANGE MASKS ----------
    change_mask = np.zeros(n_rows, dtype=bool)
    change_mask[0] = True  # always keep first
    prev_mask = np.zeros(n_rows, dtype=bool)

    for col, cfg in change_thresholds.items():
        if col not in df.columns:
            continue
        threshold = cfg.get("threshold", None)
        include_prev = cfg.get("include_previous", False)
        if threshold is None:
            continue
        vals = df[col].to_numpy()
        delta = np.abs(vals[1:] - vals[:-1])
        # rows where change happens
        this_change = delta >= threshold
        # keep the change row
        change_mask[1:][this_change] = True
        # optionally keep the previous row
        if include_prev:
            prev_mask[:-1][this_change] = True

    significant_mask = change_mask | prev_mask

    # --------- 2) FORCED INTERVAL KEEP ----------
    dt = time - time[0]
    buckets = dt // min_interval_seconds
    forced_mask = np.zeros(n_rows, dtype=bool)
    _, first_idx = np.unique(buckets, return_index=True)
    forced_mask[first_idx] = True

    # --------- 2b) EVERY Nth POINT KEEP ----------
    nth_mask = np.zeros(n_rows, dtype=bool)
    if keep_every_n is not None and keep_every_n > 1:
        nth_mask[::keep_every_n] = True

    # --------- 2c) FLAG ROWS KEEP ----------
    flag_mask = np.zeros(n_rows, dtype=bool)
    for col in keep_flag_cols:
        if col in df.columns:
            flag_mask |= df[col].eq(True).to_numpy()

    # --------- 3) COMBINE ----------
    final_mask = significant_mask | forced_mask | nth_mask | flag_mask

    # --------- 4) CAP (per step + global) ----------
    final_mask = _cap_points(df, final_mask, step_col,
                             max_per_step=max_points_per_step,
                             max_total=max_points,
                             min_per_step=min_points_per_step,
                             must_keep=flag_mask)

    return df[final_mask].reset_index(drop=True)


def compute_gradient_irregular(df, voltage_col, time_col, window_s, gradient_unit="mVph"):
    temp = df.copy()
    # ensure sorted + unique time
    temp = temp.sort_values(time_col).drop_duplicates(subset=time_col)
    t = temp[time_col].values
    v = temp[voltage_col].values
    t_shift = t - window_s
    f_vt = interp1d(t, v, bounds_error=False, fill_value=np.nan)
    v_prev = f_vt(t_shift)
    grad = v - v_prev
    # --- Unit handling ---
    if gradient_unit == "mVph":
        grad = grad * 1000 * (3600 / window_s)
    elif gradient_unit == "Vps":
        grad = grad / window_s
    else:
        raise ValueError("gradient_unit must be 'mVph' or 'Vps'")
    return grad


def compute_voltage_gradient(
    df,
    voltage_col="Voltage_V",
    time_col="Unix_time",
    gradient_dt=600,
    apply_volt_filter=False,
    apply_grad_filter=False,
    savgol_filter_time=120,
    gradient_unit="mVph"
):
    temp = df.copy()
    # --- Optional filtering ---
    if apply_volt_filter:
        dt = temp[time_col].diff().median()
        win = max(5, int(savgol_filter_time / dt))
        if win % 2 == 0:
            win += 1
        temp[voltage_col + '_filt'] = savgol_filter(
            temp[voltage_col], window_length=win, polyorder=1
        )
    # --- Gradient ---
    temp[voltage_col + "_grad"] = compute_gradient_irregular(
        temp,
        voltage_col=voltage_col + '_filt',
        time_col=time_col,
        window_s=gradient_dt,
        gradient_unit=gradient_unit
    )
    # --- Optional filtering ---
    if apply_grad_filter:
        dt = temp[time_col].diff().median()
        win = max(5, int(savgol_filter_time / dt))
        if win % 2 == 0:
            win += 1
        temp[voltage_col + "_grad" + '_filt'] = savgol_filter(
            temp[voltage_col + "_grad"], window_length=win, polyorder=1
        )
    temp["time_h"] = (temp[time_col] - temp[time_col].iloc[0]) / 3600
    return temp
