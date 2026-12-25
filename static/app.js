/* The page: reads the inputs, asks engine.js for the plan and draws it. No formulas here. */
(function () {
'use strict';
const { fmt: fmtN, parseValue, model: MODEL } = PlannedStop;

// ── State ────────────────────────────────────────────────────────
let nextKey = 1;
const withKey = s => ({ ...s, key: nextKey++ });
let skus = [
  { id:'1', name:'Product A (Standard)',   daily_demand:500,  current_stock:3500, shelf_life_days:180, demand_multiplier:1.0, alt_supply:0,    abc_class:'A' },
  { id:'2', name:'Product B (Short life)', daily_demand:200,  current_stock:1200, shelf_life_days:60,  demand_multiplier:1.2, alt_supply:0,    abc_class:'B' },
  { id:'3', name:'Product C (Co-packer)',  daily_demand:1000, current_stock:5000, shelf_life_days:365, demand_multiplier:1.0, alt_supply:2000, abc_class:'A' },
  { id:'4', name:'Product D (Fast mover)', daily_demand:800,  current_stock:4000, shelf_life_days:90,  demand_multiplier:1.0, alt_supply:0,    abc_class:'A' },
  { id:'5', name:'Product E (Slow mover)', daily_demand:50,   current_stock:800,  shelf_life_days:365, demand_multiplier:1.0, alt_supply:0,    abc_class:'C' },
].map(withKey);
const params = PlannedStop.defaultParams();
let plan = null;        // the latest explanation, see engine.js
let whyKey = null;      // the product picked in "Show the working"

const SKU = Object.fromEntries(MODEL.skus.map(f => [f.name, f]));
const STATUS = { OK:'Ready to build', TIGHT:'Tight', INFEASIBLE:'Infeasible', COVERED:'Covered' };
const WORST_FIRST = ['INFEASIBLE','TIGHT','OK','COVERED'];

// ── Helpers ──────────────────────────────────────────────────────
const $ = id => document.getElementById(id);
const fmt = n => fmtN(n, 0);
const signed = n => (n > 0 ? '+' : '') + fmt(n);
const plural = (n, word) => `${fmt(n)} ${word}${n === 1 ? '' : 's'}`;
const esc = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const step = (e, key) => e.steps.find(s => s.key === key).value;
const pill = status => `<span class="pill ${status}">${STATUS[status]}</span>`;
const date = (iso, year) => new Date(iso + 'T00:00:00Z')
  .toLocaleDateString('en-GB', { day:'numeric', month:'long', ...(year && { year:'numeric' }), timeZone:'UTC' });

// Reads an input. An unusable value turns the field red and the last good value stays in use.
function readInput(el, field) {
  try {
    const blank = el.value.trim() === '';
    if (blank && field.required) throw Error(`${field.label} is required`);
    const value = blank && field.type === 'date' ? null : parseValue(field, el.value);
    el.classList.remove('invalid'); el.removeAttribute('aria-invalid'); el.title = '';
    return { value };
  } catch (e) {
    el.classList.add('invalid'); el.setAttribute('aria-invalid', 'true'); el.title = e.message;
    return null;
  }
}

// ── Drawing ──────────────────────────────────────────────────────
// The product table is drawn only when rows come or go, so typing never loses its place.
function render() {
  const t = performance.now();
  plan = PlannedStop.explainPlan(skus, params);
  const ms = performance.now() - t;
  const rows = skus.map((s, i) => {
    const e = plan.skus[i];
    return { s, e, status: e.status, units: step(e, 'prebuild_needed') };
  });
  const total = rows.reduce((a, r) => a + r.units, 0);
  const cap = {
    total,
    none: params.line_capacity_per_day === 0 && total > 0,
    room: step(plan, 'window_capacity_units'), gap: step(plan, 'capacity_gap_units'),
    needed: step(plan, 'production_days_required'), available: step(plan, 'production_days_available'),
    pct: step(plan, 'capacity_utilisation_pct'),
  };
  $('runInfo').textContent = `${plural(skus.length, 'product')} analysed in ${ms.toFixed(1)} ms with model ${plan.model_version}`;
  $('skuCount').textContent = plural(skus.length, 'product');
  $('planNotes').hidden = !plan.warnings.length;
  $('planNotes').innerHTML = plan.warnings.map(w => esc(w.message)).join('<br>');
  drawAnswer(rows, cap);
  drawCapacity(rows, cap);
  drawDates();
  drawResults(rows);
  drawWorking(rows);
  drawActions(rows, cap);
}

function drawAnswer(rows, cap) {
  const c = plan.calendar;
  const line = cap.total === 0 ? ['Nothing to build,', 'your stock covers the stop.']
    : cap.gap > 0 ? [`You need ${fmt(cap.total)} units,`, `the line can add ${fmt(cap.room)}.`]
    : [`Build ${fmt(cap.total)} units`, c.ramp_down_start ? `before ${date(c.ramp_down_start)}.` : 'before ramp-down starts.'];
  $('headline').innerHTML = `${esc(line[0])} <em>${esc(line[1])}</em>`;

  const days = step(plan.skus[0], 'effective_stop_days');
  const stuck = rows.filter(r => r.status === 'INFEASIBLE').length;
  $('lede').textContent = `The line stops for ${plural(params.stop_days, 'day')}${c.stop_start ? ` from ${date(c.stop_start, true)}` : ''}. `
    + (days > params.stop_days ? `With ramp-down and ramp-up, customers need ${days} days of stock` : `Customers need ${plural(days, 'day')} of stock`)
    + (params.safety_stock_days ? `, plus ${plural(params.safety_stock_days, 'day')} of safety stock.` : '.')
    + (stuck ? ` ${plural(stuck, 'product')} in that total cannot be built across the full window because of shelf life.` : '');

  $('counts').innerHTML = WORST_FIRST.slice().reverse().map(st => [st, rows.filter(r => r.status === st).length])
    .filter(([, n]) => n).map(([st, n]) => `<li class="pill ${st}">${n} ${STATUS[st].toLowerCase()}</li>`).join('');
}

function drawCapacity(rows, cap) {
  const over = cap.none || cap.pct > 100;
  $('ringUsed').setAttribute('stroke-dasharray', `${cap.none ? 100 : Math.min(cap.pct, 100)} 100`);
  $('ringUsed').classList.toggle('over', over);
  $('ringUsed').style.visibility = cap.total ? '' : 'hidden';
  $('ringPct').textContent = cap.none ? 'None' : `${fmt(cap.pct)}%`;
  $('ringText').textContent = cap.none ? 'to spare' : 'used';

  const build = rows.filter(r => r.units > 0).sort((a, b) => b.units - a.units);
  $('tops').innerHTML = build.slice(0, 5).map(r => `
    <li><button data-why="${r.s.key}" class="${r.status}" title="See the working">
      <i></i><span class="name">${esc(r.s.name)}</span>
      <span class="meter" style="--w:${r.units / build[0].units * 100}%"></span><b>${fmt(r.units)}</b>
    </button></li>`).join('');
  $('topsMore').textContent = build.length > 5 ? `and ${build.length - 5} more in the results` : '';

  $('daysNeeded').textContent = cap.none ? 'No capacity' : fmtN(cap.needed, 1);
  $('daysText').textContent = `${fmtN(cap.available, 1)} available`;
  const risk = rows.filter(r => r.status === 'INFEASIBLE' || r.status === 'TIGHT').length;
  $('risk').textContent = risk;
  $('riskText').textContent = `of ${plural(rows.length, 'product')}`;
}

function drawDates() {
  const c = plan.calendar, weeks = plural(params.prebuild_weeks, 'week');
  const phases = [
    ['Pre-build starts', c.prebuild_start, weeks], ['Ramp-down starts', c.ramp_down_start, plural(params.ramp_down_days, 'day')],
    ['Stop starts', c.stop_start, plural(params.stop_days, 'day')], ['Restart', c.restart, plural(params.ramp_up_days, 'day')],
    ['Full output', c.full_output, ''],
  ];
  const noDate = ['Pre-build', 'Ramp-down', 'Stop', 'Ramp-up', 'Full output'];
  $('dates').innerHTML = phases.map(([label, day, lasts], i) => c.stop_start
    ? `<li><b>${date(day)}</b><span class="small quiet">${label}</span></li>`
    : `<li><b>${lasts || 'Then'}</b><span class="small quiet">${noDate[i]}</span></li>`).join('');
  $('span').innerHTML = [[params.prebuild_weeks * 7, ''], [params.ramp_down_days, 'slow'], [params.stop_days, 'stop'], [params.ramp_up_days, 'slow']]
    .filter(([d]) => d > 0).map(([d, cls]) => `<i class="${cls}" style="flex:${d}"></i>`).join('');
}

function drawFields() {
  const order = ['stop_start_date','stop_days','ramp_down_days','ramp_up_days','prebuild_weeks','prod_days_per_week',
                 'line_capacity_per_day','safety_stock_days','downstream_buffer_days','tight_margin_days'];
  $('fields').innerHTML = order.map(name => {
    const f = MODEL.params.find(p => p.name === name);
    const unit = f.unit && f.unit !== 'date' && !f.label.toLowerCase().includes('days') ? ` (${f.unit.split('/')[0]})` : '';
    const hint = f.description.split('. ')[0].replace(/\.$/, '').replace(' (YYYY-MM-DD)', '');
    return `<div><label for="${name}">${f.label}${unit}</label>
      <input id="${name}" data-param type="${f.type === 'date' ? 'date' : 'number'}" ${f.minimum !== null ? `min="${f.minimum}"` : ''} aria-describedby="${name}-hint">
      <small id="${name}-hint">${hint}.</small></div>`;
  }).join('');
}

function drawTable() {
  const num = (s, name) => `<td><input type="number" step="any" value="${s[name]}" data-key="${s.key}" data-field="${name}" aria-label="${SKU[name].label}"></td>`;
  const text = (s, name, width) => `<td><input type="text" value="${esc(s[name])}" data-key="${s.key}" data-field="${name}" aria-label="${SKU[name].label}" style="min-width:${width}px"></td>`;
  $('skuBody').innerHTML = skus.map(s => `<tr>
    ${text(s, 'id', 88)}${text(s, 'name', 185)}
    ${['daily_demand','current_stock','shelf_life_days','demand_multiplier','alt_supply'].map(n => num(s, n)).join('')}
    <td><select data-key="${s.key}" data-field="abc_class" aria-label="ABC class" style="width:66px">
      ${SKU.abc_class.choices.map(c => `<option ${s.abc_class === c ? 'selected' : ''}>${c}</option>`).join('')}</select></td>
    <td><button class="link" data-remove="${s.key}" aria-label="Remove ${esc(s.name)}">Remove</button></td>
  </tr>`).join('');
}

function drawResults(rows) {
  const max = Math.max(...rows.map(r => r.units), 1);
  $('resBody').innerHTML = rows.map(({ s, e, status, units }) => {
    const margin = step(e, 'shelf_margin');
    return `<tr class="${status}">
      <td>${esc(s.name)}</td>
      <td class="n">${fmt(step(e, 'gross_requirement'))}</td>
      <td class="n">${fmt(step(e, 'supply_available'))}</td>
      <td class="n"><b>${fmt(units)}</b><span class="meter" style="--w:${units / max * 100}%"></span></td>
      <td class="n">${signed(margin)} days</td>
      <td>${pill(status)}</td>
      <td class="todo">${esc(e.action)}${e.warnings.map(w => ` <b>Check:</b> ${esc(w.message)}`).join('')}</td>
      <td><button class="link" data-why="${s.key}" aria-label="Show the working for ${esc(s.name)}">Why?</button></td>
    </tr>`;
  }).join('');
}

// ── The working ──────────────────────────────────────────────────
function showWhy(key, jump) {
  whyKey = Number(key);
  render();
  if (!jump) return;
  $('working').scrollIntoView();
  $('whySel').focus({ preventScroll: true });
}

function waterfall(e) {
  const net = step(e, 'prebuild_needed');
  let run = 0;
  const bars = e.drivers.map(d => { const from = run; run += d.units; return { ...d, lo: Math.min(from, run), hi: Math.max(from, run) }; });
  const lo = Math.min(0, ...bars.map(b => b.lo)), span = Math.max(...bars.map(b => b.hi), 1) - lo;
  const row = (label, a, b, cls, num, sum = '') => `<span class="${sum}">${label}</span>
    <span class="trk">${b > a ? `<i class="${cls}" style="left:${(a - lo) / span * 100}%;width:${(b - a) / span * 100}%"></i>` : ''}</span>
    <span class="n ${sum}">${num}</span>`;
  return `<div class="fall">${bars.map(b => row(b.label, b.lo, b.hi, b.key.endsWith('stock') || b.key === 'alt_supply' ? 'have' : '', signed(b.units))).join('')}
    ${row('Pre-build needed', 0, net, 'net', fmt(net), 'sum')}</div>`;
}

function drawWorking(rows) {
  if (!rows.some(r => r.s.key === whyKey))
    whyKey = [...rows].sort((a, b) => WORST_FIRST.indexOf(a.status) - WORST_FIRST.indexOf(b.status))[0].s.key;
  const { e } = rows.find(r => r.s.key === whyKey);
  $('whySel').innerHTML = rows.map(r => `<option value="${r.s.key}" ${r.s.key === whyKey ? 'selected' : ''}>${esc(r.s.name)}</option>`).join('');
  $('whyPill').innerHTML = pill(e.status);

  const levers = e.levers.map(l => l.text);
  if (e.earliest_production_date) levers.push(`Earliest safe production date: ${date(e.earliest_production_date, true)}.`);
  $('whyBody').innerHTML = `
    <p class="verdict">${esc(e.headline)}</p>
    ${e.warnings.map(w => `<p class="note">${esc(w.message)}</p>`).join('')}
    <div class="two">
      <div>
        <div class="block"><h3>Where the units come from</h3>${waterfall(e)}</div>
        <div class="block"><h3>Step by step</h3>
          ${e.steps.map(s => `<div class="step"><b>${s.label}</b><b>${fmtN(s.value)} ${s.unit}</b>
            <code>= ${esc(s.formula)}<br>= ${esc(s.substitution)}</code><span>${esc(s.why)}</span></div>`).join('')}
        </div>
      </div>
      <div>
        <div class="block"><h3>What would change it</h3><ul>${levers.map(t => `<li>${esc(t)}</li>`).join('')}</ul></div>
        <div class="block"><h3>Why this status</h3>
          ${e.decision.map(d => `<div class="rule ${d.outcome === 'yes' ? 'yes' : d.outcome === 'no' ? '' : 'skip'}">
            <span>${STATUS[d.status]}</span><code>${esc(d.substitution || d.test)}</code><span>${d.outcome}</span></div>`).join('')}
        </div>
        <div class="block"><h3>What if</h3>
          <table class="plain"><thead><tr><th>Change</th><th class="n">Pre-build</th><th class="n">Difference</th><th>Status</th></tr></thead><tbody>
          ${e.what_if.map(w => `<tr><td>${esc(w.label)}</td><td class="n">${fmt(w.prebuild_needed)}</td><td class="n">${signed(w.change)}</td><td>${STATUS[w.status]}</td></tr>`).join('')}
          </tbody></table>
        </div>
      </div>
    </div>`;
}

// ── What to do next ──────────────────────────────────────────────
function drawActions(rows, cap) {
  const by = st => rows.filter(r => r.status === st);
  const names = (list, extra) => list.map(r => `<strong>${esc(r.s.name)}</strong>${extra ? ` ${extra(r)}` : ''}`).join(', ');
  const [bad, tight, ok, covered] = WORST_FIRST.map(by);
  const acts = [];
  if (cap.none)
    acts.push(['INFEASIBLE', 'Find line capacity', `${fmt(cap.total)} units are needed but spare capacity is zero. Enter the extra units a day the line can make, or source the volume elsewhere.`]);
  else if (cap.gap > 0)
    acts.push(['INFEASIBLE', `Close a gap of ${fmt(cap.gap)} units`, `The plan needs ${fmtN(cap.needed, 1)} production days and ${fmtN(cap.available, 1)} are available. Start earlier, add overtime or weekend shifts, build A products first, or lower safety stock on slow movers.`]);
  if (bad.length)
    acts.push(['INFEASIBLE', `Decide on ${plural(bad.length, 'product')} with too little shelf life`, `${names(bad)}. Start production closer to the stop, source from a co-packer or sister plant, or agree a planned stockout with the commercial team and tell key accounts early.`]);
  if (tight.length)
    acts.push(['TIGHT', `Watch ${plural(tight.length, 'product')} with a tight shelf life`, `${names(tight, r => `(${fmt(step(r.e, 'shelf_margin'))} days to spare)`)}. Start production later in the window, enforce strict FIFO, and confirm the downstream buffer with your DC and retail teams.`]);
  if (ok.length)
    acts.push(['OK', `Schedule ${plural(ok.length, 'product')}`, `${names(ok, r => `(${fmt(r.units)} units)`)}. Spread the production orders across the pre-build window.`]);
  if (covered.length)
    acts.push(['COVERED', `Check stock weekly for ${plural(covered.length, 'covered product')}`, `${names(covered)}. The units on hand cover the stop and the safety stock.`]);
  $('acts').innerHTML = acts.map(([cls, title, text]) => `<li class="${cls}"><h3>${title}</h3><p>${text}</p></li>`).join('');
}

// ── Editing ──────────────────────────────────────────────────────
function redraw() { drawTable(); render(); }

function addSku() {
  const taken = new Set(skus.map(s => String(s.id)));
  let n = skus.length + 1;
  while (taken.has(String(n))) n++;
  skus.push(withKey({ id:String(n), name:`New product ${n}`, daily_demand:100, current_stock:700, shelf_life_days:180, demand_multiplier:1.0, alt_supply:0, abc_class:'B' }));
  redraw();
  const name = $('skuBody').lastElementChild.querySelector('[data-field=name]');
  name.focus(); name.select();
}

function setParams(values) {
  Object.assign(params, values);
  for (const f of MODEL.params) {
    $(f.name).value = params[f.name] ?? '';
    $(f.name).classList.remove('invalid');
  }
}

async function loadFiles(files) {
  const done = [], problems = [];
  for (const file of files) {
    const got = PlannedStop.readTemplate(await file.text());
    if (got.kind === 'skus' && got.skus.length) {
      skus = got.skus.map(withKey); whyKey = null;
      done.push(`${plural(got.skus.length, 'product')} loaded from ${file.name}.`);
    } else if (got.kind === 'params') {
      setParams(got.params);
      done.push(`Stop details loaded from ${file.name}.`);
    } else done.push(`Nothing was loaded from ${file.name}.`);
    problems.push(...got.issues);
  }
  const box = $('loadNotes');
  box.hidden = false;
  box.className = `note${problems.length ? '' : ' fine'}`;
  box.innerHTML = done.map(esc).join(' ') + (problems.length ? `<ul>${problems.map(p => `<li>${esc(p)}</li>`).join('')}</ul>` : '');
  redraw();
  $('products').scrollIntoView();
}

// ── Exports ──────────────────────────────────────────────────────
function save(name, type, text) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function exportCsv() {
  const cell = v => /[",\n\r]/.test(v) ? `"${String(v).replace(/"/g, '""')}"` : v;
  const keys = plan.skus[0].steps.map(s => s.key);
  const rows = [['id','name','abc_class','status', ...keys, 'earliest_production_date','action','warnings'],
    ...plan.skus.map(e => [e.sku_id, e.sku_name, e.abc_class, e.status, ...e.steps.map(s => s.value),
      e.earliest_production_date || '', e.action, e.warnings.map(w => w.code).join(' ')])];
  // The leading mark makes Excel read accents correctly.
  save('planned_stop_results.csv', 'text/csv', '\ufeff' + rows.map(r => r.map(cell).join(',')).join('\r\n'));
}
function exportJson() {
  const input = { params, skus: skus.map(({ key, ...s }) => s) };
  save('planned_stop_working.json', 'application/json', JSON.stringify({ created_at: new Date().toISOString(), input, explanation: plan }, null, 2));
}

// ── Events ───────────────────────────────────────────────────────
const DO = { load: () => $('file').click(), add: addSku, csv: exportCsv, json: exportJson,
             working: () => $('working').scrollIntoView() };
document.addEventListener('click', e => {
  const el = e.target.closest('button');
  if (!el) return;
  if (el.dataset.do) DO[el.dataset.do]();
  else if (el.dataset.why) showWhy(el.dataset.why, true);
  else if (el.dataset.remove && skus.length > 1) {
    skus = skus.filter(s => s.key !== Number(el.dataset.remove));
    redraw();
  }
});
document.addEventListener('input', e => {
  const el = e.target, param = 'param' in el.dataset;
  if (!param && !el.dataset.field) return;
  const got = readInput(el, param ? MODEL.params.find(f => f.name === el.id) : SKU[el.dataset.field]);
  if (!got) return;
  if (param) params[el.id] = got.value;
  else skus.find(s => s.key === Number(el.dataset.key))[el.dataset.field] = got.value;
  render();
});
$('whySel').addEventListener('change', e => showWhy(e.target.value));
$('file').addEventListener('change', async e => { await loadFiles([...e.target.files]); e.target.value = ''; });

// ── Start ────────────────────────────────────────────────────────
drawFields();
const start = new Date();
start.setDate(start.getDate() + 60);        // leaves room for the default pre-build window
const pad = n => String(n).padStart(2, '0');
setParams({ stop_start_date: `${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())}` });
$('assumptions').innerHTML = MODEL.assumptions.map(a => `<li>${esc(a)}</li>`).join('');
redraw();
})();
