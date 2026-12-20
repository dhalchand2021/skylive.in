# Upstream #169: Add LLMTR as a provider

https://github.com/walidboulanouar/freefall/issues/169 · Status: **triage**

---

**Body:** one line — "Add LLMTR as a provider" with no links/config details.

**Response draft:** Could you share what LLMTR is (docs/repo link) and one OpenAI-compatible base URL + auth scheme? If it speaks the OpenAI API dialect, no new provider class is needed: users can already point `openai-compatible:<model>` at any gateway (`README` FAQ), and adding a first-class entry would follow `providers/openrouter.py` as the template. Happy to take a PR along those lines.
