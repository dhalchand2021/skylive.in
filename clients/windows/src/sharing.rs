//! Models and sharing: the pickers, who receives data, and what the user
//! agreed to. OS-neutral, so the rules are tested on any OS; it mirrors
//! `src/freefall/setup.py` and the macOS `Disclosure.swift`.
//!
//! Nothing here sends a request or prints a key: the app keeps keys in the
//! Windows Credential Manager (`credentials`) and hands them only to the
//! brain the app starts, in its environment.

use std::collections::BTreeSet;

/// A model Freefall offers, with the env var name its key is saved under
/// (never the key) and the model used when the user leaves the id empty.
pub struct Provider {
    pub name: &'static str,
    pub vendor: &'static str,
    pub key_account: Option<&'static str>,
    pub default_model: &'static str,
    pub key_hint: &'static str,
}

pub const PROVIDERS: &[Provider] = &[
    Provider {
        name: "OpenRouter",
        vendor: "openrouter",
        key_account: Some("OPENROUTER_API_KEY"),
        default_model: "google/gemini-3.1-flash-lite",
        key_hint: "One key for many models: openrouter.ai/keys",
    },
    Provider {
        name: "OpenAI",
        vendor: "openai",
        key_account: Some("OPENAI_API_KEY"),
        default_model: "gpt-6-luna",
        key_hint: "platform.openai.com/api-keys",
    },
    Provider {
        name: "Anthropic",
        vendor: "anthropic",
        key_account: Some("ANTHROPIC_API_KEY"),
        default_model: "claude-haiku-5-5",
        key_hint: "console.anthropic.com/settings/keys",
    },
    Provider {
        name: "Gemini",
        vendor: "gemini",
        key_account: Some("GEMINI_API_KEY"),
        default_model: "gemini-3.1-flash-lite",
        key_hint: "aistudio.google.com/apikey",
    },
    Provider {
        name: "DeepSeek",
        vendor: "deepseek",
        key_account: Some("DEEPSEEK_API_KEY"),
        default_model: "deepseek-flash",
        key_hint: "platform.deepseek.com/api_keys",
    },
    Provider {
        name: "Local",
        vendor: "ollama",
        key_account: None,
        default_model: "qwen2.5vl:7b",
        key_hint: "Runs on this PC with Ollama, no key needed",
    },
    Provider {
        name: "ChatGPT plan",
        vendor: "chatgpt",
        key_account: None,
        default_model: "default",
        key_hint: "Uses your own Codex CLI (codex login), no API key",
    },
    Provider {
        name: "Demo",
        vendor: "fake",
        key_account: None,
        default_model: "demo",
        key_hint: "A scripted model for a first look: no key, no network",
    },
];

/// The env var names the app can save a key under, in the order the setup
/// page lists them: the providers' keys, then the deciders' and backends'.
pub const KEY_ACCOUNTS: &[&str] = &[
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "DEEPSEEK_API_KEY",
    "TYPESAFE_API_KEY",
    "DEEPGRAM_API_KEY",
];

/// The env var name of the MCP tunnel token: a secret like a key, kept in
/// the Windows Credential Manager, never in settings.ini or arguments.
pub const TUNNEL_ACCOUNT: &str = "FREEFALL_TUNNEL_TOKEN";

const MEMORY_SENT: &str = "Memory is on: your requests also carry a short list of your recent tasks and stated \
preferences, kept only on this PC in ~/.freefall.";
const MEMORY_LOCAL: &str = "Memory is on: your recent tasks and stated preferences stay on this PC in ~/.freefall.";

pub fn provider_named(name: &str) -> Option<&'static Provider> {
    let key = name.trim().to_ascii_lowercase();
    PROVIDERS
        .iter()
        .find(|p| p.name.to_ascii_lowercase() == key || p.vendor == key)
}

pub fn split_spec(spec: &str) -> (&str, &str) {
    match spec.split_once(':') {
        Some((vendor, rest)) => (vendor.trim(), rest.trim()),
        None => (spec.trim(), ""),
    }
}

/// `OpenRouter` + `google/gemini-3.1-flash-lite` -> `openrouter:google/gemini-3.1-flash-lite`.
pub fn provider_spec(provider: &str, model: &str) -> String {
    let m = model.trim();
    match provider_named(provider) {
        Some(p) => format!("{}:{}", p.vendor, if m.is_empty() { p.default_model } else { m }),
        None => {
            let spec = provider.trim();
            if let Some((vendor, rest)) = spec.split_once(':') {
                let model = if m.is_empty() { rest.trim() } else { m };
                format!("{}:{model}", vendor.trim())
            } else if m.is_empty() {
                spec.to_ascii_lowercase()
            } else {
                format!("{}:{m}", spec.to_ascii_lowercase())
            }
        }
    }
}

/// (vendor, model) from a display name (`OpenAI`) or a `vendor:model` spec.
fn split(provider: &str, model: Option<&str>) -> (String, Option<String>) {
    let m = model.map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
    if let Some(p) = provider_named(provider) {
        return (p.vendor.to_string(), m);
    }
    let spec = provider.trim();
    match spec.split_once(':') {
        Some((vendor, rest)) => {
            let model = m.or_else(|| Some(rest.trim()).filter(|s| !s.is_empty()).map(str::to_string));
            (vendor.trim().to_ascii_lowercase(), model)
        }
        None => (spec.to_ascii_lowercase(), m),
    }
}

/// The company that receives data for a vendor prefix; None = nothing leaves this PC.
pub fn provider_company(vendor: &str) -> Option<&'static str> {
    match vendor.trim().to_ascii_lowercase().as_str() {
        "openrouter" => Some("OpenRouter"),
        "openai" | "openai-realtime" | "openai-responses" | "realtime" | "chatgpt" | "codex" => Some("OpenAI"),
        "anthropic" | "claude" => Some("Anthropic"),
        "gemini" | "gemini-live" | "gemini-computer-use" => Some("Google"),
        "deepseek" => Some("DeepSeek"),
        "dashscope" | "qwen" | "qwen-omni" => Some("Alibaba Cloud"),
        "deepgram" => Some("Deepgram"),
        "vercel" => Some("Vercel"),
        _ => None,
    }
}

/// The company behind a routed model id (`google/gemini-3.1-flash-lite` on
/// OpenRouter -> Google); None when the prefix is unknown.
pub fn model_company(model: &str) -> Option<&'static str> {
    let (prefix, _) = model.split_once('/')?;
    match prefix.trim().to_ascii_lowercase().as_str() {
        "google" => Some("Google"),
        "openai" => Some("OpenAI"),
        "anthropic" => Some("Anthropic"),
        "meta-llama" | "meta" => Some("Meta"),
        "mistralai" | "mistral" => Some("Mistral"),
        "qwen" => Some("Alibaba Cloud"),
        "x-ai" | "xai" => Some("xAI"),
        "deepseek" => Some("DeepSeek"),
        "moonshotai" => Some("Moonshot AI"),
        "z-ai" => Some("Zhipu AI"),
        "amazon" => Some("Amazon"),
        "microsoft" => Some("Microsoft"),
        "cohere" => Some("Cohere"),
        _ => None,
    }
}

/// The planner's recipient as people read it: "OpenAI", or for a router
/// that passes the request on, "OpenRouter (Google model)".
pub fn planner_name(provider: &str, model: Option<&str>) -> Option<String> {
    let (vendor, m) = split(provider, model);
    let company = provider_company(&vendor)?;
    let routed = m.as_deref().and_then(model_company);
    match routed {
        Some(r) if r != company => Some(format!("{company} ({r} model)")),
        _ => Some(company.to_string()),
    }
}

/// True for localhost and loopback addresses (127.0.0.0/8, ::1).
pub fn is_loopback(host: &str) -> bool {
    let h = host.trim().trim_matches(['[', ']']).to_ascii_lowercase();
    if h == "localhost" || h == "::1" || h == "0:0:0:0:0:0:0:1" {
        return true;
    }
    let parts: Vec<&str> = h.split('.').collect();
    parts.len() == 4 && parts[0] == "127" && parts.iter().all(|p| p.parse::<u8>().is_ok())
}

/// The Local model's server when it is not on this PC ("the Ollama server at
/// gpu-box.lan"); None for the default or a loopback address.
pub fn local_server(base_url: Option<&str>) -> Option<String> {
    let raw = base_url?.trim();
    if raw.is_empty() {
        return None;
    }
    let host = host_of(raw.split_once("://").map(|(_, rest)| rest).unwrap_or(raw));
    if host.is_empty() {
        return Some(format!("the Ollama server at {raw}"));
    }
    if is_loopback(host) {
        None
    } else {
        Some(format!("the Ollama server at {host}"))
    }
}

fn host_of(authority: &str) -> &str {
    let authority = authority.split(['/', '?', '#']).next().unwrap_or("");
    if let Some(rest) = authority.strip_prefix('[') {
        return rest.split(']').next().unwrap_or("");
    }
    authority.split(':').next().unwrap_or("")
}

/// Who receives data while Freefall runs: the planner's company (with the
/// model's company when a router forwards it), the Local model's server when
/// it is not on this PC, the Live model's company (only while Live is on and
/// the voice does not stay local), and OpenAI when its key is saved (speech
/// to text and the safety check).
pub fn recipients(
    provider: &str,
    model: Option<&str>,
    live_provider: Option<&str>,
    openai_key: bool,
    local_base_url: Option<&str>,
    voice_local: bool,
) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut add = |name: Option<String>| {
        if let Some(n) = name
            && !out.contains(&n)
        {
            out.push(n);
        }
    };
    let (vendor, _) = split(provider, model);
    add(planner_name(provider, model));
    if vendor == "ollama" {
        add(local_server(local_base_url));
    }
    if !voice_local && let Some(live) = live_provider {
        add(provider_company(split_spec(live).0).map(str::to_string));
    }
    if openai_key {
        add(Some("OpenAI".to_string()));
    }
    out
}

/// "OpenAI", "OpenAI and Google", "OpenRouter, Google and OpenAI".
pub fn list_names(names: &[String]) -> String {
    match names.len() {
        0 => String::new(),
        1 => names[0].clone(),
        _ => format!("{} and {}", names[..names.len() - 1].join(", "), names[names.len() - 1]),
    }
}

/// The disclosure in plain words, shown once before anything is sent.
pub fn disclosure_text(recips: &[String], voice_local: bool, memory_on: bool) -> String {
    let base = if recips.is_empty() {
        "Freefall reads your screen, your voice and the text of the app you are using on this PC only, \
while it is running."
            .to_string()
    } else if voice_local {
        format!(
            "Freefall sends your screen and the text of the app you are using to {}, while it is running. \
Your voice stays on this PC.",
            list_names(recips)
        )
    } else {
        format!(
            "Freefall sends your screen, your voice and the text of the app you are using to {}, while it is running.",
            list_names(recips)
        )
    };
    if !memory_on {
        return base;
    }
    format!("{base} {}", if recips.is_empty() { MEMORY_LOCAL } else { MEMORY_SENT })
}

/// The menu-bar line for Windows, as on macOS: "Screen → OpenAI", "Private:
/// Safari → OpenAI", "Private: Safari → OpenAI, Google" while active; while
/// idle "Shared with OpenAI when you ask"; with nobody "Stays on this PC".
pub fn menu_bar_title(private: Option<&str>, recipients: &[String], active: bool) -> String {
    let app = private.map(str::trim).filter(|s| !s.is_empty());
    if recipients.is_empty() {
        return match app {
            Some(a) => format!("Private: only {a}, stays on this PC"),
            None => "Stays on this PC".into(),
        };
    }
    if !active {
        return format!("Shared with {} when you ask", list_names(recipients));
    }
    match app {
        Some(a) => format!("Private: {a} → {}", recipients.join(", ")),
        None => format!("Screen → {}", recipients.join(", ")),
    }
}

/// The extra line when the disclosure is shown again: who is new.
pub fn new_recipients_line(new: &[String]) -> Option<String> {
    if new.is_empty() {
        None
    } else {
        Some(format!("New since you last agreed: {}.", list_names(new)))
    }
}

/// Who the user agreed to: the companies named in the disclosure they
/// accepted (`None` before the first acceptance). Switching the model or
/// turning Live on can add a company; nothing goes to it until the user
/// accepts a disclosure that names it.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Consent {
    pub accepted: Option<BTreeSet<String>>,
}

impl Consent {
    pub fn unaccepted(&self, recips: &[String]) -> Vec<String> {
        let empty = BTreeSet::new();
        let have = self.accepted.as_ref().unwrap_or(&empty);
        recips.iter().filter(|r| !have.contains(*r)).cloned().collect()
    }

    /// True when the disclosure was accepted once and covers everyone in
    /// `recips`. An empty list (everything stays on this PC) still needs the
    /// first acceptance.
    pub fn covers(&self, recips: &[String]) -> bool {
        self.accepted.is_some() && self.unaccepted(recips).is_empty()
    }

    /// "I understand": the accepted set grows to include `recips`.
    pub fn accept(&mut self, recips: &[String]) {
        let set = self.accepted.get_or_insert_with(BTreeSet::new);
        for r in recips {
            set.insert(r.clone());
        }
    }

    /// From `settings.ini`: `None` (line absent) before the first acceptance,
    /// `Some("")` accepted with nobody, `Some("OpenAI,Google")` those companies.
    pub fn parse(text: Option<&str>) -> Consent {
        match text {
            None => Consent::default(),
            Some(t) => Consent {
                accepted: Some(
                    t.split(',')
                        .map(|s| s.trim().to_string())
                        .filter(|s| !s.is_empty())
                        .collect(),
                ),
            },
        }
    }

    /// The settings form: sorted names, or None before the first acceptance.
    pub fn stored(&self) -> Option<String> {
        self.accepted
            .as_ref()
            .map(|set| set.iter().cloned().collect::<Vec<_>>().join(","))
    }
}

/// A safety checker choice for the selected model.
pub struct Decider {
    pub name: String,
    pub spec: String,
    pub key_account: Option<&'static str>,
    pub note: String,
}

/// The safety checker choices for the selected model: the offline `local`
/// checker (no key), `structured:` on the selected provider when it has a
/// key, OpenAI's Decisions API, and Jev (through OpenRouter or directly).
pub fn decider_options(provider: &str, model: &str) -> Vec<Decider> {
    let (vendor, _) = split(provider, Some(model));
    let p = provider_named(&vendor);
    let mut out = vec![Decider {
        name: "Local (offline)".into(),
        spec: "local".into(),
        key_account: None,
        note: "Runs on this PC. No key, no network. Catches clear risks only.".into(),
    }];
    if let Some(p) = p
        && let Some(key) = p.key_account
        && !matches!(vendor.as_str(), "fake" | "ollama" | "chatgpt")
    {
        out.push(Decider {
            name: format!("Structured with {}", p.name),
            spec: format!("structured:{}", provider_spec(provider, model)),
            key_account: Some(key),
            note: format!(
                "Asks the {} model you picked to answer with a risk score. Uses your {} key.",
                p.name, p.name
            ),
        });
    }
    out.push(Decider {
        name: "OpenAI Decisions".into(),
        spec: "openai:gpt-6-luna".into(),
        key_account: Some("OPENAI_API_KEY"),
        note: "A small OpenAI model checks each action before it runs.".into(),
    });
    out.push(Decider {
        name: "Jev through OpenRouter".into(),
        spec: "jev:openrouter:typesafe/jev-1.14".into(),
        key_account: Some("OPENROUTER_API_KEY"),
        note: "TypeSafe's Jev model, billed through OpenRouter.".into(),
    });
    out.push(Decider {
        name: "Jev (TypeSafe)".into(),
        spec: "jev".into(),
        key_account: Some("TYPESAFE_API_KEY"),
        note: "TypeSafe's Jev directly.".into(),
    });
    out
}

/// The env var name a decider spec needs; None when it needs no key.
pub fn decider_key(spec: &str) -> Option<&'static str> {
    let (vendor, rest) = split_spec(spec);
    match vendor.to_ascii_lowercase().as_str() {
        "local" | "heuristic" | "none" | "fake" => None,
        "structured" => {
            let (inner, _) = split_spec(rest);
            provider_named(inner).and_then(|p| p.key_account)
        }
        "jev" | "typesafe" => Some(if rest.starts_with("openrouter:") {
            "OPENROUTER_API_KEY"
        } else {
            "TYPESAFE_API_KEY"
        }),
        "openai" | "openai-decisions" | "decisions" | "openai-responses" => Some("OPENAI_API_KEY"),
        "anthropic" | "claude" => Some("ANTHROPIC_API_KEY"),
        "gemini" | "google" | "gemini-live" | "gemini-computer-use" => Some("GEMINI_API_KEY"),
        _ => None,
    }
}

/// Why the tunnel address is refused, or None when it is fine. Credentials
/// never go in the address; a remote brain must be wss:// (or https:// for
/// MCP), ws:// only on loopback.
pub fn tunnel_url_issue(url: &str) -> Option<&'static str> {
    let Some((scheme, rest)) = url.trim().split_once("://") else {
        return Some("The tunnel address must be wss:// (or https:// for MCP, or ws:// on loopback only).");
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    if authority.contains('@') {
        return Some("The tunnel address must not hold a credential.");
    }
    let host = host_of(authority);
    if host.is_empty() {
        return Some("The tunnel address is malformed.");
    }
    match scheme.to_ascii_lowercase().as_str() {
        "wss" | "https" => None,
        "ws" if is_loopback(host) => None,
        _ => Some("The tunnel address must be wss:// (or https:// for MCP, or ws:// on loopback only)."),
    }
}

/// Why a tunnel address and token are refused, or None when they are fine.
/// The token must be a random hex secret (at least 32 characters), never a
/// key; its value is never kept in settings or printed.
pub fn tunnel_issue(url: &str, token: &str) -> Option<String> {
    let t = token.trim();
    if t.len() < 32 || !t.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Some("The tunnel token must be a random hex secret (at least 32 characters), not a key.".into());
    }
    tunnel_url_issue(url).map(str::to_string)
}

/// Plain words when the app talks to a brain it did not start: keys saved in
/// the app are not pushed to it. None when the selected model needs no key
/// or its key is not saved.
pub fn external_brain_note(brain_url: &str, provider: &str, key_saved: bool) -> Option<String> {
    let p = provider_named(provider)?;
    let account = p.key_account?;
    if !key_saved {
        return None;
    }
    Some(format!(
        "Using the brain already running at {brain_url}. Your {} key is saved in Freefall, but this brain was \
started outside the app and uses its own environment ({account}).",
        p.name
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn providers_name_their_key_and_default_model() {
        let names: Vec<&str> = PROVIDERS.iter().map(|p| p.name).collect();
        assert_eq!(
            names,
            [
                "OpenRouter",
                "OpenAI",
                "Anthropic",
                "Gemini",
                "DeepSeek",
                "Local",
                "ChatGPT plan",
                "Demo"
            ]
        );
        assert_eq!(provider_named("openai").unwrap().name, "OpenAI");
        assert_eq!(provider_named("Local").unwrap().key_account, None);
        assert_eq!(provider_named("Demo").unwrap().vendor, "fake");
        assert_eq!(provider_named("ChatGPT plan").unwrap().vendor, "chatgpt");
        assert_eq!(
            provider_spec("OpenRouter", ""),
            "openrouter:google/gemini-3.1-flash-lite"
        );
        assert_eq!(provider_spec("OpenAI", "gpt-6-luna"), "openai:gpt-6-luna");
        assert_eq!(
            provider_spec("gemini:gemini-3.1-flash-lite", ""),
            "gemini:gemini-3.1-flash-lite"
        );
        assert!(KEY_ACCOUNTS.contains(&"OPENAI_API_KEY") && KEY_ACCOUNTS.contains(&"TYPESAFE_API_KEY"));
    }

    #[test]
    fn recipients_name_the_planner_model_and_live_companies() {
        let openai = vec!["OpenAI".to_string()];
        assert_eq!(recipients("OpenAI", None, None, false, None, false), openai);
        assert_eq!(recipients("Demo", None, None, false, None, false), Vec::<String>::new());
        assert_eq!(
            recipients("Local", None, None, false, None, false),
            Vec::<String>::new()
        );
        assert_eq!(
            recipients("Local", None, None, false, Some("http://gpu-box.lan:11434/v1"), false),
            vec!["the Ollama server at gpu-box.lan".to_string()]
        );
        assert_eq!(
            recipients("Local", None, None, false, Some("http://127.0.0.1:11434/v1"), false),
            Vec::<String>::new()
        );
        assert_eq!(
            recipients(
                "OpenRouter",
                Some("google/gemini-3.1-flash-lite"),
                None,
                false,
                None,
                false
            ),
            vec!["OpenRouter (Google model)".to_string()]
        );
        assert_eq!(
            recipients("OpenAI", None, Some("gemini-live:gemini-4-live"), false, None, false),
            vec!["OpenAI".to_string(), "Google".to_string()]
        );
        assert_eq!(
            recipients("OpenAI", None, Some("gemini-live:gemini-4-live"), false, None, true),
            vec!["OpenAI".to_string()]
        );
        assert_eq!(recipients("Demo", None, None, true, None, false), openai);
        assert_eq!(recipients("ChatGPT plan", None, None, false, None, false), openai);
        assert_eq!(
            recipients("OpenAI", Some("gpt-6-luna"), None, true, None, false),
            openai
        );
        assert!(is_loopback("127.0.0.1") && is_loopback("[::1]") && !is_loopback("gpu-box.lan"));
        assert_eq!(local_server(Some("http://localhost:11434/v1")), None);
        assert_eq!(
            local_server(Some("not a url")),
            Some("the Ollama server at not a url".into())
        );
    }

    #[test]
    fn the_disclosure_names_who_receives_and_asks_again() {
        assert_eq!(list_names(&[]), "");
        assert_eq!(list_names(&["OpenAI".into()]), "OpenAI");
        assert_eq!(
            list_names(&["OpenRouter (Google model)".into(), "OpenAI".into()]),
            "OpenRouter (Google model) and OpenAI"
        );
        assert_eq!(
            list_names(&["OpenRouter".into(), "Google".into(), "OpenAI".into()]),
            "OpenRouter, Google and OpenAI"
        );
        assert!(disclosure_text(&[], false, false).contains("on this PC only"));
        let text = disclosure_text(&["OpenAI".into(), "Google".into()], false, false);
        assert!(
            text.contains("sends your screen, your voice and the text of the app you are using to OpenAI and Google"),
            "{text}"
        );
        let voice = disclosure_text(&["OpenAI".into()], true, false);
        assert!(voice.contains("Your voice stays on this PC"), "{voice}");
        assert!(!voice.contains("sends your screen, your voice"), "{voice}");
        assert!(disclosure_text(&["OpenAI".into()], false, true).contains("Memory is on"));
        assert!(disclosure_text(&[], false, true).contains("~/.freefall"));
        assert_eq!(new_recipients_line(&[]), None);
        assert_eq!(
            new_recipients_line(&["Google".into()]).unwrap(),
            "New since you last agreed: Google."
        );

        let mut c = Consent::default();
        assert!(!c.covers(&[])); // the first acceptance is needed even with nobody named
        assert_eq!(c.unaccepted(&["OpenAI".into()]), vec!["OpenAI".to_string()]);
        c.accept(&[]);
        assert!(c.covers(&[]) && !c.covers(&["OpenAI".into()]));
        c.accept(&["OpenAI".into()]);
        assert!(c.covers(&["OpenAI".into()]));
        assert_eq!(
            c.unaccepted(&["OpenAI".into(), "Google".into()]),
            vec!["Google".to_string()]
        );
        assert_eq!(c.stored().unwrap(), "OpenAI");
        assert_eq!(Consent::parse(None), Consent::default());
        assert_eq!(Consent::parse(Some("")).accepted, Some(BTreeSet::new()));
        assert_eq!(Consent::parse(Some("")).stored().unwrap(), "");
        assert_eq!(
            Consent::parse(Some("OpenAI, Google")).stored().unwrap(),
            "Google,OpenAI"
        );
    }

    #[test]
    fn decider_choices_follow_the_selected_model() {
        let specs = |p: &str, m: &str| decider_options(p, m).into_iter().map(|d| d.spec).collect::<Vec<_>>();
        assert_eq!(
            specs("OpenRouter", "google/gemini-3.1-flash-lite"),
            [
                "local",
                "structured:openrouter:google/gemini-3.1-flash-lite",
                "openai:gpt-6-luna",
                "jev:openrouter:typesafe/jev-1.14",
                "jev"
            ]
        );
        for provider in ["Demo", "Local", "ChatGPT plan"] {
            assert_eq!(
                specs(provider, ""),
                ["local", "openai:gpt-6-luna", "jev:openrouter:typesafe/jev-1.14", "jev"],
                "{provider}"
            );
        }
        assert_eq!(decider_key("local"), None);
        assert_eq!(decider_key("openai:gpt-6-luna"), Some("OPENAI_API_KEY"));
        assert_eq!(
            decider_key("structured:openrouter:google/gemini-3.1-flash-lite"),
            Some("OPENROUTER_API_KEY")
        );
        assert_eq!(
            decider_key("jev:openrouter:typesafe/jev-1.14"),
            Some("OPENROUTER_API_KEY")
        );
        assert_eq!(decider_key("jev"), Some("TYPESAFE_API_KEY"));
        assert_eq!(decider_key("fake"), None);
    }

    #[test]
    fn the_tunnel_check_refuses_a_key_and_names_nothing_secret() {
        let token = "a".repeat(40);
        assert_eq!(tunnel_issue("wss://abc.trycloudflare.com", &token), None);
        assert_eq!(tunnel_issue("https://host.example/mcp", &token), None);
        assert_eq!(tunnel_issue("ws://127.0.0.1:8766/mcp", &token), None);
        assert!(tunnel_issue("ws://host.example", &token).unwrap().contains("wss://"));
        assert!(
            tunnel_issue("wss://user:pw@host.example", &token)
                .unwrap()
                .contains("credential")
        );
        assert!(
            tunnel_issue("wss://host.example", "sk-1234")
                .unwrap()
                .contains("random hex secret")
        );
        assert!(
            tunnel_issue("wss://host.example", &"z".repeat(40))
                .unwrap()
                .contains("random hex secret")
        );
        assert!(
            tunnel_issue("wss://host.example", &"a".repeat(31))
                .unwrap()
                .contains("random hex secret")
        );
        // The issue never echoes the token.
        assert!(
            !tunnel_issue("wss://host.example", "sk-secret-value")
                .unwrap()
                .contains("sk-secret-value")
        );
        assert!(tunnel_url_issue("not a url").is_some());
    }

    #[test]
    fn the_scope_line_names_the_screen_or_private_app_and_recipient() {
        let openai = vec!["OpenAI".to_string()];
        assert_eq!(menu_bar_title(None, &openai, true), "Screen → OpenAI");
        assert_eq!(
            menu_bar_title(Some("Safari"), &openai, true),
            "Private: Safari → OpenAI"
        );
        assert_eq!(menu_bar_title(None, &openai, false), "Shared with OpenAI when you ask");
        assert_eq!(
            menu_bar_title(Some("Safari"), &["OpenAI".into(), "Google".into()], true),
            "Private: Safari → OpenAI, Google"
        );
        assert_eq!(menu_bar_title(None, &[], true), "Stays on this PC");
        assert_eq!(
            menu_bar_title(Some("Safari"), &[], true),
            "Private: only Safari, stays on this PC"
        );
        assert_eq!(menu_bar_title(Some(" "), &openai, true), "Screen → OpenAI");
    }

    #[test]
    fn an_external_brain_is_told_that_saved_keys_stay_with_the_app() {
        let note = external_brain_note("ws://127.0.0.1:8765", "OpenAI", true).unwrap();
        assert!(note.contains("ws://127.0.0.1:8765"), "{note}");
        assert!(note.contains("saved in Freefall"), "{note}");
        assert!(note.contains("(OPENAI_API_KEY)"), "{note}");
        assert_eq!(external_brain_note("ws://127.0.0.1:8765", "OpenAI", false), None);
        assert_eq!(external_brain_note("ws://127.0.0.1:8765", "Local", true), None);
    }
}
