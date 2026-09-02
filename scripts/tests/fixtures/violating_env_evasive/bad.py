import os as _os
from os import environ, getenv


def read_config() -> str | None:
    a = getenv("API_TOKEN")
    b = environ["HOME"]
    c = _os.environ.get("PATH")
    return a or b or c
