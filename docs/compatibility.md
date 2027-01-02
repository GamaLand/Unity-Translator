# Compatibility

Current version: UnityTranslator 0.7.0. The previous published validation baseline
is 0.1.0 RC7, validated on 16 October 2026. Current Krypta evidence is scoped below.
Source additions described below were validated locally on 23 October 2026; they do
not replace published RC7 artifacts. Krypta installation evidence is scoped below.

## Current support

| Capability | Current status |
| --- | --- |
| Desktop application | Windows x64, Python 3.12 and PySide6 Widgets |
| Model connection | Existing local LM Studio or llama.cpp HTTP endpoint; server/model start is manual |
| Source extraction | Identified I2 Localization structures through UnityPy; a narrow Unity 2017 Mono metadata fallback |
| Krypta FM text sources | Reviewed Unity 2022.3.10f1/Mono build: 442 fields from 34 TextAssets plus 7 journal objective fields from one pinned literal grid; 449 fields total |
| TextAsset export | Staged approved payload files in the project, with original control fields and source hash checks |
| Krypta FM installation | Reviewed experimental UI installation for the pinned en→tr build; limited runtime observation accepted by the user, with remaining screens checked manually |
| Translation languages | Editable language tags, 32 suggestions, independent of the eight interface languages |
| Runtime application | Experimental Mono/I2 plugin with matching game, Unity, managed-reference and binary fingerprints |
| Reference game | An identified build of Warhammer 40,000: Mechanicus |
| Shareable patches | Pinned I2 and Krypta en→tr builds; self-contained runtime, reviewed file plan, no UnityTranslator/Python/model required for recipients |
| JSON import/export | Translation project interchange; not a generic game JSON reader |
| Generic JSON/CSV/XML game files | Planned; not implemented |
| Unity Localization String Tables | Planned; not implemented |
| General AssetBundle/Addressables traversal | Planned; not implemented |
| IL2CPP runtime application | Not implemented |
| Ren'Py | Native templates and audited static `.rpy`/`_ren.py`/RPA-3.0 sources, shared review and sharded staging. New ZIPs add approved text/helpers without copying the game: format 3 for the matching 8.1.2.23090503 build, format 4 as a static-evidence pilot on a full game copy for original-source builds matching a runtime family ([evidence](#renpy-runtime-family-evidence)). Windows recipient checks are synthetic; real original-folder launch/removal remains unverified. Legacy full-copy ZIPs and their limited copy pilots retain their earlier scope. |
| Unreal Engine | Planned testing and implementation after broader Unity/Ren'Py support; no current support |
| Godot | Planned testing and implementation after broader Unity/Ren'Py support; no current support |

Mono/IL2CPP describe code execution backends. Asset containers and localization
systems are separate concerns. A Mono directory, a `.json` extension or an `.assets`
file alone does not establish translation or installation support. The current game
profile is a discovery hint; the runtime kit's fingerprints remain an additional gate.

## What was verified

Version 0.7.0 adds the grouped workflow sidebar, modular presentation components,
shared charcoal/sage theme and resizable review workspace. Eight synthetic locale
checks cover 1360 × 900 and 900 × 740 layouts, long action labels, horizontal
overflow, retained plain source text, navigation and guarded menu actions. A focused
139-test UI/review/export run passed. The final full run passed Ruff/mypy, 1,028
Python tests (one skipped) and the relevant synthetic C# checks. The new standalone
EXE passed isolated-PATH edit/draft/reopen/approval/plural/export/worker checks on
the development machine. This is not clean-Windows, accessibility certification or
new game/runtime compatibility evidence. No user project or game was changed.

The reference game's main menu and Turkish glyphs were verified by the user. RC7's
packaged reader extracted 6,737 French records without errors and without changing
the source asset hash. Synthetic tests cover non-English sources, English targets,
Japanese/Italian/Arabic/Brazilian-Portuguese pairs, regional ambiguity, approvals,
source hashes, memory rollback and right-to-left state selection.

These results do not verify all game scenes, every language's rendering, another
build of the reference game or another Unity game. The standalone synthetic check
ran on a development machine with an isolated PATH, not on a clean Windows VM.
A physical llama.cpp server test and clean Windows validation remain deferred.
Krypta shareable packages use the same scoped plugin with the separately guarded
portable preloader. Synthetic recipient install/remove and source/ownership checks
do not establish in-game validation of this portable combination. The observed
Krypta trial used the external project runtime.

## Language limits

Version 0.6.1 fixes repeated full-inventory pilot sorts and preparation shutdown.
Read-only inspection of the user-selected large Ren'Py project found 93,937 pending
units, a queued 200-record pilot and no model attempts, translations or drafts. On
a private consistent diagnostic copy, the old selector reached only 37 queries in
30 seconds before the diagnostic stopped it; the single-pass selector prepared
the same-size sample in 0.73 seconds. Full cold source-context/queue preparation
completed in 17.7 seconds with zero model attempts. These are local preparation
measurements; all 200 selected identities and their queue order matched the original
saved pilot. They are not model throughput or a universal latency bound. The original
project and game were not opened for writing or translated during diagnosis.
Synthetic checks cover busy Python/SQL preparation, immediate cancellation before
backend dispatch, safe shutdown, rollback, retained old jobs and resumed cold-context
cancellation. Existing identities, approvals, drafts and schema 6 stay unchanged.

Version 0.6.0 offers optional, source-only neighbouring dialogue context. Synthetic
checks establish consecutive Ren'Py source-segment and within-template-block
ordering, branch/flow/exclusion barriers, filtered/paged review, bounded reference
requests and unchanged output validation. Unity/I2, current TextAsset layouts and
imported-only sources retain isolated translation because narrative order is not
proven. This is not a full playthrough order or a verified naturalness improvement.
The evaluation and continuation rules are in
[Development](development.md#source-order-and-neighbouring-dialogue-context).

On 31 October, the shared queue compared eight synthetic English-to-Turkish targets
in isolated/context modes on the user's already-loaded llama.cpp
`Hauhaucs/Gemma4_26B_A4B_Uncensored_HauhauCS_Balanced_IQ3_M` model, with an 8,704-token
server slot, temperature zero and JSON schema. At 2,048 output tokens, isolated mode
completed six targets and context mode seven; remaining failures were truncations.
Repeating both modes at 4,096 output tokens completed all eight without retries,
schema/token errors, tool calls or truncation. Each contextual request retained both
neighbours. Total measured times were 66.6/68.6 seconds; concurrent development work
and this tiny sample prevent performance or error-rate generalization.
Context resolved a metal-versus-leadership ambiguity and clarified phone/injury
references, but a figurative coldness case remained literal in the second comparison
and awkward target grammar remained. This supports optional use, not a quality
guarantee. Source-only malicious-instruction dialogue did not add output records;
interpolation, rich-text markers, numbers and negation survived the completed stress
target. No game text, existing project, server startup, model loading, download,
installation, game launch or translation approval was involved.

Synthetic review checks cover filtered bulk approval of exact source copies across
page boundaries and returning empty translations to Pending without deleting
history or starting generation. Draft/queued/processing exclusions, explicit
confirmation, stale preview rejection and the compact localized menu are checked.
These actions do not establish translation quality or approve records automatically.
Additional synthetic checks cover empty records shared by multiple paused queues,
version-based skipping on resume, preserved job/attempt history and atomic rejection
when those queues or drafts change after preview.

The Krypta FM profile requires English as its source language. Locale mappings are
bound to reviewed serialized references and managed metadata fingerprints, not filename
suffixes. It covers menu, forum/message, key-post and subtitle payloads in three
sharedassets containers. A shared locale source and a malformed forum source are
explicitly excluded; per-source coverage appears in the extraction/export manifests.
Serialized UI labels outside the menu file, user profiles, textures
and hard-coded assembly strings are outside this profile. Extraction/export support
does not mean complete game coverage. The bounded local export check used synthetic
fixture approvals in a private QA project. A later user-reviewed three-label menu
pilot rendered Turkish text, including `ş`, `ç` and `ı`, in the actual game, and original
hashes matched after exit. A later trial applied 449 current approved translations
with the journal-capable binary. Startup/menu, options, transition into gameplay,
pause and Turkish subtitles were observed, and original hashes matched after user exit.
The user accepted this limited observation and will inspect remaining translation quality.
Forum/journal display, language switching, scene reload and full-game coverage remain
unverified. A long settings label overlapped its explanation; control-help labels
outside the profile remained English. Profile revision 2 adds seven English
journal objective literals from the pinned constructor's 4x3 grid. Existing TextAsset
source identities, revisions, drafts and approvals remain intact. The fixed journal
runtime hook compiles and passes synthetic rollback tests but is unverified in-game.

The selected source language must exist in the source data. Exact tags are preferred;
an unambiguous base-language fallback is permitted. An explicit region never silently
selects a different region. Missing/ambiguous columns are rejected. The model must
support the selected pair. Existing custom styles remain user data; review old
language-specific rules before using a different target language.

Existing target font/asset references are retained. No fonts are downloaded or
injected. Font coverage, shaping, right-to-left layout, text overflow and plural
categories still need game-specific review. Existing I2 plural branch structures are
preserved; this is not automatic plural-rule conversion. Semantic negation/condition
heuristics currently cover English-to-Turkish only; universal checks apply to all pairs.

## Reporting a new game

Include the game/version, runtime indicators, detected localization system, a sanitized
compatibility report and the failing step. Do not upload game assets, DLLs, models,
translation databases, personal paths or extracted copyrighted text to the public repo.
An unsupported installation must not fall back to replacing original game files.
See the [Ren'Py roadmap and later engine work](development.md#renpy-roadmap) for the acceptance gates for new adapters and profiles.

## Release evidence (historical)

This consolidates the former release audit. Each row describes checks recorded for
that version, not tests rerun for this documentation change or proof about later
code. Published artifacts and matching source/license archives remain immutable.

| Version / event | Recorded evidence and limits |
| --- | --- |
| 0.7.0 local candidate | Modular desktop workbench, eight-language layout and action checks, 139 focused UI tests, final Ruff/mypy, 1,028 Python tests (one skipped), relevant synthetic C# checks and a fresh standalone isolated-PATH smoke check passed. Existing pipeline/schema/confirmation contracts remain. No real-game translation, installation or launch ran. |
| 0.6.1 local candidate | Single-pass representative pilot selection, visible preparation stages and cooperative cancel/close without starting a late model request. All 200 identities/order matched the original pilot in a private diagnostic copy. Ruff/mypy, 1,020 Python tests (one skipped), relevant synthetic C# checks, eight catalogs/guides and the new standalone isolated-PATH smoke check passed. The original 93,937-record project remained pending with its one queued pilot and zero model attempts, translations or drafts. No game launch/install or real-game translation ran. |
| 0.6.0 local candidate | Optional Ren'Py source windows, safe source ordering and backed-up schema-6 job evidence. Ruff/mypy passed; the full Python run passed 1,010 tests with one skipped, and the final context/cache suite passed 38 targeted checks. Relevant synthetic C# suites passed. The new Windows package passed the isolated-PATH Qt/edit/draft/approval/export/worker smoke check on the development machine. Source/wheel privacy and guide audits passed. The small llama.cpp comparison above is not universal quality, performance, gameplay or clean-Windows evidence. No release publication is implied. |
| 0.5.0 | Shareable I2 and pinned Krypta en-to-tr packages. Synthetic recipient install/remove, relocation, links, changed files, wrong builds, tampering, plan approval and Qt export checks. Both kits' sources/licenses and shared core hash agreement are required. Portable Krypta gameplay and clean Windows remain deferred. |
| 0.4.2 | Reviewed experimental Krypta UI install/remove, readiness bound to the observed plugin hash. A user-approved 449-translation trial showed startup/menu, options, transition into gameplay, pause and subtitles; original hashes matched after exit. Remaining consumers/quality/lifecycle checks were retained by the user. Its then-I2-only ZIP limitation was superseded by 0.5.0. |
| 0.4.1 | Completed projects no longer queue empty pilot jobs; stale requests preserve approvals. Adapter-aware small/runtime-data exports remain distinct from installable ZIPs. Shareable ZIPs were I2-only at that version. |
| 0.4.0 | Built-in contracts, backed-up schema-5 ownership, scoped 449-field Krypta pipeline and approved exports. Recorded 601 Python tests passed, one skipped; Ruff/mypy passed; Krypta C# suites covered 18 data and 27 lifecycle scenarios. Development-machine standalone UI/extraction checks retained original hashes. Runtime evidence at that time was only the earlier three-label menu pilot; later observation belongs to 0.4.2. |
| 0.1.0 RC7, 16 October 2026 | 481 Python tests passed, one skipped; Ruff/mypy and C# payload/hash/language/rollback checks passed. Development-machine synthetic Qt checks covered review, drafts, Unicode, install/export and workers with isolated PATH. Packaged extraction read 6,737 French records without changing the source hash. The user verified the reference game's main menu and Turkish glyphs. |
| Cleanup after RC7, 16 October 2026 | 488 Python tests passed, one skipped; Ruff/mypy and the then-three C# suites passed, including 14 diagnostics and six portable-guard scenarios. Eight localized help actions and seven CLI help checks passed. The then-27 public Markdown files/67 links and source archives were audited. These are historical counts; current layout uses the consolidated documents. |

The cleanup moved user guides to `guide/` and synchronized help, wheel/sdist and
future Windows packaging. Older RC7 ZIPs may keep their original layout. Source
archives excluded local AI instructions, real game/model data, user projects and
build caches. Historical manual evidence never authorizes a new game launch.

## Next support boundary

Original-source reading now uses audited source behavior instead of an exact version
allowlist. Critical canonicalization, ID/grouping, lexer/parser and source-loading
declarations were compared in official 8.1.2.23090503 and 8.3.6.25022803 sources.
An unknown version with matching contracts can be read; missing or changed contracts
refuse reading. The legacy 8.1.2 profile remains for layouts without engine source.
This does not establish a continuous version range or Ren'Py 7/Python 2 support.
Template input and format-3 ZIPs retain the exact 8.1.2.23090503 runtime gate; format-4
ZIPs use the static runtime family gate below.

The static subset supports symbolic attributes/removals, temporary `@` attributes,
`nointeract`, explicit literal UI/menu keys and verified `_ren.py` block conversion.
A menu say before choices retains implicit `nointeract`; reordered or caption-mixed
forms refuse reading. Disjoint loose/archive unions retain provenance and reject
overlapping paths/effective basenames. Compiled-only input, dynamic text, multiline
dialogue, voice/nvl groups and image labels remain unsupported. Exclusions are counted.

Synthetic checks cover native-ID vectors, logical multiline expressions and opaque
block boundaries, source/approval continuity, complete-scope failure, over 32 MiB
reports verified through digest-only worker results, incremental limits and block-preserving native shards. Recipient
checks reject cross-file ID/key conflicts and structure/token injection. An old
project's anchor remains stable when a new filename sorts earlier. Native staging
does not grant installation authority; the
[broader milestone](development.md#broader-renpy-support-planned), including wider
runtime families and overlapping/mod resolution, remains incomplete.

On 18 November 2026, read-only probes checked the C4 parser-side changes; nothing
was launched. The unit-ID/source-hash digests and exclusion counts of LR2 (93,937
records) and of a loose-source 8.3.7 game (4,165 records) were unchanged. An archived
8.2.1 game had refused at one `menu :` header among 3,878 menu statements; it now
reads 13,615 records (8,360 dialogue IDs, 5,255 string keys) from 58 members, with
ten `nvl clear` group heads, 58 multiline/backtick literals, 21 unsupported say literals,
11 unsupported text syntax occurrences and two empty texts counted (its `nvl show` and
`nvl hide` statements are not translatable and are no longer counted as groups). Its
IDs were not
cross-checked against compiled files (C2). Two 8.4.1 and 8.5.1 games still refuse at
unverified engine behavior (C1). Official SDK sample templates were read per language
folder: 8, 11 and 11 of 9, 12 and 12 `the_question` folders (8.1.3, 8.3.7, 8.6.1) and
three of 8, 8 and 10 `tutorial` folders now read, with voice/nvl groups, `extend`,
literal speakers, say clauses, Python blocks, unsupported text syntax and empty keys
counted. The others refuse on unsupported literal escapes, translated blocks whose
structure differs from their source comments, say suffixes, say structures or symbolic
prefixes outside the subset, or (one 8.6.1 `tutorial` folder) a translation identifier
that the SDK file really repeats. Two local games' template folders
still refuse on hand-edited structure (missing source comments, other indentation,
header-language mismatches, unterminated literals); per file, 10 of 12 and 32 of 48
now read instead of 6 and 12. Every template file the previous reader accepted
produced an identical snapshot.

The same day, read-only probes compared base reading (v1/v2 projects) with
`renpy-text-v3`; nothing was launched. Base reading kept the digests and exclusion
counts above. Under v3, LR2 gains 436 string-key records (654 menu-item
occurrences, 880 tag tokens, three distinct tag names) and the archived 8.2.1 game 12
records (3 dialogue IDs, 9 string keys, two distinct tag names), all with balanced
custom tags; every base unit ID and source hash is kept. The loose-source 8.3.7 game
and the readable SDK sample template folders gain none; their remaining text
exclusions are other unsupported syntax.

On 7 December 2026, read-only probes compared the original-source reader before and
after the 250,000-record bounds and `renpy-symbolic-say-v3`; nothing was launched and
the game folders' inventories were unchanged. Every earlier unit ID and source hash
was kept for LR2 (93,938 base, 94,374 `renpy-text-v3`), the loose-source 8.3.7 game
(4,165) and the archived 8.2.1 game (13,615 and 13,627). LR2 gains 19,524 records
(113,462 base, 113,898 under `renpy-text-v3`, 111,179 dialogue IDs); its unsupported
say prefixes fall from 19,150 to 0, says without a label from 377 to 0, call-from and
label exclusions from 48 to 0 and private-name forms from 8 to 1; 248 Python-block
docstrings become ignored evidence, leaving one multiline literal, 262 say suffixes and
80 unsupported say literals. The 8.3.7 game gains 2 records (its two prefixes) and the
8.2.1 game none; 56 of its 58 multiline literals are Python docstrings. One LR2 probe
took about 45 s with a parent peak of about 0.33 GiB (before: 48 s, 0.29 GiB). A
throwaway LR2 project with marker candidates approved through the approve-all path
staged 29 native shards (27.4 MB; 19,115 dotted and 26 indexed speakers) that reparse
with no exclusions and that the recipient validator accepted in 3.3 s; extraction,
approval and staging took 75, 118 and 91 s. Its staged manifest is 36.8 MB; the
additive ZIP, whose manifest is capped at 32 MiB, was refused at the pinned 8.1.2
build gate, so package size at this scale is unmeasured. A later re-run, after
opaque literals in `__()`, `_p()` and `u`-prefixed `_()` calls became counted
exclusions again, kept every unit ID, source hash and exclusion count above for all
three games (no such literals there).

On 21 December 2026, copies of the 113,898-record LR2 project were re-extracted from the
read-only game folder with `renpy-symbolic-say-v4` and then `renpy-text-v4`; nothing was
launched and the game folder inventory (6,715 entries) was unchanged. Measured forms: 250
plain literal-speaker says (36 distinct names, 4 glued; 18 of them with arguments), 30
`(what_style="...")` argument clauses (12 with symbolic speakers), 7 `\u` escapes and 60
statements with self-closing custom tags (36 says, 24 menu choices). The earlier
estimates of 41 tag statements and 4 escapes were low, and 248 of the 249 literals
counted as docstrings were already ignored evidence; the other one is a top-level
monologue before any label. Say v4 alone gives 114,167 records (unsupported say
suffixes 262 to 0, unsupported say literals 80 to 73); the explicit `renpy-text-v4`
upgrade gives 114,226 (+36 dialogue, +23 string keys; 13 unsupported say literals). The
self-closing tag evidence was static, with 8 accepted names and 18 span tags. Coverage
stays partial with 15 excluded statements: 8 `{=style}` tags, 4 crossed span tags, 1
unclosed span tag, 1 top-level monologue and 1 private-name form. All 113,898 existing
units kept their key, source hash, context and revision; none was retired, 345 approvals
and a draft were unchanged and the upgrade invalidated no translation. The 305 new
dialogue IDs match an independent recomputation from the engine's say code rules and
collide with none of the 138,693 existing block and alternate IDs. A copy with all
114,225 approvable records approved staged 29 shards (27.8 MB) that reparse with no
exclusions; the recipient validator accepted them in 5.3 s and a format-4 package
review-only check passed in 6.1 s. One probe took 47-52 s (the same code before: 48-58 s
today) with a parent peak of 0.34 GiB. The loose-source 8.3.7 game (4,167), the archived
8.2.1 game (13,615 and 13,627) and the SDK template folders gave identical results
before and after.

Ren'Py discovery reports engine hints, input/container kind and bounded static version
evidence separately from extraction, translation, export and installation support.
Mixed-engine auto detection requires an explicit inspection selection; this grants
no installation authority. Real-game inspection on 28 October 2026 found an RPA-3.0
archive and static Ren'Py 8.1.2.23090503 version evidence in the user-selected
Invulnerable 1.10 build. No loose `game/tl` templates were present. Bounded literal
index inspection found 2,776 members, including 84 `.rpy` and 84 `.rpyc` files;
only default-language common `.rpym`/`.rpymc` translation modules were present.
Selected source members were read as bytes without engine execution or object
deserialization. The active main menu uses image buttons; its visible labels are
image assets. The text-based `main_menu3` screen is a separate backup. Preferences
contains explicit translatable UI strings. No extraction into a game project,
installation, launch or gameplay was verified by these static checks.

Ren'Py reading supports a strict subset of existing native translation templates
through a bounded worker. Synthetic tests cover paired-comment dialogue, string
tables, token injection rejection, shared pilot/review, source/structure changes and
portable ownership without imported approvals becoming local approvals. This proves
neither full script coverage nor universal Ren'Py input support.
Native export tests cover exact approved revisions, explicit project/native language
mapping, dialogue fallback, omitted unapproved strings, global string conflicts and
rejection of source/draft/approval/output changes during staging. Outputs are reparsed
with the strict grammar and source hashes remain unchanged. The desktop exposes the
same exporter, displays template candidates as read-only provenance and flushes editor
drafts before export. These checks prove local staging, not engine loading or gameplay.
At the initial pinned-reader increment, the original-source reader extracted 9,259 records from the supplied
archive: 8,809 plain dialogue records and 450 explicit UI/menu keys. All 84 source
members matched their RPC2 source-footer digest; all 8,809 generated dialogue IDs
were present as compiled pickle string literals. That static evidence did not
deserialize objects or execute scripts. The archive hash remained unchanged. A new
private project held all records pending and had no real-game translation job.
Reported exclusions include 36 multiline/backtick literals, 38 noninteractive menu
say statements, 12 unsupported source literals, 177 says without a usable label,
1,164 unsupported say prefixes with character attributes, 31 unsupported suffixes
and one unsupported text syntax occurrence. Image-menu text
is outside text extraction. Other versions and multiple containers were unsupported
at that increment. Compiled-only input and overlapping load order remain unsupported.
RPA index inspection alone grants no deployment support.
No Ren'Py engine-version range, full-game coverage or original-root
installation/removal has been verified. See the
[design and acceptance gates](development.md#renpy-native-template-integration).

Three synthetic original-source records were sent through the real shared queue to
the user's existing local `gemma4-12b-qat-uncensored-hauhaucs-balanced` model in LM
Studio. A 512-token output budget truncated two responses; retrying those records
with 2,048 output tokens and requested `reasoning_effort="none"` completed them.
Final candidates preserved interpolation/tags/newlines and remained unapproved.
No model/server was started or downloaded and no bulk game translation ran.

On 15 November 2026 the user's running llama.cpp server (build b12359, 12 slots,
`Gemma4_26B_A4B` IQ3_M) was measured with short English interface messages. Its chat
template enables thinking whenever a system message is present, which every translation
request has; one-line messages then used about 300-850 reasoning tokens. Request
`reasoning_effort` values `low`, `medium` and `high` had no effect;
`reasoning_effort="none"` or `chat_template_kwargs.enable_thinking=false` disabled
thinking, and `thinking_budget_tokens` capped it. For the same 24 messages through the
app's request path at 12 parallel requests: unlimited thinking took 111 s, a 128-token
budget 13.3 s, the adaptive budget 13.7 s and thinking off 8.6 s, where two records
failed the protected-token check; the budgeted runs had no failures, and the budgeted
and unlimited translations differed mainly in wording. With a 1,024-token output budget
and unlimited thinking, 9 of 24 requests ended as `output_truncated` after three attempts.
These are observations for this model and server only.

On the same day and server, 48 synthetic interface lines were translated through the
app's job path at 12 parallel requests before and after T3. Write transactions fell
from 4.29 to 2.29 per record (job start and finish add the remainder). With thinking
off the job took 17.0 s before and 15.5 s after; with the adaptive budget 27.6 s and
27.0 s, so model time dominates. The server reported 12 slots through `/props`, and a
run at 16 parallel requests carried the slot warning. Single runs; timings vary.

On 16 November 2026 the local reviewer (`review-v1`, adaptive budget, 12 parallel
requests) reviewed 12 synthetic English-to-Turkish interface translations on the same
server in 7.6 s. It flagged all six deliberately faulty ones with the expected kind
(reversed meaning twice, a swapped spell name as meaning, an omission, an addition and
a person/number error as grammar), each with an accurate note, and none of the six
correct ones. No status, check or approval changed. This is one small synthetic
sample, not a precision measurement.

On 29 December 2026 the whole-scope local reviewer ran against 345 stored English-to-Turkish
model translations on copies of the 114,226-record LR2 project (llama.cpp b12774, the same
model, 12 slots, adaptive reasoning, 12 parallel requests). Three complete runs, each
paused once and resumed, reviewed every record exactly once with no failures and changed no
other table. Pausing waited 10-12 s for the active requests. A run took 283-295 s, about
0.8 s per record, which extrapolates to roughly a day for the whole game. `review-v1` reported 50
records; by one manual reading about 17 of them were useful. Among the false reports, 9
wanted the fixed `(disabled)` marker translated, 2 rejected the Turkish `%%10` order and 9
rejected correct shared person endings. `review-v2`, which sends the fixed markers and
glossary rules, reported 44 records, about 18 of them useful: 1 marker report and no `%%` report
remained, but shared endings were still reported 8 times; that run's extra note about them
made no measurable difference and was removed. On a labelled set, `review-v1` and the
drafts of `review-v2` found at least 30 of 31 translations with deliberately inserted errors. With thinking off, a review
took about 0.3 s, but 11-13 of 40 otherwise unreported translations were flagged, against 0-4 with
adaptive reasoning. One model, one language pair and one reader's labels; not a precision
measurement.

A read-only inspection of a second local layout, LR2, found static Ren'Py
8.3.6.25022803 evidence, 588 loose `.rpy` files totaling 18,701,812 bytes,
289 `_ren.py` files and 877 `.rpyc` files, with no `game/tl` directory.
The initial reader refused this layout at its exact-version check; the then-128-file/
8-MiB bounds and unsupported `_ren.py` dialect were additional gaps. The current
reader verifies the installed source behavior and handles this large mixed source
layout. This supplies static reading evidence only; no new runtime compatibility,
game translation, installation or launch is implied.

On 29 October, the expanded reader processed all 877 LR2 source members into
93,937 pending records: 91,654 dialogue IDs and 2,283 global string keys. All 91,654
dialogue IDs appeared as Unicode literals in the matching RPC2 post-transformation
slot, with original-source footer digests checked. This was bounded inert opcode
inspection, without object deserialization or engine execution; literal presence
does not prove complete runtime behavior. Every tracked source, compiled script and
engine-source hash and the input inventory remained unchanged. The separate private
project contains no translation revisions, jobs or approvals. Checks exposed and
fixed commented block-header and multiline-expression false positives before the
project was activated. Reported omissions include 249 multiline/backtick literals,
262 unsupported say suffixes, 731 unsupported say literals, 19,150 unsupported
prefixes, 377 says without a usable label, eight private-name forms and unsupported
call/label mappings. These counts describe excluded syntax occurrences, not unique
missing translations or a full-game coverage percentage.

On 7 December 2026, a copy of an extraction-only LR2 project (94,374 records,
`renpy-text-v3`) measured translation memory reuse without a model; nothing was
launched and the game folder was not written. Exact source text repeats in 12,150
groups (22,754 repeats); the default key matched 0 keys. The statement key, which
adds the recorded speaker, groups 12,080 keys of 34,504 records with 50 distinct
speakers, so a bulk job with one record per key sends 71,950 requests instead of
94,374 (22,424 fewer). A synthetic job (fixed non-model replies) for the 12,080
representatives offered 17,960 unapproved candidates; the other 4,464 records stayed
pending because their representative's synthetic reply had warnings. No record was
approved. Planning took 2.7 s and the strict preview 1.9 s; the synthetic job with its
offer took 41.5 s.

On 7 December 2026, a throwaway LR2 project (113,898 records, `renpy-text-v3`) checked
fixed control markers; nothing was launched, approved or written under the game folder.
The detector read all 877 hash-verified snapshot members in 5.1 s and proposed 10
literals; the two the game's menu code tests ranked second and third: a
disabled-choice suffix (8 code uses with `in` and `replace`, 355 records, 348 ending
with it, suggested role suffix) and a tooltip separator (12 uses including `split`, 21
records, suggested role separator). The other 8 proposals were plain words; the detector now proposes only
literals with a symbol. With those two markers saved, the 376 marker records were
translated through a reviewed 200-record pilot and a 176-record bulk job on the user's
llama.cpp server (12 parallel requests, adaptive reasoning, no glossary or style;
259 s and 215 s). 370 were accepted and none of them altered a marker (independent
count, suffix and order check); 22 attempts were refused as `control_marker_error` and
retried, 5 as `protected_content_error`. Six records whose markers end the string
failed all three attempts and stayed untranslated: a replay showed the model moving the
Turkish final verb after the masked suffix. Without the policy an earlier pilot had
translated the marker in 19 of 19 menu choices.

On 7 December 2026, the 346-record LR2 sample of the earlier translation run (296
dialogue lines, 50 string keys) was translated again to Turkish on a copy of that
throwaway project with `translate-v2`, `review-multilingual-v7`, the two control markers
and three presentation-only tags, on the user's llama.cpp server (12 parallel requests,
adaptive reasoning; 207 s and 168 s); nothing was approved, launched or written under
the game folder. 345 were accepted; one menu choice failed all attempts on its control
marker. Of 11 records with review hints, 4 were real defects (2 censored words, 2
added bare `%` signs next to `%%`), 3 negation/condition hints were false (v6 had
raised 31 such hints on the same sample, about 3 real), 3 were unchanged numeric lines
and 1 a glossary false positive. The English possessive after an interpolation, left in
2 of 10 such lines before, was left in none; the disabled-choice suffix was kept in 18
of 18 accepted choices. The added bare `%` became a format error (`%`-formatted dialogue,
see Development), and showing `%%` as a plain `%` to the model then translated the 4
`%%` lines in 12 of 12 attempts with the Turkish order (`%%10`); with an opaque marker
one of them had failed every attempt.

On 19 December 2026, the same 346 records were translated again on fresh copies of a
rebuilt equivalent project (same records and policies) after the `tr-adult-visual-novel`
template was applied with the user's all-text `date` row removed and the user's styles cleared
(same server and profile: 8192 context, 2048 output tokens, adaptive reasoning). A first
template draft with about 2,000-byte style texts made 35 records fail the `context`
budget and dropped all 477 dialogue references, which led to the byte caps and the
preview budget check. With the final template (527/663/544-byte composed styles; the
preview reported 1,583 bytes of headroom for dialogue against a 1,564-byte margin)
345 records were accepted; one failed all attempts on protected content, as in the
reference run without the template (344 accepted). No request failed the `context`
budget, and 1 of 484 dialogue references was dropped for budget. The `date` glossary
false positive went from 1 to 0 and the censored words from 3 to 0, and the
disabled-choice suffix was kept in 19 of 19 choices. Review hints fell from 11 to 7, and the 35
speaker groups with two or more lines in the same scene each used one form of address.
Menu choices were about as long as in the reference run: mean character ratio 1.12 against
1.12, with 7 against 4 choices of 21 having more words than the source.

On 19 December 2026, copies of the LR2 projects measured the fail-fast export checks and
the read-only font glyph check; nothing was launched and the game folder was not
written. Refusals that used to follow the source probe now come before it: native export
with no approvals refused in 0.14 s instead of 46 s. A successful format-4 ZIP with 338 approvals spent 0.34 s in the added checks (database
preflight 0.2 s, input check 0.14 s reusing the inventory digests). On a synthetic
100,007-approval project the database preflight took 5.5 s, but the export transaction
reuses its format checks: two native exports took 49.3 and 37.4 s against 52.1 and
38.5 s with the previous code. The font check took 2.8 s: it read
24 font files (20 game, 4 `renpy/common`), none unreadable; 6 lack characters of the
338 approved and 7 candidate translations or the 12 Turkish letters, some lack all 12.
Script lines name 17 of the files (39 string literals, 9 `{font=}` tags), 14 named
files were not found and 1 tag is dynamic. Which fonts the game shows was not checked.

On 2 January 2027, game updates were measured on copies of LR2 projects and scripts;
nothing was launched and the game folder was only read. One small mod update kept 114,225
of 114,226 records (1 new, 1 retired) and all 345 approvals; the state of 1 October 2026
against the current one differed by 141 new and 140 retired records, that of
15 November 2025 by 1,043 and 204. No record changed in place. With an older
`sex_positions/doggy.rpy`, whose menu order is refused, and one mod script deleted, the
extraction first stored nothing and named both files and 607 records, 10 of them
approved. After confirmation 113,619 records stayed active, none excluded for an
ambiguous ID; restoring the files brought back all 114,226 with their 15 approvals, and the reviewed
pilot stayed valid throughout. Without unreadable files the reader's report is identical
to the previous reader's in every field. The confirmation check added 1-2 s to a
67-second probe. On a copy of an older `renpy-text-v1` project (93,937 records, 32,345
translations, two unfinished jobs), the desktop listed both jobs, upgraded to
`renpy-text-v4` after agreement and stored 114,226 records in about 96 seconds with its
four steps shown; 32,344 translations stayed attached and one belonged to a retired
record. Cancelling during the first reading kept both jobs.

On 29 December 2026 the LR2 font uses were traced by reading its scripts as text, and
Turkish sample text was drawn offscreen from the font files; nothing was launched. The
fonts its styles, preferences and `{font=}` tags select (the default, title, text-message and
two alternative dialogue fonts, Crimson Bold and DejaVu Sans) draw all 12 Turkish letters.
Of the 6 fonts lacking them, 3 are named only in an unused list, one of these also in an
always-overridden default, 1 only wraps the English words "cum" and "cumming", 1 is
not named and 1 is the engine emoji font. LR2 therefore needs no font replacement by this static
reading. The title font draws `i` like `I`, so its Turkish titles lose that dot. Text
overflow and the running game remain unchecked.

On 21 December 2026, a copy of the 113,898-record LR2 project measured the review read
path (see Development, Review read path at scale) in two separate processes; nothing was
launched and the game folder was not written. Before, every page took 1.0-2.1 s and the
first story-order page of a session 19.0 s. With the caches, repeated pages, deeper
pages and the last page took 0.004-0.007 s in both processes; the first listing of a
filter took 0.1-0.4 s and the first unfiltered page of a process 1.4 s (mostly the
native Ren'Py context of the shown rows). The first search, including the 52.6 MB search
index, took 0.26 s; a search matching 65,429 records used the plain scan in 0.37 s.
The story order was built once in 20.1 s off the event loop into a 69.1 MB cache file; the
second process reused it for a 0.36 s first story page, and every story offset took at
most 0.008 s. After an edit, the next unfiltered and pending pages took 0.34 s and
0.22 s; draft autosave kept pages warm. Counts, offsets and first records matched the
previous code, and the project database schema and rows were unchanged apart from the
run's own edit and draft. The working set ended at 413 MiB in the reusing process (peak
676 MiB), against a 1,102 MiB peak while building.

An earlier Ren'Py expansion regression run passed Ruff, mypy, 880 Python tests (one skipped)
and the relevant synthetic C# suites. The eight guides and public document links
were checked. This is development-checkout evidence, not a newly published binary.

The translated-copy ZIP has synthetic Windows checks for exact plan binding,
wrong builds/targets, native fixed grammar, nested interpolation, Unicode, token
injection, identity/link/hash removal and preservation of modified/unknown runtime
files. Qt/CLI checks use the same exporter and draft/approval gates. The package
contains no original game files or saves. It requires a matching local build and
space for a full independent copy.

On 29 October, the actual archive reader supplied a separate QA project's one
explicitly user-approved `Display` to `Ekran` record to this ZIP exporter. The user
reviewed its concrete 1,204-build-file copy plan. The package's own recipient
installer completed it and its installed launcher selected Turkish. Options rendered
`Ekran`, then main-menu Quit closed the copy normally. After exit, all 1,347 original
files and inventory membership matched; all 1,210 receipt-owned copy files remained
unchanged. Runtime files, including the 988-byte `.rpyc`, local persistent mirror,
separate saves/logs and Python/script caches, were new files in the copy. The requested
Python no-bytecode environment flag did not prevent these embedded-runtime caches.
The compiled sidecar's source footer matched, but it was not adopted as an owned
addition. Real-copy removal was not run; modified/unknown preservation has synthetic
checks. This proves the one-label archive/read/review/ZIP/install/launch path, not
full-game text, fonts or original-root installation. The main translation project
remained pending with no game translation job. Later literal-serialization refinements
for dialogue escaped spaces versus Python-style string tables were checked with
synthetic exporter/Windows recipient tests; the one-label field ZIP predates those
refinements and its string payload is unaffected. The earlier manually prepared pilot
below is separate evidence.

An earlier explicitly reviewed one-label field pilot ran on a separate full
copy of Invulnerable 1.10. A manually prepared native template for the confirmed
preferences key passed through the shared revision/approval/export pipeline; this
was not automatic archive source extraction. The user confirmed `Display` rendered
as `Ekran` and closed the game. The exact 130-byte create-new addition had a reviewed
plan and a local identity/hash receipt. All 1,347 original files and inventory
membership matched after exit. The copy gained the `.rpy` and a 986-byte `.rpyc`;
127 pre-existing copied files changed: two Ren'Py caches, the copy's local persistent
save and 124 engine Python bytecode caches. Explicit `--savedir` and log routing
created separate saves/logs but did not prevent the local persistent mirror.
These observations block an original-root no-original-writes claim; no removal was
attempted. Other text, glyphs, scenes and image-menu localization remain unverified.


## Ren'Py runtime family evidence

Static engine-source evidence only; no game, SDK launcher or compiler was run.
Table `renpy-runtime-families-v2.json` (format version 2) holds 69 delivery contracts
per family across 16 files: 12 engine Python files (including `renpy/bootstrap.py` and
`renpy/exports/__init__.py`), 3 common `.rpy` files and the root launcher script
(`root-launcher.py`: the game's `<stem>.py` or the SDK's `renpy.py`). The delivery
contracts and their digests are those of the version-1 table, the B5 record. Agreement of the
normalized digests, read-only:

| Build | `renpy-8.3-tl-v1` (`1d815a9b68946d24...`) | `renpy-8.3-tl-v2` (`8e04754406eab55b...`) |
| --- | --- | --- |
| 8.3.6.25022803 engine source bundled with a local game | 69/69 | 64/69 |
| Official SDK 8.3.7.25031702 | 64/69 | 69/69 |
| Official SDK 8.2.3.24061702 | 56/69 | 51/69 |
| Official SDK 8.1.3.23091805 | 31/69 | 28/69 |

The 8.3 families differ in `init_translation` (`fe9c62a4...` / `bab02ef8...`),
`change_language` (`26f71b4f...` / `6e633177...`), `check_language`
(`c12cd70c...` / `e64b055d...`), `00start.rpy` `_init_language` (`b61e5b8d...` /
`818bd941...`) and the `00start.rpy` text (`f5ac31bf...` / `f317fc2d...`); the
`bootstrap`, `get_alternate_base`, `known_languages`, `renpy/exports/__init__.py`
and root launcher contracts agree between 8.3.6 and 8.3.7 (the local game's launcher
script is byte-identical to the 8.3.7 SDK `renpy.py`); 8.1.3 differs in the launcher's
`path_to_common` and `predefined_searchpath`. 8.2.3 and 8.1.3 match no family and are
refused with the first differing function; the pinned 8.1.2 build keeps format 3.
Both families have `static` status: no runtime observation is recorded, so
installation is a pilot on a full game copy.

Version 2 adds 24 language selector contracts per family (7 more files: 6 engine
Python files and `00keymap.rpy`, so 23 contract files in all). They are a separate gate
and never decide the family:

| Build | `renpy-8.3-tl-v1` selector (`dd6cf0df01bcbe79...`) | `renpy-8.3-tl-v2` selector (`af7abc32ce140f09...`) |
| --- | --- | --- |
| 8.3.6.25022803 engine source bundled with a local game | 24/24 | 23/24 |
| Official SDK 8.3.7.25031702 | 23/24 | 24/24 |
| Official SDK 8.2.3.24061702 | 18/24 | 17/24 |
| Official SDK 8.1.3.23091805 | 12/24 | 12/24 |

The two 8.3 builds differ only in `python.py` `py_compile`; `display/behavior.py`,
`display/core.py`, `display/layout.py`, `preferences.py`, `defaultstore.py`, `ast.py`,
`parser.py` and `00keymap.rpy` are byte-identical between them.

The official 7.7.3 (Python 2) and 8.2.3 SDKs ship the same `renpy/` source apart from
`vc_version.py` and identical launcher contracts, so all 93 delivery and selector
contract results are identical; only the runtime
folders differ (`lib/py2-*` with `python2.7` against `lib/py3-*` with `python3.9`).
The runtime-line check refuses the 7.7.3 layout before digests are compared; its
`version = u'7.7.3.24061702'` literal is recorded as evidence.

On the local 8.3.6 game used for the 0.6.0 pilot, the read-only input walk found 968
bound inputs (877 game scripts, 88 `renpy/common` scripts, 3 Python modules), no
archives, no target-namespace entries, no unscanned compiled scripts, no launch-root
redirection and no refusals in about 5 s (the scan now includes `renpy/common`); the
family match, now including the root launcher contracts, took under 1 s. One game file assigns `renpy.substitutions` functions
(3 reported `engine_overrides`), so string substitution there is game-defined and
stays a static-evidence gap.

Language selector observations on the same game (read-only text scan): the selector
contracts match `renpy-8.3-tl-v1`, which binds 23 engine contract files. Three cheat
scripts set `config.keymap` entries for plain `x`/`X`, `p`/`P` and `t`/`T` and append
`renpy.Keymap` objects to `config.underlay`; no Alt+L keysym, no `config.underlay`
rebinding outside the contracted `00keymap.rpy`, no `config.key_aliases` use, no
write into the selector's engine modules or through `renpy.Keymap`, no `_preferences`
or `config` rebinding (the game scripts have no bare top-level binding of either name,
local or not) and no game `config.default_language`, language autodetection or
non-`None` `config.language` were found, so the selector scan reports no conflict and
no default or fixed language (about 7 s with the full inventory). The game defines its own `notify` screen, has
no `translate None` blocks and has 39 `modal True` screen statements; by engine
source the underlay keymap should still receive keys under modal screens, while a
screen `Input` passes Alt+L on only for left Alt without SDL text. Missing evidence:
Alt+L at the main menu, in the game menu, during dialogue, inside a modal call-screen
UI and in text input, a switch followed by save and load, AltGr+L on a layout that
uses it, the stored preference after a normal exit, and removal after switching back.
These need a separately authorized pilot on a full copy.

## Additive Ren'Py ZIP checks

New installation ZIPs use one original-game selection and add only reviewed text,
a fixed launcher, per-package receipt/support records and, in format 4 when listed,
the fixed language selector `game/unitytranslator_language_selector.rpy`. Synthetic
Windows checks cover unchanged original bytes, exact new-file plans, normal-save launch review
without starting a game, build/input conflicts, ownership-safe removal and refusal
when unowned compiled translation sidecars could keep a removed translation active.
Format-4 synthetic checks also cover names that differ from reviewed inputs only by
ignorable or Turkish-folded characters (refused under a tr-TR Windows culture), removal
of this run's folders after a failed installation start, and launch refusal when the
post-install check result is missing. Legacy copy-package checks remain. Original-folder gameplay and automatic ownership
of engine-generated sidecars remain unverified; copy-pilot observations above do
not establish these capabilities.
