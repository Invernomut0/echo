import { Suspense, lazy, useCallback, useEffect, useState } from 'react'
import { Menu, Search } from 'lucide-react'
import './styles.css'
import './shell.css'
import { AUTH_EVENT } from './api'
import { useEchoState, useGraph, useHistory, useLLMHealth } from './hooks'
import { GROUPS, PAGES } from './pages'
import { useNews } from './lib/news'
import ChatPanel from './components/ChatPanel'
import CommandPalette from './components/CommandPalette'
import EchoMark from './components/EchoMark'
import TokenDialog from './components/TokenDialog'
import { ErrorBoundary, Notice } from './components/ui'

// Each page is its own chunk: the 3D graphs alone weigh more than all the rest.
const AnalyticsPanel = lazy(() => import('./components/AnalyticsPanel'))
const Calibration = lazy(() => import('./components/Calibration'))
const ConsolidationPanel = lazy(() => import('./components/ConsolidationPanel'))
const CronPanel = lazy(() => import('./components/CronPanel'))
const Dashboard = lazy(() => import('./components/Dashboard'))
const Evolution = lazy(() => import('./components/Evolution'))
const CuriosityPanel = lazy(() => import('./components/CuriosityPanel'))
const EchoMdPanel = lazy(() => import('./components/EchoMdPanel'))
const GalleryPanel = lazy(() => import('./components/GalleryPanel'))
const Facts = lazy(() => import('./components/Facts'))
const GoalsPanel = lazy(() => import('./components/GoalsPanel'))
const HeartbeatPanel = lazy(() => import('./components/HeartbeatPanel'))
const IdentityGraph = lazy(() => import('./components/IdentityGraph'))
const PipelinePanel = lazy(() => import('./components/PipelinePanel'))
const PlasticityPanel = lazy(() => import('./components/PlasticityPanel'))
const SelfGrowthPanel = lazy(() => import('./components/SelfGrowthPanel'))
const SetupPanel = lazy(() => import('./components/SetupPanel'))
const ToolsPanel = lazy(() => import('./components/ToolsPanel'))
const AutonomyPanel = lazy(() => import('./components/AutonomyPanel'))
const VectorMemoriesPanel = lazy(() => import('./components/VectorMemoriesPanel'))
const WikiGraphPanel = lazy(() => import('./components/WikiGraphPanel'))

function pageFromHash(): string {
  const id = window.location.hash.replace(/^#\/?/, '')
  return PAGES.some((p) => p.id === id) ? id : 'dashboard'
}

function IdentityPage() {
  const { graph } = useGraph(true)
  return (
    <div className="graph-container">
      <IdentityGraph nodes={graph.nodes} edges={graph.edges} coherenceScore={graph.coherence_score} active />
    </div>
  )
}

function AnalyticsPage() {
  return <AnalyticsPanel history={useHistory(200)} />
}

function renderPage(id: string) {
  switch (id) {
    case 'pipeline': return <PipelinePanel active />
    case 'calibration': return <Calibration />
    case 'facts': return <Facts />
    case 'analytics': return <AnalyticsPage />
    case 'identity': return <IdentityPage />
    case 'plasticity': return <PlasticityPanel />
    case 'memories': return <VectorMemoriesPanel />
    case 'wiki': return <WikiGraphPanel active />
    case 'consolidation': return <ConsolidationPanel />
    case 'goals': return <GoalsPanel active />
    case 'curiosity': return <CuriosityPanel />
    case 'evolution': return <Evolution />
    case 'tools': return <ToolsPanel />
    case 'autonomy': return <AutonomyPanel />
    case 'cron': return <CronPanel active />
    case 'heartbeat': return <HeartbeatPanel active />
    case 'personality': return <EchoMdPanel />
    case 'growth': return <SelfGrowthPanel />
    case 'gallery': return <GalleryPanel />
    default: return null
  }
}

export default function App() {
  const [page, setPage] = useState(pageFromHash)
  const [navOpen, setNavOpen] = useState(false)
  const [palette, setPalette] = useState(false)
  const [locked, setLocked] = useState(false)
  // Setup stays mounted once opened, so a GitHub sign-in in progress is not lost.
  const [setupOpened, setSetupOpened] = useState(page === 'setup')
  const { state, error, refresh: refreshState } = useEchoState()
  const history = useHistory()
  const { health, checking, refresh: recheck } = useLLMHealth()
  const news = useNews(page)

  const go = useCallback((id: string) => {
    window.location.hash = `/${id}`
    setNavOpen(false)
    setPalette(false)
  }, [])

  useEffect(() => {
    const onHash = () => setPage(pageFromHash())
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette((v) => !v) }
      if (e.key === 'Escape') setNavOpen(false)
    }
    const onAuth = () => setLocked(true)
    window.addEventListener('hashchange', onHash)
    window.addEventListener('keydown', onKey)
    window.addEventListener(AUTH_EVENT, onAuth)
    return () => {
      window.removeEventListener('hashchange', onHash)
      window.removeEventListener('keydown', onKey)
      window.removeEventListener(AUTH_EVENT, onAuth)
    }
  }, [])

  const current = PAGES.find((p) => p.id === page)!
  useEffect(() => {
    document.title = `${current.label} · ECHO`
    if (page === 'setup') setSetupOpened(true)
  }, [page, current])

  // Leaving Setup is when a new provider or key may have been saved.
  const [wasSetup, setWasSetup] = useState(false)
  useEffect(() => {
    if (wasSetup && page !== 'setup') recheck()
    setWasSetup(page === 'setup')
  }, [page, wasSetup, recheck])

  return (
    <div className="shell">
      <nav className={`nav${navOpen ? ' nav--open' : ''}`} aria-label="Pagine">
        <div className="nav-brand"><EchoMark size={22} />ECHO</div>
        <button className="nav-search" onClick={() => setPalette(true)}>
          <Search size={14} aria-hidden /> Vai a… <kbd>{navigator.platform.startsWith('Mac') ? '⌘' : 'Ctrl'} K</kbd>
        </button>
        <div className="nav-pages">
          {GROUPS.map((g, i) => (
            <div key={i} className="nav-group">
              {g.label && <div className="nav-group-label">{g.label}</div>}
              {g.pages.map((p) => (
                <a key={p.id} href={`#/${p.id}`} aria-current={p.id === page ? 'page' : undefined} onClick={() => setNavOpen(false)}>
                  <p.icon size={16} aria-hidden />{p.label}
                  {(news.counts[p.id] ?? 0) > 0 && (
                    <span className="nav-badge" aria-label={`${news.counts[p.id]} novità`}>
                      {news.counts[p.id] > 99 ? '99+' : news.counts[p.id]}
                    </span>
                  )}
                </a>
              ))}
            </div>
          ))}
        </div>
        <div className="nav-foot">
          <span className={`dot dot--${error ? 'bad' : state ? 'good' : 'idle'}`} aria-hidden />
          <div>
            <div>{error ? 'Backend non raggiungibile' : state ? 'Connesso' : 'Connessione in corso'}</div>
            {state && <small title={state.llm_model}>{state.llm_model}</small>}
          </div>
        </div>
      </nav>
      {navOpen && <div className="nav-scrim" onClick={() => setNavOpen(false)} />}

      <main className="main">
        <header className="main-head">
          <button className="icon-btn nav-toggle" onClick={() => setNavOpen(true)} aria-label="Apri il menu"><Menu size={18} /></button>
          <h1>{current.label}</h1>
          <p>{current.about}</p>
        </header>

        {error && !locked ? (
          <Notice tone="critical">
            Il backend non risponde. Avvialo con <code>./start.sh</code> nella cartella del progetto: la pagina si ricollega da sola.
          </Notice>
        ) : health && !health.available ? (
          <Notice
            tone="critical"
            action={
              <>
                <button className="btn" onClick={recheck} disabled={checking}>{checking ? 'Controllo…' : 'Ricontrolla'}</button>
                {page !== 'setup' && <button className="btn" onClick={() => go('setup')}>Impostazioni</button>}
              </>
            }
          >
            Il modello {health.model} non risponde, quindi la chat non funziona. {health.error}
          </Notice>
        ) : health && health.embeddings.backend && !health.embeddings.available ? (
          <Notice tone="warning" action={<button className="btn" onClick={recheck} disabled={checking}>Ricontrolla</button>}>
            La ricerca nei ricordi è sospesa: il servizio che li indicizza ({health.embeddings.backend}) non risponde. La chat funziona.
          </Notice>
        ) : null}

        {/* The chat stays mounted, so an answer keeps arriving while you look elsewhere. */}
        <div className="view" hidden={page !== 'chat'}>
          <ErrorBoundary label="chat"><ChatPanel state={state} active={page === 'chat'} onTurnDone={refreshState} onReply={news.replied} /></ErrorBoundary>
        </div>
        {setupOpened && (
          <div className="view" hidden={page !== 'setup'}>
            <ErrorBoundary label="setup"><Suspense fallback={<div className="loading">Caricamento…</div>}><SetupPanel /></Suspense></ErrorBoundary>
          </div>
        )}
        {page !== 'chat' && page !== 'setup' && (
          <div className="view" key={page}>
            <ErrorBoundary label={page}>
              <Suspense fallback={<div className="loading">Caricamento…</div>}>
                {page === 'dashboard'
                  ? <Dashboard state={state} history={history} onOpenChat={() => go('chat')} />
                  : renderPage(page)}
              </Suspense>
            </ErrorBoundary>
          </div>
        )}
      </main>

      {palette && <CommandPalette pages={PAGES} onPick={go} onClose={() => setPalette(false)} />}
      {locked && <TokenDialog />}
    </div>
  )
}
