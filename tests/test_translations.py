"""Every language covers the same texts as English."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

import pytest

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components/ecoforest_modbus/translations"
)
# Entity names stay English in every language, so entity ids stay English.
# States are translated.
TRANSLATED_SECTIONS = ("config", "exceptions", "options", "selector")
LANGUAGES = sorted(path.stem for path in TRANSLATIONS.glob("*.json"))


def _load(language: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((TRANSLATIONS / f"{language}.json").read_text())
    return data


def _flatten(node: Any, prefix: str = "") -> dict[str, str]:
    if isinstance(node, str):
        return {prefix: node}
    return {
        key: value
        for name, child in node.items()
        for key, value in _flatten(child, f"{prefix}.{name}").items()
    }


def _texts(language: str) -> dict[str, str]:
    data = _load(language)
    return _flatten({name: data[name] for name in TRANSLATED_SECTIONS})


def _states(language: str) -> dict[str, str]:
    entities = _load(language)["entity"]
    return {key: value for key, value in _flatten(entities).items() if ".state." in key}


def test_the_expected_languages_are_there() -> None:
    assert LANGUAGES == ["de", "en", "es", "fr", "nl"]


@pytest.mark.parametrize("language", [lang for lang in LANGUAGES if lang != "en"])
def test_language_translates_every_state(language: str) -> None:
    assert _states(language).keys() == _states("en").keys()


@pytest.mark.parametrize("language", [lang for lang in LANGUAGES if lang != "en"])
def test_language_has_no_entity_names(language: str) -> None:
    entities = _flatten(_load(language)["entity"])
    assert not [key for key in entities if key.endswith(".name")]


@pytest.mark.parametrize("language", [lang for lang in LANGUAGES if lang != "en"])
def test_language_has_the_same_texts_and_placeholders(language: str) -> None:
    english, other = _texts("en"), _texts(language)

    assert other.keys() == english.keys()
    for key, text in english.items():
        assert re.findall(r"{\w+}", other[key]) == re.findall(r"{\w+}", text), key


@pytest.mark.parametrize("language", LANGUAGES)
def test_texts_hold_no_links(language: str) -> None:
    assert not [text for text in _texts(language).values() if "http" in text]
