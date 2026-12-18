import json
from hashlib import sha256
from html import escape
import streamlit as st

from db import (
    MAX_CATALOG_UPLOAD_MB,
    auth_current_admin,
    auth_sign_in,
    auth_sign_out,
    init_db,
    list_projects,
    get_project,
    create_project,
    set_project_status,
    inferred_project_status,
    load_json,
    catalog_summary,
    catalog_progress_summary,
    set_catalog_production_status,
    list_catalog_people,
    list_series,
    link_project,
    import_spreadsheet,
    seed_catalog_if_empty,
    save_reference_asset,
    add_reference_image,
    reference_image_paths,
    get_reference_asset,
    list_reference_assets,
    list_project_assets,
    download_project_asset,
    signed_asset_url,
    save_episode_metrics,
    list_episode_metrics,
    save_private_style_corpus,
    channel_performance_learning,
    ai_usage_today,
    using_cloud_database,
    using_neon,
    using_supabase,
)
from story_catalog import (
    catalog_structure_summary,
    list_catalog_stories,
    list_story_episodes,
    link_project_to_episode,
)
from workflow import (
    develop_treatment,
    prepare_episode_style,
    draft_script,
    generate_writer_room,
    synthesize_writer_room,
    repair_master_runtime,
    critique_script,
    improve_script_once,
    diagnose_retention_connections,
    build_character_bible,
    plan_scenes,
    make_package,
    _api_key,
    _api_key_count,
    _openrouter_key,
    _anthropic_key,
    analyze_catalog_batch,
    analyze_catalog_person_structure,
    narration_text,
    list_tts_voices,
    save_episode_narration,
    prepare_youtube_episode,
    EpisodePreparationPaused,
    review_scene_frame,
)
from prompt_composer import compose_scene_package, reference_summary
from runtime_contract import (
    audio_duration_seconds, script_runtime_report, audio_runtime_report, runtime_label,
    script_fingerprint,
)
from youtube_handoff import MAX_NARRATION_BYTES, build_youtube_handoff, check_handoff

st.set_page_config(
    page_title="ToonScripture OS",
    page_icon="🎬",
    layout="wide",
)

if using_neon():
    from google_auth import google_admin_subject

    if not google_admin_subject(st.user):
        st.title("Sign in to ToonScripture")
        if getattr(st.user, "is_logged_in", False):
            st.info("Use the approved Google account to open this workspace.")
            if st.button("Sign out of this session"):
                st.session_state.clear()
                st.logout()
        elif st.button("Sign in with Google"):
            st.login()
        st.stop()
    if st.sidebar.button("Sign out", key="admin_sign_out"):
        st.session_state.clear()
        st.logout()
else:
    if not using_supabase():
        st.error("Configure Supabase Auth before opening the workspace.")
        st.stop()

    try:
        admin = auth_current_admin()
    except PermissionError:
        auth_sign_out()
        admin = None
    except Exception:
        st.error("The sign-in service is temporarily unavailable. Refresh to retry.")
        if st.button("Clear session and sign in again", key="admin_reset_session"):
            auth_sign_out()
            st.rerun()
        st.stop()

    if admin is None:
        st.title("Sign in to ToonScripture")
        with st.form("admin_sign_in", clear_on_submit=True):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in")
        if submitted and email.strip() and password:
            try:
                auth_sign_in(email, password)
            except Exception:
                st.error("Sign-in failed. Check your credentials and workspace access.")
            else:
                st.rerun()
        st.stop()

    if st.sidebar.button("Sign out", key="admin_sign_out"):
        auth_sign_out()
        st.rerun()

# ToonScripture Studio OS — presentation styles only.
# All story, AI, persistence and production logic remains unchanged.
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;450;500;550;600;650;700;750&family=Manrope:wght@400;500;600;700;800&display=swap');

    :root {
        --ts-ink: #202737;
        --ts-muted: #788294;
        --ts-bg: #f7f8fb;
        --ts-paper: #ffffff;
        --ts-line: #e5e9f0;
        --ts-brand: #5066a9;
        --ts-navy: #161c2a;
    }
    html, body, [class*="css"], [data-testid="stApp"] {
        font-family: 'DM Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }
    [data-testid="stAppViewContainer"],
    .stApp,
    [data-testid="stMain"] {
        background: var(--ts-bg);
        color: var(--ts-ink);
    }
    [data-testid="stHeader"] {
        background: transparent !important;
    }
    .block-container {
        max-width: 1320px;
        padding-top: 2rem !important;
        padding-bottom: 5rem !important;
        padding-left: clamp(1.5rem, 4vw, 3.75rem) !important;
        padding-right: clamp(1.5rem, 4vw, 3.75rem) !important;
    }
    h1, h2, h3, h4,
    [data-testid="stHeadingWithActionElements"] {
        font-family: 'Manrope', 'DM Sans', sans-serif;
        color: var(--ts-ink);
        letter-spacing: -.035em;
    }
    h1 { font-size: clamp(2.15rem, 4vw, 3.05rem) !important; font-weight: 800 !important; line-height: 1.16 !important; }
    h2 { font-size: 1.55rem !important; font-weight: 750 !important; }
    h3 { font-size: 1.22rem !important; font-weight: 750 !important; }
    [data-testid="stMain"] [data-testid="stMarkdownContainer"] p {
        line-height: 1.7;
    }
    [data-testid="stMain"] [data-testid="stCaptionContainer"],
    [data-testid="stMain"] small {
        color: var(--ts-muted);
    }
    [data-testid="stMain"] hr { border-color: #e8ebf1; margin: 1.45rem 0 !important; }

    /* Remove Streamlit's developer runner/stop chrome. Keep the sidebar toggle. */
    [data-testid="stStatusWidget"],
    [data-testid="stToolbar"],
    [data-testid="stDecoration"],
    #MainMenu,
    .stDeployButton {
        visibility: hidden !important;
        pointer-events: none !important;
    }

    /* Visual Bible: a studio-grade progress surface, not the default spinner. */
    .ts-build-card {
        padding: clamp(1.3rem, 2.3vw, 1.9rem);
        background: linear-gradient(135deg, #fff 0%, #f5f7fc 100%);
        border: 1px solid #dce4f0;
        border-radius: 16px;
        box-shadow: 0 14px 38px #1b31520c;
        margin: .9rem 0 1.25rem;
    }
    .ts-build-eyebrow {
        color: #596da4;
        font-size: .68rem;
        font-weight: 800;
        letter-spacing: .14em;
        margin-bottom: .75rem;
    }
    .ts-build-topline {
        display: flex;
        gap: 1rem;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 1rem;
    }
    .ts-build-step {
        font: 750 clamp(.94rem, 1.5vw, 1.08rem)/1.5 'Manrope', sans-serif;
        color: #25334d;
    }
    .ts-build-percent {
        color: #415a98;
        font: 800 1.15rem 'Manrope', sans-serif;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
    }
    .ts-build-track {
        height: 13px;
        background: #dce3f2;
        border-radius: 999px;
        overflow: hidden;
        position: relative;
        box-shadow: inset 0 1px 3px #2a3c5c1a;
    }
    .ts-build-fill {
        background: linear-gradient(90deg, #455e9e, #718ad0);
        height: 100%;
        border-radius: 999px;
        min-width: 0;
        overflow: hidden;
        position: relative;
        transition: width .45s ease;
    }
    .ts-build-fill::after {
        content: "";
        position: absolute;
        inset: 0;
        background: linear-gradient(100deg, transparent 10%, #ffffff35 43%, #ffffffa6 54%, transparent 86%);
        transform: translateX(-110%);
        animation: ts-build-shimmer 1.8s ease-in-out infinite;
    }
    @keyframes ts-build-shimmer {
        100% { transform: translateX(120%); }
    }
    .ts-build-help {
        color: #77869e;
        font-size: .76rem;
        line-height: 1.7;
        margin-top: .95rem;
    }
    @media (prefers-reduced-motion: reduce) {
        .ts-build-fill, .ts-build-fill::after { animation: none !important; transition: none !important; }
    }

    /* Persistent dark studio navigation */
    [data-testid="stSidebar"] {
        background: var(--ts-navy) !important;
        border-right: 1px solid #252d40 !important;
        min-width: 245px;
    }
    [data-testid="stSidebar"] > div {
        background: var(--ts-navy) !important;
    }
    [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
        padding: 1.9rem 1.05rem 2rem !important;
    }
    [data-testid="stSidebar"] .block-container {
        padding: 1rem !important;
    }
    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3 {
        color: #f5f7ff !important;
    }
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"] {
        color: #a8b1c5 !important;
    }
    [data-testid="stSidebar"] hr {
        border-color: #303748 !important;
        margin: 1.15rem 0 !important;
    }
    .ts-brand-lockup {
        display: flex;
        align-items: center;
        gap: 12px;
        margin: .12rem 0 2rem;
        color: #f7f8ff;
    }
    .ts-brand-icon {
        display: grid;
        place-items: center;
        width: 38px;
        height: 38px;
        font-size: 1.2rem;
        font-weight: 800;
        color: #273a77;
        background: #dce3ff;
        border-radius: 12px;
        box-shadow: 0 5px 15px #00000020;
    }
    .ts-brand-wordmark {
        font-family: 'Manrope', sans-serif;
        font-size: 1.05rem;
        font-weight: 800;
        letter-spacing: -.05em;
        line-height: 1.35;
    }
    .ts-brand-wordmark span {
        color: #8996b2;
        font-weight: 550;
    }
    .ts-brand-tagline {
        font-size: .65rem;
        color: #8995b1;
        letter-spacing: .105em;
        text-transform: uppercase;
        margin-top: 3px;
    }
    .ts-nav-label {
        margin: 1.55rem 0 .7rem;
        padding: 0 .65rem;
        font-size: .65rem;
        color: #77849e;
        letter-spacing: .16em;
        font-weight: 800;
    }
    [data-testid="stSidebar"] .stButton > button {
        display: flex;
        justify-content: flex-start;
        background: transparent !important;
        border: 1px solid transparent !important;
        color: #aab5c9 !important;
        border-radius: 10px !important;
        padding: .67rem .83rem !important;
        margin: .12rem 0;
        font-size: .8rem;
        font-weight: 570;
        box-shadow: none !important;
        min-height: 2.55rem;
        transition: background .15s ease, color .15s ease;
    }
    [data-testid="stSidebar"] .stButton > button:hover {
        background: #252e40 !important;
        color: #fff !important;
    }
    [data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background: #333f5b !important;
        color: #fff !important;
        border-left: 3px solid #a9b9ef !important;
        font-weight: 700;
    }
    [data-testid="stSidebar"] .stButton > button p {
        color: inherit !important;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] {
        background: #1d2535 !important;
        border: 1px solid #313a50 !important;
        border-radius: 11px !important;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] summary,
    [data-testid="stSidebar"] [data-testid="stExpander"] summary p {
        color: #c9d3e6 !important;
    }
    [data-testid="stSidebar"] [data-testid="stProgress"] [role="progressbar"] {
        background: #a6b8f5 !important;
    }
    [data-testid="stSidebar"] .ts-projectbar {
        background: #222b3d;
        border: 1px solid #33405b;
        box-shadow: none;
    }
    [data-testid="stSidebar"] .ts-projectbar strong { color: #f3f6fc; }
    [data-testid="stSidebar"] .ts-projectbar .ts-muted { color: #a1aec8; }

    /* Topbar, workspace heading, project context */
    .ts-topline {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 1rem;
        padding: .25rem 0 1.25rem;
        margin-bottom: 1.95rem;
        border-bottom: 1px solid var(--ts-line);
        color: #919bac;
        font-size: .66rem;
        letter-spacing: .14em;
        font-weight: 750;
    }
    .ts-topline-right {
        display: inline-flex;
        align-items: center;
        gap: .55rem;
        color: #637d6d;
        white-space: nowrap;
    }
    .ts-signal {
        width: 7px;
        height: 7px;
        background: #67a686;
        border-radius: 50%;
        display: inline-block;
    }
    .ts-eyebrow {
        color: var(--ts-brand);
        font-size: .7rem;
        font-weight: 800;
        letter-spacing: .17em;
        text-transform: uppercase;
        margin: .2rem 0 .55rem;
    }
    .ts-projectbar {
        padding: 1.05rem 1.22rem;
        background: var(--ts-paper);
        border: 1px solid var(--ts-line);
        border-radius: 13px;
        margin: 1rem 0 1.65rem;
        box-shadow: 0 6px 24px #27395a05;
    }
    .ts-projectbar strong {
        font-size: 1rem;
        font-weight: 750;
        color: var(--ts-ink);
    }
    .ts-main-project {
        border-left: 3px solid #7e93cb;
    }
    .ts-muted {
        font-size: .78rem;
        color: #8893a5;
        line-height: 1.8;
    }

    /* Signature dashboard */
    .ts-hero {
        min-height: 232px;
        position: relative;
        display: flex;
        align-items: center;
        overflow: hidden;
        margin: 1.55rem 0 1.85rem;
        padding: clamp(1.55rem, 3vw, 2.65rem);
        border-radius: 19px;
        color: #fff;
        background: radial-gradient(circle at 85% 46%, #536590 0%, #35405d 25%, transparent 49%), linear-gradient(110deg, #1b2435, #252e44);
        box-shadow: 0 18px 45px #2b334b19;
    }
    .ts-hero::before {
        content: "";
        position: absolute;
        width: 260px;
        height: 260px;
        right: 3%;
        top: -8px;
        border: 1px solid #d5ddf24d;
        border-radius: 50%;
        box-shadow: 0 0 0 29px #b3c2ef12, 0 0 0 70px #b3c2ef09, 0 0 0 111px #b3c2ef06;
        pointer-events: none;
    }
    .ts-hero::after {
        content: "";
        position: absolute;
        width: 110px;
        height: 171px;
        right: 13%;
        top: 38px;
        transform: rotate(-18deg);
        border: 1px solid #e3e7ff66;
        border-radius: 56% 56% 14% 14%;
        background: linear-gradient(115deg, #ffffff0b, #c6d2f12b, #ffffff08);
        pointer-events: none;
    }
    .ts-hero-content { position: relative; z-index: 1; max-width: 65%; }
    .ts-hero-kicker {
        font-size: .66rem;
        letter-spacing: .18em;
        font-weight: 750;
        color: #bdc9e9;
    }
    .ts-hero h2 {
        color: #fff !important;
        font-size: clamp(1.8rem, 3.3vw, 2.8rem) !important;
        margin: 1rem 0 .65rem !important;
        line-height: 1.15 !important;
        letter-spacing: -.048em !important;
    }
    .ts-hero p { color: #bfc9dd; font-size: .85rem; line-height: 1.7; margin: 0; }
    .ts-section-heading {
        margin: 2rem 0 .9rem;
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: 1rem;
    }
    .ts-section-heading h3 {
        font-size: 1.1rem;
        font-weight: 800;
        margin: 0;
        letter-spacing: -.035em;
    }
    .ts-section-heading span {
        color: #8893a4;
        font-size: .72rem;
    }
    .ts-next {
        position: relative;
        background: #fff;
        border: 1px solid #e2e6ee;
        border-radius: 13px;
        padding: 1.45rem 1.5rem;
        margin: .7rem 0;
        box-shadow: 0 5px 20px #29354d05;
    }
    .ts-next::before {
        content: "";
        position: absolute;
        left: 0;
        top: 1.6rem;
        bottom: 1.6rem;
        width: 3px;
        border-radius: 3px;
        background: #7285c0;
    }
    .ts-next-title {
        font-family: 'Manrope', sans-serif;
        font-size: 1.15rem;
        font-weight: 750;
        color: #252c3c;
        letter-spacing: -.035em;
        margin: .35rem 0;
    }
    div[data-testid="stMetric"] {
        background: #fff;
        border: 1px solid var(--ts-line);
        border-radius: 13px;
        padding: 1.15rem 1.35rem !important;
        box-shadow: 0 6px 20px #2e3e5d05;
        min-height: 115px;
    }
    div[data-testid="stMetric"] [data-testid="stMetricLabel"] {
        color: #7f8a9a;
        font-size: .78rem;
        font-weight: 600;
    }
    div[data-testid="stMetric"] [data-testid="stMetricValue"] {
        color: var(--ts-ink);
        font-family: 'Manrope', sans-serif;
        font-size: 2.05rem !important;
        font-weight: 800;
        letter-spacing: -.05em;
    }
    .ts-episode-title {
        font-family: 'Manrope', sans-serif;
        font-size: .95rem;
        font-weight: 750;
        line-height: 1.45;
        min-height: 2.6rem;
        color: #242d40;
        margin: .65rem 0 .7rem;
    }
    .ts-episode-kicker {
        font-size: .65rem;
        letter-spacing: .14em;
        color: #7786ac;
        font-weight: 800;
    }
    .ts-episode-meta {
        font-size: .72rem;
        color: #8a94a7;
        line-height: 1.7;
    }
    .ts-pipeline-grid {
        display: grid;
        grid-template-columns: repeat(6, minmax(0,1fr));
        gap: .75rem;
        padding: 1.25rem;
        background: #fff;
        border: 1px solid var(--ts-line);
        border-radius: 13px;
    }
    .ts-pipeline-item { min-width: 0; }
    .ts-step-number {
        display: grid;
        place-items: center;
        width: 33px;
        height: 33px;
        border-radius: 10px;
        background: #edf0f6;
        color: #66758f;
        font-weight: 800;
        font-size: .76rem;
        margin-bottom: .85rem;
    }
    .ts-pipeline-item.is-ready .ts-step-number {
        background: #e2e9fa;
        color: #4964a5;
    }
    .ts-step-label {
        font-size: .73rem;
        font-weight: 750;
        color: #384359;
        line-height: 1.4;
        overflow-wrap: anywhere;
    }
    .ts-step-sub {
        color: #9aa3b2;
        font-size: .64rem;
        margin-top: .2rem;
    }
    /* Production workspace: calm forms, readable writing, clear actions */
    [data-testid="stMain"] .stButton > button[kind="primary"] {
        background: #445b9a !important;
        border-color: #445b9a !important;
        color: #fff !important;
        box-shadow: 0 5px 12px #354b8820;
    }
    [data-testid="stMain"] .stButton > button {
        border-radius: 9px !important;
        font-weight: 650;
        min-height: 2.65rem;
        transition: transform .14s ease, box-shadow .14s ease;
    }
    [data-testid="stMain"] .stButton > button:hover {
        transform: translateY(-1px);
        box-shadow: 0 5px 13px #222d4812;
    }
    [data-testid="stMain"] [data-testid="stVerticalBlockBorderWrapper"] > div {
        border-radius: 13px !important;
    }
    [data-testid="stMain"] [data-testid="stExpander"] {
        background: #fff;
        border-color: var(--ts-line);
        border-radius: 11px;
    }
    [data-testid="stMain"] [data-testid="stTextInput"] input,
    [data-testid="stMain"] [data-testid="stTextArea"] textarea,
    [data-testid="stMain"] [data-baseweb="select"] > div {
        border-radius: 9px !important;
    }
    [data-testid="stMain"] [role="radiogroup"] {
        background: #fff;
        border: 1px solid var(--ts-line);
        border-radius: 10px;
        padding: .7rem .85rem;
    }
    [data-testid="stMain"] [data-testid="stAlert"] {
        border-radius: 11px;
    }
    [data-testid="stMain"] [data-testid="stProgress"] {
        border-radius: 99px;
    }
    @media (max-width: 850px) {
        .ts-pipeline-grid { grid-template-columns: repeat(3,minmax(0,1fr)); gap: 1.15rem; }
        .ts-hero-content { max-width: 78%; }
        .ts-hero::before { right: -120px; }
        .ts-hero::after { right: -20px; }
        .ts-topline { font-size: .57rem; }
    }
    @media (max-width: 550px) {
        .block-container { padding-left: 1rem !important; padding-right: 1rem !important; }
        .ts-topline-right { display: none; }
        .ts-hero { min-height: 190px; padding: 1.45rem; }
        .ts-hero-content { max-width: 93%; }
        .ts-hero h2 { font-size: 1.8rem !important; }
        .ts-hero::before, .ts-hero::after { opacity: .23; }
        .ts-pipeline-grid { grid-template-columns: repeat(2,minmax(0,1fr)); }
        .ts-section-heading { align-items: flex-start; flex-direction: column; gap: .25rem; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

MAIN_SECTIONS = [
    "🏠 Home",
    "📋 Story Checklist",
    "📚 Story Style & Research",
    "✍️ Story & Script",
    "🎨 Visual Bible",
    "🎙️ Audio",
    "🎞️ Scene Production",
    "📺 YouTube",
    "📦 Export",
    "🗃️ Archive",
]

PIPELINE_SECTIONS = [
    "📚 Story Style & Research",
    "✍️ Story & Script",
    "🎨 Visual Bible",
    "🎙️ Audio",
    "🎞️ Scene Production",
    "📺 YouTube",
    "📦 Export",
]

if "main_section" not in st.session_state:
    st.session_state.main_section = "🏠 Home"

try:
    if not using_neon() or not st.session_state.get("_neon_workspace_ready"):
        init_db()
        if using_neon():
            st.session_state["_neon_workspace_ready"] = True
except Exception:
    st.error("The workspace database is unavailable or its migration is still being verified.")
    st.stop()
st.session_state["_toonscripture_db_degraded"] = False


# =========================================================
# CLOUD WORKSPACE
# =========================================================

if using_cloud_database() and not st.session_state.get("_catalog_seed_checked"):
    try:
        seed_catalog_if_empty()
        st.session_state["_catalog_seed_checked"] = True
    except Exception:
        st.warning(
            "Your workspace opened, but the story catalogue could not be prepared automatically. "
            "You can still upload the planning spreadsheet from Home."
        )


# =========================================================
# HELPERS
# =========================================================

def style_prepared_or_legacy(project):
    if not project:
        return False
    brief = load_json(project, "style_brief_json", {})
    if isinstance(brief, dict) and brief.get("status") == "ready":
        return True
    return any(bool(project.get(key)) for key in (
        "treatment_json", "writer_room_json", "script_json",
        "character_bible_json", "scenes_json", "package_json"
    ))


def project_progress(project):
    checks = [
        style_prepared_or_legacy(project),
        bool(project.get("treatment_json")),
        bool(project.get("script_json")),
        bool(project.get("critique_json")),
        bool(project.get("character_bible_json")),
        bool(project.get("scenes_json")),
        bool(project.get("package_json")),
    ]
    return sum(checks), len(checks)


def next_step(project):
    if not project:
        return "Choose a story and create an episode."
    if not style_prepared_or_legacy(project):
        return "Prepare your story style and reference research."
    if not project.get("treatment_json"):
        return "Create the story treatment."
    if not project.get("script_json"):
        return "Write the narration script."
    if not project.get("critique_json"):
        return "Run the retention review."
    if not project.get("character_bible_json"):
        return "Build the Visual Bible so characters and locations stay consistent."
    if not project.get("scenes_json"):
        return "Break the episode into production scenes."
    if not project.get("package_json"):
        return "Create the YouTube title, thumbnail direction and description."
    return "This episode is fully prepared for production and publishing."


def render_episode_preparation(project):
    script = load_json(project, "script_json", {})
    ready_to_review = bool(script and load_json(project, "critique_json", {}))
    approval = None
    voice_id = "Algenib"
    project_id = project["id"]

    with st.container(border=True):
        st.subheader("YouTube episode preparation")
        if ready_to_review:
            fingerprint = script_fingerprint(script)
            recordings = list_project_assets(project_id, "narration_audio")
            metadata = load_json(recordings[0], "metadata_json", {}) if recordings else {}
            if (
                metadata.get("script_fingerprint") == fingerprint
                and audio_runtime_report(metadata.get("duration_seconds"), project["target_minutes"])["matches_target"]
                and all(project.get(key) for key in ("character_bible_json", "scenes_json", "package_json"))
            ):
                st.success("Production assets and the YouTube package are ready to export.")
                return

            if st.button("Open script and retention review", key=f"open_review_{project_id}"):
                st.session_state.story_step = "3. Check viewer retention"
                st.session_state.main_section = "✍️ Story & Script"
                st.rerun()
            if st.checkbox(
                "I reviewed this version of the script and approve it for production",
                key=f"approve_preparation_{project_id}_{fingerprint}",
            ):
                approval = fingerprint
            voices = {entry["id"]: entry["display_name"] for entry in list_tts_voices()}
            voice_ids = list(voices)
            voice_id = st.selectbox(
                "Narrator voice for new audio",
                voice_ids,
                index=voice_ids.index("Algenib"),
                format_func=voices.__getitem__,
                key=f"preparation_voice_{project_id}",
            )
            st.caption("Prepares the Visual Bible, narration, Flow scene prompts, and YouTube metadata.")
            label = "Prepare production assets"
        else:
            st.caption("Prepares the research, treatment, master script, and retention review.")
            label = "Prepare script for review"

        if st.button(
            label, key=f"run_preparation_{project_id}", disabled=ready_to_review and approval is None,
        ):
            with st.status("Preparing episode", expanded=True) as status:
                try:
                    prepare_youtube_episode(
                        project_id, approved_script=approval, voice_id=voice_id, progress=st.write,
                    )
                except EpisodePreparationPaused as exc:
                    status.update(label="Episode preparation paused", state="error")
                    st.warning(str(exc))
                except Exception:
                    status.update(label="Episode preparation stopped", state="error")
                    st.error("Resume preparation to retry the unfinished stage.")
                else:
                    status.update(label="Episode preparation complete", state="complete")
                    if approval is None:
                        st.session_state.story_step = "3. Check viewer retention"
                        st.session_state.main_section = "✍️ Story & Script"
                    else:
                        st.session_state.main_section = "📦 Export"
                    st.rerun()


def go_to_story_step(value):
    st.session_state["story_step"] = value


def go_to_main_section(value):
    st.session_state["main_section"] = value


def render_youtube_handoff(project, bundle, project_json, production_text):
    project_id = project["id"]
    recordings = list_project_assets(project_id, "narration_audio")
    recording = recordings[0] if recordings else {}
    storage_path = recording.get("storage_path") or ""
    metadata = load_json(recording, "metadata_json", {})
    report = check_handoff(bundle, metadata)

    st.subheader("Free YouTube workflow")
    st.write("Package the saved script, scene prompts, narration, and YouTube metadata for local editing.")
    st.caption(f"{report['scene_count']} saved scene prompts")
    if report["issues"]:
        st.warning("Before final editing")
        for issue in report["issues"]:
            st.write(f"• {issue}")
    else:
        st.success("The saved script, narration, scene plan, and YouTube metadata passed the handoff checks.")

    include_audio = st.checkbox(
        "Include saved WAV and a cover for offline review",
        value=bool(storage_path),
        disabled=not storage_path,
        key=f"handoff_audio_{project_id}",
    )
    snapshot = (
        project_id, sha256(project_json).hexdigest(), sha256(production_text).hexdigest(),
        storage_path, recording.get("id"), include_audio,
    )
    saved = st.session_state.get("youtube_handoff")
    if saved and saved[0] != snapshot:
        st.session_state.pop("youtube_handoff")
        saved = None
    if st.button("Build YouTube review bundle", key=f"handoff_build_{project_id}"):
        saved = None
        st.session_state.pop("youtube_handoff", None)
        try:
            with st.spinner("Building from saved files…"):
                narration = None
                if include_audio and storage_path:
                    if recording.get("project_id") != project_id or storage_path.partition("/")[0] != project_id:
                        raise ValueError("The recording path does not match this episode.")
                    narration = download_project_asset(storage_path, max_bytes=MAX_NARRATION_BYTES)
                archive = build_youtube_handoff(
                    bundle, project_json, production_text, metadata, narration=narration,
                )
        except Exception:
            st.error("The bundle could not be built. Retry or clear the WAV option to export the text files.")
        else:
            saved = (snapshot, archive)
            st.session_state["youtube_handoff"] = saved
    if saved:
        st.download_button(
            "Download YouTube review bundle",
            data=saved[1],
            file_name=f"toonscripture-{project_id}-youtube-review.zip",
            mime="application/zip",
            on_click="ignore",
            key=f"handoff_download_{project_id}",
        )

    st.caption("After editing the final video, upload it as Private in YouTube Studio for review.")
    st.link_button("Open YouTube Studio", "https://studio.youtube.com/")


def render_project_card(project):
    if not project:
        st.info("No episode selected yet.")
        return

    done, total = project_progress(project)

    st.markdown(f"### {project['story_name']}")
    st.caption(
        f"{project.get('bible_reference') or 'Bible reference not set'} · "
        f"{project.get('target_minutes', 0)} min"
    )
    st.progress(done / total, text=f"{done} of {total} preparation stages complete")

    st.markdown("**What should I do next?**")
    st.write(next_step(project))


def show_script(script):
    if not script:
        st.info("The script has not been written yet.")
        return

    if script.get("hook"):
        st.markdown("## Opening hook")
        st.write(script["hook"])
        st.divider()

    sections = script.get("sections", [])
    for i, section in enumerate(sections):
        title = section.get("name") or f"Section {i + 1}"
        st.markdown(f"## {title}")

        if section.get("purpose"):
            st.caption(section["purpose"])

        if section.get("narration"):
            st.write(section["narration"])

        dialogue = section.get("dialogue")
        if dialogue:
            st.markdown("**Dialogue**")
            for line in dialogue if isinstance(dialogue, list) else [dialogue]:
                st.write(line)

        st.divider()

    if script.get("closing"):
        st.markdown("## Closing")
        st.write(script["closing"])


def resilient_list_projects():
    """Keep the workspace navigable during a brief Supabase API/DNS outage."""
    try:
        projects = list_projects()
        st.session_state["_toonscripture_projects_cache"] = projects
        return projects
    except Exception as exc:
        st.session_state["_toonscripture_db_degraded"] = True
        st.session_state["_toonscripture_db_error"] = (
            f"{type(exc).__name__}: {str(exc)[:240]}"
        )
        return st.session_state.get("_toonscripture_projects_cache", [])


def resilient_catalog_summary():
    try:
        summary = catalog_summary()
        st.session_state["_toonscripture_catalog_summary_cache"] = summary
        return summary
    except Exception as exc:
        st.session_state["_toonscripture_db_degraded"] = True
        st.session_state["_toonscripture_db_error"] = (
            f"{type(exc).__name__}: {str(exc)[:240]}"
        )
        return st.session_state.get(
            "_toonscripture_catalog_summary_cache",
            {
                "people_total": 0, "women_total": 0, "men_total": 0,
                "high_priority": 0, "series_total": 0,
            },
        )


def resilient_catalog_progress_summary():
    try:
        progress = catalog_progress_summary()
        st.session_state["_toonscripture_catalog_progress_cache"] = progress
        return progress
    except Exception as exc:
        st.session_state["_toonscripture_db_degraded"] = True
        st.session_state["_toonscripture_db_error"] = (
            f"{type(exc).__name__}: {str(exc)[:240]}"
        )
        return st.session_state.get(
            "_toonscripture_catalog_progress_cache",
            {"total": 0, "completed": 0, "in_progress": 0, "not_started": 0},
        )


def resilient_get_project(project_id):
    """Use the last successfully loaded project if Supabase briefly drops."""
    if not project_id:
        return None
    try:
        project = get_project(project_id)
        if project:
            cache = st.session_state.setdefault("_toonscripture_project_cache", {})
            cache[project_id] = project
        return project
    except Exception as exc:
        st.session_state["_toonscripture_db_degraded"] = True
        st.session_state["_toonscripture_db_error"] = (
            f"{type(exc).__name__}: {str(exc)[:240]}"
        )
        cached = st.session_state.get(
            "_toonscripture_project_cache", {}
        ).get(project_id)
        if cached:
            return cached
        return next(
            (
                item for item in st.session_state.get(
                    "_toonscripture_projects_cache", []
                )
                if item.get("id") == project_id
            ),
            None,
        )


def current_project():
    projects = [
        p for p in resilient_list_projects()
        if (p.get("status") or "") != "archived"
    ]
    if st.session_state.get("_toonscripture_db_degraded"):
        st.warning(
            "The database connection is temporarily unavailable. "
            "Showing the last loaded workspace where possible; your saved stories are not deleted. "
            "Refresh in a moment to reconnect."
        )
    if not projects:
        return None

    ids = [p["id"] for p in projects]
    labels = {
        p["id"]: f"{p['story_name']} · {p.get('target_minutes', 0)} min"
        for p in projects
    }

    preferred = st.session_state.get("project_id")
    index = ids.index(preferred) if preferred in ids else 0

    if len(projects) == 1:
        chosen = ids[0]
    else:
        chosen = st.selectbox(
            "Switch episode",
            ids,
            index=index,
            format_func=lambda pid: labels[pid],
            help="Choose another episode to continue working on.",
        )

    st.session_state.project_id = chosen
    selected_project = next(p for p in projects if p["id"] == chosen)
    st.session_state.setdefault("_toonscripture_project_cache", {})[chosen] = selected_project
    return selected_project


# =========================================================
# SIDEBAR
# =========================================================

with st.sidebar:
    st.markdown(
        """
        <div class="ts-brand-lockup">
            <div class="ts-brand-icon">✦</div>
            <div>
                <div class="ts-brand-wordmark">toonScripture <span>OS</span></div>
                <div class="ts-brand-tagline">Creative production studio</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    project = current_project()

    if project:
        done, total = project_progress(project)
        st.markdown(
            f"""
            <div class="ts-projectbar">
                <div class="ts-eyebrow">Current episode</div>
                <strong>{escape(str(project['story_name']))}</strong><br>
                <span class="ts-muted">
                    {escape(str(project.get('bible_reference') or 'Bible reference not set'))} ·
                    {escape(str(project.get('target_minutes', 0)))} min
                </span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.progress(done / total)
        st.caption(f"{done}/{total} production stages prepared")
    else:
        st.caption("No active episode.")

    st.markdown(
        '<div class="ts-nav-label">WORKSPACE</div>',
        unsafe_allow_html=True,
    )

    if st.button(
        "⌂  Dashboard",
        use_container_width=True,
        type="primary" if st.session_state.main_section == "🏠 Home" else "secondary",
        key="nav_home",
    ):
        st.session_state.main_section = "🏠 Home"
        st.rerun()

    st.markdown(
        '<div class="ts-nav-label">CREATIVE STUDIO</div>',
        unsafe_allow_html=True,
    )

    stage_labels = {
        "📚 Story Style & Research": "00  Story Style & Research",
        "✍️ Story & Script": "01  Story & Script",
        "🎨 Visual Bible": "02  Visual Bible",
        "🎙️ Audio": "03  Narration Audio",
        "🎞️ Scene Production": "04  Scene Production",
        "📺 YouTube": "05  YouTube Package",
        "📦 Export": "06  Export",
    }

    for section in PIPELINE_SECTIONS:
        if st.button(
            stage_labels[section],
            use_container_width=True,
            type="primary" if st.session_state.main_section == section else "secondary",
            key=f"nav_{section}",
        ):
            st.session_state.main_section = section
            st.rerun()

    st.divider()

    st.markdown(
        '<div class="ts-nav-label">LIBRARY & TOOLS</div>',
        unsafe_allow_html=True,
    )
    utility_left, utility_right = st.columns(2)
    with utility_left:
        if st.button(
            "Checklist",
            use_container_width=True,
            key="nav_checklist",
        ):
            st.session_state.main_section = "📋 Story Checklist"
            st.rerun()
    with utility_right:
        if st.button(
            "Archive",
            use_container_width=True,
            key="nav_archive",
        ):
            st.session_state.main_section = "🗃️ Archive"
            st.rerun()

    if project:
        with st.expander("Episode actions"):
            st.caption(next_step(project))
            if st.button(
                "Archive current story",
                use_container_width=True,
                key=f"archive_current_story_{project['id']}",
            ):
                set_project_status(project["id"], "archived")
                st.session_state.pop("project_id", None)
                st.session_state.main_section = "🗃️ Archive"
                st.rerun()

    with st.expander("⚙️ System"):
        st.caption(
            "Most people will not need to change anything here."
        )
        st.caption("UI foundation: isolated single-page renderer")

        if _api_key():
            count = _api_key_count()
            st.success("Gemini API keys are configured", icon="✅")
            st.caption(
                f"{count} configured Gemini project"
                + ("s" if count != 1 else "")
            )

            if _openrouter_key():
                st.success("OpenRouter API key is configured", icon="✅")
                st.caption("Use the connection test below to check actual provider availability.")
            else:
                st.error("OpenRouter Free AI is NOT connected")
                st.caption(
                    "Render is not detecting OPENROUTER_API_KEY in the running service."
                )

            if _anthropic_key():
                st.success("Claude creative writing is connected", icon="✅")
                st.caption(
                    "Claude can join Gemini and OpenRouter in the creative writers' room."
                )
            else:
                st.caption(
                    "Claude is optional. Gemini and OpenRouter Free AI already "
                    "collaborate on scripts and retention without it."
                )

            if "_ai_usage_cache" not in st.session_state:
                st.session_state["_ai_usage_cache"] = ai_usage_today()

            if st.button(
                "Refresh AI activity",
                use_container_width=True,
                key="refresh_api_usage",
            ):
                st.session_state["_ai_usage_cache"] = ai_usage_today()

            usage_rows = {
                row["project_name"]: row
                for row in st.session_state.get("_ai_usage_cache", [])
            }

            st.markdown("### AI provider status")
            st.caption(
                "This shows ToonScripture's recorded calls and last result. "
                "It does not pretend to be Google's exact remaining quota."
            )

            provider_rows = [
                ("Project A · Shape story", "GEMINI_API_KEY_A"),
                ("Project B · Write script", "GEMINI_API_KEY_B"),
                ("Project C · Retention", "GEMINI_API_KEY_C"),
                ("Project D · Spare", "GEMINI_API_KEY_D"),
                ("Project E · Scenes", "GEMINI_API_KEY_E"),
                ("Project F · YouTube", "GEMINI_API_KEY_F"),
                ("Project G · Audio", "GEMINI_API_KEY_G"),
                ("Project H · Frame review", "GEMINI_API_KEY_H"),
                ("Project I · Visual Bible", "GEMINI_API_KEY_I"),
                ("OpenRouter Free AI", "OPENROUTER_FREE_AI"),
                ("Anthropic Claude", "ANTHROPIC_CLAUDE"),
            ]

            for label, key_name in provider_rows:
                row = usage_rows.get(key_name, {})

                if key_name == "OPENROUTER_FREE_AI" and not row:
                    row = usage_rows.get("OPENROUTER_QWEN_FREE", {})

                requests_used = int(row.get("requests", 0) or 0)
                http_status = row.get("last_http_status")
                last_status = row.get("last_status")

                if http_status == 429:
                    state = "LIMIT REACHED"
                elif http_status in (400, 401, 403):
                    state = "KEY / ACCESS ERROR"
                elif http_status == 503:
                    state = "PROVIDER BUSY"
                elif last_status == "success":
                    state = "WORKING"
                elif last_status:
                    state = "ERROR"
                else:
                    state = "NO RECORDED CALLS"

                st.markdown(
                    f"**{label}** · {state}"
                )
                st.caption(
                    f"{requests_used} recorded calls"
                    + (
                        f" · Last section: {row.get('last_section')}"
                        if row.get("last_section")
                        else ""
                    )
                    + (
                        f" · HTTP {http_status}"
                        if http_status is not None
                        else ""
                    )
                )

            st.caption(
                "Gemini daily limits reset at midnight Pacific time. "
                "Access/key errors do not fix themselves by waiting."
            )

            st.markdown("### Retention API connection test")
            st.caption(
                "Run a small, on-demand test of Gemini C, Gemini D and OpenRouter. "
                "API keys stay on the server and are never displayed. "
                "Each test uses a small amount of provider quota."
            )
            if st.button(
                "Test retention API connections",
                use_container_width=True,
                key="test_retention_api_connections",
            ):
                with st.spinner("Checking the configured AI connections..."):
                    st.session_state["retention_connection_test"] = (
                        diagnose_retention_connections()
                    )
            for check in st.session_state.get("retention_connection_test", []):
                display_name = check["provider"].replace("GEMINI_API_KEY_", "Gemini ")
                label = f"{display_name}: {check['status']}"
                if check["status"] == "WORKING":
                    st.success(label)
                elif check["status"] in ("TIMED OUT", "PROVIDER_UNAVAILABLE", "RATE_LIMITED"):
                    st.warning(label)
                else:
                    st.error(label)
            if st.session_state.get("retention_connection_test"):
                st.caption(
                    "A successful smoke test confirms basic API access, not that "
                    "every long script or rewrite will succeed."
                )

            with st.expander("Which AI project does each section use?"):
                st.write("**Shape the story** → Project A")
                st.write("**Write the script** → Project B")
                st.write("**Viewer retention** → OpenRouter, then Project D if needed")
                st.caption("Project C is listed for diagnostics because it previously returned HTTP 400.")
                st.write("**Visual Bible** → Project I")
                st.write("**Scene Production** → Project E")
                st.write("**YouTube package** → Project F")
                st.write("**Narration Audio** → Project G")
                st.write("**Frame review** → Project H")
                st.write("**Project D** → Reserved spare")
        else:
            st.warning(
                "AI is not configured on the server yet. "
                "Once it is configured, you will not need to paste an API key into ToonScripture."
            )






    st.markdown(
        '<div style="padding:12px 4px;text-align:center;font-size:12px;opacity:.65;">Website by <a href="https://triskelion.vercel.app" target="_blank" rel="noopener noreferrer">Triskelion Inc.</a></div>',
        unsafe_allow_html=True,
    )

@st.dialog("Start a new episode", width="large")
def start_new_episode_dialog():
    selected_series_filter = st.session_state.get("selected_series_filter", "")

    if selected_series_filter:
        st.info(f"Showing stories from: {selected_series_filter}")
        if st.button("Show all stories", key="dialog_clear_series_filter"):
            st.session_state.pop("selected_series_filter", None)
            st.rerun()

    search = st.text_input(
        "Search the catalogue",
        placeholder="Example: Daniel, Esther, Moses, Ruth...",
        key="dialog_catalog_search",
    )

    structured = list_catalog_stories(search=search, limit=1000)

    if structured:
        st.markdown("### Production stories")
        structured_choices = {
            row["id"]: (
                f"{row['story_title']} · "
                f"{int(row.get('episode_count') or 1)} episode"
                + ("s" if int(row.get("episode_count") or 1) != 1 else "")
            )
            for row in structured
        }

        story_id = st.selectbox(
            "Choose a structured story",
            list(structured_choices.keys()),
            format_func=lambda sid: structured_choices[sid],
            key="dialog_structured_story",
        )
        selected_story = next(
            row for row in structured if row["id"] == story_id
        )
        episodes = list_story_episodes(story_id)

        if episodes:
            episode_choices = {
                row["id"]: row.get("display_title") or row.get("episode_title")
                for row in episodes
            }
            episode_id = st.selectbox(
                "Choose the episode",
                list(episode_choices.keys()),
                format_func=lambda eid: episode_choices[eid],
                key="dialog_structured_episode",
            )
            selected_episode = next(
                row for row in episodes if row["id"] == episode_id
            )

            st.caption(
                selected_episode.get("narrative_scope")
                or selected_story.get("structure_reason")
                or ""
            )

            episode_title = selected_episode.get("display_title") or selected_episode.get("episode_title")
            bible_reference = (
                selected_episode.get("bible_reference")
                or selected_story.get("bible_references")
                or ""
            )
            recommended = selected_episode.get("recommended_runtime_minutes") or 8
            runtime_options = [4.0, 6.0, 8.0, 10.0, 12.0, 15.0]
            try:
                runtime_default = min(
                    runtime_options,
                    key=lambda value: abs(value - float(recommended)),
                )
            except Exception:
                runtime_default = 8.0

            runtime = st.select_slider(
                "How long should the episode be?",
                options=runtime_options,
                value=runtime_default,
                format_func=lambda x: f"{int(x)} minutes",
                key="dialog_structured_runtime",
            )

            if st.button(
                "Create this structured episode",
                type="primary",
                use_container_width=True,
                key="dialog_create_structured_episode",
            ):
                pid = create_project(
                    episode_title,
                    bible_reference,
                    runtime,
                    "long_form",
                )
                link_project(
                    pid,
                    episode_title=episode_title,
                )
                link_project_to_episode(
                    pid,
                    story_id=story_id,
                    episode_id=episode_id,
                )
                st.session_state.project_id = pid
                st.session_state.main_section = "📚 Story Style & Research"
                st.rerun()

        st.divider()

    with st.expander(
        "Character catalogue / stories not structured yet",
        expanded=not bool(structured),
    ):
        rows = list_catalog_people(
            search=search,
            playlist=selected_series_filter or "",
            limit=1000,
        )
        rows = [
            row for row in rows
            if (row.get("production_status") or "not_started") != "completed"
        ]

        if rows:
            choices = {
                row["id"]: (
                    f"{row['name']} · "
                    f"{row.get('bible_references') or 'Bible reference not set'}"
                )
                for row in rows
            }

            selected_id = st.selectbox(
                "Choose a story or character",
                list(choices.keys()),
                format_func=lambda cid: choices[cid],
                key="dialog_story_choice",
            )

            selected = next(row for row in rows if row["id"] == selected_id)

            st.markdown(f"### {selected['name']}")
            if selected.get("story_role"):
                st.write(selected["story_role"])

            info1, info2, info3 = st.columns(3)
            with info1:
                st.markdown("**Bible**")
                st.write(selected.get("bible_references") or "Not set")
            with info2:
                st.markdown("**Priority**")
                st.write(selected.get("priority") or "Not set")
            with info3:
                st.markdown("**Series**")
                st.write(selected.get("playlist_series") or "Not assigned")

            if st.button(
                "Let Story Architect structure this entry",
                use_container_width=True,
                key="dialog_analyze_story",
            ):
                with st.spinner("Deciding whether this needs one, two or three episodes..."):
                    result = analyze_catalog_person_structure(selected_id)
                story = result.get("story") or {}
                episode_count = int(story.get("episode_count") or 1)
                st.success(
                    f"Structured as {episode_count} episode"
                    + ("s." if episode_count != 1 else ".")
                )
                st.rerun()

            episode_title = st.text_input(
                "Episode title",
                value=selected["name"],
                help="You can still create an episode directly before structuring it.",
                key="dialog_episode_title",
            )
            bible_reference = st.text_input(
                "Bible reference",
                value=selected.get("bible_references") or "",
                key="dialog_bible_reference",
            )
            runtime = st.select_slider(
                "Target length",
                options=[4.0, 6.0, 8.0, 10.0, 12.0, 15.0],
                value=8.0,
                format_func=lambda x: f"{int(x)} minutes",
                key="dialog_runtime",
            )

            if st.button(
                "Create without structuring",
                use_container_width=True,
                key="dialog_create_episode",
            ):
                pid = create_project(
                    episode_title,
                    bible_reference,
                    runtime,
                    "long_form",
                )
                link_project(
                    pid,
                    person_id=selected_id,
                    episode_title=episode_title,
                )
                set_catalog_production_status(selected_id, "in_progress")
                st.session_state.project_id = pid
                st.session_state.main_section = "📚 Story Style & Research"
                st.rerun()
        else:
            st.warning("No matching story was found.")

    st.divider()
    st.markdown("### Or create one manually")

    manual_title = st.text_input(
        "Story title",
        key="dialog_manual_title",
        placeholder="Example: Daniel in the Lions' Den",
    )
    manual_reference = st.text_input(
        "Bible reference",
        key="dialog_manual_reference",
        placeholder="Example: Daniel 6",
    )
    manual_runtime = st.select_slider(
        "Target length",
        options=[4.0, 6.0, 8.0, 10.0, 12.0, 15.0],
        value=8.0,
        format_func=lambda x: f"{int(x)} minutes",
        key="dialog_manual_runtime",
    )

    if st.button(
        "Create manual episode",
        use_container_width=True,
        key="dialog_create_manual",
    ):
        if not manual_title.strip():
            st.error("Enter a story title first.")
        else:
            pid = create_project(
                manual_title,
                manual_reference,
                manual_runtime,
                "long_form",
            )
            st.session_state.project_id = pid
            st.session_state.main_section = "📚 Story Style & Research"
            st.rerun()



# =========================================================
# WORKSPACE HEADER
# =========================================================

main_section = st.session_state.main_section

page_names = {
    "🏠 Home": "Dashboard",
    "📋 Story Checklist": "Story Checklist",
    "📚 Story Style & Research": "Story Style & Research",
    "✍️ Story & Script": "Story & Script",
    "🎨 Visual Bible": "Visual Bible",
    "🎙️ Audio": "Narration Audio",
    "🎞️ Scene Production": "Scene Production",
    "📺 YouTube": "YouTube Package",
    "📦 Export": "Export",
    "🗃️ Archive": "Archive",
}

section_kickers = {
    "🏠 Home": "YOUR CREATIVE WORKSPACE",
    "📋 Story Checklist": "THE STORY LIBRARY",
    "📚 Story Style & Research": "STORY REFERENCE LAB",
    "✍️ Story & Script": "DEVELOPMENT STUDIO",
    "🎨 Visual Bible": "WORLD BUILDING",
    "🎙️ Audio": "SOUND & NARRATION",
    "🎞️ Scene Production": "CINEMATIC PRODUCTION",
    "📺 YouTube": "PUBLISHING STUDIO",
    "📦 Export": "DELIVERY",
    "🗃️ Archive": "YOUR LIBRARY",
}
section_descriptions = {
    "🏠 Home": "Every story, every scene, one connected creative process.",
    "📋 Story Checklist": "Keep your Bible story catalogue organised and your production plans on track.",
    "📚 Story Style & Research": "Automatically match each new story to your saved storytelling references before writing.",
    "✍️ Story & Script": "Shape the narrative, collaborate with your writers' room, and refine each script.",
    "🎨 Visual Bible": "Design a consistent world of characters, locations, costumes, and props.",
    "🎙️ Audio": "Build the voice and atmosphere for your episode.",
    "🎞️ Scene Production": "Bring the script to life, one cinematic scene at a time.",
    "📺 YouTube": "Prepare the story for its audience.",
    "📦 Export": "Collect everything your production needs.",
    "🗃️ Archive": "Revisit stories that have already passed through your studio.",
}
st.markdown(
    '<div class="ts-topline"><span>TOONSCRIPTURE &nbsp;/&nbsp; STUDIO OS</span>'
    '<span class="ts-topline-right"><span class="ts-signal"></span> PRODUCTION WORKSPACE</span></div>',
    unsafe_allow_html=True,
)
st.markdown(
    f'<div class="ts-eyebrow">{section_kickers.get(main_section, "THE STUDIO")}</div>',
    unsafe_allow_html=True,
)
st.title("Production overview." if main_section == "🏠 Home" else page_names.get(main_section, "Workspace"))
st.caption(section_descriptions.get(main_section, ""))
if project:
    done, total = project_progress(project)
    header_treatment = load_json(project, "treatment_json", {})
    header_researched_refs = header_treatment.get(
        "researched_scripture_references",
        [],
    ) or []
    researched_suffix = (
        f" · +{len(header_researched_refs)} researched Bible references"
        if header_researched_refs
        else ""
    )

    # Build one compact HTML string: Markdown otherwise treats the indented
    # closing tag as a literal code block inside the project header.
    project_meta = (
        f"{escape(str(project.get('bible_reference') or 'Bible reference not set'))}"
        f" &nbsp;·&nbsp; {escape(str(project.get('target_minutes', 0)))} min"
        f" &nbsp;·&nbsp; {done}/{total} stages prepared"
        f"{escape(researched_suffix)}"
    )
    st.markdown(
        '<div class="ts-projectbar ts-main-project">'
        f'<strong>{escape(str(project["story_name"]))}</strong>'
        f'<div class="ts-muted">{project_meta}</div>'
        '</div>',
        unsafe_allow_html=True,
    )


# =========================================================
# SINGLE PAGE RENDER ROOT
# =========================================================
# Every workspace page is rendered inside this one replaceable container.
# This prevents Streamlit from leaving the previous page visible while a
# long-running generation request is in progress.
page_root = st.empty()
page_root.empty()

with page_root.container():
    # =========================================================
    # HOME
    # =========================================================

    if main_section == "🏠 Home":
        st.markdown(
            """
            <section class="ts-hero">
                <div class="ts-hero-content">
                    <div class="ts-hero-kicker">YOUR CREATIVE WORKSPACE</div>
                    <h2>Bring scripture<br>to the screen.</h2>
                    <p>Develop stories, shape their visual world and guide each
                    production from the first idea to its final export.</p>
                </div>
            </section>
            """,
            unsafe_allow_html=True,
        )

        summary = resilient_catalog_summary()
        if st.session_state.get("_toonscripture_db_degraded"):
            st.warning(
                "The database is temporarily unavailable. "
                "Showing cached catalogue information where available; refresh shortly to reconnect."
            )
        active_projects = [
            p for p in resilient_list_projects()
            if (p.get("status") or "") != "archived"
        ]

        st.markdown(
            '<div class="ts-section-heading"><h3>Studio at a glance</h3>'
            '<span>Live production overview</span></div>',
            unsafe_allow_html=True,
        )
        metric_cols = st.columns(3)
        metric_cols[0].metric("Active productions", len(active_projects))
        metric_cols[1].metric("Catalogue entries", summary["people_total"])
        metric_cols[2].metric("Story series", summary["series_total"])

        if project:
            st.markdown(
                '<div class="ts-section-heading"><h3>Continue where you left off</h3>'
                '<span>Your next creative milestone</span></div>',
                unsafe_allow_html=True,
            )
            st.markdown(
                f"""
                <div class="ts-next">
                    <div class="ts-eyebrow">NEXT ACTION</div>
                    <div class="ts-next-title">{escape(next_step(project))}</div>
                    <div class="ts-muted">
                        {escape(project['story_name'])} &nbsp;·&nbsp;
                        {escape(str(project.get('bible_reference') or 'Bible reference not set'))}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            next_destination = (
                "✍️ Story & Script"
                if style_prepared_or_legacy(project)
                else "📚 Story Style & Research"
            )
            if project.get("critique_json") and not project.get("character_bible_json"):
                next_destination = "🎨 Visual Bible"
            elif project.get("character_bible_json") and not list_project_assets(project["id"], "narration_audio"):
                next_destination = "🎙️ Audio"
            elif project.get("character_bible_json") and not project.get("scenes_json"):
                next_destination = "🎞️ Scene Production"
            elif project.get("scenes_json") and not project.get("package_json"):
                next_destination = "📺 YouTube"
            elif project.get("package_json"):
                next_destination = "📦 Export"

            if st.button(
                "Continue production →",
                type="primary",
                key="dashboard_continue",
            ):
                st.session_state.main_section = next_destination
                st.rerun()

            render_episode_preparation(project)

        if active_projects:
            st.markdown(
                '<div class="ts-section-heading"><h3>Your productions</h3>'
                '<span>Pick up a story or switch episodes</span></div>',
                unsafe_allow_html=True,
            )
            recent_columns = st.columns(min(3, len(active_projects)))
            for i, episode in enumerate(active_projects[:3]):
                with recent_columns[i]:
                    with st.container(border=True):
                        ep_done, ep_total = project_progress(episode)
                        st.markdown(
                            f'<div class="ts-episode-kicker">PRODUCTION {i + 1:02d}</div>'
                            f'<div class="ts-episode-title">{escape(episode["story_name"])}</div>'
                            f'<div class="ts-episode-meta">'
                            f'{escape(str(episode.get("bible_reference") or "Reference not set"))}'
                            f' &nbsp;·&nbsp; {escape(str(episode.get("target_minutes") or 0))} min'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                        st.progress(
                            ep_done / ep_total,
                            text=f"{ep_done} of {ep_total} stages ready",
                        )
                        if st.button(
                            "Open production ↗",
                            use_container_width=True,
                            key=f"dashboard_open_{episode['id']}",
                        ):
                            st.session_state.project_id = episode["id"]
                            st.session_state.main_section = (
                                "✍️ Story & Script"
                                if style_prepared_or_legacy(episode)
                                else "📚 Story Style & Research"
                            )
                            st.rerun()

        st.markdown(
            '<div class="ts-section-heading"><h3>The production pipeline</h3>'
            '<span>Seven connected creative stages</span></div>',
            unsafe_allow_html=True,
        )
        stage_progress = [
            ("Style & Research", bool(project and style_prepared_or_legacy(project)), "Prepare"),
            ("Story & Script", bool(project and project.get("script_json")), "Develop"),
            ("Visual Bible", bool(project and project.get("character_bible_json")), "Design"),
            ("Narration", bool(project and list_project_assets(project["id"], "narration_audio")), "Record"),
            ("Scenes", bool(project and project.get("scenes_json")), "Produce"),
            ("YouTube", bool(project and project.get("package_json")), "Package"),
            ("Export", bool(project and project.get("package_json")), "Deliver"),
        ]
        stage_tiles = []
        for index, (label, is_ready, caption) in enumerate(stage_progress, 1):
            stage_tiles.append(
                f'<div class="ts-pipeline-item {"is-ready" if is_ready else ""}">'
                f'<div class="ts-step-number">{index:02d}</div>'
                f'<div class="ts-step-label">{label}</div>'
                f'<div class="ts-step-sub">{caption}</div>'
                f'</div>'
            )
        st.markdown(
            '<div class="ts-pipeline-grid">' + "".join(stage_tiles) + '</div>',
            unsafe_allow_html=True,
        )

        st.markdown(
            '<div class="ts-section-heading"><h3>Start something new</h3>'
            '<span>Turn another Bible story into a production</span></div>',
            unsafe_allow_html=True,
        )
        if summary["people_total"] == 0:
            st.write(
                "Upload your ToonScripture planning spreadsheet once. "
                "Your stories will then live in the database for daily use."
            )
            upload = st.file_uploader(
                "Choose the planning spreadsheet",
                type=["xlsx"],
                key="catalog_upload",
                max_upload_size=MAX_CATALOG_UPLOAD_MB,
            )
            if upload and st.button(
                "Import my story catalogue",
                type="primary",
                use_container_width=True,
            ):
                try:
                    with st.spinner("Adding your stories to ToonScripture..."):
                        result = import_spreadsheet(upload.getvalue())
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.success(
                        f"Done. {result['people_total']} story/character entries "
                        f"and {result['series_total']} series were added."
                    )
                    st.rerun()
        else:
            if st.button(
                "＋ Start a new episode",
                type="primary",
                key="open_new_episode_dialog",
            ):
                start_new_episode_dialog()

    project = (
        resilient_get_project(st.session_state.get("project_id"))
        if st.session_state.get("project_id")
        else None
    )


    # =========================================================
    # STORY CHECKLIST
    # =========================================================

    if main_section == "📋 Story Checklist":
        st.header("Story Checklist")
        st.write(
            "This is your master production list. Every story in your ToonScripture catalogue "
            "lives here, so you can see what is finished, what is in progress, and what is still waiting."
        )

        progress = resilient_catalog_progress_summary()

        p1, p2, p3, p4 = st.columns(4)
        p1.metric("All stories", progress["total"])
        p2.metric("Finished", progress["completed"])
        p3.metric("In progress", progress["in_progress"])
        p4.metric("Not started", progress["not_started"])

        if progress["total"]:
            st.progress(
                progress["completed"] / progress["total"],
                text=f"{progress['completed']} of {progress['total']} completed",
            )

        st.divider()

        structure = catalog_structure_summary()
        st.markdown("### Story Architect")
        st.caption(
            "The AI groups character records into production stories and decides "
            "whether each story genuinely needs 1, 2 or 3 episodes."
        )

        a1, a2, a3, a4 = st.columns(4)
        a1.metric("Structured stories", structure["stories_total"])
        a2.metric("Single-episode", structure["single_episode"])
        a3.metric("Multi-part", structure["multi_episode"])
        a4.metric("Still to analyze", structure["unstructured_people"])

        batch_col1, batch_col2 = st.columns(2)
        with batch_col1:
            if st.button(
                "Analyze next 10",
                use_container_width=True,
                disabled=structure["unstructured_people"] == 0,
                key="analyze_catalog_10",
            ):
                with st.spinner("Story Architect is updating the catalog..."):
                    results = analyze_catalog_batch(limit=10)
                failures = [row for row in results if not row.get("ok")]
                if failures:
                    st.warning(
                        f"Structured {len(results) - len(failures)} entries; "
                        f"{len(failures)} need another pass."
                    )
                else:
                    st.success(f"Structured {len(results)} catalog entries.")
                st.rerun()

        with batch_col2:
            if st.button(
                "Analyze next 25",
                use_container_width=True,
                disabled=structure["unstructured_people"] == 0,
                key="analyze_catalog_25",
            ):
                with st.spinner("Story Architect is updating the catalog..."):
                    results = analyze_catalog_batch(limit=25)
                failures = [row for row in results if not row.get("ok")]
                if failures:
                    st.warning(
                        f"Structured {len(results) - len(failures)} entries; "
                        f"{len(failures)} need another pass."
                    )
                else:
                    st.success(f"Structured {len(results)} catalog entries.")
                st.rerun()

        st.divider()

        f1, f2, f3 = st.columns([2, 1, 1])

        with f1:
            checklist_search = st.text_input(
                "Search stories",
                placeholder="Daniel, Esther, Moses...",
                key="checklist_search",
            )

        with f2:
            checklist_status = st.selectbox(
                "Status",
                ["All", "Finished", "In progress", "Not started"],
                key="checklist_status",
            )

        with f3:
            checklist_priority = st.selectbox(
                "Priority",
                ["All", "High", "Medium", "Low"],
                key="checklist_priority",
            )

        checklist_rows = list_catalog_people(
            search=checklist_search,
            priority="" if checklist_priority == "All" else checklist_priority,
            limit=1000,
        )

        status_map = {
            "Finished": "completed",
            "In progress": "in_progress",
            "Not started": "not_started",
        }

        if checklist_status != "All":
            wanted = status_map[checklist_status]
            checklist_rows = [
                row for row in checklist_rows
                if (row.get("production_status") or "not_started") == wanted
            ]

        st.caption(f"{len(checklist_rows)} stories shown")

        for row in checklist_rows:
            current_status = row.get("production_status") or "not_started"
            is_done = current_status == "completed"

            left, right = st.columns([6, 2])

            with left:
                changed_done = st.checkbox(
                    f"{row['name']} · {row.get('bible_references') or 'Reference not set'}",
                    value=is_done,
                    key=f"done_{row['id']}",
                )

                if row.get("story_role"):
                    st.caption(row["story_role"])

            with right:
                if changed_done != is_done:
                    set_catalog_production_status(
                        row["id"],
                        "completed" if changed_done else "not_started",
                    )
                    st.rerun()

                if current_status == "completed":
                    st.success("Finished")
                elif current_status == "in_progress":
                    st.warning("In progress")
                else:
                    st.caption("Not started")

            st.divider()


    # =========================================================
    # STORY STYLE & RESEARCH (REQUIRED FOR NEW STORIES)
    # =========================================================

    if main_section == "📚 Story Style & Research":
        if not project:
            st.info("Create or choose an episode from Home first.")
        else:
            st.header(project["story_name"])
            st.caption(
                "Before writing, ToonScripture pulls relevant storytelling "
                "techniques and examples from your private reference library "
                "and saves a brief for this exact episode."
            )

            style_brief = load_json(project, "style_brief_json", {}) or {}
            status = style_brief.get("reference_source") or {}
            if style_brief.get("status") == "ready":
                if status.get("full_corpus_loaded"):
                    st.success(
                        f"Full reference collection ready · {status.get('lines', 0):,} lines"
                    )
                else:
                    st.warning(
                        f"The available reference collection has "
                        f"{status.get('lines', 0):,} lines. The original collection contains "
                        "7,325 lines. You can restore the complete file in Library settings."
                    )
                st.caption(
                    f"Source: {status.get('source', 'saved reference library')} · "
                    f"{status.get('size_bytes', 0):,} bytes"
                )
            with st.expander("Reference library settings · one-time setup"):
                st.write(
                    "Your transcripts are stored privately once and reused automatically "
                    "for every new story. You do not need to upload them again."
                )
                source_upload = st.file_uploader(
                    "Full reference transcripts (.txt)",
                    type=["txt"],
                    key="style_reference_upload",
                )
                if source_upload and st.button(
                    "Save full reference library privately",
                    use_container_width=True,
                    key="style_upload_source",
                ):
                    try:
                        text_source = source_upload.getvalue().decode("utf-8-sig")
                        save_private_style_corpus(
                            source_upload.name, text_source
                        )
                        st.session_state.pop(f"_style_auto_attempted_{project['id']}", None)
                        st.session_state.pop(f"_style_auto_error_{project['id']}", None)
                        st.success("Private reference library saved.")
                        st.rerun()
                    except Exception as exc:
                        st.error(
                            "Could not save the reference library. "
                            "The previous version remains available."
                        )
                        with st.expander("Technical details"):
                            st.code(str(exc))

            if style_brief.get("status") != "ready":
                st.markdown("### Preparing this episode's storytelling style")
                st.write(
                    "This happens automatically for every new story. ToonScripture "
                    "selects relevant examples from your saved transcripts and applies "
                    "your writing playbook. You do not need to start or repeat the research."
                )
                attempt_key = f"_style_auto_attempted_{project['id']}"
                error_key = f"_style_auto_error_{project['id']}"
                if not st.session_state.get(attempt_key):
                    st.session_state[attempt_key] = True
                    completed = False
                    with st.status(
                        "Preparing your story's reference brief…",
                        expanded=True,
                    ) as preparation:
                        try:
                            preparation.write("Reading the saved private reference library.")
                            preparation.write("Selecting examples that match this Bible story.")
                            brief = prepare_episode_style(project["id"])
                            if brief.get("status") != "ready":
                                raise RuntimeError("The story style brief was not saved as ready.")
                            st.session_state.pop(error_key, None)
                            preparation.update(
                                label="Story style prepared",
                                state="complete",
                                expanded=False,
                            )
                            completed = True
                        except Exception as exc:
                            st.session_state[error_key] = str(exc)
                            preparation.update(
                                label="Automatic style preparation could not finish",
                                state="error",
                                expanded=True,
                            )
                    if completed:
                        st.rerun()
                else:
                    error = st.session_state.get(error_key)
                    if error:
                        st.error(
                            "ToonScripture couldn't retrieve the saved references this time. "
                            "Your episode is safe; you can retry without uploading the library again."
                        )
                        with st.expander("Technical details"):
                            st.code(str(error))
                    else:
                        st.info("The automatic preparation has been started for this episode.")
                    if st.button(
                        "Retry automatic preparation",
                        type="primary",
                        use_container_width=True,
                        key=f"retry_auto_style_{project['id']}",
                    ):
                        st.session_state[attempt_key] = False
                        st.session_state.pop(error_key, None)
                        st.rerun()

            if style_brief.get("status") == "ready":
                st.success("Story style preparation complete. Ready for Story & Script.")
                selection = style_brief.get("selection_type", "")
                if selection == "general_storytelling":
                    st.caption(
                        "No exact subject match was found; the brief uses general "
                        "storytelling structure examples rather than false matches."
                    )
                st.markdown("### Storytelling blueprint")
                for item in (style_brief.get("storytelling_method") or [])[:10]:
                    if isinstance(item, dict):
                        st.markdown(
                            f"**{item.get('name', 'Writing step')}**"
                        )
                        if item.get("instruction"):
                            st.caption(str(item["instruction"]))
                with st.expander("Reference examples used"):
                    for idx, row in enumerate(style_brief.get("relevant_reference_excerpts", []), 1):
                        st.markdown(f"**Example {idx} · relevance {row.get('relevance_score', 0)}**")
                        st.caption(
                            "Structural inspiration only. Never copy reference wording."
                        )
                        st.text(str(row.get("excerpt") or "")[:1100])
                st.button(
                    "Next → Story & Script",
                    type="primary",
                    use_container_width=True,
                    key="style_next_to_script",
                    on_click=go_to_main_section,
                    args=("✍️ Story & Script",),
                )

    # =========================================================
    # STORY & SCRIPT
    # =========================================================

    if main_section == "✍️ Story & Script":
        if not project:
            st.info("Create or choose an episode from Home first.")
        elif not style_prepared_or_legacy(project):
            st.warning(
                "Step 00 is required for new stories. Prepare and save the "
                "storytelling reference brief before writing the treatment."
            )
            st.button(
                "Open Story Style & Research",
                type="primary",
                use_container_width=True,
                on_click=go_to_main_section,
                args=("📚 Story Style & Research",),
                key="story_requires_style_gate",
            )
        else:
            st.header(project["story_name"])
            st.caption(
                "This section turns the Bible story into a strong YouTube narration."
            )

            treatment = load_json(project, "treatment_json", {})
            writer_room = load_json(project, "writer_room_json", {})
            script = load_json(project, "script_json", {})
            critique = load_json(project, "critique_json", {})

            story_steps = [
                "1. Shape the story",
                "2. Write the script",
                "3. Check viewer retention",
            ]

            if "story_step" not in st.session_state:
                if critique:
                    st.session_state.story_step = story_steps[2]
                elif script:
                    st.session_state.story_step = story_steps[1]
                else:
                    st.session_state.story_step = story_steps[0]

            step = st.radio(
                "Choose what you want to work on",
                story_steps,
                horizontal=True,
                key="story_step",
            )

            if step == "1. Shape the story":
                st.subheader("Shape the story")
                st.write(
                    "ToonScripture will map the key events, emotional arc, "
                    "historical context and the strongest opening."
                )

                if st.button(
                    "Create story treatment"
                    if not treatment
                    else "Create a new treatment",
                    type="primary",
                    use_container_width=True,
                ):
                    try:
                        with st.status(
                            "Building your story treatment · bounded AI requests",
                            expanded=True,
                        ) as treatment_status:
                            def report_treatment_progress(message):
                                treatment_status.write(message)

                            develop_treatment(
                                project["id"], progress=report_treatment_progress
                            )
                            treatment_status.update(
                                label="Story treatment ready",
                                state="complete",
                                expanded=False,
                            )
                        st.rerun()
                    except Exception as exc:
                        st.error(
                            "The AI could not create the treatment yet. "
                            "I have kept your episode saved, so nothing was lost."
                        )
                        with st.expander("Technical details"):
                            st.code(str(exc))

                if treatment:
                    if treatment.get("opening_hook"):
                        st.markdown("### Opening idea")
                        st.write(treatment["opening_hook"])

                    if treatment.get("emotional_arc"):
                        st.markdown("### Emotional journey")
                        st.write(treatment["emotional_arc"])

                    if treatment.get("story_beats"):
                        st.markdown("### Main story moments")
                        for beat in treatment["story_beats"]:
                            if isinstance(beat, dict):
                                st.write(
                                    "•",
                                    beat.get("beat")
                                    or beat.get("purpose")
                                    or str(beat),
                                )
                            else:
                                st.write("•", beat)

                    researched_refs = treatment.get(
                        "researched_scripture_references",
                        [],
                    ) or []
                    if researched_refs:
                        st.markdown("### Scripture research")
                        st.caption(
                            f"Primary scope: {project.get('bible_reference') or 'Not set'} · "
                            f"{len(researched_refs)} additional relevant passage"
                            + ("s" if len(researched_refs) != 1 else "")
                            + " found through research."
                        )

                        for ref in researched_refs:
                            if not isinstance(ref, dict):
                                st.write("•", ref)
                                continue

                            reference = ref.get("reference") or "Reference"
                            category = (
                                str(ref.get("category") or "")
                                .replace("_", " ")
                                .strip()
                                .title()
                            )
                            relevance = ref.get("relevance") or ""
                            confidence = ref.get("confidence") or ""

                            st.markdown(f"**{reference}**")
                            meta = " · ".join(
                                value
                                for value in [category, str(confidence).title()]
                                if value
                            )
                            if meta:
                                st.caption(meta)
                            if relevance:
                                st.write(relevance)

                    universe = treatment.get("story_universe", {}) or {}
                    series = treatment.get("series_opportunities", []) or []

                    if universe or series:
                        st.markdown("## Story universe")
                        st.caption(
                            "This expands the subject beyond one video. ToonScripture can find "
                            "connected characters, places, events and natural Part 1 / Part 2 / Part 3 stories."
                        )

                        for label, key, title_key in [
                            ("Character threads", "character_threads", "subject"),
                            ("Supporting characters", "supporting_character_threads", "subject"),
                            ("Places & cities", "place_threads", "place"),
                        ]:
                            items = universe.get(key, []) or []
                            if items:
                                st.markdown(f"### {label}")
                                for item in items:
                                    if not isinstance(item, dict):
                                        st.write("•", item)
                                        continue
                                    title = item.get(title_key) or "Untitled"
                                    st.markdown(f"**{title}**")
                                    if item.get("why_it_matters"):
                                        st.write(item["why_it_matters"])
                                    refs = item.get("references", []) or []
                                    if refs:
                                        st.caption("Bible: " + "; ".join(str(x) for x in refs))

                        if series:
                            st.markdown("### Episode opportunities")
                            st.caption(
                                "Create any of these as a separate episode instead of squeezing "
                                "an entire life, city or ministry into one video."
                            )
                            for idx, episode in enumerate(series):
                                if not isinstance(episode, dict):
                                    continue

                                title = (
                                    episode.get("episode_title")
                                    or episode.get("series_title")
                                    or f"Episode {idx + 1}"
                                )
                                part = episode.get("part_number")
                                heading = f"Part {part}: {title}" if part else title
                                st.markdown(f"**{heading}**")

                                if episode.get("focus"):
                                    st.write(episode["focus"])

                                refs = episode.get("bible_references", []) or []
                                if refs:
                                    st.caption(
                                        "Bible: "
                                        + "; ".join(str(x) for x in refs)
                                    )

                                people = episode.get("key_characters", []) or []
                                places = episode.get("key_places", []) or []
                                meta = []
                                if people:
                                    meta.append(
                                        "People: " + ", ".join(str(x) for x in people)
                                    )
                                if places:
                                    meta.append(
                                        "Places: " + ", ".join(str(x) for x in places)
                                    )
                                if meta:
                                    st.caption(" · ".join(meta))

                                reason = episode.get(
                                    "why_this_deserves_its_own_episode"
                                )
                                if reason:
                                    st.caption(reason)

                                runtime = episode.get(
                                    "recommended_runtime_minutes",
                                    8,
                                )
                                try:
                                    runtime = float(runtime)
                                except Exception:
                                    runtime = 8.0

                                if st.button(
                                    f"Create this episode → {title}",
                                    use_container_width=True,
                                    key=(
                                        f"create_story_universe_episode_"
                                        f"{project['id']}_{idx}"
                                    ),
                                ):
                                    new_pid = create_project(
                                        title,
                                        "; ".join(str(x) for x in refs),
                                        runtime,
                                        "long_form",
                                    )
                                    st.session_state.project_id = new_pid
                                    st.session_state.main_section = "📚 Story Style & Research"
                                    st.session_state.pop("story_step", None)
                                    st.rerun()

                    with st.expander("See full treatment"):
                        if treatment.get("core_story"):
                            st.markdown("### Core story")
                            st.write(treatment["core_story"])

                        if treatment.get("scriptural_anchor"):
                            st.markdown("### Scriptural anchors")
                            for item in treatment["scriptural_anchor"]:
                                st.write("•", item)

                        if treatment.get("researched_scripture_references"):
                            st.markdown("### Expanded Bible references")
                            for ref in treatment["researched_scripture_references"]:
                                if isinstance(ref, dict):
                                    st.markdown(
                                        f"**{ref.get('reference') or 'Reference'}**"
                                    )
                                    if ref.get("use_in_story"):
                                        st.write(ref["use_in_story"])
                                else:
                                    st.write("•", ref)

                        if treatment.get("historical_context"):
                            st.markdown("### Historical context")
                            for item in treatment["historical_context"]:
                                st.write("•", item)

                        if treatment.get("cinematic_interpretations"):
                            st.markdown("### Cinematic interpretation")
                            for item in treatment["cinematic_interpretations"]:
                                st.write("•", item)

                        if treatment.get("accuracy_risks"):
                            st.markdown("### Accuracy notes")
                            for item in treatment["accuracy_risks"]:
                                st.write("•", item)

                        if treatment.get("ending_payoff"):
                            st.markdown("### Ending payoff")
                            st.write(treatment["ending_payoff"])

                    st.divider()
                    st.button(
                        "Next → Write the script",
                        type="primary",
                        use_container_width=True,
                        key="next_to_script",
                        on_click=go_to_story_step,
                        args=("2. Write the script",),
                    )

            elif step == "2. Write the script":
                if not treatment:
                    st.info(
                        "Create the story treatment first so the writers' room has a clear direction."
                    )
                else:
                    st.subheader("AI Writers' Room")
                    st.write(
                        "Gemini, Claude and OpenRouter each write the full episode independently. "
                        "Then they are scored blind before you move to the master script."
                    )
                    st.caption(
                        "Background active: tested 7,325-line Bible storytelling transcript corpus + "
                        "the extracted step-by-step writing playbook. The corpus guides craft, not Scripture facts."
                    )

                    writer_error = None

                    if not writer_room.get("providers"):
                        if st.button(
                            "Generate the 3 scripts",
                            type="primary",
                            use_container_width=True,
                            key="generate_writer_room",
                        ):
                            try:
                                with st.spinner(
                                    "Gemini, Claude and OpenRouter are each writing their own full script..."
                                ):
                                    generate_writer_room(project["id"])
                                st.rerun()
                            except Exception as exc:
                                writer_error = str(exc)
                    else:
                        if st.button(
                            "Regenerate all 3 scripts",
                            use_container_width=True,
                            key="regenerate_writer_room",
                        ):
                            try:
                                with st.spinner(
                                    "Reopening the room and creating three fresh drafts..."
                                ):
                                    generate_writer_room(project["id"])
                                st.rerun()
                            except Exception as exc:
                                writer_error = str(exc)

                    if writer_error:
                        st.error(
                            "The writers' room could not finish all of its work right now. "
                            "Any drafts that were successfully saved are still safe."
                        )
                        with st.expander("Technical details"):
                            st.code(writer_error)

                    providers = writer_room.get("providers", {}) or {}
                    scorecards = writer_room.get("scorecards", {}) or {}

                    if providers:
                        st.markdown("### The three drafts")
                        st.caption(
                            "These are the untouched individual drafts. The score is the blind jury average."
                        )

                        columns = st.columns(3)
                        provider_order = [
                            ("gemini", "Gemini"),
                            ("claude", "Claude"),
                            ("openrouter", "OpenRouter"),
                        ]

                        for col, (provider_key, provider_label) in zip(
                            columns,
                            provider_order,
                        ):
                            with col:
                                item = providers.get(provider_key, {}) or {}
                                card = scorecards.get(provider_key, {}) or {}
                                candidate_script = item.get("script")
                                average_score = card.get("average_score")

                                st.markdown(f"## {provider_label}")
                                if average_score is not None:
                                    st.metric(
                                        "Blind jury score",
                                        f"{float(average_score):.1f}/100",
                                    )
                                elif candidate_script:
                                    st.caption("Draft created · score unavailable")

                                if candidate_script:
                                    with st.expander(
                                        f"Why the jury scored {provider_label} this way",
                                        expanded=False,
                                    ):
                                        strengths = card.get("strengths", []) or []
                                        weaknesses = card.get("weaknesses", []) or []
                                        standout = card.get("standout_elements", []) or []

                                        if strengths:
                                            st.markdown("**Strengths**")
                                            for value in strengths[:6]:
                                                st.write("•", value)
                                        if weaknesses:
                                            st.markdown("**Weaknesses**")
                                            for value in weaknesses[:6]:
                                                st.write("•", value)
                                        if standout:
                                            st.markdown("**Standout material**")
                                            for value in standout[:6]:
                                                st.write("•", value)

                                        judge_scores = card.get("judge_scores", []) or []
                                        if judge_scores:
                                            st.markdown("**Individual jury scores**")
                                            for row in judge_scores:
                                                st.caption(
                                                    f"{str(row.get('judge') or '').title()}: "
                                                    f"{float(row.get('score_100') or 0):.1f}/100"
                                                )

                                    show_script(candidate_script)
                                else:
                                    st.warning(
                                        item.get("error")
                                        or f"{provider_label} did not return a usable script."
                                    )

                        st.divider()

                        if writer_room.get("status") == "master_needs_runtime_repair":
                            runtime = writer_room.get("runtime_report") or {}
                            st.warning(
                                f"The master writer delivered {runtime.get('word_count', 0):,} "
                                f"spoken words. The episode needs about "
                                f"{runtime.get('target_words', 0):,} "
                                f"({runtime.get('min_words', 0):,}–"
                                f"{runtime.get('max_words', 0):,}) to meet its "
                                "requested duration. An automatic correction "
                                "was attempted, but the length is still outside "
                                "the approved range. The draft is preserved "
                                "and cannot silently become a shorter episode."
                            )
                            show_script(writer_room.get("final_script") or {})
                            if st.button(
                                "Retry just the runtime correction",
                                type="primary",
                                use_container_width=True,
                                key="retry_runtime_master",
                            ):
                                try:
                                    with st.spinner(
                                        "Correcting spoken duration without restarting the writers' room..."
                                    ):
                                        repair_master_runtime(project["id"])
                                    st.rerun()
                                except Exception as exc:
                                    st.error("The correction could not finish. Your draft remains saved.")
                                    with st.expander("Technical details"):
                                        st.code(str(exc))

                        elif writer_room.get("status") != "master_ready":
                            st.markdown("### Ready to combine the room?")
                            st.write(
                                "The next pass will mine the strongest hook, structure, emotional beats, "
                                "Scripture-grounded explanations, transitions, dialogue and ending from "
                                "all usable drafts, then rewrite them into one coherent master script."
                            )

                            if st.button(
                                "Next → Build the crème de la crème",
                                type="primary",
                                use_container_width=True,
                                key="build_master_script",
                            ):
                                try:
                                    with st.spinner(
                                        "Comparing the three scripts and building the master version..."
                                    ):
                                        synthesize_writer_room(project["id"])
                                    st.rerun()
                                except Exception as exc:
                                    st.error(
                                        "The master-editor pass could not finish right now. "
                                        "Your three scored drafts are still saved."
                                    )
                                    with st.expander("Technical details"):
                                        st.code(str(exc))

                    if writer_room.get("status") == "master_ready":
                        blueprint = writer_room.get("editorial_blueprint", {}) or {}
                        master_script = (
                            writer_room.get("final_script")
                            or script
                            or {}
                        )

                        st.divider()
                        st.markdown("## What the final script drew from the room")
                        if blueprint.get("overall_strategy"):
                            st.write(blueprint["overall_strategy"])

                        source_map = blueprint.get("elements_taken_from_each", {}) or {}
                        source_cols = st.columns(3)
                        for col, (provider_key, provider_label) in zip(
                            source_cols,
                            [
                                ("gemini", "From Gemini"),
                                ("claude", "From Claude"),
                                ("openrouter", "From OpenRouter"),
                            ],
                        ):
                            with col:
                                st.markdown(f"### {provider_label}")
                                values = source_map.get(provider_key, []) or []
                                if values:
                                    for value in values:
                                        st.write("•", value)
                                else:
                                    st.caption("No specific contribution was called out.")

                        highlights = [
                            ("Best hook", "best_hook_source"),
                            ("Best structure", "best_structure_source"),
                            ("Best emotional work", "best_emotional_source"),
                            ("Best accuracy work", "best_accuracy_source"),
                            ("Best retention work", "best_retention_source"),
                        ]
                        st.markdown("### Editorial decisions")
                        for label, key in highlights:
                            value = blueprint.get(key)
                            if value:
                                st.write(f"**{label}:** {value}")

                        conflicts = blueprint.get("conflicts_resolved", []) or []
                        if conflicts:
                            with st.expander("Conflicts the master editor resolved"):
                                for value in conflicts:
                                    st.write("•", value)

                        plan = blueprint.get("master_plan", []) or []
                        if plan:
                            with st.expander("Master plan"):
                                for value in plan:
                                    st.write("•", value)

                        st.divider()
                        st.markdown("## Final master script")
                        show_script(master_script)

                        st.divider()
                        st.button(
                            "Next → Check viewer retention",
                            type="primary",
                            use_container_width=True,
                            key="next_to_retention",
                            on_click=go_to_story_step,
                            args=("3. Check viewer retention",),
                        )

            else:
                if not script:
                    st.info("Write the script first.")
                else:
                    st.subheader("Check viewer retention")
                    st.write(
                        "This checks the hook, pacing, repetition, emotional build and payoff."
                    )

                    review_error = None
                    if st.session_state.get("retention_last_outcome"):
                        st.info(st.session_state.pop("retention_last_outcome"))

                    st.caption(
                        "Fast review: one AI evaluation, no automatic rewrites. "
                        "You can request one targeted improvement afterward."
                    )
                    if st.button(
                        "Review the script"
                        if not critique
                        else "Review the script again",
                        type="primary",
                        use_container_width=True,
                    ):
                        try:
                            with st.status("Checking viewer retention", expanded=True) as review_status:
                                result = critique_script(
                                    project["id"],
                                    progress=review_status.write,
                                )
                                review_status.update(
                                    label=f"Review complete: {result.get('score_100', '?')}/100",
                                    state="complete",
                                    expanded=False,
                                )
                            st.rerun()
                        except Exception as exc:
                            review_error = str(exc)

                    if review_error:
                        lower_error = review_error.lower()

                        if "openrouter" in lower_error and "429" in lower_error:
                            st.warning(
                                "OpenRouter's free provider pool is temporarily rate-limited. "
                                "Your script is safe. ToonScripture has already tried several free providers, "
                                "so retry in a little while or continue to the Visual Bible."
                            )
                        elif "api key" in lower_error or "access" in lower_error or "403" in lower_error:
                            st.warning(
                                "The assigned Gemini project has a key or access problem. "
                                "Your script is safe. OpenRouter will still be tried automatically."
                            )
                        elif "quota" in lower_error or "429" in lower_error:
                            st.warning(
                                "The assigned Gemini project's current quota is exhausted. "
                                "Your script is safe. OpenRouter will still be tried automatically."
                            )
                        else:
                            st.error(
                                "Neither Gemini nor OpenRouter produced a usable retention review right now. "
                                "Your script is saved, so you can retry later."
                            )

                        with st.expander("Technical details"):
                            st.code(review_error)

                    if critique:
                        score = critique.get("score_100")
                        if score is not None:
                            st.metric("Retention score", f"{score}/100")

                        target = int(critique.get("quality_target", 95) or 95)
                        passed = bool(
                            critique.get(
                                "quality_gate_passed",
                                int(score or 0) >= target,
                            )
                        )

                        attempts = critique.get("review_attempts", []) or []
                        rewrite_rounds = int(
                            critique.get("automatic_rewrite_rounds", 0) or 0
                        )

                        if passed:
                            st.success(
                                f"Retention quality gate passed: {int(score)}/100."
                            )
                        else:
                            st.warning(
                                f"Retention target not reached: {int(score or 0)}/{target}. "
                                "You can improve this script or continue to Visual Bible with the current draft."
                            )

                        if attempts:
                            attempt_text = " → ".join(
                                str(item.get("score", "?"))
                                for item in attempts
                            )
                            st.caption(
                                f"Review path: {attempt_text}"
                                + (
                                    f" · {rewrite_rounds} automatic rewrite round"
                                    + ("s" if rewrite_rounds != 1 else "")
                                    if rewrite_rounds
                                    else ""
                                )
                            )

                        left, right = st.columns(2)

                        with left:
                            st.markdown("### What works")
                            for item in critique.get("strengths", []):
                                st.write("•", item)

                        with right:
                            st.markdown("### What needs attention")
                            for item in critique.get("problems", []):
                                st.write("•", item)

                        with st.expander("Recommended changes"):
                            st.markdown("**Add**")
                            for item in critique.get("recommended_additions", []):
                                st.write("•", item)

                            st.markdown("**Cut or tighten**")
                            for item in critique.get("recommended_cuts", []):
                                st.write("•", item)

                        st.divider()

                        if passed:
                            st.success("Story and script preparation is complete.")
                            st.caption(
                                "Next, lock the appearance of characters, locations, groups and props."
                            )
                        else:
                            st.caption(
                                "Your script has not yet reached 95/100. "
                                "One improvement writes a revised draft, reviews it once, "
                                "and keeps the original if the new score is lower."
                            )
                            if st.button(
                                "Improve once toward 95+",
                                type="primary",
                                use_container_width=True,
                                key="improve_again_retention",
                            ):
                                try:
                                    with st.status("Improving one draft", expanded=True) as improvement_status:
                                        result = improve_script_once(
                                            project["id"],
                                            progress=improvement_status.write,
                                        )
                                        previous_score = int(float(critique.get("score_100", 0) or 0))
                                        latest_score = int(float(result.get("score_100", 0) or 0))
                                        if latest_score > previous_score:
                                            message = f"Script improved from {previous_score} to {latest_score}/100."
                                        else:
                                            message = (
                                                "The new draft did not score better, "
                                                "so your original script was preserved."
                                            )
                                        improvement_status.update(
                                            label=message, state="complete", expanded=False
                                        )
                                        st.session_state["retention_last_outcome"] = message
                                    st.rerun()
                                except Exception as exc:
                                    st.error(
                                        "This improvement could not finish. "
                                        "Your previously saved script and review are intact."
                                    )
                                    with st.expander("Technical details"):
                                        st.code(str(exc))

                    # Every saved script can move forward, regardless of the
                    # optional retention score. The quality result is still
                    # recorded honestly and is never changed by navigation.
                    st.divider()
                    st.markdown("### Continue production")
                    if critique:
                        if passed:
                            st.caption(
                                "This script passed the retention quality target. "
                                "The next step is to design its characters, locations and props."
                            )
                        else:
                            st.caption(
                                f"This script is currently below the {target}/100 retention target. "
                                "You can improve it above, or continue with the saved draft "
                                "and return to improve it later. Your score will not change."
                            )
                    else:
                        st.caption(
                            "Your script is saved but has not been reviewed yet. "
                            "You can review it first or continue to the Visual Bible now."
                        )
                    st.button(
                        "Next → Visual Bible",
                        type="primary",
                        use_container_width=True,
                        key="next_to_visual_bible",
                        on_click=go_to_main_section,
                        args=("🎨 Visual Bible",),
                    )


    # =========================================================
    # VISUAL BIBLE
    # =========================================================

    if main_section == "🎨 Visual Bible":
        if not project:
            st.info("Choose an episode first.")
        elif not project.get("script_json"):
            st.info(
                "Finish the script first. The Visual Bible is built from the approved story."
            )
        else:
            st.header("Visual Bible")
            st.write(
                "This keeps the same people, uniforms, creatures, locations and props "
                "looking consistent from scene to scene."
            )

            bible = load_json(project, "character_bible_json", {})

            notice = st.session_state.pop("visual_bible_build_notice", None)
            if notice:
                st.success(notice)

            if not bible:
                st.info(
                    "You have not created the Visual Bible for this episode yet."
                )

            visual_bible_error = None

            if st.button(
                "Build the Visual Bible"
                if not bible
                else "Rebuild the Visual Bible",
                type="primary",
                use_container_width=True,
            ):
                build_panel = st.empty()

                def show_build_progress(percent, message):
                    # Actual completed AI passes drive the percentage. The
                    # shimmer indicates activity while an individual API call
                    # is running; it does not imply time-to-completion.
                    value = max(0, min(100, int(percent)))
                    build_panel.markdown(
                        '<section class="ts-build-card">'
                        '<div class="ts-build-eyebrow">VISUAL BIBLE · PRODUCTION IN PROGRESS</div>'
                        '<div class="ts-build-topline">'
                        f'<div class="ts-build-step">{escape(str(message))}</div>'
                        f'<div class="ts-build-percent">{value}%</div>'
                        '</div>'
                        '<div class="ts-build-track" role="progressbar" '
                        f'aria-label="Visual Bible generation" aria-valuenow="{value}" '
                        'aria-valuemin="0" aria-valuemax="100">'
                        f'<div class="ts-build-fill" style="width:{value}%"></div>'
                        '</div>'
                        '<div class="ts-build-help">'
                        'Maximum processing budget: about 5 minutes. '
                        'Progress advances as each AI pass completes. '
                        'If a provider cannot finish, saved checkpoints let you resume.'
                        '</div></section>',
                        unsafe_allow_html=True,
                    )

                try:
                    build_character_bible(
                        project["id"],
                        progress=show_build_progress,
                    )
                    st.session_state["visual_bible_build_notice"] = (
                        "Visual Bible created and saved successfully."
                    )
                    st.rerun()
                except Exception as exc:
                    build_panel.empty()
                    visual_bible_error = str(exc)

            if visual_bible_error:
                if "quota" in visual_bible_error.lower() or "429" in visual_bible_error:
                    st.warning(
                        "The selected Gemini project has reached its current API limit. "
                        "Nothing was lost. Open Settings, choose another configured AI project, "
                        "then click Build the Visual Bible again."
                    )
                else:
                    st.error(
                        "The Visual Bible could not finish within its provider time budget. "
                        "Your episode and script are safe; completed AI passes are "
                        "saved as recoverable checkpoints when cloud storage is available."
                    )

                with st.expander("Technical details"):
                    st.code(visual_bible_error)

            if bible:
                categories = [
                    (
                        "Characters",
                        "characters",
                        "master_character_prompt",
                        "identity_lock",
                    ),
                    (
                        "Supporting characters",
                        "supporting_characters",
                        "master_character_prompt",
                        "identity_lock",
                    ),
                    (
                        "Groups & uniforms",
                        "character_groups",
                        "master_group_prompt",
                        "group_identity_lock",
                    ),
                    (
                        "Locations",
                        "locations",
                        "master_environment_prompt",
                        "environment_lock",
                    ),
                    (
                        "Props",
                        "props",
                        "master_prop_prompt",
                        None,
                    ),
                ]

                total_items = sum(
                    len(bible.get(key, []) or [])
                    for _, key, _, _ in categories
                )
                reference_rows = list_reference_assets(project["id"])
                reference_lookup = {
                    (row.get("reference_type"), row.get("name")): row
                    for row in reference_rows
                }
                approved_items = len(reference_rows)

                st.markdown("## Complete Visual Bible")
                st.write(
                    f"**{total_items} visual references found** · "
                    f"**{approved_items} approved** · "
                    f"**{max(total_items - approved_items, 0)} still need review**"
                )
                if total_items:
                    st.progress(
                        approved_items / total_items,
                        text=f"{approved_items} of {total_items} references approved",
                    )

                st.caption(
                    "Everything is shown below in one continuous sheet. "
                    "Each subject can have a primary continuity image plus as many supporting "
                    "references as you need. Add more at any point in production."
                )
                st.divider()

                for category_label, key, prompt_key, lock_key in categories:
                    items = bible.get(key, []) or []

                    st.markdown(f"# {category_label}")
                    if not items:
                        st.caption("No entries were created in this section.")
                        st.divider()
                        continue

                    for item_index, item in enumerate(items):
                        selected_name = (
                            item.get("name")
                            or f"{category_label.rstrip('s')} {item_index + 1}"
                        )

                        st.markdown(f"## {selected_name}")

                        role = (
                            item.get("role")
                            or item.get("story_function")
                            or item.get("story_purpose")
                        )
                        if role:
                            st.write(role)

                        # Show useful descriptive fields directly instead of hiding
                        # them in JSON or dropdowns.
                        hidden_fields = {
                            "name",
                            "role",
                            "story_function",
                            "story_purpose",
                            prompt_key,
                            lock_key,
                            "negative_identity_lock",
                            "negative_group_lock",
                            "allowed_individual_variation",
                        }

                        for field_name, field_value in item.items():
                            if field_name in hidden_fields:
                                continue
                            if field_value in (None, "", [], {}):
                                continue

                            label = field_name.replace("_", " ").strip().title()
                            st.markdown(f"**{label}**")

                            if isinstance(field_value, list):
                                for value in field_value:
                                    st.write("•", value)
                            elif isinstance(field_value, dict):
                                for sub_key, sub_value in field_value.items():
                                    sub_label = (
                                        str(sub_key)
                                        .replace("_", " ")
                                        .strip()
                                        .title()
                                    )
                                    st.write(f"**{sub_label}:** {sub_value}")
                            else:
                                st.write(field_value)

                        prompt = item.get(prompt_key)
                        if prompt:
                            st.markdown("### Reference image prompt")
                            st.caption(
                                "Copy this into Google Flow to create the approved reference image."
                            )
                            st.code(prompt, wrap_lines=True)

                        if lock_key and item.get(lock_key):
                            st.markdown("### Continuity lock")
                            st.caption(
                                "This description is reused in scenes so the design does not drift."
                            )
                            st.code(item[lock_key], wrap_lines=True)

                        if key == "character_groups":
                            variation = item.get(
                                "allowed_individual_variation",
                                [],
                            )
                            if variation:
                                st.markdown(
                                    "### What may vary between members"
                                )
                                for value in variation:
                                    st.write("•", value)

                        st.markdown("### Reference board")
                        saved_reference = reference_lookup.get(
                            (key, selected_name)
                        )

                        reference_paths = reference_image_paths(saved_reference)
                        reference_urls = []
                        for path in reference_paths:
                            try:
                                url = signed_asset_url(path)
                            except Exception:
                                url = None
                            if url:
                                reference_urls.append(url)

                        if reference_urls:
                            st.caption(
                                f"{len(reference_urls)} approved reference image"
                                + ("s" if len(reference_urls) != 1 else "")
                                + " saved for continuity."
                            )
                            ref_columns = st.columns(min(3, len(reference_urls)))
                            for ref_index, ref_url in enumerate(reference_urls):
                                with ref_columns[ref_index % len(ref_columns)]:
                                    st.image(
                                        ref_url,
                                        caption=(
                                            "Primary reference"
                                            if ref_index == 0
                                            else f"Reference {ref_index + 1}"
                                        ),
                                        use_container_width=True,
                                    )
                        else:
                            st.caption(
                                "No approved images yet. Generate references in Google Flow "
                                "or add any approved images you already have."
                            )

                        if not saved_reference:
                            uploaded_reference = st.file_uploader(
                                f"Upload the primary reference for {selected_name}",
                                type=["png", "jpg", "jpeg", "webp"],
                                key=(
                                    f"reference_upload_{project['id']}_"
                                    f"{key}_{item_index}"
                                ),
                            )

                            if uploaded_reference and st.button(
                                f"Set primary reference for {selected_name}",
                                type="primary",
                                use_container_width=True,
                                key=(
                                    f"save_reference_{project['id']}_"
                                    f"{key}_{item_index}"
                                ),
                            ):
                                with st.spinner(
                                    f"Saving {selected_name} as the primary reference..."
                                ):
                                    save_reference_asset(
                                        project_id=project["id"],
                                        reference_type=key,
                                        name=selected_name,
                                        file_bytes=uploaded_reference.getvalue(),
                                        filename=uploaded_reference.name,
                                        content_type=(
                                            uploaded_reference.type
                                            or "application/octet-stream"
                                        ),
                                        master_prompt=prompt,
                                        identity_lock=(
                                            item.get(lock_key)
                                            if lock_key
                                            else None
                                        ),
                                        negative_lock=(
                                            item.get("negative_identity_lock")
                                            or item.get("negative_group_lock")
                                        ),
                                    )
                                st.success("Primary reference saved.")
                                st.rerun()
                        else:
                            st.success(
                                "Primary reference locked. You can keep adding supporting references."
                            )

                        extra_references = st.file_uploader(
                            f"Add more references for {selected_name}",
                            type=["png", "jpg", "jpeg", "webp"],
                            accept_multiple_files=True,
                            key=(
                                f"extra_reference_upload_{project['id']}_"
                                f"{key}_{item_index}"
                            ),
                            help=(
                                "Add alternate angles, expressions, costumes, lighting studies, "
                                "prop details or environment views. These do not replace the primary image."
                            ),
                        )

                        if extra_references and st.button(
                            f"Add {len(extra_references)} reference"
                            + ("s" if len(extra_references) != 1 else ""),
                            use_container_width=True,
                            key=(
                                f"add_reference_{project['id']}_"
                                f"{key}_{item_index}"
                            ),
                        ):
                            with st.spinner(
                                f"Adding references to {selected_name}..."
                            ):
                                for uploaded in extra_references:
                                    add_reference_image(
                                        project_id=project["id"],
                                        reference_type=key,
                                        name=selected_name,
                                        file_bytes=uploaded.getvalue(),
                                        filename=uploaded.name,
                                        content_type=(
                                            uploaded.type
                                            or "application/octet-stream"
                                        ),
                                    )
                            st.success("Additional references added.")
                            st.rerun()

                        st.divider()

            if bible:
                st.divider()
                st.button(
                    "Next → Narration Audio",
                    type="primary",
                    use_container_width=True,
                    key="next_to_audio_from_bible",
                    on_click=go_to_main_section,
                    args=("🎙️ Audio",),
                )


    # =========================================================
    # SCENE PRODUCTION
    # =========================================================

    if main_section == "🎞️ Scene Production":
        if not project:
            st.info("Choose an episode first.")
        elif not project.get("character_bible_json"):
            st.info(
                "Build the Visual Bible first so the scene prompts can keep continuity."
            )
        else:
            st.header("Scene Production")
            st.write(
                "Each scene explains exactly what the shot starts with, "
                "what happens, and how it must end."
            )

            scene_data = load_json(project, "scenes_json", {})
            scenes = scene_data.get("scenes", [])
            notice = st.session_state.pop("scene_build_notice", None)
            if notice:
                st.success(notice)

            st.caption(
                "Instant Storyboard turns your approved script and Visual Bible "
                "into an editable Flow scene plan without another long AI request. "
                "Review shot choices before production."
            )
            scene_error = None

            if st.button(
                "Build scene prompts"
                if not scenes
                else "Rebuild scene prompts",
                type="primary",
                use_container_width=True,
            ):
                build_progress = st.progress(
                    0, text="Preparing your script and continuity references"
                )
                try:
                    def update_scene_progress(percent, message):
                        build_progress.progress(
                            max(0, min(int(percent), 100)), text=message
                        )

                    finished = plan_scenes(
                        project["id"], progress=update_scene_progress
                    )
                    st.session_state["scene_build_notice"] = (
                        f"Scene plan ready: {len(finished['scenes'])} "
                        "editable Flow clips. No AI queue or model retry."
                    )
                    st.rerun()
                except Exception as exc:
                    build_progress.empty()
                    scene_error = str(exc)

            if scene_error:
                st.error(
                    "The scene plan could not be rebuilt right now. "
                    "Your episode is still safe."
                )
                with st.expander("Technical details"):
                    st.code(scene_error)

            if scenes:
                total_seconds = sum(
                    int(scene.get("duration_seconds") or 0)
                    for scene in scenes
                )
                target_seconds = int(
                    round(float(project.get("target_minutes") or 0) * 60)
                )

                # The saved narration length can be shorter than the initial
                # episode goal. The scene compiler intentionally follows the
                # generated voiceover, not the original target minutes.
                aligned_seconds = int(
                    scene_data.get("target_runtime_seconds") or 0
                )
                is_audio_timed = (
                    scene_data.get("timing_source") == "narration audio"
                    and aligned_seconds > 0
                )
                runtime_label = (
                    lambda seconds:
                    f"{seconds // 60}:{seconds % 60:02d}"
                )
                st.markdown("### Full episode scene plan")
                if is_audio_timed:
                    st.write(
                        f"**{len(scenes)} scenes** · "
                        f"**{runtime_label(total_seconds)} planned** · "
                        f"**{runtime_label(aligned_seconds)} narration** · "
                        f"**{runtime_label(target_seconds)} episode target**"
                    )
                else:
                    st.write(
                        f"**{len(scenes)} scenes** · "
                        f"**{runtime_label(total_seconds)} planned** · "
                        f"**{runtime_label(target_seconds)} episode target**"
                    )
                st.caption(
                    "Flow clip lengths are locked to 4, 5, 8 or 10 seconds. "
                    "This scene plan allocates total clip time; it does not "
                    "yet provide word-accurate voiceover timecodes."
                )

                if is_audio_timed and abs(total_seconds - aligned_seconds) > 2:
                    st.error(
                        "The clips no longer match the narration duration saved "
                        "with this scene plan. Rebuild scene prompts to resync "
                        "the plan with your narration audio."
                    )
                elif is_audio_timed and abs(target_seconds - aligned_seconds) > 15:
                    gap_seconds = abs(target_seconds - aligned_seconds)
                    if target_seconds > aligned_seconds:
                        st.warning(
                            f"The scenes correctly follow your "
                            f"{runtime_label(aligned_seconds)} saved voiceover, "
                            f"but the episode target is "
                            f"{runtime_label(target_seconds)}. "
                            f"That leaves {runtime_label(gap_seconds)} of "
                            "the intended episode without narration. Rebuilding "
                            "with the SAME audio will NOT solve this. To make a "
                            "longer episode, extend the script and generate a "
                            "longer voiceover first, then rebuild the scene plan. "
                            "Or keep the shorter narration and revise the "
                            "episode's intended runtime."
                        )
                    else:
                        st.warning(
                            f"The saved narration runs "
                            f"{runtime_label(gap_seconds)} longer than the "
                            "episode target. Decide whether to shorten the "
                            "script/audio or update the intended runtime "
                            "before producing the clips."
                        )
                elif not is_audio_timed and target_seconds and abs(
                    total_seconds - target_seconds
                ) > 15:
                    st.warning(
                        "The saved scenes do not match the episode target. "
                        "Check the narration runtime before rebuilding; "
                        "a rebuild alone may not solve the mismatch."
                    )

                scene_bible = load_json(
                    project,
                    "character_bible_json",
                    {},
                )
                scene_reference_rows = list_reference_assets(project["id"])
                scene_reference_lookup = {
                    (row.get("reference_type"), row.get("name")): row
                    for row in scene_reference_rows
                }

                for i, scene in enumerate(scenes):
                    scene_number = scene.get("scene_number", i + 1)
                    scene_title = scene.get("scene_title") or "Untitled"
                    duration = int(scene.get("duration_seconds") or 0)
                    label = (
                        f"Scene {scene_number} · {scene_title} · {duration} sec"
                    )

                    with st.expander(label):
                        if scene.get("narration"):
                            st.markdown("**Narration**")
                            st.write(scene["narration"])

                        c1, c2, c3 = st.columns(3)
                        with c1:
                            st.markdown("**Start**")
                            st.write(scene.get("start_state") or "—")
                        with c2:
                            st.markdown("**Action**")
                            st.write(scene.get("dominant_action") or "—")
                        with c3:
                            st.markdown("**End**")
                            st.write(scene.get("end_state") or "—")

                        scene_package = compose_scene_package(
                            project["id"],
                            scene,
                            project=project,
                            bible=scene_bible,
                            saved_lookup=scene_reference_lookup,
                        )

                        st.markdown("**Frame prompt**")
                        st.code(
                            scene_package.get("frame_prompt") or "",
                            wrap_lines=True,
                        )

                        st.markdown("**Video prompt**")
                        st.code(
                            scene_package.get("video_prompt") or "",
                            wrap_lines=True,
                        )

                        constraints = scene.get("physical_constraints", [])
                        negatives = scene.get("negative_constraints", [])
                        if constraints or negatives:
                            st.markdown("**Rules**")
                            for item in constraints:
                                st.write("•", item)
                            for item in negatives:
                                st.write("• Do not:", item)

                        frame_upload = st.file_uploader(
                            f"Upload generated frame for Scene {scene_number}",
                            type=["png", "jpg", "jpeg", "webp"],
                            key=f"scene_frame_{project['id']}_{scene_number}",
                        )

                        if frame_upload and st.button(
                            f"Check Scene {scene_number} frame",
                            type="primary",
                            use_container_width=True,
                            key=f"review_frame_{project['id']}_{scene_number}",
                        ):
                            with st.spinner(
                                f"Checking Scene {scene_number}..."
                            ):
                                review = review_scene_frame(
                                    project["id"],
                                    scene,
                                    frame_upload.getvalue(),
                                    frame_upload.type or "image/png",
                                )
                            st.session_state[
                                f"review_result_{project['id']}_{scene_number}"
                            ] = review

                        review = st.session_state.get(
                            f"review_result_{project['id']}_{scene_number}"
                        )
                        if review:
                            verdict = review.get("verdict", "")
                            score = review.get("overall_score")
                            st.write(
                                f"Review: {verdict or 'complete'}"
                                + (
                                    f" · {score}/100"
                                    if score is not None
                                    else ""
                                )
                            )


            if scenes:
                st.divider()
                st.button(
                    "Next → YouTube",
                    type="primary",
                    use_container_width=True,
                    key="next_to_youtube_from_scenes",
                    on_click=go_to_main_section,
                    args=("📺 YouTube",),
                )


    # =========================================================
    # AUDIO
    # =========================================================

    if main_section == "🎙️ Audio":
        if not project:
            st.info("Choose an episode first.")
        elif not project.get("script_json"):
            st.info("Finish the script first.")
        else:
            st.header("Narration Audio")
            st.write(
                "Turn the finished script into a voiceover you can take straight into your edit."
            )

            full_narration = narration_text(project["id"])
            script_runtime = script_runtime_report(
                load_json(project, "script_json", {}),
                project["target_minutes"],
            )

            if not full_narration:
                st.info("The script does not contain narration yet.")
            else:
                st.metric(
                    "Narration length",
                    f"{script_runtime['word_count']:,} words",
                )
                st.caption(
                    f"Episode goal: {float(project['target_minutes']):g} min · "
                    f"spoken script target: {script_runtime['target_words']:,} "
                    f"words (acceptable {script_runtime['min_words']:,}–"
                    f"{script_runtime['max_words']:,}). "
                    "Estimate only; generated audio will be measured."
                )
                if not script_runtime["matches_target"]:
                    st.error(
                        f"The saved script is too {'short' if script_runtime['status'] == 'too_short' else 'long'} "
                        "for the requested episode duration. "
                        "Narration generation is paused to prevent another "
                        "unintentionally short or long episode. "
                        "Return to Story & Script to generate a runtime-matched master."
                    )

                with st.expander("Preview narration text"):
                    st.write(full_narration)

                # The 30 official prebuilt voices are always available.
                voices = list_tts_voices()
                for extra in st.session_state.get("tts_extended_voice_entries", []):
                    if extra["id"] not in {v["id"] for v in voices}:
                        voices.append(extra)

                voice_lookup = {
                    voice["id"]: voice["display_name"]
                    for voice in voices
                }
                voice_ids = list(voice_lookup)
                st.caption(
                    "Choose from all 30 Gemini studio voices. Their descriptions "
                    "indicate the general speaking character, not a fixed accent."
                )

                selected_voice = st.selectbox(
                    "Narrator voice",
                    voice_ids,
                    index=voice_ids.index("Algenib"),
                    format_func=lambda voice_id: voice_lookup[voice_id],
                    key="narration_voice_selected",
                    help="Algenib is gravelly; try Charon for informative narration, "
                         "Gacrux for mature delivery, or Sulafat for warmth.",
                )

                if st.button(
                    "Load extended voice library",
                    use_container_width=True,
                    key="load_tts_extended_voices",
                ):
                    with st.spinner("Checking Google's extended voices..."):
                        try:
                            fetched = list_tts_voices(include_extended=True)
                            st.session_state["tts_extended_voice_entries"] = [
                                item for item in fetched
                                if item.get("source") == "extended"
                            ]
                            st.session_state.pop("tts_extended_voice_error", None)
                        except Exception as exc:
                            st.session_state["tts_extended_voice_error"] = str(exc)
                    st.rerun()
                if st.session_state.get("tts_extended_voice_error"):
                    st.warning(st.session_state["tts_extended_voice_error"])
                elif st.session_state.get("tts_extended_voice_entries"):
                    st.caption(
                        f"{len(st.session_state['tts_extended_voice_entries'])} "
                        "additional voices loaded for this session."
                    )

                voice_direction = st.text_area(
                    "Voice direction",
                    value=(
                        "Warm cinematic storyteller for a family audience. "
                        "Calm authority, clear diction, emotionally dynamic through suspense, "
                        "reflection, wonder and victory. Never robotic, frightening, preachy "
                        "or like a movie-trailer announcer."
                    ),
                    height=120,
                )

                if st.button(
                    "Create narration audio",
                    type="primary",
                    use_container_width=True,
                    disabled=not script_runtime["matches_target"],
                ):
                    if not _api_key():
                        st.error("Connect AI from the sidebar first.")
                    else:
                        with st.spinner("Creating narration audio..."):
                            audio_bytes = save_episode_narration(
                                project,
                                voice_id=selected_voice,
                                style_instruction=voice_direction,
                            )

                        st.session_state[
                            f"latest_audio_{project['id']}"
                        ] = audio_bytes
                        audio_result = audio_runtime_report(
                            audio_duration_seconds(audio_bytes),
                            project["target_minutes"],
                        )
                        if audio_result["matches_target"]:
                            st.success(
                                "Narration audio created and saved, and its measured "
                                "duration matches the episode goal."
                            )
                        else:
                            st.error(
                                f"Narration was saved, but runs "
                                f"{runtime_label(audio_result['actual_seconds'])} "
                                f"instead of the requested "
                                f"{runtime_label(audio_result['target_seconds'])}. "
                                "Scene Production will not silently change the episode "
                                "runtime. Adjust script pacing/voice direction and "
                                "regenerate narration before full production."
                            )

                latest_audio = st.session_state.get(
                    f"latest_audio_{project['id']}"
                )

                if latest_audio:
                    st.audio(latest_audio, format="audio/wav")
                    st.download_button(
                        "Download narration audio",
                        data=latest_audio,
                        file_name=f"{project['story_name']}_narration.wav",
                        mime="audio/wav",
                        use_container_width=True,
                    )

                saved_audio_files = list_project_assets(
                    project["id"],
                    "narration_audio",
                )

                if saved_audio_files:
                    latest = saved_audio_files[0]
                    url = signed_asset_url(latest.get("storage_path"))
                    if url and not latest_audio:
                        st.markdown("### Latest saved narration")
                        st.audio(url)

                latest_audio_check = None
                if saved_audio_files:
                    last_meta = saved_audio_files[0].get("metadata_json") or {}
                    if isinstance(last_meta, str):
                        try:
                            last_meta = json.loads(last_meta)
                        except ValueError:
                            last_meta = {}
                    if isinstance(last_meta, dict) and last_meta.get("duration_seconds"):
                        latest_audio_check = audio_runtime_report(
                            last_meta["duration_seconds"],
                            project["target_minutes"],
                        )
                        st.caption(
                            f"Saved voiceover: "
                            f"{runtime_label(latest_audio_check['actual_seconds'])} · "
                            f"requested episode: "
                            f"{runtime_label(latest_audio_check['target_seconds'])}"
                        )
                        if not latest_audio_check["matches_target"]:
                            st.warning(
                                "This voiceover is outside the episode runtime "
                                "range, so the full scene plan must not use it "
                                "as a replacement for your original target."
                            )

                if saved_audio_files or latest_audio:
                    st.divider()
                    st.button(
                        "Next → Scene Production",
                        type="primary",
                        use_container_width=True,
                        key="next_to_scene_production_from_audio",
                        on_click=go_to_main_section,
                        args=("🎞️ Scene Production",),
                    )


    # =========================================================
    # YOUTUBE
    # =========================================================

    if main_section == "📺 YouTube":
        if not project:
            st.info("Choose an episode first.")
        elif not project.get("script_json"):
            st.info("Finish the script first.")
        else:
            st.header("YouTube Package")
            st.write(
                "Create the title, thumbnail direction, description and pinned comment."
            )

            package = load_json(project, "package_json", {})

            if st.button(
                "Create YouTube package"
                if not package
                else "Create a new YouTube package",
                type="primary",
                use_container_width=True,
            ):
                with st.spinner("Packaging the episode..."):
                    make_package(project["id"])
                st.rerun()

            if package:
                title = package.get("strongest_recommended_title")

                if isinstance(title, dict):
                    title = title.get("title")

                if title:
                    st.markdown("### Recommended title")
                    st.success(title)

                options = package.get("title_options", [])
                if options:
                    with st.expander("Other title ideas"):
                        for option in options:
                            if isinstance(option, dict):
                                st.write("•", option.get("title") or str(option))
                            else:
                                st.write("•", option)

                thumbnail = package.get("strongest_thumbnail_recommendation")
                if thumbnail:
                    st.markdown("### Thumbnail direction")
                    if isinstance(thumbnail, dict):
                        for key, value in thumbnail.items():
                            st.markdown(f"**{key.replace('_', ' ').title()}**")
                            st.write(value)
                    else:
                        st.write(thumbnail)

                description = package.get("youtube_description")
                if description:
                    st.markdown("### Description")
                    st.code(description, wrap_lines=True)

                pinned = package.get("pinned_comment")
                if pinned:
                    st.markdown("### Pinned comment")
                    st.code(pinned, wrap_lines=True)

            st.divider()
            st.markdown("## After you publish")
            st.write(
                "Come back with the YouTube numbers. ToonScripture will keep a history "
                "so each new episode can learn from what actually worked."
            )

            with st.expander("Record performance"):
                m1, m2 = st.columns(2)
                with m1:
                    views = st.number_input(
                        "Views",
                        min_value=0,
                        value=0,
                        step=100,
                        key=f"views_{project['id']}",
                    )
                    impressions = st.number_input(
                        "Impressions",
                        min_value=0,
                        value=0,
                        step=100,
                        key=f"impressions_{project['id']}",
                    )
                    ctr = st.number_input(
                        "Click-through rate (%)",
                        min_value=0.0,
                        max_value=100.0,
                        value=0.0,
                        step=0.1,
                        key=f"ctr_{project['id']}",
                    )
                with m2:
                    avd = st.number_input(
                        "Average view duration (seconds)",
                        min_value=0,
                        value=0,
                        step=10,
                        key=f"avd_{project['id']}",
                    )
                    apv = st.number_input(
                        "Average percentage viewed (%)",
                        min_value=0.0,
                        max_value=100.0,
                        value=0.0,
                        step=0.1,
                        key=f"apv_{project['id']}",
                    )
                    subs = st.number_input(
                        "Subscribers gained",
                        min_value=0,
                        value=0,
                        step=1,
                        key=f"subs_{project['id']}",
                    )

                metric_notes = st.text_area(
                    "What did you notice?",
                    placeholder="Example: viewers dropped during the palace explanation, thumbnail performed well...",
                    key=f"metric_notes_{project['id']}",
                )

                if st.button(
                    "Save performance",
                    use_container_width=True,
                    key=f"save_metrics_{project['id']}",
                ):
                    save_episode_metrics(
                        project_id=project["id"],
                        views=int(views),
                        impressions=int(impressions),
                        ctr=float(ctr),
                        average_view_duration_seconds=int(avd),
                        average_percentage_viewed=float(apv),
                        subscribers_gained=int(subs),
                        notes=metric_notes,
                    )
                    st.success("Performance saved.")

            history = list_episode_metrics(project["id"])
            if history:
                latest_metrics = history[0]
                st.caption("Latest saved performance")
                h1, h2, h3 = st.columns(3)
                h1.metric("Views", f"{latest_metrics.get('views') or 0:,}")
                h2.metric("CTR", f"{latest_metrics.get('ctr') or 0:.1f}%")
                h3.metric(
                    "Avg. viewed",
                    f"{latest_metrics.get('average_percentage_viewed') or 0:.1f}%",
                )

            st.divider()
            st.markdown("## What ToonScripture is learning")
            learning = channel_performance_learning()

            episode_count = int(learning.get("episode_count", 0) or 0)
            confidence = learning.get("confidence") or "no_data"

            if episode_count == 0:
                st.caption(
                    "No channel lessons yet. Save performance after publishing episodes "
                    "and future treatments/scripts will begin using the evidence."
                )
            else:
                st.write(
                    f"**{episode_count} published episode"
                    + ("s" if episode_count != 1 else "")
                    + f" in the learning set · confidence: {confidence}**"
                )

                if confidence == "early":
                    st.caption(
                        "The sample is still small, so ToonScripture will treat these as observations, "
                        "not rules."
                    )
                elif confidence == "emerging":
                    st.caption(
                        "Patterns are starting to form, but they are still treated as hypotheses."
                    )
                else:
                    st.caption(
                        "There is enough history for ToonScripture to use repeated patterns more deliberately."
                    )

                for lesson in learning.get("lessons", []):
                    st.write("•", lesson)

                notes = learning.get("notes", [])
                if notes:
                    st.markdown("**Your saved observations**")
                    for note in notes:
                        st.write(
                            f"• {note.get('story_name')}: {note.get('note')}"
                        )

            if package:
                st.divider()
                st.button(
                    "Open free YouTube workflow",
                    type="primary",
                    use_container_width=True,
                    key="next_to_export",
                    on_click=go_to_main_section,
                    args=("📦 Export",),
                )


    # =========================================================
    # EXPORT
    # =========================================================

    if main_section == "📦 Export":
        if not project:
            st.info("Choose an episode first.")
        else:
            st.header("Export Project")
            st.write(
                "Take a clean copy of the episode with you for CapCut, archiving or backup."
            )

            bundle = {
                "project": {
                    "id": project.get("id"),
                    "story_name": project.get("story_name"),
                    "bible_reference": project.get("bible_reference"),
                    "target_minutes": project.get("target_minutes"),
                    "format": project.get("format"),
                    "status": project.get("status"),
                },
                "treatment": load_json(project, "treatment_json", {}),
                "script": load_json(project, "script_json", {}),
                "retention_review": load_json(project, "critique_json", {}),
                "visual_bible": load_json(project, "character_bible_json", {}),
                "scenes": load_json(project, "scenes_json", {}),
                "youtube_package": load_json(project, "package_json", {}),
            }

            json_bytes = json.dumps(
                bundle,
                indent=2,
                ensure_ascii=False,
            ).encode("utf-8")

            st.download_button(
                "Download full project backup",
                data=json_bytes,
                file_name=f"{project['story_name']}_toonscripture.json",
                mime="application/json",
                type="primary",
                use_container_width=True,
            )

            scene_data = bundle["scenes"]
            scene_list = scene_data.get("scenes", []) if isinstance(scene_data, dict) else []

            lines = [
                f"TOONSCRIPTURE PRODUCTION PACK",
                f"Story: {project['story_name']}",
                f"Bible: {project.get('bible_reference') or ''}",
                f"Target runtime: {project.get('target_minutes')} minutes",
                "",
            ]

            script = bundle["script"]
            if script:
                lines += ["NARRATION SCRIPT", "=" * 60, narration_text(project["id"]), ""]

            if scene_list:
                lines += ["SCENE PROMPTS", "=" * 60]
                export_bible = load_json(
                    project,
                    "character_bible_json",
                    {},
                )
                export_reference_rows = list_reference_assets(project["id"])
                export_reference_lookup = {
                    (row.get("reference_type"), row.get("name")): row
                    for row in export_reference_rows
                }
                for scene in scene_list:
                    package = compose_scene_package(
                        project["id"],
                        scene,
                        project=project,
                        bible=export_bible,
                        saved_lookup=export_reference_lookup,
                    )
                    lines += [
                        f"SCENE {scene.get('scene_number', '')}: {scene.get('scene_title', '')}",
                        "",
                        "NARRATION:",
                        str(scene.get("narration") or ""),
                        "",
                        "FRAME PROMPT:",
                        package.get("frame_prompt") or "",
                        "",
                        "VIDEO PROMPT:",
                        package.get("video_prompt") or "",
                        "",
                        "-" * 60,
                        "",
                    ]

            production_text = "\n".join(lines).encode("utf-8")

            render_youtube_handoff(project, bundle, json_bytes, production_text)
            st.divider()

            st.download_button(
                "Download production text for editing",
                data=production_text,
                file_name=f"{project['story_name']}_production_pack.txt",
                mime="text/plain",
                use_container_width=True,
            )

            st.caption(
                "Your working data is also saved in the cloud database. "
                "These downloads are portable copies for your own archive."
            )

            st.divider()
            st.markdown("### Not ready to publish this yet?")
            st.caption(
                "Archive this episode to remove it from your active workspace. "
                "All scripts, scenes, references and exports stay saved."
            )
            if st.button(
                "Archive this story",
                use_container_width=True,
                key=f"archive_story_{project['id']}",
            ):
                set_project_status(project["id"], "archived")
                st.session_state.pop("project_id", None)
                st.session_state.main_section = "🗃️ Archive"
                st.rerun()

            st.divider()
            st.markdown("### Ready for the next story?")
            st.caption(
                "Start another Bible story without leaving the workflow."
            )
            if st.button(
                "Start next story",
                type="primary",
                use_container_width=True,
                key=f"start_next_story_{project['id']}",
            ):
                start_new_episode_dialog()

    # =========================================================
    # ARCHIVE
    # =========================================================

    if main_section == "🗃️ Archive":
        st.header("Story Archive")
        st.write(
            "Park episodes here when you are not ready to publish or continue them yet. "
            "Nothing is deleted."
        )

        archived_projects = [
            p for p in resilient_list_projects()
            if (p.get("status") or "") == "archived"
        ]

        if not archived_projects:
            st.info("No archived stories yet.")
        else:
            st.caption(f"{len(archived_projects)} archived stories")

            for archived in archived_projects:
                st.markdown(f"### {archived['story_name']}")
                st.caption(
                    f"{archived.get('bible_reference') or 'Bible reference not set'} · "
                    f"{archived.get('target_minutes', 0)} min"
                )

                done, total = project_progress(archived)
                st.progress(
                    done / total if total else 0,
                    text=f"{done} of {total} preparation stages complete",
                )

                if st.button(
                    "Restore to active workspace",
                    type="primary",
                    use_container_width=True,
                    key=f"restore_archived_{archived['id']}",
                ):
                    set_project_status(
                        archived["id"],
                        inferred_project_status(archived),
                    )
                    st.session_state.project_id = archived["id"]
                    st.session_state.main_section = "🏠 Home"
                    st.rerun()

                st.divider()

