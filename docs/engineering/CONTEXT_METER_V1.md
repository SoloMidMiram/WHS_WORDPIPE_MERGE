# Engineering Context Meter v1

Administrative, opt-in collector for the engineering component of [issue #38](https://github.com/SoloMidMiram/WHS_WORDPIPE_MERGE/issues/38#issuecomment-7285123142).
The [approved map](https://github.com/SoloMidMiram/WHS_WORDPIPE_MERGE/blob/e253374f57e4ec1e82b846fc60f44fcf869b43a2/docs/engineering/REPO_MAP.md#engineering-measurement) defines the comparison and acceptance measures.

## Synthetic replay

From the worktree root, set `$store` to a fresh external directory you control.
The filesystem must support hard links. The meter creates the directory if needed.

```powershell
$ex = 'docs/engineering/context_meter_examples'
python tools/context_meter.py --store $store inventory "$ex/guidance.txt"
python tools/context_meter.py --store $store record "$ex/receipt.json"
python tools/context_meter.py --store $store report
```

Compare the first command's JSON value with [inventory.json](context_meter_examples/inventory.json).
The last command writes [report.json](context_meter_examples/report.json) and [report.txt](context_meter_examples/report.txt).
[receipt.json](context_meter_examples/receipt.json) contains one retry and three retrievals.
To exercise incomplete coverage, append [abandoned.json](context_meter_examples/abandoned.json) and rerun report.
Every identifier and usage value in these examples belongs to the synthetic fixture.

## Inventory and evidence

Explicitly select guidance files inside the meter checkout. Inventory reads file bytes, including line endings. Each entry binds the SHA-256 of its repository-relative UTF-8 POSIX path to byte length and content SHA-256. The profile ID hashes canonical UTF-8 JSON with sorted keys, compact separators and a final LF. Record revision and base separately as full Git object IDs. Changed files require a new inventory. A profile may contain local modifications. Record their provenance with the retained originals. Availability alone supplies no evidence of an attachment or read.

## Task receipt

The two example receipts specify the complete field shape. The CLI rejects extra fields, duplicate keys and invalid values. Use a random 32-hex task identifier. Use the SHA-256 of the agreed acceptance rubric for scope. Preserve revision-bound failure evidence separately and place its SHA-256 references in unresolved. The task owner supplies task class (routine, evidence, merge), model (listed public ID, hash of another known model ID, or null), and observed cache condition. Mixed-model tasks can use a digest of their ordered model manifest.

Close once after the final review, failure or abandonment. Each ordered attempt records its outcome, a bounded failure category where applicable, review turns, broad scans extending beyond selected guidance, and iterations adjudicated avoidable. Count each retry as a new attempt. Allocate a review to the attempt it reviewed. Include all its exposure and usage exactly once. Treat missing observations as null. Accepted closure requires every applicable safeguard to pass and applicability to be resolved. Keep correctness, provenance, security, preservation, regression and acceptance assessments individually. An accepted task may retain outstanding evidence outside its acceptance scope. The receipt records the owner's verdict and evidence references. Independent review determines whether the verdict and scope are justified.

Store one immutable single-line UTF-8 JSONL shard per closed task. A second submission of its ID fails, including an identical retry. Read the existing shard to reconcile an interrupted acknowledgment. V1 has no in-place amendment operation. To correct an erroneous closure, preserve the original store, replay the corrected cohort in a separate store and identify the superseding cohort in the review. Never pool both editions. A cooperative exclusive lock serializes writers and report readers. After a process crash, confirm the store has no live writer before removing a stale .meter.lock. Reports are individually replaceable derivatives. Rerun report after an interrupted write.

## Counting and missing coverage

- Use half-open byte intervals within a profile entry. Each event records the decision number, observed origin (attached or explicitly retrieved), and separately adjudicated utility (necessary, avoidable or unknown). No content enters the receipt. Mark completeness independently for each origin and attempt. An empty complete observation contributes zero. An unknown observation contributes no invented events.
- Within each task and origin, sum lengths for cumulative exposure and union intervals by locator for unique coverage. Their difference measures overlapping bytes. Count an exact repeat when the locator, interval and decision match an earlier event, including an earlier attempt. A partial overlap can increase overlap bytes without increasing the repeat-fetch count. Sum task-level results within the cohort. Incomplete event lists give observed coverage only.
- Group by task class, rubric digest, guidance profile, model and cache condition. Include failed and abandoned tasks and every attempt. Each numeric metric reports its observed sum and missing count. An entirely unobserved value is null. A per-acceptance ratio needs a positive accepted count and complete coverage of its numerator. Report total input, cached input, uncached input, output and reasoning separately. Total equals input plus output. Reasoning is a detail within output. There is no second addition for reasoning or tool text.
- Measure report characters as Unicode code points and words by whitespace splitting on the final report. Store counts only. The collector cannot verify a self-reported measurement against private content. Historical usage from PR #37 is reference material. Baseline and trial comparisons require matched workloads and reviewed safeguard coverage.

## Explicit local telemetry

Default operation accepts sanitized aggregate observations or null. To import an authorized local turn, add `--telemetry FILE FIRST LAST ATTEMPT` to record. All three numbers are one-based. Repeat the option for additional disjoint turns, including retries and reviews. Target an attempt with null usage and supply its complete set of turns. Leave usage null if coverage cannot be established. The user selects the file and boundaries. The reader sequentially skips the prefix without parsing it, parses the selected interval and stops at LAST. Limits are 100,001 selected lines and 8 MiB per traversed line.

FIRST is the preceding event_msg/token_count snapshot. The span may include the prior terminal marker, then must contain one task_started and a matching terminal event at LAST. Turn aliases and turn_aborted with a matching identifier are supported. For every update verify nonnegative integer total_token_usage and last_token_usage, componentwise deltas, cached input within input, reasoning output within output and total_tokens equal to input plus output. Reject resets, duplicate or missing deltas, inconsistent totals, nested turns, cross-session spans and absent terminal markers. A first turn without a preceding snapshot is unsupported. The protocol source defines these fields and event names. [Pinned Codex protocol](https://github.com/openai/codex/blob/9baf9789e1b0db1d12080020017b73311950723e/codex-rs/protocol/src/protocol.rs)

Keep only numeric counters, the source enum and hashes of the completed turn IDs for duplicate detection within the store. Imported usage updates alone leave provider call counts unknown. The caller attests that no other calls or turns belong to the attempt. The meter cannot detect omitted entire turns, reconcile duplicate manually transcribed aggregates or authenticate a supplied rubric, revision or log. Unknown per-file token attribution, context-window occupancy, billing, quota and achieved savings remain unmeasured. No live model or provider access is required.

## Qualification scope

Phase 0 inspected checkout e1974119693e433bc7cbbff387904aa8f2883a03. The proposed local AGENTS.md and context skill retain preservation checks, route architecture decisions to the architecture contract and make several retrievals conditional. They remove the universal capsule instruction and reduce mandatory Roadmap updates. The pinned main map calls for a revision-bound operational capsule. The examples test meter behavior and provide no matched evidence of guidance equivalence. Baseline registration and the 10 routine, 5 evidence and 3 merge tasks await meter acceptance.

## Local validation, 2026-11-30

On Windows with Python 3.11.4, the focused suite passed 27 tests. Run
`python -m pytest tests/test_context_meter.py -q` with
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. Default collection on this host failed in
an unrelated globally installed aiogram plugin before executing meter tests.
The root layout, input catalog, architecture, documentation links and security
checks listed in the repository map passed. Architecture examined 390 static
import edges. The security scan reported zero findings.

Five fresh-process replays of the 44-byte fixture produced the following
end-to-end elapsed times in milliseconds. Each replay used a fresh temporary
external store. Python startup is included in every command. OS cache state
was uncontrolled. Run `python docs/engineering/context_meter_examples/overhead.py`
to repeat. Runtime perturbation in real engineering tasks is unmeasured.

| Command | Five observations (ms) | Median (ms) |
| --- | --- | ---: |
| Python startup | 103.35, 136.33, 71.37, 84.74, 398.68 | 103.35 |
| inventory | 862.58, 180.65, 102.85, 137.80, 210.51 | 180.65 |
| record | 430.42, 150.30, 136.59, 148.79, 182.78 | 150.30 |
| report | 284.04, 122.11, 159.26, 724.23, 215.76 | 215.76 |
