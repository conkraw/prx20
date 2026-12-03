"""Resident-weighted summaries and percentiles for this app's saved residency.

The caller supplies the complete local cohort after applying date and form
filters. Resident display selections must be applied to the returned detail
tables, never to the reference cohort used here. No archive data is changed.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from functools import lru_cache
import math
from statistics import mean, stdev

import pandas as pd

import epa_appd as appd
from epa_pgy import as_date, pgy_label, pgy_number


UNKNOWN_PGY = "PGY not set"
TIE_ABSOLUTE_TOLERANCE = 1e-12
SUMMARY_COLUMNS = [
    "EPA", "Residents", "Evaluations", "Mean", "SD", "Mean ± SD",
    "P10", "P25", "P50", "P75", "P90",
]
PGY_SUMMARY_COLUMNS = ["EPA", "PGY", *SUMMARY_COLUMNS[1:]]
RESIDENT_COLUMNS = [
    "resident_key", "Resident", "EPA", "PGY at assessments", "Average",
    "Evaluations", "Site mean", "Site SD", "Site residents", "Site percentile",
]
PGY_RESIDENT_COLUMNS = [
    "resident_key", "Resident", "EPA", "PGY", "Average", "Evaluations",
    "PGY mean", "PGY SD", "PGY residents", "PGY percentile",
]
EVALUATION_COLUMNS = [
    "resident_key", "Resident", "EPA", "PGY", "Evaluation average",
    "Scored questions", "Evaluation ID", "Date completed", "Session date", "Form",
]


def _finite(value) -> bool:
    try:
        return value is not None and not isinstance(value, bool) and math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _pgy_sort(label: str) -> tuple:
    number = pgy_number(label)
    return (number is None, number or 0)


def percentile_rank(values: list[float], score: float) -> float | None:
    """Empirical midpoint percentile, with a shared rank for tied raw scores.

    The reference group includes the resident being described. Two or more
    residents are required. Negligible floating point differences within 1e-12
    are treated as ties. Scores are never rounded to their display precision.
    """
    sample = sorted(float(value) for value in values if _finite(value))
    if len(sample) < 2 or not _finite(score):
        return None
    return _rank_from_sorted(sample, float(score))


def _rank_from_sorted(sample: list[float], score: float) -> float | None:
    if len(sample) < 2:
        return None
    left = bisect_left(sample, float(score) - TIE_ABSOLUTE_TOLERANCE)
    right = bisect_right(sample, float(score) + TIE_ABSOLUTE_TOLERANCE)
    return 100.0 * (left + 0.5 * (right - left)) / len(sample)


def _percentile_cutoff(sample: list[float], probability: float) -> float | None:
    """Inclusive linear interpolation at (N - 1) times the probability."""
    if not sample:
        return None
    if len(sample) == 1:
        return sample[0] if probability == 0.5 else None
    position = (len(sample) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    fraction = position - lower
    return sample[lower] + fraction * (sample[upper] - sample[lower])


def _summary(epa: str, residents: list[dict]) -> dict:
    sample = sorted(row["Average"] for row in residents)
    average = mean(sample) if sample else None
    sd = stdev(sample) if len(sample) >= 2 else None
    display = "" if average is None else f"{average:.2f} ± {sd:.2f}" if sd is not None else f"{average:.2f} ± N/A"
    return {
        "EPA": epa, "Residents": len(sample),
        "Evaluations": sum(row["Evaluations"] for row in residents),
        "Mean": average, "SD": sd, "Mean ± SD": display,
        **{f"P{percent}": _percentile_cutoff(sample, percent / 100.0)
           for percent in (10, 25, 50, 75, 90)},
    }


def _form_labels(state: dict, cohort_rows: pd.DataFrame) -> dict[str, str]:
    ids = list(dict.fromkeys(cohort_rows["form_id"].tolist())) if not cohort_rows.empty else []
    names = {fid: str(state.get("forms", {}).get(fid, {}).get("name") or fid) for fid in ids}
    counts = Counter(names.values())
    labels = {fid: f"{name} ({fid.removeprefix('form_')[:8]})" if counts[name] > 1 else name
              for fid, name in names.items()}
    # A short hash is for display only. If it collides, retain the full form ID
    # so distinct forms can never acquire the same statistical grouping label.
    duplicates = Counter(labels.values())
    for fid, label in list(labels.items()):
        if duplicates[label] > 1:
            labels[fid] = f"{names[fid]} ({fid})"
    if len(set(labels.values())) != len(labels):
        labels = {fid: f"{index + 1}. {names[fid]} ({fid})" for index, fid in enumerate(sorted(ids))}
    return labels


def build_site_statistics(state: dict, cohort_rows: pd.DataFrame, date_basis: str = "session_date",
                          *, scored_rows: pd.DataFrame | None = None,
                          summary_kind: str = "mapped") -> dict:
    """Calculate local EPA summaries from raw means with equal resident weight.

    Each resident contributes one score per EPA to the overall summary. For
    class summaries, evaluations are separated by their historical assessment
    PGY before calculating each resident's score. A resident may therefore
    appear in two PGY groups while still counting once in the overall group.

    Missing PGYs remain in overall results and in a separate descriptive group.
    That group has no PGY percentile because an unknown PGY is not a class.
    """
    if summary_kind not in {"mapped", "forms"}:
        raise ValueError("Choose mapped EPA statistics or evaluation-form statistics.")
    if date_basis not in {"session_date", "completed_at"}:
        raise ValueError("Choose session_date or completed_at as the date basis.")

    warnings = []
    records = state.get("evaluations", {})
    selected_ids = set(cohort_rows["record_id"]) if not cohort_rows.empty else set()
    names = appd.residents_in(state)
    evaluation_rows = []

    @lru_cache(maxsize=None)
    def historical_pgy(resident_key, completed_at):
        number, _ = appd.resolve_pgy(state, resident_key, as_date(completed_at))
        return pgy_label(number) or UNKNOWN_PGY

    def evaluation_row(rid, epa, average, questions, form_name):
        record = records[rid]
        key = record["resident_key"]
        return {
            "resident_key": key, "Resident": names.get(key, record["resident"]),
            "EPA": epa, "PGY": historical_pgy(key, record.get("completed_at")),
            "Evaluation average": float(average), "Scored questions": int(questions),
            "Evaluation ID": rid, "Date completed": record.get("completed_at"),
            "Session date": record.get("session_date"), "Form": form_name,
        }

    if summary_kind == "mapped":
        epa_labels = list(appd.EPA_COLUMNS)
        if selected_ids:
            draft = appd.dashboard_mapped_draft(state, cohort_rows, date_basis, scored_rows=scored_rows)
            warnings.extend(message for message in draft.get("warnings", [])
                            if "latest assessment date is outside the reporting year" not in message)
            for row in draft["evaluation_scores"]:
                rid = row["Evaluation ID"]
                if rid in selected_ids and rid in records and _finite(row.get("Evaluation average")):
                    evaluation_rows.append(evaluation_row(
                        rid, row["APPD EPA"], row["Evaluation average"],
                        row["Scored questions"], row["Form"],
                    ))
    else:
        labels = _form_labels(state, cohort_rows)
        epa_labels = sorted(labels.values(), key=str.casefold)
        if not cohort_rows.empty:
            source = cohort_rows.drop_duplicates(["record_id", "form_id", "question_id"])
            source = source.loc[source["record_id"].isin(records)]
            valid = (source["included"].astype(bool) & source["status"].eq("scored")
                     & source["score"].map(_finite))
            for (rid, fid), group in source.loc[valid].groupby(["record_id", "form_id"], sort=False):
                evaluation_rows.append(evaluation_row(
                    rid, labels[fid], mean(float(value) for value in group["score"]),
                    len(group), state["forms"][fid]["name"],
                ))

    if not cohort_rows.empty:
        needs_review = cohort_rows.loc[
            cohort_rows["included"].astype(bool) & cohort_rows["status"].isin(["unmapped", "unconfirmed"])
        ].drop_duplicates(["record_id", "form_id", "question_id"])
        if not needs_review.empty:
            warnings.append(f"{len(needs_review)} selected responses need scoring review and do not contribute to these statistics.")
        invalid = cohort_rows.loc[cohort_rows["status"].eq("scored") & ~cohort_rows["score"].map(_finite)]
        if not invalid.empty:
            warnings.append(f"{len(invalid)} selected responses have no finite numeric score and do not contribute to these statistics.")
    if summary_kind == "forms" and state.get("conflicts"):
        warnings.append(f"{len(state['conflicts'])} upload conflicts remain in Review. Pending alternatives are not used.")

    order = {label: i for i, label in enumerate(epa_labels)}
    evaluation_rows.sort(key=lambda row: (
        order[row["EPA"]], row["Resident"].casefold(), row["resident_key"],
        str(row["Date completed"] or ""), row["Evaluation ID"],
    ))
    # The mapped draft and form grouping each yield one row per evaluation and
    # competency. Guard the reporting boundary against accidental duplicate rows.
    unique = {(row["resident_key"], row["EPA"], row["Evaluation ID"]): row for row in evaluation_rows}
    evaluation_rows = list(unique.values())
    resident_groups, pgy_groups = defaultdict(list), defaultdict(list)
    for row in evaluation_rows:
        resident_groups[(row["resident_key"], row["EPA"])].append(row)
        pgy_groups[(row["resident_key"], row["EPA"], row["PGY"])].append(row)

    resident_rows = []
    for (key, epa), evaluations in resident_groups.items():
        pgys = sorted({row["PGY"] for row in evaluations}, key=_pgy_sort)
        resident_rows.append({
            "resident_key": key, "Resident": evaluations[0]["Resident"], "EPA": epa,
            "PGY at assessments": " / ".join(pgys),
            "Average": mean(row["Evaluation average"] for row in evaluations),
            "Evaluations": len(evaluations),
        })
    pgy_resident_rows = []
    for (key, epa, pgy), evaluations in pgy_groups.items():
        pgy_resident_rows.append({
            "resident_key": key, "Resident": evaluations[0]["Resident"], "EPA": epa, "PGY": pgy,
            "Average": mean(row["Evaluation average"] for row in evaluations),
            "Evaluations": len(evaluations),
        })

    by_epa, by_epa_pgy = defaultdict(list), defaultdict(list)
    for row in resident_rows:
        by_epa[row["EPA"]].append(row)
    for row in pgy_resident_rows:
        by_epa_pgy[(row["EPA"], row["PGY"])].append(row)
    overall = [_summary(epa, by_epa[epa]) for epa in epa_labels]
    pgy_summaries = [dict(_summary(epa, rows), PGY=pgy)
                     for (epa, pgy), rows in sorted(by_epa_pgy.items(),
                         key=lambda item: (order[item[0][0]], _pgy_sort(item[0][1])))]
    for row in pgy_summaries:
        if row["PGY"] == UNKNOWN_PGY:
            row.update({column: None for column in ("P10", "P25", "P75", "P90")})
    summary_lookup = {row["EPA"]: row for row in overall}
    pgy_lookup = {(row["EPA"], row["PGY"]): row for row in pgy_summaries}
    sorted_site_samples = {epa: sorted(row["Average"] for row in group) for epa, group in by_epa.items()}
    sorted_pgy_samples = {key: sorted(row["Average"] for row in group) for key, group in by_epa_pgy.items()}
    for row in resident_rows:
        summary = summary_lookup[row["EPA"]]
        row.update({
            "Site mean": summary["Mean"], "Site SD": summary["SD"],
            "Site residents": summary["Residents"],
            "Site percentile": _rank_from_sorted(sorted_site_samples[row["EPA"]], row["Average"]),
        })
    for row in pgy_resident_rows:
        group = (row["EPA"], row["PGY"])
        summary = pgy_lookup[group]
        row.update({
            "PGY mean": summary["Mean"], "PGY SD": summary["SD"],
            "PGY residents": summary["Residents"],
            "PGY percentile": _rank_from_sorted(sorted_pgy_samples[group], row["Average"])
                              if row["PGY"] != UNKNOWN_PGY else None,
        })
    resident_rows.sort(key=lambda row: (row["Resident"].casefold(), row["resident_key"], order[row["EPA"]]))
    pgy_resident_rows.sort(key=lambda row: (
        row["Resident"].casefold(), row["resident_key"], order[row["EPA"]], _pgy_sort(row["PGY"]),
    ))
    unknown_ids = {row["Evaluation ID"] for row in evaluation_rows if row["PGY"] == UNKNOWN_PGY}
    if unknown_ids:
        warnings.append(
            f"{len(unknown_ids)} scored evaluations have no usable assessment PGY. "
            "They remain in overall results and are listed under PGY not set. "
            "A PGY percentile is unavailable until their assessment dates and resident start dates are resolved."
        )
    metadata = {
        "summary_kind": summary_kind, "date_basis": date_basis,
        "n_selected_residents": int(cohort_rows["resident_key"].nunique()) if not cohort_rows.empty else 0,
        "n_selected_evaluations": len(selected_ids),
        "n_scored_residents": len({row["resident_key"] for row in evaluation_rows}),
        "n_scored_evaluations": len({row["Evaluation ID"] for row in evaluation_rows}),
        "n_unknown_pgy_evaluations": len(unknown_ids),
        "n_epas_scored": len({row["EPA"] for row in evaluation_rows}),
        "cohort": "Residents in this app's saved archive with valid scores in the selected dates and forms",
        "weighting": "Equal evaluations within each resident, then equal residents within each EPA",
        "sd_method": "Sample standard deviation across resident averages (N - 1)",
        "percentile_method": "100 × (residents below + 0.5 × residents tied) / residents in the reference group",
        "tie_method": "Absolute tolerance of 1e-12 absorbs floating point arithmetic noise without rounding displayed scores",
        "cutoff_method": "Inclusive linear interpolation at (N - 1) × percentile / 100",
    }
    return {
        "overall": pd.DataFrame(overall, columns=SUMMARY_COLUMNS),
        "by_pgy": pd.DataFrame(pgy_summaries, columns=PGY_SUMMARY_COLUMNS),
        "residents": pd.DataFrame(resident_rows, columns=RESIDENT_COLUMNS),
        "residents_by_pgy": pd.DataFrame(pgy_resident_rows, columns=PGY_RESIDENT_COLUMNS),
        "evaluation_scores": pd.DataFrame(evaluation_rows, columns=EVALUATION_COLUMNS),
        "warnings": list(dict.fromkeys(warnings)), "metadata": metadata,
    }
