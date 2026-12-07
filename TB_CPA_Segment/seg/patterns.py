"""
patterns.py
-----------
Find patterns: fixed label sequences (std_cycle = CC_CHA_C3, REST, CC_DCH_C3, REST).
A plain name fits a step if it is the step's base_label or its standard_label.
    pattern_rows = find_patterns(labeled_steps, definition)
Steps with a label in the pattern's `skip` list may lie between two of its items.
Every pattern is searched on its own. Matches of one pattern never overlap each other
(unless the pattern has `overlap: true`); matches of different patterns may overlap. Items with conditions are checked with
item_condition_masks (labeling.py) on the same table.
`match_variants` is shared with segments.py.
"""
from __future__ import annotations
import logging
import pandas as pd
from .labeling import item_condition_masks, step_label_sets
logger = logging.getLogger(__name__)
def match_variants(labels: list, variants: dict, item_masks: dict | None = None,
                   skip: set | frozenset = frozenset(), overlap: bool = False) -> list[dict]:
    """Search the label sequence left to right; at each position try the variants in order,
    keep the first that fits and continue after it (matches never overlap), or with overlap=True
    at the step after its start (matches may share steps).
    Parameters
    ----------
    labels     : per step a label or a tuple of labels, e.g. step_label_sets(labeled_steps)
                 = [('REST',), ('CHA_UMAX', 'CCCV_STD_CHA_FULL'), ...]; a plain token fits if it is one of them
    variants   : {variant: [part, ...]}, part = {"name", "kind", "labels": [token, ...], "gaps": [set, ...]}
                 (as in definition["segments"][name]["variants"]); gaps[k] = labels that may be skipped
                 between token k and k+1 of the part (optional, default none)
    item_masks : {item key: bool array} for items with conditions (item_condition_masks);
                 a token without a mask is compared with the label
    skip       : labels that may be skipped between two parts
    overlap    : True = try every start position, also inside the previous match
    Skipping: between two tokens any number of steps whose base or standard label is in that gap's
    skip set are passed over. A match never starts or ends on a skipped step. If a step fits the
    next token, the token is taken (it is not skipped); there is no backtracking.
    Returns
    -------
    One dict per match: {"variant", "step_pos_start", "step_pos_end",
                         "parts": [(part_index, name, kind, pos_start, pos_end), ...]}
    positions are rows of the table the labels come from, end inclusive. Skipped steps lie inside
    the match but in no part.
    Example
    -------
        match_variants(["A", "B", "A", "B"], {"v": [{"name": "A", "kind": "label", "labels": ["A"]},
                                                    {"name": "B", "kind": "label", "labels": ["B"]}]})
        → 2 matches: step_pos 0–1 and 2–3
        match_variants(["A", "S", "B"], {"v": [...same...]}, skip={"S"})   → 1 match: step_pos 0–2
        pattern A, B, A on ["A", "B", "A", "B", "A"]: 1 match (0–2); overlap=True → 0–2 and 2–4
    """
    item_masks = item_masks or {}
    labels = [step if isinstance(step, (tuple, list, set, frozenset)) else (step,) for step in labels]
    n = len(labels)
    def token_fits(token, position):
        mask = item_masks.get(token)
        return bool(mask[position]) if mask is not None else token in labels[position]
    def compile_variant(parts):
        """Flat tokens, skip set before every token (none before the first) and part of every token."""
        tokens, skips, owner = [], [], []
        for part_index, part in enumerate(parts):
            gaps = part.get("gaps") or [()] * max(len(part["labels"]) - 1, 0)
            for k, token in enumerate(part["labels"]):
                skips.append(frozenset() if not tokens else frozenset(skip if k == 0 else gaps[k - 1]))
                tokens.append(token)
                owner.append(part_index)
        return tokens, skips, owner
    def fit(compiled, i):
        """Position of every token for a match starting at i, or None."""
        tokens, skips, _ = compiled
        if not tokens:
            return None
        positions, position = [], i
        for token, skip_labels in zip(tokens, skips):
            while position < n and not token_fits(token, position) and skip_labels                     and any(label in skip_labels for label in labels[position]) and positions:
                position += 1
            if position >= n or not token_fits(token, position):
                return None
            positions.append(position)
            position += 1
        return positions
    compiled_variants = {variant: compile_variant(parts) for variant, parts in variants.items()}
    matches, i = [], 0
    while i < n:
        for variant, compiled in compiled_variants.items():
            positions = fit(compiled, i)
            if positions is not None:
                owner = compiled[2]
                parts = []
                for part_index, part in enumerate(variants[variant]):
                    own = [p for p, o in zip(positions, owner) if o == part_index]
                    if own:
                        parts.append((part_index, part["name"], part["kind"], own[0], own[-1]))
                matches.append({"variant": variant, "step_pos_start": positions[0],
                                "step_pos_end": positions[-1], "parts": parts})
                i = positions[0] + 1 if overlap else positions[-1] + 1
                break
        else:
            i += 1
    return matches
def find_patterns(labeled_steps: pd.DataFrame, definition: dict, item_masks: dict | None = None) -> list[dict]:
    """Find all instances of every pattern of the definition.
    Parameters
    ----------
    labeled_steps : merged step table with 'base_label' and 'standard_label' (see segment_cell)
    definition    : result of load_definition (uses 'patterns', 'item_conditions')
    item_masks    : result of item_condition_masks for labeled_steps; None = computed here
    Returns
    -------
    One dict per instance: {level="pattern", name, variant="", instance, part="(whole)",
    part_index=-1, part_kind="pattern", step_pos_start, step_pos_end}
    Positions are rows of `labeled_steps` (the merged table), end inclusive.
    Example
    -------
        rows = find_patterns(labeled_steps, definition)
        pd.DataFrame(rows).groupby("name").size()
    """
    labels = step_label_sets(labeled_steps)
    if item_masks is None:
        item_masks = item_condition_masks(labeled_steps, definition)
    rows = []
    for pattern_name, pattern in definition["patterns"].items():
        matches = match_variants(labels, {pattern_name: [{"name": pattern_name, "kind": "pattern",
                                                          "labels": pattern["labels"],
                                                          "gaps": pattern.get("gaps", [])}]}, item_masks,
                                 overlap=pattern.get("overlap", False))
        rows += [dict(level="pattern", name=pattern_name, variant="", instance=instance, part="(whole)",
                      part_index=-1, part_kind="pattern",
                      step_pos_start=m["step_pos_start"], step_pos_end=m["step_pos_end"])
                 for instance, m in enumerate(matches)]
        logger.debug(f"pattern {pattern_name}: {len(matches)} instance(s)")
    return rows
