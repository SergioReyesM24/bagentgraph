"""Operator-managed identities and permissions for the shared viewer."""

from base64 import b64decode
from binascii import Error as Base64Error
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import json
from pathlib import Path
import re

from ..fields import FieldRef
from ..persistence import GraphRef
from ..session import Actor
from .policy import Ownership, SharedScope


@dataclass(frozen=True, slots=True)
class SharedViewer:
    relation: str
    users: dict[str, tuple[bytes, SharedScope]]

    @classmethod
    def load(cls, path: Path) -> "SharedViewer":
        raw = json.loads(path.read_text(encoding="utf-8"))
        relation = raw["ownership_relation"]
        if not re.fullmatch(r"[a-z_][a-z_0-9]{0,62}", relation):
            raise ValueError("Invalid ownership relation")
        users = raw["users"]
        if not isinstance(users, dict) or not users:
            raise ValueError("At least one user is required")
        scopes = {}
        for name, entry in users.items():
            if not name.strip() or ":" in name:
                raise ValueError("Invalid username")
            digest = entry["password_sha256"]
            owner = entry["owner"]
            grants = entry["graphs"]
            fields = entry["read_fields"]
            if not re.fullmatch(r"[a-fA-F0-9]{64}", digest) or not isinstance(owner, str) or not owner.strip():
                raise ValueError("Incomplete identity")
            if not isinstance(grants, list) or not isinstance(fields, list):
                raise ValueError("Incomplete permissions")
            actor = Actor(name, read_fields={FieldRef(**field) for field in fields})
            scopes[name] = (bytes.fromhex(digest), SharedScope(
                actor, tuple(GraphRef(**ref) for ref in grants), Ownership(relation, owner),
            ))
        return cls(relation, scopes)

    def identify(self, authorization: str | None) -> SharedScope | None:
        if not authorization or len(authorization) > 8192:
            return None
        try:
            scheme, encoded = authorization.split()
            if scheme.lower() != "basic":
                return None
            name, password = b64decode(encoded, validate=True).decode("utf-8").split(":", 1)
        except (ValueError, Base64Error):
            return None
        user = self.users.get(name)
        expected = user[0] if user else bytes(32)
        matched = compare_digest(expected, sha256(password.encode("utf-8")).digest())
        return user[1] if matched and user is not None and len(password) >= 32 else None
