/*
  Browser version of planned_stop/engine.py and explain.py.

  It holds no formulas of its own. They come from model.js, which is generated
  from planned_stop/model.py, so both versions run the same expressions.
  tests/test_browser_engine.py checks that the two give the same explanation.
*/
globalThis.PlannedStop = (function () {
  'use strict';
  const M = globalThis.PLANNED_STOP_MODEL;

  // ── Evaluating the model ───────────────────────────────────────
  const compiled = new Map();
  const round6 = x => Math.round(x * 1e6) / 1e6;

  // Expressions come only from model.js. User data is passed in as values.
  function evaluate(expr, values) {
    if (!compiled.has(expr)) {
      const names = [...new Set(expr.match(/[a-z_][a-z_0-9]*/g) || [])].filter(n => n !== 'max');
      compiled.set(expr, [names, new Function('max', ...names, `return (${expr});`)]);
    }
    const [names, fn] = compiled.get(expr);
    const out = fn(Math.max, ...names.map(n => values[n]));
    return typeof out === 'number' ? round6(out) + 0 : out;
  }
  const holds = (conditions, values) => conditions.every(c => evaluate(c, values));

  function runSteps(steps, values) {
    for (const s of steps)
      values[s.key] = s.zero_if && values[s.zero_if] === 0 ? 0 : evaluate(s.expr, values);
    return values;
  }

  function evaluateSku(sku, params) {
    const v = runSteps(M.skuSteps, { ...params, ...sku });
    for (const [name, t] of Object.entries(M.textValues)) v[name] = evaluate(t.expr, v);
    v.status = M.statusRules.find(r => r.when === null || evaluate(r.when, v)).status;
    return v;
  }

  function evaluatePlan(skuValues, params) {
    const sum = list => round6(list.reduce((a, v) => a + v.prebuild_needed, 0));
    return runSteps(M.planSteps, {
      ...params,
      total_prebuild_units: sum(skuValues),
      infeasible_units: sum(skuValues.filter(v => v.status === 'INFEASIBLE')),
    });
  }

  // ── Dates (whole days, no time zone shifts) ────────────────────
  const toDate = iso => new Date(iso + 'T00:00:00Z');
  const addDays = (iso, n) => {
    const d = toDate(iso);
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  };
  function milestones(p) {
    if (!p.stop_start_date) return {};
    const rampDown = addDays(p.stop_start_date, -p.ramp_down_days);
    const restart = addDays(p.stop_start_date, p.stop_days);
    return {
      prebuild_start: addDays(rampDown, -7 * p.prebuild_weeks),
      ramp_down_start: rampDown,
      stop_start: p.stop_start_date,
      restart,
      full_output: addDays(restart, p.ramp_up_days),
    };
  }

  // ── Text ───────────────────────────────────────────────────────
  const UNITS = { total_prebuild_units: 'units', infeasible_units: 'units' };
  [...M.params, ...M.skus].forEach(f => { UNITS[f.name] = f.unit; });
  [...M.skuSteps, ...M.planSteps].forEach(s => { UNITS[s.key] = s.unit; });
  Object.entries(M.textValues).forEach(([k, t]) => { UNITS[k] = t.unit; });

  const formats = new Map();
  function fmt(value, decimals = 2) {
    if (!formats.has(decimals))
      formats.set(decimals, new Intl.NumberFormat('en-US', { maximumFractionDigits: decimals }));
    const text = formats.get(decimals).format(value);
    return text === '-0' ? '0' : text;
  }
  const isUnits = (unit, value) => (unit || '').startsWith('units') && Math.abs(value) >= 10;
  const fill = (template, values) =>
    template.replace(/\{(\w+)\}/g, (_, n) => fmt(values[n], isUnits(UNITS[n], values[n]) ? 0 : 1));
  const substitute = (expr, values) => expr.replace(/[a-z_][a-z_0-9]*/g, n => {
    if (!(n in values)) return n;
    const text = fmt(values[n], UNITS[n] === 'x' ? 4 : 2);
    return text.startsWith('-') ? `(${text})` : text;
  });
  const ruleFor = status => M.statusRules.find(r => r.status === status);

  // ── Explanations ───────────────────────────────────────────────
  const explainSteps = (steps, v) => steps.map(s => ({
    key: s.key, label: s.label, formula: s.expr,
    substitution: s.zero_if && v[s.zero_if] === 0 ? `${s.zero_if} is 0` : substitute(s.expr, v),
    value: v[s.key], unit: s.unit, why: s.why,
  }));
  const explainWarnings = (rules, v) =>
    rules.filter(w => holds(w.when, v)).map(w => ({ code: w.code, message: fill(w.text, v) }));

  function explainDecision(v) {
    let decided = false;
    return M.statusRules.map(r => {
      let outcome = 'not reached', substitution = '';
      if (!decided) {
        decided = r.when === null || evaluate(r.when, v);
        outcome = decided ? 'yes' : 'no';
        substitution = r.when ? substitute(r.when, v) : '';
      }
      return { status: r.status, test: r.when || 'none of the above', substitution, outcome, meaning: r.meaning };
    });
  }

  function explainLevers(v) {
    return M.levers.filter(l => l.statuses.includes(v.status) && holds(l.when, v)).map(l => {
      const value = evaluate(l.expr, v);
      const shown = fmt(value, l.unit === 'units' && Math.abs(value) >= 10 ? 0 : 1);
      return { key: l.key, value, unit: l.unit, text: l.text.replace('{value}', shown) };
    });
  }

  function whatIf(sku, params, v) {
    const minimum = {};
    [...M.params, ...M.skus].forEach(f => { minimum[f.name] = f.minimum; });
    const out = [];
    for (const c of M.whatIf) {
      const changed = c.op === 'add' ? v[c.field] + c.amount : round6(v[c.field] * c.amount);
      if (minimum[c.field] !== null && changed < minimum[c.field]) continue;
      const n = c.field in sku
        ? evaluateSku({ ...sku, [c.field]: changed }, params)
        : evaluateSku(sku, { ...params, [c.field]: changed });
      out.push({ key: c.key, label: c.label, prebuild_needed: n.prebuild_needed,
        change: round6(n.prebuild_needed - v.prebuild_needed) + 0, status: n.status });
    }
    return out;
  }

  function explainSku(sku, params) {
    const v = evaluateSku(sku, params);
    const rule = ruleFor(v.status);
    const out = {
      sku_id: sku.id, sku_name: sku.name, abc_class: sku.abc_class, status: v.status,
      headline: fill(rule.headline, v), action: fill(rule.action, v),
      drivers: [
        { key: 'demand_to_cover', label: 'Demand to cover', units: v.demand_to_cover },
        { key: 'safety_stock_units', label: 'Safety stock', units: v.safety_stock_units },
        { key: 'current_stock', label: 'Current stock', units: 0 - v.current_stock },
        { key: 'alt_supply', label: 'Alternative supply', units: 0 - v.alt_supply },
      ],
      steps: explainSteps(M.skuSteps, v),
      decision: explainDecision(v),
      levers: explainLevers(v),
      what_if: whatIf(sku, params, v),
      warnings: explainWarnings(M.skuWarnings, v),
    };
    const dates = milestones(params);
    if (dates.ramp_down_start && v.status !== 'COVERED' && v.max_lead_days >= 1) {
      const earliest = addDays(dates.ramp_down_start, -Math.floor(v.max_lead_days));
      out.earliest_production_date = earliest > dates.prebuild_start ? earliest : dates.prebuild_start;
    }
    return out;
  }

  function explainPlan(skus, params) {
    const v = evaluatePlan(skus.map(s => evaluateSku(s, params)), params);
    return {
      model_version: M.version,
      calendar: milestones(params),
      steps: explainSteps(M.planSteps, v),
      warnings: explainWarnings(M.planWarnings, v),
      assumptions: [...M.assumptions],
      skus: skus.map(s => explainSku(s, params)),
    };
  }

  // ── Reading template files ─────────────────────────────────────
  const normalise = name => String(name ?? '').replace(/\ufeff/g, '').split('(')[0]
    .trim().toLowerCase().replace(/[-_\s]+/g, ' ').trim().replace(/ /g, '_');

  function lookup(fields) {
    const map = {};
    fields.forEach(f => [f.name, f.label, ...f.aliases].forEach(n => { map[normalise(n)] = f; }));
    return map;
  }

  function parseCsv(text) {
    text = text.replace(/^\ufeff/, '');
    const first = text.split('\n', 1)[0];
    const sep = first.split(';').length > first.split(',').length ? ';' : ',';
    const rows = [];
    let row = [], cell = '', quoted = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quoted) {
        if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; }
        else if (c === '"') quoted = false;
        else cell += c;
      } else if (c === '"' && cell === '') quoted = true;
      else if (c === sep) { row.push(cell); cell = ''; }
      else if (c === '\n' || c === '\r') {
        if (c === '\r' && text[i + 1] === '\n') i++;
        row.push(cell); rows.push(row); row = []; cell = '';
      } else cell += c;
    }
    if (cell !== '' || row.length) { row.push(cell); rows.push(row); }
    return rows;
  }

  // Returns the typed value, or throws with a reason in plain words.
  function parseValue(f, raw) {
    const text = String(raw).trim();
    if (f.type === 'text' || f.type === 'code') return text;
    if (f.type === 'choice') {
      if (!f.choices.includes(text.toUpperCase())) throw Error(`'${text}' must be one of ${f.choices.join(', ')}`);
      return text.toUpperCase();
    }
    if (f.type === 'date') {
      const iso = text.slice(0, 10);
      if (!/^\d{4}-\d{2}-\d{2}$/.test(iso) || isNaN(toDate(iso)) || addDays(iso, 0) !== iso)
        throw Error(`'${text}' is not a date. Use YYYY-MM-DD.`);
      return iso;
    }
    if (!/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(text))
      throw Error(`'${text}' is not a number. Use plain digits such as 1500 or 0.5, with no thousands separator.`);
    const n = Number(text);
    if (f.type === 'int' && !Number.isInteger(n)) throw Error(`${text} must be a whole number`);
    if (f.minimum !== null && n < f.minimum) throw Error(`${text} is below the minimum of ${f.minimum}`);
    if (f.above !== null && n <= f.above) throw Error(`${text} must be greater than ${f.above}`);
    if (f.maximum !== null && n > f.maximum) throw Error(`${text} is above the maximum of ${f.maximum}`);
    return n;
  }

  // Reads skus.csv or parameters.csv and says which one it was.
  function readTemplate(text) {
    const table = parseCsv(text), rows = table.filter(r => r.some(c => c.trim() !== ''));
    const issues = [];
    if (!rows.length) return { kind: 'unknown', issues: ['The file is empty.'] };

    if (normalise(rows[0][0]) === 'parameter') {
      const known = lookup(M.params), params = {};
      rows.slice(1).forEach(r => {
        const f = known[normalise(r[0])];
        if (!f) { issues.push(`${r[0]} is not a known parameter and was ignored.`); return; }
        if ((r[1] ?? '').trim() === '') return;
        try { params[f.name] = parseValue(f, r[1]); } catch (e) { issues.push(`${f.label}: ${e.message}`); }
      });
      return { kind: 'params', params, issues };
    }

    const known = lookup(M.skus), columns = rows[0].map(h => known[normalise(h)]);
    if (!columns.some(Boolean))
      return { kind: 'unknown', issues: [`No known column names in the first row. Expected: ${M.skus.map(f => f.name).join(', ')}.`] };
    const skus = [];
    rows.slice(1).forEach(r => {
      if (!r.some((c, i) => columns[i] && c.trim() !== '')) return;
      const sku = {}, problems = [];
      M.skus.forEach(f => {
        const at = columns.indexOf(f), raw = at < 0 ? '' : (r[at] ?? '');
        if (raw.trim() === '') {
          if (f.required) problems.push(`${f.label} is missing`);
          sku[f.name] = f.default;
          return;
        }
        try { sku[f.name] = parseValue(f, raw); } catch (e) { problems.push(`${f.label}: ${e.message}`); }
      });
      if (problems.length) issues.push(`Row ${table.indexOf(r) + 1} was left out. ${problems.join('. ')}`);
      else skus.push(sku);
    });
    return { kind: 'skus', skus, issues };
  }

  const defaultParams = () => Object.fromEntries(M.params.map(f => [f.name, f.default]));

  return { evaluateSku, evaluatePlan, explainSku, explainPlan, milestones, readTemplate, parseValue,
           defaultParams, fmt, model: M };
})();
