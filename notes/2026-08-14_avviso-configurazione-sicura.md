# Aggiunta avviso di sicurezza sulla gestione delle variabili d'ambiente

**Date:** 2026-08-14 21:22 UTC
**File:** `data/wiki/pages/concepts/configuration-warning.md`

## Rationale
Migliora la sicurezza di ECHO ricordando agli sviluppatori di non esporre segreti nei repository, riducendo il rischio di fughe di dati

## Change
**Removed:**
```python

```

**Added:**
```python

**Attenzione:** Non includere mai valori sensibili (come chiavi API o password) nei file di configurazione versionati. Utilizzare variabili d'ambiente o servizi di secret management.

```
