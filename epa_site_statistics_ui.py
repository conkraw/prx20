"""Read-only site statistics view and exports for the EPA dashboard."""
from __future__ import annotations

from typing import Callable

import pandas as pd
import streamlit as st

from epa_performance import cached_result, cached_value
from epa_site_statistics import build_site_statistics


SOURCE_LABELS = {"Mapped EPA 1-12": "mapped", "By evaluation form": "forms"}
SUMMARY_COLUMNS = ["EPA", "Mean ± SD", "Residents", "Evaluations"]
CUTOFF_COLUMNS = ["EPA", "Residents", "P10", "P25", "P50", "P75", "P90"]


def resident_details(frame: pd.DataFrame, resident_keys=None) -> pd.DataFrame:
    """Filter the displayed people after the full reference cohort is calculated."""
    result = frame.copy()
    if resident_keys and not result.empty:
        result = result.loc[result["resident_key"].isin(resident_keys)].copy()
    return result.drop(columns=["resident_key"], errors="ignore").reset_index(drop=True)


def source_labels(frame: pd.DataFrame, summary_kind: str) -> pd.DataFrame:
    """Keep evaluation-form averages distinct from mapped EPA averages."""
    if summary_kind == "forms" and "EPA" in frame.columns:
        return frame.drop(columns=["Form"], errors="ignore").rename(columns={"EPA": "Form"})
    return frame.copy()


def statistics_sheets(report: dict, context: dict, *, resident_keys=None,
                      summary_kind: str = "mapped") -> dict[str, pd.DataFrame]:
    """Export summaries and the exact resident scores used to calculate them."""
    shown_residents = "All residents" if not resident_keys else f"{len(resident_keys)} selected residents"
    measure = "EPA" if summary_kind == "mapped" else "evaluation form"
    notes = [
        ("Reference population", "Residents with valid scores in this app's saved residency archive. No outside or national comparison data is used."),
        ("Academic year", context.get("academic_year_label", "")),
        ("Selected months", context.get("months_label", "")),
        ("Date filter", context.get("date_basis_label", "")),
        ("Forms", context.get("forms_label", "All forms")),
        ("Statistics source", "Mapped EPA 1-12" if summary_kind == "mapped" else "By evaluation form"),
        ("On-screen resident selection", shown_residents),
        ("Reference cohort and display filters", "Date and form filters define the reference cohort. Every Excel sheet includes the full reference cohort so its statistics can be reproduced. The Residents filter only limits on-screen resident detail and the displayed-table CSV."),
        ("Evaluation score", "Mean of the valid numeric scores for questions linked to this EPA within one evaluation." if summary_kind == "mapped" else "Mean of the valid numeric scores for included questions within one evaluation of this form."),
        ("Resident score", f"Mean of that resident's evaluation scores for this {measure}. Each scored evaluation has equal weight, including when evaluations have different numbers of scored questions."),
        ("Residency mean", f"Mean of the resident scores for this {measure}. Every resident has equal weight, regardless of evaluation count. Each {measure} is reported separately."),
        ("Standard deviation", "Sample standard deviation of resident scores, using N minus 1. Not the spread of individual ratings and not a standard error."),
        ("PGY", "PGY at each evaluation's Date Completed, using the existing saved start-date and PGY rules. Split a resident's evaluations by PGY before calculating their PGY-specific average."),
        ("Residents spanning PGYs", "A resident can contribute once to each applicable PGY group. They contribute only once to the overall residency distribution, using all their selected evaluations."),
        ("PGY not set", "Scores remain in the overall residency results. They are listed separately from known PGY classes and do not receive a PGY percentile."),
        ("Resident percentile", "100 × (number of resident scores below this score + half the number tied with this score) / number of residents. The resident is included in the reference cohort. Ties receive the same percentile and an all-tied group receives 50."),
        ("Percentile precision", "Ranks use the unrounded resident averages. A tolerance of 1e-12 keeps negligible floating point differences together as ties. Display rounding does not change the calculation. Percentiles are descriptive comparisons within the selected residency cohort."),
        ("Percentile score cutoffs", "P10, P25, P50, P75 and P90 are scores, not resident ranks. Scores are sorted and interpolated at (N minus 1) × percentile / 100. P50 is the median."),
        ("Missing data", f"Blank, excluded, unmapped and unconfirmed responses are omitted. Valid mapped zero scores are included. An evaluation with no valid score for a {measure} contributes no value or denominator for that {measure}."),
        ("Small groups", "With one scored resident, the mean and median are shown. SD, resident percentile and other percentile cutoffs are unavailable. With no scored residents, statistics are blank. Cohort sizes are shown beside the statistics."),
        ("Counts", f"Residents and evaluations are counted separately for each {measure}. " + ("An evaluation may contribute to more than one mapped EPA, so EPA row counts should not be added to obtain a unique evaluation total." if summary_kind == "mapped" else "A resident with scores on multiple forms contributes once to each of those form summaries.")),
        ("Score scale", "Raw numeric scores before APPD category conversion. Current confirmed question mappings and scoring scales are retained."),
        ("Generated", context.get("generated_at", "")),
    ]
    notes.extend(("Data review", str(warning)) for warning in report.get("warnings", []))
    sheets = {
        "Overall residency": report["overall"].copy(),
        "By PGY class": report["by_pgy"].copy(),
        "Resident percentiles": resident_details(report["residents"]),
        "Residents by PGY": resident_details(report["residents_by_pgy"]),
        "Evaluation scores": resident_details(report["evaluation_scores"]),
        "Methods": pd.DataFrame(notes, columns=["Setting", "Value"]),
    }
    return {name: source_labels(frame, summary_kind) for name, frame in sheets.items()}


def _table(frame: pd.DataFrame) -> None:
    score_columns = ["Average", "Mean", "SD", "Site mean", "Site SD", "PGY mean", "PGY SD",
                     "P10", "P25", "P50", "P75", "P90", "Evaluation average"]
    config = {name: st.column_config.NumberColumn(format="%.2f") for name in score_columns}
    config.update({
        "Resident": st.column_config.TextColumn(width="medium"),
        "EPA": st.column_config.TextColumn(width="medium"),
        "Form": st.column_config.TextColumn(width="medium"),
        "Mean ± SD": st.column_config.TextColumn(width="small"),
        "Site percentile": st.column_config.NumberColumn(
            format="%.1f", help="Percentile within this residency for the same EPA or form and report period. Ties share a percentile."),
        "PGY percentile": st.column_config.NumberColumn(
            format="%.1f", help="Percentile among this residency's residents in the same PGY class, EPA or form, and report period."),
        "Residents": st.column_config.NumberColumn(format="%d", help="Residents with at least one valid score for this EPA or form."),
        "Evaluations": st.column_config.NumberColumn(format="%d", help="Distinct evaluations with a valid score for this EPA or form."),
        "Site residents": st.column_config.NumberColumn(format="%d"),
        "PGY residents": st.column_config.NumberColumn(format="%d"),
        "P50": st.column_config.NumberColumn(format="%.2f", help="Median resident average."),
    })
    st.dataframe(frame, hide_index=True, width="stretch", column_config=config)


def render_site_statistics(state: dict, cohort_rows: pd.DataFrame, date_basis: str, *,
                           scored_rows: pd.DataFrame, resident_keys: list[str],
                           selection_key: list, context: dict,
                           workbook_bytes: Callable, csv_bytes: Callable) -> None:
    """Calculate on demand and keep all derived data in the current session."""
    st.subheader("Site statistics")
    st.caption("The comparison group is your residency's residents in the selected months and forms. The Residents filter only limits the resident detail tables.")
    has_links = any(value.get("confirmed") and value.get("questions")
                    for value in state.get("settings", {}).get("appd_question_maps", {}).values())
    source = st.radio("Statistics source", list(SOURCE_LABELS), index=0 if has_links else 1,
                      horizontal=True, key="site_statistics_source")
    summary_kind = SOURCE_LABELS[source]
    measure = "EPA" if summary_kind == "mapped" else "form"
    parameters = [selection_key, summary_kind, "site-statistics-v1"]
    try:
        report = cached_result(st.session_state, state, "site-statistics", parameters,
            lambda: build_site_statistics(state, cohort_rows, date_basis,
                                           scored_rows=scored_rows, summary_kind=summary_kind))
    except (ValueError, TypeError, KeyError) as exc:
        st.error(f"Review the saved question mapping or scoring setup: {exc}")
        return
    metadata = report["metadata"]
    metrics = st.columns(4)
    metrics[0].metric("Residents with scores", metadata["n_scored_residents"])
    metrics[1].metric("Evaluations with scores", metadata["n_scored_evaluations"])
    metrics[2].metric("EPAs with scores" if summary_kind == "mapped" else "Forms with scores",
                      int(report["overall"]["Residents"].gt(0).sum()))
    metrics[3].metric("Evaluations without PGY", metadata["n_unknown_pgy_evaluations"])

    if report.get("warnings"):
        with st.expander("Data included and items to review", expanded=False):
            for warning in report["warnings"]:
                st.write(warning)
    if not metadata["n_scored_residents"]:
        st.info("No valid scores are available for this selection. Check the date filters and confirmed scoring and EPA mappings in Admin.")
    view = st.radio("Statistics view", ["Overall residency", "By PGY class", "Resident percentiles", "Percentile cutoffs"],
                    horizontal=True, key="site_statistics_view")
    if view == "Overall residency":
        displayed = report["overall"].reindex(columns=SUMMARY_COLUMNS)
        st.caption(f"Mean ± SD for each {measure} across the residency. Each resident has equal weight.")
    elif view == "By PGY class":
        displayed = report["by_pgy"].reindex(columns=["EPA", "PGY", "Mean ± SD", "Residents", "Evaluations"])
        st.caption("PGY follows Date Completed and the saved residency start date. Evaluations spanning training years contribute to their respective PGY groups.")
    elif view == "Resident percentiles":
        comparison = st.radio("Compare residents with", ["Same PGY class", "Entire residency"],
                              horizontal=True, key="site_statistics_comparison")
        if comparison == "Same PGY class":
            displayed = resident_details(report["residents_by_pgy"], resident_keys)
            displayed = displayed.reindex(columns=["Resident", "EPA", "PGY", "Average", "PGY percentile",
                                                    "PGY mean", "PGY SD", "PGY residents", "Evaluations"])
        else:
            displayed = resident_details(report["residents"], resident_keys)
            displayed = displayed.reindex(columns=["Resident", "EPA", "PGY at assessments", "Average", "Site percentile",
                                                    "Site mean", "Site SD", "Site residents", "Evaluations"])
        st.caption("Percentiles use your site's unrounded resident averages. Equal scores share the same percentile. Group sizes are shown beside each result.")
    else:
        comparison = st.radio("Cutoff group", ["Entire residency", "By PGY class"],
                              horizontal=True, key="site_statistics_cutoff_group")
        if comparison == "By PGY class":
            displayed = report["by_pgy"].reindex(columns=["EPA", "PGY"] + CUTOFF_COLUMNS[1:])
        else:
            displayed = report["overall"].reindex(columns=CUTOFF_COLUMNS)
        st.caption(f"These are {measure} score cutoffs at the 10th, 25th, 50th, 75th and 90th percentiles. P50 is the median score.")
    displayed = source_labels(displayed, summary_kind)
    if displayed.empty:
        st.info("No scored resident results match this view.")
    else:
        _table(displayed)
    st.caption("SD describes variation between resident averages. SD and resident percentiles are unavailable with fewer than two scored residents. Small groups have wider steps between percentile ranks.")

    with st.expander("How these numbers are calculated", expanded=False):
        st.write("Questions are averaged within each evaluation, then evaluation averages are averaged within each resident. Residency statistics give every resident equal weight. They use raw numeric scores before APPD conversion.")
        st.write("SD is the sample standard deviation of the resident averages, using N minus 1. Missing or excluded scores never count as zero.")
        st.write("Percentile = 100 × (number below + half the number tied) / number of residents. The resident is part of the reference group. When everyone has the same score, everyone is at the 50th percentile.")
        st.write("PGY comparisons use only evaluations completed in that PGY. A resident spanning two classes has separate PGY results and one overall result. Missing PGY does not remove a score from the overall residency summary.")
        st.write("Percentile cutoffs use linear interpolation between sorted resident averages. These are local descriptive comparisons for the selected period.")

    export_parameters = [parameters, sorted(resident_keys)]
    st.caption("Excel includes the full residency reference cohort. The CSV includes the table currently displayed.")
    if st.button("Prepare statistics Excel", type="primary", key="prepare_site_statistics_excel"):
        try:
            with st.spinner("Preparing your statistics report..."):
                cached_result(st.session_state, state, "site-statistics-excel", export_parameters,
                    lambda: workbook_bytes(statistics_sheets(report, context, resident_keys=resident_keys,
                                                             summary_kind=summary_kind)))
        except Exception:
            st.error("The Excel report could not be prepared. You can download the displayed table as CSV.")
    data = cached_value(st.session_state, state, "site-statistics-excel", export_parameters)
    year = str(context.get("academic_year_label", "selected_period"))
    if data is not None:
        st.download_button("Download statistics Excel", data=data,
                           file_name=f"epa_site_statistics_{year}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           on_click="ignore", key="download_site_statistics_excel")
    if not displayed.empty:
        st.download_button("Download displayed table CSV", data=csv_bytes(displayed),
                           file_name=f"epa_site_statistics_{year}_{view.lower().replace(' ', '_')}.csv",
                           mime="text/csv", on_click="ignore", key="download_site_statistics_csv")
