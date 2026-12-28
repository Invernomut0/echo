import {
  Activity, BookMarked, BookOpen, CalendarClock, Compass, Database, Dna, FileText, Gauge, LayoutDashboard, MessageSquare,
  Moon, Network, Palette, Route, ScrollText, Settings, SlidersHorizontal, Sprout, Target, Wrench, HeartPulse,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

export interface Page {
  id: string
  label: string
  /** One line under the page title, and searchable from the palette. */
  about: string
  icon: LucideIcon
}

export const GROUPS: { label: string | null; pages: Page[] }[] = [
  {
    label: null,
    pages: [
      { id: 'dashboard', label: 'Panoramica', about: 'Prestazioni, consumi e stato di ECHO', icon: LayoutDashboard },
      { id: 'chat', label: 'Chat', about: 'Parla con ECHO', icon: MessageSquare },
    ],
  },
  {
    label: 'Mente',
    pages: [
      { id: 'calibration', label: 'Calibrazione', about: 'Che cosa ECHO prevede di saper fare, e che cosa sa fare davvero', icon: Gauge },
      { id: 'pipeline', label: 'Ultimo messaggio', about: 'Come è nata l’ultima risposta, passo per passo', icon: Route },
      { id: 'analytics', label: 'Andamento', about: 'Pulsioni, umore e pesi nel tempo', icon: Activity },
      { id: 'identity', label: 'Identità', about: 'La rete delle convinzioni', icon: Network },
      { id: 'plasticity', label: 'Plasticità', about: 'Come cambia il peso degli agenti', icon: SlidersHorizontal },
    ],
  },
  {
    label: 'Memoria',
    pages: [
      { id: 'facts', label: 'Fatti', about: 'Quello che ECHO sa, estratto dalle conversazioni', icon: BookMarked },
      { id: 'memories', label: 'Ricordi', about: 'Episodi, conoscenze e indice semantico', icon: Database },
      { id: 'wiki', label: 'Wiki', about: 'Documenti e concetti collegati', icon: BookOpen },
      { id: 'consolidation', label: 'Consolidamento', about: 'Pulizia dei ricordi e sogni', icon: Moon },
    ],
  },
  {
    label: 'Autonomia',
    pages: [
      { id: 'autonomy', label: 'Battito', about: 'Che cosa ECHO decide di fare da solo, quando nessuno gli parla', icon: HeartPulse },
      { id: 'evolution', label: 'Evoluzione', about: 'Che cosa ECHO prova a cambiare in sé stesso, e con quale risultato', icon: Dna },
      { id: 'goals', label: 'Obiettivi', about: 'Che cosa ECHO sta cercando di ottenere', icon: Target },
      { id: 'curiosity', label: 'Curiosità', about: 'Ricerche autonome e interessi', icon: Compass },
      { id: 'tools', label: 'Tools', about: 'Gli strumenti in Python che ECHO si è scritto, da attivare o disattivare', icon: Wrench },
      { id: 'cron', label: 'Attività pianificate', about: 'Compiti che si ripetono nel tempo', icon: CalendarClock },
      { id: 'heartbeat', label: 'Registro', about: 'Che cosa è successo in background', icon: ScrollText },
    ],
  },
  {
    label: 'Diario',
    pages: [
      { id: 'personality', label: 'Personalità', about: 'Il file in cui ECHO descrive sé stesso', icon: FileText },
      { id: 'growth', label: 'Crescita', about: 'Appunti sul proprio sviluppo', icon: Sprout },
      { id: 'gallery', label: 'Galleria', about: 'Autoritratti, idee e dipinti di ECHO', icon: Palette },
    ],
  },
  {
    label: null,
    pages: [{ id: 'setup', label: 'Impostazioni', about: 'Modello, agenti, strumenti e notifiche', icon: Settings }],
  },
]

export const PAGES = GROUPS.flatMap((g) => g.pages)
