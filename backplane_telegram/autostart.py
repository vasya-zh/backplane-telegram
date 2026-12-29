"""Per-user login jobs. Only paths and fixed flags go in service definitions."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from .access import AccessError, SERVICE

LABEL = "local.backplane-telegram"
FLAGS = ["-I", "-m", "backplane_telegram", "start", "--background"]
WINDOWS = r"""
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = 'Backplane Telegram ' + $identity.User.Value
$task = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
if ($env:BRIDGE_ACTION -eq 'status') {
    if ($task -and $task.State -ne 'Disabled') { Write-Output 'enabled' }
    else { Write-Output 'disabled' }
    exit 0
}
if ($task -and $task.Description -ne 'backplane-telegram login job') { exit 3 }
if ($env:BRIDGE_ACTION -eq 'disable') {
    if ($task) { Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false }
    exit 0
}
$action = New-ScheduledTaskAction -Execute $env:BRIDGE_PYTHON -Argument $env:BRIDGE_FLAGS
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
$user = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
$options = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
$job = New-ScheduledTask -Action $action -Trigger $trigger -Settings $options -Principal $user -Description 'backplane-telegram login job'
if ($env:BRIDGE_ACTION -eq 'preview') { $job.Actions.Arguments; exit 0 }
Register-ScheduledTask -TaskName $name -InputObject $job -Force | Out-Null
"""


def execute(args, **kw):
    return subprocess.run(args, check=True, capture_output=True, timeout=30, **kw).stdout


def windows(action, flags=FLAGS):
    python = Path(sys.executable).with_name("pythonw.exe")
    if action == "enable" and not python.is_file():
        raise AccessError("This interpreter has no pythonw.exe.")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, BRIDGE_ACTION=action, BRIDGE_PYTHON=str(python),
               BRIDGE_FLAGS=" ".join(flags))
    return execute([str(shell), "-NonInteractive", "-NoProfile", "-Command", WINDOWS],
                   env=env, creationflags=subprocess.CREATE_NO_WINDOW).decode("ascii").strip()


def unit(python, flags=FLAGS):
    if any(c in python for c in "\r\n\0"):
        raise AccessError("Invalid Python executable path.")
    path = python.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f"""[Unit]
Description=backplane-telegram login job

[Service]
Type=simple
ExecStart="{path}" {" ".join(flags)}

[Install]
WantedBy=default.target
""".encode()


def launch_agent(python, flags=FLAGS):
    return plistlib.dumps({"Label": LABEL, "ProgramArguments": [python, *flags],
                           "RunAtLoad": True, "ProcessType": "Background"})


def manage(action, *, debug=False):
    flags = FLAGS + (["--debug-log"] if debug else [])
    if action not in ("enable", "disable", "status"):
        raise AccessError("Unknown autostart action.")
    try:
        if action == "enable":
            execute([sys.executable, "-I", "-m", "backplane_telegram", "start", "--help"])
        if sys.platform == "win32":
            return windows(action, flags) or ("enabled" if action == "enable" else "disabled")
        mac = sys.platform == "darwin"
        if mac:
            path = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
            content = launch_agent(sys.executable, flags)
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
            path = base / "systemd/user" / (SERVICE + ".service")
            content = unit(sys.executable, flags)
        if path.is_symlink():
            raise AccessError("Refusing to overwrite a service symlink.")
        if path.exists():
            old = path.read_bytes()
            if (mac and plistlib.loads(old).get("Label") != LABEL) or (
                    not mac and b"Description=backplane-telegram login job" not in old):
                raise AccessError("Service name already in use.")
        if action == "status":
            if not path.exists():
                return "disabled"
            if not mac:
                return execute(["systemctl", "--user", "is-enabled", path.name]).decode().strip()
            return "enabled"
        if action == "enable":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            if not mac:
                execute(["systemctl", "--user", "daemon-reload"])
                execute(["systemctl", "--user", "enable", path.name])
            return "enabled"
        if path.exists():
            if not mac:
                execute(["systemctl", "--user", "disable", path.name])
            path.unlink()
        return "disabled"
    except (OSError, ValueError, subprocess.SubprocessError, plistlib.InvalidFileException):
        raise AccessError("Login job unavailable. Check your user session and installation.") from None
