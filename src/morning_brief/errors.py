"""Errors whose text is safe to show to a person."""


class BriefError(Exception):
    """A problem explained in plain language, with no secrets in the message."""
