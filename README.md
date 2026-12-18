# ToonScripture OS

ToonScripture OS is a database-backed production dashboard for cinematic 3D Bible-story videos.

## Current structure

- `app.py` — Streamlit user interface
- `db.py` — Supabase data access and spreadsheet catalogue import
- `workflow.py` — Gemini-powered treatment, script, critique, visual bible, scene and YouTube packaging workflow
- `requirements.txt` — runtime dependencies
- `.env.example` — environment variable names only, no secrets

## User flow

Home → choose/import catalogue story → create episode → Treatment → Script → Retention Review → Visual Bible → Production Scenes → YouTube Package.

Use **Prepare script for review** on Home to run research, treatment, script writing, and
retention review. Review the current script, approve it on Home, and select **Prepare production
assets** to create the Visual Bible, narration, Flow scene prompts, and YouTube metadata.
Each run picks up from saved stages. The Export page is the handoff for rendering and uploading
the finished video.

The Visual Bible supports:

- major recurring characters
- recurring supporting characters
- group / uniform systems
- creature groups
- locations
- props

Scene production follows a strict continuity structure:

**Start state → dominant action → end state**

with physical/spatial constraints and negative constraints.

## Supabase and admin access

The Streamlit workspace requires an approved Supabase account. Configure `SUPABASE_URL` and
`SUPABASE_PUBLISHABLE_KEY` for the target project. The app has defaults for the original
ToonScripture project. Keep the Supabase service-role key out of the app.

1. For a new Supabase project, run `supabase_schema.sql` first. For an existing ToonScripture
   database with the app tables already provisioned, start with the next step.
2. Apply `supabase/migrations/20261218000000_workspace_security.sql` in the Supabase SQL Editor
   or through your migration runner. The migration keeps existing admin memberships and asset
   objects, makes the asset bucket private, and limits access to approved admins.
3. In Supabase Authentication, create or identify the email/password user who should have access.
   From the SQL Editor, add that user's Authentication UUID to the admin allowlist.

   ```sql
   insert into public.admin_users (user_id)
   values ('replace-with-the-authentication-user-uuid')
   on conflict (user_id) do nothing;
   ```

4. Deploy the app after applying the migration and confirming an admin account. Remove the
   legacy `TOONSCRIPTURE_ACCESS_TOKEN` and `TOONSCRIPTURE_REFRESH_TOKEN` variables from the
   host and revoke the session they belonged to.

Sign in with the approved account. Each admin can make up to 250 AI provider requests per UTC
day, including retries and connection checks. Keep provider-side spending limits in place.
Private transcript uploads are available in the workspace. Model prompts use the public
packaged reference material.

The Home screen accepts a planning spreadsheet when the catalogue is empty. The importer
accepts files up to 10 MB and up to 10,000 data rows per supported worksheet.

## Secrets

Do not commit API keys.

For deployment, add `GEMINI_API_KEY` in the hosting platform's secrets/environment settings. The app can also read `GEMINI_API_KEY_A`, `GEMINI_API_KEY_B`, etc.

## Run

Use Python 3.12 and install the locked dependencies.

```sh
python -m pip install --require-hashes -r requirements.txt
streamlit run app.py
```

When updating dependencies, edit `requirements.in` and regenerate the lockfile with
`uv pip compile --python-version 3.12 --universal --generate-hashes -o requirements.txt requirements.in`.
The GitHub Actions workflow runs Python and PostgreSQL tests. The required check for the
`main` branch is `validate`.
