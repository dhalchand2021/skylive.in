//! Separate test binary: selecting a language must not affect other client tests.
use freefall_client_core::{disclosure, i18n, protocol::SessionCreated};

#[test]
fn translating_the_disclosure_preserves_pre_translation_consent_keys() {
    i18n::set_language("ru");
    let created = SessionCreated {
        session: "s".into(),
        brain: "fixture".into(),
        provider: Some("openrouter:google/demo".into()),
        decider: Some("structured:ollama:demo".into()),
        stt: None,
        voice_local: None,
        owner_proof: None,
    };
    let address = |_: &str| Some("http://gpu.lan:11434".to_string());
    let line = disclosure::line(&created, &address);
    // FREEFALL_LANG overrides the OS preference passed to set_language.
    let routed = i18n::tf("disclosure.routed", &[("company", "OpenRouter"), ("routed", "Google")]);
    let server = i18n::tf("disclosure.server_at", &[("label", "Ollama"), ("host", "gpu.lan")]);
    assert!(line.contains(&routed), "{line}");
    assert!(line.contains(&server), "{line}");
    assert!(line.contains(&i18n::t("disclosure.unknown")), "{line}");
    assert_eq!(
        disclosure::recipients(&created, &address),
        [
            "OpenRouter (Google model)",
            "the Ollama server at gpu.lan",
            "an unknown service"
        ]
    );
    assert_eq!(
        disclosure::recipient("openai-compatible:demo", &|_| None).as_deref(),
        Some("the OpenAI-compatible server set in the brain's config")
    );
    assert_eq!(
        disclosure::brain_recipient("ws://worker.lan:8765").as_deref(),
        Some("the brain at worker.lan")
    );
}
