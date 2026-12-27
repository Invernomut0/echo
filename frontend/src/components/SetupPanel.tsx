import { useCallback, useEffect, useRef, useState } from 'react'
import type React from 'react'
import type { ReactNode } from 'react'
import {
  Check,
  CheckCircle2,
  Clipboard,
  ClipboardCheck,
  ExternalLink,
  GitBranch,
  KeyRound,
  Loader2,
  Plus,
  Power,
  RefreshCw,
  Server,
  Shield,
  Trash2,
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
import { Card, Chip, EmptyState, Notice } from './ui'
import '../css/setup.css'

type Save = (updates: Partial<SetupConfig>) => Promise<void>

// ─────────────────────────────────────────────────────────────────────────────
// Small parts
// ─────────────────────────────────────────────────────────────────────────────

/** A labelled control, with an optional line under it. */
function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  )
}

function Spinner({ size = 14 }: { size?: number }) {
  return <Loader2 size={size} className="spin" aria-hidden />
}

/** Save button with the “Salvato” state next to it. */
function SaveFoot({ dirty, saving, onSave, showSaved = true }: { dirty: boolean; saving: boolean; onSave: () => void; showSaved?: boolean }) {
  return (
    <div className="card-foot">
      <button className="btn btn--primary" onClick={onSave} disabled={!dirty || saving}>
        {saving && <Spinner />}
        Salva
      </button>
      {!dirty && showSaved && (
        <span className="status"><span className="dot dot--good" />Salvato</span>
      )}
    </div>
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
    <button type="button" className="btn btn--sm" onClick={copy}>
      {copied ? <ClipboardCheck size={14} aria-hidden /> : <Clipboard size={14} aria-hidden />}
      {copied ? 'Copiato' : 'Copia'}
    </button>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Provider selection
// ─────────────────────────────────────────────────────────────────────────────

const PROVIDERS: { id: SetupConfig['llm_provider']; icon: typeof Zap; name: string; desc: string }[] = [
  { id: 'opencode', icon: Zap, name: 'OpenCode', desc: 'Cloud · Big Pickle e altri' },
  { id: 'openrouter', icon: Zap, name: 'OpenRouter', desc: 'Cloud · oltre 300 modelli' },
  { id: 'cerebras', icon: Zap, name: 'Cerebras', desc: 'Cloud · gratuito · 1800 token/s' },
  { id: 'unsloth', icon: Zap, name: 'Unsloth Studio', desc: 'Locale · localhost:2242' },
  { id: 'lm_studio', icon: Server, name: 'LM Studio', desc: 'Locale · compatibile OpenAI' },
  { id: 'ollama', icon: Power, name: 'Ollama', desc: 'Locale · llama3, mistral…' },
  { id: 'openai', icon: Zap, name: 'OpenAI', desc: 'Cloud · GPT-4o, o3…' },
  { id: 'groq', icon: Zap, name: 'Groq', desc: 'Cloud · Llama 3 molto veloce' },
  { id: 'anthropic', icon: Shield, name: 'Anthropic', desc: 'Cloud · Claude Haiku, Sonnet, Opus' },
  { id: 'copilot', icon: GitBranch, name: 'GitHub Copilot', desc: 'Cloud · GPT-4o, Claude e altri' },
]

function ProviderSection({ activeProvider, onSelect, saving }: {
  activeProvider: SetupConfig['llm_provider']
  onSelect: (p: SetupConfig['llm_provider']) => void
  saving: boolean
}) {
  return (
    <Card title="Modello" sub="Il servizio che genera le risposte di ECHO">
      <div className="setup-providers" role="group" aria-label="Servizio del modello">
        {PROVIDERS.map(({ id, icon: Icon, name, desc }) => {
          const active = activeProvider === id
          return (
            <button key={id} className="setup-provider" aria-pressed={active} onClick={() => onSelect(id)} disabled={saving}>
              <Icon size={18} aria-hidden />
              <span>
                <strong>{name}</strong>
                <small>{desc}</small>
              </span>
              {active && <Check size={15} className="setup-provider-check" aria-hidden />}
            </button>
          )
        })}
      </div>
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// LM Studio
// ─────────────────────────────────────────────────────────────────────────────

function LMStudioSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  const [baseUrl, setBaseUrl] = useState(config.lm_studio_base_url)
  const [model, setModel] = useState(config.lm_studio_model)
  const [embedModel, setEmbedModel] = useState(config.lm_studio_embedding_model)
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testResult, setTestResult] = useState<{ ok: boolean; models?: string[]; error?: string } | null>(null)

  const handleTest = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      setTestResult(await testLMStudio(baseUrl))
    } catch (e) {
      setTestResult({ ok: false, error: String(e) })
    } finally {
      setTesting(false)
    }
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      await onSave({ lm_studio_base_url: baseUrl, lm_studio_model: model, lm_studio_embedding_model: embedModel })
    } finally {
      setSaving(false)
    }
  }

  const dirty =
    baseUrl !== config.lm_studio_base_url ||
    model !== config.lm_studio_model ||
    embedModel !== config.lm_studio_embedding_model

  return (
    <Card title="LM Studio" sub="Modelli in esecuzione su questo computer">
      <div className="form">
        <Field label="Indirizzo dell’API">
          <div className="input-row">
            <input className="input" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://localhost:1234/v1" />
            <button className="btn" onClick={handleTest} disabled={testing}>
              {testing ? <Spinner /> : <RefreshCw size={14} aria-hidden />}
              Prova
            </button>
          </div>
        </Field>
        {testResult && (testResult.ok ? (
          <Notice tone="good">
            Collegato, modelli caricati: {testResult.models?.length ?? 0}
            {testResult.models && testResult.models.length > 0 && (
              <div className="chips setup-notice-chips">
                {testResult.models.map((m) => <Chip key={m}>{m}</Chip>)}
              </div>
            )}
          </Notice>
        ) : (
          <Notice tone="critical">{testResult.error}</Notice>
        ))}
        <Field label="Modello per la chat">
          <input className="input" value={model} onChange={(e) => setModel(e.target.value)} placeholder="nome-del-modello" />
        </Field>
        <Field label="Modello per l’indice dei ricordi">
          <input className="input" value={embedModel} onChange={(e) => setEmbedModel(e.target.value)} placeholder="nome-del-modello-di-embedding" />
        </Field>
      </div>
      <SaveFoot dirty={dirty} saving={saving} onSave={handleSave} />
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Generic API-key + model section
// ─────────────────────────────────────────────────────────────────────────────

function ApiKeySection({
  title,
  subtitle,
  apiKeyPlaceholder,
  apiKeyValue,
  modelValue,
  modelPlaceholder,
  modelSuggestions,
  extraFields,
  onSave,
}: {
  title: string
  subtitle: string
  apiKeyPlaceholder: string
  apiKeyValue: string
  modelValue: string
  modelPlaceholder: string
  modelSuggestions: string[]
  extraFields?: ReactNode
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
    <Card title={title} sub={subtitle}>
      <div className="form">
        <Field label="Chiave API" hint={apiKeyValue === '***' ? 'Chiave salvata. Scrivine una nuova per cambiarla' : undefined}>
          <input
            className="input"
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder={apiKeyPlaceholder}
            autoComplete="off"
          />
        </Field>
        <Field label="Modello">
          <input className="input" list={listId} value={model} onChange={(e) => setModel(e.target.value)} placeholder={modelPlaceholder} />
        </Field>
        <datalist id={listId}>
          {modelSuggestions.map((m) => <option key={m} value={m} />)}
        </datalist>
        {extraFields}
      </div>
      <SaveFoot dirty={dirty} saving={saving} onSave={handleSave} showSaved={apiKeyValue === '***'} />
    </Card>
  )
}

function OpenCodeSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  const [baseUrl, setBaseUrl] = useState(config.opencode_base_url || 'https://opencode.ai/zen/v1')
  return (
    <ApiKeySection
      title="OpenCode"
      subtitle="La chiave si crea su opencode.ai"
      apiKeyPlaceholder="sk-..."
      apiKeyValue={config.opencode_api_key}
      modelValue={config.opencode_model || 'big-pickle'}
      modelPlaceholder="big-pickle"
      modelSuggestions={['big-pickle']}
      extraFields={
        <Field label="Indirizzo" hint="Compatibile OpenAI · documentazione: opencode.ai/docs/zen">
          <input className="input" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://opencode.ai/zen/v1" />
        </Field>
      }
      onSave={async (apiKey, model) => {
        await onSave({ opencode_api_key: apiKey || undefined, opencode_model: model, opencode_base_url: baseUrl })
      }}
    />
  )
}

function CerebrasSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  return (
    <ApiKeySection
      title="Cerebras"
      subtitle="Gratuito e molto veloce. La chiave si crea su cloud.cerebras.ai"
      apiKeyPlaceholder="csk-..."
      apiKeyValue={config.cerebras_api_key}
      modelValue={config.cerebras_model || 'llama-3.3-70b'}
      modelPlaceholder="llama-3.3-70b"
      modelSuggestions={['llama-3.3-70b', 'llama3.1-8b', 'llama-4-scout-17b-16e-instruct']}
      onSave={async (apiKey, model) => {
        await onSave({ cerebras_api_key: apiKey || undefined, cerebras_model: model, cerebras_base_url: config.cerebras_base_url })
      }}
    />
  )
}

function UnslothSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  return (
    <ApiKeySection
      title="Unsloth Studio"
      subtitle="Server locale. Si avvia con unsloth-studio serve, porta 2242"
      apiKeyPlaceholder="Facoltativa: il server locale la ignora"
      apiKeyValue={config.unsloth_api_key}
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

function OpenRouterSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  return (
    <ApiKeySection
      title="OpenRouter"
      subtitle="Oltre 300 modelli con una chiave sola, da creare su openrouter.ai/keys"
      apiKeyPlaceholder="sk-or-..."
      apiKeyValue={config.openrouter_api_key}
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

function OpenAISection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  const [baseUrl, setBaseUrl] = useState(config.openai_base_url)
  return (
    <ApiKeySection
      title="OpenAI"
      subtitle="OpenAI o qualsiasi servizio compatibile"
      apiKeyPlaceholder="sk-..."
      apiKeyValue={config.openai_api_key}
      modelValue={config.openai_model}
      modelPlaceholder="gpt-4o-mini"
      modelSuggestions={['gpt-4o', 'gpt-4o-mini', 'gpt-4.1', 'gpt-4.1-mini', 'o3', 'o3-mini', 'o4-mini']}
      extraFields={
        <Field label="Indirizzo" hint="Cambialo per usare un altro servizio compatibile">
          <input className="input" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.openai.com/v1" />
        </Field>
      }
      onSave={async (apiKey, model) => {
        await onSave({ openai_api_key: apiKey || undefined, openai_model: model, openai_base_url: baseUrl })
      }}
    />
  )
}

function GroqSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  return (
    <ApiKeySection
      title="Groq"
      subtitle="Molto veloce, con piano gratuito su console.groq.com"
      apiKeyPlaceholder="gsk_..."
      apiKeyValue={config.groq_api_key}
      modelValue={config.groq_model}
      modelPlaceholder="llama-3.3-70b-versatile"
      modelSuggestions={['llama-3.3-70b-versatile', 'llama-3.1-8b-instant', 'llama-3.2-90b-vision-preview', 'mixtral-8x7b-32768', 'gemma2-9b-it']}
      onSave={async (apiKey, model) => {
        await onSave({ groq_api_key: apiKey || undefined, groq_model: model })
      }}
    />
  )
}

function AnthropicSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  return (
    <ApiKeySection
      title="Anthropic"
      subtitle="Modelli Claude. La chiave si crea su console.anthropic.com"
      apiKeyPlaceholder="sk-ant-..."
      apiKeyValue={config.anthropic_api_key}
      modelValue={config.anthropic_model}
      modelPlaceholder="claude-haiku-5-5"
      modelSuggestions={['claude-haiku-5-5', 'claude-sonnet-5-6', 'claude-opus-5-6']}
      onSave={async (apiKey, model) => {
        await onSave({ anthropic_api_key: apiKey || undefined, anthropic_model: model })
      }}
    />
  )
}

function OllamaSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  const [baseUrl, setBaseUrl] = useState(config.ollama_base_url)
  const [model, setModel] = useState(config.ollama_chat_model)
  const [saving, setSaving] = useState(false)
  const dirty = baseUrl !== config.ollama_base_url || model !== config.ollama_chat_model

  const handleSave = async () => {
    setSaving(true)
    try { await onSave({ ollama_base_url: baseUrl, ollama_chat_model: model }) } finally { setSaving(false) }
  }

  return (
    <Card title="Ollama" sub="Modelli locali con Ollama, da ollama.ai">
      <div className="form">
        <Field label="Indirizzo di Ollama">
          <input className="input" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://localhost:11434" />
        </Field>
        <Field label="Modello per la chat" hint={<>Prima scarica il modello con <code>ollama pull &lt;modello&gt;</code></>}>
          <input className="input" list="ollama-models-list" value={model} onChange={(e) => setModel(e.target.value)} placeholder="llama3.2" />
        </Field>
        <datalist id="ollama-models-list">
          {['llama3.2', 'llama3.1', 'mistral', 'gemma3', 'qwen2.5', 'phi4', 'deepseek-r1'].map((m) => <option key={m} value={m} />)}
        </datalist>
      </div>
      <SaveFoot dirty={dirty} saving={saving} onSave={handleSave} />
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// GitHub device flow
// ─────────────────────────────────────────────────────────────────────────────

type DeviceFlowStage = 'idle' | 'start-loading' | 'awaiting-user' | 'polling' | 'success' | 'error'

const COPILOT_MODELS = ['gpt-4o', 'gpt-4.1', 'claude-3.5-sonnet', 'o1', 'o3-mini']

function GitHubSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  const [copilotModel, setCopilotModel] = useState(config.copilot_model)
  const [savingModel, setSavingModel] = useState(false)
  const [stage, setStage] = useState<DeviceFlowStage>('idle')
  const [deviceCode, setDeviceCode] = useState<DeviceCodeResponse | null>(null)
  const [errorMsg, setErrorMsg] = useState('')
  const [copilotToken, setCopilotToken] = useState<CopilotTokenResponse | null>(null)
  const [copilotError, setCopilotError] = useState('')
  const [fetchingCopilot, setFetchingCopilot] = useState(false)
  const [hasToken, setHasToken] = useState(config.has_github_token)
  const [testingCopilot, setTestingCopilot] = useState(false)
  const [copilotTestResult, setCopilotTestResult] = useState<CopilotTestResponse | null>(null)

  // One request at a time, the next one scheduled after the previous answer, so that
  // GitHub's `slow_down` can actually lengthen the wait.
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pollingRef = useRef(false)
  const pollIntervalSec = useRef(5)

  const stopPolling = useCallback(() => {
    pollingRef.current = false
    if (pollRef.current) {
      clearTimeout(pollRef.current)
      pollRef.current = null
    }
  }, [])

  useEffect(() => () => stopPolling(), [stopPolling])

  const startPoll = useCallback(
    (dc: DeviceCodeResponse) => {
      pollIntervalSec.current = dc.interval ?? 5
      pollingRef.current = true
      setStage('polling')

      const tick = async () => {
        try {
          const res = await pollGitHubDeviceFlow(dc.device_code)
          if (!pollingRef.current) return
          if (res.access_token) {
            stopPolling()
            await saveSetupConfig({ github_token: res.access_token })
            await onSave({}) // refresh parent config
            setHasToken(true)
            setStage('success')
            return
          }
          if (res.error === 'slow_down') {
            pollIntervalSec.current += 5
          } else if (res.error === 'expired_token' || res.error === 'access_denied') {
            stopPolling()
            setErrorMsg(res.error_description ?? res.error ?? 'Richiesta scaduta')
            setStage('error')
            return
          }
          // 'authorization_pending' → keep polling
          pollRef.current = setTimeout(tick, pollIntervalSec.current * 1000)
        } catch (err) {
          if (!pollingRef.current) return
          stopPolling()
          setErrorMsg(String(err))
          setStage('error')
        }
      }
      pollRef.current = setTimeout(tick, pollIntervalSec.current * 1000)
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

  const handleReset = () => {
    stopPolling()
    setStage('idle')
    setDeviceCode(null)
    setErrorMsg('')
  }

  const handleGetCopilotToken = async () => {
    setFetchingCopilot(true)
    setCopilotToken(null)
    setCopilotError('')
    try {
      setCopilotToken(await fetchCopilotToken())
    } catch (err) {
      setCopilotError(String(err))
    } finally {
      setFetchingCopilot(false)
    }
  }

  const handleTestCopilot = async () => {
    setTestingCopilot(true)
    setCopilotTestResult(null)
    try {
      setCopilotTestResult(await testCopilot())
    } catch (err) {
      setCopilotTestResult({ ok: false, error: String(err) })
    } finally {
      setTestingCopilot(false)
    }
  }

  const saveModel = async () => {
    setSavingModel(true)
    try { await onSave({ copilot_model: copilotModel }) } finally { setSavingModel(false) }
  }

  return (
    <Card title="GitHub" sub="Accesso come in VS Code, senza configurare un’app">
      <div className="form">
        <Field label="Modello Copilot">
          <div className="input-row">
            <input className="input" list="copilot-models-list" value={copilotModel} onChange={(e) => setCopilotModel(e.target.value)} placeholder="gpt-4o" />
            <button className="btn" onClick={saveModel} disabled={savingModel || copilotModel === config.copilot_model}>
              {savingModel && <Spinner />}
              Salva
            </button>
          </div>
        </Field>
        <datalist id="copilot-models-list">
          {COPILOT_MODELS.map((m) => <option key={m} value={m} />)}
        </datalist>

        {hasToken && stage === 'idle' && <Notice tone="good">Il token GitHub è salvato nel file .env</Notice>}

        {stage === 'idle' && (
          <div>
            <button className="btn btn--primary" onClick={handleStart}>
              <GitBranch size={14} aria-hidden />
              {hasToken ? 'Accedi di nuovo con GitHub' : 'Accedi con GitHub'}
            </button>
          </div>
        )}

        {stage === 'start-loading' && (
          <span className="status"><Spinner />Richiesta del codice a GitHub…</span>
        )}

        {stage === 'awaiting-user' && deviceCode && (
          <div className="setup-device">
            <p>Apri questo indirizzo e scrivi il codice per autorizzare ECHO:</p>
            <a href={deviceCode.verification_uri} target="_blank" rel="noreferrer">
              {deviceCode.verification_uri}
              <ExternalLink size={12} aria-hidden />
            </a>
            <div className="setup-device-code">
              <code>{deviceCode.user_code}</code>
              <CopyButton text={deviceCode.user_code} />
            </div>
            <div className="card-foot">
              <button className="btn btn--primary" onClick={() => startPoll(deviceCode)}>
                <Check size={14} aria-hidden />
                Ho autorizzato, continua
              </button>
              <button className="btn btn--quiet" onClick={handleReset}>Annulla</button>
            </div>
          </div>
        )}

        {stage === 'polling' && (
          <div className="setup-inline">
            <span className="status"><Spinner />In attesa dell’autorizzazione…</span>
            <button className="btn btn--quiet btn--sm" onClick={handleReset}>Annulla</button>
          </div>
        )}

        {stage === 'success' && (
          <Notice
            tone="good"
            action={<button className="btn btn--sm" onClick={handleReset}><RefreshCw size={13} aria-hidden />Accedi di nuovo</button>}
          >
            <strong>GitHub collegato.</strong> Token salvato nel file .env
          </Notice>
        )}

        {stage === 'error' && (
          <Notice tone="critical" action={<button className="btn btn--sm" onClick={handleReset}>Riprova</button>}>
            {errorMsg}
          </Notice>
        )}
      </div>

      {(hasToken || stage === 'success') && (
        <>
          <h4 className="card-sub setup-sub">Token di GitHub Copilot</h4>
          <p className="card-body">
            Con l’accesso GitHub puoi ottenere un token temporaneo, valido circa 30 minuti, per usare Copilot come modello di ECHO.
          </p>
          <div className="card-foot">
            <button className="btn" onClick={handleGetCopilotToken} disabled={fetchingCopilot}>
              {fetchingCopilot ? <Spinner /> : <KeyRound size={14} aria-hidden />}
              Ottieni il token
            </button>
            <button className="btn" onClick={handleTestCopilot} disabled={testingCopilot}>
              {testingCopilot ? <Spinner /> : <Zap size={14} aria-hidden />}
              Prova la connessione
            </button>
          </div>

          <div className="form setup-after">
            {copilotTestResult && (copilotTestResult.ok
              ? <Notice tone="good">Collegato, modello: {copilotTestResult.model}</Notice>
              : <Notice tone="critical">{copilotTestResult.error}</Notice>)}
            {copilotError && <Notice tone="critical">{copilotError}</Notice>}

            {copilotToken && (
              <>
                <Field label="Indirizzo dell’API">
                  <div className="input-row">
                    <input className="input input--code" readOnly value={copilotToken.endpoint} />
                    <CopyButton text={copilotToken.endpoint} />
                  </div>
                </Field>
                <Field
                  label="Token"
                  hint={<>Scade alle {new Date(copilotToken.expires_at).toLocaleTimeString('it-IT')}. Per usarlo a mano, metti l’indirizzo in <code>LM_STUDIO_BASE_URL</code> e il token in <code>LM_STUDIO_API_KEY</code>.</>}
                >
                  <div className="input-row">
                    <input className="input input--code" readOnly value={`${copilotToken.token.slice(0, 24)}…`} />
                    <CopyButton text={copilotToken.token} />
                  </div>
                </Field>
              </>
            )}
          </div>
        </>
      )}
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Memory index (embeddings)
// ─────────────────────────────────────────────────────────────────────────────

const OLLAMA_EMBED_DEFAULT = 'paraphrase-multilingual:278m-mpnet-base-v2-fp16'

function EmbeddingSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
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
    <Card title="Indice dei ricordi" sub="Servizi che rendono i ricordi ricercabili. ECHO usa il primo che risponde">
      <h4 className="card-sub">1 · Ollama, locale</h4>
      <div className="form-row">
        <Field label="Indirizzo">
          <input className="input" value={ollamaUrl} onChange={(e) => setOllamaUrl(e.target.value)} placeholder="http://localhost:11434" />
        </Field>
        <Field label="Modello">
          <input className="input" value={ollamaModel} onChange={(e) => setOllamaModel(e.target.value)} placeholder={OLLAMA_EMBED_DEFAULT} />
        </Field>
      </div>
      <p className="setup-hint">
        Deve produrre vettori a 768 dimensioni. Per scaricarlo: <code>ollama pull {ollamaModel || OLLAMA_EMBED_DEFAULT}</code>
      </p>

      <h4 className="card-sub">2 · LM Studio, locale</h4>
      <Field label="Modello">
        <input className="input" value={lmModel} onChange={(e) => setLmModel(e.target.value)} placeholder="text-embedding-nomic-embed-text-v1.5" />
      </Field>

      <h4 className="card-sub">3 · Hugging Face, cloud</h4>
      <div className="form-row">
        <Field label="Modello">
          <input className="input" value={hfModel} onChange={(e) => setHfModel(e.target.value)} placeholder="sentence-transformers/paraphrase-multilingual-mpnet-base-v2" />
        </Field>
        <Field label="Token (facoltativo)">
          <input className="input" type="password" value={hfToken} onChange={(e) => setHfToken(e.target.value)} placeholder="hf_..." autoComplete="off" />
        </Field>
      </div>
      <p className="setup-hint">Anche qui servono vettori a 768 dimensioni, come quelli già salvati in ChromaDB.</p>

      <div className="card-foot">
        <button className="btn btn--primary" onClick={handleSave} disabled={saving}>
          {saving && <Spinner />}
          Salva
        </button>
        {saved && <span className="status"><span className="dot dot--good" />Salvato</span>}
      </div>
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Telegram
// ─────────────────────────────────────────────────────────────────────────────

function TelegramSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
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

  const parseChatIds = (raw: string): number[] =>
    raw
      .split(/[\s,]+/)
      .map((x) => x.trim())
      .filter(Boolean)
      .map((x) => Number.parseInt(x, 10))
      .filter((n) => Number.isFinite(n))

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
        telegram_poll_interval_seconds: Number.isFinite(numericPoll) ? numericPoll : config.telegram_poll_interval_seconds,
        telegram_update_timeout_seconds: Number.isFinite(numericUpdate) ? numericUpdate : config.telegram_update_timeout_seconds,
        telegram_request_timeout_seconds: Number.isFinite(numericRequest) ? numericRequest : config.telegram_request_timeout_seconds,
        telegram_allowed_chat_ids: parseChatIds(allowedChatIds),
        telegram_history_turns: Number.isFinite(numericHistory) ? numericHistory : config.telegram_history_turns,
        telegram_max_reply_chars: Number.isFinite(numericMaxReply) ? numericMaxReply : config.telegram_max_reply_chars,
      }
      if (botToken.trim()) updates.telegram_bot_token = botToken.trim()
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
      setTestResult(await testTelegram({
        bot_token: botToken.trim() || undefined,
        api_base_url: apiBaseUrl.trim() || undefined,
      }))
    } catch (e) {
      setTestResult({ ok: false, error: String(e) })
    } finally {
      setTesting(false)
    }
  }

  const num = (value: string, set: (v: string) => void) => ({
    className: 'input',
    type: 'number',
    min: 0,
    step: 'any',
    value,
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => set(e.target.value),
  })

  return (
    <Card
      title="Telegram"
      sub="Parla con ECHO da Telegram"
      action={<Chip color={config.telegram_enabled ? 'var(--good)' : undefined}>{config.telegram_enabled ? 'Attivo' : 'Spento'}</Chip>}
    >
      <div className="form">
        <label className="setup-check">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Attiva Telegram
        </label>

        <Field label="Token del bot" hint={config.has_telegram_token ? 'Token salvato. Scrivine uno nuovo per cambiarlo' : undefined}>
          <input
            className="input"
            type="password"
            value={botToken}
            onChange={(e) => setBotToken(e.target.value)}
            placeholder="123456789:AA..."
            autoComplete="off"
          />
        </Field>

        <Field label="Indirizzo dell’API Telegram">
          <div className="input-row">
            <input className="input" value={apiBaseUrl} onChange={(e) => setApiBaseUrl(e.target.value)} placeholder="https://api.telegram.org" />
            <button className="btn" onClick={handleTest} disabled={testing}>
              {testing ? <Spinner /> : <RefreshCw size={14} aria-hidden />}
              Prova
            </button>
          </div>
        </Field>
        {testResult && (testResult.ok ? (
          <Notice tone="good">
            Collegato: @{testResult.bot_username || 'bot'}{testResult.bot_name ? ` (${testResult.bot_name})` : ''}
          </Notice>
        ) : (
          <Notice tone="critical">{testResult.error}</Notice>
        ))}

        <div className="form-row setup-row-3">
          <Field label="Ogni quanto legge (s)"><input {...num(pollInterval, setPollInterval)} /></Field>
          <Field label="Attesa aggiornamenti (s)"><input {...num(updateTimeout, setUpdateTimeout)} step={1} /></Field>
          <Field label="Attesa richiesta (s)"><input {...num(requestTimeout, setRequestTimeout)} /></Field>
        </div>

        <Field label="Chat autorizzate" hint="ID separati da virgola. Se è vuoto, chiunque trovi il bot può usarlo.">
          <input className="input" value={allowedChatIds} onChange={(e) => setAllowedChatIds(e.target.value)} placeholder="es. 123456789, -1001234567890" />
        </Field>

        <div className="form-row">
          <Field label="Messaggi ricordati"><input {...num(historyTurns, setHistoryTurns)} step={1} /></Field>
          <Field label="Caratteri per risposta"><input {...num(maxReplyChars, setMaxReplyChars)} step={1} /></Field>
        </div>
      </div>

      <p className="setup-hint setup-after">Le modifiche valgono subito dopo il salvataggio.</p>
      <SaveFoot dirty={dirty} saving={saving} onSave={handleSave} />
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// MCP servers
// ─────────────────────────────────────────────────────────────────────────────

function serverState(s: McpServerStatus) {
  if (s.connected) return { label: 'Collegato', dot: 'dot--good' }
  if (s.enabled) return s.error ? { label: 'Errore', dot: 'dot--bad' } : { label: 'Collegamento…', dot: 'dot--live' }
  return { label: 'Disattivato', dot: '' }
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

function MCPSection() {
  const [servers, setServers] = useState<McpServerStatus[]>([])
  const [loadingServers, setLoadingServers] = useState(true)
  const [reloading, setReloading] = useState(false)
  const [toggling, setToggling] = useState<string | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)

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
      setServers(await fetchMcpServers())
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
        if (!s.some((x) => x.enabled && !x.connected)) clearInterval(id)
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
      const args = addArgs.trim().split(/\s+/).filter(Boolean)
      const req: AddMcpServerRequest = {
        name: addName.trim(),
        transport: addTransport,
        description: addDesc.trim() || undefined,
        ...(addTransport === 'stdio' ? { command: addCommand.trim(), args } : { url: addUrl.trim() }),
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
    <Card
      title="Strumenti (MCP)"
      sub="Servizi esterni che ECHO può usare durante le risposte"
      action={
        !loadingServers && servers.length > 0 && (
          <div className="setup-head-actions">
            <Chip color={connectedCount > 0 ? 'var(--good)' : undefined}>{connectedCount}/{servers.length} collegati</Chip>
            {totalTools > 0 && <Chip>{plural(totalTools, 'strumento', 'strumenti')}</Chip>}
          </div>
        )
      }
    >
      {loadingServers ? (
        <span className="status"><Spinner />Caricamento…</span>
      ) : servers.length === 0 ? (
        <EmptyState icon={<Server size={20} />} title="Nessuno strumento configurato">
          Aggiungine uno qui sotto o modifica <code>data/mcp.json</code> e ricarica.
        </EmptyState>
      ) : (
        <ul className="rows">
          {servers.map((s) => {
            const st = serverState(s)
            return (
              <li key={s.name}>
                <div className="row">
                  <span className={`dot ${st.dot}`} title={st.label} />
                  <span className="row-main">
                    {s.name}
                    {s.description && <small>{s.description}</small>}
                  </span>
                  <Chip>{s.transport}</Chip>
                  <span className="row-meta">
                    {st.label}
                    {s.connected && s.tool_count > 0 && ` · ${plural(s.tool_count, 'strumento', 'strumenti')}`}
                  </span>
                  <button
                    className="icon-btn"
                    onClick={() => handleToggle(s.name, s.enabled)}
                    disabled={toggling === s.name}
                    aria-pressed={s.enabled}
                    aria-label={`${s.enabled ? 'Disattiva' : 'Attiva'} ${s.name}`}
                    title={s.enabled ? 'Disattiva' : 'Attiva'}
                  >
                    {toggling === s.name ? <Spinner /> : <Power size={14} aria-hidden />}
                  </button>
                  <button
                    className="icon-btn icon-btn--danger"
                    onClick={() => handleRemove(s.name)}
                    disabled={removing === s.name}
                    aria-label={`Rimuovi ${s.name}`}
                    title="Rimuovi"
                  >
                    {removing === s.name ? <Spinner /> : <Trash2 size={14} aria-hidden />}
                  </button>
                </div>
                {s.error && s.enabled && !s.connected && (
                  <div className="row-open"><Notice tone="critical">{s.error}</Notice></div>
                )}
              </li>
            )
          })}
        </ul>
      )}

      {showAddForm && (
        <form className="form setup-add" onSubmit={handleAdd}>
          <h4 className="card-sub">Nuovo server MCP</h4>
          <div className="form-row">
            <Field label="Nome">
              <input className="input" value={addName} onChange={(e) => setAddName(e.target.value)} placeholder="es. fetch, filesystem, brave" required autoFocus />
            </Field>
            <div className="field">
              <span>Trasporto</span>
              <div className="segmented" role="group" aria-label="Trasporto">
                {(['stdio', 'sse'] as const).map((t) => (
                  <button key={t} type="button" aria-pressed={addTransport === t} onClick={() => setAddTransport(t)}>{t}</button>
                ))}
              </div>
            </div>
          </div>

          {addTransport === 'stdio' ? (
            <div className="form-row">
              <Field label="Comando">
                <input className="input input--code" value={addCommand} onChange={(e) => setAddCommand(e.target.value)} placeholder="es. uvx, npx, python" required />
              </Field>
              <Field label="Argomenti" hint="Separati da spazi">
                <input className="input input--code" value={addArgs} onChange={(e) => setAddArgs(e.target.value)} placeholder="es. mcp-server-fetch" />
              </Field>
            </div>
          ) : (
            <Field label="URL">
              <input className="input input--code" value={addUrl} onChange={(e) => setAddUrl(e.target.value)} placeholder="http://localhost:3001/sse" required />
            </Field>
          )}

          <Field label="Descrizione">
            <input className="input" value={addDesc} onChange={(e) => setAddDesc(e.target.value)} placeholder="Facoltativa" />
          </Field>

          {addError && <Notice tone="critical">{addError}</Notice>}

          <div className="card-foot setup-flush">
            <button type="submit" className="btn btn--primary" disabled={adding}>
              {adding ? <Spinner /> : <Plus size={14} aria-hidden />}
              Aggiungi
            </button>
            <button type="button" className="btn btn--quiet" onClick={resetAddForm}>Annulla</button>
          </div>
        </form>
      )}
      {!showAddForm && (
        <div className="card-foot">
          <button className="btn" onClick={() => setShowAddForm(true)}>
            <Plus size={14} aria-hidden />
            Aggiungi un server
          </button>
          <button className="btn btn--quiet" onClick={handleReload} disabled={reloading} title="Rileggi data/mcp.json">
            {reloading ? <Spinner /> : <RefreshCw size={14} aria-hidden />}
            Ricarica
          </button>
        </div>
      )}
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Agents
// ─────────────────────────────────────────────────────────────────────────────

const ROUTING: { value: SetupConfig['agent_routing']; label: string; hint: string }[] = [
  { value: 'auto', label: 'Solo se serve', hint: 'Gli agenti intervengono sulle richieste complesse. È il compromesso consigliato tra qualità e tempi.' },
  { value: 'always', label: 'Sempre', hint: 'Fino a tre agenti per ogni messaggio: più punti di vista, ma risposte più lente e più token.' },
  { value: 'off', label: 'Mai', hint: 'Una sola chiamata al modello: la risposta più veloce ed economica.' },
]

function BehaviourSection({ config, onSave }: { config: SetupConfig; onSave: Save }) {
  const [routing, setRouting] = useState(config.agent_routing)
  const [failed, setFailed] = useState(false)

  const pick = async (value: SetupConfig['agent_routing']) => {
    setRouting(value)
    setFailed(false)
    try { await onSave({ agent_routing: value }) } catch { setRouting(config.agent_routing); setFailed(true) }
  }

  return (
    <Card title="Agenti" sub="Quando più agenti collaborano a una risposta">
      <div className="segmented" role="group" aria-label="Uso degli agenti">
        {ROUTING.map((r) => (
          <button key={r.value} aria-pressed={routing === r.value} onClick={() => pick(r.value)}>{r.label}</button>
        ))}
      </div>
      <p className={`card-body setup-after${failed ? ' text-critical' : ''}`}>
        {failed ? 'Scelta non salvata: riprova.' : ROUTING.find((r) => r.value === routing)?.hint}
      </p>
      <dl className="kv setup-after">
        <div>
          <dt>Modifica del proprio codice</dt>
          <dd><Chip color={config.self_modification_enabled ? 'var(--good)' : undefined}>{config.self_modification_enabled ? 'Attiva' : 'Disattivata'}</Chip></dd>
        </div>
      </dl>
      <p className="setup-hint">Si cambia solo dal file <code>.env</code>, con <code>SELF_MODIFICATION_ENABLED</code>.</p>
    </Card>
  )
}

// ─────────────────────────────────────────────────────────────────────────────
// Page
// ─────────────────────────────────────────────────────────────────────────────

export default function SetupPanel() {
  const [config, setConfig] = useState<SetupConfig | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [activeProvider, setActiveProvider] = useState<SetupConfig['llm_provider']>('lm_studio')
  const [savingProvider, setSavingProvider] = useState(false)

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    fetchSetupConfig()
      .then((cfg) => {
        setConfig(cfg)
        setActiveProvider(cfg.llm_provider)
      })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false))
  }, [])

  useEffect(load, [load])

  const handleSave = async (updates: Partial<SetupConfig>) => {
    // Always include llm_provider so the active provider is confirmed on every save,
    // even if the tile-click save somehow failed or was skipped.
    await saveSetupConfig({ ...updates, llm_provider: activeProvider })
    setConfig(await fetchSetupConfig())
  }

  const handleSelectProvider = async (p: SetupConfig['llm_provider']) => {
    if (p === activeProvider || savingProvider) return
    setActiveProvider(p) // update UI immediately
    setSavingProvider(true)
    try {
      await saveSetupConfig({ llm_provider: p })
      setConfig(await fetchSetupConfig())
    } finally {
      setSavingProvider(false)
    }
  }

  if (loading) return <div className="loading">Caricamento…</div>

  if (error || !config)
    return (
      <EmptyState title="Impostazioni non disponibili" action={<button className="btn" onClick={load}>Riprova</button>}>
        {error || 'Configurazione non disponibile'}
      </EmptyState>
    )

  return (
    <div className="page setup">
      <div className="toolbar">
        <span className="text-muted">Le chiavi restano nel file .env di questo computer</span>
        <Chip color={config.has_github_token ? 'var(--good)' : undefined}>
          {config.has_github_token ? <><CheckCircle2 size={12} aria-hidden />GitHub collegato</> : 'GitHub non collegato'}
        </Chip>
      </div>

      <ProviderSection activeProvider={activeProvider} onSelect={handleSelectProvider} saving={savingProvider} />
      <div className="setup-cols">
        <div className="setup-col">
          {activeProvider === 'opencode' && <OpenCodeSection config={config} onSave={handleSave} />}
          {activeProvider === 'openrouter' && <OpenRouterSection config={config} onSave={handleSave} />}
          {activeProvider === 'cerebras' && <CerebrasSection config={config} onSave={handleSave} />}
          {activeProvider === 'unsloth' && <UnslothSection config={config} onSave={handleSave} />}
          {activeProvider === 'lm_studio' && <LMStudioSection config={config} onSave={handleSave} />}
          {activeProvider === 'openai' && <OpenAISection config={config} onSave={handleSave} />}
          {activeProvider === 'groq' && <GroqSection config={config} onSave={handleSave} />}
          {activeProvider === 'anthropic' && <AnthropicSection config={config} onSave={handleSave} />}
          {activeProvider === 'ollama' && <OllamaSection config={config} onSave={handleSave} />}
          <BehaviourSection config={config} onSave={handleSave} />
          <TelegramSection config={config} onSave={handleSave} />
        </div>
        <div className="setup-col">
          {/* GitHub is always shown: Copilot needs it, and so does the device flow */}
          <GitHubSection config={config} onSave={handleSave} />
          <EmbeddingSection config={config} onSave={handleSave} />
          <MCPSection />
        </div>
      </div>
    </div>
  )
}
