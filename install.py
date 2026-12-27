import os
import time
import plistlib
import subprocess
from pathlib import Path
from storage import ROOT, HOME, atomic


def install(name, script, hour=None, minute=0, *, day=None, flags=()):
    label = "local.homefinance." + name
    service = "gui/" + str(os.getuid())
    plist = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    args = dict(
        Label=label,
        ProgramArguments=[
            str(ROOT / ".venv/bin/python"),
            "-B",
            str(ROOT / script),
            *flags,
        ],
        WorkingDirectory=str(ROOT),
        Umask=63,
        ProcessType="Background",
        ThrottleInterval=30,
        StandardOutPath=str(HOME / (name + ".log")),
        StandardErrorPath=str(HOME / (name + ".err")),
    )
    if hour is None:
        args.update(RunAtLoad=True, KeepAlive=True)
    else:
        args["StartCalendarInterval"] = dict(Hour=hour, Minute=minute)
        if day is not None:
            args["StartCalendarInterval"]["Day"] = day
    prev = plist.exists()
    if prev and plistlib.loads(plist.read_bytes()).get("WorkingDirectory") != str(ROOT):
        raise RuntimeError("conflicting agent")
    if (
        prev
        and plistlib.loads(plist.read_bytes()) == args
        and subprocess.run(
            ["launchctl", "print", service + "/" + label], capture_output=True
        ).returncode
        == 0
    ):
        return
    atomic(plist, plistlib.dumps(args))
    if prev:
        subprocess.run(
            ["launchctl", "bootout", service + "/" + label], capture_output=True
        )
    for delay in (0, 0.4, 1, 2):
        time.sleep(delay)
        if (
            subprocess.run(
                ["launchctl", "bootstrap", service, str(plist)], capture_output=True
            ).returncode
            == 0
        ):
            return
    raise RuntimeError("Could not load " + label)


if __name__ == "__main__":
    install("web", "server.py")
    install("daily", "routine.py", 8, 15)
    install("monthly", "routine.py", 0, day=12, flags=("--monthly",))
    if (HOME / "publish-policy.json").exists() and (ROOT / "publish.py").is_file():
        install("publish", "publish.py", 9, 15)
