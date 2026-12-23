"""Load device templates from the local library pack."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from profiles.schema import DeviceTemplate, validate_template_dict

LIBRARY_DIR = Path(__file__).resolve().parent
TEMPLATES_PATH = LIBRARY_DIR / "templates.json"
REGIONS_PATH = LIBRARY_DIR / "regions.json"


@lru_cache(maxsize=1)
def load_templates() -> dict[str, DeviceTemplate]:
    raw = json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
    templates: dict[str, DeviceTemplate] = {}
    for item in raw["templates"]:
        template = validate_template_dict(item)
        if template.template_id in templates:
            raise ValueError(f"duplicate template_id {template.template_id}")
        templates[template.template_id] = template
    return templates


@lru_cache(maxsize=1)
def load_regions() -> dict:
    return json.loads(REGIONS_PATH.read_text(encoding="utf-8"))


def get_template(template_id: str) -> DeviceTemplate:
    templates = load_templates()
    if template_id not in templates:
        known = ", ".join(sorted(templates)[:8])
        raise KeyError(f"unknown template_id {template_id!r}. examples: {known}")
    return templates[template_id]


def list_template_ids() -> list[str]:
    return sorted(load_templates())
