import { useCallback, useEffect, useRef, useState } from 'react'
import {
  CheckCircle,
  Clipboard,
  ClipboardCheck,
  ExternalLink,
  GitBranch,
  Loader,
  Network,
  Plus,
  Power,
  RefreshCw,
  Server,
  Settings,
  Shield,
  Trash2,
  XCircle,
  Zap,
} from 'lucide-react'
import {
  fetchCopilotToken,
  fetchSetupConfig,
  fetchMcpServers,
  pollGitHubDeviceFlow,
  saveSetupConfig,
  startGitHubDeviceFlow,
  testTelegram,
  testCopilot,
  testLMStudio,
  addMcpServer,
  removeMcpServer,
  toggleMcpServer,
  reloadMcpServers,
  type AddMcpServerRequest,
  type CopilotTestResponse,
  type CopilotTokenResponse,
  type DeviceCodeResponse,
  type McpServerStatus,
  type SetupConfig,
  type TelegramTestResponse,
} from '../api'

// ─────────────────────────────────────────────────────────────────────────────
// Sub-components
// ─────────────────────────────────────────────────────────────────────────────

function SectionCard({
  icon,
  title,
  subtitle,
  children,
}: {
  icon: React.ReactNode
  title: string
  subtitle?: string
  children: React.ReactNode
}) {
  return (
    <div className="setup-card">
      <div className="setup-card-header">
        <span className="setup-card-icon">{icon}</span>
        <div>
          <h3 className="setup-card-title">{title}</h3>
          {subtitle && <p className="setup-card-subtitle">{subtitle}</p>}
        </div>
      </div>
      <div className="setup-card-body">{children}</div>
    </div>
  )
}

function StatusBadge({ ok, label }: { ok: boolean | null; label: string }) {
  if (ok === null)
    return <span className="setup-badge setup-badge--idle">{label}</span>
  return ok ? (
    <span className="setup-badge setup-badge--ok">
      <CheckCircle size={12} /> {label}
    </span>
  ) : (
    <span className="setup-badge setup-badge--err">
      <XCircle size={12} /> {label}
    </span>
  )
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  const copy = () => {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    })
  }
  return (
    <button className="setup-copy-btn" onClick={copy} title="Copia">
      {copied ? <ClipboardCheck size={14} /> : <Clipboard size={14} />}
      {copied ? 'Copiato' : 'Copia'}
    </button>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Provider selection section
// ─────────────────────────────────────────────────────────────────────────────

function ProviderSection({
  activeProvider,
  onSelect,
  saving,
}: {
  activeProvider: SetupConfig['llm_provider']
  onSelect: (p: SetupConfig['llm_provider']) => void
  saving: boolean
}) {
  const tiles: { id: SetupConfig['llm_provider']; icon: React.ReactNode; name: string; desc: string }[] = [
    { id: 'opencode',   icon: <Zap size={22} className="provider-tile-icon" />,     name: 'OpenCode',        desc: 'Cloud · Big Pickle e altri' },
    { id: 'openrouter', icon: <Zap size={22} className="provider-tile-icon" />,     name: 'OpenRouter',      desc: 'Cloud · oltre 300 modelli' },
    { id: 'cerebras',   icon: <Zap size={22} className="provider-tile-icon" />,     name: 'Cerebras',        desc: 'Cloud · gratuito · 1800 token/s' },
    { id: 'unsloth',    icon: <Zap size={22} className="provider-tile-icon" />,     name: 'Unsloth Studio',  desc: 'Locale · localhost:2242' },
    { id: 'lm_studio',  icon: <Server size={22} className="provider-tile-icon" />,  name: 'LM Studio',       desc: 'Locale · compatibile OpenAI' },
    { id: 'ollama',     icon: <Power size={22} className="provider-tile-icon" />,   name: 'Ollama',          desc: 'Locale · llama3, mistral…' },
    { id: 'openai',     icon: <Zap size={22} className="provider-tile-icon" />,     name: 'OpenAI',          desc: 'Cloud · GPT-4o, o3…' },
    { id: 'groq',       icon: <Zap size={22} className="provider-tile-icon" />,     name: 'Groq',            desc: 'Cloud · Llama 3 molto veloce' },
    { id: 'anthropic',  icon: <Shield size={22} className="provider-tile-icon" />,  name: 'Anthropic',       desc: 'Cloud · Claude Haiku, Sonnet, Opus' },
    { id: 'copilot',    icon: <GitBranch size={22} className="provider-tile-icon" />, name: 'GitHub Copilot', desc: 'Cloud · GPT-4o, Claude e altri' },
  ]

  return (
    <SectionCard
      icon={<Settings size={18} />}
      title="Modello"
      subtitle="Il servizio che genera le risposte di ECHO"
    >
      <div className="provider-tiles">
        {tiles.map((t) => (
          <button
            key={t.id}
            className={`provider-tile${activeProvider === t.id ? ' provider-tile--active' : ''}`}
            onClick={() => onSelect(t.id)}
            disabled={saving}
          >
            {t.icon}
            <div className="provider-tile-info">
              <span className="provider-tile-name">{t.name}</span>
              <span className="provider-tile-desc">{t.desc}</span>
            </div>
            {activeProvider === t.id && <CheckCircle size={15} className="provider-tile-check" />}
          </button>
        ))}
      </div>
    </SectionCard>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// LM Studio section
// ─────────────────────────────────────────────────────────────────────────────

function LMStudioSection({
  config,
  onSave,
}: {
  config: SetupConfig
  onSave: (updates: Partial<SetupConfig>) => Promise<void>
}) {
  const [baseUrl, setBaseUrl] = useState(config.lm_studio_base_url)
  const [model, setModel] = useState(config.lm_studio_model)
  const [embedModel, setEmbedModel] = useState(config.lm_studio_embedding_model)
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testResult, setTestResult] = useState<{
    ok: boolean
    models?: string[]
    error?: string
  } | null>(null)

  const handleTest = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      const r = await testLMStudio(baseUrl)
      setTestResult(r)
    } catch (e) {
      setTestResult({ ok: false, error: String(e) })
    } finally {
      setTesting(false)
    }
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      await onSave({
        lm_studio_base_url: baseUrl,
        lm_studio_model: model,
        lm_studio_embedding_model: embedModel,
      })
    } finally {
      setSaving(false)
    }
  }

  const dirty =
    baseUrl !== config.lm_studio_base_url ||
    model !== config.lm_studio_model ||
    embedModel !== config.lm_studio_embedding_model

  return (
    <SectionCard
      icon={<Server size={18} />}
      title="LM Studio"
      subtitle="Modelli in esecuzione su questo computer"
    >
      <div className="setup-field-group">
        <label className="setup-label">Indirizzo dell’API</label>
        <div className="setup-input-row">
          <input
            className="setup-input"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="http://localhost:1234/v1"
          />
          <button className="setup-btn setup-btn--secondary" onClick={handleTest} disabled={testing}>
            {testing ? <Loader size={14} className="spin" /> : <RefreshCw size={14} />}
            Prova
          </button>
        </div>
        {testResult && (
          <div className={`setup-test-result ${testResult.ok ? 'ok' : 'err'}`}>
            {testResult.ok ? (
              <>
                <CheckCircle size={14} />
                <span>Collegato, modelli caricati: {testResult.models?.length ?? 0}</span>
                {testResult.models && testResult.models.length > 0 && (
                  <div className="setup-model-list">
                    {testResult.models.map((m) => (
                      <span key={m} className="setup-model-tag">
                        {m}
                      </span>
                    ))}
                  </div>
                )}
              </>
            ) : (
              <>
                <XCircle size={14} />
                <span>{testResult.error}</span>
              </>
            )}
          </div>
        )}
      </div>

      <div className="setup-field-group">
        <label className="setup-label">Modello per la chat</label>
        <input
          className="setup-input"
          value={model}
          onChange={(e) => setModel(e.target.value)}
          placeholder="model-name"
        />
      </div>

      <div className="setup-field-group">
        <label className="setup-label">Modello per l’indice dei ricordi</label>
        <input
          className="setup-input"
          value={embedModel}
          onChange={(e) => setEmbedModel(e.target.value)}
          placeholder="embedding-model-name"
        />
      </div>

      <div className="setup-actions">
        <button
          className="setup-btn setup-btn--primary"
          onClick={handleSave}
          disabled={!dirty || saving}
        >
          {saving ? <Loader size={14} className="spin" /> : <Settings size={14} />}
          Salva
        </button>
        {!dirty && (
          <span className="setup-saved-label">
            <CheckCircle size={12} /> Salvato
          </span>
        )}
      </div>
    </SectionCard>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Generic API-key + model section (reused by OpenAI / Groq / Anthropic)
// ─────────────────────────────────────────────────────────────────────────────

function ApiKeySection({
  icon,
  title,
  subtitle,
  apiKeyLabel,
  apiKeyPlaceholder,
  apiKeyValue,
  modelLabel,
  modelValue,
  modelPlaceholder,
  modelSuggestions,
  extraFields,
  onSave,
}: {
  icon: React.ReactNode
  title: string
  subtitle: string
  apiKeyLabel: string
  apiKeyPlaceholder: string
  apiKeyValue: string
  modelLabel: string
  modelValue: string
  modelPlaceholder: string
  modelSuggestions: string[]
  extraFields?: React.ReactNode
  onSave: (apiKey: string, model: string) => Promise<void>
}) {
  const [apiKey, setApiKey] = useState(apiKeyValue === '***' ? '' : apiKeyValue)
  const [model, setModel] = useState(modelValue)
  const [saving, setSaving] = useState(false)
  const dirty = (apiKey !== '' && apiKey !== apiKeyValue) || model !== modelValue

  const handleSave = async () => {
    setSaving(true)
    try { await onSave(apiKey, model) } finally { setSaving(false) }
  }

  const listId = `model-list-${title.replace(/\s/g, '-').toLowerCase()}`

  return (
    <SectionCard icon={icon} title={title} subtitle={subtitle}>
      <div className="setup-field-group">
        <label className="setup-label">{apiKeyLabel}</label>
        <input
          className="setup-input"
          type="password"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          placeholder={apiKeyPlaceholder}
          autoComplete="off"
        />
        {apiKeyValue === '***' && (
          <p className="setup-mcp-hint" style={{ color: '#00a888' }}>
            <CheckCircle size={11} style={{ display: 'inline', marginRight: 4 }} />
            Chiave salvata. Scrivine una nuova per cambiarla
          </p>
        )}
      </div>

      <div className="setup-field-group">
        <label className="setup-label">{modelLabel}</label>
        <input
          className="setup-input"
          list={listId}
          value={model}
          onChange={(e) => setModel(e.target.value)}
          placeholder={modelPlaceholder}
        />
        <datalist id={listId}>
          {modelSuggestions.map((m) => <option key={m} value={m} />)}
        </datalist>
      </div>

      {extraFields}

      <div className="setup-actions">
        <button
          className="setup-btn setup-btn--primary"
          onClick={handleSave}
          disabled={!dirty || saving}
        >
          {saving ? <Loader size={14} className="spin" /> : <Settings size={14} />}
          Salva
        </button>
        {!dirty && apiKeyValue === '***' && (
          <span className="setup-saved-label"><CheckCircle size={12} /> Salvato</span>
        )}
      </div>
    </SectionCard>
  )
}

function OpenCodeSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  const [baseUrl, setBaseUrl] = useState(config.opencode_base_url || 'https://opencode.ai/zen/v1')
  return (
    <ApiKeySection
      icon={<Zap size={18} />}
      title="OpenCode"
      subtitle="La chiave si crea su opencode.ai"
      apiKeyLabel="API Key"
      apiKeyPlaceholder="sk-..."
      apiKeyValue={config.opencode_api_key}
      modelLabel="Modello"
      modelValue={config.opencode_model || 'big-pickle'}
      modelPlaceholder="big-pickle"
      modelSuggestions={['big-pickle']}
      extraFields={
        <div className="setup-field-group">
          <label className="setup-label">Indirizzo</label>
          <input
            className="setup-input"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://opencode.ai/zen/v1"
          />
          <p className="setup-mcp-hint">Compatibile OpenAI · documentazione: opencode.ai/docs/zen</p>
        </div>
      }
      onSave={async (apiKey, model) => {
        await onSave({ opencode_api_key: apiKey || undefined, opencode_model: model, opencode_base_url: baseUrl })
      }}
    />
  )
}

function CerebrasSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  return (
    <ApiKeySection
      icon={<Zap size={18} />}
      title="Cerebras"
      subtitle="Gratuito e molto veloce. La chiave si crea su cloud.cerebras.ai"
      apiKeyLabel="API Key"
      apiKeyPlaceholder="csk-..."
      apiKeyValue={config.cerebras_api_key}
      modelLabel="Modello"
      modelValue={config.cerebras_model || 'llama-3.3-70b'}
      modelPlaceholder="llama-3.3-70b"
      modelSuggestions={[
        'llama-3.3-70b',
        'llama3.1-8b',
        'llama-4-scout-17b-16e-instruct',
      ]}
      onSave={async (apiKey, model) => {
        await onSave({ cerebras_api_key: apiKey || undefined, cerebras_model: model, cerebras_base_url: config.cerebras_base_url })
      }}
    />
  )
}

function UnslothSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  return (
    <ApiKeySection
      icon={<Zap size={18} />}
      title="Unsloth Studio"
      subtitle="Server locale. Si avvia con unsloth-studio serve, porta 2242"
      apiKeyLabel="API Key"
      apiKeyPlaceholder="unsloth (local server ignores key)"
      apiKeyValue={config.unsloth_api_key}
      modelLabel="Modello"
      modelValue={config.unsloth_model || 'unsloth/Llama-3.2-3B-Instruct'}
      modelPlaceholder="unsloth/Llama-3.2-3B-Instruct"
      modelSuggestions={[
        'unsloth/Llama-3.2-3B-Instruct',
        'unsloth/Llama-3.2-1B-Instruct',
        'unsloth/Llama-3.1-8B-Instruct',
        'unsloth/mistral-7b-instruct-v0.3',
        'unsloth/Qwen2.5-7B-Instruct',
        'unsloth/gemma-2-9b-it',
      ]}
      onSave={async (apiKey, model) => {
        await onSave({ unsloth_api_key: apiKey || undefined, unsloth_model: model, unsloth_base_url: config.unsloth_base_url })
      }}
    />
  )
}

function OpenRouterSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  return (
    <ApiKeySection
      icon={<Zap size={18} />}
      title="OpenRouter"
      subtitle="Oltre 300 modelli con una chiave sola, da creare su openrouter.ai/keys"
      apiKeyLabel="API Key"
      apiKeyPlaceholder="sk-or-..."
      apiKeyValue={config.openrouter_api_key}
      modelLabel="Modello"
      modelValue={config.openrouter_model || 'openai/gpt-4o-mini'}
      modelPlaceholder="openai/gpt-4o-mini"
      modelSuggestions={[
        'openai/gpt-4o-mini',
        'openai/gpt-4o',
        'google/gemini-2.0-flash-exp',
        'meta-llama/llama-3.3-70b-instruct',
        'mistralai/mistral-nemo',
        'deepseek/deepseek-chat',
      ]}
      onSave={async (apiKey, model) => {
        await onSave({ openrouter_api_key: apiKey || undefined, openrouter_model: model, openrouter_base_url: config.openrouter_base_url })
      }}
    />
  )
}

function OpenAISection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  const [baseUrl, setBaseUrl] = useState(config.openai_base_url)
  return (
    <ApiKeySection
      icon={<Zap size={18} />}
      title="OpenAI"
      subtitle="OpenAI o qualsiasi servizio compatibile"
      apiKeyLabel="API Key"
      apiKeyPlaceholder="sk-..."
      apiKeyValue={config.openai_api_key}
      modelLabel="Modello"
      modelValue={config.openai_model}
      modelPlaceholder="gpt-4o-mini"
      modelSuggestions={['gpt-4o', 'gpt-4o-mini', 'gpt-4.1', 'gpt-4.1-mini', 'o3', 'o3-mini', 'o4-mini']}
      extraFields={
        <div className="setup-field-group">
          <label className="setup-label">Indirizzo</label>
          <input
            className="setup-input"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="https://api.openai.com/v1"
          />
          <p className="setup-mcp-hint">Cambialo per usare un altro servizio compatibile</p>
        </div>
      }
      onSave={async (apiKey, model) => {
        await onSave({ openai_api_key: apiKey || undefined, openai_model: model, openai_base_url: baseUrl })
      }}
    />
  )
}

function GroqSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  return (
    <ApiKeySection
      icon={<Zap size={18} />}
      title="Groq"
      subtitle="Molto veloce, con piano gratuito su console.groq.com"
      apiKeyLabel="API Key"
      apiKeyPlaceholder="gsk_..."
      apiKeyValue={config.groq_api_key}
      modelLabel="Modello"
      modelValue={config.groq_model}
      modelPlaceholder="llama-3.3-70b-versatile"
      modelSuggestions={['llama-3.3-70b-versatile', 'llama-3.1-8b-instant', 'llama-3.2-90b-vision-preview', 'mixtral-8x7b-32768', 'gemma2-9b-it']}
      onSave={async (apiKey, model) => {
        await onSave({ groq_api_key: apiKey || undefined, groq_model: model })
      }}
    />
  )
}

function AnthropicSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  return (
    <ApiKeySection
      icon={<Shield size={18} />}
      title="Anthropic"
      subtitle="Modelli Claude. La chiave si crea su console.anthropic.com"
      apiKeyLabel="API Key"
      apiKeyPlaceholder="sk-ant-..."
      apiKeyValue={config.anthropic_api_key}
      modelLabel="Modello"
      modelValue={config.anthropic_model}
      modelPlaceholder="claude-haiku-5-5"
      modelSuggestions={['claude-haiku-5-5', 'claude-sonnet-5-6', 'claude-opus-5-6']}
      onSave={async (apiKey, model) => {
        await onSave({ anthropic_api_key: apiKey || undefined, anthropic_model: model })
      }}
    />
  )
}

function OllamaSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  const [baseUrl, setBaseUrl] = useState(config.ollama_base_url)
  const [model, setModel] = useState(config.ollama_chat_model)
  const [saving, setSaving] = useState(false)
  const dirty = baseUrl !== config.ollama_base_url || model !== config.ollama_chat_model

  return (
    <SectionCard icon={<Power size={18} />} title="Ollama" subtitle="Modelli locali con Ollama, da ollama.ai">
      <div className="setup-field-group">
        <label className="setup-label">Indirizzo di Ollama</label>
        <input
          className="setup-input"
          value={baseUrl}
          onChange={(e) => setBaseUrl(e.target.value)}
          placeholder="http://localhost:11434"
        />
      </div>
      <div className="setup-field-group">
        <label className="setup-label">Modello per la chat</label>
        <input
          className="setup-input"
          list="ollama-models-list"
          value={model}
          onChange={(e) => setModel(e.target.value)}
          placeholder="llama3.2"
        />
        <datalist id="ollama-models-list">
          {['llama3.2', 'llama3.1', 'mistral', 'gemma3', 'qwen2.5', 'phi4', 'deepseek-r1'].map((m) => (
            <option key={m} value={m} />
          ))}
        </datalist>
        <p className="setup-mcp-hint">Prima scarica il modello con <code>ollama pull &lt;model&gt;</code></p>
      </div>
      <div className="setup-actions">
        <button
          className="setup-btn setup-btn--primary"
          onClick={async () => {
            setSaving(true)
            try { await onSave({ ollama_base_url: baseUrl, ollama_chat_model: model }) }
            finally { setSaving(false) }
          }}
          disabled={!dirty || saving}
        >
          {saving ? <Loader size={14} className="spin" /> : <Settings size={14} />}
          Salva
        </button>
        {!dirty && <span className="setup-saved-label"><CheckCircle size={12} /> Salvato</span>}
      </div>
    </SectionCard>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// GitHub device flow section
// ─────────────────────────────────────────────────────────────────────────────

type DeviceFlowStage =
  | 'idle'
  | 'start-loading'
  | 'awaiting-user'
  | 'polling'
  | 'success'
  | 'error'

function GitHubSection({
  config,
  onSave,
}: {
  config: SetupConfig
  onSave: (updates: Partial<SetupConfig>) => Promise<void>
}) {
  const COPILOT_MODELS = ['gpt-4o', 'gpt-4.1', 'claude-3.5-sonnet', 'o1', 'o3-mini']
  const [copilotModel, setCopilotModel] = useState(config.copilot_model)
  const [savingModel, setSavingModel] = useState(false)
  const [stage, setStage] = useState<DeviceFlowStage>('idle')
  const [deviceCode, setDeviceCode] = useState<DeviceCodeResponse | null>(null)
  const [errorMsg, setErrorMsg] = useState('')
  const [copilotToken, setCopilotToken] = useState<CopilotTokenResponse | null>(null)
  const [fetchingCopilot, setFetchingCopilot] = useState(false)
  const [hasToken, setHasToken] = useState(config.has_github_token)
  const [testingCopilot, setTestingCopilot] = useState(false)
  const [copilotTestResult, setCopilotTestResult] = useState<CopilotTestResponse | null>(null)

  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const pollIntervalSec = useRef(5)

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
  }, [])

  // cleanup on unmount
  useEffect(() => () => stopPolling(), [stopPolling])

  const startPoll = useCallback(
    (dc: DeviceCodeResponse) => {
      pollIntervalSec.current = dc.interval ?? 5
      setStage('polling')

      pollRef.current = setInterval(async () => {
        try {
          const res = await pollGitHubDeviceFlow(dc.device_code)

          if (res.access_token) {
            stopPolling()
            await saveSetupConfig({ github_token: res.access_token })
            await onSave({}) // refresh parent config
            setHasToken(true)
            setStage('success')
          } else if (res.error === 'slow_down') {
            pollIntervalSec.current += 5
          } else if (
            res.error === 'expired_token' ||
            res.error === 'access_denied'
          ) {
            stopPolling()
            setErrorMsg(res.error_description ?? res.error ?? 'Richiesta scaduta')
            setStage('error')
          }
          // 'authorization_pending' → keep polling
        } catch (err) {
          stopPolling()
          setErrorMsg(String(err))
          setStage('error')
        }
      }, pollIntervalSec.current * 1000)
    },
    [stopPolling, onSave],
  )

  const handleStart = async () => {
    setStage('start-loading')
    setErrorMsg('')
    try {
      const dc = await startGitHubDeviceFlow()
      setDeviceCode(dc)
      setStage('awaiting-user')
    } catch (err) {
      setErrorMsg(String(err))
      setStage('error')
    }
  }

  const handleAuthorized = () => {
    if (!deviceCode) return
    startPoll(deviceCode)
  }

  const handleReset = () => {
    stopPolling()
    setStage('idle')
    setDeviceCode(null)
    setErrorMsg('')
  }

  const handleGetCopilotToken = async () => {
    setFetchingCopilot(true)
    setCopilotToken(null)
    try {
      const t = await fetchCopilotToken()
      setCopilotToken(t)
    } catch (err) {
      setErrorMsg(String(err))
    } finally {
      setFetchingCopilot(false)
    }
  }

  const handleTestCopilot = async () => {
    setTestingCopilot(true)
    setCopilotTestResult(null)
    try {
      const result = await testCopilot()
      setCopilotTestResult(result)
    } catch (err) {
      setCopilotTestResult({ ok: false, error: String(err) })
    } finally {
      setTestingCopilot(false)
    }
  }

  return (
    <SectionCard
      icon={<GitBranch size={18} />}
      title="GitHub"
      subtitle="Accesso come in VS Code, senza configurare un’app"
    >
      {/* Copilot model selector */}
      <div className="setup-field-group">
        <label className="setup-label">Modello Copilot</label>
        <div className="setup-input-row">
          <input
            className="setup-input"
            list="copilot-models-list"
            value={copilotModel}
            onChange={(e) => setCopilotModel(e.target.value)}
            placeholder="gpt-4o"
          />
          <datalist id="copilot-models-list">
            {COPILOT_MODELS.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
          <button
            className="setup-btn setup-btn--secondary"
            onClick={async () => {
              setSavingModel(true)
              try { await onSave({ copilot_model: copilotModel }) }
              finally { setSavingModel(false) }
            }}
            disabled={savingModel || copilotModel === config.copilot_model}
          >
            {savingModel ? <Loader size={14} className="spin" /> : <Settings size={14} />}
            Salva
          </button>
        </div>
      </div>

      {/* Status + action area */}
      {stage === 'idle' && (
        <button
          className="setup-btn setup-btn--primary setup-btn--github"
          onClick={handleStart}
        >
          <GitBranch size={15} />
          Accedi con GitHub
        </button>
      )}

      {stage === 'start-loading' && (
        <div className="setup-loading-row">
          <Loader size={16} className="spin" />
          Richiesta del codice a GitHub…
        </div>
      )}

      {stage === 'awaiting-user' && deviceCode && (
        <div className="setup-device-flow-box">
          <p className="setup-device-instructions">
            Apri questo indirizzo e scrivi il codice per autorizzare ECHO:
          </p>

          <div className="setup-device-row">
            <a
              href={deviceCode.verification_uri}
              target="_blank"
              rel="noreferrer"
              className="setup-verification-url"
            >
              {deviceCode.verification_uri}
              <ExternalLink size={12} />
            </a>
          </div>

          <div className="setup-user-code-box">
            <span className="setup-user-code">{deviceCode.user_code}</span>
            <CopyButton text={deviceCode.user_code} />
          </div>

          <div className="setup-device-actions">
            <button className="setup-btn setup-btn--primary" onClick={handleAuthorized}>
              <CheckCircle size={14} />
              Ho autorizzato, continua
            </button>
            <button className="setup-btn setup-btn--ghost" onClick={handleReset}>
              Annulla
            </button>
          </div>
        </div>
      )}

      {stage === 'polling' && (
        <div className="setup-polling-row">
          <Loader size={16} className="spin" />
          <span>In attesa dell’autorizzazione…</span>
          <button className="setup-btn setup-btn--ghost setup-btn--sm" onClick={handleReset}>
            Annulla
          </button>
        </div>
      )}

      {stage === 'success' && (
        <div className="setup-success-box">
          <CheckCircle size={18} />
          <div>
            <strong>GitHub collegato</strong>
            <p>Token salvato nel file .env</p>
          </div>
          <button className="setup-btn setup-btn--ghost setup-btn--sm" onClick={handleReset}>
            <RefreshCw size={13} /> Accedi di nuovo
          </button>
        </div>
      )}

      {stage === 'error' && (
        <div className="setup-error-box">
          <XCircle size={16} />
          <span>{errorMsg}</span>
          <button className="setup-btn setup-btn--ghost setup-btn--sm" onClick={handleReset}>
            Riprova
          </button>
        </div>
      )}

      {/* Already authenticated banner */}
      {hasToken && stage === 'idle' && (
        <div className="setup-already-authed">
          <CheckCircle size={14} />
          <span>Il token GitHub è salvato nel file .env</span>
        </div>
      )}

      {/* Copilot token sub-section */}
      {(hasToken || stage === 'success') && (
        <div className="setup-copilot-section">
          <div className="setup-copilot-header">
            <Zap size={14} />
            <span>Token di GitHub Copilot</span>
          </div>
          <p className="setup-copilot-desc">
            Con l’accesso GitHub puoi ottenere un token temporaneo, valido circa 30 minuti, per usare Copilot come modello di ECHO.
          </p>
          <button
            className="setup-btn setup-btn--accent"
            onClick={handleGetCopilotToken}
            disabled={fetchingCopilot}
          >
            {fetchingCopilot ? (
              <Loader size={14} className="spin" />
            ) : (
              <Shield size={14} />
            )}
            Ottieni il token
          </button>

          <button
            className="setup-btn setup-btn--secondary"
            onClick={handleTestCopilot}
            disabled={testingCopilot}
          >
            {testingCopilot ? <Loader size={14} className="spin" /> : <Zap size={14} />}
            Prova la connessione
          </button>

          {copilotTestResult && (
            <div className={`setup-test-result ${copilotTestResult.ok ? 'ok' : 'err'}`}>
              {copilotTestResult.ok ? (
                <>
                  <CheckCircle size={14} />
                  <span>Collegato, modello: {copilotTestResult.model}</span>
                </>
              ) : (
                <>
                  <XCircle size={14} />
                  <span>{copilotTestResult.error}</span>
                </>
              )}
            </div>
          )}

          {copilotToken && (
            <div className="setup-copilot-result">
              <div className="setup-field-group">
                <label className="setup-label">Indirizzo dell’API</label>
                <div className="setup-code-row">
                  <code className="setup-code">{copilotToken.endpoint}</code>
                  <CopyButton text={copilotToken.endpoint} />
                </div>
              </div>
              <div className="setup-field-group">
                <label className="setup-label">Token</label>
                <div className="setup-code-row">
                  <code className="setup-code setup-code--token">
                    {copilotToken.token.slice(0, 24)}…
                  </code>
                  <CopyButton text={copilotToken.token} />
                </div>
              </div>
              <p className="setup-copilot-expires">
                Scade: {new Date(copilotToken.expires_at).toLocaleTimeString('it-IT')}
              </p>
              <p className="setup-copilot-hint">
                Per usarlo a mano, metti l’indirizzo in <strong>LM_STUDIO_BASE_URL</strong> e il token in <strong>LM_STUDIO_API_KEY</strong>.
              </p>
            </div>
          )}
        </div>
      )}
    </SectionCard>
  )
}

function EmbeddingSection({ config, onSave }: { config: SetupConfig; onSave: (u: Partial<SetupConfig>) => Promise<void> }) {
  const [ollamaModel, setOllamaModel] = useState(config.ollama_embedding_model || '')
  const [ollamaUrl, setOllamaUrl] = useState(config.ollama_base_url || '')
  const [hfModel, setHfModel] = useState(config.hf_embedding_model || '')
  const [hfToken, setHfToken] = useState('')
  const [lmModel, setLmModel] = useState(config.lm_studio_embedding_model || '')
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)

  const handleSave = async () => {
    setSaving(true)
    try {
      const updates: Partial<SetupConfig> = {
        ollama_embedding_model: ollamaModel || undefined,
        ollama_base_url: ollamaUrl || undefined,
        hf_embedding_model: hfModel || undefined,
        lm_studio_embedding_model: lmModel || undefined,
      }
      if (hfToken.trim()) updates.hf_token = hfToken.trim()
      await onSave(updates)
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } finally {
      setSaving(false)
    }
  }

  return (
    <SectionCard icon={null} title="Indice dei ricordi" subtitle="Servizi che rendono i ricordi ricercabili. ECHO usa il primo che risponde">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* Ollama */}
        <div>
          <div style={{ color: '#338ced', fontWeight: 600, fontSize: 12, marginBottom: 6 }}>1. Ollama (locale)</div>
          <div className="setup-field-group" style={{ display: 'flex', gap: 8 }}>
            <div style={{ flex: 1 }}>
              <label className="setup-label">Indirizzo</label>
              <input className="setup-input" value={ollamaUrl} onChange={e => setOllamaUrl(e.target.value)} placeholder="http://localhost:11434" />
            </div>
            <div style={{ flex: 2 }}>
              <label className="setup-label">Modello per l’indice dei ricordi</label>
              <input className="setup-input" value={ollamaModel} onChange={e => setOllamaModel(e.target.value)} placeholder="paraphrase-multilingual:278m-mpnet-base-v2-fp16" />
            </div>
          </div>
          <p className="setup-mcp-hint">Must produce 768-dim vectors. Pull: <code>ollama pull {ollamaModel || 'paraphrase-multilingual:278m-mpnet-base-v2-fp16'}</code></p>
        </div>
        {/* LM Studio */}
        <div>
          <div style={{ color: '#a9a9b4', fontWeight: 600, fontSize: 12, marginBottom: 6 }}>2. LM Studio (locale)</div>
          <div className="setup-field-group">
            <label className="setup-label">Modello per l’indice dei ricordi</label>
            <input className="setup-input" value={lmModel} onChange={e => setLmModel(e.target.value)} placeholder="text-embedding-nomic-embed-text-v1.5" />
          </div>
        </div>
        {/* HuggingFace */}
        <div>
          <div style={{ color: '#a9a9b4', fontWeight: 600, fontSize: 12, marginBottom: 6 }}>3. HuggingFace (cloud)</div>
          <div className="setup-field-group" style={{ display: 'flex', gap: 8 }}>
            <div style={{ flex: 2 }}>
              <label className="setup-label">Modello</label>
              <input className="setup-input" value={hfModel} onChange={e => setHfModel(e.target.value)} placeholder="sentence-transformers/paraphrase-multilingual-mpnet-base-v2" />
            </div>
            <div style={{ flex: 1 }}>
              <label className="setup-label">Token HuggingFace (facoltativo)</label>
              <input className="setup-input" type="password" value={hfToken} onChange={e => setHfToken(e.target.value)} placeholder="hf_..." />
            </div>
          </div>
          <p className="setup-mcp-hint">⚠️ Model must produce 768-dim vectors to match ChromaDB collections.</p>
        </div>
        <button className="setup-save-btn" onClick={handleSave} disabled={saving}>
          {saving ? 'Salvataggio…' : saved ? 'Salvato' : 'Salva'}
        </button>
      </div>
    </SectionCard>
  )
}

function TelegramSection({
  config,
  onSave,
}: {
  config: SetupConfig
  onSave: (updates: Partial<SetupConfig>) => Promise<void>
}) {
  const [enabled, setEnabled] = useState(config.telegram_enabled)
  const [botToken, setBotToken] = useState('')
  const [apiBaseUrl, setApiBaseUrl] = useState(config.telegram_api_base_url)
  const [pollInterval, setPollInterval] = useState(String(config.telegram_poll_interval_seconds))
  const [updateTimeout, setUpdateTimeout] = useState(String(config.telegram_update_timeout_seconds))
  const [requestTimeout, setRequestTimeout] = useState(String(config.telegram_request_timeout_seconds))
  const [allowedChatIds, setAllowedChatIds] = useState(config.telegram_allowed_chat_ids.join(', '))
  const [historyTurns, setHistoryTurns] = useState(String(config.telegram_history_turns))
  const [maxReplyChars, setMaxReplyChars] = useState(String(config.telegram_max_reply_chars))
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<TelegramTestResponse | null>(null)

  useEffect(() => {
    setEnabled(config.telegram_enabled)
    setBotToken('')
    setApiBaseUrl(config.telegram_api_base_url)
    setPollInterval(String(config.telegram_poll_interval_seconds))
    setUpdateTimeout(String(config.telegram_update_timeout_seconds))
    setRequestTimeout(String(config.telegram_request_timeout_seconds))
    setAllowedChatIds(config.telegram_allowed_chat_ids.join(', '))
    setHistoryTurns(String(config.telegram_history_turns))
    setMaxReplyChars(String(config.telegram_max_reply_chars))
  }, [
    config.telegram_enabled,
    config.telegram_api_base_url,
    config.telegram_poll_interval_seconds,
    config.telegram_update_timeout_seconds,
    config.telegram_request_timeout_seconds,
    config.telegram_allowed_chat_ids,
    config.telegram_history_turns,
    config.telegram_max_reply_chars,
  ])

  const parseChatIds = (raw: string): number[] => {
    return raw
      .split(/[\s,]+/)
      .map((x) => x.trim())
      .filter(Boolean)
      .map((x) => Number.parseInt(x, 10))
      .filter((n) => Number.isFinite(n))
  }

  const normalizedCurrentChats = (config.telegram_allowed_chat_ids || []).join(',')
  const normalizedInputChats = parseChatIds(allowedChatIds).join(',')

  const numericPoll = Number.parseFloat(pollInterval)
  const numericUpdate = Number.parseInt(updateTimeout, 10)
  const numericRequest = Number.parseFloat(requestTimeout)
  const numericHistory = Number.parseInt(historyTurns, 10)
  const numericMaxReply = Number.parseInt(maxReplyChars, 10)

  const tokenDirty = botToken.trim().length > 0
  const dirty =
    tokenDirty ||
    enabled !== config.telegram_enabled ||
    apiBaseUrl.trim() !== config.telegram_api_base_url ||
    numericPoll !== config.telegram_poll_interval_seconds ||
    numericUpdate !== config.telegram_update_timeout_seconds ||
    numericRequest !== config.telegram_request_timeout_seconds ||
    normalizedInputChats !== normalizedCurrentChats ||
    numericHistory !== config.telegram_history_turns ||
    numericMaxReply !== config.telegram_max_reply_chars

  const handleSave = async () => {
    setSaving(true)
    try {
      const updates: Partial<SetupConfig> = {
        telegram_enabled: enabled,
        telegram_api_base_url: apiBaseUrl.trim() || 'https://api.telegram.org',
        telegram_poll_interval_seconds: Number.isFinite(numericPoll)
          ? numericPoll
          : config.telegram_poll_interval_seconds,
        telegram_update_timeout_seconds: Number.isFinite(numericUpdate)
          ? numericUpdate
          : config.telegram_update_timeout_seconds,
        telegram_request_timeout_seconds: Number.isFinite(numericRequest)
          ? numericRequest
          : config.telegram_request_timeout_seconds,
        telegram_allowed_chat_ids: parseChatIds(allowedChatIds),
        telegram_history_turns: Number.isFinite(numericHistory)
          ? numericHistory
          : config.telegram_history_turns,
        telegram_max_reply_chars: Number.isFinite(numericMaxReply)
          ? numericMaxReply
          : config.telegram_max_reply_chars,
      }

      if (botToken.trim()) {
        updates.telegram_bot_token = botToken.trim()
      }

      await onSave(updates)
      setTestResult(null)
    } finally {
      setSaving(false)
    }
  }

  const handleTest = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      const res = await testTelegram({
        bot_token: botToken.trim() || undefined,
        api_base_url: apiBaseUrl.trim() || undefined,
      })
      setTestResult(res)
    } catch (e) {
      setTestResult({ ok: false, error: String(e) })
    } finally {
      setTesting(false)
    }
  }

  return (
    <SectionCard
      icon={<Zap size={18} />}
      title="Telegram"
      subtitle="Parla con ECHO da Telegram"
    >
      <div className="setup-field-group">
        <label className="setup-label">Stato</label>
        <div className="setup-input-row">
          <label className="setup-mcp-hint" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            Attiva Telegram
          </label>
        </div>
      </div>

      <div className="setup-field-group">
        <label className="setup-label">Token del bot</label>
        <input
          className="setup-input"
          type="password"
          value={botToken}
          onChange={(e) => setBotToken(e.target.value)}
          placeholder="123456789:AA..."
          autoComplete="off"
        />
        {config.has_telegram_token && (
          <p className="setup-mcp-hint" style={{ color: '#00a888' }}>
            <CheckCircle size={11} style={{ display: 'inline', marginRight: 4 }} />
            Token salvato. Scrivine uno nuovo per cambiarlo
          </p>
        )}
      </div>

      <div className="setup-field-group">
        <label className="setup-label">Indirizzo dell’API Telegram</label>
        <div className="setup-input-row">
          <input
            className="setup-input"
            value={apiBaseUrl}
            onChange={(e) => setApiBaseUrl(e.target.value)}
            placeholder="https://api.telegram.org"
          />
          <button className="setup-btn setup-btn--secondary" onClick={handleTest} disabled={testing}>
            {testing ? <Loader size={14} className="spin" /> : <RefreshCw size={14} />}
            Prova
          </button>
        </div>
        {testResult && (
          <div className={`setup-test-result ${testResult.ok ? 'ok' : 'err'}`}>
            {testResult.ok ? (
              <>
                <CheckCircle size={14} />
                <span>
                  Collegato: @{testResult.bot_username || 'bot'}
                  {testResult.bot_name ? ` (${testResult.bot_name})` : ''}
                </span>
              </>
            ) : (
              <>
                <XCircle size={14} />
                <span>{testResult.error}</span>
              </>
            )}
          </div>
        )}
      </div>

      <div className="setup-field-group">
        <label className="setup-label">Intervalli e attese</label>
        <div className="setup-input-row">
          <input
            className="setup-input"
            value={pollInterval}
            onChange={(e) => setPollInterval(e.target.value)}
            placeholder="Intervallo (secondi)"
          />
          <input
            className="setup-input"
            value={updateTimeout}
            onChange={(e) => setUpdateTimeout(e.target.value)}
            placeholder="Attesa aggiornamenti (s)"
          />
          <input
            className="setup-input"
            value={requestTimeout}
            onChange={(e) => setRequestTimeout(e.target.value)}
            placeholder="Attesa richiesta (s)"
          />
        </div>
      </div>

      <div className="setup-field-group">
        <label className="setup-label">Chat autorizzate</label>
        <input
          className="setup-input"
          value={allowedChatIds}
          onChange={(e) => setAllowedChatIds(e.target.value)}
          placeholder="e.g. 123456789, -1001234567890"
        />
        <p className="setup-mcp-hint">
          ID separati da virgola. Se è vuoto, chiunque trovi il bot può usarlo.
        </p>
      </div>

      <div className="setup-field-group">
        <label className="setup-label">Conversazione</label>
        <div className="setup-input-row">
          <input
            className="setup-input"
            value={historyTurns}
            onChange={(e) => setHistoryTurns(e.target.value)}
            placeholder="Messaggi ricordati"
          />
          <input
            className="setup-input"
            value={maxReplyChars}
            onChange={(e) => setMaxReplyChars(e.target.value)}
            placeholder="Caratteri per risposta"
          />
        </div>
      </div>

      <p className="setup-mcp-hint" style={{ marginBottom: 10 }}>
        Le modifiche valgono subito dopo il salvataggio.
      </p>

      <div className="setup-actions">
        <button
          className="setup-btn setup-btn--primary"
          onClick={handleSave}
          disabled={!dirty || saving}
        >
          {saving ? <Loader size={14} className="spin" /> : <Settings size={14} />}
          Salva
        </button>
        {!dirty && (
          <span className="setup-saved-label">
            <CheckCircle size={12} /> Salvato
          </span>
        )}
      </div>
    </SectionCard>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// MCP Section
// ─────────────────────────────────────────────────────────────────────────────

function MCPSection() {
  const [servers, setServers] = useState<McpServerStatus[]>([])
  const [loadingServers, setLoadingServers] = useState(true)
  const [reloading, setReloading] = useState(false)
  const [toggling, setToggling] = useState<string | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)

  // Add-server form state
  const [showAddForm, setShowAddForm] = useState(false)
  const [addTransport, setAddTransport] = useState<'stdio' | 'sse'>('stdio')
  const [addName, setAddName] = useState('')
  const [addCommand, setAddCommand] = useState('')
  const [addArgs, setAddArgs] = useState('')
  const [addUrl, setAddUrl] = useState('')
  const [addDesc, setAddDesc] = useState('')
  const [adding, setAdding] = useState(false)
  const [addError, setAddError] = useState('')

  const load = useCallback(async () => {
    try {
      const s = await fetchMcpServers()
      setServers(s)
    } catch {
      // keep empty
    } finally {
      setLoadingServers(false)
    }
  }, [])

  // Poll while any enabled server is still connecting (up to 20 s after mount)
  useEffect(() => {
    load()
    const deadline = Date.now() + 20_000
    const id = setInterval(async () => {
      if (Date.now() > deadline) { clearInterval(id); return }
      try {
        const s = await fetchMcpServers()
        setServers(s)
        const stillConnecting = s.some((x) => x.enabled && !x.connected)
        if (!stillConnecting) clearInterval(id)
      } catch {
        clearInterval(id)
      }
    }, 2_000)
    return () => clearInterval(id)
  }, [load])

  const handleReload = async () => {
    setReloading(true)
    try {
      setServers(await reloadMcpServers())
    } finally {
      setReloading(false)
    }
  }

  const handleToggle = async (name: string, currentEnabled: boolean) => {
    setToggling(name)
    try {
      const updated = await toggleMcpServer(name, !currentEnabled)
      setServers((s) => s.map((x) => (x.name === name ? updated : x)))
    } catch {
      // ignore
    } finally {
      setToggling(null)
    }
  }

  const handleRemove = async (name: string) => {
    setRemoving(name)
    try {
      await removeMcpServer(name)
      setServers((s) => s.filter((x) => x.name !== name))
    } catch {
      // ignore
    } finally {
      setRemoving(null)
    }
  }

  const resetAddForm = () => {
    setAddName('')
    setAddCommand('')
    setAddArgs('')
    setAddUrl('')
    setAddDesc('')
    setAddError('')
    setShowAddForm(false)
  }

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!addName.trim()) return
    setAdding(true)
    setAddError('')
    try {
      const args = addArgs
        .trim()
        .split(/\s+/)
        .filter(Boolean)
      const req: AddMcpServerRequest = {
        name: addName.trim(),
        transport: addTransport,
        description: addDesc.trim() || undefined,
        ...(addTransport === 'stdio'
          ? { command: addCommand.trim(), args }
          : { url: addUrl.trim() }),
      }
      const server = await addMcpServer(req)
      setServers((s) => [...s.filter((x) => x.name !== server.name), server])
      resetAddForm()
    } catch (err) {
      setAddError(String(err))
    } finally {
      setAdding(false)
    }
  }

  const connectedCount = servers.filter((s) => s.connected).length
  const totalTools = servers.reduce((n, s) => n + s.tool_count, 0)

  return (
    <SectionCard
      icon={<Network size={18} />}
      title="Strumenti (MCP)"
      subtitle="Servizi esterni che ECHO può usare durante le risposte"
    >
      {/* Top bar: stats + reload */}
      <div className="setup-mcp-topbar">
        <div className="setup-mcp-stats">
          {!loadingServers && servers.length > 0 && (
            <>
              <span
                className={`setup-badge ${connectedCount > 0 ? 'setup-badge--ok' : 'setup-badge--idle'}`}
              >
                {connectedCount}/{servers.length} collegati
              </span>
              {totalTools > 0 && (
                <span className="setup-badge setup-badge--ok">
                  {totalTools} tool{totalTools !== 1 ? 's' : ''}
                </span>
              )}
            </>
          )}
        </div>
        <button
          className="setup-btn setup-btn--ghost setup-btn--sm"
          onClick={handleReload}
          disabled={reloading}
          title="Rileggi mcp.json"
        >
          {reloading ? <Loader size={13} className="spin" /> : <RefreshCw size={13} />}
          Ricarica
        </button>
      </div>

      {/* Server list */}
      {loadingServers ? (
        <div className="setup-loading-row">
          <Loader size={16} className="spin" />
          Caricamento…
        </div>
      ) : servers.length === 0 ? (
        <div className="setup-mcp-empty">
          <Server size={28} />
          <span>Nessuno strumento configurato</span>
          <p>Aggiungine uno qui sotto o modifica <code>data/mcp.json</code> e ricarica.</p>
        </div>
      ) : (
        <div className="setup-mcp-server-list">
          {servers.map((s) => {
            const state = s.connected ? 'collegati' : s.enabled ? 'error' : 'disabled'
            return (
              <div key={s.name} className={`setup-mcp-server setup-mcp-server--${state}`}>
                <div className="setup-mcp-server-header">
                  <div className="setup-mcp-server-info">
                    <span className="setup-mcp-server-name">{s.name}</span>
                    <span className="setup-mcp-transport-badge">{s.transport}</span>
                    {s.connected && s.tool_count > 0 && (
                      <span className="setup-badge setup-badge--ok setup-badge--sm">
                        {s.tool_count} tool{s.tool_count !== 1 ? 's' : ''}
                      </span>
                    )}
                  </div>
                  <div className="setup-mcp-server-actions">
                    <span className={`setup-mcp-status-dot setup-mcp-status-dot--${state}`} />
                    <span className="setup-mcp-status-label">{state}</span>
                    <button
                      className={`setup-btn setup-btn--ghost setup-btn--sm ${!s.enabled ? 'setup-btn--muted' : ''}`}
                      onClick={() => handleToggle(s.name, s.enabled)}
                      disabled={toggling === s.name}
                      title={s.enabled ? 'Disattiva' : 'Attiva'}
                    >
                      {toggling === s.name ? (
                        <Loader size={13} className="spin" />
                      ) : (
                        <Power size={13} />
                      )}
                    </button>
                    <button
                      className="setup-btn setup-btn--ghost setup-btn--sm setup-btn--danger"
                      onClick={() => handleRemove(s.name)}
                      disabled={removing === s.name}
                      title="Rimuovi"
                    >
                      {removing === s.name ? (
                        <Loader size={13} className="spin" />
                      ) : (
                        <Trash2 size={13} />
                      )}
                    </button>
                  </div>
                </div>
                {s.description && (
                  <p className="setup-mcp-server-desc">{s.description}</p>
                )}
                {s.error && s.enabled && !s.connected && (
                  <div className="setup-test-result err setup-mcp-server-error">
                    <XCircle size={13} />
                    <span>{s.error}</span>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* Add server */}
      {!showAddForm ? (
        <button
          className="setup-btn setup-btn--secondary"
          onClick={() => setShowAddForm(true)}
        >
          <Plus size={14} />
          Aggiungi
        </button>
      ) : (
        <form className="setup-mcp-add-form" onSubmit={handleAdd}>
          <div className="setup-mcp-add-form-title">
            <Plus size={14} />
            Nuovo server MCP
          </div>

          <div className="setup-field-group">
            <label className="setup-label">Nome *</label>
            <input
              className="setup-input"
              value={addName}
              onChange={(e) => setAddName(e.target.value)}
              placeholder="es. fetch, filesystem, brave"
              required
              autoFocus
            />
          </div>

          <div className="setup-field-group">
            <label className="setup-label">Trasporto</label>
            <div className="setup-mcp-transport-tabs">
              {(['stdio', 'sse'] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  className={`setup-mcp-transport-tab ${addTransport === t ? 'active' : ''}`}
                  onClick={() => setAddTransport(t)}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>

          {addTransport === 'stdio' ? (
            <>
              <div className="setup-field-group">
                <label className="setup-label">Comando *</label>
                <input
                  className="setup-input"
                  value={addCommand}
                  onChange={(e) => setAddCommand(e.target.value)}
                  placeholder="e.g. uvx, npx, python"
                  required
                />
              </div>
              <div className="setup-field-group">
                <label className="setup-label">Argomenti</label>
                <input
                  className="setup-input"
                  value={addArgs}
                  onChange={(e) => setAddArgs(e.target.value)}
                  placeholder="e.g. mcp-server-fetch  or  @modelcontextprotocol/server-filesystem /tmp"
                />
                <p className="setup-mcp-hint">Separati da spazi</p>
              </div>
            </>
          ) : (
            <div className="setup-field-group">
              <label className="setup-label">URL *</label>
              <input
                className="setup-input"
                value={addUrl}
                onChange={(e) => setAddUrl(e.target.value)}
                placeholder="http://localhost:3001/sse"
                required
              />
            </div>
          )}

          <div className="setup-field-group">
            <label className="setup-label">Descrizione</label>
            <input
              className="setup-input"
              value={addDesc}
              onChange={(e) => setAddDesc(e.target.value)}
              placeholder="Facoltativa"
            />
          </div>

          {addError && (
            <div className="setup-test-result err">
              <XCircle size={13} />
              <span>{addError}</span>
            </div>
          )}

          <div className="setup-actions">
            <button
              type="submit"
              className="setup-btn setup-btn--primary"
              disabled={adding}
            >
              {adding ? <Loader size={14} className="spin" /> : <Plus size={14} />}
              Aggiungi
            </button>
            <button
              type="button"
              className="setup-btn setup-btn--ghost"
              onClick={resetAddForm}
            >
              Annulla
            </button>
          </div>
        </form>
      )}
    </SectionCard>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Behaviour section
// ─────────────────────────────────────────────────────────────────────────────

const ROUTING: { value: SetupConfig['agent_routing']; label: string; hint: string }[] = [
  { value: 'auto', label: 'Solo se serve', hint: 'Gli agenti intervengono sulle richieste complesse. È il compromesso consigliato tra qualità e tempi.' },
  { value: 'always', label: 'Sempre', hint: 'Fino a tre agenti per ogni messaggio: più punti di vista, ma risposte più lente e più token.' },
  { value: 'off', label: 'Mai', hint: 'Una sola chiamata al modello: la risposta più veloce ed economica.' },
]

function BehaviourSection({ config, onSave }: {
  config: SetupConfig
  onSave: (updates: Partial<SetupConfig>) => Promise<void>
}) {
  const [routing, setRouting] = useState(config.agent_routing)
  const [failed, setFailed] = useState(false)

  const pick = async (value: SetupConfig['agent_routing']) => {
    setRouting(value)
    setFailed(false)
    try { await onSave({ agent_routing: value }) } catch { setRouting(config.agent_routing); setFailed(true) }
  }

  return (
    <SectionCard icon={<Settings size={18} />} title="Agenti" subtitle="Quando più agenti collaborano a una risposta">
      <div className="segmented" role="group" aria-label="Uso degli agenti">
        {ROUTING.map((r) => (
          <button key={r.value} aria-pressed={routing === r.value} onClick={() => pick(r.value)}>{r.label}</button>
        ))}
      </div>
      <p className="setup-mcp-hint">{failed ? 'Scelta non salvata: riprova.' : ROUTING.find((r) => r.value === routing)?.hint}</p>
      <p className="setup-mcp-hint">
        Modifica del proprio codice: <strong>{config.self_modification_enabled ? 'attiva' : 'disattivata'}</strong>.
        Si cambia solo dal file <code>.env</code>, con <code>SELF_MODIFICATION_ENABLED</code>.
      </p>
    </SectionCard>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Root panel
// ─────────────────────────────────────────────────────────────────────────────

export default function SetupPanel() {
  const [config, setConfig] = useState<SetupConfig | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [activeProvider, setActiveProvider] = useState<SetupConfig['llm_provider']>('lm_studio')
  const [savingProvider, setSavingProvider] = useState(false)

  useEffect(() => {
    fetchSetupConfig()
      .then((cfg) => {
        setConfig(cfg)
        setActiveProvider(cfg.llm_provider)
      })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false))
  }, [])

  const handleSave = async (updates: Partial<SetupConfig>) => {
    // Always include llm_provider so the active provider is confirmed on every save,
    // even if the tile-click save somehow failed or was skipped.
    await saveSetupConfig({ ...updates, llm_provider: activeProvider })
    // Refresh config (best-effort — UI already reflects selection)
    const fresh = await fetchSetupConfig()
    setConfig(fresh)
  }

  const handleSelectProvider = async (p: SetupConfig['llm_provider']) => {
    if (p === activeProvider || savingProvider) return
    setActiveProvider(p)  // update UI immediately
    setSavingProvider(true)
    try {
      await saveSetupConfig({ llm_provider: p })
      const fresh = await fetchSetupConfig()
      setConfig(fresh)
    } finally {
      setSavingProvider(false)
    }
  }

  if (loading)
    return (
      <div className="setup-loading">
        <Loader size={24} className="spin" />
        Caricamento…
      </div>
    )

  if (error || !config)
    return (
      <div className="setup-error-full">
        <XCircle size={24} />
        <p>{error || 'Configurazione non disponibile'}</p>
      </div>
    )

  return (
    <div className="setup-panel">
      <div className="setup-panel-header">
        <Settings size={20} />
        <div>
          <p className="setup-panel-subtitle">
            Le chiavi restano nel file .env di questo computer
          </p>
        </div>
        <StatusBadge ok={config.has_github_token} label="GitHub" />
      </div>

      <div className="setup-sections">
        <ProviderSection
          activeProvider={activeProvider}
          onSelect={handleSelectProvider}
          saving={savingProvider}
        />
        {activeProvider === 'opencode'    && <OpenCodeSection config={config} onSave={handleSave} />}
        {activeProvider === 'openrouter'  && <OpenRouterSection config={config} onSave={handleSave} />}
        {activeProvider === 'cerebras'    && <CerebrasSection config={config} onSave={handleSave} />}
        {activeProvider === 'unsloth'     && <UnslothSection config={config} onSave={handleSave} />}
        {activeProvider === 'lm_studio'  && <LMStudioSection config={config} onSave={handleSave} />}
        {activeProvider === 'openai'      && <OpenAISection config={config} onSave={handleSave} />}
        {activeProvider === 'groq'        && <GroqSection config={config} onSave={handleSave} />}
        {activeProvider === 'anthropic'   && <AnthropicSection config={config} onSave={handleSave} />}
        {activeProvider === 'ollama'      && <OllamaSection config={config} onSave={handleSave} />}
        <BehaviourSection config={config} onSave={handleSave} />
        {/* GitHub section always visible — needed for Copilot auth + device flow */}
        <EmbeddingSection config={config} onSave={handleSave} />
        <GitHubSection config={config} onSave={handleSave} />
        <TelegramSection config={config} onSave={handleSave} />
        <MCPSection />
      </div>
    </div>
  )
}
