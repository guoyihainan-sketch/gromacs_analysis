"""Fixture package: simulates a broken third-party pip package whose module
raises at import time (bad dependency, syntax mistake, whatever). Used to
prove that one bad entry point does not take down the whole registry / CLI
startup. See `tests/unit/test_skills_discovery.py`.
"""
