"""Prepare a local editing and YouTube handoff from an episode's saved work."""

import json
import math
import textwrap
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image, ImageDraw, ImageFont

from runtime_contract import (
    audio_duration_seconds,
    audio_runtime_report,
    runtime_label,
    script_fingerprint,
    script_narration_text,
    script_runtime_report,
)


MAX_NARRATION_BYTES = 50 * 1024 * 1024
FFMPEG_REVIEW = (
    "ffmpeg -n -loop 1 -framerate 24 -i review-cover.png -i narration.wav "
    "-c:v libx264 -preset veryfast -tune stillimage -pix_fmt yuv420p -c:a aac -b:a 128k "
    "-movflags +faststart -t {duration:.2f} -shortest narration-review.mp4"
)


def youtube_metadata(package):
    if not isinstance(package, dict):
        package = {}
    title = package.get("strongest_recommended_title")
    if isinstance(title, dict):
        title = title.get("title")
    thumbnail = package.get("strongest_thumbnail_recommendation")
    if isinstance(thumbnail, dict):
        thumbnail = json.dumps(thumbnail, ensure_ascii=False, indent=2)
    return {
        key: value.strip() if isinstance(value, str) else ""
        for key, value in {
            "title": title,
            "description": package.get("youtube_description"),
            "thumbnail_direction": thumbnail,
            "pinned_comment": package.get("pinned_comment"),
        }.items()
    }


def check_handoff(bundle, narration_metadata, *, measured_seconds=None):
    project = bundle["project"]
    script = bundle["script"]
    plan = bundle["scenes"]
    scenes = plan.get("scenes") if isinstance(plan, dict) else None
    scene_count = len(scenes) if isinstance(scenes, list) else 0
    if not isinstance(narration_metadata, dict):
        narration_metadata = {}
    metadata = youtube_metadata(bundle["youtube_package"])
    issues = []

    target = project.get("target_minutes")
    try:
        script_check = script_runtime_report(script, target)
    except ValueError:
        issues.append("Set a valid episode runtime.")
        script_check = None
    if not script_narration_text(script):
        issues.append("Save the narration script.")
    elif script_check and not script_check["matches_target"]:
        issues.append(
            f"The script is estimated at {runtime_label(script_check['estimated_seconds'])} "
            f"for a {runtime_label(script_check['target_minutes'] * 60)} target."
        )

    actual = measured_seconds if measured_seconds is not None else narration_metadata.get("duration_seconds")
    try:
        actual = float(actual)
        if not math.isfinite(actual) or actual <= 0:
            actual = None
    except (ValueError, TypeError, OverflowError):
        actual = None
    if actual is None:
        issues.append("Save a narration recording with a measured duration.")
    elif script_check and not audio_runtime_report(actual, target)["matches_target"]:
        issues.append(
            f"The narration runs {runtime_label(actual)} for a "
            f"{runtime_label(script_check['target_minutes'] * 60)} target."
        )

    recorded_script = narration_metadata.get("script_fingerprint")
    if (narration_metadata or measured_seconds is not None) and not recorded_script:
        issues.append("The saved narration has no verified script version.")
    elif recorded_script and recorded_script != script_fingerprint(script):
        issues.append("The saved narration is linked to an earlier script version.")

    if not scene_count:
        issues.append("Save a scene plan.")
    if not metadata["title"] or not metadata["description"]:
        issues.append("Save a YouTube title and description.")
    elif len(metadata["title"]) > 100:
        issues.append("Shorten the YouTube title to 100 characters or fewer.")

    return {"scene_count": scene_count, "issues": issues}


def _review_cover(title):
    image = Image.new("RGB", (1280, 720), "#10192B")
    draw = ImageDraw.Draw(image)
    draw.rectangle((88, 104, 198, 112), fill="#E8B36F")
    draw.text((88, 142), "TOONSCRIPTURE", fill="#E8B36F", font=ImageFont.load_default(size=30))
    lines = textwrap.wrap(title, width=26, max_lines=3, placeholder="…")
    draw.multiline_text(
        (88, 224), "\n".join(lines), fill="#F7F3E9", font=ImageFont.load_default(size=70), spacing=8,
    )
    draw.text((88, 590), "NARRATION REVIEW", fill="#D1DBEC", font=ImageFont.load_default(size=30))
    result = BytesIO()
    image.save(result, format="PNG")
    return result.getvalue()


def build_youtube_handoff(bundle, project_json, production_text, narration_metadata, *, narration=None):
    """Package one episode without changing its data or calling a provider."""
    if narration and len(narration) > MAX_NARRATION_BYTES:
        raise ValueError("The narration exceeds the 50 MB bundle limit. Clear the WAV option to export the text files.")
    measured = audio_duration_seconds(narration) if narration else None
    if narration is not None and measured is None:
        raise ValueError("The saved narration could not be read as WAV audio.")

    report = check_handoff(bundle, narration_metadata, measured_seconds=measured)
    metadata = youtube_metadata(bundle["youtube_package"])
    title = bundle["project"].get("story_name") or "Untitled episode"
    instructions = [
        f"# {title}",
        "",
        f"Saved scene prompts: {report['scene_count']}",
        "",
    ]
    if report["issues"]:
        instructions += ["## Before final editing", "", *(f"- {issue}" for issue in report["issues"]), ""]
    if narration:
        instructions += [
            "## Render a local narration review with FFmpeg", "",
            "Run this command from the extracted folder. It uses the saved narration and a title card.",
            "", "```sh", FFMPEG_REVIEW.format(duration=measured), "```", "",
        ]
    instructions += [
        "## YouTube handoff", "",
        "Edit the final video locally with your rendered clips and verified narration.",
        "Open YouTube Studio and upload the finished video as Private for review.",
        "Use youtube-metadata.txt for the title, description, thumbnail direction, and pinned comment.",
        "",
    ]
    fields = "\n\n".join(
        f"{name}\n{metadata[key]}" for name, key in (
            ("TITLE", "title"), ("DESCRIPTION", "description"),
            ("THUMBNAIL DIRECTION", "thumbnail_direction"), ("PINNED COMMENT", "pinned_comment"),
        ) if metadata[key]
    )
    result = BytesIO()
    with ZipFile(result, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr("README.md", "\n".join(instructions))
        archive.writestr("episode.json", project_json)
        archive.writestr("scene-prompts.txt", production_text)
        archive.writestr("narration-script.txt", script_narration_text(bundle["script"]))
        archive.writestr("youtube-metadata.txt", fields)
        if narration:
            archive.writestr("narration.wav", narration, compress_type=ZIP_STORED)
            archive.writestr("review-cover.png", _review_cover(title), compress_type=ZIP_STORED)
    return result.getvalue()
