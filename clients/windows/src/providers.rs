//! Offline Windows model picker. Presets adapted from Freefall #1013
//! (hyy829119/freefall, 678f3f8, ui/brain.rs) and model ID checks from #826
//! (yeuzixi xiao, 614728f, providers/discovery.py), under the project's MIT license.

use serde_json::{Value, json};

struct Provider {
    id: &'static str,
    label: &'static str,
    models: &'static [&'static str],
    key: Option<&'static str>,
}

// Model IDs are suggestions. Access depends on the account or the local server.
// The first entry is the offline default. Only the chosen provider gets a key.
const PROVIDERS: &[Provider] = &[
    Provider {
        id: "fake",
        label: "Demo",
        models: &["demo"],
        key: None,
    },
    Provider {
        id: "openai",
        label: "OpenAI",
        models: &["gpt-6-luna", "gpt-5"],
        key: Some("OPENAI_API_KEY"),
    },
    Provider {
        id: "anthropic",
        label: "Anthropic",
        models: &["claude-haiku-5-5"],
        key: Some("ANTHROPIC_API_KEY"),
    },
    Provider {
        id: "gemini",
        label: "Gemini",
        models: &["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"],
        key: Some("GEMINI_API_KEY"),
    },
    Provider {
        id: "openrouter",
        label: "OpenRouter",
        models: &[
            "google/gemini-3.1-flash-lite",
            "anthropic/claude-haiku-5.5",
            "qwen/qwen3-vl-32b-instruct",
        ],
        key: Some("OPENROUTER_API_KEY"),
    },
    Provider {
        id: "deepseek",
        label: "DeepSeek",
        models: &["deepseek-flash"],
        key: Some("DEEPSEEK_API_KEY"),
    },
    Provider {
        id: "ollama",
        label: "Ollama",
        models: &["qwen2.5vl:7b", "qwen3-vl:8b", "llava"],
        key: None,
    },
    Provider {
        id: "lmstudio",
        label: "LM Studio",
        models: &["Qwen/Qwen3-VL-8B-Instruct-GGUF"],
        key: None,
    },
];

/// No credential names, secrets or URLs cross into the desktop renderer.
pub fn catalog() -> Value {
    Value::Array(
        PROVIDERS
            .iter()
            .map(|p| json!({"id": p.id, "label": p.label, "models": p.models, "needsKey": p.key.is_some()}))
            .collect(),
    )
}

fn valid_part(part: &str) -> bool {
    let mut bytes = part.bytes();
    bytes.next().is_some_and(|b| b.is_ascii_alphanumeric() || b == b'_')
        && bytes.all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-'))
}

fn resolve(spec: &str) -> Result<&'static Provider, &'static str> {
    let (vendor, model) = spec.split_once(':').ok_or("Choose a provider and model.")?;
    let provider = PROVIDERS
        .iter()
        .find(|p| p.id == vendor)
        .ok_or("Unsupported provider.")?;
    let valid = model.len() <= 512
        && match vendor {
            "fake" => model == "demo",
            // The Gemini adapter strips one models/ prefix and uses the ID in a URL path.
            "gemini" => valid_part(model.strip_prefix("models/").unwrap_or(model)),
            // Allow namespaced models and tags such as qwen2.5vl:7b.
            _ => model.split(['/', ':']).all(valid_part),
        };
    if !valid {
        return Err("Invalid model ID.");
    }
    Ok(provider)
}

pub fn validate(spec: &str) -> Result<(), String> {
    resolve(spec).map(|_| ()).map_err(String::from)
}

pub fn key_env(spec: &str) -> Option<&'static str> {
    resolve(spec).ok()?.key
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn picker_offers_only_valid_specs_and_keeps_keys_native() {
        let rows = catalog();
        assert_eq!(rows[0]["id"], "fake");
        assert_eq!(rows[0]["models"], json!(["demo"]));
        assert!(!rows.to_string().contains("_API_KEY"));
        for row in rows.as_array().unwrap() {
            let id = row["id"].as_str().unwrap();
            let models = row["models"].as_array().unwrap();
            assert!(!models.is_empty());
            for model in models {
                let spec = format!("{id}:{}", model.as_str().unwrap());
                assert_eq!(validate(&spec), Ok(()), "{spec}");
                assert_eq!(row["needsKey"], key_env(&spec).is_some());
            }
        }
    }

    #[test]
    fn accepts_custom_model_ids_and_retains_the_provider() {
        assert_eq!(key_env("gemini:models/vision-1.0"), Some("GEMINI_API_KEY"));
        assert_eq!(key_env("openrouter:other/vision:free"), Some("OPENROUTER_API_KEY"));
        assert!(validate("ollama:team/vision:small").is_ok());
        assert!(validate(&format!("openai:{}", "a".repeat(512))).is_ok());
        assert!(validate(&format!("openai:{}", "a".repeat(513))).is_err());
    }

    #[test]
    fn malformed_specs_cannot_select_credentials_or_inject_settings() {
        for spec in [
            "",
            "openai",
            "openai:",
            "unknown:model",
            "fake:script",
            "fake:demo:extra",
            "openai:--port",
            "openai:model\nmode=drive",
            "openai:model\r",
            "openai:some model",
            "openai:model\0",
            "openai:https://example.invalid",
            "ollama:model:",
            "openrouter:../model",
            "gemini:models/models/vision",
            "gemini:other/vision",
            "gemini:../unsafe?token=secret",
            "gemini:vision:streamGenerateContent",
            "gemini:vision%2Fpath",
        ] {
            assert!(validate(spec).is_err(), "{spec:?}");
            assert_eq!(key_env(spec), None);
        }
    }
}
