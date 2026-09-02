import subprocess
from subprocess import run as run_cmd


def maybe_shell(flag: bool) -> None:
    subprocess.run("echo hi", shell=bool(flag))
    subprocess.call("echo hi", shell=1)
    run_cmd("echo hi", shell=flag)
