"""Local development: a private PostgreSQL cluster and no TLS.

The database defaults to the cluster managed by ``tools/pg_cluster.py``. When
no secret key is configured, a random key is generated once and kept in the
ignored ``var/`` directory so that sessions survive restarts.
"""

import contextlib
import os
import secrets

from .base import *  # noqa: F403

SETTINGS_PROFILE = "local"

DEBUG = env.bool("DJANGO_DEBUG", default=True)  # noqa: F405
ALLOWED_HOSTS = env.list(  # noqa: F405
    "ALLOWED_HOSTS", default=["localhost", "127.0.0.1", "[::1]"]
)

if not SECRET_KEY:  # noqa: F405
    # Tests point the key file at a temporary directory.
    _configured = os.environ.get("TRAVELBOOK_LOCAL_KEY_FILE", "").strip()
    _key_file = BASE_DIR / _configured if _configured else BASE_DIR / "var" / "local_secret_key"  # noqa: F405
    try:
        _key = _key_file.read_text(encoding="utf-8").strip()
    except OSError:
        _key = ""
    if len(_key) < 50:
        _key_file.parent.mkdir(parents=True, exist_ok=True)
        _key = "local-only-" + secrets.token_urlsafe(48)
        _key_file.write_text(_key, encoding="utf-8")
        # Readable by the owner only where the system has file modes (not Windows).
        with contextlib.suppress(OSError):
            os.chmod(_key_file, 0o600)
    SECRET_KEY = _key
