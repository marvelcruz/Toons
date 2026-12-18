"""Authorize the private workspace using Streamlit's verified Google identity."""

import os
import time


def google_admin_subject(user, *, now=None):
    email = os.getenv("TOONS_GOOGLE_ADMIN_EMAIL", "").strip().casefold()
    now = time.time() if now is None else now
    if not email or not getattr(user, "is_logged_in", False):
        return None
    subject = user.get("sub")
    expiry = user.get("exp")
    if (
        not isinstance(subject, str)
        or not subject
        or user.get("iss") not in {"https://accounts.google.com", "accounts.google.com"}
        or user.get("email_verified") is not True
        or str(user.get("email", "")).strip().casefold() != email
        or not isinstance(expiry, (int, float))
        or not expiry > now
    ):
        return None
    expected_subject = os.getenv("TOONS_GOOGLE_ADMIN_SUB", "").strip()
    if expected_subject:
        return subject if expected_subject == subject else None
    if email.endswith("@gmail.com") or user.get("hd"):
        return subject
    return None
