# Security policy

TAPISAN sits on the path between an agent and a model provider, so a bug in it
can mean personal data leaves the machine. I treat reports about that seriously.

## Reporting a vulnerability

Please report privately through GitHub: open the repository's **Security** tab
and choose **Report a vulnerability**. Do not open a public issue for anything
that could expose data.

Include the TAPISAN version, how you run it (library, proxy, or which agent
integration), and the smallest input that reproduces the problem. Use synthetic
values. Never send real NRICs, credentials or customer data, including in
screenshots.

I aim to acknowledge a report within a week. TAPISAN is maintained by one
person, so fixes are best effort, but a confirmed leak gets priority over
everything else.

## Supported versions

| Version | Supported |
|---|---|
| 1.4.x | yes |
| 1.3.x and older | no |

## What is stored, and how to delete it

In its default configuration TAPISAN never writes request text, response text or
any detected value to disk. Its database records only counts, timings and which
kinds of identifiers were found, so someone who opens it learns how much personal
data you processed, not what it was.

- The statistics database (`~/.tapisan/tapisan.db` by default) holds counters:
  entity types, character totals, host, provider, model and timings. It holds no
  prompt text, response text or credential, and it has no erasure API yet;
  delete the file to remove the history.
- The vault holds token-to-value mappings. By default it lives in memory for the
  life of the process. If you set `TAPISAN_VAULT_DB`, it persists as ciphertext
  with keyed digests. Its key lives in `~/.config/tapisan/` (mode 0600), never
  beside the database, because a key in the same directory protects a copied
  database and nothing else: backups and sync tools copy the directory. Set
  `TAPISAN_VAULT_KEY` to keep the key somewhere else entirely.
- `tapisan vault status` and `tapisan vault migrate` inspect the persistent
  vault. There is no per-subject erasure: a mapping disappears when its session
  is cleared or the store is deleted.

## In scope

- A value the detector does find that still reaches the provider through the
  proxy or an integration.
- A request that should have been blocked (redaction failure, unknown country
  pack, unusable vault) being sent anyway.
- Real values restored into a tool call that the restore policy should deny.
- Leaks from the vault file, the stats database or the dashboard, including
  script injection through recorded metadata.
- One session being able to restore another session's placeholders.

## Out of scope

- Data types the docs already list as unsupported or weak, such as names with no
  title or label, or text inside images sent inline to the proxy. Better
  detection is welcome as a normal issue or pull request.
- Traffic that never passes through TAPISAN, for example an agent uploading a
  file by its own route.
- Anyone with local access to the machine running the proxy. The threat model
  assumes the local machine is trusted; see
  [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).
