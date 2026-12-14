"""Probe a Daylight release, restore a private copy, or select prepared code."""

import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from deploy.collaboration_preflight import copy_database, digest


WORKSPACE_UNIT = "reina-project-hub.service"
MCP_UNIT = "daylight-collaboration-mcp.service"
METADATA = "/.well-known/oauth-protected-resource/mcp"
ISSUER_METADATA = "/.well-known/oauth-authorization-server"


class ReleaseError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_http(origin, path, expected, *, host=None, payload=None, read_json=False):
    headers = {"Host": host} if host else {}
    if payload is not None:
        headers.update({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    request = Request(origin + path, data=payload, headers=headers)
    try:
        response = build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=8)
    except HTTPError as error:
        response = error
    except URLError as error:
        raise ReleaseError(f"{path}: {error.reason}") from None
    with response:
        if response.status != expected:
            raise ReleaseError(f"{path}: wanted HTTP {expected}, got {response.status}")
        if not read_json:
            return response.headers
        try:
            result = json.loads(response.read(64_001))
        except (ValueError, UnicodeError):
            raise ReleaseError(f"{path}: invalid JSON") from None
        if not isinstance(result, dict):
            raise ReleaseError(f"{path}: expected an object")
        return result


def loopback(origin):
    match = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", origin or "")
    if not match or not 1 <= int(match.group(1)) <= 65535:
        raise ReleaseError("An explicit http://127.0.0.1:PORT origin is required")
    return origin


def health(*, web, issuer, mcp, write=False):
    if not (web or issuer) or mcp and not issuer or write and not issuer:
        raise ReleaseError("Select a workspace or MCP issuer to check")
    result = {}
    if web:
        origin = loopback(web)
        if check_http(origin, "/api/health", 200, read_json=True).get("ok") is not True:
            raise ReleaseError("Workspace health response is not ready")
        check_http(origin, "/api/projects", 401)
        result["workspace"] = "ok"
    if issuer:
        if not re.fullmatch(r"https://[a-z0-9.-]+", issuer):
            raise ReleaseError("Use the exact canonical HTTPS OAuth issuer")
        origin = loopback(mcp) if mcp else issuer
        host = urlsplit(issuer).hostname if mcp else None
        resource = check_http(origin, METADATA, 200, host=host, read_json=True)
        metadata = check_http(origin, ISSUER_METADATA, 200, host=host, read_json=True)
        required_scopes = {"collaboration.read", "offline_access"}
        if write:
            required_scopes.add("collaboration.write")
        supported = resource.get("scopes_supported")
        if (resource.get("resource") != issuer + "/mcp" or resource.get("authorization_servers") != [issuer]
                or not isinstance(supported, list) or any(scope not in supported for scope in required_scopes)):
            raise ReleaseError("OAuth protected resource metadata mismatch")
        endpoints = {"authorization": "authorize", "token": "token", "registration": "register", "revocation": "revoke"}
        if (metadata.get("issuer") != issuer or metadata.get("code_challenge_methods_supported") != ["S256"]
                or any(metadata.get(key + "_endpoint") != issuer + "/oauth/" + path for key, path in endpoints.items())):
            raise ReleaseError("OAuth issuer metadata mismatch")
        init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Daylight health", "version": "1"},
        }}).encode()
        challenge = check_http(origin, "/mcp", 401, host=host, payload=init).get("WWW-Authenticate", "")
        if issuer + METADATA not in challenge:
            raise ReleaseError("MCP authorization challenge lacks expected resource metadata")
        check_http(origin, "/collaboration/", 404, host=host)
        check_http(origin, "/api/projects", 404, host=host)
        result["mcp"] = "ok"
    return result


def verify_snapshot(directory):
    manifest_path = directory / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files = manifest["files"]
        oauth = manifest["oauth"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ReleaseError("Invalid private backup manifest") from None
    expected = {"workspace.sqlite"}
    if oauth == "included":
        expected.add("oauth.sqlite")
    if oauth not in ("included", "not_configured") or not isinstance(files, dict) or set(files) != expected:
        raise ReleaseError("Unexpected files or OAuth state in private backup manifest")
    for name, value in files.items():
        file = directory / name
        if file.is_symlink() or not file.is_file() or digest(file) != value:
            raise ReleaseError(f"Backup hash does not match for {name}")
    return sorted(files)


def restore_copy(snapshot, destination):
    files = verify_snapshot(snapshot)
    destination.mkdir(mode=0o700, exist_ok=False)
    for name in files:
        copy_database(snapshot / name, destination / name)
    if "oauth.sqlite" in files:
        # A rollback snapshot may predate a revocation. Keep registrations and history
        # while requiring a new grant before the restored issuer is reachable.
        with closing(sqlite3.connect(destination / "oauth.sqlite")) as db, db:
            db.execute("DELETE FROM credentials")
    return files


def writers_stopped():
    for unit in (WORKSPACE_UNIT, MCP_UNIT):
        status = subprocess.run(
            ["systemctl", "show", "-p", "ActiveState", "--value", unit],
            capture_output=True, text=True, check=False,
        )
        if status.returncode or status.stdout.strip() not in {"inactive", "failed"}:
            return False
    return True


@contextmanager
def pointer_lock(pointer):
    import fcntl

    lock = pointer.with_name(pointer.name + ".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ReleaseError("A Daylight release switch in progress holds the lock") from None
        yield


def switch(pointer, previous, target, snapshot, *, rollback=False):
    pointer = pointer.parent.resolve() / pointer.name
    releases = pointer.parent / "releases"
    previous, target = previous.resolve(), target.resolve()
    def version_directory(path):
        return path.parent == releases and re.fullmatch(r"[0-9a-f]{40}", path.name) and path.is_dir()

    if not (previous == pointer.parent or version_directory(previous)):
        raise ReleaseError("The previous release must be a version directory or the legacy workspace root")
    if not (version_directory(target) or rollback and target == pointer.parent):
        raise ReleaseError("The target must be a version directory or the legacy workspace root during rollback")
    if target == previous:
        raise ReleaseError("Select a different release")
    receipt = target / ".daylight-prepared"
    if not rollback and (not receipt.is_file() or receipt.read_text(encoding="utf-8").strip() != target.name):
        raise ReleaseError("The target release has no valid preparation receipt")
    verify_snapshot(snapshot)
    with pointer_lock(pointer):
        if not pointer.is_symlink() or pointer.resolve() != previous:
            raise ReleaseError("The current release changed or is not a symlink")
        if not writers_stopped():
            raise ReleaseError("Stop the Daylight writers before switching code")
        with TemporaryDirectory(prefix=".daylight-switch-", dir=pointer.parent) as temporary:
            replacement = Path(temporary) / pointer.name
            replacement.symlink_to(target, target_is_directory=True)
            os.replace(replacement, pointer)
    return {"previous": previous.name, "current": target.name}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser("health")
    probe.add_argument("--web", help="Private workspace loopback origin")
    probe.add_argument("--issuer", help="Public HTTPS OAuth issuer")
    probe.add_argument("--mcp", help="Use this MCP loopback origin before DNS publication")
    probe.add_argument("--write", action="store_true", help="Require write scope to be advertised")
    restore = commands.add_parser("restore-copy", help="Restore isolated copies and invalidate restored OAuth grants")
    restore.add_argument("--backup", required=True, type=Path)
    restore.add_argument("--destination", required=True, type=Path)
    select = commands.add_parser("switch")
    select.add_argument("--current", required=True, type=Path)
    select.add_argument("--expect-current", required=True, type=Path)
    select.add_argument("--release", required=True, type=Path)
    select.add_argument("--backup", required=True, type=Path)
    select.add_argument("--rollback", action="store_true", help="Allow restoring previously running code without a receipt")
    args = parser.parse_args()
    try:
        if args.command == "health":
            result = health(web=args.web, issuer=args.issuer, mcp=args.mcp, write=args.write)
        elif args.command == "restore-copy":
            files = restore_copy(args.backup, args.destination)
            result = {"restored": files, "oauth_reauthorization_required": "oauth.sqlite" in files}
        else:
            result = switch(args.current, args.expect_current, args.release, args.backup, rollback=args.rollback)
    except (OSError, ReleaseError, sqlite3.Error) as error:
        parser.exit(1, f"Daylight release: {error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
