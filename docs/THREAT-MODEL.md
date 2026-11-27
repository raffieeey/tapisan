# Threat model

TAPISAN is a beta local control for reducing exposure of detected text to a model provider. It depends on the agent using the configured interception path and on recognizers finding the data. See [evaluation](EVALUATION.md) for measured detector limits.

## Assets and boundaries

| Asset | Location | Exposure |
|---|---|---|
| Original request text | Agent and TAPISAN process memory | A process or host compromise can expose it. |
| Reversible mappings | Memory by default; optional encrypted SQLite vault | Mappings can re-identify values. |
| Provider request and response | Proxy, network and provider | The provider sees any missed or intentionally retained content. |
| Provider credentials | Request headers in transit | A compromised process or endpoint can expose them. |
| Statistics | Local SQLite database | Counters and metadata can reveal activity patterns. |

The proxy binds to loopback by default and has no authentication. It answers only requests whose `Host` is a loopback name or the configured bind address, refuses any request with a non-loopback `Origin`, and grants no CORS access, so a web page cannot use it through DNS rebinding or a cross-origin request. Other local users or processes that can reach its port can still call it. Do not expose it on a public interface without a separate access control. TLS applies when the configured upstream URL uses HTTPS; an operator can configure another upstream.

## Request protection

The proxy scans content-bearing strings in JSON requests. It skips protocol fields and the structural keys of tool schema definitions (`tools`, `functions`, `tool_choice`, `response_format`); a tool's input or arguments are scanned in full whatever their keys are called. A non-empty body that is not valid JSON, whatever its `Content-Type`, is refused, so multipart uploads cannot go through an enabled proxy. JSON with a duplicate key is refused at the top level, because the parsed view would drop a value that the forwarded text still carries. Embedded in a string, such a document is decoded with every pair kept, each value is scanned with its key as context like any embedded document, and the pairs are written back with the duplicates; a document whose output a JSON parser would still read personal data from is refused. The base64 payload of an image, PDF, audio or video data URL is not inspected; text after the payload is. The request path and query are percent-decoded and scanned, and any detected entity, of any sensitivity, refuses the request. Direct traffic that bypasses the proxy is outside this control.

The analyzer raises if a recognizer fails by default. For an enabled proxy, invalid JSON is refused with HTTP 400 and a local redaction failure is refused with HTTP 500 rather than forwarded. This does not cover deliberately disabled protection. The analyzer's `strict=False` option explicitly permits skipping a failing recognizer.

Long strings are scanned in overlapping windows with offsets mapped to the original text. Boundaries and available context can still affect a match. The private-key recognizer captures supported PEM-style blocks through an end marker or the end of the input within its bounded pattern; it is not a guarantee that every key format or arbitrarily long key is detected.

## Vault and restoration

`Vault` keeps session-scoped mappings in memory. The proxy names a session from `X-Tapisan-Session` (or `default`) together with a SHA-256 digest of the client's `Authorization` and `x-api-key` headers, so a client restores only placeholders created for a client sending the same credential. A client that sends no credential shares the bare session name with every other such client. A session name alone is a namespace, not an authentication credential. When a credential rotates, placeholders created under the old one are no longer restored.

The optional `SqliteVault` encrypts values with AES-256-GCM and binds ciphertext to its session, entity slug and token. A keyed HMAC digest supports lookup without a plaintext lookup column. Session IDs, entity types, tokens and timestamps remain visible in the database. Access to both the database and its key allows recovery; process memory and old backups also need protection. The persistent vault requires the optional `cryptography` dependency.

User-facing response text can be restored locally. Tool-call arguments are restored only for names on the allowlist in `Policy.restore_tools`. `TAPISAN_RESTORE_TOOLS` or `tapisan serve --restore-tools` configures names and globs. The default includes selected file and user-interaction tools, but not shell, HTTP, browser, messaging, MCP, unknown or unnamed tools. Matching trusts the tool name. An allowlisted tool can write a real value to a file that a later tool sends elsewhere, so this is not a defence against a compromised agent.

The MCP scan tool returns types and offsets rather than matched text. The MCP redaction tool returns redacted text and statistics without a mapping or original-value field. Missed data may still appear in redacted text. The local HTTP scan and redaction APIs have different response formats and should be treated as sensitive endpoints.

## Other controls and limits

- The dashboard escapes displayed event and entity fields before inserting them into HTML. Access to the local service and integrity of its files remain operator responsibilities.
- Statistics record counts and metadata rather than prompt or response text. Host, provider, model, session identifiers and timing can still reveal information; do not put personal data in metadata fields.
- A residual re-scan is detector-relative. A zero count does not prove that no personal data was sent.
- OCR is available separately, but images inside agent traffic are not OCR-scanned by the proxy.
- Redaction cannot prevent disclosure through another channel, a malicious plugin, compromised host memory or a provider's subsequent handling of received data.
- Response-stream restoration can delay a partial token. Resume numbering and event-draining limits are documented in [evaluation](EVALUATION.md).

Pseudonyms are reversible while the relevant vault mapping is available. Treat the mapping and any source data as sensitive, and consult [PDPA](PDPA.md) for the Malaysian legal context.
