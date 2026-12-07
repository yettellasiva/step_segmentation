"""
q_std.py  —  TB_CPA_Evaluate / src
====================================
Q_std from standard cycles and SOC_dch_reset from corrected capacity.

Standard cycle : C/3 charge to V_max (CC-CV = one Step_id_calc step)
                 → rest STD_REST_S → C/3 discharge to V_min, at standard temperature.
Block          : consecutive standard cycles; anything other than a charge,
                 a rest or a standard discharge ends the block, as does a
                 pause > BLOCK_BREAK_PAUSE_S between two non-rest steps.
Reference      : every standard discharge from the N_STD_CYCLE-th of a block on;
                 each one updates Q_std (= its discharge capacity).

Q_std holds from its reference step until the next reference; steps before the
first reference take the first value. Matching is by Step_id_calc.
SOC_dch_reset [%] = 100 · Capacity_Ah / Q_std
SOC_PV [%]        : from Q_Ah_cap, anchored at 0 % (end of Q_std reference discharges)
                    and 100 % (end of charge); see compute_soc_pv. Before a segment's
                    first anchor it continues from the previous segment and is only
                    back-referenced if it would leave SOC_PV_VALID_RANGE.
"""
import logging

import numpy as np
import pandas as pd
from soc_calc_v2 import rereference

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- parameters ---
N_STD_CYCLE         = 3             # first std cycle of a block used as reference (minimum)
STD_C_RATE          = 1 / 3         # std charge / discharge C-rate
C_RATE_TOL          = 0.10          # relative tolerance on the std current
CHG_I_QUANTILE      = 0.9           # charge current read at this quantile (CC part of CC-CV)
V_FULL_TOL_V        = 0.005          # std charge must reach V_max - tol
V_EMPTY_TOL_V       = 0.01          # std discharge must end below V_min + tol
MIN_DCH_FRACTION    = 0.60          # std discharge |dQ| >= fraction · nominal capacity
STD_REST_S          = (1790, 3610)  # rest between std charge end and discharge start; None = no check
BLOCK_BREAK_PAUSE_S = 3600      # pause between two non-rest steps that ends a block

COL_T, COL_I, COL_V = "Unix_time", "Current_A", "Voltage_V"
COL_STEP, COL_MODE  = "Step_id_calc", "Mode_calc"
COL_Q, COL_JUMP     = "Q_Ah_cap", "Cap_jump_unexplained"
COL_CAP             = "Capacity_Ah"
COL_QSTD, COL_SOC   = "Q_std", "SOC_dch_reset"

PV_FULL_C_RATE      = 1 / 20
PV_FULL_I_FACTOR    = 1.01
SOC_PV_VALID_RANGE  = (-5.0, 105.0)  # % — pre-anchor stretch outside this is back-referenced
COL_SOC_PV          = "SOC_PV"

def q_std_params() -> dict:
    return dict(n_std_cycle=N_STD_CYCLE, std_c_rate=STD_C_RATE, c_rate_tol=C_RATE_TOL,
                chg_i_quantile=CHG_I_QUANTILE, v_full_tol_V=V_FULL_TOL_V,
                v_empty_tol_V=V_EMPTY_TOL_V, min_dch_fraction=MIN_DCH_FRACTION,
                std_rest_s=list(STD_REST_S) if STD_REST_S else None,
                block_break_pause_s=BLOCK_BREAK_PAUSE_S,
                pv_full_c_rate=PV_FULL_C_RATE, pv_full_i_factor=PV_FULL_I_FACTOR,
                soc_pv_valid_range=list(SOC_PV_VALID_RANGE) if SOC_PV_VALID_RANGE else None)


# ---------------------------------------------------------------- helpers ---
def step_table(df, temp_cols=()):
    """One row per Step_id_calc with the values needed for std-cycle detection."""
    g = df.groupby(COL_STEP, sort=True)
    st = g.agg(
        mode=(COL_MODE, "first"),
        t_start=(COL_T, "first"),
        t_end=(COL_T, "last"),
        I_med=(COL_I, "median"),
        V_max=(COL_V, "max"),
        V_end=(COL_V, "last"),
        Q_start=(COL_Q, "first"),
        Q_end=(COL_Q, "last"),
    )
    st["I_chg"] = g[COL_I].quantile(CHG_I_QUANTILE)
    # end-to-end difference: no capacity lost at step boundaries
    prev_end = st["Q_end"].shift(1).fillna(st["Q_start"].iloc[0])
    st["dQ_Ah"] = st["Q_end"] - prev_end
    st["Cap_jump_in_step"] = g[COL_JUMP].any() if COL_JUMP in df else False
    for c in temp_cols:
        if c in df:
            st[f"{c}_mean"] = g[c].mean()
    return st


def find_q_std_refs(st, nominal_capacity, v_min, v_max, temp_range=None, temp_cols=()):
    """Reference steps: every std discharge from the N_STD_CYCLE-th of its block on."""
    i_std = STD_C_RATE * nominal_capacity

    def c_rate_ok(i):
        return (i.abs() - i_std).abs() <= C_RATE_TOL * i_std

    nr = st[st["mode"] != "REST"]                       # rests do not break a block
    prev = nr.shift(1)                                  # previous non-rest step
    pause_s = nr["t_start"] - prev["t_end"]

    std_chg = (prev["mode"].eq("CHARGE")
               & c_rate_ok(prev["I_chg"])
               & (prev["V_max"] >= v_max - V_FULL_TOL_V)
               & (prev["dQ_Ah"] >= MIN_DCH_FRACTION * nominal_capacity))
    std_dch = (nr["mode"].eq("DISCHARGE")
               & c_rate_ok(nr["I_med"])
               & (nr["V_end"] <= v_min + V_EMPTY_TOL_V)
               & (-nr["dQ_Ah"] >= MIN_DCH_FRACTION * nominal_capacity))
    is_std = std_chg & std_dch

    if STD_REST_S is not None:
        is_std &= pause_s.between(*STD_REST_S)

    if temp_range is not None:
        lo, hi = sorted(temp_range)
        temp_ok = pd.Series(False, index=nr.index)
        for c in temp_cols:
            if f"{c}_mean" in nr:
                temp_ok |= nr[f"{c}_mean"].between(lo, hi)
        is_std &= temp_ok

    # block: std discharges with only charges in between, no long pause
    breaker = ~(is_std | nr["mode"].eq("CHARGE")) | (pause_s > BLOCK_BREAK_PAUSE_S)
    block = breaker.cumsum()
    rank = is_std.astype(int).groupby(block).cumsum().where(is_std, 0)   # 1, 2, 3, ...

    refs = nr[rank >= N_STD_CYCLE].copy()
    refs["std_rank"] = rank[refs.index]
    bad = refs["Cap_jump_in_step"].astype(bool)
    if bad.any():
        logger.warning(f"Std discharge step(s) {list(refs.index[bad])} have a capacity jump — skipped.")
    refs = refs[~bad]
    refs[COL_QSTD] = -refs["dQ_Ah"]
    return refs


def assign_q_std_steps(st, refs):
    """Q_std per step: latest reference at/before the step, first reference before that."""
    st[COL_QSTD] = np.nan
    st["Q_std_ref"] = False
    if refs.empty:
        return st
    ref_ids = refs.index.to_numpy()
    k = np.searchsorted(ref_ids, st.index.to_numpy(), side="right") - 1
    st[COL_QSTD] = refs[COL_QSTD].to_numpy(float)[np.clip(k, 0, None)]
    st.loc[ref_ids, "Q_std_ref"] = True
    return st


# ---------------------------------------------------------------- main ---
def compute_q_std_soc(df, nominal_capacity, v_min, v_max, temp_range=None, temp_cols=()):
    """
    Add Q_std (Ah) and SOC_dch_reset (%) = 100 · Capacity_Ah / Q_std to the raw data.

    temp_range : (lo, hi) degC — std discharge mean temperature must lie inside
                 (any of temp_cols); None = no temperature check.
    Returns (df, q_steps); q_steps is indexed by Step_id_calc with Q_std, Q_std_ref,
    t_start, t_end, for mapping onto the step features.
    """
    st = step_table(df, temp_cols)
    refs = find_q_std_refs(st, nominal_capacity, v_min, v_max, temp_range, temp_cols)
    st = assign_q_std_steps(st, refs)

    df[COL_QSTD] = df[COL_STEP].map(st[COL_QSTD]).astype("float32")
    df[COL_SOC] = (100 * df[COL_CAP] / df[COL_QSTD]).astype("float32")
    return df, st[[COL_QSTD, "Q_std_ref", "t_start", "t_end"]]


def compute_soc_pv(df, q_steps, nominal_capacity, v_max, carry=True):
    """
    SOC_PV [%] from Q_Ah_cap with two anchor types:
      0 %   : last row of each Q_std_ref step (end of the reference discharge)
      100 % : last row of each run with V >= v_max - V_FULL_TOL_V and
              0 < I <= PV_FULL_I_FACTOR * nominal_capacity * PV_FULL_C_RATE (end of charge)
    Fallback (0 %): in break-segments with neither anchor type, the first
              Cap_anchor (full-discharge event of correct_capacity) is used.
    Between anchors: SOC_PV = SOC_anchor + 100 · ΔQ / Q_std (Q_std of each row).
    Breaks (Time_gap / Cap_jump_unexplained) start a new segment. Rows before a
    segment's first anchor continue forward from the previous segment (delta across
    the break = 0); only if that stretch leaves SOC_PV_VALID_RANGE, or for the first
    segment of the file, is the whole stretch back-referenced to the anchor.
    Segments without any anchor: carry-over as in correct_capacity.
    SOC_PV_backref marks back-referenced rows. NaN where Q_std is NaN.
    """
    q_std = df[COL_QSTD].to_numpy(float)
    if df.empty or not np.isfinite(q_std).any():
        df[COL_SOC_PV] = np.float32(np.nan)
        df["SOC_PV_anchor"] = False
        df["SOC_PV_backref"] = False
        return df
    step = df[COL_STEP].to_numpy()
    is_last = np.r_[step[1:] != step[:-1], True]
    ref_steps = q_steps.index[q_steps["Q_std_ref"].astype(bool)]
    ev_zero = is_last & np.isin(step, ref_steps)
    V = df[COL_V].to_numpy(float)
    I = df[COL_I].to_numpy(float)
    i_full = PV_FULL_I_FACTOR * nominal_capacity * PV_FULL_C_RATE
    full = (V >= v_max - V_FULL_TOL_V) & (I > 0) & (I <= i_full)
    ev_full = full & ~np.r_[full[1:], False] & ~ev_zero
    brk = df["Time_gap"].to_numpy(bool) | df[COL_JUMP].to_numpy(bool)
    brk[0] = True
    ev_fb = _soc_pv_fallback_events(df, brk, ev_zero | ev_full)
    ev_zero = ev_zero | ev_fb
    Q = df[COL_Q].to_numpy(float)
    S = np.cumsum(np.nan_to_num(100 * np.diff(Q, prepend=Q[0]) / q_std))
    soc, backref = rereference(S, brk, ev_zero | ev_full, np.where(ev_full, 100.0, 0.0),
                               carry, valid_range=SOC_PV_VALID_RANGE, return_backref=True)
    df[COL_SOC_PV] = np.where(np.isfinite(q_std), soc, np.nan).astype("float32")
    df["SOC_PV_anchor"] = ev_zero | ev_full
    df["SOC_PV_backref"] = backref
    return df


def _soc_pv_fallback_events(df, brk, ev):
    """First Cap_anchor row of every break-segment that has no SOC_PV anchor in ev."""
    out = np.zeros(len(df), dtype=bool)
    if "Cap_anchor" not in df:
        return out
    cap_ev = df["Cap_anchor"].to_numpy(bool)
    seg = np.cumsum(brk) - 1
    seg_has_ev = np.bincount(seg[ev], minlength=seg[-1] + 1) > 0
    cand = np.flatnonzero(cap_ev & ~seg_has_ev[seg])
    if cand.size:
        _, first_pos = np.unique(seg[cand], return_index=True)
        out[cand[first_pos]] = True
    return out