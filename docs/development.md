# Development

Updated: 14 November 2026. This is the single architecture, implementation plan and
roadmap reference. [Compatibility](compatibility.md) records actual support;
requirements marked **planned** do not enable a capability.

## Current architecture

The checkout is UnityTranslator 0.7.0. Python 3.12 owns project state, translation,
validation and deployment. PySide6 Widgets calls `ApplicationSession` through the
Qt bridge. An independent asyncio thread owns SQLite and job state; model HTTP
requests do not hold transactions open. Minimizing the window does not pause work.
Unity parsing uses bounded worker processes. Crash isolation is not an OS sandbox.
Extraction never executes game assemblies.

| Location under `src/unitytranslator/` | Responsibility |
| --- | --- |
| `application.py`, `commands.py`, `__main__.py` | Shared session, declarative command registry with typed payloads and guards, and CLI entry point |
| `domain.py`, `repository.py`, `resources/schema-v*.sql` | Records, revisions, source ownership and migrations |
| `jobs.py`, `providers.py`, `policy.py`, `validation.py` | Durable queue, local HTTP, glossary/style and format checks |
| `dialogue_context.py` | Verified source segments, bounded reference windows and frozen job evidence |
| `review_cache.py`, `review_context_cache.py` | Generation-keyed review listings and search prefilter; the disposable persisted story order and windows of the review |
| `discovery.py`, `profiles.py`, `i2*.py`, `managed_schema.py` | Current Unity discovery and I2 reading |
| `source_contracts.py`, `reader_adapters.py`, `capabilities.py` | Bundled readers, snapshots and independent capability reports |
| `engines.py`, `renpy_dialects.py` | Bounded engine/input evidence and audited static source behavior; no engine execution |
| `renpy_custom_tags.py` | Static `config.self_closing_custom_text_tags` registration evidence for `renpy-text-v4`, read as data |
| `renpy_templates.py`, `renpy_scripts.py`, `renpy_python.py`, `renpy_say.py`, `renpy_archive.py`, `renpy_format.py`, `renpy_export.py`, `workers/renpy*_probe.py` | Static templates, original scripts and `_ren.py` views, fixed say structure, RPA indexes, text protection and approved staging |
| `krypta_profile.py`, `journal_grid.py`, `textasset_layouts.py`, `textasset_export.py` | Pinned Krypta sources, literal grid and staged payload export |
| `worker_process.py`, `report_stream.py`, `workers/` | Bounded JSON/framed reader IPC, timeout and cancellation |
| `deployment.py`, `installation.py`, `runtime_*.py`, `krypta_runtime.py`, `krypta_trial.py`, `shareable.py` | Reviewed additive deployment and runtime/package variants |
| `font_cmap.py`, `font_coverage.py` | Bounded pure-Python character-map reader and the read-only Ren'Py font glyph coverage report |
| `editor_drafts.py`, `review_selection.py`, `translation_memory.py`, `portable.py`, `reports.py` | Review, explicit translation memory reuse, history interchange, drafts and reporting |
| `diagnostics.py` | English reason-code diagnostics, bridge failures and legacy message aliases |
| `ui/`, `ui/pages/`, `resources/locales/` | Qt presentation, per-page completion controllers and eight offline interface catalogs |

`guide/` contains localized user guides; `adapters/` contains Unity runtime C# sources,
synthetic checks and notices; `tools/` contains checks, source tracing and packaging.
Modules are mostly flat. Introduce narrow wrappers and migrate call sites gradually;
do not rename the package or reorganize all source folders to add one engine.

### Existing extension points and gaps

`SourceReader` already defines `probe`/`extract`; `ReaderRegistry` explicitly bundles
I2, Krypta and Ren'Py readers. `ReaderResult` carries complete source-scoped snapshots.
`DeploymentAdapter` wraps the existing installation services. Profiles cannot select
imports, commands or reflection targets. Do not rebuild these foundations.

The initial engine boundary is implemented: `discovery.scan` retains its legacy
Unity keys and adds a versioned `engine_report` with deterministic hints, ambiguity
and explicit inspection selection. Ren'Py inputs are classified separately as loose
scripts, template candidates, archives or compiled scripts, without executing them.
Neither directory hints nor archive signatures establish localization support.
CLI scan/probe/extract accept `--engine auto|unity|renpy`; the shared session accepts
the same selection. Overrides grant inspection only. Ren'Py files cannot reach the
Unity worker, and unknown deployment kinds are refused instead of falling through
to I2. Ren'Py/mixed-engine roots cannot select a Unity installation adapter.

`SourceDescriptor` retains its numeric `source_object` for compatibility; Ren'Py uses
the documented not-applicable sentinel `-1`, one logical source per file. It accepts
`protected-i2-v4`, `literal-lines-v1` and `renpy-text-v1` to `renpy-text-v4` explicitly.
`result_from_report` still associates records using file/object pairs. Native Ren'Py
staging requires a separate explicit language mapping and current approvals;
a reader or exporter does not grant deployment.

### Persistence and identity

Schema 8 adds `local_reviews`, optional local reviewer codes bound to one translation
revision and reviewer; it changes no existing row. Schema 7 adds lookup indexes only:
revisions by unit and by source revision, plus a review-order index on original key
without a leading `active` column so full-table counts keep their scan. It changes no
stored record, identity or history. Migrations
come from one ordered table bounded by `LATEST_SCHEMA`; each step keeps its backup.
Schema 6 adds frozen source bindings for optional dialogue-context jobs; schema 5
records logical sources and immutable snapshot descriptors. Schema-4 inputs,
portable project formats, legacy I2 IDs and runtime v1/v2 payloads remain supported
compatibility inputs. I2 IDs derive from the existing `i2-v1`/source-set/term-key
contract; do not regenerate them. Current TextAsset positional IDs include the full
payload fingerprint: edits/reordering produce new records while old states survive
as inactive history. Preserve this conservative behavior for existing projects.

A complete multi-source set activates atomically. An update affects only its source
scope; failed/partial discovery cannot replace an active complete set. Metadata
conflicts and duplicate identities fail closed. If new engine fields require storage,
add the next numbered migration with a consistent SQLite backup and a transaction;
do not retrofit old migrations or require a new schema merely for cosmetic labels.
Test reopening old projects with drafts, approvals, jobs and deployment receipts.
Historical metadata stays verbatim. Imports preserve history but never grant new
local approvals, executable jobs or deployment authority. Restored source-dependent
exports require current local source verification.

Portable format 3 preserves source descriptors and unit ownership for projects with
Ren'Py sources; existing non-Ren'Py exports remain format 2 and formats 1/2 remain
readable. Restoring format 3 retains its explicit text rules but creates no verified
local source snapshots or local approvals. Ren'Py ownership cannot be downgraded
to a legacy format. This adds no SQLite migration: schema 5 stores the validated
descriptors without changing its columns or rewriting historical records.

## Shared translation and review

All engines use the same providers, queue, policies, pilot, validation, editing and
approval services. A format is selected explicitly by source metadata throughout
generation, caching, drafts, manual edits, approval, import and export. There is no
fallback from an unknown format to I2 or literal text. Cache/pilot identities include
source/context, model/profile, glossary/style and format versions.

The pipeline masks supported tokens, checks bounded response JSON and exact record
IDs, then restores verified tokens. Duplicate keys, missing/extra records, truncation,
tool calls and invalid values are rejected with bounded retries. Model output never
chooses a path, command, executable or interpolation expression.

I2 uses `protected-i2-v4`; TextAsset uses `literal-lines-v1`; Ren'Py sources use
`renpy-text-v1` to `renpy-text-v3` or, for new projects, `renpy-text-v4`. I2 recognizes its tested
parameter/rich-text grammar and plural branches; these rules do not apply to Ren'Py.
Current multilingual review checks are `review-multilingual-v7`. The implementation
and fixtures define the authoritative grammar. Preserve line endings and exact
protected tokens. Unknown syntax is diagnosed rather than silently rewritten.
I2 plural branches retain their source structure/order and require human review;
this does not convert target-language plural rules.

Every language pair receives applicable format, unchanged-text, number, percentage
and glossary checks with language-aware case handling, and length ratios by category.
English to Turkish, German, French, Spanish, Portuguese, Russian and Chinese has
conservative negation/condition hints; German, French, Spanish, Portuguese and
Russian to English has strict negation hints. Automatic checks cannot prove meaning, tone, font
coverage, shaping or layout. Equal source text does not force equal translations.

A reviewed pilot enables bulk generation for matching sources and model/generation
settings; glossary/style versions are excluded from this gate. All queue modes use
the project's current saved glossary and style at the start of each attempt,
including retries and resumed jobs. Saving both policies is atomic. In-flight
requests finish with their captured versions; later requests use the new versions
without another pilot. Attempt profiles and translation revision metadata record
the exact versions used. Original job profiles and policy versions remain immutable.
Policy changes mark affected records for review; existing translations, drafts and
approvals are preserved and regeneration remains an explicit action.

Small source updates keep a reviewed pilot. Creating a pilot stores the snapshots it
sampled with the text rules and control markers (`pilot_sources:<job>` setting). While
those rules and markers are equal and at most one active record in 20 is absent from
those snapshots or has another source revision, the pilot still matches; the count is
always taken against the pilot's own snapshots, so updates cannot add up unnoticed, and
Bulk readiness reports it. A pilot reviewed only after such an update also needs every
sampled record attempted, because a run skips records that changed meanwhile. Model and generation settings are compared exactly. Pilots
without that setting, and projects under 20 records, need the exact source fingerprint.
A prepared job with neighbouring dialogue stays bound to its exact sources: after an
update it must be cancelled and a new one started, which takes only records without a
translation. Other jobs resume and skip records whose source changed.
An interrupted pilot can also be reviewed after cancellation if the complete required
sample was attempted, at least one result completed, and no requests remain active.
Its cancelled status, failed/unfinished records, revisions and individual approvals
remain unchanged. Too-small/unattempted samples and changed sources cannot unlock
bulk generation. Pilot reports expose this backend eligibility, show outstanding
counts and offer refresh so an earlier running snapshot does not hide the current state.
Bulk readiness distinguishes changed sources, changed profile fields and missing review.
The user may explicitly select the model/generation settings of a reviewed pilot
for current sources. This keeps current saved glossary/style selections, policy
versions, impacts, translations and approvals. Selection requires a current project,
explicit confirmation and no active extraction/job. It neither grants a new pilot
review nor authorizes changed model/generation settings against an older pilot.
Reasoning-option changes refresh readiness.
It approves no individual translation. Approval binds exact source/translation
revisions. Generation and imports never replace current approvals automatically.
Changed source text invalidates approval. Editor drafts have optimistic versions;
unfinished drafts block affected export/installation selections. Page approval uses
eligible reviewed records; whole-project approval retains its two confirmations and
atomic preview revalidation. Legacy confirmation payloads are protocol data.

Glossary rules have a `scope`: `all` (default and legacy meaning), `interface`,
`interface_label` or `dialogue`. Scopes select records by a frozen category class
(`policy.scope_class`, glossary-scope-classes-v1, a copy of the v6/v7 length-class
words that never follows later review-check changes): Ren'Py `interface` and I2
`UI`/`Menu`-like categories are interface, Ren'Py `dialogue` (narration included) and
I2 `Dialogue`/`Subtitles`-like categories are dialogue, and other categories receive
only `all` rules. `interface_label` also needs the term to be the whole visible text
(tags masked; as written or without edge punctuation), because Ren'Py menu choices and `_()` labels
share one category. An explicit category must belong to the scope; this is checked
when a version is saved, never when a stored version is read. Scope narrows prompt
rules, `glossary_violation` checks, the quality audit, preserved names and policy impact
marking, which applies the same masked whole-text test to labels.
Stored rules omit `scope` when it is `all` (`GlossaryRule.document`), so existing and
all-text glossaries keep byte-identical payloads and version IDs, and prompt rules never
carry `scope`, so `translate-v2` is unchanged; no schema, prompt or review-checks
version changed. Older builds refuse a glossary or portable file with a scoped rule.
Bundled policy templates (`policy-template-v1`, `policy_templates.py`) are validated
JSON data: style fields per key (`default`, `dialogue`, `interface`, plain text without
braces, brackets or `__UT_`, at most 800 characters per field and 600/800/600 UTF-8
bytes per composed key, because every request carries its record's style and the job's
budget counts request bytes as tokens) and glossary rules without internal overlaps; the first is `tr-adult-visual-novel` for en->tr. It is
offered only for its language pair and never applied by default.
`policy_template_preview` plans against the saved versions: a template rule identical
to an existing one is present, one overlapping an existing rule (same folded source,
overlapping category and scope) is a listed conflict and is not added; a style key is
added when missing, `default` also replaces the untouched application default text, a
stored empty key (an effective empty style) is replaced and listed as such, a missing
category key is skipped when no active record has that category or when it would take
precedence over a custom default, and other user text is kept; all other stored keys stay
unchanged. The default row counts only records without their own category key; a
default that would steer no record is not written, and the preview says when no record
would use any template style text. The preview counts the records that would be marked,
and how many are approved (marked approvals are not translation memory donors until
approved again). For each style key records would use, it builds the job's own request
(`providers.prepare_request`) for a minimal record with the longest context (UTF-8
bytes) among the categories it steers and that record's format rules (one-character
source, no glossary rules or references) under the latest job's profile,
or the Model page defaults, and shows the headroom `int(0.8 * context_tokens) -
output_tokens - fixed bytes`; below 1,500 bytes (plus the adaptive minimal thinking
budget) it warns that long records can fail with `context` and lose references first.
Nothing is truncated and the apply is not blocked.
`policy_template_apply` needs the token and unchanged base versions and creates the new
glossary/style versions in one transaction, then records one apply (shared `apply_id`)
as an event and a latest-apply pointer for each kind it changed in `project_settings`
(template ID, version, content digest, base version); the other kind keeps no pointer.
While both pointers belong to that apply and its results are active,
`policy_template_restore_preview` and `policy_template_restore` select the stored base
versions of exactly those kinds again by ID (none removes the setting), list each kind
and mark changed records; a save or restore that changes either active version ends the
offer for both. Template rules are plain terms (no markup; a preserved name equals its
target) and IDs match exactly. Template versions
stay stored and are edited like any other version; a later template version never
updates entries of an earlier one, which appear as conflicts. The Glossary page shows
the scope as Applies to and keeps hidden fields of loaded rules (case sensitivity, word
boundaries) when saving; browsing an empty style category creates no key and a cleared
category text falls back to the default, while a stored empty category text is kept
unless the user edits it.

Review pages can explicitly regenerate up to 200 visible filtered records through
the existing bulk queue and matching reviewed-pilot gate. Drafts and processing
records are excluded in the desktop; the backend atomically rechecks project,
source/translation revisions, work versions and drafts before creating the job.
New jobs retain earlier attempts and translations in history; approved records
receive candidate-only revisions. No filter-wide expansion or inventory reset occurs.

Review also has a compact Bulk actions menu with two explicit operations across
all pages matching the current search/status/category/policy-impact filters: approve
nonempty translations exactly equal to the source, or return empty translations to
Pending. A count, exclusions and bounded examples precede confirmation. Identical
text is never approved automatically; the dialog states that untranslated sentences
also match. Drafts, processing/queued records, existing approvals and invalid or
stale translation mappings are excluded. Returning empty records changes only their
work state/current empty pointer and increments the work version; revisions, drafts,
policy impacts and job history remain. It sends no model requests. A later bulk job
uses the existing reviewed-pilot gate. Project-bound single-use previews are fully
revalidated in one transaction, including policy versions, before either operation.
Existing page and whole-project approval flows retain their confirmation contracts.
For returning empty records only, queued entries in paused jobs do not block the
operation. The preview reports their affected record count and freezes their queue
identities. Resetting increments the work version, so the existing claim guard skips
those stale entries if the old jobs resume. Jobs and attempt history are not reset.
Other queue entries still block the action. Empty selections distinguish no matches
from matching records excluded by status, draft, approval or queue protections.

Review filters also narrow by file prefix (`source_file`) and record key prefix
(`original_key`), both exact, case-sensitive and literal; by the exact Ren'Py speaker
token of the context (`narrator` for narration and string records, so `e` never matches
`eileen`); by the current translation's origin (`model`, `manual`, `import`, or
`translation_memory` for imports with memory origin); and by the local reviewer state of
the current revision (`clean`, `flagged`, `unreviewed`, which includes records without a
translation). `repository.review_filters` validates them strictly
for the listing, bulk previews and the local reviewer selection, so all three cover the
same records; missing keys keep old four-key payloads valid. **Approve by filter
implemented in source:** Bulk actions > Approve filtered translations (`approve_filtered`)
previews current, non-empty translations of the current source in the filters that are
`translated`, without draft, active job item or hard format/control-marker issue, and
reports matching and eligible counts, exclusions by the first reason that applies
(already approved, no translation, queued, draft, other status or outdated
translation, needs review, reviewer flagged, format) and 20 examples. Needs-review records and records with local reviewer codes are excluded
unless the options, frozen with the preview, include them. Apply needs `user_action`,
the preview token and the typed count phrase of approve-all; it revalidates the whole
preview, approves each record through the normal approval checks and writes
`human_batch_review` entries to `source_snapshots` in one transaction: batch ID,
filters, options, count, policy versions and the sorted approved
`[unit_id, source_revision, translation_revision]` triples, 2,000 per entry, with a
SHA-256 of the full list in every part. The entries have no snapshot unit/source rows,
so evidence readers ignore them, and portable files do not carry them. A synthetic
100,000-record project previews in about 4 s and applies in about 18 s.

Jobs allow 1-36 concurrent requests, with a default of one. The UI and backend share
the same bound; concurrency is an execution setting and does not alter the reviewed
generation profile. Existing jobs retain their saved model/generation settings. Desktop
start/resume checks the selected provider, normalized endpoint and model against
that saved profile before claiming records or sending HTTP requests; a mismatch
requires restoring the job's settings or preparing a new pilot. Legacy session
callers without a model selection retain the saved-profile behavior.
Pause stops new claims and saves in-flight
results; cancellation closes client tasks. Recovery retains attempts and revisions.
Only the explicit Cancel action cancels a job. Closing the app, switching projects or a
cooperative shutdown pauses it, keeping an earlier automatic reason or else recording
`shutdown`, requeues claimed records and returns the attempt of a request that was cut
off; reopening never resumes it. HTTP 429 and 5xx replies without a specific reason are
`server_unavailable`. That code and `connection` keep their run history but refund the
record's three-attempt budget. A record whose own latest five runs are outages, counted
across resumes, is failed and left Pending for a later job; an outage on the only
remaining record therefore fails it rather than pausing. Otherwise the job pauses when
consecutive outages across all workers reach four plus the number of parallel requests
and span more than one record; a success or any other error resets that count. Records
in a current outage are claimed last without sorting the queue. Timeouts still spend
attempts. Retries wait with jittered exponential backoff while keeping their claim, so
no other worker retries at once. Run numbers, reported retries and pilot sample coverage
follow run history rather than the refundable budget; job reports count outage attempts
separately and leave them out of request timings. A pending pause keeps its first reason
and an active run stays `pausing` until its workers finish.
Request timeout or queue delay differs from window focus. The profile's
`reasoning_effort` is `default` (server behaviour), `none` or `adaptive`. `none` sends
`reasoning_effort="none"`, and for llama.cpp also `chat_template_kwargs.enable_thinking=false`,
because templates such as Gemma's enable thinking for any system prompt. `adaptive`
(llama.cpp only, policy `adaptive-v1`) sends a per-record `thinking_budget_tokens` of 64
plus the source length, half the length of included dialogue references and 64 per
reference, capped at 1,024. Dialogue references are fitted first; the budget is then
reduced to the remaining safe context instead of dropping references or failing, and the
reduction is recorded. The budget is added to `max_tokens` and to the safe context
estimate, so thinking cannot consume the answer's output budget. Results and job reports
record the mode, budget and the size of separately returned reasoning, never its text;
report metrics include failed attempts such as `output_truncated`.
Unsupported combinations are refused before any request. Default profile serialization
omits the field for compatibility, and a changed mode needs a matching reviewed pilot. Requested settings do not
prove server behavior; no model/server starts or downloads automatically.
The synthetic connection test uses the selected context, output and temperature
settings. Only one runs at a time. The Model page shows its elapsed time, names usual
causes after 30 seconds (a shared graphics card, unlimited default reasoning) and can
cancel it, which closes the request; closing or switching projects cancels it too. Its
result adds the whole request's time, generated tokens and tokens per second. llama.cpp model discovery reads the running per-slot `meta.n_ctx`, never
the model's training context. Client context settings do not resize server slots;
server context and parallel-slot configuration must provide the requested budget.

### Source order and neighbouring dialogue context

Version 0.6.0 adds the optional `source-window-v1` generation setting. It is off by
default, and absent from legacy profile JSON. All engines still use one queue,
provider, validation and review pipeline. Enable **Use verified neighbouring
dialogue** in advanced model settings to order review pages/new jobs by evidenced
source segments and provide at most two preceding/two following source utterances.
Pilots remain representative category/length samples; only their execution order
changes. Independent requests may finish out of order.

Pilot selection reads the eligible category/length-ordered inventory once, retaining
the earlier deterministic sampling and exclusions. It does not repeat the full sort
for every sampled offset. Cold context reconstruction finishes before the short
atomic queue transaction. Preparation reports its sample/context stages before any
HTTP request, prevents duplicate starts and supports immediate UI cancellation.
The Qt bridge sets thread-safe cancellation/shutdown events before queuing backend
commands; bounded Python checks and a preparation-only SQLite progress handler let
the busy backend stop, roll back an unfinished queue and close safely. SQLite stays
on its owning thread. A cancelled reconstruction cannot become a cached unknown-order
fallback. Closing never starts a late prepared job, and cancellation of a new
preparation cannot cancel the previously selected job. Resumed cold-context jobs
settle cancellation through the existing queue; source/review history is preserved.

**Evidence boundary.** `dialogue_context.py` reconstructs accepted Ren'Py records
from complete local snapshot bytes and compares their identities/text/block/slots.
Original-source neighbours must be consecutive accepted say statements at the same
indentation in the same member. Every other logical statement is a barrier:
labels, conditions, menu headers/choices, jumps, calls, returns, loops, Python,
presentation commands, unknown syntax and excluded/empty dialogue. Indent changes
and `_ren.py` conversion markers also cut segments. Blank lines and comments do not.
This deliberately supplies local source context, never a claimed playthrough or
guessed cross-file control-flow graph. Template-only input proves adjacency only
between slots in the same native translation block; location comments cannot link
blocks or authorize reads. Global string keys retain multiple-occurrence semantics
and receive no arbitrarily chosen dialogue window.

Unity/I2 term keys, categories, asset/table order and TextAsset line positions do
not establish a conversation. These currently retain isolated translation, as do
missing, imported-only or incompatible snapshot mappings. A future bundled reader
must separately prove conversation/subtitle relationships before enabling windows.
No executable game inspection or per-game ordering heuristic is introduced.

**Request and state contracts.** References contain source text, speaker and relative
position as reference-only JSON data. They never become additional output targets,
translations, drafts or instructions. Existing exact-ID, token, format and fixed
native-output checks apply unchanged. Each window has a four-utterance/8-KiB cap;
the provider removes whole, farthest references deterministically until the existing
conservative message/schema/output budget fits. If none fit, the original isolated
prompt is used; target text and output allowance are never shortened. Review shows
the candidate window and warns that request budgeting may reduce it. Attempt and
translation metadata record policy version, frozen snapshot, reference identities,
actual request digest, reference count and budget omissions. Pilot reports include
reference/fallback/budget metrics alongside format failures, retries and latency.

Schema 6 transactionally adds `job_context_sources` after a consistent schema-5
backup. Jobs freeze local source bindings; retries/resume/concurrency use the same
source-only evidence, independent of previous translation completion. Changed
neighbourhoods prevent resumed jobs and in-flight acceptance; a matching new pilot
is required for bulk work. Identical re-extraction retains the context fingerprint.
Context policy/evidence participate in pilot identity; request digests distinguish
effective windows. Job indexes are connection-local caches, and the review's story
order and windows are a disposable cache file (see [Review read path at
scale](#review-read-path-at-scale)); neither is a source revision. Stable IDs,
historical context, drafts, translations, approvals, old job profiles, portable
formats and installation receipts are not rewritten. Context changes never
regenerate or approve existing work automatically.

**Evaluation and expansion gate.** Run `tests/test_dialogue_context.py` first, then
shared Ruff/mypy/pytest, relevant C# checks and package/help audits. Fixtures cover
branch/menu/loop separation, flow and excluded-syntax barriers, comments, file and
conversion boundaries, template slots, repeated keys, source-order pagination and
filtered reference independence, injection, budgets, snapshot changes, identical
re-extraction, concurrent completion, retry/reopen, portable fallback and backed-up
legacy migration. Review an isolated-versus-context pilot on synthetic ambiguity,
pronouns, speaker voice and terminology before claiming naturalness improvements;
compare schema/token failures, retries, truncation and latency as well as human
judgment. Synthetic transport checks prove routing and invariants, not model quality.
Keep isolated mode available and do not enable uncertain source capabilities.

The scope follows official [Ren'Py translation units](https://www.renpy.org/doc/html/translation.html#translation-units),
[control flow](https://www.renpy.org/doc/html/label.html) and the
[I2 language-source model](https://www.inter-illusion.com/assets/I2LocalizationManual/LanguageSources.html).
This feature adds no extraction, runtime or installation capability.

### Review read path at scale

Review pages of large projects (about 114,000 records) read through caches that return
the same page content as the plain queries for the same database state. This adds no
capability and changes no stored record.

- **Generations.** `review_cache.py` keeps the complete ordered unit IDs of up to eight
  filter/order combinations and the sidebar values (totals, adapters, shareable
  availability, categories) per review data generation `(total_changes -
  neutral_changes, PRAGMA data_version)`. Any write on the project connection, rolled
  back or not, and any commit by another connection starts a new generation. A *warm*
  page is a repeat within one generation: only the shown rows are read. Inside a
  transaction the cache is bypassed and stores nothing. Editor draft put/discard run in
  `neutral_transaction()`, which writes only `editor_drafts`, so autosave keeps pages
  warm; draft commit and every other write invalidate. Project connections use a
  64 MiB SQLite page cache.
- **Search prefilter.** An in-memory index of casefolded or Turkish-folded source
  revisions, translation revisions and keys returns a superset of the matching units;
  the unchanged `LIKE` condition is still applied. Both folds never produce ASCII
  uppercase and are idempotent, so the ASCII-case-insensitive `LIKE` over folded text
  equals a substring test of the same folded strings. The plain scan is used inside a
  transaction, for needles with NUL or patterns over 50,000 bytes (the same error
  surfaces), without JSON1, above 20,000 candidate units, and when the index passes its
  256 MiB budget (checked while it is read). Bulk previews and the local reviewer keep
  the plain scan. This replaces the planned FTS5 trigram index: FTS5 would still need
  Python-folded text for Turkish and `ß`, cannot serve needles shorter than three code
  points, and needs schema triggers or a separate sync protocol.
- **Persisted story order.** `<project>/cache/review-context.sqlite3` stores, per build
  key, the exact `snapshot_windows()` result of each Ren'Py binding (zlib-compressed
  windows and their run/position). The key covers the snapshot metadata text, the
  binding descriptor text, the context version, the Unicode database, the interpreter
  and the derivation code: source digests recorded when each derivation module is
  imported (not the files as they are later) and `canonical()`'s loaded bytecode; a
  standalone build uses its executable's digest. The file is disposable: WAL,
  `user_version` 1, its own connections, never attached to the project database, and
  not part of migrations, backups, portable files or packages. A file of another format
  or project, or with damaged rows, is deleted (only its own names inside `cache/`) and
  recreated; when that fails, the review uses the in-memory order of
  `dialogue_context`. Missing builds run off the event loop, one per key; a closing
  session cancels and awaits them and never reopens the file. Jobs keep their
  connection-local evidence path.

## Ren'Py native-template integration

### Feasibility and first supported input

Ren'Py provides native dialogue translation blocks and string `old`/`new` tables.
This makes a bounded native-template adapter a practical first step. It does not
make every installed Ren'Py game readable. The following scope is a design decision;
the reader, versioned text rules and staged native export are implemented for the
subset below. The default recipient ZIP adds text and helpers to the original folder
without copying or overwriting existing files and needs a reviewed create-new plan:
format 3 for the matching pinned 8.1.2 build, and format 4, a static-evidence pilot
on a full game copy, for original-source builds that match a
[runtime family](#renpy-runtime-families). Legacy translated-copy packages remain
supported.

Original-source reading now verifies the relevant lexer, parser, label/block,
native-ID and source-order function contracts as bounded syntax trees. The audited
behavior family comes from pinned upstream 8.1.2 and 8.3.6 source comparisons;
version text alone does not enable it. Unknown or altered contracts fail with the
specific missing behavior. The old exact 8.1.2 profile remains available when engine
source is absent, preserving prior projects without enabling new source dialects.
Python 2 source semantics remain unverified. Native templates have their own grammar
gate. Templates and format-3 ZIPs keep the exact 8.1.2.23090503 runtime gate; format-4
ZIPs use the runtime family gate with static evidence only.

| Input | First Ren'Py milestone |
| --- | --- |
| Loose native `game/tl/<language>/*.rpy` templates | Implemented strict subset; selecting one file reads the complete language folder |
| Existing populated template translations | Shown read-only in history with language/file provenance; never selected, assigned a target language or approved automatically |
| Loose original `.rpy` scripts | Audited symbolic-source behavior family, with the legacy pinned profile retained; reads the complete supported source scope |
| `_ren.py` | Separate verified block-conversion contract, original byte/span mapping and explicit literal keys; Python is never executed |
| `.rpa` archives | Bounded RPA-3.0 primitive indexes and source/compiled pairs; audited source order permits a disjoint basename union; overlapping sources refuse reading |
| `.rpyc` compiled scripts | Detect/report only; no unpickling, engine import, decompilation or execution |
| Python, screen/style code, images, audio, custom text generators | Report exclusions; do not translate arbitrary literals or run code |

An absent template is an actionable limitation, not an empty successful extraction.
Original sources can also supply the bounded behavior-verified subset below.
Do not run Ren'Py's launcher, translation generator or dynamic string-capture mode
against a game to manufacture input. Extensions need their own grammar,
mapping to native translation identifiers and coverage evidence. Do not substitute
string-table fallback for dialogue translation without declaring its changed semantics.

The current parser accepts UTF-8 with an optional BOM, single- or double-quoted
single-line literals, narration or one ASCII symbolic speaker with optional ASCII
character attributes, removals and temporary `@` attributes, exactly four-space
statement indentation, paired original say comments, and `old`/`new` tables. Literal
escapes are `\\`, `\"`, `\'`, `\n`, legacy `\r` and fixed `\u000d`; new output
uses `\u000d` for carriage returns. Dialogue literals collapse raw repeated spaces
before decoding and use escaped spaces to preserve them; `old`/`new` literals use
Python string-literal space rules. These distinct fixed grammars match the pinned
engine. A fixed `nointeract` suffix is supported; source comments and target statements
must have identical structure. Recognised unsupported blocks are excluded whole and
counted by kind: voice/nvl groups, `extend`, literal speaker expressions and other say
clauses (`with`, `id`, arguments), dialogue with unsupported text syntax, and
language `python`/`style` blocks, which are skipped as data and never run or exported.
String pairs with unsupported text syntax or an empty key are counted alone. Excluded
blocks still need one matching source comment per statement. Any exclusion makes the
input partial in its report, capability evidence and staged manifest. Other escapes,
triple quotes, unrecognised statements, duplicate keys in one file and incomplete
blocks reject the whole source set. The original bytes and
character spans remain in source snapshots. Native IDs must be unique across files;
conflicting global string candidates reject extraction. Source-location comments
grant no filesystem access. Changed dialogue structure invalidates affected approvals.

Template reader bounds are 128 files, 2 MiB per file, 8 MiB total, 4,096 directories
and `.rpy` files (50,000 entries in all), 16 directory levels and 10,000 records per file. The shared worker enforces timeout,
cancellation and 32 MiB IPC limits; the parent reparses bounded current bytes against
the worker result. Previously active missing templates or another active template
language set block activation, preserving existing history instead of resetting it.

### Original-source behavior family

The bundled `renpy-scripts` reader parses original UTF-8 bytes as data. It accepts
single-line narration and ASCII symbolic speakers with character/temporary attributes,
`nointeract`, explicit IDs, local labels,
alternate labels and local/dotted call-from labels. New extractions use
`renpy-symbolic-say-v3`: a speaker may also be `NAME(.NAME|[INT])*` (at most eight
segments, no inner whitespace, no zero-padded or negative index) whose first segment
is not a statement or reserved word and whose segments are not Python keywords, and a
speaker glued to its literal (`e"..."`) shares the spaced form's code and serial.
`call ... from` and label parameters, `hide` and the colon accept the engine's
whitespace and continuations, and a call-from name with `__` that starts with `_` sets
only the alternate. Opaque literals in Python blocks and `$` lines (docstrings) are
`ignored:python_opaque_literal` evidence; one the engine's `scanstrings` would read
(an argument of `_()`, `__()` or `_p()`, also `u`-prefixed or beside other literals)
stays a counted exclusion.
`renpy-symbolic-say-v4` (new extractions) adds three forms, each matching the audited
`Say.get_code`/`create_translate` rules of 8.1-8.3:
- a plain double-quoted literal speaker (`"Name" "text"`, also glued): printable ASCII
  without `" % ; [ \ ] { }`, at most 256 characters, kept verbatim with its quotes in the
  ID code, the record and the context, never squashed, decoded or translated (Ren'Py's
  own string scan does not extract it);
- say arguments of one to four distinct `keyword="string"` pairs (no prefix, backslash,
  positional, starred or Ren'Py-keyword names), with `nointeract` and `id` in any order;
  the ID code uses the engine's canonical `(k="v", ...)` text and clause order;
- `\u` escapes with 1-4 hex digits, decoded as `Lexer.string` does; a bare `\u`, a
  decoded CR or a refused control character stays counted.

Literal speakers and arguments additionally need the separately pinned
`parse_arguments`, lexer and `ArgumentInfo.get_code` contracts
(`say_features: renpy-say-literal-arguments-v1`); without them those forms stay counted.
Refused forms keep their v3 exclusion kinds and register serial suspects under
the engine's equivalent key, so a later identical accepted say cannot take the base ID.
A form only v4 reads that hits such a suspect keeps its v3 decision instead of refusing
an extraction v3 accepted. Under v4 a raw CR inside a literal is dropped and a bare `\u`
is deleted, as the engine does; every other v3 decision, ID and context is unchanged.
Workers receive fixed say/tag flags, so a stored v2 or v3 snapshot rereads with its own
grammar. Engine 8.6.1 argument canonicalization, `with` clauses and other argument
forms remain counted exclusions.
Hidden labels retain their
parser scope without replacing the translator's preceding label. Native dialogue
IDs use the audited canonical say/label/MD5/serial-allocation rules. Explicit literal `_()` calls and
direct menu choices/captions use global string keys; dialogue does not fall back
to string tables. Screens and Python blocks contribute only explicit literal `_()`
keys. Comments, quoted examples and arbitrary literals cannot introduce statements.
Menu headers follow the audited `menu_statement` and label-name grammar: spacing,
continuations and bracketed arguments over several lines are accepted, only the label
name affects identity, a non-ASCII menu label is counted like an unsupported label
statement, and shapes that grammar rejects refuse the member with a precise reason.
Menu say statements before choices retain implicit `nointeract`; say statements
after choices or mixed with captions refuse the member because lexical processing
does not prove the engine's reordered serial allocation. Other suffixes, voice/nvl groups,
multiline/backtick/raw literals and unsupported text syntax are excluded with counts.
Custom statement registration refuses the source set. Private-name munging (`__`)
is diagnosed and excluded until its configuration-dependent mapping is verified.
Tabs inside comments are opaque; tabs outside comments/literals refuse reading,
and unsupported text controls are excluded. This is not a general parser or
compiled-script reader.

One complete original-source scope owns one logical source with object sentinel `-1`;
original member bytes, hashes, offsets, native IDs and location occurrences stay in
its snapshot. Selection covers all supported loose/archived sources. Audited
`_ren.py` views retain original line/character spans; the old conversion refuses a
BOM, while the verified newer form handles it. Archives require matching RPC2
source footers, including the `_ren.py` to `.rpyc` basename mapping. No executable
object is opened. Effective source basenames follow the audited loader's order;
overlapping paths or `.rpy`/`_ren.py` basenames fail instead of guessing priority.
Mixed scopes retain per-member container provenance. The legacy source profile
still refuses multiple containers. Compiled-only omissions remain visible.

Original input is staged as a bounded inventory, then read/parsed one member at a
time: 2,048 members, 2 MiB per member, 64 MiB total, 250,000 records, 500,000 text
occurrences and eight million aggregate lexical tokens; portable format 3 accepts
the same 250,000 units and history entries. Per-file line/token limits,
128 source archives, 200,000 aggregate archive entries and 128 MiB compiled-footer
evidence remain bounded. Container hashes check cancellation while reading.
Native identifiers are bounded at 2,000 characters and aggregate review context at
128 MiB. Repeated dialogue uses monotonic per-member serial allocation to avoid
rescanning earlier serials; source ordering and native IDs remain unchanged.
The script worker returns only a strict `reader-digest-v1` result of at most 64 KiB:
its report's canonical digest and record, source, member and exclusion counts. The
parent independently rebuilds the current report and compares digest and counts; a
mismatch names both record counts. Truncation, changed order, duplicate paths and
cancellation never return a partial source set, and no report is accepted on the
worker's authority alone. Framed `reader-report-v1` transfer (256 KiB frames, 256 MiB
per operation, depth/node/frame/string budgets and a terminal digest) remains
available for report-transferring workers; no bundled reader uses it now.
Parsed RPA indexes are cached in memory per archive path, device, file ID, size and
modification time, for up to one complete probe (128 archives and 200,000 members).
A cache hit and every member read check the path policy, compare the open handle's
device, file ID and size and re-hash the header and index region, which is
equivalent to re-parsing the index; file IDs alone are not trusted, and a
modification-time change alone keeps a verified index. A changed index is parsed
again. Concurrent in-place rewrites of member data are caught by the probe's
whole-container hashes before and after reading, not by member reads.

Existing logical source anchors survive new earlier-sorting filenames and new
disjoint containers. A missing anchor or another input profile cannot silently retire
the source set. These changes require no persistence migration.

A member that cannot be decoded, tokenized or read by the rules above does not stop the
others: everything it added is dropped, its bytes and hash stay in the snapshot with the
reason (`unreadable`), and it is counted and listed in coverage. Limits on the whole
set, cancellation, custom statement registration and an unverified `_ren.py` contract
still refuse the set. The engine keeps dialogue IDs unique across files, so later says
under a label name that the unread member also declares, and says whose ID it writes in
an `id` clause, are excluded (`ambiguous_after_unreadable_member`). A member that cannot be
decoded or tokenized and mentions text tag registration leaves every self-closing tag
unproven; one refused later still gives static evidence.

Such an extraction, or one where members read before are gone, stores nothing until the
user confirms that exact list. The question names each file and reason and counts all
active, translated and approved records that would leave the active list, also those in
other files; its token binds the project, the missing names, the unread names with their
hashes and those records, so any other state asks again. The command line prints the
complete question and takes the token in `--confirm-source-changes`. Confirmed records
leave the active inventory with their history and return with their translations when
the text can be read again. A member accepted as unread before is asked about again
only when active records would leave and it changed, is gone or hides the dialogue ID of
such a record. A project restored from a
portable file has no stored file list, so its first extraction cannot name missing
files. Missing templates are still refused.

Extraction reports its steps to the desktop: the worker reading, the independent second
reading, the comparison with the project and the storing transaction. The worker writes
`@progress activity done total` lines to stderr in digest mode only; its parent keeps
them apart from diagnostics and uses them for display, never as evidence. Reading can be
cancelled; the comparison and the storing transaction run on the session thread and
cannot.

The same revisions, pilot/queue, approval, portable format 3 and native exporter serve
both readers. The fixed symbolic-say grammar (`renpy-symbolic-say-v2` for templates
and older snapshots, `renpy-symbolic-say-v3` or, for new original-source extractions,
`renpy-symbolic-say-v4`) is
recorded separately from historical parser/identity versions in snapshots, reports and
output manifests. Export, dialogue context and staging reread a source with its stored
grammar (absent means v2), so an existing project keeps v2 until an explicit
re-extraction. The exporter re-emits the speaker only from the verified snapshot,
never from model text, and an additive package's `syntax_version` selects the same
grammar in the recipient validator (absent means v2; other values fail); shared
speaker and source vectors are in `tests/fixtures/renpy-say-vectors-v2.json` and,
for v4 literal speakers, arguments and escapes, `renpy-say-vectors-v3.json`.
Unchanged plain statements retain IDs, context and approvals; structural changes
invalidate affected approvals. Recipient validation compares attributes and interaction
mode as well as the speaker and protected text. Review caches derived context by
immutable local snapshot, retaining hashes/locations/say attributes rather than
original byte payloads; new snapshots invalidate it. Export authority is never cached.
Export re-probes the complete source selection and fingerprints before
and after staging, preserves exact current approvals and emits fixed native grammar.
Original member paths never choose output filenames or executable behavior.

### Detection, contracts and service routing

Add a built-in engine probe above Unity discovery. Report `engine`, version evidence,
container kind, localization format and uncertainties separately. Ren'Py directory
names/extensions are hints; bounded content inspection establishes a template source.
`auto` detection must report ambiguity and allow an explicit engine selection. Manual
selection chooses inspection only and cannot grant installation. Leave existing Unity
projects and legacy report keys unchanged; version any extended report contract.

Reuse `ReaderContext`, `SourceDescriptor`, `SourceSnapshot`, `ReaderResult` and the
explicit registry. Extend validated metadata for non-Unity records deliberately:
prefer a documented not-applicable sentinel for `source_object` when one logical
source per file suffices. If multiple logical sources share a file, update the
file/object association in `result_from_report` before using them. Never overload a
Unity object ID with a line number or translation hash. Persist engine/profile scope
without reclassifying legacy projects from a directory hint.

Add explicit reader/export/deployment dispatch for Ren'Py. Unknown adapters must
refuse deployment; they must never fall through to `I2DeploymentAdapter`. Unity kit
lookup, loader/process assumptions and I2-specific export metadata must stay out of
the Ren'Py route. UI and CLI call the same services and use stable reason codes,
with English fallback diagnostics and localized presentation.

### Static parser and record identity

Use a bounded tokenizer/parser, not regex replacement across script files. First
support simple generated dialogue blocks with literal speakers/narration and
`translate <language> strings` pairs of quoted literals. Support a tested literal
subset with explicit escape/newline rules; reject unsupported multiline forms,
expressions, dialogue attributes or statement structure until covered by fixtures.
Bound file counts, individual/total bytes, parser nesting, IPC size and elapsed time;
check cancellation and source hashes before/after reads. All paths stay under the
selected root with the existing link/path-escape protections. Keep a source-span
representation and preserve original encoding/BOM, newline style,
comments, indentation and all unselected bytes in the project snapshot.

Generated dialogue templates often keep original text in comments and an empty
translated say statement. Accept only the documented paired-comment form. Require
an unambiguous literal correspondence, statement count and matching speaker shape;
do not mistake an existing target translation for the source. Source-location comments
are display context only, never trusted paths or permission to read another file.
Arbitrary Python, `init`, `translate python`, style blocks, executable expressions,
unknown tags and structurally ambiguous blocks are excluded with reasons. Block
export for an ambiguous source; do not label it a complete result after skipping errors.

Namespace IDs with adapter/parser version, normalized game-relative logical source and
record kind. Dialogue identity uses the native translate identifier plus verified
statement slot; string-table identity uses the exact decoded `old` key including
`{#context}`. Keep source revision hashes separate. Preserve distinct dialogue
contexts even when their visible strings match. Detect duplicate native IDs across
files and conflicting global string mappings across the selected language set.
Repeated identical string keys may share one reviewed mapping with all occurrences
recorded; conflicting translations block export rather than choosing the first.

File relocation or block-ID changes must not silently inherit approvals. Stable IDs
preserve approval only when the source/context and structural mapping remain valid.
Statement insertion, removal or reordering invalidates ambiguous slots; retain old
drafts/revisions as history. Re-extraction commits one complete selected source set
atomically, scoped to the Ren'Py adapter/profile. Missing files and partial reads are
reported before activation. Never merge sources solely by visible source text.

### Ren'Py text protection

Use the explicit versioned Ren'Py format rule `renpy-text-v1` through
every shared call path, including descriptor validation and portable interchange.
Preserve complete interpolation tokens such as `[name]`, indexed expressions and
conversion/format suffixes as opaque data; never evaluate them. Handle nested
brackets, escapes, `[[`/`{{`, text-tag structure/arguments and `{#context}` according
to the supported grammar. Source tokens cannot be changed or invented by the model.

Define a strict allowlist of supported tags with tested pairing/order rules and
explicit treatment of control tags such as pauses, waits and no-wait. Unknown/custom
constructs need diagnostics. Preserve source-authored executable interpolation and
link targets exactly; untrusted translations cannot introduce new bracket expressions,
tags, links, paths or script statements. Literal brackets/braces require explicit
escaping under the format contract, including in manual edits and imports. Keep
Ren'Py string serialization separate from token protection to avoid double escaping.

`renpy-text-v1` is now implemented in generation, review, edits, drafts, approval and
portable ownership. It preserves the exact ordered token sequence, including nested
opaque interpolation with quoted index expressions, `[[`, `{{`, `%%`, line breaks
and `{#context}`. The tag allowlist covers explicitly paired `b`, `i`, `u`, `s`,
`alt`, `noalt`, `color`, `outlinecolor`, `size`, `alpha`, `cps`, `k`, `font`, `a`;
standalone `w`, `p`, `nw`, `fast`, `done`, `image`, `space`, `vspace` have constrained
arguments. Unknown tags, implicit tag closure, dynamic tag arguments and ruby text
are outside this subset. Interpolation/tag nesting is bounded to 32 levels, tokens
to 8,192 characters and text to 1,000,000 characters. Fixtures follow the upstream
8.5.4 documentation, not a claim that a particular engine build has been run.

`renpy-text-v2` is a descriptor rule: dialogue records keep `renpy-text-v1`, and
string-key records (`original_key` beginning `string/`) also protect Python printf
conversions such as `%d`, `%(name)s` and `%.2f`, because game code may apply `%` to
them. The space flag is excluded so prose such as `100% done` stays text, mapping keys
must be identifiers, and `str.format` braces remain unsupported Ren'Py tags. v1 tokens
and printf conversions each keep their own order, so `%%` may move around a conversion
(Turkish `%50`). In a format template a bare `%` may not be added or removed. Known false positive: `50%off`
contains the conversion `%o`. Every v2 acceptance is also a v1 acceptance. New projects
start with v2. Existing projects keep their persisted rule; only an explicit
re-extraction with `--format-rules renpy-text-v2` (or the session's `format_rules`)
upgrades every Ren'Py descriptor, refuses while any job is unfinished, invalidates only
string translations, retired ones included, that fail the new rule, records a
`format_rules_upgrade`
snapshot. Downgrades are refused. Newer rules join the pilot identity, so an upgrade
needs a new reviewed pilot; v1 projects keep their existing pilots. Approval rechecks
the current rule. Native export records the rule; v2 recipient packages declare
`format_rules`, and the recipient refuses unknown values and enforces printf tokens in
string blocks. Shared vectors in `tests/fixtures/renpy-format-v1.json` and
`renpy-format-v2.json` run against the Python validator and the recipient tokenizer.
The recipient deliberately stays stricter for ruby brackets anywhere and for UTF-16
length limits on astral characters; these pinned cases fail closed at review time.

`renpy-text-v3` is a descriptor rule that adds balanced custom text tags: dialogue uses
`renpy-text-v3-dialogue` (v1 plus custom tags) and string keys `renpy-text-v3` (v2 plus
custom tags). A custom tag has a name outside every built-in engine tag, so ruby,
`plain`, `shader` and the other unsupported built-ins stay rejected, matching
`[A-Za-z][A-Za-z0-9_]{0,31}`, and an optional ASCII value of 1-256 characters from a
fixed set without quotes, `%`, `<`, `>`, brackets or braces. It must close explicitly in
stack order; unbalanced custom tags stay excluded and counted (self-closing tags: see
v4 below). Open and
close tags are opaque tokens ordered with the v1 tokens, so a translation cannot drop,
add, move or change one. Each distinct tag in a source adds the review code
`custom_tag_review:<name>`, because the game's tag function may transform the enclosed
text; the code needs no new review-check version, since earlier rules accept no custom
tag. Every v1/v2 decision and token list is unchanged under v3. Readers need the rule
before reading: extraction resolves the explicit, persisted or default rule first,
readers accept custom tags only under v3 and declare that rule in their descriptors, and
ingest refuses a result read under another rule. Ingesting a base reading directly into
a new project keeps v2. New projects start with v3. Existing projects keep their rule
until an explicit re-extraction with `--format-rules renpy-text-v3`, which follows the v2
upgrade steps: it rechecks translations containing `{` (and, from v1, string keys with
`%`), invalidates only those failing the new rule, records `format_rules_upgrade` and
changes the pilot identity. Export rereads with the stored rule, packages declare
`format_rules: renpy-text-v3`, and the recipient accepts custom tags only under that
declaration. `tests/fixtures/renpy-format-v3.json` runs against the Python validator and
the recipient tokenizer.

`renpy-text-v4` (`-v4-dialogue` for dialogue; new projects) adds standalone custom
tags. A custom open tag with no matching close tag in the same text is a standalone
token; every v3 text keeps identical tokens, and a balanced `{name}...{/name}` keeps its
v3 meaning even when `name` is registered as self-closing. A reader accepts a standalone
tag only when static evidence names it: a prepass over the members that mention
`custom_text_tags` records direct `config.self_closing_custom_text_tags["name"] = ...`
and `config.custom_text_tags[...]` assignments in the body of an `init [N] python:`
block (`_ren.py` views included); the accepted names are the self-closing ones that are
not also span tags. Any other mention of either dictionary (dynamic keys, `.update`,
`del`, `define`, `$` lines, conditional or string-named access) makes the evidence
`unresolved` and accepts no standalone tag; more than 256 sites or 64 names do too.
Other standalone tags keep the existing "must close explicitly" exclusion. Snapshots
store the evidence, export rereads must reproduce it, staged and package manifests list
the names under `self_closing_custom_tags`, and the recipient accepts a standalone tag
only from that list under `format_rules: renpy-text-v4`. Masked standalone tags have
marker kind `text`, since the tag function inserts content. The upgrade from v3 is an
explicit re-extraction (desktop: the Ren'Py text-rule upgrade option of the extraction
step, cleared after one extraction; command line `--format-rules renpy-text-v4`); by
construction it invalidates no v3 translation, and like any re-extraction that adds
units it needs a new reviewed pilot. Jobs must not hold queued records across a rule
change: the desktop lists unfinished jobs before it reads anything, and the agreed jobs
are cancelled in the transaction that stores the extraction, so a failed or cancelled
extraction keeps them. A job that the user has not seen listed is never cancelled. The
command line refuses such an upgrade. Downgrades are refused. Template input reads v4 as
v3 with no evidence. `tests/fixtures/renpy-format-v4.json` and
`renpy-custom-tag-evidence-v1.json` run against the validator, the reader gate and the
recipient tokenizer. Package formats and runtime families are unchanged.

The escaped literal percent `%%` keeps its count but not its position: target languages
write the percent sign before the number and move clauses, so it may move across other
protected tokens, which still keep their order. Ren'Py applies `%` formatting to say
and menu text while `config.old_substitutions` is on (the engine default, checked in the
8.3.7 SDK), so a dialogue line with a `%%` escape is a format template too: a bare `%`
may not be added or removed. The recipient tokenizer in `renpy-copy.ps1` applies the
same rules, and the shared format vectors cover them. When `%%` escapes are the text's
only `%` use, the model sees each as the plain `%` it displays instead of an opaque
marker (with a marker the local model wrote its own `%` next to it and failed every
attempt); the reply must contain exactly that many `%` signs, each escaped again on
restore.
Presentation-only tags
(`presentation-tags-v1`) are a project text policy listing custom tag names the user has
confirmed only colour or size text (at most 64, custom tag names only, never engine
tags). Listed tags raise no `custom_tag_review:<name>`; format checks are unchanged.
Content-addressed versions are stored in `project_settings` (`presentation_tags` and
`presentation_tags:<version>`); saving marks nothing for regeneration and keeps stored
issues and approvals. New Ren'Py candidates, attempt runs, policy and batch review
entries and the quality audit record `presentation_tags_version`. The Glossary page
edits the list; its read-only detector, `presentation_tag_candidates`, counts custom tag
names in active Ren'Py records and decides nothing; `set_presentation_tags` saves.

Fixed control markers (`control-markers-v1`) are a project text policy for literals
that a game's own code tests in displayed strings, such as `" (disabled)" in caption`
or `caption.split(" (tooltip)", 1)`; translating one silently changes game behaviour.
The policy is validated data, never code or a per-game list: at most 32 exact literals
of 1-64 characters without brackets, braces, `%`, backslashes, line breaks, control
characters or `__UT_`, none containing another, each with a role. `suffix`: where the
source ends with the literal, or with it and only whitespace, the translation ends the
same way with exactly that whitespace. `separator`: each side stays empty or nonempty
as in the source, a whitespace-only first or last side stays identical (so a leading
marker stays leading), and the text after it stays translatable. For both, every occurrence outside protected tokens keeps its count
and its order relative to the v1 tokens, so a marker cannot be translated, moved across
a tag, interpolation or line break, dropped, duplicated or added; the check applies to
records with Ren'Py rules (dialogue and string keys) and is the hard issue
`control_marker_mismatch`. The model sees each occurrence as an ordinary `__UT_`
protection marker; a reply that changes one fails as `control_marker_error`, which is
retried like other protection errors and counted in job reports. Manual edits, history
selection, approval, approve-all, bulk review, translation memory donors and native
export staging apply the same check, and review rows flag stored translations that
break it, so an approval made before the policy is kept but cannot be re-approved or
exported. Content-addressed versions are stored in `project_settings`
(`control_markers` and `control_markers:<version>`), so no schema change is needed.
Saving marks records whose source holds an added, removed or re-roled marker as
`control_markers_changed` policy impacts without changing translations, approvals or
drafts, and the active version joins the pilot source fingerprint, so a new reviewed
pilot is needed; bulk readiness then reports `control_markers_changed`. Revisions and
attempt runs record `control_markers_version`. Without a policy, prompts, checks,
metadata and fingerprints are unchanged. The Glossary page edits the list and its
detector, `control_marker_candidates`, proposes literals from static evidence: it
decodes the stored, hash-verified members of the current complete `renpy-scripts`
snapshot (nothing is imported or executed), finds one-line string literals tested
with `in`/`not in` or passed first to `split`, `partition`, `replace`, `endswith`,
`startswith`, `find`, `index`, `count` and their variants (comments and f-strings
skipped), and keeps literals with a letter and a symbol that occur outside protected
tokens in at least one record, with file/line evidence, record counts and a suggested
role (separator for split-like and `startswith`/`removeprefix` uses, suffix otherwise). Proposals are saved only by an explicit
`set_control_markers`.

### Export and separate deployment gate

Stage a fresh tree under the project, with native `.rpy` translation files, a manifest
of source hashes/parser versions/coverage and exact approved revisions. Require an
explicit mapping from project language tags to Ren'Py language directory identifiers;
`tr` and a game's `turkish` identifier are not interchangeable. Ren'Py's default
`None` language is not an ISO source-language code. Never infer English from it.

Serialize only allowlisted translation statements using fixed emitter logic and
quoted string literals. Never copy executable template blocks into generated output.
Keep the byte-preserved source snapshot separate from the installation candidate.
Export to a separately chosen target language namespace; the supplied template
folder is a read-only input and must never be replaced during installation.
Only approved replacements are applied: retain the verified original source for
unapproved dialogue slots and omit unapproved string mappings; do not ship empty
template placeholders or preexisting unreviewed target translations as approved output.
Reparse output, verify token/structure invariants and current source hashes, and
publish atomically into a new directory. A changed source/draft/approval blocks staging.

An additive `game/tl/<language>/` tree is a candidate installation route, not a
compatibility guarantee. Conflicts may exist in loose files or archive contents and
native IDs, not just at the destination path. If a clean target namespace cannot be
verified (including relevant archives), installation remains unknown/unsupported.
Native files also need a usable language-selection path. Verify the game's existing
language menu or another separately designed user-controlled route; do not inject
arbitrary startup Python or force a persistent language silently.

Ren'Py may compile `.rpy` into `.rpyc` and produce runtime files. Before enabling
deployment, establish version-specific sidecar/cache behavior, original-file hash
effects, process detection and rollback/removal semantics on a synthetic Ren'Py
fixture and a selected real build. Define exact owned additions in the plan/receipt.
A same-name generated file is not ownership proof; unknown or modified sidecars are
preserved. Do not delete by extension or broadly exclude caches from inventories.
The additive installer guarantees no original-file overwrite during installation
or removal. User-launched gameplay can update normal saves, caches and bytecode;
there is no promise of a write-free game session or rollback of gameplay data.
The recipient's reviewed-plan/identity service surrounds the shared native exporter;
it does not reuse Unity loaders. If unowned compiled translation sidecars exist,
removal stops before deleting any patch files, since orphaned `.rpyc` files could
keep translations active. Users must separately review those exact sidecars.

The implemented exporter rereads the complete source set through the bounded native
reader and compares local snapshot bytes, source identities and structural revisions.
It requires exact current approvals and rejects native editor drafts. Imported source
descriptors alone cannot establish local export authority.

Refusals fail fast without weakening that path. `renpy_export.preflight` runs the
database checks (language, sources, namespace, text rules, drafts, selection,
approvals, formats, control markers, conflicting global strings) in one read
transaction with the transaction's messages, then `check_inputs` hashes the files the
latest snapshots recorded: a changed selected source file gives the changed-source-set
refusal, any other recorded file the stale-snapshot refusal. Both run before the source
probe; packages run the database checks before build gates and inventories, and the
input check before native staging (format 4 reuses the inventory digests and also
requires each recorded file to be a bound input, archive or engine file).
`export_preflighted` then repeats every check against fresh rows and a fresh source
read. When several refusals apply, the cheapest is reported first with its unchanged
message; a changed script that no longer parses now gets the changed-input refusal
instead of a reader error. A file added by an update is not in the recorded
fingerprints, so it is still refused only by the probe.

The caller maps the project's target language to a non-default native identifier
different from the input namespace. Files use fixed generated names under a fresh
project `exports/renpy-<id>/game/tl/<identifier>/` tree. UTF-8/LF output is reparsed;
byte-preserved input snapshots remain separate. Unselected dialogue blocks are omitted;
in selected blocks, unselected slots retain source text. Unapproved string keys are
omitted. Global keys are emitted once with all occurrences recorded; conflicting
approved mappings block even an explicit subset export.

Large output is sharded by complete translation blocks and paired string entries.
The target is 1 MiB/4,000 records per shard; a single intact block may use the
2 MiB/10,000-record file bound. The export is capped at 512 files/64 MiB. Unsharded
outputs keep their names and manifest format 1; sharded outputs use numbered fixed
names and manifest format 2 with a per-source `files` list. Recipient ZIPs accept
both formats, compare protected structure across all payloads, and reject duplicate
native IDs/string keys across files. ZIP manifests are bounded at 32 MiB.

The manifest binds the language mapping, input hashes, exact approvals, parser/text
versions, emitted/fallback/omitted coverage and exclusions. Final source, database,
output and manifest checks precede atomic directory publication. Failed exports retain
only a pending directory; existing exports are never replaced. This does not prove
load order, language activation, fonts or installation support in a game.

#### Font glyph coverage diagnostic

**Check game fonts** (`font_coverage`, Ren'Py projects only) is static evidence, not a
font route. It collects the characters of approved and current candidate translations
and current drafts (stale drafts are counted only) plus fixed target-language letters
(`letters-v1`), and reads loose `.ttf/.otf/.ttc/.otc` files under `game/`, members of
verified RPA archives and `renpy/common` engine fonts with `font_cmap.py`: a bounded
pure-Python sfnt/cmap reader (formats 0/4/6/12, best-cmap preference; last-resort and
other formats are unknown) that never imports fontTools and turns malformed input into
a fixed reason. Glyph 0 and ids past `maxp` count as missing. Script lines that name a
font file (string literals and `{font=}` tags in verified sources) are listed as
"named in", never "used"; dynamic and unresolved references stay in the report.
Links, saves/caches and dot entries are skipped; files, archives, archive members, faces,
time and entries are capped, fonts past a cap are counted rather than listed, and a
collection is `covered` only when every face was read (the summary follows face 0 or the
face an `N@file` reference names). The report is written to `snapshots/font-coverage-<id>.json`
without translation text; Unity projects report `not_checked`. Replacing fonts is not
supported.

### UI and CLI

#### Desktop design foundation

The desktop is a local translation workbench: source preparation, candidate
generation, human review and approved delivery are separate activities. Navigation
must expose that sequence without implying that generation approves a translation
or that extraction establishes installation support. Existing session commands,
draft flushing, pilot gates and explicit confirmation dialogs remain authoritative.

Version 0.7.0 uses a persistent grouped workflow sidebar, a compact
project summary and a page heading with one next-step shortcut. Reusable shell,
section, disclosure, action-menu and editor components live under `ui/`; presentation
components own no project state or backend policy. Secondary tools use labelled
menus and expandable sections, not a wall of equally prominent buttons. Menus
must track the enabled state of the underlying action. Review prioritizes a
resizable record list and labelled source/translation editors, with reference and
check details in an alternate inspector tab. Check notices remain visible below
the workspace; the inspector and tooltips retain their complete plain text.
The supported minimum window is 900 × 740; narrow tables prioritize source and
translation, retaining the full selected key and category filter. Saving, approval
and draft status remain distinct. Whole-project operations retain their preview and confirmation flows.

Use a restrained warm charcoal palette, off-white text and a muted sage accent;
no gradients. Semantic warning/error colors supplement explicit text. Shared
spacing, borders, focus indicators and typography belong to one theme module.
Long action labels wrap and forms scroll vertically when space is limited;
review panes resize without hiding primary
actions. Keyboard navigation, eight offline catalogs, plain-text rendering of
untrusted content and existing UI-language/project-language separation are required.
Validate synthetic populated and empty screens, long localized labels, smaller
windows, draft/history/approval workflows and a fresh standalone Windows package.

| Surface | Implemented behavior and remaining limits |
| --- | --- |
| Project | Independent source/target tags; Texts chooses an inspection engine and Export requires an explicit native target identifier |
| Texts / discovery | Desktop engine/template candidates; reports retain input/container evidence and coverage/exclusions with independent capability results |
| Review | File/block/speaker context, source keys and format diagnostics; existing drafts/history/pilot/approval; template text is read-only provenance |
| Export | Project JSON, Unity payload/runtime, native Ren'Py and additive ZIP actions; native actions flush drafts and require current approvals |
| Apply to game | Desktop session installation remains Unity-only; Ren'Py uses the ZIP's own reviewed recipient plan, with no Unity fallback |
| CLI | Shared scan/probe/extract plus `export-renpy` and `export-renpy-zip` with explicit `--language <identifier>`; old commands/options/report keys remain supported |

Keep advanced engine details out of the ordinary translation flow unless they explain
a choice or blocker. Add all new UI messages to the eight catalogs and update guides
when the feature exists; do not present planned controls as already available.

### Native installation ZIP

`renpy_package.py` wraps the same authoritative native exporter. For the pinned
8.1.2 build with one root game EXE (format 3), it inventories required immutable build files,
checks the target namespace in loose files and archives, freezes current approvals
and revalidates inputs, drafts and staged ZIP bytes before publishing a fresh file.
The ZIP ships approved text, fixed installer/launcher source and its MIT notice;
no game assets, binaries, model, project, save data or absolute sender path is included.
Unapproved source string text is omitted from package evidence.

New UI/CLI exports call `export_install_package`, which returns format 3 for the
pinned build and format 4 for a build matching a runtime family
([Ren'Py runtime families](#renpy-runtime-families)). Format 3 declares
`unitytranslator-renpy-additive`; the fixed `renpy-copy.ps1` dispatches only to the
hash-checked bundled `renpy-additive.ps1`, sharing its path/identity/native-grammar
checks. The recipient selects the original game once. A concrete plan lists only
native payloads, `Play-Translated.cmd`, per-package records under
`.unitytranslator/renpy-additive/<id>` and, for format 4 when exported, the fixed
language selector `game/unitytranslator_language_selector.rpy`. No game assets are copied and no existing
file is backed up or replaced: collisions refuse installation. Root/directory
identity, source hashes, script/archive membership, payload grammar, approval
snapshots and the reviewed plan are rechecked. Create-new handles, held parent
directories and a flushed identity journal protect additions. Incomplete installs
retain their markers; they cannot be adopted as completed installs.

Build verification explicitly omits ordinary saves, caches, logs, receipt metadata
and paired Python bytecode; source `.py` files and source-less `.pyc` modules stay
verified. These are the new package's verification scope, not changes to an existing
original-file inventory. `Play-Translated.cmd` selects `RENPY_LANGUAGE` only when
explicitly invoked, using normal saves. Format 3 injects no startup Python; the only
format-4 exception is the fixed language selector, an init block that registers
Alt+L on every launch ([Language selector](#language-selector)). Gameplay
may update runtime files as usual; the installer never starts the game.

Removal validates the receipt, directory identities and immutable start/plan proof.
Only unchanged receipt-owned text, the format-4 language selector and the launcher are removed, with identity,
single-link and hash checks on the deletion handle. Unknown compiled translation
sidecars block removal before any deletion. Modified/linked additions are preserved
with a partial-removal report; saves and runtime caches are never restored or
deleted. An empty owned language directory may be removed by identity on its handle;
unknown contents prevent that removal. Small audit/support records remain. A new
package can be exported after the old namespace/launcher have been removed.
After a game or AIO update the order is: switch back with Alt+L if added and close the
game, remove the old patch with its own `Remove.cmd`, update the game, extract and
review again, export and install a new ZIP; recipient checks refuse the changed game
(format 4 bound input hashes, format 3 build inventory).

Formats 1/2 and `export_copy_package` retain the legacy independent-copy route,
including its separate saves/logs and ownership-checked removal. Existing ZIPs are
not rewritten or reinterpreted as additive installations. Native export remains
formats 1/2; the format-3 ZIP records that version in `native_format_version`.
Synthetic Windows tests cover the additive route; actual original-root gameplay
and generated-sidecar cleanup remain unverified. Copy pilot evidence does not prove
those behaviors or broader engine compatibility.

## Development roadmap

Observations below come from a 0.7.0 source review and synthetic 100,000-record
measurements; recheck each before implementing it. Everything in this section is
**planned** unless an item says it is implemented in source. It grants no capability
and changes no compatibility claim.

Phase F comes first. Phase C, contract-based coverage, is next: its Ren'Py items
run inside the [broader Ren'Py support](#broader-renpy-support-planned) gates, and
its Unity items then resume [deferred engine expansion](#deferred-engine-expansion).
Phase M and T items may land in slices alongside that coverage work.
Phase D follows the Ren'Py milestone and may proceed alongside the Unity items
of Phase C. Items inside a phase are independent unless
noted. Every item ships with targeted synthetic tests, the shared checks and updates
to this document, Compatibility or Installation. Identities, approvals, drafts,
receipts, legacy payloads, persisted confirmation values and historical metadata are
preserved. Storage changes use the next numbered transactional migration with a
consistent backup; new metadata reads as absent on legacy rows.

### Phase F: foundation

Scale and reliability defects affect every engine and the large Ren'Py sets targeted
by the coverage milestone.

| Item | Observed in 0.7.0 | Planned change and acceptance |
| --- | --- | --- |
| F1 Schema 7 and set-based queries | Only four explicit secondary indexes exist besides key autoindexes; none covers `source_revisions.unit_id` or `translation_revisions.source_revision`. Portable history export issues two scanning queries per unit, about 0.2 s per unit at 100,000 units, and every review page sorts the full inventory. | **Implemented in source.** An additive schema 7 adds those indexes and a review-order index. Portable history export reads two ordered sets with unchanged output, and candidate-only job results are found by their content-addressed revision ID. One migration table and `LATEST_SCHEMA` replace the repeated version tuples. A synthetic 100,000-record test with generous budgets covers ingest, paging, search, history, export and whole-project approval, and reopened schema-6 projects keep all work. Selective search and impact pages and whole-project reads keep their schema-6 scan-and-sort plans, because walking the review-order index for few matches is slower. In repeated synthetic runs, history export fell from a projected several hours to under 2 s and unfiltered early review pages from about 0.4 s to 0.01 s; index maintenance made first ingest about 15-40% and candidate writes about 10-20% slower. Deep pages still pay `OFFSET`. |
| F2 Job resilience | HTTP 429 and 5xx replies whose body matches no specific reason (including 503 while a model loads) fall through to `http_error`, which fails the item permanently and neither retries nor pauses the job. Items are requeued before the backoff sleep, so parallel workers can spend all attempts at once. Closing the app cancels a running job. | **Implemented in source.** Unmatched 429/5xx replies become retryable `server_unavailable`. Outage failures keep history and refund the attempt budget. A record whose own latest five runs are outages, counted across resumes, is failed and left Pending; otherwise consecutive outages spanning more than one record pause the job once they reach four plus the parallel request count, so one concurrent loading wave does not pause it. Records in an outage are claimed last without a queue sort, and retries hold their claim during jittered backoff. Closing or switching projects pauses a running job, keeps an earlier automatic reason, never starts a late prepared job and never cancels a previously selected job; reopening never resumes automatically, and resume keeps the saved-profile and source-context checks. Jobs cancelled by earlier versions stay cancelled. Timeouts still spend attempts. Fake-provider tests cover model loading, rate limits, outage/recovery, a single failing record at one and two parallel requests, a concurrent loading wave, interleaved outages, bounded resumes, claim order and plan, backoff claims, pause reasons, report counts and shutdown. |
| F3 Text-safety gaps | `renpy-text-v1` treats `%%` as its only percent token, so `%s` and `%(name)s` in `_()` string keys are unprotected. `extend` dialogue is skipped without a count. Excluded say statements reserve no native serial, so a later identical statement can receive the wrong native ID. Editing an inactive unit can clear its approval without a version bump. | **Implemented in source.** A `renpy-text-v2` descriptor rule protects printf conversions in string keys only; `str.format` braces stay unsupported tags. New projects use it; existing projects upgrade only through explicit re-extraction, which invalidates only failing string approvals, records the change and needs a new pilot. Descriptor validation, portable format 3, the native exporter and the recipient accept it explicitly. `extend` is counted as `extend_say` and reserves its native serial when its code is computable; other excluded say statements that may share a later statement's base refuse reading with a reason, keeping the previous snapshot; statements in a voice/nvl group are not suspects, because the engine hashes the whole group's code. The rule is recorded as `native_id_allocation` in new snapshot metadata without changing the parser version or dialogue-context evidence. Truncated-digest collisions between non-computable codes remain for C2. Inactive-unit edits are rejected before any state change. Shared v1/v2 vector fixtures run against Python and the recipient, whose multi-name tag acceptance was fixed. |
| F4 Worker boundary | The I2 worker uses `subprocess.run`, post-hoc size checks, plain `json.loads` and no cancellation. The Ren'Py script worker transfers its full report only for hashing. Every RPA member read re-parses the whole index to detect archive changes. | **Implemented in source.** The I2 reader uses `run_json_worker` with strict JSON, the extraction's cancellation, the shared timeout and the 32 MiB IPC limit, and accepts only the Unity worker's own report fields with their types: units need exactly the record fields, 64-bit source objects and string texts. Strict JSON at every worker boundary reports excessive nesting as a value error. Worker failures report the worker's bounded fatal record and the last stderr line, at most 300 printable characters each, with control, format and lone surrogate characters removed; a fatal record after other output lines is still found, and the Unity and TextAsset workers' fatal records now carry a message of at most 1,024 characters. The Ren'Py script worker returns a strict `reader-digest-v1` digest-and-counts result instead of its full report; parent re-verification is unchanged. Parsed RPA indexes are cached per verified archive identity for a whole probe, and each member read checks the path policy, the open handle's identity and size, and the index-region hash. In a synthetic 15,000-member archive, reading every member took about 15 s instead of a projected 36 minutes of per-read index parsing; the per-read path policy check is most of that remaining time. |

### Phase M: maintainability

| Item | Observed in 0.7.0 | Planned change and acceptance |
| --- | --- | --- |
| M1 Structured diagnostics | About 350 backend exception messages are Turkish literals; only a few match catalog entries, so other interface languages show Turkish errors. The bridge sends only `str(exc)`. | **Implemented in source.** All 339 Turkish exception messages, and the installation status and discovery uncertainty texts, are English; parameterized and formerly concatenated messages are `Diagnostic` templates, and `PolicyError`, `ProviderError`, `OperationCancelled` and `GameNotClosedError` are diagnostics. Every exception message is now a reason code catalogued in all eight languages: 841 new catalog keys. Turkish keeps the previous wording where one existed. The first 387 other-language translations were produced and independently reviewed by assistant agents; the remaining 450 keys in all seven languages were translated through the app's own llama.cpp request path with the adaptive reasoning budget (T5) and a user-run local model, checked automatically for placeholders and technical names, and corrected by hand where review found meaning errors. These local-model translations have no full human review. Failures cross the bridge with code, parameters, request token and project ID and are localized by code; stored plain English text with parameters is recognized by bounded template matching. A legacy table of 386 aliases keeps messages stored by earlier versions localizable, with tests that every alias matches its old text and localizes in every language. AST tests reject non-English source text outside documented exemptions, dynamic or uncatalogued exception messages and hidden template parameters. Persisted confirmation values, generated Turkish pilot reports and their issue labels are unchanged. |
| M2 Session and UI structure | `ApplicationSession.dispatch` is one chain of about 50 string commands with repeated guards. `MainWindow.completed` (about 720 lines) handles every page, and `ui.*` is excluded from mypy. | **Implemented in source.** `commands.py` declares each of the 50 unchanged command names with a typed payload (`TypedDict`) and a declarative guard: open project, payload project identity and idle scope (extraction, job or either), checked in that order with the previous messages. Handlers are `command_*` session methods registered by name; unknown `deployment_*` and `editor_draft_*` commands keep their family guard and message. Two commands whose previous checks had a different order (`use_pilot_profile`, `run_job`) keep them in the handler. `MainWindow.completed` dispatches to seven page controllers under `ui/pages/`, which hold the former branch bodies in their previous order; a review compared every branch with the previous method. `Page` names the eight workflow tabs and `REVIEW_PAGE_SIZE` the shared 200-record page. mypy now checks `ui.*`: new UI modules are strict, and `bridge`, `components`, `drafts`, `verify` and `window` have their function bodies type-checked without annotation requirements yet. This found and fixed a `MainWindow.style` attribute that shadowed Qt's `style()` and an `addTab` overload that broke icon tabs. Remaining: annotate those five modules and remove them from the relaxed override. |
| M3 One installer contract | Ownership, process and path checks exist in Python and two PowerShell installers and have drifted. Some deployment activation and preview paths have no production caller. | **Implemented in source.** `resources/recipient-core.ps1` holds the file-identity and process C# types and the path, digest, create-new, journal and game-process helpers once; `recipient_scripts.py` inlines it at one marker line when a package is exported, so every shipped script stays self-contained and its hash pins cover the generated bytes. The Unity patch and Ren'Py copy/additive installers use it. The recipient process check now has Python's semantics: any image under the game root refuses, an unreadable or unmatched image whose name matches an EXE under the root is uncertain, and a game tree that cannot be inspected (links, reserved names, unreadable folders, more than 100,000 entries) fails closed with its own message in both; a folder without any EXE gets a select-the-game-folder message. Per-file checks reuse a closed result for at most one second and never across a typed confirmation, after which every current installer checks all planned destinations again before its first write. Device names match in ASCII only, as on Windows. Python and the core share path and process vectors (`tests/fixtures/recipient-*.json`); Python's name rule was tightened to the core's, and the three remaining differences are documented in the fixtures. Frozen installers built by their own revisions' exporters (Unity patch rc.6, rc.7 and 0.5.0; Ren'Py copy formats 1-2 from 0.5.0; additive format 3 from the 0.6-0.7 line) and the current Python and PowerShell implementations run one ownership scenario suite: exact plans and receipts, conflicts before and after review, clean and partial removal, tampered or relocated receipts, a process under the root during install and removal, a retry after restoring a preserved file and interrupted installs. Legacy behaviour that differs is asserted as recorded behaviour. The unused `prepare_i2_deployment_preview` and `DeploymentService.activate` were removed after receipt and plan searches; the loader-support staging tools and the documented `DeploymentAdapter` protocol stay. Remaining: an interrupted Ren'Py copy or additive install has no receipt yet, so its own Remove refuses and recovery is manual from the journal; the frozen 0.6-0.7 additive installer can leave unreceipted additions when a destination appears during its confirmation prompt. |
| M4 Test and release hygiene | Unity worker parsing has no synthetic end-to-end test, migration tests rebuild old schemas by dropping objects, and privacy and version rules are duplicated across tools. | **Implemented in source.** `tests/fixtures/unity-serialized/` holds small format-17 serialized files and a metadata-only .NET image written by its own deterministic builder from UnityPy's bundled Unity 2017.4 class layouts; the real worker subprocess reads them through the I2 type-tree path and the managed-metadata fallback with the same unit IDs, and truncated or trailing payloads, assemblies and script files fail closed. A strict xfail records the C5 type-tree naming gap. `tests/fixtures/legacy-projects/` holds 11 frozen projects built by the released revisions' own code (schemas 4-6) and by the oldest revision's stepwise SQL (schemas 1-3), pinned by SHA-256 with recorded expectations; copies migrate to the latest schema with consistent backups, unchanged rows, pages, history, drafts and jobs, and injected failures roll back. Migration tests no longer rebuild old schemas by dropping objects. CI runs separate Python and C# jobs (`tools/check.py --python-only`/`--dotnet-only`), a stdlib per-test watchdog (120 s, `@pytest.mark.test_timeout`, `UNITYTRANSLATOR_TEST_TIMEOUT`), step timeouts, a uv cache keyed on `uv.lock` with a SHA-pinned `actions/cache`, and a concurrency group that cancels superseded branch runs but keeps every main run. `tools/release_rules.py` is the one privacy, label, language and version rule module for every packaging tool; source archives accept only the three synthetic fixture trees by path and type, and an sdist entry outside its root folder is refused. `src/unitytranslator/__init__.py` is the one version source (`pyproject.toml` reads it dynamically) and the package description names Ren'Py; `uv.lock` records the project version as dynamic. Remaining: the workflow has not run on GitHub yet. |

### Phase T: throughput and translation quality

| Item | Planned change and acceptance |
| --- | --- |
| T1 Project translation memory | **Implemented in source.** Review > Bulk actions > Reuse translation memory runs `translation_memory_preview`, which reports candidates, matching keys, approved and model donors, conflicts and skips by reason (approved, draft, queued in an unfinished job, already translated, same text, already offered, format check), and `translation_memory_apply`, which requires `user_action` and the unchanged preview token, recomputes the plan in one transaction and refuses any change. Both commands use the project-identity and extraction/translation idle guards. A key is the exact source text (byte-exact, as its source hash) with the effective format rules, category, context, target language and a digest of the record's current verified dialogue window (speaker and neighbouring speakers and source text, not record IDs) when it has one; model donors add their generation-profile fingerprint (the profile without policy versions) and glossary/style versions, which must equal the selected model settings and the active policies. Donors are other records' approved translations of the current source, except approvals awaiting glossary/style re-review, and, only when the user opts in, warning-free unapproved model translations without a draft. Approved donors win over model donors; a key whose winning donors disagree reuses nothing and is reported as a conflict. A record is never its own donor, and a memory candidate, approved or imported, is never a donor. Targets are records without approval, draft, queued job item or (by default) current translation: the candidate becomes the current unapproved translation and the work version increases. An option also adds a history-only candidate to records with an unapproved translation without changing their current text, status or version; the reviewer selects it explicitly. Candidates are stored with origin `import` and metadata `origin_detail: translation_memory`, the key digest, the donor record, key and revision and, for model donors, the profile fingerprint and policy versions; no schema change was needed. Re-applying adds no duplicates: a stored candidate counts as already offered, or is reused as the current translation, only when its text, complete provenance, format rules and review checks version are identical; otherwise a fresh candidate with current provenance and issues is added and older ones stay in history. Review rows, the record details and history label them as translation memory with their donor and say whether a reviewer approved that revision. The action's tooltip and options dialog state that it covers the whole project. Approved-only exports and packages ignore them, portable export marks them unapproved, and job reports do not count them as model output or corrections. **Ren'Py statement key implemented in source.** Ren'Py contexts name their block and slot, so the default key never matches two statements. The option Match equal Ren'Py lines across statements by speaker keys records of the bundled Ren'Py readers whose context has the fixed reader grammar on the exact source text, effective format rules, category, statement kind (dialogue or string), the speaker recorded in the context and the target language, never block, slot, block structure or dialogue window. Its candidates record `memory_version: translation-memory-statement-v1` in their metadata and key digest, so they never share an identity with default-key candidates. Other records keep the default key; without the option previews, digests and tokens are unchanged. **Bulk representatives implemented in source.** Start bulk translation first runs `bulk_job_preview`, which counts the pending records, the records that repeat another pending record's key (statement key for Ren'Py, default key otherwise) and the keys. When some repeat, a dialog offers to send one record per key, the first in record order; it is off by default. `create_job` accepts the choice only with that preview's token and recomputes the plan, so a changed plan fails. The job stores its deferred count under `memory_offer:<job>` in project settings, with no schema change. When every queued record has finished and the job is neither paused nor cancelled, the job offers, in one transaction, its own results under T1 model-donor rules (warning-free, unapproved, no draft, the job's profile and the active glossary/style; an approved donor of the key still wins, so a representative the user approved during the job is offered too) to the key's records without approval, draft, queued item or translation, as unapproved candidates. Offering on completion, not on approval, keeps the review principle: nothing is approved or propagated, and every candidate is reviewed. Records without a candidate (a flagged or failed representative, changed policies) stay pending for a later job. The job status, including live progress, and the report show deferred and offered counts; a cancelled job never offers and says so. Pilot, prototype and page jobs are unchanged. Remaining: matching ignores the review filters and covers the whole project; the statement key has no stricter verified-window tier; a bulk job offers only when all its records have finished, on the backend thread; there is no command-line command. |
| T2 Prompt registry | Prompt files and the profile's `prompt_version` already exist, but jobs accept only `translate-v1` and the provider uses a fixed allowlist. A validated registry admits bundled, read-only prompt versions; profiles and imports select only bundled IDs, never prompt text, and a missing ID means the current bundled prompt (`translate-v2`); stored job profiles always record their ID. A new version may add language names and fixed-template corrective feedback on retries. Isolated pilots compare failures, retries and human judgment between versions. **`translate-v2` implemented in source.** Jobs accept the bundled `translate-v1` and `translate-v2`; new profiles default to v2 and stored profiles keep their version, which joins the pilot, bulk readiness and translation memory fingerprints, so a v1 pilot does not open bulk work for v2. The interface selects the current prompt when a project opens; Use reviewed pilot settings also keeps the pilot's prompt version, so a reviewed v1 pilot can still open v1 bulk work. v2 keeps the v1 reply contract and adds `markers`, one fixed kind per protection marker, never the protected expression: `name`, `title`, `number` or `text` for interpolations and printf conversions (by format spec, then the last identifier through a closed word table: `name`/`fname`/`lname`/`nickname`-like, `title`/`*_title`, `cost`/`price`/`amount`/`count`/`level`-like, otherwise `text`), `percent` for `%%`, `tag`, `line_break`, `literal` for escapes and `fixed` for control markers. Turkish targets also get one fixed suffix rule (a suffix after a marker or kept name follows an apostrophe, never the English 's). Remaining: a registry for non-bundled versions, retry feedback, and pilot comparisons between versions on a real model. |
| T3 Request efficiency | **Implemented in source.** A successful record now costs two write transactions instead of four: the claim and its attempt start commit together, and the result, its revision, the record state and the run record commit together; a failed attempt records its run with any outage refund, and a final failure also releases the claim, in one commit. Recovery is unchanged: a crash inside either transaction leaves the record as before it, and a crash between them requeues it with that attempt charged and the run marked interrupted, as a crash after the former separate attempt commit did. Live progress is kept from each commit with at most one index lookup per record and one job scan at the first report, instead of a full scan at every report. A job owns one HTTP client, shared by its workers, sized for the parallel requests and closed on completion, pause, cancel, error and shutdown; model lists and connection tests keep short-lived clients. With more than one parallel request, a llama.cpp job asks `/props` (`total_slots`), then `/slots`, once through that client with a 3 s limit; size-bounded, type-checked slot counts are kept in run metadata, and when the parallel requests exceed them the run result, live progress, job report and translation page carry an English-template warning without blocking; the job report uses the latest run's settings. LM Studio is not probed, and unknown or malformed slot reports give no warning. Synthetic tests count two transactions per record and no writes outside them, compare live progress with full scans, kill a worker process inside and between the two commits, check pause, cancel and shutdown with a request in flight, and show one pooled client opening at most one connection per parallel request (ten without it for nine records at three parallel requests). Optional micro-batching of short context-free records remains planned: it uses its own prompt version, joins pilot identity, needs a matching reviewed pilot and keeps exact-ID per-record validation. The job report counts a manual edit as a correction only when its revision follows the generated one, not by timestamp. Speed and remaining time use wall-clock time: records per minute and the estimate divide by the union of the stored run spans (`created_at` plus `elapsed_seconds`) of finished records, so parallel requests count once and pauses, restarts and preparation not at all. Stored data is unchanged and older jobs are read the same way; progress adds `active_seconds` and `measured_characters`, `generation_seconds` stays the summed request time, and the job report's project estimate adds `wall_clock_seconds`. A synthetic 12-parallel test compares them with the wall clock. Remaining: the command line has no job command, so command-line users see the warning only in saved job reports; the estimate is not yet checked against a real 12-parallel run; on the user's llama.cpp server writes fell from 4.29 to 2.29 per record and the slot warning appeared at 16 parallel requests against 12 slots (see Compatibility). |
| T5 Reasoning control | **Implemented in source.** With a local Gemma model on llama.cpp every request reasoned for about 300-850 tokens, even for a seven-word message, so one-line records took about 40 s each at 12 parallel requests and some failed as `output_truncated`; the app could only switch reasoning off, and only for LM Studio. The profile now offers server default, off (LM Studio and llama.cpp) and an adaptive llama.cpp thinking budget that grows with record length and dialogue references and is reserved on top of the output budget. Job reports summarize budgets and reasoning size so the effect can be compared on the user's own records. Effort levels (`low`/`medium`/`high`) are not offered: the measured template ignored them. |
| T4 Review QA | **Deterministic checks implemented in source** as `review-multilingual-v7`. v7 adds four review hints: `english_possessive_review` (an English 's left after an interpolation, parameter or name in targets that do not write it, Dutch and English excluded), `masked_word_review` (asterisk-masked words, circle or block runs and grawlix not in the source), `untranslated_english_review` (two distinct English function words in a Latin-script target, minus a per-language list of real words such as Turkish her and can, or a copied run of three Latin words in another script; skipped for unchanged text, preserved names and name categories) and `tag_span_review` (Ren'Py: visible text moved into, out of or around top-level tag spans, split into lines at top-level line breaks and self-closing tags; in each line the outside text taken together and each span's inside must stay empty or nonempty, so verb-final reordering around a span passes; emphasis tags count as text and a moved suffix control marker is left to its hard check). Turkish cues accept more negative forms (-mA- verb forms, yok, yasak, sakın, kimse) only to excuse a missing negation, never as an added one; -mAsIn counts only word-final and the bare -mA/-mAm only at a clause end, because the affirmative verbal noun shares those spellings (gelmesini, gitmem lazım). A "değil mi" tag never counts as an added negation; when the English negates it counts, except a comma tag ("Kırmızı, değil mi?") after an English sentence without a negative tag. An English "oh no" before punctuation or the end is not a source negation ("Oh, no one" still is), and condition cues accept en az/en fazla, conditional endings, mi questions, diye, tek and -DIktAn/-IncA. Glossary rules are compiled once per content-addressed glossary version and language pair (`PolicyStore.compiled`, a small in-process cache) and reused by every job attempt and the quality audit. Source terms match with word boundaries, or as substrings in Chinese, Japanese, Korean, Thai, Lao, Khmer and Burmese, which also fixes rules whose Chinese or Japanese source term sits inside a longer phrase. Target terms of a preferred translation accept a closed list of endings per language, documented in `glossary_match.py`: the Turkish plural/possessive/case/-ki/copula chain with an optional apostrophe and final-consonant softening (last word only), Finnish case, possessive and clitic endings, German case/plural endings, Russian and Ukrainian case endings after dropping a final vowel or adjective ending, French, Spanish, Portuguese and English plurals and Italian final-vowel changes; a remainder outside the list is a different word (okul is not ok, Demirci is not demir), and umlaut plurals, consonant gradation, fleeting vowels and compounds are not tolerated. A preserved name must appear verbatim, as written in the rule or exactly as it occurs in the source (an all-caps title), with the same endings allowed; a case-sensitive rule keeps its case and its endings follow the text. The issue code stays `glossary_violation:<source term>`. Relevance respects each rule's scope (see [Shared translation and review](#shared-translation-and-review)). Negation and condition cues are tables per target language (`tr`, `de`, `fr`, `es`, `pt`, `ru`, `zh`) for English sources: broad target cues, look-alike phrases removed first (Russian не менее, Chinese 非常), and the added-negation check off for Chinese; German, French, Spanish, Portuguese and Russian sources to English get strict negation cues only; other pairs skip both checks. `length_ratio_review` flags a translation whose visible length (protected tokens, tags and combining or format characters excluded, whitespace runs counted once, East Asian wide characters counted twice) exceeds source length x category ratio (1.6 for UI/menu/button/label/interface categories, 2.5 for dialogue/description/subtitle/journal-like categories, 2.0 otherwise) x target/source expansion factor (for example German 1.35, Russian 1.3, French 1.25, Turkish 1.15) + 3, when the source has at least 6, 20 or 10 visible units; the thresholds are named constants in `validation.py`. Version change: stored revisions keep their recorded issues and `review_checks_version`, statuses and approvals are not changed or revoked, and nothing is rechecked automatically. New model, manual, import and translation-memory candidates record v7 issues; translation memory therefore treats an older v6 candidate as not yet offered and adds a fresh one. The quality audit (an explicit user action) rechecks current translations with v7 and the active glossary version, reports findings the stored issues lack as new, and changes no revision. **Local reviewer pass implemented in source.** Review > Bulk actions > Run local reviewer calls `local_review_preview`, which validates the selected model settings, counts current translations in the review filters (or an explicit unit list) and checks that the already running server lists the model, then, after a confirmation naming the server and model, `local_review_run`, which needs `user_action` and the preview token; both use the project-identity and extraction/translation idle guards, `local_review_cancel` stops a run, and a running review holds translation jobs and other model requests. Prompt `review-v2` sends one record's source, translation, category and context as JSON data, plus the fixed control markers found in its source (`fixed`) and its relevant glossary rules (`glossary`), so project decisions are not reported as mistakes. Fixed instruction notes are added only where they are true: for fixed markers, for glossary rules, for Ren'Py format rules (square brackets, brace tags, `%%`) and per target language (`LANGUAGE_NOTES`, currently Turkish: the percent sign before the number). When the request does not fit, the glossary gives way first (also to the adaptive thinking budget) and then the notes; each review's metadata records the glossary version, the number of rules and notes sent and whether the glossary was omitted. The glossary version is not part of the reviewer key, so a glossary change does not repeat reviews. A later review of the same revision by the same reviewer (provider, model, reasoning mode, temperature and structured output) under another prompt version supersedes the earlier one in filters, approve by filter, labels and reports (`CURRENT_LOCAL_REVIEW`); the earlier row stays stored and listed with the record. The reply must be one strict JSON object with the requested ID, unique codes from the closed set `meaning_review`, `omission_review`, `addition_review`, `terminology_review`, `tone_review` and `grammar_review`, and an optional plain note of at most 300 characters; unknown codes, extra fields, other IDs, duplicate keys, tool calls or a truncated reply write nothing. Requests reuse the local-address check, the T5 reasoning options with the adaptive budget, structured output and one pooled client per run with bounded parallel requests. Each review commits on its own, so a cancelled run keeps completed reviews and a rerun skips revisions already reviewed with the same settings. The desktop reviews the whole confirmed scope: the preview with `scope` "all" freezes every eligible (unit, revision) pair, and `local_review_run` must repeat the scope and send `scope_count`, the confirmed number of pairs, or the token expires; a legacy preview without `scope` still plans at most 500 records and cannot be widened. A whole-scope run walks its frozen pairs in internal 500-record slices with one pooled client, tries each pair at most once, counts replaced or inactive records as changed and adds no later translations. `local_review_pause` stops taking records after the active requests (progress events report `pausing`); a paused run, or one stopped by an unreachable server, a timeout, a missing model or out of memory, leaves an in-memory resume plan with the untried pairs (the pair that hit the stop first) and the confirmed reviewer, and Resume runs it with cumulative counters and no new dialog. Cancel, closing the project or quitting drops the plan; a new preview of the same filters and settings is the restart resume. Twenty failed records in a row stop a whole-scope run without a resume plan (local context-budget refusals, which send nothing, do not count). A running whole-scope review holds translation jobs with a message that mentions Pause; a paused one holds nothing. No run state is stored and schema 8 is unchanged. An unreachable server or a missing model fails the preview with nothing written; a connection or server failure stops a run. Schema 8 stores one `local_reviews` row per translation revision and reviewer (prompt version, provider, model, reasoning mode, temperature and structured output; the address is recorded too); text, revisions, stored issues, statuses and approvals never change. Review rows, record details and history show the codes as Local reviewer: meaning and so on, with the model and prompt version, only for the revision that was reviewed, so an edit leaves them behind. Job reports and the quality audit count them under `local_review`, apart from `issue_counts`. Remaining: codes are hints to check, not verdicts; correct Turkish shared person endings ("alıyor ve gidiyorsun") are often reported as errors, and prompt notes about them did not help; codes filter Review records and are excluded from approve by filter unless included, but never block single or page approval; portable export, shareable packages and the command line ignore them; real-model evidence is one small synthetic run and whole-scope runs over 345 LR2 translations with pause and resume (see Compatibility); a whole game has been run only with a local stub server. |
| T6 Fixed control markers | **Implemented in source.** A validated project text policy `control-markers-v1` keeps literals that game code tests in displayed text (for example a menu choice ending with ` (disabled)` or split on ` (tooltip)`) exactly, as described under [Ren'Py text protection](#renpy-text-protection): masked like protected tokens, checked for count, order relative to tags, suffix position and separator sides in generation, edits, approval, translation memory and native export, with the issue codes `control_marker_mismatch` and `control_marker_error`. A read-only detector proposes markers from the verified snapshot's code; the user confirms them on the Glossary page. The version joins the pilot identity; projects without the policy are unchanged. Remaining: the policy covers Ren'Py rules only; portable files and shareable packages do not carry it; the command line has no policy command; the detector's lexer is line-based and proposes only literals with a symbol; the prompt does not say that a masked suffix must stay last, so on LR2 6 of 376 marker records failed closed when the model moved a Turkish final verb after it (see Compatibility); `translate-v2` (T2) names such markers `fixed` but does not yet describe their roles. |

### Phase C: contract-based coverage

Support is defined per mechanism, such as an I2 layout family, Unity text components
or the Ren'Py translation framework, not per game. For new support, author-side
allowlists (build hashes, exact version strings, company/product profiles) give way
to checks on the user's own files: the app checks statically that the files carry
the structure a reader depends on and that runtime entry points match a verified
family contract, or it refuses and names the missing contract. A static match is
not runtime proof. A contract-matched build without runtime observation gets no
compatibility claim and at most an experimental installation route; installation
always needs current approved revisions, a concrete reviewed create-new plan and
owned-removal checks. Engine families are verified with synthetic games built from
official tooling rather than a growing list of commercial titles; real games remain
private regression references. Reports distinguish verified families,
contract-matched builds and unsupported inputs with reasons. Where a format proves
that a failed record cannot change other records' identities, serials, grouping or
order, that record is excluded and counted; otherwise the whole set is refused as
before. Existing pins stay valid for the projects and packages created under them,
and existing projects keep their recorded reader, profile and legacy report keys.
Game-specific support such as the bundled Krypta reader and runtime, with its
validated data profile, stays optional and is not the basis of support.

Items are in priority order; C1 runs alongside the others.

| Item | Planned change and acceptance |
| --- | --- |
| C1 Engine family matrix | A developer-side step outside the app, after explicit user authorization for each download, license activation, SDK or Editor run and synthetic-game launch: build small synthetic games with pinned official Ren'Py SDKs across 7.x and 8.x and with Unity Editor LTS versions under the user's own license (Mono first). The app itself never runs a Ren'Py launcher, compiler or translation generator. Contract digests per release become validated data with provenance, summarized in Compatibility. Only derived vectors, fingerprints and minimal synthetic data whose license permits redistribution enter the repository, with notices; engine or player binaries and Unity built-in resources never do. CI never downloads SDKs or uses real games. Acceptance: at least one pinned release per claimed family. |
| C2 Ren'Py compiled-ID cross-check | For sources with a paired `.rpyc`, a data-only opcode scan, never unpickling, confirms that each computed dialogue ID occurs exactly once in the compiled file, using the slot and string forms C1 records per family. This is additional evidence for dialogue identity; it does not replace engine-source contracts for string keys, escapes, block grouping or source order. Sources without a paired `.rpyc` keep the current checks. Ren'Py 7 dialogue becomes readable only after C1 establishes its family, and Python 2 string semantics stay unsupported until separately verified. The persisted `renpy-script-8.1.2-v1` parser label stays unchanged as source identity, and a separate versioned dialect record names the verified family. Acceptance: synthetic vectors with a shifted serial fail. |
| C3 Ren'Py runtime family gate | A new recipient ZIP format binds to the script-bearing files whose IDs were computed and to a runtime family whose translation loading, language selection and `.rpyc` sidecar/cache behavior C1 verified with synthetic and separately authorized pilot evidence, instead of one build string and every build file. **Design change:** C1 has not run, so builds that only match the static contract now get an experimental pilot route on a full game copy (as the contract-based expansion text above allows), while the runtime-verified installation that this item requires stays pending C1. Recipient checks still require a clean target namespace and refuse conflicts across loose files and archives. Formats 1-3 keep their checks. Installation still needs the package's frozen current approvals and a reviewed create-new plan. Acceptance: synthetic recipients with the same runtime contract and unchanged script files pass; a changed loader function or script file is refused with a reason. **Implemented as package format 4 with static evidence:** `export-renpy-zip` and the Export page produce format 4 when the build matches a family of the validated, versioned table `renpy-runtime-families-v2.json` ([Ren'Py runtime families](#renpy-runtime-families)); the pinned 8.1.2 build keeps format 3, and other builds are refused with the changed function's name. The package binds script-bearing inputs under policy `renpy-script-inputs-v1`, the root EXE that has a `<stem>.py` launcher, that launcher (whose game-folder, common-folder and search-path functions are family contracts) and the family's engine files (including `renpy/bootstrap.py`), refuses a Python 2 runtime layout and a game root that would redirect the engine's base or game folder or run `environment.txt`, and binds the approval selection by count and SHA-256 of `evidence/approvals.json`. Both families are `static`: a package and `-ReviewOnly` are available, but installation needs `Install-Pilot.cmd` (`-Pilot`) plus the typed word PILOT, is documented as a pilot on a full game copy, and records `runtime_family_status: static` and the notice in plan and receipt; removal keeps REMOVE. A `runtime` status needs recorded C1 runtime evidence in the table and a recipient that lists that family; none exists yet. **Language selection (B6):** Ren'Py stores the selected language, so after one translated launch normal launches stay translated and no environment value restores the original. Format-4 packages therefore add a fixed, app-authored language selector (Alt+L) as the in-game way back to the untranslated script language when its separate selector contracts match and the game neither conflicts nor sets its own default or fixed language; otherwise the package is exported without it and names the reason ([Language selector](#language-selector)). Its runtime behavior is unverified until a separately authorized pilot. |
| C4 Ren'Py input breadth | Template input reports unsupported blocks such as `extend`, `voice` and `nvl clear` as counted exclusions and is never presented as complete. A new text-rule version may protect balanced unknown source tags as opaque tokens with a per-tag review diagnostic; allowlisted tags keep their pairing rules, and unbalanced custom tags stay excluded (self-closing tags with static registration evidence are read under `renpy-text-v4`). As in F3, existing units keep their rule until explicit re-extraction, which invalidates only affected approvals. Voice/nvl groups and say suffixes follow verified vectors. Discovery budgets count only relevant files. New snapshots store source bytes in content-addressed storage through a numbered migration; existing snapshots move only with verified byte and hash equality or stay as they are. Last, a data-only `.rpyc` reader for compiled-only games maps an allowlist of class names to plain records and never constructs objects. Acceptance: each unsupported block is counted, and tag vectors pass in the exporter and recipient validators. **In progress: parser side and tag text rule implemented.** Template input excludes recognised unsupported blocks whole and counts them by kind (voice/nvl groups, `extend`, literal speaker expressions, `with`/`id`/argument clauses, dialogue with unsupported text syntax, and language `python`/`style` blocks skipped as data); string pairs with unsupported text or an empty key are counted alone. Excluded blocks keep the one-comment-per-statement check and unrecognised statements still refuse the file. Reports gain per-file and total `exclusion_counts` and `coverage_state: partial`, the extraction capability becomes `native_templates_extracted_partial` with `coverage=partial` and per-kind evidence, the parent re-derives the counts, staged manifests record them, the desktop says coverage is partial, and generated output must reparse without exclusions. Files without exclusions keep their previous snapshots and report keys. Original-source menu headers follow the audited `menu_statement`/label-name grammar; menu names resolve like label statements (a local name keeps the global label, an underscore name only sets the alternate, and a nested label or named menu changes the global label only for its own block, as `Lexer.subblock_lexer` does), a primary name outside the ASCII subset is counted like an unsupported label statement, and other shapes the grammar rejects refuse the member. Only the audited translatable registrations (`voice`, `voice sustain`, `nvl clear`) start a voice/nvl group, and a group ends with the block of its head; `nvl show`/`nvl hide` are ordinary statements, and an `nvl "..."` menu item is counted as an unsupported say prefix. Template comments count as generated statements only in generated voice/nvl/extend shapes, so free-text notes stay ignored. `_ren.py` prelude lines and empty literals are reported as `ignored:` evidence and never make coverage or a template report's `coverage_state` partial. `tests/fixtures/renpy-say-vectors-v1.json` pins say-clause and voice/nvl group vectors from an independent restatement of the audited ID rules for both readers; group IDs are not reproduced, since the `UserStatement` code is unaudited. Ren'Py discovery budgets count directories and script, compiled-script and archive files (templates: directories and `.rpy`); every entry still counts against hard bounds of 1,000,000 entries and 30 s (templates: 50,000), which fail closed. A `renpy-text-v3` descriptor rule protects balanced custom tags as opaque tokens with one `custom_tag_review:<name>` review code per tag ([Ren'Py text protection](#renpy-text-protection)); new projects use it, existing projects keep their rule until an explicit re-extraction that invalidates only failing translations, readers accept custom tags only under v3, and the exporter and recipient share `tests/fixtures/renpy-format-v3.json`. Read-only evidence is in [Compatibility](compatibility.md#next-support-boundary). **Original-source breadth implemented in source:** record, occurrence, byte and token bounds sized for about 250,000 records (fail-closed, with a synthetic 250,000-record test), and `renpy-symbolic-say-v3` dotted/indexed/glued speakers, call-from and label whitespace, underscore call-from alternates and Python docstrings as ignored evidence, then `renpy-symbolic-say-v4` literal speakers, keyword=string say arguments and `\u` escapes, and `renpy-text-v4` evidence-backed self-closing custom tags ([Original-source behavior family](#original-source-behavior-family), [Ren'Py text protection](#renpy-text-protection)). Remaining: `{=style}` tags, crossed or unclosed span tags, top-level says before the first label, multiline literals, `with` and other say clauses, content-addressed snapshot storage, the `.rpyc` reader, template input under v3, and package/manifest budgets at that scale (the additive package manifest stays capped at 32 MiB, unmeasured at this scale, and portable files at 64 MiB). |
| C5 Unity content-based selection | Each bundled reader exposes a cheap static detector, and a bounded scan of serialized candidates, including StreamingAssets bundles, reports detected content without extracting it. For new selections, reader choice follows that content; company/product profiles remain hints. A different detected reader for an existing project is reported and needs explicit re-selection that preserves history. Detection never grants extraction or installation. Acceptance: a synthetic I2 object read through the type-tree path reports the same GameObject name as the managed fallback; the suspected empty-name failure, found by code reading only, is confirmed by that test first. |
| C6 Unity static type-tree generator | `managed_schema` replaces its Unity 2017-only gate with explicit Unity version dialects. It resolves inheritance and type references across `Managed/*.dll`, Unity built-in structs, more primitives, non-int32 enums, object references, serialized references and generic fields beyond `List<T>`. It reads both I2 layout families, ScriptableObject sources and text fields of `UI.Text`, TextMeshPro and `TextMesh` in scenes and prefabs without executing game code. Exact byte consumption remains the per-object contract; unknown layouts fail with reasons. Acceptance: synthetic stub assemblies and serialized vectors per dialect, including rejected layouts. |
| C7 Unity ABI-checked runtime | The I2 plugin's compatibility check moves from author-side game hashes to an install-time static check that every type, field and method the shipped plugin references exists in the user's assemblies with matching signatures, together with Mono x64 and loader-family checks. Payloads keep binding to the assembly hash and per-entry source hashes of the build they were extracted from. A second compiled variant covers the `LanguageSourceData` layout family. Installation rules are unchanged. Acceptance: stub assemblies that differ by one member or signature are refused with a reason. |
| C8 Generic Unity text runtime | A bundled plugin with compiled hooks on Unity-owned text APIs (`UI.Text`, `TMP_Text`, `TextMesh`) replaces reviewed, statically extracted source strings, keyed by source-text hash and limited to the component, scene/prefab or asset contexts they were extracted from; matching text elsewhere is left unchanged. Payload data selects strings, never hook targets. Equal source text with different approved translations is reported and excluded. The plugin neither captures nor transmits text, and runtime-composed strings stay out of scope. It targets Mono builds that pass C7-style checks; installation needs current approvals and a reviewed create-new plan, and removal follows owned-addition receipts. Acceptance: stub-based C# tests cover replacement, out-of-context text, conflicts and rollback. |
| C9 Interop export | A fixed bundled writer exports current approved revisions to a named, versioned community runtime text format, such as XUnity.AutoTranslator translation files. It escapes separators and refuses entries the format would interpret as regex, substitution or configuration directives. Equal source text with different approved translations is reported and excluded. It writes no configuration, enables no capture or online translation and makes no compatibility or installation claim. No third-party runtime is bundled, downloaded or installed. Acceptance: a synthetic export reparses under the format's rules and round-trips every exported pair. |

IL2CPP reading and runtime, Godot and Unreal stay outside Phase C; see
[deferred engine expansion](#deferred-engine-expansion).

### Phase D: delivery

| Item | Planned change and acceptance |
| --- | --- |
| D1 Payload refresh | Replaces only unchanged receipt-owned additions with current approved revisions after identity, single-link and hash checks under a concrete reviewed plan, writes a new receipt and never touches original game files. Synthetic tests cover a tampered owned file, a stale receipt and rollback. |
| D2 Loader allowlist | The protected preloader loads only catalog-pinned plugin files by name and hash, as a registered upstream change with matching source and notices. |
| D3 Faster game checks | Single-pass hashing per operation. A stat cache may speed discovery reports but never replaces hash checks at installation or removal. |
| D4 Worker limits | Reader workers run in a Windows Job Object with a memory limit and a minimal environment; the documented boundary remains crash isolation, not an OS sandbox. |
| D5 Package authenticity | Shareable packages carry a signature or a published hash shown before installation. |
| D6 Headless CLI | Pilot, translation and report commands reuse session commands; approval stays an explicit human step in the desktop. |

Capturing text from running games remains outside this plan.

## Ren'Py roadmap

Implementation must also extend source/package privacy checks for Ren'Py inputs,
keeping real scripts/archives/compiled data private while allowing identified synthetic
fixtures. Dependency additions need pinned provenance and matching notices/sources.

R0-R2 implement the initial template-based, export-only increment with synthetic
verification. R4 includes the audited original-source behavior family, `_ren.py`,
large sets and disjoint containers; overlapping load order and compiled-only input
remain planned. R3 has an experimental additive ZIP with synthetic recipient checks;
original-folder gameplay evidence and automatic sidecar ownership remain open.
Read-only inspection of the user-selected Invulnerable 1.10 build
found static Ren'Py 8.1.2.23090503 version evidence and an RPA-3.0 archive, with no
loose translation templates. A bounded RPA-3.0 primitive-index interpreter now
reports member counts/types during discovery and reads individual bounded members
as bytes. It never unpickles objects, imports scripts or writes archive-selected
paths. Other archive variants, fragmented members and executable pickle opcodes
are rejected. The separate original-source adapter reads supported members into
the shared review pipeline. These static checks do not execute the engine.
A separately authorized isolated-copy runtime pilot is recorded
in Compatibility; it does not establish original-folder deployment support.

| Gate | Deliverable and acceptance |
| --- | --- |
| R0: engine boundary | Implemented versioned evidence, bounded input classification, CLI/session/desktop inspection selection and unsupported deployment dispatch. Synthetic ambiguous/unknown/mixed-engine cases and legacy Unity regressions verify isolation. |
| R1: template reader and format | Implemented strict native-template subset, bounded/cancellable worker, source-scoped IDs and Ren'Py token rules. Synthetic fixtures cover comments, escapes, duplicates, malformed/unsupported syntax, missing/partial sources, shared pilot/review, portable ownership and approval invalidation. Real-game template extraction remains unverified. |
| R2: shared workflow and export | Implemented shared pilot/queue/review/drafts/history, read-only template provenance and approved staging with language mapping/coverage. Synthetic round trips, syntax injection, token preservation, stale revisions, mid-staging tampering, restored ownership, multi-file conflicts and UI draft flushing are checked; source hashes remain unchanged. No installation is inferred. |
| R3: additive installation | New matching-build ZIPs add only text and fixed helpers, with one folder selection, reviewed create-new plans, build/input checks and ownership-checked removal. Compiled sidecars block automatic removal. Additive Windows checks are synthetic; actual original-folder gameplay remains unverified. Legacy copy pilots retain their separate evidence. Explicit install/launch actions stay separate. |
| R4: wider Ren'Py input | Implemented audited static source behavior, symbolic attributes, `_ren.py`, bounded large sets, disjoint loose/archive unions and sharded output. Unknown contracts, overlapping containers, multiline dialogue and compiled-only games remain unsupported. Never deserialize executable objects to read scripts. |

R0-R2 define the first export-capable increment. R3 evidence must describe the
actual copy/original installation route. A synthetic template test is not evidence
for a particular commercial game, engine release, font or all scenes. No game input
is needed to implement synthetic infrastructure; missing real-game evidence blocks
only the corresponding compatibility/installation claim.

### Broader Ren'Py support (planned)

This is the next coverage milestone, after [roadmap phase F](#phase-f-foundation):
reusable support across games and verified engine families, not another exact-build
exception. Keep one extraction/review/export pipeline and
extend bundled readers. Invulnerable remains a regression reference; the inspected
LR2 8.3.6 layout supplies a second, larger and mixed-source compatibility target.
Neither game defines the general grammar. The first syntax increment (symbolic
attributes and `nointeract`), audited source-family inspection, `_ren.py` views,
incremental large-set reading, framed transfer and block-preserving output shards
are implemented. The complete milestone, especially wider runtime families and
overlapping/mod source resolution, remains planned.

Discovery classifies loose and archived `_ren.py` separately; verified conversion
and source/compiled pairing enable only its static supported subset. Ordinary
Python is not a text input. Source package privacy checks exclude `_ren.py` and
include the upstream source-behavior notice. Copy packaging refuses private
repository, AI-tooling or credential metadata instead of silently adding exclusions.

**Compatibility decisions.** Detect engine version as evidence, then classify
container, source dialect and syntax features. Treat template parsing, original-source
reading, native dialogue-ID reconstruction, translation, export and installation as
separate capabilities. A supported template grammar need not inherit an unrelated
original-source version gate. Unknown engine versions must not automatically imply
unreadable literal text; conversely, readable candidates do not establish valid
native IDs or deployable output. Report the specific unsupported feature or missing
evidence. Do not replace the exact-version check with unconditional acceptance.

For genuinely version-dependent operations, establish documented behavior families
from pinned upstream source and synthetic vectors, initially comparing the existing
8.1.2 behavior with 8.3.6. Investigate Ren'Py 7 separately before claiming a 7/8 range.
Record which canonicalization, escapes, label/block grouping, serial allocation and
runtime rules differ, including patches that actually change those contracts.
Use a shared implementation when behavior agrees, and explicit dialect branches
when it differs. Version overrides permit inspection only. Package formats 1-3
bind each recipient ZIP to its author's exact source build; format 4 (roadmap item
C3) binds to the engine-loaded script inputs and a contract-matched (static) runtime
family, never to a version string alone. Broader reader compatibility alone never makes a patch
interchangeable between game builds.

**Source coverage.** Extend the data-only parser for common character attributes,
temporary attributes, menu `nointeract`, multiline literals and supported say suffixes
in separately tested increments. Preserve source-authored statement structure and
opaque interpolation; emit only fixed grammar, never model-selected syntax. Verify
native identifiers and block grouping before enabling dialogue export. Do not
substitute global `old`/`new` keys for dialogue that lacks a verified mapping.
Unknown/custom statements and dynamic text require explicit diagnostics and coverage
counts, not arbitrary literal harvesting or an empty successful extraction.

`_ren.py` is classified separately from both `.rpy` and generic Python. Its bounded
reader verifies the static block-conversion contract and preserves original spans.
Importing modules, executing Python, evaluating expressions or deserializing
engine objects remains forbidden. Ordinary `.py` strings and compiled-only `.rpyc`
remain unsupported unless a separate safe, verified reading contract is implemented.
Missing text must remain visible even if another part of a mixed source set is readable.

**Scale and source resolution.** Replace the pilot's aggregate 128-file/8-MiB/10,000-record
constraints with bounded incremental parsing and chunked worker/snapshot transfer.
The original-source implementation now provides this increment with the explicit
bounds above; template-folder and portable interchange bounds remain separate.
Keep per-operation memory, decompression, file, nesting, time and cancellation budgets;
do not merely remove limits or make them unbounded. Stage a complete inventory before
atomic activation. Resolve loose/archive/mod overlaps using verified load-order rules,
with duplicate/conflict detection across the entire effective source set. Multiple
archives or overrides must not silently omit sources or choose guessed precedence.
Native output now preserves complete blocks across bounded shards. The verified
disjoint source union does not establish precedence for overlaps. Large-set
failure/cancellation must preserve the previous active snapshot and all user work.

**Continuity and presentation.** Preserve existing plain-source IDs and revisions when
their semantic mapping is unchanged. Version parser/dialect evidence independently
of stable unit identity where possible. If mapping changes, retain history and
invalidate only affected approvals; use a numbered transactional persistence migration
with a consistent backup if storage changes. Never reset projects to accommodate a
new reader. UI/CLI must distinguish supported, unsupported and unverified capabilities,
show coverage omissions, and keep limits separate from format incompatibility.
Human review, draft flushing and exact approval checks remain mandatory.

**Installation.** Broader reading must not bypass native output validation, clean
namespace checks, explicit language activation or current reviewed file plans.
Extend the native installation ZIP by tested runtime behavior families. Include source
dialect/feature evidence in the manifest and verify it at export and recipient time.
Inspect development/mod folders for private repository, tooling and user data before
defining a copy scope; proposed omissions must be explicit in the new-copy plan,
never silently broaden existing inventories. The additive ZIP has synthetic
recipient checks; original-folder gameplay and automatic sidecar ownership remain
unverified. Game launch and runtime pilots require applicable explicit user action.

Items C1-C4 of [roadmap phase C](#phase-c-contract-based-coverage) order the
contract-based part of these gates; overlapping/mod source resolution and multiline
literals remain as described above.

| Order | Acceptance before declaring broader support |
| --- | --- |
| 1. Compatibility model | Feature/dialect decisions replace the blanket build gate with explicit reasons. Existing pinned behavior stays covered; unsupported/unknown versions cannot obtain deployment authority through an override. |
| 2. Reader coverage and scale | Synthetic fixtures cover attributes, menu groups, escapes, multiline text, `_ren.py` classification, large sets, chunk boundaries, collisions and verified overlay order. Unsupported forms are counted; failure never activates partial results. |
| 3. Identity and export | Native-ID vectors match pinned upstream behavior for each claimed family. Re-extraction preserves unchanged work; changed mappings retain history. Sharded output reparses, preserves tokens/blocks and rejects source/draft/approval races. |
| 4. ZIP and runtime | Recipient validators agree with the exporter for each enabled dialect. Synthetic reviewed install/remove checks pass. Separately authorized copy pilots verify language activation, representative dialogue/UI, saves/cache behavior and unchanged originals; evidence is scoped per runtime/build. |
| 5. Regression and delivery | Ruff/mypy/pytest and relevant C# checks pass, legacy Unity/native projects retain state, and UI/help/eight guides plus source/package/privacy audits match actual capabilities. No untested universal support or full-game claim. |

Do not call the broader milestone complete after adding a second version allowlist
or enlarging constants alone. Demonstrate reusable behavior across distinct source
layouts, including a large mixed-source case, and report remaining feature gaps.
Keep real games, extracted text and user projects out of public fixtures and archives.
Implementation and test evidence must update this document, Compatibility and
Installation rather than creating a parallel roadmap or progress diary.

### Ren'Py runtime families

A runtime family names engine behavior that a format-4 package relies on: translation
loading and string tables, language selection and its stored preference, script
discovery, `.rpyc` read/write and the root launch path. The bundled table
`renpy-runtime-families-v2.json` is data: a format and table version, then per family
an `evidence_status`, contracts, `selector_contracts` (a separate gate for the
[language selector](#language-selector)) and provenance. Each contract is a file, a
normalization kind, a declaration name and a SHA-256:

- `python-ast-v1`: `ast.dump(include_attributes=False)` of one direct module-level
  function or class (or a method of one) after removing docstrings. A declaration that
  is bound twice in its module or class refuses, so a later rebinding cannot hide.
- `python-module-globals-v1`: the module without function and class bodies, so a
  changed import, alias or global assignment is seen.
- `rpy-python-block-v1`: the `ast.dump` of one named definition inside column-0
  `init ... python` blocks of a common `.rpy` file; tab indentation refuses.
- `rpy-file-v1`: the whole common `.rpy` text without blank and comment-only lines.

Files are parsed with `ast` only; nothing is imported or executed. A store name a
contract covers must be bound (defined or assigned) exactly once across
`renpy/common`. The contracts include `renpy/bootstrap.py` (`bootstrap`, which runs
`environment.txt`, and `get_alternate_base`), the root launcher script under the
logical name `root-launcher.py` (the `<stem>.py` beside the one root EXE that has
one: `path_to_gamedir`, `path_to_common`, `path_to_renpy_base`,
`predefined_searchpath`, `main` and its module globals, which `renpy/bootstrap.py` and
`renpy/main.py` call to choose the game folder and the search path), the module
globals of
`renpy/exports/__init__.py` (which bind `renpy.change_language` and
`renpy.known_languages`) and `known_languages`. Ren'Py 7.x (Python 2) and 8.x ship the
same engine source, so the runtime line is checked separately: `lib` must hold a
`py3-windows-*` runtime and no `py2-*`, `python2*` or unprefixed pre-7.5 runtime
folder, in the exporter and in the recipient. The table
validator requires exactly one agreeing provenance record per family, with the
digest of every contract file, refuses a family whose contracts are a subset of
another's, and refuses unknown keys. Matching needs every contract digest to agree
with exactly one family; the version string is recorded as evidence and never
decides. A refused build reports the first differing `file:name`.

Two static families exist, both from the 8.3 line: `renpy-8.3-tl-v1` agrees with the
8.3.6.25022803 engine source and `renpy-8.3-tl-v2` with the official 8.3.7.25031702
SDK; they differ in five delivery contracts (`init_translation`, `change_language`,
`check_language`, `_init_language` and the `00start.rpy` text) and one selector
contract (`py_compile`). Table version 2 keeps the 69 version-1 delivery contracts and
their digests and adds 24 selector contracts per family; a family id and its
`contracts_sha256` describe only the delivery contracts, so runtime evidence recorded
for a family covers delivery, and selector runtime evidence must name the selector
`contracts_sha256` that packages record. The table is generated by applying
`engine_digests` to the listed contract files of each pinned source root (bundled 8.3.6
engine source, official 8.3.7, 8.2.3 and 8.1.3 SDKs) and recording one agreeing
provenance with file digests per family. Digest agreement is in
[Compatibility](compatibility.md#renpy-runtime-family-evidence). A future table
version adds families only from new pinned evidence; a family moves to `runtime`
status only with recorded C1 runtime observations, and only a recipient that lists
that family as runtime-verified installs it without the pilot route.

**Format-4 inputs.** Policy `renpy-script-inputs-v1`, shared by the exporter and the
PowerShell recipient, follows what the engine loads from `game` and `renpy/common`:
dot names are skipped like `renpy.loader.walkdir`; `.rpy`, `.rpym`, `_ren.py`, `.py`,
`.rpt`, orphan `.rpyc`/`.rpymc` (without a source sibling), top-level
`script_version.txt` and `.rpa` archives are bound. Top-level listings include dot
names, so `.rpe`/`.rpe.py` extensions, `.rpi` and hidden `.rpa` archives refuse.
Anything under `<root>/tl/<language>` or named `<language>.rpt`, loose or inside an
archive index, refuses as an existing namespace. Loose scripts and the text members
of every archive (`.rpy`, `.rpym`, `_ren.py`, `.py`, read as bounded bytes and never
unpickled) are scanned: an existing `translate <language>` block refuses, and code
that redefines the language-delivery contracts refuses with `path:line` (or
`archive:member:line`): writes into, or rebinding of, the engine modules that hold
family contracts (`ast`, `bootstrap`, `exports`, `loader`, `main`, `parser`, `script`,
`translation` and every other contract file module of the matched family, except
`substitutions`, whose writes are reported), writes to `config.defer_tl_scripts` or
`config.new_translate_order`, and store-level definitions or bindings of `Language`,
`_init_language`, `add_string_translation` or `_set_script_version`. In plain `.py`
modules, which have their own namespace, only `store.`- or `renpy.store.`-qualified
bindings count. A store-name match counts only as top-level code: matches inside
string literals, comments or open brackets (keyword arguments and keys, also on
continuation lines, using the Ren'Py lexer's logical-line rules) and attribute writes
or reads do not count. In `renpy/common` the same patterns are accepted only on
lines a verified contract digest covers. Game scripts that change string
substitution, the stored language or the search-path environment are recorded as
`engine_overrides`. Compiled scripts without a text source (orphan `.rpyc`/`.rpymc`
and such archive members) are bound by hash but cannot be scanned; their count is
recorded as `static_evidence_gaps.unscanned_compiled_scripts` and shown in the plan
and on the Export page. An archive is bound by size and index digest (header line and
index region), and a script-bearing archive also by its full hash; asset archives are
not read in full. Assets, saves,
caches, logs and private folders are never listed or hashed. A source the extractor
read from a dot folder (from the stored snapshot) refuses, since the engine never
loads it; other files in dot folders are ignored. The launch root must not redirect
the engine: a root `environment.txt` (also one beside a `.app` bundle in the path),
`base/update/version.json`, or a folder that the root launcher's `path_to_gamedir`
would choose before `game` (the executable name and its suffixes after spaces and
underscores) refuses in the exporter, at installation and before each translated
launch. The `path_to_gamedir` rule is the SDK default that the launcher contracts
verify. Paired `.rpyc` sidecars and engine bytecode caches are not bound. The
recipient compares paths, roles and typed words ordinally (PowerShell's default
comparisons are culture-aware), except the receipt's game folder path, which compares
case-insensitively like Windows while the folder's volume and file ID bind it; its launch check is hash-only and runs again before each translated launch,
which clears `RENPY_SEARCHPATH`, `RENPY_UPDATE_STRINGS` and
`RENPY_UPDATE_TRANSLATIONS` and sets `RENPY_LANGUAGE`. One additive language patch
per game folder is supported.

#### Language selector

Ren'Py stores the selected language in its preferences, and
`_init_language` (common `00start.rpy`) selects `RENPY_LANGUAGE or config.language or
_preferences.language` whenever Ren'Py restarts the game (`main.run` calls
`init_translation` at start, on return to the main menu and at the end of the game),
after each load and on replay (8.3.7 also after warp). An empty value
falls through to the stored choice and `None` names a language literally called
`None`, so no launcher can select Ren'Py language `None`. An unused or sentinel name
would render untranslated text (an unknown language has no translations), but
`change_language` stores any name, so that non-existent name would outlive removal in
the persistent preferences, and it skips the `translate None` python, style and block
content and the `None` language callbacks and differs from the game's own
`Language(None)` state. Format-4 packages therefore add a fixed, app-authored selector
instead of an original-language launcher.
`game/unitytranslator_language_selector.rpy` (template `renpy-language-selector-v1`,
ASCII, LF) sits outside `game/tl/<language>` so it also loads in the original
language; its only variable is the validated identifier (`\A[A-Za-z_][A-Za-z0-9_]{0,127}\z`,
not `None`, `python`, `style`, `default` or `strings`) inside fixed double-quoted
literals and one comment. An `init 999 python hide:` block defines a local function
and appends one `renpy.Keymap(alt_K_l=...)` to `config.underlay`, the engine's own
hotkey mechanism: no store name, label, screen or persistent value is defined, nothing
is shown, saves never reference it and nothing changes until the key is pressed.
Alt+L calls `renpy.change_language(None)` when the package language is selected,
otherwise the package language when `renpy.known_languages()` lists it. "Original"
therefore means the untranslated script language (`None`), not another translation
the game ships or a language chosen earlier; like the
engine's `Language` action this clears dialogue history, blocks rollback and, through
`check_language` in `Interface.interact`, shows the current line again. There is no
notification, because the game's `notify` screen is not an engine contract. The
underlay is part of every interaction except those with `suppress_underlay` (internal
render and screenshot prompts). By engine source, modal screens stop events only at
the layers root, so the underlay should still receive Alt+L under modal screens, and
the selector's keymap, appended last, sees Alt+L before earlier underlay keymaps. An
`Input` in a screen gets the key first and passes it on only for left Alt without
SDL text, so Alt+L in text input depends on SDL's text events; it and AltGr exclusion
are unverified.

The selector is a second capability gate. `selector_contracts` cover keysym
compilation and dispatch (`compile_event`, `map_event`, `run`, `Keymap`),
`MultiBox.event`, `Interface.interact` and `interact_core`, `00keymap.rpy`, hidden init
execution (`PyCode`, `Python`, `Init`, the init and python statement parsers,
`py_compile`, `wrap_hide`, `py_exec_bytecode`), the store `config` and `renpy` names
(`defaultstore`) and the language preference. They pin the selected call path, not its
transitive closure: `restart_interaction`, `block_rollback` and the style rebuild in
`change_language` stay uncontracted, as for delivery, and persistent-data saving is
not contracted, so close the game normally after switching. When the selector
contracts match and the inventory scan finds no conflict and no game default or
fixed language, the package adds the selector, its `language_selector` manifest entry with the selector `contracts_sha256`,
and binds the selector contract files as `language-selector` engine files. Otherwise
it is exported without the selector and the result, README and Export page name the
reason. Conflicts are an Alt+L keysym (`alt` or `anymod` with `K_l`, `l` or `L`,
matched on text including strings and trailing comments), rebinding, item or slice writes,
`clear`, `remove`, `pop` or `del` of `config.underlay`, any `config.key_aliases` use,
writes into the selector's engine modules (`display.behavior`, `display.core`,
`display.layout`, `preferences`, `python`, `defaultstore`) or through the store's
`renpy.Keymap` alias (`renpy` is `renpy.exports`, which re-exports the contracted
class) and `renpy.config`, and store rebinding of `_preferences` or `config` (only
the `store.`-qualified form in plain Python modules). A bare name binds the store only
in store scope: `define`, top-level `default`, `$` outside screens and module-level
code of Python blocks and `_ren.py` files; function and class bodies (unless they
declare the name `global`), `python hide` blocks (same exception), `python in` blocks
and screens are local. Python blocks are parsed with `ast` for these scopes and never
compiled; a block that does not parse counts as store scope. In `renpy/common` only
lines that a verified contract covers are accepted. A game script that sets
`config.default_language` or `config.enable_language_autodetect` (other than `None`
or `False`) also omits the selector, with reason `default_language`:
`_apply_default_preferences` (`00defaults.rpy`) applies that language on first run,
and Alt+L could not return to it. A game script that sets `config.language` other
than `None` omits it with reason `fixed_language`, named before the other reasons:
`_init_language` prefers it to the stored choice, so an Alt+L choice would not last,
normal launches may use the game's language and only `RENPY_LANGUAGE`
(`Play-Translated.cmd`) wins over it; the package notice, README and Export page say
so. The scan is best-effort text: compiled-only
scripts, dynamically built keysyms, `setattr` or other dynamic writes, raw key
handlers in creator-defined displayables and macOS `osctrl` are not seen, and the selector would shadow such an
underlay binding. A script, compiled script, folder or archive member already named
`unitytranslator_language_selector` at the top of `game` or `renpy/common` refuses the
export, because Ren'Py merges script names by stem; this replaces screen and label
collision checks, since the selector defines no such names.

The recipient renders the template from its own copy, requires equal bytes in the ZIP
and the manifest digest, writes its own rendering, lists the file and a
`language_selector` entry in the reviewed plan, owns it in the receipt, refuses
existing selector paths, verifies the exact bytes after installation and before each
translated launch, and removes it last, only unchanged and only when the language
folder is gone or empty; while kept, partial or unknown entries remain there it stays,
and the removal report names it in `language_selector_retained`. Its runtime `.rpyc`
blocks removal like the translation sidecars, because an orphan `.rpyc` would keep the
key active; the blocked removal names the sidecars. `Play-Translated.cmd` is
unchanged; within its session Alt+L to the untranslated language lasts until the next restart to
the main menu, load or replay. An app-side init hook could force the
original language at start, but it would write the persistent preference at init,
read the environment in a fixed file and still lose to `RENPY_LANGUAGE` and
`config.language`, so it is not shipped. Runtime behavior is unverified until a
separately authorized pilot on a full copy.

### Deferred engine expansion

After the Ren'Py gates, resume broader Unity methods: explicit JSON/CSV schemas,
another I2 profile, additional TextAsset layouts, Unity Localization String Tables
and bounded AssetBundle/Addressables resolution. JSON/CSV must preserve keys, types,
locale mappings, ordering, non-text fields and encoding under reviewed schemas;
project JSON interchange is not a game-file reader. IL2CPP deployment needs its own
ABI/loader/lifecycle design. Never infer it from Mono extraction.

The planned contract-based Unity work is listed as items C1 and C5-C9 of
[roadmap phase C](#phase-c-contract-based-coverage). It precedes the other Unity
methods above; a further I2 profile or TextAsset layout is added as validated data
on top of C5 detection and the C6 generator. C5 only detects bundled content;
AssetBundle/Addressables resolution remains the item above.

Unreal Engine and Godot testing and implementation are planned after broader Unity
and Ren'Py support. Establish supported engine versions, localization resources,
packaging and safe export/installation behavior before enabling each capability;
neither engine is currently supported. OCR, voices, model training,
automatic downloads, mandatory cloud accounts and arbitrary external plugins remain
outside this plan. Keep engine additions data-driven without executable profiles.

### Official Ren'Py references

The native-template and language-routing assumptions above were checked against
[Ren'Py translation documentation](https://www.renpy.org/doc/html/translation.html).
The protection contract must follow [Ren'Py text syntax](https://www.renpy.org/doc/html/text.html).
[Distribution/archive documentation](https://www.renpy.org/doc/html/build.html#archives)
explains why loose files cannot represent every shipped game. These are current
upstream references, not a verified application compatibility range; pin the exact
upstream version/source used for implementation fixtures.

Symbolic-say canonical vectors reference the pinned
[8.1.2 Say implementation](https://github.com/renpy/renpy/blob/8.1.2.23090503/renpy/ast.py)
and its
[translation ID allocation](https://github.com/renpy/renpy/blob/8.1.2.23090503/renpy/translation/__init__.py).
The audited comparison also includes both tags' lexer, parser and script loader.
`renpy_dialects.py` verifies bounded, non-executable AST fingerprints of the critical
declarations; comments, docstrings and source locations do not change those contracts.
Missing, duplicated or changed declarations refuse the original-source reader.
These are source-reading contracts, not a complete engine or runtime audit.

| Compared behavior | Shared subset or explicit difference |
| --- | --- |
| Say canonicalization and IDs | Supported symbolic shapes share quoting, label/MD5 and serial allocation. The [8.3.6 Say implementation](https://github.com/renpy/renpy/blob/8.3.6.25022803/renpy/ast.py) optionally includes explicit identifiers; canonical ID construction omits that suffix. |
| Translation grouping | Modern `TranslateSay` combination happens after identifier creation; both restructuring contracts are verified. |
| Labels and menus | Label, menu, local/from-label and supported menu-say ordering rules are checked against both parser contracts. Dynamic or ambiguous forms are excluded. |
| Lexer and attributes | The modern lexer reserves extra image keywords. Private-name munging is excluded; logical statements retain bracket and continuation boundaries. |
| `_ren.py` | Both fixed block converters preserve source spans; the newer converter accepts a UTF-8 BOM. Neither executes Python. |

See the pinned [8.1.2 lexer](https://github.com/renpy/renpy/blob/8.1.2.23090503/renpy/lexer.py),
[8.3.6 parser](https://github.com/renpy/renpy/blob/8.3.6.25022803/renpy/parser.py),
[translation restructuring](https://github.com/renpy/renpy/blob/8.3.6.25022803/renpy/translation/__init__.py)
and [script conversion/loading](https://github.com/renpy/renpy/blob/8.3.6.25022803/renpy/script.py).
Ren'Py 7/Python 2 text semantics, unknown contracts and wider runtime behavior remain
unverified. Preserve the bundled upstream license/provenance notice.

## Setup and validation

```powershell
uv sync --locked --extra ui
uv run --locked --extra ui unitytranslator gui
uv run --locked --extra ui python tools/check.py
uv run --locked --extra ui python tools/check.py --with-dotnet
python tools/check.py --dotnet-only
uv run python tools/check_documentation.py
uv build
uv run python tools/check_distribution.py
```

Use targeted synthetic fixtures first, then Ruff/mypy/pytest and relevant C# checks
for shared changes. C# projects require their compatible .NET SDK. `tools/check.py`
allocates a new `.cache/` test directory; never use a running application's directory
as pytest `--basetemp`. Do not repeat broad tests without new changes/failures.
Each test has a 120 s watchdog; raise it per test with
`@pytest.mark.test_timeout(seconds)` or per run with `UNITYTRANSLATOR_TEST_TIMEOUT`
(0 turns it off). The version lives only in `src/unitytranslator/__init__.py`;
packaging privacy rules live only in `tools/release_rules.py`.
CI uses no real games, user projects or models. Clean Windows, physical llama.cpp,
language rendering and gameplay need their own evidence; existing results are in
[Compatibility](compatibility.md). This documentation reorganization is not a new
runtime validation or release.

## Localization, packaging and repository layout

Use English developer identifiers, CLI help, contracts, comments and public docs.
Keep native-language guides and UTF-8 catalogs. `tr(...)` labels preserve `{p1}`/Qt
tokens. Never translate game strings, IDs, model names, paths or persisted confirmation
values as interface labels. Legacy diagnostics require compatibility tests before
rewriting. The default interface language is English; changes apply on restart.

Backend errors are English. A `Diagnostic` (a `ValueError`) carries its English
template as the reason code and its `{p0}`-style parameters separately; a plain
message that is a catalog key is its own code. The bridge sends a `Failure` with code,
parameters, English text, command, request token and project ID, and the interface
localizes it by code, falling back to the English text for uncatalogued details such
as OS or server messages. Stored plain text is matched against current templates with at
most two parameters and against legacy aliases, only up to 2,048 characters. Renaming a template requires a
`resources/locales/legacy-messages.json` alias. That table maps messages written by
earlier versions, which stored data keeps verbatim, to current templates, including
patterned parameters; it never rewrites stored data. Source-rule tests reject
non-English source text outside documented exemptions, and any exception message that
is dynamic, uncatalogued or passes its template parameters indirectly. Generated Turkish pilot reports, their issue labels,
linguistic patterns and the persisted approve-all confirmation phrase are not
interface diagnostics and stay as they are.
Project languages are independent. Tests may set `UNITYTRANSLATOR_UI_LANGUAGE` and
`UNITYTRANSLATOR_CONFIG_HOME` to isolate locale/preferences.

Source help uses `guide/`; wheels bundle `resources/guides/`; new Windows packages
ship `guide/`. Preserve all eight guides. Package/CLI/module names stay `unitytranslator`
until a separate compatible rebranding plan is approved. Keep docs in `docs/`, runtime
source/notices in `adapters/`, and local AI notes/build/game/user data out of public
archives. Local GOAL/AGENTS are short navigation/rules, not duplicate designs.

In the source tree, `docs/README.md` is the documentation index. Design/roadmap/review rules live
here, observed support/release evidence in [Compatibility](compatibility.md), normal
and shareable installation in [Installation](installation.md), Unity runtime internals
in [Runtime components](runtime-components.md), and build steps in
[Windows packaging](windows-package.md). Do not add separate milestone/session diaries.
Legal notices and component provenance remain separate because distribution needs them.

When moving documents, update `tools/package_notices.py` and component-source lists
such as `tools/build_krypta_kit.py` and `tools/package_portable_kit.py`. Check links and guide resolution, build wheel/sdist
in a new output directory, audit privacy and inspect a source ZIP. Never modify
published artifacts or relabel old executables. Preserve matching licenses and source
archives. `.gitignore` does not untrack files; review the index before committing.
No documentation/build task implies commit, push, tag, publication or game install.
