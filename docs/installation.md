# Installation and original-file protection

## Separate preparation from installation

Extraction reads game files. Translation, reports, drafts, exports and runtime staging
write into a separate local project directory. Project and game roots must not overlap.
Preparing a patch is not permission to install it or proof of in-game compatibility.
The model never receives filesystem access and its output is always treated as data.

The application never launches a game. Before installation/removal it queries the
selected game's process state; an inaccessible or uncertain identity is not a positive
closed-game result. A prior observation is not permanent authorization.

The application and newly exported recipient installers use the same check. Any running
program whose image is inside the game folder refuses the operation. A program whose
image cannot be read but whose name matches an EXE in the game folder is treated as
uncertain. A game folder that cannot be inspected (links or junctions, reserved names,
unreadable folders or more than 100,000 entries) also refuses, with its own message,
before anything changes. Closing the game does not resolve that case; the folder
contents must be fixed first. A selected folder without any EXE is refused with a
request to select the game folder. A game folder at a drive root counts every program on
that drive and is refused. Already distributed packages keep their own frozen
installer and its narrower check.

## Project-managed runtime

The normal installation flow stages an external runtime under the translation project,
including `BepInEx/core/BepInEx.Preloader.dll` and
`BepInEx/plugins/UnityTranslator/translation.json`. Two new, non-conflicting game-root
files (`winhttp.dll` and `doorstop_config.ini`) point to that runtime. The project runtime
must stay at its recorded location. A shareable patch uses a separate layout described
in [Shareable translation patches](#shareable-translation-patches).

Only current, explicitly approved translation revisions can be packaged. Preparation
checks source revisions, source fingerprints, runtime-kit hashes, matching game
references and the immutable original-file inventory. A changed record, runtime or file
plan invalidates the review. The UI requires the concrete plan and experimental scope
to be reviewed before writing any game-root addition.

## File ownership and removal

Original game files are never overwritten, renamed or deleted. Installation uses
create-new writes and a durable plan/receipt. Removal checks the receipt, file identity,
single-link status and content hash, and deletes only the unchanged additions it owns.
Modified/replaced additions are preserved for investigation. Missing receipts do not
prove ownership. A backup does not authorize replacing an original file.

Original hashes are verified before/after activation and removal. A user may select
one explicit mutable log path for separate tracking; there are no automatic wildcard
or directory-wide exclusions. Never hide a changed asset by expanding exclusions or
resetting the baseline. Reparse/network/path-escape checks remain part of the boundary.

## Existing loader conflicts

Another project or another mod may already own the shared loader targets. Preparation
checks these targets before staging runtime files or capturing an original inventory.
Never overwrite them, delete them blindly or treat them as original files in a new
baseline. The INI's path is a clue to the owning project, not ownership proof.

1. Close the game and inspect the original project's deployment receipt and inventory.
2. Verify the game identity, recorded paths, content hashes and file identities.
3. Remove the old installation through its owning project's removal action.
4. Preserve files belonging to a different mod and use that mod's removal procedure.
5. Prepare and review the new installation separately.

If an earlier failed attempt captured an old loader as original, do not delete the
inventory and rescan. Preserve it as a backup, compare with a prior trusted inventory,
verify every original hash and the exact difference, and repair only proven ownership
mistakes with explicit authorization. Hold the project lock and preserve all translation
revisions, drafts and approvals. Compare logical SQLite table contents; empty WAL/SHM
sidecars are not proof that translation data changed.

## Krypta FM experimental installation

For the pinned English-to-Turkish build, approve current revisions, close the game and
use **Apply to game** to prepare an exact plan. Review the two new root files,
`winhttp.dll` and `doorstop_config.ini`, then approve installation. Runtime, translation,
license and source files remain in the separate project. Launch the game yourself.
Use the same project to remove only unchanged owned additions. Never replace a conflicting loader.

Startup/menu, options, transition into gameplay, pause and subtitles were observed with
449 approved translations. The user accepted this limited scope; journal/forum display,
language switching, reload, all scenes and translation quality remain manual checks.
Known limits include an overlapping long settings label and English control-help text
outside the profile. Shareable recipient ZIPs are available for this pinned en→tr
build through **Export**; see [Shareable translation patches](#shareable-translation-patches). The portable
loader/plugin combination has synthetic checks, without a separate game launch.
A staged text export
does not itself install anything or authorize installation.

## Limits

Static loader audits and synthetic rollback tests cannot prove every native or game
callback side effect. The fingerprint-matched adapter remains experimental. Never
infer installation support from extraction support or from a successful model response.

## Shareable translation patches

Use **Export -> Create a shareable translation ZIP** to package current approved
translations for a supported, fingerprint-matched installation. The recipient does
not need UnityTranslator, Python, LM Studio or the model used for translation.

### Recipient use

1. Extract the entire ZIP into a separate directory.
2. Close the game, run `Install.cmd` and select its installation directory.
3. Review the exact new-file plan and hashes, then type `INSTALL` to approve it.
4. Launch the game normally yourself.
5. To remove the patch, close the game and run `Uninstall.cmd`.

`Kur.cmd` and `Kaldir.cmd` are retained as legacy aliases. The installer uses built-in
Windows PowerShell/.NET, does not download code and never starts the game.

### Layout and ownership

The package adds `UnityTranslatorPatch/`, `winhttp.dll` and `doorstop_config.ini`.
The runtime and approved `translation.json` live below
`UnityTranslatorPatch/BepInEx/`. The INI is generated on the recipient's computer and
points to that owned runtime, not to the author's project path. Component licenses,
sources and notices accompany the bundle.

Installation refuses existing targets, wrong game hashes, unsafe paths and a running
or uncertain game process. It never overwrites an original language asset. Removal
checks recorded ownership, file identity, single-link status and hashes; modified
files are preserved. A prior project-managed trial must be removed through its owning
project before testing a shareable installation on the same game.

The normal **Apply to game** action uses an external project runtime instead; see
[Project-managed runtime](#project-managed-runtime). Copying its two root files alone does not create a
portable patch. Moving a game requires removing and reinstalling its owned patch.

### Compatibility limits

Both the identified I2 build and the pinned Krypta FM English-to-Turkish build are
supported by the exporter. Other source adapters/profiles and mixed source sets are
rejected. Export freezes current approved revisions without drafts, validates source
fingerprints and kits, then rechecks them before publishing the ZIP. It does not
install anything into the author's game and does not change approval history.

Krypta packages combine the unchanged scoped plugin and shared core with the
separately built portable preloader. Shared component hashes must agree. Both kits'
matching licenses and source archives accompany the package in `support/krypta/`
and `support/portable/`; `support/RUNTIME-COMPOSITION.json` identifies the actual
plugin/loader combination. The I2 plugin is not installed in a Krypta package.
This combination is covered by synthetic recipient checks, without a separate
in-game observation. Earlier Krypta gameplay observation used the same plugin with
the external preloader. Remaining display/lifecycle checks are manual.

For noninteractive local verification, `patch.ps1 -ReviewOnly -GameFolder ...`
returns the concrete plan without game writes. Installation with
`-ReviewedPlanSha256 <sha256>` accepts only that exact current plan for that game path.
The normal CMD launchers show the plan and request interactive approval.

The portable preloader is separately built/cataloged. Current game compatibility is
experimental and fingerprint-specific. Synthetic install/remove checks are not proof
of every in-game font, language, scene or callback behavior. Check a representative
screen and dynamic text before distributing a patch. No model, project database,
proprietary game DLL or original game asset belongs in the distribution.

## Ren'Py native output and installation ZIP

**Export approved Ren'Py files** stages approved text and coverage in a new project
folder. It does not install anything. **Create a Ren'Py installation ZIP**, or
`export-renpy-zip --game ... --project ... --language turkish`, packages the same
current approved revisions for additive installation. Finish or discard drafts
first. The pinned 8.1.2.23090503 build gets a format-3 ZIP. Original-source projects
of a build whose engine matches a bundled runtime family get a format-4 ZIP (see
below); every other build is refused with the reason. Both need an unused target
language namespace; format 3 needs one root game EXE, format 4 the one root EXE with a
`<stem>.py` launcher script beside it (other root EXEs, such as uninstallers, are not
bound). Readable sources alone do not establish
installation support. The Export page names the format, runtime family and evidence
status before the ZIP is built.

### Install without copying the game

1. Close the game and extract the ZIP outside its folder.
2. Run `Install.cmd` and select the original game folder once.
3. Review the exact create-new file plan and type `INSTALL`.
4. Explicitly launch `Play-Translated.cmd` in the game folder to select the package language.

Only approved `game/tl/<language>/*.rpy`, a small launcher, per-package ownership
records and, for format 4 when listed, the fixed language selector
`game/unitytranslator_language_selector.rpy` are added. No game assets are copied or distributed. No existing file is
replaced, so no original-file backup is needed; an occupied path or language
namespace refuses installation. Package/source hashes, native grammar and token
structure, build fingerprints and script/archive membership are checked again at
installation. The plan binds the game directory identity, manifest and every new
payload/helper/generated-record path. `-ReviewOnly -GameFolder ...` prints it;
`-ReviewedPlanSha256 <sha256>` accepts only that unchanged plan.

Writes use create-new handles, held parent directories, an immutable start marker,
a flushed identity journal and a final receipt. Incomplete additions are retained
for recovery; neither installation nor removal starts the game. There is no second
output-folder prompt and no full-game disk-space requirement.

### Gameplay and removal

The launcher sets `RENPY_LANGUAGE` for that process and uses normal game saves.
Format 3 injects no startup Python. A format-4 package may add the fixed language
selector, an init block that only registers Alt+L on every launch (see
[Language selector and the way back](#format-4-runtime-family-packages)); Ren'Py
stores the selected language, so the untranslated language needs that key or the
removal steps below. Playing
may update saves, caches, logs, paired Python bytecode and compiled translation
sidecars normally. These runtime changes are not backed up or rolled back by the
patch. Do not restore old saves/caches as an uninstall operation.

Keep the extracted ZIP. Close the game, run `Remove.cmd`, select that same game
folder, review the removal plan and type `REMOVE`. Only unchanged receipt-owned
translation files, the launcher and the format-4 language selector are removed, with
directory identity, single-link
and file identity/hash checks. Modified, linked or unknown files are preserved;
partial removal is reported as such. Small audit/support records remain under
`.unitytranslator/renpy-additive/<package-id>`.

**Compiled sidecars:** Ren'Py may create `.rpyc` files beside installed translations.
A same-name file or matching source footer is not sufficient ownership evidence.
If those unowned sidecars exist, automatic removal stops before deleting any patch
files, because orphaned `.rpyc` files can keep translations active. The reviewed
plan names the exact blockers. Review/remove only those generated translation and
language selector sidecars manually, then rerun removal; never delete unrelated game
`.rpyc` files.
An empty owned language directory can be removed by identity; unknown contents
are retained. Existing files are never adopted or overwritten during updates.

**Game or AIO updates:** an installed ZIP does not follow a game update. Switch back
with Alt+L if the ZIP added it and close the game, remove the old patch with its own
`Remove.cmd`, update the game, extract and review again, then export and install a
new ZIP; recipient checks refuse a changed game (format 4 compares the bound game
input hashes, format 3 the build inventory).

New format-3 and format-4 packages use this additive route. Existing format-1/2 ZIPs keep their
original separate-copy behavior and must be removed with their own installer.
The legacy Python `export_copy_package` API is retained. Additive recipient checks
are synthetic Windows tests; actual original-folder gameplay and sidecar cleanup
have not been verified on a real game. Fonts, layout and full-game text coverage
remain separate compatibility limits; the read-only font glyph check
([Development](development.md#font-glyph-coverage-diagnostic)) replaces no font.

### Format 4: runtime family packages

A format-4 ZIP binds what the engine loads instead of every build file: game and
`renpy/common` scripts, Python modules, string tables, orphan compiled scripts,
`script_version.txt`, archives (index digest, plus full hash when they hold
scripts), the root EXE, the root launcher script (its distributor-customizable
game-folder, common-folder and search-path functions are family contracts) and the
engine files of the matched runtime family ([Development](development.md#renpy-runtime-families)). Paired
`.rpyc` sidecars, bytecode caches, saves, logs and assets are not listed or hashed.
Compiled scripts without a text source cannot be scanned for existing translations or
language overrides; the plan reports their count as
`verified_inputs.unscanned_compiled_scripts`. The installer and `Play-Translated.cmd`
refuse a Python 2 runtime layout under `lib` and a game root that would make Ren'Py
load another tree or restore cleared variables: `environment.txt`,
`base/update/version.json` or a folder named after the executable (or its suffix
after a space or underscore).
`package.json` binds the frozen approval selection by count and SHA-256 of
`evidence/approvals.json`; the installer verifies that file by hash only.

Both current families have **static** evidence: engine source agrees, but no game
run is recorded. Their ZIPs add `Install-Pilot.cmd`, and installation is a pilot:

1. Close the game and make a full copy of its folder; extract the ZIP outside both.
2. Review without writing: `Install.cmd -GameFolder "<copy>" -ReviewOnly`. No folder
   prompt opens, the plan is printed as JSON with its SHA-256, and nothing is written.
3. Install into the copy with `Install-Pilot.cmd`, review the same plan and type
   `PILOT`. `Install.cmd` without `-Pilot` refuses a static family; `-Pilot` on a
   format 1-3 ZIP refuses too.

The plan and receipt record `runtime_family_status: static`, the full-copy notice and
the directories the installer creates (`game/tl`, `.unitytranslator` and
`.unitytranslator/renpy-additive` when absent); a file in place of one of them refuses
at review. If creating those folders, the journal or the two proof files fails, the
installer removes what this run created (empty folders by identity, unchanged files by
identity and hash, and a file whose write failed by the identity read when it was
created) and reports anything it had to keep; `install-journal.jsonl` stays whenever a
file stays, since it then records that file. A failed payload or receipt write deletes
the partly written file the same way and leaves an `incomplete` receipt; a partly
written file that cannot be deleted is listed there under `partial_files`, and
`Remove.cmd` deletes it by identity. After all files are written the receipt
(`installed`) is written, then the post-install check runs and records
`post-check.json` (`verified` or `failed`, bound to the receipt hash). Every receipt is
removable; `Play-Translated.cmd` also needs a `verified` check for that receipt, so an
interrupted or failed check leaves a removable, non-launchable patch. A process
stopped while payloads are written leaves no receipt: `install-journal.jsonl` lists
those files, and `Remove.cmd` refuses with that reason. `Remove.cmd` keeps the
package's `.unitytranslator/renpy-additive/<package_id>` folder as its audit record,
so installing again into the same game folder needs a newly exported ZIP (a new
package ID); the installer refuses the same ZIP with that reason.
`Play-Translated.cmd` repeats the hash-only input, family, runtime-line, launch-root
and payload checks before
each launch (paths compare ordinally, so names that differ only by ignorable or
culture-folded characters are different inputs; the receipt's game folder path
compares case-insensitively, as the folder may be typed, picked or taken from the
launcher's location, and its volume and file ID bind it), clears `RENPY_SEARCHPATH`, `RENPY_UPDATE_STRINGS` and
`RENPY_UPDATE_TRANSLATIONS`, and sets `RENPY_LANGUAGE`.

**Language selector and the way back.** Ren'Py stores the selected language in its
persistent data, and no launcher can select Ren'Py language `None` (the untranslated
script language): `RENPY_LANGUAGE` empty falls back to the stored choice and `None`
names a language literally called `None`. An unused name would show untranslated text,
but Ren'Py would store that non-existent name past removal and skip the game's
`translate None` content, `None` language callbacks and `Language(None)` state, so no
such launcher is shipped. When the selector's own contracts match and no game script
conflicts with it or sets its own default or fixed language, the ZIP therefore adds
the fixed file `game/unitytranslator_language_selector.rpy`
([Development](development.md#language-selector)). The plan lists it in `files`
(after the payloads) and in a `language_selector` entry with its template, key
(Alt+L), the two switch targets, its contracts digest and its runtime sidecar; the
receipt owns it. In game, Alt+L switches between the untranslated script language
(Ren'Py language `None`) and the patch language, never to another translation the
game ships or a language chosen earlier; like the engine's Language action it clears dialogue history, blocks
rollback and shows the current line again. Ren'Py remembers the choice, so normal
launches use the last selected language (a game `config.language` would win, which is
why it omits the selector); those launches are not checked.
`Play-Translated.cmd` selects the patch language again whenever Ren'Py restarts the
game (start, return to the main menu, end of the game), after each load and on replay.
There is no original-language launcher: press Alt+L and close the game
normally. The installer renders the selector itself, refuses a ZIP copy or manifest
digest that differs, refuses an existing `unitytranslator_language_selector` script,
compiled script or folder at the top of `game` or `renpy/common`, and checks the
exact bytes after installation and before each translated launch. A ZIP exported
without the selector (its engine code is not verified for the build; a game script
binds Alt+L, rebinds or empties `config.underlay`, uses `config.key_aliases`, writes
into the selector's engine modules or through `renpy.Keymap`, or rebinds the store's
`_preferences` or `config` (a function, class, `python hide`, `python in` or screen
local of that name does not count); a game script sets `config.default_language` or
`config.enable_language_autodetect`, whose first-run language Alt+L could not return
to; or a game script sets `config.language` other than `None`, which Ren'Py prefers to
the stored choice at every start, load and return to the main menu, so normal launches
may use the game's language while `Play-Translated.cmd` still selects the patch
language) names the reason in the export result and README and installs as before. Its runtime behavior is unverified until a separately
authorized pilot.

Removal uses `Remove.cmd` and `REMOVE` (no pilot switch), stops while unowned
compiled sidecars exist, and removes empty created directories by identity. Before
removal, switch back with Alt+L and close the game.
`Remove.cmd -GameFolder "<copy>" -ReviewOnly` prints the removal plan without writing;
delete only the `.rpyc` files its `unowned_compiled_sidecars` lists, including
`game/unitytranslator_language_selector.rpyc` (an orphan selector `.rpyc` would keep
the key active). A blocked `Remove.cmd` names the same files, and the plan's
`language_preference` note repeats these steps. The selector is deleted last, only
when unchanged and only when the language folder is gone or empty; while modified,
partial or unknown entries stay there (Ren'Py would still load them) the selector stays
as the way back, `language_selector_retained` names it and running `Remove.cmd` again
after those entries are gone deletes it. A modified selector is preserved with exit
code 2. If the patch is removed while its language is selected, Ren'Py keeps that
stored name and shows the original text.
Entries it finds left in the language folder (Ren'Py would still load them) are named
in `unknown_entries_retained`, and removal then reports
`partial_removal_unknown_entries_retained` with exit code 2.
The stored language preference and engine bytecode caches are left as the game
wrote them. One additive language patch per game folder is supported.

### Historical copy-pilot observations

The selected Invulnerable reference uses image assets for its active main-menu
labels; a string-table pilot must target a confirmed text consumer, such as the
preferences screen. Initial runtime experiments require a separate full copy with
isolated saves/logs and a reviewed exact addition plan. Ren'Py may compile sidecars
and update existing cache files, so an experiment on a copy does not authorize
installation into the original build or establish removable sidecar ownership.

The reviewed Invulnerable one-label experiment confirmed loading and user-observed
rendering on its isolated copy. Its post-exit audit found a new compiled sidecar and
changes to existing copied script/screen caches, local persistent data and engine
Python bytecode. `--savedir` did not prevent the game's local persistent mirror.
The original build's complete 1,347-file inventory remained unchanged. Preserve
the trial, reviewed plan and receipt; that earlier manual experiment did not verify
the new ZIP installer and did not pass the original-root no-write gate.
