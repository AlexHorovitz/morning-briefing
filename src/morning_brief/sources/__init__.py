"""Source adapters. Each one returns yesterday and today, and never writes back."""

from morning_brief.sources.gather import gather, test_source

__all__ = ["gather", "test_source"]
