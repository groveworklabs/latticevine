"""The scripted planner: a fixed edit for each step, and repairs for when its
check fails, standing in for a model in demonstrations, CI and fault
injection."""

import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

NICKNAME_EDITS = Path(__file__).parent / "plans" / "nickname-edits.toml"


class EditError(Exception):
    """An edit that does not fit the files it names."""


@dataclass(frozen=True)
class Replacement:
    """Replace `old`, which must occur exactly once in the file at `path`,
    with `new`. An empty `old` creates the file, which must not exist."""

    path: str
    old: str
    new: str


class ScriptedPlanner:
    def __init__(self, edits: dict[str, list[Replacement]]) -> None:
        self.edits = edits

    @classmethod
    def load(cls, path: Path = NICKNAME_EDITS) -> "ScriptedPlanner":
        """Read edits from a TOML file: an array of tables per step."""
        with path.open("rb") as file:
            data = tomllib.load(file)
        return cls(
            {
                step: [Replacement(r["path"], r["old"], r["new"]) for r in replacements]
                for step, replacements in data.items()
            }
        )

    def edit(self, step: str) -> str | None:
        """The name of the step's first edit, if it has one."""
        return step if step in self.edits else None

    def repair(self, step: str, applied: Sequence[str]) -> str | None:
        """The step's next repair not yet applied: its edits named
        `<step>#<n>`, in the order the planner holds them."""
        for name in self.edits:
            if name.startswith(f"{step}#") and name not in applied:
                return name
        return None

    def apply(self, name: str, checkout: Path) -> None:
        """Apply an edit to the checkout: all of it, or, if any part does not
        fit, none of it."""
        contents: dict[Path, str] = {}
        for replacement in self.edits[name]:
            relative = PurePosixPath(replacement.path)
            if relative.is_absolute() or ".." in relative.parts:
                raise EditError(f"{replacement.path} is outside the checkout")
            target = checkout / relative
            if target in contents:
                current: str | None = contents[target]
            elif target.exists():
                current = target.read_bytes().decode("utf-8")
            else:
                current = None
            if not replacement.old:
                if current is not None:
                    raise EditError(f"edit {name}: {replacement.path} already exists")
                contents[target] = replacement.new
            elif current is None or current.count(replacement.old) != 1:
                raise EditError(
                    f"edit {name}: {replacement.path} does not hold the text to "
                    "replace exactly once"
                )
            else:
                contents[target] = current.replace(replacement.old, replacement.new)
        for target, text in contents.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
