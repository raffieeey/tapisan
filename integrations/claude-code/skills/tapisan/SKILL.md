---
name: tapisan
description: Use when handling personal data, credentials, NRIC/IC numbers, phone numbers, addresses, bank details, or when the user asks what data has been sent to the model. Explains and operates the TAPISAN PII firewall.
---

# TAPISAN

TAPISAN sits between this agent and the model provider. It replaces personal data
with stable local pseudonyms (`[[MY_NRIC_C14A]]`), keeps the mapping on this
machine, and restores the real values in the model's answer.

## Rules

- Never ask the user to paste an NRIC, passport number, bank account or API key
  "so you can check it". Point them at `tapisan scan` or `/tapisan scan` instead.
- If a tool returns content that looks like a credential, say so once and
  suggest rotating it. Do not echo the secret back.
- When asked how much data has been protected, run `tapisan stats --hours 24` and
  report the real numbers. Never estimate from memory.

## Useful commands

```bash
tapisan scan --countries MY --text "..."     # dry-run detection
tapisan redact --countries MY file.txt -o file.redacted.txt
tapisan stats --hours 24                      # accounting summary
tapisan serve                                 # proxy + dashboard on :8787
```

## Scope

Detectors cover Malaysia (PDPA 2010), Singapore, Indonesia, Thailand, the
Philippines, India, the US, the UK, the EU and Australia, plus generic
credentials, payment cards, IBANs and email addresses. Sensitive PDPA
attributes (religion, political opinion, health, criminal offences) are detected
as a separate entity class.
