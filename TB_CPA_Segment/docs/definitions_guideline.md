# Definitions guideline – TB_CPA_Segment

**One file for writing definitions.** It covers settings and merge, base labels, standard labels, patterns,
segments and chains, plus the step-feature columns they can use. An AI agent (or a person) who reads only this
file should be able to write, check and test a definition. `README.md` is a short quick start for people;
if the two disagree, **this file and the code win**.

Contents

1. [Rules for AI agents](#1-rules-for-ai-agents)
2. [How the tool works](#2-how-the-tool-works)
3. [Files, folders and include](#3-files-folders-and-include)
4. [Condition syntax (labels and items)](#4-condition-syntax-labels-and-items)
5. [Formulas in range limits](#5-formulas-in-range-limits)
6. [Step-feature columns](#6-step-feature-columns)
7. [Settings and merge (`00_settings.yaml`)](#7-settings-and-merge-00_settingsyaml)
8. [Base labels (`01_base_labels.yaml`)](#8-base-labels-01_base_labelsyaml)
9. [Standard labels (`02_standard_labels.yaml`)](#9-standard-labels-02_standard_labelsyaml)
10. [Patterns (`03_patterns.yaml`)](#10-patterns-03_patternsyaml)
11. [Segments (`04_segments.yaml`)](#11-segments-04_segmentsyaml)
12. [Chains (`05_chains.yaml`)](#12-chains-05_chainsyaml)
13. [Which level for what](#13-which-level-for-what)
14. [Naming](#14-naming)
15. [Workflow](#15-workflow)
16. [Validate and test](#16-validate-and-test)
17. [Worked example: plain words → all levels](#17-worked-example-plain-words--all-levels)
18. [Checklists](#18-checklists)
19. [Troubleshooting](#19-troubleshooting)
20. [YAML pitfalls and layout](#20-yaml-pitfalls-and-layout)

---

## 1. Rules for AI agents

The user describes a step or a test in plain words ("a C/3 discharge to the minimum voltage at 25 °C",
"a capacity check is three standard cycles"). You turn that into YAML, check it, and explain what you wrote.

| Rule | Detail |
|---|---|
| **Ask before deciding** | If anything is unclear (which definition, tolerances, base vs. standard label, new name, shared vs. project file), ask. Do not assume. List every assumption you still had to make |
| **Edit only YAML** | Only files below `definitions/` (and `samples.yaml` only when asked). Never edit Python in `seg/` or `run_segmentation.py`. If a request needs code (new condition type, new formula name, new merge rule), say so and stop |
| **No invented columns** | Use only columns from §6 or from a real step-features header the user pasted. If a column you need is missing, ask |
| **No silent renames / deletes** | Never rename or delete a label, pattern, segment or chain without asking. A rename must be applied in every file that uses the name (search all of `definitions/`) |
| **Shared files** | Files in `definitions/common/` are used by several definitions. Before changing one, say which definitions include it; prefer an override in the project's own file (§3) |
| **Reuse first** | Look for an existing label, pattern or segment before adding one (§13) |
| **Validate** | Run the load check (§16) and fix every reported problem before you finish |

---

## 2. How the tool works

```
<cell_id>_step_features.csv  (one row per step, from TB_CPA_Evaluate)
   │ base labels, pass 1      every step gets ONE base label (first match wins; none → NO_LABEL)
   │ merge                    joins steps the cycler split (uses base labels only)
   │ base labels, pass 2      same base labels again, on the merged table
   │ standard labels          every step gets at most ONE standard label (none → empty); may use base_label
   │ patterns                 every pattern searched on its own
   │ segments                 every segment searched on its own (patterns are building blocks)
   │ chains                   ordered segments, found from the segment matches
   ▼
<cell_id>_segments.parquet
```

| Level | File | What it is | Example (existing names) |
|---|---|---|---|
| Base label | `01_base_labels.yaml` | physical type of one step | `DCH_UMIN` = discharge that ends at `vmin` |
| Standard label | `02_standard_labels.yaml` | test-procedure meaning of one step, built on its base label | `CCCV_STD_CHA_FULL` = `CHA_UMAX` that is a C/3 CC-CV at `std_temp` |
| Pattern | `03_patterns.yaml` | fixed sequence of labels (items may carry conditions) | `std_cycle` = discharge, 30 min rest, charge, 30 min rest |
| Segment | `04_segments.yaml` | a test, built from patterns and labels, with variants | `CAP_CHECK` = `std_cycle*3` or `std_cycle*2` |
| Chain | `05_chains.yaml` | ordered segments with allowed labels in between | `CAP_CHECK`, storage, `CAP_CHECK` |

Key facts:

- **Every step has exactly one base label** (never blank; no match = `NO_LABEL`) and **at most one standard label**
  (no match = empty).
- **Matching runs on the merged table.** A rest split by a spike is one `REST` there.
- **Every pattern, segment and chain is searched independently.** Overlaps between different names are normal.
- **All matching is greedy, left to right, without backtracking** (§10–§12). Order of variants matters.
- Output positions (`step_pos_*`, `row_*`, `step_id_*`) refer to the **original** step file.

---

## 3. Files, folders and include

```
definitions/
├── common/                              shared, used by several definitions
│   └── PV8450_202405/
│       ├── 01_base_labels.yaml          shared base labels (§8.2)
│       ├── 02_standard_labels.yaml      shared standard labels
│       ├── 03_patterns.yaml             shared patterns
│       └── 04_segments.yaml             shared segments
└── custom/
    └── c48t1_definitions/               definition "custom/c48t1_definitions" (set in samples.yaml)
        ├── 00_settings.yaml             settings:         merge
        ├── 01_base_labels.yaml          base_labels:      includes the shared base labels, own ones override
        ├── 02_standard_labels.yaml      standard_labels:
        ├── 03_patterns.yaml             patterns:
        ├── 04_segments.yaml             segments:
        └── 05_chains.yaml               chains:
```

| Rule | Detail |
|---|---|
| Which files | All `.yaml` / `.yml` files **directly** in the definition folder. Subfolders are separate definitions |
| Numbered file | `NN_…` may only contain its own section (table above) plus `include:` |
| Unnumbered file in the folder | may contain any section |
| **Included file** | may only contain the section(s) of the file that includes it, also further down. A file included from `01_base_labels.yaml` may only hold `base_labels:`; one included from `02_standard_labels.yaml` only `standard_labels:` |
| Optional files | each file is optional; the folder needs at least one. No `05_chains.yaml` = no chains; no `00_settings.yaml` = no merging |
| Include paths | relative to `definitions/` (e.g. `common/PV8450_202405/01_base_labels.yaml`), wherever the including file is. One path or a list. No wildcards, no folders. Each file is read once |
| Override | an item in the definition's own files **replaces** an included item of the same name |
| Duplicates | any other duplicate is an error: same name twice in own files, in two included files, or twice in one file |
| Unique names | a name may be used only once across base labels, standard labels, patterns, segments and chains |
| Reserved | `NO_LABEL` cannot be defined. `labels:` (old key) and `default_label` (old setting) are errors |
| Label priority | own labels first, then included files in the order listed, then the files those include. An override keeps the own position |

```yaml
# custom/c48t1_definitions/01_base_labels.yaml
include: [common/PV8450_202405/01_base_labels.yaml]
base_labels:
  REST:                       # same name → replaces the shared REST
    description:     Rest of at least 1 min
    mode:            REST
    time_duration_s: [ 60, 3600*48 ]
```

---

## 4. Condition syntax (labels and items)

A label (and a pattern/segment item with conditions) is a mapping of conditions. **All rows must hold (AND).**
`description:` is free text and is not evaluated – always write one on labels.

| Form | Meaning |
|---|---|
| `column: [low, high]` | range, `low <= x <= high` (limits included). `null` = open side. Low/high may be swapped. Limits may be formulas (§5) |
| `column: value` | equality. Text exactly; numbers as numbers (`5` = `5.0`). Formulas are **not** allowed here |
| `column: A\|B\|C` | any of the values. **Not** a list: a 2-item list is a range |
| `prev.column` / `next.column` | the condition on the previous / next row of the step table (Gap rows included) |
| `prev2.column` / `next3.column` | the row 2 before / 3 after (any number; `prev1` = `prev`) |
| `this.column` | this row (same as `column`) |
| `or.<name>: [ {…}, {…} ]` | OR group: at least one block holds; ANDed with the other rows. Several groups allowed, may be nested |
| `- {…}` `- {…}` (label value is a list) | OR for the whole label: one of the blocks must hold |
| `base_label: X` / `prev.base_label: X` | only in **standard labels** and in **items**; label names or `A\|B`, no ranges (§9) |
| `standard_label: X` / `next.standard_label: X` | only in **items** (§10.2) |

Choosing the OR form:

- only some rows have alternatives → `or.<name>`;
- the whole label has completely different definitions → list of blocks;
- never write all combinations by hand: 2 alternatives × 2 alternatives = two `or.` groups, not four blocks.

```yaml
# OR group: chamber OR cell temperature at std_temp (from std_cycle)
or.temp_check:
  - { T_Chamber_degC_mean: [ std_temp-temp_tol, std_temp+temp_tol ] }
  - { T_Cell_degC_start:   [ std_temp-temp_tol, std_temp+temp_tol ],
      T_Cell_degC_end:     [ std_temp-temp_tol, std_temp+2*temp_tol ] }
```

**Missing values never match:** NaN, `prev` of the first row, `next` of the last row, `prevN`/`nextN` beyond the
table, and a column missing in the step file (logged as a warning once per cell). Use an `or.` alternative if a
sensor may be missing.

**Edges are included:** `[17, 19]` and `[19, 25]` both contain 19; the earlier label wins. For a strict `>` use a
small offset (`[0.001, null]`). Never compare floats with equality; use a range.

---

## 5. Formulas in range limits

| Name | From `samples.yaml` | Meaning |
|---|---|---|
| `cap` | `nominal_capacity` | nominal capacity [Ah] |
| `e_nom` | `nominal_energy` | nominal energy [Wh]; NaN if missing → never matches |
| `vmax` / `vmin` | `max_volt` / `min_volt` | voltage limits [V] |
| `vbc` | `vbc_volt` | VBC voltage [V] |
| `vmax_pulse` / `vmin_pulse` | `max_pulse_volt` / `min_pulse_volt` | pulse voltage limits [V]; NaN if missing → never matches |
| `std_temp` | `std_temperature` | standard temperature [°C], default 25 |
| `temp_tol` | `temp_threshold` | ± temperature tolerance [°C], default 3 |
| `inf` | built in | infinity |
| `this.X`, `prev.X`, `next.X`, `prev2.X`, `next3.X` … | step table | column X of this / a neighbouring row; NaN if there is no such row |
| `"prev['col_%']"` | step table | columns with special characters (also `this[...]`, `next2[...]`); quote the whole formula |

- Functions: `abs(x)`, `min(a, b)`, `max(a, b)`. Operators: `+ - * / ** % //`. Nothing else.
- Write rates and times readably: `cap/3` = C/3, `3*3600` = 3 h, `3600*24*28` = 28 d.
- Prefer relative limits (`cap`, `vmin`, `std_temp`) over fixed numbers, so one definition fits all samples.
- A new formula name needs a code change in `seg/definitions.py` (`formula_names`) → ask the user.

---

## 6. Step-feature columns

Source: `<cell_id>_step_features.csv` from TB_CPA_Evaluate (`eval_version` 4.1). One row per calculated step.
**Column names are not checked when the definition is loaded**; a wrong name only shows up as a warning when a
cell runs, and its condition never matches. Copy names exactly.

> **Not yet checked against a real file header.** When a real header is available, compare it with this section
> and correct it (the owner should paste it in §6.7).

### 6.1 Conventions

| Topic | Convention |
|---|---|
| Sign | charge current / capacity / energy **positive**, discharge **negative**, rest ≈ 0 |
| Time | `time_start_s`, `time_end_s` = Unix seconds; durations in s |
| `mode` | `CHARGE`, `DISCHARGE`, `REST`, `GAP` (step direction) |
| `step_phase` | `REST`, `CC`, `CP`, `CV`, `CC-CV`, `CP-CV`, `OTHER`, `GAP` (detected electrical phase, §6.4) |
| Gap rows | virtual row for a pause > **900 s** between two steps (§6.5) |
| NaN | usually "not applicable" (e.g. `cv_*` without a CV tail); a condition on NaN never matches |

### 6.2 Identity, structure, time

| Column | Unit | Meaning |
|---|---|---|
| `step_id_calc` | – | calculated step id (= `Step_id_calc` in the parquet); Gap rows = previous id + 0.5 |
| `mode` | – | `CHARGE` / `DISCHARGE` / `REST` / `GAP` |
| `cycle_number` | – | cycle from the first row of the step |
| `n_rows` | – | raw rows in the step (Gap = 0) |
| `step_name` | – | first source Step_name (`Charge`, `Discharge`, `Rest`, `Control`, `Gap`) |
| `cycler_stepid_start`, `cycler_stepid_end`, `n_cycler_steps` | – | original cycler Step_id range / count in this step (> 1 e.g. for a combined CC-CV) |
| `row_start`, `row_end` | – | raw rows `iloc[row_start:row_end]` (end exclusive); Gap: equal |
| `time_start_s`, `time_end_s` | s | Unix time of first / last valid sample |
| `time_duration_s` | s | `time_end_s - time_start_s` |
| `time_median_interval_s` | s | typical sampling interval |
| `eval_version` | – | TB_CPA_Evaluate enrichment version (required column) |

### 6.3 Signals, battery quantities, temperatures

| Column | Unit | Meaning |
|---|---|---|
| `Voltage_V_start/_end/_mean` | V | first / last / mean voltage |
| `Current_A_start/_end/_mean` | A | first / last / mean current |
| `Current_A_median` | A | median current – robust direction indicator |
| `Current_A_std` | A | std of current; low = constant current |
| `Capacity_step_Ah_start/_end/_mean`, `Energy_step_Wh_start/_end/_mean` | Ah / Wh | cycler step counters |
| `<signal>_at_<t>s` | | value t s after the step start, `t` = 0.01, 0.1, 1, 2, 10, 18, 30, 60, 180; Voltage also 900, 1800, 3600. NaN if the step is shorter (small end tolerance at 10 / 18 / 180 s) |
| `delta_Capacity_step_Ah`, `delta_Energy_step_Wh` | Ah / Wh | net step capacity / energy (cycler counter reset detected heuristically) |
| `Q_Tot_Cha_calc_start/_end`, `Q_Tot_Dch_calc_start/_end` | Ah | cumulative charged / discharged capacity |
| `E_Tot_Cha_calc_start/_end`, `E_Tot_Dch_calc_start/_end` | Wh | cumulative charged / discharged energy |
| `delta_Q_Tot_Cha_calc`, `delta_Q_Tot_Dch_calc`, `delta_E_Tot_Cha_calc`, `delta_E_Tot_Dch_calc` | Ah / Wh | change vs. the previous step's end (Gap = 0) |
| `FCE_calc_start/_end` | – | full cycle equivalents |
| `Capacity_Ah_start/_end` | Ah | corrected capacity state |
| `SOC_dch_reset_start/_end` | % | `100 · Capacity_Ah / Q_std`; 0 % only at std discharge cut-offs |
| `SOC_PV_start/_end` | % | SOC re-anchored at 0 % (end of each `Q_std` reference discharge) and 100 % (end of charge); may be slightly outside 0–100 |
| `t_08_SOC`, `t_10_SOC`, `t_20_SOC`, `t_80_SOC`, `t_100_SOC` | s | Unix time at which `SOC_PV` first crosses 8 / 10 / 20 / 80 / 100 % in the step (rising or falling, interpolated); NaN if not crossed |
| `Cap_jump_in_step` | bool | unexplained capacity jump in the step |
| `Q_std`, `Q_std_ref`, `E_std` | Ah / bool / Wh | reference capacity, reference-step marker, reference energy |
| `T_Cell_degC_start/_end/_mean` (also `T_Anode_…`, `T_Cathode_…`, `T_cold_…`) | °C | cell / tab temperatures |
| `T_Chamber_degC_start/_end/_mean` | °C | chamber temperature |
| `T_Chamber_degC_unique` | text | chamber set points rounded to 5 °C, e.g. `[25.0]`, `[]` (text: use equality, not ranges) |

### 6.4 Phase detection

| Column | Unit | Meaning |
|---|---|---|
| `step_phase` | – | `REST` (median \|I\| < 0.5 A), `CC`, `CP`, `CV`, `CC-CV`, `CP-CV`, `OTHER`, `GAP`. Signal-based; does not use cycler set points. A CHARGE step may be any of CC, CP, CV, CC-CV, CP-CV, OTHER. CC vs CP: the longer leading run wins |
| `phase_coverage` | 0–1 | share of the step explained by the detected phase(s); REST = 1.0. Not a quality score |
| `cc_duration_s` | s | duration of the leading CC/CP part (also for CP) |
| `cc_current_A` | A | median current of the CC/CP part |
| `cp_power_W` | W | power of a CP part (NaN for CC) |
| `cc_end_V` | V | voltage at the end of the CC/CP part |
| `cc_dQ_Ah`, `cc_dSOC` | Ah / %-points | capacity / SOC change in the CC/CP part (SOC from `SOC_PV`) |
| `cv_duration_s` | s | duration of the CV tail |
| `cv_voltage_V` | V | CV voltage (median of the last 3 samples) |
| `cv_end_current_A` | A | last current of the step (CV cut-off) |
| `cv_dQ_Ah`, `cv_dSOC` | Ah / %-points | capacity / SOC change in the CV tail (SOC from `SOC_PV`) |

`cc_*` are NaN without a CC/CP head, `cv_*` NaN without a CV tail.

### 6.5 Gap rows

Inserted when the pause between two steps is longer than 900 s: `mode = GAP`, `step_phase = GAP`,
`step_id_calc` = previous + 0.5, `n_rows = 0`, `row_start = row_end`, all `delta_*` = 0, cumulative values held.
**A Gap row is a neighbour**: for the step right after a pause, `prev` is the Gap row, not the step before the pause.

### 6.6 Columns added by merge

Only in the merged table (available to standard labels and items; not written to the output):
`orig_pos_start`, `orig_pos_end`, `n_merged`, `n_bridged`, `bridged_s`, `merged_step_ids` (§7.3).

### 6.7 Real header (owner: paste here)

```
<paste the first line of a real <cell_id>_step_features.csv>
```

---

## 7. Settings and merge (`00_settings.yaml`)

```yaml
settings:
  merge:                               # base labels only
    join_adjacent: [ REST ]            # consecutive steps with one of these labels → one row
    bridges:                           # A, BRIDGE, B → one row when A and B have the same mode
      REST_SPIKE:          2           # max. bridges of this label per merged row; null = no limit
      SHORT_CURRENT_SPIKE: 3
```

The only setting is `merge` (no `merge` = nothing merged). Steps without a base label always get `NO_LABEL`;
this is fixed, not a setting.

### 7.1 Why

Cyclers split steps: a rest in two, a rest interrupted by a short current spike, a discharge interrupted by a
short rest. Each half has too little duration or capacity, gets the wrong label, and patterns fail.

### 7.2 How

1. Base labels on the original steps (pass 1). **Only base labels are used by merge**; standard labels in `merge`
   are a load error.
2. `join_adjacent`: consecutive steps with the **same** listed label become one row.
3. `bridges`: a step with a bridge label is dropped when the steps before and after it have the same `mode`; both
   neighbours become one row (`A, spike, B, spike, C` → one row). Above the limit the bridge stays a step and a
   new row starts after it.
4. Base labels again on the merged table (pass 2), then standard labels.

| Pass-1 labels / modes | Result |
|---|---|
| `REST, REST` | one `REST`, durations summed |
| `REST, SHORT_CURRENT_SPIKE, REST` | one rest, spike left out of the sums |
| `DCH_Q, REST_SPIKE, DCH_UMIN` (DISCHARGE both sides) | one discharge, capacity summed; pass 2 labels it `DCH_UMIN` |
| `REST, GAP, REST` | not merged |
| two bridges next to each other | not merged |
| same label twice, not in `join_adjacent` | not merged |

### 7.3 How columns are combined (bridges left out)

| Column | Merged value |
|---|---|
| `*_at_<t>s` | from the first part if it lasts ≥ t s, else NaN |
| `step_id_calc`, `row_start` / `row_end` | first part / last part |
| `t_<xx>_SOC` | earliest of the parts (first crossing) |
| `time_duration_s`, `delta_*` | sum |
| `*_start*` / `*_end*` | first part / last part |
| `*_std` | maximum |
| `*_min` / `*_max` | min / max |
| `*_median`, `*_mean`, `cc_current_A`, `phase_coverage` | duration-weighted mean |
| anything else | first part (warning if values differ) |

Medians and std of merged rows are approximations – fine for labelling, not for KPIs.

### 7.4 Rules

- Bridge labels must be **base labels** and should be strict (short, same mode on both sides). To avoid joining two
  different steps of the same mode, also require the same current on both sides, e.g.
  `next.Current_A_median: [prev.Current_A_median*0.95, prev.Current_A_median*1.05]`.
- After merging a split rest is **one** row: write one `REST` in patterns, never `REST, REST`.
- **A rest next to a pattern's rest merges with it.** If a 30 min rest is followed by another rest, they become one
  longer `REST` and a duration condition like `[29*60, 31*60]` fails.

---

## 8. Base labels (`01_base_labels.yaml`)

### 8.1 Purpose and rules

- Physical type of a step: direction, end criterion, duration class, spikes, gaps. **The same meaning in every
  project.** Usually defined in a shared file and included.
- Exactly one per step; checked in order, **first match wins**; no match → `NO_LABEL`.
- Run twice (original and merged steps): write them so they are right on both (in pass 2 a merged rest has its
  full duration, a merged discharge its full capacity).
- **Cannot use label columns** (`base_label`, `standard_label`, also `prev.` / `next.`).
- Merge uses only base labels, so bridges and `join_adjacent` labels must be base labels.
- Specific before general (e.g. pulses before `DCH_UMIN` / `DCH_Q`).
- Use relative limits; mind the sign; leave no unintended holes between neighbouring ranges and say where ranges
  overlap (earlier wins).

### 8.2 Shared base labels (`common/PV8450_202405/01_base_labels.yaml`, in priority order)

| Label | Matches | Notes |
|---|---|---|
| `PULSE_DCH_TIME` / `PULSE_CHA_TIME` | discharge / charge of 2, 10, 18 or 180 s (±0.1 s; 180 ±1 s) between two rests | no current or temperature check |
| `PULSE_DCH_5PERC` / `PULSE_CHA_5PERC` | pulse ≤ 180 s that moves SOC by 5 % (±0.05) between two rests | uses `SOC_PV_*` |
| `PULSE_DCH_UMIN` / `PULSE_CHA_UMAX` | pulse ≤ 180 s ending at `vmin_pulse` / `vmax_pulse`, ≤ 5 % SOC | needs `min_pulse_volt` / `max_pulse_volt` in the sample |
| `DCH_UMIN` | discharge ending at `vmin` (−0.002 / +0.001 V) between two rests | overlaps `PULSE_DCH_UMIN` only if ≤ 180 s |
| `DCH_Q` | any other discharge between two rests (ends above `vmin`) | |
| `CHA_UMAX` | charge ending at `vmax` (±0.002 V) between two rests | CC and CC-CV alike – refine with a standard label |
| `CHA_Q` | any other charge between two rests | |
| `REST` | rest 1 s … 48 h | in `join_adjacent` |
| `REST_SPIKE` | rest ≤ 1 s between two steps of the same direction | bridge |
| `REST_TRANSITION` | rest ≤ 1 s between charge and discharge | |
| `SHORT_CURRENT_SPIKE` | charge/discharge ≤ 1 s between two rests, \|I\| ≤ cap/50 or ≤ 0.5 A | bridge |
| `CURRENT_SPIKE` | any other charge/discharge ≤ 1 s between two rests | needs attention |
| `STORAGE_28D` / `_56D` / `_84D` / `_112D` | Gap of ~28 / 56 / 84 / 112 days | ranges leave holes between them |
| `SHORT_GAP_1H` | Gap of 300 s … 1 h | |
| `GAP` | any Gap ≥ 900 s not matched above | |

**Important:** all charge, discharge and pulse labels require `prev.mode: REST` and `next.mode: REST`. A step
right after a pause (its `prev` is a Gap row), at the start or end of the file, or directly between a charge and a
discharge gets `NO_LABEL`.

### 8.3 New or changed base label

- Only if the meaning is physical and reusable, or merge needs it. Otherwise use a standard label or an item
  condition (§13).
- To change a shared label for one project only: override it by name in the project's `01_base_labels.yaml`.
- Say where you inserted it in the order and which existing labels it could take steps from.

---

## 9. Standard labels (`02_standard_labels.yaml`)

- Test-procedure meaning of a step on top of its base label: C-rate, phase, temperature, CV cut-off, SOC window.
- At most one per step; checked in order, first match wins; no match → empty (this is normal).
- Run once, on the merged table, after the base labels.
- **May check `base_label`** of this row or a neighbour (`base_label: CHA_UMAX`, `prev.base_label: REST`,
  `next2.base_label: DCH_UMIN|DCH_Q`): names or `A|B` only, no ranges; unknown names are load errors.
- **Cannot check `standard_label`.**
- Not used by merge. A name is either a base label or a standard label, never both.
- Can include shared standard-label files (only `standard_labels:` allowed in them).

```yaml
standard_labels:
  CCCV_STD_CHA_FULL:
    description:  PV 8450 standard charge - C/3 CC-CV to vmax at std_temp
    base_label:   CHA_UMAX                          # build on the base label instead of repeating it
    step_phase:   CC-CV
    cc_current_A: [ cap*0.95/3, cap*1.05/3 ]
    or.temp_check:
      - { T_Chamber_degC_mean: [ std_temp-temp_tol, std_temp+temp_tol ] }
      - { T_Cell_degC_start:   [ std_temp-temp_tol, std_temp+temp_tol ],
          T_Cell_degC_end:     [ std_temp-temp_tol, std_temp+2*temp_tol ] }
```

Always start a standard label with `base_label:` – it keeps the physical part in one place and makes the label
cheap to read.

---

## 10. Patterns (`03_patterns.yaml`)

### 10.1 Syntax

```yaml
patterns:
  rest_pulse: [ REST, PULSE_DCH_TIME, REST ]          # short form
  std_cycle:                                           # long form
    description: PV 8450 standard cycle - discharge, rest, charge, rest
    sequence:
      - base_label:     DCH_UMIN                       # item with conditions (block style, §10.2)
        step_phase:     CC
        phase_coverage: [ 0.99, null ]
        cc_current_A:   [ -cap*1.05/3, -cap*0.95/3 ]
      - { base_label: REST, time_duration_s: [ 29*60, 31*60 ] }
      - CCCV_STD_CHA_FULL                              # plain name
      - { base_label: REST, time_duration_s: [ 29*60, 31*60 ] }
  two_cycles: [ std_cycle*2 ]                          # patterns may use patterns
  pulse_block:
    sequence: [ REST, PULSE_DCH_TIME, REST ]
    skip: [ REST_SPIKE, CURRENT_SPIKE ]                # optional: may sit between two items (§10.5)
```

- Items: label names, other patterns, `NAME*n` (n times), items with conditions. The string form
  `"std_cycle*2 + REST"` also works, but cannot carry conditions.
- Keys of the long form: `description`, `sequence`, `skip`, `overlap`.
- **A plain name matches the base label OR the standard label** of a step. `- X` and `- { label: X }` are identical.
- A pattern may not refer to itself (directly or through others).

### 10.2 Items with conditions

| Key | Meaning |
|---|---|
| `base_label` | the step's base label must be this (`A\|B` = any of) |
| `standard_label` | the step's standard label must be this |
| `label` | base **or** standard label |
| (at least one of the three) | several = all must hold. Only labels, not patterns |
| any other key | a condition as in §4 (ranges, equality, formulas, `prev.` / `next.`, `or.` groups) |
| `repeat` | optional, the item n times in a row (default 1) |

```yaml
- { base_label: REST, time_duration_s: [ 14*60, 16*60 ] }            # REST of 14–16 min
- { base_label: "REST|GAP", time_duration_s: [ 0, 700 ] }            # REST or GAP up to 700 s
- { standard_label: CCCV_STD_CHA_FULL, repeat: 2 }                   # two such steps in a row
- { base_label: CHA_UMAX, standard_label: CCCV_STD_CHA_FULL }        # both must hold
- { base_label: REST, prev.standard_label: CCCV_STD_CHA_FULL }       # a rest right after a full charge
```

- Conditions are evaluated on the merged table; `prev.` / `next.` are neighbouring **rows**, not neighbouring items.
- An item with an `or.` group or several lines must be written in **block style** (`- key: value` lines). A
  `- {…}` list inside `{ }` is invalid YAML.
- Missing values never match (§4).
- `{ base_label: REST, repeat: 2 }` can never match: two neighbouring rests are one row after merging.

### 10.3 How patterns are matched

Left to right over the merged table. Where the whole sequence fits, the match is recorded and the search
continues **after its last step**: matches of one pattern never overlap (unless `overlap: true`, §10.6). Different patterns are searched
independently and may overlap (`std_cycle` inside `two_cycles`). Every pattern is reported, whether a segment
uses it or not. With `skip` (§10.5) the steps of a match do not have to be directly adjacent.

### 10.4 Design rules

- Make a pattern for a **repeated building block** (a cycle, a pulse block) or something worth reporting on its own.
  A sequence used once inside one segment can be written directly in the segment.
- Keep patterns short and physical; put the test-level structure (how many repeats, variants) in segments.
- Put a duration / temperature condition on an item if only this pattern needs it; if several patterns need the same
  refined step, make a standard label.
- One `REST` where the cycler may have split the rest (merge joins it).

### 10.5 `skip` – steps allowed between items

`skip: [ LABEL, ... ]` lists labels (base **or** standard, no patterns, no conditions) that may lie between two
items of the pattern, any number of times.

- Only **between** items: a match never starts or ends on a skipped step.
- **The item wins:** if a step fits the next item, it is taken as that item, even if its label is also in `skip`.
  No backtracking, so `skip: [REST]` next to a `REST` item can take the wrong rest – avoid listing a label that is
  also an item next to it.
- A nested pattern keeps its own `skip` inside itself; the outer pattern's `skip` applies between its elements
  (`two_cycles` with `skip: [REST]` allows a rest between the two `std_cycle`, not inside them).
- The same rules apply when the pattern is used in a segment (§11).
- Skipped steps are inside the match range (they get the pattern tag in the parquet).
- `skip` vs merge `bridges` (§7): a bridge is removed for **all** labelling and levels; `skip` only relaxes this one
  pattern. Prefer `bridges` for spikes that should never matter, `skip` for steps that are fine in one test only.
- Keep `skip` narrow: every label added makes unrelated sequences match. Adding `NO_LABEL` makes the pattern
  tolerant to unknown steps – say so when you do it.

### 10.6 `overlap` – matches of one name may share steps

`overlap: true` (default `false`) makes the search try **every** start position, also inside the previous match,
instead of continuing after it.

```
steps:          A  B  A  B  A        pattern [ A, B, A ]
overlap: false  #0 = 0–2             (search goes on at step 3: B A does not fit)
overlap: true   #0 = 0–2, #1 = 2–4   (step 2 is in both)
```

- Use it for repeating sequences whose matches share a step (A‑B‑A‑B‑A). Sequences that cannot overlap with
  themselves (`std_cycle`) give the same result either way.
- Allowed on patterns, segments and chains; each name decides for itself. Skip rules (§10.5) are unchanged.
- **Segments:** at each start the variants are still tried in order and the first that fits wins. With variants
  `4_CYC: [std_cycle*4]`, `3_CYC: [std_cycle*3]` and `overlap: true`, four cycles give `4_CYC` at cycle 1 **and**
  `3_CYC` at cycle 2 – usually not wanted. Leave it off unless repeats really share steps.
- **Chains:** a chain may start at every match of its first segment, also inside the previous chain match. The
  segments **within** one chain still may not overlap (each next segment starts after the previous one ends).
- Instances are numbered in start order; a step carries the tags of all matches that cover it.

---

## 11. Segments (`04_segments.yaml`)

```yaml
segments:
  CAP_CHECK:
    description: Capacity check - 3 standard cycles, sometimes 2
    variants:                              # tried in this order at every position
      CAP_CHECK_3: [ std_cycle*3 ]
      CAP_CHECK_2: [ std_cycle*2 ]
  PULSE_BLOCK: [ rest_pulse ]              # short form: one variant, named like the segment
  RPT:
    variants:
      RPT_01: [ std_cycle*3, CC_CHA_C3, REST, pulse_block*4 ]
    skip: [ REST_SPIKE ]                   # optional: may sit between two parts
```

- A variant is a list of patterns and labels (`NAME*n` allowed); label items may carry conditions (§10.2).
  Patterns are expanded into their labels and conditions; the whole variant is matched as one sequence (the
  pattern matches of §10 are not used).
- Segments cannot contain other segments.
- `skip` (optional, one list for all variants): labels that may lie between two **parts**, rules as in §10.5. Inside
  a pattern part the pattern's own `skip` applies. Skipped steps are inside the `(whole)` range but in no part.
- **How matched:** left to right; at each position the variants are tried **in the order written**; the first that
  fits is recorded, then the search continues after it. No backtracking. One cell can contain `CAP_CHECK_3` in one
  place and `CAP_CHECK_2` in another.
- **List the longest / most complete variant first.** If `CAP_CHECK_2` came first, it would always win, and the
  third cycle would be left over.
- Consequence: five cycles in a row = `CAP_CHECK_3` + `CAP_CHECK_2`. If that must not happen, add a boundary
  (e.g. a leading or trailing rest item with a duration condition).
- Matches of one segment never overlap (unless `overlap: true`, §10.6); different segments may overlap (filter by
  `name` in the output).
- Keys: `description`, `variants`, `skip`, `overlap`.
- Output: one `(whole)` row per match plus one row per part (`std_cycle*3` = parts 0, 1, 2).
- Name variants `<SEGMENT>_<n>` or by content (`CAP_CHECK_3`), so the output tells which one matched.

---

## 12. Chains (`05_chains.yaml`)

```yaml
chains:
  CAP_STORAGE_CAP:
    description: Capacity check, ~28 d storage, capacity check
    variants:
      CH_01: [ CAP_CHECK, CAP_CHECK ]            # segments only; NAME*n allowed (CAP_CHECK*2)
    skip: [ REST, GAP, SHORT_GAP_1H, STORAGE_28D ]      # labels allowed between two segments
    skip_pairs:                                  # optional: replaces `skip` for one pair
      CAP_CHECK>CAP_CHECK: [ REST, STORAGE_28D ]
```

How a chain is matched:

1. Segment matches in time order; a variant can start at any match of its first segment.
2. Each following segment = the **first** match of that segment that starts after the previous one ends.
3. Every step between them must have a label (base **or** standard) from `skip` (or from `skip_pairs` for that
   pair). Empty or missing `skip` = the segments must touch. If one step does not fit, the variant fails at this
   start; a later match of the same segment is **not** tried.
4. Variants are tried in order; the first that completes is recorded and the search continues after it (no overlaps
   within one chain name, unless `overlap: true`, §10.6).

Rules:

- No conditions in chains; `skip` takes label names only (not patterns), as in patterns and segments (§10.5).
  The old keys `between` / `between_pairs` are errors (renamed).
- `skip_pairs` keys are `SEGMENT_A>SEGMENT_B`, both segments of this chain.
- Keys: `description`, `variants`, `skip`, `skip_pairs`, `overlap`.
- Think about everything that may sit between two segments: rests, Gap rows (`GAP`, `SHORT_GAP_1H`, `STORAGE_*`),
  unmerged spikes (`REST_SPIKE`, `CURRENT_SPIKE`), and steps with `NO_LABEL`. Adding `NO_LABEL` makes the chain
  tolerant to unknown steps – say so when you do it.
- Too narrow `skip` → the chain is never found; too wide → unrelated segments are chained.

---

## 13. Which level for what

| Need | Use |
|---|---|
| Physical step type, same everywhere, or needed by merge (spikes, rests) | **base label** (shared file) |
| Project-specific version of a shared base label | override by name in `01_base_labels.yaml` |
| Refined step used in **several** patterns/segments (C-rate, phase, temperature) | **standard label** with `base_label:` |
| Condition needed in **one** place only (length of one rest) | **item condition** in the pattern/segment |
| Repeated building block (cycle, pulse block) | **pattern** |
| A test with a fixed structure, maybe with variants | **segment** |
| Short extra steps that may sit inside one pattern / segment only | **`skip`** on that pattern / segment |
| Several tests in order with something allowed between them | **chain** |

---

## 14. Naming

| Kind | Style | Examples |
|---|---|---|
| Base / standard labels | `UPPER_SNAKE`, what the step is | `DCH_UMIN`, `PULSE_CHA_TIME`, `STORAGE_28D`, `CCCV_STD_CHA_FULL` |
| Patterns | `lower_snake` | `std_cycle`, `rest_pulse` |
| Segments | `UPPER_SNAKE` | `CAP_CHECK`, `RPT` |
| Segment variants | `<SEGMENT>_<n or content>` | `CAP_CHECK_3`, `RPT_01` |
| Chains | `UPPER_SNAKE`, segments in order | `CAP_STORAGE_CAP` |
| Chain variants | `CH_<nn>` | `CH_01` |
| `or.` groups | `or.<what is checked>` | `or.temp_check`, `or.time_check` |

Label words used so far: `DCH` / `CHA` direction, `UMIN` / `UMAX` ends at a voltage limit, `Q` ends on capacity,
`PULSE`, `REST`, `SPIKE`, `GAP`, `STORAGE_<n>D`, `CCCV` / `CC` phase, `STD` standard procedure, `FULL` full SOC range.
Names are case-sensitive and must be unique across all levels.

---

## 15. Workflow

1. **Clarify** (ask; do not assume): definition folder and samples; physical meaning (mode, C-rate, end criterion,
   temperature, duration, what comes before/after); tolerances; base vs. standard label vs. item condition; shared or
   project file.
2. **Reuse**: search existing labels, patterns, segments (§8.2 and the definition files).
3. **Draft**: show the YAML and a short table: name, what it matches, why each limit.
4. **Place**: label order (specific first; say which labels it could take steps from); variant order (longest first).
5. **Validate** (§16) and fix every problem.
6. **Test on one cell** (§16) and tell the user what to look at.
7. **List assumptions** (tolerances, column meaning, sign) for the user to confirm.

---

## 16. Validate and test

Run in the folder with `run_segmentation.py`. Replace the sample name.

```powershell
python -c "from seg import read_samples, load_definition; s = read_samples()['C48T1_B3']; d = load_definition(s['definition'], s); print('OK', len(d['base_labels']), 'base,', len(d['standard_labels']), 'standard,', len(d['patterns']), 'patterns,', len(d['segments']), 'segments,', len(d['chains']), 'chains')"
```

- It reports **all** problems at once. Fix every one.
- Column names are not checked here (§6). Compare every column you used with §6.

Test on one cell – the user sets in `run_segmentation.py`:
`SAMPLES = ["<sample>"]`, `CELL_IDS = ["<cell>"]`, `SKIP_RERUN = False`, `EXPORT_PLOT = True`,
then runs `python run_segmentation.py`. Check:

- console / debug log (`<base_path>/06_Logs/debug_logs/segmentation_debug_<host>.log`): missing-column warnings, failures;
- `<cell_id>_segments.parquet` (§16.1): `base_label`, `standard_label`, `merge_group`, `bridged`; share of
  `NO_LABEL`; which steps got the new label; whether an earlier label now takes steps from another (priority);
  `pattern` / `segment` / `chain` tags, or `detection_ranges(labeled)` for one row per detection;
- `<cell_id>_segments_plot.html`: step colours (`BASE / STANDARD`) and detected patterns / segments / chains.

### 16.1 Reading `<cell_id>_segments.parquet`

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

A changed definition reruns its cells automatically (definition hash). After a **code** change bump
`SEG_V2_VERSION` in `seg/run.py`.

---

## 17. Worked example: plain words → all levels

> "A capacity check is three standard cycles at 25 °C: C/3 CC discharge to vmin, 30 min rest, C/3 CC-CV charge to
> vmax, 30 min rest. Sometimes only two cycles. Between two capacity checks the cell is stored about 28 days."

**Questions to ask first** (example answers): definition `custom/c48t1_definitions`? yes. Tolerances: current ±5 %,
rest 29–31 min, temperature `std_temp ± temp_tol`? yes. Is the charge needed elsewhere? yes → standard label.

| Step | Decision |
|---|---|
| Base labels | reuse `DCH_UMIN`, `CHA_UMAX`, `REST`, `STORAGE_28D`, `GAP`, `SHORT_GAP_1H` – nothing new |
| Standard label | `CCCV_STD_CHA_FULL` (C/3 CC-CV charge at `std_temp`), because several patterns use it (§9) |
| Pattern | `std_cycle`: discharge with item conditions (only used here), rest, standard charge, rest (§10.1) |
| Segment | `CAP_CHECK` with variants `CAP_CHECK_3` before `CAP_CHECK_2` (§11) |
| Chain | `CAP_STORAGE_CAP` = `CAP_CHECK, CAP_CHECK`; skip: rests and gaps (§12) |

YAML: the standard label in §9, the pattern `std_cycle` in §10.1 (with the `or.temp_check` group of §4 on the
discharge), the segment in §11, the chain in §12.

Result on a test cell with 3 cycles, a 28-day Gap, a 10 min rest and 2 cycles:

```
level    name             variant      steps
pattern  std_cycle                     1–4, 5–8, 9–12, 15–18, 19–22
segment  CAP_CHECK        CAP_CHECK_3  1–12
segment  CAP_CHECK        CAP_CHECK_2  15–22
chain    CAP_STORAGE_CAP  CH_01        1–22        (skip: STORAGE_28D, REST)
```

Pitfalls this example would hit:

- If the first discharge after storage directly follows the Gap row, it gets `NO_LABEL` (`DCH_UMIN` needs
  `prev.mode: REST`, §8.2) and the second check is not found.
- If another rest directly follows the last 30 min rest (e.g. a rest at the start of the next test), the two
  rests merge (§7.4) and the last `std_cycle` fails its 29–31 min condition.

---

## 18. Checklists

**Every change**
- [ ] Asked about everything unclear; assumptions listed
- [ ] Load check (§16) prints `OK`
- [ ] Names unique across all levels; renames applied everywhere (patterns, segments, chains, `skip`, merge)
- [ ] Only columns from §6; signs correct (discharge negative); relative limits where possible

**Base label**
- [ ] `description`; position in the order checked; overlaps / holes with neighbours stated
- [ ] Correct on original and merged steps; no label columns used
- [ ] Shared file changed → affected definitions named; otherwise override in the project file

**Standard label**
- [ ] Starts with `base_label:`; does not check `standard_label`; not used in merge
- [ ] Really used in more than one place (else item condition)

**Pattern**
- [ ] One `REST` where rests may be split; no `repeat` on `join_adjacent` labels
- [ ] Multi-line items in block style; duration limits survive merging
- [ ] `skip` only if needed, narrow, and no label that is also an item next to it
- [ ] `overlap: true` only for repeats that share steps; on segments, check that shorter variants are not reported inside longer ones

**Segment**
- [ ] Variants longest / most complete first; behaviour for longer sequences understood

**Chain**
- [ ] `skip` covers rests, gaps, spikes that may occur; `NO_LABEL` only on purpose
- [ ] `skip_pairs` keys are segments of this chain

---

## 19. Troubleshooting

| Symptom | Likely cause |
|---|---|
| `include … not found` | path not relative to `definitions/` |
| `… defined in A and in B` | same name in two included files / twice in own files |
| `a 0N_ file may only contain …` | section in the wrong numbered file |
| `included from …, so it may only contain …` | shared file holds a section its parent may not have |
| `name 'X' is used as base_label and as standard_label` | one name in two sections |
| `'labels:' was split …` / `default_label is no longer a setting` | old layout; rename / remove |
| `'NO_LABEL' is reserved` | label named `NO_LABEL` |
| `… not allowed here (base labels: no label columns …)` | base label checks a label, or standard label checks `standard_label` |
| `… are not base_labels` / `… are not standard_labels` | wrong name or wrong kind in `base_label:` / `standard_label:` |
| `item … needs 'label:', 'base_label:' or 'standard_label:'` | item without a label key |
| `… is not a base label (merge runs on base labels only)` | standard label in `merge` |
| `unknown name '…'` (formula) | typo or a name not in §5 |
| `unknown name '…'` (pattern / segment / chain) | label or pattern missing or renamed |
| YAML error "expected the node content, but found '-'" | `- {…}` list inside `{ }` → block style |
| warning `no column(s) [...]` | column not in the step file; condition never matches |
| label never matches, no warning | NaN, wrong sign, `prev`/`next` at the table end or a Gap row, too tight limits |
| wrong label wins | a more general label is earlier in the order |
| many `NO_LABEL` | holes between ranges, tight tolerances, steps not between two rests (§8.2) |
| standard label never set | its `base_label:` does not match, or its limits |
| a split step not merged (e.g. half discharges `DCH_Q`) | the spike did not get a bridge label in pass 1, or the bridge limit was reached (§7) |
| two different steps merged | bridge label too loose (only checks `mode`); add a current condition (§7.4) |
| merged row has NaN in `*_at_<t>s` | the first part is shorter than t s (§7.3) |
| `settings: unknown key(s) ['collapse']` | old setting; use `merge` |
| `skip label '…' is not defined` / `skip must be a list` | typo, pattern name, or an item with conditions in `skip` |
| `'between' was renamed to 'skip'` | old chain key; rename `between` / `between_pairs` to `skip` / `skip_pairs` |
| `overlap must be true or false` | `overlap:` with another value (`yes`, `1`, text) |
| same name found twice on shared steps / short variant inside a long one | `overlap: true` (§10.6) |
| pattern / segment matches unrelated steps | `skip` too wide (e.g. `NO_LABEL`, `REST`) |
| pattern not found | an unexpected step in between (add its label to `skip`, §10.5); a step has another label than expected; a rest merged with a neighbouring rest; item condition on merged values |
| segment found with the shorter variant | variant order (longest first) |
| chain not found | a step between the segments not in `skip`; the next segment match starts too early or overlaps |

---

## 20. YAML pitfalls and layout

- Quote formulas with `[ ]`: `"prev['col_%']*2"`. Quote `on`, `off`, `yes`, `no`.
- `null` (not `None`) for an open side. 2-space indentation, no tabs.
- Quote text that contains `: ` inside `{ }`; quote `"A|B"` inside `{ }` if in doubt.
- `- {…}` lists cannot be nested inside `{ }` → block style.
- Layout: values aligned in a column, a short comment for every non-obvious limit, `description:` on every label,
  block style for `or.` alternatives.
