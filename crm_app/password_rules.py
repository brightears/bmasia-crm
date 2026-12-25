"""AUTH_PASSWORD_VALIDATORS for the API, as one text the user and profile forms can show."""
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError


def password_problem(password, user):
    """Why ``password`` may not be set for ``user`` (every reason, in one text), or None."""
    if not isinstance(password, str):
        return 'Enter the password as text.'
    try:
        validate_password(password, user=user)
    except ValidationError as exc:
        return ' '.join(exc.messages)
    return None
