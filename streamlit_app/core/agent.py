"""AI assistant: Masgent's pydantic-ai agent rebuilt for the web UI.

``masgent.ai_mode.ai_backend`` cannot be imported on Windows (``bullet`` needs
``termios``, KNOWN_ISSUES K06), so this module recreates the same agent from
public pieces: the same system prompt (``utils.load_system_prompts``), the same
tool functions, the same 20-message history window and the same provider/model
names. Differences (all deliberate):

* Every tool call becomes a normal **Run** (worker process, saved in the library).
* A hard **approval gate**: tools that change files only execute after the user
  approved the plan (button or an explicit "yes/proceed" message). Read-only
  tools (list/read files) are always allowed.
* All 36 tools are registered (Masgent registers 35, K07).
* Conversations are logged to ``conversation.jsonl`` (Masgent's logger fails on Windows, K08).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import functools
import inspect
import json
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.paths import RUNS_DIR_PLACEHOLDER, ensure_masgent_importable
from core.settings import get_secret, redact

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

PROVIDERS: dict[str, dict[str, Any]] = {
    # gpt-6-luna reasons by default, and OpenAI's Chat Completions refuses tools while it does: turn reasoning off.
    "Masgent AI (hosted, no key)": {"key": None, "model": "gpt-6-luna", "settings": {"thinking": False},
                                    "note": "Sends prompts to the Masgent team's server (masgent-ai.onrender.com). First reply can take ~1 minute (cold start)."},
    "OpenAI": {"key": "OPENAI_API_KEY", "model": "gpt-6-luna", "settings": {"thinking": False}},
    "Anthropic": {"key": "ANTHROPIC_API_KEY", "model": "claude-sonnet-4-5"},
    "Google": {"key": "GOOGLE_API_KEY", "model": "gemini-2.5-flash"},
    "xAI": {"key": "GROK_API_KEY", "model": "grok-4-1-fast-non-reasoning"},
    "DeepSeek": {"key": "DEEPSEEK_API_KEY", "model": "deepseek-chat"},
    "Alibaba Cloud": {"key": "DASHSCOPE_API_KEY", "model": "qwen-flash"},
}

READ_ONLY_TOOLS = {"list_files", "read_file"}
_APPROVE_RE = re.compile(r"^\s*(yes|y|yep|ok|okay|sure|proceed|go ahead|go|confirm(ed)?|approve(d)?|do it|run it|execute|looks good|lgtm)\b", re.I)
_PLAN_RE = re.compile(r"\b(plan|confirm|proceed|approve|shall i|should i|would you like)\b", re.I)


def all_providers() -> dict[str, dict[str, Any]]:
    """Built-in providers plus those added from the browser (any OpenAI-compatible endpoint)."""
    from core import ai_providers

    custom = {name: spec for name, spec in ai_providers.specs().items() if name not in PROVIDERS}
    return {**PROVIDERS, **custom}


def provider_spec(provider: str) -> dict[str, Any]:
    spec = PROVIDERS.get(provider) or all_providers().get(provider)
    if spec is None:
        raise RuntimeError(f"{provider} is no longer set up. Start a new chat.")
    return spec


def build_model(provider: str):  # noqa: ANN201
    spec = provider_spec(provider)
    key = get_secret(spec["key"]) if spec["key"] else None
    if spec["key"] and not key:
        raise RuntimeError(f"{provider} has no API key. Add it under API keys.")
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    if spec.get("base_url"):
        return OpenAIChatModel(spec["model"], provider=OpenAIProvider(base_url=spec["base_url"], api_key=key))

    if provider.startswith("Masgent"):
        return OpenAIChatModel(spec["model"], provider=OpenAIProvider(base_url="https://masgent-ai.onrender.com/v1",
                                                                      api_key="not-needed"))
    if provider.startswith("OpenAI"):
        return OpenAIChatModel(spec["model"], provider=OpenAIProvider(api_key=key))
    if provider.startswith("Anthropic"):
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        return AnthropicModel(spec["model"], provider=AnthropicProvider(api_key=key))
    if provider.startswith("Google"):
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider

        return GoogleModel(spec["model"], provider=GoogleProvider(api_key=key))
    if provider.startswith("xAI"):
        # Masgent imports pydantic_ai.providers.grok, which no longer exists (K22); xAI is OpenAI-compatible.
        return OpenAIChatModel(spec["model"], provider=OpenAIProvider(base_url="https://api.x.ai/v1", api_key=key))
    if provider.startswith("DeepSeek"):
        from pydantic_ai.providers.deepseek import DeepSeekProvider

        return OpenAIChatModel(spec["model"], provider=DeepSeekProvider(api_key=key))
    if provider.startswith("Alibaba"):
        from pydantic_ai.providers.alibaba import AlibabaProvider

        return OpenAIChatModel(spec["model"], provider=AlibabaProvider(api_key=key))
    raise ValueError(provider)


def _replace_token(obj: Any, token: str, value: str) -> Any:
    if isinstance(obj, str):
        return obj.replace(token, value)
    if isinstance(obj, dict):
        return {k: _replace_token(v, token, value) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_replace_token(v, token, value) for v in obj]
    return obj


# Providers whose account answered "no credits": new chats go straight to the guide until this expires.
_QUOTA_OUT: dict[str, float] = {}
QUOTA_RETRY_S = 600
_QUOTA_CODES = ("credit_balance_exhausted", "insufficient_quota", "billing_hard_limit", "credit balance is too low")


def provider_out_of_credits(provider: str) -> bool:
    import time

    since = _QUOTA_OUT.get(provider)
    return since is not None and time.monotonic() - since < QUOTA_RETRY_S


def friendly_error(provider: str, error: Exception) -> str:
    """Turn a provider exception into one sentence a researcher can act on."""
    text, name = str(error), type(error).__name__
    low = text.lower()
    if any(code in low for code in _QUOTA_CODES):
        return f"{provider} has no credits left. Add your own API key under API keys, then start a new chat."
    if "401" in text or "invalid_api_key" in low or "authentication" in low or "invalid x-api-key" in low:
        return f"{provider} rejected the API key. Check it under API keys, then start a new chat."
    if "429" in text or "rate limit" in low or "ratelimit" in name.lower():
        return f"{provider} is rate-limiting requests. Wait a minute and press Ask again."
    if "model_not_found" in low or ("404" in text and "model" in low):
        return f"{provider} does not offer this model to your account. Choose another model in a new chat."
    if any(word in low for word in ("timed out", "timeout", "connecterror", "connection", "getaddrinfo", "502", "503", "504")) \
            or name in ("APIConnectionError", "APITimeoutError", "ConnectError", "ReadTimeout"):
        return f"Could not reach {provider}. Check the server's internet connection and press Ask again."
    if "context_length" in low or "maximum context" in low or "too many tokens" in low:
        return "The conversation is too long for this model. Start a new chat."
    return redact(f"{name}: {text}")[:600]


async def keep_recent_messages(messages: list) -> list:
    """Same 20-message window as Masgent's ``ai_backend.keep_recent_messages``."""
    from pydantic_ai.messages import ModelRequest, ModelResponse, SystemPromptPart, ToolCallPart, ToolReturnPart

    window = 20
    if len(messages) <= window:
        return messages
    sys_msg, sys_idx = None, None
    for i, msg in enumerate(messages):
        if isinstance(msg, ModelRequest) and any(isinstance(p, SystemPromptPart) for p in msg.parts):
            sys_msg, sys_idx = msg, i
            break
    for cut in range(len(messages) - window, -1, -1):
        first = messages[cut]
        if any(isinstance(p, ToolReturnPart) for p in first.parts):
            continue
        if isinstance(first, ModelResponse) and any(isinstance(p, ToolCallPart) for p in first.parts):
            continue
        res = messages[cut:]
        if sys_msg is not None and sys_idx is not None and cut > sys_idx:
            res = [sys_msg] + res
        return res
    return messages


@dataclass
class Turn:
    role: str  # user | assistant | system
    text: str = ""
    tool_runs: list[dict] = field(default_factory=list)  # {run_id, tool, params, status}
    ts: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))
    error: str | None = None
    plan: bool = False
    guide: bool = False  # answered by the offline tool guide, not the AI model


class ChatSession:
    """One conversation. Agent turns run in a background thread; the UI polls."""

    def __init__(self, manager, storage, project: str, provider: str, model=None, tool_timeout: float = 6 * 3600):  # noqa: ANN001
        self.id = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "_" + uuid.uuid4().hex[:6]
        self.manager, self.storage, self.project, self.provider = manager, storage, project, provider
        self.dir = storage.project_dir(project) / "chats" / self.id
        self.session_dir = self.dir / "session"
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.turns: list[Turn] = []
        self.history: list = []
        self.approved = False
        self.busy = False
        self.cancel_requested = False
        self._lock = threading.RLock()
        self._model = model
        self._agent = None
        self._no_quota = model is None and provider_out_of_credits(provider)
        self.tool_timeout = tool_timeout
        self._log({"event": "session_start", "provider": provider, "project": project})

    # ---------------------------------------------------------------- agent
    def agent(self):  # noqa: ANN201
        if self._agent is None:
            ensure_masgent_importable()
            os.environ.setdefault("MASGENT_SESSION_RUNS_DIR", RUNS_DIR_PLACEHOLDER)
            from pydantic_ai import Agent

            from masgent.utils import tools as mtools
            from masgent.utils.utils import load_system_prompts

            from core.registry import discover_tools

            wrapped = [self._wrap(name, getattr(mtools, name)) for name in discover_tools()]
            from importlib.util import find_spec
            missing = [pkg for pkg in ("icet", "optuna", "torch") if find_spec(pkg) is None]
            prompt = load_system_prompts() + (
                "\nServer packages missing: " + (", ".join(missing) or "none of icet, optuna, torch") +
                ". If icet is missing, SQS cannot run. Direct users to its Example instead. Never claim a job ran without a tool result. "
                "\n\nUI NOTE: The user approves plans with an Approve button in the interface; a tool may answer "
                "'not approved yet' if you call it before approval. Paths starting with {SESSION} refer to the current session folder."
            )
            model = self._model or build_model(self.provider)
            settings = provider_spec(self.provider).get("settings") if self._model is None else None
            try:  # pydantic-ai >= 2: history processors are a capability (Masgent's kwarg was removed, K24)
                from pydantic_ai.capabilities import ProcessHistory

                self._agent = Agent(model=model, system_prompt=prompt, tools=wrapped, model_settings=settings,
                                    capabilities=[ProcessHistory(keep_recent_messages)])
            except ImportError:
                self._agent = Agent(model=model, system_prompt=prompt, tools=wrapped, model_settings=settings,
                                    history_processors=[keep_recent_messages])
        return self._agent

    def _wrap(self, name: str, func):  # noqa: ANN001, ANN202
        sig = inspect.signature(func)
        session = self

        @functools.wraps(func)
        def tool(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            if session.cancel_requested:
                return {"status": "error", "message": "The user cancelled this request."}
            if name not in READ_ONLY_TOOLS and not session.approved:
                return {"status": "error", "message": "Not approved yet. Present the complete PLAN and wait for the user to approve it."}
            params = dict(sig.bind_partial(*args, **kwargs).arguments)
            params = _replace_token(params, "{SESSION}", session.session_dir.as_posix())
            entry = {"run_id": None, "tool": name, "params": params, "status": "queued"}
            with session._lock:
                session.turns[-1].tool_runs.append(entry)
            try:
                rid = session.manager.submit(name, params, project=session.project, origin="ai",
                                             session_dir=session.session_dir, label=f"AI · {name}")
            except Exception as e:  # noqa: BLE001
                entry["status"] = "failed"
                return {"status": "error", "message": f"Could not start: {e}"}
            entry["run_id"] = rid
            meta = session.manager.wait(rid, timeout=session.tool_timeout) or {}
            entry["status"] = meta.get("status", "unknown")
            rec = session.storage.get_run(rid)
            result = (rec.result() if rec else None) or {"status": "error", "message": meta.get("error") or "No result."}
            result = _replace_token(json.loads(json.dumps(result, default=str)), "{SESSION}", session.session_dir.as_posix())
            result.pop("traceback", None)
            result["run_id"] = rid
            session._log({"event": "tool", "tool": name, "run_id": rid, "status": entry["status"]})
            return result

        tool.__signature__ = sig  # type: ignore[attr-defined]
        return tool

    # ---------------------------------------------------------------- turns
    def submit(self, text: str, approve: bool = False) -> None:
        if self.busy:
            raise RuntimeError("Wait for the current answer to finish.")
        if approve or _APPROVE_RE.match(text):
            self.approved = True
        with self._lock:
            self.turns.append(Turn("user", text))
            self.turns.append(Turn("assistant"))
        self.busy, self.cancel_requested = True, False
        self._log({"event": "user", "text": redact(text), "approved": self.approved})
        threading.Thread(target=self._run_turn, args=(text,), daemon=True, name=f"chat-{self.id}").start()

    def _run_turn(self, text: str) -> None:
        turn = self.turns[-1]
        try:
            if self._no_quota and provider_out_of_credits(self.provider):
                turn.text, turn.guide = local_guide(text), True
            else:
                self._no_quota = False
                asyncio.run(self._stream(text, turn))
        except Exception as e:  # noqa: BLE001
            turn.error = friendly_error(self.provider, e)
            if not turn.tool_runs and not turn.text and any(code in str(e).lower() for code in _QUOTA_CODES):
                import time

                _QUOTA_OUT[self.provider] = time.monotonic()
                self._no_quota = True
                turn.text, turn.guide = local_guide(text), True
                turn.error = None
        finally:
            ran_tools = any(t["tool"] not in READ_ONLY_TOOLS for t in turn.tool_runs)
            if ran_tools:
                self.approved = False  # every new plan needs a new approval
            turn.plan = bool(not turn.tool_runs and not turn.error and _PLAN_RE.search(turn.text or ""))
            self.busy = False
            self._log({"event": "assistant", "text": redact(turn.text), "tools": [t.get("run_id") for t in turn.tool_runs],
                       "error": turn.error})

    async def _stream(self, text: str, turn: Turn) -> None:
        from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

        agent = self.agent()
        async with agent.run_stream_events(text, message_history=self.history) as events:
            async for ev in events:
                if self.cancel_requested:
                    break
                if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart) and ev.part.content:
                    turn.text += ev.part.content
                elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                    turn.text += ev.delta.content_delta
                elif type(ev).__name__ == "AgentRunResultEvent":
                    self.history = list(ev.result.all_messages())

    def cancel(self) -> None:
        self.cancel_requested = True
        for t in self.turns[-1].tool_runs if self.turns else []:
            if t.get("run_id") and t.get("status") in ("queued", "running"):
                self.manager.cancel(t["run_id"])

    def _log(self, obj: dict) -> None:
        obj["ts"] = dt.datetime.now().isoformat(timespec="seconds")
        with open(self.dir / "conversation.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def local_guide(text):
    """Read-only catalog help when a provider has no quota."""
    from importlib.util import find_spec
    from core.catalog import CATALOG

    query = text.lower().replace("×", "x")
    words = set(re.findall(r"[a-z0-9]+", query)) - {
        "how", "what", "the", "with", "for", "can", "generate", "run", "and", "from", "tool", "here"}
    entries = []
    aliases = {"generate_sqs_from_poscar": {"sqs", "icet"},
               "generate_supercell_from_poscar": {"supercell", "supercells"},
               "run_simulation_using_mlps": {"mlp", "chgnet"}}
    for item in CATALOG:
        tokens = set(re.findall(r"[a-z0-9]+", " ".join([item.title, item.section, *item.keywords]).lower())) | aliases.get(item.id, set())
        hits = {w for w in words & tokens if len(w) > 2}
        if not hits:
            continue
        message = item.summary
        if item.id == "generate_supercell_from_poscar":
            message += " Multiply the starting site count by each repeat factor."
            count = re.search(r"\b(\d{1,6})\s+(?:[a-z]{1,2}\s+)?(?:atoms|sites)\b", query)
            repeat = re.search(r"\b(\d{1,3})\s*x\s*(\d{1,3})\s*x\s*(\d{1,3})\b", query)
            if count and repeat:
                n, a, b, c = map(int, (count[1], *repeat.groups()))
                if min(n, a, b, c) > 0:
                    message += f" {n} × {a} × {b} × {c} = **{n*a*b*c} atoms** before defects."
        for package in ("icet", "optuna", "torch"):
            if package in item.needs and find_spec(package) is None:
                message += f" This tool is unavailable because {package} is missing. Open the tool's Example to preview the workflow."
        if "PSP" in item.needs:
            message += " Local generation requires a licensed POTCAR library. Check System status."
        entries.append((len(hits), f"- **[{item.title}](#/tools/{item.page}/{item.id})** — {message}"))
    rows = [msg for _, msg in sorted(entries, key=lambda x: -x[0])[:5]]
    if rows:
        return "\n".join(["These Masgent tools match your request. Open one to fill in the form and run it:", "", *rows])
    return ("No tool matched those words. Try a tool name such as *supercell*, *vacancy*, *SQS*, *EOS*, *elastic*, "
            "*DOS*, *band structure* or *MLP*, or browse [all tools](#/tools/workflows).")
