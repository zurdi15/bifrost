"""What is newer than what runs (docs/control-plane.md, F11). The sweep
fills `image_tags`; `latest_for` answers from memory for every card."""

from app.registry import policies, semver, sweep
from app.registry.tags import image_key, split_image


def candidates_for(image_ref: str, target: str, image_digest: str | None = None) -> dict:
    """{patch, minor, major, digest}: the newest tag of each class above the
    running tag (shape preserved), and the registry digest of the running
    tag when it differs from what was pulled."""
    out: dict = {"patch": None, "minor": None, "major": None, "digest": None}
    parsed = split_image(image_ref)
    if parsed is None:
        return out
    tag = parsed[2]
    policy = policies.resolve(target)
    known = sweep.tags_for(image_ref)
    out.update(semver.candidates(tag, list(known), policy["ignore_re"]))
    remote = known.get(tag)
    if remote and image_digest and remote != image_digest:
        out["digest"] = remote
    return out


def latest_for(
    image_ref: str, target: str, image_digest: str | None = None
) -> tuple[str | None, str | None]:
    """(tag, kind) the card shows — the widest candidate the target's policy
    allows; for `digest` (and for tags that are not versions) the same tag
    with kind "digest" when the registry has a newer build."""
    if not image_ref:
        return None, None
    policy = policies.resolve(target)
    track = policy["track"]
    if track == "pinned":
        return None, None
    found = candidates_for(image_ref, target, image_digest)
    parsed = split_image(image_ref)
    versioned = parsed is not None and semver.parse_tag(parsed[2]) is not None
    if track == "digest" or not versioned:
        return (parsed[2], "digest") if parsed and found["digest"] else (None, None)
    return semver.best_allowed(found, track)


def load() -> None:
    policies.load()
    sweep.load()


__all__ = [
    "candidates_for",
    "image_key",
    "latest_for",
    "load",
    "policies",
    "semver",
    "split_image",
    "sweep",
]
