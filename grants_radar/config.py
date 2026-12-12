"""Default configuration and source definitions.

The example files at the repository root (config.example.json and
sources.example.json) mirror these dictionaries; a test keeps them in sync.
Nothing here encodes a real person or organisation: every rule lives in the
profile and can be replaced.
"""
from __future__ import annotations

import copy

from .util import load_json

DATA_NOTICE = (
    "Public data reuse: grant calls come from Spain's National Grants Database (BDNS), "
    "published by the Ministry of Finance (IGAE) through the public InfoSubvenciones portal, "
    "and from official gazettes such as the BOE. Reuse is allowed under each source's terms: "
    "cite the source, do not alter the meaning of the data and do not imply endorsement. "
    "Always check the official call before applying."
)

DEFAULT_CONFIG = {
    "_notice": "Generic example profile. Replace every value with your own criteria.",
    "profile": {
        "name": "Example SME profile",
        "regions": ["National", "RegionA"],
        "beneficiary_types": ["SME", "Self-employed"],
        "include_keywords": {
            "digitalization": 3,
            "energy efficiency": 2,
            "innovation": 2,
            "training": 1,
        },
        "exclude_keywords": ["fisheries", "large enterprises only"],
        "min_budget": 0,
    },
    "weights": {"eligibility": 0.4, "interest": 0.3, "urgency": 0.2, "effort": 0.1},
    "interest_saturation": 5,
    "urgency": {
        "unknown_deadline": 30,
        "bands": [[5, 100], [14, 75], [45, 50]],
        "default": 25,
    },
    "effort": {
        "default": 50,
        "keywords": {"consortium": 85, "co-financing": 70, "simplified": 20, "voucher": 20},
    },
    "thresholds": {
        "pursue": 70,
        "watch": 40,
        "deadline_warning_days": 14,
        "deadline_critical_days": 5,
        "stale_review_days": 60,
    },
}

DEFAULT_SOURCES = {
    "_notice": DATA_NOTICE,
    "bdns": {
        "enabled": True,
        "base_url": "https://www.infosubvenciones.es/bdnstrans/api",
        "page_size": 50,
        "max_pages": 10,
        "lookback_days": 30,
        "fetch_details": True,
        "segments": [
            {"id": "central-government", "params": {"tipoAdministracion": "C"}},
            {
                "id": "keyword-digitalization",
                "params": {"descripcion": "digitalización", "descripcionTipoBusqueda": 1},
            },
        ],
    },
    "feeds": [
        {
            "id": "boe-grants",
            "enabled": False,
            "url": "https://www.boe.es/rss/canal.php?c=ayudas",
            "region": "National",
            "match_keywords": ["subvenci", "ayuda"],
        }
    ],
}

REQUIRED_CONFIG_KEYS = ("profile", "weights", "urgency", "effort", "thresholds")


class ConfigError(ValueError):
    pass


def default_config() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


def default_sources() -> dict:
    return copy.deepcopy(DEFAULT_SOURCES)


def load_config(path: str) -> dict:
    data = load_json(path)
    if data is None:
        raise ConfigError(f"config file not found: {path} (run 'init' first)")
    missing = [k for k in REQUIRED_CONFIG_KEYS if k not in data]
    if missing:
        raise ConfigError(f"config is missing keys: {', '.join(missing)}")
    weights = data["weights"]
    total = sum(float(weights.get(k, 0)) for k in ("eligibility", "interest", "urgency", "effort"))
    if abs(total - 1.0) > 1e-6:
        raise ConfigError(f"weights must add up to 1.0 (got {total:g})")
    return data


def load_sources(path: str) -> dict:
    data = load_json(path)
    if data is None:
        raise ConfigError(f"sources file not found: {path} (run 'init' first)")
    return data


def scoring_view(config: dict) -> dict:
    """The part of the config that influences scores (used in fingerprints)."""
    keys = ("profile", "weights", "interest_saturation", "urgency", "effort", "thresholds")
    return {k: config.get(k) for k in keys}
