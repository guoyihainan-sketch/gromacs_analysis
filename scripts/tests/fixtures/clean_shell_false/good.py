import subprocess


def run_safe() -> None:
    subprocess.run(["echo", "hi"], shell=False)
