"""Loads settings from the .env file in the project folder (if it exists).

The .env file holds secrets such as the Square token. It stays on this
computer only: never share it, never send it in a chat or email.
"""
import os
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def load_env(path: Path = ENV_PATH) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def save_env(values: dict, path: Path = ENV_PATH) -> None:
    current = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                current[k.strip()] = v.strip()
    current.update(values)
    path.write_text(
        "# ShelfWise settings. Keep this file private.\n"
        + "".join(f"{k}={v}\n" for k, v in current.items())
    )
    try:
        path.chmod(0o600)  # readable by you only
    except OSError:
        pass


load_env()


def ssl_context():
    """Trusted certificates for HTTPS calls (Square, Telegram).

    Python from python.org doesn't use the Mac's certificates until its
    "Install Certificates" step is run, which gives CERTIFICATE_VERIFY_FAILED.
    certifi (installed with streamlit/requests) ships its own list, so use it.
    """
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()
