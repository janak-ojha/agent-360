"""Application-owned encryption key; never inspect or import project credentials."""
import json
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


def vault_for(settings):
    path = Path(settings.checkpoint_path).parent / "mcp-vault.key"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        descriptor, temporary = tempfile.mkstemp(prefix=".mcp-key-",dir=path.parent)
        try:
            with os.fdopen(descriptor,"wb") as output:
                output.write(Fernet.generate_key())
            try:
                os.link(temporary,path)
            except FileExistsError:
                pass
        finally:
            os.unlink(temporary)
    try:
        return Fernet(path.read_bytes())
    except (OSError, ValueError):
        raise ValueError("MCP credential storage is unavailable. Restore its application key.") from None


def seal(settings, owner, value):
    return vault_for(settings).encrypt(json.dumps({"owner":owner,"value":value}).encode()).decode()


def unseal(settings, owner, value):
    try:
        payload = json.loads(vault_for(settings).decrypt(value.encode()))
        if payload["owner"] != owner:
            raise ValueError()
        return payload["value"]
    except (InvalidToken, ValueError, KeyError):
        raise ValueError("MCP credentials cannot be opened. Reconnect this service.") from None
