# Aggiunta di una sezione su gestione sicura delle variabili d'ambiente

**Date:** 2026-08-05 14:02 UTC
**File:** `data/wiki/pages/concepts/configuration-via-env.md`

## Rationale
Fornisce linee guida pratiche per proteggere le credenziali e i segreti, riducendo il rischio di esposizione accidentale e migliorando la sicurezza operativa di ECHO

## Change
**Removed:**
```python

```

**Added:**
```python
## Gestione sicura delle variabili d'ambiente

Ecco alcune best practice per trattare le variabili d'ambiente in modo sicuro:

1. **Non committare mai segreti**: assicurati che file come `.env` siano inclusi in `.gitignore` e non vengano mai aggiunti al repository.
2. **Usa un gestore di segreti**: quando possibile, utilizza soluzioni come HashiCorp Vault, AWS Secrets Manager o Azure Key Vault per memorizzare e recuperare le credenziali a runtime.
3. **Caricamento esplicito**: carica le variabili solo quando necessario, evitando di esporle a moduli non correlati.
4. **Validazione**: verifica la presenza e il formato delle variabili all'avvio dell'applicazione, fallendo in modo controllato se mancano valori critici.
5. **Rotazione periodica**: pianifica la rotazione regolare delle chiavi e delle password per limitare l'impatto di eventuali compromissioni.
6. **Logging sicuro**: non registrare mai il valore delle variabili sensibili nei log; usa placeholder come `***` se necessario.

Implementare queste pratiche aiuta a mantenere la riservatezza dei dati sensibili e a ridurre la superficie di attacco dell'infrastruttura ECHO.
```
