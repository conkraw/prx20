EPA TRACKER: SITE STATISTICS
December 2, 2026

INSTALL THE UPDATE

Place these three Python files in your existing app folder, alongside epa_appd.py and epa_core.py:

  epa_tracker.py
  epa_site_statistics.py
  epa_site_statistics_ui.py

Replace epa_tracker.py with the supplied version. The other two files are new.
Continue using epa_tracker.py as the Streamlit entry point. Your existing requirements and Streamlit Secrets remain valid.

The update was built from your complete CBME defaults and dual-export app, with the later competency comments and automatic resident-linking updates applied. The complete package includes all of those app files.

OPEN THE REPORT

Dashboard > Report > Site statistics

Apply the usual academic year, month and form filters. Choose Mapped EPA 1-12 to report each mapped competency across forms, or By evaluation form to summarize each form separately.

The report has four views:

  Overall residency: mean ± standard deviation for each EPA, plus resident and evaluation counts.
  By PGY class: the same statistics within each historical PGY class.
  Resident percentiles: each resident's average and percentile within the full residency or the same PGY class.
  Percentile cutoffs: the scores at P10, P25, P50, P75 and P90. P50 is the median.

Prepare statistics Excel creates a workbook with the overall summary, PGY summary, resident percentiles, PGY-specific resident scores, evaluation scores and calculation methods. The Excel workbook includes the entire reference cohort so its statistics can be checked. Download displayed table CSV exports the current table.

HOW THE CALCULATIONS WORK

For each EPA, the app keeps your existing calculation:

  1. Average valid mapped question scores within each evaluation.
  2. Average those evaluation scores within each resident, giving each evaluation equal weight.
  3. Calculate the residency mean and sample standard deviation across those resident averages, giving each resident equal weight.

The SD describes variation between resident averages. It uses N minus 1. It does not describe the spread of individual question ratings and is not a standard error.

All calculations use raw numeric scores before APPD conversion. Different EPAs are reported separately. There is no combined score across unrelated EPAs.

The reference group is the residents in this app's saved archive who have a valid score for the same EPA within the selected dates and forms. No national or other-site data is used. The Residents filter only limits the on-screen resident detail and the displayed-table CSV. It does not change the reference distribution or the full Excel report.

For PGY results, evaluations are separated by PGY at Date Completed before the resident averages are calculated. PGY uses the app's existing saved start-date and explicit-PGY rules. A resident with evaluations across a July promotion boundary can contribute once to each applicable PGY group, but contributes only once to the overall residency distribution.

LOCAL PERCENTILES

Resident percentile = 100 × (number of resident averages below this score + half the number tied) / number of residents in the comparison group.

The reference group includes the resident being described. Equal scores receive the same percentile. When everyone has the same score, everyone is at the 50th percentile. A tiny absolute tolerance of 1e-12 prevents floating point artifacts from separating mathematically equal averages. Display rounding is never used to calculate rank.

P10, P25, P50, P75 and P90 are score cutoffs, not individual percentile ranks. They use inclusive linear interpolation between sorted resident averages at position (N minus 1) × percentile / 100.

MISSING AND LIMITED DATA

Blank, excluded, unconfirmed and unmapped responses do not count as zero. Valid mapped zero scores do count. An evaluation without a valid score for an EPA does not enter that EPA's average.

With one scored resident, the mean and median are shown. SD, resident percentile and the other percentile cutoffs are unavailable. With no scored residents, the statistics are blank. Every summary includes its resident and evaluation counts.

Scores without a usable assessment PGY remain in the overall residency results and are shown in a separate PGY not set group. They do not receive a PGY percentile. That group's mean, SD and median are descriptive only.

PERFORMANCE AND STORAGE

Statistics are calculated only when you open this report. Results are reused within your current app session and refreshed when the archive or comparison filters change. Excel is prepared only when requested.

The feature does not save new resident data or modify your encrypted archive, mappings, resident start dates or APPD approvals. No new runtime dependency is required.

VALIDATION

187 focused and existing regression tests passed, including a real Streamlit AppTest. Tests use invented residents only.

Coverage includes equal resident weighting, sample SD, percentile ties and cutoffs, raw-score precision, missing and zero scores, July PGY transitions, missing PGY, duplicate uploads, cross-form mapping, display filtering, complete Excel reference data, formula-safe exports, cache invalidation and the existing report and resident-linking workflows.

The package contains updated source files. It does not deploy a change to your live Streamlit app or contain your saved resident evaluations. The app calculates your actual values after the update is installed and your archive loads.

METHOD REFERENCES

Python sample standard deviation:
https://docs.python.org/3/library/statistics.html#statistics.stdev

SciPy definition of percentileofscore with kind='mean':
https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.percentileofscore.html

The implementation uses the Python standard library for the statistics and does not require SciPy.
