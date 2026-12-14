"""Start and maintain the Compose installation of Daylight."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import re
import secrets
from shutil import copyfile
import sqlite3
from tempfile import mkstemp, TemporaryDirectory

from deploy.collaboration_preflight import backup
from deploy.collaboration_release import ReleaseError, restore_copy

DATA_ROOT = Path("/var/lib/daylight")
TRANSFER_ROOT = DATA_ROOT / ".transfer"
PASSWORD_FILE = DATA_ROOT / ".workspace-password"
NAME = re.compile(r"[a-z][a-z0-9-]{0,47}")


def named(value):
    if not NAME.fullmatch(value):
        raise argparse.ArgumentTypeError("Use 1–48 lowercase letters, numbers or hyphens, beginning with a letter.")
    return value


def selected_slot():
    return named(os.environ.get("DAYLIGHT_DATA_SLOT", "workspace"))


def workspace_password():
    if not PASSWORD_FILE.exists():
        # Publish a complete file in one operation, including during concurrent startup.
        fd, name = mkstemp(dir=DATA_ROOT)
        candidate = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(secrets.token_urlsafe(24))
            try:
                PASSWORD_FILE.hardlink_to(candidate)
            except FileExistsError:
                pass
        finally:
            candidate.unlink()
    return PASSWORD_FILE.read_text(encoding="ascii").strip()


def save_backup(name):
    destination = TRANSFER_ROOT / f"daylight-backup-{name}"
    if destination.exists():
        raise ValueError("This backup name is already in use. Choose a new name.")
    source = DATA_ROOT / selected_slot() / "workspace.sqlite"
    with TemporaryDirectory(dir=TRANSFER_ROOT) as temp:
        staged = Path(temp) / "snapshot"
        backup(source, None, staged)
        staged.rename(destination)
    return destination


def recover(slot):
    destination = DATA_ROOT / slot
    if slot == selected_slot() or destination.exists() or destination.is_symlink():
        raise ValueError("Use a new restore slot. Existing workspaces are preserved.")
    source = TRANSFER_ROOT / f"daylight-import-{slot}"
    expected = {"manifest.json", "workspace.sqlite"}
    if source.is_symlink() or {item.name for item in source.iterdir()} != expected:
        raise ValueError("Unexpected files in workspace backup.")
    with TemporaryDirectory(dir=DATA_ROOT) as temp:
        snapshot = Path(temp) / "snapshot"
        snapshot.mkdir(mode=0o700)
        for name in sorted(expected):
            file = source / name
            if file.is_symlink() or not file.is_file():
                raise ValueError("Unexpected files in workspace backup.")
            copyfile(file, snapshot / name)
        staged = Path(temp) / "workspace"
        files = restore_copy(snapshot, staged)
        if files != ["workspace.sqlite"]:
            raise ValueError("This installation restores workspace-only backups.")
        database = staged / "workspace.sqlite"
        # Old login cookies should not regain access when restoring an earlier snapshot.
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("DELETE FROM sessions")
        owner = DATA_ROOT.stat()
        os.chown(database, owner.st_uid, owner.st_gid)
        os.chown(staged, owner.st_uid, owner.st_gid)
        staged.rename(destination)
    return destination


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    subcommands.add_parser("serve")
    subcommands.add_parser("password")
    subcommands.add_parser("backup").add_argument("name", type=named)
    subcommands.add_parser("restore").add_argument("slot", type=named)
    args = parser.parse_args()
    try:
        if args.action == "serve":
            import uvicorn

            TRANSFER_ROOT.mkdir(mode=0o700, exist_ok=True)
            os.environ["DATA_DIR"] = str(DATA_ROOT / selected_slot())
            os.environ["WORKSPACE_PASSWORD"] = workspace_password()
            uvicorn.run("app.main:app", host="0.0.0.0", port=8765, proxy_headers=False)
        elif args.action == "password":
            print(PASSWORD_FILE.read_text(encoding="ascii").strip())
        elif args.action == "backup":
            print(save_backup(args.name))
        else:
            print(recover(args.slot))
    except (argparse.ArgumentTypeError, OSError, ReleaseError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Daylight: {error}\n")


if __name__ == "__main__":
    main()
