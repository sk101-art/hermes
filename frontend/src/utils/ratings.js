/**
 * Plain-word ratings for every number the UI shows, so nobody needs to know
 * what a "normal" value is. Thresholds are fixed and documented here.
 */
export const SCALE = Object.freeze(['Excellent', 'Good', 'Fair', 'Poor']);

/** lowerIsBetter: value <= a → Excellent, <= b → Good, <= c → Fair, else Poor. */
export function rate(value, [a, b, c], lowerIsBetter = true) {
  const v = Number(value);
  if (!Number.isFinite(v)) return { word: 'Unknown', tone: 'unknown' };
  const idx = lowerIsBetter ? (v <= a ? 0 : v <= b ? 1 : v <= c ? 2 : 3) : (v >= a ? 0 : v >= b ? 1 : v >= c ? 2 : 3);
  return { word: SCALE[idx], tone: ['excellent', 'good', 'fair', 'poor'][idx] };
}

// Seconds an agent step usually takes on a laptop (network agents get more room).
const SPEED = { cartographer: [2, 8, 20], scout: [5, 15, 40], guardian: [3, 10, 30], impact: [2, 8, 20],
  interpreter: [1, 5, 15], matchmaker: [2, 8, 20], editor: [0.5, 2, 5], visualizer: [0.5, 2, 5] };

export function rateAgentSpeed(agentKey, seconds) {
  return rate(seconds, SPEED[agentKey] || [2, 8, 20]);
}

/** LLM calls against the free daily allowance (~1,000 requests/day on the smallest free tier). */
export function rateLlmLoad(calls) {
  const r = rate(calls, [50, 300, 800]);
  const word = { Excellent: 'Light', Good: 'Moderate', Fair: 'Heavy', Poor: 'Near the free limit' }[r.word] || r.word;
  return { word, tone: r.tone, note: `${Number(calls) || 0} of about 1,000 free requests today` };
}

/** Share of dependencies with something to fix (0 = all clean). */
export function rateDependencyHealth(flagged, total) {
  const t = Number(total) || 0;
  if (!t) return { word: 'Unknown', tone: 'unknown', note: 'no dependencies checked' };
  const share = (Number(flagged) || 0) / t;
  const r = rate(share, [0, 0.05, 0.15]);
  return { ...r, note: `${flagged} of ${t} dependencies need attention` };
}

export function ratingChip(r, extra = '') {
  return `<span class="v2-rating v2-rate-${r.tone}" title="${(r.note || '').replace(/"/g, '&quot;')}">${r.word}${extra ? ` · ${extra}` : ''}</span>`;
}
