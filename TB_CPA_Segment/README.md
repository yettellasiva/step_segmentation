# TB_CPA_Segmentation_v2

Finds tests in battery cycler data from the step-features files of TB_CPA_Evaluate. Every step gets a
**base label** (physical: `DCH_UMIN`, `REST`, …) and optionally a **standard label** (test-procedure meaning:
`CCCV_STD_CHA_FULL`). Split steps are merged, then label sequences are searched as **patterns**, **segments**
and **chains**.

```
<base_path>/04_Evaluated_Data/<cell_id>/<cell_id>_step_features.csv      (TB_CPA_Evaluate)
   │ base labels → merge → base labels → standard labels → patterns → segments → chains
   ▼
<base_path>/04_Evaluated_Data/<cell_id>/<cell_id>_segments.parquet       (this tool)
```

**Writing definitions (labels, patterns, segments, chains):** see **[`docs/definitions_guideline.md`](docs/definitions_guideline.md)**
– the single reference for people and AI agents. Design history and open points: `docs/CONTEXT.md`.

---

## 1. Quick start

```
cd TB_CPA_Segmentation_v2
python run_segmentation.py
```

Settings at the top of `run_segmentation.py`:

| Setting | Meaning |
|---|---|
| `SAMPLES` | `None` = all samples in `samples.yaml`, or a list like `["C48T1_B3"]` |
| `CELL_IDS` | `[]` = all cells, or a list like `["FCA08J0011"]` |
| `SKIP_RERUN` | skip cells whose result cannot have changed (§4) |
| `EXPORT_PLOT` | also write `<cell_id>_segments_plot.html` (current coloured by label + detections) |
| `LOG_FOLDER` | `None` = `<base_path>/06_Logs/debug_logs` per sample |
| `CONSOLE_LEVEL` | `logging.INFO`, or `logging.DEBUG` for counts per level |

**Requirements:** Python with `pandas`, `numpy`, `pyyaml`, `pyarrow` (`plotly` only for the plot, `PySide6` only
for the scheduler pop-ups). Step files must come from TB_CPA_Evaluate `eval_steps` ≥ 4.0.

**First run with a new definition:** one sample, one cell, `SKIP_RERUN = False`, `EXPORT_PLOT = True`; then check
`_segments.parquet` (§4) and the plot.

**Continuous runs:** `python run_seg_scheduler.py` runs the samples in its `JOBS` list every day at
`DAILY_RUN_TIMES` (set it after the TB_CPA_Evaluate scheduler), with retry and an error pop-up. It re-reads
`samples.yaml` and the definitions on every run and, with `skip_rerun` (default), only re-segments cells whose
step file, definition or sample values changed. Settings are at the top of the file. Log:
`debug_logs/seg_scheduler_<date>.log` next to the script, plus the per-sample debug log.

---

## 2. Samples (`samples.yaml`)

```yaml
C48T1_B3: {base_path: //server/.../B3_sample,
           nominal_capacity: 213.2, nominal_energy: 701.8, max_volt: 3.8, min_volt: 2.5, vbc_volt: 3.5,
           std_temperature: 25, temp_threshold: 3, min_pulse_volt: 2.0, max_pulse_volt: 3.5,
           definition: custom/c48t1_definitions}
```

- Required: `base_path`, `nominal_capacity`, `max_volt`, `min_volt`, `vbc_volt`, `definition` (folder below `definitions/`).
- Optional: `nominal_energy`, `std_temperature` (25), `temp_threshold` (3), `min_pulse_volt`, `max_pulse_volt`.
  These values are usable in label formulas (names in the guideline §5).
- Cells: every subfolder of `04_Evaluated_Data` with a `*step*feature*.csv` file; the folder name is the cell ID.

---

## 3. Definitions (short)

```
definitions/
├── common/PV8450_202405/01_base_labels.yaml     shared base labels
└── custom/c48t1_definitions/
    ├── 00_settings.yaml          merge
    ├── 01_base_labels.yaml       include shared base labels; own ones override by name
    ├── 02_standard_labels.yaml
    ├── 03_patterns.yaml
    ├── 04_segments.yaml
    └── 05_chains.yaml
```

Check a definition (reports all problems at once):

```powershell
python -c "from seg import read_samples, load_definition; s = read_samples()['C48T1_B3']; load_definition(s['definition'], s); print('OK')"
```

Everything else – syntax, columns, rules, examples, troubleshooting – is in `docs/definitions_guideline.md`.

---

## 4. Output

| File (in `04_Evaluated_Data/<cell_id>/`) | Content |
|---|---|
| `<cell_id>_segments.parquet` | labelled steps + detection tags + rerun information (below) |
| `<cell_id>_segments_plot.html` | with `EXPORT_PLOT`: top = current over time coloured `BASE / STANDARD` (`NO_LABEL` grey); bottom = detections per level. Needs internet for plotly.js |

Per sample there is a debug log (`<base_path>/06_Logs/debug_logs/segmentation_debug_<host>.log`) with one
`OK` / `SKIP` / `FAIL` line per cell, counts, warnings and tracebacks; the console ends with a short summary. Files are overwritten on each run; a **failed** cell keeps its old files – check the log. The old outputs
`_segments.csv`, `_steps_labeled.csv` and `_segments_meta.json` (before `SEG_V2_VERSION` 3.0) are deleted when a
cell is segmented again.

### `<cell_id>_segments.parquet`

One row per **original** step: the same rows and order as `<cell_id>_step_features.csv` (Gap rows included),
with all step-feature columns plus:

| Column | Meaning |
|---|---|
| `base_label`, `standard_label` | label of the merged row the step belongs to (pass 2; `standard_label` empty if none). A step dropped as a bridge keeps its own pass-1 base label and an empty standard label |
| `merge_group` | index of the merged row; steps with the same value were merged into one row |
| `bridged` | `True` for a step dropped as a bridge (e.g. a 0.5 s `REST_SPIKE` inside a discharge) |
| `pattern`, `segment`, `chain` | tags of every detection that covers the step, joined with `\|`; empty if none. Pattern `NAME#instance` (`std_cycle#2`); segment / chain `NAME.VARIANT#instance` (`RPT.3STD_4PULSE#0`), or `NAME#instance` when the variant is named like the segment (short form) |

- `instance` = 0, 1, 2, … per name in time order. Detections of one name never overlap (unless it has
  `overlap: true`, then a step can be in `aba#0` and `aba#1`); different names may (a step can be in
  `std_cycle#0` and `two_cycles#0`).
- Parts of a segment / chain are not stored; pattern-based parts are visible in the `pattern` column.
- Rerun information is stored inside the file (parquet schema metadata `seg_meta`): step file name and
  modification time, definition name and hash, sample hash, `seg_v2_version`, `eval_version`, `written_at`,
  `counts` (patterns / segments / chains).

```python
from seg import read_segments, detection_ranges
labeled, meta = read_segments(r"...\FCA08J0011_segments.parquet")
labeled[labeled["segment"].str.contains("RPT")]                 # steps of every RPT
detection_ranges(labeled)         # one row per detection: level, name, variant, instance,
                                  # step_pos_start/_end, step_id_start/_end, row_start/_end
```

`row_start:row_end` slices the raw data: `processed_data.parquet .iloc[row_start:row_end]` (end exclusive).

**Skip / rerun:** with `SKIP_RERUN = True` a cell is skipped if its parquet (and the plot, with `EXPORT_PLOT`) exists and nothing changed: step file
(name, modification time), definition (incl. included files), sample values (except `base_path`) and
`SEG_V2_VERSION` in `seg/run.py`. After a **code** change, bump `SEG_V2_VERSION`.

---

## 5. Using the functions

Every function has a docstring with parameters and an example (`help(seg.segment_cell)`).

```python
import pandas as pd
from seg import read_samples, load_definition, segment_cell, steps_with_labels, process_sample
from seg.plot import plot_cell

sample_config = read_samples()["C48T1_B3"]
definition    = load_definition(sample_config["definition"], sample_config)     # raises DefinitionError
steps         = pd.read_csv(step_file, encoding="utf-8-sig")
labeled_steps, detections = segment_cell(steps, definition, "FCA08J0011")      # all levels, original positions
labeled = steps_with_labels(steps, labeled_steps, detections)                   # = content of _segments.parquet
plot_cell(steps, labeled_steps, detections, "FCA08J0011_segments_plot.html", title="FCA08J0011")
summary = process_sample("C48T1_B3", sample_config, cell_ids=["FCA08J0011"], skip_rerun=False)
summary = process_sample("C48T1_B3", sample_config, definition_name="custom/other_definition")  # try another definition
```

Single steps: `label_steps(steps, definition, "base" | "standard")`, `merge_steps` (`seg.merge`),
`find_patterns`, `find_segments`, `find_chains` (positions in the merged table).

---

## 6. Running problems

| Symptom | Cause |
|---|---|
| `Definition '…' has N problem(s)` | fix the listed problems (guideline §19) |
| `step table misses ['eval_version']` / `eval_version … needs >= 4.0` | rerun TB_CPA_Evaluate for this cell |
| warning `no column(s) [...]` | a definition uses a column that is not in the step file |
| warning `merge: no combine rule for [...]` | add a rule in `COLUMN_RULES` (`seg/merge.py`) and bump `SEG_V2_VERSION` |
| cell `skipped` although something changed | change not in the fingerprint (e.g. code); use `SKIP_RERUN = False` |
| cell `failed` | see the `FAIL` line and the traceback in the debug log |
| plot missing, cell `done` | plot failed; reason in `message` |

**Current limits:** one base label and at most one standard label per step; no conditions in chains; merged
medians / std are approximations; no KPIs yet (detections carry raw row ranges for later KPIs).
