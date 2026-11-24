"""The Spanish catalog is complete, compiled and in step with the source."""

import os
import re

from babel.messages.mofile import read_mo
from babel.messages.pofile import read_po

import splent_io.splent_feature_reservations as feature

TRANSLATIONS = os.path.join(os.path.dirname(feature.__file__), "translations")
PO = os.path.join(TRANSLATIONS, "es", "LC_MESSAGES", "messages.po")
MO = os.path.join(TRANSLATIONS, "es", "LC_MESSAGES", "messages.mo")
POT = os.path.join(TRANSLATIONS, "messages.pot")
PLACEHOLDER = re.compile(r"%\(\w+\)[sd]")


def _read(path):
    with open(path, "rb") as f:
        return read_po(f)


def _ids(catalog):
    return {m.id for m in catalog if m.id}


def _forms(value):
    return list(value) if isinstance(value, (tuple, list)) else [value]


def test_every_message_has_its_spanish():
    catalog = _read(PO)
    assert len(_ids(catalog)) > 100
    untranslated = [m.id for m in catalog if m.id and not all(_forms(m.string))]
    fuzzy = [m.id for m in catalog if m.id and m.fuzzy]
    assert untranslated == []
    assert fuzzy == []


def _messages(catalog):
    return {
        (m.context, tuple(_forms(m.id))): tuple(_forms(m.string))
        for m in catalog
        if m.id and not m.fuzzy
    }


def test_the_catalog_is_compiled():
    """The compiled catalog says what the source says. Compared by content,
    not by the files' dates: git keeps no dates, so a fresh checkout may
    write the .mo a moment before the .po."""
    assert os.path.exists(MO)
    with open(MO, "rb") as f:
        compiled = read_mo(f)
    assert _messages(compiled) == _messages(_read(PO))


def test_the_catalog_matches_the_extracted_messages():
    """A message added to the code without re-extracting shows up here."""
    assert _ids(_read(PO)) == _ids(_read(POT))


def test_placeholders_survive_the_translation():
    for m in _read(PO):
        if not m.id:
            continue
        wanted = sorted(set(PLACEHOLDER.findall(" ".join(_forms(m.id)))))
        for form in _forms(m.string):
            assert sorted(set(PLACEHOLDER.findall(form))) == wanted, m.id
