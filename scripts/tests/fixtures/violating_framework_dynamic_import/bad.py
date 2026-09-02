import importlib
from importlib import import_module


def load_ui() -> None:
    importlib.import_module("gradio")
    import_module("streamlit")
