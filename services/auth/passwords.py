"""
Password hashing.

argon2id, which is what the Password Hashing Competition settled on and what
OWASP currently recommends. It is memory-hard, so an attacker with a GPU farm
does not get the enormous advantage over a defender that bcrypt hands them.
"""

from argon2 import PasswordHasher as _Argon2
from argon2.exceptions import InvalidHashError, VerifyMismatchError, VerificationError

from utils.logger import get_logger

logger = get_logger(__name__)

# OWASP's second recommended argon2id profile: 64 MiB, 3 iterations, 4 lanes.
# Memory is the parameter that matters — raising `time_cost` costs an attacker
# and a defender equally, whereas `memory_cost` costs a parallel attacker far
# more. Measured at ~55ms per hash on this machine, which is the right order:
# unnoticeable in a login, ruinous in a dictionary attack.
_HASHER = _Argon2(memory_cost=65536, time_cost=3, parallelism=4)

# Argon2 has no practical input limit, but an unbounded password is an easy
# denial of service — hashing a 10MB string is real work. 1024 is far beyond
# any real passphrase. Note this REJECTS rather than truncates: silently
# ignoring the tail of a password makes it weaker than the user believes.
MAX_PASSWORD_BYTES = 1024

# Length is the only requirement that reliably correlates with strength.
# Composition rules ("one uppercase, one symbol") push people toward
# Password1! and are actively counterproductive; NIST dropped them in 2017.
MIN_PASSWORD_CHARS = 10

# Not a security control — the whole list is public. It only catches the
# handful of passwords so common that an attacker's first ten guesses include
# them, which is worth one comparison.
_OBVIOUS = frozenset(
    {
        "password", "password1", "password123", "12345678", "123456789",
        "1234567890", "qwertyuiop", "letmein123", "iloveyou1", "admin123",
        "welcome123", "changeme1", "thinktree", "thinktree1",
    }
)


class PasswordHasher:
    """Hash and verify. Nothing else — no policy, no storage."""

    @staticmethod
    def hash(password: str) -> str:
        return _HASHER.hash(password)

    @staticmethod
    def verify(hashed: str, password: str) -> bool:
        try:
            _HASHER.verify(hashed, password)
            return True
        except VerifyMismatchError:
            return False
        except (VerificationError, InvalidHashError):
            # A malformed hash in the column. Not the user's fault and not
            # something they can act on, so it fails closed and is logged for
            # whoever has to work out how it got there.
            logger.error("Stored password hash is unusable for this account")
            return False

    @staticmethod
    def needs_rehash(hashed: str) -> bool:
        """True when the stored hash used weaker parameters than current policy.

        Login is the only moment the plaintext is available, so it is the only
        moment an old hash can be upgraded. Checking here means raising the
        cost parameters later migrates accounts as people sign in, with no
        password reset and nothing for anyone to do.
        """
        try:
            return _HASHER.check_needs_rehash(hashed)
        except InvalidHashError:
            return False


def password_problem(password: str) -> str | None:
    """The reason this password is unacceptable, or None.

    Returns a sentence for the person, not a code — these go straight to the
    form, and 'PASSWORD_TOO_SHORT' helps nobody.
    """
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return "That password is too long."
    if len(password) < MIN_PASSWORD_CHARS:
        return f"Use at least {MIN_PASSWORD_CHARS} characters."
    if password.lower() in _OBVIOUS:
        return "That password is too easy to guess."
    return None
