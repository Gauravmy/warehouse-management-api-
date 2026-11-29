import re

from django.core.exceptions import ValidationError

MIN_LENGTH = 12
MAX_LENGTH = 128


def password_policy_errors(password: str) -> list[str]:
    """Return the policy violations for a password (empty list = valid).

    Policy: 12-128 characters and no whitespace. Shared by the Django
    password validator (API user management) and the seed_demo command.
    """
    errors = []
    if not isinstance(password, str) or len(password) < MIN_LENGTH:
        errors.append(f"Password must be at least {MIN_LENGTH} characters long.")
    elif len(password) > MAX_LENGTH:
        errors.append(f"Password must be at most {MAX_LENGTH} characters long.")
    if isinstance(password, str) and re.search(r"\s", password):
        errors.append("Password must not contain spaces or other whitespace.")
    return errors


class PasswordPolicyValidator:
    def validate(self, password, user=None):
        errors = password_policy_errors(password)
        if errors:
            raise ValidationError(errors, code="password_policy")

    def get_help_text(self):
        return f"Your password must be {MIN_LENGTH}-{MAX_LENGTH} characters long and contain no whitespace."
