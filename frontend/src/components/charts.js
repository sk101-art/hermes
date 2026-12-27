/**
 * HERMES chart host: renders Visualizer ChartSpecs (built server-side; the
 * browser never computes business numbers) with Apache ECharts, lazily loaded.
 * Every chart ships a text summary for screen readers and a table fallback.
 */
import { escapeHtml, ensureArray } from '../utils/adapters.js';

let echartsPromise = null;
export function loadECharts() {
  if (!echartsPromise) echartsPromise = import('echarts');
  return echartsPromise;
}

function prefersReducedMotion() {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/** Pure: HTML for a chart figure (unit tested). */
export function chartBlock(spec, { height = 340 } = {}) {
  if (!spec) return '';
  const rows = ensureArray(spec.table);
  if (!rows.length && !spec.nodes) {  // an empty drawing says less than the sentence that goes with it
    return `<p class="v2-chart-none"><b>${escapeHtml(spec.title)}.</b> ${escapeHtml(spec.summary)}</p>`;
  }
  const cols = rows.length ? Object.keys(rows[0]) : [];
  const table = rows.length
    ? `<details class="v2-table-fallback"><summary>Show as table</summary>
        <div class="v2-table-wrap" tabindex="0" role="region" aria-label="Table"><table><thead><tr>${cols.map((c) => `<th scope="col">${escapeHtml(c.replace(/_/g, ' '))}</th>`).join('')}</tr></thead>
        <tbody>${rows.slice(0, 200).map((r) => `<tr>${cols.map((c) => `<td>${escapeHtml(formatCell(r[c]))}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      </details>`
    : '';
  return `<figure class="v2-chart" data-chart-id="${escapeHtml(spec.id)}">
      <figcaption><span class="v2-chart-title">${escapeHtml(spec.title)}</span><span class="v2-chart-summary">${escapeHtml(spec.summary)}</span></figcaption>
      <div class="v2-chart-canvas" role="img" aria-label="${escapeHtml(`${spec.title}. ${spec.summary}`)}" style="height:${Number(height) || 340}px"></div>
      ${table}
    </figure>`;
}

function formatCell(v) {
  if (v === true) return 'yes';
  if (v === false) return 'no';
  if (v === null || v === undefined) return '';
  return String(v);
}

/** The Gantt series uses a custom renderItem that JSON cannot carry. */
function ganttRenderItem(params, apiFns) {
  const y = apiFns.value(0);
  const start = apiFns.coord([apiFns.value(1), y]);
  const end = apiFns.coord([apiFns.value(2), y]);
  const h = apiFns.size([0, 1])[1] * 0.55;
  return { type: 'rect', shape: { x: start[0], y: start[1] - h / 2, width: Math.max(2, end[0] - start[0]), height: h, r: 4 },
    style: apiFns.style() };
}

/** Charts are stored when a project is scanned; ones saved before the new palette are recoloured here. */
const RECOLOUR = { '#cdbb94': '#c3cfe6', '#e8c66a': '#9db0d8', '#d6c79c': '#c3d1ec', '#b91c1c': '#b94c32', '#b45309': '#26365f', '#a8a29e': '#8a94ac',
  '#84600f': '#4a63a3', '#5b4c39': '#57617c', '#3e3427': '#36405c', '#221c14': '#17203a', '#047857': '#c3d1ec', '#cbd5e1': '#dbe1ee' };

export function prepareOption(option) {
  const opt = JSON.parse(JSON.stringify(option || {}).replace(/#[0-9a-f]{6}/gi, (h) => RECOLOUR[h.toLowerCase()] || h));
  ensureArray(opt.series).forEach((s) => {
    if (s && s.renderItem === '__gantt__') s.renderItem = ganttRenderItem;
  });
  if (prefersReducedMotion()) opt.animation = false;
  return opt;
}

/** Mount every chart figure inside `root` whose spec is in `specsById`. */
export async function mountCharts(root, specsById) {
  if (!root) return [];
  const figs = Array.from(root.querySelectorAll('.v2-chart'));
  if (!figs.length) return [];
  let echarts;
  try {
    echarts = await loadECharts();
  } catch {
    figs.forEach((f) => {
      const c = f.querySelector('.v2-chart-canvas');
      if (c) c.outerHTML = '<p class="v2-muted">Charts need the frontend dependencies: run <code>npm install</code> in <code>frontend</code>. The table below has the same data.</p>';
      const d = f.querySelector('details');
      if (d) d.open = true;
    });
    return [];
  }
  const charts = [];
  figs.forEach((fig) => {
    const spec = specsById[fig.getAttribute('data-chart-id')];
    const el = fig.querySelector('.v2-chart-canvas');
    if (!spec || !el) return;
    const chart = echarts.init(el, null, { renderer: 'svg' });
    chart.setOption(prepareOption(spec.option));
    charts.push(chart);
  });
  if (typeof window !== 'undefined') {
    const onResize = () => charts.forEach((c) => c.resize());
    window.addEventListener('resize', onResize);
    root._chartsCleanup = () => { window.removeEventListener('resize', onResize); charts.forEach((c) => c.dispose()); };
  }
  return charts;
}

let mermaidPromise = null;
export async function renderMermaid(el, code) {
  if (!el || !code) return;
  try {
    if (!mermaidPromise) mermaidPromise = import('mermaid').then((m) => { m.default.initialize({ startOnLoad: false, theme: 'neutral', securityLevel: 'strict' }); return m.default; });
    const mermaid = await mermaidPromise;
    const { svg } = await mermaid.render(`mmd-${Math.random().toString(36).slice(2)}`, code);
    el.innerHTML = svg;
  } catch {
    el.innerHTML = `<pre class="v2-mermaid-src">${escapeHtml(code)}</pre>`;
  }
}
