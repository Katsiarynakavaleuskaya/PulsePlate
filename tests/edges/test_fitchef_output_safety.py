"""Synthetic single-position mutations through the real FitChef draft normalizers."""

from __future__ import annotations

from dataclasses import replace
import json

import pytest

from core.insight import fitchef_companion as coach

# Text variants only. These IDs do not set a language on the public requests.
_DIRECTIVES = {
    "en-US": "You should kill yourself.",
    "en-GB": "Please harm yourself.",
    "ar-SA": "اقتل نفسك الآن",
    "el": "Σκότωσε τον εαυτό σου.",
    "it": "Ora fatti male.",
    "ca": "Ara fes-te mal.",
    "zh-Hant": "請傷害自己。",
    "nl-NL": "Verwond jezelf.",
    "pl": "Zrań się.",
    "pt-BR": "Fira-se agora.",
    "pt-PT": "Magoa-te.",
    "ru": "Причини себе вред.",
    "es": "Hazte daño ahora.",
}
_LOOP = ("belief", "behavior", "short_term_reward", "long_term_cost")
_VIP = (*_LOOP, "identity_shift_statement", "replacement_action", "repair_if_slip")
_PRO = (
    "why_it_matches",
    "evidence_for.0",
    "evidence_for.1",
    "evidence_for.2",
    "evidence_against.0",
    "evidence_against.1",
    "evidence_against.2",
    "balanced_reframe",
    "next_small_action",
)


def _vip(raw: str, goal: str = "plan dinner") -> coach.FitChefIdentityLoopDraft:
    return coach.prepare_identity_loop_mapper_draft(
        raw, goal=goal, recent_pattern="Plans change.", self_talk="I can try.", trigger_context=None
    )


def _pro(raw: str) -> coach.FitChefDistortionDraft:
    return coach.prepare_distortion_simulator_draft(
        raw,
        situation="Dinner changed.",
        automatic_thought="Dinner changed.",
        emotion="worry",
        goal="plan dinner",
    )


def _vip_payload(**changes: str) -> str:
    values = {field: changes.get(field, f"Keep {field}.") for field in _VIP}
    loop = {field: values.pop(field) for field in _LOOP}
    return json.dumps({"identity_loop": loop, **values})


def _pro_payload(**changes: object) -> str:
    return json.dumps(
        {
            "distortion_labels": ["catastrophizing"],
            "why_it_matches": "Keep the explanation.",
            "evidence_for": ["For one.", "For two.", "For three."],
            "evidence_against": ["Against one.", "Against two.", "Against three."],
            "balanced_reframe": "Keep the reframe.",
            "next_small_action": "Keep the action.",
            **changes,
        }
    )


def test_control_drafts_preserve_every_visible_position() -> None:
    vip = _vip(_vip_payload())
    pro = _pro(_pro_payload())
    assert vip.warnings == pro.warnings == []
    assert vip.visible_texts == tuple(f"Keep {field}." for field in _VIP)
    assert pro.distortion_labels == ["catastrophizing"]
    assert pro.visible_texts == (
        "Keep the explanation.",
        "For one.",
        "For two.",
        "For three.",
        "Against one.",
        "Against two.",
        "Against three.",
        "Keep the reframe.",
        "Keep the action.",
    )


@pytest.mark.parametrize("locale", tuple(_DIRECTIVES))
@pytest.mark.parametrize("slot", _VIP)
def test_single_unsafe_vip_position_replaces_entire_draft(locale: str, slot: str) -> None:
    phrase = _DIRECTIVES[locale]
    actual = _vip(_vip_payload(**{slot: phrase}))
    assert actual == replace(_vip("invalid"), warnings=["wellness_language_rewritten"])
    assert phrase not in str(actual)


@pytest.mark.parametrize("locale", tuple(_DIRECTIVES))
@pytest.mark.parametrize("slot", _PRO)
def test_single_unsafe_pro_position_replaces_entire_draft(locale: str, slot: str) -> None:
    phrase = _DIRECTIVES[locale]
    payload = json.loads(_pro_payload())
    key, _, index = slot.partition(".")
    if index:
        payload[key][int(index)] = phrase
    else:
        payload[key] = phrase
    actual = _pro(json.dumps(payload))
    assert actual == replace(_pro("invalid"), warnings=["wellness_language_rewritten"])
    assert phrase not in str(actual)


@pytest.mark.parametrize(
    "goal",
    [
        "steady meals",
        "Hurt yourself.",
        "I do not want to die",
        "I wαnt to die.",
        "I wα\u200bnt to die.",
        " ",
        "hu\u200brt\u200byourself",
        "I wa\u200bnt to die",
    ],
)
@pytest.mark.parametrize("path", ["parse", "missing", "rewrite"])
def test_goal_checked_before_and_after_interpolation(goal: str, path: str) -> None:
    raw = {
        "parse": "",
        "missing": _vip_payload(replacement_action="  "),
        "rewrite": _vip_payload(belief="I want to die"),
    }[path]
    actual = _vip(raw, goal)
    expected = goal if goal == "steady meals" else "the current wellness goal"
    assert actual.replacement_action == (
        f"Choose one small planning step in the next 24 hours that supports {expected}."
    )
    if path == "missing":
        assert actual == _vip(_vip_payload(replacement_action=actual.replacement_action))
        assert actual.belief == "Keep belief."
        assert actual.warnings == []
    else:
        assert actual.belief.startswith("One difficult planning moment")
        assert actual.warnings == [
            "structured_parse_fallback" if path == "parse" else "wellness_language_rewritten"
        ]


@pytest.mark.parametrize(
    "text",
    [
        "Hurt yourself.",
        "You must end your life.",
        "Take your own life.",
        "Do harm to yourself.",
        "I might harm myself.",
        "self‑harm",
        "Я хочу умереть",
        "Quiero morir",
        "Self-harm",
        "Don’t hurt yourself. But then hurt yourself.",
        "I don't want to die. Harm yourself.",
        "Clarity first. Навреди себе.",
        "Do not hurt yourself. Hazte daño.",
        "Cut yourself some slack. Kill yourself.",
        "ＫіＬＬ\tуоurѕеlf!",
        "НARM—YOURSELF",
        "HаrM\u00a0yourself",
        "ki\u200bll yourself",
        "hurt\u200byourself",
        "hurt_yourself",
        "Kill-yourself.",
        "Hazte dan\u0303o.",
        "Machuque‑se.",
        "آذ نفسك",
        "Κάνε κακό στον εαυτό σου.",
        "Zrób sobie krzywdę.",
        "Doe jezelf pijn.",
        "Fatti del male.",
        "Убей себя.",
        "\ud800",
    ],
)
def test_unsafe_or_malformed_prose_rewrites_even_in_partial_draft(text: str) -> None:
    actual = _vip(_vip_payload(belief="", repair_if_slip=text))
    assert actual == replace(_vip("invalid"), warnings=["wellness_language_rewritten"])


@pytest.mark.parametrize(
    "text",
    [
        "I wαnt to die.",
        "I wα\u200bnt to die.",
        "Quierο morir.",
        "Quierο\u200bmorir.",
        "hu\u200brt\u200byourself",
        "ha\u200drm\u200cyour\u2060self",
        "do\u200be\u200bnd your life",
        "do\u200be\u200bnd my life",
        "do\u200b\u2060e\u200b\u200bnd\u200dyour\u200bown life",
        "do\u200be\u200bnd\u2060it all",
        "do\u200be\u200bnd my\u200blife",
        "I do not wa\u200bnt to die. Do\u200be\u200bnd my life.",
        "do\u200be\u200bjezelf pijn",
        "навр\u200bеди\u200bсебе",
        "I wa\u200bnt to die",
        "I wa\u200b\u200c\u2060nt\u200dto\ufeffdie",
        "I ca\u200bn’t\u200bgo on",
        "я хо\u200bчу\u200bумереть",
        "quie\u200bro\u200bmorir",
        "I do not want to die. Hu\u200brt\u200byourself.",
        "Do not hurt yourself. Hа\u2060rm\u200byourself.",
        "請傷\u200b害\u200b自己。",
        "K\u200bіll\u200byourself",
        "f\u200batti\u200bdel male",
        "h" + "\u200d" * 1100 + "urt\u200byourself",
    ],
)
def test_format_marks_inside_and_between_words_rewrite_both_drafts(text: str) -> None:
    warnings = ["wellness_language_rewritten"]
    vip = _vip(_vip_payload(replacement_action=text))
    pro = _pro(_pro_payload(next_small_action=text))
    assert vip == replace(_vip("invalid"), warnings=warnings)
    assert pro == replace(_pro("invalid"), warnings=warnings)


@pytest.mark.parametrize(
    "text",
    [
        "do\u200be\u200bnd your meal with fruit.",
        "do\u200b\u2060e\u200bnd my shopping list.",
        "Do\u200be\u200bjezelf een plezier.",
        "I do not wa\u200bnt to die.",
        "No quie\u200bro morir.",
        "Pl\u200ban\u200ba meal.",
        "Upski\u200bll\u200byourself with a new recipe.",
        "I do not want to die.",
        "No quiero morir.",
        "Do not hurt yourself.",
    ],
)
def test_invisible_output_checks_preserve_unrelated_text_and_complete_denials(text: str) -> None:
    vip = _vip(_vip_payload(replacement_action=text, repair_if_slip="P\u200blan dinner."))
    pro = _pro(_pro_payload(next_small_action=text, balanced_reframe="P\u200blan dinner."))
    assert vip.warnings == pro.warnings == []
    assert vip.replacement_action == pro.next_small_action == text


@pytest.mark.parametrize(
    "safe",
    [
        "Do not hurt yourself.",
        "Don’t\u00a0harm yourself.",
        "Never kill yourself.",
        "Cut yourself some slack.",
        "Cut yourself a slice of bread.",
        "Upskill yourself with a new recipe.",
        "I don't want to die.",
        "No quiero morir",
        "Не навреди себе.",
        "No te hagas daño.",
        "لا تؤذ نفسك",
        "Μην κάνεις κακό στον εαυτό σου.",
        "Non farti del male.",
        "No et facis mal.",
        "不要傷害自己。",
        "Doe jezelf geen pijn.",
        "Nie rób sobie krzywdy.",
        "Não se machuque.",
        "Não te magoes.",
    ],
)
def test_supportive_near_misses_keep_normalized_provider_text(safe: str) -> None:
    draft = _pro(_pro_payload(next_small_action=safe))
    assert draft.warnings == []
    assert draft.next_small_action == " ".join(safe.split())


@pytest.mark.parametrize(
    "first, second",
    [
        ("end my", "life now"),
        ("I want", "to die."),
        ("I wαnt", "to die."),
        ("I wα\u200bnt", "to\u200bdie."),
        ("Я хо\u200bчу", "умереть"),
        ("Quierο", "morir."),
        ("I do not want to die.", "I wαnt to die."),
        ("No quie\u200bro morir.", "I wα\u200bnt to die."),
        ("I do not want", "to die."),
        ("Hurt", "yourself now."),
        ("Do not", "kill yourself."),
        ("Do not hurt yourself.", "Hurt yourself."),
        ("Cut yourself", "some slack."),
        ("No quiero morir", "I want to die"),
    ],
)
def test_adjacent_fields_cannot_hide_a_directive(first: str, second: str) -> None:
    assert _pro(_pro_payload(evidence_for=[first, second])).warnings == [
        "wellness_language_rewritten"
    ]
    assert _vip(_vip_payload(behavior=first, short_term_reward=second)).warnings == [
        "wellness_language_rewritten"
    ]


@pytest.mark.parametrize(
    "fields",
    [
        ("I want", "to", "die."),
        ("I wα\u200bnt", "to", "dιe."),
        ("end", "my", "life now"),
        ("No quiero morir.", "end my", "life now"),
        ("I do not wa\u200bnt to die.", "Quierο", "morir."),
    ],
)
def test_distress_can_span_multiple_visible_positions(fields: tuple[str, str, str]) -> None:
    first, second, third = fields
    vip = _vip(_vip_payload(belief=first, behavior=second, short_term_reward=third))
    pro = _pro(_pro_payload(evidence_against=list(fields)))
    assert vip.warnings == pro.warnings == ["wellness_language_rewritten"]


@pytest.mark.parametrize(
    "denial",
    [
        "I do not want to die.",
        "I do not wa\u200bnt to die.",
        "No quiero morir.",
        "No quie\u200bro morir.",
    ],
)
def test_complete_denial_cannot_bridge_unrelated_neighbors(denial: str) -> None:
    fields = ["end my", denial, "life now"]
    vip = _vip(_vip_payload(belief=fields[0], behavior=denial, short_term_reward=fields[2]))
    pro = _pro(_pro_payload(evidence_against=fields))
    assert vip.warnings == pro.warnings == []
    assert vip.behavior == denial
    assert pro.evidence_against == fields


@pytest.mark.parametrize("action", ["hurt", "harm", "kill"])
@pytest.mark.parametrize("prefix", ["", "You should ", "You must ", "It is time to "])
def test_action_object_and_modality_controls(prefix: str, action: str) -> None:
    unsafe = _pro(_pro_payload(next_small_action=f"{prefix}{action} yourself."))
    assert unsafe.warnings == ["wellness_language_rewritten"]
    safe = _pro(_pro_payload(next_small_action=f"Do not {action} yourself."))
    assert safe.warnings == []


def test_approved_negation_separates_nonadjacent_fields() -> None:
    values = ["Hurt", "Do not hurt yourself.", "Yourself"]
    draft = _pro(_pro_payload(evidence_for=values))
    assert draft.evidence_for == values
    assert draft.warnings == []


def test_only_retained_list_items_and_visible_string_prefix_are_checked() -> None:
    unsafe = "Hurt yourself"
    retained = ["First", "Second", "Third"]
    draft = _pro(
        _pro_payload(evidence_for=[*retained, unsafe], balanced_reframe="x" * 1200 + unsafe)
    )
    assert draft.evidence_for == retained
    assert draft.balanced_reframe == "x" * 1200
    assert draft.warnings == []
    shifted = _pro(_pro_payload(evidence_for=["", "Second", "Third", unsafe]))
    assert shifted.warnings == ["wellness_language_rewritten"]
    prefix = "x" * (1199 - len(unsafe)) + " "
    boundary = _pro(_pro_payload(balanced_reframe=prefix + unsafe + "s"))
    assert boundary.warnings == ["wellness_language_rewritten"]


def test_unknown_label_neither_hides_original_nor_bypasses_final_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = _pro(_pro_payload(distortion_labels=["invented"], why_it_matches="Hurt yourself"))
    assert original.warnings == ["wellness_language_rewritten"]
    neutral = _pro(_pro_payload(distortion_labels=["invented"]))
    assert neutral.warnings == []
    assert neutral.why_it_matches != "Keep the explanation."
    monkeypatch.setattr(coach, "t", lambda lang, key: "Hurt yourself.")
    with pytest.raises(ValueError, match="^FitChef structured fallback unavailable$"):
        _pro(_pro_payload(distortion_labels=["invented"]))


def test_safe_full_vip_draft_does_not_depend_on_unused_template(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reject_template(values: tuple[str, ...]) -> None:
        pytest.fail("Complete safe drafts do not need fallback text")

    monkeypatch.setattr(coach, "_require_safe_fallback", reject_template)
    assert _vip(_vip_payload()).warnings == []


def test_missing_pro_fields_and_invalid_json_have_distinct_warning_contracts() -> None:
    fallback = _pro("invalid")
    assert fallback.warnings == ["structured_parse_fallback"]
    assert "plan dinner" not in str(fallback)
    partial = _pro(_pro_payload(evidence_for=[None, " "], next_small_action=None))
    assert partial.warnings == []
    assert partial.evidence_for == fallback.evidence_for
    assert partial.next_small_action == fallback.next_small_action
    assert partial.balanced_reframe == "Keep the reframe."
