# Aggiungi una sezione su come gestire in modo sicuro le variabili d'ambiente Bash

**Date:** 2026-08-17 03:48 UTC
**File:** `README.md`

## Rationale
Fornisce linee guida pratiche per gli sviluppatori che creano script Bash, riducendo il rischio di esposizione di dati sensibili e risponde al tema di curiosità corrente

## Change
**Removed:**
```python

```

**Added:**
```python
## Bash Environment Variable Handling

When writing Bash scripts for ECHO integrations, avoid exposing sensitive data through environment variables. Use the `.env` file for secrets and reference them securely in scripts. Example:

```bash
#!/usr/bin/env bash
source .env
my_secret="${MY_SECRET}"
# use $my_secret safely
```

This practice reduces the risk of accidental leakage in logs or process listings.

```
