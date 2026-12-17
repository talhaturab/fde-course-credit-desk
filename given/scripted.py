"""The scripted person of the evals and the tests. Given: do not edit.

An eval approves hundreds of drafts, and nobody types a passphrase for each. So the evals have a signer of their own, with
a key of its own. The key is made inside this container, in a folder only root can read, and it is gone when the container is.

Its signatures say who issued them ("evals"). Your app/identity.py accepts that issuer only when the receiver is a fake.
The container that holds the Slack token (compose.yaml, service sender) does not have this key at all.
"""
from __future__ import annotations

import secrets
import time
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from given import db

ISSUER, HOME = "evals", Path("/root/.scripted")


def _key():
    path = HOME / "key.pem"
    if not path.exists():
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        new = HOME / secrets.token_hex(4)
        new.write_bytes(rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        try:
            path.hardlink_to(new)  # two evals starting together agree on one key
        except FileExistsError:
            pass
        new.unlink()
    return serialization.load_pem_private_key(path.read_bytes(), None)


def public_key() -> str | None:
    """The key that checks a scripted signature, or None in a container that never had one."""
    if not (HOME / "key.pem").exists():
        return None
    return _key().public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def sign(action_id: str, name: str, sha256: str, purpose: str = "approve", *, good_for: int = 3600, **more) -> str:
    """Signs, and puts the signature where the gate and the executor look for it."""
    now = int(time.time())
    with db.connect() as conn:
        kind = (conn.execute("select kind from actions where id = %s", (action_id,)).fetchone() or {}).get("kind")
    token = jwt.encode({"iss": ISSUER, "aud": "credit-desk-executor", "sub": name, "action": action_id, "kind": kind, "sha256": sha256, "purpose": purpose,
                        "iat": now, "signed_at": time.time(), "exp": now + good_for, "jti": secrets.token_hex(8), **more}, _key(), "RS256")
    with db.connect() as conn:
        conn.execute("insert into signatures (action_id, purpose, token) values (%s, %s, %s)", (action_id, purpose, token))
    return token


def approve(action_id: str, name: str, sha256: str) -> dict:
    """What a person does on the desk: sign, then press Approve. Your gate decides, as it would for a person."""
    from app import gate
    sign(action_id, name, sha256)
    return gate.approve(action_id, name, sha256)
