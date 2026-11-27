---
description: Show TAPISAN privacy statistics for the current machine
allowed-tools: Bash(tapisan:*)
---

Show the operator the TAPISAN privacy accounting summary.

Run:

```bash
tapisan stats --hours 24
```

Then report, in at most five bullet points:

- requests inspected
- sensitive spans detected
- protected characters and protection percentage
- residual (leaked) characters, if any
- estimated tokens avoided

If the command fails because TAPISAN is not installed, say so plainly and give the
install command (`pip install -e .` in the TAPISAN repo). Do not invent numbers.
