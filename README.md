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

### Free YouTube workflow

Open an episode, then select **YouTube Package → Open free YouTube workflow** or open
**Export** directly. Select **Build YouTube review bundle** to package the saved script,
scene prompts, YouTube metadata, and optional narration into a ZIP. The workflow checks the
script and narration against the episode's target runtime and checks that the narration
belongs to the current script. It reads saved work without using AI or video-generation credits.

When the WAV is included, extract the ZIP and run the FFmpeg command in its README to
create a local narration review MP4 with a title card. Assemble the finished video with
your clips and verified narration, then use **Open YouTube Studio** to upload it as Private
for review.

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

## Moving Toons to Neon Free

Keep the existing Render web service on Free. Use a dedicated **Neon Free** project
with an empty Postgres database and a private Object Storage bucket named
`toonscripture-assets`. Keep the Neon Data API disabled for this database. The
Streamlit server uses a restricted Postgres role and private S3 credentials.

### Copy and verify the workspace

1. Put the source Supabase Postgres connection string and S3 credentials and the
   destination Neon owner connection string and S3 credentials in a private,
   untracked environment file. See the migration settings in `.env.example`.
   Use direct connections for the migration. If Supabase direct connections are
   unavailable over your network, use its session pooler.
2. Verify the Toons project IDs in the source workspace, then run the read-only
   inventory before making any changes. Repeat `--project-id` for each verified
   project. The script copies records linked to those projects and files that
   those records reference inside the corresponding project folders. It checks
   rows and file hashes before recording successful verification in Neon.

   ```sh
   python migrate_to_neon.py --env-file .env --dry-run --project-id <verified-id>
   python migrate_to_neon.py --env-file .env --project-id <verified-id>
   ```

   Source database and storage operations are read-only. Supabase Auth users
   and passwords are left behind because workspace access uses Google sign-in.
   A failed transfer can be retried against the same empty Neon database and
   already-copied identical files.
3. Create a PostgreSQL login role named `toons_app` with a strong password and
   no inherited roles or elevated privileges. Run `neon_permissions.sql` as
   the database owner. Use the application's pooled connection string as
   `TOONS_NEON_DATABASE_URL` on Render. Keep the source and migration-owner
   credentials out of Render's runtime configuration.

### Google sign-in and cutover

1. In Google Auth Platform, create a **Web application** OAuth client with
   `https://toonscripture.onrender.com/oauth2callback` as an authorized redirect
   URI, using the live URL or the equivalent callback for a staging host.
2. Add a Render secret file named `toons-google.toml` with the client settings
   and a randomly generated cookie secret. Use `.streamlit/secrets.toml` for
   local testing.

   ```toml
   [auth]
   redirect_uri = "https://toonscripture.onrender.com/oauth2callback"
   cookie_secret = "<random secret>"
   client_id = "<Google web OAuth client ID>"
   client_secret = "<Google web OAuth client secret>"
   server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
   ```

3. Set `TOONS_GOOGLE_ADMIN_EMAIL` to the authorized account and the runtime Neon
   variables from `.env.example` in Render. Use a storage credential scoped to
   the dedicated production branch.
   Set `TOONS_BACKEND=neon` when deploying the verified copy. Before creating
   new work, sign in and check a saved episode, narration, and a reference image.
   Keep the source Supabase project available for rollback during verification.

## Supabase and admin access for the legacy deployment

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
