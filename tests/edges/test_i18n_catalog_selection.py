"""Exercise internal regional catalogs without widening the language wire contract."""

from typing import get_args

import pytest

from core.i18n import (
    TRANSLATIONS,
    Language,
    TranslationManager,
    get_available_languages,
    get_locale_info,
    get_supported_languages,
    load_translations,
    normalize_lang,
    t,
    translate,
    validate_translation_key,
)
from core.locales import it

# Expected complete messages are independent of catalog lookup and interpolation.
RISK_COUNT = {
    "en": "Risk factors: 123",
    "en-US": "Risk factors: 123",
    "en-GB": "Risk factors: 123",
    "ar-SA": "عدد عوامل الخطر: 123",
    "el": "Παράγοντες κινδύνου: 123",
    "it": "Fattori di rischio: 123",
    "ca": "Factors de risc: 123",
    "zh-Hant": "風險因子：123 項",
    "nl-NL": "Aantal risicofactoren: 123",
    "pl": "Liczba czynników ryzyka: 123",
    "pt-BR": "Fatores de risco: 123",
    "pt-PT": "Fatores de risco: 123",
    "ru": "Факторы риска: 123",
    "es": "Factores de riesgo: 123",
}


@pytest.mark.parametrize(
    ("tag", "expected", "sample"),
    [
        ("en", "en", "Normal weight"),
        (" EN_us ", "en-US", "Normal weight"),
        ("en_GB", "en-GB", "Normal weight"),
        ("ar-AE", "ar-SA", "وزن طبيعي"),
        ("ar", "ar-SA", "وزن طبيعي"),
        ("el_GR", "el", "Φυσιολογικό βάρος"),
        ("it-IT", "it", "Normopeso"),
        ("ca-ES", "ca", "Pes normal"),
        ("zh-Hant-TW", "zh-Hant", "體重正常"),
        ("ZH_hant_hk", "zh-Hant", "體重正常"),
        ("zh-Hant-MO", "zh-Hant", "體重正常"),
        ("nl", "nl-NL", "Normaal gewicht"),
        ("nl-NL", "nl-NL", "Normaal gewicht"),
        ("pl-PL", "pl", "Prawidłowa masa ciała"),
        ("pt_BR", "pt-BR", "Peso normal"),
        ("pt-PT", "pt-PT", "Peso normal"),
        ("ru-RU", "ru", "Норма"),
        ("es-ES", "es", "Peso normal"),
    ],
)
def test_regional_catalog_selection(tag: str, expected: str, sample: str) -> None:
    manager = TranslationManager()
    assert get_locale_info(tag) == {"code": expected, "name": expected}
    assert manager.get(tag, "bmi_normal") == sample
    assert manager.load(tag) == load_translations(expected)
    assert manager.get(tag, "bmi_pro_risk_factors", count=123) == RISK_COUNT[expected]


def test_variants_and_defensive_copies() -> None:
    manager = TranslationManager()
    assert manager.get("pt-BR", "form_hip") == "Quadril (cm)"
    assert manager.get("pt-PT", "form_hip") == "Anca (cm)"
    assert "visualisation" in manager.get("en-GB", "bmi_visualization_success")
    assert "visualization" in manager.get("en-US", "bmi_visualization_success")
    for lang in ("en", "en-GB", "ru", "es", "it"):
        manager.load(lang).clear()
        load_translations(lang).clear()
        assert manager.get(lang, "bmi_normal")
    with pytest.raises(KeyError, match="missing.key"):
        manager.get("it", "missing.key")
    with pytest.raises(KeyError, match="threshold"):
        manager.get("pt-PT", "risk_high_whr", wrong_field=1)


@pytest.mark.parametrize("tag", ["", "  ", "pt", "pt-AO", "zh", "zh-Hans", "ca-XX", "it-IT-x"])
def test_unrecognized_catalog_is_strict_but_preference_helpers_default(tag: str) -> None:
    manager = TranslationManager()
    assert manager.load(tag) == {}
    with pytest.raises(KeyError, match="Unsupported language"):
        manager.get(tag, "bmi_normal")
    assert get_locale_info(tag)["code"] == "en"
    assert load_translations(tag) == TRANSLATIONS["en"]


def test_catalog_selection_preserves_existing_wire_behavior() -> None:
    assert set(get_args(Language)) == set(TRANSLATIONS) == {"en", "ru", "es"}
    assert get_available_languages() == get_supported_languages() == list(TRANSLATIONS)
    for tag in (None, "es-CL", "ru-UA", "es_MX", "español"):
        wire = normalize_lang(tag)
        assert get_locale_info(tag)["code"] == wire
        assert load_translations(tag) == TRANSLATIONS[wire]
    for tag in ("pt-BR", "it", "en-GB", "ar-AE", "ca-ES"):
        assert normalize_lang(tag) == "en"
    assert t("en", "bmi_normal") == translate("en", "bmi_normal") == "Normal weight"
    assert t("ru", "bmi_pro_risk_factors", count=3) == "Факторы риска: 3"


def test_missing_regional_key_never_falls_back_to_english(monkeypatch: pytest.MonkeyPatch) -> None:
    key = "bmi_normal"
    assert validate_translation_key(key)
    monkeypatch.delitem(it.MESSAGES, key)
    assert not validate_translation_key(key)
    assert key not in load_translations("it-IT")
    with pytest.raises(KeyError, match=key):
        TranslationManager().get("it", key)
    assert t("en", key) == "Normal weight"
