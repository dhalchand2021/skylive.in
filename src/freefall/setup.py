"""Models and sharing: the picker catalog, the disclosure and diagnostics.

The same answers the macOS app shows while it sets up, for the Windows app,
the CLI and the tests:

- `PROVIDERS`: the models Freefall offers, the env var each key is saved
  under, and the default model. Never a key value.
- `decider_options`: the safety checker specs that go with the selected
  model (local, structured on the selected provider, OpenAI, Jev).
- `recipients`: who receives the screen, the voice and the text of the app
  while Freefall runs; `Consent` remembers who the user agreed to, so a new
  recipient asks again.
- `first_run_text`: the disclosure in plain words.
- `report`: diagnostics for `freefall setup --json`: key names only, agent
  categories only (their own status command, as `accounts` does), a trusted
  `cloudflared`, and the tunnel address and token check.

Nothing here sends a request, reads a credential file or prints a key value.
Kept in step with app/Sources/FreefallCore/{BrainLaunch,Disclosure,Onboarding}.swift.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .config import split_spec


@dataclass(frozen=True)
class Provider:
    name: str  # shown in the UI and stored in the app's settings
    vendor: str  # brain spec prefix
    key_account: str | None  # env var name the key is saved under
    default_model: str
    key_hint: str  # where to get a key, plain words


PROVIDERS: tuple[Provider, ...] = (
    Provider(
        "OpenRouter",
        "openrouter",
        "OPENROUTER_API_KEY",
        "google/gemini-3.1-flash-lite",
        "One key for many models: openrouter.ai/keys",
    ),
    Provider("OpenAI", "openai", "OPENAI_API_KEY", "gpt-6-luna", "platform.openai.com/api-keys"),
    Provider(
        "Anthropic",
        "anthropic",
        "ANTHROPIC_API_KEY",
        "claude-haiku-5-5",
        "console.anthropic.com/settings/keys",
    ),
    Provider(
        "Gemini",
        "gemini",
        "GEMINI_API_KEY",
        "gemini-3.1-flash-lite",
        "aistudio.google.com/apikey",
    ),
    Provider(
        "DeepSeek",
        "deepseek",
        "DEEPSEEK_API_KEY",
        "deepseek-flash",
        "platform.deepseek.com/api_keys",
    ),
    Provider("Local", "ollama", None, "qwen2.5vl:7b", "Runs on this PC with Ollama, no key needed"),
    Provider(
        "ChatGPT plan",
        "chatgpt",
        None,
        "default",
        "Uses your own Codex CLI (codex login), no API key",
    ),
    Provider("Demo", "fake", None, "demo", "A scripted model for a first look: no key, no network"),
)

# Env vars the app can save a key under in its own credential store: the
# providers' keys, then the deciders' and the other backends' (never a value).
KEY_ACCOUNTS: tuple[str, ...] = tuple(
    dict.fromkeys([p.key_account for p in PROVIDERS if p.key_account] + ["TYPESAFE_API_KEY", "DEEPGRAM_API_KEY"])
)

# A second env var name that holds the same vendor's key (config.DEFAULT_KEY_ENVS).
_ENV_ALIASES: dict[str, tuple[str, ...]] = {
    "ANTHROPIC_API_KEY": ("CLAUDE_API_KEY",),
    "GEMINI_API_KEY": ("GOOGLE_API_KEY",),
}

MEMORY_SENT = (
    "Memory is on: your requests also carry a short list of your recent tasks and stated "
    "preferences, kept only on this PC in ~/.freefall."
)
MEMORY_LOCAL = "Memory is on: your recent tasks and stated preferences stay on this PC in ~/.freefall."


def provider_named(name: str) -> Provider | None:
    key = name.strip().lower()
    for p in PROVIDERS:
        if p.name.lower() == key or p.vendor == key:
            return p
    return None


def provider_spec(provider: str, model: str = "") -> str:
    """`OpenRouter` + `google/gemini-3.1-flash-lite` -> `openrouter:google/gemini-3.1-flash-lite`."""
    p = provider_named(provider)
    m = model.strip()
    if p is None:
        spec = provider.strip()
        if ":" in spec:
            vendor, rest = split_spec(spec)
            m = m or rest
        else:
            vendor = spec.lower()
        return f"{vendor}:{m}" if m else vendor
    return f"{p.vendor}:{m or p.default_model}"


def _split(provider: str, model: str | None) -> tuple[str, str | None]:
    """(vendor, model) from a display name (`OpenAI`) or a `vendor:model` spec."""
    m = model.strip() if model else ""
    p = provider_named(provider)
    if p is not None:
        return p.vendor, (m or None)
    spec = provider.strip()
    if ":" in spec:
        vendor, rest = split_spec(spec)
        return vendor.lower(), (m or rest or None)
    return spec.lower(), (m or None)


def provider_company(vendor: str) -> str | None:
    """The company that receives data for a vendor prefix; None = nothing leaves this PC."""
    return {
        "openrouter": "OpenRouter",
        "openai": "OpenAI",
        "openai-realtime": "OpenAI",
        "openai-responses": "OpenAI",
        "realtime": "OpenAI",
        "chatgpt": "OpenAI",  # ChatGPT plan: frames go to OpenAI through the Codex CLI
        "codex": "OpenAI",
        "anthropic": "Anthropic",
        "claude": "Anthropic",
        "gemini": "Google",
        "gemini-live": "Google",
        "gemini-computer-use": "Google",
        "deepseek": "DeepSeek",
        "dashscope": "Alibaba Cloud",
        "qwen": "Alibaba Cloud",
        "qwen-omni": "Alibaba Cloud",
        "deepgram": "Deepgram",
        "vercel": "Vercel",
    }.get(vendor.strip().lower())


def model_company(model: str) -> str | None:
    """The company behind a routed model id (`google/gemini-3.1-flash-lite` on
    OpenRouter -> Google); None when the prefix is unknown."""
    if "/" not in model:
        return None
    prefix = model.split("/", 1)[0].lower()
    return {
        "google": "Google",
        "openai": "OpenAI",
        "anthropic": "Anthropic",
        "meta-llama": "Meta",
        "meta": "Meta",
        "mistralai": "Mistral",
        "mistral": "Mistral",
        "qwen": "Alibaba Cloud",
        "x-ai": "xAI",
        "xai": "xAI",
        "deepseek": "DeepSeek",
        "moonshotai": "Moonshot AI",
        "z-ai": "Zhipu AI",
        "amazon": "Amazon",
        "microsoft": "Microsoft",
        "cohere": "Cohere",
    }.get(prefix)


def planner_name(provider: str, model: str | None = None) -> str | None:
    """The planner's recipient as people read it: "OpenAI", or for a router
    that passes the request on, "OpenRouter (Google model)"."""
    vendor, m = _split(provider, model)
    company = provider_company(vendor)
    if company is None:
        return None
    routed = model_company(m) if m else None
    if routed and routed != company:
        return f"{company} ({routed} model)"
    return company


def is_loopback(host: str) -> bool:
    """True for localhost and loopback addresses, the same rule the brain uses."""
    h = host.strip().lower().strip("[]")
    if h in ("localhost", "::1", "0:0:0:0:0:0:0:1"):
        return True
    parts = h.split(".")
    if len(parts) != 4 or parts[0] != "127":
        return False
    try:
        return all(0 <= int(p) <= 255 for p in parts)
    except ValueError:
        return False


def local_server(base_url: str | None) -> str | None:
    """The Local model's server when it is not on this PC ("the Ollama server
    at gpu-box.lan"); None for the default or a loopback address."""
    from urllib.parse import urlsplit

    raw = (base_url or "").strip()
    if not raw:
        return None
    try:
        host = urlsplit(raw).hostname or ""
    except ValueError:
        host = ""
    if not host:
        return f"the Ollama server at {raw}"
    return None if is_loopback(host) else f"the Ollama server at {host}"


def recipients(
    provider: str,
    model: str | None = None,
    *,
    live_provider: str | None = None,
    openai_key: bool = False,
    local_base_url: str | None = None,
    voice_local: bool = False,
) -> list[str]:
    """Who receives data while Freefall runs: the planner's company (with the
    model's company when a router forwards it), the Local model's server when
    it is not on this PC, the Live model's company (only while Live is on and
    the voice does not stay local), and OpenAI when its key is saved (speech
    and the safety check)."""
    out: list[str] = []

    def add(name: str | None) -> None:
        if name and name not in out:
            out.append(name)

    vendor, _ = _split(provider, model)
    add(planner_name(provider, model))
    if vendor == "ollama":
        add(local_server(local_base_url))
    if not voice_local and live_provider:
        add(provider_company(live_provider.split(":", 1)[0]))
    if openai_key:
        add("OpenAI")
    return out


def list_names(names: Sequence[str]) -> str:
    """ "OpenAI", "OpenAI and Google", "OpenRouter, Google and OpenAI"."""
    names = list(names)
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def first_run_text(recips: Sequence[str], voice_local: bool = False, memory_on: bool = False) -> str:
    """The first-run disclosure, shown once before anything is sent."""
    if not recips:
        base = (
            "Freefall reads your screen, your voice and the text of the app you are using on this PC only, "
            "while it is running."
        )
    elif voice_local:
        base = (
            "Freefall sends your screen and the text of the app you are using to "
            f"{list_names(recips)}, while it is running. Your voice stays on this PC."
        )
    else:
        base = (
            "Freefall sends your screen, your voice and the text of the app you are using to "
            f"{list_names(recips)}, while it is running."
        )
    return base + (" " + (MEMORY_SENT if recips else MEMORY_LOCAL) if memory_on else "")


def new_recipients_line(new: Sequence[str]) -> str | None:
    """The extra line when the disclosure is shown again: who is new."""
    return None if not new else f"New since you last agreed: {list_names(new)}."


@dataclass(frozen=True)
class Consent:
    """Who the user agreed to: the company names in the disclosure they
    accepted (None before the first acceptance). Turning Live on or switching
    the model can add a company; nothing goes to it until the user accepts a
    disclosure that names it."""

    accepted: frozenset[str] | None = None

    def unaccepted(self, recips: Sequence[str]) -> list[str]:
        have = self.accepted or frozenset()
        return [r for r in recips if r not in have]

    def covers(self, recips: Sequence[str]) -> bool:
        return self.accepted is not None and not self.unaccepted(recips)

    def accept(self, recips: Sequence[str]) -> "Consent":
        return Consent(frozenset(self.accepted or ()) | frozenset(recips))

    @classmethod
    def parse(cls, text: str | None) -> "Consent":
        """From the app's settings: None = never accepted; "" = accepted with
        nobody; "OpenAI,Google" = those companies."""
        if text is None:
            return cls()
        return cls(frozenset(n.strip() for n in text.split(",") if n.strip()))

    def stored(self) -> str | None:
        """The settings form: sorted names, or None before the first acceptance."""
        if self.accepted is None:
            return None
        return ",".join(sorted(self.accepted))


@dataclass(frozen=True)
class Decider:
    name: str  # shown in the picker
    spec: str  # brain spec
    key_account: str | None  # env var name the key comes from (None = no key)
    note: str


def decider_options(provider: str, model: str | None = None) -> tuple[Decider, ...]:
    """The safety checker choices for the selected model. `structured:` asks the
    selected provider to answer with a risk score, so it needs that provider's
    key; the offline `local` checker needs no key at all."""
    vendor, _ = _split(provider, model)
    p = provider_named(vendor)
    opts = [
        Decider(
            "Local (offline)",
            "local",
            None,
            "Runs on this PC. No key, no network. Catches clear risks only.",
        )
    ]
    if p is not None and p.key_account and vendor not in ("fake", "ollama", "chatgpt"):
        opts.append(
            Decider(
                f"Structured with {p.name}",
                f"structured:{provider_spec(provider, model or '')}",
                p.key_account,
                f"Asks the {p.name} model you picked to answer with a risk score. Uses your {p.name} key.",
            )
        )
    opts += [
        Decider(
            "OpenAI Decisions",
            "openai:gpt-6-luna",
            "OPENAI_API_KEY",
            "A small OpenAI model checks each action before it runs.",
        ),
        Decider(
            "Jev through OpenRouter",
            "jev:openrouter:typesafe/jev-1.14",
            "OPENROUTER_API_KEY",
            "TypeSafe's Jev model, billed through OpenRouter.",
        ),
        Decider(
            "Jev (TypeSafe)",
            "jev",
            "TYPESAFE_API_KEY",
            "TypeSafe's Jev directly.",
        ),
    ]
    return tuple(opts)


def decider_key(spec: str) -> str | None:
    """The env var name a decider spec needs, or None when it needs no key."""
    vendor, rest = split_spec(spec)
    vendor = vendor.lower()
    if vendor in ("local", "heuristic", "none", "fake"):
        return None
    if vendor == "structured":
        inner, _ = split_spec(rest)
        p = provider_named(inner)
        return p.key_account if p is not None else None
    if vendor in ("jev", "typesafe"):
        return "OPENROUTER_API_KEY" if rest.startswith("openrouter:") else "TYPESAFE_API_KEY"
    if vendor in ("openai", "openai-decisions", "decisions", "openai-responses"):
        return "OPENAI_API_KEY"
    if vendor in ("anthropic", "claude"):
        return "ANTHROPIC_API_KEY"
    if vendor in ("gemini", "google", "gemini-live", "gemini-computer-use"):
        return "GEMINI_API_KEY"
    return None


def key_status(
    saved: Iterable[str] = (),
    env: Mapping[str, str] | None = None,
) -> dict[str, list[str]]:
    """Which key accounts Freefall can reach, by name only (never a value):
    "saved" (the app's credential store) first, then "environment", else
    "missing". A key in the app's store takes precedence over the environment."""
    env = os.environ if env is None else env
    have_saved = {k.strip().upper() for k in saved}
    out: dict[str, list[str]] = {"saved": [], "environment": [], "missing": []}
    for account in KEY_ACCOUNTS:
        names = (account, *_ENV_ALIASES.get(account, ()))
        if account in have_saved:
            out["saved"].append(account)
        elif any(env.get(n) for n in names):
            out["environment"].append(account)
        else:
            out["missing"].append(account)
    return out


def _microphone_value() -> str | None:
    """Windows' desktop-app microphone setting for this user: "Deny" blocks
    desktop apps (Settings > Privacy & security > Microphone > Let desktop
    apps access your microphone). None when it was never set or cannot be
    read, which allows them."""
    try:
        import winreg
    except ImportError:
        return None
    for path in (
        r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged",
        r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone",
    ):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                value, _ = winreg.QueryValueEx(key, "Value")
                return str(value)
        except OSError:
            continue
    return None


def microphone_permission(value: str | None = None, *, platform: str | None = None) -> dict[str, str]:
    """The Permissions page's Microphone row: Windows has no microphone
    prompt; only an explicit "Deny" in its privacy settings blocks desktop
    apps. The value is the registry's "Value" (None reads it on Windows)."""
    plat = sys.platform if platform is None else platform
    blocked = False
    if plat == "win32":
        v = _microphone_value() if value is None else value
        blocked = v == "Deny"
    if blocked:
        return {
            "name": "Microphone",
            "status": "blocked",
            "note": "Turn on Let desktop apps access your microphone in Settings > Privacy & security > Microphone.",
        }
    return {
        "name": "Microphone",
        "status": "ok",
        "note": "Windows has no permission prompt for the microphone; Freefall opens it only while you hold the talk key.",
    }


def permissions() -> list[dict[str, str]]:
    """The Permissions page: screen capture, input injection and the
    microphone on this PC. Windows has no permission prompt for capture;
    input into elevated windows needs Freefall run as administrator."""
    elevated = False
    if sys.platform == "win32":
        try:
            import ctypes

            elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            elevated = False
    return [
        {
            "name": "Screen capture",
            "status": "ok",
            "note": "Windows captures the screen without a permission prompt.",
        },
        {
            "name": "Input injection",
            "status": "ok" if elevated else "limited",
            "note": "Live input works."
            if elevated
            else "A window opened as administrator needs Freefall run as administrator.",
        },
        microphone_permission(),
    ]


def mcp_report(
    tunnel_url: str = "",
    tunnel_token: str = "",
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    find=None,
) -> dict:
    """The MCP tunnel agents (FreeMilk, Hark Pro): whether a trusted
    `cloudflared` is there, and what the tunnel address and token check says.
    The token value is never part of the answer."""
    from . import accounts

    env_map = None if env is None else dict(env)
    found = (find or accounts.cloudflared)(env_map, home)
    url = tunnel_url.strip()
    token = tunnel_token.strip()
    if not url and not token:
        issue = None
    elif not url:
        issue = "The tunnel address is missing."
    elif not token:
        issue = "The tunnel token is missing."
    else:
        issue = accounts.tunnel_issue(url, token)
    return {
        "cloudflared": found,
        "agents": [
            {"id": a.id, "name": a.name, "how": a.how, "tunnel_found": bool(found)} for a in accounts.MCP_AGENTS
        ],
        "issue": issue,
    }


def report(
    *,
    provider: str | None = None,
    model: str | None = None,
    decider: str | None = None,
    stt: str | None = None,
    voice: bool = False,
    saved: Iterable[str] = (),
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    detect=None,
    find=None,
    tunnel_url: str = "",
    tunnel_token: str = "",
    live_provider: str | None = None,
    voice_local: bool = False,
    memory_on: bool = False,
    consent: Consent | None = None,
) -> dict:
    """Everything `freefall setup --json` prints: the pickers, the selected
    model and decider, which key accounts exist (names only), signed-in agent
    CLIs (categories only), the MCP tunnel, and the disclosure with what the
    user already agreed to. `detect` and `find` are replaced in tests."""
    from . import accounts

    env_map = os.environ if env is None else env
    name = (provider or "OpenRouter").strip() or "OpenRouter"
    p = provider_named(name)
    spec = provider_spec(name, model or "")
    keys = key_status(saved, env_map)
    have = set(keys["saved"]) | set(keys["environment"])
    provider_key = p.key_account if p is not None else None
    options = decider_options(name, model)
    chosen_decider = (decider or "").strip() or "local"
    chosen_stt = (stt or "").strip()
    needs_key = provider_key is not None and provider_key not in have
    d_key = decider_key(chosen_decider)
    # Only a key saved in the app's own store is named as a recipient (as the
    # macOS app and the Windows tray count it); an environment variable is
    # not something the user saved in Freefall.
    recips = recipients(
        name,
        model,
        live_provider=live_provider,
        openai_key="OPENAI_API_KEY" in keys["saved"],
        local_base_url=env_map.get("FREEFALL_OLLAMA_BASE_URL"),
        voice_local=voice_local,
    )
    consent = consent or Consent()
    found = (detect or accounts.detect)(env=None if env is None else dict(env), home=home)
    missing = consent.unaccepted(recips)
    return {
        "providers": [
            {
                "name": q.name,
                "vendor": q.vendor,
                "key": q.key_account,
                "model": q.default_model,
                "hint": q.key_hint,
                "needs_key": q.key_account is not None,
            }
            for q in PROVIDERS
        ],
        "deciders": [{"name": d.name, "spec": d.spec, "key": d.key_account, "note": d.note} for d in options],
        "selected": {
            "provider": p.name if p is not None else name,
            "spec": spec,
            "model": (model or "").strip() or (p.default_model if p is not None else ""),
            "decider": chosen_decider,
            "decider_name": next((d.name for d in options if d.spec == chosen_decider), chosen_decider),
            "stt": chosen_stt,
            "voice": bool(voice),
            "needs_key": needs_key,
            "key": provider_key,
            "decider_needs_key": d_key is not None and d_key not in have,
            "decider_key": d_key,
        },
        "keys": keys,
        "agents": found,
        "permissions": permissions(),
        "mcp": mcp_report(tunnel_url, tunnel_token, env=env, home=home, find=find),
        "disclosure": {
            "recipients": recips,
            "text": first_run_text(recips, voice_local, memory_on),
            "accepted": sorted(consent.accepted) if consent.accepted is not None else None,
            "unaccepted": missing,
            "new_line": new_recipients_line(missing),
        },
    }
