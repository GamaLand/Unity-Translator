"""review-multilingual-v7: residue and tag span hints, Turkish cue tuning, prompt v2."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from test_repository import draft
from test_translation_memory import approve as approve_unit
from test_translation_memory import memory_revisions, row, unit

from unitytranslator.control_markers import CONTROL_MARKER_ISSUE, validated
from unitytranslator.domain import CURRENT_PROMPT_VERSION, GenerationProfile
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.jobs import JobStore
from unitytranslator.providers import TURKISH_SUFFIX_RULE, LocalProvider
from unitytranslator.renpy_format import format_matches, tag_layout
from unitytranslator.reports import save_current_quality_audit
from unitytranslator.repository import ProjectRepository
from unitytranslator.translation_memory import apply, preview
from unitytranslator.ui.i18n import localized_issue_label, tr
from unitytranslator.validation import (
    ENGLISH_POSSESSIVE_REVIEW,
    MASKED_WORD_REVIEW,
    REVIEW_CHECKS_VERSION,
    TAG_SPAN_REVIEW,
    UNTRANSLATED_ENGLISH_REVIEW,
    V7_REVIEW_CODES,
    format_issues,
    issue_label,
    marker_kind,
    mask,
    review_issues,
)

DIALOGUE = "renpy-text-v3-dialogue"
STRINGS = "renpy-text-v3"
SUFFIX = validated([{"literal": " (disabled)", "role": "suffix"}])


def codes(source: str, target: str, **options: object) -> list[str]:
    return review_issues(source, target, **{"rules": DIALOGUE, **options})  # type: ignore[arg-type]


def test_version_and_localized_labels() -> None:
    assert REVIEW_CHECKS_VERSION == "review-multilingual-v7"
    assert V7_REVIEW_CODES == {
        ENGLISH_POSSESSIVE_REVIEW, MASKED_WORD_REVIEW, UNTRANSLATED_ENGLISH_REVIEW,
        TAG_SPAN_REVIEW,
    }
    for code in V7_REVIEW_CODES:
        assert issue_label(code) != code
        assert localized_issue_label(code) == tr(issue_label(code))


@pytest.mark.parametrize(("source", "target", "language", "flagged"), [
    ("[x.possessive_title]'s cat", "[x.possessive_title]'s kedisi", "tr", True),
    ("[x.possessive_title]'s cat", "[x.possessive_title]’s kedisi", "tr", True),
    ("[x.possessive_title]'s cat", "[x.possessive_title]'ın kedisi", "tr", False),
    ("[x.possessive_title]'s cat", "[x.possessive_title]'si", "tr", False),  # Turkish 'si
    ("[x.title]'s cat", "Die Katze von [x.title]'s", "de", True),
    ("[x.title]'s cat", "Кошка [x.title]'s", "ru", True),
    ("[x.title]'s cat", "[x.title]'s kat", "nl", False),  # Dutch writes Anna's
    ("[x.title]'s cat", "[x.title]'s cat", "en", False),
    ("Steph's car", "Steph's arabası", "tr", True),  # a name copied with its 's
    ("Steph's car", "Steph'in arabası", "tr", False),
    ("Let's go, it's late", "Let's gidelim", "tr", False),  # not a possessive
    ("The [[name]]'s value", "[[name]]'s değeri", "tr", False),  # an escape, not a variable
    # Chinese and Japanese write no space after a leftover 's.
    ("[name]'s room", "[name]'s房间", "zh", True),
    ("[name]'s room", "[name]'s 房间", "zh", True),
    ("[name]'s room", "[name]的房间", "zh", False),
    ("Mira's room", "Mira'sの部屋", "ja", True),
    ("Mira's room", "これはMira'sの部屋", "ja", True),
    ("Mira's room", "Miraの部屋", "ja", False),
    ("Mira's room", "Mira'sı gördüm", "tr", False),  # a Latin letter follows: Turkish 'sı
])
def test_english_possessive(source: str, target: str, language: str, flagged: bool) -> None:
    issues = codes(source, target, target_language=language)
    assert (ENGLISH_POSSESSIVE_REVIEW in issues) is flagged


def test_english_possessive_after_i2_parameters_and_preserved_names() -> None:
    assert ENGLISH_POSSESSIVE_REVIEW in review_issues("{0}'s sword", "{0}'s kılıcı")
    assert ENGLISH_POSSESSIVE_REVIEW not in review_issues("{0}'s sword", "{0}'ın kılıcı")
    # A lower-case preserved name is found through the glossary rule.
    assert ENGLISH_POSSESSIVE_REVIEW in review_issues(
        "the iPhone's screen", "iPhone's ekranı", preserved_names=["iPhone"],
    )
    assert ENGLISH_POSSESSIVE_REVIEW not in review_issues(
        "the iPhone's screen", "iPhone'un ekranı", preserved_names=["iPhone"],
    )


@pytest.mark.parametrize(("source", "target", "flagged"), [
    ("Curse the rain", "Lanet olası y**", True),
    ("Curse that crow", "Şu l*net karga", True),
    ("Bless the cook", "Aşçıya ◯◯◯", True),
    ("Shut up", "Kapa çeneni ●●●", True),
    ("Damn it", "Kahretsin #@!", True),
    ("Damn it!!!", "Kahretsin!!!", False),
    ("Costs $$$", "Pahalı $$$", False),
    ("Hi f***", "Selam f***", False),  # already masked in the source
    ("Pay {color=#f00}now{/color}", "{color=#f00}Şimdi{/color} öde", False),  # tag values
    ("Raise [x] to 50%%", "[x] değerini %%50 yap", False),
])
def test_masked_words(source: str, target: str, flagged: bool) -> None:
    assert (MASKED_WORD_REVIEW in codes(source, target)) is flagged


@pytest.mark.parametrize(("source", "target", "language", "flagged"), [
    ("I want you with me.", "Seni istiyorum, you know what I mean.", "tr", True),
    ("I want you with me.", "Seni yanımda istiyorum.", "tr", False),
    # Turkish her (every), can (soul) and of (ugh) are not English residue.
    ("Every time, ugh.", "Her zaman can sıkıcı, of.", "tr", False),
    ("Say it.", "Söyle, the end.", "tr", False),  # one function word only
    # Turkish not (note, grade), he (yeah) and has (pure) are Turkish words.
    ("Yeah, I took notes.", "He, not aldım.", "tr", False),
    ("Pure silk, yeah.", "Has ipek, he.", "tr", False),
    ("Read it.", "He, not: the book is yours.", "tr", True),  # other English words remain
    ("In need, he helps.", "In der Not hilft er with ihm.", "de", False),  # German Not
    ("Which one do you mean?", "Was willst du? Ich will es.", "de", False),
    ("Which one do you mean?", "Was willst du with the knife?", "de", True),
    ("I love you", "Я люблю тебя, I love you", "ru", True),  # copied run of three
    ("I love you", "Я люблю тебя, love you", "ru", False),  # two words only
    ("Go home", "Иди домой, the big apple", "ru", False),  # not copied from the source
    ("Go to the shop now", "the shopに今行って", "ja", False),
])
def test_untranslated_english(source: str, target: str, language: str, flagged: bool) -> None:
    issues = codes(source, target, target_language=language)
    assert (UNTRANSLATED_ENGLISH_REVIEW in issues) is flagged


def test_untranslated_english_skips_names_tokens_and_unchanged_text() -> None:
    title = "Gone with the Wind"
    assert UNTRANSLATED_ENGLISH_REVIEW in codes(f"Read {title}.", f"{title} oku.")
    assert UNTRANSLATED_ENGLISH_REVIEW not in codes(
        f"Read {title}.", f"{title} oku.", preserved_names=[title],
    )
    assert UNTRANSLATED_ENGLISH_REVIEW not in codes(
        f"Read {title}.", f"{title} oku.", category="CharacterNames",
    )
    # Interpolations and tags are not text; an unchanged record keeps its own code.
    assert UNTRANSLATED_ENGLISH_REVIEW not in codes(
        "Hi [the_girl.title] {i}is{/i} here", "Selam [the_girl.title] {i}burada{/i}",
    )
    assert codes("To the moon", "To the moon") == ["unchanged_source"]


@pytest.mark.parametrize(("source", "target", "markers", "flagged"), [
    # Equal structure passes, with or without a suffix marker.
    ("Pay her\n{color=#f00}Requires money{/color} (disabled)",
     "Öde\n{color=#f00}Para gerekir{/color} (disabled)", SUFFIX, False),
    ("Pay her\n{color=#f00}Requires money{/color} (disabled)",
     "Öde\n{color=#f00}Para gerekir{/color} (devre dışı)", (), False),
    # The label moved into the span.
    ("Pay her\n{color=#f00}Requires money{/color}",
     "\n{color=#f00}Öde, para gerekir{/color}", (), True),
    # Text pushed out of the span, in front of the suffix marker.
    ("Hire her\n{color=#f00}Requires: Hire [p.title]{/color} (disabled)",
     "Al\n{color=#f00}Gerekir: [p.title]{/color} İşe al (disabled)", SUFFIX, True),
    # A span emptied, with its words outside.
    ("Go {color=#f00}now{/color}", "Git {color=#f00} {/color}şimdi", (), True),
    # Nested tags form one top-level span.
    ("Go\n{color=#f00}{size=18}Requires more{/size}{/color}",
     "Git\n{color=#f00}{size=18}Daha fazla gerekir{/size}{/color}", (), False),
    ("Go\n{color=#f00}{size=18}Requires more{/size}{/color}",
     "\n{color=#f00}{size=18}Git{/size}{/color} daha fazla gerekir", (), True),
    # Self-closing tags are boundaries.
    ("Wait{w} now go", "Bekle{w} şimdi git", (), False),
    ("Wait{w} now go", "{w}Şimdi bekle ve git", (), True),
    # Emphasis spans wrap words a translation may move.
    ("It looked {i}so bright{/i}!", "{i}Çok parlak görünüyordu{/i}!", (), False),
    # Verb-final order moves the outside text of a line from before a span to after it.
    ("You need {color=#f00}10 gold{/color}.", "{color=#f00}10 altın{/color} gerekiyor.",
     (), False),
    ("I need {color=#f00}the key{/color} now.",
     "{color=#f00}Anahtara{/color} şimdi ihtiyacım var.", (), False),
    ("Open {size=+5}the door{/size}", "{size=+5}Kapıyı{/size} aç", (), False),
    # ... but not across a line break, and an emptied line is still found.
    ("Pay her\n{color=#f00}Requires money{/color}",
     "\n{color=#f00}Para gerekir{/color} öde", (), True),
    ("Pay her\n{color=#f00}Requires money{/color} now",
     "Öde\n{color=#f00}Para gerekir{/color}", (), True),
    ("Hi", "Merhaba", (), False),
])
def test_tag_span_layout(source: str, target: str, markers: tuple, flagged: bool) -> None:
    issues = review_issues(source, target, rules=STRINGS, markers=markers)
    assert (TAG_SPAN_REVIEW in issues) is flagged


def test_tag_span_leaves_a_moved_suffix_to_the_control_marker_check() -> None:
    source = "Pay her\n{color=#f00}Requires money{/color} (disabled)"
    pushed = "Öde\n{color=#f00}Para{/color} (disabled) gerekir"
    assert format_issues(source, pushed, rules=STRINGS, markers=SUFFIX) == [CONTROL_MARKER_ISSUE]
    assert TAG_SPAN_REVIEW not in review_issues(source, pushed, rules=STRINGS, markers=SUFFIX)
    layout = tag_layout(source, printf=True, custom=True)
    assert [part.strip() for part in layout.segments] == ["Pay her", "(disabled)"]
    assert [part.strip() for part in layout.interiors] == ["Requires money"]


@pytest.mark.parametrize(("source", "target"), [
    # Negative Turkish forms the v6 cues did not know (invented sentences).
    ("Please don't wait for me tonight.", "Bu gece beni bekleme."),
    ("Never touch the lamp.", "Sakın lambaya dokunma."),
    ("I couldn't open the gate!", "Kapıyı açamazdım!"),
    ("I can't lift this box.", "Bu kutuyu kaldıramam."),
    ("I can't lift this box [q.nick].", "Bu kutuyu kaldıramam [q.nick]."),
    ("We won't sell the farm.", "Çiftliği satmayacağız."),
    ("They shouldn't argue.", "Tartışmamalılar!"),
    ("So the baby doesn't cry.", "Bebek ağlamasın diye."),
    ("Let the guests not leave.", "Misafirler gitmesinler."),
    ("What if the bus doesn't come?", "Ya otobüs gelmezse?"),
    ("Guests who don't pay.", "Ödemeyen misafirler."),
    ("The key isn't here yet!", "Anahtar daha yokken!"),
    ("No pets allowed.", "Evcil hayvan yasak."),
    ("Oh no! Fine.", "Eyvah! Peki."),
    ("Oh no, the cake!", "Eyvah, pasta!"),
    ("The tea is hot, isn't it?", "Çay sıcak, değil mi?"),
    ("You can swim, right?", "Yüzebilirsin, değil mi?"),
    ("You can swim right?", "Yüzebilirsin değil mi?"),
    # A "değil mi" question without a comma is the negated predicate.
    ("You aren't tired?", "Yorgun değil misin?"),
    ("Is the door not locked?", "Kapı kilitli değil mi?"),
    ("He's not home?", "Evde değil mi?"),
    # Condition cues.
    ("At least for a week.", "En azından bir hafta."),
    ("Sure, if you like.", "Tabii, dilersen."),
    ("It would be odd if I asked.", "Sorsam garip olur."),
    ("Let's see if it floats.", "Bakalım yüzüyor mu."),
    ("I wonder if the shop is open.", "Dükkanın açık olup olmadığını merak ediyorum."),
    ("Only one ticket.", "Tek bir bilet."),
    ("It costs more than the hat.", "Şapkadan çok daha fazla tutar."),
    ("After you eat, sleep.", "Yiyince uyu."),
])
def test_turkish_cues_accept_faithful_translations(source: str, target: str) -> None:
    issues = codes(source, target)
    assert "negation_content_review" not in issues
    assert "mechanical_condition_review" not in issues


@pytest.mark.parametrize(("source", "target", "issue"), [
    # A dropped negation is still found next to look-alike words.
    ("Don't call my grandma.", "Nineme telefon et.", "negation_content_review"),
    ("I can't fix the fence.", "Çiti tamir ederim.", "negation_content_review"),
    ("I'm not going to sell the car.", "Arabayı satacağım.", "negation_content_review"),
    ("We shouldn't wait.", "Beklemeliyiz.", "negation_content_review"),
    ("Okay, I won't.", "Tamam, yaparım.", "negation_content_review"),  # tamam is not -mAm
    ("Nothing at all? Oh no!", "Eyvah, hepsi mi?", "negation_content_review"),
    ("It isn't red, is it?", "Kırmızı, değil mi?", "negation_content_review"),
    # Affirmative verbal nouns share -mAsI and -mAm spellings with negative forms.
    ("I don't want him to come.", "Onun gelmesini istiyorum.", "negation_content_review"),
    ("Don't let him do it.", "Onun yapmasına izin ver.", "negation_content_review"),
    ("I don't need to go.", "Gitmem lazım.", "negation_content_review"),
    ("I don't need to go.", "Gitmem gerek.", "negation_content_review"),
    # "Oh no" is an interjection only before punctuation or the end.
    ("Oh, no one knows.", "Ah, herkes biliyor.", "negation_content_review"),
    ("Oh, no way!", "Ah, tabii!", "negation_content_review"),
    # An added negation is still flagged; ambiguous broad forms never count for it.
    ("You can come.", "Gelemezsin.", "negation_content_review"),
    ("You can come, can you?", "Gelemezsin, değil mi?", "negation_content_review"),
    ("Before attacking", "Saldırdıktan sonra", "mechanical_condition_review"),
    ("At least 3 points", "En fazla 3 puan", "mechanical_condition_review"),
])
def test_turkish_cues_still_flag_changed_meaning(source: str, target: str, issue: str) -> None:
    assert issue in codes(source, target)
    assert "negation_content_review" not in codes("You can eat an apple.", "Bir elma yiyebilirsin")


@pytest.mark.parametrize("target", [
    "[n.fname]'ya dönmeden önce ustalığı %%2'ye çıkarmalıyız.",  # moved across [n.fname]
    "Ustalığı %%2'ye çıkarmalıyız, sonra [n.fname]'ya döneriz.",
    "Ustalığı 2%% yapmalıyız, sonra [n.fname]'ya döneriz.",
])
def test_literal_percent_may_move(target: str) -> None:
    source = "We should bring its mastery to 2%% before we go back to [n.fname]."
    for rules in (DIALOGUE, STRINGS):
        assert format_issues(source, target, rules=rules) == []
    masked = mask(source, rules=DIALOGUE)
    # The escape is shown as the plain percent sign it displays; only [n.fname] is masked.
    (name,) = masked.replacements
    assert masked.percent == 1 and masked.text.count("%") == 1 and "%%" not in masked.text
    reply = target.replace("%%", "%").replace("[n.fname]", name)
    assert masked.restore(reply) == target


@pytest.mark.parametrize("reply", [
    "Ustalığı %10% yap, {name}.",  # an added percent sign
    "Ustalığı yüzde 10 yap, {name}.",  # the percent sign dropped
    "Ustalığı %%10 yap, {name}.",  # the model escaped it itself
])
def test_plain_percent_reply_keeps_the_exact_count(reply: str) -> None:
    masked = mask("Reach 10%% mastery, [n.fname].", rules=DIALOGUE)
    (name,) = masked.replacements
    with pytest.raises(ValueError):
        masked.restore(reply.format(name=name))
    assert masked.restore(f"Ustalığı %10 yap, {name}.") == "Ustalığı %%10 yap, [n.fname]."


@pytest.mark.parametrize("source", [
    "Odds 5% and 2%%, [n.fname].",  # a bare percent sign as well
    "Volume %d%%",  # a printf conversion holds a percent sign
    "Rate [r:.0%] and 2%%",  # an interpolation format holds one
])
def test_percent_escapes_stay_markers_when_the_text_uses_percent_otherwise(source: str) -> None:
    rules = STRINGS if "%d" in source else DIALOGUE
    masked = mask(source, rules=rules)
    assert masked.percent == 0 and "%%" in masked.replacements.values()


def test_dialogue_template_rejects_an_added_bare_percent() -> None:
    source = "Reach 10%% mastery for [who]."
    assert format_issues(source, "[who] için %10%% ustalık.", rules=DIALOGUE) != []
    assert format_issues(source, "[who] için %%10 ustalık.", rules=DIALOGUE) == []


@pytest.mark.parametrize("target", [
    "Ustalığı %2'ye çıkar, [n.fname] {b}şimdi{/b}.",  # the literal percent lost its escape
    "Ustalığı %%2 %%'ye çıkar, [n.fname] {b}şimdi{/b}.",  # one added
    "{b}Şimdi{/b} ustalığı %%2 yap, [n.fname].",  # other tokens still keep their order
])
def test_literal_percent_count_and_other_order_are_kept(target: str) -> None:
    source = "Raise it to 2%%, [n.fname] {b}now{/b}."
    assert format_matches(source, "[n.fname], ustalığı %%2'ye {b}şimdi{/b} çıkar.")
    assert not format_matches(source, target)
    assert format_issues(source, target, rules=DIALOGUE) != []


@pytest.mark.parametrize(("token", "rules", "kind"), [
    ("[mc.name]", DIALOGUE, "name"),
    ("[the_loser.fname]", DIALOGUE, "name"),
    ("[the_girl.possessive_title!c]", DIALOGUE, "title"),
    ("[the_person.mc_title]", DIALOGUE, "title"),
    ("[so_title]", DIALOGUE, "title"),
    ("[cost]", DIALOGUE, "number"),
    ("[bribe_cost]", DIALOGUE, "number"),
    ("[x:.2f]", DIALOGUE, "number"),
    ("[x!t:d]", DIALOGUE, "number"),
    ("[attempts]", DIALOGUE, "text"),
    ("[the_clothing.display_name]", DIALOGUE, "text"),
    ("%%", DIALOGUE, "percent"),
    ("%d", STRINGS, "number"),
    ("%(name)s", STRINGS, "name"),
    ("{i}", DIALOGUE, "tag"),
    ("{menu_red}", STRINGS, "tag"),
    ("\n", DIALOGUE, "line_break"),
    ("[[", DIALOGUE, "literal"),
    ("{0}", "protected-i2-v4", "text"),
    ("{0:F2}", "protected-i2-v4", "number"),
    ("{[PLAYER_NAME]}", "protected-i2-v4", "text"),
    ("{name}", "protected-i2-v4", "name"),
    ("<b>", "protected-i2-v4", "tag"),
])
def test_marker_kinds_come_from_the_last_identifier(token: str, rules: str, kind: str) -> None:
    assert marker_kind(token, rules) == kind


def prompt_provider(seen: list[dict]) -> LocalProvider:
    def handler(request):
        payload = json.loads(request.content)
        seen.append(payload)
        value = json.loads(payload["messages"][1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
            "translations": [{"id": value["id"], "text": value["source"]}],
        })}}]})

    return LocalProvider("lm-studio", "http://localhost:1234", httpx.MockTransport(handler))


def test_prompt_v2_sends_marker_kinds_and_the_turkish_rule_only_for_turkish() -> None:
    source = "[the_girl.possessive_title]'s cup costs [cost] and 2%%, [mc.name]. (disabled)"
    seen: list[dict] = []
    provider = prompt_provider(seen)
    for language in ("tr", "de"):
        asyncio.run(provider.translate_record(
            "synthetic", source, "record", "en", language, context_tokens=8192,
            prompt_version="translate-v2", format_rules=DIALOGUE, control_markers=SUFFIX,
        ))
    turkish, german = seen
    system = turkish["messages"][0]["content"]
    assert system.startswith("Translate the source data") and system.endswith(
        TURKISH_SUFFIX_RULE
    )
    assert TURKISH_SUFFIX_RULE not in german["messages"][0]["content"]
    data = json.loads(turkish["messages"][1]["content"])
    # The only percent use is a `%%` escape, so the model sees a plain "2%" instead.
    assert [item["kind"] for item in data["markers"]] == ["title", "number", "name", "fixed"]
    assert "and 2%, " in data["source"]
    assert all(set(item) == {"marker", "kind"} for item in data["markers"])
    assert all(item["marker"] in data["source"] for item in data["markers"])
    encoded = turkish["messages"][1]["content"]
    assert "possessive_title" not in encoded and "mc.name" not in encoded
    # translate-v1 is still served unchanged, without marker kinds.
    seen.clear()
    result = asyncio.run(provider.translate_record(
        "synthetic", source, "record", "en", "tr", context_tokens=8192,
        prompt_version="translate-v1", format_rules=DIALOGUE,
    ))
    assert result["prompt_version"] == "translate-v1"
    assert "markers" not in json.loads(seen[0]["messages"][1]["content"])
    assert TURKISH_SUFFIX_RULE not in seen[0]["messages"][0]["content"]
    assert ENGLISH_POSSESSIVE_REVIEW in result["issues"]  # the echo kept the English 's


def test_new_profiles_use_prompt_v2_and_a_v1_pilot_does_not_open_bulk(tmp_path: Path) -> None:
    assert CURRENT_PROMPT_VERSION == "translate-v2"
    current = GenerationProfile("lm-studio", "http://localhost:1234", "synthetic", 8192)
    assert current.prompt_version == "translate-v2"
    legacy = GenerationProfile(
        "lm-studio", "http://localhost:1234", "synthetic", 8192, prompt_version="translate-v1",
    )
    game = tmp_path / "game"
    game.mkdir()
    with ProjectRepository(ProjectPaths(game, tmp_path / "project")) as repo:
        repo.ingest([draft("UI/a", "Start")], {})
        store = JobStore(repo)
        pilot = store.create(["UI/a"], legacy, kind="pilot")
        assert json.loads(store.job(pilot)["profile_json"])["prompt_version"] == "translate-v1"
        repo.db.execute("UPDATE jobs SET status='completed',report_seen=1 WHERE id=?", (pilot,))
        assert store.bulk_readiness(legacy)["allowed"]
        readiness = store.bulk_readiness(current)
        assert not readiness["allowed"] and readiness["different_fields"] == ["prompt_version"]
        with pytest.raises(ValueError, match="Invalid generation profile"):
            store.create(["UI/a"], GenerationProfile(
                "lm-studio", "http://localhost:1234", "synthetic", 8192,
                prompt_version="translate-v9",
            ))


def test_v6_revisions_keep_their_issues_and_memory_offers_a_fresh_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    game = tmp_path / "game"
    game.mkdir()
    with ProjectRepository(ProjectPaths(game, tmp_path / "project")) as repo:
        repo.ingest([unit("V/a", "Read it"), unit("V/t", "Read it")], {})
        approve_unit(repo, "V/a", "Oku, you know what I mean")
        monkeypatch.setattr(
            "unitytranslator.repository.REVIEW_CHECKS_VERSION", "review-multilingual-v6",
        )
        monkeypatch.setattr("unitytranslator.repository.review_issues", lambda *a, **k: [])
        apply(repo, preview(repo), user_action=True)
        monkeypatch.undo()
        [old] = memory_revisions(repo)
        assert json.loads(old["metadata_json"])["review_checks_version"] == (
            "review-multilingual-v6"
        )
        assert json.loads(old["issues_json"]) == []
        # The quality audit rechecks with v7 without changing revisions or statuses.
        before = list(repo.db.iterdump())
        report = save_current_quality_audit(repo)
        assert report["review_checks_version"] == REVIEW_CHECKS_VERSION
        assert report["issue_counts"][UNTRANSLATED_ENGLISH_REVIEW] == 2
        assert list(repo.db.iterdump()) == before
        # A source change and its reversal leave V/t without a current translation.
        repo.ingest([unit("V/a", "Read it"), unit("V/t", "Read")], {})
        repo.ingest([unit("V/a", "Read it"), unit("V/t", "Read it")], {})
        assert row(repo, "V/t")["translation_revision"] is None
        # The v6 candidate is not reused under v7: a fresh one records v7 and its hint.
        result = preview(repo)
        assert result["current"] == 1
        apply(repo, result, user_action=True)
        revision = row(repo, "V/t")["translation_revision"]
        assert revision != old["id"]
        fresh = repo.db.execute(
            "SELECT issues_json,metadata_json FROM translation_revisions WHERE id=?",
            (revision,),
        ).fetchone()
        assert json.loads(fresh["metadata_json"])["review_checks_version"] == (
            REVIEW_CHECKS_VERSION
        )
        assert UNTRANSLATED_ENGLISH_REVIEW in json.loads(fresh["issues_json"])
        stored = next(r for r in memory_revisions(repo) if r["id"] == old["id"])
        assert json.loads(stored["issues_json"]) == []
