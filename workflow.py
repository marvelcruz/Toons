import json
import os
import re
import time
import hashlib
from itertools import islice

from db import (
    claim_episode_preparation,
    release_episode_preparation,
    get_project,
    get_catalog_person,
    list_catalog_people,
    load_json,
    save_json,
    record_ai_usage,
    consume_ai_request,
    list_project_assets,
    save_project_asset,
    download_project_asset,
    channel_performance_learning,
)
from story_catalog import (
    list_catalog_stories,
    list_unstructured_people,
    save_story_structure,
)
from scene_planner import make_scene_plan
from runtime_contract import (
    audio_duration_seconds,
    script_narration_text,
    script_fingerprint,
    script_runtime_report,
    audio_runtime_report,
    runtime_label,
    DEFAULT_WORDS_PER_MINUTE,
    WORD_TOLERANCE,
)

from reference_library import (
    compact_playbook_text,
    writer_reference_context,
    prepare_story_style,
)


def _provider_post(*args, **kwargs):
    import requests

    consume_ai_request()
    return requests.post(*args, **kwargs)


def _api_keys():
    keys = []

    def add(name, value):
        value = str(value or "").strip()
        if value and all(item["value"] != value for item in keys):
            keys.append({"name": name, "value": value})

    try:
        import streamlit as st
        session_key = st.session_state.get("gemini_api_key", "")
        add("browser_session", session_key)
    except Exception:
        pass

    add("GEMINI_API_KEY", os.getenv("GEMINI_API_KEY", ""))

    for letter in "ABCDEFGHI":
        name = f"GEMINI_API_KEY_{letter}"
        add(name, os.getenv(name, ""))

    try:
        import streamlit as st
        if "GEMINI_API_KEY" in st.secrets:
            add("GEMINI_API_KEY", st.secrets["GEMINI_API_KEY"])
        for letter in "ABCDEFGHI":
            name = f"GEMINI_API_KEY_{letter}"
            if name in st.secrets:
                add(name, st.secrets[name])
    except Exception:
        pass

    try:
        import streamlit as st
        selected = str(
            st.session_state.get("gemini_primary_name", "")
            or os.getenv("GEMINI_PRIMARY_NAME", "")
            or ""
        ).strip()

        if selected:
            chosen = [item for item in keys if item["name"] == selected]
            others = [item for item in keys if item["name"] != selected]
            if chosen:
                keys = chosen + others
    except Exception:
        pass

    return keys


def _api_key():
    keys = _api_keys()
    return keys[0]["value"] if keys else ""


def _api_key_count():
    return len(_api_keys())


def _api_key_names():
    return [item["name"] for item in _api_keys()]


SECTION_KEY_MAP = {
    "treatment": "GEMINI_API_KEY_A",
    "script": "GEMINI_API_KEY_B",
    "retention": "GEMINI_API_KEY_C",
    "visual_bible": "GEMINI_API_KEY_I",
    "scenes": "GEMINI_API_KEY_E",
    "youtube": "GEMINI_API_KEY_F",
    "tts": "GEMINI_API_KEY_G",
    "vision": "GEMINI_API_KEY_H",
    "spare": "GEMINI_API_KEY_D",
}


def _api_keys_for(section):
    configured = _api_keys()
    target = SECTION_KEY_MAP.get(section)

    selected = []
    if target:
        selected.extend(
            item for item in configured
            if item["name"] == target
        )

    # Project D is the reserved spare. It is used only when the assigned
    # project is invalid, unavailable, or has a service-side failure.
    # It is never used to bypass a 429 quota response.
    if section != "spare":
        selected.extend(
            item for item in configured
            if item["name"] == "GEMINI_API_KEY_D"
            and all(existing["name"] != item["name"] for existing in selected)
        )

    if not selected and configured:
        selected.append(configured[0])

    return selected


def _api_key_for(section):
    entries = _api_keys_for(section)
    if not entries:
        return "", ""
    return entries[0]["value"], entries[0]["name"]


def _extract_json(text):
    """Accept valid JSON or a single fenced JSON object from an AI provider."""
    text = (text or "").strip()
    text = re.sub(r"^\x60{3}(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*\x60{3}$", "", text)
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _gemini_error_category(response):
    """Classify Google API failures without exposing API keys or request bodies."""
    try:
        body = response.json()
        detail = body.get("error", {}) if isinstance(body, dict) else {}
        detail = detail if isinstance(detail, dict) else {}
        message = str(detail.get("message") or "").lower()
        status = str(detail.get("status") or "").upper()
    except (ValueError, TypeError, AttributeError):
        message = ""
        status = ""

    if any(x in message for x in ("api key not valid", "invalid api key", "api_key_invalid")):
        return "INVALID_API_KEY"
    if "expired" in message and "key" in message:
        return "EXPIRED_API_KEY"
    if "permission" in message or "restricted" in message:
        return "PROJECT_ACCESS_RESTRICTED"
    if "service disabled" in message or "api has not been used" in message:
        return "API_NOT_ENABLED"
    if "billing" in message or "payment" in message:
        return "BILLING_OR_PROJECT_PREREQUISITE"
    if "model" in message and ("not found" in message or "not supported" in message):
        return "MODEL_UNAVAILABLE_FOR_PROJECT"
    if "token" in message and ("limit" in message or "exceed" in message):
        return "REQUEST_TOO_LARGE"
    if response.status_code == 503:
        return "PROVIDER_UNAVAILABLE"
    if response.status_code == 429:
        return "RATE_LIMITED"
    if response.status_code == 400:
        return "INVALID_REQUEST_OR_PROJECT_PREREQUISITE"
    return status or f"HTTP_{response.status_code}"


def diagnose_retention_connections():
    """
    On-demand, non-destructive smoke test. Keys stay on the server and no
    project scripts are sent to providers. This does use a tiny API request.
    """
    import requests

    results = []
    configured = _api_keys()
    google_keys = {
        entry["name"]: entry["value"] for entry in configured
        if entry["name"] in {"GEMINI_API_KEY_C", "GEMINI_API_KEY_D"}
    }
    # The endpoint and model match the production retention request.
    model = str(
        os.getenv("TOONSCRIPTURE_RETENTION_GEMINI_MODEL")
        or os.getenv("GEMINI_MODEL")
        or "gemini-3.8-flash"
    ).strip().removeprefix("models/")
    for name in ("GEMINI_API_KEY_C", "GEMINI_API_KEY_D"):
        if name not in google_keys:
            results.append({"provider": name, "status": "NOT CONFIGURED"})
            continue
        try:
            config = {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "maxOutputTokens": 120,
            }
            if model.startswith(("gemini-3", "gemini-4")):
                config["thinkingConfig"] = {"thinkingLevel": "low"}
            response = _provider_post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": google_keys[name], "Content-Type": "application/json"},
                json={
                    "contents": [{"role": "user", "parts": [
                        {"text": 'Return exactly this JSON object: {"connected": true}'}
                    ]}],
                    "generationConfig": config,
                },
                timeout=(5, 12),
            )
            if response.ok:
                results.append({"provider": name, "status": "WORKING", "http": 200})
            else:
                results.append({
                    "provider": name, "status": _gemini_error_category(response),
                    "http": response.status_code,
                })
        except requests.Timeout:
            results.append({"provider": name, "status": "TIMED OUT"})
        except requests.RequestException:
            results.append({"provider": name, "status": "NETWORK ERROR"})

    openrouter_keys = _openrouter_keys()
    if not openrouter_keys:
        results.append({"provider": "OPENROUTER", "status": "NOT CONFIGURED"})
    else:
        try:
            response = _provider_post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {openrouter_keys[0]['value']}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://toonscripture.onrender.com",
                    "X-Title": "ToonScripture OS",
                },
                json={
                    "model": (
                        os.getenv("TOONSCRIPTURE_RETENTION_OPENROUTER_MODEL", "openrouter/free")
                        .strip() or "openrouter/free"
                    ),
                    "messages": [
                        {"role": "user", "content": 'Return exactly {"connected": true} as JSON.'}
                    ],
                    "provider": {"require_parameters": True},
                    "response_format": {"type": "json_object"},
                    "max_tokens": 100,
                },
                timeout=(5, 12),
            )
            if response.ok:
                choices = response.json().get("choices") or []
                raw = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
                parsed = _extract_json(str(raw))
                if not isinstance(parsed, dict):
                    raise ValueError("The provider did not return a JSON object.")
                results.append({"provider": "OPENROUTER", "status": "WORKING", "http": 200})
            else:
                results.append({
                    "provider": "OPENROUTER", "status": f"HTTP {response.status_code}",
                    "http": response.status_code,
                })
        except (ValueError, KeyError, TypeError):
            results.append({"provider": "OPENROUTER", "status": "INVALID JSON"})
        except requests.Timeout:
            results.append({"provider": "OPENROUTER", "status": "TIMED OUT"})
        except requests.RequestException:
            results.append({"provider": "OPENROUTER", "status": "NETWORK ERROR"})
    return results


def _openrouter_keys():
    keys = []

    def add(name, value):
        value = str(value or "").strip()
        if value and all(item["value"] != value for item in keys):
            keys.append({"name": name, "value": value})

    add("OPENROUTER_API_KEY", os.getenv("OPENROUTER_API_KEY", ""))

    for letter in "ABCDEFGHI":
        name = f"OPENROUTER_API_KEY_{letter}"
        add(name, os.getenv(name, ""))

    try:
        import streamlit as st
        if "OPENROUTER_API_KEY" in st.secrets:
            add("OPENROUTER_API_KEY", st.secrets["OPENROUTER_API_KEY"])
        for letter in "ABCDEFGHI":
            name = f"OPENROUTER_API_KEY_{letter}"
            if name in st.secrets:
                add(name, st.secrets[name])
    except Exception:
        pass

    return keys


def _openrouter_key():
    keys = _openrouter_keys()
    return keys[0]["value"] if keys else ""


def _openrouter_key_count():
    return len(_openrouter_keys())


def _openrouter_key_names():
    return [item["name"] for item in _openrouter_keys()]

def _anthropic_key():
    key = str(os.getenv("ANTHROPIC_API_KEY", "") or "").strip()
    if key:
        return key

    try:
        import streamlit as st
        if "ANTHROPIC_API_KEY" in st.secrets:
            return str(st.secrets["ANTHROPIC_API_KEY"] or "").strip()
    except Exception:
        pass

    return ""


def _creative_provider():
    value = str(
        os.getenv("TOONSCRIPTURE_CREATIVE_PROVIDER", "auto") or "auto"
    ).strip().lower()
    return value if value in {"auto", "claude", "existing"} else "auto"


def _call_claude_json(system_prompt, user_prompt, temperature=0.3, section="general"):
    key = _anthropic_key()
    if not key:
        raise RuntimeError("Claude is not connected.")

    import requests

    model = str(
        os.getenv("CLAUDE_MODEL", "claude-sonnet-4-5") or "claude-sonnet-4-5"
    ).strip()

    payload = {
        "model": model,
        "max_tokens": 16000,
        "temperature": temperature,
        "system": system_prompt,
        "messages": [
            {
                "role": "user",
                "content": (
                    user_prompt
                    + "\n\nReturn valid JSON only. Do not wrap it in markdown."
                ),
            }
        ],
    }

    try:
        response = _provider_post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json=payload,
            timeout=180,
        )
    except requests.Timeout as exc:
        record_ai_usage(
            project_name="ANTHROPIC_CLAUDE",
            section_name=section,
            model_name=model,
            outcome="timeout",
            http_status=None,
        )
        raise RuntimeError("Claude timed out.") from exc
    except requests.RequestException as exc:
        record_ai_usage(
            project_name="ANTHROPIC_CLAUDE",
            section_name=section,
            model_name=model,
            outcome="network_error",
            http_status=None,
        )
        raise RuntimeError(f"Claude network error: {exc}") from exc

    if not response.ok:
        record_ai_usage(
            project_name="ANTHROPIC_CLAUDE",
            section_name=section,
            model_name=model,
            outcome="error",
            http_status=response.status_code,
        )
        raise RuntimeError(
            f"Claude returned HTTP {response.status_code}: {response.text[:500]}"
        )

    data = response.json()
    blocks = data.get("content") or []
    text = "".join(
        str(block.get("text") or "")
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "text"
    ).strip()

    if not text:
        record_ai_usage(
            project_name="ANTHROPIC_CLAUDE",
            section_name=section,
            model_name=model,
            outcome="empty",
            http_status=response.status_code,
        )
        raise RuntimeError("Claude returned an empty response.")

    try:
        parsed = _extract_json(text)
    except Exception as exc:
        record_ai_usage(
            project_name="ANTHROPIC_CLAUDE",
            section_name=section,
            model_name=model,
            outcome="invalid_json",
            http_status=response.status_code,
        )
        raise RuntimeError(f"Claude returned invalid JSON: {exc}") from exc

    record_ai_usage(
        project_name="ANTHROPIC_CLAUDE",
        section_name=section,
        model_name=model,
        outcome="success",
        http_status=response.status_code,
    )
    print(
        f"[ToonScripture] {section}: Claude completed via {model}",
        flush=True,
    )
    return parsed


def _call_qwen_json(system_prompt, user_prompt, temperature=0.3, section="general"):
    key_entries = _openrouter_keys()
    if not key_entries:
        raise RuntimeError("OpenRouter is not connected.")

    import requests

    model = "openrouter/free"
    last_error = None

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    user_prompt
                    + "\n\nReturn valid JSON only. Do not wrap it in markdown."
                ),
            },
        ],
        "temperature": temperature,
        "max_tokens": 16384,
        "response_format": {"type": "json_object"},
        "provider": {"require_parameters": True, "data_collection": "deny", "zdr": True},
    }

    # One OpenRouter collaborator, backed by a pool of authorized keys.
    # A key is tried at most twice for transient upstream errors; if it cannot
    # serve the request, the next configured key gets a turn.
    for key_entry in key_entries:
        key = key_entry["value"]
        key_name = key_entry["name"]

        for attempt in range(2):
            try:
                response = _provider_post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://toonscripture.onrender.com",
                        "X-Title": "ToonScripture OS",
                    },
                    json=payload,
                    timeout=180,
                )

                if not response.ok:
                    record_ai_usage(
                        project_name=key_name,
                        section_name=section,
                        model_name=model,
                        outcome="error",
                        http_status=response.status_code,
                    )
                    last_error = RuntimeError(
                        f"{key_name} returned HTTP {response.status_code}: "
                        f"{response.text[:500]}"
                    )

                    # Retry the same key once for transient provider trouble.
                    if response.status_code in (502, 503, 504) and attempt == 0:
                        time.sleep(2)
                        continue

                    # Quota/access/rate failures move to the next configured key.
                    break

                data = response.json()
                routed_model = str(data.get("model") or model)
                choices = data.get("choices") or []

                if not choices:
                    record_ai_usage(
                        project_name=key_name,
                        section_name=section,
                        model_name=routed_model,
                        outcome="empty",
                        http_status=response.status_code,
                    )
                    last_error = RuntimeError(
                        f"{key_name} routed to {routed_model}, but no generated text was returned."
                    )
                    if attempt == 0:
                        time.sleep(1)
                        continue
                    break

                message = choices[0].get("message") or {}
                content = message.get("content", "")
                if isinstance(content, list):
                    content = "".join(
                        str(part.get("text") or "")
                        for part in content
                        if isinstance(part, dict)
                    )

                text = str(content or "").strip()

                if not text:
                    for field in ("output_text", "reasoning_content"):
                        value = message.get(field)
                        if value:
                            text = str(value).strip()
                            if text:
                                break

                if not text:
                    record_ai_usage(
                        project_name=key_name,
                        section_name=section,
                        model_name=routed_model,
                        outcome="empty",
                        http_status=response.status_code,
                    )
                    last_error = RuntimeError(
                        f"{key_name} routed to {routed_model}, but the response was empty."
                    )
                    if attempt == 0:
                        time.sleep(1)
                        continue
                    break

                try:
                    parsed = _extract_json(text)
                except Exception as exc:
                    record_ai_usage(
                        project_name=key_name,
                        section_name=section,
                        model_name=routed_model,
                        outcome="invalid_json",
                        http_status=response.status_code,
                    )
                    last_error = RuntimeError(
                        f"{key_name} routed to {routed_model}, but it returned invalid JSON: {exc}"
                    )
                    if attempt == 0:
                        time.sleep(1)
                        continue
                    break

                record_ai_usage(
                    project_name=key_name,
                    section_name=section,
                    model_name=routed_model,
                    outcome="success",
                    http_status=response.status_code,
                )
                # Keep a generic aggregate row for the existing provider-status UI.
                record_ai_usage(
                    project_name="OPENROUTER_FREE_AI",
                    section_name=section,
                    model_name=routed_model,
                    outcome="success",
                    http_status=response.status_code,
                )
                print(
                    f"[ToonScripture] {section}: OpenRouter completed via "
                    f"{routed_model} using {key_name}",
                    flush=True,
                )
                return parsed

            except requests.Timeout as exc:
                last_error = exc
                record_ai_usage(
                    project_name=key_name,
                    section_name=section,
                    model_name=model,
                    outcome="timeout",
                    http_status=None,
                )
                if attempt == 0:
                    continue
                break

            except requests.RequestException as exc:
                last_error = exc
                record_ai_usage(
                    project_name=key_name,
                    section_name=section,
                    model_name=model,
                    outcome="network_error",
                    http_status=None,
                )
                if attempt == 0:
                    continue
                break

    raise RuntimeError(
        "OpenRouter Free AI could not complete this request with any configured key. "
        f"Last error: {last_error}"
    )

def _synthesize_gemini_qwen(
    system_prompt,
    user_prompt,
    temperature,
    section,
    gemini_output,
    qwen_output,
):
    synthesis_system = """
You are ToonScripture's senior editorial director.
You receive two independent JSON candidates for the same production task:
one from Gemini and one from a free OpenRouter model.

Create one final superior result.

Rules:
- Follow the original requested schema exactly.
- Combine the strongest useful details from both candidates.
- Resolve disagreements using Scripture, historical plausibility, internal continuity,
  cinematic clarity, retention, and production usefulness.
- Prefer grounded, specific details over generic filler.
- Remove duplication.
- Do not invent unsupported factual claims.
- Preserve all important production constraints.
- Return valid JSON only.
"""

    synthesis_prompt = f"""
ORIGINAL SYSTEM INSTRUCTION:
{system_prompt}

ORIGINAL TASK:
{user_prompt}

GEMINI CANDIDATE:
{json.dumps(gemini_output, ensure_ascii=False, indent=2)}

OPENROUTER FREE MODEL CANDIDATE:
{json.dumps(qwen_output, ensure_ascii=False, indent=2)}

Produce the single best final JSON output for section: {section}.
"""

    return _call_gemini_only(
        synthesis_system,
        synthesis_prompt,
        temperature=min(float(temperature or 0.3), 0.3),
        section=section,
    )



def _synthesize_creative_room(
    system_prompt,
    user_prompt,
    temperature,
    section,
    gemini_output=None,
    openrouter_output=None,
    claude_output=None,
):
    candidates = {}
    if gemini_output is not None:
        candidates["Gemini"] = gemini_output
    if openrouter_output is not None:
        candidates["OpenRouter Free"] = openrouter_output
    if claude_output is not None:
        candidates["Claude"] = claude_output

    if not candidates:
        raise RuntimeError("No creative candidates were available to synthesize.")

    if len(candidates) == 1:
        return next(iter(candidates.values()))

    synthesis_system = """
You are ToonScripture's senior editorial director running a collaborative writers' room.

You receive independent candidate outputs from multiple AI collaborators.
Your job is NOT to pick one winner. Build a stronger final result by combining
the best reasoning, writing, structure, emotional detail, retention ideas and
scriptural grounding from all useful candidates.

Rules:
- Follow the original requested JSON schema exactly.
- Preserve Scripture and factual accuracy above stylistic preference.
- Reconcile contradictions instead of blindly averaging them.
- Keep the strongest specific ideas and remove weaker duplication.
- Improve pacing, clarity, emotional movement, cinematic usefulness and retention.
- Do not mention the collaboration process in the final output.
- Return valid JSON only.
"""

    synthesis_prompt = f"""
ORIGINAL SYSTEM INSTRUCTION:
{system_prompt}

ORIGINAL TASK:
{user_prompt}

COLLABORATOR CANDIDATES:
{json.dumps(candidates, ensure_ascii=False, indent=2)}

Create one unified final JSON result for section: {section}.
"""

    # Gemini acts as the editorial compositor when available. If that final
    # synthesis call fails, OpenRouter gets a chance to combine the room.
    try:
        return _call_gemini_only(
            synthesis_system,
            synthesis_prompt,
            temperature=min(float(temperature or 0.3), 0.3),
            section=section,
        )
    except Exception as gemini_exc:
        if _openrouter_key():
            try:
                return _call_qwen_json(
                    synthesis_system,
                    synthesis_prompt,
                    temperature=min(float(temperature or 0.3), 0.3),
                    section=section,
                )
            except Exception as openrouter_exc:
                raise RuntimeError(
                    f"Creative synthesis failed. Gemini: {gemini_exc} | "
                    f"OpenRouter: {openrouter_exc}"
                ) from openrouter_exc
        raise


def _call_gemini_only(system_prompt, user_prompt, temperature=0.3, section="general"):
    """Make bounded Gemini calls without long model/attempt retry chains.

    The section's assigned project remains primary. The reserved spare is used
    only for auth, service or network failures; HTTP 429 never triggers a
    project switch. A hard wall-clock budget prevents retries from stacking.
    """
    key_entries = _api_keys_for(section)
    if not key_entries:
        raise RuntimeError(
            "Gemini is not connected yet. Add the Gemini API keys in the deployment secrets."
        )

    import requests

    preferred = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    preferred = str(preferred or "").strip().strip('"').strip("'")
    if preferred.startswith("GEMINI_MODEL="):
        preferred = preferred.split("=", 1)[1].strip()
    if preferred.startswith("models/"):
        preferred = preferred.split("/", 1)[1].strip()

    # Keep one known-good alternate for model-specific 400/404/503 responses.
    models = []
    for model in [preferred, "gemini-3.8-flash", "gemini-3.7-flash"]:
        model = str(model or "").strip()
        if model.startswith("gemini-") and model not in models:
            models.append(model)
    models = models[:2]

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
        },
    }
    if section in {"treatment", "visual_bible"}:
        payload["tools"] = [{"google_search": {}}]

    budget_seconds = max(
        20, min(100, int(os.getenv("TOONSCRIPTURE_GEMINI_REQUEST_BUDGET_SECONDS", "90")))
    )
    request_timeout = max(
        10, min(55, int(os.getenv("TOONSCRIPTURE_GEMINI_REQUEST_TIMEOUT_SECONDS", "50")))
    )
    deadline = time.monotonic() + budget_seconds
    last_error = None

    for key_index, key_entry in enumerate(key_entries):
        key = key_entry["value"]
        try_next_key = False

        for model in models:
            remaining = deadline - time.monotonic()
            if remaining < 5:
                break
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model}:generateContent"
            )
            try:
                response = _provider_post(
                    url,
                    headers={
                        "x-goog-api-key": key,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=(5, max(5, min(request_timeout, int(remaining)))),
                )
                record_ai_usage(
                    project_name=key_entry["name"],
                    section_name=section,
                    model_name=model,
                    outcome="success" if response.ok else "error",
                    http_status=response.status_code,
                )

                if response.ok:
                    data = response.json()
                    candidates = data.get("candidates") or []
                    if not candidates:
                        raise RuntimeError("Google returned no generated text. Please try again.")
                    parts = candidates[0].get("content", {}).get("parts", [])
                    generated = "".join(
                        str(part.get("text") or "") for part in parts
                    ).strip()
                    if not generated:
                        raise RuntimeError("Google returned an empty response. Please try again.")
                    return _extract_json(generated)

                status = response.status_code
                last_error = RuntimeError(
                    f"Gemini returned HTTP {status}: {response.text[:500]}"
                )
                if status == 429:
                    raise RuntimeError(
                        "The assigned Gemini project's quota is temporarily exhausted. "
                        "ToonScripture did not switch projects automatically. "
                        "Please retry later or increase quota on that project."
                    )
                if status in (401, 403):
                    try_next_key = True
                    break
                if status == 400:
                    body = response.text.lower()
                    key_problem_markers = (
                        "api key not valid", "api_key_invalid", "permission denied",
                        "permission_denied", "service disabled", "service_disabled",
                        "has not been used", "access not configured",
                    )
                    if any(marker in body for marker in key_problem_markers):
                        try_next_key = True
                        break
                # Model-specific errors get one alternate model, not repeated retries.
                continue
            except requests.Timeout as exc:
                record_ai_usage(
                    project_name=key_entry["name"], section_name=section,
                    model_name=model, outcome="timeout", http_status=None,
                )
                last_error = exc
                try_next_key = True
                break
            except requests.RequestException as exc:
                record_ai_usage(
                    project_name=key_entry["name"], section_name=section,
                    model_name=model, outcome="network_error", http_status=None,
                )
                last_error = exc
                try_next_key = True
                break

        if try_next_key and key_index < len(key_entries) - 1:
            continue
        if time.monotonic() >= deadline:
            break
        if not try_next_key:
            break

    raise RuntimeError(
        "Gemini could not complete this request within its bounded time window. "
        "Your saved work is unchanged. "
        f"Last error: {last_error or 'request budget reached'}"
    )

def _fast_treatment_json(system_prompt, user_prompt, temperature=0.25, progress=None):
    """Generate a story treatment with one bounded Gemini request and one bounded OpenRouter fallback.

    Treatment used to inherit the general retry chain: several Gemini models,
    up to three 120-second attempts per model, then multiple 180-second
    OpenRouter attempts across configured keys. That is not acceptable for an
    interactive production workflow. This route caps provider waiting time and
    never fans out across keys or models.
    """
    import requests

    errors = []

    def announce(message):
        if progress:
            try:
                progress(message)
            except Exception:
                pass
        print(f"[ToonScripture] treatment: {message}", flush=True)

    def validate(value):
        if not isinstance(value, dict):
            raise ValueError("The AI returned JSON, but not a treatment object.")
        if not value:
            raise ValueError("The AI returned an empty treatment.")
        return value

    # One grounded Gemini request on the assigned treatment project.
    gemini_entries = _api_keys_for("treatment")
    if gemini_entries:
        entry = gemini_entries[0]
        model = str(
            os.getenv("TOONSCRIPTURE_TREATMENT_GEMINI_MODEL")
            or os.getenv("GEMINI_MODEL")
            or "gemini-3.8-flash"
        ).strip().strip('"').strip("'").removeprefix("models/")
        if not model.startswith("gemini-"):
            model = "gemini-3.8-flash"

        announce(f"Checking Gemini once with {model}; Scripture search is enabled.")
        started = time.monotonic()
        try:
            response = _provider_post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={
                    "x-goog-api-key": entry["value"],
                    "Content-Type": "application/json",
                },
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {
                        "temperature": temperature,
                        "responseMimeType": "application/json",
                        "maxOutputTokens": 8192,
                    },
                    "tools": [{"google_search": {}}],
                },
                timeout=(8, 55),
            )
            if not response.ok:
                category = _gemini_error_category(response)
                record_ai_usage(
                    project_name=entry["name"],
                    section_name="treatment",
                    model_name=model,
                    outcome="error",
                    http_status=response.status_code,
                )
                errors.append(f"Gemini: HTTP {response.status_code} ({category})")
                announce(
                    f"Gemini returned HTTP {response.status_code} ({category}); "
                    "trying one bounded backup request."
                )
            else:
                data = response.json()
                candidates = data.get("candidates") or []
                parts = (
                    (candidates[0].get("content") or {}).get("parts")
                    if candidates else []
                )
                raw = "".join(
                    str(part.get("text") or "")
                    for part in (parts or [])
                    if isinstance(part, dict)
                )
                result = validate(_extract_json(raw))
                record_ai_usage(
                    project_name=entry["name"],
                    section_name="treatment",
                    model_name=model,
                    outcome="success",
                    http_status=response.status_code,
                )
                announce(
                    f"Gemini completed the treatment in "
                    f"{time.monotonic() - started:.1f}s."
                )
                return result
        except requests.Timeout:
            record_ai_usage(
                project_name=entry["name"],
                section_name="treatment",
                model_name=model,
                outcome="timeout",
                http_status=None,
            )
            errors.append("Gemini: timed out after 55 seconds")
            announce("Gemini timed out; trying one bounded backup request.")
        except requests.RequestException as exc:
            record_ai_usage(
                project_name=entry["name"],
                section_name="treatment",
                model_name=model,
                outcome="network_error",
                http_status=None,
            )
            errors.append(f"Gemini: network error ({type(exc).__name__})")
            announce("Gemini had a network error; trying one bounded backup request.")
        except (ValueError, KeyError, TypeError) as exc:
            record_ai_usage(
                project_name=entry["name"],
                section_name="treatment",
                model_name=model,
                outcome="invalid_json",
                http_status=None,
            )
            errors.append(f"Gemini: invalid response ({type(exc).__name__})")
            announce("Gemini returned an unusable response; trying one bounded backup request.")
    else:
        errors.append("Gemini: no treatment API key is configured.")

    # One OpenRouter request, one configured key, no retries or key rotation.
    openrouter_entries = _openrouter_keys()
    if openrouter_entries:
        entry = openrouter_entries[0]
        model = (
            os.getenv("TOONSCRIPTURE_TREATMENT_OPENROUTER_MODEL", "openrouter/free").strip()
            or "openrouter/free"
        )
        announce(
            "Gemini is unavailable. Using one OpenRouter backup request; "
            "this fallback does not have live Google Search grounding, so verify "
            "any extra historical claims and cross-references."
        )
        started = time.monotonic()
        try:
            response = _provider_post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {entry['value']}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://toonscripture.onrender.com",
                    "X-Title": "ToonScripture OS",
                },
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": user_prompt + "\n\nReturn one complete JSON object only.",
                        },
                    ],
                    "temperature": temperature,
                    "max_tokens": 8192,
                    "response_format": {"type": "json_object"},
                    "provider": {"require_parameters": True, "data_collection": "deny", "zdr": True},
                },
                timeout=(8, 55),
            )
            if not response.ok:
                record_ai_usage(
                    project_name=entry["name"],
                    section_name="treatment",
                    model_name=model,
                    outcome="error",
                    http_status=response.status_code,
                )
                errors.append(f"OpenRouter: HTTP {response.status_code}")
            else:
                data = response.json()
                choices = data.get("choices") or []
                message = (choices[0] or {}).get("message") if choices else {}
                content = (message or {}).get("content") or ""
                if isinstance(content, list):
                    content = "".join(
                        str(part.get("text") or "")
                        for part in content
                        if isinstance(part, dict)
                    )
                result = validate(_extract_json(str(content).strip()))
                routed_model = str(data.get("model") or model)
                record_ai_usage(
                    project_name=entry["name"],
                    section_name="treatment",
                    model_name=routed_model,
                    outcome="success",
                    http_status=response.status_code,
                )
                announce(
                    f"OpenRouter completed the treatment in "
                    f"{time.monotonic() - started:.1f}s."
                )
                return result
        except requests.Timeout:
            record_ai_usage(
                project_name=entry["name"],
                section_name="treatment",
                model_name=model,
                outcome="timeout",
                http_status=None,
            )
            errors.append("OpenRouter: timed out after 55 seconds")
        except requests.RequestException as exc:
            record_ai_usage(
                project_name=entry["name"],
                section_name="treatment",
                model_name=model,
                outcome="network_error",
                http_status=None,
            )
            errors.append(f"OpenRouter: network error ({type(exc).__name__})")
        except (ValueError, KeyError, TypeError) as exc:
            record_ai_usage(
                project_name=entry["name"],
                section_name="treatment",
                model_name=model,
                outcome="invalid_json",
                http_status=None,
            )
            errors.append(f"OpenRouter: invalid response ({type(exc).__name__})")
    else:
        errors.append("OpenRouter: no API key is configured.")

    raise RuntimeError(
        "Story treatment could not be completed within the bounded provider window. "
        "Your episode is still saved. " + " | ".join(errors)
    )


def call_json(system_prompt, user_prompt, temperature=0.3, section="general", progress=None):
    # Treatment is an interactive step: use one grounded Gemini request and
    # one short OpenRouter fallback instead of the unbounded general retry chain.
    if section == "treatment":
        return _fast_treatment_json(
            system_prompt, user_prompt, temperature=temperature, progress=progress
        )
    # Creative work runs as a writers' room instead of a primary/fallback chain.
    # Gemini and the OpenRouter free-model pool independently work the same task,
    # then ToonScripture synthesizes their strongest ideas into one result.
    # Claude can join the room too when explicitly connected.
    creative_sections = {"script", "retention"}
    has_qwen = bool(_openrouter_key())
    errors = []

    if section in creative_sections:
        gemini_output = None
        qwen_output = None
        claude_output = None

        try:
            gemini_output = _call_gemini_only(
                system_prompt,
                user_prompt,
                temperature=temperature,
                section=section,
            )
        except Exception as exc:
            errors.append(f"Gemini: {exc}")
            print(
                f"[ToonScripture] {section}: Gemini collaborator failed: {exc}",
                flush=True,
            )

        if has_qwen:
            try:
                qwen_output = _call_qwen_json(
                    system_prompt,
                    user_prompt,
                    temperature=temperature,
                    section=section,
                )
            except Exception as exc:
                errors.append(f"OpenRouter Free Models: {exc}")
                print(
                    f"[ToonScripture] {section}: OpenRouter collaborator failed: {exc}",
                    flush=True,
                )

        provider = _creative_provider()
        if provider in {"auto", "claude"} and _anthropic_key():
            try:
                claude_output = _call_claude_json(
                    system_prompt,
                    user_prompt,
                    temperature=temperature,
                    section=section,
                )
            except Exception as exc:
                errors.append(f"Claude: {exc}")
                print(
                    f"[ToonScripture] {section}: Claude collaborator failed: {exc}",
                    flush=True,
                )

        available = [
            item
            for item in (gemini_output, qwen_output, claude_output)
            if item is not None
        ]

        if not available:
            raise RuntimeError(
                "No creative AI collaborator could complete this step. "
                + " | ".join(errors)
            )

        if len(available) == 1:
            return available[0]

        try:
            return _synthesize_creative_room(
                system_prompt,
                user_prompt,
                temperature,
                section,
                gemini_output=gemini_output,
                openrouter_output=qwen_output,
                claude_output=claude_output,
            )
        except Exception as exc:
            errors.append(f"Creative synthesis: {exc}")
            # If synthesis itself fails, prefer the grounded Gemini candidate,
            # then the free-model candidate, then Claude.
            if gemini_output is not None:
                return gemini_output
            if qwen_output is not None:
                return qwen_output
            return claude_output

    gemini_output = None
    qwen_output = None

    print(
        f"[ToonScripture] {section}: OpenRouter configured = {has_qwen}",
        flush=True,
    )

    # Scene Production tries OpenRouter first so an exhausted Gemini scene
    # project cannot prevent the second model from participating.
    if section == "scenes" and has_qwen:
        try:
            print("[ToonScripture] scenes: calling OpenRouter Free Models", flush=True)
            qwen_output = _call_qwen_json(
                system_prompt,
                user_prompt,
                temperature=temperature,
                section=section,
            )
            print("[ToonScripture] scenes: OpenRouter Free Models completed", flush=True)
        except Exception as exc:
            errors.append(f"OpenRouter Free Models: {exc}")
            print(f"[ToonScripture] scenes: OpenRouter Free Models failed: {exc}", flush=True)

    try:
        gemini_output = _call_gemini_only(
            system_prompt,
            user_prompt,
            temperature=temperature,
            section=section,
        )
    except Exception as exc:
        errors.append(f"Gemini: {exc}")

    if section != "scenes" and has_qwen:
        try:
            print(
                f"[ToonScripture] {section}: calling OpenRouter Free Models",
                flush=True,
            )
            qwen_output = _call_qwen_json(
                system_prompt,
                user_prompt,
                temperature=temperature,
                section=section,
            )
            print(
                f"[ToonScripture] {section}: OpenRouter Free Models completed",
                flush=True,
            )
        except Exception as exc:
            errors.append(f"OpenRouter Free Models: {exc}")
            print(
                f"[ToonScripture] {section}: OpenRouter Free Models failed: {exc}",
                flush=True,
            )

    if gemini_output is not None and qwen_output is not None:
        try:
            return _synthesize_gemini_qwen(
                system_prompt,
                user_prompt,
                temperature,
                section,
                gemini_output,
                qwen_output,
            )
        except Exception as exc:
            errors.append(f"Synthesis: {exc}")
            return gemini_output

    if gemini_output is not None:
        return gemini_output

    if qwen_output is not None:
        return qwen_output

    if not has_qwen:
        errors.append(
            "OpenRouter key was not detected by the running Render service."
        )

    raise RuntimeError(
        "Neither Gemini nor OpenRouter Free Models could complete this step. "
        + " | ".join(errors)
    )


STORY_CATALOG_ARCHITECT_SYSTEM = """
You are ToonScripture's Story Catalog Architect.

Your job is to decide whether a Bible story should be ONE episode, TWO episodes,
or THREE episodes. Default to one episode. Never create extra parts merely
because a person appears across many chapters.

Split only when the biblical material contains genuinely distinct dramatic arcs
that can each sustain their own hook, conflict, climax and resolution.

Also detect when several catalog people belong to the SAME production story.
For example, two characters in one tightly connected event should not create
duplicate videos just because they have separate character records.

Rules:
- episode_count must be 1, 2 or 3.
- Prefer 1 unless a split materially improves storytelling.
- Never split one tightly connected event in half just to manufacture Part 2.
- Each multipart episode must have a distinct dramatic question and payoff.
- related_person_ids may ONLY contain IDs supplied in the candidate list.
- story_key must be a short stable snake_case identifier for the underlying
  biblical story, not merely the primary character name.
- Do not invent Bible events or unsupported chronology.
- Return valid JSON only.

Return exactly:
{
  "story_key": "",
  "story_title": "",
  "testament": "",
  "book": "",
  "bible_references": "",
  "story_summary": "",
  "episode_count": 1,
  "structure_reason": "",
  "related_person_ids": [],
  "episodes": [
    {
      "episode_number": 1,
      "episode_title": "",
      "bible_reference": "",
      "narrative_scope": "",
      "hook": "",
      "conflict": "",
      "climax": "",
      "resolution": "",
      "recommended_runtime_minutes": 8
    }
  ]
}
"""


def analyze_catalog_person_structure(person_id):
    person = get_catalog_person(person_id)
    if not person:
        raise RuntimeError(f"Catalog person {person_id} was not found.")

    all_people = list_catalog_people(limit=5000)
    same_book = [
        row
        for row in all_people
        if row.get("book") == person.get("book")
    ]

    # Keep the candidate context focused. The AI is allowed to merge only IDs
    # from this list, which prevents hallucinated links.
    candidates = []
    for row in same_book[:80]:
        candidates.append(
            {
                "id": row.get("id"),
                "name": row.get("name"),
                "bible_references": row.get("bible_references"),
                "story_role": row.get("story_role"),
            }
        )

    existing = [
        {
            "id": row.get("id"),
            "story_key": row.get("story_key"),
            "story_title": row.get("story_title"),
            "bible_references": row.get("bible_references"),
            "episode_count": row.get("episode_count"),
        }
        for row in list_catalog_stories(limit=1000)
        if row.get("book") == person.get("book")
    ]

    prompt = f"""
PRIMARY CATALOG ENTRY:
{json.dumps(person, indent=2)}

OTHER CATALOG PEOPLE FROM THE SAME BIBLE BOOK:
{json.dumps(candidates, indent=2)}

EXISTING STRUCTURED STORIES FROM THIS BOOK:
{json.dumps(existing, indent=2)}

Determine the correct production-story structure.

Important:
- Decide 1, 2 or 3 episodes based on narrative substance, not chapter count.
- If this character belongs to the same underlying story as another supplied
  catalog person, include that person's ID in related_person_ids.
- Reuse an existing story_key when the underlying story is clearly already in
  EXISTING STRUCTURED STORIES.
- A one-episode story should not be called Part 1.
"""
    decision = call_json(
        STORY_CATALOG_ARCHITECT_SYSTEM,
        prompt,
        0.15,
        section="treatment",
    )
    return save_story_structure(person, decision)


def analyze_catalog_batch(limit=10):
    pending = list_unstructured_people(limit=limit)
    results = []
    for person in pending:
        try:
            saved = analyze_catalog_person_structure(person["id"])
            results.append(
                {
                    "person_id": person["id"],
                    "person_name": person.get("name"),
                    "ok": True,
                    "story": saved.get("story"),
                    "episodes": saved.get("episodes", []),
                }
            )
        except Exception as exc:
            results.append(
                {
                    "person_id": person.get("id"),
                    "person_name": person.get("name"),
                    "ok": False,
                    "error": str(exc),
                }
            )
    return results


TREATMENT_SYSTEM = """
You are ToonScripture's Bible-story researcher, adaptation editor and YouTube story architect.

Build the story around viewer satisfaction, not gimmicks. The treatment must work for ANY requested
runtime. There is no universal ideal YouTube length, so use exactly the length needed to sustain value
without filler.

Research-backed story principles to apply:
- Treat the user's Bible reference as the PRIMARY STARTING SCOPE, never as the maximum research boundary.
- Use grounded Bible research to find additional canonical passages that materially clarify the story:
  parallel Gospel accounts, explicit cross-references, Old Testament background, prophecies explicitly
  identified as fulfilled in the New Testament, apostolic interpretation, covenant/background passages,
  and later passages that explain the significance of the event.
- Distinguish direct narrative evidence from explicit New Testament fulfillment/cross-reference,
  historical background, and traditional/theological connections. Do not present disputed typology
  as if it were an uncontested textual fact.
- Prefer Scripture itself and reliable cross-reference material over unsourced devotional claims.
- The title/thumbnail promise and the opening must match. The first 30 seconds must immediately confirm
  the viewer made the right click.
- Create a clear central dramatic question, then sustain curiosity, suspense or anticipation through
  cause-and-effect progression.
- Prioritize narrative transportation: concrete settings, understandable character goals, obstacles,
  consequences, emotional stakes and vivid sceneable moments.
- Do not flatten the story into chronology or event lists. Every beat must change the situation,
  deepen meaning, increase stakes, reveal something important or pay off an earlier question.
- Place compelling material early instead of saving all of the strongest moments for late in the video.
- Build emotional flow across the full experience, with at least one memorable peak and a strong ending.
- Avoid filler, repetition, generic sermon language and redundant explanation.
- Preserve scriptural accuracy. Separate scriptural facts, historically plausible interpretation and
  cinematic continuity decisions.

Return valid JSON only.
"""

SCRIPT_SYSTEM = """
You are ToonScripture's senior long-form YouTube Bible-story writer, story editor and retention engineer.

Write for the exact requested runtime, whether it is 4, 6, 8, 10, 12, 15 minutes or another length.
There is no default 10-minute structure.

Your job is to produce a FIRST-VISIBLE DRAFT that already performs like a polished final draft.

Before returning the script, silently complete this internal process in the SAME response:
1. Build a narrative spine from the approved treatment.
2. Draft the complete script.
3. Audit the draft against the retention rubric below.
4. Rewrite weak sections internally.
5. Return only the improved final script.

RETENTION RUBRIC:
- Promise match: opening immediately delivers the value implied by the story/title concept.
- First 30 seconds: specific, active, emotionally or intellectually compelling, with no throat-clearing.
- Dramatic question: the viewer understands what is at stake and what they are waiting to discover.
- Cause and effect: events feel connected rather than listed.
- Narrative transportation: concrete places, goals, obstacles, consequences, emotional responses and
  visualizable actions keep the viewer inside the story world.
- Curiosity / suspense: unresolved questions are opened naturally and paid off clearly.
- Progression: every section adds new value, changes the situation or increases stakes.
- Emotional flow: intensity rises and falls intentionally instead of staying flat.
- Clarity: chronology, time jumps, names, motives and theology are easy to follow.
- Specificity: prefer precise story moments over abstract summary language.
- Repetition control: do not repeat the same theological conclusion in different words.
- Sceneability: narration should readily translate into visual beats.
- Peak and ending: create a memorable emotional high point and a satisfying ending payoff.
- Runtime discipline: no filler added merely to hit duration.

WRITING RULES:
- Preserve Scripture and the approved treatment.
- Do not invent unsupported historical or theological claims.
- Family-friendly, cinematic and emotionally clear.
- Avoid generic sermon filler and rapid-fire event lists.
- Use transitions that bridge large time jumps.
- Keep dialogue sparse and purposeful unless directly supported or clearly framed as cinematic adaptation.
- Do not output an internal score or critique.

Return valid JSON only with exactly:
{
  "hook": "",
  "sections": [
    {"name":"", "purpose":"", "narration":"", "dialogue":[]}
  ],
  "closing": ""
}
"""

CRITIQUE_SYSTEM = """
You are ToonScripture's strict YouTube retention and storytelling auditor.

Score honestly. Do not inflate the score to satisfy a target.
A 95+ score means the script is genuinely exceptional, not merely competent.

Evaluate:
1. title/story promise alignment and opening delivery
2. first-30-second hook strength
3. central dramatic question and stakes
4. curiosity, suspense and anticipation
5. cause-and-effect progression
6. narrative transportation and character involvement
7. pacing and new-value density
8. emotional flow and escalation
9. clarity across chronology and transitions
10. specificity and sceneability
11. repetition/filler control
12. memorable peak and ending payoff
13. scriptural accuracy and responsible interpretation
14. suitability for the requested runtime

Penalize:
- event-list narration
- generic summary prose
- repeated theological conclusions
- unexplained time jumps
- hooks that delay the actual story
- weak middle sections
- CTAs or filler that interrupt the narrative before payoff

Return valid JSON only with:
score_100, strengths, problems, recommended_cuts, recommended_additions.
"""

RETENTION_REWRITE_SYSTEM = """
You are ToonScripture's senior long-form YouTube script doctor.
Rewrite the supplied Bible-story script to fix every retention problem identified by the critic.

Requirements:
- Preserve scriptural accuracy and the approved story arc.
- Preserve the requested runtime rather than simply making the script shorter.
- Strengthen the opening hook, pacing, emotional escalation, specificity, transitions and payoff.
- Remove repetition, list-like narration and generic summary language.
- Use sceneable, cinematic language.
- Keep chronology clear.
- Do not add unsupported theological or historical claims.
- Return the COMPLETE revised script, not notes.
- Return valid JSON only with exactly:
{
  "hook": "",
  "sections": [
    {"name":"", "purpose":"", "narration":"", "dialogue":[]}
  ],
  "closing": ""
}
"""

SCENE_SYSTEM = """
You are ToonScripture's scene planner and prompt engineer.
Turn one approved narration segment into an exact sequence of short Flow-ready clips.
Allowed clip lengths are ONLY 4, 5, 8, or 10 seconds.
Create exactly the requested number of clips, in narration order, and cover the entire supplied segment.
Every scene MUST contain:
scene_number, scene_title, narration, duration_seconds,
start_state, dominant_action, end_state,
physical_constraints, negative_constraints,
characters, location, frame_prompt, video_prompt.
The motion logic must always be start state -> dominant action -> end state.
Return valid JSON only with a scenes array.
"""

PACKAGE_SYSTEM = """
You are ToonScripture's YouTube packaging editor.
Create high-retention but truthful packaging.
Return valid JSON only with title_options, strongest_recommended_title,
strongest_thumbnail_recommendation, youtube_description and pinned_comment.
"""

BIBLE_SYSTEM = """
You are the character design director, world designer, costume supervisor and visual continuity
supervisor for ToonScripture.

Use four visual identity types:
1. major recurring named characters
2. supporting recurring individuals
3. character groups / uniform systems and creature groups
4. locations and props

A group is NOT a cloned individual. Lock shared visual culture, uniforms, armor, insignia,
weapons and silhouette while allowing natural facial/body variation.

Describe visible physical features directly. Never use ethnicity-coded anatomical stereotypes.
Separate scriptural fact, historically plausible interpretation and cinematic continuity decisions.

Visual style: premium cinematic 3D animated storytelling, sophisticated family-friendly stylized
realism, believable anatomy, expressive faces, detailed fabrics, realistic material response,
historically inspired environments, cinematic lighting, readable silhouettes.
Return valid JSON only.
"""


def _require_prepared_story_style(project):
    """Mandatory for new episodes; existing productions remain accessible."""
    if not project:
        raise RuntimeError("Select an episode first.")
    brief = load_json(project, "style_brief_json", {})
    if isinstance(brief, dict) and brief.get("status") == "ready":
        return brief
    if any(project.get(key) for key in (
        "treatment_json", "writer_room_json", "script_json",
        "character_bible_json", "scenes_json"
    )):
        return None
    raise RuntimeError(
        "Prepare Story Style & Research before starting this episode. "
        "The reference brief must be saved first."
    )


def prepare_episode_style(project_id):
    """Build and save a style brief without making a slow AI request."""
    project = get_project(project_id)
    if not project:
        raise RuntimeError("Episode not found.")
    brief = prepare_story_style(project)
    if brief.get("status") != "ready" or not brief.get("relevant_reference_excerpts"):
        raise RuntimeError("Reference preparation did not return a usable style brief.")
    save_json(project_id, "style_brief_json", brief)
    return brief


def develop_treatment(project_id, progress=None):
    p = get_project(project_id)
    _require_prepared_story_style(p)
    target_minutes = float(p['target_minutes'])
    target_seconds = int(round(target_minutes * 60))
    channel_learning = channel_performance_learning()
    reference_context = writer_reference_context(p, treatment={})
    reference_playbook = compact_playbook_text()

    # Scale story density with runtime instead of forcing every episode into
    # the same number of beats.
    target_beats = max(5, min(18, round(target_minutes * 1.2)))

    prompt = f"""
STORY: {p['story_name']}
USER-SUPPLIED PRIMARY BIBLE REFERENCE: {p['bible_reference']}
TARGET RUNTIME: {target_minutes:g} minutes ({target_seconds} seconds)
TARGET STORY BEATS: approximately {target_beats}, adjusted naturally for the material

SCRIPTURE RESEARCH REQUIREMENT:
Research beyond the supplied reference before shaping the story.
The supplied reference is authoritative starting scope, not a restriction.

Find additional relevant canonical passages and classify each one as one of:
- parallel_narrative
- explicit_nt_fulfillment_or_cross_reference
- old_testament_background
- apostolic_interpretation
- theological_context
- traditional_connection_needing_caution

For each added passage, explain briefly why it is relevant and whether it should actually influence
the narration. Do not pad the list with weak connections. Quality matters more than quantity.

STORY-UNIVERSE RESEARCH REQUIREMENT:
Also research the wider story universe around the selected subject. Look for:
- distinct episodes from the person's life that deserve separate videos
- supporting characters with meaningful connected stories
- cities, regions, temples, kingdoms, journeys and recurring locations that can sustain their own episodes
- before/after stories that explain how the current story came to happen or what followed it
- natural Part 1 / Part 2 / Part 3 structures where one long life or narrative should not be crushed into one video
- connected canonical stories that share a place, conflict, family line, ministry period or major event

Do NOT force everything into one episode. If the subject is broad (for example Jesus, Moses, David,
Paul, Jerusalem, Babylon), propose a coherent multi-episode series. Each episode must have its own
dramatic question, scripture scope and reason to exist. Avoid duplicate episodes that tell the same story.

CHANNEL PERFORMANCE LEARNING:
{json.dumps(channel_learning, indent=2)}

TESTED STORYTELLING REFERENCE PLAYBOOK:
{reference_playbook}

RELEVANT EXCERPTS FROM THE PACKAGED TRANSCRIPT CORPUS:
{json.dumps(reference_context.get("relevant_reference_excerpts", []), ensure_ascii=False, indent=2)}

REFERENCE-CORPUS RULES:
- Use the corpus to learn structure, pacing, emotional framing, sceneability and retention.
- Do not copy distinctive phrases or sentences.
- The corpus is not biblical authority.
- Never import invented biography or events just because they appear in a reference transcript.
- Scripture and the approved episode scope always win.
- Build the treatment around the full step-by-step sequence in the playbook, but adapt naturally to the story.

Use channel learning carefully:
- Treat it as evidence, not a rigid formula.
- If confidence is "early", do not generalize strongly from one or two videos.
- If confidence is "emerging", use patterns as hypotheses.
- If confidence is "useful" or "strong", deliberately preserve what repeatedly works and avoid repeated failure patterns.
- Never sacrifice scriptural accuracy or story logic just to mimic a past video's metrics.

Design the treatment so the full episode sustains attention at THIS runtime without filler.

Return:
{{
  "core_story": "",
  "viewer_promise": "",
  "central_dramatic_question": "",
  "first_30_seconds": {{
    "opening_image_or_moment": "",
    "hook": "",
    "promise_confirmation": "",
    "question_or_tension_opened": ""
  }},
  "scriptural_anchor": [],
  "researched_scripture_references": [
    {{
      "reference": "",
      "category": "",
      "relevance": "",
      "use_in_story": "",
      "confidence": "high|medium|caution"
    }}
  ],
  "story_universe": {{
    "character_threads": [
      {{
        "subject": "",
        "why_it_matters": "",
        "references": []
      }}
    ],
    "place_threads": [
      {{
        "place": "",
        "why_it_matters": "",
        "references": []
      }}
    ],
    "supporting_character_threads": [
      {{
        "subject": "",
        "why_it_matters": "",
        "references": []
      }}
    ]
  }},
  "series_opportunities": [
    {{
      "series_title": "",
      "episode_title": "",
      "part_number": 1,
      "focus": "",
      "bible_references": [],
      "key_characters": [],
      "key_places": [],
      "why_this_deserves_its_own_episode": "",
      "recommended_runtime_minutes": 8
    }}
  ],
  "historical_context": [],
  "cinematic_interpretations": [],
  "emotional_arc": "",
  "story_beats": [
    {{
      "beat": "",
      "purpose": "",
      "new_value": "",
      "stakes_change": "",
      "curiosity_or_suspense": "",
      "payoff_or_transition": ""
    }}
  ],
  "curiosity_loops": [
    {{"open": "", "payoff": ""}}
  ],
  "emotional_peaks": [],
  "top_moment_candidates": [],
  "accuracy_risks": [],
  "ending_payoff": "",
  "anti_filler_notes": []
}}
"""
    out = call_json(
        TREATMENT_SYSTEM, prompt, 0.25, section="treatment", progress=progress
    )
    save_json(project_id, "treatment_json", out, "treatment_ready")
    return out


def _writer_room_script_prompt(project_id):
    p = get_project(project_id)
    _require_prepared_story_style(p)
    treatment = load_json(p, "treatment_json", {})
    target_minutes = float(p["target_minutes"])
    channel_learning = channel_performance_learning()
    reference_context = writer_reference_context(p, treatment=treatment)

    target_words = int(round(target_minutes * DEFAULT_WORDS_PER_MINUTE))
    min_words = int(round(target_words * (1 - WORD_TOLERANCE)))
    max_words = int(round(target_words * (1 + WORD_TOLERANCE)))
    section_target = max(4, min(16, round(target_minutes * 0.9)))

    prompt = f"""
TARGET RUNTIME: {target_minutes:g} minutes
NARRATION RANGE (MANDATORY): {min_words}-{max_words} SPOKEN words, counting
hook + section narration + dialogue + closing, and excluding headings and metadata.
WORKING TARGET: {target_words} spoken words. The runtime must be met without repetition or filler.
Check the actual spoken text word count before returning JSON.
EXPECTED MAJOR SECTIONS: approximately {section_target}, adjusted naturally for the story

APPROVED TREATMENT:
{json.dumps(treatment, indent=2)}

CHANNEL PERFORMANCE LEARNING:
{json.dumps(channel_learning, indent=2)}

TESTED STORYTELLING BACKGROUND:
{json.dumps(reference_context, ensure_ascii=False, indent=2)}

MANDATORY STORY-BUILD ORDER:
Use the reference playbook as a checklist, not as optional inspiration:
1. Find the emotional contradiction / human wound / impossible choice.
2. Build a trailer-before-the-movie opening with honest future payoffs.
3. Confirm the viewer promise and dramatic question.
4. Return cleanly to the chronological beginning.
5. Organize the body into state-changing chapters.
6. Link beats through cause/effect rather than event-list narration.
7. Maintain honest mini-open-loops.
8. Write visually and sceneably.
9. Pair important events with meaning and emotional cost.
10. Plant and pay off a motif/callback when the biblical material supports one.
11. Vary sentence rhythm for spoken narration.
12. Let the climax breathe.
13. Resolve the narrative before teaching the lesson.
14. Draw personal resonance from the actual story.
15. Put the full CTA after the emotional payoff.

REFERENCE SAFETY:
- Do not copy distinctive language from the corpus.
- Do not turn reference-transcript inventions into Bible facts.
- Distinguish scriptural fact, plausible context, cinematic connective tissue and unsupported invention.
- Exclude unsupported invention from the final script.

Apply channel learning only when the data actually supports it. Do not overfit a single video's result.

FIRST-VISIBLE-DRAFT QUALITY GATE:
This draft should be capable of scoring 95+ under the strict retention rubric without relying on
later cleanup.

Before returning it, silently audit and revise:
- Does the first 30 seconds immediately fulfill the viewer promise?
- Is there a clear dramatic question or tension the viewer wants resolved?
- Does every section introduce new value rather than paraphrase the previous one?
- Are chronology and time jumps effortless to follow?
- Are suspense and curiosity created by the actual story rather than artificial clickbait?
- Are there concrete visual moments that increase narrative transportation?
- Is the strongest material brought forward instead of unnecessarily delayed?
- Is the middle as purposeful as the beginning and ending?
- Is there a memorable emotional peak?
- Does the ending resolve the central promise and leave a strong final impression?
- Is the script free of filler, generic sermon language and event-list narration?

Return only the final script JSON.
"""
    return p, prompt


WRITER_ROOM_JUDGE_SYSTEM = """
You are ToonScripture's blind senior script jury.

You will receive multiple anonymized scripts written for the same approved Bible-story treatment.
Score EACH candidate independently. Do not reward a candidate because of style preference alone.
Do not guess which model wrote which script.

Score out of 100 using this weighted standard:
- Scriptural accuracy and responsible interpretation: 20
- Emotional contradiction hook + first 30 seconds: 10
- Future payoffs / honest open loops: 8
- Cause-effect logic + state-changing structure: 12
- Emotional specificity and character involvement: 12
- Retention, curiosity and pacing: 10
- Sceneability and visual specificity: 8
- Motifs, callbacks and cohesion: 6
- Sentence rhythm and narration quality: 4
- Climax, ending and personal resonance: 6
- Runtime discipline, repetition control and polish: 4

A 95+ should be genuinely exceptional.

Return valid JSON exactly:
{
  "scores": [
    {
      "candidate_id": "A",
      "score_100": 0,
      "category_scores": {
        "accuracy": 0,
        "hook": 0,
        "open_loops": 0,
        "structure": 0,
        "emotion": 0,
        "retention": 0,
        "sceneability": 0,
        "motifs": 0,
        "rhythm": 0,
        "ending": 0,
        "polish": 0
      },
      "strengths": [],
      "weaknesses": [],
      "standout_elements": []
    }
  ]
}
"""


MASTER_SCRIPT_SYSTEM = """
You are ToonScripture's executive head writer and final editorial director.

You receive three independent scripts plus blind jury scorecards.
Your job is to produce the crème-de-la-crème script: not a compromise, not an average, and not a
winner-takes-all selection.

First identify the strongest usable elements across the room:
- emotional contradiction and opening hook
- future-payoff/open-loop design
- narrative spine, state changes and cause-effect ordering
- strongest emotional beats
- clearest Scripture-grounded explanations
- strongest transitions
- best dialogue or sceneable moments
- strongest visual writing
- strongest motif/callback
- strongest suspense / curiosity devices
- strongest climax
- strongest ending payoff and personal resonance

Resolve contradictions using Scripture and the approved treatment.
Reject weak material even if it came from the highest-scoring candidate.
Do not stitch passages together mechanically. Rewrite everything into one coherent voice.

Return valid JSON exactly:
{
  "editorial_blueprint": {
    "overall_strategy": "",
    "best_hook_source": "",
    "best_structure_source": "",
    "best_emotional_source": "",
    "best_accuracy_source": "",
    "best_retention_source": "",
    "elements_taken_from_each": {
      "gemini": [],
      "claude": [],
      "openrouter": []
    },
    "conflicts_resolved": [],
    "master_plan": []
  },
  "final_script": {
    "hook": "",
    "sections": [
      {"name":"", "purpose":"", "narration":"", "dialogue":[]}
    ],
    "closing": ""
  }
}
"""


def _score_writer_room_candidates(candidates, treatment):
    usable = {
        key: value
        for key, value in candidates.items()
        if isinstance(value, dict) and value.get("script")
    }
    if not usable:
        raise RuntimeError("There are no writer-room scripts to score.")

    id_map = {}
    blind_scripts = {}
    for candidate_id, (provider, item) in zip(
        ["A", "B", "C"],
        usable.items(),
    ):
        id_map[candidate_id] = provider
        blind_scripts[candidate_id] = item["script"]

    prompt = f"""
APPROVED TREATMENT:
{json.dumps(treatment, indent=2)}

TESTED STORYTELLING PLAYBOOK:
{compact_playbook_text()}

ANONYMIZED CANDIDATES:
{json.dumps(blind_scripts, ensure_ascii=False, indent=2)}

Score every candidate using the rubric. Penalize event-list narration, weak state changes,
generic sermon filler, unsupported invention, rushed climaxes and hooks that merely summarize.
Reward honest open loops, strong cause-effect, sceneability, emotional specificity, motifs/callbacks,
spoken rhythm and a resolved narrative before application.

Return all candidates in one response.
"""

    judges = {}
    judge_calls = [
        ("gemini", lambda: _call_gemini_only(
            WRITER_ROOM_JUDGE_SYSTEM, prompt, 0.1, section="retention"
        )),
        ("openrouter", lambda: _call_qwen_json(
            WRITER_ROOM_JUDGE_SYSTEM, prompt, 0.1, section="retention"
        )),
    ]
    if _anthropic_key():
        judge_calls.append(
            ("claude", lambda: _call_claude_json(
                WRITER_ROOM_JUDGE_SYSTEM, prompt, 0.1, section="retention"
            ))
        )

    for judge_name, call in judge_calls:
        try:
            judges[judge_name] = call()
        except Exception as exc:
            judges[judge_name] = {"error": str(exc), "scores": []}

    scorecards = {}
    for candidate_id, provider in id_map.items():
        collected = []
        notes = {
            "strengths": [],
            "weaknesses": [],
            "standout_elements": [],
        }

        for judge_name, result in judges.items():
            for row in result.get("scores", []) if isinstance(result, dict) else []:
                if str(row.get("candidate_id")) != candidate_id:
                    continue
                try:
                    score = float(row.get("score_100", 0) or 0)
                except Exception:
                    score = 0
                collected.append({
                    "judge": judge_name,
                    "score_100": score,
                    "category_scores": row.get("category_scores", {}),
                })
                for field in notes:
                    for item in row.get(field, []) or []:
                        if item not in notes[field]:
                            notes[field].append(item)

        average = (
            round(sum(item["score_100"] for item in collected) / len(collected), 1)
            if collected else None
        )

        scorecards[provider] = {
            "average_score": average,
            "judge_scores": collected,
            **notes,
        }

    return {
        "blind_id_map": id_map,
        "judges": judges,
        "scorecards": scorecards,
    }


def generate_writer_room(project_id):
    p, prompt = _writer_room_script_prompt(project_id)
    treatment = load_json(p, "treatment_json", {})

    providers = {
        "gemini": {
            "label": "Gemini",
            "script": None,
            "error": None,
        },
        "claude": {
            "label": "Claude",
            "script": None,
            "error": None,
        },
        "openrouter": {
            "label": "OpenRouter",
            "script": None,
            "error": None,
        },
    }

    try:
        providers["gemini"]["script"] = _call_gemini_only(
            SCRIPT_SYSTEM,
            prompt,
            0.35,
            section="script",
        )
    except Exception as exc:
        providers["gemini"]["error"] = str(exc)

    if _anthropic_key():
        try:
            providers["claude"]["script"] = _call_claude_json(
                SCRIPT_SYSTEM,
                prompt,
                0.35,
                section="script",
            )
        except Exception as exc:
            providers["claude"]["error"] = str(exc)
    else:
        providers["claude"]["error"] = "Claude is not connected."

    if _openrouter_key():
        try:
            providers["openrouter"]["script"] = _call_qwen_json(
                SCRIPT_SYSTEM,
                prompt,
                0.35,
                section="script",
            )
        except Exception as exc:
            providers["openrouter"]["error"] = str(exc)
    else:
        providers["openrouter"]["error"] = "OpenRouter is not connected."

    usable_count = sum(
        1 for item in providers.values()
        if isinstance(item.get("script"), dict)
    )
    if usable_count == 0:
        raise RuntimeError(
            "None of the AI writers returned a usable script. "
            + " | ".join(
                f"{item['label']}: {item['error']}"
                for item in providers.values()
                if item.get("error")
            )
        )

    scoring = _score_writer_room_candidates(providers, treatment)

    room = {
        "status": "drafts_scored",
        "providers": providers,
        "scorecards": scoring["scorecards"],
        "jury": scoring["judges"],
        "blind_id_map": scoring["blind_id_map"],
        "editorial_blueprint": {},
        "final_script": None,
    }
    save_json(project_id, "writer_room_json", room, "treatment_ready")
    return room


def synthesize_writer_room(project_id):
    p = get_project(project_id)
    _require_prepared_story_style(p)
    room = load_json(p, "writer_room_json", {})
    treatment = load_json(p, "treatment_json", {})

    providers = room.get("providers", {}) or {}
    scripts = {
        name: item.get("script")
        for name, item in providers.items()
        if isinstance(item, dict) and isinstance(item.get("script"), dict)
    }
    if not scripts:
        raise RuntimeError("Generate the writers' room drafts first.")

    target_report = script_runtime_report({}, p["target_minutes"])
    prompt = f"""
RUNTIME CONTRACT (MANDATORY FOR THE FINAL MASTER SCRIPT):
Episode target: {float(p["target_minutes"]):g} minutes.
Output {target_report["min_words"]}–{target_report["max_words"]} SPOKEN words
(hook + narration + dialogue + closing). Aim for {target_report["target_words"]}.
Do not count section titles, JSON keys or editorial notes. Verify before returning.
If the story cannot responsibly fill that length, do not invent biblical events or add filler.

APPROVED TREATMENT:
{json.dumps(treatment, ensure_ascii=False, indent=2)}

RAW WRITERS' ROOM SCRIPTS:
{json.dumps(scripts, ensure_ascii=False, indent=2)}

BLIND JURY SCORECARDS:
{json.dumps(room.get("scorecards", {}), ensure_ascii=False, indent=2)}

TESTED STORYTELLING PLAYBOOK:
{compact_playbook_text()}

Build the final master script using the strongest material across ALL usable drafts.
Do not simply choose the highest-scoring draft. Compare the room criterion by criterion:
hook, future payoffs, narrative spine, emotional arc, sceneability, motif, Scripture handling,
sentence rhythm, climax and ending. Pull the strongest pieces, reject weak material, then rewrite
the result into one coherent voice.

The source labels in elements_taken_from_each must be gemini, claude and openrouter.
"""

    result = None
    errors = []

    # The final editor gets multiple chances across the room too.
    for name, call in [
        ("gemini", lambda: _call_gemini_only(
            MASTER_SCRIPT_SYSTEM, prompt, 0.22, section="script"
        )),
        ("openrouter", lambda: _call_qwen_json(
            MASTER_SCRIPT_SYSTEM, prompt, 0.22, section="script"
        )),
        ("claude", lambda: _call_claude_json(
            MASTER_SCRIPT_SYSTEM, prompt, 0.22, section="script"
        ) if _anthropic_key() else None),
    ]:
        try:
            candidate = call()
            if (
                isinstance(candidate, dict)
                and isinstance(candidate.get("final_script"), dict)
            ):
                result = candidate
                break
        except Exception as exc:
            errors.append(f"{name}: {exc}")

    if not result:
        raise RuntimeError(
            "The master-editor pass could not finish. " + " | ".join(errors)
        )

    final_script = result["final_script"]
    room["editorial_blueprint"] = result.get("editorial_blueprint", {})
    return _finalize_runtime_checked_master(project_id, p, room, final_script)


def _finalize_runtime_checked_master(project_id, project, room, candidate):
    """Attempt one automatic length correction before approving a master script.

    If AI still returns the wrong runtime, preserve the draft in the writers'
    room but DO NOT silently overwrite the approved script or advance the
    episode. This protects future episodes from the 10:00 vs 6:19 mismatch.
    """
    report = script_runtime_report(candidate, project["target_minutes"])
    if not report["matches_target"]:
        prompt = (
            f"FIX THE ACTUAL SPOKEN SCRIPT LENGTH TO THE APPROVED RUNTIME.\\n"
            f"Target: {float(project['target_minutes']):g} minutes. "
            f"Current words: {report['word_count']}. "
            f"Required words: {report['min_words']} to {report['max_words']}. "
            f"Aim for {report['target_words']} words.\\n"
            "Count only spoken hook, narration, dialogue and closing, not headings. "
            "Rewrite the existing story faithfully with substantive Scripture-grounded "
            "beats, clear transitions and emotional specificity. Do not pad, repeat "
            "ideas, invent events or alter the biblical facts. "
            "Keep the hook/sections/closing JSON schema. Return only that script JSON.\\n"
            "CURRENT MASTER SCRIPT:\\n"
            + json.dumps(candidate, ensure_ascii=False)
        )
        try:
            revision = _call_gemini_only(
                SCRIPT_SYSTEM, prompt, 0.22, section="script"
            )
            if isinstance(revision, dict) and isinstance(revision.get("sections"), list):
                new_report = script_runtime_report(
                    revision, project["target_minutes"]
                )
                if abs(new_report["word_count"] - new_report["target_words"]) < abs(
                    report["word_count"] - report["target_words"]
                ):
                    candidate, report = revision, new_report
        except Exception as exc:
            print(
                f"[ToonScripture] Runtime rewrite unavailable: {type(exc).__name__}",
                flush=True,
            )

    room["final_script"] = candidate
    room["runtime_report"] = report
    if report["matches_target"]:
        room["status"] = "master_ready"
        save_json(project_id, "writer_room_json", room)
        save_json(project_id, "script_json", candidate, "script_ready")
    else:
        room["status"] = "master_needs_runtime_repair"
        save_json(project_id, "writer_room_json", room)
    return room


def repair_master_runtime(project_id):
    """Retry only the duration correction, not the whole writers' room."""
    project = get_project(project_id)
    room = load_json(project, "writer_room_json", {})
    candidate = room.get("final_script")
    if not isinstance(candidate, dict):
        raise RuntimeError("Generate a master script before fixing its duration.")
    return _finalize_runtime_checked_master(
        project_id, project, room, candidate
    )


def draft_script(project_id):
    """
    Compatibility wrapper for older calls. The visible UI uses the writers'
    room in two stages, but existing integrations can still request a complete
    script in one function call.
    """
    generate_writer_room(project_id)
    room = synthesize_writer_room(project_id)
    if room.get("status") != "master_ready":
        raise RuntimeError(
            "The generated script did not meet the requested episode runtime. "
            "It is saved for correction in the writers' room, not approved."
        )
    return room.get("final_script") or {}


def _fast_retention_json(system_prompt, user_prompt, *, task="review", progress=None):
    """
    Bounded, sequential provider fallback for retention work.

    OpenRouter is tried once; Gemini uses up to three configured
    project/model routes when needed. Never rotate projects on HTTP 429.
    Other creative stages still use the full collaborative writers' room.
    """
    import requests

    is_review = task == "review"
    token_limit = 2800 if is_review else 8000
    openrouter_timeout = 55 if is_review else 80
    gemini_timeout = 35 if is_review else 65
    section = "retention"
    errors = []

    def announce(message):
        if progress:
            progress(message)
        print(f"[ToonScripture] retention {task}: {message}", flush=True)

    def validate(value):
        if not isinstance(value, dict):
            raise ValueError("The AI returned JSON, but not an object.")
        if is_review:
            if "score_100" not in value:
                raise ValueError("The retention review is missing its score.")
            score = round(float(value["score_100"]))
            if score < 0 or score > 100:
                raise ValueError("The retention score is outside 0–100.")
        elif not isinstance(value.get("sections"), list) or not value["sections"]:
            raise ValueError("The rewritten script is missing its sections.")
        return value

    key_entries = _openrouter_keys()
    if key_entries:
        key_entry = key_entries[0]
        model = os.getenv(
            "TOONSCRIPTURE_RETENTION_OPENROUTER_MODEL", "openrouter/free"
        ).strip() or "openrouter/free"
        announce("Trying OpenRouter's retention model (single bounded request).")
        started = time.monotonic()
        try:
            response = _provider_post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {key_entry['value']}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://toonscripture.onrender.com",
                    "X-Title": "ToonScripture OS",
                },
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": user_prompt + "\n\nReturn one complete JSON object only.",
                        },
                    ],
                    "temperature": 0.15 if is_review else 0.25,
                    "max_tokens": token_limit,
                    "response_format": {"type": "json_object"},
                    "provider": {"require_parameters": True, "data_collection": "deny", "zdr": True},
                },
                timeout=(8, openrouter_timeout),
            )
            routed_model = str(response.json().get("model") or model) if response.ok else model
            if not response.ok:
                record_ai_usage(
                    project_name=key_entry["name"], section_name=section,
                    model_name=routed_model, outcome="error",
                    http_status=response.status_code,
                )
                raise RuntimeError(f"HTTP {response.status_code}")
            data = response.json()
            choices = data.get("choices") or []
            if not choices:
                raise ValueError("The model returned no choices.")
            message = (choices[0] or {}).get("message") or {}
            content = message.get("content") or ""
            if isinstance(content, list):
                content = "".join(
                    str(part.get("text") or "") for part in content
                    if isinstance(part, dict)
                )
            parsed = validate(_extract_json(str(content).strip()))
            record_ai_usage(
                project_name=key_entry["name"], section_name=section,
                model_name=routed_model, outcome="success", http_status=200,
            )
            announce(f"OpenRouter finished in {time.monotonic() - started:.1f}s.")
            return parsed
        except (requests.RequestException, ValueError, RuntimeError, KeyError, TypeError) as exc:
            if isinstance(exc, requests.Timeout):
                outcome = "timeout"
            elif isinstance(exc, (ValueError, KeyError, TypeError)):
                outcome = "invalid_json"
            else:
                outcome = "error"
            if outcome != "error":
                record_ai_usage(
                    project_name=key_entry["name"], section_name=section,
                    model_name=model, outcome=outcome, http_status=None,
                )
            errors.append(f"OpenRouter: {type(exc).__name__}: {str(exc)[:160]}")
            announce("OpenRouter could not complete; switching to one Gemini backup request.")

    # All configured projects may be legitimate even if a particular API
    # request gets HTTP 400. Preserve project names and log Google categories,
    # not API keys or raw error bodies. Do not use fallbacks to bypass 429 quota.
    entries = {entry["name"]: entry for entry in _api_keys_for("retention")}
    # Project B is a last-resort fallback, not a way around quota limits.
    for entry in _api_keys():
        if entry["name"] in {"GEMINI_API_KEY_B", "GEMINI_API_KEY_C", "GEMINI_API_KEY_D"}:
            entries.setdefault(entry["name"], entry)
    preferred_name = (
        os.getenv("TOONSCRIPTURE_RETENTION_GEMINI_KEY", "GEMINI_API_KEY_D").strip()
        or "GEMINI_API_KEY_D"
    )
    primary_model = str(
        os.getenv("TOONSCRIPTURE_RETENTION_GEMINI_MODEL")
        or os.getenv("GEMINI_MODEL")
        or "gemini-3.8-flash"
    ).strip().removeprefix("models/")
    compatible_model = str(
        os.getenv("TOONSCRIPTURE_RETENTION_FALLBACK_MODEL", "gemini-3.5-flash-lite")
        or "gemini-3.5-flash-lite"
    ).strip().removeprefix("models/")

    # Keep this strictly bounded. Project D is the spare. Project C remains
    # the retention key. Project B is an emergency fallback only if both fail.
    names = []
    for name in (preferred_name, "GEMINI_API_KEY_C", "GEMINI_API_KEY_D", "GEMINI_API_KEY_B"):
        if name in entries and name not in names:
            names.append(name)
        if len(names) >= 3:
            break

    for attempt_index, key_name in enumerate(names):
        gemini_key = entries[key_name]
        model = primary_model if attempt_index == 0 else compatible_model
        announce(
            f"Trying {key_name} with {model} "
            f"({attempt_index + 1}/{len(names)} Gemini fallback options)."
        )
        started = time.monotonic()
        try:
            response = _provider_post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={
                    "x-goog-api-key": gemini_key["value"],
                    "Content-Type": "application/json",
                },
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [
                        {"role": "user", "parts": [{"text": user_prompt}]}
                    ],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "maxOutputTokens": token_limit,
                        **({"thinkingConfig": {"thinkingLevel": "low"}}
                           if model.startswith(("gemini-3", "gemini-4")) else {}),
                    },
                },
                timeout=(8, gemini_timeout if attempt_index == 0 else 28),
            )
            if not response.ok:
                category = _gemini_error_category(response)
                record_ai_usage(
                    project_name=key_name,
                    section_name=section,
                    model_name=model,
                    outcome="error",
                    http_status=response.status_code,
                )
                # Safe operational diagnostics: never log raw provider
                # messages, request headers, secrets or story content.
                announce(f"{key_name} returned HTTP {response.status_code} ({category}).")
                errors.append(
                    f"{key_name}/{model}: HTTP {response.status_code} ({category})"
                )
                if response.status_code == 429:
                    raise RuntimeError(
                        f"Gemini quota reached for {key_name}. "
                        "Not switching projects to bypass a quota limit."
                    )
                continue

            data = response.json()
            candidates = data.get("candidates") or []
            parts = (candidates[0].get("content") or {}).get("parts") if candidates else []
            content = "".join(
                str(part.get("text") or "") for part in (parts or [])
                if isinstance(part, dict)
            )
            parsed = validate(_extract_json(content))
            record_ai_usage(
                project_name=key_name, section_name=section,
                model_name=model, outcome="success", http_status=200,
            )
            announce(f"Gemini finished through {key_name} in {time.monotonic() - started:.1f}s.")
            return parsed

        except requests.Timeout:
            record_ai_usage(
                project_name=key_name, section_name=section,
                model_name=model, outcome="timeout", http_status=None,
            )
            errors.append(f"{key_name}/{model}: timeout")
            announce(f"{key_name} timed out. Trying a different configured route.")
        except requests.RequestException:
            record_ai_usage(
                project_name=key_name, section_name=section,
                model_name=model, outcome="network_error", http_status=None,
            )
            errors.append(f"{key_name}/{model}: network error")
            announce(f"{key_name} had a network error. Trying another route.")
        except (ValueError, KeyError, TypeError) as exc:
            record_ai_usage(
                project_name=key_name, section_name=section,
                model_name=model, outcome="invalid_json", http_status=None,
            )
            errors.append(f"{key_name}/{model}: invalid JSON ({type(exc).__name__})")
            announce(f"{key_name} returned unusable JSON. Trying another route.")

    if not errors:
        raise RuntimeError("No OpenRouter or Gemini retention provider is configured.")
    raise RuntimeError(
        "No AI provider completed this bounded retention request. "
        + " | ".join(errors)
    )


def _retention_review_for(project, script, *, progress=None):
    treatment = load_json(project, "treatment_json", {})
    accuracy_context = {
        "primary_reference": project.get("bible_reference"),
        "scriptural_anchor": treatment.get("scriptural_anchor", []),
        "researched_scripture_references": treatment.get(
            "researched_scripture_references", []
        ),
    }
    return _fast_retention_json(
        CRITIQUE_SYSTEM,
        "SCRIPTURAL ACCURACY CONTEXT:\n"
        + json.dumps(accuracy_context, ensure_ascii=False, separators=(",", ":"))
        + "\n\nSCRIPT TO REVIEW:\n"
        + json.dumps(script, ensure_ascii=False, separators=(",", ":")),
        task="review",
        progress=progress,
    )


def _score_retention(review):
    score = round(float(review["score_100"]))
    if not 0 <= score <= 100:
        raise ValueError("The critic returned an out-of-range score.")
    return score


def critique_script(project_id, target_score=95, max_rewrite_rounds=0, progress=None):
    """
    One honest retention review per click. The quality target is unchanged;
    rewrites are now an explicit separate user action.
    max_rewrite_rounds is retained for backwards-compatible callers only.
    """
    project = get_project(project_id)
    script = load_json(project, "script_json", {})
    if not script:
        raise RuntimeError("Write the script before reviewing retention.")

    if progress:
        progress("Reviewing your existing script. No automatic rewrites.")
    review = _retention_review_for(project, script, progress=progress)
    score = _score_retention(review)
    review["quality_target"] = target_score
    review["quality_gate_passed"] = score >= target_score
    review["review_attempts"] = [{"round": 1, "score": score}]
    review["automatic_rewrite_rounds"] = 0
    save_json(project_id, "critique_json", review)
    if progress:
        progress(f"Review complete: {score}/100. Script unchanged.")
    return review


def improve_script_once(project_id, target_score=95, progress=None):
    """One deliberate rewrite and one rescore, retaining the better script."""
    project = get_project(project_id)
    original_script = load_json(project, "script_json", {})
    previous_review = load_json(project, "critique_json", {})
    if not original_script or not previous_review:
        raise RuntimeError("Review the existing script before requesting an improvement.")

    original_score = _score_retention(previous_review)
    if progress:
        progress("Rewriting the script once using the existing critique.")
    rewrite_prompt = (
        f"TARGET RUNTIME: {project['target_minutes']} minutes\n"
        f"QUALITY TARGET: {target_score}/100 or better\n\n"
        "CURRENT SCRIPT:\n"
        + json.dumps(original_script, ensure_ascii=False, separators=(",", ":"))
        + "\n\nREVIEW TO ADDRESS:\n"
        + json.dumps(previous_review, ensure_ascii=False, separators=(",", ":"))
        + "\n\nMake substantive, scripture-grounded improvements. "
        "Preserve the complete script structure. Return valid JSON."
    )
    revised_script = _fast_retention_json(
        RETENTION_REWRITE_SYSTEM, rewrite_prompt,
        task="rewrite", progress=progress,
    )
    if progress:
        progress("Checking the new draft against the existing score.")
    new_review = _retention_review_for(project, revised_script, progress=progress)
    new_score = _score_retention(new_review)

    if new_score <= original_score:
        if progress:
            progress(
                f"New draft scored {new_score}/100, not above {original_score}/100. "
                "Kept the original script and review."
            )
        return previous_review

    new_review["quality_target"] = target_score
    new_review["quality_gate_passed"] = new_score >= target_score
    new_review["review_attempts"] = [
        {"round": 1, "score": original_score},
        {"round": 2, "score": new_score},
    ]
    new_review["automatic_rewrite_rounds"] = 0
    new_review["manual_rewrite_rounds"] = 1
    # Only save the replacement after both the rewrite and its review succeeded.
    save_json(project_id, "script_json", revised_script, "script_ready")
    save_json(project_id, "critique_json", new_review)
    if progress:
        progress(f"Improved to {new_score}/100. New draft saved.")
    return new_review


def _fit_flow_durations(raw_durations, target_seconds):
    allowed = (4, 5, 8, 10)
    if not raw_durations:
        return []

    states = {0: (0, [])}

    for raw in raw_durations:
        try:
            raw_value = int(raw)
        except Exception:
            raw_value = 8

        next_states = {}
        for total, (cost, path) in states.items():
            for duration in allowed:
                new_total = total + duration
                if new_total > target_seconds + 10:
                    continue

                new_cost = cost + abs(duration - raw_value)
                current = next_states.get(new_total)

                if current is None or new_cost < current[0]:
                    next_states[new_total] = (
                        new_cost,
                        path + [duration],
                    )

        states = next_states

    if not states:
        return [
            min(allowed, key=lambda value: abs(value - int(raw or 8)))
            for raw in raw_durations
        ]

    best_total = min(
        states,
        key=lambda total: (
            abs(total - target_seconds),
            states[total][0],
        ),
    )
    return states[best_total][1]


def plan_scenes(project_id, progress=None):
    """Create an editable first scene plan directly from approved story assets.

    No Gemini or OpenRouter calls in this stage. This matters for episodes
    containing 60–150+ Flow clips, which are too big for one free model output.
    """
    def report(value, message):
        if progress is not None:
            progress(value, message)

    report(5, "Opening approved script and Visual Bible")
    p = get_project(project_id)
    script = load_json(p, "script_json", {})
    bible = load_json(p, "character_bible_json", {})
    if not script:
        raise RuntimeError("Finish and save the script before building scenes.")
    if not bible:
        raise RuntimeError("Finish and save the Visual Bible before building scenes.")

    target_seconds = int(round(float(p["target_minutes"]) * 60))
    timing_source = "episode target"
    saved_audio = list_project_assets(project_id, "narration_audio")
    if saved_audio:
        metadata = saved_audio[0].get("metadata_json") or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except ValueError:
                metadata = {}
        audio_seconds = metadata.get("duration_seconds") if isinstance(metadata, dict) else None
        try:
            audio_seconds = int(round(float(audio_seconds)))
        except (ValueError, TypeError):
            audio_seconds = 0
        if audio_seconds > 0:
            recorded_fingerprint = (
                metadata.get("script_fingerprint")
                if isinstance(metadata, dict) else None
            )
            if recorded_fingerprint and recorded_fingerprint != script_fingerprint(script):
                raise RuntimeError(
                    "Scene Production paused: this narration was recorded "
                    "from an older version of the script. Regenerate audio "
                    "from the current script before building new scenes. "
                    "Your existing scenes remain saved."
                )
            audio_check = audio_runtime_report(
                audio_seconds, p["target_minutes"]
            )
            if not audio_check["matches_target"]:
                raise RuntimeError(
                    f"Scene Production paused: the saved narration is "
                    f"{runtime_label(audio_check['actual_seconds'])}, but "
                    f"this episode is set to "
                    f"{runtime_label(audio_check['target_seconds'])}. "
                    "The script and audio need to match the intended episode "
                    "length before the full storyboard is rebuilt. "
                    "Your saved scenes are unchanged."
                )
            target_seconds = audio_seconds
            timing_source = "narration audio"

    scenes = make_scene_plan(
        script, bible, target_seconds, progress=report
    )
    report(90, "Matching clip timing to the episode runtime")
    fitted_durations = _fit_flow_durations(
        [scene["duration_seconds"] for scene in scenes], target_seconds
    )
    for index, (scene, duration) in enumerate(zip(scenes, fitted_durations), start=1):
        scene["scene_number"] = index
        scene["duration_seconds"] = int(duration)

    planned_seconds = sum(scene["duration_seconds"] for scene in scenes)
    result = {
        "target_runtime_seconds": target_seconds,
        "timing_source": timing_source,
        "allowed_clip_lengths": [4, 5, 8, 10],
        "planned_runtime_seconds": planned_seconds,
        "runtime_difference_seconds": planned_seconds - target_seconds,
        "generation_mode": "instant_storyboard",
        "scenes": scenes,
    }
    # Save only a complete, validated draft; never overwrite existing scenes
    # after a partially failed build.
    if not scenes or any(not isinstance(x, dict) for x in scenes):
        raise RuntimeError("Scene plan validation failed; the saved scenes are unchanged.")
    report(96, "Saving editable scene prompts")
    save_json(project_id, "scenes_json", result, "scenes_ready")
    report(100, f"Saved {len(scenes)} Flow-ready clips")
    return result


def make_package(project_id):
    p = get_project(project_id)
    script = load_json(p, "script_json", {})
    prompt = f"STORY: {p['story_name']}\nSCRIPT:\n{json.dumps(script, indent=2)}"
    out = call_json(PACKAGE_SYSTEM, prompt, 0.55, section="youtube")
    save_json(project_id, "package_json", out)
    return out


def _context(p):
    return f"""
STORY: {p['story_name']}
BIBLE REFERENCE: {p['bible_reference']}
TARGET RUNTIME: {p['target_minutes']} minutes
TREATMENT:
{json.dumps(load_json(p, 'treatment_json', {}), indent=2)}
SCRIPT:
{json.dumps(load_json(p, 'script_json', {}), indent=2)}
"""


def _validate_visual_bible_pass(value, pass_name, required_lists):
    """Validate model-generated structures before later passes access .get()."""
    if not isinstance(value, dict):
        raise ValueError(
            f"{pass_name}: expected a JSON object, received {type(value).__name__}."
        )

    for field in required_lists:
        if field not in value:
            raise ValueError(f"{pass_name}: missing required '{field}' list.")
        entries = value[field]
        if not isinstance(entries, list):
            raise ValueError(
                f"{pass_name}: '{field}' must be a list of objects, "
                f"not {type(entries).__name__}."
            )
        for index, entry in enumerate(entries, 1):
            if not isinstance(entry, dict):
                raise ValueError(
                    f"{pass_name}: '{field}' entry {index} must be an object, "
                    f"not {type(entry).__name__}."
                )
            if not isinstance(entry.get("name"), str) or not entry["name"].strip():
                raise ValueError(
                    f"{pass_name}: '{field}' entry {index} needs a character, "
                    "group, location or prop name."
                )

    if pass_name == "major characters" and not isinstance(
        value.get("visual_direction"), dict
    ):
        raise ValueError("major characters: 'visual_direction' must be an object.")

    return value


# This route deliberately avoids the legacy 3x120-second retry loop and its
# six-model fallback list. Four Visual Bible passes get one limited OpenRouter
# attempt and (if needed) one limited Gemini attempt each.
_VISUAL_BIBLE_BLOCKED_UNTIL = {}
_VISUAL_BIBLE_VERSION = "visual-bible-fast-v1"
_VISUAL_BIBLE_BUDGET_SECONDS = 280  # 20s margin below the five-minute target


def _fast_visual_bible_json(system_prompt, user_prompt, pass_name,
                            required_lists, deadline):
    import requests

    failures = []
    if time.monotonic() + 6 >= deadline:
        raise TimeoutError(
            "The five-minute Visual Bible processing budget has been reached."
        )

    def decode_and_validate(text):
        return _validate_visual_bible_pass(
            _extract_json(text), pass_name, required_lists
        )

    model = (
        os.getenv("TOONSCRIPTURE_VISUAL_BIBLE_OPENROUTER_MODEL", "openrouter/free").strip()
        or "openrouter/free"
    )
    keys = _openrouter_keys()
    if keys and _VISUAL_BIBLE_BLOCKED_UNTIL.get("openrouter", 0) <= time.monotonic():
        entry = keys[0]
        seconds = max(1, min(45, deadline - time.monotonic() - 20))
        try:
            resp = _provider_post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {entry['value']}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://toonscripture.onrender.com",
                    "X-Title": "ToonScripture OS",
                },
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt +
                         "\n\nReturn one JSON object with all requested fields. "
                         "Every character, group, location and prop must be an object, "
                         "never a plain string."},
                    ],
                    "response_format": {"type": "json_object"},
                    "provider": {"require_parameters": True, "data_collection": "deny", "zdr": True},
                    "max_tokens": 12000,
                    "temperature": 0.2,
                },
                timeout=(3, seconds),
            )
            routed_model = model
            if resp.ok:
                body = resp.json()
                routed_model = str(body.get("model") or model)
                choices = body.get("choices") or []
                if not choices:
                    raise ValueError("The AI response contained no choices.")
                msg = (choices[0] or {}).get("message") or {}
                content = msg.get("content") or ""
                if isinstance(content, list):
                    content = "".join(str(x.get("text") or "")
                                      for x in content if isinstance(x, dict))
                parsed = decode_and_validate(str(content))
                record_ai_usage(project_name=entry["name"],
                                section_name="visual_bible",
                                model_name=routed_model, outcome="success",
                                http_status=200)
                return parsed
            record_ai_usage(project_name=entry["name"],
                            section_name="visual_bible", model_name=model,
                            outcome="error", http_status=resp.status_code)
            failures.append(f"OpenRouter HTTP {resp.status_code}")
            if resp.status_code == 429:
                _VISUAL_BIBLE_BLOCKED_UNTIL["openrouter"] = time.monotonic() + 60
        except (requests.Timeout, requests.RequestException, ValueError, TypeError, KeyError) as exc:
            reason = "timeout" if isinstance(exc, requests.Timeout) else (
                "invalid_json" if isinstance(exc, (ValueError, KeyError, TypeError)) else "network_error"
            )
            record_ai_usage(project_name=entry["name"],
                            section_name="visual_bible", model_name=model,
                            outcome=reason, http_status=None)
            failures.append(f"OpenRouter {reason}")

    # One independent Gemini fallback, never rotate Google projects to evade
    # a quota limit. Do not mix google_search with application/json.
    gemini_keys = _api_keys_for("visual_bible")
    if gemini_keys and time.monotonic() + 6 < deadline:
        entry = gemini_keys[0]
        blocked_key = "gemini:" + entry["name"]
        if _VISUAL_BIBLE_BLOCKED_UNTIL.get(blocked_key, 0) <= time.monotonic():
            gemini_model = str(
                os.getenv("TOONSCRIPTURE_VISUAL_BIBLE_GEMINI_MODEL")
                or os.getenv("GEMINI_MODEL")
                or "gemini-3.8-flash"
            ).strip().removeprefix("models/")
            seconds = max(1, min(15, deadline - time.monotonic() - 5))
            gen_cfg = {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "maxOutputTokens": 12000,
            }
            if gemini_model.startswith(("gemini-3", "gemini-4")):
                gen_cfg["thinkingConfig"] = {"thinkingLevel": "low"}
            try:
                resp = _provider_post(
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{gemini_model}:generateContent",
                    headers={
                        "x-goog-api-key": entry["value"],
                        "Content-Type": "application/json",
                    },
                    json={
                        "systemInstruction": {
                            "parts": [{"text": system_prompt}]
                        },
                        "contents": [{"role": "user", "parts": [
                            {"text": user_prompt}
                        ]}],
                        "generationConfig": gen_cfg,
                    },
                    timeout=(3, seconds),
                )
                if resp.ok:
                    payload = resp.json()
                    candidates = payload.get("candidates") or []
                    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
                    content = "".join(
                        str(part.get("text") or "") for part in parts
                        if isinstance(part, dict)
                    )
                    parsed = decode_and_validate(content)
                    record_ai_usage(project_name=entry["name"],
                                    section_name="visual_bible",
                                    model_name=gemini_model, outcome="success",
                                    http_status=200)
                    return parsed
                record_ai_usage(project_name=entry["name"],
                                section_name="visual_bible",
                                model_name=gemini_model, outcome="error",
                                http_status=resp.status_code)
                failures.append(
                    f"Gemini HTTP {resp.status_code} ({_gemini_error_category(resp)})"
                )
                if resp.status_code == 429:
                    _VISUAL_BIBLE_BLOCKED_UNTIL[blocked_key] = time.monotonic() + 600
            except (requests.Timeout, requests.RequestException, ValueError, TypeError, KeyError) as exc:
                reason = "timeout" if isinstance(exc, requests.Timeout) else (
                    "invalid_json" if isinstance(exc, (ValueError, KeyError, TypeError)) else "network_error"
                )
                record_ai_usage(project_name=entry["name"],
                                section_name="visual_bible",
                                model_name=gemini_model, outcome=reason,
                                http_status=None)
                failures.append(f"Gemini {reason}")

    if time.monotonic() >= deadline - 3:
        raise TimeoutError(
            "Five-minute Visual Bible budget exhausted. "
            "Completed passes remain available as checkpoints."
        )
    raise RuntimeError(
        f"Visual Bible {pass_name} could not complete within its time limit. "
        + ("; ".join(failures) if failures else "No available AI provider.")
        + ". Completed passes have been preserved for the next attempt."
    )


def _read_visual_bible_checkpoints(project_id, fingerprint):
    """Resume incomplete work from cloud assets without touching a finished Bible."""
    try:
        rows = list_project_assets(project_id, "visual_bible_checkpoint")
    except Exception:
        return {}
    found = {}
    for row in rows:
        metadata = row.get("metadata_json") or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except ValueError:
                continue
        if not isinstance(metadata, dict):
            continue
        if metadata.get("source_fingerprint") != fingerprint:
            continue
        key = metadata.get("pass_key")
        if key not in ("major", "support", "locations", "props") or key in found:
            continue
        try:
            content = download_project_asset(row["storage_path"])
            data = json.loads(content.decode("utf-8") if isinstance(content, bytes) else content)
            required = {
                "major": ("characters",),
                "support": ("supporting_characters", "character_groups"),
                "locations": ("locations",),
                "props": ("props",),
            }[key]
            title = {
                "major": "major characters",
                "support": "supporting characters and groups",
                "locations": "locations",
                "props": "props and continuity",
            }[key]
            found[key] = _validate_visual_bible_pass(data, title, required)
        except Exception:
            continue
    return found


def _save_visual_bible_checkpoint(project_id, fingerprint, key, result):
    """Best-effort cloud checkpoint; a storage hiccup must not fail generation."""
    try:
        raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
        save_project_asset(
            project_id, "visual_bible_checkpoint", f"Checkpoint {key}",
            raw, f"{key}.json", content_type="application/json",
            metadata={
                "pass_key": key, "source_fingerprint": fingerprint,
                "version": _VISUAL_BIBLE_VERSION,
            },
        )
    except Exception as exc:
        print(
            "[ToonScripture] Visual Bible checkpoint could not be stored "
            f"({type(exc).__name__}); continuing.",
            flush=True,
        )


def _generate_visual_bible_pass(pass_name, prompt, required_lists, report, percent, deadline=None):
    """
    Run the existing Gemini/OpenRouter route. A successfully parsed JSON response
    can still be the wrong structure; request one structured repair in that case.
    Do not save incomplete Visual Bibles or silently invent missing detail.
    """
    if deadline is not None:
        return _fast_visual_bible_json(
            BIBLE_SYSTEM, prompt, pass_name, required_lists, deadline
        )
    response = call_json(BIBLE_SYSTEM, prompt, 0.2, section="visual_bible")
    try:
        return _validate_visual_bible_pass(response, pass_name, required_lists)
    except ValueError as original_error:
        report(percent, f"Checking {pass_name} · Correcting AI response format")
        # Retry only a malformed structure, not an API timeout/quota failure.
        # The original generation already tried the assigned Gemini project;
        # use the configured JSON-capable OpenRouter route for repair.
        fields = ", ".join(required_lists)
        repair_prompt = (
            prompt
            + "\n\nIMPORTANT RESPONSE FORMAT CORRECTION: "
            + "Return one JSON object. The following keys MUST contain arrays "
            + f"of fully detailed JSON objects (never plain strings): {fields}. "
            + "Each object must have a non-empty 'name' and the detailed "
            + "fields specified in the schema. Do not respond with a list "
            + "of names or change the underlying Bible story. "
            + f"The previous response failed validation: {original_error}"
        )
        try:
            retry = _call_qwen_json(
                BIBLE_SYSTEM, repair_prompt, 0.2, section="visual_bible"
            )
            return _validate_visual_bible_pass(
                retry, pass_name, required_lists
            )
        except Exception as exc:
            raise RuntimeError(
                f"Visual Bible {pass_name} pass returned incorrectly "
                "structured data twice. The existing script and any "
                "previously saved Visual Bible are unchanged. "
                "Please retry this generation."
            ) from exc


def build_character_bible(project_id, progress=None):
    """Generate four Visual Bible passes and report only real completed milestones.

    progress(percent, message) is optional so existing callers keep working.
    The percentage measures completed production stages, not elapsed time.
    """
    def report(percent, message):
        if progress is not None:
            progress(percent, message)

    started = time.monotonic()
    deadline = started + _VISUAL_BIBLE_BUDGET_SECONDS
    report(0, "Preparing your episode and checking saved progress")

    p = get_project(project_id)
    context = _context(p)
    fingerprint = hashlib.sha256(
        (_VISUAL_BIBLE_VERSION + context).encode("utf-8")
    ).hexdigest()

    # Do not reuse previous checkpoints when intentionally rebuilding a
    # completed Visual Bible. Incomplete first-time runs can resume.
    cached = {} if load_json(p, "character_bible_json", {}) else (
        _read_visual_bible_checkpoints(project_id, fingerprint)
    )

    report(5, "Pass 1 of 4 · Generating major characters")
    major = cached.get("major") or _generate_visual_bible_pass("major characters", context + """
PASS 1 OF 4: MAJOR CHARACTERS ONLY.
Return:
{
 "visual_direction":{
   "overall_style":"","historical_direction":"","lighting_philosophy":"",
   "color_philosophy":"","camera_philosophy":"","family_safety_rules":[]
 },
 "characters":[{
   "name":"","role":"","source_classification":{"scriptural_facts":[],"historical_interpretations":[],"cinematic_continuity_decisions":[]},
   "apparent_age":"","gender":"","cultural_context":"",
   "physical_design":{},"costume_design":{},"performance_design":{},
   "continuity_locks":[],"forbidden_changes":[],
   "identity_lock":"","negative_identity_lock":"","master_character_prompt":""
 }]
}
""", ("characters",), report, 5, deadline=deadline)
    if "major" not in cached:
        _save_visual_bible_checkpoint(project_id, fingerprint, "major", major)

    report(25, "Pass 1 complete · Major characters ready")
    major_names = [x.get("name") for x in major.get("characters", [])]
    report(25, "Pass 2 of 4 · Generating supporting characters and groups")
    support = cached.get("support") or _generate_visual_bible_pass("supporting characters and groups", context + f"""
ESTABLISHED MAJOR CHARACTERS: {json.dumps(major_names)}
PASS 2 OF 4: SUPPORTING CHARACTERS + GROUP/UNIFORM SYSTEMS + CREATURE GROUPS.
Do not recreate major characters.
Return:
{{
 "supporting_characters":[{{
   "name":"","role":"","apparent_age":"","gender":"","cultural_context":"",
   "physical_summary":"","costume_summary":"","performance_summary":"",
   "continuity_locks":[],"forbidden_changes":[],
   "identity_lock":"","negative_identity_lock":"","master_character_prompt":""
 }}],
 "character_groups":[{{
   "name":"","group_type":"","story_function":"","historical_context":"",
   "group_design":{{"gender_composition":"","age_range":"","complexion_range":"","build_range":"",
     "hair_rules":"","facial_hair_rules":"","uniform":"","armor":"","headwear":"",
     "footwear":"","weapons":[],"insignia":"","shared_colors":[],"rank_variants":[],
     "formation_behavior":"","movement_behavior":""}},
   "locked_group_traits":[],"allowed_individual_variation":[],"forbidden_changes":[],
   "group_identity_lock":"","negative_group_lock":"","master_group_prompt":""
 }}]
}}
""", ("supporting_characters", "character_groups"), report, 25, deadline=deadline)
    if "support" not in cached:
        _save_visual_bible_checkpoint(project_id, fingerprint, "support", support)

    report(50, "Pass 2 complete · Supporting characters and groups ready")
    report(50, "Pass 3 of 4 · Generating locations")
    locations = cached.get("locations") or _generate_visual_bible_pass("locations", context + f"""
ESTABLISHED CHARACTERS: {json.dumps(major_names)}
ESTABLISHED GROUPS: {json.dumps([x.get('name') for x in support.get('character_groups', [])])}
PASS 3 OF 4: LOCATIONS ONLY.
Return:
{{
 "locations":[{{
   "name":"","story_purpose":"","historical_context":"",
   "physical_design":{{"architecture":"","materials":[],"floor":"","walls":"","ceiling":"",
     "columns":"","doors":"","windows":"","geometry":"","scale":"","entrances":[],
     "exits":[],"vertical_relationships":[],"horizontal_relationships":[],"geography":""}},
   "visual_layers":{{"foreground":"","midground":"","background":""}},
   "lighting":{{"day":"","night":"","practical_sources":[]}},
   "atmosphere":"","color_direction":"","recurring_props":[],
   "continuity_locks":[],"forbidden_changes":[],
   "environment_lock":"","master_environment_prompt":""
 }}]
}}
""", ("locations",), report, 50, deadline=deadline)
    if "locations" not in cached:
        _save_visual_bible_checkpoint(project_id, fingerprint, "locations", locations)

    report(75, "Pass 3 complete · Locations ready")
    report(75, "Pass 4 of 4 · Generating props and continuity rules")
    props = cached.get("props") or _generate_visual_bible_pass("props and continuity", context + f"""
ESTABLISHED LOCATIONS: {json.dumps([x.get('name') for x in locations.get('locations', [])])}
PASS 4 OF 4: PROPS + GLOBAL CONTINUITY RULES ONLY.
Return:
{{
 "props":[{{
   "name":"","story_function":"","shape":"","dimensions_or_scale":"",
   "material":"","texture":"","color":"","markings":"",
   "usual_owner_or_location":"","interaction_logic":"",
   "continuity_locks":[],"master_prop_prompt":""
 }}],
 "global_continuity_rules":[],
 "historical_interpretation_notes":[],
 "generation_warnings":[]
}}
""", ("props",), report, 75, deadline=deadline)
    if "props" not in cached:
        _save_visual_bible_checkpoint(project_id, fingerprint, "props", props)

    report(95, "Four passes complete · Saving your Visual Bible")
    final = {
        "visual_direction": major.get("visual_direction", {}),
        "characters": major.get("characters", []),
        "supporting_characters": support.get("supporting_characters", []),
        "character_groups": support.get("character_groups", []),
        "locations": locations.get("locations", []),
        "props": props.get("props", []),
        "global_continuity_rules": props.get("global_continuity_rules", []),
        "historical_interpretation_notes": props.get("historical_interpretation_notes", []),
        "generation_warnings": props.get("generation_warnings", []),
    }
    if time.monotonic() >= deadline:
        raise TimeoutError(
            "The Visual Bible reached its five-minute processing budget "
            "before it could be saved. Completed passes are checkpointed."
        )
    save_json(project_id, "character_bible_json", final, "bible_ready")
    elapsed = round(time.monotonic() - started)
    report(100, f"Visual Bible saved and ready · {elapsed}s processing")
    return final

def narration_text(project_id):
    project = get_project(project_id)
    script = load_json(project, "script_json", {}) if project else {}
    return script_narration_text(script)


def save_episode_narration(project, voice_id="Algenib", style_instruction="", *, require_matching_duration=False):
    script = load_json(project, "script_json", {})
    text = script_narration_text(script)
    if not text or not script_runtime_report(script, project["target_minutes"])["matches_target"]:
        raise RuntimeError("The approved script must match the episode runtime before recording.")

    audio = generate_tts_bytes(text, voice_id=voice_id, style_instruction=style_instruction)
    duration = audio_duration_seconds(audio)
    if require_matching_duration and not audio_runtime_report(duration, project["target_minutes"])["matches_target"]:
        raise EpisodePreparationPaused(
            "Narration needs a pacing adjustment. Generate a runtime-matched recording "
            "in Narration Audio, then resume preparation."
        )
    save_project_asset(
        project_id=project["id"],
        asset_type="narration_audio",
        name="Narration",
        file_bytes=audio,
        filename=f"{project['id']}_narration.wav",
        content_type="audio/wav",
        metadata={
            "voice": voice_id,
            "voice_direction": style_instruction,
            "duration_seconds": duration,
            "word_count": len(text.split()),
            "script_fingerprint": script_fingerprint(script),
        },
    )
    return audio


class EpisodePreparationPaused(RuntimeError):
    """A production decision is needed before episode preparation can continue."""


def prepare_youtube_episode(project_id, *, approved_script=None, voice_id="Algenib", progress=None):
    """Resume saved preparation stages, with script approval before production."""
    def current_project():
        project = get_project(project_id)
        if not project or project.get("status") == "archived":
            raise EpisodePreparationPaused("Open an active episode to prepare it.")
        if approved_script is not None:
            script = load_json(project, "script_json", {})
            if not script or script_fingerprint(script) != approved_script:
                raise EpisodePreparationPaused("The script changed. Review the current script and approve it again.")
        return project

    def run_stage(label, action, **kwargs):
        if progress:
            progress(label)
        action(project_id, **kwargs)
        return current_project()

    run_id = claim_episode_preparation(project_id)
    try:
        project = current_project()
        if approved_script is None:
            if not load_json(project, "script_json", {}):
                if not load_json(project, "treatment_json", {}):
                    brief = load_json(project, "style_brief_json", {})
                    if brief.get("status") != "ready":
                        run_stage("Preparing story research", prepare_episode_style)
                    project = run_stage("Writing the treatment", develop_treatment)
                room = load_json(project, "writer_room_json", {})
                if room.get("status") == "master_needs_runtime_repair":
                    project = run_stage("Adjusting the script runtime", repair_master_runtime)
                else:
                    if room.get("status") not in {"drafts_scored", "master_ready"}:
                        run_stage("Writing and comparing script drafts", generate_writer_room)
                    project = run_stage("Preparing the master script", synthesize_writer_room)
                if not load_json(project, "script_json", {}):
                    raise EpisodePreparationPaused(
                        "The master script needs a runtime adjustment. Open Story & Script to review it."
                    )
            if not load_json(project, "critique_json", {}):
                run_stage("Reviewing viewer retention", critique_script)
            return

        if not load_json(project, "critique_json", {}):
            raise EpisodePreparationPaused("Run the retention review before approving production.")
        script = load_json(project, "script_json", {})
        if not script_runtime_report(script, project["target_minutes"])["matches_target"]:
            raise EpisodePreparationPaused("Adjust the approved script to match the episode runtime.")
        if not load_json(project, "character_bible_json", {}):
            project = run_stage("Building the Visual Bible", build_character_bible)

        recordings = list_project_assets(project_id, "narration_audio")
        metadata = load_json(recordings[0], "metadata_json", {}) if recordings else {}
        if metadata.get("script_fingerprint") != approved_script or not audio_runtime_report(
            metadata.get("duration_seconds"), project["target_minutes"]
        )["matches_target"]:
            if progress:
                progress("Recording narration")
            save_episode_narration(project, voice_id=voice_id, require_matching_duration=True)
            project = current_project()

        if not load_json(project, "scenes_json", {}).get("scenes"):
            project = run_stage("Creating Flow scene prompts", plan_scenes)
        if not load_json(project, "package_json", {}):
            run_stage("Preparing YouTube titles, description and thumbnail direction", make_package)
    finally:
        try:
            release_episode_preparation(project_id, run_id)
        except Exception as exc:
            print(f"[ToonScripture] Could not release preparation lock: {type(exc).__name__}", flush=True)


# Gemini's published prebuilt studio voices are stable identifiers. They should
# never depend on a dynamic API listing call or the selected project's quota.
GEMINI_PREBUILT_VOICES = (
    ("Zephyr", "Bright"),
    ("Puck", "Upbeat"),
    ("Charon", "Informative"),
    ("Kore", "Firm"),
    ("Fenrir", "Excitable"),
    ("Leda", "Youthful"),
    ("Orus", "Firm"),
    ("Aoede", "Breezy"),
    ("Callirrhoe", "Easy-going"),
    ("Autonoe", "Bright"),
    ("Enceladus", "Breathy"),
    ("Iapetus", "Clear"),
    ("Umbriel", "Easy-going"),
    ("Algieba", "Smooth"),
    ("Despina", "Smooth"),
    ("Erinome", "Clear"),
    ("Algenib", "Gravelly"),
    ("Rasalgethi", "Informative"),
    ("Laomedeia", "Upbeat"),
    ("Achernar", "Soft"),
    ("Alnilam", "Firm"),
    ("Schedar", "Even"),
    ("Gacrux", "Mature"),
    ("Pulcherrima", "Forward"),
    ("Achird", "Friendly"),
    ("Zubenelgenubi", "Casual"),
    ("Vindemiatrix", "Gentle"),
    ("Sadachbia", "Lively"),
    ("Sadaltager", "Knowledgeable"),
    ("Sulafat", "Warm"),
)


def list_tts_voices(include_extended=False):
    """Show all 30 published prebuilt voices, even if voice discovery is down.

    Extended-library lookup is strictly opt-in. When requested, surface a
    clear error rather than silently collapsing the menu to two voices.
    """
    prebuilt = [
        {
            "id": name,
            "display_name": f"{name} · {character}",
            "character": character,
            "source": "prebuilt",
        }
        for name, character in GEMINI_PREBUILT_VOICES
    ]
    if not include_extended:
        return prebuilt

    key, _ = _api_key_for("tts")
    if not key:
        raise RuntimeError(
            "The Gemini TTS project is not configured, so the extended voice "
            "library cannot be loaded. All 30 prebuilt voices remain selectable."
        )

    try:
        from google import genai

        client = genai.Client(api_key=key)
        consume_ai_request()
        page = client.voices.list(page_size=100)
        seen = {entry["id"].lower() for entry in prebuilt}
        # Keep the in-app dropdown manageable. The full catalogue can be
        # browsed in AI Studio; don't request thousands of voices on every load.
        extended = []
        for voice in islice(page, 100):
            data = (
                voice.model_dump()
                if hasattr(voice, "model_dump")
                else dict(voice)
            )
            if not isinstance(data, dict):
                continue
            voice_id = str(
                data.get("id")
                or data.get("voice_id")
                or data.get("name")
                or ""
            ).strip()
            if not voice_id or voice_id.lower() in seen:
                continue
            display = str(
                data.get("display_name")
                or data.get("displayName")
                or voice_id
            ).strip()
            extended.append({
                "id": voice_id,
                "display_name": f"{display} · Extended",
                "source": "extended",
            })
            seen.add(voice_id.lower())
            if len(extended) >= 100:
                break
        if not extended:
            raise RuntimeError(
                "Google returned no additional voices for this TTS project."
            )
        return prebuilt + extended
    except Exception as exc:
        raise RuntimeError(
            "Google's extended voice library could not be loaded for this "
            f"project ({type(exc).__name__}). The 30 prebuilt voices remain "
            "available; extended voices can be browsed in Google AI Studio."
        ) from exc


def generate_tts_bytes(
    text,
    voice_id="Algenib",
    style_instruction="",
):
    key, _ = _api_key_for("tts")
    if not key:
        raise RuntimeError(
            "The TTS Gemini project is not configured yet."
        )

    from google import genai

    client = genai.Client(api_key=key)
    model = os.getenv(
        "GEMINI_TTS_MODEL",
        "gemini-3.8-flash-tts",
    )

    parts = [
        {
            "text": text,
            "speech_metadata": {
                "style": (
                    style_instruction
                    or "Warm cinematic storyteller with clear diction."
                )
            },
        }
    ]

    consume_ai_request()
    response = client.models.generate_content(
        model=model,
        contents=[
            {
                "role": "user",
                "parts": parts,
            }
        ],
        config={
            "response_modalities": ["AUDIO"],
            "speech_config": {
                "voice_config": {
                    "voice": voice_id,
                }
            },
        },
    )

    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        raise RuntimeError(
            "The TTS request finished, but no audio candidate was returned."
        )

    content = getattr(candidates[0], "content", None)
    response_parts = getattr(content, "parts", None) or []

    for part in response_parts:
        inline_data = getattr(part, "inline_data", None)
        data = getattr(inline_data, "data", None)
        if data:
            if isinstance(data, str):
                import base64
                return base64.b64decode(data)
            return bytes(data)

    raise RuntimeError(
        "The TTS request finished, but no audio file was returned."
    )



def review_scene_frame(project_id, scene, image_bytes, mime_type):
    key, _ = _api_key_for("vision")
    if not key:
        raise RuntimeError(
            "The visual review Gemini project is not configured yet."
        )

    from google import genai
    from google.genai import types

    project = get_project(project_id)
    bible = load_json(project, "character_bible_json", {}) if project else {}

    prompt = f"""
You are ToonScripture's visual continuity supervisor.

Review the supplied generated frame against the intended scene and the Character/World Bible.

SCENE:
{json.dumps(scene, indent=2)}

CHARACTER / WORLD BIBLE:
{json.dumps(bible, indent=2)}

Judge only what can reasonably be seen in the image.

Return JSON:
{{
  "verdict": "approved" | "minor_fix" | "regenerate",
  "overall_score": 0,
  "identity_score": 0,
  "scene_accuracy_score": 0,
  "environment_score": 0,
  "physical_logic_score": 0,
  "technical_quality_score": 0,
  "what_matches": [],
  "problems": [],
  "regeneration_instruction": ""
}}

Use "approved" only when the frame is safe to continue.
Use "minor_fix" when the concept is correct but a small visible issue should be corrected.
Use "regenerate" when identity, scene action, spatial logic, environment, costume, prop, anatomy, or composition materially conflicts with the intended scene.
"""

    client = genai.Client(api_key=key)
    preferred = os.getenv("GEMINI_VISION_MODEL", "gemini-3.8-flash")

    consume_ai_request()
    response = client.models.generate_content(
        model=preferred,
        contents=[
            prompt,
            types.Part.from_bytes(
                data=image_bytes,
                mime_type=mime_type,
            ),
        ],
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
        ),
    )

    return _extract_json(response.text)
