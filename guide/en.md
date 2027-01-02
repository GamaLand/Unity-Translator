# UnityTranslator user guide

## Workbench layout

The sidebar groups preparation, translation/review and delivery. Drag the dividers to resize the record list and labelled source/translation editors. Switch between **Text comparison** and **Reference and checks** in the lower workspace; check notices remain visible. **Record tools** contains history, new candidates, plural editing and draft removal. **Bulk actions** contains page/filter/project operations with their existing previews and confirmations. Saving and human approval remain separate. Forms scroll in smaller windows (minimum 900 × 740).

## Verified dialogue context

Pilot preparation now shows its record/context stage before sending model requests. Large projects may need an initial context pass. Cancel stops preparation safely; closing waits for safe cleanup. Reopen an existing queued pilot with Continue rather than recreating the project.

In advanced model settings, **Use verified neighbouring dialogue** is optional and off by default. In supported Ren’Py segments it shows source order and supplies up to two source utterances before and after the target. Choices, conditions, jumps, calls, unknown syntax and file boundaries cut the window; templates link only slots in one block. Unity term tables and sources without proven order stay isolated. Review shows references, which may shrink to fit the request budget. Changing the mode requires a matching reviewed pilot. Existing jobs, translations, drafts and approvals are kept; better naturalness is not guaranteed.

## Install and choose a language

On Windows x64, extract the **entire** application ZIP to a separate folder and run
`UnityTranslator.exe`. The packaged app needs no Python installation. For source setup:

```powershell
uv sync --locked --extra ui
uv run --extra ui unitytranslator gui
```

The interface starts in English. **Language**, next to **Help**, offers eight languages;
your choice applies when you reopen the app. It does not change the game's translation language.

## Translate

1. **Project:** select the game folder and a separate project folder. Choose source and
   target language codes. Use **Open existing project** to resume an existing workspace.
2. **Texts:** run the read-only compatibility scan, choose a supported source and extract text.
   Extraction and game installation have separate support checks.
3. **Model:** start LM Studio or llama-server and load your model yourself. Enter the
   local server address and model ID, then test the connection. The app does not start them.
   The test shows its elapsed time and the answer speed, and you can cancel it.
4. **Glossary:** optionally enter preserved names, preferred terms and category styles.
5. **Translate:** run and review the representative pilot before starting the bulk job.
   Select 1–36 parallel requests according to server capacity. Minimized translation continues.
   Pause stops new requests and waits for active ones; cancel stops client tasks.
   Closing the app or opening another project pauses a running job; resume it explicitly.
   If the model server stays unavailable, the job pauses without using up record attempts.
   Ren'Py interface strings with `%d`, `%s` or `%(name)s` placeholders must keep them,
   and paired custom text tags such as `{shake}…{/shake}` must stay unchanged; older
   projects enable these checks by re-extracting with `--format-rules renpy-text-v3`.
   Self-closing custom tags that the game registers, such as `{energy=-5}`, must also
   stay unchanged. New projects check them; older projects enable this with
   `--format-rules renpy-text-v4` or, on **Texts**,
   **Upgrade Ren'Py text rules to renpy-text-v4 on this extraction**.
   If translation jobs are unfinished, the program lists them and cancels them only after
   you agree, together with the stored extraction. While text is extracted, **Texts**
   shows the current step (reading, verifying, comparing, writing) and its progress.
   After this upgrade a bulk job needs a new reviewed pilot.
6. **Review:** compare source and translation, save edits, then approve. Draft autosave
   does not grant approval. Page approval affects selected eligible records on that page.
   **Approve all translations** covers the project: review the count/warnings, acknowledge,
   then type the exact displayed phrase and press the final button. Either step can be
   cancelled. Drafts and format failures are excluded; a changed preview aborts the operation.

New Ren'Py extractions also read speakers written as `mc.name "…"`, `girls[0] "…"` or `e"…"`, and `call … from` or `label` lines with extra spaces. Existing projects keep their earlier reading until you extract again; existing record identities, translations and approvals are kept.

**Glossary** > **Fixed control markers** protects literals that a game's code tests in displayed text, such as a menu choice ending in ` (disabled)`. **Find candidates in verified sources** lists them with code evidence without running the game; check each row, then save. The model cannot change, move, remove or add a saved marker, and such translations cannot be approved or exported. Saving markers requires a new reviewed pilot.

**Glossary** > **Presentation-only tags** lists a game's custom Ren'Py text tags that only colour or size text, such as a red requirement line under a menu choice. Other custom tags add a review hint, because a tag may change the words it encloses. **Find custom tags in sources** counts the custom tags in the project's records without running the game; keep only tags that never change the words, then save. Saved tags stay protected and checked; only their review hint is no longer raised for new translations.

In **Glossary** > **Terminology**, **Applies to** limits a term to all text, to **Interface and menus**, to **Interface labels (whole text)** (the whole visible text must be the term, so Save matches a Save button but not a Save money choice) or to **Dialogue and narration**. A term outside its scope is neither sent to the model nor reported as a missing glossary term. **Apply template…** offers a starter glossary and style for the project's language pair, such as **Turkish adult visual novel** for English to Turkish. The preview lists the terms to add, conflicts with your entries (yours are always kept) and the style texts, and counts the records that will be marked as affected. It also shows how much room each style text leaves in a request under your latest job's settings and warns when long records could fail. Applying creates new glossary and style versions you can edit like any other; **Restore previous glossary/style** selects the versions you had before the latest apply and lists what changes; saving or restoring another glossary or style ends this offer. A glossary with limited terms needs this version or later.

When pending records repeat each other's text, **Start bulk translation** can send one record per repeat group to the model. When every queued record has finished, the others receive its warning-free translation as an unapproved translation memory candidate; a cancelled job offers nothing. **Reuse translation memory** can also match equal Ren'Py lines by speaker across statements. Speed and remaining time use wall-clock time.

## Back up, install and share

For the pinned Krypta FM build, use source `en` and target `tr`. Profile 2 covers 449 fields from 34 TextAssets and one journal grid; two sources and other UI/image text remain outside the profile. Existing identities and approvals are preserved.

After review and approval, close the game and use **Apply to game** to prepare and review the two-file plan (`winhttp.dll`, `doorstop_config.ini`). The experimental runtime stays in the separate project; original game files are not replaced. Remove additions through the same project. Text-payload export is data only, and shareable installation ZIPs also support the pinned Krypta en-to-tr build. Recipients run Install.cmd, review the file plan and type INSTALL; Uninstall.cmd removes unchanged owned additions. Portable install/remove has synthetic checks; a separate in-game check of this portable combination is deferred. Startup/menu, options, transition into gameplay, pause and subtitles were observed. Other screens, language switching and text layout need manual review; a long settings label can overlap its explanation.

**Export** offers JSON exchange and a project data backup. Keep backups outside the game.
For a supported installation, close the game, open **Apply to game**, prepare a plan,
review the new files and approve installation separately. Launch the game yourself to
check glyphs, layout and meaning. Installation remains experimental.

Remove additions through the same project and screen. Never overwrite conflicting
`winhttp.dll`/`doorstop_config.ini` files or delete the original inventory. Open the
owning old project to remove its unchanged additions; see [developer recovery](../docs/installation.md).

A shareable ZIP contains approved translations and the required runtime. Its recipient
extracts the ZIP and runs `Kur.cmd` to select the matching game folder; `Kaldir.cmd`
removes owned, unchanged additions. The recipient needs no model or UnityTranslator.
Keep the included license/source materials. Not every Unity game is supported; automated
checks do not guarantee translation quality. Some technical diagnostics retain original wording.


Game translation languages: source and target are separate from the interface language. Enter ja for Japanese, it for Italian or pt-BR for Brazilian Portuguese; other language codes can also be entered. The source must exist in the game. Missing or ambiguous source columns are rejected. The model must support the pair. Existing project languages, approvals and custom styles are preserved; review old language-specific styles. Check fonts, RTL layout and plural forms in a small patch before sharing. English can also be a target.

In advanced model settings, **Model reasoning** controls the model's thinking step. Server default keeps the server's behaviour. Adaptive budget (llama.cpp) lets the model think in proportion to each record: short interface text gets a small thinking budget, while long text and verified neighbouring dialogue get more. This can make jobs much faster without switching reasoning off. Off disables thinking for LM Studio and llama.cpp and may lower quality for context-dependent text. Support depends on the loaded model and server; an unsupported option can stop the job. The pilot report shows how much the model reasoned. Changing this setting requires a matching reviewed pilot.

## Engine inspection and Ren'Py translation

In Texts, select the engine, scan and choose an input. Native templates under
`game/tl/<language>/*.rpy` are read as a complete language folder. Original `.rpy`,
verified `_ren.py` and script-bearing RPA-3.0 inputs use audited source behavior
contracts, compared against Ren'Py 8.1.2 and 8.3.6. Version evidence alone does not
grant support. Large sets and disjoint loose/archive containers are supported;
overlapping paths or source basenames are refused. The static reader covers single-line
dialogue with character and temporary `@` attributes, `nointeract`, explicit literal
`_()` keys and menu choices/captions. Menu dialogue must precede choices and cannot
mix with captions. Voice/nvl groups, multiline dialogue, dynamic text, compiled-only
input and image labels remain outside scope. Check reported exclusions. Game code
is never executed during extraction. Large exports can contain multiple numbered
files; keep the complete exported tree together.

Installation ZIPs need Ren'Py `8.1.2.23090503` (format 3) or a matching runtime family (format 4, below); private repository, AI-tooling or credential metadata blocks copy packaging.

Use the existing model connection, pilot, drafts and human review. Old template
translations appear read-only in history and are never approved automatically.
Review context includes the member file, line, native block and speaker. Source and
target languages are independent of the interface language.

After human approval, enter an explicit Ren'Py target identifier, for example
`turkish` for a `tr` project. Finish or discard drafts first. Native-file export
stages approved files and a coverage manifest in the project; it does not install.
Unapproved keys are omitted and conflicting approved global string mappings block
export.

**Create a Ren'Py installation ZIP** packages approved translations for the pinned build with one root game EXE. Extract the ZIP outside the game and run `Install.cmd`. Select the original game folder once, review the exact new-file plan and type `INSTALL`. No full game copy is made and no existing file is overwritten; conflicts stop installation. Only translation files, `Play-Translated.cmd` and small ownership records are added. No original-file backup is needed.

Builds other than 8.1.2 get a format-4 ZIP only when their Ren'Py engine matches a bundled runtime family; the Export page names the family and its evidence status before you build the ZIP. Current families have static evidence only, so installation is a pilot on a full copy of the game folder: review first with `Install.cmd -GameFolder "<copy>" -ReviewOnly` (nothing is written and no folder prompt opens), then run `Install-Pilot.cmd`, select the copy and type `PILOT`. Keep the original game untouched. When its engine checks match and no game script conflicts with it or sets its own default or fixed language, the ZIP also adds a small fixed language selector: in game, Alt+L switches between the original, untranslated script language and the translation (not another translation the game ships), and Ren'Py remembers the choice for normal launches. Alt+L is based on engine source only and has not been tested in a running game yet. `Play-Translated.cmd` selects the translation again whenever Ren'Py restarts the game (start, return to the main menu, end of the game), after each load and on replay; there is no original-language launcher. Before `Remove.cmd`, switch back with Alt+L and close the game. `Remove.cmd -GameFolder "<copy>" -ReviewOnly` shows the removal plan without writing; delete only the `.rpyc` files it lists under `unowned_compiled_sidecars`, including `game/unitytranslator_language_selector.rpyc`. While modified or unknown files stay in the translation folder, removal keeps the selector so Alt+L still works; run `Remove.cmd` again after they are gone. If the Export page says no selector was added, normal launches of that copy keep the translation until `Remove.cmd` removes the patch; if it says the game sets a fixed language, normal launches may use the game's language instead, and `Play-Translated.cmd` still selects the translation. Other builds are refused with the reason.

Use `Play-Translated.cmd` in the game folder to select the translated language. Normal game saves are retained. Playing can update saves, caches, logs and bytecode as usual; removal does not restore old gameplay data.

Keep the ZIP for `Remove.cmd`. Close the game and select the same folder. Only unchanged receipt-owned additions are removed; modified/linked/unknown files and audit metadata remain. If Ren'Py generated `.rpyc` sidecars of the translation or the language selector, removal stops before deleting anything and names them: review/remove only those sidecars manually, then retry. Never delete unrelated game `.rpyc` files. Old ZIPs still use their original full-copy method.

After a game or AIO update, an existing ZIP no longer matches: switch back with Alt+L if the ZIP added it and close the game, remove the old patch with its own `Remove.cmd`, update the game, extract and review again, then export and install a new ZIP; the recipient checks refuse a changed game (format 4 compares the game input hashes bound in the ZIP, format 3 the build inventory).

When you extract again after an update and script files read before are gone or cannot be read, the program saves nothing, lists them and asks. The question counts every record that would leave the active list, including lines in other files that can no longer be identified safely; their translations stay in the project and return when the text can be read again. A reviewed pilot stays valid while at most 5% of the records are new or changed, and the bulk job note shows how many. A job that uses verified neighbouring dialogue and was prepared before the update cannot be resumed: cancel it and start a new bulk job; finished translations are kept. Other jobs can be resumed and skip records whose source changed. If the file or archive the project was first bound to (the first by name at the first extraction) is missing, extraction is refused until it is back.

CLI: `export-renpy-zip --game ... --project ... --language turkish`.

On the Export page, **Check game fonts** lists the characters of current translations, plus the usual letters of the target language, that font files in the game folder and its archives lack, and the script lines where those files are named; it reads files only and cannot tell which fonts the game uses. Replacing fonts is not supported yet; check fonts, layout and wider gameplay in the game.

If a pilot report still shows a running job, refresh the report after it stops. A cancelled pilot can be reviewed when the full required sample was attempted and completed results exist. Saving the evaluation unlocks bulk work for matching settings and sources; it does not approve translations.

After pilot review, saved glossary/style changes apply to new requests without another pilot. Active requests finish with their original rules; existing translations are unchanged. Review affected records and regenerate them explicitly if needed. Use reviewed pilot settings restores the model/generation settings while keeping the current saved glossary/style.

In Review, Retranslate records on this page sends up to 200 records from the visible filtered page through the shared translation queue using the current model settings and saved glossary/style. A matching reviewed pilot is required. Drafts and active records are excluded. Approved text stays selected; new candidates appear in history. The Translation tab opens to show progress.

In Review, **Bulk actions** can approve nonempty translations exactly identical to their source or return empty translations to Pending. Both actions cover all pages matching the current filters, with a count and examples before confirmation. Clear filters to include the whole project. Drafts, queued/processing records and existing approvals are excluded. Exact copies may still be untranslated sentences: approval is your explicit decision. Returning empty translations preserves history and sends no model requests; start a bulk job from Translate afterward, using the usual reviewed-pilot gate.

When returning empty translations to Pending, queued entries in paused jobs are allowed. The preview reports them; their old queue entries will be skipped on resume because the work version changes. Jobs and attempt history remain. Other queued/processing entries still block the action; excluded matches are reported separately from no matches.

**Bulk actions** > **Reuse translation memory** offers the approved translation of one record to other records with exactly the same source text, text rules, category, context and dialogue neighbours. It covers the whole project, not only the filtered pages. Optionally it also reuses warning-free unapproved model translations made with the current model settings and glossary/style, and adds history-only candidates to records that already have an unapproved translation. The preview counts new candidates, conflicts (donors with different translations; nothing is reused for them) and skipped records before you confirm. Candidates are never approved and never replace an approval, a draft or a current translation; review and history label them **Translation memory** with their donor record. Equal source text can need a different translation, so review each one.

**Bulk actions** > **Run local reviewer** is optional and runs only when you confirm it. Start your local server and load the model yourself first; the app never starts or downloads one, and stops with a message if the server cannot be reached. It sends every current translation matching the filters that is not yet reviewed with the same settings, in parts of 500, to the model selected in Model, which may only add issue codes (meaning, omission, addition, terminology, tone, grammar) and a short note. Review and history show them as **Local reviewer** with the model that produced them. They never change text, statuses, checks or approvals, and they stay with the reviewed text: after an edit they no longer apply. **Pause local review** waits for the active requests; **Resume local review** continues the same records with the same model. **Cancel local review**, closing the project or the app, or a server stop keep completed reviews; running the reviewer again with the same filters and settings continues where it stopped. While it runs, translation jobs and other model requests wait; pause it to run them. Model suggestions can be wrong; your review decides.

Review filters can also narrow the list by file path prefix, record key prefix (for example `dialogue/start`), exact speaker (`narrator` for narration), translation origin and local reviewer result. **Bulk actions** > **Approve filtered translations** approves the current translations of every record matching these filters, on all pages. Records marked Needs review and records with local reviewer codes are left out unless you include them in the first dialog; drafts, queued records, format or control marker problems and existing approvals are always left out. The preview shows the filters, counts, reasons for exclusions and examples; acknowledge them, then type the phrase shown. If the selection changes before you confirm, nothing is approved and you open the preview again. The project records which translations each such approval covered. There is no bulk undo, so check the filters and examples first.
