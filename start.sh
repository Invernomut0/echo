#!/usr/bin/env bash
set -euo pipefail

# ── PROJECT ECHO — dev launcher ───────────────────────────────────────────────
# Avvia backend (FastAPI :8000) e frontend Vite (:5173) in parallelo.
# Ctrl+C termina entrambi i processi.
#
# Deve funzionare anche con la bash 3.2 di macOS: niente `wait -n`, e niente
# `(( i++ ))` come comando a sé (con i=0 restituisce 1 e `set -e` chiude lo script).
# ─────────────────────────────────────────────────────────────────────────────

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 127.0.0.1 e non localhost: su macOS localhost prova prima ::1, dove può rispondere
# un altro server, mentre uvicorn qui ascolta solo su IPv4.
BACKEND_URL="http://127.0.0.1:8000"
BACKEND_WAIT_S=60

# Node (Homebrew) richiesto da Vite 5+
export PATH="/opt/homebrew/bin:$PATH"
export BROWSER=none

# ── colori ────────────────────────────────────────────────────────────────────
CYAN='\033[0;36m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; RESET='\033[0m'

echo -e "${CYAN}"
echo "  ███████╗ ██████╗██╗  ██╗ ██████╗ "
echo "  ██╔════╝██╔════╝██║  ██║██╔═══██╗"
echo "  █████╗  ██║     ███████║██║   ██║"
echo "  ██╔══╝  ██║     ██╔══██║██║   ██║"
echo "  ███████╗╚██████╗██║  ██║╚██████╔╝"
echo "  ╚══════╝ ╚═════╝╚═╝  ╚═╝ ╚═════╝ "
echo -e "${RESET}"
echo -e "${GREEN}  Persistent Cognitive Architecture — dev mode${RESET}"
echo ""

# ── gestione segnali ─────────────────────────────────────────────────────────
BACKEND_PID=""
FRONTEND_PID=""
GUARD_PID=""

# ── rete ─────────────────────────────────────────────────────────────────────
# Di default ECHO risponde solo a questo computer. Con ECHO_LAN=1 è raggiungibile dalla
# rete locale, ma solo con API_TOKEN impostato: chi arriva all'API può usare i tool.
BIND_HOST="127.0.0.1"
if [[ "${ECHO_LAN:-0}" == "1" ]]; then
    if [[ -z "${API_TOKEN:-}" ]] && ! grep -qE '^API_TOKEN=.+' "$PROJECT_ROOT/.env" 2>/dev/null; then
        echo -e "${RED}✗  ECHO_LAN=1 richiede API_TOKEN in .env (genera: openssl rand -hex 24)${RESET}" >&2
        exit 1
    fi
    BIND_HOST="0.0.0.0"
    export ECHO_LAN
fi

cleanup() {
    local code=${1:-0}
    # Un secondo Ctrl+C interrompe subito, senza rientrare qui.
    trap - SIGINT SIGTERM
    echo ""
    echo -e "${YELLOW}⏹  Arresto processi...${RESET}"
    # Il guardiano per primo: vedrebbe la chiusura come un guasto da riparare.
    [[ -n "$GUARD_PID"    ]] && kill "$GUARD_PID"    2>/dev/null || true
    [[ -n "$BACKEND_PID"  ]] && kill "$BACKEND_PID"  2>/dev/null || true
    [[ -n "$FRONTEND_PID" ]] && kill "$FRONTEND_PID" 2>/dev/null || true
    wait 2>/dev/null || true
    echo -e "${GREEN}✓  Tutto fermo. Arrivederci.${RESET}"
    exit "$code"
}
trap 'cleanup 0' SIGINT SIGTERM

die() {
    echo -e "${RED}✗  $1${RESET}" >&2
    cleanup 1
}

# ── prerequisiti ─────────────────────────────────────────────────────────────
for _cmd in uv npm curl; do
    command -v "$_cmd" >/dev/null 2>&1 || die "Comando '$_cmd' non trovato nel PATH."
done
# Presente nel PATH non basta: dopo un aggiornamento parziale di Homebrew node può
# non avviarsi ("Library not loaded"), e con lui frontend e server MCP via npx.
if ! _node_err=$(node --version 2>&1); then
    echo "$_node_err" | head -n 3 >&2
    die "Node non si avvia. Prova: brew update && brew upgrade node  (se non basta: brew reinstall node)"
fi
if [[ ! -f "$PROJECT_ROOT/.env" ]]; then
    echo -e "${YELLOW}  ⚠  File .env non trovato: uso i valori di default (vedi .env.example).${RESET}"
fi

# ── libera le porte occupate ─────────────────────────────────────────────────
# Solo i processi in ascolto: senza -sTCP:LISTEN lsof elenca anche i client
# collegati, e lo script terminava il browser aperto sulla pagina di ECHO.
_port_pids() {
    lsof -nP -t -iTCP:"$1" -sTCP:LISTEN 2>/dev/null || true
}

_kill_port() {
    local port=$1 pids i=0
    pids=$(_port_pids "$port")
    [[ -z "$pids" ]] && return 0
    echo -e "${YELLOW}  ⚠  Porta $port occupata — termino PID $(echo $pids)${RESET}"
    echo "$pids" | xargs kill -TERM 2>/dev/null || true
    # aspetta fino a 5s che si liberi, poi forza
    while [[ -n "$(_port_pids "$port")" && $i -lt 10 ]]; do
        sleep 0.5
        i=$((i + 1))
    done
    pids=$(_port_pids "$port")
    if [[ -n "$pids" ]]; then
        echo "$pids" | xargs kill -9 2>/dev/null || true
    fi
    return 0
}

_kill_port 8000
_kill_port 5173

# ── dipendenze ───────────────────────────────────────────────────────────────
cd "$PROJECT_ROOT"
echo "  Risoluzione dipendenze..."
if ! uv lock --quiet; then
    echo -e "${YELLOW}  ⚠  'uv lock' non riuscito (rete assente?): provo con il lock esistente.${RESET}"
fi

# MemKernel (la memoria delle risposte) è un pacchetto a parte, con una versione per ogni
# sistema: se qui non si può installare, ECHO parte lo stesso con la sua memoria.
if ! uv sync --quiet --inexact --extra memkernel --extra dev; then
    echo -e "${YELLOW}  ⚠  MemKernel non installato: ECHO userà la sua memoria.${RESET}"
fi

# ── opencode-mcp needs OPENCODE_SERVER_PASSWORD in env to suppress ServeError ──
# Token stabile derivato dall'hostname. cksum e non md5sum: è POSIX, c'è anche su macOS.
if [[ -z "${OPENCODE_SERVER_PASSWORD:-}" ]]; then
    export OPENCODE_SERVER_PASSWORD="echo-$(hostname | cksum | cut -d' ' -f1)"
fi

# ── backend ──────────────────────────────────────────────────────────────────
echo -e "${CYAN}▶  Backend${RESET}  →  $BACKEND_URL"
echo -e "           →  $BACKEND_URL/docs  (Swagger)"
# Process substitution e non pipe: così $! è il backend e non `sed`.
uv run uvicorn echo.api.server:app \
    --host "$BIND_HOST" \
    --port 8000 \
    --reload \
    --reload-dir src/echo \
    --log-level info \
    > >(sed 's/^/  [backend] /') 2>&1 &
BACKEND_PID=$!

# ── guardiano ────────────────────────────────────────────────────────────────
# Mette in opera le modifiche che ECHO fa al proprio codice e le annulla se la nuova
# versione non parte. Sta in un processo a parte: una versione rotta non può ripararsi.
uv run --no-sync python scripts/echo_guard.py > >(sed 's/^/  /') 2>&1 &
GUARD_PID=$!

# ── attendi che il backend sia pronto ────────────────────────────────────────
echo "  Attendo backend (max ${BACKEND_WAIT_S}s)..."
_ready=0
_deadline=$((SECONDS + BACKEND_WAIT_S))
while [[ $SECONDS -lt $_deadline ]]; do
    if curl -sf --max-time 2 "$BACKEND_URL/health" >/dev/null 2>&1; then
        _ready=1
        break
    fi
    kill -0 "$BACKEND_PID" 2>/dev/null || die "Il backend si è chiuso durante l'avvio: l'errore è nelle righe [backend] qui sopra."
    sleep 1
done

if [[ $_ready -eq 1 ]]; then
    echo -e "${GREEN}  ✓  Backend pronto${RESET}"
    # In background: un modello lento o irraggiungibile non deve fermare l'avvio.
    (
        _llm=$(curl -s --max-time 45 "$BACKEND_URL/health/llm" 2>/dev/null || true)
        case "$_llm" in
            *'"available":true'*) echo -e "${GREEN}  ✓  Modello raggiungibile${RESET}" ;;
            *) echo -e "${RED}  ✗  Il modello non risponde: la chat non funzionerà.${RESET}"
               echo    "     ${_llm:-nessuna risposta da /health/llm}" ;;
        esac
    ) &
else
    echo -e "${YELLOW}  ⚠  Il backend non risponde dopo ${BACKEND_WAIT_S}s: controlla le righe [backend]. Avvio comunque il frontend.${RESET}"
fi

# ── frontend ─────────────────────────────────────────────────────────────────
echo -e "${CYAN}▶  Frontend${RESET} →  http://localhost:5173  (LAN: vedi l'output di Vite)"
cd "$PROJECT_ROOT/frontend"
# Al primo avvio, e quando il lock è più recente di ciò che è installato
if [[ ! -d node_modules || package-lock.json -nt node_modules/.package-lock.json ]]; then
    echo '  [frontend] npm install…'
    npm install --silent || die "npm install non riuscito."
fi
npm run dev > >(sed 's/^/  [frontend] /') 2>&1 &
FRONTEND_PID=$!

echo ""
echo -e "${GREEN}  Entrambi i servizi avviati.  Premi Ctrl+C per fermarli.${RESET}"
echo ""

# ── resta attivo finché girano entrambi ──────────────────────────────────────
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
    sleep 1
done
if kill -0 "$BACKEND_PID" 2>/dev/null; then
    die "Il frontend si è chiuso: vedi le righe [frontend] qui sopra."
else
    die "Il backend si è chiuso: vedi le righe [backend] qui sopra."
fi
