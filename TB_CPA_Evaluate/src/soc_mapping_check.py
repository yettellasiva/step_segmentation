import numpy as np
import pandas as pd
import plotly.graph_objects as go

MAP_COLS = ["SOC_set", "soc_diff", "soc_error"]


def map_soc_set(df, soc_grid, threshold, soc_col="soc_bop"):
    """Nearest-grid SOC_set. soc_err: '' | 'off_grid' | 'duplicate' | 'off_grid,duplicate'."""
    df = df.drop(columns=[c for c in MAP_COLS + ["soc_err"] if c in df.columns]).copy()
    grid = np.array(sorted(soc_grid))
    df["SOC_set"] = grid[np.abs(df[soc_col].to_numpy()[:, None] - grid).argmin(axis=1)]
    df["soc_diff"] = df[soc_col] - df["SOC_set"]
    off = df["soc_diff"].abs() > threshold
    dup = df.duplicated(["T_set", "SOC_set"], keep=False)
    df["soc_err"] = np.select([off & dup, off, dup], ["off_grid,duplicate", "off_grid", "duplicate"], "")
    df["soc_error"] = off | dup
    return df


def plot_soc_map(df, soc_grid, threshold, title="", soc_col="soc_bop", renderer="browser"):
    """x = actual SOC, y = T_set. green = ok, red = off grid, orange = duplicate (offset so both are visible)."""
    d = df.copy()
    d["y"] = d["T_set"].astype(float)
    d["rank"] = d.groupby(["T_set", "SOC_set"]).cumcount()
    d.loc[d["soc_err"].str.contains("duplicate"), "y"] += d["rank"] * 2   # stack duplicates
    styles = [("", "green", "circle", "ok"),
              ("off_grid", "red", "x", "off grid"),
              ("duplicate", "orange", "diamond", "duplicate"),
              ("off_grid,duplicate", "darkred", "x", "off grid + duplicate")]
    fig = go.Figure()
    for key, color, symbol, name in styles:
        s = d[d["soc_err"] == key]
        if s.empty:
            continue
        fig.add_trace(go.Scatter(
            x=s[soc_col], y=s["y"], mode="markers", name=f"{name} ({len(s)})",
            marker=dict(color=color, size=11, symbol=symbol),
            customdata=s[["SOC_set", "soc_diff", "StepID", "t_duration_eop", "T_set"]],
            hovertemplate="T_set=%{customdata[4]}<br>soc_bop=%{x:.2f}<br>SOC_set=%{customdata[0]}"
                          "<br>diff=%{customdata.3f}<br>StepID=%{customdata[2]}"
                          "<br>duration=%{customdata.1f}s<extra></extra>"))
    for g in soc_grid:
        fig.add_vrect(x0=g - threshold, x1=g + threshold, fillcolor="lightgrey", opacity=0.35, line_width=0)
    t = sorted(df["T_set"].unique())
    fig.update_layout(title=title, height=600, xaxis_title=f"{soc_col} [%]", yaxis_title="T_set [°C]",
                      yaxis=dict(tickvals=t, ticktext=[str(x) for x in t]),
                      xaxis=dict(dtick=5, range=[min(-2, df[soc_col].min() - 2), max(102, df[soc_col].max() + 2)]))
    fig.show(renderer=renderer)


def check_soc_mapping(df, soc_grid, threshold, max_errors=0, soc_col="soc_bop",
                      title="", renderer="browser", show_table=True):
    """
    Map SOC_set for ONE cell before export.
      errors <= max_errors -> ok=True, no prompt
      errors >  max_errors -> scatter preview + ask y/n
    Returns (df_with_SOC_set, ok). Row order unchanged.
    """
    df = map_soc_set(df, soc_grid, threshold, soc_col)
    n_err = int(df["soc_error"].sum())
    if n_err <= max_errors:
        return df, True
    plot_soc_map(df, soc_grid, threshold, title=f"{title} – {n_err} errors", soc_col=soc_col, renderer=renderer)
    if show_table:
        print(df.loc[df["soc_error"], ["T_set", "StepID", soc_col, "SOC_set", "soc_diff"]].round(3).to_string())
    ok = input(f"{title}: {n_err} errors -> export? [y/n] ").strip().lower() == "y"
    return df, ok
