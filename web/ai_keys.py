"""Paste-any-key detection and custom (OpenAI-compatible) AI providers for the assistant.

A pasted key is matched to its provider by its prefix and checked with that provider only.
Keys whose format several providers share are tried against those providers in turn.
A key that matches nothing is added as a custom provider: the user gives the address.
"""

import ipaddress
import re
import uuid
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

import requests
from flask import abort, request

from core import ai_providers
from core.settings import get_secret, mask, set_secret

# Keys whose prefix names one built-in provider.
BUILTIN_PREFIXES = [
    (re.compile(r"sk-ant-"), "ANTHROPIC_API_KEY"),
    (re.compile(r"AIza"), "GOOGLE_API_KEY"),
    (re.compile(r"xai-"), "GROK_API_KEY"),
    (re.compile(r"sk-(?:proj|svcacct|admin)-"), "OPENAI_API_KEY"),
]
# OpenAI-compatible services added as custom providers, with their documented key prefixes.
PRESETS = {
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", re.compile(r"sk-or-")),
    "groq": ("Groq", "https://api.groq.com/openai/v1", re.compile(r"gsk_")),
    "fireworks": ("Fireworks AI", "https://api.fireworks.ai/inference/v1", re.compile(r"fw_")),
    "cerebras": ("Cerebras", "https://api.cerebras.ai/v1", re.compile(r"csk-")),
    "nvidia": ("NVIDIA", "https://integrate.api.nvidia.com/v1", re.compile(r"nvapi-")),
    "huggingface": ("Hugging Face", "https://router.huggingface.co/v1", re.compile(r"hf_")),
    "together": ("Together AI", "https://api.together.xyz/v1", re.compile(r"tgp_v1_")),
    "mistral": ("Mistral AI", "https://api.mistral.ai/v1", None),
}
# Formats with no unique prefix: the providers that issue them, tried in order.
SHARED_FORMATS = [
    (re.compile(r"sk-[0-9a-f]{32}"), ["DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY"]),
    (re.compile(r"sk-[A-Za-z0-9_\-]{40,}"), ["OPENAI_API_KEY"]),
    (re.compile(r"[A-Za-z0-9]{32}"), ["preset:mistral"]),
    (re.compile(r"[0-9a-f]{64}"), ["preset:together"]),
]
KEY_FORMAT = re.compile(r"[A-Za-z0-9_\-.:]{16,256}")
# Model ids that cannot hold a conversation with tools.
NOT_CHAT = re.compile(r"embed|whisper|tts|audio|speech|transcri|image|dall|vision-only|guard|moderat|rerank|sdxl|flux|"
                      r"stable-diffusion|ocr|clip|bge|e5-|realtime|search", re.I)


def is_local(host):
    return host in {"localhost", "127.0.0.1", "::1"}


def safe_base_url(raw):
    """HTTPS address of an API, or plain HTTP on this machine (e.g. Ollama). Returns the normalised URL or None."""
    if not isinstance(raw, str) or len(raw) > 300 or any(ord(c) <= 32 for c in raw.strip()):
        return None
    url = urlsplit(raw.strip().rstrip("/"))
    host = url.hostname or ""
    if url.username or url.password or url.query or url.fragment or not host:
        return None
    if url.scheme != "https" and not (url.scheme == "http" and is_local(host)):
        return None
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_loopback and (ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast):
            return None
    except ValueError:
        if host.endswith((".local", ".internal")) or host == "metadata.google.internal":
            return None
    return url.geturl()


def list_models(base_url, key):
    """(status, model ids) from the endpoint's OpenAI-style ``GET /models``."""
    try:
        response = requests.get(base_url + "/models", headers={"Authorization": "Bearer " + key},
                                timeout=(4, 15), allow_redirects=False)
    except requests.RequestException:
        return None, []
    ids = []
    if response.status_code == 200 and len(response.content) < 4_000_000:
        try:
            data = response.json()
            rows = data.get("data") if isinstance(data, dict) else data
            ids = sorted({str(row["id"])[:200] for row in rows or [] if isinstance(row, dict) and row.get("id")})
        except (ValueError, TypeError, KeyError):
            ids = []
    return response.status_code, ids


def default_model(ids):
    chat = [m for m in ids if not NOT_CHAT.search(m)] or ids
    for word in ("instruct", "chat", "turbo", "latest"):
        hit = [m for m in chat if word in m.lower()]
        if hit:
            return hit[0]
    return chat[0] if chat else None


def register_ai_keys(app, *, checks, builtin_entries, provider_table):
    attempts, attempts_lock = [], Lock()

    def limited():
        with attempts_lock:
            now = monotonic()
            attempts[:] = [t for t in attempts if now - t < 60]
            if len(attempts) >= 10:
                return True
            attempts.append(now)
            return False

    def custom_entries():
        out = []
        for entry in ai_providers.load():
            value = get_secret(ai_providers.key_env(entry["id"]))
            out.append({"id": entry["id"], "name": entry.get("name") or ai_providers.UNNAMED,
                        "named": bool(entry.get("name")), "host": urlsplit(entry["base_url"]).hostname,
                        "base_url": entry["base_url"], "model": entry["model"],
                        "masked": mask(value) if value and value != "no-key" else None, "local": entry.get("local", False)})
        return out

    def everything(**extra):
        return {**builtin_entries(), "custom": custom_entries(), **extra}

    def check_builtin(env, value):
        """True (accepted), False (rejected) or None (unreachable)."""
        check = checks[env]
        try:
            response = requests.get(check["verify"], headers=check["headers"](value), timeout=(4, 12), allow_redirects=False)
        except requests.RequestException:
            return None, False
        if response.status_code in (401, 403) or (response.status_code == 400 and env == "GOOGLE_API_KEY"):
            return False, False
        return True, response.status_code == 200

    def add_custom(name, base_url, value, model, ids, local=False):
        entries = [e for e in ai_providers.load() if not (e["base_url"] == base_url and e.get("name") == name)]
        provider_id = uuid.uuid4().hex[:10]
        entries.append({"id": provider_id, "name": name, "base_url": base_url, "model": model, "local": local})
        set_secret(ai_providers.key_env(provider_id), value)
        ai_providers.save(entries)
        return provider_id

    def builtin_name(env):
        return next((name.split(" · ")[0] for name, spec in provider_table().items() if spec["key"] == env), env)

    @app.post("/api/assistant/keys/auto")
    def assistant_auto_key():
        body = request.get_json(silent=True) or {}
        value = body.get("value").strip() if isinstance(body.get("value"), str) else ""
        if not KEY_FORMAT.fullmatch(value):
            return {"error": "That does not look like an API key. Copy the whole key from your provider's dashboard."}, 400
        if limited():
            return {"error": "Too many attempts. Try again in a minute."}, 429
        candidates = [env for pattern, env in BUILTIN_PREFIXES if pattern.match(value)]
        candidates += ["preset:" + pid for pid, (_, _, pattern) in PRESETS.items() if pattern and pattern.match(value)]
        if not candidates:
            for pattern, options in SHARED_FORMATS:
                if pattern.fullmatch(value):
                    candidates = options
                    break
        unreachable, rejected = False, []
        for candidate in candidates:
            if candidate.startswith("preset:"):
                name, base_url, _ = PRESETS[candidate[7:]]
                status, ids = list_models(base_url, value)
                if status is None:
                    unreachable = True
                    continue
                if status in (401, 403):
                    rejected.append(name)
                    continue
                model = default_model(ids)
                if not model:
                    continue
                provider_id = add_custom(name, base_url, value, model, ids)
                return everything(saved={"kind": "custom", "id": provider_id, "provider": name, "verified": status == 200,
                                         "models": ids, "model": model})
            accepted, verified = check_builtin(candidate, value)
            if accepted is None:
                unreachable = True
            elif accepted is False:
                rejected.append(builtin_name(candidate))
            else:
                set_secret(candidate, value)
                return everything(saved={"kind": "builtin", "provider": builtin_name(candidate), "verified": verified})
        if unreachable:
            return {"error": "Could not reach the provider to check the key. Try again shortly."}, 502
        prefixed = any(p.match(value) for p, _ in BUILTIN_PREFIXES) or any(
            pat and pat.match(value) for _, _, pat in PRESETS.values())
        if rejected and prefixed:
            return {"error": f"{rejected[0]} rejected this key. Check that it was copied in full and is still active."}, 400
        return {"error": "This key was not recognised. Add the provider's API address below and it will be checked there.",
                "unrecognised": True}, 422

    @app.post("/api/assistant/custom/check")
    def assistant_custom_check():
        """List the models an endpoint offers for a key, without saving anything."""
        body = request.get_json(silent=True) or {}
        base_url = safe_base_url(body.get("base_url"))
        if not base_url:
            return {"error": "Enter the provider's API address, starting with https:// (or http://localhost for a model on this computer)."}, 400
        value = body.get("value").strip() if isinstance(body.get("value"), str) else ""
        local = is_local(urlsplit(base_url).hostname)
        if not (KEY_FORMAT.fullmatch(value) or (local and not value)):
            return {"error": "Paste the API key for this provider."}, 400
        if limited():
            return {"error": "Too many attempts. Try again in a minute."}, 429
        status, ids = list_models(base_url, value or "no-key")
        if status is None:
            return {"error": "Could not reach that address. Check it, and that the server can reach it."}, 502
        if status in (401, 403):
            return {"error": "The provider rejected this key. Check that it was copied in full and is still active."}, 400
        if status != 200:
            return {"models": [], "note": "This address did not list its models. Type the model name from the provider's documentation."}
        return {"models": ids, "model": default_model(ids)}

    @app.post("/api/assistant/custom")
    def assistant_custom_add():
        body = request.get_json(silent=True) or {}
        base_url = safe_base_url(body.get("base_url"))
        if not base_url:
            return {"error": "Enter the provider's API address, starting with https:// (or http://localhost for a model on this computer)."}, 400
        local = is_local(urlsplit(base_url).hostname)
        value = body.get("value").strip() if isinstance(body.get("value"), str) else ""
        if not (KEY_FORMAT.fullmatch(value) or (local and not value)):
            return {"error": "Paste the API key for this provider."}, 400
        model = body.get("model").strip() if isinstance(body.get("model"), str) else ""
        if not re.fullmatch(r"[\w.:/@+\-]{1,200}", model):
            return {"error": "Choose the model to use."}, 400
        name = body.get("name").strip() if isinstance(body.get("name"), str) else ""
        if name and not re.fullmatch(r"[\w .()\-]{1,40}", name):
            return {"error": "Use letters, numbers and spaces for the name (up to 40)."}, 400
        if name in provider_table() and not provider_table()[name].get("custom"):
            return {"error": "That name is already used by a built-in provider."}, 400
        if limited():
            return {"error": "Too many attempts. Try again in a minute."}, 429
        status, ids = list_models(base_url, value or "no-key")
        if status in (401, 403):
            return {"error": "The provider rejected this key. Check that it was copied in full and is still active."}, 400
        if status is None:
            return {"error": "Could not reach that address. Check it, and that the server can reach it."}, 502
        provider_id = add_custom(name, base_url, value or "no-key", model, ids, local=local)
        return everything(saved={"kind": "custom", "id": provider_id, "provider": name or ai_providers.UNNAMED,
                                 "verified": status == 200})

    def find(body):
        provider_id = body.get("id") if isinstance(body, dict) else None
        entries = ai_providers.load()
        entry = next((e for e in entries if e["id"] == provider_id), None)
        if entry is None:
            abort(404)
        return entries, entry

    @app.get("/api/assistant/custom/<provider_id>/models")
    def assistant_custom_models(provider_id):
        _, entry = find({"id": provider_id})
        status, ids = list_models(entry["base_url"], get_secret(ai_providers.key_env(entry["id"])) or "no-key")
        return {"models": ids, "model": entry["model"], "reachable": status == 200}

    @app.post("/api/assistant/custom/model")
    def assistant_custom_model():
        body = request.get_json(silent=True) or {}
        entries, entry = find(body)
        model = body.get("model")
        if not isinstance(model, str) or not re.fullmatch(r"[\w.:/@+\-]{1,200}", model.strip()):
            abort(400)
        entry["model"] = model.strip()
        ai_providers.save(entries)
        return everything()

    @app.post("/api/assistant/custom/remove")
    def assistant_custom_remove():
        entries, entry = find(request.get_json(silent=True) or {})
        ai_providers.save([e for e in entries if e["id"] != entry["id"]])
        set_secret(ai_providers.key_env(entry["id"]), None)
        return everything()

    return custom_entries
