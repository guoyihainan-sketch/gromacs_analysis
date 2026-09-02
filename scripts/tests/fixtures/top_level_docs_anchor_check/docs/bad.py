import subprocess


def run_it() -> None:
    subprocess.run("echo hi", shell=True)
