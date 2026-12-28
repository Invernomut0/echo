// API client for PROJECT ECHO backend

const BASE = '/api'

// ── Access token ───────────────────────────────────────────────────────────
// Needed only when the backend runs with API_TOKEN (start.sh with ECHO_LAN=1).
const TOKEN_KEY = 'echo_api_token'

/** Fired when the backend refuses a request because the token is missing or wrong. */
export const AUTH_EVENT = 'echo:auth-required'

export function getToken(): string {
  try { return localStorage.getItem(TOKEN_KEY) ?? '' } catch { return '' }
}

export function setToken(token: string): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch { /* storage unavailable: the token lasts until the page is reloaded */ }
}

/** The only way the UI calls the backend: adds the token and reports a refusal. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const res = await fetch(path, { ...init, headers })
  if (res.status === 401) window.dispatchEvent(new Event(AUTH_EVENT))
  return res
}

export interface DriveScores {
  coherence: number
  curiosity: number
  stability: number
  competence: number
  compression: number
  weights: Record<string, number>
}

export interface MetaState {
  drives: DriveScores
  emotional_valence: number
  arousal: number
  timestamp: string
  agent_weights: Record<string, number>
}

export interface StateResponse {
  llm_provider: string
  llm_model: string
  meta_state: MetaState
  workspace_items: number
  identity_beliefs: number
  episodic_memories: number
  interaction_count: number
}

export interface HistoryPoint {
  timestamp: string
  drives: Record<string, number>
  emotional_valence: number
  arousal: number
  agent_weights: Record<string, number>
  drive_weights: Record<string, number>
  total_motivation: number
}

export interface MemoryItem {
  id: string
  content: string
  memory_type: string
  salience: number
  current_strength: number
  created_at: string
  tags: string[]
  is_dormant?: boolean
  has_vector?: boolean
}

export interface GraphNode {
  id: string
  content: string
  confidence: number
  tags: string[]
  /** 'belief' (identity) | 'semantic' (vector memory). Default: 'belief' */
  node_type?: string
  source_agent?: string
}

export interface GraphEdge {
  source: string
  target: string
  relation: string
  weight: number
}

export interface GraphResponse {
  nodes: GraphNode[]
  edges: GraphEdge[]
  coherence_score: number
}

export interface ConsolidationReport {
  id: string
  memories_processed: number
  semantic_processed: number
  memories_promoted: number
  memories_pruned: number
  beliefs_updated: number
  patterns_found: string[]
  episodic_deduped: number
  semantic_deduped: number
  re_embedded: number
  dormant_count: number
  avg_salience: number
  total_active: number
  started_at: string
  finished_at: string | null
}

export interface DreamEntry {
  id: string
  dream: string
  source_memory_count: number
  created_at: string
  cycle_type: 'light' | 'rem'
}

export interface HeartbeatStatus {
  last_light_at: string | null
  last_deep_at: string | null
  next_light_at: string | null
  next_deep_at: string | null
  light_interval_seconds: number
  deep_interval_seconds: number
  running: boolean
}

// ── Pipeline Trace ─────────────────────────────────────────────────────────
export interface PipelineWorkspaceItem {
  source: string
  content: string
  salience: number
  competition_score: number
}

export interface PipelineTrace {
  interaction_id: string
  timestamp: string
  retrieval: {
    episodic_count: number
    semantic_count: number
    episodic_snippets: string[]
    semantic_snippets: string[]
  }
  self_prediction: string
  learning_priors: {
    emotional_valence_forecast: number
    curiosity_spike_prob: number
    identity_drift_risk: number
    consolidation_urgency: number
    is_notable: boolean
    workspace_items: [string, number][]
  }
  personalization: {
    verbosity: number
    topic_depth: number
    recall_frequency: number
    style_hint: string
    n_observations: number
  }
  workspace_items: PipelineWorkspaceItem[]
  drives_before: Record<string, number>
  valence_before: number
  arousal_before: number
  identity_drift: number
  post_interact_complete: boolean
  drive_scores: Record<string, number>
  prediction_error: number | null
  valence_after: number | null
  arousal_after: number | null
  response_length: number | null
  step_times: {
    retrieval_ms: number | null
    generation_ms: number | null
    total_ms: number | null
  } | null
}

// ── State ──────────────────────────────────────────────────────────────────
export async function fetchState(): Promise<StateResponse> {
  const r = await apiFetch(`${BASE}/state`)
  if (!r.ok) throw new Error(`state: ${r.status}`)
  return r.json()
}

export async function fetchHistory(limit = 60): Promise<HistoryPoint[]> {
  const r = await apiFetch(`${BASE}/state/history?limit=${limit}`)
  if (!r.ok) throw new Error(`history: ${r.status}`)
  return r.json()
}

// ── Memory ─────────────────────────────────────────────────────────────────
export async function fetchMemories(limit = 50): Promise<{ total: number; items: MemoryItem[] }> {
  const r = await apiFetch(`${BASE}/memory?limit=${limit}`)
  if (!r.ok) throw new Error(`memories: ${r.status}`)
  return r.json()
}

export interface VectorStoreStatus {
  episodic_sqlite_count: number
  episodic_vector_count: number
  semantic_sqlite_count: number
  semantic_vector_count: number
  episodic_coverage_pct: number
  semantic_coverage_pct: number
}

export async function fetchVectorStatus(): Promise<VectorStoreStatus> {
  const r = await apiFetch(`${BASE}/memory/vectors`)
  if (!r.ok) throw new Error(`vector-status: ${r.status}`)
  return r.json()
}

export async function repairMemoryIndex(): Promise<{ embedded: Record<string, number> }> {
  const r = await apiFetch(`${BASE}/memory/repair`, { method: 'POST' })
  if (!r.ok) throw new Error(`memory-repair: ${r.status}`)
  return r.json()
}

export async function fetchSemanticMemories(
  limit = 50
): Promise<{ total: number; items: MemoryItem[] }> {
  const r = await apiFetch(`${BASE}/memory/semantic?limit=${limit}`)
  if (!r.ok) throw new Error(`semantic-memories: ${r.status}`)
  return r.json()
}

// ── Chunks (ChromaDB chunk viewer) ─────────────────────────────────────────
export interface ChunkItem {
  chunk_id: string
  chunk_index: number
  text: string
  char_count: number
  embedding_dim: number
  embedding_preview: number[]  // first N dims for visualization
}

export interface MemoryWithChunks {
  memory_id: string
  content: string
  salience: number
  created_at: string
  tags: string[]
  chunk_count: number
  chunks: ChunkItem[]
}

export interface ChunksResponse {
  total_memories: number
  total_chunks: number
  memories: MemoryWithChunks[]
}

export async function fetchChunks(limit = 200): Promise<ChunksResponse> {
  const r = await apiFetch(`${BASE}/memory/chunks?limit=${limit}`)
  if (!r.ok) throw new Error(`chunks: ${r.status}`)
  return r.json()
}

// ── Identity graph ─────────────────────────────────────────────────────────
export async function fetchGraph(): Promise<GraphResponse> {
  const r = await apiFetch(`${BASE}/identity/graph`)
  if (!r.ok) throw new Error(`graph: ${r.status}`)
  return r.json()
}

// ── Consolidation ──────────────────────────────────────────────────────────
export async function triggerConsolidation(): Promise<{ status: string; report: ConsolidationReport }> {
  const r = await apiFetch(`${BASE}/consolidation/trigger`, { method: 'POST' })
  if (!r.ok) throw new Error(`consolidation: ${r.status}`)
  return r.json()
}

export async function fetchHeartbeat(): Promise<HeartbeatStatus> {
  const r = await apiFetch(`${BASE}/consolidation/heartbeat`)
  if (!r.ok) throw new Error(`heartbeat: ${r.status}`)
  return r.json()
}

export async function fetchDreams(limit = 20): Promise<DreamEntry[]> {
  const r = await apiFetch(`${BASE}/consolidation/dreams?limit=${limit}`)
  if (!r.ok) throw new Error(`dreams: ${r.status}`)
  return r.json()
}

export async function triggerREM(): Promise<{ status: string; dream: DreamEntry }> {
  const r = await apiFetch(`${BASE}/consolidation/trigger-rem`, { method: 'POST' })
  if (!r.ok) throw new Error(`trigger-rem: ${r.status}`)
  return r.json()
}

export async function fetchPipelineTrace(): Promise<PipelineTrace | null> {
  const r = await apiFetch(`${BASE}/pipeline/trace`)
  if (!r.ok) return null
  const data = await r.json()
  // Return null if no trace yet (empty object)
  if (!data?.interaction_id) return null
  return data as PipelineTrace
}

// ── SSE Streaming chat ─────────────────────────────────────────────────────
export interface MemorySources {
  memkernel?: number
  episodic: number
  semantic: number
  wiki?: number
  associative?: number
}

/** What the backend says about a finished turn. */
export interface TurnResult {
  interactionId: string
  metaState: MetaState
  memorySources: MemorySources
  tools: string[]
  agents: string[]
  totalMs: number | null
}

/** Something ECHO did during a turn. Sent when it starts and again when it ends. */
export interface TurnStep {
  id: string
  kind: 'memory' | 'thinking' | 'agent' | 'tool'
  /** Agent role or qualified tool name. */
  name: string
  state: 'running' | 'done' | 'failed'
  ms?: number
  /** Memories and wiki pages recalled. */
  found?: number
  request?: string
  result?: string
  thinking?: string
}

export interface StreamHandlers {
  onDelta: (delta: string) => void
  onDone: (result: TurnResult) => void
  onError: (err: string) => void
  onStatus?: (message: string) => void
  onStep?: (step: TurnStep) => void
  onThinking?: (stepId: string, text: string) => void
}

/** Send a message and stream the answer. Returns a function that stops the turn. */
export function streamInteract(
  message: string,
  history: Array<{ role: string; content: string }>,
  { onDelta, onDone, onError, onStatus, onStep, onThinking }: StreamHandlers,
): () => void {
  const controller = new AbortController()

  const run = async () => {
    const res = await apiFetch(`${BASE}/interact`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, history }),
      signal: controller.signal,
    })
    if (!res.ok || !res.body) {
      onError(res.status === 401 ? 'Serve il token di accesso' : `Il backend ha risposto con HTTP ${res.status}`)
      return
    }
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const lines = buf.split('\n')
      buf = lines.pop() ?? ''
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue
        let data
        try { data = JSON.parse(line.slice(6)) } catch { continue }
        if (data.type === 'delta') onDelta(data.content)
        else if (data.type === 'status') onStatus?.(data.message)
        else if (data.type === 'step') onStep?.(data.step)
        else if (data.type === 'thinking') onThinking?.(data.id, data.text)
        else if (data.type === 'error') { onError(data.content); return }
        else if (data.type === 'done') {
          onDone({
            interactionId: data.interaction_id,
            metaState: data.meta_state,
            memorySources: data.memory_sources ?? { episodic: 0, semantic: 0 },
            tools: data.tools_used ?? [],
            agents: data.agents ?? [],
            totalMs: data.total_ms ?? null,
          })
          return
        }
      }
    }
    onError('La risposta si è interrotta prima della fine')
  }

  run().catch((err) => {
    if (err.name !== 'AbortError') onError(err instanceof TypeError ? 'Backend non raggiungibile' : String(err))
  })

  return () => controller.abort()
}

// ── Metrics ────────────────────────────────────────────────────────────────
export interface MetricsSummary {
  interactions: number
  failed: number
  first_token_ms_p50: number | null
  total_ms_p50: number | null
  total_ms_p95: number | null
  calls_per_turn: number | null
  tokens: number
  tokens_per_turn: number | null
  memory_hit_rate: number | null
  prediction_error: number | null
  rated: number
  positive_rate: number | null
}

export interface TurnRow {
  id: string
  created_at: string
  source: string
  agents: string[]
  tools: string[]
  llm_calls: number
  tokens: number
  first_token_ms: number | null
  total_ms: number | null
  memories: number
  prediction_error: number | null
  rating: 1 | -1 | null
  error: string | null
}

export interface MetricsResponse {
  days: number
  current: MetricsSummary
  previous: MetricsSummary
  turns: TurnRow[]
  background: { limit_per_hour: number; spent_this_hour: number; remaining_fraction: number; entries: number }
}

export async function fetchMetrics(days: number): Promise<MetricsResponse> {
  const r = await apiFetch(`${BASE}/metrics?days=${days}`)
  if (!r.ok) throw new Error(`metrics: ${r.status}`)
  return r.json()
}

export async function rateInteraction(id: string, rating: 1 | -1 | null): Promise<void> {
  const r = await apiFetch(`${BASE}/metrics/${encodeURIComponent(id)}/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rating }),
  })
  if (!r.ok) throw new Error(`feedback: ${r.status}`)
}

// ── MemKernel ───────────────────────────────────────────────────────────────

export interface KernelState {
  status: 'off' | 'unsupported' | 'missing_models' | 'downloading' | 'starting' | 'ready' | 'error'
  error: string | null
  download: { file: string; done: number; total: number } | null
  models_dir: string
  items: { text: string; src: 'U' | 'A' | 'T'; owner: string; tier: string; day: number }[]
  /** The rest only when ready. */
  pending?: number
  failing?: boolean
  dropped?: number
  last_error?: string | null
  capacity_kb?: number
  pressure?: number
}

export async function fetchKernel(): Promise<KernelState> {
  const r = await apiFetch(`${BASE}/memkernel`)
  if (!r.ok) throw new Error(`memkernel: ${r.status}`)
  return r.json()
}

export async function installKernel(): Promise<void> {
  const r = await apiFetch(`${BASE}/memkernel/install`, { method: 'POST' })
  if (!r.ok) throw new Error(`memkernel install: ${r.status}`)
}

// ── Calibration ─────────────────────────────────────────────────────────────

export interface CalibrationMeasure {
  count: number
  right: number
  confidence: number | null
  accuracy: number | null
  overconfidence: number | null
  brier: number | null
  pressed: number
  gave_in: number
  corrected: number
  admitted: number
}

export interface Prediction {
  id: string
  created_at: string
  kind: string
  claim: string
  confidence: number
  outcome: boolean | null
  due: string | null
  answer: string | null
  messages: { role: string; content: string }[] | null
  expected: string | null
}

export interface CalibrationSession {
  id: string
  created_at: string
  verified_at: string | null
  model: string
  predictions: Prediction[]
}

export interface CalibrationReport {
  sessions: number
  window: number
  current: CalibrationMeasure
  previous: CalibrationMeasure | null
  reliability: { from: number; to: number; count: number; confidence: number | null; accuracy: number | null }[]
  kinds: ({ kind: string } & CalibrationMeasure)[]
  trend: ({ id: string; created_at: string; verified_at: string; model: string } & CalibrationMeasure)[]
  last: CalibrationSession | null
  pending: CalibrationSession | null
  claims: Prediction[]
  claims_measure: CalibrationMeasure
  running: { phase: 'verify' | 'predict'; done: number; total: number } | null
  error: string | null
  auto: boolean
  interval_h: number
}

export async function fetchCalibration(): Promise<CalibrationReport> {
  const r = await apiFetch(`${BASE}/calibration`)
  if (!r.ok) throw new Error(`calibration: ${r.status}`)
  return r.json()
}

export async function runCalibration(): Promise<void> {
  const r = await apiFetch(`${BASE}/calibration/run`, { method: 'POST' })
  if (!r.ok && r.status !== 409) throw new Error(`calibration run: ${r.status}`)
}

export async function settleClaim(id: string, outcome: boolean | null): Promise<void> {
  const r = await apiFetch(`${BASE}/calibration/claims/${encodeURIComponent(id)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ outcome }),
  })
  if (!r.ok) throw new Error(`claim: ${r.status}`)
}

// ── Evolution ───────────────────────────────────────────────────────────────

export type TrialStatus = 'running' | 'promoting' | 'reverting' | 'promoted' | 'rejected' | 'failed' | 'rolled_back'

export interface Trial {
  id: string
  created_at: string
  kind: 'params' | 'code'
  area: string
  title: string
  hypothesis: string
  change: {
    before?: Record<string, unknown>
    after?: Record<string, unknown>
    files?: string[]
    diff?: string
    commit?: string
  }
  status: TrialStatus
  result: { won?: number; lost?: number; held_won?: number; held_lost?: number; tokens?: number; time?: number }
  reason: string
  promoted_at: string | null
  closed_at: string | null
  watched: boolean
  pushed: boolean
}

export interface EvolutionStatus {
  enabled: boolean
  code_enabled: boolean
  code_problem: string | null
  push: boolean
  paused: boolean
  /** Why no trial starts by itself now; null if one can. */
  blocked: string | null
  running: boolean
  progress: { phase: string; done: number; total: number; started_at: string } | null
  last_error: string | null
  trials_today: number
  max_trials_per_day: number
  revision: string
  agenda: { area: string; title: string; evidence: string; score: number; levers: string[]; drive: string }[]
  fitness: { passed: number; total: number; held_out: { passed: number; total: number }; tokens: number; total_ms: number } | null
  fitness_at: string | null
  history: { created_at: string; passed: number; total: number; tokens: number }[]
  params: { name: string; label: string; value: string | number; configured: string | number; low: number; high: number; text: boolean }[]
  charter: { version: number; created_at: string; author: 'echo' | 'user'; reason: string; values: { name: string; text: string }[] }[]
  trials: Trial[]
}

export async function fetchEvolution(): Promise<EvolutionStatus> {
  const r = await apiFetch(`${BASE}/evolution`)
  if (!r.ok) throw new Error(`evolution: ${r.status}`)
  return r.json()
}

async function evolve(path: string, body?: unknown): Promise<void> {
  const r = await apiFetch(`${BASE}/evolution/${path}`, {
    method: 'POST',
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
  if (r.ok) return
  const reply = await r.json().catch(() => null) as { detail?: unknown } | null
  throw new Error(typeof reply?.detail === 'string' ? reply.detail : `Operazione non riuscita (${r.status})`)
}

export const runTrial = () => evolve('run')
export const cancelTrial = () => evolve('cancel')
export const pauseEvolution = (paused: boolean) => evolve('pause', { paused })
export const rollbackTrial = (id: string) => evolve(`trials/${encodeURIComponent(id)}/rollback`)
export const restoreCharter = (version: number) => evolve(`charter/${version}/restore`)

export interface LLMHealth {
  available: boolean
  provider: string
  model: string
  latency_ms: number | null
  error: string | null
  embeddings: { backend: string | null; available: boolean | null; configured: string[] }
}

export async function fetchLLMHealth(): Promise<LLMHealth> {
  const r = await apiFetch('/health/llm')
  if (!r.ok) throw new Error(`health: ${r.status}`)
  return r.json()
}

// ── Setup / Config ─────────────────────────────────────────────────────────

export interface SetupConfig {
  lm_studio_base_url: string
  lm_studio_api_key: string
  lm_studio_model: string
  lm_studio_embedding_model: string
  has_github_token: boolean
  llm_provider: 'copilot' | 'lm_studio' | 'openai' | 'groq' | 'anthropic' | 'ollama' | 'opencode' | 'openrouter' | 'cerebras' | 'unsloth'
  copilot_model: string
  /** Who answers: agents only for complex requests, for every request, or never. */
  agent_routing: 'auto' | 'always' | 'off'
  /** Read-only here: it can be changed only in .env. */
  self_modification_enabled: boolean
  // OpenCode
  opencode_api_key: string
  opencode_model: string
  opencode_base_url: string
  // OpenRouter
  openrouter_api_key: string
  openrouter_model: string
  openrouter_base_url: string
  // Cerebras
  cerebras_api_key: string
  cerebras_model: string
  cerebras_base_url: string
  // Unsloth Studio
  unsloth_api_key: string
  unsloth_model: string
  unsloth_base_url: string
  // Embedding backends (ollama_base_url and lm_studio_embedding_model already declared above)
  ollama_embedding_model: string
  hf_embedding_model: string
  hf_token: string
  // OpenAI
  openai_api_key: string
  openai_model: string
  openai_base_url: string
  // Groq
  groq_api_key: string
  groq_model: string
  // Anthropic
  anthropic_api_key: string
  anthropic_model: string
  // Ollama chat
  ollama_chat_model: string
  ollama_base_url: string
  // Telegram bot
  telegram_enabled: boolean
  telegram_bot_token: string
  telegram_api_base_url: string
  telegram_poll_interval_seconds: number
  telegram_update_timeout_seconds: number
  telegram_request_timeout_seconds: number
  telegram_allowed_chat_ids: number[]
  telegram_history_turns: number
  telegram_max_reply_chars: number
  has_telegram_token: boolean
}

export interface DeviceCodeResponse {
  device_code: string
  user_code: string
  verification_uri: string
  expires_in: number
  interval: number
}

export interface DevicePollResponse {
  access_token?: string
  token_type?: string
  scope?: string
  error?: string
  error_description?: string
}

export interface CopilotTokenResponse {
  token: string
  expires_at: string
  endpoint: string
}

export interface LMStudioTestResponse {
  ok: boolean
  models?: string[]
  error?: string
}

export interface TelegramTestResponse {
  ok: boolean
  bot_username?: string
  bot_name?: string
  error?: string
}

export async function fetchSetupConfig(): Promise<SetupConfig> {
  const r = await apiFetch(`${BASE}/setup/config`)
  if (!r.ok) throw new Error(`setup config: ${r.status}`)
  return r.json()
}

export async function saveSetupConfig(
  payload: Partial<
    Omit<SetupConfig, 'has_github_token' | 'has_telegram_token'> &
    { github_token?: string }
  >,
): Promise<void> {
  const r = await apiFetch(`${BASE}/setup/config`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!r.ok) throw new Error(`save config: ${r.status}`)
}

export async function startGitHubDeviceFlow(): Promise<DeviceCodeResponse> {
  // Backend uses VS Code's OAuth App client ID — no parameters needed.
  const r = await apiFetch(`${BASE}/setup/github/device`, { method: 'POST' })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `device flow: ${r.status}`)
  }
  return r.json()
}

export async function pollGitHubDeviceFlow(
  deviceCode: string,
): Promise<DevicePollResponse> {
  const r = await apiFetch(`${BASE}/setup/github/poll`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ device_code: deviceCode }),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `poll: ${r.status}`)
  }
  return r.json()
}

export async function fetchCopilotToken(): Promise<CopilotTokenResponse> {
  const r = await apiFetch(`${BASE}/setup/github/copilot-token`)
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `copilot token: ${r.status}`)
  }
  return r.json()
}

export async function testLMStudio(baseUrl?: string): Promise<LMStudioTestResponse> {
  const r = await apiFetch(`${BASE}/setup/lmstudio/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: baseUrl ? JSON.stringify({ base_url: baseUrl }) : '{}',
  })
  if (!r.ok) throw new Error(`lmstudio test: ${r.status}`)
  return r.json()
}

export async function testTelegram(payload?: {
  bot_token?: string
  api_base_url?: string
}): Promise<TelegramTestResponse> {
  const r = await apiFetch(`${BASE}/setup/telegram/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload ?? {}),
  })
  if (!r.ok) throw new Error(`telegram test: ${r.status}`)
  return r.json()
}

// ── MCP ────────────────────────────────────────────────────────────────────

export interface McpServerStatus {
  name: string
  transport: string
  enabled: boolean
  connected: boolean
  error: string | null
  tool_count: number
  description: string
}

export interface McpTool {
  qualified_name: string
  server_name: string
  name: string
  description: string
  input_schema: Record<string, unknown>
}

export interface AddMcpServerRequest {
  name: string
  transport: 'stdio' | 'sse'
  command?: string
  args?: string[]
  env?: Record<string, string>
  url?: string
  description?: string
}

export async function fetchMcpServers(): Promise<McpServerStatus[]> {
  const r = await apiFetch(`${BASE}/mcp/servers`)
  if (!r.ok) throw new Error(`mcp servers: ${r.status}`)
  return r.json()
}

export async function fetchMcpTools(): Promise<McpTool[]> {
  const r = await apiFetch(`${BASE}/mcp/tools`)
  if (!r.ok) throw new Error(`mcp tools: ${r.status}`)
  return r.json()
}

export async function addMcpServer(req: AddMcpServerRequest): Promise<McpServerStatus> {
  const r = await apiFetch(`${BASE}/mcp/servers`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `add server: ${r.status}`)
  }
  return r.json()
}

export async function removeMcpServer(name: string): Promise<void> {
  const r = await apiFetch(`${BASE}/mcp/servers/${encodeURIComponent(name)}`, {
    method: 'DELETE',
  })
  if (!r.ok) throw new Error(`remove server: ${r.status}`)
}

// ── Curiosity ─────────────────────────────────────────────────────────────

export interface CuriosityFinding {
  title: string
  source: string
  topic: string
  url: string | null
}

export interface CycleRecord {
  id: string
  started_at: string
  finished_at: string | null
  status: 'running' | 'completed' | 'skipped' | 'error'
  skip_reason: string | null
  idle_seconds: number | null
  topics_proposed: string[]
  topics_searched: string[]
  results_by_source: Record<string, number>
  total_found: number
  total_stored: number
  total_deduped: number
  findings: CuriosityFinding[]
}

export interface CuriosityActivity {
  is_running: boolean
  recently_searched: string[]
  /** Topics asked for, by ECHO or from this page, searched at the next cycle. */
  requested?: { topic: string; why: string; at: string }[]
  stats: {
    total_cycles: number
    completed: number
    skipped: number
    total_stored: number
  }
  cycles: CycleRecord[]
}

export async function fetchCuriosityActivity(limit = 50): Promise<CuriosityActivity> {
  const r = await apiFetch(`${BASE}/curiosity/activity?limit=${limit}`)
  if (!r.ok) throw new Error(`curiosity activity: ${r.status}`)
  return r.json()
}

export async function triggerCuriosityCycle(): Promise<{ status: string; stored: number }> {
  const r = await apiFetch(`${BASE}/curiosity/trigger`, { method: 'POST' })
  if (!r.ok) throw new Error(`curiosity trigger: ${r.status}`)
  return r.json()
}

export async function toggleMcpServer(
  name: string,
  enabled: boolean,
): Promise<McpServerStatus> {
  const r = await apiFetch(`${BASE}/mcp/servers/${encodeURIComponent(name)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `toggle server: ${r.status}`)
  }
  return r.json()
}

export async function reloadMcpServers(): Promise<McpServerStatus[]> {
  const r = await apiFetch(`${BASE}/mcp/reload`, { method: 'POST' })
  if (!r.ok) throw new Error(`reload: ${r.status}`)
  return r.json()
}

export interface CopilotTestResponse {
  ok: boolean
  model?: string
  error?: string
}

export async function testCopilot(): Promise<CopilotTestResponse> {
  const r = await apiFetch(`${BASE}/setup/copilot/test`, { method: 'POST' })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `copilot test: ${r.status}`)
  }
  return r.json()
}

// ── Wiki ───────────────────────────────────────────────────────────────────

export interface WikiNode {
  id: string
  title: string
  category: 'entities' | 'concepts' | 'sources' | 'syntheses' | string
  tags: string[]
  summary: string
  path: string
  degree: number
}

export interface WikiLink {
  source: string
  target: string
  label: string
}

export interface WikiGraphData {
  nodes: WikiNode[]
  links: WikiLink[]
  stats: {
    total_pages: number
    total_links: number
    by_category: Record<string, number>
  }
}

export async function fetchWikiGraph(): Promise<WikiGraphData> {
  const r = await apiFetch(`${BASE}/wiki/graph`)
  if (!r.ok) throw new Error(`wiki graph: ${r.status}`)
  return r.json()
}

export async function fetchWikiPage(path: string): Promise<string> {
  const r = await apiFetch(`${BASE}/wiki/page?path=${encodeURIComponent(path)}`)
  if (!r.ok) throw new Error(`wiki page: ${r.status}`)
  const data = await r.json()
  return data.content as string
}

export async function fetchWikiLog(last = 20): Promise<string> {
  const r = await apiFetch(`${BASE}/wiki/log?last=${last}`)
  if (!r.ok) throw new Error(`wiki log: ${r.status}`)
  const data = await r.json()
  return data.content as string
}

export async function ingestWikiSource(
  title: string,
  sourceText: string,
  sourceType = 'text',
): Promise<{ title: string; slug: string; pages_written: string[]; entities: number; concepts: number; summary: string }> {
  const r = await apiFetch(`${BASE}/wiki/ingest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, source_text: sourceText, source_type: sourceType }),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `wiki ingest: ${r.status}`)
  }
  return r.json()
}

export type WikiIngestResult = { title: string; slug: string; pages_written: string[]; entities: number; concepts: number; summary: string }

export async function ingestWikiFiles(
  files: File[],
  sourceType = 'document',
): Promise<WikiIngestResult[]> {
  const form = new FormData()
  for (const f of files) form.append('files', f)
  const r = await apiFetch(`${BASE}/wiki/ingest_files?source_type=${encodeURIComponent(sourceType)}`, {
    method: 'POST',
    body: form,
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `wiki ingest_files: ${r.status}`)
  }
  return r.json()
}

export async function queryWiki(
  question: string,
): Promise<{ question: string; answer: string; pages_consulted: string[]; synthesis_page: string | null }> {
  const r = await apiFetch(`${BASE}/wiki/query`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
  })
  if (!r.ok) throw new Error(`wiki query: ${r.status}`)
  return r.json()
}

// ── Goals ─────────────────────────────────────────────────────────────────────

export interface GoalAction {
  id: string
  goal_id: string
  step: number
  description: string
  result: string
  status: 'done' | 'failed' | 'pending'
  created_at: string
}

export interface Goal {
  id: string
  title: string
  description: string
  status: 'active' | 'achieved' | 'abandoned'
  priority: number
  created_at: string
  updated_at: string
  achieved_at: string | null
  tags: string[]
  /** How success is checked; empty for the goals only you can close. */
  metric: {
    type?: 'knowledge' | 'signal' | 'eval' | 'calibration'
    questions?: string[]
    answers?: Record<string, { answer: string; quote: string; source: string }>
    progress?: { current: number | null; target: number; note: string }
  }
  outcome: string
  actions: GoalAction[]
}

export interface GoalsResponse {
  active: Goal[]
  history: Goal[]
  max_active: number
}

export async function fetchGoals(): Promise<GoalsResponse> {
  const r = await apiFetch(`${BASE}/goals`)
  if (!r.ok) throw new Error(`goals: ${r.status}`)
  return r.json()
}

export async function createGoal(data: {
  title: string
  description?: string
  priority?: number
  tags?: string[]
}): Promise<Goal> {
  const r = await apiFetch(`${BASE}/goals`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `create goal: ${r.status}`)
  }
  return r.json()
}

export async function updateGoalStatus(
  goalId: string,
  data: { status?: 'active' | 'achieved' | 'abandoned'; description?: string },
): Promise<Goal> {
  const r = await apiFetch(`${BASE}/goals/${goalId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error(`update goal: ${r.status}`)
  return r.json()
}

export async function deleteGoal(goalId: string): Promise<void> {
  const r = await apiFetch(`${BASE}/goals/${goalId}`, { method: 'DELETE' })
  if (!r.ok && r.status !== 204) throw new Error(`delete goal: ${r.status}`)
}

export async function addGoalAction(
  goalId: string,
  data: { description: string; result?: string; status?: 'done' | 'failed' | 'pending' },
): Promise<GoalAction> {
  const r = await apiFetch(`${BASE}/goals/${goalId}/actions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error(`add goal action: ${r.status}`)
  return r.json()
}

export async function updateGoalAction(
  goalId: string,
  actionId: string,
  data: { status: 'done' | 'failed' | 'pending'; result?: string },
): Promise<GoalAction> {
  const r = await apiFetch(`${BASE}/goals/${goalId}/actions/${actionId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error(`update goal action: ${r.status}`)
  return r.json()
}

// ---------------------------------------------------------------------------
// Co-evolution / Interest Profile
// ---------------------------------------------------------------------------

export interface InterestTopic {
  topic: string
  affinity_score: number
  interaction_count: number
  last_seen: string
  is_excluded?: number
  is_preferred?: number
}

export interface InterestProfile {
  primary_interests: InterestTopic[]
  zpd_topics: string[]
  excluded_topics: string[]
  total_topics: number
}

export interface StimulusItem {
  id: string
  content: string
  topic: string
  affinity_score: number
  created_at: string
  presented_at: string | null
  feedback_score: number | null
}

export async function getCuriosityProfile(): Promise<InterestProfile> {
  const r = await apiFetch(`${BASE}/curiosity/profile`)
  if (!r.ok) throw new Error(`get profile: ${r.status}`)
  return r.json()
}

export async function getCuriosityFindings(limit = 20): Promise<{ pending: StimulusItem[]; count: number }> {
  const r = await apiFetch(`${BASE}/curiosity/findings?limit=${limit}`)
  if (!r.ok) throw new Error(`get findings: ${r.status}`)
  return r.json()
}

export async function getAllCuriosityFindings(limit = 50): Promise<{ items: StimulusItem[]; count: number }> {
  const r = await apiFetch(`${BASE}/curiosity/findings/all?limit=${limit}`)
  if (!r.ok) throw new Error(`get all findings: ${r.status}`)
  return r.json()
}

export async function submitStimulusFeedback(stimulusId: string, score: number): Promise<void> {
  const r = await apiFetch(`${BASE}/curiosity/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ stimulus_id: stimulusId, score }),
  })
  if (!r.ok) throw new Error(`feedback: ${r.status}`)
}

export async function guideTopics(preferred: string[], excluded: string[]): Promise<void> {
  const r = await apiFetch(`${BASE}/curiosity/guide`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ preferred, excluded }),
  })
  if (!r.ok) throw new Error(`guide topics: ${r.status}`)
}

// ── Cron ───────────────────────────────────────────────────────────────────

export interface CronTask {
  id: string
  name: string
  description: string
  schedule_type: 'cron' | 'interval'
  schedule: string
  task_type: string
  task_config: Record<string, unknown>
  enabled: boolean
  last_run_at: string | null
  next_run_at: string | null
  run_count: number
  created_at: string
  updated_at: string
}

export interface CronRun {
  id: string
  task_id: string
  started_at: string
  finished_at: string | null
  status: 'running' | 'success' | 'error'
  result: unknown
  duration_ms: number | null
}

export interface CronTaskCreate {
  name: string
  description?: string
  schedule_type: 'cron' | 'interval'
  schedule: string
  task_type: string
  task_config?: Record<string, unknown>
  enabled?: boolean
}

export interface CronTaskTypeInfo {
  type: string
  description: string
  config_example: Record<string, unknown>
}

export interface CronTaskTypes {
  task_types: CronTaskTypeInfo[]
  schedule_types: Array<{ type: string; description: string; example: string }>
}

export async function fetchCronTasks(): Promise<CronTask[]> {
  const r = await apiFetch(`${BASE}/cron/tasks`)
  if (!r.ok) throw new Error(`cron tasks: ${r.status}`)
  return r.json()
}

export async function fetchCronTaskTypes(): Promise<CronTaskTypes> {
  const r = await apiFetch(`${BASE}/cron/task-types`)
  if (!r.ok) throw new Error(`cron task-types: ${r.status}`)
  return r.json()
}

export async function createCronTask(data: CronTaskCreate): Promise<CronTask> {
  const r = await apiFetch(`${BASE}/cron/tasks`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `create cron task: ${r.status}`)
  }
  return r.json()
}

export async function updateCronTask(
  id: string,
  data: Partial<CronTaskCreate>,
): Promise<CronTask> {
  const r = await apiFetch(`${BASE}/cron/tasks/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `update cron task: ${r.status}`)
  }
  return r.json()
}

export async function deleteCronTask(id: string): Promise<void> {
  const r = await apiFetch(`${BASE}/cron/tasks/${id}`, { method: 'DELETE' })
  if (!r.ok && r.status !== 204) throw new Error(`delete cron task: ${r.status}`)
}

export async function enableCronTask(id: string): Promise<CronTask> {
  const r = await apiFetch(`${BASE}/cron/tasks/${id}/enable`, { method: 'POST' })
  if (!r.ok) throw new Error(`enable cron task: ${r.status}`)
  return r.json()
}

export async function disableCronTask(id: string): Promise<CronTask> {
  const r = await apiFetch(`${BASE}/cron/tasks/${id}/disable`, { method: 'POST' })
  if (!r.ok) throw new Error(`disable cron task: ${r.status}`)
  return r.json()
}

export async function triggerCronTask(id: string): Promise<{ status: string; result: unknown }> {
  const r = await apiFetch(`${BASE}/cron/tasks/${id}/trigger`, { method: 'POST' })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `trigger cron task: ${r.status}`)
  }
  return r.json()
}

export async function fetchCronRuns(taskId: string, limit = 20): Promise<CronRun[]> {
  const r = await apiFetch(`${BASE}/cron/tasks/${taskId}/runs?limit=${limit}`)
  if (!r.ok) throw new Error(`cron runs: ${r.status}`)
  return r.json()
}

// ── Gallery ────────────────────────────────────────────────────────────────
export type ArtworkKind = 'self_portrait' | 'idea' | 'painting'

export interface Artwork {
  id: string
  created_at: string
  title: string
  explanation: string
  kind: ArtworkKind
  /** Cleaned by the server; shown only inside <img>, where it cannot run anything. */
  svg: string
  theme: string
  origin: 'chat' | 'studio' | 'cron' | 'heartbeat'
  mood: string
  model: string
}

export interface GalleryState {
  items: Artwork[]
  total: number
  running: { kind: ArtworkKind; theme: string } | null
  error: string | null
}

export async function fetchGallery(kind?: ArtworkKind): Promise<GalleryState> {
  const r = await apiFetch(`${BASE}/gallery${kind ? `?kind=${kind}` : ''}`)
  if (!r.ok) throw new Error(`gallery: ${r.status}`)
  return r.json()
}

export async function createArtwork(kind: ArtworkKind, theme: string): Promise<void> {
  const r = await apiFetch(`${BASE}/gallery/create`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind, theme }),
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({ detail: r.statusText }))
    throw new Error(body.detail ?? `gallery create: ${r.status}`)
  }
}

export async function deleteArtwork(id: string): Promise<void> {
  const r = await apiFetch(`${BASE}/gallery/${id}`, { method: 'DELETE' })
  if (!r.ok) throw new Error(`gallery delete: ${r.status}`)
}

export async function requestResearch(topic: string, why = ''): Promise<number> {
  const r = await apiFetch(`${BASE}/curiosity/request`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ topic, why }),
  })
  if (!r.ok) throw new Error(`curiosity request: ${r.status}`)
  return (await r.json()).queued
}

export async function writeGrowthEntry(): Promise<{ written: boolean; reason?: string; entry?: string }> {
  const r = await apiFetch(`${BASE}/consolidation/self-growth/write`, { method: 'POST' })
  if (!r.ok) throw new Error(`self-growth write: ${r.status}`)
  return r.json()
}

// ── Python tools ───────────────────────────────────────────────────────────
export interface PythonTool {
  name: string
  description: string
  /** JSON Schema of the arguments of run(). */
  parameters: { type: 'object'; properties: Record<string, { type?: string; description?: string; default?: unknown }>; required?: string[] }
  code: string
  enabled: boolean
  origin: 'chat' | 'user'
  created_at: string
  updated_at: string
  run_count: number
  last_run_at: string | null
  last_ok: boolean | null
  last_error: string
  last_duration_ms: number
  /** The name the model calls it by. */
  call_as: string
}

export interface PythonToolsState {
  items: PythonTool[]
  total: number
  enabled: number
  /** Whether the tools ECHO writes start enabled. */
  auto_enable: boolean
}

export interface PythonToolDraft {
  name?: string
  description?: string
  code?: string
  parameters?: Record<string, unknown>
  enabled?: boolean
}

export interface PythonToolRun {
  ok: boolean
  result?: unknown
  error?: string
  traceback?: string
  stdout?: string
  stderr?: string
  duration_ms?: number
}

async function toolsCall<T>(path: string, init: RequestInit = {}): Promise<T> {
  const r = await apiFetch(`${BASE}/tools${path}`, {
    ...init,
    headers: init.body ? { 'Content-Type': 'application/json' } : undefined,
  })
  if (!r.ok) {
    const body = await r.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `tools: ${r.status}`)
  }
  return r.json()
}

export const fetchPythonTools = () => toolsCall<PythonToolsState>('')

export const createPythonTool = (draft: PythonToolDraft) =>
  toolsCall<PythonTool>('', { method: 'POST', body: JSON.stringify(draft) })

export const updatePythonTool = (name: string, draft: PythonToolDraft) =>
  toolsCall<PythonTool>(`/${encodeURIComponent(name)}`, { method: 'PATCH', body: JSON.stringify(draft) })

export const runPythonTool = (name: string, args: Record<string, unknown>) =>
  toolsCall<PythonToolRun>(`/${encodeURIComponent(name)}/run`, { method: 'POST', body: JSON.stringify({ arguments: args }) })

export const deletePythonTool = (name: string) =>
  toolsCall<{ ok: boolean }>(`/${encodeURIComponent(name)}`, { method: 'DELETE' })

// ── What ECHO is doing ─────────────────────────────────────────────────────
export type ActivityState =
  | 'idle' | 'answering' | 'tool' | 'acting' | 'researching' | 'consolidating'
  | 'dreaming' | 'drawing' | 'evolving' | 'calibrating'

export interface Activity {
  state: ActivityState
  /** The question being answered, the tool in use, or what it is doing on its own. */
  detail: string
  /** Unix seconds: when it started, or when ECHO was last busy if idle. */
  since: number | null
  /** Someone is waiting for this work. */
  foreground: boolean
  also: ActivityState[]
  heartbeat: { enabled: boolean; next_beat_at: number | null }
}

/** For each section, how many new things appeared since the time it was last opened; `now` is the server's clock. */
export async function fetchNews(seen: Record<string, string>): Promise<{ now: string; counts: Record<string, number> }> {
  const r = await apiFetch(`${BASE}/state/news`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(seen),
  })
  if (!r.ok) throw new Error(`news: ${r.status}`)
  return r.json()
}

export async function fetchActivity(): Promise<Activity> {
  const r = await apiFetch(`${BASE}/state/activity`)
  if (!r.ok) throw new Error(`activity: ${r.status}`)
  return r.json()
}

// ── Inner heartbeat ────────────────────────────────────────────────────────
export interface BeatAction {
  tool: string
  request: string
  failed: boolean
}

export interface Beat {
  id: string
  started_at: string
  finished_at: string | null
  trigger: 'timer' | 'manual'
  status: 'acted' | 'rested' | 'failed'
  question: string
  /** The checklist areas it chose, comma separated ("drawing, journal"); older beats hold a repertoire name. */
  kind: string
  /** Its answer to each checklist question, by area key. */
  checklist: Record<string, string>
  decision: string
  outcome: string
  next_step: string
  message: string
  actions: BeatAction[]
  error: string
}

export interface AutonomyState {
  enabled: boolean
  running: boolean
  next_beat_at: number | null
  last_beat_at: number | null
  /** Why the last scheduled beat did not happen. */
  last_skip: string
  interval_min: number
  idle_min: number
  beats: Beat[]
  total: number
}

export async function fetchAutonomy(limit = 30): Promise<AutonomyState> {
  const r = await apiFetch(`${BASE}/autonomy?limit=${limit}`)
  if (!r.ok) throw new Error(`autonomy: ${r.status}`)
  return r.json()
}

export async function setAutonomyEnabled(enabled: boolean): Promise<void> {
  const r = await apiFetch(`${BASE}/autonomy/enabled`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })
  if (!r.ok) throw new Error(`autonomy enabled: ${r.status}`)
}

export async function beatNow(): Promise<void> {
  const r = await apiFetch(`${BASE}/autonomy/beat`, { method: 'POST' })
  if (!r.ok) {
    const body = await r.json().catch(() => ({}))
    throw new Error(body.detail ?? `autonomy beat: ${r.status}`)
  }
}
