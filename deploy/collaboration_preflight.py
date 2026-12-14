"""Operator-only backup and migration rehearsal. No networking or deployment.

Stop both writers before creating a matched workspace and OAuth snapshot.
Use --workspace-only for an online snapshot when no production OAuth exists.
Destination directories must not exist.
Never upload these backups: they contain private workspace and OAuth state.
"""
import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def private_create(path):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    os.close(fd)


def readonly(path):
    path=Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Expected an existing SQLite file")
    return sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=15)


def integrity(db):
    if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
        raise RuntimeError("SQLite integrity check failed")


def copy_database(source,destination):
    private_create(destination)
    with closing(readonly(source)) as original, closing(sqlite3.connect(destination)) as copy:
        integrity(original)
        original.backup(copy)
        integrity(copy)
        copy.commit()


def write_manifest(path,data):
    private_create(path)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def backup(workspace,oauth,destination):
    workspace=Path(workspace).resolve(strict=True)
    sources = {"workspace.sqlite": workspace}
    if oauth is not None:
        oauth=Path(oauth).resolve(strict=True)
        if workspace==oauth:
            raise ValueError("Workspace and OAuth databases must be separate")
        sources["oauth.sqlite"] = oauth
    destination=Path(destination).resolve()
    destination.mkdir(mode=0o700,exist_ok=False)
    for name,source in sources.items():
        copy_database(source,destination/name)
    manifest={"created_at":datetime.now(timezone.utc).isoformat(),
              "files":{name:digest(destination/name) for name in sources},
              "oauth":"included" if oauth is not None else "not_configured",
              "warning":"Private backup. Keep offline and do not upload to GitHub."}
    write_manifest(destination/"manifest.json",manifest)
    return manifest


def quoted(column):
    return '"'+column.replace('"','""')+'"'


def rows_digest(db,table,columns):
    values=hashlib.sha256()
    count=0
    projection=','.join(quoted(c) for c in columns)
    for row in db.execute(f"SELECT {projection} FROM {quoted(table)} ORDER BY {projection}"):
        values.update(repr(tuple(row)).encode("utf-8"))
        values.update(b"\n")
        count+=1
    return count,values.hexdigest()


def rehearse(source,destination):
    source=Path(source).resolve(strict=True)
    destination=Path(destination).resolve()
    destination.mkdir(mode=0o700,exist_ok=False)
    copy_database(source,destination/"workspace.sqlite")
    with closing(readonly(source)) as original:
        tables=[row[0] for row in original.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name"
        )]
        baseline={}
        for table in tables:
            columns=[row[1] for row in original.execute(f"PRAGMA table_info({quoted(table)})")]
            baseline[table]=(columns,rows_digest(original,table,columns))
    from app.storage import init_db, connection
    from app.studio import init_studio
    from app.studio_agent import init_studio_agent
    from app.project_mcp import init_project_mcp
    from app.collaboration_routes import initialize
    init_db(str(destination))
    with connection() as db:
        init_studio(db)
        init_studio_agent(db)
        init_project_mcp(db)
        initialize(db)
        unchanged={}
        for table,(cols,expected) in baseline.items():
            actual=rows_digest(db,table,cols)
            if actual!=expected:
                raise RuntimeError("Existing rows changed in "+table+"; do not promote this copy")
            unchanged[table]=actual[0]
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Foreign key integrity check failed")
    with closing(readonly(destination/"workspace.sqlite")) as db:
        integrity(db)
    result={"state":"rehearsed","preserved_row_counts":unchanged,
            "warning":"Only a disposable copy was migrated. Production and OAuth state were not changed."}
    write_manifest(destination/"rehearsal.json",result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    b=sub.add_parser("backup")
    b.add_argument("--workspace",required=True)
    source_mode=b.add_mutually_exclusive_group(required=True)
    source_mode.add_argument("--oauth",help="Existing production OAuth SQLite path")
    source_mode.add_argument("--workspace-only",action="store_true",
                             help="Select only if no production OAuth database exists")
    b.add_argument("--destination",required=True)
    r=sub.add_parser("rehearse")
    r.add_argument("--workspace-backup",required=True)
    r.add_argument("--destination",required=True)
    args=parser.parse_args()
    result=(backup(args.workspace,args.oauth,args.destination) if args.command=="backup"
            else rehearse(args.workspace_backup,args.destination))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
