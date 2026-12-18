import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.xml import DEFUSEDXML

DB_PATH = Path(__file__).with_name("toonscripture.db")
MAX_CATALOG_UPLOAD_MB = 10
MAX_CATALOG_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_CATALOG_ZIP_ENTRIES = 512
MAX_CATALOG_ROWS = 10_000
MAX_CATALOG_COLUMNS = 100

# Publishable credentials are intentionally safe to ship in app code.
# RLS + Supabase Auth protect the actual data.
SUPABASE_URL = os.getenv(
    "SUPABASE_URL",
    "https://wuiedibvewelsrrupeyh.supabase.co",
)
SUPABASE_PUBLISHABLE_KEY = os.getenv(
    "SUPABASE_PUBLISHABLE_KEY",
    "sb_publishable_AcgklpwumKyD20fOPixgZg_yiFTG6kn",
)


def using_supabase():
    return bool(SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY)


def using_neon():
    return os.getenv("TOONS_BACKEND") == "neon"


def using_cloud_database():
    return using_neon() or using_supabase()


_ADMIN_CLIENT = "_toonscripture_admin_client"


def _cloud_client():
    from supabase import create_client
    from supabase.client import ClientOptions

    return create_client(
        SUPABASE_URL,
        SUPABASE_PUBLISHABLE_KEY,
        options=ClientOptions(
            auto_refresh_token=False,
            postgrest_client_timeout=12,
            storage_client_timeout=30,
            schema="public",
        ),
    )


def _require_admin(client):
    response = client.auth.get_user()
    user = response.user if response else None
    if not user:
        raise PermissionError("Sign in to open the workspace.")
    membership = (
        client.table("admin_users").select("user_id")
        .eq("user_id", user.id).limit(1).execute()
    )
    if not membership.data:
        raise PermissionError("This account is not approved for ToonScripture.")
    return user


def auth_sign_in(email, password):
    import streamlit as st

    client = _cloud_client()
    client.auth.sign_in_with_password({"email": email.strip(), "password": password})
    try:
        user = _require_admin(client)
    except Exception:
        _sign_out_client(client)
        raise
    st.session_state[_ADMIN_CLIENT] = client
    return user


def auth_current_admin():
    import streamlit as st

    client = st.session_state.get(_ADMIN_CLIENT)
    if client is None:
        return None
    # The SDK keeps its session in this browser session's client and refreshes
    # it on demand. Rediscover membership on every app rerun.
    if not client.auth.get_session():
        raise PermissionError("Your session expired.")
    return _require_admin(client)


def _sign_out_client(client):
    try:
        client.auth.sign_out({"scope": "local"})
    except Exception:
        pass


def auth_sign_out():
    import streamlit as st

    client = st.session_state.get(_ADMIN_CLIENT)
    st.session_state.clear()
    if client is not None:
        _sign_out_client(client)


def _client():
    import streamlit as st

    if using_neon():
        from google_auth import google_admin_subject
        from neon_store import NeonWorkspace

        if not google_admin_subject(st.user):
            raise PermissionError("Approved Google sign-in is required.")
        return NeonWorkspace()

    client = st.session_state.get(_ADMIN_CLIENT)
    if client is None or not client.auth.get_session():
        raise PermissionError("Sign in to open the workspace.")
    return client


def consume_ai_request():
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    # Standalone Python callers use their own provider credentials.
    if get_script_run_ctx(suppress_warning=True) is None:
        return
    try:
        client = _client()
        if using_neon():
            import streamlit as st
            from google_auth import google_admin_subject

            subject = google_admin_subject(st.user)
            allowed = bool(subject and client.consume_ai_request(subject))
        else:
            allowed = client.rpc("consume_ai_request").execute().data
    except Exception as exc:
        raise RuntimeError("AI request authorization is temporarily unavailable.") from exc
    if allowed is not True:
        raise RuntimeError("Your daily ToonScripture AI request allowance has been used.")


def claim_episode_preparation(project_id):
    run_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=30)
    if using_neon():
        if _client().claim_episode(project_id, run_id, expires_at, now):
            return run_id
        raise RuntimeError("This episode is archived, missing, or already being prepared.")
    response = (
        _client().table("projects").update({
            "preparation_run_id": run_id,
            "preparation_expires_at": expires_at.isoformat(),
        })
        .eq("id", project_id)
        .neq("status", "archived")
        .or_(f"preparation_expires_at.is.null,preparation_expires_at.lt.{now.isoformat()}")
        .execute()
    )
    if not response.data:
        raise RuntimeError("This episode is archived, missing, or already being prepared.")
    return run_id


def release_episode_preparation(project_id, run_id):
    (
        _client().table("projects")
        .update({"preparation_run_id": None, "preparation_expires_at": None})
        .eq("id", project_id)
        .eq("preparation_run_id", run_id)
        .execute()
    )


# -------------------------------------------------------------------
# LOCAL SQLITE FALLBACK
# -------------------------------------------------------------------

def _local_connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _local_init_db():
    con = _local_connect()
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects(
            id TEXT PRIMARY KEY,
            story_name TEXT NOT NULL,
            bible_reference TEXT,
            target_minutes REAL DEFAULT 6,
            format TEXT DEFAULT 'long_form',
            status TEXT DEFAULT 'idea',
            treatment_json TEXT,
            style_brief_json TEXT,
            writer_room_json TEXT,
            script_json TEXT,
            critique_json TEXT,
            character_bible_json TEXT,
            scenes_json TEXT,
            package_json TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS catalog_people(
            id TEXT PRIMARY KEY,
            source_sheet TEXT,
            source_position INTEGER,
            testament TEXT,
            book TEXT,
            name TEXT NOT NULL,
            entity_type TEXT,
            named_status TEXT,
            bible_references TEXT,
            story_role TEXT,
            priority TEXT,
            cinematic_score REAL,
            youtube_hook TEXT,
            reference_asset_need TEXT,
            primary_environment TEXT,
            canon TEXT,
            playlist_series TEXT,
            notes TEXT,
            source_url TEXT,
            production_status TEXT DEFAULT 'not_started',
            completed_at TEXT,
            imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS catalog_series(
            id TEXT PRIMARY KEY,
            rank INTEGER,
            series_name TEXT UNIQUE NOT NULL,
            series_type TEXT,
            core_concept TEXT,
            best_starter_episodes TEXT,
            youtube_reason TEXT,
            recommended_scene_count TEXT,
            recommended_runtime TEXT,
            priority TEXT,
            status TEXT,
            source_notes TEXT,
            imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS project_catalog_links(
            project_id TEXT PRIMARY KEY,
            catalog_person_id TEXT,
            catalog_series_id TEXT,
            episode_title TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS references_library(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id TEXT NOT NULL,
            reference_type TEXT NOT NULL,
            name TEXT NOT NULL,
            status TEXT DEFAULT 'not_approved',
            master_prompt TEXT,
            identity_lock TEXT,
            negative_lock TEXT,
            image_path TEXT,
            metadata_json TEXT,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(project_id, reference_type, name)
        );
        """
    )
    existing_project_columns = {
        row["name"]
        for row in con.execute("PRAGMA table_info(projects)").fetchall()
    }
    if "writer_room_json" not in existing_project_columns:
        con.execute(
            "ALTER TABLE projects ADD COLUMN writer_room_json TEXT"
        )
    if "style_brief_json" not in existing_project_columns:
        con.execute(
            "ALTER TABLE projects ADD COLUMN style_brief_json TEXT"
        )

    con.commit()
    con.close()


def init_db():
    if using_neon():
        if not _client().migration_ready():
            raise RuntimeError("The Neon data import has not been verified.")
        return
    if using_supabase():
        return
    _local_init_db()


def _local_row(row):
    return dict(row) if row else None


# -------------------------------------------------------------------
# PROJECTS
# -------------------------------------------------------------------

def list_projects():
    if using_cloud_database():
        result = (
            _client()
            .table("projects")
            .select("*")
            .order("created_at", desc=True)
            .execute()
        )
        return result.data or []

    con = _local_connect()
    rows = [
        dict(r)
        for r in con.execute(
            "SELECT * FROM projects ORDER BY created_at DESC"
        )
    ]
    con.close()
    return rows


def get_project(project_id):
    if not project_id:
        return None

    if using_cloud_database():
        result = (
            _client()
            .table("projects")
            .select("*")
            .eq("id", project_id)
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None

    con = _local_connect()
    row = con.execute(
        "SELECT * FROM projects WHERE id=?",
        (project_id,),
    ).fetchone()
    con.close()
    return _local_row(row)


def set_project_status(project_id, status):
    """Set an episode-level workspace status such as archived or idea."""
    if using_cloud_database():
        (
            _client()
            .table("projects")
            .update({"status": status})
            .eq("id", project_id)
            .execute()
        )
        return

    con = _local_connect()
    con.execute(
        """
        UPDATE projects
        SET status=?, updated_at=CURRENT_TIMESTAMP
        WHERE id=?
        """,
        (status, project_id),
    )
    con.commit()
    con.close()


def inferred_project_status(project):
    """Return the most advanced workflow status represented by saved project data."""
    if not project:
        return "idea"
    if project.get("package_json"):
        return "package_ready"
    if project.get("scenes_json"):
        return "scenes_ready"
    if project.get("character_bible_json"):
        return "visual_bible_ready"
    if project.get("critique_json"):
        return "retention_ready"
    if project.get("script_json"):
        return "script_ready"
    if project.get("treatment_json"):
        return "treatment_ready"
    return "idea"


def create_project(
    story_name,
    bible_reference="",
    target_minutes=6.0,
    fmt="long_form",
):
    project_id = str(uuid.uuid4())[:8]

    payload = {
        "id": project_id,
        "story_name": story_name.strip(),
        "bible_reference": bible_reference.strip(),
        "target_minutes": float(target_minutes),
        "format": fmt,
        "status": "idea",
    }

    if using_cloud_database():
        _client().table("projects").insert(payload).execute()
        return project_id

    con = _local_connect()
    con.execute(
        """
        INSERT INTO projects(
            id, story_name, bible_reference, target_minutes, format
        )
        VALUES(?,?,?,?,?)
        """,
        (
            project_id,
            payload["story_name"],
            payload["bible_reference"],
            payload["target_minutes"],
            payload["format"],
        ),
    )
    con.commit()
    con.close()
    return project_id


def save_json(project_id, field, value, status=None):
    allowed = {
        "treatment_json",
        "style_brief_json",
        "writer_room_json",
        "script_json",
        "critique_json",
        "character_bible_json",
        "scenes_json",
        "package_json",
    }

    if field not in allowed:
        raise ValueError(field)

    if using_cloud_database():
        payload = {
            field: value,
        }
        if status:
            payload["status"] = status

        (
            _client()
            .table("projects")
            .update(payload)
            .eq("id", project_id)
            .execute()
        )
        return

    con = _local_connect()
    if status:
        con.execute(
            f"""
            UPDATE projects
            SET {field}=?, status=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (json.dumps(value), status, project_id),
        )
    else:
        con.execute(
            f"""
            UPDATE projects
            SET {field}=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (json.dumps(value), project_id),
        )

    con.commit()
    con.close()


def load_private_style_corpus():
    """Prefer the approved private corpus; fall back to packaged excerpts.

    Supabase RLS restricts full transcript access to authorized admins.
    """
    if not using_cloud_database():
        return None
    try:
        response = (
            _client()
            .table("style_reference_sources")
            .select("source_text,source_name,updated_at")
            .eq("id", 1)
            .eq("complete", True)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None
    except Exception:
        return None


def save_private_style_corpus(file_name, source_text):
    """Store user-supplied reference material privately, never in public GitHub."""
    if not using_cloud_database():
        raise RuntimeError("Private reference storage requires the connected database.")
    source_text = str(source_text or "")
    if not source_text.strip() or len(source_text) > 3_000_000:
        raise ValueError("The uploaded transcript collection must be nonempty and under 3 MB.")
    return (
        _client().table("style_reference_sources").upsert(
            {
                "id": 1,
                "source_name": str(file_name or "Uploaded transcripts")[:160],
                "source_text": source_text,
                "complete": True,
                "source_sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
            }, on_conflict="id"
        ).execute()
    )


def load_json(project, field, default=None):
    if not project:
        return default

    raw = project.get(field)

    if raw in (None, ""):
        return default

    if isinstance(raw, (dict, list)):
        return raw

    try:
        return json.loads(raw)
    except Exception:
        return default


# -------------------------------------------------------------------
# EPISODE PERFORMANCE
# -------------------------------------------------------------------

def save_episode_metrics(
    project_id,
    views=None,
    impressions=None,
    ctr=None,
    average_view_duration_seconds=None,
    average_percentage_viewed=None,
    subscribers_gained=None,
    notes=None,
):
    if not using_cloud_database():
        return None

    payload = {
        "project_id": project_id,
        "views": views,
        "impressions": impressions,
        "ctr": ctr,
        "average_view_duration_seconds": average_view_duration_seconds,
        "average_percentage_viewed": average_percentage_viewed,
        "subscribers_gained": subscribers_gained,
        "notes": notes,
    }

    result = (
        _client()
        .table("episode_metrics")
        .insert(payload)
        .execute()
    )
    return result.data[0] if result.data else payload


def list_episode_metrics(project_id):
    if not using_cloud_database():
        return []

    result = (
        _client()
        .table("episode_metrics")
        .select("*")
        .eq("project_id", project_id)
        .order("recorded_at", desc=True)
        .execute()
    )
    return result.data or []


def channel_performance_learning(limit=100):
    """
    Build a lightweight channel-learning summary from saved YouTube metrics.

    This is deterministic and uses no AI credits. It deliberately becomes
    more confident only as more distinct episodes collect performance data.
    """
    if not using_cloud_database():
        return {
            "episode_count": 0,
            "confidence": "no_data",
            "lessons": [],
            "episodes": [],
        }

    metrics = (
        _client()
        .table("episode_metrics")
        .select("*")
        .order("recorded_at", desc=True)
        .limit(limit)
        .execute()
        .data
        or []
    )

    if not metrics:
        return {
            "episode_count": 0,
            "confidence": "no_data",
            "lessons": [],
            "episodes": [],
        }

    # Use the latest saved snapshot per project so repeatedly updating one
    # episode does not make it count as several different videos.
    latest_by_project = {}
    for row in metrics:
        pid = row.get("project_id")
        if pid and pid not in latest_by_project:
            latest_by_project[pid] = row

    project_ids = list(latest_by_project)
    projects = (
        _client()
        .table("projects")
        .select("id,story_name,target_minutes")
        .in_("id", project_ids)
        .execute()
        .data
        or []
    )
    project_map = {row.get("id"): row for row in projects}

    episodes = []
    for pid, row in latest_by_project.items():
        project = project_map.get(pid, {})
        item = {
            "project_id": pid,
            "story_name": project.get("story_name") or "Untitled",
            "target_minutes": project.get("target_minutes"),
            "views": row.get("views"),
            "impressions": row.get("impressions"),
            "ctr": row.get("ctr"),
            "average_view_duration_seconds": row.get(
                "average_view_duration_seconds"
            ),
            "average_percentage_viewed": row.get(
                "average_percentage_viewed"
            ),
            "subscribers_gained": row.get("subscribers_gained"),
            "notes": row.get("notes"),
            "recorded_at": row.get("recorded_at"),
        }
        episodes.append(item)

    count = len(episodes)

    def _nums(field):
        values = []
        for item in episodes:
            value = item.get(field)
            try:
                value = float(value)
            except Exception:
                continue
            if value > 0:
                values.append(value)
        return values

    ctr_values = _nums("ctr")
    apv_values = _nums("average_percentage_viewed")
    avd_values = _nums("average_view_duration_seconds")

    averages = {
        "ctr": round(sum(ctr_values) / len(ctr_values), 2)
        if ctr_values
        else None,
        "average_percentage_viewed": round(
            sum(apv_values) / len(apv_values),
            2,
        )
        if apv_values
        else None,
        "average_view_duration_seconds": round(
            sum(avd_values) / len(avd_values),
            1,
        )
        if avd_values
        else None,
    }

    if count >= 8:
        confidence = "strong"
    elif count >= 5:
        confidence = "useful"
    elif count >= 3:
        confidence = "emerging"
    else:
        confidence = "early"

    lessons = []

    if averages["ctr"] is not None:
        lessons.append(
            f"Current channel-average CTR is {averages['ctr']:.1f}%. "
            "Use this as a comparison point for packaging, not a universal target."
        )

    if averages["average_percentage_viewed"] is not None:
        lessons.append(
            "Current channel-average percentage viewed is "
            f"{averages['average_percentage_viewed']:.1f}%. "
            "Favor structures that improve completion without padding runtime."
        )

    if averages["average_view_duration_seconds"] is not None:
        seconds = int(round(averages["average_view_duration_seconds"]))
        lessons.append(
            f"Current channel-average view duration is about {seconds} seconds."
        )

    if episodes:
        top_apv = max(
            episodes,
            key=lambda x: float(x.get("average_percentage_viewed") or 0),
        )
        if float(top_apv.get("average_percentage_viewed") or 0) > 0:
            lessons.append(
                f"Best saved completion so far: {top_apv['story_name']} at "
                f"{float(top_apv['average_percentage_viewed']):.1f}% viewed. "
                "Study its pacing and narrative structure, but do not copy surface details."
            )

        top_ctr = max(
            episodes,
            key=lambda x: float(x.get("ctr") or 0),
        )
        if float(top_ctr.get("ctr") or 0) > 0:
            lessons.append(
                f"Best saved CTR so far: {top_ctr['story_name']} at "
                f"{float(top_ctr['ctr']):.1f}%. "
                "Treat its promise/packaging relationship as evidence worth studying."
            )

    note_items = [
        (item.get("story_name"), str(item.get("notes") or "").strip())
        for item in episodes
        if str(item.get("notes") or "").strip()
    ][:5]

    return {
        "episode_count": count,
        "confidence": confidence,
        "averages": averages,
        "lessons": lessons,
        "notes": [
            {"story_name": name, "note": note}
            for name, note in note_items
        ],
        "episodes": episodes,
    }



def record_ai_usage(
    project_name,
    section_name,
    model_name,
    outcome,
    http_status=None,
):
    if not using_cloud_database():
        return None

    payload = {
        "project_name": project_name,
        "section_name": section_name,
        "model_name": model_name,
        "outcome": outcome,
        "http_status": http_status,
    }

    try:
        _client().table("ai_usage_events").insert(payload).execute()
    except Exception:
        pass

    return payload


def ai_usage_today():
    if not using_cloud_database():
        return []

    from datetime import datetime, timezone

    start = datetime.now(timezone.utc).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    ).isoformat()

    result = (
        _client()
        .table("ai_usage_events")
        .select("*")
        .gte("created_at", start)
        .order("created_at", desc=True)
        .execute()
    )

    rows = result.data or []
    summary = {}

    for row in rows:
        name = row.get("project_name") or "Unknown"
        item = summary.setdefault(
            name,
            {
                "project_name": name,
                "requests": 0,
                "successes": 0,
                "errors": 0,
                "last_status": None,
                "last_section": None,
                "last_model": None,
                "last_http_status": None,
                "last_used_at": None,
            },
        )

        item["requests"] += 1

        if row.get("outcome") == "success":
            item["successes"] += 1
        else:
            item["errors"] += 1

        if item["last_used_at"] is None:
            item["last_status"] = row.get("outcome")
            item["last_section"] = row.get("section_name")
            item["last_model"] = row.get("model_name")
            item["last_http_status"] = row.get("http_status")
            item["last_used_at"] = row.get("created_at")

    return list(summary.values())


# -------------------------------------------------------------------
# GENERIC PROJECT ASSETS
# -------------------------------------------------------------------

def save_project_asset(
    project_id,
    asset_type,
    name,
    file_bytes,
    filename,
    content_type="application/octet-stream",
    metadata=None,
):
    if not using_cloud_database():
        raise RuntimeError("Cloud storage is required for project assets.")

    client = _client()

    ext = ""
    if "." in filename:
        ext = "." + filename.rsplit(".", 1)[1].lower()

    safe_name = _slug(name)
    path = (
        f"{_slug(project_id)}/"
        f"{_slug(asset_type)}/"
        f"{safe_name}-{uuid.uuid4().hex[:10]}{ext}"
    )

    (
        client.storage
        .from_("toonscripture-assets")
        .upload(
            path=path,
            file=file_bytes,
            file_options={
                "content-type": content_type,
                "upsert": "false",
            },
        )
    )

    payload = {
        "project_id": project_id,
        "asset_type": asset_type,
        "name": name,
        "storage_path": path,
        "metadata_json": metadata or {},
    }

    result = (
        client.table("project_assets")
        .insert(payload)
        .execute()
    )

    return result.data[0] if result.data else payload


def list_project_assets(project_id, asset_type=None):
    if not using_cloud_database():
        return []

    query = (
        _client()
        .table("project_assets")
        .select("*")
        .eq("project_id", project_id)
    )

    if asset_type:
        query = query.eq("asset_type", asset_type)

    result = query.order("created_at", desc=True).execute()
    return result.data or []


def download_project_asset(storage_path, *, max_bytes=None):
    """Read a private cloud asset by its stored path on the server."""
    if not using_cloud_database() or not storage_path:
        raise RuntimeError("Cloud asset storage is not available.")
    storage = _client().storage.from_("toonscripture-assets")
    if using_neon() and max_bytes is not None:
        return storage.download(storage_path, max_bytes=max_bytes)
    return storage.download(storage_path)


def signed_asset_url(storage_path, expires_in=3600):
    if not using_cloud_database() or not storage_path:
        return None

    signed = (
        _client().storage
        .from_("toonscripture-assets")
        .create_signed_url(storage_path, expires_in)
    )

    if isinstance(signed, dict):
        return signed.get("signedURL") or signed.get("signed_url")

    return None


# -------------------------------------------------------------------
# REFERENCE ASSETS
# -------------------------------------------------------------------

def _slug(value):
    value = str(value or "").strip().lower()
    safe = []
    for ch in value:
        if ch.isalnum():
            safe.append(ch)
        elif ch in (" ", "-", "_"):
            safe.append("-")
    slug = "".join(safe)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-") or "reference"


def save_reference_asset(
    project_id,
    reference_type,
    name,
    file_bytes,
    filename,
    content_type="application/octet-stream",
    master_prompt=None,
    identity_lock=None,
    negative_lock=None,
):
    if not using_cloud_database():
        raise RuntimeError("Reference uploads require the cloud database.")

    client = _client()

    ext = ""
    if "." in filename:
        ext = "." + filename.rsplit(".", 1)[1].lower()

    path = (
        f"{_slug(project_id)}/"
        f"{_slug(reference_type)}/"
        f"{_slug(name)}-{uuid.uuid4().hex[:10]}{ext}"
    )

    (
        client.storage
        .from_("toonscripture-assets")
        .upload(
            path=path,
            file=file_bytes,
            file_options={
                "content-type": content_type,
                "upsert": "false",
            },
        )
    )

    payload = {
        "project_id": project_id,
        "reference_type": reference_type,
        "name": name,
        "status": "approved",
        "master_prompt": master_prompt,
        "identity_lock": identity_lock,
        "negative_lock": negative_lock,
        "image_path": path,
        "metadata_json": {
            "original_filename": filename,
            "content_type": content_type,
        },
    }

    (
        client.table("references_library")
        .upsert(
            payload,
            on_conflict="project_id,reference_type,name",
        )
        .execute()
    )

    return payload


def add_reference_image(
    project_id,
    reference_type,
    name,
    file_bytes,
    filename,
    content_type="application/octet-stream",
):
    """
    Add another approved image to an existing Visual Bible subject without
    replacing its primary reference. If no primary exists yet, this becomes it.
    """
    if not using_cloud_database():
        raise RuntimeError("Reference uploads require the cloud database.")

    client = _client()

    existing_result = (
        client.table("references_library")
        .select("*")
        .eq("project_id", project_id)
        .eq("reference_type", reference_type)
        .eq("name", name)
        .limit(1)
        .execute()
    )
    existing = existing_result.data[0] if existing_result.data else None

    ext = ""
    if "." in filename:
        ext = "." + filename.rsplit(".", 1)[1].lower()

    path = (
        f"{_slug(project_id)}/"
        f"{_slug(reference_type)}/"
        f"{_slug(name)}-{uuid.uuid4().hex[:10]}{ext}"
    )

    (
        client.storage
        .from_("toonscripture-assets")
        .upload(
            path=path,
            file=file_bytes,
            file_options={
                "content-type": content_type,
                "upsert": "false",
            },
        )
    )

    if existing:
        metadata = existing.get("metadata_json") or {}
        if not isinstance(metadata, dict):
            metadata = {}

        image_paths = metadata.get("reference_images") or []
        if not isinstance(image_paths, list):
            image_paths = []

        primary_path = existing.get("image_path")
        if primary_path and primary_path not in image_paths:
            image_paths.insert(0, primary_path)

        if path not in image_paths:
            image_paths.append(path)

        metadata["reference_images"] = image_paths
        metadata["last_added_filename"] = filename

        (
            client.table("references_library")
            .update({"metadata_json": metadata})
            .eq("id", existing["id"])
            .execute()
        )

        existing["metadata_json"] = metadata
        return existing

    payload = {
        "project_id": project_id,
        "reference_type": reference_type,
        "name": name,
        "status": "approved",
        "image_path": path,
        "metadata_json": {
            "original_filename": filename,
            "content_type": content_type,
            "reference_images": [path],
        },
    }

    result = client.table("references_library").insert(payload).execute()
    return result.data[0] if result.data else payload


def reference_image_paths(reference):
    """Return primary + supplementary reference image paths in display order."""
    if not reference:
        return []

    paths = []
    primary = reference.get("image_path")
    if primary:
        paths.append(primary)

    metadata = reference.get("metadata_json") or {}
    if isinstance(metadata, dict):
        extras = metadata.get("reference_images") or []
        if isinstance(extras, list):
            for path in extras:
                if path and path not in paths:
                    paths.append(path)

    return paths



def get_reference_asset(project_id, reference_type, name):
    if not using_cloud_database():
        return None

    result = (
        _client()
        .table("references_library")
        .select("*")
        .eq("project_id", project_id)
        .eq("reference_type", reference_type)
        .eq("name", name)
        .limit(1)
        .execute()
    )

    if not result.data:
        return None

    item = result.data[0]

    if item.get("image_path"):
        try:
            signed = (
                _client().storage
                .from_("toonscripture-assets")
                .create_signed_url(
                    item["image_path"],
                    3600,
                )
            )
            if isinstance(signed, dict):
                item["signed_url"] = (
                    signed.get("signedURL")
                    or signed.get("signed_url")
                )
        except Exception:
            pass

    return item


def list_reference_assets(project_id):
    if not using_cloud_database():
        return []

    result = (
        _client()
        .table("references_library")
        .select("*")
        .eq("project_id", project_id)
        .order("reference_type")
        .execute()
    )
    return result.data or []


# -------------------------------------------------------------------
# CATALOGUE
# -------------------------------------------------------------------

def catalog_summary():
    if using_cloud_database():
        people = (
            _client()
            .table("catalog_people")
            .select("id,entity_type,priority")
            .execute()
            .data
            or []
        )
        series = (
            _client()
            .table("catalog_series")
            .select("id")
            .execute()
            .data
            or []
        )

        return {
            "people_total": len(people),
            "women_total": sum(
                1 for r in people if r.get("entity_type") == "woman"
            ),
            "men_total": sum(
                1 for r in people if r.get("entity_type") == "man"
            ),
            "high_priority": sum(
                1 for r in people if r.get("priority") == "High"
            ),
            "series_total": len(series),
        }

    con = _local_connect()
    out = {
        "people_total": con.execute(
            "SELECT COUNT(*) FROM catalog_people"
        ).fetchone()[0],
        "women_total": con.execute(
            "SELECT COUNT(*) FROM catalog_people WHERE entity_type='woman'"
        ).fetchone()[0],
        "men_total": con.execute(
            "SELECT COUNT(*) FROM catalog_people WHERE entity_type='man'"
        ).fetchone()[0],
        "high_priority": con.execute(
            "SELECT COUNT(*) FROM catalog_people WHERE priority='High'"
        ).fetchone()[0],
        "series_total": con.execute(
            "SELECT COUNT(*) FROM catalog_series"
        ).fetchone()[0],
    }
    con.close()
    return out


def list_catalog_people(
    search="",
    priority="",
    entity_type="",
    playlist="",
    limit=500,
):
    if using_cloud_database():
        query = _client().table("catalog_people").select("*")

        if search and using_neon():
            query = query.search_text(("name", "story_role", "bible_references"), search)
        elif search:
            safe = search.replace("%", "")
            query = query.or_(
                f"name.ilike.%{safe}%,"
                f"story_role.ilike.%{safe}%,"
                f"bible_references.ilike.%{safe}%"
            )

        if priority:
            query = query.eq("priority", priority)

        if entity_type:
            query = query.eq("entity_type", entity_type)

        if playlist:
            query = query.eq("playlist_series", playlist)

        rows = query.limit(int(limit)).execute().data or []

        priority_rank = {
            "High": 1,
            "Medium": 2,
            "Low": 3,
        }

        rows.sort(
            key=lambda r: (
                priority_rank.get(r.get("priority"), 4),
                1 if r.get("cinematic_score") is None else 0,
                -(r.get("cinematic_score") or 0),
                r.get("source_position") or 999999,
                (r.get("name") or "").lower(),
            )
        )
        return rows

    clauses = []
    params = []

    if search:
        clauses.append(
            "(name LIKE ? OR story_role LIKE ? OR bible_references LIKE ?)"
        )
        q = f"%{search}%"
        params += [q, q, q]

    if priority:
        clauses.append("priority=?")
        params.append(priority)

    if entity_type:
        clauses.append("entity_type=?")
        params.append(entity_type)

    if playlist:
        clauses.append("playlist_series=?")
        params.append(playlist)

    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""

    sql = f"""
    SELECT * FROM catalog_people {where}
    ORDER BY
      CASE priority
        WHEN 'High' THEN 1
        WHEN 'Medium' THEN 2
        WHEN 'Low' THEN 3
        ELSE 4
      END,
      CASE WHEN cinematic_score IS NULL THEN 1 ELSE 0 END,
      cinematic_score DESC,
      source_position ASC,
      name ASC
    LIMIT ?
    """

    params.append(int(limit))

    con = _local_connect()
    rows = [dict(r) for r in con.execute(sql, params)]
    con.close()
    return rows


def list_series():
    if using_cloud_database():
        result = (
            _client()
            .table("catalog_series")
            .select("*")
            .order("rank")
            .execute()
        )
        return result.data or []

    con = _local_connect()
    rows = [
        dict(r)
        for r in con.execute(
            """
            SELECT * FROM catalog_series
            ORDER BY rank ASC, series_name ASC
            """
        )
    ]
    con.close()
    return rows


def get_catalog_person(person_id):
    if using_cloud_database():
        result = (
            _client()
            .table("catalog_people")
            .select("*")
            .eq("id", person_id)
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None

    con = _local_connect()
    row = con.execute(
        "SELECT * FROM catalog_people WHERE id=?",
        (person_id,),
    ).fetchone()
    con.close()
    return _local_row(row)


def set_catalog_production_status(person_id, status):
    allowed = {"not_started", "in_progress", "completed"}
    if status not in allowed:
        raise ValueError("Invalid production status.")

    if using_cloud_database():
        payload = {
            "production_status": status,
            "completed_at": None,
        }
        if status == "completed":
            from datetime import datetime, timezone
            payload["completed_at"] = datetime.now(timezone.utc).isoformat()

        (
            _client()
            .table("catalog_people")
            .update(payload)
            .eq("id", person_id)
            .execute()
        )
        return

    con = _local_connect()
    con.execute(
        """
        UPDATE catalog_people
        SET production_status=?,
            completed_at=CASE
              WHEN ?='completed' THEN CURRENT_TIMESTAMP
              ELSE NULL
            END,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
        """,
        (status, status, person_id),
    )
    con.commit()
    con.close()


def catalog_progress_summary():
    rows = list_catalog_people(limit=5000)
    total = len(rows)
    completed = sum(
        1 for row in rows
        if row.get("production_status") == "completed"
    )
    in_progress = sum(
        1 for row in rows
        if row.get("production_status") == "in_progress"
    )
    not_started = max(total - completed - in_progress, 0)

    return {
        "total": total,
        "completed": completed,
        "in_progress": in_progress,
        "not_started": not_started,
    }


def link_project(
    project_id,
    person_id=None,
    series_id=None,
    episode_title=None,
):
    payload = {
        "project_id": project_id,
        "catalog_person_id": person_id,
        "catalog_series_id": series_id,
        "episode_title": episode_title,
    }

    if using_cloud_database():
        (
            _client()
            .table("project_catalog_links")
            .upsert(payload, on_conflict="project_id")
            .execute()
        )
        return

    con = _local_connect()
    con.execute(
        """
        INSERT INTO project_catalog_links(
            project_id,
            catalog_person_id,
            catalog_series_id,
            episode_title
        )
        VALUES(?,?,?,?)
        ON CONFLICT(project_id) DO UPDATE SET
          catalog_person_id=excluded.catalog_person_id,
          catalog_series_id=excluded.catalog_series_id,
          episode_title=excluded.episode_title
        """,
        (
            project_id,
            person_id,
            series_id,
            episode_title,
        ),
    )
    con.commit()
    con.close()


def _stable(prefix, *parts):
    raw = "|".join(
        str(part or "").strip().lower()
        for part in parts
    )
    return prefix + "_" + hashlib.sha1(raw.encode()).hexdigest()[:12]


def _sheet_rows(workbook, name):
    ws = workbook[name]
    if (ws.max_column or 0) > MAX_CATALOG_COLUMNS:
        raise ValueError(f"{name} has more than {MAX_CATALOG_COLUMNS} columns.")

    # Do not trust a workbook's optional dimensions to describe its actual rows.
    ws.reset_dimensions()
    rows = ws.iter_rows(min_row=1, max_col=MAX_CATALOG_COLUMNS, values_only=True)
    headers = [str(value or "").strip() for value in next(rows, ())]
    for row_number, row in enumerate(rows, 1):
        if row_number > MAX_CATALOG_ROWS:
            raise ValueError(f"{name} has more than {MAX_CATALOG_ROWS:,} data rows.")
        if not any(value not in (None, "") for value in row):
            continue
        yield dict(zip(headers, row))


def _first(row, *keys):
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _clean(value):
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    return str(value).strip()


def _float_or_none(value):
    try:
        if value in (None, ""):
            return None
        return float(value)
    except Exception:
        return None


def _int_or_none(value):
    try:
        if value in (None, ""):
            return None
        return int(value)
    except Exception:
        return None


def seed_catalog_if_empty():
    """
    Populate the cloud catalogue from the bundled planning seed exactly once.
    This removes the need for a user to upload the spreadsheet during normal use.
    """
    summary = catalog_summary()
    if summary["people_total"] > 0 or summary["series_total"] > 0:
        return summary

    seed_path = Path(__file__).with_name("catalog_seed.json")
    if not seed_path.exists():
        return summary

    data = json.loads(seed_path.read_text(encoding="utf-8"))

    people_rows = []
    series_rows = []

    for row in data.get("master_checklist", []):
        name = _first(row, "Woman / Character", "Character", "Name")
        if not name:
            continue

        references = _first(
            row,
            "Bible Reference(s)",
            "Bible References",
            "Bible Reference",
        )

        people_rows.append(
            {
                "id": _stable(
                    "person",
                    "Master Checklist",
                    name,
                    references,
                ),
                "source_sheet": "Master Checklist",
                "source_position": _int_or_none(
                    _first(row, "Order", "Rank")
                ),
                "testament": _clean(_first(row, "Testament")),
                "book": _clean(_first(row, "Book")),
                "name": str(name).strip(),
                "entity_type": "woman",
                "named_status": _clean(
                    _first(row, "Named Status")
                ),
                "bible_references": _clean(references),
                "story_role": _clean(
                    _first(
                        row,
                        "Story / Role",
                        "Story/Role",
                        "Story Role",
                    )
                ),
                "priority": _clean(_first(row, "Priority")),
                "cinematic_score": _float_or_none(
                    _first(row, "Cinematic Score")
                ),
                "youtube_hook": _clean(
                    _first(row, "YouTube Hook")
                ),
                "reference_asset_need": _clean(
                    _first(row, "Reference Asset Need")
                ),
                "primary_environment": _clean(
                    _first(row, "Primary Environment")
                ),
                "canon": _clean(_first(row, "Canon")),
                "playlist_series": _clean(
                    _first(
                        row,
                        "Playlist / Series",
                        "Playlist/Series",
                    )
                ),
                "notes": _clean(_first(row, "Notes")),
                "source_url": _clean(
                    _first(row, "Source URL")
                ),
                "ai_studio_audio_status": _clean(
                    _first(row, "AI Studio Audio")
                ),
                "flow_reference_asset_status": _clean(
                    _first(row, "Flow Reference Asset")
                ),
                "flow_scene_prompt_status": _clean(
                    _first(row, "Flow Scene Prompt")
                ),
                "animation_status": _clean(
                    _first(row, "Grok Animation", "Animation")
                ),
                "final_edit_status": _clean(
                    _first(row, "Final Edit")
                ),
                "ready_status": _clean(
                    _first(row, "Ready?", "Ready")
                ),
            }
        )

    for row in data.get("men_ranked", []):
        name = _first(row, "Man / Character", "Character", "Name")
        if not name:
            continue

        references = _first(
            row,
            "Bible Reference(s)",
            "Bible References",
            "Bible Reference",
        )

        people_rows.append(
            {
                "id": _stable(
                    "person",
                    "Men Ranked",
                    name,
                    references,
                ),
                "source_sheet": "Men Ranked",
                "source_position": _int_or_none(
                    _first(row, "Rank", "Order")
                ),
                "testament": _clean(_first(row, "Testament")),
                "book": _clean(_first(row, "Book")),
                "name": str(name).strip(),
                "entity_type": "man",
                "named_status": _clean(
                    _first(row, "Named Status")
                ),
                "bible_references": _clean(references),
                "story_role": _clean(
                    _first(
                        row,
                        "Story / Role",
                        "Story/Role",
                        "Story Role",
                    )
                ),
                "priority": _clean(_first(row, "Priority")),
                "cinematic_score": _float_or_none(
                    _first(row, "Cinematic Score")
                ),
                "youtube_hook": _clean(
                    _first(row, "YouTube Hook")
                ),
                "reference_asset_need": _clean(
                    _first(row, "Reference Asset Need")
                ),
                "primary_environment": _clean(
                    _first(row, "Primary Environment")
                ),
                "canon": _clean(_first(row, "Canon")),
                "playlist_series": _clean(
                    _first(
                        row,
                        "Playlist / Series",
                        "Playlist/Series",
                    )
                ),
                "notes": _clean(_first(row, "Notes")),
                "source_url": _clean(
                    _first(row, "Source URL")
                ),
                "ai_studio_audio_status": _clean(
                    _first(row, "AI Studio Audio")
                ),
                "flow_reference_asset_status": _clean(
                    _first(row, "Flow Reference Asset")
                ),
                "flow_scene_prompt_status": _clean(
                    _first(row, "Flow Scene Prompt")
                ),
                "animation_status": _clean(
                    _first(row, "Grok Animation", "Animation")
                ),
                "final_edit_status": _clean(
                    _first(row, "Final Edit")
                ),
                "ready_status": _clean(
                    _first(row, "Ready?", "Ready")
                ),
            }
        )

    for row in data.get("series_playlists", []):
        name = _first(
            row,
            "Series / Playlist",
            "Series/Playlist",
            "Series",
        )
        if not name:
            continue

        series_rows.append(
            {
                "id": _stable("series", name),
                "rank": _int_or_none(_first(row, "Rank")),
                "series_name": str(name).strip(),
                "series_type": _clean(_first(row, "Type")),
                "core_concept": _clean(
                    _first(row, "Core Concept")
                ),
                "best_starter_episodes": _clean(
                    _first(
                        row,
                        "Best Starter Episodes",
                        "Starter Episodes",
                    )
                ),
                "youtube_reason": _clean(
                    _first(
                        row,
                        "Why It Can Work on YouTube",
                        "YouTube Reason",
                    )
                ),
                "recommended_scene_count": _clean(
                    _first(
                        row,
                        "Recommended Scene Count",
                        "Scene Count",
                    )
                ),
                "recommended_runtime": _clean(
                    _first(
                        row,
                        "Recommended Runtime",
                        "Runtime",
                    )
                ),
                "priority": _clean(_first(row, "Priority")),
                "status": _clean(_first(row, "Status")),
                "source_notes": _clean(
                    _first(
                        row,
                        "Source / Notes",
                        "Source Notes",
                    )
                ),
            }
        )

    if using_cloud_database():
        client = _client()
        chunk_size = 100

        for start in range(0, len(people_rows), chunk_size):
            (
                client.table("catalog_people")
                .upsert(
                    people_rows[start:start + chunk_size],
                    on_conflict="id",
                )
                .execute()
            )

        for start in range(0, len(series_rows), chunk_size):
            (
                client.table("catalog_series")
                .upsert(
                    series_rows[start:start + chunk_size],
                    on_conflict="id",
                )
                .execute()
            )

        return catalog_summary()

    con = _local_connect()

    for row in people_rows:
        cols = list(row.keys())
        values = [row[col] for col in cols]
        placeholders = ",".join("?" for _ in cols)
        con.execute(
            f"INSERT OR REPLACE INTO catalog_people({','.join(cols)}) VALUES({placeholders})",
            values,
        )

    for row in series_rows:
        cols = list(row.keys())
        values = [row[col] for col in cols]
        placeholders = ",".join("?" for _ in cols)
        con.execute(
            f"INSERT OR REPLACE INTO catalog_series({','.join(cols)}) VALUES({placeholders})",
            values,
        )

    con.commit()
    con.close()
    return catalog_summary()


def import_spreadsheet(file_bytes):
    if len(file_bytes) > MAX_CATALOG_UPLOAD_MB * 1024 * 1024:
        raise ValueError(f"Planning spreadsheets must be {MAX_CATALOG_UPLOAD_MB} MB or smaller.")
    if not DEFUSEDXML:
        raise RuntimeError("The spreadsheet parser requires defusedxml.")

    try:
        with ZipFile(BytesIO(file_bytes)) as archive:
            entries = archive.infolist()
            if (len(entries) > MAX_CATALOG_ZIP_ENTRIES
                    or sum(entry.file_size for entry in entries) > MAX_CATALOG_EXPANDED_BYTES):
                raise ValueError("The expanded planning spreadsheet is too large.")
        with closing(load_workbook(
            BytesIO(file_bytes), data_only=True, read_only=True, keep_links=False,
        )) as workbook:
            people_rows, series_rows = _read_catalog_rows(workbook)
    except BadZipFile as exc:
        raise ValueError("Choose a valid .xlsx workbook.") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Could not read the planning spreadsheet.") from exc

    return _save_catalog_rows(people_rows, series_rows)


def _read_catalog_rows(workbook):
    people_rows = []
    series_rows = []

    if "Master Checklist" in workbook.sheetnames:
        for row in _sheet_rows(workbook, "Master Checklist"):
            name = _first(
                row,
                "Woman / Character",
                "Character",
                "Name",
            )

            if not name:
                continue

            references = _first(
                row,
                "Bible Reference(s)",
                "Bible References",
                "Bible Reference",
            )

            people_rows.append(
                {
                    "id": _stable(
                        "person",
                        "Master Checklist",
                        name,
                        references,
                    ),
                    "source_sheet": "Master Checklist",
                    "source_position": _int_or_none(
                        _first(row, "Order", "Rank")
                    ),
                    "testament": _clean(
                        _first(row, "Testament")
                    ),
                    "book": _clean(_first(row, "Book")),
                    "name": str(name).strip(),
                    "entity_type": "woman",
                    "named_status": _clean(
                        _first(row, "Named Status")
                    ),
                    "bible_references": _clean(references),
                    "story_role": _clean(
                        _first(
                            row,
                            "Story / Role",
                            "Story/Role",
                            "Story Role",
                        )
                    ),
                    "priority": _clean(
                        _first(row, "Priority")
                    ),
                    "cinematic_score": _float_or_none(
                        _first(row, "Cinematic Score")
                    ),
                    "youtube_hook": _clean(
                        _first(row, "YouTube Hook")
                    ),
                    "reference_asset_need": _clean(
                        _first(row, "Reference Asset Need")
                    ),
                    "primary_environment": _clean(
                        _first(row, "Primary Environment")
                    ),
                    "canon": _clean(_first(row, "Canon")),
                    "playlist_series": _clean(
                        _first(
                            row,
                            "Playlist / Series",
                            "Playlist/Series",
                        )
                    ),
                    "notes": _clean(_first(row, "Notes")),
                    "source_url": _clean(
                        _first(row, "Source URL")
                    ),
                }
            )

    if "Men Ranked" in workbook.sheetnames:
        for row in _sheet_rows(workbook, "Men Ranked"):
            name = _first(
                row,
                "Man / Character",
                "Character",
                "Name",
            )

            if not name:
                continue

            references = _first(
                row,
                "Bible Reference(s)",
                "Bible References",
                "Bible Reference",
            )

            people_rows.append(
                {
                    "id": _stable(
                        "person",
                        "Men Ranked",
                        name,
                        references,
                    ),
                    "source_sheet": "Men Ranked",
                    "source_position": _int_or_none(
                        _first(row, "Rank", "Order")
                    ),
                    "testament": _clean(
                        _first(row, "Testament")
                    ),
                    "book": _clean(_first(row, "Book")),
                    "name": str(name).strip(),
                    "entity_type": "man",
                    "named_status": _clean(
                        _first(row, "Named Status")
                    ),
                    "bible_references": _clean(references),
                    "story_role": _clean(
                        _first(
                            row,
                            "Story / Role",
                            "Story/Role",
                            "Story Role",
                        )
                    ),
                    "priority": _clean(
                        _first(row, "Priority")
                    ),
                    "cinematic_score": _float_or_none(
                        _first(row, "Cinematic Score")
                    ),
                    "youtube_hook": _clean(
                        _first(row, "YouTube Hook")
                    ),
                    "reference_asset_need": _clean(
                        _first(row, "Reference Asset Need")
                    ),
                    "primary_environment": _clean(
                        _first(row, "Primary Environment")
                    ),
                    "canon": _clean(_first(row, "Canon")),
                    "playlist_series": _clean(
                        _first(
                            row,
                            "Playlist / Series",
                            "Playlist/Series",
                        )
                    ),
                    "notes": _clean(_first(row, "Notes")),
                    "source_url": _clean(
                        _first(row, "Source URL")
                    ),
                }
            )

    if "Series Playlists" in workbook.sheetnames:
        for row in _sheet_rows(workbook, "Series Playlists"):
            name = _first(
                row,
                "Series / Playlist",
                "Series/Playlist",
                "Series",
            )

            if not name:
                continue

            series_rows.append(
                {
                    "id": _stable("series", name),
                    "rank": _int_or_none(
                        _first(row, "Rank")
                    ),
                    "series_name": str(name).strip(),
                    "series_type": _clean(
                        _first(row, "Type")
                    ),
                    "core_concept": _clean(
                        _first(row, "Core Concept")
                    ),
                    "best_starter_episodes": _clean(
                        _first(
                            row,
                            "Best Starter Episodes",
                            "Starter Episodes",
                        )
                    ),
                    "youtube_reason": _clean(
                        _first(
                            row,
                            "Why It Can Work on YouTube",
                            "YouTube Reason",
                        )
                    ),
                    "recommended_scene_count": _clean(
                        _first(
                            row,
                            "Recommended Scene Count",
                            "Scene Count",
                        )
                    ),
                    "recommended_runtime": _clean(
                        _first(
                            row,
                            "Recommended Runtime",
                            "Runtime",
                        )
                    ),
                    "priority": _clean(
                        _first(row, "Priority")
                    ),
                    "status": _clean(
                        _first(row, "Status")
                    ),
                    "source_notes": _clean(
                        _first(
                            row,
                            "Source / Notes",
                            "Source Notes",
                        )
                    ),
                }
            )

    return people_rows, series_rows


def _save_catalog_rows(people_rows, series_rows):
    if using_cloud_database():
        client = _client()

        chunk_size = 100

        for start in range(0, len(people_rows), chunk_size):
            client.table("catalog_people").upsert(
                people_rows[start:start + chunk_size],
                on_conflict="id",
            ).execute()

        for start in range(0, len(series_rows), chunk_size):
            client.table("catalog_series").upsert(
                series_rows[start:start + chunk_size],
                on_conflict="id",
            ).execute()

        return catalog_summary()

    con = _local_connect()

    for row in people_rows:
        cols = list(row.keys())
        values = [row[col] for col in cols]
        placeholders = ",".join("?" for _ in cols)

        con.execute(
            f"""
            INSERT OR REPLACE INTO catalog_people(
                {",".join(cols)}
            )
            VALUES({placeholders})
            """,
            values,
        )

    for row in series_rows:
        cols = list(row.keys())
        values = [row[col] for col in cols]
        placeholders = ",".join("?" for _ in cols)

        con.execute(
            f"""
            INSERT OR REPLACE INTO catalog_series(
                {",".join(cols)}
            )
            VALUES({placeholders})
            """,
            values,
        )

    con.commit()
    con.close()

    return catalog_summary()
