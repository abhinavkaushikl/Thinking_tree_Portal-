"""
Authentication failures.

Every one of these carries a message that is safe to show a stranger. The
detail that would help an attacker — which half of the credentials was wrong,
whether an address is registered, what the database said — stays in the log.
"""


class AuthError(Exception):
    """Base. `message` is public; anything else is not."""

    status = 400
    message = "Something went wrong. Please try again."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message


class InvalidCredentialsError(AuthError):
    """Wrong password, unknown address, or a disabled account.

    Deliberately one error for all three. Distinguishing them turns the login
    form into an oracle for which addresses have accounts.
    """

    status = 401
    message = "Invalid email or password."


class AccountExistsError(AuthError):
    """The address is already registered.

    Registration DOES reveal this, unlike login. The alternative — accepting
    the signup silently and emailing the existing owner — is the more private
    design, but it needs a working mail provider to not simply lose the
    attempt. Revisit when email is wired; see the note in AuthService.register.
    """

    status = 409
    message = "An account with this email already exists."


class GoogleAccountConflictError(AuthError):
    status = 409
    message = "This email already has a password account. Sign in with your password first."


class WeakPasswordError(AuthError):
    status = 422
    message = "Please choose a longer password."


class RateLimitedError(AuthError):
    status = 429
    message = "Too many attempts. Please wait a moment and try again."

    def __init__(self, retry_after: int = 60, message: str | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after
