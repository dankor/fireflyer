"""`column_map.safe_load`: libyaml when there, else PyYAML's own safe loader —
the same documents either way, and no Python object tags."""

from datetime import date, datetime, timezone

import pytest
import yaml

from fireflyer import column_map
from fireflyer.column_map import safe_load


_METADATA = """name: café
updated_at: 2026-12-31T12:00:00Z
columns:
  code: {formula: code, name: Код, description: 'Keep 007 as text'}
  value: {formula: 'to_number(value)', service: false}
permissions:
  reader: [{column: code, op: in, values: ['007', null]}]
versions:
  - major: 1
    minor: 0
    mapping: |
      columns:
        code: code
        value: to_number(value)
anchors:
  base: &base {flag: true, zero: 0, day: 2026-12-31}
  alias: *base
  merged: {<<: *base, zero: 2}
"""


@pytest.mark.parametrize("python_fallback", [False, True])
def test_metadata_types_aliases_and_mapping_text_match_safe_loader(python_fallback, monkeypatch):
    if python_fallback:
        monkeypatch.setattr(column_map, "_LOADER", yaml.SafeLoader)
    actual = safe_load(_METADATA)
    assert actual == yaml.load(_METADATA, Loader=yaml.SafeLoader)
    assert actual["updated_at"] == datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
    assert actual["anchors"]["base"]["day"] == date(2026, 12, 31)
    assert actual["anchors"]["base"] is actual["anchors"]["alias"]
    assert actual["versions"][0]["mapping"].endswith("value: to_number(value)\n")


@pytest.mark.parametrize("text", [
    "!!python/object/apply:builtins.sum [[1, 2]]",
    "!!python/name:builtins.sum ''",
    "!unknown value",
    "columns: [unterminated",
])
@pytest.mark.parametrize("python_fallback", [False, True])
def test_unsafe_tags_and_invalid_yaml_are_rejected(text, python_fallback, monkeypatch):
    if python_fallback:
        monkeypatch.setattr(column_map, "_LOADER", yaml.SafeLoader)
    with pytest.raises(yaml.YAMLError):
        safe_load(text)


def test_the_fast_loader_is_used_when_pyyaml_has_it():
    assert column_map._LOADER is getattr(yaml, "CSafeLoader", yaml.SafeLoader)
