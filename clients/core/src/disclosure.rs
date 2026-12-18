//! Which hosted services the brain sends the screen, text or audio to, read
//! from its `session.created` (provider, decider, stt), so the client says it
//! at the start of every run, as the Mac app's disclosure does. A brain can
//! use a company because its key is in the shell it was started from; this
//! line is where the user sees that.
//!
//! Same rule as the app (`Disclosure.recipient`): offline checks, push to
//! talk turned off and speech-to-text on this computer send nothing; a
//! self-hosted server (Ollama, LM Studio, vLLM, Nemotron, OpenAI-compatible)
//! is named only when its address is not loopback. That address is read as
//! the brain reads it: the FREEFALL_<VENDOR>_BASE_URL variable, else
//! `[base_urls]` in the brain's user config file (`base_url`). Unlike the
//! app, a vendor this list does not know is named by its own id rather than
//! left out.

use std::net::IpAddr;
use std::path::{Path, PathBuf};

use crate::protocol::SessionCreated;

/// Specs that send nothing anywhere, including the speech models the brain
/// runs itself (audio/local_speech.py).
const OFFLINE: &[&str] = &[
    "local",
    "heuristic",
    "none",
    "fake",
    "off",
    "whisper-local",
    "parakeet",
    "canary",
    "whisper",
];

fn company(vendor: &str) -> Option<&'static str> {
    Some(match vendor {
        "openrouter" => "OpenRouter",
        "openai" | "openai-responses" | "openai-realtime" | "realtime" | "openai-decisions" | "decisions"
        | "chatgpt" | "codex" => "OpenAI",
        "anthropic" | "claude" => "Anthropic",
        "gemini" | "google" | "gemini-live" | "gemini-computer-use" => "Google",
        "deepseek" => "DeepSeek",
        "dashscope" | "qwen" | "qwen-omni" => "Alibaba Cloud",
        "vercel" => "Vercel",
        "groq" => "Groq",
        "jev" | "typesafe" => "TypeSafe",
        _ => return None,
    })
}

/// The company behind a routed model id (`google/gemini-3.1-flash-lite`).
fn model_company(model: &str) -> Option<&'static str> {
    let (prefix, _) = model.split_once('/')?;
    Some(match prefix.to_ascii_lowercase().as_str() {
        "google" => "Google",
        "openai" => "OpenAI",
        "anthropic" => "Anthropic",
        "meta-llama" | "meta" => "Meta",
        "mistralai" | "mistral" => "Mistral",
        "qwen" => "Alibaba Cloud",
        "x-ai" | "xai" => "xAI",
        "deepseek" => "DeepSeek",
        "moonshotai" => "Moonshot AI",
        "z-ai" => "Zhipu AI",
        "amazon" => "Amazon",
        "microsoft" => "Microsoft",
        "cohere" => "Cohere",
        _ => return None,
    })
}

fn self_hosted(vendor: &str) -> Option<&'static str> {
    Some(match vendor {
        "ollama" => "Ollama",
        "lmstudio" => "LM Studio",
        "vllm" => "vLLM",
        "nemotron" => "Nemotron",
        "openai-compatible" => "OpenAI-compatible",
        _ => return None,
    })
}

/// The host of `url`, without scheme, credentials, port or IPv6 brackets.
fn host(url: &str) -> &str {
    let rest = url.split_once("://").map_or(url, |(_, r)| r);
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let authority = authority.rsplit_once('@').map_or(authority, |(_, a)| a);
    if let Some(v6) = authority.strip_prefix('[') {
        return v6.split(']').next().unwrap_or("");
    }
    authority.split(':').next().unwrap_or("")
}

fn is_loopback(host: &str) -> bool {
    host.eq_ignore_ascii_case("localhost") || host.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
}

/// Who `spec` sends data to; None when it stays on this computer.
/// `base_url`: a self-hosted vendor's address as the brain reads it (None:
/// not known here).
pub fn recipient(spec: &str, base_url: &dyn Fn(&str) -> Option<String>) -> Option<String> {
    let spec = spec.trim();
    if spec.is_empty() {
        return None;
    }
    let (vendor, rest) = spec.split_once(':').unwrap_or((spec, ""));
    let vendor = vendor.trim().to_ascii_lowercase();
    let rest = rest.trim();
    if OFFLINE.contains(&vendor.as_str()) {
        return None;
    }
    if vendor == "structured" {
        return recipient(rest, base_url); // structured:<provider spec>
    }
    if (vendor == "jev" || vendor == "typesafe") && rest.to_ascii_lowercase().starts_with("openrouter:") {
        return Some("OpenRouter".into());
    }
    if let Some(label) = self_hosted(&vendor) {
        return match base_url(&vendor).filter(|u| !u.trim().is_empty()) {
            Some(url) if is_loopback(host(url.trim())) => None,
            Some(url) => Some(format!("the {label} server at {}", host(url.trim()))),
            // Ollama, LM Studio, vLLM and Nemotron default to this computer.
            None if vendor != "openai-compatible" => None,
            None => Some(format!("the {label} server set in the brain's config")),
        };
    }
    let Some(company) = company(&vendor) else {
        return Some(vendor); // unknown here: say what the brain said
    };
    match model_company(rest) {
        Some(routed) if routed != company => Some(format!("{company} ({routed} model)")),
        _ => Some(company.into()),
    }
}

/// The brain itself, when `brain_url` is not on this computer: the screen
/// goes to that machine before any model sees it.
pub fn brain_recipient(brain_url: &str) -> Option<String> {
    let host = host(brain_url.trim());
    (!host.is_empty() && !is_loopback(host)).then(|| format!("the brain at {host}"))
}

/// `FREEFALL_<VENDOR>_BASE_URL` from this environment: what a brain
/// started from the same shell reads first.
pub fn env_base_url(vendor: &str) -> Option<String> {
    // Short lines: the public export renames the prefix, and rustfmt must lay
    // this out the same before and after.
    let upper = vendor.to_ascii_uppercase().replace('-', "_");
    let name = format!("FREEFALL_{upper}_BASE_URL");
    std::env::var(name).ok().filter(|v| !v.is_empty())
}

/// A vendor's address as a brain started from this shell reads it
/// (`Config.base_url_unchecked`): `env` (FREEFALL_<VENDOR>_BASE_URL) first,
/// else `<vendor>` under `[base_urls]` in the brain's user config file. None
/// when neither sets it (the brain's default). The README tells a user with
/// a keyed Ollama gateway to set its address in that file, so reading only
/// the environment named such a server as staying on this computer.
pub fn base_url(vendor: &str, env: &dyn Fn(&str) -> Option<String>, config: Option<&str>) -> Option<String> {
    env(vendor).or_else(|| config.and_then(|text| config_base_url(vendor, text)))
}

/// The brain's user config file, `~/.config/freefall/config.toml`, with the
/// home the brain uses (Python's `Path.home()`: USERPROFILE on Windows, HOME
/// elsewhere). The working-directory `freefall.toml` is left out: the brain
/// ignores `base_urls` there (config.CWD_CONFIG_UNTRUSTED).
pub fn user_config_path() -> Option<PathBuf> {
    let name = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
    let home = std::env::var_os(name).filter(|h| !h.is_empty())?;
    Some(Path::new(&home).join(".config").join("freefall").join("config.toml"))
}

/// The brain reads no more of a config file than this (config.MAX_CONFIG_BYTES).
const MAX_CONFIG_BYTES: u64 = 1024 * 1024;

/// The text of the brain's user config file, None when there is none.
pub fn read_user_config() -> Option<String> {
    let path = user_config_path()?;
    let meta = std::fs::metadata(&path).ok()?;
    if !meta.is_file() || meta.len() > MAX_CONFIG_BYTES {
        return None;
    }
    std::fs::read_to_string(&path).ok()
}

/// `vendor` under `[base_urls]` in the brain's TOML config, also written as
/// `base_urls.<vendor> = "..."` or `base_urls = { <vendor> = "..." }` at the
/// top level. Not a full TOML parser, only the shapes an address is written
/// in, like the Mac app's `Disclosure.configValue`; CRLF line ends, a `#`
/// inside a quoted value, a leading UTF-8 BOM and the `base-urls` spelling
/// are read as the brain reads them (`tomllib` on utf-8-sig, then `_apply`).
pub fn config_base_url(vendor: &str, text: &str) -> Option<String> {
    // The brain decodes the file as utf-8-sig: Windows PowerShell 5.1 starts
    // a file it writes with -Encoding UTF8 with a BOM.
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let mut section = String::new();
    for raw in text.lines() {
        let line = strip_comment(raw).trim();
        if line.starts_with('[') {
            section = top_level(dotted_key(
                line.trim_matches(|c: char| c == '[' || c == ']' || c.is_whitespace()),
            ));
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = dotted_key(key);
        // A key under [base_urls] is a vendor id, kept as written
        // (openai-compatible); only a top-level key is normalized.
        let top = if section.is_empty() {
            top_level(key.clone())
        } else {
            String::new()
        };
        let value = value.trim();
        let found = if (section == "base_urls" && key == vendor) || top == format!("base_urls.{vendor}") {
            Some(unquote(value))
        } else if top == "base_urls" && value.starts_with('{') {
            inline_value(value, vendor)
        } else {
            None
        };
        if let Some(url) = found.filter(|u| !u.is_empty()) {
            return Some(url);
        }
    }
    None
}

/// `line` without a `#` comment; a `#` inside quotes is part of the value.
fn strip_comment(line: &str) -> &str {
    let mut quote: Option<char> = None;
    let mut escaped = false;
    for (i, c) in line.char_indices() {
        match quote {
            Some('"') if escaped => escaped = false,
            Some('"') if c == '\\' => escaped = true,
            Some(q) if c == q => quote = None,
            Some(_) => {}
            None if c == '"' || c == '\'' => quote = Some(c),
            None if c == '#' => return &line[..i],
            None => {}
        }
    }
    line
}

/// A top-level key as the brain's `_apply` reads it: `-` in its first part
/// is `_`, so `base-urls` is `base_urls`. The rest of a dotted key (the
/// vendor) stays as written.
fn top_level(key: String) -> String {
    match key.split_once('.') {
        Some((first, rest)) => format!("{}.{rest}", first.replace('-', "_")),
        None => key.replace('-', "_"),
    }
}

/// `a . "b"` as `a.b`: a TOML key with its parts unquoted.
fn dotted_key(key: &str) -> String {
    key.split('.')
        .map(|part| unquote(part.trim()))
        .collect::<Vec<_>>()
        .join(".")
}

fn unquote(value: &str) -> String {
    let v = value.trim();
    for q in ['"', '\''] {
        if v.len() >= 2 && v.starts_with(q) && v.ends_with(q) {
            return v[1..v.len() - 1].to_string();
        }
    }
    v.to_string()
}

/// `vendor` in an inline table, `{ ollama = "https://..." , vllm = "..." }`.
fn inline_value(table: &str, vendor: &str) -> Option<String> {
    let inner = table.trim().strip_prefix('{')?.trim_end().strip_suffix('}')?;
    inner.split(',').find_map(|pair| {
        let (key, value) = pair.split_once('=')?;
        (dotted_key(key) == vendor).then(|| unquote(value))
    })
}

/// Who receives what: each hosted service with the brain's jobs that send
/// to it, in the order planner, safety check, speech-to-text.
fn recipients_with_jobs(
    created: &SessionCreated,
    base_url: &dyn Fn(&str) -> Option<String>,
) -> Vec<(String, Vec<&'static str>)> {
    // A job the brain did not report (an older brain) may leave the computer:
    // it is named as unknown. Speech-to-text the brain keeps here is not a job.
    let stt = if created.voice_local == Some(true) {
        Some(None)
    } else {
        created.stt.as_deref().map(Some)
    };
    let jobs = [
        ("planner", created.provider.as_deref().map(Some)),
        ("safety check", created.decider.as_deref().map(Some)),
        ("speech-to-text", stt),
    ];
    let mut to: Vec<(String, Vec<&'static str>)> = Vec::new();
    for (job, spec) in jobs {
        let name = match spec {
            None => "an unknown service".to_string(),
            Some(spec) => match spec.and_then(|s| recipient(s, base_url)) {
                Some(name) => name,
                None => continue,
            },
        };
        match to.iter_mut().find(|(n, _)| *n == name) {
            Some((_, js)) => js.push(job),
            None => to.push((name, vec![job])),
        }
    }
    to
}

/// The hosted services the brain sends to, as the consent step names them.
/// Empty when everything stays on this computer.
pub fn recipients(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) -> Vec<String> {
    recipients_with_jobs(created, base_url)
        .into_iter()
        .map(|(name, _)| name)
        .collect()
}

/// One line for the start of a run: who receives what.
pub fn line(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) -> String {
    let to = recipients_with_jobs(created, base_url);
    if to.is_empty() {
        return "hosted services: none, the brain's planner, safety check and speech-to-text stay on this computer"
            .into();
    }
    let parts: Vec<String> = to.iter().map(|(n, js)| format!("{n} ({})", js.join(", "))).collect();
    format!(
        "hosted services the brain sends screen, text or audio to: {}",
        parts.join("; ")
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn none(_: &str) -> Option<String> {
        None
    }

    fn created(provider: &str, decider: &str, stt: &str, voice_local: bool) -> SessionCreated {
        SessionCreated {
            session: "s".into(),
            brain: "freefall/0.2".into(),
            provider: Some(provider.into()),
            decider: Some(decider.into()),
            stt: Some(stt.into()),
            voice_local: Some(voice_local),
            owner_proof: None,
        }
    }

    #[test]
    fn a_key_in_the_shell_shows_up_as_a_named_company() {
        let c = created(
            "anthropic:claude-sonnet-5",
            "openai:gpt-6-luna",
            "openai:gpt-4o-mini-transcribe",
            false,
        );
        assert_eq!(
            line(&c, &none),
            "hosted services the brain sends screen, text or audio to: Anthropic (planner); \
             OpenAI (safety check, speech-to-text)"
        );
    }

    #[test]
    fn recipients_are_the_companies_the_line_names() {
        let c = created(
            "anthropic:claude-sonnet-5",
            "openai:gpt-6-luna",
            "openai:gpt-4o-mini-transcribe",
            false,
        );
        assert_eq!(recipients(&c, &none), ["Anthropic", "OpenAI"]);
        let local = created("ollama:qwen2.5vl:7b", "local", "off", false);
        assert!(recipients(&local, &none).is_empty());
    }

    #[test]
    fn an_older_brain_that_does_not_say_is_named_as_unknown() {
        let mut old = created("ollama:qwen2.5vl:7b", "local", "", false);
        old.stt = None;
        old.voice_local = None;
        assert_eq!(
            line(&old, &none),
            "hosted services the brain sends screen, text or audio to: an unknown service (speech-to-text)"
        );
        old.voice_local = Some(true);
        assert!(line(&old, &none).starts_with("hosted services: none"));
    }

    #[test]
    fn offline_jobs_and_local_voice_are_not_named() {
        let c = created("ollama:qwen2.5vl:7b", "local", "openai:gpt-4o-mini-transcribe", true);
        assert_eq!(
            line(&c, &none),
            "hosted services: none, the brain's planner, safety check and speech-to-text stay on this computer"
        );
        let off = created("openrouter:google/gemini-3.1-flash-lite", "local", "off", false);
        assert_eq!(
            line(&off, &none),
            "hosted services the brain sends screen, text or audio to: OpenRouter (Google model) (planner)"
        );
    }

    #[test]
    fn specs_name_their_company_like_the_app() {
        assert_eq!(recipient("openai:gpt-6-luna", &none).as_deref(), Some("OpenAI"));
        assert_eq!(
            recipient("structured:openrouter:google/gemini-2.5-flash", &none).as_deref(),
            Some("OpenRouter (Google model)")
        );
        assert_eq!(
            recipient("jev:openrouter:typesafe/jev-1.14", &none).as_deref(),
            Some("OpenRouter")
        );
        assert_eq!(recipient("jev", &none).as_deref(), Some("TypeSafe"));
        assert_eq!(recipient("groq:whisper-large-v3", &none).as_deref(), Some("Groq"));
        assert_eq!(recipient("whisper-local", &none), None);
        for local in ["parakeet:v3", "canary:180m-flash", "whisper:small", "off"] {
            assert_eq!(recipient(local, &none), None, "{local}");
        }
        assert_eq!(recipient("someco:model", &none).as_deref(), Some("someco"));
    }

    #[test]
    fn self_hosted_servers_are_named_only_off_this_computer() {
        let lan = |_: &str| Some("http://gpu-box.lan:8000/v1".to_string());
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        let v6 = |_: &str| Some("http://[::1]:8000/v1".to_string());
        assert_eq!(recipient("nemotron", &none), None);
        assert_eq!(recipient("ollama:qwen2.5vl:7b", &lo), None);
        assert_eq!(recipient("vllm:x", &v6), None);
        assert_eq!(
            recipient("nemotron", &lan).as_deref(),
            Some("the Nemotron server at gpu-box.lan")
        );
        assert_eq!(
            recipient("openai-compatible:x", &none).as_deref(),
            Some("the OpenAI-compatible server set in the brain's config")
        );
    }

    #[test]
    fn a_gateway_in_the_brain_config_is_read_in_every_shape() {
        let url = Some("https://ollama.com/v1".to_string());
        for text in [
            "[base_urls]\nollama = \"https://ollama.com/v1\"\n",
            "[base_urls]\r\nollama = \"https://ollama.com/v1\"\r\n",
            "provider = \"ollama:kimi-k3\"\nbase_urls.ollama = 'https://ollama.com/v1'\n",
            "base_urls = { vllm = \"http://127.0.0.1:8000/v1\", ollama = \"https://ollama.com/v1\" }\n",
            "[ base_urls ] # gateways\n\"ollama\" = \"https://ollama.com/v1\" # keyed\n",
        ] {
            assert_eq!(config_base_url("ollama", text), url, "{text:?}");
        }
    }

    #[test]
    fn only_the_vendor_under_base_urls_counts() {
        let text = "[keys]\nollama = \"OLLAMA_API_KEY\"\n[base_urls]\nvllm = \"http://gpu-box.lan:8000/v1\"\n\
                    # ollama = \"https://ollama.com/v1\"\n";
        assert_eq!(config_base_url("ollama", text), None);
        assert_eq!(
            config_base_url("vllm", text).as_deref(),
            Some("http://gpu-box.lan:8000/v1")
        );
        assert_eq!(config_base_url("ollama", "[base_urls]\nollama = \"\"\n"), None);
        assert_eq!(
            config_base_url("ollama", "[base_urls]\nollama = \"http://gw.lan/v1#x\" # note\n").as_deref(),
            Some("http://gw.lan/v1#x")
        );
    }

    #[test]
    fn a_file_powershell_wrote_with_a_bom_is_read() {
        // Set-Content -Encoding UTF8 in Windows PowerShell 5.1 starts the file
        // with a BOM; the brain reads it as utf-8-sig (#2123 review).
        let url = Some("https://ollama.com/v1".to_string());
        for text in [
            "\u{feff}[base_urls]\nollama = \"https://ollama.com/v1\"\n",
            "\u{feff}[base_urls]\r\nollama = \"https://ollama.com/v1\"\r\n",
            "\u{feff}base_urls.ollama = \"https://ollama.com/v1\"\r\n",
        ] {
            assert_eq!(config_base_url("ollama", text), url, "{text:?}");
        }
    }

    #[test]
    fn the_base_urls_table_may_be_spelled_with_a_hyphen() {
        // The brain's _apply reads a top-level `base-urls` as `base_urls`;
        // a vendor id keeps its hyphen (#2123 review).
        let url = Some("https://gateway.example.invalid/v1".to_string());
        for text in [
            "[base-urls]\nollama = \"https://gateway.example.invalid/v1\"\n",
            "base-urls.ollama = \"https://gateway.example.invalid/v1\"\n",
            "base-urls = { ollama = \"https://gateway.example.invalid/v1\" }\n",
        ] {
            assert_eq!(config_base_url("ollama", text), url, "{text:?}");
        }
        assert_eq!(
            config_base_url(
                "openai-compatible",
                "[base-urls]\nopenai-compatible = \"http://gw.lan:8000/v1\"\n"
            )
            .as_deref(),
            Some("http://gw.lan:8000/v1")
        );
        assert_eq!(
            config_base_url(
                "openai-compatible",
                "[base_urls]\nopenai_compatible = \"http://gw.lan/v1\"\n"
            ),
            None
        );
    }

    #[test]
    fn the_environment_wins_over_the_config_like_the_brain() {
        let text = "[base_urls]\nollama = \"https://ollama.com/v1\"\n";
        let env_lo = |_: &str| Some("http://127.0.0.1:11434/v1".to_string());
        assert_eq!(
            base_url("ollama", &env_lo, Some(text)).as_deref(),
            Some("http://127.0.0.1:11434/v1")
        );
        assert_eq!(
            base_url("ollama", &none, Some(text)).as_deref(),
            Some("https://ollama.com/v1")
        );
        assert_eq!(base_url("ollama", &none, None), None);
    }

    #[test]
    fn an_ollama_gateway_set_only_in_the_config_is_named() {
        // The README's keyed-gateway setup: no FREEFALL_OLLAMA_BASE_URL in the
        // shell, the address in config.toml. Reading only the environment said
        // the screen stays on this computer.
        let text = "[base_urls]\r\nollama = \"https://ollama.com/v1\"\r\n";
        let from_config = |v: &str| base_url(v, &none, Some(text));
        let c = created("ollama:deepseek-v4.1-flash", "local", "off", false);
        assert_eq!(
            line(&c, &from_config),
            "hosted services the brain sends screen, text or audio to: the Ollama server at ollama.com (planner)"
        );
        assert_eq!(recipients(&c, &from_config), ["the Ollama server at ollama.com"]);
        assert!(line(&c, &none).starts_with("hosted services: none"));
    }

    #[test]
    fn a_brain_on_another_machine_is_a_recipient() {
        assert_eq!(
            brain_recipient("ws://gpu-box.lan:8765/v1/session").as_deref(),
            Some("the brain at gpu-box.lan")
        );
        assert_eq!(brain_recipient("ws://127.0.0.1:8765/v1/session"), None);
        assert_eq!(brain_recipient("ws://[::1]:8765/v1/session"), None);
        assert_eq!(brain_recipient("ws://localhost:8765/v1/session"), None);
    }
}
