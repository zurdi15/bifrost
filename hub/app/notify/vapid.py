"""The hub's VAPID identity (RFC 8292), berserk's shape: a P-256 key in
<data>/vapid.pem (0600), generated on first use. The public key goes to
phones as the uncompressed point in base64url — what PushManager's
applicationServerKey and UnifiedPush distributors expect.

Back it up with the data dir: a new key invalidates every subscription.
"""

import base64
import threading
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid02

from app.config import settings


@dataclass(frozen=True)
class VapidKeys:
    path: Path
    public_key: str


_lock = threading.Lock()
_cache: dict[Path, VapidKeys] = {}


def keys() -> VapidKeys:
    path = Path(settings.data_dir) / "vapid.pem"
    with _lock:
        cached = _cache.get(path)
        if cached is not None and path.exists():
            return cached
        if path.exists():
            vapid = Vapid02.from_file(str(path))
        else:
            vapid = Vapid02()
            vapid.generate_keys()
            path.parent.mkdir(parents=True, exist_ok=True)
            vapid.save_key(str(path))
            path.chmod(0o600)
        raw = vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        result = VapidKeys(path, base64.urlsafe_b64encode(raw).rstrip(b"=").decode())
        _cache[path] = result
        return result
