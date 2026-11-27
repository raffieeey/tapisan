"""Anonymizer operators (Presidio-compatible vocabulary plus TAPISAN's tokenize)."""

from __future__ import annotations

import base64
import hashlib
import os
import re
from collections.abc import Mapping
from typing import Any

from .vault import Vault

SUPPORTED = ("replace", "redact", "mask", "hash", "tokenize", "encrypt", "decrypt", "keep", "custom")

_ENC_PREFIX = "enc:v1:"


class OperatorError(ValueError):
    pass


def _mask(value: str, params: Mapping[str, Any]) -> str:
    char = str(params.get("masking_char", "*"))[:1] or "*"
    count = int(params.get("chars_to_mask", len(value)))
    from_end = bool(params.get("from_end", False))
    count = max(0, min(count, len(value)))
    if count == 0:
        return value
    if from_end:
        return value[: len(value) - count] + char * count
    return char * count + value[count:]


def _hash(value: str, params: Mapping[str, Any]) -> str:
    algorithm = str(params.get("hash_type", "sha256")).lower()
    if algorithm not in ("sha256", "sha512"):
        raise OperatorError(f"unsupported hash_type {algorithm!r}")
    salt = params.get("salt", "")
    if isinstance(salt, str):
        salt = salt.encode("utf-8")
    digest = hashlib.new(algorithm, salt + value.encode("utf-8")).hexdigest()
    return digest


def _key(params: Mapping[str, Any]) -> bytes:
    raw = params.get("key") or os.environ.get("TAPISAN_ENCRYPTION_KEY")
    if not raw:
        raise OperatorError("encrypt/decrypt require params['key'] or TAPISAN_ENCRYPTION_KEY")
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return hashlib.sha256(raw).digest()


def _encrypt(value: str, params: Mapping[str, Any]) -> str:
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover
        raise OperatorError("encrypt requires the 'cryptography' package (pip install tapisan[crypto])") from exc
    nonce = os.urandom(12)
    blob = AESGCM(_key(params)).encrypt(nonce, value.encode("utf-8"), None)
    return _ENC_PREFIX + base64.urlsafe_b64encode(nonce + blob).decode("ascii")


def _decrypt(value: str, params: Mapping[str, Any]) -> str:
    if not value.startswith(_ENC_PREFIX):
        return value
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover
        raise OperatorError("decrypt requires the 'cryptography' package") from exc
    raw = base64.urlsafe_b64decode(value[len(_ENC_PREFIX) :].encode("ascii"))
    nonce, blob = raw[:12], raw[12:]
    return AESGCM(_key(params)).decrypt(nonce, blob, None).decode("utf-8")


def apply_operator(
    kind: str,
    value: str,
    params: Mapping[str, Any] | None,
    *,
    entity_type: str,
    vault: Vault,
    session_id: str,
) -> str:
    params = params or {}
    if kind == "tokenize":
        return vault.tokenise(entity_type, value, session_id)
    if kind == "replace":
        return str(params.get("new_value") or f"<{entity_type}>")
    if kind == "redact":
        return ""
    if kind == "mask":
        return _mask(value, params)
    if kind == "hash":
        return _hash(value, params)
    if kind == "encrypt":
        return _encrypt(value, params)
    if kind == "decrypt":
        return _decrypt(value, params)
    if kind == "keep":
        return value
    if kind == "custom":
        fn = params.get("lambda") or params.get("fn")
        if not callable(fn):
            raise OperatorError("custom operator requires a callable params['lambda']")
        result = fn(value)
        if not isinstance(result, str):
            raise OperatorError("custom operator must return str")
        return result
    raise OperatorError(f"unknown operator {kind!r}; supported: {', '.join(SUPPORTED)}")


def decrypt_text(text: str, params: Mapping[str, Any]) -> str:
    """Replace every ``enc:v1:`` blob in *text* with its plaintext."""
    if _ENC_PREFIX not in text:
        return text
    pattern = re.compile(re.escape(_ENC_PREFIX) + r"[A-Za-z0-9_\-=]+")
    return pattern.sub(lambda m: _safe_decrypt(m.group(0), params), text)


def _safe_decrypt(blob: str, params: Mapping[str, Any]) -> str:
    try:
        return _decrypt(blob, params)
    except Exception:  # noqa: BLE001  # keep malformed or undecryptable ciphertext unchanged.
        return blob
