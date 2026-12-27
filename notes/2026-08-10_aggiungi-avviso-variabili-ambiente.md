# Aggiunta di una sezione di avviso sulla gestione sicura delle variabili d'ambiente

**Date:** 2026-08-10 14:52 UTC
**File:** `data/wiki/pages/concepts/configuration-warning.md`

## Rationale
Fornire linee guida chiare su come gestire le variabili d'ambiente riduce il rischio di esposizione di credenziali sensibili, migliorando la sicurezza operativa di ECHO

## Change
**Removed:**
```python

```

**Added:**
```python

## Gestione sicura delle variabili d'ambiente

- **Non includere** credenziali o chiavi API direttamente nel codice sorgente.
- Utilizzare il file `.env` per definire le variabili e assicurarsi che **non sia tracciato** dal versionamento (es. aggiungere `.env` a `.gitignore`).
- Quando possibile, impiegare **segreti gestiti** dal sistema di orchestrazione (es. Docker secrets, Kubernetes secrets) invece di variabili d'ambiente tradizionali.
- Limitare i permessi di lettura del file `.env` solo agli utenti e processi strettamente necessari.
- Validare la presenza di variabili obbligatorie all'avvio dell'applicazione e fallire in modo esplicito se mancano.

```
