"""
definitions.py
--------------
Read and check one definition folder.
    definition = load_definition("custom/c48t1_definitions", sample_config)
A definition folder (any depth below definitions/, e.g. definitions/custom/c48t1_definitions/) holds
numbered YAML files, one per level:
    00_settings.yaml          settings:         merge
    01_base_labels.yaml       base_labels:      step-feature conditions per base label (labelled first;
                                                usually includes a shared common/... file and overrides by name)
    02_standard_labels.yaml   standard_labels:  step-feature conditions per standard label (labelled second,
                                                may use the base_label column: base_label: DCH_UMIN)
    03_patterns.yaml          patterns:         label sequences (items may carry conditions)
    04_segments.yaml          segments:         tests built from patterns + labels, with variants
    05_chains.yaml            chains:           ordered segments
A numbered file may only contain its own section (plus `include:`); files without a number
may contain any section. An included file may only contain the section(s) of the file that includes it
(e.g. files included from 01_base_labels.yaml only base_labels:).
How to write definitions: docs/definitions_guideline.md. `include: [common/PV8450_202405/Base_labels.yaml]` adds the items of another file
(path relative to the definitions/ folder) as if they were written here.
All problems are collected and raised together as one DefinitionError, so a typo never
silently changes a result.
"""
from __future__ import annotations
import ast
import copy
import hashlib
import json
import logging
import re
from pathlib import Path
import numpy as np
import yaml
logger = logging.getLogger(__name__)
DEFINITIONS_ROOT = Path(__file__).resolve().parents[1] / "definitions"
SECTIONS = ("base_labels", "standard_labels", "patterns", "segments", "chains")
LABEL_SECTIONS = ("base_labels", "standard_labels")
FILE_KEYS = {"include", "settings", *SECTIONS}
FILE_NUMBER_SECTION = {"00": ("settings",), "01": ("base_labels",), "02": ("standard_labels",),
                       "03": ("patterns",), "04": ("segments",), "05": ("chains",)}
LABEL_COLUMN = {"base_labels": "base_label", "standard_labels": "standard_label"}
# Base label of a step that fits no base label. Fixed, not configurable; reserved (cannot be defined as
# a label) but usable in patterns, segments and `skip` lists. No standard label = '' (empty).
NO_LABEL = "NO_LABEL"
SETTINGS_DEFAULT = {"merge": {}}
MERGE_KEYS = {"join_adjacent", "bridges"}
PATTERN_KEYS = {"description", "sequence", "skip", "overlap"}
SEGMENT_KEYS = {"description", "variants", "skip", "overlap"}
CHAIN_KEYS = {"description", "variants", "skip", "skip_pairs", "overlap"}
RENAMED_CHAIN_KEYS = {"between": "skip", "between_pairs": "skip_pairs"}
NEIGHBOUR_NAME = re.compile(r"^(?:this|(prev|next)([1-9]\d*)?)$")
def neighbour_shift(name) -> int | None:
    """Row shift for a neighbour name: 'this' → 0, 'prev' / 'prev1' → 1, 'prev2' → 2,
    'next' → -1, 'next3' → -3 (pandas .shift() sign); None if `name` is not a neighbour name."""
    match = NEIGHBOUR_NAME.match(str(name))
    if not match:
        return None
    direction, steps = match.groups()
    if direction is None:
        return 0
    return int(steps or 1) * (1 if direction == "prev" else -1)
def is_neighbour(name) -> bool:
    return neighbour_shift(name) is not None
FORMULA_FUNCTIONS = {"abs": np.abs, "min": np.minimum, "max": np.maximum}
FORMULA_ARG_COUNT = {"abs": 1, "min": 2, "max": 2}
_TERM = re.compile(r"^\s*([^\s*]+)\s*(?:\*\s*(\d+))?\s*$")
class DefinitionError(ValueError):
    """Raised by load_definition; the message lists every problem found in the definition."""
class _StrictLoader(yaml.SafeLoader):
    pass
def _mapping_without_duplicates(loader, node, deep=False):
    seen_keys = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen_keys:
            raise DefinitionError(f"{node.start_mark.name}, line {key_node.start_mark.line + 1}: "
                                  f"'{key}' is defined twice")
        seen_keys.add(key)
    return loader.construct_mapping(node, deep)
_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping_without_duplicates)
def read_yaml(path: Path | str) -> dict:
    """Read one YAML file; duplicate keys raise DefinitionError.
    Parameters
    ----------
    path : YAML file
    Returns
    -------
    dict with the file content ({} for an empty file)
    """
    path = Path(path)
    with open(path, encoding="utf-8") as f:
        content = yaml.load(f, Loader=_StrictLoader) or {}
    if not isinstance(content, dict):
        raise DefinitionError(f"{path}: top level must be a mapping (labels:, patterns:, ...)")
    return content
def formula_names(sample_config: dict) -> dict:
    """Scalar names usable in formulas, taken from one sample's entry in samples.yaml.
    Parameters
    ----------
    sample_config : needs nominal_capacity, max_volt, min_volt, vbc_volt;
                    optional std_temperature (25), temp_threshold (3), nominal_energy,
                    min_pulse_volt, max_pulse_volt
    Returns
    -------
    {"cap", "vmax", "vmin", "vbc", "std_temp", "temp_tol", "e_nom", "inf", "vmin_pulse", "vmax_pulse"} → float
    (e_nom, vmin_pulse, vmax_pulse are NaN if missing in the sample → conditions using them never match)
    """
    return dict(cap=sample_config["nominal_capacity"], vmax=sample_config["max_volt"],
                vmin=sample_config["min_volt"], vbc=sample_config["vbc_volt"],
                std_temp=sample_config.get("std_temperature", 25),
                temp_tol=sample_config.get("temp_threshold", 3),
                e_nom=sample_config.get("nominal_energy", np.nan), inf=np.inf,
                vmin_pulse=sample_config.get("min_pulse_volt", np.nan),
                vmax_pulse=sample_config.get("max_pulse_volt", np.nan),
                )
def check_formula(formula: str, allowed_names: set) -> tuple[list[str], set]:
    """Check a formula against a whitelist (numbers, + - * / ** % //, allowed names,
    this.<column> / prev.<column> / next.<column>, prevN / nextN (prev2.X, next3.X),
    prev['column'], abs(), min(a, b), max(a, b)).
    Parameters
    ----------
    formula       : e.g. "cap*0.95/3" or "prev.Current_A_median*1.5"
    allowed_names : scalar names, e.g. set(formula_names(sample_config))
    Returns
    -------
    (problems, neighbour_columns) — problems is empty when the formula is fine;
    neighbour_columns = columns used via this / prev / next / prevN / nextN
    """
    try:
        tree = ast.parse(str(formula), mode="eval")
    except SyntaxError:
        return [f"formula '{formula}' has a syntax error"], set()
    problems, neighbour_columns = [], set()
    allowed_operators = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv,
                         ast.USub, ast.UAdd)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Load, *allowed_operators)):
            continue
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float, str)):
                problems.append(f"formula '{formula}': constant {node.value!r} not allowed")
        elif isinstance(node, ast.Name):
            if node.id not in allowed_names and not is_neighbour(node.id) and node.id not in FORMULA_FUNCTIONS:
                problems.append(f"formula '{formula}': unknown name '{node.id}' "
                                f"(allowed: {', '.join(sorted(allowed_names))}, this.X, prev.X, next.X, "
                                f"prev2.X, next3.X, ..., abs, min, max)")
        elif isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and is_neighbour(node.value.id):
                neighbour_columns.add(node.attr)
            else:
                problems.append(f"formula '{formula}': only this / prev / next / prevN / nextN .<column> may use '.'")
        elif isinstance(node, ast.Subscript):
            if (isinstance(node.value, ast.Name) and is_neighbour(node.value.id)
                    and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)):
                neighbour_columns.add(node.slice.value)
            else:
                problems.append(f"formula '{formula}': only this / prev / next / prevN / nextN ['column'] may use [ ]")
        elif isinstance(node, ast.Call):
            if not (isinstance(node.func, ast.Name) and node.func.id in FORMULA_FUNCTIONS) or node.keywords:
                problems.append(f"formula '{formula}': only abs(), min(a, b), max(a, b) may be called")
            elif len(node.args) != FORMULA_ARG_COUNT[node.func.id]:
                problems.append(f"formula '{formula}': {node.func.id}() needs exactly "
                                f"{FORMULA_ARG_COUNT[node.func.id]} argument(s), got {len(node.args)}")
        else:
            problems.append(f"formula '{formula}': '{type(node).__name__}' not allowed")
    return problems, neighbour_columns
def _read_definition_file(path: Path, collected: dict, already_read: set, problems: list,
                          is_project_file: bool, definitions_root: Path,
                          allowed_sections: tuple | None = None, included_from: str = "") -> list[tuple]:
    """Add one file's items to `collected`; returns the files it includes as (path, allowed_sections, name of
    the including file), read later.
    A project file may replace an included item of the same name; any other duplicate is a problem.
    Section rules:
      numbered file (01_base_labels.yaml)  → only its own section (FILE_NUMBER_SECTION)
      included file                        → only the sections allowed in the file that includes it, e.g.
                                             a file included from 01_base_labels.yaml may only hold base_labels:
                                             (also for files included further down)
      unnumbered project file              → any section
    Example
    -------
        01_base_labels.yaml: include: [common/PV8450_202405/Base_labels.yaml]
        Base_labels.yaml holds standard_labels:  → problem "... may only contain base_labels: ..."
    """
    path = path.resolve()
    if path in already_read:
        return []
    already_read.add(path)
    try:
        content = read_yaml(path)
    except DefinitionError as exc:
        problems.append(str(exc)); return []
    except (OSError, yaml.YAMLError) as exc:
        problems.append(f"{path}: {exc}"); return []
    if "labels" in content:
        problems.append(f"{path.name}: 'labels:' was split into 'base_labels:' (01_base_labels.yaml) and "
                        f"'standard_labels:' (02_standard_labels.yaml); rename it")
    if unknown := set(content) - FILE_KEYS - {"labels"}:
        problems.append(f"{path.name}: unknown top-level key(s) {sorted(unknown)} (allowed: {sorted(FILE_KEYS)})")
    file_number = path.name[:2] if path.name[:2].isdigit() and path.name[2:3] == "_" else None
    if allowed_sections is not None:
        if wrong := sorted(set(content) - {*allowed_sections, "include", "labels"}):
            problems.append(f"{path.name}: included from {included_from}, so it may only contain "
                            f"{' / '.join(e + ':' for e in allowed_sections)} (found {wrong})")
    elif is_project_file and file_number is not None:
        expected = FILE_NUMBER_SECTION.get(file_number)
        if expected is None:
            problems.append(f"{path.name}: unknown file number {file_number} "
                            f"(use {', '.join(f'{n}_{s[0]}' for n, s in FILE_NUMBER_SECTION.items())})")
        elif wrong := sorted(set(content) - {*expected, "include", "labels"}):
            problems.append(f"{path.name}: a {file_number}_ file may only contain "
                            f"{' / '.join(e + ':' for e in expected)} (found {wrong}); "
                            f"move them to the file with their number")
        else:
            allowed_sections = expected
    for section in (*SECTIONS, "settings"):
        if allowed_sections is not None and section not in allowed_sections:
            continue                                     # reported above
        items = content.get(section) or {}
        if not isinstance(items, dict):
            problems.append(f"{path.name}: '{section}' must be a mapping of names"); continue
        for item_name, item_value in items.items():
            item_name = str(item_name)
            if item_name in collected[section]:
                first_file, first_is_project = collected["_source"][section][item_name]
                if is_project_file or not first_is_project:
                    kind = "setting" if section == "settings" else section[:-1]
                    problems.append(f"{kind} '{item_name}' is defined in {first_file.name} and in {path.name}")
                continue
            collected[section][item_name] = item_value
            collected["_source"][section][item_name] = (path, is_project_file)
    includes = content.get("include") or []
    found = []
    for include in [includes] if isinstance(includes, str) else includes:
        include_path = Path(definitions_root) / include
        if include_path.is_file():
            found.append((include_path, allowed_sections, path.name))
        else:
            problems.append(f"{path.name}: include '{include}' not found ({include_path}); "
                            f"paths are relative to the definitions folder, e.g. common/PV8450_202405/Base_labels.yaml")
    return found
def _expand_sequence(items, is_known, where: str, problems: list, parse_item=None) -> list[str]:
    """Expand NAME*n and the string form into a flat list of names.
    ['std_cycle*3', 'CC_CHA_C3'] (or 'std_cycle*3 + CC_CHA_C3') → ['std_cycle', 'std_cycle', 'std_cycle', 'CC_CHA_C3']
    A {label: ..., <conditions>} item is handed to parse_item, which returns item keys (see _parse_item);
    without parse_item (chains) such an item is a problem."""
    if isinstance(items, str):
        items = items.split("+")
    if not isinstance(items, list) or not items:
        problems.append(f"{where}: must be a non-empty list"); return []
    names = []
    for item in items:
        if isinstance(item, dict):
            if parse_item is None:
                problems.append(f"{where}: conditions on items are only allowed in patterns and segments");
                continue
            names += parse_item(item, where);
            continue
        match = _TERM.match(str(item))
        if not match:
            problems.append(f"{where}: cannot read '{item}' (use NAME or NAME*n)"); continue
        name, repeat = match.group(1), int(match.group(2) or 1)
        if not is_known(name):
            problems.append(f"{where}: unknown name '{name}'"); continue
        names += [name] * repeat
    return names
def _parse_equality(value):
    """'Gap' → 'Gap';  'A|B' → ['A', 'B'];  numbers stay numbers ('5' → 5.0)."""
    if isinstance(value, (int, float)):
        return value
    def as_number_if_possible(text):
        try:
            return float(text)
        except ValueError:
            return text
    values = [as_number_if_possible(v.strip()) for v in str(value).split("|")]
    return values if len(values) > 1 else values[0]
def _for_hash(obj):
    """JSON-safe copy for hashing: tuple keys → 'a>b', sets sorted, item order kept."""
    if isinstance(obj, dict):
        return [[(">".join(k) if isinstance(k, tuple) else str(k)), _for_hash(v)] for k, v in obj.items()]
    if isinstance(obj, (set, frozenset)):
        return sorted(map(str, obj))
    if isinstance(obj, (list, tuple)):
        return [_for_hash(x) for x in obj]
    return obj if isinstance(obj, (int, float, str, type(None))) else str(obj)
def _parse_block(raw_block, where: str, allowed_names: set, problems: list) -> list:
    """Parse one block {column: condition, ...} into [(column, neighbour, condition), ...].
    neighbour = None | "this" | "prev" | "next" | "prev2" | "next3" | ... (see neighbour_shift); condition = ("range", low, high) | ("equal", value | [values]).
    'or.<name>: [{...}, {...}]' = OR group; each item is a block (AND inside). It is stored as
    ("or.<name>", "or", ("any", [block, ...])). 'description' keys are ignored."""
    conditions = []
    for column, condition in raw_block.items():
        column = str(column)
        if column == "description":
            continue
        prefix, _, rest = column.partition(".")
        if prefix == "or" and rest:
            if not isinstance(condition, list) or not condition or \
                    not all(isinstance(item, dict) and item for item in condition):
                problems.append(f"{where}, {column}: must be a list of blocks  - {{...}}  - {{...}}"); continue
            group = [_parse_block(item, f"{where}, {column}", allowed_names, problems) for item in condition]
            conditions.append((column, "or", ("any", [g for g in group if g])))
            continue
        neighbour, base_column = (prefix, rest) if is_neighbour(prefix) and rest else (None, column)
        if isinstance(condition, list):
            if len(condition) != 2:
                problems.append(f"{where}, {column}: a range needs exactly [low, high] "
                                f"(use 'A|B' for 'any of')"); continue
            for limit in condition:
                if isinstance(limit, str):
                    formula_problems, _ = check_formula(limit, allowed_names)
                    problems += [f"{where}, {column}: {p}" for p in formula_problems]
                elif limit is not None and not isinstance(limit, (int, float)):
                    problems.append(f"{where}, {column}: limit {limit!r} is not a number or formula")
            conditions.append((base_column, neighbour, ("range", condition[0], condition[1])))
        elif condition is None or isinstance(condition, (dict, bool)):
            problems.append(f"{where}, {column}: condition must be [low, high] or a value")
        else:
            conditions.append((base_column, neighbour, ("equal", _parse_equality(condition))))
    return conditions
def check_label_columns(block: list, where: str, label_names: dict, allowed: set, problems: list) -> None:
    """Check conditions on the label columns (base_label / standard_label, also prev.base_label, ...).
    Parameters
    ----------
    block       : parsed block from _parse_block (or. groups are checked too)
    where       : text for the problem messages
    label_names : {"base_label": set of base label names, "standard_label": set of standard label names}
    allowed     : label columns this block may use, e.g. {"base_label"} inside a standard label
    problems    : list the problems are appended to
    Example
    -------
        standard label CCCV_CHA:  base_label: CHA_UMAX   → fine
        base label REST:         base_label: REST       → problem (base labels cannot see labels)
    """
    for column, neighbour, condition in block:
        if condition[0] == "any":
            for sub_block in condition[1]:
                check_label_columns(sub_block, where, label_names, allowed, problems)
            continue
        if column not in label_names:
            continue
        shown = f"{neighbour}.{column}" if neighbour else column
        if column not in allowed:
            problems.append(f"{where}, {shown}: not allowed here "
                            f"(base labels: no label columns; standard labels: only base_label)")
        elif condition[0] != "equal":
            problems.append(f"{where}, {shown}: use a label name or 'A|B', not a range")
        else:
            values = condition[1] if isinstance(condition[1], list) else [condition[1]]
            if unknown := [str(v) for v in values if str(v) not in label_names[column]]:
                problems.append(f"{where}, {shown}: {unknown} are not {column}s")
ITEM_LABEL_KEYS = ("label", "base_label", "standard_label")
def _parse_item(item: dict, label_names: dict, where: str, allowed_names: set, problems: list,
                item_conditions: dict) -> list[str]:
    """Pattern / segment item with conditions, e.g.
        {base_label: DCH_UMIN, step_phase: CC, repeat: 1}
        {standard_label: CCCV_STD_CHA_FULL}
        {label: REST, time_duration_s: [840, 960]}            label = base OR standard label
    Registers the item in item_conditions and returns its key, `repeat` times.
    Key = "<label keys and conditions as json>". At least one of label / base_label / standard_label
    is needed; several of them must all hold. A plain {label: X} (one label, no conditions) → ['X'] * repeat.
    Parameters
    ----------
    label_names : {"label": base | standard | default, "base_label": base | default, "standard_label": standard}
    """
    raw = {str(k): v for k, v in item.items()}
    repeat = raw.pop("repeat", 1)
    label_keys = {key: raw.pop(key) for key in ITEM_LABEL_KEYS if key in raw}
    if not label_keys:
        problems.append(f"{where}: item {item} needs 'label:', 'base_label:' or 'standard_label:'"); return []
    checks = []
    for key, value in label_keys.items():
        names = [v.strip() for v in str(value).split("|")]
        if unknown := [name for name in names if name not in label_names[key]]:
            kind = "labels" if key == "label" else f"{key}s"
            problems.append(f"{where}: {unknown} are not {kind} (only labels can have conditions)"); return []
        checks.append((None if key == "label" else key, names))
    if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat < 1:
        problems.append(f"{where}: repeat must be a whole number >= 1"); return []
    if not raw and len(checks) == 1 and checks[0][0] is None and len(checks[0][1]) == 1:
        return [checks[0][1][0]] * repeat
    display = " & ".join("|".join(names) for _, names in checks)
    block = _parse_block(raw, f"{where}, item {display}", allowed_names, problems)
    check_label_columns(block, f"{where}, item {display}", {k: label_names[k] for k in LABEL_COLUMN.values()},
                        set(LABEL_COLUMN.values()), problems)
    key = json.dumps(_for_hash({**label_keys, **raw}), default=str)
    item_conditions[key] = {"label_checks": checks, "block": block, "display": display}
    return [key] * repeat
def load_definition(definition_name: str, sample_config: dict,
                    definitions_root: Path | str = DEFINITIONS_ROOT) -> dict:
    """Read, check and resolve one definition folder for one sample.
    Parameters
    ----------
    definition_name  : folder below definitions_root, subfolders allowed ("custom/c48t1_definitions")
    sample_config    : the sample's entry in samples.yaml (gives cap, vmax, … for the formulas)
    definitions_root : default <repo>/definitions
    Returns
    -------
    dict with
      name       : definition_name
      base_labels    : {label: [block, ...]} in priority order (first match wins); descriptions are dropped.
      standard_labels : same for the standard labels (labelled after the base labels, may use base_label)
                   block = [(column, neighbour, condition)], neighbour = None | "this" | "prevN" | "nextN" | "or",
                   condition = ("range", low, high), ("equal", value | [values])
                                 or ("any", [block, ...])  for an or.<name> group (neighbour "or")
      patterns   : {pattern: {"description", "labels": [token, ...], "gaps": [set, ...], "skip": set,
                              "overlap": bool}}
                   nested patterns expanded; token = label name (base or standard) or item key (see item_conditions);
                   gaps[k] = labels that may be skipped between token k and k+1 (the `skip` of the innermost
                   pattern containing both tokens)
      segments   : {segment: {"description", "variants": {variant: [part, ...]}, "skip": set, "overlap": bool}}
                   part = {"name", "kind": "pattern" | "label", "labels": [token, ...], "gaps": [set, ...]};
                   skip = labels that may be skipped between two parts;
                   overlap = True: matches of this name may share steps (default False)
      chains     : {chain: {"description", "variants": {variant: [segment, ...]},
                            "skip": set, "skip_pairs": {(segment_a, segment_b): set}, "overlap": bool}}
      settings   : {"merge": {"join_adjacent": set of labels, "bridges": {label: max per merged row | None}}}
      item_conditions : {item key: {"label_checks": [(column, [label, ...]), ...], "block": block,
                                    "display": "REST|GAP"}}; column = None (base or standard label),
                                    "base_label" or "standard_label"
                   for pattern / segment items with conditions
      formula_names : scalars for the formulas (from sample_config)
      hash       : md5 of everything above except formula_names (for skip/rerun)
    Raises
    ------
    DefinitionError listing every problem (unknown names, typos in keys, formula errors,
    duplicate names, malformed ranges, sections in the wrong numbered file, ...)
    Example
    -------
        definition = load_definition("custom/c48t1_definitions", read_samples()["C48T1_B3"])
        list(definition["base_labels"])   # ['PULSE_DCH_TIME', 'PULSE_CHA_TIME', ...]
    """
    folder = Path(definitions_root) / definition_name
    if not folder.is_dir():
        raise DefinitionError(f"Definition folder not found: {folder}")
    project_files = sorted(folder.glob("*.yaml")) + sorted(folder.glob("*.yml"))
    if not project_files:
        raise DefinitionError(f"No .yaml files in {folder}")
    problems: list[str] = []
    collected = {section: {} for section in (*SECTIONS, "settings")}
    collected["_source"] = {section: {} for section in (*SECTIONS, "settings")}
    already_read: set = set()
    pending = [inc for f in project_files
               for inc in _read_definition_file(f, collected, already_read, problems, is_project_file=True,
                                                    definitions_root=definitions_root)]
    while pending:
        pending = [inc for f, allowed, parent in pending
                   for inc in _read_definition_file(f, collected, already_read, problems, is_project_file=False,
                                                    definitions_root=definitions_root,
                                                    allowed_sections=allowed, included_from=parent)]
    logger.debug(f"definition {definition_name}: read {len(already_read)} file(s)")
    try:
        names_for_formulas = formula_names(sample_config)
    except KeyError as exc:
        raise DefinitionError(f"Sample config misses {exc} (needs nominal_capacity, max_volt, min_volt, vbc_volt)")
    allowed_names = set(names_for_formulas)
    settings = dict(SETTINGS_DEFAULT)
    if "default_label" in collected["settings"]:
        problems.append(f"settings: default_label is no longer a setting (a step without a base label always gets '{NO_LABEL}'); "
                        f"remove it")
    if unknown := set(collected["settings"]) - set(SETTINGS_DEFAULT) - {"default_label"}:
        problems.append(f"settings: unknown key(s) {sorted(unknown)} (allowed: {sorted(SETTINGS_DEFAULT)})")
    settings.update({k: v for k, v in collected["settings"].items() if k in SETTINGS_DEFAULT})
    for i, level_a in enumerate(SECTIONS):
        for level_b in SECTIONS[i + 1:]:
            for name in sorted(set(collected[level_a]) & set(collected[level_b])):
                problems.append(f"name '{name}' is used as {level_a[:-1]} and as {level_b[:-1]}")
    if NO_LABEL in collected["base_labels"] or NO_LABEL in collected["standard_labels"]:
        problems.append(f"'{NO_LABEL}' is reserved (base label of steps that fit no base label); "
                        f"do not define it as a label")
    base_names = set(collected["base_labels"]) | {NO_LABEL}
    standard_names = set(collected["standard_labels"])
    label_column_names = {"base_label": base_names, "standard_label": standard_names}
    usable_label_columns = {"base_labels": set(), "standard_labels": {"base_label"}}
    compiled_labels = {}
    for section in LABEL_SECTIONS:
        compiled_labels[section] = {}
        for label_name, label_value in collected[section].items():
            raw_blocks = label_value if isinstance(label_value, list) else [label_value]
            blocks = []
            for block_number, raw_block in enumerate(raw_blocks, start=1):
                where = f"{section[:-1]} {label_name}" + (f" (block {block_number})" if len(raw_blocks) > 1 else "")
                if not isinstance(raw_block, dict) or not raw_block:
                    problems.append(f"{where}: must be 'column: condition' lines"); continue
                conditions = _parse_block(raw_block, where, allowed_names, problems)
                check_label_columns(conditions, where, label_column_names, usable_label_columns[section], problems)
                if conditions:
                    blocks.append(conditions)
            if blocks:
                compiled_labels[section][label_name] = blocks
            else:
                problems.append(f"{section[:-1]} {label_name}: has no conditions")
    known_labels = base_names | standard_names
    merge = settings["merge"] or {}
    item_conditions: dict = {}
    item_label_names = {"label": known_labels, **label_column_names}
    def parse_item(item, where):
        return _parse_item(item, item_label_names, where, allowed_names, problems, item_conditions)
    if not isinstance(merge, dict):
        problems.append("settings: merge must be a mapping (join_adjacent:, bridges:)"); merge = {}
    if unknown := set(merge) - MERGE_KEYS:
        problems.append(f"settings merge: unknown key(s) {sorted(unknown)} (allowed: {sorted(MERGE_KEYS)})")
    join_adjacent = merge.get("join_adjacent") or []
    if not isinstance(join_adjacent, (list, str)):
        problems.append("settings merge join_adjacent: must be a label or a list of labels"); join_adjacent = []
    join_adjacent = {join_adjacent} if isinstance(join_adjacent, str) else set(map(str, join_adjacent))
    bridges = merge.get("bridges") or {}
    if isinstance(bridges, (list, str)):
        bridges = {b: None for b in ([bridges] if isinstance(bridges, str) else bridges)}
    if not isinstance(bridges, dict):
        problems.append("settings merge bridges: must be a mapping {LABEL: limit} or a list of labels"); bridges = {}
    parsed_bridges = {}
    for bridge, limit in bridges.items():
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            problems.append(f"settings merge bridges {bridge}: limit must be a whole number >= 1 or null"); continue
        parsed_bridges[str(bridge)] = limit
    for label_name in sorted((join_adjacent | set(parsed_bridges)) - set(collected["base_labels"])):
        problems.append(f"settings merge: '{label_name}' is not a base label (merge runs on base labels only)")
    for label_name in sorted(join_adjacent & set(parsed_bridges)):
        problems.append(f"settings merge: '{label_name}' cannot be in join_adjacent and bridges")
    settings["merge"] = {"join_adjacent": join_adjacent, "bridges": parsed_bridges}
    pattern_values = {}
    for pattern_name, pattern_value in collected["patterns"].items():
        if isinstance(pattern_value, (list, str)):
            pattern_value = {"sequence": pattern_value}
        if not isinstance(pattern_value, dict):
            problems.append(f"pattern {pattern_name}: must be a list or have 'sequence:'")
            pattern_value = {"sequence": []}
        if unknown := set(pattern_value) - PATTERN_KEYS:
            problems.append(f"pattern {pattern_name}: unknown key(s) {sorted(unknown)} (allowed: {sorted(PATTERN_KEYS)})")
        if "sequence" not in pattern_value:
            problems.append(f"pattern {pattern_name}: needs 'sequence:'")
        pattern_values[pattern_name] = pattern_value
    def skip_set(value, where):
        """`skip:` list → set of label names (base or standard)."""
        value = [value] if isinstance(value, str) else value
        if value is None:
            return set()
        if not isinstance(value, list):
            problems.append(f"{where}: skip must be a list of label names"); return set()
        for label_name in value:
            if label_name not in known_labels:
                problems.append(f"{where}: skip label '{label_name}' is not defined")
        return set(map(str, value))
    def overlap_flag(value, where):
        """`overlap:` → bool; missing = False."""
        if value is None:
            return False
        if not isinstance(value, bool):
            problems.append(f"{where}: overlap must be true or false"); return False
        return value
    pattern_skips = {name: skip_set(value.get("skip"), f"pattern {name}") for name, value in pattern_values.items()}
    pattern_labels: dict[str, list] = {}
    pattern_gaps: dict[str, list] = {}
    def is_label_or_pattern(name):
        return name in known_labels or name in collected["patterns"]
    def resolve_pattern(pattern_name, path=()):
        """Labels of a pattern with nested patterns expanded, and the skip set of every gap between them."""
        if pattern_name in pattern_labels:
            return pattern_labels[pattern_name]
        if pattern_name in path:
            problems.append(f"pattern {pattern_name}: refers to itself ({' > '.join(path + (pattern_name,))})")
            return []
        names = _expand_sequence(pattern_values[pattern_name].get("sequence"), is_label_or_pattern,
                                 f"pattern {pattern_name}", problems, parse_item)
        resolved, gaps = [], []
        for name in names:
            if name in collected["patterns"]:
                labels, inner_gaps = resolve_pattern(name, path + (pattern_name,)), pattern_gaps.get(name, [])
            else:
                labels, inner_gaps = [name], []
            if not labels:
                continue
            if resolved:
                gaps.append(pattern_skips[pattern_name])      # between two elements: this pattern's skip
            resolved += labels
            gaps += inner_gaps                                # inside a nested pattern: its own skip
        pattern_labels[pattern_name], pattern_gaps[pattern_name] = resolved, gaps
        return resolved
    patterns = {}
    for pattern_name, pattern_value in pattern_values.items():
        patterns[pattern_name] = {"description": pattern_value.get("description", ""),
                                  "labels": resolve_pattern(pattern_name),
                                  "gaps": pattern_gaps.get(pattern_name, []),
                                  "skip": pattern_skips[pattern_name],
                                  "overlap": overlap_flag(pattern_value.get("overlap"), f"pattern {pattern_name}")}
    segments = {}
    for segment_name, segment_value in collected["segments"].items():
        if isinstance(segment_value, (list, str)):
            segment_value = {"variants": {segment_name: segment_value}}
        if not isinstance(segment_value, dict):
            problems.append(f"segment {segment_name}: must be a list or have 'variants:'"); continue
        if unknown := set(segment_value) - SEGMENT_KEYS:
            problems.append(f"segment {segment_name}: unknown key(s) {sorted(unknown)} (allowed: {sorted(SEGMENT_KEYS)})")
        variants = segment_value.get("variants")
        if isinstance(variants, (list, str)):
            variants = {segment_name: variants}
        if not isinstance(variants, dict) or not variants:
            problems.append(f"segment {segment_name}: needs 'variants:'"); continue
        resolved_variants = {}
        for variant_name, items in variants.items():
            names = _expand_sequence(items, is_label_or_pattern, f"segment {segment_name} / {variant_name}",
                                     problems, parse_item)
            resolved_variants[str(variant_name)] = [
                {"name": item_conditions[name]["display"] if name in item_conditions else name,
                 "kind": "pattern" if name in collected["patterns"] else "label",
                 "labels": pattern_labels.get(name, []) if name in collected["patterns"] else [name],
                 "gaps": pattern_gaps.get(name, []) if name in collected["patterns"] else []}
                for name in names]
        segments[segment_name] = {"description": segment_value.get("description", ""),
                                  "variants": resolved_variants,
                                  "skip": skip_set(segment_value.get("skip"), f"segment {segment_name}"),
                                  "overlap": overlap_flag(segment_value.get("overlap"), f"segment {segment_name}")}
    chains = {}
    for chain_name, chain_value in collected["chains"].items():
        if not isinstance(chain_value, dict):
            problems.append(f"chain {chain_name}: must have 'variants:' (and optional 'skip:')"); continue
        for old_key in sorted(set(chain_value) & set(RENAMED_CHAIN_KEYS)):
            problems.append(f"chain {chain_name}: '{old_key}' was renamed to '{RENAMED_CHAIN_KEYS[old_key]}'")
        if unknown := set(chain_value) - CHAIN_KEYS - set(RENAMED_CHAIN_KEYS):
            problems.append(f"chain {chain_name}: unknown key(s) {sorted(unknown)} (allowed: {sorted(CHAIN_KEYS)})")
        variants = chain_value.get("variants")
        if isinstance(variants, (list, str)):
            variants = {chain_name: variants}
        if not isinstance(variants, dict) or not variants:
            problems.append(f"chain {chain_name}: needs 'variants:'"); continue
        resolved_variants = {}
        for variant_name, items in variants.items():
            resolved_variants[str(variant_name)] = _expand_sequence(
                items, lambda name: name in collected["segments"], f"chain {chain_name} / {variant_name}", problems)
        segments_in_chain = {s for seq in resolved_variants.values() for s in seq}
        def label_set(value, where):
            value = [value] if isinstance(value, str) else (value or [])
            for label_name in value:
                if label_name not in known_labels:
                    problems.append(f"{where}: label '{label_name}' is not defined")
            return set(value)
        skip = label_set(chain_value.get("skip"), f"chain {chain_name} skip")
        skip_pairs = {}
        for pair, pair_labels in (chain_value.get("skip_pairs") or {}).items():
            segment_a, _, segment_b = str(pair).partition(">")
            segment_a, segment_b = segment_a.strip(), segment_b.strip()
            if not segment_b or segment_a not in segments_in_chain or segment_b not in segments_in_chain:
                problems.append(f"chain {chain_name} skip_pairs '{pair}': use 'SEGMENT_A>SEGMENT_B' "
                                f"with segments of this chain ({sorted(segments_in_chain)})")
            skip_pairs[(segment_a, segment_b)] = label_set(pair_labels, f"chain {chain_name} skip_pairs {pair}")
        chains[chain_name] = {"description": chain_value.get("description", ""), "variants": resolved_variants,
                              "skip": skip, "skip_pairs": skip_pairs,
                              "overlap": overlap_flag(chain_value.get("overlap"), f"chain {chain_name}")}
    if problems:
        raise DefinitionError(f"Definition '{definition_name}' has {len(problems)} problem(s):\n  - "
                              + "\n  - ".join(problems))
    definition = {"name": definition_name, **compiled_labels, "patterns": patterns, "segments": segments,
                  "chains": chains, "settings": settings, "item_conditions": item_conditions,
                  "formula_names": names_for_formulas}
    definition["hash"] = hashlib.md5(json.dumps(
        _for_hash({k: v for k, v in definition.items() if k != "formula_names"})).encode()).hexdigest()
    logger.debug(f"definition {definition_name}: {len(compiled_labels['base_labels'])} base labels, "
                 f"{len(compiled_labels['standard_labels'])} standard labels, {len(patterns)} patterns, "
                 f"{len(segments)} segments, {len(chains)} chains")
    return copy.deepcopy(definition)
