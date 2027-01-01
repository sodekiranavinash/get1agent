import type { LucideIcon } from 'lucide-react'
import {
  ArrowLeftRight,
  BarChart3,
  BookOpen,
  Bot,
  Brain,
  CalendarClock,
  ClipboardCheck,
  ClipboardList,
  FileStack,
  FlaskConical,
  Gauge,
  GitBranch,
  GitCompare,
  HardDrive,
  ShieldCheck,
  LayoutDashboard,
  MessageSquare,
  Plug,
  Sparkles,
  Workflow,
  Wrench,
} from 'lucide-react'

export type SidebarChild = {
  to: string
  label: string
  icon?: LucideIcon
  badge?: string
}

export type SidebarLink = {
  to: string
  label: string
  tooltip?: string
  icon: LucideIcon
  section?: string
  /** Small count/status badge shown on the right (expanded) or as a dot. */
  badge?: string
  /** Optional nested items rendered as a collapsible group / flyout. */
  children?: SidebarChild[]
}

export const sidebarSections: Record<string, string> = {
  // Empty label = pinned at the top with no section header.
  home: '',
  build: 'Build',
  resources: 'Resources',
  marketplace: 'Marketplace',
  labs: 'Labs',
}

export const sidebarLinks: SidebarLink[] = [
  {
    to: '/dashboard',
    label: 'Dashboard',
    icon: LayoutDashboard,
    section: 'home',
  },
  { to: '/chat', label: 'Chat', icon: MessageSquare, section: 'home' },
  { to: '/storage', label: 'Storage', icon: HardDrive, section: 'home' },
  {
    to: '/scheduled-jobs',
    label: 'Schedules',
    tooltip: 'Scheduled Jobs',
    icon: CalendarClock,
    section: 'home',
  },

  {
    to: '/agent-builder',
    label: 'Agent builder',
    icon: Bot,
    section: 'build',
  },
  {
    to: '/workflow-builder',
    label: 'Workflow builder',
    icon: Workflow,
    section: 'build',
  },
  {
    to: '/mcp-builder',
    label: 'MCP Builder',
    icon: Wrench,
    section: 'build',
  },
  {
    to: '/fine-tuning',
    label: 'Fine-tuning',
    tooltip: 'Train a private LoRA adapter',
    icon: FlaskConical,
    section: 'build',
  },
  {
    to: '/fine-tuning/compare',
    label: 'Compare tuned',
    tooltip: 'Ask base vs tuned side by side',
    icon: ArrowLeftRight,
    section: 'build',
  },
  {
    to: '/traces',
    label: 'Traces',
    tooltip: 'Traces',
    icon: BarChart3,
    section: 'labs',
  },
  {
    to: '/playground',
    label: 'Playground',
    tooltip: 'Prompt Playground',
    icon: FlaskConical,
    section: 'labs',
  },
  {
    to: '/evaluations',
    label: 'Evaluations',
    icon: ClipboardCheck,
    section: 'labs',
  },
  {
    to: '/agent-tests',
    label: 'Agent tests',
    icon: ClipboardList,
    section: 'labs',
  },
  {
    to: '/ab-testing',
    label: 'A/B testing',
    icon: ArrowLeftRight,
    section: 'labs',
  },
  {
    to: '/compare',
    label: 'Compare runs',
    icon: GitCompare,
    section: 'labs',
  },
  { to: '/metrics', label: 'Metrics', icon: Gauge, section: 'labs' },

  {
    to: '/knowledge-bases',
    label: 'Knowledge',
    icon: FileStack,
    section: 'resources',
  },
  {
    to: '/agent-skills',
    label: 'Agent skills',
    icon: Sparkles,
    section: 'resources',
  },
  { to: '/tools', label: 'MCP Tools', icon: Plug, section: 'resources' },
  {
    to: '/guardrails',
    label: 'Guardrails',
    icon: ShieldCheck,
    section: 'resources',
  },
  {
    to: '/memory',
    label: 'Memory',
    icon: Brain,
    section: 'resources',
  },

  { to: '/agent-store', label: 'Agents', icon: BookOpen, section: 'marketplace' },
  {
    to: '/workflow-store',
    label: 'Workflows',
    icon: GitBranch,
    section: 'marketplace',
  },
]

export const sectionOrder: string[] = [
  'home',
  'build',
  'resources',
  'marketplace',
  'labs',
]
