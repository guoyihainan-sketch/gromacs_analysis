"""Fixture package: simulates a third-party pip package that registers a
skill via the `gmx_agent.skills` entry-point group, without living inside
`gmx_agent.skills` itself and without using the `@register` decorator (the
point being that entry-point discovery, not the decorator, is what puts it
in the registry). See `tests/unit/test_skills_discovery.py`.
"""
