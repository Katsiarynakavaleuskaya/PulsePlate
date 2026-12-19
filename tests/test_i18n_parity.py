"""
Tests for i18n Parity Across Languages

This test ensures that all translation keys are present in all languages
and that the i18n system works consistently across RU/EN/ES.
"""

import re
from string import Formatter
from typing import get_args

from core.i18n import (
    TRANSLATIONS,
    Language,
    TranslationManager,
    _CATALOGS,
    t,
    validate_translation_key,
)

# Independent acceptance list. The short alias "en" must not become a 14th catalog.
CATALOG_CODES = frozenset("en-US en-GB ar-SA el it ca zh-Hant nl-NL pl pt-BR pt-PT ru es".split())


def _fields(text: str) -> list[tuple[str, str | None, str | None]]:
    return sorted(
        (name, spec, conversion)
        for _, name, spec, conversion in Formatter().parse(text)
        if name is not None
    )


def _numbers(key: str, text: str) -> list[str]:
    # The steps message expresses thousands either with a scale word or digits.
    if key == "activity_lose_tip":
        text = re.sub(r"(?<=\d)\.000\b", "000", text)
        if re.search(r"10\s*(?:k\b|mil\b|тыс\.|tys\.|آلاف|千)", text):
            text = re.sub(r"\b(6|10)(?!\d)", r"\g<1>000", text)
    return [part.replace(",", ".") for part in re.findall(r"\d+(?:[.,]\d+)?", text)]


def test_display_catalogs_preserve_keys_formatting_and_numbers() -> None:
    assert set(_CATALOGS) == CATALOG_CODES
    assert set(TRANSLATIONS) == set(get_args(Language)) == {"en", "ru", "es"}
    reference = TRANSLATIONS["en"]
    assert len(reference) == 104
    manager = TranslationManager()
    for code in CATALOG_CODES:
        messages = manager.load(code)
        assert messages.keys() == reference.keys(), code
        for key, original in reference.items():
            text = messages[key]
            assert text.strip(), (code, key)
            assert _fields(text) == _fields(original), (code, key)
            assert _numbers(key, text) == _numbers(key, original), (code, key)
        assert "hip_cm" in messages["bmi_pro_whr_missing_hip"]
        assert messages["bodyfat_units_percent"] == "%"
        assert "%" in messages["form_bodyfat"]
        assert "PRO" in messages["soft_paywall.cta"]
        assert any(unit in messages["form_weight"] for unit in ("kg", "кг", "كجم"))
        for key in ("form_height", "form_waist", "form_hip"):
            assert any(unit in messages[key] for unit in ("cm", "см", "سم")), (code, key)
        for key in ("action_lose_tip", "action_gain_tip"):
            assert any(unit in messages[key] for unit in ("kcal", "ккал", "كيلو كالوري"))
        if code == "ar-SA":
            assert "أو تجاوزته" in messages["risk_high_whr"]
            for key in ("risk_high_bmi", "risk_high_central_fat", "risk_moderate_central_fat"):
                assert "أو أكثر" in messages[key]
        else:
            for key in (
                "risk_high_whr",
                "risk_high_bmi",
                "risk_high_central_fat",
                "risk_moderate_central_fat",
            ):
                assert "≥" in messages[key], (code, key)


class TestI18nParity:
    """Test i18n parity across all supported languages."""

    def test_all_languages_have_same_keys(self) -> None:
        """Test that all languages have the same translation keys."""
        languages = list(TRANSLATIONS.keys())
        assert set(languages) == {"ru", "en", "es"}

        # Get the set of keys for each language
        key_sets = [set(TRANSLATIONS[lang].keys()) for lang in languages]

        # Check that all key sets are identical
        for i in range(1, len(key_sets)):
            assert (
                key_sets[0] == key_sets[i]
            ), f"Keys differ between {languages[0]} and {languages[i]}"

    def test_translation_function_works_for_all_languages(self):
        """Test that the translation function works for all languages."""
        # Test a few key translations
        test_keys = ["bmi_underweight", "form_weight", "risk_high_health"]

        for key in test_keys:
            # Test that each language has the key
            assert t("ru", key) is not None
            assert t("en", key) is not None
            assert t("es", key) is not None

    def test_validate_translation_key_function(self):
        """Test that validate_translation_key works correctly."""
        # Test with a valid key
        assert validate_translation_key("bmi_underweight")

        # Test with an invalid key
        assert not validate_translation_key("non_existent_key")

    def test_all_keys_present_in_all_languages(self):
        """Test that every key in one language is present in all others."""
        # Get all keys from the first language (Russian)
        ru_keys = set(TRANSLATIONS["ru"].keys())
        en_keys = set(TRANSLATIONS["en"].keys())
        es_keys = set(TRANSLATIONS["es"].keys())

        # Check that all keys are present in all languages
        missing_in_en = ru_keys - en_keys
        missing_in_es = ru_keys - es_keys

        assert len(missing_in_en) == 0, f"Keys missing in English: {missing_in_en}"
        assert len(missing_in_es) == 0, f"Keys missing in Spanish: {missing_in_es}"

        # Also check the reverse - no extra keys in other languages
        extra_in_en = en_keys - ru_keys
        extra_in_es = es_keys - ru_keys

        assert len(extra_in_en) == 0, f"Extra keys in English: {extra_in_en}"
        assert len(extra_in_es) == 0, f"Extra keys in Spanish: {extra_in_es}"
