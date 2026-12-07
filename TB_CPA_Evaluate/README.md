# TB_CPA_Evaluate

Batch evaluation of harmonized battery cell test data. For each cell, the pipeline:

- assigns current-based steps
- calculates cumulative and corrected capacity and energy, and FCE
- determines `Q_std`, `SOC_dch_reset` and `SOC_PV`
- extracts per-step features

It then writes a processed parquet file, a step-features CSV, an overview plot and a meta file.

---

## 1. Folder convention

Every project has one `BASE_PATH` with this fixed layout:

```
BASE_PATH/
├── 03_Harmonized_Data/{CELLID}/*.csv   ← input (all CSVs, recursive)
├── 04_Evaluated_Data/{CELLID}/         ← output
└── 06_Logs/debug_logs/                 ← run log (evaluate_debug_{hostname}.log)
```

Each sub-folder of `03_Harmonized_Data` is one cell.

---

## 2. How to run

| Entry point | Use for | Configure in |
|---|---|---|
| `python run_config.py` | One project, manual run | `USER CONFIGURATION` block at the top of the file |
| `python evaluate_gui.py` | Several projects, run from a GUI | GUI form (saved to `gui_configs.json` when the GUI closes) |
| `python run_eval_scheduler.py` | Unattended daily runs of several projects | `JOBS` list and `DEFAULT_*` values at the top of the file |

All three call `run_evaluate()` in `run_evaluate.py`.

**Requirements:** Python with `pandas`, `numpy`, `scipy`, `pyarrow` and `plotly`. The GUI and the scheduler pop-ups also need `PySide6`.

---

## 3. Parameters

| Parameter | Meaning | Default |
|---|---|---|
| `base_path` | Project root (see §1) | required |
| `nominal_capacity` | Nominal capacity [Ah]. Sets the C/3 std current, the step and phase thresholds, and `FCE_calc` | required |
| `max_cell_volt` / `min_cell_volt` | Voltage limits [V]. Used for full-charge and full-discharge detection | required |
| `nominal_energy` | Nominal energy [Wh]. Currently unused (kept for config compatibility) | `None` |
| `standard_temperature` / `temperature_tolerance` | Std temperature window [°C] for the zero reference and the `Q_std` cycles | `25` / `5` |
| `run_cell_ids` | Process only these cells. `[]` = all cells | `[]` |
| `skip_rerun` | Skip cells whose sources and parameters are unchanged (see §6) | `True` |
| `skip_rerun_except_ids` | Always rerun these cells | `[]` |
| `source_size_change_threshold_kb` | Size change of a source CSV that triggers a rerun | `100` |
| `debug` | Also export raw capacity and reliability flags, plus the capacity-correction plot | `False` |
| `exclude_export_columns` | Columns not written to the parquet | `[]` |
| `column_map` | `{canonical_name: name_in_file}` for non-standard input files (see §7) | `{}` |
| `plot_voltage_threshold_v`, `plot_current_threshold_a`, `plot_min_interval_s`, `plot_every_n` | Down-sampling of the overview plot only | `0.002`, `None`, `60`, `100` |
| `plot_cols` | Overrides for `plotting.DEFAULT_PLOT_COLS` | `None` |

The GUI doesn't expose `standard_temperature`, `temperature_tolerance`, `column_map` or `plot_cols`, so the defaults always apply there.

---

## 4. Pipeline (per cell)

| # | Step | Module | Adds |
|---|---|---|---|
| 1 | Load and merge all CSVs of the cell. The file with the longest duration has priority; other files only fill gaps > 30 min or extend the time range | `data_io.read_harm_cell_data` | `file_idx`, `Unix_datetime`, `Unix_total_time` |
| 2 | Institute step index (reference only) | `cleaning.fix_step_series_generic` | `Step_id` |
| 3 | Current-based steps: CHARGE / REST / DISCHARGE. A new step starts whenever the mode changes | `step_id.add_step_id_calc` | `Step_id_calc`, `Mode_calc` |
| 4 | Cumulative throughput from the step counters (`Capacity_step_Ah`, `Energy_step_Wh`), with reset and jump detection. All rows count, REST steps included (a rest is only |I| below the step threshold, not zero current). Then `FCE_calc = Q_Tot_Dch_calc / nominal_capacity` | `soc_calc_v2.cumulative_capacity` + `run_evaluate` | `Q_Tot_Cha_calc`, `Q_Tot_Dch_calc`, `E_Tot_Cha_calc`, `E_Tot_Dch_calc`, `FCE_calc` |
| 5 | Corrected capacity: 0 Ah at the last row of each C/3 discharge cut-off at std temperature. Re-referenced after every time gap or unexplained jump: rows before a segment's first reference are referenced backward to it (`Q_backref`); segments without a reference continue from the neighbouring segment (delta across the break = 0, `Q_valid = False`) | `soc_calc_v2.correct_capacity` + `ZeroReset` | `Capacity_Ah`, `Q_integral_i_calc` |
| 6 | `Q_std` = discharge capacity of the 3rd and later consecutive std cycle (C/3 CC-CV charge → 30–60 min rest → C/3 discharge, at std temperature). `SOC_dch_reset = 100 · Capacity_Ah / Q_std` (0 % only at std discharge cut-offs). `SOC_PV` = SOC from `Q_Ah_cap` re-anchored at 0 % (end of each `Q_std` reference discharge; fallback: first `Cap_anchor` of a segment without anchor) and at 100 % (end of charge: V ≥ V_max − 5 mV and 0 < I ≤ 1.01 · C/20); between anchors `ΔSOC = 100 · ΔQ / Q_std`. After a break (time gap / unexplained jump), rows before the segment's first anchor continue forward from the previous segment (delta across the break = 0); only if that stretch leaves −5…105 % (`SOC_PV_VALID_RANGE`), or in the first segment of the file, is it back-referenced to the anchor (`SOC_PV_backref`). Segments without any anchor continue from the neighbouring segment | `q_std.compute_q_std_soc`, `q_std.compute_soc_pv` | `Q_std`, `SOC_dch_reset`, `SOC_PV` (`SOC_PV_backref` debug only) |
| 7 | Step features (one row per `Step_id_calc`) | `eval_steps` | `*_step_features.csv` |
| 8 | Export, overview plot, meta | `run_evaluate` | see §5 |

---

## 5. Outputs (`04_Evaluated_Data/{CELLID}/`)

| File | Content |
|---|---|
| `{CELLID}_processed_data.parquet` | Raw data plus all columns from §4, steps 1–6 |
| `{CELLID}_step_features.csv` | One row per `Step_id_calc` (see below) |
| `{CELLID}_Full_Test_overview_resampled_plot.html` | Temperature, voltage and current versus time, plus a source-file bar. Hover shows SOC on voltage, and step, capacity, FCE and `Q_std` on current |
| `{CELLID}_meta.json` | Parameters, source files (name, size, mtime), time gaps > 1 h, row counts |
| `{CELLID}_capacity_correction_debug.html` | Debug mode only: raw vs corrected capacity, breaks, anchors, `Q_std` resets, `SOC_dch_reset` and `SOC_PV` with its anchors |

**Extra parquet columns in debug mode:** `Q_Ah_cap`, `Q_Ah_I`, `Time_gap`, `Cap_jump_unexplained`, `Data_invalid`, `Cap_break`, `Cap_anchor`, `Q_valid`, `Q_backref`, `SOC_PV_anchor`, `SOC_PV_backref`.

### Step features

Columns are written in the order they are extracted (`_extract_step_row` in `step_features.py`), then the enrichment columns (`delta_*`, `eval_version`, `Q_std_ref`, `E_std`). The groups are:

| Group | Columns                                                                                                                                                                                                                                                                                                       |
|---|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Identity | `step_id_calc` (= `Step_id_calc` in the parquet), `mode`, `step_name`, `cycle_number`, `cycler_stepid_start` / `_end`, `n_cycler_steps`, `n_rows`, `row_start` / `row_end` (rows of the step in the parquet = `df.iloc[row_start:row_end]`)                                                                                                          |
| Time | `time_start_s`, `time_end_s`, `time_duration_s`, `time_median_interval_s`                                                                                                                                                                                                                                     |
| Phase summary | `step_phase` (REST / CC / CP / CV / CC-CV / CP-CV / OTHER), `phase_coverage`                                                                                                                                                                                                                                  |
| Signals | For `Voltage_V`, `Current_A`, `Capacity_step_Ah` and `Energy_step_Wh`: `_start`, `_end`, `_mean`, `_at_{0.01,0.1,1,2,10,18,30,60,180}s`. Voltage also has `_at_{900,1800,3600}s`. Current also has `_median` and `_std`. The two counters also have `delta_` (cycler counter, with a guess at counter resets) |
| Cumulative totals | `{Q,E}_Tot_{Cha,Dch}_calc_start` / `_end`, `delta_{Q,E}_Tot_{Cha,Dch}_calc`, `FCE_calc_start` / `_end`                                                                                                                                                                                                        |
| Corrected capacity / SOC | `Capacity_Ah_start` / `_end`, `SOC_dch_reset_start` / `_end`, `SOC_PV_start` / `_end`, `Q_std`, `Q_std_ref` (step is a `Q_std` reference), `E_std` (discharge energy of the latest `Q_std` reference step) |
| SOC times | `t_08_SOC`, `t_10_SOC`, `t_20_SOC`, `t_80_SOC`, `t_100_SOC`: Unix time at which `SOC_PV` first reaches 8 / 10 / 20 / 80 / 100 % within the step |
| Temperatures | For `T_Cell`, `T_Anode`, `T_Cathode`, `T_cold` and `T_Chamber`: `_start`, `_end`, `_mean`. Chamber also has `_unique` (setpoints rounded to 5 °C)                                                                                                                                                             |
| CC / CP phase | `cc_duration_s`, `cc_current_A`, `cp_power_W`, `cc_end_V`, `cc_dQ_Ah`, `cc_dSOC` (`dSOC` from `SOC_PV`)                                                                                                                                                                                                     |
| CV phase | `cv_duration_s`, `cv_voltage_V`, `cv_end_current_A`, `cv_dQ_Ah`, `cv_dSOC`                                                                                                                                                                                                                                    |
| Flags / meta | `Cap_jump_in_step`, `eval_version`                                                                                                                                                                                                                                                                            |

**How some of these columns are calculated:**

- **`delta_*`:** the change from the previous step's `_end` to this step's `_end`. This means nothing is lost at step boundaries or in dropped steps, and the deltas add up to the final totals.
- **`_at_{e}s`:** linear interpolation at `t0 + e`, where `t0` is the first valid sample of the step. The value is NaN if the step is shorter than `e`, or if the two samples around the target are more than `min(2·e, 60 s)` apart. If the step lasted about `e` s, the `_end` value is used instead.
- **`t_{xx}_SOC`:** first sample pair in the step where `SOC_PV` crosses the level (rising or falling), linearly interpolated in time. NaN if the step doesn't cross it, or if the two samples are more than 120 s apart (`_SOC_MAX_GAP_S`). A step that only sits at the level, e.g. a rest at exactly 100 % after the full-charge anchor, gives NaN.
- **Gap rows:** rows with `step_name = "Gap"` (`step_id_calc` = previous + 0.5) are virtual rows inserted for pauses > 15 min (`gap_threshold_s = 900`). Their totals run from the previous step's end to the next step's start, and their `delta_*` values are 0.

---

## 6. Skip and rerun logic

When `skip_rerun=True`, a cell is skipped only if all of the following hold:

- the parquet, HTML and CSV files exist, and
- no source CSV was added, removed or changed in size by more than `source_size_change_threshold_kb`, and
- the stored `pipeline_params` match the current ones.

The parameters checked are:

- nominal capacity and voltage limits
- std temperature and tolerance
- `column_map` and `debug`
- `EVAL_STEPS_VERSION`
- the step, phase, zero-reset and `Q_std` settings

Plot settings and `exclude_export_columns` are not checked, so changing them doesn't trigger a rerun.

**After changing logic in `src/eval_steps`,** bump `EVAL_STEPS_VERSION` in `step_enrich.py` so all cells are rerun. For logic changes elsewhere, rerun with `skip_rerun=False` or use `skip_rerun_except_ids`.

---

## 7. Adapting

| Goal | Where |
|---|---|
| Input file has different column names | Per project: `column_map={"Current_A": "I_meas", ...}`. For all projects: `COLUMN_ALIASES` in `src/columns.py`. The required columns are `Unix_time`, `Current_A`, `Voltage_V` and `Capacity_step_Ah`. `Energy_step_Wh` is optional; without it the `E_*` columns are skipped |
| Zero-reference definition (cut-off ΔV, current tolerance, temperature columns) | `ZERO_RESET_*` constants in `run_evaluate.py` |
| Std cycle definition (C-rate, tolerances, rest window, N-th cycle) | Constants at the top of `src/q_std.py` |
| Step detection thresholds | `src/step_id.py`: active = min(C/200, 0.5 A), rest = 0.4 · active |
| Counter plausibility tolerances | `tol_Ah`, `tol_Wh`, `min_dt_s`, `max_dt_s` in `soc_calc_v2.cumulative_capacity` |
| Phase detection thresholds | `phase_params()` in `src/eval_steps/step_phases.py` |
| Columns kept in the parquet only in debug mode | `EXPORT_DEBUG_ONLY` in `run_evaluate.py` |
| Elapsed-time sampling points, SOC levels for `t_{xx}_SOC`, signal lists | Constants at the top of `src/eval_steps/step_features.py` |
| Gap-row threshold | `ENRICH_DEFAULTS` in `src/eval_steps/step_enrich.py` |
| Overview-plot columns and hover | `DEFAULT_PLOT_COLS` in `src/plotting.py` |

**Conventions:**

- Current is positive for charge.
- Time is Unix seconds.
- Data is sorted by time after loading.
- The `_calc` suffix marks values calculated by this repo.
- The `delta_` prefix marks a change per step.

**Known limitation: small counter resets.** A cycler counter reset is only detected when the drop is larger than the plausible change (`A_max + tol_Ah`: about 0.05 Ah at 1 s logging, up to about 2.5 Ah across a time gap). If a step ends with a smaller counter value, e.g. a short low-current rest or a very short pulse, the drop back to 0 is counted as throughput in the next step's direction. That small amount is then counted twice in `Q_Tot_*_calc`, and it also feeds `Capacity_Ah` and `SOC_PV`. The error is small per step boundary but adds up over many steps. The energy counter (`E_Tot_*_calc`) behaves the same way, with its own Wh limit (`tol_Wh`). Accepted for now; see `cumulative_capacity` in `src/soc_calc_v2.py`.

---

## 8. Repository layout

```
run_config.py              single-project entry point
run_evaluate.py            pipeline (run_evaluate)
run_eval_scheduler.py      daily scheduler, parallel jobs
evaluate_gui.py            GUI launcher  →  src/gui/app.py, src/gui/_gui_runner.py
gui_configs.json           saved GUI configs
src/
  columns.py               canonical column names, aliases, column_map
  data_io.py               load/merge harmonized CSVs, parquet writer
  cleaning.py              institute step index, time-gap check
  step_id.py               Step_id_calc / Mode_calc
  soc_calc_v2.py           cumulative Q/E totals, corrected capacity, ZeroReset
  q_std.py                 Q_std, SOC_dch_reset and SOC_PV
  eval_steps/              step features, phases, enrichment
  meta.py                  meta.json read/write, rerun checks
  plotting.py              overview and debug plots
  interpolation.py         dynamic_resampling for the plots
  paths.py                 BASE_PATH folder layout
```

`soc_calculations.py`, `soc_mapping_check.py`, `table_interpolation.py` and `helpers.py` are not used by the pipeline.
