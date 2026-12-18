"""Server-side Postgres and private object storage for the Neon workspace."""

import os
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

import certifi
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


APP_TABLES = (
    "projects", "catalog_people", "catalog_series", "catalog_stories",
    "catalog_story_people", "catalog_episodes", "project_catalog_links",
    "references_library", "project_assets", "episode_metrics",
    "style_reference_sources", "ai_usage_events",
)


def pg_connect(dsn, *, certificate=None):
    return psycopg.connect(
        dsn, sslmode="verify-full", sslrootcert=certificate or certifi.where(), connect_timeout=12,
        row_factory=dict_row,
    )


def storage_client(prefix="TOONS_NEON_S3"):
    import boto3
    from botocore.config import Config

    endpoint = os.environ[f"{prefix}_ENDPOINT"]
    if not endpoint.startswith("https://"):
        raise ValueError("Object storage requires an HTTPS endpoint.")
    return boto3.client(
        "s3", endpoint_url=endpoint, region_name=os.environ[f"{prefix}_REGION"],
        aws_access_key_id=os.environ[f"{prefix}_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ[f"{prefix}_SECRET_ACCESS_KEY"],
        config=Config(
            signature_version="s3v4", s3={"addressing_style": "path"},
            connect_timeout=8, read_timeout=40, retries={"max_attempts": 2},
            request_checksum_calculation="when_required", response_checksum_validation="when_required",
        ),
    )


def pg_value(column, value):
    return Jsonb(value) if column.endswith("_json") and value is not None else value


def _api_row(row):
    return {
        key: (
            value.isoformat() if isinstance(value, (date, datetime))
            else str(value) if isinstance(value, UUID) else value
        )
        for key, value in row.items()
    }


@dataclass
class Result:
    data: list[dict]


class Query:
    """Support the query operations shared by the two workspace stores."""

    def __init__(self, workspace, table):
        if table not in APP_TABLES:
            raise ValueError("Unknown ToonScripture table.")
        self.workspace = workspace
        self.table = sql.Identifier("public", table)
        self.columns = sql.SQL("*")
        self.action = "select"
        self.rows = ()
        self.conflict = ()
        self.filters = []
        self.params = []
        self.ordering = None
        self.maximum = None

    def select(self, columns):
        self.columns = sql.SQL("*") if columns == "*" else sql.SQL(", ").join(
            sql.Identifier(column.strip()) for column in columns.split(",")
        )
        return self

    def _filter(self, column, operator, value):
        self.filters.append(sql.SQL("{} " + operator + " %s").format(sql.Identifier(column)))
        self.params.append(value)
        return self

    def eq(self, column, value):
        return self._filter(column, "=", value)

    def neq(self, column, value):
        return self._filter(column, "<>", value)

    def gte(self, column, value):
        return self._filter(column, ">=", value)

    def in_(self, column, values):
        self.filters.append(sql.SQL("{} = ANY(%s)").format(sql.Identifier(column)))
        self.params.append(list(values))
        return self

    def search_text(self, columns, text):
        literal = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        likes = sql.SQL(" OR ").join(sql.SQL("{} ILIKE %s").format(sql.Identifier(column)) for column in columns)
        self.filters.append(sql.SQL("({})").format(likes))
        self.params.extend([f"%{literal}%"] * len(columns))
        return self

    def order(self, column, desc=False):
        self.ordering = sql.SQL("{} {}").format(sql.Identifier(column), sql.SQL("DESC" if desc else "ASC"))
        return self

    def limit(self, maximum):
        self.maximum = maximum
        return self

    def _write(self, action, rows):
        self.action = action
        self.rows = (rows,) if isinstance(rows, dict) else rows
        return self

    def insert(self, rows):
        return self._write("insert", rows)

    def upsert(self, rows, *, on_conflict):
        self.conflict = tuple(column.strip() for column in on_conflict.split(","))
        return self._write("insert", rows)

    def update(self, row):
        return self._write("update", row)

    def delete(self):
        self.action = "delete"
        return self

    def execute(self):
        where = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(self.filters) if self.filters else sql.SQL("")
        if self.action == "select":
            query = sql.SQL("SELECT {} FROM {}").format(self.columns, self.table) + where
            params = list(self.params)
            if self.ordering is not None:
                query += sql.SQL(" ORDER BY ") + self.ordering
            if self.maximum is not None:
                query += sql.SQL(" LIMIT %s")
                params.append(self.maximum)
        elif self.action == "insert":
            if not self.rows:
                return Result([])
            columns = tuple(dict.fromkeys(column for row in self.rows for column in row))
            placeholders = sql.SQL("({})").format(sql.SQL(", ").join(sql.Placeholder() for _ in columns))
            query = sql.SQL("INSERT INTO {} ({}) VALUES {}").format(
                self.table, sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(placeholders for _ in self.rows),
            )
            if self.conflict:
                keys = sql.SQL(", ").join(map(sql.Identifier, self.conflict))
                updates = [column for column in columns if column not in self.conflict]
                query += sql.SQL(" ON CONFLICT ({}) ").format(keys)
                if updates:
                    query += sql.SQL("DO UPDATE SET {}").format(sql.SQL(", ").join(
                        sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(column), sql.Identifier(column))
                        for column in updates
                    ))
                else:
                    query += sql.SQL("DO NOTHING")
            params = [pg_value(column, row.get(column)) for row in self.rows for column in columns]
        else:
            if not self.filters:
                raise ValueError("Workspace changes require a record filter.")
            if self.action == "update":
                row = self.rows[0]
                assignments = sql.SQL(", ").join(
                    sql.SQL("{} = %s").format(sql.Identifier(column)) for column in row
                )
                query = sql.SQL("UPDATE {} SET {}").format(self.table, assignments) + where
                params = [pg_value(column, value) for column, value in row.items()] + self.params
            else:
                query = sql.SQL("DELETE FROM {}").format(self.table) + where
                params = self.params
        if self.action != "select":
            query += sql.SQL(" RETURNING *")
        return Result(self.workspace.query(query, params))


class NeonWorkspace:
    def __init__(self):
        self.dsn = os.environ["TOONS_NEON_DATABASE_URL"]

    def query(self, statement, params=()):
        with pg_connect(self.dsn) as connection:
            connection.execute("SET LOCAL statement_timeout = '15s'")
            rows = connection.execute(statement, params).fetchall()
        return [_api_row(row) for row in rows]

    def table(self, table):
        return Query(self, table)

    @property
    def storage(self):
        return ObjectStorage()

    def migration_ready(self):
        return bool(self.query("SELECT 1 FROM toons_private.migration_check WHERE verified"))

    def consume_ai_request(self, subject):
        return bool(self.query(
            """
            INSERT INTO toons_private.ai_request_budgets as budget (user_id, utc_day, requests)
            VALUES (%s, timezone('UTC', now())::date, 1)
            ON CONFLICT (user_id, utc_day) DO UPDATE SET requests = budget.requests + 1
            WHERE budget.requests < 250 RETURNING 1
            """,
            (subject,),
        ))

    def claim_episode(self, project_id, run_id, expires_at, now):
        return bool(self.query(
            """
            UPDATE public.projects SET preparation_run_id = %s, preparation_expires_at = %s
            WHERE id = %s AND status IS DISTINCT FROM 'archived'
              AND (preparation_expires_at IS NULL OR preparation_expires_at < %s)
            RETURNING 1
            """,
            (run_id, expires_at, project_id, now),
        ))


class ObjectStorage:
    def __init__(self):
        self.client = storage_client()
        self.bucket = os.environ["TOONS_NEON_S3_BUCKET"]

    def from_(self, bucket):
        if bucket != "toonscripture-assets":
            raise ValueError("Unknown ToonScripture asset bucket.")
        return self

    def upload(self, path, file, file_options):
        return self.client.put_object(
            Bucket=self.bucket, Key=path, Body=file, ContentType=file_options["content-type"],
        )

    def download(self, path, *, max_bytes=None):
        body = self.client.get_object(Bucket=self.bucket, Key=path)["Body"]
        try:
            if max_bytes is not None:
                return body.read(max_bytes + 1)
            return body.read()
        finally:
            body.close()

    def create_signed_url(self, path, expires_in):
        return {"signed_url": self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": path}, ExpiresIn=expires_in,
        )}
