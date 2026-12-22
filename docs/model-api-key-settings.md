# Model API Key Settings: UI and Technical Architecture

Status: **Design proposal**. The behavior described here is the target design; the
implementation and user-facing README changes land in follow-up commits.

## 1. Goal

Move LLM provider credentials out of process environment variables and make
**Freefall > Settings > Models** the explicit, single place where users add,
verify, replace, and remove model API keys.

### Principles

- **One source of truth:** the app's credential store is authoritative for keys
  used by the app and the brain it starts.
- **No LLM keys in environment variables:** no provider key is injected into the
  child brain's environment or inherited from the user's shell. Non-secret
  settings (provider, model, base URLs, timeouts) keep their existing config and
  environment support.
- **Secrets only in the OS credential store at rest:** macOS login Keychain;
  the app shows status only, never a saved key value.
- **Least exposure:** a brain receives only the keys needed for the selected
  planner, decision model, Live model, speech-to-text, and safety check.
- **Explicit UI:** users see provider names and purposes, not environment
  variable names such as `ZHIPU_CODING_API_KEY`.

## 2. Current state and problems

Today the app already stores pasted keys in the macOS Keychain, but the
architecture still exposes environment variables:

1. `BrainLaunch.childEnvironment` injects selected Keychain keys as `*_API_KEY`
   environment variables into the child brain process and sets
   `FREEFALL_APP_KEYS`.
2. Python reads keys with `Config.api_key(vendor)` from `os.environ` through
   `key_envs`; providers, deciders, Live backends and speech-to-text all call
   that helper.
3. Settings > Models shows a raw `Key` picker whose entries are environment
   variable names (`OPENAI_API_KEY`, `ZHIPU_CODING_API_KEY`, ...). It does not
   tell users which provider or feature each key belongs to.
4. The CLI, headless servers, and docs rely on `.env`/shell exports and
   `--key-env`.

This creates hidden prerequisites, makes it easy to leak keys into unrelated
processes, and couples UI labels and Keychain accounts to environment names.

## 3. Technical architecture

### 3.1 Credential model

Introduce a small credential catalog shared by the app and Python:

```swift
public struct CredentialID: Hashable, Sendable {
    public let rawValue: String        // stable id: "openai", "qwen", "zhipu-coding"
}
```

Each entry contains:

- `id`: canonical provider credential id (`openai`, `anthropic`, `gemini`,
  `openrouter`, `deepseek`, `qwen`, `moonshot`, `zhipu`, `zhipu-coding`,
  `doubao`, `minimax`, `minimax-plan`, `vercel`; plus local/no-key providers).
- `displayName`: "OpenAI", "Qwen / Alibaba Cloud", "GLM Coding Plan", ...
- `keyHint`: URL/instructions shown next to the field.
- `roles`: which features may consume it (planner, decider, live, speech, safety).
- `vendor`: the Python provider vendor id used to resolve `config.api_key(vendor)`.
- Optional validation route (`GET /models` or equivalent) used by the existing
  key checker.

The catalog is pure data with unit tests, so the Python registry and Swift UI
cannot drift on IDs or aliases.

### 3.2 Credential store

The app owns a `CredentialStore` abstraction:

```swift
protocol CredentialStore {
    func status(for id: CredentialID) -> CredentialStatus // missing/saved/verified
    func read(for id: CredentialID) -> String?             // for session delivery only
    func save(_ value: String, for id: CredentialID) throws
    func delete(for id: CredentialID) throws
}
```

macOS implementation: `KeychainCredentialStore` using the Security framework,
one generic-password item per credential in service `ai.freefall.app`.

- New canonical account names are stable credential ids (for example
  `credential:openai`). On first launch, existing items saved under legacy
  `*_API_KEY` accounts are read once, rewritten under the canonical account,
  and the legacy item is removed only after the rewrite succeeds.
- `kSecAttrAccessibleWhenUnlocked`; no key material is written to
  `UserDefaults`, TOML, JSON, logs or history.
- The UI never reveals a saved value; it can only replace or remove it.
- `KeyCheck` remains the validation path: a free `GET /models` (or provider
  equivalent) using the typed key, with the same verdicts
  (`valid`/`limited`/`refused`/`unreachable`/`notVerified`). New UI uses
  "Check and save" and only offers "Save without checking" after an
  unreachable/refused result, as onboarding does today.

### 3.3 App-to-brain delivery

The app-started brain no longer receives LLM keys in its environment.

1. `BrainLaunch.childEnvironment` stops adding `*_API_KEY` and
   `FREEFALL_APP_KEYS`. It keeps stripping inherited `*_API_KEY` variables so
   the app never accidentally passes a shell key to the brain. (The owner
   token and non-secret runtime variables remain as today.)
2. The app and brain already authenticate the local session with the owner
   token and HMAC proof in `session.create`. After that proof, the app sends a
   versioned, session-scoped credential map in the create/update message:

   ```json
   {
     "credentials": {
       "version": 1,
       "values": {
         "openai": "…",
         "zhipu-coding": "…"
       }
     }
   }
   ```

   Only providers required by the current settings are included: planner,
   structured decider, Live provider, speech-to-text, and the OpenAI safety
   check. A sanitized `credentials_updated` event carries ids/status only,
   never values.
3. The brain keeps the map in a per-session `SessionCredentials` object, not in
   `Config`, `os.environ`, the public config dump, or disk. Provider factories
   resolve keys through a `CredentialResolver` injected into the session; the
   resolver checks the session map first. For app-owned sessions it has no
   environment fallback.
4. When the map changes (key saved/replaced/deleted, provider changed), the app
   sends a fresh map or restarts the brain/session using the existing
   `settingsChange` path. Closing a session drops the map.
5. Every delivered key is registered with the redactor as a secret value so
   provider error text, logs, and overlay notices scrub it even if a vendor
   echoes it back.
6. Unauthenticated or external clients cannot set credentials for the app's
   session. A brain not started by the app uses its own local credential
   store (section 3.4) and the app tells the user that keys stay with that
   external brain.

Wire compatibility: the `credentials` field is optional and versioned. New
clients/brain understand it; an old brain returns an unsupported-field error
rather than silently using a missing key. The bundled app and brain ship
together, and the app shows an actionable "update the brain" message for a
mismatched external brain.

### 3.4 CLI and headless processes

Environment variables are not a supported source of LLM keys after migration.
Non-secret settings keep using `FREEFALL_*` variables and `freefall.toml`.

- Add `freefall keys set <credential-id>`, `freefall keys status`, and
  `freefall keys remove <credential-id>`. Values are read from a hidden
  terminal prompt or stdin, never from a command-line argument (to avoid shell
  history/process listings). On macOS they use the login Keychain; Windows and
  Linux use the platform credential store through one narrow `CredentialStore`
  client.
- `Config.api_key` resolves from the injected `CredentialResolver`; the
  environment reader and `--key-env` are removed. Test fixtures inject explicit
  test double resolvers rather than `monkeypatch.setenv`.
- `.env.example` and README examples stop listing provider keys. Only
  non-secret settings remain in `.env.example`.
- `freefall doctor` reports credential ids saved/missing through the store
  (never values), and its fixes point to Settings > Models (app) or
  `freefall keys set` (CLI).

### 3.5 Security properties

- Keys never appear in `brain.log`, session JSONL, MCP results, config dumps,
  crash reports generated by Freefall, or UI text beyond the write-only field.
- Keys never transit anything except localhost WebSocket after owner-token
  proof, or the direct provider HTTPS request.
- The app never imports environment keys into its own Keychain or session.
- Memory is cleared/dropped when a session ends; restarting the app drops all
  in-memory copies.
- Provider errors and redaction are tested with synthetic keys for every
  credential id.

## 4. UI design: Settings > Models

Replace the raw environment-name key picker with a provider-oriented layout.

```text
Settings > Models
┌────────────────────────────────────────────────────────────────────┐
│ Model                                                              │
│  Provider:  [ GLM Coding Plan ▾ ]     Model: [ glm-5.3-flash     ] │
│  Status:    ● Ready — key saved in Keychain                        │
│  [ Test model ]                                                    │
│                                                                    │
│  Your key for GLM Coding Plan                                     │
│  Status:    ✓ Saved in Keychain (verified)                         │
│  [ Replace key ]   [ Remove ]                                      │
│  Get a key at bigmodel.cn/coding-plan/...                          │
│  Used by: planner · your voice still stays on the normal plan      │
├────────────────────────────────────────────────────────────────────┤
│ Other providers                                                    │
│  ● OpenRouter         Key saved      [ Manage ]                    │
│  ○ OpenAI             No key         [ Add key ]                   │
│  ○ Anthropic          No key         [ Add key ]                   │
│  ○ Qwen / Alibaba     Key saved      [ Manage ]                    │
│  ── Local / Demo providers need no key ──                          │
├────────────────────────────────────────────────────────────────────┤
│ How keys are used                                                  │
│  Planner: GLM Coding Plan ✓                                        │
│  Live: Google Gemini ✓                                             │
│  Speech to text: local Qwen3-ASR ✓ (no key needed)                 │
│  Safety check: local offline ✓                                     │
└────────────────────────────────────────────────────────────────────┘
```

Key entry sheet:

```text
┌──────────────────────────────────────────────┐
│ Add key for GLM Coding Plan                  │
│ Paste the plan key from bigmodel.cn/...       │
│ [ ••••••••••••••••••••••• ]  (SecureField)   │
│ [ Check and save ]   [ Cancel ]               │
│ Result: ✓ Key checked and saved in Keychain   │
└──────────────────────────────────────────────┘
```

Details:

- Provider picker groups: **Plans** (GLM Coding Plan, MiniMax M Plan),
  **Global** (OpenRouter, OpenAI, Anthropic, Gemini), **Chinese providers**
  (DeepSeek, Qwen, Kimi, Zhipu GLM, Doubao, MiniMax), **Local** (Ollama, LM
  Studio, vLLM, custom), **Demo**.
- The selected model card shows `Needs API key` and a primary **Add key**
  action when the selected provider has no saved credential; selecting a model
  with no key never falls back to an environment variable.
- Provider rows show display name, status (`No key`, `Saved`, `Verified`,
  `Local — no key needed`), and a single manage action. Raw env var names and
  `.env` hints are not shown.
- The "How keys are used" matrix explains why an OpenAI key may be requested
  for voice/safety even when the planner is another provider.
- Accessibility: every status has text plus icon (never color alone), fields
  have labels/hints, destructive remove asks for confirmation and explains
  whether the running brain will restart.
- Onboarding reuses the same provider/key components and copy, so there is one
  UI implementation.
- If a key is replaced or removed while the brain is running, the existing
  settings-change flow restarts/reconnects the brain; the UI shows a short
  "Brain restarted to use the updated key" note.

## 5. Migration and documentation updates

1. **One-time Keychain migration** from legacy `*_API_KEY` items to canonical
   credential ids; keep a settings backup/report helper able to scrub both
   legacy and canonical account names from old logs.
2. **Environment variables:** remove all LLM key reads/injection. Keep
   non-secret `FREEFALL_*` variables (provider/model/base URL/timeouts) and
   `.env.example` entries only for those. Remove `--key-env` and all `.env`
   key examples.
3. **Docs to update when implementation lands** (this design doc is the source
   of truth):
   - `README.md`: "Use any model" and "What leaves your computer" key sections;
     CLI key examples and provider setup; replace env exports with
     `Settings > Models` and `freefall keys set <id>`.
   - `docs/what-leaves-your-computer/index.html` and related site copy: keys
     live in Keychain/OS credential store and are delivered only over the
     owner-authenticated localhost session; no environment variables.
   - `.env.example`: non-secret settings only.
   - Release notes and `CONTRIBUTING.md`/testing docs: test credentials use
     injected resolvers, not process env.
4. **CLI/headless migration message:** when `doctor` or a missing-key error
   finds a legacy environment variable, print a one-time warning naming only
   the variable name and pointing to `freefall keys set <id>`; never read its
   value as a credential.

## 6. Implementation plan

1. **Catalog + store:** add credential catalog/IDs, `CredentialStore`, Keychain
   implementation, legacy migration, and tests.
2. **UI:** rebuild Settings > Models around provider cards, key sheet,
   check-and-save statuses, usage matrix, accessibility labels; reuse in
   onboarding.
3. **Session delivery:** extend protocol `session.create`/update with versioned
   credentials, owner-only enforcement, Python `SessionCredentials` resolver,
   redaction registration, provider/decider/Live/STT wiring, restart behavior.
4. **Remove env path:** delete key injection from `BrainLaunch`, remove
   env-based `Config.api_key`/`key_envs`/`--key-env`, add `freefall keys`
   commands and platform credential client, update `doctor` and error text.
5. **Docs + release:** update README/site/.env/release notes; run full Python,
   Swift, UI self-test, live provider ping, and Keychain migration tests.

### Test plan

- Swift: catalog/Keychain store tests, legacy migration, Settings > Models view
  logic, key check statuses, session create payload only includes needed ids,
  no LLM key in child env, accessibility/contrast checks.
- Python: session credential resolver, no env fallback in app-owned sessions,
  redaction of delivered keys, missing-key errors, CLI `keys` command,
  migration warning, provider/Live/STT/decider coverage.
- Integration: app-owned brain with no inherited keys and no key env succeeds
  for a provider after Settings > Models save; removing the key stops provider
  use immediately; external/CLI brain uses local credential store.
- Security: dump `Config.public_dict()`, logs, session records and error text
  and assert no synthetic key appears.
