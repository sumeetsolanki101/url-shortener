"""
Delete-endpoint authorization.

Design decision: a per-link *owner token*, not a single shared admin API
key. Rationale:

- A shared admin secret means one leaked credential can delete every link
  in the system, and every legitimate caller needs to hold that same
  powerful secret. That's a bigger blast radius than this system needs.
- This service has no user-account system (out of scope — see
  docs/ENGINEERING_SUMMARY.md limitations), so we can't do per-user
  ownership. A per-link bearer token is the smallest mechanism that
  actually achieves "only the creator of this link can delete it" without
  first building a full auth/identity system.
- The token is returned exactly once, at creation time, in the response
  body (`owner_token`) — the same pattern as an API key or a password: the
  server never displays it again after issuance. Only its SHA-256 hash is
  persisted, so a DB read/leak does not expose usable tokens (same
  reasoning as never storing plaintext passwords).

Trade-off accepted: lose the token, lose the ability to delete that link
through this endpoint. Acceptable for a prototype; a production version
with real user accounts would let an authenticated owner recover/rotate it.
"""
import hashlib
import hmac
import secrets


def generate_owner_token() -> str:
    """URL-safe, high-entropy token — 24 random bytes, base64-encoded."""
    return secrets.token_urlsafe(24)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def verify_token(token: str, stored_hash: str) -> bool:
    """Constant-time comparison to avoid leaking hash-match information via
    response-timing side channels."""
    if not token:
        return False
    return hmac.compare_digest(hash_token(token), stored_hash)
