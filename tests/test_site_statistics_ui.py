"""Site statistics UI and export checks using invented residents only."""
from __future__ import annotations

import ast
import copy
import importlib.util
import io
import math
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pandas as pd
import pytest
from openpyxl import load_workbook

import epa_core as core
from epa_site_statistics import build_site_statistics
from test_appd import make_state
from test_performance_ui import FastUI, dashboard_function


ROOT = Path(__file__).resolve().parents[1]


def program_state():
    """July scores are 2, 4 and 5. The first two residents are PGY1."""
    state = make_state()
    template = copy.deepcopy(next(iter(state["evaluations"].values())))
    state["evaluations"] = {}
    state["settings"]["appd_roster"] = {}
    for name, score, start, month in [
        ("Alpha, Resident", "2", "2026-07-01", 7),
        ("Beta, Resident", "4", "2026-07-01", 7),
        ("Gamma, Resident", "5", "2025-07-01", 7),
        ("Delta, Resident", "3", "2026-07-01", 8),
    ]:
        key = core.normalize_key(name)
        record = copy.deepcopy(template)
        record.update(resident=name, resident_key=key,
                      session_date=f"2026-{month:02d}-01",
                      completed_at=f"2026-{month:02d}-20T10:00:00")
        for response in record["responses"].values():
            response["response"] = score
        state, result = core.ingest_evaluations(state, [record])
        assert result["added"] == 1
        state["settings"]["appd_roster"][key] = {
            "resident": name, "residency_start_date": start,
        }
    return state


def source_rows(state, months=(7,)):
    rows = core.score_rows(state)
    return rows, core.filter_rows(rows, academic_year=2026, months=list(months))


def site_ui(fake):
    with patch.dict(sys.modules, {"streamlit": fake}):
        spec = importlib.util.spec_from_file_location("_site_statistics_ui_check", ROOT / "epa_site_statistics_ui.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def dashboard_ui(*, residents=None, selections=None):
    fake = FastUI(selections={"Report": "Site statistics", **(selections or {})})
    fake.session_state["_epa_report_filters"] = {
        "academic_year": 2026, "start_month": 7, "months": [7],
        "date_basis": "session_date", "residents": residents or [], "form_ids": [],
    }
    return fake


def run_dashboard(fake, state):
    module = site_ui(fake)
    dashboard, namespace, _ = dashboard_function(fake)
    with patch.dict(sys.modules, {"epa_site_statistics_ui": module}):
        result = dashboard(state)
    return result, module, namespace


def workbook_functions():
    nodes = ast.parse((ROOT / "epa_tracker.py").read_text()).body
    names = {"safe_export", "csv_bytes", "workbook_bytes"}
    functions = [node for node in nodes if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {"pd": pd, "io": io}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "actual_workbook_functions", "exec"), namespace)
    return namespace


def render_arguments(state, *, residents=None, months=(7,), forms=None):
    rows, selected = source_rows(state, months)
    return {
        "state": state, "cohort_rows": selected, "date_basis": "session_date",
        "scored_rows": rows, "resident_keys": residents or [],
        "selection_key": [2026, 7, list(months), "session_date", forms or []],
        "context": {"academic_year_label": "2026-2027", "months_label": "Jul 2026",
                    "date_basis_label": "Session month", "forms_label": "All forms",
                    "generated_at": "2026-12-02T12:00:00Z"},
        "workbook_bytes": Mock(return_value=b"invented statistics workbook"),
        "csv_bytes": lambda frame: frame.to_csv(index=False).encode(),
    }


def test_selected_resident_uses_the_whole_site_reference_distribution():
    state = program_state()
    fake = dashboard_ui(residents=["beta, resident"], selections={
        "Statistics view": "Resident percentiles", "Compare residents with": "Entire residency",
    })
    result, _, _ = run_dashboard(fake, state)
    assert not fake.errors
    assert set(result[0]["resident_key"]) == {"beta, resident"}
    shown = fake.tables[-1]
    assert list(shown["Resident"]) == ["Beta, Resident"]
    assert shown.iloc[0]["Site residents"] == 3
    assert shown.iloc[0]["Site mean"] == pytest.approx(11 / 3)
    assert shown.iloc[0]["Site SD"] == pytest.approx(math.sqrt(7 / 3))
    assert shown.iloc[0]["Site percentile"] == 50


def test_resident_with_no_scores_in_selected_month_does_not_hide_site_summary():
    fake = dashboard_ui(residents=["delta, resident"])
    result, _, _ = run_dashboard(fake, program_state())
    assert result is not None and result[0].empty
    assert not fake.errors
    epa = fake.tables[-1].set_index("EPA").loc["EPA 2"]
    assert epa["Residents"] == 3
    assert epa["Mean ± SD"] == "3.67 ± 1.53"


def test_pgy_percentile_and_overall_percentile_use_different_groups():
    state = program_state()
    fake = dashboard_ui(residents=["beta, resident"], selections={"Statistics view": "Resident percentiles"})
    run_dashboard(fake, state)
    pgy = fake.tables[-1].iloc[0]
    assert pgy["PGY"] == "PGY1"
    assert pgy["PGY percentile"] == 75
    assert pgy["PGY residents"] == 2
    assert pgy["PGY mean"] == 3
    fake.selections["Compare residents with"] = "Entire residency"
    run_dashboard(fake, state)
    overall = fake.tables[-1].iloc[0]
    assert overall["Site percentile"] == 50
    assert overall["Site residents"] == 3


def test_site_statistics_are_not_built_for_an_existing_report_view():
    fake = dashboard_ui(selections={"Report": "EPA averages", "Average summary": "By evaluation form"})
    module = site_ui(fake)
    module.build_site_statistics = Mock(side_effect=AssertionError("Unrequested site statistics"))
    dashboard, _, _ = dashboard_function(fake)
    with patch.dict(sys.modules, {"epa_site_statistics_ui": module}):
        dashboard(program_state())
    assert not fake.errors
    module.build_site_statistics.assert_not_called()


def test_view_and_resident_changes_reuse_statistics_and_do_not_prepare_excel():
    state = program_state()
    fake = FastUI()
    module = site_ui(fake)
    arguments = render_arguments(state)
    with patch.object(module, "build_site_statistics", wraps=build_site_statistics) as calculate:
        module.render_site_statistics(**arguments)
        fake.selections.update({"Statistics view": "Resident percentiles", "Compare residents with": "Entire residency"})
        arguments["resident_keys"] = ["beta, resident"]
        module.render_site_statistics(**arguments)
        assert calculate.call_count == 1
    arguments["workbook_bytes"].assert_not_called()
    assert not fake.errors
    assert fake.tables[-1].iloc[0]["Site residents"] == 3


def test_statistics_workbook_preserves_numbers_scope_and_source_text_safety():
    state = program_state()
    rows, cohort = source_rows(state)
    report = build_site_statistics(state, cohort, scored_rows=rows)
    # This deliberately unusual source name must remain text in the workbook.
    for key in ["residents", "residents_by_pgy", "evaluation_scores"]:
        report[key].loc[report[key]["resident_key"].eq("beta, resident"), "Resident"] = "=2+2"
    module = site_ui(FastUI())
    context = render_arguments(state)["context"]
    sheets = module.statistics_sheets(report, context, resident_keys=["beta, resident"])
    assert list(sheets) == ["Overall residency", "By PGY class", "Resident percentiles",
                            "Residents by PGY", "Evaluation scores", "Methods"]
    assert all("resident_key" not in sheet.columns for sheet in sheets.values())
    assert sheets["Overall residency"].set_index("EPA").loc["EPA 2", "Residents"] == 3
    assert len(sheets["Resident percentiles"]) == 3
    assert len(sheets["Residents by PGY"]) == 3
    assert len(sheets["Evaluation scores"]) == 3
    # Every reference score is exported even though the screen selects Beta.
    assert sheets["Resident percentiles"]["Average"].mean() == pytest.approx(11 / 3)
    assert sheets["Resident percentiles"]["Average"].std() == pytest.approx(math.sqrt(7 / 3))
    workbook = load_workbook(io.BytesIO(workbook_functions()["workbook_bytes"](sheets)))
    assert workbook.sheetnames == list(sheets)
    overall = workbook["Overall residency"]
    headers = {cell.value: cell.column for cell in overall[1]}
    row = next(index for index in range(2, overall.max_row + 1)
               if overall.cell(index, headers["EPA"]).value == "EPA 2")
    assert overall.cell(row, headers["Mean"]).value == pytest.approx(11 / 3)
    assert overall.cell(row, headers["SD"]).value == pytest.approx(math.sqrt(7 / 3))
    detail = workbook["Resident percentiles"]
    detail_headers = {cell.value: cell.column for cell in detail[1]}
    beta_row = next(index for index in range(2, detail.max_row + 1)
                    if detail.cell(index, detail_headers["Resident"]).value == "'=2+2")
    assert detail.cell(beta_row, detail_headers["Site percentile"]).value == 50
    name_cell = detail.cell(beta_row, detail_headers["Resident"])
    assert name_cell.value == "'=2+2" and name_cell.data_type == "s"
    assert overall.freeze_panes == "A2"
    methods = dict(workbook["Methods"].iter_rows(min_row=2, values_only=True))
    assert methods["Academic year"] == "2026-2027"
    assert methods["Date filter"] == "Session month"
    assert "1 selected residents" == methods["On-screen resident selection"]
    assert "full reference cohort" in methods["Reference cohort and display filters"]


def test_form_statistics_have_distinct_form_labels_on_screen_and_in_exports():
    state = program_state()
    fake = FastUI(selections={"Statistics source": "By evaluation form"})
    module = site_ui(fake)
    arguments = render_arguments(state)
    module.render_site_statistics(**arguments)
    assert not fake.errors
    assert "Form" in fake.tables[-1] and "EPA" not in fake.tables[-1]
    assert fake.tables[-1].iloc[0]["Form"] == "Example form"
    report = build_site_statistics(state, arguments["cohort_rows"],
                                   scored_rows=arguments["scored_rows"], summary_kind="forms")
    sheets = module.statistics_sheets(report, arguments["context"], summary_kind="forms")
    for name, frame in sheets.items():
        assert frame.columns.is_unique
        if name != "Methods":
            assert "Form" in frame and "EPA" not in frame
    assert sheets["Evaluation scores"]["Form"].tolist() == ["Example form"] * 3


@pytest.mark.parametrize("change", ["date", "form", "resident", "archive"])
def test_prepared_excel_is_not_offered_for_a_changed_selection_or_archive(change):
    state = program_state()
    fake = FastUI(clicked="Prepare statistics Excel")
    module = site_ui(fake)
    arguments = render_arguments(state)
    module.render_site_statistics(**arguments)
    assert any(label == "Download statistics Excel" for label, _ in fake.downloads)
    assert arguments["workbook_bytes"].call_count == 1
    fake.clicked = None
    fake.downloads.clear()
    if change == "date":
        arguments = render_arguments(state, months=(8,))
    elif change == "form":
        arguments["selection_key"] = [2026, 7, [7], "session_date", [next(iter(state["forms"]))]]
    elif change == "resident":
        arguments["resident_keys"] = ["beta, resident"]
    else:
        arguments["state"] = copy.deepcopy(state)
    module.render_site_statistics(**arguments)
    assert not fake.errors
    assert not any(label == "Download statistics Excel" for label, _ in fake.downloads)


def test_actual_streamlit_renders_the_report_and_prepares_its_download():
    from streamlit.testing.v1 import AppTest

    application = AppTest.from_string('''
import streamlit as st
import epa_tracker as tracker
from test_site_statistics_ui import program_state
if "test_archive" not in st.session_state:
    st.session_state["test_archive"] = program_state()
    st.session_state["_epa_report_filters"] = {
        "academic_year": 2026, "start_month": 7, "months": [7],
        "date_basis": "session_date", "residents": ["beta, resident"], "form_ids": []}
tracker.dashboard(st.session_state["test_archive"])
''').run(timeout=20)
    assert not application.exception
    application.selectbox(key="dashboard_report_type").set_value("Site statistics").run(timeout=20)
    assert not application.exception and not application.error
    overall = application.dataframe[-1].value.set_index("EPA").loc["EPA 2"]
    assert overall["Residents"] == 3
    application.radio(key="site_statistics_view").set_value("Resident percentiles").run(timeout=20)
    assert application.dataframe[-1].value.iloc[0]["PGY percentile"] == 75
    application.radio(key="site_statistics_comparison").set_value("Entire residency").run(timeout=20)
    assert application.dataframe[-1].value.iloc[0]["Site percentile"] == 50
    application.button(key="prepare_site_statistics_excel").click().run(timeout=20)
    assert not application.exception and not application.error
    assert any(element.label == "Download statistics Excel" for element in application.get("download_button"))
