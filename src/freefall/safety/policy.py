"""Action-level safety policy: per-app and per-domain allow/deny and rates.

A local policy file (JSON, at `safety_policy` or `<data_dir>/safety-policy.json`)
names capabilities an app (by name or bundle id) or a web page domain may use:

    {
      "version": 1,
      "default": "allow" | "ask" | "deny",
      "apps": {
        "FixtureApp": {"allow": ["click", "type"], "deny": ["delete"],
                        "rate": {"per_minute": 20, "per_action": {"send": 3}}}
      },
      "domains": {"example.com": {"deny": ["pay"]}, "*.bank.example": {"allow": ["click"]}},
      "rate": {"per_minute": 60}
    }

Capabilities are action tags: click, type, key, hold, release, scroll, drag,
move, open, copy, draw, focus and the risky purposes send, delete, pay,
credential. A command carries its base capability plus every risky purpose it
matches. Deny wins; a non-empty allow list means every tagged capability must
be listed (so `allow: ["click"]` allows an ordinary click but not a send).
`rate` is a sliding one-minute window: per_minute and per_action caps. A
malformed or unknown policy fails closed: every acting line is denied until
it is fixed. An absent policy file leaves the built-in gates in charge.
"""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

MAX_POLICY_BYTES = 256 * 1024
KNOWN_CAPABILITIES = frozenset(
    {
        "click",
        "type",
        "key",
        "hold",
        "release",
        "scroll",
        "drag",
        "move",
        "open",
        "copy",
        "draw",
        "focus",
        "wait",
        "read",
        "send",
        "delete",
        "pay",
        "credential",
        "insert",
    }
)
RISKY = frozenset({"send", "delete", "pay", "credential"})
DEFAULTS = frozenset({"allow", "ask", "deny"})
RULE_KEYS = frozenset({"allow", "deny", "confirm", "rate", "per_minute", "per_action"})
TOP_KEYS = frozenset({"version", "default", "apps", "domains", "rate", "per_minute", "per_action"})
RATE_KEYS = frozenset({"per_minute", "per_action"})
WINDOW_S = 60.0
MAX_KEYS = 256
MAX_NAMES = 512


class PolicyError(ValueError):
    """A policy file that cannot be read, parsed or trusted."""


@dataclass
class Rule:
    allow: frozenset[str] = frozenset()
    deny: frozenset[str] = frozenset()
    confirm: frozenset[str] = frozenset()
    per_minute: int | None = None
    per_action: dict[str, int] = field(default_factory=dict)


@dataclass
class PolicyDecision:
    action: str  # allow | confirm | deny
    reason: str = ""
    rule: str = ""  # apps:<name>, domains:<name>, rate, default

    @property
    def denied(self) -> bool:
        return self.action == "deny"


def _caps(value: object, where: str) -> frozenset[str]:
    if not isinstance(value, list) or len(value) > len(KNOWN_CAPABILITIES):
        raise PolicyError(f"{where} must be a list of capabilities")
    out: set[str] = set()
    for v in value:
        if not isinstance(v, str) or v.strip().lower() not in KNOWN_CAPABILITIES:
            raise PolicyError(f"{where} names an unknown capability: {v!r}")
        out.add(v.strip().lower())
    return frozenset(out)


def _rate(value: object, where: str) -> tuple[int | None, dict[str, int]]:
    if not isinstance(value, dict) or set(value) - RATE_KEYS:
        raise PolicyError(f"{where} has unknown keys")
    per_minute = None
    per_action: dict[str, int] = {}
    if "per_minute" in value:
        n = value["per_minute"]
        if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > 100000:
            raise PolicyError(f"{where}.per_minute must be a positive integer")
        per_minute = n
    if "per_action" in value:
        pa = value["per_action"]
        if not isinstance(pa, dict) or len(pa) > len(KNOWN_CAPABILITIES):
            raise PolicyError(f"{where}.per_action must be a table of capabilities")
        for k, n in pa.items():
            if not isinstance(k, str) or k.strip().lower() not in KNOWN_CAPABILITIES:
                raise PolicyError(f"{where}.per_action names an unknown capability: {k!r}")
            if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > 100000:
                raise PolicyError(f"{where}.per_action[{k!r}] must be a positive integer")
            per_action[k.strip().lower()] = n
    return per_minute, per_action


def _rule(value: object, where: str) -> Rule:
    if not isinstance(value, dict) or set(value) - RULE_KEYS:
        raise PolicyError(f"{where} has unknown keys")
    rule = Rule(
        allow=_caps(value.get("allow", []), f"{where}.allow"),
        deny=_caps(value.get("deny", []), f"{where}.deny"),
        confirm=_caps(value.get("confirm", []), f"{where}.confirm"),
    )
    if "per_minute" in value:
        n = value["per_minute"]
        if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > 100000:
            raise PolicyError(f"{where}.per_minute must be a positive integer")
        rule.per_minute = n
    if "per_action" in value:
        pa = value["per_action"]
        if not isinstance(pa, dict) or len(pa) > len(KNOWN_CAPABILITIES):
            raise PolicyError(f"{where}.per_action must be a table of capabilities")
        for k, n in pa.items():
            if not isinstance(k, str) or k.strip().lower() not in KNOWN_CAPABILITIES:
                raise PolicyError(f"{where}.per_action names an unknown capability: {k!r}")
            if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > 100000:
                raise PolicyError(f"{where}.per_action[{k!r}] must be a positive integer")
            rule.per_action[k.strip().lower()] = n
    if "rate" in value:
        pm, pa = _rate(value["rate"], f"{where}.rate")
        if pm is not None:
            rule.per_minute = pm
        rule.per_action.update(pa)
    return rule


def _table(value: object, where: str, *, domain: bool = False) -> dict[str, Rule]:
    if not isinstance(value, dict) or len(value) > MAX_NAMES:
        raise PolicyError(f"{where} must be a table")
    out: dict[str, Rule] = {}
    for name, raw in value.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 256 or not name.isprintable():
            raise PolicyError(f"{where} has an invalid name")
        key = name.strip().lower()
        if key in out:
            raise PolicyError(f"{where} names {name!r} twice")
        out[key] = _rule(raw, f"{where}.{name}")
    return out


def _match_domain(url: str | None, domains: dict[str, Rule]) -> tuple[str, Rule] | None:
    if not url or not domains:
        return None
    try:
        host = (urlsplit(url).hostname or "").strip().strip(".").lower()
    except ValueError:
        return None
    if not host:
        return None
    for pattern, rule in domains.items():
        if pattern.startswith("*."):
            base = pattern[2:]
            if base and host.endswith("." + base):
                return pattern, rule
        elif host == pattern:
            return pattern, rule
    return None


def _match_app(candidates: tuple[str | None, ...], apps: dict[str, Rule]) -> tuple[str, Rule] | None:
    if not apps:
        return None
    normalized: list[str] = []
    for c in candidates:
        if not isinstance(c, str) or not c.strip():
            continue
        key = c.strip().lower()
        for suffix in (".app", ".exe"):
            key = key.removesuffix(suffix)
        normalized.append(key.strip())
    if not normalized:
        return None
    for name, rule in apps.items():
        key = name
        for suffix in (".app", ".exe"):
            key = key.removesuffix(suffix)
        if key in normalized:
            return name, rule
    return None


def app_candidates(*values: str | None) -> tuple[str | None, ...]:
    """The app identifiers a policy may name: bundle id, app name, target."""
    seen: list[str | None] = []
    for v in values:
        if isinstance(v, str) and v.strip():
            for part in (v, v.rsplit(".", 1)[-1]):
                if part not in seen:
                    seen.append(part)
    return tuple(seen)


class ActionPolicy:
    def __init__(
        self,
        *,
        default: str = "allow",
        apps: dict[str, Rule] | None = None,
        domains: dict[str, Rule] | None = None,
        per_minute: int | None = None,
        per_action: dict[str, int] | None = None,
        error: str | None = None,
        path: str = "",
    ):
        self.default = default
        self.apps = apps or {}
        self.domains = domains or {}
        self.per_minute = per_minute
        self.per_action = per_action or {}
        self.error = error
        self.path = path
        self._events: deque[tuple[float, frozenset[str], frozenset[str]]] = deque()

    @property
    def active(self) -> bool:
        return self.error is not None or bool(
            self.apps or self.domains or self.per_minute or self.per_action or self.default != "allow"
        )

    @classmethod
    def absent(cls) -> ActionPolicy:
        return cls()

    @classmethod
    def fail_closed(cls, error: str, path: str = "") -> ActionPolicy:
        return cls(default="deny", error=error, path=path)

    @classmethod
    def parse(cls, data: object, path: str = "") -> ActionPolicy:
        if not isinstance(data, dict) or set(data) - TOP_KEYS:
            raise PolicyError("safety policy has unknown or malformed top-level keys")
        version = data.get("version", 1)
        if version != 1 or isinstance(version, bool):
            raise PolicyError("safety policy version must be 1")
        default = data.get("default", "ask")
        if not isinstance(default, str) or default not in DEFAULTS:
            raise PolicyError("safety policy default must be allow, ask or deny")
        apps = _table(data.get("apps", {}), "apps")
        domains = _table(data.get("domains", {}), "domains", domain=True)
        if len(apps) > MAX_KEYS or len(domains) > MAX_KEYS:
            raise PolicyError("safety policy has too many rules")
        per_minute = None
        per_action: dict[str, int] = {}
        if "per_minute" in data:
            n = data["per_minute"]
            if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > 100000:
                raise PolicyError("per_minute must be a positive integer")
            per_minute = n
        if "per_action" in data:
            pa = data["per_action"]
            if not isinstance(pa, dict) or len(pa) > len(KNOWN_CAPABILITIES):
                raise PolicyError("per_action must be a table of capabilities")
            for k, n in pa.items():
                if not isinstance(k, str) or k.strip().lower() not in KNOWN_CAPABILITIES:
                    raise PolicyError(f"per_action names an unknown capability: {k!r}")
                if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > 100000:
                    raise PolicyError(f"per_action[{k!r}] must be a positive integer")
                per_action[k.strip().lower()] = n
        if "rate" in data:
            pm, pa = _rate(data["rate"], "rate")
            if pm is not None:
                per_minute = pm
            per_action.update(pa)
        return cls(
            default=default,
            apps=apps,
            domains=domains,
            per_minute=per_minute,
            per_action=per_action,
            path=path,
        )

    @classmethod
    def load(cls, path: str | Path) -> ActionPolicy:
        p = Path(path).expanduser()
        try:
            raw = p.read_bytes()
            if len(raw) > MAX_POLICY_BYTES:
                raise PolicyError(f"safety policy is larger than {MAX_POLICY_BYTES} bytes")
            data = json.loads(raw.decode("utf-8-sig"))
            return cls.parse(data, str(p))
        except PolicyError as exc:
            return cls.fail_closed(str(exc), str(p))
        except Exception as exc:
            return cls.fail_closed(f"safety policy cannot be read: {type(exc).__name__}: {exc}", str(p))

    def _rule_decision(self, rule: Rule, caps: frozenset[str], label: str) -> PolicyDecision | None:
        hit = caps & rule.deny
        if hit:
            return PolicyDecision("deny", f"{label} denies {', '.join(sorted(hit))}", label)
        hit = caps & rule.confirm
        if hit:
            return PolicyDecision("confirm", f"{label} asks before {', '.join(sorted(hit))}", label)
        if rule.allow:
            missing = caps - rule.allow
            if missing or not caps:
                why = ", ".join(sorted(missing)) if missing else "no capability"
                return PolicyDecision("deny", f"{label} does not allow {why}", label)
        return None

    def check(
        self,
        caps: frozenset[str] | set[str],
        *,
        apps: tuple[str | None, ...] = (),
        url: str | None = None,
        now: float | None = None,
    ) -> PolicyDecision:
        """Decide one action and count it against the rate limits when it is
        not denied. Unknown or malformed policy fails closed."""
        caps = frozenset(c for c in caps if c in KNOWN_CAPABILITIES)
        if not caps:
            caps = frozenset({"read"})
        if self.error is not None:
            return PolicyDecision("deny", f"unknown safety policy: {self.error}", "policy")
        now = time.monotonic() if now is None else now
        app_hit = _match_app(apps, self.apps)
        dom_hit = _match_domain(url, self.domains)
        decisions: list[PolicyDecision] = []
        for hit, kind in ((app_hit, "app"), (dom_hit, "domain")):
            if hit is None:
                continue
            name, rule = hit
            d = self._rule_decision(rule, caps, f"{kind} {name}")
            if d is not None and d.action == "deny":
                return d
            if d is not None:
                decisions.append(d)
        # Rate limits: every matching rule plus the global limits.
        limits: list[tuple[str, Rule]] = []
        if app_hit:
            limits.append((f"app:{app_hit[0]}", app_hit[1]))
        if dom_hit:
            limits.append((f"domain:{dom_hit[0]}", dom_hit[1]))
        cutoff = now - WINDOW_S
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()
        for scope, rule in limits:
            if rule.per_minute is not None:
                used = sum(1 for t, _c, scopes in self._events if t >= cutoff and scope in scopes)
                if used >= rule.per_minute:
                    show = scope.replace(":", " ", 1)
                    return PolicyDecision("deny", f"rate limit: {show} allows {rule.per_minute} per minute", "rate")
            for cap, n in rule.per_action.items():
                if cap in caps:
                    used = sum(1 for t, c, scopes in self._events if t >= cutoff and cap in c and scope in scopes)
                    if used >= n:
                        show = scope.replace(":", " ", 1)
                        return PolicyDecision("deny", f"rate limit: {show} allows {n} {cap} per minute", "rate")
        if self.per_minute is not None:
            used = sum(1 for t, *_ in self._events if t >= cutoff)
            if used >= self.per_minute:
                return PolicyDecision("deny", f"rate limit: allows {self.per_minute} actions per minute", "rate")
        for cap, n in self.per_action.items():
            if cap in caps:
                used = sum(1 for t, c, *_ in self._events if t >= cutoff and cap in c)
                if used >= n:
                    return PolicyDecision("deny", f"rate limit: allows {n} {cap} per minute", "rate")
        # Record the attempt with the scopes it counted against.
        scopes = frozenset([f"app:{app_hit[0]}"] if app_hit else []) | frozenset(
            [f"domain:{dom_hit[0]}"] if dom_hit else []
        )
        self._events.append((now, caps, scopes))
        if decisions:
            return decisions[0]
        if self.default == "deny":
            return PolicyDecision("deny", "not allowed by the safety policy", "default")
        if self.default == "ask":
            return PolicyDecision("confirm", "the safety policy asks first", "default")
        return PolicyDecision("allow", "", "default")
