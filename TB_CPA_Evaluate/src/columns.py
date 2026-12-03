"""
columns.py  —  TB_CPA_Evaluate / src
=====================================
Canonical names of harmonized input columns. Each harmonized file is renamed
to these right after reading, so the rest of the pipeline only uses canonical names.

Two ways to map a different file format:
  - COLUMN_ALIASES : alternative names, valid for all projects
  - column_map     : per project, {canonical_name: name_in_file}; wins over aliases
"""
import pandas as pd

REQUIRED_COLS = ("Unix_time", "Current_A", "Voltage_V", "Capacity_step_Ah")

# canonical name -> alternative names in harmonized files (first match wins)
COLUMN_ALIASES: dict[str, list[str]] = {
    "Unix_time":        [],
    "Current_A":        [],
    "Voltage_V":        [],
    "Capacity_step_Ah": [],
    "Energy_step_Wh":   [],
    "Step":             [],
    "Step_name":        [],
    "Cycle":            [],
    "T_Cell_degC":      [],
    "T_Chamber_degC":   [],
    "T_Anode_degC":     [],
    "T_Cathode_degC":   [],
    "T_cold_degC":      [],
}


def standardize_columns(df: pd.DataFrame, column_map: dict | None = None,
                        source: str = "") -> pd.DataFrame:
    """Rename to canonical column names; raise if a required column is missing."""
    column_map = column_map or {}
    rename = {src: canon for canon, src in column_map.items() if src in df and src != canon}
    for canon, alts in COLUMN_ALIASES.items():
        if canon in df or canon in rename.values():
            continue
        hit = next((a for a in alts if a in df and a not in rename), None)
        if hit is not None:
            rename[hit] = canon
    # an explicit mapping replaces an existing column of the same canonical name
    df = df.drop(columns=[c for c in rename.values() if c in df]).rename(columns=rename)

    missing = [c for c in REQUIRED_COLS if c not in df]
    if missing:
        raise ValueError(f"{source}: required column(s) {missing} not found — "
                         f"add them to column_map or COLUMN_ALIASES")
    return df