"""
Core short-code generation.

Design decision (and one worth defending in review): codes are derived from
the auto-increment primary key encoded in base62, NOT a random string or a
hash of the URL.

Why:
- Guaranteed uniqueness with zero collision-retry loop on the hot path
  (a random-string generator needs a DB round-trip to check for collisions,
  which gets worse as the table grows).
- Monotonic + short: id=1 -> "1", id=56800235583 -> "zzzzz", so codes stay
  minimal length as the table grows instead of front-loading fixed-length
  randomness.
- Trade-off accepted: codes are sequential/guessable (id N vs N+1), which
  leaks approximate creation order and total volume. For a public link
  shortener this is an acceptable trade-off; if link *enumeration* were a
  concern, we'd XOR/permute the id or switch to a random 7-char code + DB
  unique-constraint retry loop. Documented here so it's a conscious choice,
  not an oversight.
"""

BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
BASE = len(BASE62_ALPHABET)


def encode_base62(num: int) -> str:
    if num == 0:
        return BASE62_ALPHABET[0]
    digits = []
    while num > 0:
        num, rem = divmod(num, BASE)
        digits.append(BASE62_ALPHABET[rem])
    return "".join(reversed(digits))


RESERVED_PATHS = {
    "api", "health", "docs", "openapi.json", "redoc", "favicon.ico", "static",
}


def is_reserved(code: str) -> bool:
    return code.lower() in RESERVED_PATHS
