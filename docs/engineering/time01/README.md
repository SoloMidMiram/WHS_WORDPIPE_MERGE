# TIME-01 T0–T1 evidence

**READY FOR TEMPORAL CONTRACT REVIEW.** Maintainer admission on 2026-12-01
assigns slot 1 to T0–T1 under [#46](https://github.com/SoloMidMiram/WHS_WORDPIPE_MERGE/issues/46).
The [independent admission recommendation](https://github.com/SoloMidMiram/WHS_WORDPIPE_MERGE/issues/46#issuecomment-7317259560)
preceded this admission. This deliverable ends at the T2 proposal.

## T0 baseline freeze

Qualified main and source origin are
[`49748a6a10b096713bc1873db1aaf179912a1721`](https://github.com/SoloMidMiram/WHS_WORDPIPE_MERGE/tree/49748a6a10b096713bc1873db1aaf179912a1721),
tree `2258e5ee1eef8f16bbe13c7f63200007ecf30a63`. The harness asserted that
all exercised WHS modules resolve inside that source checkout. Native Windows
Python 3.11.4 loaded python-dateutil 4.0.0 (`dateutil/parser/__init__.py`),
six 1.17.0, PyYAML 6.0.4, markdown-it-py 4.3.0, mdurl 0.1.2 and Jinja2 3.1.6.
These are observed environment versions. [Package requirements](../../../pyproject.toml)
declare minimums. Installed-wheel replay and cross-version behavior remain unverified.

| Stage | Pinned source and static contract |
| --- | --- |
| Generic Markdown preparation | [Generic adapter](../../../tools/prepare_generic_markdown_chronicle.py#L38) accepts UTF-8 Markdown, defaults to legacy-v1 and heading level 2, skips empty bodies, and stages month headings plus bold dated event bullets. Both modes support configured levels 2–4. Legacy uses regex headings and first ISO-shaped 20xx date in title/body, then first in file, then fixed default. Structural uses the [token and byte-span contract](../../../wordpipe/chronicle/markdown_sections.py#L57), validates ISO calendar days, and distinguishes section, file fallback and default ordering. File fallback scans the whole text. The staging formatter separately requires a calendar day. |
| Insurance adapter | [Commit, roadmap and digest input routes](../../../tools/prepare_insurancechatbot_chronicle.py#L102) are separate from the generic mode setting. Section routes use first ISO-shaped substring and a fallback. Commit headings carry a commit locator. Only the shared date-selection helper was probed here. |
| Raw ingestion | [Discovery and per-heading parsing](../../../wordpipe/chronicle/ingest.py#L68) use fuzzy dateutil with `2025-01-01` and accept 2022–2027 in their dateutil paths. Canonical-looking heading fast path at [line 221](../../../wordpipe/chronicle/ingest.py#L221) bypasses both checks. Month headings can provide context. [CLI](../../../wordpipe/chronicle/cli/ingest.py#L69) uses override only when discovery finds no date, warns for override outside the window, and writes complete or partial rejection manifests. |
| Merge and ordering | [Merge](../../../wordpipe/chronicle/merge.py#L229) accepts normalized headings after shape validation and sorts integer date components. Deduplication keys use accepted date and whitespace-normalized body hash. |
| Correlation and presentation | [Identity builders](../../../tools/run_topic_report.py#L651) hash source locator identity separately from report date/body identity. [Correlation and survivor verification](../../../tools/run_topic_report.py#L1172) carry the pair through to the anchor. [Index](../../../wordpipe/chronicle/index.py#L122) extracts and sorts date strings and reuses the date in the anchor. [Index entry point](../../../pipeline/index.py#L181), [Jinja template](../../../pipeline/templates/event_index.md.j2), and [fallback](../../../wordpipe/chronicle/index.py#L621) present a date and date range. |

Input and locator contracts are governed by the [input rules](../../../inputs/README.md),
[catalog](../../../inputs/catalog.json), [Markdown contract](../../../wordpipe/markdown_contract.py),
and [source-context locator validator](../../../wordpipe/chronicle/source_context.py#L99).
Structural locators retain original file SHA-256, heading and section line
and byte spans, candidate/staged ordinal and date role. Legacy locators retain
file, candidate/staged ordinal, heading level/text and start line. These
locators identify the source section and may require finer spans to support
an individual temporal claim.

Existing frozen fixtures include [date discovery, range, rejection and
merge shape](../../../tests/test_pipeline_chronicle.py), [Markdown mode,
malformed timestamps and span coverage](../../../tests/test_md01_markdown_modes.py),
[synthetic structure](../../../tests/fixtures/md01_structure.md),
[adversarial Markdown](../../../tests/fixtures/md01_adversarial.md),
[identity and deduplication](../../../tests/test_phase16_event_identity_characterization.py),
[runner lineage](../../../tests/test_phase16_event_lineage_runner.py) and
[survivor verification](../../../tests/test_phase17_survivor_verification.py).

The retained [pilot input inventory](../pilots/md01-chatgpt-agent-history/inputs.json)
pins paths and original raw hashes. The [metrics](../pilots/md01-chatgpt-agent-history/metrics.json)
pin the 17 observations and retained span accounting. [Run receipts](../pilots/md01-chatgpt-agent-history/run.jsonl)
retain `legacy-first`, `structural-first`, `structural-replay`, and
`legacy-replay`. Their JSONL SHA-256 is
`091984b79dd8d8671965f8ba554a1f73d909b39588ba7dc5f10e7e2dac1dab13`.
Preserve the [registration](../pilots/md01-chatgpt-agent-history/registration.json),
[environment](../pilots/md01-chatgpt-agent-history/environment.json),
[legacy](../pilots/md01-chatgpt-agent-history/legacy.json) and
[structural](../pilots/md01-chatgpt-agent-history/structural.json) manifests at
the frozen revision. The 17 historical `2026-07-16` values are assigned
ordering metadata and incident dates remain unknown. The pilot evidence was
read as historical evidence, and its retained files match baseline Git blobs.
Historical legacy producer attestation remains blocked.

## T1 source-tree reproduction

The [registered budget](BUDGET.md) and [harness](characterize.py) yielded 18
paired synthetic expressions, three CLI ingest outcomes and two paired
identity checks. [Full observations](observations.json) bind raw inputs by
filename, hash and line, and structural events by heading and section spans.
They retain parser errors, discovery results, rejection records, staged
headings, merge and index dates, displayed ranges, anchors and uncertainty.
Run from the repository root with `$env:PYTHONIOENCODING='utf-8'` and
`python docs/engineering/time01/characterize.py`. Focused pytest verification
passed 61 cases across the ingest and merge core, identity, survivor and
selected synthetic Markdown tests. Initial pytest startup failed because a
globally auto-loaded aiogram plugin raised `TypeError: unhashable type:
'FailFast'`. The focused invocation succeeded with
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. No corpus runs were used.

In the matrix, staged values carried through ingest, merge and displayed
index date ranges unless the cell states otherwise. “Assigned” marks the
fixed default ordering date. Raw dateutil values use the fixed default and
fuzzy mode before application filtering.

| Raw expression | dateutil | Raw ingest and display | Legacy preparation and display | Structural preparation and display |
| --- | --- | --- | --- | --- |
| Absent | Error | Rejected | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `2026` | 2026-01-01 | 2026-01-01 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `July 2026` | 2026-07-01 | 2026-07-01 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `July` | 2025-07-01 | 2025-07-01 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `July 16` | 2025-07-16 | 2025-07-16 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `reported July` | 2025-07-01 | 2025-07-01 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `03/04/2026` | 2026-03-04 | 2026-03-04 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `13/04/2026` | 2026-04-13 | 2026-04-13 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `2026-02-30` | Error | 2026-02-30 | 2026-02-30 (staging error) | 2026-07-16 (assigned) |
| `February 30, 2026` | Error | Rejected | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `July 16, 2026–18` | 2018-07-16 | 2026-07-16 | 2026-07-16 (assigned) | 2026-07-16 (assigned) |
| `2026-07-16 to 2026-07-18` | 2026-07-16 | 2026-07-16 | 2026-07-16 | 2026-07-16 |
| `2026-07-18 or 2026-07-16` | 2026-07-18 | 2026-07-18 | 2026-07-18 | 2026-07-18 |
| `2021-12-31` | 2021-12-31 | 2021-12-31 | 2021-12-31 | 2021-12-31 |
| `2022-01-01` | 2022-01-01 | 2022-01-01 | 2022-01-01 | 2022-01-01 |
| `2027-12-31` | 2027-12-31 | 2027-12-31 | 2027-12-31 | 2027-12-31 |
| `2028-01-01` | 2028-01-01 | 2028-01-01 | 2028-01-01 | 2028-01-01 |
| `2026-07-16` | 2026-07-16 | 2026-07-16 | 2026-07-16 | 2026-07-16 |

**Reproduced findings**

- The raw heading path accepted invalid `2026-02-30`. Merge and both index
  renderers carried it through. Legacy preparation selected the same string
  and the staging formatter raised. Structural preparation skipped it and
  assigned the default. In isolation the single-date helper even stripped
  the last ISO component as though it were a short range, turning the same
  string into `2026-02-01`. Correct ISO headings used the fast path.
- Fuzzy input supplied absent year, month or day components. Discovery had
  a narrower candidate grammar than heading parsing. Numeric
  `03/04/2026` became March 4 with no ambiguity diagnostic, while
  `13/04/2026` became April 13. Neither generic mode selected those strings.
- The short range helper retained the first endpoint, while an isolated
  dateutil parse of the same expression returned 2018-07-16. Discovery
  returned both explicit endpoints for the full range and both dates for
  the conflict. Event ordering followed the first encountered ISO string.
- Discovery and fuzzy heading parsing excluded out-of-window years. ISO
  headings, both generic modes, merge and the index carried 2021 and 2028
  through. The CLI accepted the out-of-range partial override `July 2028`,
  assigned July 1 and emitted a warning. Strict absence exited 1 with a
  rejection manifest, and the partial option exited 0 with zero accepted
  events and a rejection manifest.
- Equal date and body collapsed to one survivor. Changing only the accepted
  date kept the source ID stable for the same locator, changed report ID and
  anchor, and produced two survivors for the same body. This probes fixed
  locator fields. Editing the original heading text itself can change the
  source ID, as the builder shows.

## Bounded T2 contract proposal

- Record the exact expression and its source file digest and span. Keep
  temporal role, precision and knowledge status independent. Use occurred,
  published, observed, recorded, retrieved or assigned as roles. Use day,
  month, year or interval precision as supported. Record unknown occurrence
  for absent evidence and unresolved ambiguity for conflicting evidence.
- Validate explicit calendar components before treating them as evidence.
  Retain a partial date at its stated precision. Require a declared source
  convention before resolving ambiguous numeric order. Preserve ranges as
  intervals and retain conflicting candidates with their locators. Treat the
  current year window as a lane-specific policy decision for review.
- Allow explicit, provenance-labeled ordering values when the event lacks a
  confirmed day, subject to a reviewed rule for each mode. Record provenance
  for section, file, override or fixed default ordering and label that value
  as ordering in presentation. Keep undated acceptance, rejection and
  review-hold choices explicit. Preserve all 17 historical assigned values
  and their receipt and locator identities.
- Review the boundary in contract form using this finite fixture set. Decide
  acceptable roles, precision, ambiguity and missing-date dispositions,
  expected diagnostics, and presentation labels. Preserve existing public
  representations and keys until a separate compatibility decision assigns
  any changes to T3–T6. The review should consider existing replay bindings,
  survivor grouping, anchors and all dependent consumers before authorizing
  a new representation or recomputing historic identities.

G1/G2 REVISE. B3 DEFERRED. G5 PENDING. v0.2 NO-GO.
