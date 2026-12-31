"""Tamper-evident hash chain for the append-only audit log."""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

GENESIS = "0" * 64


def audit_key_from_env(raw: str | None) -> bytes | None:
    """Return the configured HMAC key, or None to use the database-stored key."""
    text = (raw or "").strip()
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).digest()


def compute_chain_hash(
    key: bytes,
    *,
    prev_hash: str,
    seq: int,
    tenant_id: str,
    at: str,
    actor: str,
    actor_role: str,
    action: str,
    resource_type: str | None,
    resource_id: str | None,
    detail_json: str,
) -> str:
    """HMAC-SHA256 over the previous hash and the canonical row content."""
    payload = json.dumps(
        [
            prev_hash,
            int(seq),
            tenant_id,
            at,
            actor,
            actor_role,
            action,
            resource_type or "",
            resource_id or "",
            detail_json,
        ],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def verify_chain(key: bytes, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify consecutive rows (ordered by ``seq`` ascending) against the chain.

    ``rows`` must contain ``seq``, ``chain_hash``, ``prev_hash`` and the hashed
    fields. Each row's ``prev_hash`` must equal the previous retained row's
    ``chain_hash``; the first retained row is checked against its own recorded
    ``prev_hash`` so a tampered head is still detected. A first ``seq > 1``
    means a pruned prefix (retention prune) and is reported, not treated as
    corruption.
    """
    if not rows:
        return {"ok": True, "checked": 0, "first_seq": None, "last_seq": None, "pruned_prefix": False}
    first_seq = int(rows[0]["seq"])
    for index, row in enumerate(rows):
        seq = int(row["seq"])
        if row.get("chain_hash") is None or row.get("prev_hash") is None:
            return {"ok": False, "checked": index, "first_seq": first_seq, "last_seq": seq,
                    "pruned_prefix": first_seq > 1, "broken_at": seq, "reason": "missing chain link"}
        if index > 0 and not hmac.compare_digest(str(row["prev_hash"]), str(rows[index - 1]["chain_hash"])):
            return {"ok": False, "checked": index, "first_seq": first_seq, "last_seq": seq,
                    "pruned_prefix": first_seq > 1, "broken_at": seq, "reason": "broken link"}
        if seq != first_seq + index:
            return {"ok": False, "checked": index, "first_seq": first_seq, "last_seq": seq,
                    "pruned_prefix": first_seq > 1, "broken_at": seq, "reason": "sequence gap"}
        if index == 0 and first_seq == 1 and not hmac.compare_digest(str(row["prev_hash"]), GENESIS):
            return {"ok": False, "checked": index, "first_seq": first_seq, "last_seq": seq,
                    "pruned_prefix": False, "broken_at": seq, "reason": "bad genesis link"}
        expected = compute_chain_hash(
            key,
            prev_hash=str(row["prev_hash"]),
            seq=seq,
            tenant_id=row["tenant_id"],
            at=row["at"],
            actor=row["actor"],
            actor_role=row["actor_role"],
            action=row["action"],
            resource_type=row["resource_type"],
            resource_id=row["resource_id"],
            detail_json=row["detail_json"],
        )
        if not hmac.compare_digest(expected, str(row["chain_hash"])):
            return {"ok": False, "checked": index, "first_seq": first_seq, "last_seq": seq,
                    "pruned_prefix": first_seq > 1, "broken_at": seq, "reason": "hash mismatch"}
    last_seq = int(rows[-1]["seq"])
    return {
        "ok": True,
        "checked": len(rows),
        "first_seq": first_seq,
        "last_seq": last_seq,
        "pruned_prefix": first_seq > 1,
    }
