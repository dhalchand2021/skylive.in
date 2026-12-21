//! Which hosted services the brain sends the screen, text or audio to, read
//! from its `session.created` (provider, decider, stt, and negotiated
//! `endpoints`), so the client discloses remote servers accurately (#2286).

use std::net::IpAddr;

use crate::protocol::{SessionCreated, SessionEndpoints};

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
    "qwen3-asr",
    "windows",
];

fn company(vendor: &str) -> Option<&'static str> {
    Some(match vendor {
        "openrouter" => "OpenRouter",
        "openai" | "openai-responses" | "openai-realtime" | "realtime" | "openai-decisions" | "decisions"
        | "chatgpt" | "codex" => "OpenAI",
        "anthropic" | "claude" => "Anthropic",
        "gemini" | "google" | "gemini-live" | "gemini-computer-use" | "gemini-decision" | "gemini-duplex" => "Google",
        "deepseek" => "DeepSeek",
        "dashscope" | "qwen" | "qwen-omni" => "Alibaba Cloud",
        "doubao" | "ark" => "ByteDance Ark",
        "vercel" => "Vercel",
        "groq" => "Groq",
        "jev" | "typesafe" => "TypeSafe",
        _ => return None,
    })
}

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
        "http" => "HTTP decider",
        "openai-compatible" => "OpenAI-compatible",
        _ => return None,
    })
}

fn host(url: &str) -> &str {
    let rest = url.split_once("://").map_or(url, |(_, r)| r);
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let authority = authority.rsplit_once('@').map_or(authority, |(_, a)| a);
    if let Some(v6) = authority.strip_prefix('[') {
        return v6.split(']').next().unwrap_or("");
    }
    authority.split(':').next().unwrap_or("")
}

fn parse_endpoint_host(url: &str) -> Option<String> {
    let raw = url.trim();
    if raw.is_empty() || raw.eq_ignore_ascii_case("unknown") || raw.bytes().any(|b| b <= b' ' || b == 0x7f) {
        return None;
    }
    let (scheme, rest) = raw.split_once("://")?;
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return None;
    }
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let authority = authority.rsplit_once('@').map_or(authority, |(_, a)| a);
    if authority.is_empty() {
        return None;
    }
    if let Some(v6) = authority.strip_prefix('[') {
        let (host, after) = v6.split_once(']')?;
        if host.is_empty() {
            return None;
        }
        if !after.is_empty() {
            let port = after.strip_prefix(':')?;
            if port.is_empty() || port.parse::<u16>().is_err() {
                return None;
            }
        }
        return Some(host.to_string());
    }
    let (host, port) = match authority.split_once(':') {
        Some((h, p)) => (h, Some(p)),
        None => (authority, None),
    };
    if host.is_empty() || host.contains(['[', ']']) {
        return None;
    }
    if let Some(p) = port
        && (p.is_empty() || p.parse::<u16>().is_err())
    {
        return None;
    }
    Some(host.to_string())
}

fn is_loopback(host: &str) -> bool {
    let host = host.trim_end_matches('.');
    if host.eq_ignore_ascii_case("localhost") {
        return true;
    }
    match host.parse::<IpAddr>() {
        Ok(IpAddr::V4(v4)) => v4.is_loopback(),
        Ok(IpAddr::V6(v6)) => v6.is_loopback() || v6.to_ipv4_mapped().is_some_and(|v4| v4.is_loopback()),
        Err(_) => false,
    }
}

fn reported_for<'a>(endpoints: &'a SessionEndpoints, job: &str) -> Option<&'a str> {
    match job {
        "planner" => endpoints.provider.as_deref(),
        "safety check" => endpoints.decider.as_deref(),
        "speech-to-text" => endpoints.stt.as_deref(),
        _ => None,
    }
}

fn recipient_for_job(
    spec: &str,
    reported_endpoints: Option<&SessionEndpoints>,
    job: &str,
    base_url: &dyn Fn(&str) -> Option<String>,
) -> Option<String> {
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
        return recipient_for_job(rest, reported_endpoints, job, base_url);
    }
    if (vendor == "jev" || vendor == "typesafe") && rest.to_ascii_lowercase().starts_with("openrouter:") {
        return Some("OpenRouter".into());
    }
    if let Some(label) = self_hosted(&vendor) {
        if let Some(endpoints) = reported_endpoints {
            return match reported_for(endpoints, job) {
                Some(url) => match parse_endpoint_host(url) {
                    Some(h) if is_loopback(&h) => None,
                    Some(h) => Some(format!("the {label} server at {h}")),
                    None => Some(format!("the {label} server at an unknown address")),
                },
                None => Some(format!("the {label} server at an unknown address")),
            };
        }
        return match base_url(&vendor).filter(|u| !u.trim().is_empty()) {
            Some(url) => match parse_endpoint_host(&url) {
                Some(h) if !is_loopback(&h) => Some(format!("the {label} server at {h}")),
                Some(_) => Some(format!("the {label} server set in the brain's config")),
                None => Some(format!("the {label} server at an unknown address")),
            },
            None => Some(format!("the {label} server set in the brain's config")),
        };
    }
    let Some(company) = company(&vendor) else {
        return Some(vendor);
    };
    match model_company(rest) {
        Some(routed) if routed != company => Some(format!("{company} ({routed} model)")),
        _ => Some(company.into()),
    }
}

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
        return recipient(rest, base_url);
    }
    if (vendor == "jev" || vendor == "typesafe") && rest.to_ascii_lowercase().starts_with("openrouter:") {
        return Some("OpenRouter".into());
    }
    if let Some(label) = self_hosted(&vendor) {
        return match base_url(&vendor).filter(|u| !u.trim().is_empty()) {
            Some(url) => match parse_endpoint_host(&url) {
                Some(h) if is_loopback(&h) => None,
                Some(h) => Some(format!("the {label} server at {h}")),
                None => Some(format!("the {label} server at an unknown address")),
            },
            None => Some(format!("the {label} server set in the brain's config")),
        };
    }
    let Some(company) = company(&vendor) else {
        return Some(vendor);
    };
    match model_company(rest) {
        Some(routed) if routed != company => Some(format!("{company} ({routed} model)")),
        _ => Some(company.into()),
    }
}

pub fn brain_recipient(brain_url: &str) -> Option<String> {
    let host = host(brain_url.trim());
    (!host.is_empty() && !is_loopback(host)).then(|| format!("the brain at {host}"))
}

pub fn env_base_url(vendor: &str) -> Option<String> {
    let upper = vendor.to_ascii_uppercase().replace('-', "_");
    let name = format!("FREEFALL_{upper}_BASE_URL");
    std::env::var(name).ok().filter(|v| !v.is_empty())
}

fn recipients_with_jobs(
    created: &SessionCreated,
    base_url: &dyn Fn(&str) -> Option<String>,
) -> Vec<(String, Vec<&'static str>)> {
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
            Some(spec) => match spec.and_then(|s| recipient_for_job(s, created.endpoints.as_ref(), job, base_url)) {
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

pub fn recipients(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) -> Vec<String> {
    recipients_with_jobs(created, base_url)
        .into_iter()
        .map(|(name, _)| name)
        .collect()
}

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
            routines: None,
            voice_local: Some(voice_local),
            endpoints: None,
            owner_proof: None,
        }
    }

    fn with_endpoints(mut c: SessionCreated, endpoints: SessionEndpoints) -> SessionCreated {
        c.endpoints = Some(endpoints);
        c
    }

    #[test]
    fn remote_self_hosted_endpoints_are_disclosed_without_client_env() {
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        let remote = with_endpoints(
            created(
                "ollama:example",
                "structured:vllm:qwen",
                "openai-compatible:whisper",
                false,
            ),
            SessionEndpoints {
                provider: Some("https://gpu-box.example".into()),
                decider: Some("https://safety-box.example:8443".into()),
                stt: Some("https://stt-box.example".into()),
            },
        );
        assert_eq!(
            recipients(&remote, &lo),
            [
                "the Ollama server at gpu-box.example",
                "the vLLM server at safety-box.example",
                "the OpenAI-compatible server at stt-box.example",
            ]
        );
    }

    #[test]
    fn loopback_reported_endpoints_stay_local_and_unknown_fails_closed() {
        let local = with_endpoints(
            created("ollama:qwen2.5vl:7b", "http:local", "off", false),
            SessionEndpoints {
                provider: Some("http://localhost:11434".into()),
                decider: Some("http://127.0.0.1:8199".into()),
                stt: None,
            },
        );
        assert!(recipients(&local, &none).is_empty());
        assert!(line(&local, &none).starts_with("hosted services: none"));

        let unknown = with_endpoints(
            created("ollama:example", "nemotron", "off", false),
            SessionEndpoints {
                provider: Some("unknown".into()),
                decider: Some("not-a-url".into()),
                stt: None,
            },
        );
        assert_eq!(
            recipients(&unknown, &none),
            [
                "the Ollama server at an unknown address",
                "the Nemotron server at an unknown address",
            ]
        );
    }

    #[test]
    fn older_brain_without_endpoints_uses_conservative_fallback() {
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        let old = created("ollama:qwen2.5vl:7b", "local", "off", false);
        assert_eq!(recipients(&old, &none), ["the Ollama server set in the brain's config"]);
        assert_eq!(recipients(&old, &lo), ["the Ollama server set in the brain's config"]);
    }

    #[test]
    fn offline_speech_models_disclose_no_hosted_recipients() {
        for stt in ["whisper:medium", "qwen3-asr:0.6b", "qwen3-asr:1.7b", "windows:zh-CN"] {
            let c = created("fake:demo", "local", stt, false);
            assert!(recipients(&c, &none).is_empty(), "{stt} should stay offline");
        }
    }
}
