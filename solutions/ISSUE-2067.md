# Issue #2067 — 能不能支持自定义API来源

- Upstream: https://github.com/walidboulanouar/freefall/issues/2067
- Status: **triage**

## Verdict

Request (in Chinese): support non-standard API vendors - a
user-entered API address, key and API format - instead of the fixed
vendor list. The project already has `openai-compatible:<model>` with a
configurable base URL and key, which covers OpenAI-shaped custom
endpoints; the gap is discoverability and any non-OpenAI shapes.

## Response draft

You can do most of this today: `--provider openai-compatible:your-model`
with `FREEFALL_BASE_URL` (or `base_urls` in freefall.toml) and the
matching key env points Freefall at any OpenAI-shaped endpoint - that is
exactly the 'unconventional API' path. What is missing is a friendlier
way to set it (a Settings field for base URL + format) and support for
non-OpenAI request shapes (Gemini-style is already a separate provider).
If your API is OpenAI-shaped, try the compatible provider and tell us
what breaks; a Settings UI for base URL would be a welcome PR.
