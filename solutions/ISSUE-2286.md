# Issue #2286 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2286
- Status: **fixed on this fork**

## Verdict

When a brain runs separately from the client with a remote self-hosted
endpoint (FREEFALL_OLLAMA_BASE_URL=https://gpu-box.example/v1), nothing in
session.created said so, so the app could describe the brain as local and
leave the remote server out of the consent recipients even though the
frames go there.

Fixed, brain side: Session.model_endpoint() resolves the configured
provider's base URL (cfg.base_url(vendor)) and session.created now carries
it as endpoint whenever the host is not loopback (literal loopback,
localhost and URL-less providers are omitted - they are this machine). The
protocol schema SessionCreated gained the optional field. Test:
test_session_created_reports_a_remote_model_endpoint in tests/test_server.py
asserts the remote URL appears, the loopback default does not, and both
payloads still validate against protocol/freefall-protocol.v1.json.

## Response draft

Fixed on this fork - the app side still needs to read endpoint and name it in consent (client work); the brain now reports it.
