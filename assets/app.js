/* Aave V4 on Avalanche. No framework; uPlot for charts. Chart definitions live in charts.js. All dates are UTC days. */
(function () {
  'use strict';
  const D = {}, CHARTS = window.CHARTS, charts = new Map(), S = { range: 0 };
  const Q = new URLSearchParams(location.search), EAGER = Q.get('render') === 'all';
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const DAY = 86400, SCAN = 'https://snowtrace.io/';

  // ------------------------------------------------------------------ formatting
  const cmp = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 2 });
  const int = new Intl.NumberFormat('en', { maximumFractionDigits: 0 });
  const num = v => {
    const a = Math.abs(v);
    return a === 0 ? '0' : a < 1 ? String(+v.toPrecision(2)) : a < 1000 ? String(Math.round(v * 100) / 100) : cmp.format(v);
  };
  function fmt(v, unit) {
    if (v == null || !isFinite(v)) return 'n/a';
    switch (unit) {
      case 'usd': return (v < 0 ? '-$' : '$') + num(Math.abs(v));
      case 'pct': return v.toFixed(2) + '%';
      case 'pp': return v.toFixed(2) + ' pp';
      case 'hf': return v.toFixed(4);
      case 'usde': return num(v) + ' USDe';
      case 'count': return Math.abs(v) < 10000 ? int.format(v) : cmp.format(v);
      default: return num(v);
    }
  }
  const axisFmt = (v, unit) => unit === 'pct' ? +v.toFixed(2) + '%' : unit === 'hf' ? v.toFixed(2) : unit === 'pp' ? String(+v.toFixed(2)) : unit === 'usde' ? num(v) : fmt(v, unit);
  const signed = (v, f) => (v > 0 ? '+' : v < 0 ? '-' : '') + f(Math.abs(v));
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const short = a => a.slice(0, 6) + '...' + a.slice(-4);
  const link = (a, kind = 'address') => `<a class="mono" href="${SCAN}${kind}/${esc(a)}" target="_blank" rel="noopener" title="${esc(a)}">${esc(short(a))}</a>`;
  const tsOf = d => Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10)) / 1000;
  const dOf = ts => new Date(ts * 1000).toISOString().slice(0, 10);
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const slot = c => typeof c === 'number' ? '--s' + c : '--' + c;
  const names = s => { const o = D.overview; return s.replace('{A}', o ? '(' + short(o.a) + ')' : '').replace('{B}', o ? '(' + short(o.b) + ')' : '').trim(); };
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const nice = d => `${MON[+d.slice(5, 7) - 1]} ${+d.slice(8, 10)}, ${d.slice(0, 4)}`;

  // ------------------------------------------------------------------ data
  const cache = {};
  function load(name) {
    if (!cache[name]) cache[name] = fetch('data/' + name + '.json', { cache: 'no-cache' }).then(r => {
      if (!r.ok) throw new Error(name + ': HTTP ' + r.status);
      return r.json();
    }).then(j => (D[name] = j));
    return cache[name];
  }
  function frame(id) {
    const c = CHARTS[id], r = charts.get(id), f = D[c.file];
    const block = c.select ? f[r.pick] : c.path ? f[c.path] : f;
    if (!block || !block.dates) throw new Error(`${c.file}.json has no data block for ${id}`);
    const view = c.views[r.view], col = k => { if (!(k in block)) throw new Error(`column '${k}' missing in ${c.file}.json`); return block[k]; };
    let i0 = S.range ? Math.max(0, block.dates.length - S.range) : 0;
    let ser = view.series.map(([k, label, color, kind]) => ({ label: names(label), color, kind, y: col(k).slice(i0) }));
    const x = block.dates.slice(i0);
    if (ser.length > 1) { const live = ser.filter(s => s.y.some(v => v)); if (live.length) ser = live; }
    const total = view.total ? { label: 'Total', y: col(view.total).slice(i0) } : null;
    let a = 0;
    while (a < x.length && ser.every(s => !s.y[a])) a++;
    if (a === x.length) return { x: [], ser, total, view };
    const cut = y => y.slice(a);
    ser.forEach(s => { s.y = cut(s.y); });
    if (total) total.y = cut(total.y);
    return { x: cut(x), ser, total, view };
  }

  // ------------------------------------------------------------------ charts
  function xVal(u, splits, ai, space, incr) {
    return splits.map(ts => { const d = new Date(ts * 1000), m = d.getUTCMonth(); return incr < 28 * DAY ? `${MON[m]} ${d.getUTCDate()}` : m === 0 ? String(d.getUTCFullYear()) : MON[m]; });
  }
  function overlay(c, events) {
    return { hooks: { draw: u => {
      const ctx = u.ctx, { top, height, left, width } = u.bbox, p = devicePixelRatio || 1;
      ctx.save(); ctx.strokeStyle = ctx.fillStyle = css('--muted'); ctx.lineWidth = 1.5 * p; ctx.setLineDash([6 * p, 4 * p]); ctx.font = `${11 * p}px system-ui,sans-serif`; ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
      if (c.ref) { const y = u.valToPos(c.ref[0], 'y', true); ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + width, y); ctx.stroke(); ctx.fillText(c.ref[1], left + 6 * p, y - 6 * p); }
      (events || []).forEach((e, i) => {
        const x = u.valToPos(tsOf(e.date), 'x', true); if (x < left || x > left + width) return;
        ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, top + height); ctx.stroke();
        const w = ctx.measureText(e.name).width; ctx.fillText(e.name, x - w - 6 * p > left ? x - w - 6 * p : x + 6 * p, top + (14 + 16 * i) * p);
      });
      ctx.restore();
    } } };
  }
  function tooltip(f, unit) {
    let el;
    return { hooks: {
      init: u => { el = document.createElement('div'); el.className = 'tip'; el.hidden = true; u.over.appendChild(el); u.over.addEventListener('mouseleave', () => { el.hidden = true; }); },
      setCursor: u => {
        const i = u.cursor.idx; if (i == null || u.cursor.left < 0) { el.hidden = true; return; }
        el.textContent = '';
        const add = (label, v, color) => {
          const row = document.createElement('div'), k = document.createElement('i'), b = document.createElement('b'), t = document.createElement('span');
          if (color) k.style.background = color; b.textContent = fmt(v, unit); t.textContent = label; row.append(k, b, t); el.append(row);
        };
        const h = document.createElement('div'); h.className = 'tip-d'; h.textContent = nice(f.x[i]) + ' UTC'; el.append(h);
        (f.view.type === 'stack' ? [...f.ser].reverse() : f.ser).forEach(s => add(s.label, s.y[i], css(slot(s.color))));
        if (f.total) add(f.total.label, f.total.y[i]);
        el.hidden = false;
        const w = el.offsetWidth, W = u.over.clientWidth, x = u.cursor.left;
        el.style.left = Math.max(0, x + 14 + w > W ? x - w - 14 : x + 14) + 'px'; el.style.top = '4px';
      },
    } };
  }
  const height = c => (c.tall ? 60 : 0) + (window.innerWidth < 560 ? 210 : 240);
  function render(id) {
    const r = charts.get(id), c = CHARTS[id]; if (!r) return;
    if (r.u) { r.u.destroy(); r.u = null; }
    const f = frame(id), box = r.plot; box.textContent = '';
    if (!f.x.length) { box.innerHTML = '<p class="note nodata">No data in this range.</p>'; r.legend.textContent = r.latest.textContent = ''; return; }
    const xs = f.x.map(tsOf), n = xs.length, stacked = f.view.type === 'stack', bar = f.view.type === 'bar', step = uPlot.paths.stepped({ align: 1 });
    const muted = css('--muted'), grid = css('--grid');
    const series = [{}], data = [xs], bands = [];
    if (stacked) {
      const acc = new Array(n).fill(0), cum = f.ser.map(s => s.y.map((v, i) => (acc[i] += v || 0)));
      for (let i = f.ser.length - 1; i >= 0; i--) {              // top layer first; each fill stops at the layer below it
        const col = css(slot(f.ser[i].color));
        series.push({ stroke: col, width: 1, fill: col + 'b3', points: { show: false } }); data.push(cum[i]);
        if (i > 0) bands.push({ series: [series.length - 1, series.length] });
      }
    } else f.ser.forEach(s => {
      const col = css(slot(s.color));
      series.push(bar ? { stroke: col, fill: col, width: 0, paths: uPlot.paths.bars({ size: [0.7, 24], radius: 0.2 }), points: { show: false } }
        : { stroke: col, width: 2, paths: s.kind === 'step' ? step : undefined, fill: f.ser.length === 1 && !c.ref ? col + '1f' : undefined, points: { show: n < 3 }, spanGaps: false });
      data.push(s.y);
    });
    r.u = new uPlot({
      width: box.clientWidth || 600, height: height(c), tzDate: ts => uPlot.tzDate(new Date(ts * 1000), 'Etc/UTC'), series, bands, legend: { show: false },
      cursor: { drag: { x: false, y: false }, points: { size: 8, show: stacked ? false : undefined }, y: false },
      scales: { x: { time: true }, y: { range: (u, mn, mx) => c.ref ? [Math.min(c.ref[0], mn) - (mx - c.ref[0]) * 0.1, mx + (mx - c.ref[0]) * 0.1] : [0, c.max ? Math.min(c.max, mx * 1.08 || 1) : mx * 1.06 || 1] } },
      axes: [{ stroke: muted, grid: { show: false }, ticks: { stroke: grid }, size: 32, values: xVal },
        { stroke: muted, grid: { stroke: grid, width: 1 }, ticks: { show: false }, size: 58, values: (u, v) => v.map(y => y == null ? '' : axisFmt(y, c.unit)) }],
      plugins: [overlay(c, c.events ? D[c.file].events : null), tooltip(f, c.unit)],
    }, data, box);
    const last = n - 1, head = f.total || f.ser[0];
    r.latest.innerHTML = `<b>${esc(fmt(head.y[last], c.unit))}</b><span>${esc(head.label)}, ${nice(f.x[last])}</span>`;
    r.legend.textContent = '';
    if (f.ser.length > 1) (stacked ? [...f.ser].reverse() : f.ser).forEach(s => {
      const li = document.createElement('li'), k = document.createElement('i'); k.style.background = css(slot(s.color)); if (!stacked) k.className = 'ln';
      const v = document.createElement('b'); v.textContent = fmt(s.y[last], c.unit); li.append(k, s.label + ' ', v); r.legend.append(li);
    });
    box.setAttribute('aria-label', `${c.title}. ${f.x[0]} to ${f.x[last]}. Latest: ` + [...f.ser, ...(f.total ? [f.total] : [])].map(s => `${s.label} ${fmt(s.y[last], c.unit)}`).join(', '));
    if (r.table.open) dataTable(id);
  }
  function rowsOf(f) { return { head: ['Date (UTC)', ...f.ser.map(s => s.label), ...(f.total ? ['Total'] : [])], rows: f.x.map((d, i) => [d, ...f.ser.map(s => s.y[i]), ...(f.total ? [f.total.y[i]] : [])]) }; }
  function dataTable(id) {
    const r = charts.get(id), t = rowsOf(frame(id));
    r.table.querySelector('div').innerHTML = table('', t.head, t.rows.reverse().slice(0, 31).map(x => x.map((v, i) => i ? esc(fmt(v, CHARTS[id].unit)) : v))) + (t.rows.length > 31 ? '<p class="note">Latest 31 days. The CSV has every day in the selected range.</p>' : '');
  }
  function csv(id) {
    const t = rowsOf(frame(id)), a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([[t.head.map(h => h.replace(/,/g, '')), ...t.rows].map(r => r.map(v => v == null ? '' : v).join(',')).join('\n')], { type: 'text/csv' }));
    a.download = `aave-v4-avalanche-${id}${CHARTS[id].select ? '-' + charts.get(id).pick : ''}.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  const UNIT = { usd: 'USD', pct: 'percent', pp: 'percentage points', hf: 'health factor', usde: 'USDe tokens', count: 'addresses', token: 'tokens' };
  function card(id) {
    const c = CHARTS[id], el = document.createElement('article');
    el.className = 'card' + (c.wide ? ' wide' : ''); el.id = 'c-' + id;
    const seg = c.views.length > 1 ? `<div class="seg seg-sm" role="radiogroup" aria-label="${esc(c.title)}: view">${c.views.map((v, i) => `<button type="button" role="radio" data-m="${i}" aria-checked="${!i}">${esc(v.id)}</button>`).join('')}</div>` : '';
    const sel = c.select ? `<label class="pick">${esc(c.select)} <select></select></label>` : '';
    el.innerHTML = `<div class="card-head"><div><h3>${esc(c.title)}</h3><div class="unit">${UNIT[c.unit]}, daily</div></div>${seg}${sel}</div><div class="latest"></div>
      <div class="plot" role="img" aria-label="${esc(c.title)}" style="min-height:${height(c)}px"><div class="skel"></div></div><ul class="legend"></ul>
      <div class="tools"><details class="m"><summary>Method</summary><p><b>Definition.</b> ${esc(c.def)}</p><p><b>Source.</b> ${esc(c.src)}</p>${c.note ? `<p><b>Notes.</b> ${esc(c.note)}</p>` : ''}</details>
      <details class="t"><summary>Table</summary><div class="scroll"></div></details><button class="csv" type="button">CSV</button></div>`;
    const r = { card: el, plot: $('.plot', el), latest: $('.latest', el), legend: $('.legend', el), table: $('.t', el), view: 0, pick: null };
    $('.csv', el).addEventListener('click', () => csv(id));
    r.table.addEventListener('toggle', () => { if (r.table.open && D[c.file]) dataTable(id); });
    $$('[data-m]', el).forEach(b => b.addEventListener('click', () => { r.view = +b.dataset.m; $$('[data-m]', el).forEach(x => x.setAttribute('aria-checked', String(x === b))); draw(id); }));
    if (c.select) $('select', el).addEventListener('change', e => { r.pick = e.target.value; draw(id); });
    charts.set(id, r);
    return el;
  }
  function fail(id, e) {
    console.error('chart ' + id + ':', e);
    const r = charts.get(id); if (r.u) { try { r.u.destroy(); } catch (_) { /* ignore */ } r.u = null; }
    r.plot.innerHTML = '<p class="err chart-error">This chart could not be drawn. The other charts are not affected.</p>';
  }
  function draw(id) { try { render(id); } catch (e) { fail(id, e); } }
  const queue = []; let pumping = false;
  function pump() { if (!queue.length) { pumping = false; return; } pumping = true; draw(queue.shift()); if (window.requestIdleCallback) requestIdleCallback(pump, { timeout: 120 }); else setTimeout(pump, 16); }
  function enqueue(id) { if (!queue.includes(id)) queue.push(id); if (!pumping) pump(); }
  const seen = id => { charts.get(id).seen = true; enqueue(id); };
  const io = 'IntersectionObserver' in window ? new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { io.unobserve(e.target); seen(e.target.id.slice(2)); } }), { rootMargin: '250px 0px' }) : null;
  const renderAll = () => { for (const [id, r] of charts) if (r.seen) enqueue(id); };

  // ------------------------------------------------------------------ tables and blocks
  function table(caption, head, rows, note) {
    return `<table>${caption ? `<caption>${caption}</caption>` : ''}<thead><tr>${head.map(h => `<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>${note ? `<p class="note">${note}</p>` : ''}`;
  }
  const box = (id, html) => { $('#' + id).innerHTML = `<div class="card"><div class="scroll">${html}</div></div>`; };
  const meter = p => p == null ? '' : `<span class="meter ${p >= 95 ? 'hi' : p >= 80 ? 'mid' : ''}" aria-hidden="true"><i style="width:${Math.min(100, p)}%"></i></span>`;
  const tok = v => v == null ? 'none' : num(v);
  const GROUPS = [['a', 'Largest borrower', '--s1'], ['b', 'Next largest supplier', '--s2'], ['protocol', 'Protocol contracts', '--s3'], ['rest', 'Everyone else', '--s6']];

  function overview() {
    const o = D.overview, m = D.meta;
    $('#through').textContent = m.last_complete_day; $('#through').dateTime = m.last_complete_day;
    $('#updated').textContent = m.generated_at.replace('T', ' ').replace('Z', '');
    $('#verdict').textContent = o.verdict; $('#sentence').textContent = o.sentence;
    const bar = (label, g, total) => {
      const parts = GROUPS.filter(([k]) => g[k] > 0);
      return `<div class="whole"><div class="whole-h"><span>${label}</span><b>${fmt(total, 'usd')}</b></div><div class="segbar" role="img" aria-label="${label} ${fmt(total, 'usd')}: ${parts.map(([k, n]) => `${n} ${(g[k] / total * 100).toFixed(1)}%`).join(', ')}">` +
        parts.map(([k, n, c]) => { const p = g[k] / total * 100; return `<span style="flex:${p} 1 0;background:var(${c})" title="${n}: ${fmt(g[k], 'usd')}, ${p.toFixed(1)}%">${p >= 9 ? p.toFixed(0) + '%' : ''}</span>`; }).join('') + '</div></div>';
    };
    $('#now').innerHTML = bar('Deposits now', o.now.dep, o.now.dep.total) + bar('Debt now', o.now.debt, o.now.debt.total) +
      `<ul class="legend">${GROUPS.map(([k, n, c]) => `<li><i style="background:var(${c})"></i>${n}${k === 'a' ? ' ' + link(o.a) : k === 'b' ? ' ' + link(o.b) : ''}</li>`).join('')}</ul>`;
    const cell = v => v == null ? '' : `<span class="${v > 0 ? 'up' : v < 0 ? 'down' : ''}">${signed(v, x => fmt(x, 'usd'))}</span>`;
    $('#drivers').innerHTML = `<div class="scroll">${table('What changed deposits', ['', ...o.changes.map(c => c.days ? `${c.days} days` : 'Since launch')],
      [...GROUPS.map(([k, n]) => [n, ...o.changes.map(c => cell(c.dep[k]))]), ['<b>All deposits</b>', ...o.changes.map(c => cell(c.dep.total))]])}</div>`;
    const K = o.kpis, tiles = [['Deposits', 'deposits', 'usd'], ['Borrows', 'borrows', 'usd'], ['Utilization', 'utilization', 'pct'], ['Available liquidity', 'liquidity', 'usd'], ['Active positions', 'active', 'count'],
      ["Largest wallet's share of deposits", 'largest_deposit_share', 'pct'], ["Largest wallet's share of debt", 'largest_debt_share', 'pct'], ['USDe on Avalanche held in Aave V4', 'usde_share', 'pct']];
    const ch = (v, pts, n) => v == null ? `<span>${n}D n/a</span>` : `<span>${n}D <b>${signed(v, x => x.toFixed(1) + (pts ? ' pp' : '%'))}</b></span>`;
    $('#kpis').innerHTML = tiles.map(([t, k, u]) => `<div class="kpi"><h2>${t}</h2><div class="v">${fmt(K[k].value, u)}</div><div class="sub">${ch(K[k].d7, K[k].points, 7)}${ch(K[k].d30, K[k].points, 30)}</div></div>`).join('');
    $('#findings').innerHTML = o.findings.map(f => `<li><b>${esc(f.title)}</b><p>${esc(f.text)}</p></li>`).join('');
  }
  const BLOCKS = {
    concentration() {
      const p = D.positions, mix = m => m.map(([a, v]) => `${esc(a)} ${fmt(v, 'usd')}`).join('<br>') || '';
      const tag = r => r.kind === 'protocol' ? `<span class="tag">Protocol: ${esc(r.name)}</span>` : (r.kind === 'contract' ? '<span class="tag">Contract</span>' : 'Wallet') + (r.role ? `<br><span class="note">${esc(r.role)}</span>` : '');
      box('t-positions', table(`Largest positions, end of ${p.as_of}`, ['Address', 'Type', 'Supplied', 'Share', 'What', 'Borrowed', 'Share', 'What', 'Health factor', 'First seen'],
        p.top.map(r => [link(r.address), tag(r), fmt(r.supplied, 'usd'), r.supplied_pct.toFixed(2) + '%', mix(r.supplied_mix), r.debt ? fmt(r.debt, 'usd') : '', r.debt ? r.debt_pct.toFixed(2) + '%' : '', mix(r.debt_mix), r.hf == null ? '' : r.hf.toFixed(4), r.since || '']),
        'Ranked by the larger of supplied and borrowed value. Owners are not known and no claim is made about them. Protocol contracts are labelled only where a public source lists them. With positions in several spokes, the lowest health factor is shown.'));
      box('t-reserves', table(`Concentration by asset and spoke, end of ${p.as_of}`, ['Asset', 'Spoke', 'Side', 'Total', 'Addresses', 'Top 1', 'Top 5', 'Top 10'],
        p.reserves.map(r => [esc(r.asset), esc(r.spoke), r.side === 'supply' ? 'Supplied' : 'Borrowed', fmt(r.usd, 'usd'), int.format(r.holders), ...[r.top1, r.top5, r.top10].map(v => v.toFixed(1) + '%')]), 'Reserves with at least $100K. Addresses with at least $1.'));
    },
    caps() {
      const c = D.caps, use = (u, cap, p) => cap === 0 ? 'closed' : `${tok(u)} of ${cap == null ? 'no cap' : tok(cap)}`;
      box('t-caps', table(`Use against caps, end of ${c.as_of}, in tokens`, ['Asset', 'Spoke', 'Supplied and cap', 'Used', '', 'Borrowed and cap', 'Used', ''],
        c.table.map(r => [esc(r.asset), esc(r.spoke) + (r.halted ? ' <span class="tag">halted</span>' : r.active ? '' : ' <span class="tag">inactive</span>'), use(r.added, r.add_cap), r.add_pct == null ? '' : r.add_pct.toFixed(1) + '%', meter(r.add_pct), use(r.drawn, r.draw_cap), r.draw_pct == null ? '' : r.draw_pct.toFixed(1) + '%', meter(r.draw_pct)]),
        'Closed means the cap is 0. Caps are set in whole tokens per asset and spoke.'));
      const f = ([a, b]) => a === b ? `<span class="note">${tok(b)}</span>` : `${tok(a)} to <b>${tok(b)}</b>`;
      box('t-changes', table(`Latest cap changes (${c.changes.length} of ${c.n_changes})`, ['Time (UTC)', 'Asset', 'Spoke', 'Supply cap', 'Borrow cap', 'Transaction'],
        c.changes.map(r => [r.time, esc(r.asset), esc(r.spoke), f(r.add), f(r.draw), link(r.tx, 'tx')]), 'From UpdateSpokeConfig events on the Core Hub. First-time settings are not listed.'));
    },
    risk() {
      const r = D.risk, max = Math.max(...r.bands.map(b => b.debt), 1), T = r.debt_total;
      box('t-bands', table(`Debt by health factor, end of ${r.as_of}`, ['Health factor', 'Debt', 'Share', 'Accounts', ''], r.bands.map(b => [b.label, fmt(b.debt, 'usd'), (b.debt / T * 100).toFixed(1) + '%', int.format(b.accounts), `<span class="meter wide-m" aria-hidden="true"><i style="width:${b.debt / max * 100}%"></i></span>`]), 'Accounts with at least $1 of debt. A low health factor describes a position today. It does not mean a liquidation is coming.'));
      const s = r.stress, c = (k, i) => { const x = s[k][i]; return `${fmt(x.debt, 'usd')}<br><span class="note">${x.accounts} account${x.accounts === 1 ? '' : 's'}${x.largest ? ', incl. largest' : ''}</span>`; };
      box('t-stress', table(`Debt that would become liquidatable, end of ${r.as_of}`, ['Price fall', 'Crypto feeds fall (live oracle setup)', 'USDe falls on its own (hypothetical)', 'sAVAX falls against AVAX (hypothetical)'], s.crypto.map((x, i) => [x.shock + '%', c('crypto', i), c('usde', i), c('savax', i)])));
      $('#oracle').innerHTML = (r.oracle_shared
        ? `<b>Oracle assumption.</b> Aave V4 reads USDe and USDT from the same price source (${link(r.usde_source)}, a capped USDT/USD feed). USDe collateral and USDT debt therefore move together, and a lower USDe price on the market does not change these health factors.`
        : `<b>Oracle assumption.</b> USDe and USDT now use different price sources in Aave V4 (USDe: ${link(r.usde_source)}), so a fall in the USDe feed changes these health factors directly.`)
        + (r.usde_drop_to_one == null ? '' : ` If USDe had its own price and fell ${r.usde_drop_to_one.toFixed(2)}% with everything else unchanged, the largest borrower's health factor would reach 1.`)
        + ' The first column lowers WAVAX, sAVAX, BTC.b and WETH.e together, both as collateral and as debt. The third lowers sAVAX alone, although today it follows the AVAX feed. Each row assumes no one adds collateral or repays.';
      box('t-liquidity', table(`Liquidity left by asset, end of ${r.as_of}`, ['Asset', 'Available (tokens)', 'Available (USD)', 'Share of deposits', ''], r.liquidity.map(x => [esc(x.asset), num(x.tokens), fmt(x.usd, 'usd'), x.pct == null ? '' : x.pct.toFixed(1) + '%', `<span class="meter" aria-hidden="true"><i style="width:${x.pct || 0}%"></i></span>`]), 'What can be withdrawn or borrowed right away. Caps can lower what can be borrowed.'));
    },
    rates() {
      const p = v => v == null ? '' : v.toFixed(2) + '%', q = (v, s) => v ? s + v.toFixed(2) + ' pp' : '';
      box('t-rates', table(`Rates, end of ${D.meta.last_complete_day}`, ['Asset', 'Supply APY', 'Supply incentive', 'Borrow APY', 'Borrow incentive', 'Utilization'], D.rates.now.map(r => [esc(r.asset), p(r.supply), q(r.supply_inc, '+'), p(r.borrow), q(r.borrow_inc, '-'), p(r.util)]), 'Base rates come from the contracts. Incentives come from the Aave API only and are shown apart from the base rate.'));
    },
  };

  // ------------------------------------------------------------------ health and checks
  function health(h) {
    const el = $('#health'), st = $('#stale');
    if (!h) { el.textContent = 'Status unknown'; return; }
    const age = (Date.now() / 1000 - tsOf(D.meta ? D.meta.last_complete_day : h.last_good_day || '1970-01-01')) / DAY;      // finished yesterday: between 1 and 2 days
    if (h.status !== 'ok') { el.className = 'pill bad'; el.textContent = 'Stale: last refresh failed'; }
    else if (age > 3) { el.className = 'pill bad'; el.textContent = 'Stale data'; }
    else { el.className = 'pill ok'; el.innerHTML = `${+h.passed} checks passed` + (h.warnings ? `<span class="more">, ${+h.warnings} note${h.warnings > 1 ? 's' : ''}</span>` : ''); }
    if (el.classList.contains('bad')) { st.hidden = false; st.textContent = `The latest refresh did not publish new data. This page shows the last data that passed every check${D.meta ? ', through ' + nice(D.meta.last_complete_day) : ''}.`; }
    el.title = `Checked ${h.checked_at}`;
  }
  function checks(v) {
    const d = c => c.max_diff_pct != null ? c.max_diff_pct.toFixed(3) + '%' : c.diff_pct != null ? c.diff_pct.toFixed(3) + '%' : '';
    box('checks', table(`Validation for ${v.last_complete_day}: ${v.summary.pass} passed, ${v.summary.warn} notes, ${v.summary.fail} failed`, ['Result', 'Check', 'Largest difference', 'Tolerance', 'Detail'],
      v.checks.map(c => [`<span class="st ${c.status}">${{ pass: 'Pass', warn: 'Note', fail: 'Fail' }[c.status]}</span>`, esc(c.name), d(c), c.tolerance_pct != null ? c.tolerance_pct + '%' : '', esc((c.detail || '').slice(0, 160))]),
      'A failed check blocks publishing. Notes are comparisons that are logged only. Full report: <a href="data/validation.json">data/validation.json</a>.'));
  }

  // ------------------------------------------------------------------ start
  function section(sec) {
    const grid = $('.grid', sec), ids = grid ? $$('[data-chart]', sec).map(h => h.dataset.chart) : [];
    $$('[data-chart]', sec).forEach(h => h.replaceWith(card(h.dataset.chart)));
    let started = false;
    const go = () => {
      if (started) return; started = true;
      Promise.all([...sec.dataset.files.split(','), 'overview', 'meta'].map(load)).then(() => {
        ids.forEach(id => {
          const c = CHARTS[id], r = charts.get(id);
          if (c.select) { const o = D[c.file].options, s = $('select', r.card); o.forEach(x => s.add(new Option(x.label, x.id))); r.pick = o[0].id; }
          if (io && !EAGER) io.observe(r.card); else seen(id);
        });
        if (BLOCKS[sec.id]) BLOCKS[sec.id]();
      }).catch(e => { console.error(e); sec.insertAdjacentHTML('beforeend', `<p class="err">Could not load data: ${esc(e.message)}</p>`); });
    };
    if ('IntersectionObserver' in window && !EAGER) { const o = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) { go(); o.disconnect(); } }, { rootMargin: '500px 0px' }); o.observe(sec); } else go();
  }
  function init() {
    if (Q.has('range')) S.range = Number(Q.get('range')) || 0;
    const g = $('#range'), sync = () => $$('button', g).forEach(b => { const on = +b.dataset.v === S.range; b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; });
    g.addEventListener('click', e => { const b = e.target.closest('button'); if (b) { S.range = +b.dataset.v; sync(); renderAll(); } });
    g.addEventListener('keydown', e => { if (!/^Arrow(Left|Right)$/.test(e.key)) return; const b = $$('button', g), i = b.indexOf(document.activeElement), n = b[(i + (e.key === 'ArrowRight' ? 1 : b.length - 1)) % b.length]; n.focus(); n.click(); });
    sync();
    const t = $('#theme'), cur = () => document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
    const label = () => t.setAttribute('aria-label', `Switch to ${cur() === 'dark' ? 'light' : 'dark'} theme`);
    t.addEventListener('click', () => { const v = cur() === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = v; try { localStorage.setItem('theme', v); } catch (e) { /* private mode */ } label(); renderAll(); });
    label();
    Promise.all([load('overview'), load('meta')]).then(overview).catch(e => { $('#sentence').textContent = 'Could not load data: ' + e.message; })
      .then(() => fetch('data/health.json', { cache: 'no-cache' })).then(r => r.ok ? r.json() : null).then(health).catch(() => health(null));
    $$('section.sec[data-files]').forEach(section);
    load('validation').then(checks).catch(e => { $('#checks').textContent = 'Could not load the validation report: ' + e.message; });
    // A link such as #risk: sections above it grow while they load, so hold the target in place until the reader moves.
    const goal = location.hash.length > 1 && document.getElementById(location.hash.slice(1));
    if (goal && 'ResizeObserver' in window) {
      const ro = new ResizeObserver(() => goal.scrollIntoView()), stop = () => ro.disconnect();
      ro.observe($('main')); ['wheel', 'touchstart', 'keydown', 'pointerdown'].forEach(e => window.addEventListener(e, stop, { once: true, passive: true })); setTimeout(stop, 8000);
    }
    let rt; window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => { for (const [id, r] of charts) if (r.u) r.u.setSize({ width: r.plot.clientWidth, height: height(CHARTS[id]) }); }, 150); });
    if ('IntersectionObserver' in window) {
      const nav = $$('.nav a'), so = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) nav.forEach(a => { if (a.getAttribute('href') === '#' + e.target.id) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current'); }); }), { rootMargin: '-40% 0px -55% 0px' });
      $$('main section[id]').forEach(s => so.observe(s));
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
