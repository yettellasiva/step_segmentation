"""
step_phases.py  —  TB_CPA_Evaluate / src/eval_steps
Per-step operating mode (REST / CC / CP / CV / CC-CV / CP-CV / OTHER) and
CC/CV phase features. Uses only the rows of one Step_id (no setpoints needed).
Rule (deterministic):
  1. REST   : median |I| < i_rest_A
  2. CV tail: trailing run where |V - V_end| <= v_tol, lasting >= min_phase_s,
              and |I| drops by >= cv_i_drop over the tail
  3. Head   : leading run (before CV) where I (CC) or P=V*I (CP) stays within
              rel_tol of its median; the longer run wins, must last >= min_phase_s
  4. Mode   : head + tail -> CC-CV / CP-CV, head only -> CC / CP,
              tail from step start -> CV, else OTHER
cc_dSOC / cv_dSOC use SOC_PV (soc_col), the default SOC for all step features.

"""
import numpy as np
import pandas as pd

PHASE_COLS = [
    'step_phase', 'phase_coverage',
    'cc_duration_s', 'cc_current_A', 'cp_power_W', 'cc_end_V', 'cc_dQ_Ah', 'cc_dSOC',
    'cv_duration_s', 'cv_voltage_V', 'cv_end_current_A', 'cv_dQ_Ah', 'cv_dSOC',
]


def phase_params(nominal_capacity: float) -> dict:
    """Capacity-scaled thresholds for phase_features."""
    cap = float(nominal_capacity)
    return dict(
        i_rest_A    = 0.5,
        i_abs_tol_A = 0.5,
        cv_i_drop_A = 0.01  * cap,
    )


def phase_features(grp: pd.DataFrame, time_col: str = 'Unix_time',
                   soc_col: str = 'SOC_PV', cap_col: str = 'Capacity_Ah',
                   i_rest_A: float = 0.05, rel_tol: float = 0.02, i_abs_tol_A: float = 0.5,
                   v_tol: float = 0.005, cv_i_drop: float = 0.03, cv_i_drop_A:float = 5,
                   min_phase_s: float = 2.0) -> dict:
    row = {c: np.nan for c in PHASE_COLS}
    row['step_phase'] = 'OTHER'
    if not {'Voltage_V', 'Current_A', time_col} <= set(grp.columns):
        return row
    d = grp[[time_col, 'Voltage_V', 'Current_A']].dropna()
    t, V, I = (d[c].to_numpy(float) for c in (time_col, 'Voltage_V', 'Current_A'))
    soc = grp.loc[d.index, soc_col].to_numpy(float) if soc_col in grp else np.full(len(t), np.nan)
    Q = grp.loc[d.index, cap_col].to_numpy(float) if cap_col in grp else np.full(len(t), np.nan)
    if len(t) == 0:
        return row

    dur = t[-1] - t[0]
    if len(t) < 3 or np.median(np.abs(I)) < i_rest_A:
        row['step_phase'] = 'REST' if np.median(np.abs(I)) < i_rest_A else 'OTHER'
        row['phase_coverage'] = 1.0
        return row
    v_end = np.median(V[-3:])
    k_cv = len(t) - _run_len(np.abs(V - v_end) <= v_tol, from_end=True)
    has_cv = False
    if k_cv < len(t) - 1:
        i0 = np.median(np.abs(I[k_cv:k_cv + 3]))
        i1 = np.median(np.abs(I[-3:]))
        drop = i0 - i1
        has_cv = (t[-1] - t[k_cv] >= min_phase_s
                  and (drop >= cv_i_drop * i0 or drop >= cv_i_drop_A))
    if not has_cv:
        k_cv = len(t)
    head_mode, k_cc = None, 0
    if k_cv > 1:
        runs = {}
        for mode, x in (('CC', I[:k_cv]), ('CP', V[:k_cv] * I[:k_cv])):
            ref = np.median(x)
            tol = max(rel_tol * abs(ref), i_abs_tol_A if mode == 'CC' else i_abs_tol_A * np.median(V))
            ok = np.abs(x - ref) <= tol
            first = int(np.argmax(ok)) if ok.any() else len(ok)
            runs[mode] = (first + _run_len(ok[first:]), ref)
        mode = max(runs, key=lambda m: runs[m][0])
        k, ref = runs[mode]
        if k > 0 and t[k - 1] - t[0] >= min_phase_s:
            head_mode, k_cc = mode, k
            row['cc_duration_s'] = t[k - 1] - t[0]
            row['cc_current_A'] = np.median(I[:k])
            row['cp_power_W'] = ref if mode == 'CP' else np.nan
            row['cc_end_V'] = V[k - 1]
            row['cc_dQ_Ah'] = Q[k - 1] - Q[0]
            row['cc_dSOC'] = soc[k - 1] - soc[0]
    if has_cv:
        row['cv_duration_s'] = t[-1] - t[k_cv]
        row['cv_voltage_V'] = v_end
        row['cv_end_current_A'] = I[-1]
        row['cv_dQ_Ah'] = Q[-1] - Q[k_cv]
        row['cv_dSOC'] = soc[-1] - soc[k_cv]
    if head_mode and has_cv:
        row['step_phase'] = f'{head_mode}-CV'
    elif head_mode:
        row['step_phase'] = head_mode
    elif has_cv and t[k_cv] - t[0] < min_phase_s:
        row['step_phase'] = 'CV'
    covered = np.nan_to_num(row['cc_duration_s']) + np.nan_to_num(row['cv_duration_s'])
    row['phase_coverage'] = covered / dur if dur > 0 else np.nan
    return row


def _run_len(mask: np.ndarray, from_end: bool = False) -> int:
    """Length of the run of True at the start (or end) of mask."""
    m = mask[::-1] if from_end else mask
    return int(np.argmin(m)) if not m.all() else len(m)
