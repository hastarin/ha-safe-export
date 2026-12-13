"""Coefficient-parity test: config/conftest vs the Home Assistant integration's copies.

The bundled custom_components/safe_export/model.py must be byte-identical to
src/model.py, and its coefficients.json must carry exactly the test_cfg model values.

The four-zone model coefficients are hand-copied into three places (see CLAUDE.md
"Model coefficients are duplicated in three places"): config/config.yaml (canonical,
gitignored), tests/conftest.py's test_cfg fixture (documented synced copy), and the
integration's coefficients.json (what runs live). Nothing enforces these stay in sync
except convention — this test fails loudly the moment any copy drifts.

Also guards the dataset schema version, hand-copied between src/schema.sql's header
comment and src/__init__.py's __version__ (the latter is stamped into extraction_meta
at runtime — see src/extract.py).
"""

from __future__ import annotations

import json
import re
from dataclasses import fields
from pathlib import Path

import pytest

from src import __version__
from src.config import load_config

BUNDLED_MODEL = Path("custom_components/safe_export/model.py")
CANONICAL_MODEL = Path("src/model.py")
COEFFICIENTS_JSON = Path("custom_components/safe_export/coefficients.json")
REAL_CONFIG = Path("config/config.yaml")
SCHEMA_SQL = Path("src/schema.sql")


def test_bundled_model_is_identical_to_src_model():
    """The integration runs its own copy of src/model.py; it must not drift.

    Home Assistant loads custom_components/safe_export/ on its own, without this
    repo's src/ package on the path, so the model is bundled as a file copy. Fix a
    failure by copying src/model.py over the bundled file, never the reverse.
    """
    assert BUNDLED_MODEL.read_bytes() == CANONICAL_MODEL.read_bytes(), (
        f"{BUNDLED_MODEL} differs from {CANONICAL_MODEL}: run "
        f"`cp {CANONICAL_MODEL} {BUNDLED_MODEL}`"
    )


def test_coefficients_json_matches_test_cfg(test_cfg):
    """The integration's coefficients file carries exactly the ModelConfig fields."""
    model = json.loads(COEFFICIENTS_JSON.read_text(encoding="utf-8"))["model"]
    expected = {f.name: getattr(test_cfg.model, f.name) for f in fields(test_cfg.model)}
    assert set(model) == set(expected), (
        f"{COEFFICIENTS_JSON} keys drifted from ModelConfig: "
        f"missing {sorted(set(expected) - set(model))}, extra {sorted(set(model) - set(expected))}"
    )
    for key, cfg_val in expected.items():
        assert model[key] == cfg_val, (
            f"{key} drifted: {COEFFICIENTS_JSON}={model[key]!r} vs test_cfg={cfg_val!r}"
        )


def test_schema_sql_header_matches_version():
    """schema.sql's leading '-- Schema version: X' comment must match __version__.

    The dataset schema version is stamped from __version__ into extraction_meta
    on every extraction run (see src/extract.py); the schema.sql header comment
    is a third, hand-maintained copy of the same number with nothing else
    enforcing agreement. A drifted header would mislead anyone reading the DDL
    about which schema version it actually defines.
    """
    header = SCHEMA_SQL.read_text(encoding="utf-8").splitlines()[0]
    m = re.match(r"-- Schema version: (\S+)", header)
    assert m, f"Expected '-- Schema version: X' as the first line of {SCHEMA_SQL}, got: {header!r}"
    assert m.group(1) == __version__, (
        f"schema.sql header drifted: {SCHEMA_SQL}={m.group(1)!r} "
        f"vs src/__init__.py __version__={__version__!r}"
    )


def test_test_cfg_matches_real_config(test_cfg):
    if not REAL_CONFIG.exists():
        pytest.skip("config/config.yaml not present (gitignored; local-only)")

    real_cfg = load_config(REAL_CONFIG)

    for f in fields(test_cfg.model):
        fixture_val = getattr(test_cfg.model, f.name)
        real_val = getattr(real_cfg.model, f.name)
        assert fixture_val == real_val, (
            f"{f.name} drifted: tests/conftest.py test_cfg={fixture_val!r} "
            f"vs config/config.yaml={real_val!r}"
        )
