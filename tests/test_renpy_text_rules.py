"""Ren'Py text-rule defaults, explicit upgrades and rule continuity; synthetic sources only."""

import json

import pytest
from test_jobs import profile
from test_renpy_scripts import approve, fixture

from unitytranslator.discovery import extract_to_project
from unitytranslator.jobs import JobStore
from unitytranslator.repository import ProjectRepository

SOURCE = '''label start:
    e "Hello [name!q]. 100% sure."
    $ day = _("Day %d of %(total)s")
    $ start = _("Start")
'''


def rows(repo: ProjectRepository) -> dict[str, dict]:
    return {row["source_text"]: row for row in repo.page()}


def descriptor_rules(repo: ProjectRepository) -> set[str]:
    return {
        json.loads(row[0])["format_rules"]
        for row in repo.db.execute("SELECT descriptor_json FROM source_descriptors")
    }


def test_new_projects_start_with_string_printf_protection(tmp_path) -> None:
    paths, _ = fixture(tmp_path, SOURCE)
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        # New projects use renpy-text-v4: v1/v2 protection plus balanced and registered
        # self-closing custom tags.
        assert descriptor_rules(repo) == {"renpy-text-v4"}
        current = rows(repo)
        assert repo.format_rules(current["Hello [name!q]. 100% sure."]["unit_id"]) == (
            "renpy-text-v4-dialogue"
        )
        key = current["Day %d of %(total)s"]
        assert repo.format_rules(key["unit_id"]) == "renpy-text-v4"
        with pytest.raises(ValueError):
            repo.edit(key["unit_id"], key["version"], "Gün")


def v1_project(tmp_path):
    paths, path = fixture(tmp_path, SOURCE)
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v1")
    with ProjectRepository(paths) as repo:
        approve(repo, "Hello [name!q]. 100% sure.", "Merhaba [name!q]. %100 eminim.")
        approve(repo, "Day %d of %(total)s", "Gün")  # Lossy, but valid under v1.
        approve(repo, "Start", "Başla")
    return paths, path


def test_explicit_upgrade_invalidates_only_failing_string_approvals(tmp_path) -> None:
    paths, _ = v1_project(tmp_path)
    with ProjectRepository(paths) as repo:
        before = rows(repo)
        pilot_identity = JobStore(repo).fingerprint()
    extract_to_project(paths, "game/script.rpy")  # A plain re-extraction keeps v1.
    with ProjectRepository(paths) as repo:
        assert descriptor_rules(repo) == {"renpy-text-v1"}
        assert rows(repo) == before
        assert JobStore(repo).fingerprint() == pilot_identity
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v2")
    with ProjectRepository(paths) as repo:
        assert descriptor_rules(repo) == {"renpy-text-v2"}
        after = rows(repo)
        assert {k: r["unit_id"] for k, r in after.items()} == {
            k: r["unit_id"] for k, r in before.items()
        }
        for kept in ("Hello [name!q]. 100% sure.", "Start"):
            assert after[kept]["status"] == "approved"
            assert after[kept]["version"] == before[kept]["version"]
        lossy = after["Day %d of %(total)s"]
        assert lossy["status"] == "needs_review"
        assert lossy["version"] == before["Day %d of %(total)s"]["version"] + 1
        assert lossy["translation_revision"] == before["Day %d of %(total)s"][
            "translation_revision"
        ]
        with pytest.raises(ValueError, match="protected format"):
            repo.approve(lossy["unit_id"], lossy["version"])
        snapshots = repo.db.execute("SELECT metadata_json FROM source_snapshots")
        record = [
            json.loads(row[0]) for row in snapshots
            if json.loads(row[0]).get("kind") == "format_rules_upgrade"
        ]
        assert len(record) == 1
        assert record[0]["invalidated_units"] == [lossy["unit_id"]]
        assert record[0]["invalidated_approvals"] == 1
        # A rule upgrade changes the pilot identity, so bulk work needs a new pilot.
        assert JobStore(repo).fingerprint() != pilot_identity


def test_downgrade_and_non_renpy_rules_are_refused(tmp_path) -> None:
    paths, _ = fixture(tmp_path, SOURCE)
    extract_to_project(paths, "game/script.rpy")
    with pytest.raises(ValueError, match="downgraded"):
        extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v1")
    with pytest.raises(ValueError, match="only be selected"):
        extract_to_project(paths, "game/script.rpy", format_rules="protected-i2-v4")


def test_upgrade_is_refused_while_a_job_is_queued(tmp_path) -> None:
    paths, _ = fixture(tmp_path, SOURCE)
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v1")
    with ProjectRepository(paths) as repo:
        JobStore(repo).create([r["unit_id"] for r in repo.page()], profile(), kind="pilot")
        before = list(repo.db.iterdump())
    with pytest.raises(ValueError, match="before upgrading"):
        extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v2")
    with ProjectRepository(paths) as repo:
        assert descriptor_rules(repo) == {"renpy-text-v1"}
        # Only the new snapshot row from the refused attempt could differ; none was written.
        assert list(repo.db.iterdump()) == before


def test_upgrade_also_invalidates_failing_retired_string_approvals(tmp_path) -> None:
    paths, path = v1_project(tmp_path)
    path.write_text(SOURCE.replace('    $ day = _("Day %d of %(total)s")\n', ""),
                    encoding="utf-8")
    extract_to_project(paths, "game/script.rpy")
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v2")
    path.write_text(SOURCE, encoding="utf-8")
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        restored = rows(repo)["Day %d of %(total)s"]
        assert restored["status"] == "needs_review"
        assert rows(repo)["Start"]["status"] == "approved"


def test_portable_archive_with_mixed_renpy_rules_is_refused(tmp_path) -> None:
    from unitytranslator.portable import PortableService

    paths, _ = fixture(tmp_path, SOURCE)
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        archive = json.loads(PortableService(repo).export().read_bytes())
    extra = dict(archive["source_descriptors"][0])
    extra.update(logical_id="renpy-script-8.1.2-v1:game/other.rpy", source_file="game/other.rpy",
                 format_rules="renpy-text-v1")
    archive["source_descriptors"].append(extra)
    target = tmp_path / "mixed.json"
    target.write_text(json.dumps(archive), encoding="utf-8")
    other = tmp_path / "other"
    other_paths, _ = fixture(other, SOURCE)
    with ProjectRepository(other_paths) as repo, pytest.raises(ValueError, match="one text rule"):
        PortableService(repo).read(target)


TAGGED = SOURCE + '''    e "{shake}Run!{/shake}"
    e "{pause}Wait."
    $ items = _("{wave}%d{/wave} items")
'''


def test_v3_protects_balanced_custom_tags_and_keeps_self_closing_ones_excluded(
    tmp_path,
) -> None:
    from unitytranslator.validation import review_issues

    paths, _ = fixture(tmp_path, TAGGED)
    result = extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v3")
    assert result["counts"]["records"] == 5
    with ProjectRepository(paths) as repo:
        current = rows(repo)
        assert "{pause}Wait." not in current
        shake = current["{shake}Run!{/shake}"]
        assert repo.format_rules(shake["unit_id"]) == "renpy-text-v3-dialogue"
        assert repo.format_rules(current["{wave}%d{/wave} items"]["unit_id"]) == "renpy-text-v3"
        for lossy in ("Koş!", "{shake}Koş!", "{shake=1}Koş!{/shake}", "{b}Koş!{/b}"):
            with pytest.raises(ValueError):
                repo.edit(shake["unit_id"], shake["version"], lossy)
        assert repo.edit(shake["unit_id"], shake["version"], "{shake}Koş!{/shake}")
        with pytest.raises(ValueError):
            key = current["{wave}%d{/wave} items"]
            repo.edit(key["unit_id"], key["version"], "{wave}{/wave} öğe")
    assert review_issues(
        "{shake}Run now{/shake}", "{shake}Hemen koş{/shake}", rules="renpy-text-v3-dialogue",
    ) == ["custom_tag_review:shake"]
    # One code per distinct tag; earlier rules report no custom tag codes.
    assert review_issues(
        "{b}{wave}a{/wave}{wave}b{/wave}{/b} {glitch=2}c{/glitch}",
        "{b}{wave}x{/wave}{wave}y{/wave}{/b} {glitch=2}z{/glitch}",
        rules="renpy-text-v3",
    ) == ["custom_tag_review:glitch", "custom_tag_review:wave"]
    assert review_issues("{b}Hi{/b}", "{b}Selam{/b}", rules="renpy-text-v3-dialogue") == []
    assert review_issues("{shake}Hi{/shake}", "{shake}Selam{/shake}", rules="renpy-text-v2") == [
        "unsupported_or_unbalanced_format"
    ]
    from unitytranslator.ui.i18n import localized_issue_label
    from unitytranslator.validation import issue_label

    assert "shake" in issue_label("custom_tag_review:shake")
    assert "shake" in localized_issue_label("custom_tag_review:shake")


def test_v2_projects_keep_v2_reading_until_an_explicit_v3_upgrade(tmp_path) -> None:
    paths, _ = fixture(tmp_path, TAGGED)
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v2")
    with ProjectRepository(paths) as repo:
        approve(repo, "Hello [name!q]. 100% sure.", "Merhaba [name!q]. %100 eminim.")
        approve(repo, "Day %d of %(total)s", "Gün %d / %(total)s")
        before = rows(repo)
        pilot_identity = JobStore(repo).fingerprint()
    assert "{shake}Run!{/shake}" not in before
    extract_to_project(paths, "game/script.rpy")  # A plain re-extraction keeps v2.
    with ProjectRepository(paths) as repo:
        assert descriptor_rules(repo) == {"renpy-text-v2"}
        assert rows(repo) == before
    with pytest.raises(ValueError, match="downgraded"):
        extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v1")
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v3")
    with ProjectRepository(paths) as repo:
        assert descriptor_rules(repo) == {"renpy-text-v3"}
        after = rows(repo)
        assert set(after) - set(before) == {"{shake}Run!{/shake}", "{wave}%d{/wave} items"}
        for text, row in before.items():
            kept = after[text]
            assert (kept["unit_id"], kept["status"], kept["version"]) == (
                row["unit_id"], row["status"], row["version"]
            )
        snapshots = repo.db.execute("SELECT metadata_json FROM source_snapshots")
        record = [
            json.loads(row[0]) for row in snapshots
            if json.loads(row[0]).get("kind") == "format_rules_upgrade"
        ]
        assert [(r["from"], r["to"], r["invalidated_units"]) for r in record] == [
            ("renpy-text-v2", "renpy-text-v3", [])
        ]
        assert JobStore(repo).fingerprint() != pilot_identity
    with pytest.raises(ValueError, match="downgraded"):
        extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v2")


def test_v1_to_v3_upgrade_invalidates_only_failing_printf_strings(tmp_path) -> None:
    paths, _ = v1_project(tmp_path)
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v3")
    with ProjectRepository(paths) as repo:
        current = rows(repo)
        assert current["Day %d of %(total)s"]["status"] == "needs_review"
        assert current["Start"]["status"] == current["Hello [name!q]. 100% sure."]["status"] == (
            "approved"
        )


def test_ingest_refuses_a_result_read_under_another_text_rule(tmp_path) -> None:
    from unitytranslator.discovery import probe_source
    from unitytranslator.reader_adapters import result_from_report

    paths, _ = fixture(tmp_path, TAGGED)
    base = probe_source(paths, "game/script.rpy")
    tagged = probe_source(paths, "game/script.rpy", text_rules="renpy-text-v3")
    assert tagged["counts"]["records"] == base["counts"]["records"] + 2
    assert {u["unit_id"] for u in base["units"]} < {u["unit_id"] for u in tagged["units"]}
    with ProjectRepository(paths) as repo:
        with pytest.raises(ValueError, match="another text rule"):
            repo.ingest_reader_result(result_from_report(base), format_rules="renpy-text-v3")
        with pytest.raises(ValueError, match="another text rule"):
            repo.ingest_reader_result(result_from_report(tagged), format_rules="renpy-text-v2")
        # A direct ingest of a base reading keeps the earlier default.
        repo.ingest_reader_result(result_from_report(base))
        assert descriptor_rules(repo) == {"renpy-text-v2"}


def test_template_custom_tag_blocks_read_only_under_v3() -> None:
    from unitytranslator.renpy_templates import parse_template

    raw = (
        b'translate sample start_1:\n\n    # e "Hello."\n    e ""\n\n'
        b'translate sample start_2:\n\n    # e "{shake}Run!{/shake}"\n    e ""\n\n'
        b'translate sample start_3:\n\n    # e "{pause}Wait."\n    e ""\n\n'
        b'translate sample strings:\n\n    old "{wave}Menu{/wave}"\n    new ""\n\n'
        b'    old "Quit"\n    new ""\n'
    )
    base = parse_template(raw, "sample")
    tagged = parse_template(raw, "sample", custom_tags=True)
    assert [r.source for r in base.records] == ["Hello.", "Quit"]
    assert dict(base.exclusions) == {"unsupported_text_syntax": 3}
    assert [r.source for r in tagged.records] == [
        "Hello.", "{shake}Run!{/shake}", "{wave}Menu{/wave}", "Quit",
    ]
    assert dict(tagged.exclusions) == {"unsupported_text_syntax": 1}
    base_ids = {u.unit_id for u in base.snapshot("game/tl/sample/a.rpy", "en").units}
    tagged_snapshot = tagged.snapshot("game/tl/sample/a.rpy", "en")
    assert base_ids < {u.unit_id for u in tagged_snapshot.units}
    assert tagged_snapshot.source.format_rules == "renpy-text-v3"


SELF_CLOSING = TAGGED + '''    e "It costs {energy=-5} energy."
    $ cost = _("{energy=-5} per day")
init python:
    config.self_closing_custom_text_tags["energy"] = energy_tag
'''


def latest_metadata(repo: ProjectRepository) -> dict:
    return json.loads(repo.db.execute(
        "SELECT metadata_json FROM source_snapshots WHERE metadata_json LIKE '%records%' "
        "ORDER BY created_at DESC,rowid DESC LIMIT 1"
    ).fetchone()[0])


def test_v3_projects_upgrade_to_v4_explicitly_without_invalidations(tmp_path) -> None:
    from unitytranslator.dialogue_context import snapshot_windows
    from unitytranslator.source_contracts import SourceDescriptor

    paths, _ = fixture(tmp_path, SELF_CLOSING)
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v3")
    with ProjectRepository(paths) as repo:
        approve(repo, "{shake}Run!{/shake}", "{shake}Koş!{/shake}")
        approve(repo, "Day %d of %(total)s", "Gün %d / %(total)s")
        approve(repo, "{wave}%d{/wave} items", "{wave}%d{/wave} öğe")
        before = rows(repo)
        pilot_identity = JobStore(repo).fingerprint()
    assert "It costs {energy=-5} energy." not in before
    extract_to_project(paths, "game/script.rpy")  # A plain re-extraction keeps v3.
    with ProjectRepository(paths) as repo:
        assert descriptor_rules(repo) == {"renpy-text-v3"}
        assert rows(repo) == before
        assert "self_closing_custom_tags" not in latest_metadata(repo)
    extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v4")
    with ProjectRepository(paths) as repo:
        assert descriptor_rules(repo) == {"renpy-text-v4"}
        after = rows(repo)
        assert set(after) - set(before) == {"It costs {energy=-5} energy.", "{energy=-5} per day"}
        assert "{pause}Wait." not in after
        for text, row in before.items():
            kept = after[text]
            assert (kept["unit_id"], kept["status"], kept["version"],
                    kept["translation_revision"], kept["source_revision"]) == (
                row["unit_id"], row["status"], row["version"], row["translation_revision"],
                row["source_revision"],
            )
        record = [
            json.loads(row[0])
            for row in repo.db.execute("SELECT metadata_json FROM source_snapshots")
            if json.loads(row[0]).get("kind") == "format_rules_upgrade"
        ]
        assert [(r["from"], r["to"], r["invalidated_units"], r["invalidated_approvals"])
                for r in record] == [("renpy-text-v3", "renpy-text-v4", [], 0)]
        assert JobStore(repo).fingerprint() != pilot_identity
        metadata = latest_metadata(repo)
        assert metadata["self_closing_custom_tags"]["names"] == ["energy"]
        assert repo.format_rules(after["It costs {energy=-5} energy."]["unit_id"]) == (
            "renpy-text-v4-dialogue"
        )
        descriptor = SourceDescriptor(**json.loads(repo.db.execute(
            "SELECT descriptor_json FROM source_descriptors WHERE active=1"
        ).fetchone()[0]))
    # Dialogue context windows are rebuilt (not dropped) for the v4 snapshot.
    windows = snapshot_windows(descriptor, metadata)
    assert after["It costs {energy=-5} energy."]["unit_id"] in windows
    with pytest.raises(ValueError, match="downgraded"):
        extract_to_project(paths, "game/script.rpy", format_rules="renpy-text-v3")


def test_ingest_maps_each_reader_rule_to_its_own_target(tmp_path) -> None:
    from unitytranslator.discovery import probe_source
    from unitytranslator.reader_adapters import result_from_report

    paths, _ = fixture(tmp_path, SELF_CLOSING)
    v3 = probe_source(paths, "game/script.rpy", text_rules="renpy-text-v3")
    v4 = probe_source(paths, "game/script.rpy", text_rules="renpy-text-v4")
    v1 = probe_source(paths, "game/script.rpy", text_rules="renpy-text-v1")
    assert v4["counts"]["records"] == v3["counts"]["records"] + 2
    with ProjectRepository(paths) as repo:
        with pytest.raises(ValueError, match="another text rule"):
            repo.ingest_reader_result(result_from_report(v3), format_rules="renpy-text-v4")
        # A v1 reading never carries the v4 label (it maps to v1 or v2 only).
        with pytest.raises(ValueError, match="another text rule"):
            repo.ingest_reader_result(result_from_report(v1), format_rules="renpy-text-v4")
        with pytest.raises(ValueError, match="another text rule"):
            repo.ingest_reader_result(result_from_report(v4), format_rules="renpy-text-v3")
        # A direct ingest takes the rule its reader declared.
        repo.ingest_reader_result(result_from_report(v4))
        assert descriptor_rules(repo) == {"renpy-text-v4"}
