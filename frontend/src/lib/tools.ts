import {
  BookOpen, BrainCircuit, CalendarClock, Clock, Code, Dna, FilePen, FileSearch, FileText, FolderTree, Gauge, Library, GitBranch, Globe,
  ListChecks, Palette, NotebookPen, Search, Sparkles, Target, Terminal, Wrench,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

export interface ToolView {
  /** What it does, as a verb: it reads as a step of the work. */
  label: string
  icon: LucideIcon
  /** Where it comes from. */
  source: string
}

const SOURCES: Record<string, string> = {
  echo: 'ECHO',
  'echo-workspace': 'Il suo codice',
  filesystem: 'File',
  brave_search: 'Web',
  fetch: 'Web',
  datetime: 'Orologio',
  bash: 'Terminale',
  pytool: 'Tool Python',
}

const KNOWN: Record<string, [string, LucideIcon]> = {
  echo_read_file: ['Legge un file', FileText],
  read_text_file: ['Legge un file', FileText],
  read_file: ['Legge un file', FileText],
  read_multiple_files: ['Legge più file', FileText],
  echo_list_files: ['Elenca i file', FolderTree],
  list_directory: ['Elenca una cartella', FolderTree],
  directory_tree: ['Esplora le cartelle', FolderTree],
  list_allowed_directories: ['Controlla le cartelle permesse', FolderTree],
  get_file_info: ['Controlla un file', FileSearch],
  search_files: ['Cerca tra i file', FileSearch],
  echo_write_file: ['Scrive una nota', FilePen],
  echo_edit_file: ['Corregge una nota', FilePen],
  echo_append_file: ['Aggiunge a una nota', FilePen],
  write_file: ['Scrive un file', FilePen],
  edit_file: ['Modifica un file', FilePen],
  echo_git: ['Consulta la storia del codice', GitBranch],
  echo_validate_python: ['Verifica del codice', ListChecks],
  brave_web_search: ['Cerca sul web', Search],
  brave_local_search: ['Cerca un luogo', Search],
  fetch: ['Legge una pagina web', Globe],
  calibration_report: ['Guarda la sua calibrazione', Gauge],
  predict: ['Registra una previsione', Gauge],
  gallery_draw: ['Disegna un’opera', Palette],
  gallery_list: ['Guarda la sua galleria', Palette],
  gallery_studio: ['Decide di disegnare un’opera', Palette],
  curiosity_research: ['Mette in coda una ricerca', Search],
  goal_create: ['Si dà un obiettivo', Target],
  goals_list: ['Guarda i suoi obiettivi', Target],
  list_beliefs: ['Rilegge le sue convinzioni', BookOpen],
  evolution_status: ['Guarda come sta cambiando', Dna],
  evolution_suggest: ['Si propone un miglioramento', Dna],
  evolution_start: ['Avvia una prova di evoluzione', Dna],
  journal_write: ['Scrive nel diario di crescita', NotebookPen],
  personality_review: ['Rilegge chi è (echo.md)', Sparkles],
  memory_consolidate: ['Consolida i ricordi', BrainCircuit],
  calibration_start: ['Avvia una calibrazione', Gauge],
  wiki_write: ['Aggiorna la wiki', Library],
  curiosity_explore: ['Avvia un ciclo di curiosità', Search],
  cron_create_task: ['Pianifica un’attività', CalendarClock],
  cron_list_tasks: ['Guarda le attività pianificate', CalendarClock],
  cron_update_task: ['Cambia un’attività', CalendarClock],
  cron_delete_task: ['Elimina un’attività', CalendarClock],
  cron_trigger_task: ['Avvia un’attività', CalendarClock],
  pytool_create: ['Si scrive un tool in Python', Code],
  pytool_update: ['Corregge un suo tool', Code],
  pytool_list: ['Guarda i suoi tool', Code],
  pytool_run: ['Esegue un suo tool', Code],
  get_current_time: ['Guarda l’ora', Clock],
  get_current_datetime: ['Guarda l’ora', Clock],
  run_command: ['Esegue un comando', Terminal],
  execute_command: ['Esegue un comando', Terminal],
}

/** A tool the way a person would describe it; unknown ones keep their name, made readable. */
export function describeTool(id: string): ToolView {
  const cut = id.indexOf('__')
  const server = cut > 0 ? id.slice(0, cut) : ''
  const name = cut > 0 ? id.slice(cut + 2) : id
  const [label, icon] = KNOWN[name] ?? [sentence(name), Wrench]
  return { label, icon, source: SOURCES[server] ?? (sentence(server) || 'Strumento') }
}

function sentence(name: string): string {
  const words = name.replace(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const SUBJECTS = ['path', 'query', 'url', 'title', 'claim', 'command', 'pattern', 'glob', 'directory', 'name']

/** What the tool was asked about: the file, the search, the address. */
export function subjectOf(request?: string): string {
  if (!request) return ''
  try {
    const args = JSON.parse(request) as Record<string, unknown>
    const key = SUBJECTS.find((k) => args[k] != null && args[k] !== '')
    const value = key ? args[key] : Object.values(args).find((v) => typeof v === 'string' && v)
    return value == null ? '' : Array.isArray(value) ? value.join(' ') : String(value)
  } catch {
    return '' // cut short because it was long
  }
}
