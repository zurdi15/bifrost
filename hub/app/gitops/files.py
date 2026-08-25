"""Textual edits of GitOps files. No YAML round-trip — a re-serialized
manifest would reformat the whole file and bury the one-line change in a
noisy diff. Everything here works on lines and raises ValueError when a
document or key cannot be found unambiguously."""

import re
from dataclasses import dataclass, field

IMAGE_LINE = re.compile(r"^(\s*(?:-\s+)?image:\s*)([\"']?)([^\"'\s#]+)([\"']?)(.*)$")
KEY_LINE = re.compile(r"^(\s*)(-\s+)?([A-Za-z0-9_.\-/]+):\s*(.*?)\s*$")
DOC_SEPARATOR = re.compile(r"^---\s*(#.*)?$")
LIST_ITEM = re.compile(r"^\s*-\s+(.*?)\s*$")

# Manifest kinds whose pod template carries images.
WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "CronJob", "Job"}


@dataclass
class Doc:
    index: int
    start: int  # 1-based first line
    end: int  # 1-based last line (inclusive)
    kind: str | None = None
    name: str | None = None
    namespace: str | None = None
    images: list[dict] = field(default_factory=list)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value.split(" #", 1)[0].strip()


def split_docs(text: str) -> list[tuple[int, int]]:
    """(start, end) 1-based line ranges of the YAML documents in `text`."""
    lines = text.splitlines()
    ranges: list[tuple[int, int]] = []
    start = 1
    for number, line in enumerate(lines, start=1):
        if DOC_SEPARATOR.match(line):
            if number > start:
                ranges.append((start, number - 1))
            start = number + 1
    if len(lines) >= start:
        ranges.append((start, len(lines)))
    return ranges


def parse_manifests(text: str) -> list[Doc]:
    """Kubernetes documents with kind, metadata name/namespace and the images
    of their pod template containers (`containers:` / `initContainers:`)."""
    lines = text.splitlines()
    docs: list[Doc] = []
    for index, (start, end) in enumerate(split_docs(text)):
        doc = Doc(index=index, start=start, end=end)
        in_metadata = False
        # Container list tracking: indent of the `containers:` key, indent of
        # the `- ` entries and the entry being read.
        block_indent: int | None = None
        entry_indent: int | None = None
        entry: dict | None = None
        for number in range(start, end + 1):
            line = lines[number - 1]
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = _indent(line)
            match = KEY_LINE.match(line)
            if indent == 0:
                in_metadata = False
                if match and not match.group(2):
                    key, value = match.group(3), match.group(4)
                    if key == "kind":
                        doc.kind = _unquote(value)
                    elif key == "metadata":
                        in_metadata = True
            elif in_metadata and indent == 2 and match and not match.group(2):
                key, value = match.group(3), match.group(4)
                if key == "name":
                    doc.name = _unquote(value)
                elif key == "namespace":
                    doc.namespace = _unquote(value)
            if block_indent is not None:
                is_entry = bool(match and match.group(2))
                # A "- " item at (or below) the block starts a new container;
                # the list style may indent entries deeper than the key or not
                # at all (kustomize), so accept indent >= block_indent.
                if (
                    is_entry
                    and indent >= block_indent
                    and (entry_indent is None or indent == entry_indent)
                ):
                    entry_indent = indent
                    entry = {"container": None, "line": None, "image": None, "doc": index}
                    doc.images.append(entry)
                    key, value = match.group(3), match.group(4)
                    if key == "name":
                        entry["container"] = _unquote(value)
                    elif key == "image":
                        entry["line"] = number
                        entry["image"] = _unquote(value)
                    continue
                if (
                    entry is not None
                    and entry_indent is not None
                    and indent > entry_indent
                    and match
                    and not is_entry
                ):
                    key, value = match.group(3), match.group(4)
                    if key == "name" and entry["container"] is None:
                        entry["container"] = _unquote(value)
                    elif key == "image" and entry["line"] is None:
                        entry["line"] = number
                        entry["image"] = _unquote(value)
                    continue
                if indent <= block_indent:
                    block_indent = entry_indent = None
                    entry = None
            if match and not match.group(2) and match.group(3) in ("containers", "initContainers"):
                block_indent = indent
                entry_indent = None
                entry = None
        doc.images = [e for e in doc.images if e["line"] is not None]
        docs.append(doc)
    return docs


def parse_compose(text: str) -> list[dict]:
    """`services.<name>.image` lines of a compose file."""
    lines = text.splitlines()
    out: list[dict] = []
    in_services = False
    service_indent: int | None = None
    service: str | None = None
    for number, line in enumerate(lines, start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = _indent(line)
        match = KEY_LINE.match(line)
        if indent == 0:
            in_services = bool(match) and match.group(3) == "services" and not match.group(2)
            service_indent = None
            service = None
            continue
        if not in_services or not match or match.group(2):
            continue
        if service_indent is None or indent == service_indent:
            service_indent = indent
            service = match.group(3)
        elif indent > service_indent and match.group(3) == "image" and service:
            out.append(
                {"container": service, "line": number, "image": _unquote(match.group(4)), "doc": 0}
            )
    return out


def find_images(text: str, fmt: str) -> list[dict]:
    """[{line, image, container, doc}] — every image reference an edit could
    target. fmt is "k8s" (manifests) or "compose"."""
    if fmt == "compose":
        return parse_compose(text)
    return [
        image
        for doc in parse_manifests(text)
        if doc.kind in WORKLOAD_KINDS or doc.kind is None
        for image in doc.images
    ]


def replace_image(text: str, line: int, new_ref: str) -> str:
    """The same text with only `line` (1-based) pointing at `new_ref`; quotes
    and indentation survive."""
    lines = text.splitlines(keepends=True)
    if line < 1 or line > len(lines):
        raise ValueError(f"line {line} is outside the file")
    match = IMAGE_LINE.match(lines[line - 1].rstrip("\r\n"))
    if match is None:
        raise ValueError(f"line {line} is not an image line")
    ending = lines[line - 1][len(lines[line - 1].rstrip("\r\n")) :]
    lines[line - 1] = (
        f"{match.group(1)}{match.group(2)}{new_ref}{match.group(4)}{match.group(5)}{ending}"
    )
    return "".join(lines)


def find_doc(text: str, kinds: set[str], name: str) -> Doc:
    """The one document of any of `kinds` named `name`."""
    matches = [d for d in parse_manifests(text) if d.kind in kinds and d.name == name]
    if not matches:
        raise ValueError(f"no {'/'.join(sorted(kinds))} named {name!r} in the file")
    if len(matches) > 1:
        raise ValueError(f"{len(matches)} documents named {name!r} — ambiguous")
    return matches[0]


def _set_spec_key(text: str, doc: Doc, key: str, value: str) -> str:
    """Set a top-level `spec.<key>` scalar of `doc`, inserting it right after
    `spec:` when absent."""
    lines = text.splitlines(keepends=True)
    spec_line: int | None = None
    for number in range(doc.start, doc.end + 1):
        line = lines[number - 1]
        match = KEY_LINE.match(line.rstrip("\r\n"))
        if match is None or match.group(2):
            continue
        indent = _indent(line)
        if indent == 0:
            if spec_line is not None and match.group(3) != "spec":
                break  # left the spec block without finding the key
            if match.group(3) == "spec":
                spec_line = number
            continue
        if spec_line is not None and indent == 2 and match.group(3) == key:
            ending = line[len(line.rstrip("\r\n")) :]
            lines[number - 1] = f"  {key}: {value}{ending}"
            return "".join(lines)
    if spec_line is None:
        raise ValueError(f"{doc.kind}/{doc.name} has no spec")
    ending = lines[spec_line - 1][len(lines[spec_line - 1].rstrip("\r\n")) :] or "\n"
    lines.insert(spec_line, f"  {key}: {value}{ending}")
    return "".join(lines)


def set_replicas(text: str, workload_name: str, replicas: int) -> str:
    if replicas < 0:
        raise ValueError("replicas must be >= 0")
    doc = find_doc(text, {"Deployment", "StatefulSet"}, workload_name)
    return _set_spec_key(text, doc, "replicas", str(replicas))


def set_suspend(text: str, cronjob_name: str, suspended: bool) -> str:
    doc = find_doc(text, {"CronJob"}, cronjob_name)
    return _set_spec_key(text, doc, "suspend", "true" if suspended else "false")


def parse_ref(ref: str) -> tuple[str, str | None, str | None]:
    """ "ghcr.io/x/y:1.2@sha256:…" → (name, tag, digest)."""
    name, _, digest = ref.partition("@")
    tag: str | None = None
    head, sep, tail = name.rpartition(":")
    if sep and "/" not in tail:
        name, tag = head, tail
    return name, tag, digest or None


def image_drift(git_image: str | None, running: str) -> dict | None:
    """What the repo says vs what runs. None when they agree, when the
    running image is digest-pinned (nothing to compare), or when the repo
    line is templated (`${TAG}`) and cannot be resolved here."""
    if not git_image or not running or "$" in git_image:
        return None
    if parse_ref(running)[2]:
        return None
    if git_image == running:
        return None
    git_name, git_tag, _ = parse_ref(git_image)
    run_name, run_tag, _ = parse_ref(running)
    if git_name == run_name and (git_tag or "latest") == (run_tag or "latest"):
        return None
    return {"kind": "image", "git": git_image, "running": running}


# ── mapping entries (ConfigMap data) ──────────────────────────────────────────


def quote(value: str) -> str:
    """A double-quoted YAML scalar; values are always quoted so `"1"`, `"true"`
    and `"08"` stay strings."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def set_mapping_entries(text: str, doc: Doc, key: str, data: dict[str, str | None]) -> str:
    """Add, replace or remove (None) entries of the top-level `<key>:` mapping
    of `doc` (a ConfigMap's `data:`). Values are written double-quoted; other
    lines are untouched. A missing or empty (`{}`) mapping is created."""
    lines = text.splitlines(keepends=True)
    start = doc.start - 1
    end = doc.end
    key_line: int | None = None
    entries: dict[str, int] = {}
    last_entry: int | None = None
    index = start
    while index < end:
        raw = lines[index].rstrip("\r\n")
        match = KEY_LINE.match(raw)
        if raw.strip() and not raw.lstrip().startswith("#"):
            indent = _indent(raw)
            if indent == 0 and match and not match.group(2):
                if key_line is not None:
                    break
                if match.group(3) == key:
                    key_line = index
            elif key_line is not None and indent == 2 and match and not match.group(2):
                entries[match.group(3)] = index
                last_entry = index
        index += 1
    ending = "\n"
    if lines:
        sample = lines[min(start, len(lines) - 1)]
        ending = sample[len(sample.rstrip("\r\n")) :] or "\n"
    if key_line is None:
        insert_at = end
        # Keep the document's trailing blank lines after the new mapping.
        while insert_at > start and not lines[insert_at - 1].strip():
            insert_at -= 1
        lines.insert(insert_at, f"{key}:{ending}")
        key_line = insert_at
        last_entry = None
    else:
        raw = lines[key_line].rstrip("\r\n")
        lines[key_line] = f"{key}:{ending}"  # drops an inline `{}`
        if raw.split(":", 1)[1].strip() not in ("", "{}"):
            raise ValueError(f"{key}: is not a block mapping")
    removed: list[int] = []
    for name, value in data.items():
        if name in entries:
            if value is None:
                removed.append(entries[name])
            else:
                lines[entries[name]] = f"  {name}: {quote(value)}{ending}"
        elif value is not None:
            position = (last_entry if last_entry is not None else key_line) + 1
            lines.insert(position, f"  {name}: {quote(value)}{ending}")
            entries = {k: (v + 1 if v >= position else v) for k, v in entries.items()}
            removed = [r + 1 if r >= position else r for r in removed]
            last_entry = position
    for position in sorted(removed, reverse=True):
        del lines[position]
    return "".join(lines)


def mapping_entries(text: str, doc: Doc, key: str) -> dict[str, str]:
    """The scalar entries of `doc`'s top-level `<key>:` mapping."""
    out: dict[str, str] = {}
    lines = text.splitlines()
    inside = False
    for number in range(doc.start, doc.end + 1):
        raw = lines[number - 1]
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        match = KEY_LINE.match(raw)
        indent = _indent(raw)
        if indent == 0:
            inside = bool(match) and match.group(3) == key and not match.group(2)
        elif inside and indent == 2 and match and not match.group(2):
            out[match.group(3)] = _unquote(match.group(4))
    return out


# ── compose services ──────────────────────────────────────────────────────────


def compose_services(text: str) -> dict[str, tuple[int, int]]:
    """service name → (first line, last line) 1-based of its block under
    `services:`. The block ends before the next sibling or top-level key;
    trailing blank lines belong to it."""
    lines = text.splitlines()
    out: dict[str, tuple[int, int]] = {}
    in_services = False
    service_indent: int | None = None
    current: str | None = None
    current_start = 0
    last_content = 0

    def close(upto: int) -> None:
        if current is not None:
            out[current] = (current_start, upto)

    for number, line in enumerate(lines, start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = _indent(line)
        match = KEY_LINE.match(line)
        if indent == 0:
            close(last_content)
            current = None
            in_services = bool(match) and match.group(3) == "services" and not match.group(2)
            service_indent = None
            last_content = number
            continue
        if not in_services or not match or match.group(2):
            last_content = number
            continue
        if service_indent is None or indent == service_indent:
            close(last_content)
            service_indent = indent
            current = match.group(3)
            current_start = number
        last_content = number
    close(last_content)
    return out


def insert_compose_service(text: str, block: str) -> str:
    """`text` with `block` (a rendered `  name:` service) appended to its
    `services:` mapping; a file without one gets it created."""
    lines = text.splitlines(keepends=True)
    services = compose_services(text)
    block = block.rstrip("\n") + "\n"
    if not lines or not any(
        KEY_LINE.match(line.rstrip("\r\n")) and line.startswith("services:") for line in lines
    ):
        prefix = "".join(lines)
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        return prefix + "services:\n" + block
    if services:
        insert_at = max(end for _, end in services.values())
    else:
        insert_at = next(i for i, line in enumerate(lines, start=1) if line.startswith("services:"))
        # `services: {}` → open the mapping.
        lines[insert_at - 1] = "services:\n"
    lines.insert(insert_at, block)
    return "".join(lines)


def remove_compose_service(text: str, name: str) -> str:
    """`text` without the named service block; an emptied `services:` is
    left as `services: {}` so the file stays valid."""
    services = compose_services(text)
    if name not in services:
        raise ValueError(f"no service {name!r} in the compose file")
    start, end = services[name]
    lines = text.splitlines(keepends=True)
    del lines[start - 1 : end]
    if len(services) == 1:
        for index, line in enumerate(lines):
            if line.startswith("services:"):
                lines[index] = "services: {}\n"
    return "".join(lines)


def kustomization_add(text: str, key: str, entry: str) -> str:
    """Ensure `- entry` under the top-level `<key>:` list of a kustomization
    (`resources:` or `generators:`), creating the list when absent."""
    lines = text.splitlines(keepends=True)
    key_line: int | None = None
    last_item: int | None = None
    for index, raw in enumerate(lines):
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = KEY_LINE.match(line)
        item = LIST_ITEM.match(line)
        if _indent(line) == 0 and match and not match.group(2):
            if key_line is not None:
                break
            if match.group(3) == key:
                key_line = index
        elif key_line is not None and item:
            if _unquote(item.group(1)) == entry:
                return text
            last_item = index
    if key_line is None:
        text = text.rstrip("\n") + f"\n\n{key}:\n  - {entry}\n"
        return text
    position = (last_item if last_item is not None else key_line) + 1
    if lines[key_line].rstrip("\r\n").split(":", 1)[1].strip() == "[]":
        lines[key_line] = f"{key}:\n"
    lines.insert(position, f"  - {entry}\n")
    return "".join(lines)


# ── envFrom on a workload container ──────────────────────────────────────────


def add_env_from(text: str, doc: Doc, ref_kind: str, ref_name: str) -> str:
    """Ensure the first container of `doc`'s pod template has
    `envFrom: - <ref_kind>: {name: <ref_name>}` (ref_kind is configMapRef or
    secretRef). Inserted after the container's `image:` line, or appended to
    an existing `envFrom:` list; unchanged when already present."""
    lines = text.splitlines(keepends=True)
    containers_indent: int | None = None
    entry_indent: int | None = None
    key_indent: int | None = None
    entry_end: int | None = None  # index after the container's last line
    image_line: int | None = None
    env_from_line: int | None = None
    env_from_items: list[int] = []
    item_indent: int | None = None
    collecting = False  # inside the envFrom list
    index = doc.start - 1
    while index < doc.end:
        raw = lines[index].rstrip("\r\n")
        index += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = _indent(raw)
        match = KEY_LINE.match(raw)
        if containers_indent is None:
            if match and not match.group(2) and match.group(3) == "containers":
                containers_indent = indent
            continue
        if entry_indent is None:
            if match and match.group(2) and indent >= containers_indent:
                entry_indent = indent
                key_indent = indent + len(match.group(2))
                if match.group(3) == "image":
                    image_line = index - 1
                continue
            if indent <= containers_indent:
                break
            continue
        # Inside the first container: stop at its sibling or the parent.
        if indent <= entry_indent and (indent < entry_indent or (match and match.group(2))):
            entry_end = index - 1
            break
        if indent == key_indent and match and not match.group(2):
            collecting = match.group(3) == "envFrom"
            if match.group(3) == "image":
                image_line = index - 1
            elif collecting:
                env_from_line = index - 1
            continue
        if collecting and match and match.group(2) and indent >= key_indent:
            if item_indent is None:
                item_indent = indent
            if indent == item_indent:
                env_from_items.append(index - 1)
                if match.group(3) == ref_kind:
                    # `- configMapRef:` then `name:` on the next lines.
                    for probe in range(index, min(index + 3, doc.end)):
                        probe_match = KEY_LINE.match(lines[probe].rstrip("\r\n"))
                        if probe_match and probe_match.group(3) == "name":
                            if _unquote(probe_match.group(4)) == ref_name:
                                return text
                            break
    if entry_end is None:
        entry_end = doc.end
    if key_indent is None:
        raise ValueError(f"{doc.kind}/{doc.name} has no containers")
    pad = " " * key_indent
    ending = lines[image_line if image_line is not None else entry_end - 1]
    ending = ending[len(ending.rstrip("\r\n")) :] or "\n"
    if env_from_line is not None:
        indent = " " * (item_indent if item_indent is not None else key_indent)
        item = f"{indent}- {ref_kind}:{ending}{indent}    name: {ref_name}{ending}"
        position = (env_from_items[-1] + 1) if env_from_items else env_from_line + 1
        if env_from_items:
            # Skip the last item's own `name:` line.
            while position < entry_end and _indent(lines[position]) > (
                item_indent if item_indent is not None else key_indent
            ):
                position += 1
        lines.insert(position, item)
        return "".join(lines)
    block = f"{pad}envFrom:{ending}{pad}- {ref_kind}:{ending}{pad}    name: {ref_name}{ending}"
    position = image_line + 1 if image_line is not None else entry_end
    lines.insert(position, block)
    return "".join(lines)
