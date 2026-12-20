"""Cryptographic helpers. Standard library only (no passlib / bcrypt binaries).

* Passwords: PBKDF2-HMAC-SHA256, 600,000 iterations, random 32-byte salt per user,
  constant-time comparison. One-way: nobody (including admins) can recover a password.
* Session tokens: 32 random bytes; only a keyed SHA-256 (HMAC with SECRET_KEY) of the
  token is stored, so a leaked database cannot be replayed as live sessions.
"""
import hashlib
import hmac
import re
import secrets

from ..config import get_settings

PBKDF2_ITERATIONS = 600_000
SALT_BYTES = 32
ALGORITHM = "pbkdf2_sha256"
_MIN_ITERATIONS, _MAX_ITERATIONS = 100_000, 5_000_000

_EMAIL_RE = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


# ---------------------------------------------------------------- email
def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def is_valid_email(value: str) -> bool:
    email = normalize_email(value)
    return len(email) <= 254 and ".." not in email and bool(_EMAIL_RE.match(email))


# ---------------------------------------------------------------- passwords
def password_policy_errors(password: str) -> list[str]:
    """Same rules as the sign-up checklist in home.html: 8+ chars, an uppercase letter, a number."""
    problems = []
    if len(password) < 8:
        problems.append("at least 8 characters")
    if not re.search(r"[A-Z]", password):
        problems.append("an uppercase letter")
    if not re.search(r"\d", password):
        problems.append("a number")
    return problems


def _derive(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def hash_password(password: str) -> tuple[str, str]:
    """Return (password_hash, password_salt). The hash string records the algorithm and
    iteration count so the work factor can be raised later without a schema change."""
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _derive(password, salt, PBKDF2_ITERATIONS)
    return f"{ALGORITHM}${PBKDF2_ITERATIONS}${digest.hex()}", salt.hex()


def verify_password(password: str, stored_hash: str, salt_hex: str) -> bool:
    try:
        algorithm, iterations_text, digest_hex = stored_hash.split("$")
        iterations = int(iterations_text)
        if algorithm != ALGORITHM or not (_MIN_ITERATIONS <= iterations <= _MAX_ITERATIONS):
            return False
        expected = bytes.fromhex(digest_hex)
        salt = bytes.fromhex(salt_hex)
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(_derive(password, salt, iterations), expected)


_dummy: tuple[str, str] | None = None


def dummy_verify(password: str) -> None:
    """Burn the same CPU as a real check so unknown emails take as long as wrong passwords."""
    global _dummy
    if _dummy is None:
        _dummy = hash_password(secrets.token_urlsafe(16))
    verify_password(password, *_dummy)


# ---------------------------------------------------------------- session tokens
def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    key = get_settings().secret_key.encode("utf-8")
    return hmac.new(key, raw_token.encode("utf-8"), hashlib.sha256).hexdigest()
