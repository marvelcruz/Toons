"""Copy ToonScripture records and private media from Supabase to an empty Neon target."""

import argparse
import hashlib
import json
import os
import sys
from contextlib import closing
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import TemporaryFile
from unittest.mock import patch

import requests
from botocore.exceptions import ClientError
from dotenv import dotenv_values
from psycopg import sql
from psycopg.types.json import Jsonb

from neon_store import APP_TABLES, pg_connect, pg_value, storage_client


OPTIONAL_TABLES = {
    "style_reference_sources", "ai_usage_events", "episode_metrics", "project_assets",
    "catalog_stories", "catalog_story_people", "catalog_episodes",
}
PRIMARY_KEYS = {
    "catalog_story_people": ("story_id", "catalog_person_id"),
    "project_catalog_links": ("project_id",),
}
RESET_COLUMNS = {"preparation_run_id", "preparation_expires_at"}
FREE_STORAGE_BYTES = 5_000_000_000
FREE_DATABASE_BYTES = 1_000_000_000
PROJECT_TABLES = ("project_catalog_links", "project_assets", "references_library", "episode_metrics")
WORKSPACE_TABLES = {"style_reference_sources", "ai_usage_events"}


def columns(connection, table):
    return [r["column_name"] for r in connection.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position
        """,
        (table,),
    )]


def row_query(table, selected, filter_column=None):
    keys = PRIMARY_KEYS.get(table, ("id",))
    # Older installations can use either UUID or integer IDs for usage events.
    usage_id = sql.SQL("id::text")
    where = (
        sql.SQL(" WHERE {} = ANY(%s)").format(sql.Identifier(filter_column))
        if filter_column else sql.SQL("")
    )
    return sql.SQL("SELECT {} FROM {}{} ORDER BY {}").format(
        sql.SQL(", ").join(
            usage_id + sql.SQL(" AS id") if table == "ai_usage_events" and column == "id"
            else sql.Identifier(column)
            for column in selected
        ),
        sql.Identifier("public", table),
        where,
        usage_id if table == "ai_usage_events" else sql.SQL(", ").join(map(sql.Identifier, keys)),
    )


def table_summary(connection, table, selected, scope, insert_into=None):
    column, identifiers = scope
    ordered_rows = row_query(table, selected, column)
    digest = hashlib.sha256()
    count = 0
    if insert_into is not None:
        insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier("public", table), sql.SQL(", ").join(map(sql.Identifier, selected)),
            sql.SQL(", ").join(sql.Placeholder() for _ in selected),
        )
    with connection.cursor(name=f"toons_copy_{table}") as reader:
        reader.execute(ordered_rows, (list(identifiers),))
        while batch := reader.fetchmany(200):
            for row in batch:
                digest.update(json.dumps(row, default=str, sort_keys=True, separators=(",", ":")).encode())
                digest.update(b"\n")
            count += len(batch)
            if insert_into is not None:
                with insert_into.cursor() as writer:
                    writer.executemany(insert, [
                        tuple(pg_value(column, row[column]) for column in selected) for row in batch
                    ])
    return {"rows": count, "sha256": digest.hexdigest()}


def object_inventory(client, bucket):
    objects = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", ()):
            objects[item["Key"]] = (item["Size"], item["ETag"])
    return objects


def read_object(response, output=None):
    digest = hashlib.sha256()
    size = 0
    with closing(response["Body"]) as body:
        for chunk in iter(lambda: body.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
            if output is not None:
                output.write(chunk)
    return size, digest.hexdigest()


def copy_object(source, target, source_bucket, target_bucket, key, expected):
    with TemporaryFile() as data:
        response = source.get_object(Bucket=source_bucket, Key=key)
        size, digest = read_object(response, data)
        if (size, response.get("ETag")) != expected:
            raise RuntimeError("A source file changed while it was being read. Rerun the migration.")
        try:
            destination = target.get_object(Bucket=target_bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in {"404", "NoSuchKey", "NotFound"}:
                raise
            data.seek(0)
            target.put_object(
                Bucket=target_bucket, Key=key, Body=data, ContentLength=size,
                ContentType=response.get("ContentType") or "application/octet-stream",
            )
            destination = target.get_object(Bucket=target_bucket, Key=key)
        if read_object(destination) != (size, digest):
            raise RuntimeError("An existing or copied Neon file differs from the source.")
        return size, digest


def scoped_rows(source, table, column, identifiers):
    return source.execute(
        sql.SQL("SELECT * FROM {} WHERE {} = ANY(%s)").format(
            sql.Identifier("public", table), sql.Identifier(column),
        ),
        (list(identifiers),),
    )


def selected_scope(source, table_columns, project_ids):
    project_signature = {"id", "story_name", "bible_reference", "target_minutes", "script_json", "scenes_json"}
    if not project_signature.issubset(table_columns.get("projects", ())):
        raise RuntimeError("The source projects table does not match the Toons schema.")
    selected = set(project_ids)
    existing = {row["id"] for row in scoped_rows(source, "projects", "id", selected)}
    if existing != selected:
        raise RuntimeError("One or more verified Toons project IDs are missing from the source.")
    scope = {"projects": ("id", selected)}
    scope.update({table: ("project_id", selected) for table in PROJECT_TABLES if table in table_columns})
    links = list(scoped_rows(source, "project_catalog_links", "project_id", selected))
    def linked_ids(rows, column):
        return {row[column] for row in rows if row.get(column)}

    episodes = linked_ids(links, "catalog_episode_id")
    stories = linked_ids(links, "catalog_story_id")
    people = linked_ids(links, "catalog_person_id")
    if "catalog_episodes" in table_columns:
        scope["catalog_episodes"] = ("id", episodes)
        stories |= linked_ids(scoped_rows(source, "catalog_episodes", "id", episodes), "story_id")
    if "catalog_story_people" in table_columns:
        scope["catalog_story_people"] = ("story_id", stories)
        people |= linked_ids(scoped_rows(source, "catalog_story_people", "story_id", stories), "catalog_person_id")
    if "catalog_stories" in table_columns:
        scope["catalog_stories"] = ("id", stories)
    scope["catalog_people"] = ("id", people)
    scope["catalog_series"] = ("id", linked_ids(links, "catalog_series_id"))
    return scope


def referenced_paths(source, scope):
    by_project = set()
    if "project_assets" in scope:
        by_project.update((row["project_id"], row["storage_path"]) for row in scoped_rows(
            source, "project_assets", *scope["project_assets"],
        ))
    for row in scoped_rows(source, "references_library", *scope["references_library"]):
        by_project.add((row["project_id"], row["image_path"]))
        metadata = row["metadata_json"]
        if isinstance(metadata, dict) and isinstance(metadata.get("reference_images"), list):
            by_project.update(
                (row["project_id"], path) for path in metadata["reference_images"] if isinstance(path, str)
            )
    paths = set()
    for project_id, path in by_project:
        if not path:
            continue
        first, separator, remainder = path.partition("/")
        if first != project_id or not separator or not remainder or any(
            part in {"", ".", ".."} for part in remainder.split("/")
        ) or "\\" in path:
            raise RuntimeError("A file reference does not match its Toons project folder.")
        paths.add(path)
    return paths


def scoped_inventory(inventory, paths):
    if paths.difference(inventory):
        raise RuntimeError("One or more verified Toons files are absent from the source bucket.")
    return {key: inventory[key] for key in paths}


def storage_signing_clock():
    """Use the verified Neon endpoint's UTC time for this migration process."""
    endpoint = os.environ["TOONS_NEON_S3_ENDPOINT"]
    if not endpoint.startswith("https://"):
        raise ValueError("The storage clock requires an HTTPS endpoint.")
    response = requests.head(endpoint, allow_redirects=False, timeout=10)
    server_now = parsedate_to_datetime(response.headers["Date"])
    offset = server_now - datetime.now(timezone.utc)

    def current_datetime(remove_tzinfo=True):
        adjusted = datetime.now(timezone.utc) + offset
        return adjusted.replace(tzinfo=None) if remove_tzinfo else adjusted

    return patch("botocore.auth.get_current_datetime", current_datetime)


def migrate(*, dry_run, project_ids):
    source_dsn = os.environ["TOONS_SOURCE_DATABASE_URL"]
    destination_dsn = os.environ["TOONS_NEON_MIGRATION_DATABASE_URL"]
    if source_dsn == destination_dsn:
        raise RuntimeError("The source and destination must be separate databases.")
    source_bucket = os.getenv("TOONS_SOURCE_S3_BUCKET", "toonscripture-assets")
    target_bucket = os.environ["TOONS_NEON_S3_BUCKET"]
    source_storage = storage_client("TOONS_SOURCE_S3")
    target_storage = storage_client()
    source_endpoint = source_storage.meta.endpoint_url
    target_endpoint = target_storage.meta.endpoint_url
    if source_endpoint.rstrip("/") == target_endpoint.rstrip("/"):
        raise RuntimeError("The source and destination must use separate storage endpoints.")

    with (
        pg_connect(source_dsn, certificate=os.getenv("TOONS_SOURCE_DATABASE_CA_FILE")) as source,
        pg_connect(destination_dsn) as destination,
    ):
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        source.execute("SET LOCAL TIME ZONE 'UTC'")
        destination.execute("SET LOCAL TIME ZONE 'UTC'")
        table_columns = {}
        for table in APP_TABLES:
            if table in WORKSPACE_TABLES:
                continue
            available = columns(source, table)
            if not available and table in OPTIONAL_TABLES:
                continue
            if not available:
                raise RuntimeError(f"Expected table {table} is missing from the source.")
            table_columns[table] = [c for c in available if c not in RESET_COLUMNS]

        scope = selected_scope(source, table_columns, project_ids)
        source_keys = object_inventory(source_storage, source_bucket)
        inventory = scoped_inventory(source_keys, referenced_paths(source, scope))
        bytes_total = sum(size for size, _ in inventory.values())
        if bytes_total > FREE_STORAGE_BYTES:
            raise RuntimeError("The source files exceed the Neon Free storage allowance.")
        print(f"Verified scope: {len(scope['projects'][1])} projects, {len(inventory)} files, {bytes_total:,} bytes.")
        print(f"Files outside the selected scope: {len(source_keys) - len(inventory)}.")

        if dry_run:
            target_storage.head_bucket(Bucket=target_bucket)
            for table, selected in table_columns.items():
                count = table_summary(source, table, selected, scope[table])["rows"]
                print(f"{table}: {count} rows")
            return

        schema_path = Path(__file__).with_name("neon_schema.sql")
        destination.execute("SELECT pg_advisory_xact_lock(788260710)")
        destination.execute(schema_path.read_text(encoding="utf-8"))
        if destination.execute("SELECT 1 FROM toons_private.migration_check").fetchone():
            raise RuntimeError("This target already has a verified migration.")

        for table in APP_TABLES:
            if destination.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(
                sql.Identifier("public", table)
            )).fetchone():
                raise RuntimeError(f"The Neon target is not empty ({table}).")
        for table, selected in table_columns.items():
            if set(selected).difference(columns(destination, table)):
                raise RuntimeError(f"The Neon schema does not yet cover all columns in {table}.")
        if object_inventory(target_storage, target_bucket).keys() - inventory.keys():
            raise RuntimeError("The destination bucket has files outside this migration.")

        summaries = {}
        for table, selected in table_columns.items():
            summary = table_summary(source, table, selected, scope[table], insert_into=destination)
            if table_summary(destination, table, selected, scope[table]) != summary:
                raise RuntimeError(f"Row verification failed for {table}.")
            if "id" in selected:
                sequence = destination.execute(
                    "SELECT pg_get_serial_sequence(%s, 'id') AS name", (f"public.{table}",)
                ).fetchone()["name"]
                if sequence and summary["rows"]:
                    largest = destination.execute(sql.SQL("SELECT max(id) AS last FROM {}").format(
                        sql.Identifier("public", table)
                    )).fetchone()["last"]
                    destination.execute("SELECT setval(%s::regclass, %s)", (sequence, largest))
            summaries[table] = summary
            print(f"{table}: verified {summary['rows']} rows")

        if destination.execute("SELECT pg_database_size(current_database()) AS size").fetchone()["size"] > FREE_DATABASE_BYTES:
            raise RuntimeError("The copied database exceeds the Neon Free storage allowance.")
        file_digest = hashlib.sha256()
        for index, (key, expected) in enumerate(sorted(inventory.items()), 1):
            size, digest = copy_object(source_storage, target_storage, source_bucket, target_bucket, key, expected)
            file_digest.update(json.dumps([key, size, digest], ensure_ascii=False).encode())
            if index % 25 == 0 or index == len(inventory):
                print(f"Verified {index}/{len(inventory)} files.")

        # Use a new source snapshot to detect edits made during the copy.
        source.rollback()
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        source.execute("SET LOCAL TIME ZONE 'UTC'")
        if selected_scope(source, table_columns, project_ids) != scope:
            raise RuntimeError("The selected Toons relationships changed during the migration.")
        if scoped_inventory(object_inventory(source_storage, source_bucket), referenced_paths(source, scope)) != inventory:
            raise RuntimeError("The source file inventory changed during the migration. Rerun while Toons is idle.")
        for table, selected in table_columns.items():
            if table_summary(source, table, selected, scope[table]) != summaries[table]:
                raise RuntimeError(f"The source table {table} changed during the migration. Rerun while Toons is idle.")

        manifest = {
            "tables": summaries, "file_count": len(inventory), "file_bytes": bytes_total,
            "file_inventory_sha256": file_digest.hexdigest(),
        }
        destination.execute(
            "INSERT INTO toons_private.migration_check (id, verified, manifest) VALUES (1, true, %s)",
            (Jsonb(manifest),),
        )
    print("Verification complete. The Neon copy is ready for a staged sign-in check.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Check source data and destination access without writes.")
    parser.add_argument("--project-id", required=True, action="append", help="A verified Toons project ID. Repeat for each project.")
    parser.add_argument("--env-file", type=Path, help="Read migration credentials from a private dotenv file.")
    parser.add_argument("--use-storage-clock", action="store_true", help="Sign uploads using Neon time when the local clock is incorrect.")
    args = parser.parse_args()
    try:
        if args.env_file:
            if not args.env_file.is_file():
                raise RuntimeError("The migration credentials file was not found.")
            for key, value in dotenv_values(args.env_file, interpolate=False).items():
                if value is not None and key.startswith(("TOONS_SOURCE_", "TOONS_NEON_")):
                    os.environ.setdefault(key, value)
        if args.use_storage_clock:
            with storage_signing_clock():
                migrate(dry_run=args.dry_run, project_ids=args.project_id)
        else:
            migrate(dry_run=args.dry_run, project_ids=args.project_id)
    except KeyError as exc:
        print(f"Missing migration setting: {exc.args[0]}", file=sys.stderr)
        raise SystemExit(1)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print(f"Migration stopped ({type(exc).__name__}). Verify connectivity and credentials securely.", file=sys.stderr)
        raise SystemExit(1)
