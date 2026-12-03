"""Hand-calculated local EPA statistics using fictional residents only."""

import copy
from datetime import date
import math

import pandas as pd
import pytest

import epa_appd as appd
import epa_core as core
import epa_site_statistics as stats


def state_with_form(name="Synthetic form", question_ids=("101", "102")):
    form = {
        "id": core.form_id_for_questions(list(question_ids)), "name": name,
        "questions": [{"id": qid, "text": f"Synthetic skill {qid}", "include": True, "tags": ""}
                      for qid in question_ids],
        "score_map": {str(value): float(value) for value in range(6)} | {"NI": None},
        "scoring_confirmed": True,
    }
    state = core.register_form(core.empty_state(), form)
    state["settings"]["appd"] = dict(appd.defaults(date(2026, 12, 2)), programid="Synthetic local residency")
    state["settings"]["appd_roster"] = {}
    state = appd.save_mapping(state, form["id"], {qid: ["EPA 2"] for qid in question_ids}, True)
    return state, form["id"]


def add_eval(state, resident, answers, *, day="2026-08-01", session=None,
             start="2026-07-01", form_id=None, resident_name=None, completed=None):
    fid = form_id or next(iter(state["forms"]))
    qids = [q["id"] for q in state["forms"][fid]["questions"]]
    ordinal = len(state["evaluations"]) + 1
    record = {
        "resident": resident_name or resident, "resident_key": resident,
        "evaluator": f"Synthetic faculty {ordinal}", "evaluator_key": f"synthetic faculty {ordinal}",
        "evaluator_status": "Faculty", "rotation": "Synthetic rotation",
        "session_date": session or day,
        "completed_at": completed if completed is not None else day + "T10:00:00",
        "responses": {qid: {"response": "" if value is None else str(value), "comment": "", "dropdown": "", "tags": ""}
                      for qid, value in zip(qids, answers)},
        "source_files": ["synthetic.tab"], "overall_comments": "", "subject_comments": "",
    }
    result, ingestion = core.ingest_evaluations(state, [record])
    assert ingestion["added"] == 1 and not result["conflicts"]
    if start:
        result["settings"]["appd_roster"][resident] = {
            "resident": resident_name or resident, "residency_start_date": start,
            "export_id": resident,
        }
    return result


def calculate(state, **kwargs):
    rows = core.score_rows(state)
    return stats.build_site_statistics(state, rows, scored_rows=rows, **kwargs)


def summary(report, epa="EPA 2"):
    return report["overall"].set_index("EPA").loc[epa]


def numerical_state():
    state, _ = state_with_form()
    state = add_eval(state, "alpha", (1, 3))
    state = add_eval(state, "alpha", (4, None), day="2026-08-15")
    state = add_eval(state, "bravo", (5, 5))
    return add_eval(state, "charlie", (1, 1))


@pytest.mark.parametrize("kind,epa", [("mapped", "EPA 2"), ("forms", "Synthetic form")])
def test_equal_question_evaluation_and_resident_weighting(kind, epa):
    report = calculate(numerical_state(), summary_kind=kind)
    result = summary(report, epa)
    # Alpha's evaluation scores are 2 and 4. Alpha contributes 3, alongside
    # Bravo's 5 and Charlie's 1. Neither question counts nor evaluation counts
    # give Alpha extra weight in the residency summary.
    assert result["Mean"] == 3
    assert result["SD"] == 2
    assert result["Mean ± SD"] == "3.00 ± 2.00"
    assert result["Residents"] == 3
    assert result["Evaluations"] == 4
    assert report["residents"].set_index("resident_key").loc["alpha", "Average"] == 3
    assert list(result[["P10", "P25", "P50", "P75", "P90"]]) == pytest.approx([1.4, 2, 3, 4, 4.6])
    ranks = report["residents"].set_index("resident_key")["Site percentile"]
    assert ranks.to_dict() == pytest.approx({"alpha": 50, "bravo": 250 / 3, "charlie": 50 / 3})
    assert report["metadata"]["n_scored_evaluations"] == 4
    assert report["metadata"]["n_scored_residents"] == 3


def test_ties_share_midpoint_percentile_without_normality_assumptions():
    state, _ = state_with_form()
    for name, value in [("a", 2), ("b", 2), ("c", 4), ("d", 5)]:
        state = add_eval(state, name, (value, value))
    ranks = calculate(state)["residents"].set_index("resident_key")["Site percentile"]
    assert ranks.to_dict() == {"a": 25, "b": 25, "c": 62.5, "d": 87.5}


def test_identical_scores_have_zero_sd_and_fiftieth_percentile():
    state, _ = state_with_form()
    state = add_eval(state, "a", (3, 3))
    state = add_eval(state, "b", (3, 3))
    report = calculate(state)
    assert summary(report)["SD"] == 0
    assert report["residents"]["Site percentile"].tolist() == [50, 50]
    assert report["residents_by_pgy"]["PGY percentile"].tolist() == [50, 50]


def test_no_scores_and_single_resident_do_not_create_false_precision():
    state, _ = state_with_form()
    empty = calculate(state)
    assert len(empty["overall"]) == 12
    assert empty["overall"]["Residents"].eq(0).all()
    assert empty["overall"][["Mean", "SD", "P10", "P25", "P50", "P75", "P90"]].isna().all().all()
    assert empty["residents"].empty and empty["by_pgy"].empty
    state = add_eval(state, "only", (3, 5))
    report = calculate(state)
    result = summary(report)
    assert result["Residents"] == 1 and result["Mean"] == 4 and result["P50"] == 4
    assert pd.isna(result["SD"])
    assert all(pd.isna(result[column]) for column in ("P10", "P25", "P75", "P90"))
    assert pd.isna(report["residents"].iloc[0]["Site percentile"])
    assert pd.isna(report["residents_by_pgy"].iloc[0]["PGY percentile"])


def test_july_boundary_splits_historical_pgy_before_averaging():
    state, _ = state_with_form()
    state = add_eval(state, "a", (2, 2), day="2027-06-30", session="2027-06-01")
    state = add_eval(state, "a", (4, 4), day="2027-07-01", session="2027-06-01")
    state = add_eval(state, "b", (4, 4), day="2027-06-30")
    state = add_eval(state, "b", (2, 2), day="2027-07-01")
    # A single session month still includes assessments made on each side of
    # promotion. PGY always uses Date Completed, not the selected date basis.
    report = calculate(state)
    result = summary(report)
    assert result["Residents"] == 2 and result["Mean"] == 3 and result["SD"] == 0
    pgys = report["by_pgy"].set_index("PGY")
    assert pgys.loc["PGY1", "Mean"] == 3 and pgys.loc["PGY2", "Mean"] == 3
    assert pgys.loc["PGY1", "SD"] == pytest.approx(math.sqrt(2))
    residents = report["residents"].set_index("resident_key")
    assert residents.loc["a", "PGY at assessments"] == "PGY1 / PGY2"
    detail = report["residents_by_pgy"].set_index(["resident_key", "PGY"])
    assert detail.loc[("a", "PGY1"), "Average"] == 2
    assert detail.loc[("a", "PGY1"), "PGY percentile"] == 25
    assert detail.loc[("a", "PGY2"), "Average"] == 4
    assert detail.loc[("a", "PGY2"), "PGY percentile"] == 75
    assert not any("outside the reporting year" in value for value in report["warnings"])


def test_unknown_pgy_is_descriptive_and_does_not_remove_overall_scores():
    state, _ = state_with_form()
    state = add_eval(state, "known", (3, 3))
    state = add_eval(state, "unknown1", (1, 1), start=None)
    state = add_eval(state, "unknown2", (5, 5), start=None)
    report = calculate(state)
    assert summary(report)["Mean"] == 3
    assert summary(report)["Residents"] == 3
    unknown = report["by_pgy"].set_index("PGY").loc["PGY not set"]
    assert unknown["Residents"] == 2 and unknown["Mean"] == 3
    assert unknown["SD"] == pytest.approx(math.sqrt(8))
    assert unknown["P50"] == 3
    assert all(pd.isna(unknown[column]) for column in ("P10", "P25", "P75", "P90"))
    ranks = report["residents_by_pgy"].query("PGY == 'PGY not set'")["PGY percentile"]
    assert ranks.isna().all()
    assert report["metadata"]["n_unknown_pgy_evaluations"] == 2
    assert any("2 scored evaluations have no usable assessment PGY" in value for value in report["warnings"])


def test_missing_completion_date_does_not_use_session_date_for_pgy():
    state, _ = state_with_form()
    state = add_eval(state, "undated", (4, 4), completed="")
    report = calculate(state)
    assert summary(report)["Mean"] == 4
    assert report["evaluation_scores"].iloc[0]["PGY"] == "PGY not set"


@pytest.mark.parametrize("kind", ["mapped", "forms"])
def test_blank_excluded_unmapped_and_zero_are_handled_separately(kind):
    state, _ = state_with_form()
    state = add_eval(state, "zero", (0, None))
    state = add_eval(state, "excluded", ("NI", None))
    state = add_eval(state, "unmapped", ("unrecognized", None))
    state = add_eval(state, "partial", (4, "NI"))
    report = calculate(state, summary_kind=kind)
    epa = "EPA 2" if kind == "mapped" else "Synthetic form"
    assert summary(report, epa)["Mean"] == 2
    assert summary(report, epa)["Residents"] == 2
    assert summary(report, epa)["Evaluations"] == 2
    assert set(report["residents"]["resident_key"]) == {"zero", "partial"}
    assert any("need scoring review" in value for value in report["warnings"])


@pytest.mark.parametrize("kind", ["mapped", "forms"])
def test_nonfinite_scored_values_are_excluded(kind):
    state, _ = state_with_form()
    state = add_eval(state, "alpha", (2, 4))
    state = add_eval(state, "bravo", (4, 4))
    rows = core.score_rows(state)
    rows.loc[rows["resident_key"].eq("alpha") & rows["question_id"].eq("101"), "score"] = float("inf")
    report = stats.build_site_statistics(state, rows, scored_rows=rows, summary_kind=kind)
    epa = "EPA 2" if kind == "mapped" else "Synthetic form"
    assert summary(report, epa)["Mean"] == 4
    assert any("no finite numeric score" in value for value in report["warnings"])


def test_unconfirmed_mapping_and_scoring_never_contribute():
    state, fid = state_with_form()
    state = add_eval(state, "a", (4, 4))
    state["settings"]["appd_question_maps"][fid]["confirmed"] = False
    report = calculate(state)
    assert summary(report)["Residents"] == 0
    assert any("mapping" in value for value in report["warnings"])
    state["settings"]["appd_question_maps"][fid]["confirmed"] = True
    state["forms"][fid]["scoring_confirmed"] = False
    report = calculate(state)
    assert summary(report)["Residents"] == 0
    assert any("scoring" in value for value in report["warnings"])


def test_deduplicated_upload_and_duplicated_selection_do_not_add_weight():
    state = numerical_state()
    before = calculate(state)
    state, result = core.ingest_evaluations(state, list(state["evaluations"].values()))
    assert result["duplicates"] == 4
    rows = core.score_rows(state)
    selected = pd.concat([rows, rows], ignore_index=True)
    after = stats.build_site_statistics(state, selected, scored_rows=rows)
    pd.testing.assert_frame_equal(before["overall"], after["overall"])
    form_before = calculate(state, summary_kind="forms")
    form_after = stats.build_site_statistics(state, selected, scored_rows=rows, summary_kind="forms")
    pd.testing.assert_frame_equal(form_before["overall"], form_after["overall"])


def test_cross_form_mapping_weights_each_evaluation_and_disambiguates_form_names():
    state, fid = state_with_form()
    other = copy.deepcopy(state["forms"][fid])
    other["id"] = core.form_id_for_questions(["201", "202"])
    for question, qid in zip(other["questions"], ["201", "202"]):
        question["id"] = qid
    state = core.register_form(state, other)
    state = appd.save_mapping(state, other["id"], {"201": ["EPA 2"], "202": ["EPA 2"]}, True)
    state = add_eval(state, "a", (1, 1), form_id=fid)
    state = add_eval(state, "a", (3, 3), form_id=fid)
    state = add_eval(state, "a", (5, 5), form_id=other["id"])
    mapped = calculate(state)
    assert summary(mapped)["Mean"] == 3
    assert summary(mapped)["Evaluations"] == 3
    forms = calculate(state, summary_kind="forms")
    assert len(forms["overall"]) == 2
    assert forms["overall"]["EPA"].nunique() == 2
    assert sorted(forms["overall"]["Mean"]) == [2, 5]


def test_resident_ids_do_not_merge_when_display_names_are_the_same():
    state, _ = state_with_form()
    state = add_eval(state, "resident-one", (1, 1), resident_name="Same display name")
    state = add_eval(state, "resident-two", (5, 5), resident_name="Same display name")
    report = calculate(state)
    assert summary(report)["Residents"] == 2
    assert summary(report)["SD"] == pytest.approx(math.sqrt(8))
    assert len(report["residents"]) == 2


def test_only_selected_local_records_form_reference_and_archive_is_read_only():
    state = numerical_state()
    state = add_eval(state, "older", (5, 5), day="2026-07-01")
    before = copy.deepcopy(state)
    all_rows = core.score_rows(state)
    selected = core.filter_rows(all_rows, academic_year=2026, months=[8])
    report = stats.build_site_statistics(state, selected, scored_rows=all_rows)
    assert summary(report)["Residents"] == 3
    assert summary(report)["Mean"] == 3
    assert "older" not in set(report["residents"]["resident_key"])
    assert state == before


def test_percentile_ranks_use_unrounded_scores_and_actual_data_distribution():
    # Values display as 3.00 but remain ordered in the percentile calculation.
    assert stats.percentile_rank([3.001, 3.002, 4.5], 3.001) == pytest.approx(50 / 3)
    assert stats.percentile_rank([3.001, 3.002, 4.5], 3.002) == 50
    assert stats.percentile_rank([3.001, 3.002, 4.5], 4.5) == pytest.approx(250 / 3)
    assert stats.percentile_rank([float("nan"), 3], 3) is None
    assert stats.percentile_rank([1, 3], float("inf")) is None
    assert stats.percentile_rank([3.0000001, 3.0000002], 3.0000001) == 25
    assert stats.percentile_rank([3.0000001, 3.0000002], 3.0000002) == 75


def test_mathematically_equal_resident_means_share_percentile_despite_float_noise():
    state, _ = state_with_form(question_ids=("101", "102", "103"))
    state = add_eval(state, "a", (3, 3, 4))
    state = add_eval(state, "b", (3, None, None))
    state = add_eval(state, "b", (3, 4, 4), day="2026-08-15")
    report = calculate(state)
    residents = report["residents"].set_index("resident_key")
    # Both residents score 10/3, but different averaging paths differ by one
    # floating point bit. That numerical artifact must not create a rank gap.
    assert residents.loc["a", "Average"] != residents.loc["b", "Average"]
    assert residents.loc["a", "Average"] == pytest.approx(10 / 3)
    assert residents.loc["b", "Average"] == pytest.approx(10 / 3)
    assert residents["Site percentile"].tolist() == [50, 50]
    assert report["residents_by_pgy"]["PGY percentile"].tolist() == [50, 50]


def test_empty_form_report_has_stable_schema_and_invalid_modes_are_explicit():
    state, _ = state_with_form()
    result = calculate(state, summary_kind="forms")
    assert list(result["overall"]) == stats.SUMMARY_COLUMNS
    assert list(result["residents_by_pgy"]) == stats.PGY_RESIDENT_COLUMNS
    with pytest.raises(ValueError, match="mapped EPA"):
        calculate(state, summary_kind="unexpected")
    with pytest.raises(ValueError, match="date basis"):
        calculate(state, date_basis="today")
