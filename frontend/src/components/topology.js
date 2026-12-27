/**
 * Architecture topology: layered, left-to-right diagram drawn as SVG from the
 * Interpreter's architecture (named nodes, labelled edges). Solid edges are found
 * in code/config; dashed edges are inferred from the stack. Pure function (tested).
 */
import { escapeHtml, ensureArray } from '../utils/adapters.js';

const KIND = {
  people: { fill: '#fbf3e1', stroke: '#84600f', glyph: 'P', name: 'People' },
  ui: { fill: '#fff7e6', stroke: '#b8892e', glyph: 'UI', name: 'Interface' },
  api: { fill: '#fffcf6', stroke: '#6a4c0b', glyph: 'API', name: 'API' },
  service: { fill: '#fffcf6', stroke: '#6a4c0b', glyph: 'S', name: 'Service' },
  main: { fill: '#fffcf6', stroke: '#6a4c0b', glyph: 'S', name: 'Service' },
  agent: { fill: '#f6f1ff', stroke: '#6a3d8f', glyph: 'AI', name: 'Agent' },
  agents: { fill: '#f6f1ff', stroke: '#6a3d8f', glyph: 'AI', name: 'Agent' },
  data: { fill: '#eef7f1', stroke: '#1d6b46', glyph: 'DB', name: 'Data' },
  ai: { fill: '#f6f1ff', stroke: '#6a3d8f', glyph: 'LLM', name: 'AI model' },
  service_ext: { fill: '#eef4fb', stroke: '#2f5d8a', glyph: 'EXT', name: 'External' },
};

function wrap(text, max = 18) {
  const words = String(text || '').split(/\s+/);
  const lines = [];
  let cur = '';
  for (const w of words) {
    if ((cur + ' ' + w).trim().length > max && cur) { lines.push(cur); cur = w; } else { cur = (cur + ' ' + w).trim(); }
  }
  if (cur) lines.push(cur);
  return lines.slice(0, 2);
}

export function layoutTopology(arch, { width = 1120, nodeW = 190, nodeH = 64, gapY = 26 } = {}) {
  const nodes = ensureArray(arch && arch.nodes);
  const used = [...new Set(nodes.map((n) => n.layer))].sort((a, b) => a - b);
  const colW = used.length > 1 ? (width - nodeW - 40) / (used.length - 1) : 0;
  const byLayer = new Map(used.map((l) => [l, nodes.filter((n) => n.layer === l)]));
  const tallest = Math.max(1, ...[...byLayer.values()].map((v) => v.length));
  const height = Math.max(220, tallest * (nodeH + gapY) + 70);
  const pos = new Map();
  used.forEach((l, ci) => {
    const col = byLayer.get(l);
    const total = col.length * nodeH + (col.length - 1) * gapY;
    const top = (height - total) / 2 + 14;
    col.forEach((n, i) => pos.set(n.id, { x: 20 + ci * colW, y: top + i * (nodeH + gapY), w: nodeW, h: nodeH }));
  });
  return { pos, width, height, layers: used };
}

export function renderTopology(arch) {
  const nodes = ensureArray(arch && arch.nodes);
  if (!nodes.length) return '<p class="v2-muted">No architecture could be determined from the code.</p>';
  const { pos, width, height, layers } = layoutTopology(arch);
  const layerNames = ensureArray(arch.layers);
  const heads = layers.map((l) => {
    const p = [...pos.entries()].find(([id]) => nodes.find((n) => n.id === id && n.layer === l));
    return p ? `<text class="topo-layer" x="${p[1].x + p[1].w / 2}" y="18" text-anchor="middle">${escapeHtml(layerNames[l] || '')}</text>` : '';
  }).join('');
  const edges = ensureArray(arch.edges).filter((e) => pos.has(e.src) && pos.has(e.dst)).map((e, i) => {
    const a = pos.get(e.src);
    const b = pos.get(e.dst);
    const x1 = a.x + a.w; const y1 = a.y + a.h / 2; const x2 = b.x; const y2 = b.y + b.h / 2;
    const back = x2 <= x1;
    const d = back
      ? `M${a.x + a.w / 2},${a.y + a.h} C${a.x + a.w / 2},${a.y + a.h + 40} ${b.x + b.w / 2},${b.y + b.h + 40} ${b.x + b.w / 2},${b.y + b.h}`
      : `M${x1},${y1} C${x1 + 50},${y1} ${x2 - 50},${y2} ${x2},${y2}`;
    const mx = back ? (a.x + b.x + a.w) / 2 : (x1 + x2) / 2;
    const my = back ? Math.max(a.y, b.y) + a.h + 30 : (y1 + y2) / 2 - 6;
    const dn = nodes.find((x) => x.id === e.dst) || {};
    const eh = ['critical', 'high'].includes(dn.health) ? ' is-risk' : '';
    return `<g class="topo-edge${e.evidenced ? '' : ' is-inferred'}${eh}" style="--d:${i * 40}ms"><path class="topo-wire" d="${d}"/><path class="topo-flow" d="${d}" marker-end="url(#topo-arrow)"/>
      <text x="${mx}" y="${my}" text-anchor="middle">${escapeHtml(e.label || '')}</text></g>`;
  }).join('');
  const boxes = nodes.map((n, i) => {
    const p = pos.get(n.id);
    const k = KIND[n.kind === 'service' && n.layer === 4 ? 'service_ext' : n.kind] || KIND.service;
    const health = ['critical', 'high', 'plan', 'fyi'].includes(n.health) ? n.health : 'ok';
    const hw = { ok: 'Healthy', fyi: 'Note', plan: 'Plan', high: 'At risk', critical: 'Critical' }[health];
    const lines = wrap(n.label);
    const ty = p.y + (lines.length === 1 ? p.h / 2 + 5 : p.h / 2 - 3);
    return `<g class="topo-node topo-h-${health}" tabindex="0" style="--d:${i * 50}ms" aria-label="${escapeHtml(`${k.name}: ${n.label}. ${hw}`)}">
      <title>${escapeHtml(`${n.label} · ${hw}${n.issues ? ` (${n.issues} finding${n.issues === 1 ? '' : 's'})` : ''}`)}</title>
      <rect class="topo-shadow" x="${p.x + 2}" y="${p.y + 4}" width="${p.w}" height="${p.h}" rx="14"/>
      <rect x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx="14" fill="${k.fill}" stroke="${k.stroke}"/>
      <rect x="${p.x}" y="${p.y}" width="5" height="${p.h}" rx="2" fill="${k.stroke}"/>
      <circle cx="${p.x + 26}" cy="${p.y + p.h / 2}" r="15" fill="${k.stroke}"/>
      <text class="topo-glyph" x="${p.x + 26}" y="${p.y + p.h / 2 + 4}" text-anchor="middle">${k.glyph}</text>
      <rect class="topo-tint" x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx="14"/>
      ${lines.map((ln, j) => `<text class="topo-label" x="${p.x + 50}" y="${ty + j * 16}">${escapeHtml(ln)}</text>`).join('')}
      ${n.health && n.health !== 'ok' ? `<g class="topo-badge"><rect x="${p.x + p.w - 62}" y="${p.y - 10}" width="58" height="18" rx="9"/><text x="${p.x + p.w - 33}" y="${p.y + 3}" text-anchor="middle">${hw}</text></g>` : ''}
    </g>`;
  }).join('');
  const ops = ensureArray(arch.ops);
  return `<figure class="topo">
    <svg viewBox="0 0 ${width} ${height + 30}" role="img" aria-label="Architecture: ${escapeHtml(nodes.map((n) => n.label).join(', '))}">
      <defs><marker id="topo-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z"/></marker></defs>
      ${heads}${edges}${boxes}
    </svg>
    <figcaption><span><i class="topo-swatch topo-h-ok"></i> healthy</span><span><i class="topo-swatch topo-h-plan"></i> plan</span><span><i class="topo-swatch topo-h-critical"></i> at risk</span><span><i class="topo-key"></i> found in code or config</span><span><i class="topo-key is-inferred"></i> inferred from the stack</span>${ops.length ? `<span>Runs on: ${ops.map(escapeHtml).join(', ')}</span>` : ''}</figcaption>
  </figure>`;
}
