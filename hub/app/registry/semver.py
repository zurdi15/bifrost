"""Tag comparison with the tag's *shape* preserved: a `v` prefix, a fixed
number of numeric components and a suffix family (`-ls250`, `-alpine`) are
all part of what a tag means, so a candidate must share them. `5.2.0` never
proposes `v5.3.0`, `5.3.0-rc1` or `5.3`."""

import re
from dataclasses import dataclass

TAG = re.compile(r"^(v?)(\d+(?:\.\d+)*)(?:[-_]([0-9A-Za-z][0-9A-Za-z.\-_]*))?$")
LEADING_ALPHA = re.compile(r"^[A-Za-z]*")

CLASSES = ("major", "minor", "patch")


@dataclass(frozen=True, slots=True)
class TagShape:
    prefix_v: bool
    parts: tuple[int, ...]
    suffix: str | None

    @property
    def family(self) -> tuple[bool, int, str | None]:
        """What two comparable tags must share."""
        suffix_family = None
        if self.suffix is not None:
            suffix_family = LEADING_ALPHA.match(self.suffix).group(0).lower()  # type: ignore[union-attr]
        return (self.prefix_v, len(self.parts), suffix_family)


def parse_tag(tag: str) -> TagShape | None:
    """`v1.2.3-ls42` → TagShape; None for anything that is not a version."""
    match = TAG.match(tag or "")
    if match is None:
        return None
    prefix, numbers, suffix = match.groups()
    return TagShape(prefix == "v", tuple(int(p) for p in numbers.split(".")), suffix)


def classify(current: TagShape, candidate: TagShape) -> str | None:
    """major / minor / patch when `candidate` is a newer version of the same
    family; None otherwise. The first differing component decides the class."""
    if candidate.family != current.family or candidate.parts <= current.parts:
        return None
    for index, (a, b) in enumerate(zip(current.parts, candidate.parts, strict=True)):
        if a != b:
            return CLASSES[min(index, 2)]
    return None


def candidates(current_tag: str, tags: list[str], ignore_re: str | None = None) -> dict:
    """{patch, minor, major}: the newest tag of each class above `current_tag`,
    None where nothing qualifies. Tags matching `ignore_re` never count."""
    out: dict[str, str | None] = {"patch": None, "minor": None, "major": None}
    current = parse_tag(current_tag)
    if current is None:
        return out
    ignore = re.compile(ignore_re) if ignore_re else None
    best: dict[str, TagShape] = {}
    for tag in tags:
        if ignore is not None and ignore.search(tag):
            continue
        shape = parse_tag(tag)
        if shape is None:
            continue
        kind = classify(current, shape)
        if kind is None:
            continue
        if kind not in best or shape.parts > best[kind].parts:
            best[kind] = shape
            out[kind] = tag
    return out


# Tracks in ascending scope: a track allows its class and every smaller one.
TRACK_ALLOWS = {
    "pinned": (),
    "patch": ("patch",),
    "minor": ("minor", "patch"),
    "major": ("major", "minor", "patch"),
    "digest": (),
}


def best_allowed(candidates_by_class: dict, track: str) -> tuple[str | None, str | None]:
    """(tag, class) of the widest candidate the track allows."""
    for kind in TRACK_ALLOWS.get(track, ()):
        tag = candidates_by_class.get(kind)
        if tag:
            return tag, kind
    return None, None
