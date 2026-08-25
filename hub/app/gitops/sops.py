"""Encrypt-only SOPS (docs/control-plane.md, D5): the hub writes secrets for
new apps with the repo's public age recipient and can never read them back.
`sops` itself is optional — without it, secrets are refused with a warning
and everything else still works."""

import asyncio
import re
import shutil
import tempfile
from pathlib import Path

import yaml

# Injectable for tests; None → look it up on PATH.
binary: str | None = None

ENCRYPTED_REGEX = "^(data|stringData)$"


def available() -> bool:
    return bool(binary or shutil.which("sops"))


def recipient_for(repo_root: Path, rel_path: str) -> str | None:
    """The age recipient `.sops.yaml` assigns to `rel_path`: the first
    creation rule whose path_regex matches (a rule without one matches all).
    None without a config or a matching rule."""
    config = repo_root / ".sops.yaml"
    if not config.is_file():
        return None
    try:
        rules = (yaml.safe_load(config.read_text()) or {}).get("creation_rules") or []
    except yaml.YAMLError:
        return None
    for rule in rules:
        pattern = rule.get("path_regex")
        if pattern and not re.search(pattern, rel_path):
            continue
        recipients = rule.get("age") or ""
        if isinstance(recipients, list):
            recipients = ",".join(recipients)
        first = str(recipients).split(",")[0].strip()
        if first:
            return first
    return None


async def encrypt(plaintext: str, recipient: str) -> str:
    """The sops-encrypted form of a YAML manifest (data/stringData values
    only). The plaintext touches a private temp dir and nothing else — never a
    log, never an error message."""
    executable = binary or shutil.which("sops")
    if not executable:
        raise RuntimeError("sops is not installed on the hub")
    with tempfile.TemporaryDirectory(prefix="bifrost-sops-") as tmp:
        source = Path(tmp) / "secret.yaml"
        source.write_text(plaintext)
        source.chmod(0o600)
        process = await asyncio.create_subprocess_exec(
            executable,
            "--encrypt",
            "--age",
            recipient,
            "--encrypted-regex",
            ENCRYPTED_REGEX,
            "--input-type",
            "yaml",
            "--output-type",
            "yaml",
            str(source),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"HOME": tmp, "PATH": "/usr/local/bin:/usr/bin:/bin"},
        )
        out, err = await process.communicate()
    if process.returncode != 0:
        raise RuntimeError(f"sops failed: {err.decode(errors='replace').strip()[:300]}")
    return out.decode()


def key_names(encrypted_yaml: str) -> list[str]:
    """Key names of an encrypted Secret: sops leaves them in clear, only the
    values become ENC[...] blobs."""
    try:
        doc = yaml.safe_load(encrypted_yaml) or {}
    except yaml.YAMLError:
        return []
    names: list[str] = []
    for section in ("stringData", "data"):
        values = doc.get(section)
        if isinstance(values, dict):
            names.extend(str(k) for k in values)
    return names
