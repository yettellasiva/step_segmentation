import numpy as np
from dataclasses import dataclass

def _cum_from_counter(C, lim, tol, sgn):
    """
    Per-row increments from a step counter (Ah or Wh) with reset detection.
    Returns (d_chg, d_dchg, jump, near_zero).
    """
    dC = np.diff(C, prepend=C[0])
    jump = np.abs(dC) > lim + tol
    jump[0] = False
    near_zero = np.abs(C) <= lim + tol
    is_reset = jump & near_zero
    d = np.where(is_reset, np.abs(C), np.abs(dC))
    d = np.nan_to_num(d)
    return d * (sgn > 0), d * (sgn < 0), jump, near_zero

def cumulative_capacity(df, tol_Ah=1200*0.1/3600, tol_Wh=1200*5*0.1/3600,
                        min_dt_s=0.1, max_dt_s=180.0,
                        time_col="Unix_time", current_col="Current_A",
                        voltage_col="Voltage_V", cap_col="Capacity_step_Ah",
                        energy_col="Energy_step_Wh", debug=False):
    """
    Calculate cumulative charge/discharge capacity from `cap_col` and energy
    from `energy_col`, with current integration as a cross-check for capacity.
    Counter changes are checked against the maximum physically plausible change:
        A_max = max(|I_prev|, |I|) * dt / 3600
        E_max = max(|V_prev*I_prev|, |V*I|) * dt / 3600
    Each interval (k-1, k] is assigned to charge or discharge by the sign of
    I[k]; if I[k] == 0, the sign of I[k-1] is used (step ends, CV tail).
    All rows count, including REST steps: a "rest" is |I| below the step threshold
    (up to ~0.2 A), not zero current, so its small throughput is kept.
    Parameters
    ----------
    tol_Ah : float : default = 1200 A for 0.1 s
        Additional tolerance for the A_max plausibility check.
    tol_Wh : float : default = 1200 A * 5 V for 0.1 s
        Additional tolerance for the E_max plausibility check.
    min_dt_s : float
        Minimum dt used for A_max / E_max only. Handles transitions where
        timestamps are equal but a small counter change is recorded.
    max_dt_s : float
        Maximum dt used for A_max / E_max and integration. Limits the allowable
        change across long data gaps, e.g. missing data during a CC phase.
    time_col, current_col, voltage_col, cap_col, energy_col : str
        Input column names. energy_col is optional — if missing, E_* columns are skipped.
    debug : bool
        If True, also write intermediate/diagnostic columns
        (A_max_Ah, dt, dQ_*, Cum_*_Ah_I, Cap_reset, E_jump_unexplained).
    Returns
    -------
    df with main outputs
        Q_Tot_Cha_calc, Q_Tot_Dch_calc, Q_Ah_cap, Q_Ah_I,
        E_Tot_Cha_calc, E_Tot_Dch_calc
    and flags (used by correct_capacity)
        Time_gap, Cap_jump_unexplained, Data_invalid
    Notes
    -----
    Assumes time-sorted data, positive current for charge, and negative
    current for discharge. Rows with NaN time, current or capacity contribute
    0 Ah and are flagged in `Data_invalid`. Energy jumps do not affect the
    capacity flags or correction.

    Known limitation (accepted): a counter reset is only detected as a jump,
    i.e. a drop larger than A_max + tol_Ah (≈ 0.05 Ah at 1 s logging, up to
    ≈ 2.5 Ah across a time gap, where dt is capped at max_dt_s). A step that
    ends with a smaller counter value (short rest at low current, very short
    pulse) is not seen as reset: the drop back to 0 is counted as throughput
    in the next step's direction, so that small amount is counted twice.
    """
    t = df[time_col].to_numpy(float)
    I = df[current_col].to_numpy(float)
    C = df[cap_col].to_numpy(float)
    bad = ~np.isfinite(t) | ~np.isfinite(I) | ~np.isfinite(C)

    dt_raw = np.diff(t, prepend=t[0])
    is_gap = dt_raw > max_dt_s
    is_gap[0] = True
    dt_int = np.clip(dt_raw, 0.0, max_dt_s)
    dt = np.where(dt_int > 0, dt_int, min_dt_s)

    I_prev = np.concatenate(([I[0]], I[:-1]))
    sgn = np.sign(I)
    sgn = np.where(sgn == 0, np.sign(I_prev), sgn)

    # --- capacity from counter
    A_max = np.maximum(np.abs(I_prev), np.abs(I)) * dt / 3600.0
    dQ_chg, dQ_dchg, jump, near_zero = _cum_from_counter(C, A_max, tol_Ah, sgn)
    cum_chg_cap = np.cumsum(dQ_chg)
    cum_dchg_cap = np.cumsum(dQ_dchg)

    # --- capacity from current integration (cross-check)
    dQ_I = 0.5 * (I_prev + I) * dt_int / 3600.0
    dQ_I = np.nan_to_num(dQ_I)
    cum_chg_I = np.cumsum(np.clip(dQ_I, 0, None))
    cum_dchg_I = np.cumsum(np.clip(-dQ_I, 0, None))

    df["Q_Tot_Cha_calc"] = cum_chg_cap
    df["Q_Tot_Dch_calc"] = cum_dchg_cap
    df["Q_Ah_cap"] = cum_chg_cap - cum_dchg_cap
    df["Q_Ah_I"] = cum_chg_I - cum_dchg_I

    # --- energy from counter
    if energy_col in df and voltage_col in df:
        E = df[energy_col].to_numpy(float)
        P = np.abs(df[voltage_col].to_numpy(float) * I)
        P_prev = np.concatenate(([P[0]], P[:-1]))
        E_max = np.nan_to_num(np.maximum(P_prev, P)) * dt / 3600.0
        dE_chg, dE_dchg, e_jump, e_near_zero = _cum_from_counter(E, E_max, tol_Wh, sgn)
        df["E_Tot_Cha_calc"] = np.cumsum(dE_chg)
        df["E_Tot_Dch_calc"] = np.cumsum(dE_dchg)
        if debug:
            df["E_jump_unexplained"] = e_jump & ~e_near_zero

    df["Time_gap"] = is_gap
    df["Cap_jump_unexplained"] = jump & ~near_zero
    df["Data_invalid"] = bad

    if debug:
        df["A_max_Ah"] = A_max
        df["dt"] = dt
        df["dQ_chg_cap_Ah"] = dQ_chg
        df["dQ_dchg_cap_Ah"] = dQ_dchg
        df["Cum_Chg_Ah_I"] = cum_chg_I
        df["Cum_Dchg_Ah_I"] = cum_dchg_I
        df["Cap_reset"] = jump & near_zero
    return df


# ---------------------------------------------------------------- helpers ---
def _in_range(x, rng):
    """Boolean mask for lo <= x < hi; None bound = open, rng=None = no restriction."""
    if rng is None:
        return np.ones(len(x), dtype=bool)
    lo, hi = rng
    # Sort bounds only when both are defined
    if lo is not None and hi is not None:
        lo, hi = min(lo, hi), max(lo, hi)
    m = np.ones(len(x), dtype=bool)
    if lo is not None:
        m &= x >= lo
    if hi is not None:
        m &= x < hi
    return m

def _run_edge(cond, anchor):
    """Pick first or last row of each contiguous True run in cond."""
    prev = np.concatenate(([False], cond[:-1]))
    nxt = np.concatenate((cond[1:], [False]))
    if anchor == "first":
        return cond & ~prev
    if anchor == "last":
        return cond & ~nxt
    raise ValueError("anchor must be 'first' or 'last'")


# ---------------------------------------------------------------- methods ---
@dataclass(frozen=True)
class ZeroReset:
    """
    Reference = discharge cut-off, defines 0 Ah.

    volt : float
        Voltage_V <= volt marks cut-off.
    current_range : (lo, hi) or None
        Allowed Current_A, lo <= I < hi. Default (None, 0.0) -> any discharge.
    temp_range : (lo, hi) or None
        Allowed temperature in degC; NaN temperature never qualifies.
    temp_cols : str
        Temperature column used for temp_range.
    anchor : {"first", "last"}
        Row used within a contiguous run of cut-off rows.
    """
    volt: float
    current_range: tuple | None = (None, 0.0)
    temp_range: tuple | None = None
    temp_cols: tuple = ("T_Cell_degC",)
    anchor: str = "first"
    q_ref: float = 0.0

    def events(self, df):
        V = df["Voltage_V"].to_numpy(float)
        I = df["Current_A"].to_numpy(float)

        cond = (V <= self.volt) & _in_range(I, self.current_range)

        if self.temp_range is not None:
            temp_ok = np.zeros(len(df), dtype=bool)
            for col in self.temp_cols:
                if col in df:
                    temp_ok |= _in_range(df[col].to_numpy(float), self.temp_range)
            cond &= temp_ok

        return _run_edge(cond, self.anchor)


# ------------------------------------------------------------------- core ---
def correct_capacity(df, method, q_cols=None, carry=True):
    """
    Re-reference cumulative capacity per reliability segment.

    A break (Time_gap or Cap_jump_unexplained; first row always a break)
    starts a new segment with unknown absolute capacity. Every reference event
    (from method.events) is set to method.q_ref; points after an event are
    referenced to the latest event in their segment, points before the
    segment's first event are referenced backward to it.

    Segments without an event (e.g. only discharges faster than the event's
    current_range) are, if carry=True, continued from the neighbouring segment:
    forward from the previous segment's last value, or, for leading segments,
    backward from the next segment's first value. The delta across the break
    is taken as 0. These rows keep Q_valid = False.

    Parameters
    ----------
    method : object with events(df) -> bool array and q_ref (Ah), e.g. ZeroReset.
    q_cols : dict  input col -> output col
        input : cumulative capacity columns to correct
        output: corrected capacity columns
    carry : bool
        Fill segments without an event by carry-over instead of NaN.
    """
    q_cols = q_cols or {"Q_Ah_cap": "Capacity_Ah", "Q_Ah_I": "Q_integral_i_calc"}
    n = len(df)
    idx = np.arange(n)

    # --- reliability segments -------------------------------------------
    # break = counter cannot be trusted across this row -> new segment
    brk = df["Time_gap"].to_numpy(bool) | df["Cap_jump_unexplained"].to_numpy(bool)
    brk[0] = True
    seg = np.cumsum(brk) - 1                       # segment id per row, starts at 0
    n_seg = seg[-1] + 1
    seg_start = np.flatnonzero(brk)                # first row of each segment
    seg_end = np.append(seg_start[1:], n)          # end row (exclusive) of each segment

    # --- reference events -----------------------------------------------
    ev = np.asarray(method.events(df), dtype=bool) # rows where capacity = q_ref
    ev_idx = np.flatnonzero(ev)

    # first event of each segment (-1 = segment has no event)
    anchor_of_seg = np.full(n_seg, -1, dtype=np.int64)
    if ev_idx.size:
        seg_ids, first_pos = np.unique(seg[ev_idx], return_index=True)
        anchor_of_seg[seg_ids] = ev_idx[first_pos]
    seg_has_anchor = anchor_of_seg >= 0

    # --- anchor per row ---------------------------------------------------
    # latest event at/before each row (-1 = none yet)
    last_ev = np.maximum.accumulate(np.where(ev, idx, -1))
    # only usable if that event lies in the row's own segment
    same_seg = (last_ev >= 0) & (seg[np.maximum(last_ev, 0)] == seg)
    # forward reference if possible, else back-reference to segment's first event
    anchor_row = np.where(same_seg, last_ev, anchor_of_seg[seg])
    has_anchor = anchor_row >= 0
    safe_anchor = np.where(has_anchor, anchor_row, 0)   # valid index; masked below

    df["Cap_break"] = brk
    df["Cap_anchor"] = ev
    df["Q_valid"] = has_anchor                          # referenced to an event in own segment
    df["Q_backref"] = has_anchor & (idx < anchor_row)   # referenced backward in time

    # --- corrected capacity -------------------------------------------------
    for col_in, col_out in q_cols.items():
        Q = df[col_in].to_numpy(float)
        out = np.where(has_anchor, Q - Q[safe_anchor] + method.q_ref, np.nan)

        if carry and not seg_has_anchor.all():
            no_anchor = np.flatnonzero(~seg_has_anchor)
            # forward: continue from previous segment's last value (chains work)
            for s in no_anchor:
                a, b = seg_start[s], seg_end[s]
                if a > 0 and np.isfinite(out[a - 1]):
                    out[a:b] = Q[a:b] - Q[a] + out[a - 1]
            # backward: leading segments before any anchored segment
            for s in no_anchor[::-1]:
                a, b = seg_start[s], seg_end[s]
                if np.isnan(out[a]) and b < n and np.isfinite(out[b]):
                    out[a:b] = Q[a:b] - Q[b - 1] + out[b]

        df[col_out] = out
    return df

def _within(x, rng):
    """True if all finite values of x lie in [lo, hi]; None bound = open."""
    x = x[np.isfinite(x)]
    lo, hi = rng
    return ((lo is None or (x >= lo).all()) and (hi is None or (x <= hi).all()))


def rereference(Q, brk, ev, q_ref, carry=True, valid_range=None, return_backref=False):
    """
    Segment logic of correct_capacity for one array with a per-event reference value.
    Q     : cumulative signal
    brk   : break rows (first row is always a break)
    ev    : event (anchor) rows
    q_ref : value assigned at each event row (array; only ev rows are used)
    valid_range : (lo, hi) or None
        None : points before a segment's first event are referenced backward to it
               (original behaviour).
        (lo, hi) : points before a segment's first event are continued forward from
               the previous segment's last value (delta across the break = 0). Only if
               that stretch leaves [lo, hi], or there is no previous value (first
               segment), is the whole stretch referenced backward to the event.
    return_backref : bool
        If True, also return a bool array marking rows referenced backward.
    Points after an event are referenced to the latest event in their segment.
    Segments without an event are carried over from the neighbouring segment if
    carry=True, else NaN.
    """
    n = len(Q)
    idx = np.arange(n)
    brk = np.asarray(brk, dtype=bool).copy()
    brk[0] = True
    ev = np.asarray(ev, dtype=bool)
    seg = np.cumsum(brk) - 1
    n_seg = seg[-1] + 1
    seg_start = np.flatnonzero(brk)
    seg_end = np.append(seg_start[1:], n)
    ev_idx = np.flatnonzero(ev)
    anchor_of_seg = np.full(n_seg, -1, dtype=np.int64)
    if ev_idx.size:
        seg_ids, first_pos = np.unique(seg[ev_idx], return_index=True)
        anchor_of_seg[seg_ids] = ev_idx[first_pos]

    # rows at/after an event in their own segment: forward from the latest event
    last_ev = np.maximum.accumulate(np.where(ev, idx, -1))
    same_seg = (last_ev >= 0) & (seg[np.maximum(last_ev, 0)] == seg)
    safe = np.where(same_seg, last_ev, 0)
    out = np.where(same_seg, Q - Q[safe] + q_ref[safe], np.nan)
    backref = np.zeros(n, dtype=bool)

    # pre-anchor stretches and segments without event, in time order
    # (sequential, so each segment can continue from the one before it)
    for s in range(n_seg):
        a, b, r = seg_start[s], seg_end[s], anchor_of_seg[s]
        prev = out[a - 1] if a > 0 else np.nan
        if r < 0:                                   # no event in segment
            if carry and np.isfinite(prev):
                out[a:b] = Q[a:b] - Q[a] + prev
            continue
        if r == a:                                  # event on first row: nothing before
            continue
        if valid_range is not None and np.isfinite(prev):
            fwd = Q[a:r] - Q[a] + prev
            if _within(fwd, valid_range):
                out[a:r] = fwd
                continue
        out[a:r] = Q[a:r] - Q[r] + q_ref[r]         # back-reference whole stretch
        backref[a:r] = True

    # leading segments without event (before any anchored segment): backward
    if carry:
        for s in np.flatnonzero(anchor_of_seg < 0)[::-1]:
            a, b = seg_start[s], seg_end[s]
            if np.isnan(out[a]) and b < n and np.isfinite(out[b]):
                out[a:b] = Q[a:b] - Q[b - 1] + out[b]
                backref[a:b] = True
    return (out, backref) if return_backref else out
