/**
 * HERMES API Endpoints
 * Structured service calls mapping to backend FastAPI transport contracts,
 * routed through centralized requestManager for deduplication, race protection,
 * and route-level cancellation.
 */

import { requestManager } from '../state/request-manager.js';
import { request as baseRequest } from './client.js';

export const api = {
  // Direct base request without route lifecycle (for health check / probes)
  raw: baseRequest,

  // System & Health
  health: (options = {}) => requestManager.request('/health', { viewKey: 'system', ...options }),
  runtime: (options = {}) => requestManager.request('/runtime', { viewKey: 'runtime', ...options }),
  sources: (options = {}) => requestManager.request('/sources', { viewKey: 'runtime', ...options }),

  // Inbox & Feed
  getInbox: (params = { limit: 40 }, options = {}) => {
    return requestManager.request('/inbox', {
      params,
      viewKey: 'today',
      ...options,
    });
  },
  getBriefing: (params = {}, options = {}) => {
    return requestManager.request('/briefing', {
      params,
      viewKey: 'briefing',
      ...options,
    });
  },

  // Stories & Claims
  getStory: (clusterId, options = {}) => {
    return requestManager.request(`/stories/${encodeURIComponent(clusterId)}`, {
      viewKey: 'story',
      ...options,
    });
  },
  getClaim: (claimId, options = {}) => {
    return requestManager.request(`/claims/${encodeURIComponent(claimId)}`, {
      viewKey: 'story',
      ...options,
    });
  },

  // Search & Query
  search: (query, params = {}, options = {}) => {
    return requestManager.request('/search', {
      params: { q: query, limit: 30, explain: true, ...params },
      viewKey: 'search',
      ...options,
    });
  },

  // Projects & Context
  getProjects: (options = {}) => {
    return requestManager.request('/projects', {
      viewKey: 'projects',
      ...options,
    });
  },
  getProject: (projectId, options = {}) => {
    return requestManager.request(`/projects/${encodeURIComponent(projectId)}`, {
      viewKey: 'projects',
      ...options,
    });
  },
  getProjectIntelligence: (projectId, params = {}, options = {}) => {
    return requestManager.request(`/projects/${encodeURIComponent(projectId)}/intelligence`, {
      params,
      viewKey: 'projects',
      ...options,
    });
  },
  getProjectMatchComparison: (projectId, clusterId, options = {}) => {
    return requestManager.request(
      `/projects/${encodeURIComponent(projectId)}/matches/${encodeURIComponent(clusterId)}`,
      {
        viewKey: 'story',
        ...options,
      }
    );
  },

  // Claim Court
  getCourtVerdicts: (params = { limit: 200 }, options = {}) => {
    return requestManager.request('/court/verdicts', { params, viewKey: 'court', ...options });
  },
  getCourtSummary: (options = {}) => requestManager.request('/court/summary', { viewKey: 'court', ...options }),

  // Saved Library
  getSavedItems: (params = { limit: 50, include_current: false }, options = {}) => {
    return requestManager.request('/saved', {
      params,
      viewKey: 'saved',
      ...options,
    });
  },
  saveItem: (data, options = {}) => {
    return requestManager.request('/saved', {
      method: 'POST',
      body: data,
      viewKey: 'saved',
      ...options,
    });
  },
  unsaveItem: (savedId, options = {}) => {
    return requestManager.request(`/saved/${encodeURIComponent(savedId)}`, {
      method: 'DELETE',
      viewKey: 'saved',
      ...options,
    });
  },

  // Longitudinal Changes
  getChanges: (params = { hours: 168, limit: 40 }, options = {}) => {
    return requestManager.request('/changes', {
      params,
      viewKey: 'changes',
      ...options,
    });
  },

  // Refresh Operations
  enqueueRefresh: (scope, idempotencyKey = null, options = {}) => {
    const body = { scope, idempotency_key: idempotencyKey };
    if (options.targetId) body.target_id = options.targetId;
    return requestManager.request('/runtime/refresh', {
      method: 'POST',
      body,
      viewKey: options.viewKey || 'runtime',
      ...options,
    });
  },
  getOperation: (operationId, options = {}) => {
    return requestManager.request(`/runtime/operations/${encodeURIComponent(operationId)}`, {
      viewKey: options.viewKey || 'runtime',
      ...options,
    });
  },
  getDailyStatus: (params = {}, options = {}) => {
    return requestManager.request('/daily/status', {
      params,
      viewKey: options.viewKey || 'runtime',
      ...options,
    });
  },

  // Project Management
  addProject: (data, options = {}) => {
    return requestManager.request('/projects', {
      method: 'POST',
      body: data,
      viewKey: 'projects',
      ...options,
    });
  },
  updateProject: (projectId, data, options = {}) => {
    return requestManager.request(`/projects/${encodeURIComponent(projectId)}`, {
      method: 'PUT',
      body: data,
      viewKey: 'projects',
      ...options,
    });
  },
  archiveProject: (projectId, reason = null, options = {}) => {
    const params = reason ? { reason } : {};
    return requestManager.request(`/projects/${encodeURIComponent(projectId)}`, {
      method: 'DELETE',
      params,
      viewKey: 'projects',
      ...options,
    });
  },
  restoreProject: (projectId, options = {}) => {
    return requestManager.request(`/projects/${encodeURIComponent(projectId)}/restore`, {
      method: 'POST',
      viewKey: 'projects',
      ...options,
    });
  },
  // Targeted project scan: enqueued as a project_scan refresh operation that
  // scans ONLY this project (never all projects). Returns a RefreshOperation
  // (202) whose id can be tracked via getOperation.
  scanProject: (projectId, idempotencyKey = null, options = {}) => {
    return requestManager.request('/runtime/refresh', {
      method: 'POST',
      body: {
        scope: 'project_scan',
        target_id: projectId,
        idempotency_key: idempotencyKey,
      },
      viewKey: 'projects',
      ...options,
    });
  },

  // Local folder access (native picker + approvals)
  // Opens the native OS folder dialog; resolves to an opaque selection token.
  // Long timeout: the user may take a while to browse.
  selectFolder: (options = {}) => {
    return requestManager.request('/local/folder-selection', {
      method: 'POST',
      timeoutMs: 320000,
      viewKey: 'projects',
      ...options,
    });
  },
  listFolderApprovals: (options = {}) => {
    return requestManager.request('/local/folder-approvals', {
      viewKey: 'projects',
      ...options,
    });
  },
  replaceFolderApproval: (projectId, selectionToken, options = {}) => {
    return requestManager.request('/local/folder-approvals/replace', {
      method: 'POST',
      body: { project_id: projectId, folder_selection_token: selectionToken },
      viewKey: 'projects',
      ...options,
    });
  },
  revokeFolderApproval: (projectId, options = {}) => {
    return requestManager.request('/local/folder-approvals/revoke', {
      method: 'POST',
      body: { project_id: projectId },
      viewKey: 'projects',
      ...options,
    });
  },
  openFolderInExplorer: (projectId, options = {}) => {
    return requestManager.request('/local/folder-approvals/open', {
      method: 'POST',
      body: { project_id: projectId },
      viewKey: 'projects',
      ...options,
    });
  },

  // HERMES v2 companion (agents, brief, project health)
  startAgentsRun: (body = {}, options = {}) => requestManager.request('/agents/run', { method: 'POST', body, viewKey: 'v2', ...options }),
  getAgentRun: (runId, options = {}) => requestManager.request(`/agents/runs/${encodeURIComponent(runId)}`, { viewKey: 'v2', ...options }),
  getBriefToday: (options = {}) => requestManager.request('/brief/today', { viewKey: 'brief', ...options }),
  getV2Projects: (options = {}) => requestManager.request('/v2/projects', { viewKey: 'health', ...options }),
  getHistory: (days = 21, options = {}) => requestManager.request('/v2/history', { params: { days }, viewKey: `history-${days}`, ...options }),
  getV2Project: (name, options = {}) => requestManager.request(`/v2/projects/${encodeURIComponent(name)}`, { viewKey: 'health', ...options }),
  getUpgradePlan: (name, pkg, options = {}) => requestManager.request(`/v2/projects/${encodeURIComponent(name)}/upgrade`, { params: { package: pkg }, viewKey: 'health', ...options }),
  getGlobalCharts: (options = {}) => requestManager.request('/v2/charts/global', { viewKey: 'radar', ...options }),
  getV2Runtime: (options = {}) => requestManager.request('/v2/runtime', { viewKey: 'agents', ...options }),
  askHermes: (question, project = null, options = {}) => requestManager.request('/ask', { method: 'POST', body: { question, project }, viewKey: 'ask', timeoutMs: 90000, ...options }),
  getAskUpgrade: (uid, options = {}) => requestManager.request(`/ask/upgrade/${encodeURIComponent(uid)}`, { viewKey: `upgrade-${uid}`, ...options }),
  getAskSuggestions: (options = {}) => requestManager.request('/v2/ask/suggestions', { viewKey: 'question-suggestions', ...options }),
  getSyncStatus: (options = {}) => requestManager.request('/v2/sync/status', { viewKey: 'sync', ...options }),
  syncTick: (options = {}) => requestManager.request('/v2/sync/tick', { method: 'POST', body: {}, viewKey: 'sync', timeoutMs: 300000, ...options }),
  approveCard: (cardId, options = {}) => requestManager.request(`/actions/${encodeURIComponent(cardId)}/approve`, { method: 'POST', body: {}, viewKey: 'brief', ...options }),
  proveFix: (cardId, options = {}) => requestManager.request(`/actions/${encodeURIComponent(cardId)}/prove`, { method: 'POST', body: {}, viewKey: 'proof', ...options }),
  getProof: (cardId, options = {}) => requestManager.request(`/actions/${encodeURIComponent(cardId)}/proof`, { viewKey: `proof-${cardId}`, ...options }),
  getMissions: (params = {}, options = {}) => requestManager.request('/v2/missions', { params, viewKey: `missions-${params.project || 'all'}`, ...options }),
  getMission: (id, options = {}) => requestManager.request(`/v2/missions/${encodeURIComponent(id)}`, { viewKey: `mission-${id}`, ...options }),
  setLevel: (project, level, options = {}) => requestManager.request(`/v2/projects/${encodeURIComponent(project)}/level`, { method: 'POST', body: { level }, viewKey: 'level', ...options }),
  getProofReport: (cardId, options = {}) => requestManager.request(`/actions/${encodeURIComponent(cardId)}/report`, { viewKey: 'report', ...options }),
  exportProject: (project, format, options = {}) => requestManager.request(`/v2/projects/${encodeURIComponent(project)}/export`, { params: { format }, viewKey: 'export', ...options }),
  checkInstall: (ecosystem, name, project = '', options = {}) => requestManager.request('/v2/install-check', { params: { ecosystem, package: name, ...(project ? { project } : {}) }, viewKey: 'install-check', timeoutMs: 40000, ...options }),
  getTelegram: (options = {}) => requestManager.request('/v2/telegram', { viewKey: 'telegram', ...options }),
  sendTest: (options = {}) => requestManager.request('/v2/notify', { method: 'POST', body: { text: 'Hello from HERMES. Messages reach your phone.' }, viewKey: 'notify', timeoutMs: 25000, ...options }),
  getSimilar: (options = {}) => requestManager.request('/v2/similar', { viewKey: 'similar', ...options }),
  refreshSimilar: (options = {}) => requestManager.request('/v2/similar/refresh', { method: 'POST', body: {}, viewKey: 'similar-refresh', ...options }),
  dismissCard: (cardId, options = {}) => requestManager.request(`/actions/${encodeURIComponent(cardId)}/dismiss`, { method: 'POST', body: {}, viewKey: 'brief', ...options }),
};

export default api;
