//! Provider openrouter.
use super::*;
use async_trait::async_trait;

pub struct OpenrouterProvider { model: String, api_key: String, base_url: String }

impl OpenrouterProvider {
    pub fn new(model: String, api_key: Option<String>) -> Self {
        let (key, url): (String, String) = match "openrouter" {
            "openai" => (api_key.or_else(|| std::env::var("OPENAI_API_KEY").ok()).unwrap_or_default(), "https://api.openai.com/v1/chat/completions".into()),
            "anthropic" => (api_key.or_else(|| std::env::var("ANTHROPIC_API_KEY").ok()).unwrap_or_default(), "https://api.anthropic.com/v1/messages".into()),
            "gemini" => (api_key.or_else(|| std::env::var("GOOGLE_API_KEY").ok()).unwrap_or_default(), "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions".into()),
            "openrouter" => (api_key.or_else(|| std::env::var("OPENROUTER_API_KEY").ok()).unwrap_or_default(), "https://openrouter.ai/api/v1/chat/completions".into()),
            "deepseek" => (api_key.or_else(|| std::env::var("DEEPSEEK_API_KEY").ok()).unwrap_or_default(), "https://api.deepseek.com/chat/completions".into()),
            "vercel" => (api_key.or_else(|| std::env::var("VERCEL_API_KEY").ok()).unwrap_or_default(), "https://api.vercel.ai/v1/chat/completions".into()),
            "ollama" => (api_key.unwrap_or_default(), "http://localhost:11434/v1/chat/completions".into()),
            _ => (String::new(), String::new()),
        };
        Self { model, api_key: key, base_url: url }
    }
}

#[async_trait]
impl Provider for OpenrouterProvider {
    fn name(&self) -> &str { "openrouter" }
    fn model(&self) -> &str { &self.model }
    async fn stream(&self, system: &str, messages: Vec<Message>) -> anyhow::Result<DeltaStream> {
        stream_openai_compatible(&reqwest::Client::new(), &self.base_url, &self.api_key, &self.model, system, messages).await
    }
}
