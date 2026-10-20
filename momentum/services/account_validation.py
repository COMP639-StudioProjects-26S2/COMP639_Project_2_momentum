"""Shared account validation. Forms return lists of user-facing errors."""

import re

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_password_strength(password):
    """Return the shared registration/change-password strength error."""
    character_types = sum(
        (
            any(character.islower() for character in password),
            any(character.isupper() for character in password),
            any(character.isdigit() for character in password),
            any(not character.isalnum() for character in password),
        )
    )
    if len(password) < 8 or character_types < 2:
        return [
            "Password must be at least 8 characters and use at least two character types."
        ]
    return []


def validate_registration(form):
    """Return field-independent validation messages for a registration form."""
    username = form.get("username", "").strip()
    email = form.get("email", "").strip()
    password = form.get("password", "")
    confirm_password = form.get("confirm_password", "")
    errors = []

    if not username:
        errors.append("Enter a username.")
    elif len(username) > 50:
        errors.append("Username must be 50 characters or fewer.")

    if not email:
        errors.append("Enter an email address.")
    elif len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        errors.append("Enter a valid email address.")

    errors.extend(validate_password_strength(password))

    if password != confirm_password:
        errors.append("The passwords do not match. Enter them again.")

    return errors
