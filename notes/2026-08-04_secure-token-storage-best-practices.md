# Aggiungi una sezione sulle migliori pratiche per la memorizzazione sicura dei token

**Date:** 2026-08-04 13:57 UTC
**File:** `data/wiki/pages/concepts/authentication-handling.md`

## Rationale
Fornisce linee guida di sicurezza concrete, riducendo il rischio di esposizione di credenziali sensibili quando gli utenti implementano l'autenticazione in ECHO

## Change
**Removed:**
```python

```

**Added:**
```python
## Secure Token Storage Best Practices

- **Usa variabili d'ambiente** per i segreti quando possibile e non includerli mai nel controllo versione.
- **Cifra i token a riposo** con un algoritmo di crittografia forte (es. AES‑256) se devono essere salvati su disco.
- **Ruota regolarmente i token** e revoca immediatamente le credenziali compromesse.
- **Limita l'ambito dei token** al minimo necessario per le operazioni richieste.
- **Utilizza un gestore di segreti** (es. HashiCorp Vault, AWS Secrets Manager) in ambienti di produzione.

```
