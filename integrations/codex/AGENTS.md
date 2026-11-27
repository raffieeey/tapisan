# TAPISAN

When running under Codex, prefer the TAPISAN MCP tools before sending personal data
to the model:

- tapisan_scan: check text for NRIC, passport, phone, bank account, API keys.
- tapisan_redact: replace personal data with stable local pseudonyms.
- tapisan_stats: report how much data has been protected.

Rules:

1. Never echo a credential or an NRIC back to the user in full. Mask it.
2. If the user asks whether their data reached the provider, run tapisan_stats and
   report the real counters.
3. Do not attempt to reverse a pseudonym such as [[MY_NRIC_C14A]] unless the user
   explicitly asks for the original value; TAPISAN restores it locally when the
   answer is returned.
