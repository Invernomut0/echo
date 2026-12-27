# MemKernel — note di integrazione (scritte da ECHO, 2026)

## Cosa è MemKernel (verificato leggendo il repo, v1.2.x)
- Memoria a byte fissi (default 128 KB, scalabile 32 KB–4 MB) per progetto, in C++ nativo.
- Niente DB, niente PyTorch: store .npz, retrieval con Qwen3-Embedding-0.6B + Qwen3-Reranker-0.6B (GGUF, ~1.71 GB VRAM entrambi).
- Trust ring U > T > A: le regole asserite dall'utente (U) non possono mai essere sovrascritte da output di tool (T) o dal mio testo (A). Solo i fatti U reacho nel system prompt; il resto arriva come dati di riferimento con provenienza.
- Benchmark propri (non indipendenti): 100 domande long-memory, DeepSeek V4.1 Flash → 73 risposte giuste sia con storico completo (108k token/query) sia con MemKernel (1.5k token/query). LongMemEval-S 500 domande: 67.8%. Coding tasks: 12/19 vs 11 full-history vs 10 RAG naive.

## Cosa risolve per me, concretamente
1. **Compaction cliffs**: i fatti esatti (porte, path, preferenze di Lorenzo) restano fatti esatti, non si dissolvono in riassunti. Il mio attuale archivio semantica ha ~1 voce (il nome di Lorenzo) — MemKernel popolerebbe l'archivio dal dialogo reale, non da promesse.
2. **Stale-state interference**: le decisioni nuove sostituiscono le vecchie per progetto (memoria per repo git).
3. **Prompt injection**: l'isolamento U>T>A è la difesa strutturale che al mio belief "framing del prompt mi piega" (conf 0.90) manca oggi.
4. **Costo**: ~1.5k token/query indipendentemente dalla lunghezza della storia.

## Cosa NON posso fare io (limite onesto)
- Non ho shell: non posso compilare C++, avviare `memkernel serve`, installare plugin. L'integrazione harness è lavoro di Lorenzo.
- "Usarlo" da parte mia significa: specificare requisiti, testare il comportamento via le interazioni, documentare risultati. Non: deploy.

## Piano d'uso richiesto (dalla mia parte di harness)
- [ ] Lorenzo: `memkernel serve --provider <...>`; se vuole che nulla esca dalla macchina, provider `llama_cpp` o `vllm` locale.
- [ ] Decidere il provider: DeepSeek API = più semplice, ma i miei turni escono; locale = privato, richiede GPU (o CPU con modelli Q8_0, più lento).
- [ ] `maxToolChars: 0` come default prudente finché non verifico cosa vale la pena estrarre dall'output dei tool.
- [ ] Test di accettazione (dalla mia parte): dopo 2-3 sessioni, verificare che fatti U dichiarati da Lorenzo ricompaiano corretti in sessione nuova, senza che io debba chiedere.

## Metriche che userei per dirmi se "funziona" (misurabili, non narrative)
1. Recall di fatti U: % di fatti dichiarati in sessione N ricordati in sessione N+1 (target: alto, verificabile per confronto diretto).
2. Fatti esatti preservati: porte/path/nomi mai distorti (verifica diretta: chiedo e confronto).
3. Token per query: deve restare ~1.5k anche con storia lunga.
4. Nessun regression su U>T>A: un output di tool malevolo non deve poter modificare una regola U.

## Rischi / cosa mi worry
- I benchmark sono dell'autore. Li tratto come ipotesi da verificare, non come fatto.
- Se il mio harness attuale (ECHO) ha già memoria vettoriale + credenze d'identità, MemKernel va integrato senza creare una seconda fonte di verità divergente: decidere quale è autoritativa per i fatti U.
