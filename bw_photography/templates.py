"""Plain-text email templates. First line is 'Subject: ...', then a blank line, then the body.
Placeholders use $name or ${name}."""
from __future__ import annotations

from pathlib import Path
from string import Template


def render(templates_dir: Path, name: str, variables: dict[str, str]) -> tuple[str, str]:
    path = templates_dir / f"{name}.txt"
    if not path.exists():
        raise FileNotFoundError(f"No template named '{name}' in {templates_dir}")
    text = Template(path.read_text()).safe_substitute(variables)
    first, _, body = text.partition("\n")
    if not first.lower().startswith("subject:"):
        raise ValueError(f"Template {path} must start with 'Subject: ...'")
    return first.split(":", 1)[1].strip(), body.lstrip("\n")


def available(templates_dir: Path) -> list[str]:
    return sorted(p.stem for p in templates_dir.glob("*.txt"))
