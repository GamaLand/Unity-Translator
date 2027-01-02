"""Game updates: unreadable or removed scripts need a decision, small ones keep a pilot."""

import asyncio
import json
from pathlib import Path
from time import perf_counter

import httpx
import pytest

from unitytranslator.application import ApplicationSession
from unitytranslator.dialogue_context import snapshot_windows
from unitytranslator.discovery import (
    SourceChangesUnconfirmed,
    extract_to_project,
    probe_source,
)
from unitytranslator.domain import GenerationProfile
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.jobs import PILOT_DRIFT_SHARE, JobStore, TranslationJobService
from unitytranslator.portable import PortableService
from unitytranslator.providers import LocalProvider
from unitytranslator.renpy_custom_tags import custom_tag_evidence
from unitytranslator.renpy_export import export_native
from unitytranslator.renpy_python import PYTHON_BLOCKS_V1
from unitytranslator.renpy_scripts import native_identifier, parse_scripts
from unitytranslator.repository import ProjectRepository
from unitytranslator.source_contracts import SourceDescriptor

START = 'label start:\n    e "Hello."\n    e "Second line."\n'
# A say after a menu choice needs reordered native IDs, which the reader refuses.
MENU = (
    'label middle:\n    e "Before."\n    _("Shared")\n    menu:\n'
    '        "Choice":\n            pass\n        e "Late say."\n'
)
MENU_READABLE = MENU.replace('        e "Late say."\n', "")


@pytest.fixture
def paths(tmp_path):
    game = tmp_path / "game-root"
    (game / "game").mkdir(parents=True)
    (game / "renpy").mkdir()
    (game / "renpy/vc_version.py").write_text("version = '8.1.2.23090503'\n")
    (game / "game/a_start.rpy").write_text(START, encoding="utf-8")
    return ProjectPaths(game, tmp_path / "project")


def write(paths, name, text):
    (paths.game / "game" / name).write_text(text, encoding="utf-8")


def extract(paths, **options):
    return extract_to_project(paths, "game/a_start.rpy", **options)


def rows(paths):
    with ProjectRepository(paths) as repo:
        return {r["source_text"]: r for r in repo.page()}


def approve(paths, source, target):
    with ProjectRepository(paths) as repo:
        row = next(r for r in repo.page() if r["source_text"] == source)
        repo.edit(row["unit_id"], row["version"], target)
        row = next(r for r in repo.page() if r["unit_id"] == row["unit_id"])
        repo.approve(row["unit_id"], row["version"])
        return row["unit_id"]


def document(*members, **options):
    return parse_scripts([(n, t.encode()) for n, t in members], "a" * 64, **options)


def records(read):
    return [(r.kind, r.block, r.source) for r in read.document.records]


def test_a_skipped_member_leaves_every_other_member_exactly_as_read_without_it():
    first, last = ("a.rpy", START), ("z.rpy", 'label end:\n    e "Bye."\n    _("Shared")\n')
    with pytest.raises(ValueError, match="Menu say ordering"):
        document(first, ("m.rpy", MENU), last)
    read = document(first, ("m.rpy", MENU), last, skip_unreadable=True)
    assert records(read) == records(document(first, last))
    assert [m["name"] for m in read.members] == ["a.rpy", "m.rpy", "z.rpy"]
    assert "Menu say ordering" in read.members[1]["unreadable"]
    assert read.exclusions == {
        **document(first, last).exclusions, "unreadable_source_member": 1,
    }
    assert not any(location["member"] == "m.rpy" for location in read.locations)


def test_ids_reserved_by_a_skipped_member_are_released():
    reserved = native_identifier("shared", "extend", "More.")
    skipped = 'label shared:\n    extend "More."\n'
    last = f'label other:\n    e "Free." id {reserved}\n'
    with pytest.raises(ValueError, match="Ambiguous native"):
        document(("a.rpy", START), ("m.rpy", skipped), ("z.rpy", last))
    read = document(
        ("a.rpy", START), ("m.rpy", skipped + MENU), ("z.rpy", last), skip_unreadable=True,
    )
    assert records(read) == records(document(("a.rpy", START), ("z.rpy", last)))


@pytest.mark.parametrize("declaration", [
    "# Back to the main menu\nlabel foo.bar:", "label  foo . bar (a=1):", "label foo.bar hide:",
    "label foo:\n    pass\nmenu.bar:", "label foo:\n    call other from foo.bar # note",
    "label foo:\n    call other from foo.bar\x0c",
])
def test_every_spelling_of_a_hidden_label_excludes_the_same_label(declaration):
    later = 'label foo_bar:\n    e "Hi."\nlabel home:\n    e "Home."\n'
    hidden = declaration + "\n    pass\n" + MENU + '    "I come from home."\n'
    read = document(("a.rpy", START), ("m.rpy", hidden), ("z.rpy", later), skip_unreadable=True)
    texts = [r.source for r in read.document.records]
    assert "Hi." not in texts
    assert "Home." in texts  # Prose is no ``call ... from`` clause.


def test_ids_written_in_a_skipped_member_are_never_reused():
    base = native_identifier("other", "e", "Hi.")
    hidden = MENU + f'    e "x" id greet\n    e "y" id {base}\n'
    early = 'label early:\n    e "Early."\n    e "Same ID." id greet\n    _("Key")\n'
    later = 'label late:\n    e "Later ID." id greet\nlabel other:\n    e "Hi."\n    e "Hi."\n'
    read = document(
        ("a.rpy", early), ("m.rpy", hidden),
        ("y.rpy", later), ("z.rpy", 'label end:\n    _("Tail")\n    e "End."\n'),
        skip_unreadable=True,
    )
    texts = [r.source for r in read.document.records]
    assert sorted(texts) == ["Early.", "End.", "Key", "Tail"]
    assert read.exclusions["ambiguous_after_unreadable_member"] == 4
    # Locations still point at their own records after the earlier one was dropped.
    lines = {("a.rpy", 2): "Early.", ("z.rpy", 3): "End."}
    for location in read.locations:
        expected = lines.get((location["member"], location["line"]))
        if expected is not None:
            assert read.document.records[location["record"]].source == expected


def test_an_excluded_say_keeps_its_ids_and_menu_order():
    def read(hidden, later):
        return document(
            ("a.rpy", START), ("m.rpy", MENU + hidden), ("z.rpy", later), skip_unreadable=True,
        )

    # The excluded say of the hidden label still owns its explicit ID.
    found = read("", 'label middle:\n    e "A." id greet\nlabel end:\n    e "B." id greet\n')
    assert records(found) == records(document(("a.rpy", START)))
    assert found.unproven_texts == ("A.", "B.")
    # It still counts as the menu's say, so a caption after it stays refused.
    found = read("", 'label middle:\n    menu:\n        e "Say."\n        "Caption."\n')
    assert "cannot be mixed" in found.members[2]["unreadable"]
    assert found.unproven_texts == ()  # Rolled back with the refused member.
    # An ID written in the skipped file may equal a later base or alternate ID.
    base = native_identifier("end", "e", "Hi.", explicit_id="greet")
    alternate = native_identifier("_alt", "e", "Hi.")
    for hidden, later in (
        (base, 'label end:\n    e "Hi." id greet\n'),
        (alternate, 'label end:\n    pass\nlabel _alt:\n    e "Hi."\n'),
    ):
        found = read(f'    e "x" id {hidden}\n', later)
        assert records(found) == records(document(("a.rpy", START))), hidden


def test_many_hidden_local_labels_stay_cheap():
    hidden = MENU + "".join(f"label .b{i}:\n    pass\n" for i in range(20_000))
    later = "label some_long_label_name:\n" + "".join(
        f'    e "Line {i}."\n' for i in range(2_000)
    )
    started = perf_counter()
    read = document(("m.rpy", hidden), ("z.rpy", later), skip_unreadable=True)
    assert len(read.document.records) == 2_000
    assert perf_counter() - started < 20  # Scanning every local per say took minutes.


@pytest.mark.parametrize("text", [
    b"\xff\xfe broken", b"label x:\n\te 'tab'\n", b'label x:\n    e "open\n', b"a\x00b",
    b"menu 1 +:\n    'A':\n        pass\n",
])
def test_text_that_cannot_be_decoded_or_tokenized_is_one_unreadable_member(text):
    members = [("a.rpy", START.encode()), ("m.rpy", text)]
    with pytest.raises(ValueError):
        parse_scripts(members, "a" * 64)
    read = parse_scripts(members, "a" * 64, skip_unreadable=True)
    assert records(read) == records(document(("a.rpy", START)))
    assert read.members[1]["unreadable"]


def test_set_wide_refusals_are_never_one_unreadable_member():
    with pytest.raises(ValueError, match="Custom Ren'Py statements"):
        document(("a.rpy", START), ("m.rpy", "register_statement\n"), skip_unreadable=True)
    # Cancelling inside a member aborts the set: here in its 1024th line.
    calls = iter([False, False])
    with pytest.raises(ValueError, match="cancelled"):
        document(("a.rpy", START), ("m.rpy", "$ x = 1\n" * 1100), skip_unreadable=True,
                 cancelled=lambda: next(calls, True))
    # With nothing else to read, the member's own reason is reported.
    with pytest.raises(ValueError, match=r"Source member m\.rpy: Menu say ordering"):
        document(("m.rpy", MENU), skip_unreadable=True)


def test_dialogue_that_may_share_an_id_with_a_skipped_member_is_excluded():
    later = (
        'label middle:\n    e "Same label name."\n    e "Again."\n    e "Again."\n'
        'label middle.part:\n    e "Own local label."\n'
        'label end:\n    e "Own label."\n'
    )
    read = document(("a.rpy", START), ("m.rpy", MENU), ("z.rpy", later), skip_unreadable=True)
    texts = [r.source for r in read.document.records]
    assert "Own label." in texts
    assert "Own local label." in texts
    assert "Same label name." not in texts and "Again." not in texts
    assert read.exclusions["ambiguous_after_unreadable_member"] == 3
    # The engine joins a local label with "_", so ``.part`` also hides ``middle_part``.
    local = MENU + 'label .part:\n    e "Hidden."\n'
    read = document(("a.rpy", START), ("m.rpy", local), ("z.rpy", later), skip_unreadable=True)
    assert "Own local label." not in [r.source for r in read.document.records]
    # Members read before the skipped one already own their IDs in the engine.
    before = document(("a.rpy", later), ("m.rpy", MENU), skip_unreadable=True)
    assert "Same label name." in [r.source for r in before.document.records]


def test_an_unreadable_member_mentioning_tag_registration_proves_no_tags():
    registered = (
        "init python:\n    config.self_closing_custom_text_tags['icon'] = icon\n"
    )
    clean = custom_tag_evidence([("a.rpy", registered.encode())])
    assert clean["names"] == ["icon"]
    broken = b"self_closing_custom_text_tags (\n"
    evidence = custom_tag_evidence([("a.rpy", registered.encode()), ("m.rpy", broken)])
    assert evidence["status"] == "unresolved" and evidence["names"] == []
    # A member refused for its BOM is member-local in both passes.
    bom = b"\xef\xbb\xbf# custom_text_tags\n"
    read = parse_scripts(
        [("a.rpy", START.encode()), ("m_ren.py", bom)], "a" * 64, skip_unreadable=True,
        python_dialect=PYTHON_BLOCKS_V1, custom_tags=True, self_closing_tags=True,
    )
    assert len(read.document.records) == 2 and "BOM" in read.members[1]["unreadable"]


def test_changed_accepted_file_asks_again_before_other_files_lose_records(paths):
    write(paths, "m_menu.rpy", MENU)
    write(paths, "z_end.rpy", 'label end:\n    e "Bye."\n    e "Farewell."\n')
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    extract(paths, confirm_source_changes=caught.value.changes["token"])
    approve(paths, "Bye.", "Hoşça kal.")
    write(paths, "m_menu.rpy", MENU + "    # harmless\n")
    extract(paths)  # Still unreadable, and no record would leave.
    write(paths, "m_menu.rpy", MENU + "label end:\n    pass\n")
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    changes = caught.value.changes
    assert [item["name"] for item in changes["unreadable"]] == ["m_menu.rpy"]
    assert (changes["records"], changes["translated"], changes["approved"]) == (2, 1, 1)
    assert rows(paths)["Bye."]["status"] == "approved"


def accept(paths):
    """Extract once, accepting whatever the first question lists."""
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    extract(paths, confirm_source_changes=caught.value.changes["token"])


def test_deleting_an_accepted_file_asks_only_when_records_would_leave(paths):
    write(paths, "m_menu.rpy", MENU)
    accept(paths)
    (paths.game / "game/m_menu.rpy").unlink()
    extract(paths)
    # A file refused by the statement reader still registers its tags statically.
    write(paths, "m_menu.rpy", (
        "init python:\n    config.self_closing_custom_text_tags['icon'] = icon\n" + MENU
    ))
    write(paths, "z_end.rpy", 'label end:\n    e "Take {icon=sword} now."\n')
    accept(paths)
    approve(paths, "Take {icon=sword} now.", "Şimdi {icon=sword} al.")
    (paths.game / "game/m_menu.rpy").unlink()
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    changes = caught.value.changes
    assert changes["missing"] == ["m_menu.rpy"]
    assert (changes["records"], changes["approved"]) == (1, 1)


def test_unchanged_accepted_file_is_named_when_it_hides_a_moved_record(paths):
    block = 'label end:\n    e "One."\n    e "Two."\n'
    write(paths, "b_scene.rpy", block)
    write(paths, "m_menu.rpy", MENU + "# label end:\n")
    write(paths, "z_end.rpy", 'label tail:\n    e "Tail."\n')
    accept(paths)
    approve(paths, "One.", "Bir.")
    # Moved behind the unreadable file, its ID can no longer be proven.
    write(paths, "b_scene.rpy", "label scene:\n    pass\n")
    write(paths, "z_end.rpy", 'label tail:\n    e "Tail."\n' + block)
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    changes = caught.value.changes
    assert [item["name"] for item in changes["unreadable"]] == ["m_menu.rpy"]
    assert (changes["records"], changes["approved"]) == (2, 1)
    extract(paths, confirm_source_changes=changes["token"])
    extract(paths)  # Nothing more would leave.
    with ProjectRepository(paths) as repo:
        stored = repo.db.execute("SELECT metadata_json FROM source_snapshots").fetchall()
    assert not any("unproven_texts" in row[0] for row in stored)
    # An ordinary edit next to an accepted file is not a question.
    write(paths, "a_start.rpy", START.replace("Second", "Other"))
    extract(paths)


def test_token_is_bound_to_the_project_and_to_the_leaving_records(paths, tmp_path):
    extract(paths)
    approve(paths, "Hello.", "Merhaba.")
    other = ProjectPaths(paths.game, tmp_path / "other")
    extract(other)
    write(paths, "m_menu.rpy", MENU)
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    token = caught.value.changes["token"]
    assert caught.value.changes["records"] == 0
    with pytest.raises(SourceChangesUnconfirmed):
        extract(other, confirm_source_changes=token)
    write(paths, "a_start.rpy", START.replace("Hello.", "Hi there."))
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths, confirm_source_changes=token)
    assert caught.value.changes["approved"] == 1


def test_counts_include_other_files_that_lose_their_tag_evidence(paths):
    registered = "init python:\n    config.self_closing_custom_text_tags['icon'] = icon\n"
    write(paths, "m_tags.rpy", registered)
    write(paths, "z_end.rpy", 'label end:\n    e "Take {icon=sword} now."\n')
    extract(paths)
    approve(paths, "Take {icon=sword} now.", "Şimdi {icon=sword} al.")
    for change in ("broken", "gone"):
        if change == "broken":
            write(paths, "m_tags.rpy", registered + 'label tags:\n\te "Tab."\n')
        else:
            (paths.game / "game/m_tags.rpy").unlink()
        with pytest.raises(SourceChangesUnconfirmed) as caught:
            extract(paths)
        changes = caught.value.changes
        assert (changes["records"], changes["approved"]) == (1, 1), change
    before = set(rows(paths))
    extract(paths, confirm_source_changes=changes["token"])
    assert len(before - set(rows(paths))) == 1


def test_restored_project_counts_what_would_leave(paths, tmp_path):
    write(paths, "m_menu.rpy", MENU_READABLE)
    extract(paths)
    approve(paths, "Before.", "Önce.")
    with ProjectRepository(paths) as repo:
        service = PortableService(repo)
        value = service.read(service.export())
    restored = ProjectPaths(paths.game, tmp_path / "restored")
    with ProjectRepository(restored) as repo:
        PortableService(repo).restore(value)
    write(paths, "m_menu.rpy", MENU)
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(restored)
    assert (caught.value.changes["records"], caught.value.changes["translated"]) == (3, 1)


def test_command_line_prints_the_complete_question(paths, capsys, monkeypatch):
    from unitytranslator.__main__ import main

    names = [f"part_{i:03}_{'x' * 40}.rpy" for i in range(120)]
    for i, name in enumerate(names):
        write(paths, name, f'label part_{i}:\n    e "Part {i}."\n')
    extract(paths)
    for name in names:
        (paths.game / "game" / name).unlink()
    write(paths, "m_menu.rpy", MENU)
    arguments = [
        "unitytranslator", "extract", "--game", str(paths.game), "--project", str(paths.project),
        "--source", "game/a_start.rpy",
    ]
    monkeypatch.setattr("sys.argv", arguments)
    assert main() == 1
    printed = capsys.readouterr()
    changes = json.loads(printed.out)["source_changes"]
    assert changes["missing"] == names and changes["records"] == 120
    assert Path(changes["report"]).is_file()
    assert "m_menu.rpy (Menu say ordering" in printed.err and "and 116 more" in printed.err
    monkeypatch.setattr("sys.argv", [
        *arguments, "--confirm-source-changes", changes["token"],
    ])
    assert main() == 0


def test_unreadable_file_needs_a_confirmation_bound_to_the_exact_list(paths):
    write(paths, "m_menu.rpy", MENU_READABLE)
    extract(paths)
    kept = approve(paths, "Hello.", "Merhaba.")
    lost = approve(paths, "Before.", "Önce.")
    write(paths, "m_menu.rpy", MENU)
    with pytest.raises(SourceChangesUnconfirmed, match="Menu say ordering") as caught:
        extract(paths)
    changes = caught.value.changes
    assert changes["missing"] == [] and changes["unreadable"][0]["name"] == "m_menu.rpy"
    assert (changes["records"], changes["translated"], changes["approved"]) == (3, 1, 1)
    assert set(rows(paths)) >= {"Before.", "Hello."}  # A refused extraction stores nothing.
    with pytest.raises(SourceChangesUnconfirmed):
        extract(paths, confirm_source_changes="0" * 16)
    # Any other content of the unreadable file is another decision.
    write(paths, "m_menu.rpy", MENU + "    # changed\n")
    with pytest.raises(SourceChangesUnconfirmed):
        extract(paths, confirm_source_changes=changes["token"])
    write(paths, "m_menu.rpy", MENU)
    result = extract(paths, confirm_source_changes=changes["token"])
    assert "excluded:unreadable_source_member=1" in (
        result["capabilities"]["extraction"]["evidence"]
    )
    current = rows(paths)
    assert current["Hello."]["unit_id"] == kept and current["Hello."]["status"] == "approved"
    assert "Before." not in current
    extract(paths)  # The accepted file is reported again but not asked about again.
    # Once readable, the same record returns with its approved translation.
    write(paths, "m_menu.rpy", MENU_READABLE)
    extract(paths)
    back = rows(paths)["Before."]
    assert back["unit_id"] == lost and back["status"] == "approved"
    assert back["translation"] == "Önce."


def test_removed_file_needs_a_confirmation_and_keeps_shared_and_old_text(paths):
    write(paths, "m_menu.rpy", MENU_READABLE)
    write(paths, "z_end.rpy", 'label end:\n    _("Shared")\n')
    extract(paths)
    unit = approve(paths, "Before.", "Önce.")
    (paths.game / "game/m_menu.rpy").unlink()
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    changes = caught.value.changes
    assert changes["missing"] == ["m_menu.rpy"] and changes["unreadable"] == []
    assert changes["records"] == 2  # "Before." and "Choice"; "Shared" is still in z_end.rpy.
    extract(paths, confirm_source_changes=changes["token"])
    assert set(rows(paths)) == {"Hello.", "Second line.", "Shared"}
    with ProjectRepository(paths) as repo:
        assert repo.history(unit)["revisions"]
    extract(paths)


def test_first_extraction_also_asks_before_leaving_a_file_out(paths):
    write(paths, "m_menu.rpy", MENU)
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    assert caught.value.changes["records"] == 0
    assert rows(paths) == {}
    extract(paths, confirm_source_changes=caught.value.changes["token"])
    assert set(rows(paths)) == {"Hello.", "Second line."}


@pytest.mark.parametrize("skipped", [MENU, 'label x:\n    e "never closed\n'])
def test_context_and_export_reproduce_an_extraction_with_a_skipped_file(paths, skipped):
    write(paths, "m_menu.rpy", skipped)
    with pytest.raises(SourceChangesUnconfirmed) as caught:
        extract(paths)
    extract(paths, confirm_source_changes=caught.value.changes["token"])
    report = probe_source(paths, "game/a_start.rpy")
    assert [c["path"] for c in report["coverage"] if c.get("excluded_reason")] == ["m_menu.rpy"]
    with ProjectRepository(paths) as repo:
        descriptor, metadata = repo.db.execute(
            "SELECT s.descriptor_json,ss.metadata_json FROM snapshot_sources s "
            "JOIN source_snapshots ss ON ss.id=s.snapshot_id"
        ).fetchone()
    windows = snapshot_windows(SourceDescriptor(**json.loads(descriptor)), json.loads(metadata))
    assert sorted(len(window["references"]) for window in windows.values()) == [1, 1]
    approve(paths, "Hello.", "Merhaba.")
    with ProjectRepository(paths) as repo:
        result = export_native(repo, "turkish")
    exported = "".join(
        p.read_text(encoding="utf-8") for p in Path(result["folder"]).rglob("*.rpy")
    )
    assert "Merhaba." in exported and "Before." not in exported
    # The skipped file is bound too: changing it makes the snapshot stale.
    write(paths, "m_menu.rpy", skipped + "    # changed\n")
    with ProjectRepository(paths) as repo, pytest.raises(ValueError, match="stale"):
        export_native(repo, "turkish")


def test_session_returns_the_decision_and_stores_only_after_it(paths):
    write(paths, "m_menu.rpy", MENU)

    async def run():
        session = ApplicationSession()
        try:
            await session.dispatch("open", {
                "game": str(paths.game), "project": str(paths.project),
            })
            request = {
                "source": "game/a_start.rpy", "engine": "auto", "format_rules": "renpy-text-v4",
            }
            asked = await session.dispatch("extract", request)
            assert set(asked) == {"source_changes", "report", "project_id", "request"}
            assert asked["request"] == request and session.repo.count() == 0
            confirmed = {**request, "confirm_source_changes": asked["source_changes"]["token"]}
            # The answer belongs to the project that asked.
            with pytest.raises(ValueError, match="project identity"):
                await session.dispatch("extract", {**confirmed, "project_id": "other"})
            done = await session.dispatch("extract", {
                **confirmed, "project_id": asked["project_id"],
            })
            assert done["counts"]["records"] == 2 and session.repo.count() == 2
        finally:
            await session.close()

    asyncio.run(run())


def script(count, changed=0):
    return "label start:\n" + "".join(
        f'    e "Line {i}{" edited" if i < changed else ""}."\n' for i in range(count)
    )


def profile(**values):
    return GenerationProfile("lm-studio", "http://127.0.0.1:1234", "synthetic", 8192, **values)


def reviewed(paths, selected):
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        job = store.create(store.bulk_units()[:200], selected, "pilot")
        with repo.transaction() as db:
            db.execute("UPDATE jobs SET status='completed',report_seen=1 WHERE id=?", (job,))
        return job


@pytest.mark.parametrize("context", ["none", "source-window-v1"])
def test_pilot_survives_a_small_source_update_only(paths, context):
    total = PILOT_DRIFT_SHARE * 3
    write(paths, "a_start.rpy", script(total))
    extract(paths)
    selected = profile(dialogue_context=context)
    job = reviewed(paths, selected)
    for changed, allowed in ((0, True), (3, True), (4, False), (1, True)):
        write(paths, "a_start.rpy", script(total, changed))
        extract(paths)
        with ProjectRepository(paths) as repo:
            store = JobStore(repo)
            state = store.bulk_readiness(selected)
            assert state["allowed"] is allowed, changed
            assert store.pilot_review_blocker(job) == (None if allowed else "source_changed")
            if allowed:
                assert state["source_drift"] == changed
                assert store.reviewed_pilot()["id"] == job
                store.create(store.bulk_units()[:1], selected, "bulk")
            else:
                assert state["reason"] == "source_changed"
                with pytest.raises(ValueError, match="pilot report"):
                    store.create(store.bulk_units()[:1], selected, "bulk")
            # Settings are still compared exactly.
            assert not store.pilot_reviewed(profile(dialogue_context=context, temperature=0.9))


def test_drift_never_covers_markers_or_pilots_without_a_recorded_source(paths):
    total = PILOT_DRIFT_SHARE * 2
    write(paths, "a_start.rpy", script(total))
    extract(paths)
    job = reviewed(paths, profile())
    write(paths, "a_start.rpy", script(total, 1))
    extract(paths)
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        assert store.pilot_reviewed(profile())
        from unitytranslator.policy import PolicyStore

        PolicyStore(repo).set_control_markers([{"literal": " (off)", "role": "suffix"}])
        assert store.bulk_readiness(profile())["reason"] == "control_markers_changed"
        PolicyStore(repo).set_control_markers([])
        assert store.pilot_reviewed(profile())
        with repo.transaction() as db:
            db.execute("DELETE FROM project_settings WHERE key=?", ("pilot_sources:" + job,))
        assert not store.pilot_reviewed(profile())


def test_drift_never_covers_another_text_rule(paths):
    write(paths, "a_start.rpy", script(60))
    extract(paths, format_rules="renpy-text-v2")
    reviewed(paths, profile())
    extract(paths, format_rules="renpy-text-v4")
    with ProjectRepository(paths) as repo:
        assert JobStore(repo).bulk_readiness(profile())["reason"] == "source_changed"


def test_drift_is_counted_from_the_snapshots_each_pilot_sampled(paths):
    for changed, pilot, drift in ((0, True, 0), (10, True, 0), (11, False, 1), (12, True, 0)):
        write(paths, "a_start.rpy", script(60, changed))
        extract(paths)
        if pilot:
            reviewed(paths, profile())
        with ProjectRepository(paths) as repo:
            state = JobStore(repo).bulk_readiness(profile())
        assert state["allowed"] and state["source_drift"] == drift, changed
    # Both the pilot at 10 and the one at 12 match; the nearest one counts.
    write(paths, "a_start.rpy", script(60, 13))
    extract(paths)
    with ProjectRepository(paths) as repo:
        assert JobStore(repo).bulk_readiness(profile())["source_drift"] == 1


def test_drift_covers_every_source_of_a_template_project(paths):
    folder = paths.game / "game/tl/sample"
    folder.mkdir(parents=True)

    def template(name, edited=""):
        (folder / f"{name}.rpy").write_text("translate sample strings:\n" + "".join(
            f'\n    old "{name} {i}{edited if not i else ""}"\n    new ""\n' for i in range(30)
        ), encoding="utf-8")

    template("first")
    template("second")
    extract_to_project(paths, "game/tl/sample/first.rpy")
    reviewed(paths, profile())
    template("second", " edited")
    extract_to_project(paths, "game/tl/sample/first.rpy")
    with ProjectRepository(paths) as repo:
        state = JobStore(repo).bulk_readiness(profile())
        assert repo.count() == 60
    assert state["allowed"] and state["source_drift"] == 1


def finished(paths, job, **states):
    """Record the outcome of a pilot run without a model server."""
    with ProjectRepository(paths) as repo, repo.transaction() as db:
        items = [row[0] for row in db.execute(
            "SELECT unit_id FROM job_items WHERE job_id=? ORDER BY unit_id", (job,)
        )]
        for status, count in states.items():
            for unit in items[:count]:
                db.execute(
                    "UPDATE job_items SET status=?,attempts=? WHERE job_id=? AND unit_id=?",
                    (status, int(status == "completed"), job, unit),
                )
            items = items[count:]
        db.execute("UPDATE jobs SET status='completed' WHERE id=?", (job,))


def test_pilot_reviewed_after_an_update_needs_its_sample_attempted(paths):
    total = PILOT_DRIFT_SHARE * 12
    write(paths, "a_start.rpy", script(total))
    extract(paths)
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        jobs = [store.create(store.bulk_units()[:200], profile(), "pilot") for _ in range(2)]
    write(paths, "a_start.rpy", script(total, 2))
    extract(paths)
    finished(paths, jobs[0], completed=150, skipped=50)
    finished(paths, jobs[1], completed=200)
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        assert store.pilot_review_blocker(jobs[0]) == "sample"
        assert not store.bulk_readiness(profile())["allowed"]
        store.acknowledge_pilot(jobs[1])
        assert store.bulk_readiness(profile())["source_drift"] == 2


def test_pilot_that_skipped_changed_records_stays_short_when_they_return(paths):
    total = PILOT_DRIFT_SHARE * 12
    write(paths, "a_start.rpy", script(total))
    extract(paths)
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        job = store.create(store.bulk_units()[:200], profile(), "pilot")
    write(paths, "a_start.rpy", script(total, total))
    extract(paths)
    with ProjectRepository(paths) as repo:
        # Every sampled record moved, so the run ends without one request.
        asyncio.run(TranslationJobService(repo, lambda _: LocalProvider(
            "lm-studio", "http://127.0.0.1:1234",
            httpx.MockTransport(lambda request: httpx.Response(500)),
        )).run(job))
        assert JobStore(repo).job(job)["status"] == "completed"
    write(paths, "a_start.rpy", script(total))
    extract(paths)
    with ProjectRepository(paths) as repo:
        assert JobStore(repo).pilot_review_blocker(job) == "sample"


def test_small_project_pilot_stays_usable_after_one_added_record(paths):
    write(paths, "a_start.rpy", script(60))
    extract(paths)
    job = reviewed(paths, profile())
    write(paths, "a_start.rpy", script(61))
    extract(paths)
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        assert store.bulk_readiness(profile())["source_drift"] == 1
        assert store.pilot_review_blocker(job) is None
        changed = store.bulk_readiness(profile(temperature=0.9))
        assert changed["reason"] == "profile_changed" and changed["pilot_job_id"] == job


def test_desktop_question_repeats_only_its_own_request(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from test_ui import wait_for

    from unitytranslator.ui.pages.base import STOP
    from unitytranslator.ui.pages.project import ProjectController
    from unitytranslator.ui.window import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    request = {"source": "game/script.rpy", "engine": "auto", "format_rules": "renpy-text-v4"}
    result = {
        "project_id": "a", "request": request, "report": "report.json",
        "source_changes": {
            "missing": ["gone.rpy"], "records": 5, "translated": 3, "approved": 1,
            "unreadable": [{"name": "<b>m.rpy</b>", "reason": "Invalid Ren'Py string literal."}],
            "token": "t" * 16,
        },
    }
    shown, submitted = [], []
    answer = QMessageBox.StandardButton.No
    during = lambda: None  # noqa: E731

    def choose(dialog):
        shown.append(dialog)
        during()
        return answer

    def ask():
        submitted.clear()
        assert ProjectController(window).extracted("extract", result) is STOP
        return [args for args in submitted if args[0] == "extract"]

    try:
        with monkeypatch.context() as patch:
            patch.setattr(window.bridge, "submit", lambda *args: submitted.append(args))
            patch.setattr(QMessageBox, "exec", choose)
            window.current_project_id = "a"
            assert ask() == []
            detail = shown[0].detailedText()
            assert "gone.rpy" in detail and "<b>m.rpy</b>" in detail
            assert shown[0].defaultButton() is shown[0].button(QMessageBox.StandardButton.No)
            answer = QMessageBox.StandardButton.Yes
            # A later choice in the window must not replace the request being confirmed.
            window.source_file.setEditText("game/other.rpy")
            assert ask() == [("extract", {
                **request, "project_id": "a", "confirm_source_changes": "t" * 16,
            })]
            assert window.extracting  # The second reading shows its progress too.
            # Another project opened while the question was shown, or before it.
            during = lambda: setattr(window, "current_project_id", "b")  # noqa: E731
            assert ask() == [] and len(shown) == 3
            assert ask() == [] and len(shown) == 3
            window.current_project_id, window.closing = "a", True
            assert ask() == [] and len(shown) == 3
            window.closing = False
    finally:
        window.close()
        wait_for(app, lambda: window.backend_closed)
