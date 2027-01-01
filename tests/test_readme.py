"""Tests for the README, which exists in English and German."""

from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
import re
from typing import Any, NamedTuple

from homeassistant.core import HomeAssistant
import pytest

from .common import MockConfigEntry
from .fake_portal import FakePortal

ROOT = Path(__file__).parents[1]
FILES = {"en": "README.md", "de": "README.de.md"}
# Complete addresses, because the Marketplace only shows the README.md
REPO_FILES = "https://github.com/MtheK/brunata-fetcher-ha/blob/main/"
IMAGES = "https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/"
GERMAN_IMAGE = ".de.png"

CODE = re.compile(r"^```(\w*)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^(#+) (.+)$", re.MULTILINE)
IMAGE = re.compile(r'(?:!\[[^\]]*\]\(|<img src=")([^)"]+)')
LABEL = re.compile(r"(?<![*\w])\*(?!\*)([^*]+?)\*(?!\*)")
LINK = re.compile(r"(?<!!)\[(?:!\[[^\]]*\]\([^)]*\)|[^\]])*\]\(([^)]+)\)")

# Names in Home Assistant 2026.5 and 2026.12 and in HACS 2.0.5, compared with their
# translation files. The Marketplace and its tab only exist since 2026.11, the source
# for heat since 2027.1 (compared with the beta).
OTHER_LABELS = {
    "en": {
        "Add card",
        "Add from link",
        "Add integration",
        "Apps",
        "Custom repositories",
        "Devices & services",
        "Download diagnostics",
        "Edit dashboard",
        "Heat",
        "Integration",
        "Manual",
        "Marketplace",
        "Reconfigure",
        "Repairs",
        "Settings",
        "Start on boot",
    },
    "de": {
        "Apps",
        "Beim Systemstart starten",
        "Benutzerdefinierte Repositories",
        "Dashboard bearbeiten",
        "Diagnosedaten herunterladen",
        "Einstellungen",
        "Geräte & Dienste",
        "Integration",
        "Integration hinzufügen",
        "Karte hinzufügen",
        "Manuell",
        "Marketplace",
        "Neu konfigurieren",
        "Reparaturen",
        "Wärme",
        "Über Link hinzufügen",
    },
}


class Section(NamedTuple):
    """What has to be the same in all languages."""

    level: int
    links: list[str]
    images: list[str]
    code: list[str]
    columns: list[int]
    items: int


def _anchor(heading: str) -> str:
    """Return the anchor that GitHub creates for a heading."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _anchors(text: str) -> list[str]:
    return [_anchor(title) for _, title in HEADING.findall(CODE.sub("", text))]


def _sections(name: str) -> list[Section]:
    """Return the sections, with the position of the heading for internal links."""
    text = _read(name)
    anchors = _anchors(text)
    parts = re.split(r"^(?=#+ )", CODE.sub(r"<code \1>", text), flags=re.MULTILINE)
    assert not parts[0]
    sections = []
    for part in parts[1:]:
        links = [
            f"section {anchors.index(link[1:])}" if link.startswith("#") else link
            for link in LINK.findall(part)
            if link not in {f"{REPO_FILES}{file}" for file in FILES.values()}
        ]
        sections.append(
            Section(
                level=len(part) - len(part.lstrip("#")),
                # The order in a sentence can differ
                links=sorted(links),
                images=[
                    image.replace(GERMAN_IMAGE, ".png") for image in IMAGE.findall(part)
                ],
                code=re.findall(r"^<code (\w*)>$", part, re.MULTILINE),
                columns=[
                    line.count("|") for line in part.splitlines() if line[:1] == "|"
                ],
                items=len(re.findall(r"^ *(?:-|\d+\.) ", part, re.MULTILINE)),
            )
        )
    return sections


def test_same_structure() -> None:
    """Sections, links, images, tables, lists and examples are in both languages."""
    english, german = (_sections(name) for name in FILES.values())
    titles = HEADING.findall(CODE.sub("", _read(FILES["en"])))
    assert len(english) == len(german) == len(titles)
    for (_, title), expected, section in zip(titles, english, german, strict=True):
        assert section == expected, title


@pytest.mark.parametrize(("language", "name"), FILES.items())
def test_links(language: str, name: str) -> None:
    """Links to sections, files and images of the repository work.

    Each README has the screenshots in its language.
    """
    text = _read(name)
    anchors = _anchors(text)
    assert len(set(anchors)) == len(anchors)
    links = LINK.findall(text)
    assert links
    for link in links:
        if link.startswith("#"):
            assert link[1:] in anchors
        elif link.startswith(REPO_FILES):
            assert (ROOT / link.removeprefix(REPO_FILES)).is_file(), link
        elif "://" not in link:
            assert (ROOT / link).is_file(), link
    images = [image for image in IMAGE.findall(text) if image.startswith(IMAGES)]
    assert {image.removeprefix(IMAGES) for image in images} == {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "docs/images").iterdir()
        if path.name.endswith(GERMAN_IMAGE) == (language == "de")
    }


def _texts(translations: dict[str, Any]) -> Iterator[str]:
    for value in translations.values():
        if isinstance(value, dict):
            yield from _texts(value)
        else:
            yield value


@pytest.mark.parametrize(("language", "name"), FILES.items())
def test_labels(language: str, name: str) -> None:
    """Menus and switches have the same names as in Home Assistant."""
    path = ROOT / f"custom_components/brunata_fetcher/translations/{language}.json"
    own = set(_texts(json.loads(path.read_text(encoding="utf-8"))))
    # The switch for the light mode also explains it.
    own |= {text.split(":")[0] for text in own}
    text = re.sub(r"\s+", " ", CODE.sub("", _read(name)))
    labels = {
        label.strip()
        for quoted in LABEL.findall(text)
        for label in quoted.split("→")
        if label.strip()
    }
    # Part of an entity id
    labels -= {"room", "Raum"}
    assert labels - own - OTHER_LABELS[language] == set()
    assert OTHER_LABELS[language] <= labels


def test_language_switch() -> None:
    """Each README links to the other one right below the title."""
    for language, name in FILES.items():
        labels = [
            f"**{label}**" if key == language else f"[{label}]({REPO_FILES}{file})"
            for (key, file), label in zip(
                FILES.items(), ("English", "Deutsch"), strict=True
            )
        ]
        assert _read(name).splitlines()[2] == " | ".join(labels)


@pytest.mark.parametrize(("language", "name"), FILES.items())
async def test_example_entities(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    language: str,
    name: str,
) -> None:
    """The entities of the examples exist, their ids depend on the language."""
    hass.config.language = language
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    entity_ids = {
        entity_id
        for _, code in CODE.findall(_read(name))
        for entity_id in re.findall(r"\bsensor\.\w+", code)
    }
    assert len(entity_ids) == 3
    for entity_id in entity_ids:
        assert hass.states.get(entity_id), entity_id
