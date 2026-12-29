"""Manage only the separate, authenticated expense project on Docker Desktop."""
import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS = ROOT / "artifacts" / "identity" / "accounts.json"
USERS = {"alice": "employee", "ben": "employee", "riley": "reviewer", "sam": "administrator"}
ISSUER = "http://localhost:8188/realms/expenses"
COMPOSE = ["docker", "compose", "-p", "workplace-expense-identity", "-f", "compose.identity.yaml"]


def credentials(create=False):
    if create and not ACCOUNTS.exists():
        ACCOUNTS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        passwords = {name: secrets.token_urlsafe(18) for name in USERS}
        with open(ACCOUNTS, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as file:
            json.dump(passwords, file)
    if not ACCOUNTS.is_file():
        raise SystemExit("Start the identity demo first.")
    passwords = json.loads(ACCOUNTS.read_text())
    if set(passwords) != set(USERS) or not all(isinstance(p, str) and len(p) >= 16
                                               for p in passwords.values()):
        raise SystemExit("Invalid local demo accounts file.")
    return passwords


def ready():
    until = time.monotonic() + 150
    while time.monotonic() < until:
        try:
            with urlopen(ISSUER + "/.well-known/openid-configuration", timeout=3) as response:
                if json.load(response)["issuer"] == ISSUER:
                    return
        except (OSError, HTTPException, ValueError, KeyError):
            pass
        time.sleep(2)
    raise SystemExit("Keycloak did not become ready. Inspect docker compose -f compose.identity.yaml logs identity")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "accounts", "stop", "status"])
    parser.add_argument("--live", action="store_true", help="Use Mac-hosted llama3.2 via Ollama")
    args = parser.parse_args()
    if args.action == "accounts":
        passwords = credentials()
        print("Local demo only. Keep passwords private.")
        for name, role in USERS.items():
            print(f"{name:<7} {role:<16} {passwords[name]}")
        return
    if args.action != "start":
        subprocess.run([*COMPOSE, "down" if args.action == "stop" else "ps"], cwd=ROOT, check=True)
        return

    command = COMPOSE.copy()
    if args.live:
        from .live_workers import host_digest
        host_digest()
        command.extend(["-f", "compose.ollama.yaml"])
    env = {**os.environ, **{"DEMO_" + k.upper(): v for k, v in credentials(True).items()}}
    subprocess.run([*command, "up", "-d", "--build", "--scale", "worker=2", "--wait",
                    "--wait-timeout", "180"], cwd=ROOT, env=env, check=True)
    ready()
    print("Ready  http://127.0.0.1:8011/expenses")
    print("View demo credentials locally with python -m scripts.identity accounts")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit("Check Docker Desktop, ports 8011 and 8188, and the project directory.") from exc
