"""Local build-machine credentials and short-lived Gitea transport."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time


def writer_token():
    if os.environ.get("GITEA_TOKEN"):
        return os.environ["GITEA_TOKEN"]
    query = "protocol=https\nhost=maxvision-release-writer.invalid\nusername=maxvision-release-writer\n\n"
    saved = subprocess.run(["git", "credential-manager", "get"], input=query,
                           capture_output=True, text=True, timeout=15,
                           env={**os.environ, "GCM_INTERACTIVE": "never", "GIT_TERMINAL_PROMPT": "0"})
    for line in saved.stdout.splitlines():
        if saved.returncode == 0 and line.startswith("password=") and line[9:]:
            return line[9:]
    raise ValueError("Gitea writer credential missing. Configure Git Credential Manager for the MaxVision release writer or set GITEA_TOKEN.")


@contextmanager
def gitea_endpoint(api, existing_tunnel):
    if api:
        yield api, existing_tunnel
        return
    settings_path = Path(os.environ["LOCALAPPDATA"]) / "MaxVision" / "publisher.json"
    if not settings_path.is_file():
        raise ValueError(f"Configure the publishing SSH host at {settings_path} or set MV_GITEA_API to an HTTPS endpoint.")
    settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
    identity = Path(settings["ssh_identity"]).resolve(strict=True)
    pinned_hosts = Path(settings["ssh_known_hosts"]).resolve(strict=True)
    remote_port = int(settings["gitea_port"])
    if not 1 <= remote_port <= 65535:
        raise ValueError("Invalid Gitea loopback port")
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        local_port = available.getsockname()[1]
    cmd = ["ssh", "-N", "-T", "-F", os.devnull, "-o", "LogLevel=DEBUG1",
           "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ConnectionAttempts=2", "-o", "IdentitiesOnly=yes",
           "-o", "ExitOnForwardFailure=yes", "-o", "StrictHostKeyChecking=yes",
           "-o", "GlobalKnownHostsFile=none", "-o", "UpdateHostKeys=no",
           "-o", f'UserKnownHostsFile="{pinned_hosts.as_posix()}"', "-i", str(identity),
           "-L", f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}", "--", settings["ssh_host"]]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    ready = threading.Event()
    finished = threading.Event()

    def read_status():
        with proc.stderr as pipe:
            for line in pipe:
                if b"[port listener]" in line:
                    ready.set()
        finished.set()

    reader = threading.Thread(target=read_status, daemon=True)
    reader.start()
    try:
        end = time.monotonic() + 48
        while time.monotonic() < end and not finished.is_set():
            if ready.wait(0.1) and proc.poll() is None:
                yield f"http://127.0.0.1:{local_port}/api/v1", True
                return
        raise RuntimeError("Could not establish the pinned SSH forward. Check host key, identity and VPS access.")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)
        reader.join(timeout=3)
