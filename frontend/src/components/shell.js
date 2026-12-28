/**
 * HERMES Application Shell Component
 * Main layout shell: Sidebar, Topbar, Content Viewport, Connection Status, and Mobile Drawer.
 */

import { getIcon, hMark } from '../icons/index.js';
import { escapeHtml, ensureArray } from '../utils/adapters.js';
import { verdictKey } from '../views/screens.js';

export const NAV_ITEMS = [
  { id: 'today', label: 'Today\u2019s stories', icon: 'today', hint: 'New stories about the tools you use' },
  { id: 'briefing', label: 'Morning Briefing', icon: 'briefing', hint: 'A short read of today’s most important news' },
  { id: 'search', label: 'Search', icon: 'search', hint: 'Search every story HERMES has collected' },
  { id: 'projects', label: 'My Projects', icon: 'projects', hint: 'The projects HERMES watches for you' },
  { id: 'saved', label: 'Saved Library', icon: 'saved', hint: 'Stories you saved' },
  { id: 'court', label: 'Claim Court', icon: 'court', hint: 'AI release claims, checked against evidence' },
  { id: 'changes', label: 'Changes', icon: 'changes', hint: 'What changed this week' },
  { id: 'runtime', label: 'Is HERMES running?', icon: 'runtime', hint: 'Is HERMES running, and can it reach its sources' },
];

/** HERMES v2 companion pages (rendered as their own nav group above Workspace). */
export const V2_NAV_ITEMS = [
  { id: 'brief', label: 'Today', icon: 'brief', hint: 'At most three things to do today' },
  { id: 'health', label: 'Your projects', icon: 'health', hint: 'Security, outdated packages and licences per project' },
  { id: 'radar', label: 'Similar projects', icon: 'radar', hint: 'Projects and research like yours, looked for every day' },
  { id: 'ask', label: 'Ask HERMES', icon: 'ask', hint: 'Ask a question about your projects' },
  { id: 'missions', label: 'Fix tests', icon: 'wrench', hint: 'Every fix HERMES tried, and how it went' },
  { id: 'agents', label: 'Activity', icon: 'agents', hint: 'What each agent did and what changed' },
];

/** The whole menu: four entries, one per job, and one door to the experiments. Pages that belong to an entry appear as tabs at the top of the page. */
export const MENU = [
  { id: 'brief', href: '#/brief', label: 'Today', icon: 'brief', hint: 'What to fix today, across your projects', members: [['brief', 'Today']] },
  { id: 'health', href: '#/health', label: 'Projects', icon: 'health', hint: 'Every project: is it safe to deploy, what to fix, add or remove projects',
    members: [['health', 'Health and fixes'], ['radar', 'Similar projects'], ['projects', 'Add and manage projects']] },
  { id: 'ask', href: '#/ask', label: 'Ask', icon: 'ask', hint: 'Ask a question about your projects', members: [['ask', 'Ask']] },
  { id: 'agents', href: '#/missions', label: 'Activity', icon: 'agents', hint: 'What HERMES did, what changed, and whether it is running',
    members: [['missions', 'Fix tests'], ['agents', 'What changed'], ['runtime', 'Is HERMES running?']] },
  { id: 'news', href: '#/today', label: 'Labs', icon: 'today', lab: true, hint: 'Experiments: tech news and Claim Court',
    members: [['today', 'Today\u2019s stories'], ['briefing', 'Morning Briefing'], ['search', 'Search'], ['saved', 'Saved'], ['court', 'Claim Court'], ['changes', 'Changes']] },
];

export function menuFor(view) {
  return MENU.find((m) => m.members.some(([id]) => id === view)) || (view === 'story' ? MENU.find((m) => m.lab) : null);
}

const iconOf = (id) => ([...V2_NAV_ITEMS, ...NAV_ITEMS].find((n) => n.id === id) || {}).icon;

/** Pure: the tab bar for the active menu entry (empty when the entry has a single page). */
export function renderSubnav(state) {
  const m = menuFor(state.view);
  if (!m || m.members.length < 2) return '';
  return `<nav class="subnav" aria-label="${escapeHtml(m.label)} pages"><ul role="list">${m.members.map(([id, label]) => {
    const cur = state.view === id;
    return `<li><a href="#/${id}" class="subnav-link${cur ? ' active' : ''}" data-sub-id="${id}"${cur ? ' aria-current="page"' : ''}>${getIcon(iconOf(id))}${escapeHtml(label)}</a></li>`;
  }).join('')}</ul></nav>`;
}

/** The project list stays closed until someone asks for it: a click on Projects or on its arrow. */
export function bindNavProjects(root = document) {
  const btn = root.getElementById('nav-projects-toggle'); const box = root.getElementById('nav-projects');
  if (!btn || !box) return;
  const set = (open) => { box.hidden = !open; btn.setAttribute('aria-expanded', String(open)); btn.setAttribute('aria-label', open ? 'Hide your projects' : 'Show your projects'); };
  btn.addEventListener('click', () => set(box.hidden));
  root.querySelector('[data-nav-id="health"]').addEventListener('click', () => set(true));
}

/** Pure: your projects in the sidebar, each with today's verdict as a square and in words for screen readers. */
export function renderNavProjects(history) {
  const rows = ensureArray(history && history.projects);
  return `${rows.length ? `<ul class="nav-list" role="list" aria-label="Your projects">${rows.map((r) => {
    const word = (ensureArray(r.days).slice(-1)[0] || {}).word || 'Not checked';
    return `<li><a class="nav-project" href="#/health?project=${encodeURIComponent(r.project)}" title="${escapeHtml(word)}"><i class="vq vq-${verdictKey(word)}" aria-hidden="true"></i><span>${escapeHtml(r.project)}<span class="sr-only">, ${escapeHtml(word)}</span></span></a></li>`;
  }).join('')}</ul>` : ''}<a class="nav-project nav-add" href="#/projects">${getIcon('plus')}<span>Add a project</span></a>`;
}

/**
 * Render the entire App Shell layout.
 * @param {Object} state - Store state
 * @returns {string} HTML string
 */
export function renderShell(state) {
  const currentNav = NAV_ITEMS.find((n) => n.id === state.view) || V2_NAV_ITEMS.find((n) => n.id === state.view) || NAV_ITEMS[0];
  const connectionClass = state.connectionStatus || 'unknown';
  const connectionLabel = state.connectionStatus === 'healthy'
    ? 'Connected'
    : (state.connectionStatus === 'degraded' ? 'Partly working' : (state.connectionStatus === 'offline' ? 'Not running' : 'Connecting…'));

  return `<a href="#main-content" class="skip-link">Skip to main content</a>
  <div class="app-shell">
    <!-- Sidebar Navigation Landmark -->
    <aside class="sidebar" id="app-sidebar" aria-label="Sidebar">
      <div class="brand-section">
        ${hMark(false, 'brand-mark')}
        <div class="brand-info">
          <span class="brand-title">hermes</span>
        </div>
        <button class="sidebar-close-btn" id="sidebar-close-btn" aria-label="Close navigation menu">
          ${getIcon('x')}
        </button>
      </div>

      <nav class="nav-section" aria-label="Main menu">
        <ul class="nav-list" role="list">
          ${MENU.map((item) => {
            const isActive = (menuFor(state.view) || {}).id === item.id;
            return `<li class="nav-item${item.lab ? ' is-lab' : ''}" role="listitem">
              <a href="${item.href}" class="nav-link ${isActive ? 'active' : ''}" data-nav-id="${item.id}" title="${escapeHtml(item.hint)}"${isActive ? ' aria-current="page"' : ''}>
                <span class="nav-icon-wrapper" aria-hidden="true">${getIcon(item.icon)}</span>
                <span>${escapeHtml(item.label)}</span>
              </a>
              ${item.id === 'health' ? `<button type="button" class="nav-toggle" id="nav-projects-toggle" aria-expanded="false" aria-controls="nav-projects" aria-label="Show your projects">${getIcon('chevronDown')}</button>
              <div id="nav-projects" hidden>${renderNavProjects(state.navHistory)}</div>` : ''}
            </li>`;
          }).join('')}
        </ul>
      </nav>

      <div class="sidebar-footer">
        <div class="connection-indicator">
          <span class="status-dot ${connectionClass}" aria-hidden="true"></span>
          <span>${escapeHtml(connectionLabel)}</span>
        </div>
        <div class="text-xs text-muted">Runs on this computer</div>
      </div>
    </aside>

    <!-- Mobile Drawer Backdrop -->
    <div class="sidebar-backdrop" id="sidebar-backdrop" aria-hidden="true"></div>

    <!-- Main Content Landmark -->
    <div class="main-wrapper" id="app-main-wrapper">
      <header class="topbar" role="banner">
        <div class="breadcrumb-area">
          <button class="mobile-menu-btn" id="mobile-menu-toggle" aria-label="Toggle navigation menu" aria-expanded="false" aria-controls="app-sidebar">
            ${getIcon('menu')}
          </button>
          <span class="breadcrumb-root">HERMES</span>
          <span class="breadcrumb-separator" aria-hidden="true">/</span>
          <span class="breadcrumb-current text-sm text-semibold">${escapeHtml(currentNav.label)}</span>
        </div>

        <div class="topbar-actions">
          <button class="btn-icon" id="btn-refresh" title="Refresh this page" aria-label="Refresh">
            ${getIcon('refresh')}
          </button>
          <a href="#/search" class="btn-icon" id="btn-top-search" title="Search every story" aria-label="Search every story">
            ${getIcon('search')}
          </a>
        </div>
      </header>
      <div id="subnav-slot">${renderSubnav(state)}</div>

      ${state.isOffline ? `<div class="global-banner global-banner-offline" role="alert">
        ${getIcon('wifiOff')}
        <span>The local HERMES API is unreachable. Running in offline mode.</span>
      </div>` : ''}

      ${state.connectionStatus === 'degraded' ? `<div class="global-banner global-banner-degraded" role="alert">
        ${getIcon('alertTriangle')}
        <span>The local HERMES engine is in a degraded state. Check runtime status for details.</span>
      </div>` : ''}

      <main class="content-area" id="main-content" role="main" tabindex="-1">
        <!-- Dynamic View Content Inserted Here -->
      </main>
    </div>
  </div>`;
}
