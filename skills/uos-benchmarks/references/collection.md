# Collect and import model measurements

Use provider release notes and model documentation for exact model IDs and release dates. Use primary evaluation sources for measured results. Useful starting points include [Artificial Analysis model leaderboards](https://artificialanalysis.ai/leaderboards/models), [Terminal-Bench](https://www.tbench.ai/), [LiveBench](https://livebench.ai/), [ARC Prize](https://arcprize.org/leaderboard) and [Vals AI](https://www.vals.ai/). A user can also import results from a labeled in-house workload or an authorized data export. Keep sourcing and permissions with the evidence. Public lookup and local import do not require a bundled API key.

## Input shape

Pass a JSON object with the applicable arrays. Use the listed fields. Measurement dates may be at most one day ahead of today to allow for time zones.

| Array | Fields |
| --- | --- |
| `models` | `model`, `provider`, `released` (ISO date or null), `url` (official release or model documentation) and optional `family` (verified model family) |
| `measurements` | `model`, `effort`, `metric`, `cohort`, `unit`, `source`, `date` (ISO date), `value` (number), `url` (direct result or documented export source) |
| `benchmark_checks` | `model`, `effort`, `date` (ISO lookup date), `checked` (all metric IDs in the checklist), `sources` (URLs actually inspected, or an empty array when none could be read) |
| `prices` | `model`, `date` (ISO lookup date), HTTPS `url`, `input`, `output`, optional `cache_read`, `cache_write`, `cache_write_1h` and `long` as in [api-prices.json](api-prices.json). Use USD per million tokens. If the maker publishes no API price, give `unavailable` with a reason in place of rates. |

Spend tries exact model IDs first. Its fallbacks strip known date, preview, latest and effort tags or use the ID after the last slash.

Identifiers use letters, numbers, hyphens, periods, underscores, slashes, colons or plus signs. Use exact model IDs, stable sources and cohorts that identify the benchmark version and harness or scoring method. Give mirrors the primary source's ID or omit them. Keep unreported efforts as `unspecified`, separate from measured efforts. Units are `points`, `percent`, `elo`, `seconds`, `usd` and `tokens`.

```sh
python3 -I scripts/refresh.py --workspace /path/to/project --input /path/to/observations.json --preview
```

For speed use `seconds-per-task` (or `s-per-task` / `latency-seconds`) with `unit: "seconds"` and a cohort that identifies the task mix, measurement method and harness. Put modeled estimates in a distinct metric such as `estimated-seconds-per-task` (also `unit: "seconds"`). Estimates do not qualify as measured speed. Use the exact scoring version for a headline index. For suite tests, copy the `metric` and `unit` fields from [benchmark-suite.json](benchmark-suite.json). Give results from the same harness and scoring method a shared `cohort`. For custom tests, include the version and harness in `cohort`.

## Task profiles and comparisons

- Use `coding`, `reasoning`, `accuracy`, `knowledge` (or `knowledge-work`), and `review` for normalized workload profiles, always with `unit: "points"`. Label the scale and reference set in the cohort. The [historical snapshot](model-measurements.md) documents its reference weights. Use raw scores directly for a matched test when a full profile is unavailable.
- The helper derives profiles from raw results (see `profile-rubric.json`), so import raw rows and leave profiles out. When you must supply a profile yourself, use all its required components under one fixed rubric, with the same version, units, harness, normalization, direction and weights for both models. Import the resulting value with the source and normalization cohort. Keep a profile unknown when a required component is missing. Scores above 100 are possible on a fixed reference scale.
- Each source and cohort needs three distinct models with complete results for the same profile and edition. Each model must have all the required tests at one effort. If several cohorts qualify, the helper appends each cohort ID to the rubric name. Use the resulting name with `--cohort`. If no profile scores, stderr explains the gap. Preview writes only the document to stdout.
- Only combine independent, comparable observations in a cohort. Do not count a test twice through a composite and its constituent test. Separate vendor reports from independent measurements unless the project explicitly accepts that evidence. Do not compare means across different cohorts or unmatched source coverage as if they were equivalent. Use matched source rows when coverage differs.
- The helper retains the latest observation per exact model, effort, metric, cohort, unit and primary source (matched case-insensitively so mixed-case duplicates such as `High` and `high` cannot collide). A refresh adds or replaces supplied rows without dropping missing ones. Compare the dates before using older retained observations. To revise local measurements, import corrected source rows with the same key and an equal or later date. To reset all live observations, move the workspace Markdown aside before re-running the command.

## Scope and check an update

- For a named update, include one exact `models` record and use `--model EXACT_ID`. Named lookups have no release-date cutoff. The helper rejects observations for other IDs, even if a source page lists related variants.
- For catalog mode, consult the [catalog workflow](catalog-workflow.md). Present the verified list and wait for the user's choices. Add one `--select` argument per chosen ID. Import benchmark checks and observations only for those choices.
- For a provider registration with selected models, use `--provider-entry provider.json` and repeat `--model EXACT_ID` for every chosen ID. Preview before registering. Writing the result requires the provider to be registered in the workspace. Report any unverified efforts or tests.
- For an offline or custom import, omit the scope flags and submit approved observations. Prices are optional. Send prices alone for models with existing results. Offline imports leave catalog coverage as it was.


## Full benchmark checklist

The newest edition in [profile-rubric.json](profile-rubric.json) points to the [checklist](benchmark-suite.json). Use every `metric` in that file. The `test` field links a result to the rubric weights. A `legacy` ID keeps older results visible in a separate column. Never relabel an older result. For a new edition, keep the old checklist under a separate filename and point each rubric edition to its own file.

Start from the exact model and effort page and the [Artificial Analysis evaluation methodology](https://artificialanalysis.ai/methodology/intelligence-benchmarking). Use a benchmark owner's result only when it documents the same test edition and identifies the evaluated model and effort. Keep separate harnesses or cohorts in separate observations.

In a live refresh, record one full checklist per known effort except `low`. Use `unspecified` if no effort is documented. List only sources read and link evidence from each numeric row. An empty `measurements` array is valid after checking every test. The matrix shows `-` for missing results and preserves zeroes. In the same visit, read each selected model's API price on the maker's price or model page, never from memory or a reseller. Include one price row with each live import.

Report the aggregate index, time, cost or workload profiles separately when sourced. Leaving a profile unknown does not remove the raw test results. A similar benchmark or an overall index cannot substitute for a missing test score. If a test was unavailable now, retain any earlier verified measurements for the same variant and mark the reason for the gap in the refresh summary.
