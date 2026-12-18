"""Named custom providers: [providers.NAME] in the user config.

A custom provider binds a built-in adapter to the user's own base URL and key
env var, so `NAME:model` runs that model through it with no code change:

```toml
[providers.mygw]
adapter = "openai-compatible"
base_url = "https://gateway.example.com/v1"
key = "MY_GATEWAY_KEY"
```

`freefall run --provider mygw:any-model` reads MY_GATEWAY_KEY and sends every
request to that URL. The name never shadows a built-in vendor (checked at
config load, config.BUILTIN_VENDORS), and a working-directory config may not
define one: a cloned repo must not reroute frames and keys to its own server.
"""

from __future__ import annotations

from ..config import Config, ConfigError, check_base_url

# Adapters a [providers.NAME] table may name: the ones that speak OpenAI Chat
# Completions and take the key and URL as arguments. A custom provider is
# always self-hosted for egress (safety/egress.is_local): local only when its
# base URL is loopback.
ADAPTERS = frozenset({"openai-compatible", "ollama", "lmstudio", "vllm"})


def create_custom(name: str, model: str, config: Config):
    """The provider `NAME:model` names, or None when NAME is not a custom one."""
    row = config.providers.get(name)
    if row is None:
        return None
    if not model:
        raise ConfigError(f"provider spec {name}: needs a model, e.g. {name}:<model>")
    adapter = row.get("adapter", "")
    if adapter not in ADAPTERS:
        raise ConfigError(
            f"provider {name!r} has adapter {adapter!r}, which custom providers do not support; "
            f"known adapters: {', '.join(sorted(ADAPTERS))}"
        )
    base_url = row.get("base_url", "")
    if not base_url:
        raise ConfigError(f"provider {name!r} has no base_url in the config")
    # The URL is where the key and the frames go: same check as the built-ins.
    check_base_url(f"provider {name!r}", base_url)
    from .openai_compatible import OpenAICompatibleProvider

    return OpenAICompatibleProvider(
        model,
        config.api_key(name),  # the table's `key` env var, registered by _apply
        base_url,
        vendor=name,
        think_off=False,
        reasoning_effort=config.reasoning_effort,
    )
