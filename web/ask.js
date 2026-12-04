// Ask tab (SPEC 7.9, 7.10): live tool steps, cited answers and suggestion chips for keyless checks.

import { documentName, fieldName } from './lineage.js';
import {
  element, formatCount, formatMs, humanKey, ICON, looksLikeKey, modelLabel, plural, postJson, request,
} from './util.js';

const MAX_ROWS = 8;
const MAX_COLUMNS = 4;
// Evidence columns read left to right in this order; unknown columns follow in the order received.
const COLUMN_ORDER = ['shipment', 'document', 'field', 'check', 'raw', 'says', 'should_say', 'expected', 'latest_raw',
  'up_to_date', 'status', 'severity', 'message', 'at', 'actor', 'summary', 'step'];
const WRAP_COLUMNS = new Set(['message', 'summary']);
const CONSTANT_COLUMNS = new Set(['field', 'check', 'severity', 'status']);
const SHIPMENT_COLUMNS = new Set(['shipment', 'ref', 'refs', 'ref_a', 'ref_b', 'shipment_ref', 'shipment_refs', 'key', 'about']);
const SHIPMENT_REF = /^(SHP-\d+)(?:\/|$)/;
const STREAM_FAILED = 'The connection to Ask was interrupted. Try again.';
const ASK_UNAVAILABLE = 'Free-text questions are not available. Use one of the suggested questions instead.';
const STEP_ARGUMENTS = ['ref', 'ref_a', 'ref_b', 'document_type', 'field', 'term', 'finding_key'];

const SETUP = {
  no_extra: {
    title: 'Free-text questions are off',
    lead: 'Ask needs the optional extra and an API key:',
    steps: [['Install', 'pip install -r requirements-ask.txt'], ['Set', 'ANTHROPIC_API_KEY'], ['Restart', 'python -m shipset serve']],
  },
  no_key: {
    title: 'Free-text questions are off',
    lead: 'Ask needs your Anthropic API key:',
    steps: [['Set', 'ANTHROPIC_API_KEY'], ['Restart', 'python -m shipset serve']],
  },
  no_relate_binary: {
    title: 'Generated queries are off',
    lead: 'The Relate command line tool was not found, so questions outside the templates cannot be answered:',
    steps: [['Install', 'the Relate CLI and put it on your PATH'], ['Restart', 'python -m shipset serve']],
  },
};
const SETUP_FALLBACK = {
  title: 'Free-text questions are off',
  lead: 'Ask is not available right now:',
  steps: [],
};

// What to set when the keyed features are off (GET /api/ask/status reason), as a calm card.
export function setupCard(status, { footnote = '', title = '', lead = '' } = {}) {
  const setup = SETUP[status?.reason] ?? SETUP_FALLBACK;
  const card = element('div', '', 'state-card setup');
  const mark = element('span', '', 'state-icon');
  mark.innerHTML = ICON.key;
  const body = element('div');
  body.append(element('h3', title || setup.title), element('p', lead || setup.lead, 'state-text'));
  if (setup.steps.length) {
    const steps = element('ol', '', 'setup-steps');
    setup.steps.forEach(([verb, command]) => {
      const item = element('li');
      item.append(element('span', verb), element('code', command));
      steps.append(item);
    });
    body.append(steps);
  }
  if (footnote) body.append(element('p', footnote, 'state-text soft'));
  card.append(mark, body);
  return card;
}

// Every graph key an answer points at: the rows, the lineage to show and every cited key.
export function answerKeys(result) {
  const cites = (result.answer?.segments ?? []).flatMap(segment => segment.cites ?? []);
  const keys = cites.length ? cites : [...(result.node_keys ?? []), ...(result.path_keys ?? [])];
  return [...new Set(keys.filter(key => typeof key === 'string'))];
}

const isEmpty = value => value === null || value === undefined || value === ''
  || (Array.isArray(value) && !value.length);
const isKeyValue = value => (Array.isArray(value) ? value.every(isKeyValue) : looksLikeKey(value));

function evidenceRow(row) {
  const refs = new Set();
  for (const [name, value] of Object.entries(row)) {
    if (!SHIPMENT_COLUMNS.has(name) && !name.endsWith('_key') && !name.endsWith('_keys')) continue;
    for (const item of Array.isArray(value) ? value : [value]) {
      const ref = typeof item === 'string' && SHIPMENT_REF.exec(item)?.[1];
      if (ref) refs.add(ref);
    }
  }
  return refs.size ? { ...row, shipment: [...refs].join(' / ') } : row;
}

function columnsOf(rows) {
  const names = [];
  for (const row of rows) for (const name of Object.keys(row)) if (!names.includes(name)) names.push(name);
  return names
    .filter(name => rows.some(row => !isEmpty(row[name])))
    .map((name, order) => ({
      name, order,
      keyLike: name !== 'shipment' && rows.every(row => isEmpty(row[name]) || isKeyValue(row[name])),
    }));
}

function rank(name) {
  const i = COLUMN_ORDER.indexOf(name);
  return i < 0 ? COLUMN_ORDER.length : i;
}

function summarise(object) {
  if (object && typeof object === 'object' && 'raw' in object) {
    return [object.document ? documentName(object.document) : '', object.field ? fieldName(object.field) : '', object.raw]
      .filter(Boolean).join(' · ');
  }
  return Object.entries(object ?? {}).filter(([, v]) => v !== 0 && !isEmpty(v)).map(([k, v]) => `${k}: ${v}`).join(', ');
}

function cellText(name, value, raw) {
  if (isEmpty(value)) return '—';
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  if (Array.isArray(value)) return value.map(item => (item && typeof item === 'object' ? summarise(item) : cellText(name, item, raw))).join('; ') || '—';
  if (typeof value === 'object') return summarise(value) || '—';
  if (raw || name === 'shipment') return String(value);
  if (name === 'document' || name === 'source_document') return documentName(String(value));
  if (name === 'field') return fieldName(String(value));
  if (looksLikeKey(value)) return humanKey(value);
  return String(value);
}

const rowKey = row => [row.key, row.about, row.finding_key,
  ...Object.entries(row).filter(([name]) => name.endsWith('_key')).map(([, value]) => value),
].find(value => typeof value === 'string' && value) ?? null;
const sourceName = key => /^SHP-\d+\//.test(key) ? `${key.split('/')[0]} · ${humanKey(key)}` : humanKey(key);

async function streamAsk(question, signal, onEvent) {
  const response = await fetch('/api/ask/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ question }),
    signal,
  });
  if (response.status !== 200) {
    const error = new Error(STREAM_FAILED);
    error.status = response.status;
    if (error.status === 503) error.body = await response.json().catch(() => null);
    throw error;
  }
  if (!response.body) throw new Error(STREAM_FAILED);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const frame = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const data = [];
        let type = 'message';
        for (const line of frame.split(/\r?\n/)) {
          if (line.startsWith('event:')) type = line.slice(6).trim();
          if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
        }
        if (!data.length) continue;
        const payload = JSON.parse(data.join('\n'));
        if (type === 'answer') return payload;
        if (type === 'error') throw new Error(STREAM_FAILED);
        onEvent(type, payload);
      }
      if (done) throw new Error(STREAM_FAILED);
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

// Inserting only text nodes and the indicated DOM elements keeps model text out of HTML parsing.
function appendInline(parent, text, from, to, bold) {
  let at = from;
  for (const { start, end } of bold) {
    if (end <= at || start >= to) continue;
    if (at < start) parent.append(text.slice(at, start));
    const content = text.slice(Math.max(at, start + 2), Math.min(to, end - 2));
    if (content) parent.append(element('strong', content));
    at = Math.min(end, to);
  }
  if (at < to) parent.append(text.slice(at, to));
}

function renderAnswerText(segments, keyed, citation) {
  let source = '';
  const positions = [];
  for (const segment of segments) {
    const text = String(segment.text ?? '');
    const keys = [...new Set(segment.cites ?? [])];
    if (keys.length) positions.push({ at: source.length + text.trimEnd().length, keys });
    source += text;
  }
  const root = element('div', '', 'ans-text');

  function renderBlock(node, from, to) {
    const text = source.slice(from, to);
    const bold = [...text.matchAll(/(?<!\*)\*\*[^*\r\n]+\*\*(?!\*)/g)]
      .map(match => ({ start: match.index, end: match.index + match[0].length }));
    const ends = [...text.matchAll(/[.!?](?:\*\*)?(?=\s|$)/g)]
      .map(match => match.index + match[0].length);
    if (ends.at(-1) !== text.length) ends.push(text.length);
    let start = 0;
    for (const end of ends) {
      const anchors = positions.filter(({ at }) => at <= from + end
        && (at > from + start || (start === 0 && at === from)));
      const sentence = text.slice(start, end).trim();
      const label = /^\*\*[^*]+\*\*$/.test(sentence) && !/[.!?]\*\*$/.test(sentence);
      const uncited = keyed && sentence && !label && !anchors.length;
      const span = element('span', '', uncited ? 'seg uncited' : 'seg');
      let cursor = start;
      for (const anchor of anchors) {
        appendInline(span, text, cursor, anchor.at - from, bold);
        span.append(...anchor.keys.map(citation));
        cursor = anchor.at - from;
      }
      appendInline(span, text, cursor, end, bold);
      node.append(span);
      if (uncited) node.append(element('em', 'not cited', 'nocite'));
      start = end;
    }
  }

  let paragraph = null;
  let list = null;
  let offset = 0;
  for (const line of source.split('\n')) {
    const end = offset + line.length;
    if (!line.trim()) {
      if (paragraph) renderBlock(elementIn(root, 'p'), ...paragraph);
      paragraph = list = null;
    } else if (line.startsWith('- ')) {
      if (paragraph) renderBlock(elementIn(root, 'p'), ...paragraph);
      paragraph = null;
      list ??= elementIn(root, 'ul');
      renderBlock(elementIn(list, 'li'), offset + 2, end);
    } else {
      list = null;
      paragraph = [paragraph?.[0] ?? offset, end];
    }
    offset = end + 1;
  }
  if (paragraph) renderBlock(elementIn(root, 'p'), ...paragraph);
  return root;
}

function elementIn(parent, tag) {
  const child = element(tag);
  parent.append(child);
  return child;
}

export function createAsk({ form, input, submitButton, chipsEl, noteEl, outEl, historyEl, scroller, host }) {
  const A = { status: null, suggestions: [], result: null, question: '', loading: false, seq: 0,
    allColumns: false, allRows: false, trace: null, pending: null };

  const available = () => Boolean(A.status?.available);

  // -------------------------------------------------------------- pieces
  function pill(text, className = '') {
    return element('span', text, 'pill ' + className);
  }

  function chipButton(suggestion) {
    const button = element('button', '', 'chip');
    button.type = 'button';
    button.disabled = A.loading;
    button.dataset.tool = suggestion.tool;
    button.title = available() ? 'Ask this question' : 'Run this check (no key needed)';
    button.append(element('span', suggestion.text));
    button.insertAdjacentHTML('beforeend', ICON.send);
    button.addEventListener('click', () => runSuggestion(suggestion));
    return button;
  }

  function chipRow(label) {
    const wrap = element('div', '', 'chips');
    if (label) wrap.append(element('p', label, 'chips-label'));
    A.suggestions.forEach(suggestion => wrap.append(chipButton(suggestion)));
    return wrap;
  }

  function stateCard(kind, icon, title, text) {
    const card = element('div', '', 'state-card ' + kind);
    const mark = element('span', '', 'state-icon');
    mark.innerHTML = icon;
    const body = element('div');
    body.append(element('h3', title), element('p', text, 'state-text'));
    card.append(mark, body);
    return card;
  }

  // -------------------------------------------------------------- unavailable note
  function renderNote() {
    noteEl.replaceChildren();
    const status = A.status;
    noteEl.hidden = !status || status.available;
    input.disabled = !available() || A.loading;
    submitButton.disabled = input.disabled;
    input.placeholder = !status ? 'Loading…' : available() ? 'Ask across all shipments…' : 'Needs ANTHROPIC_API_KEY';
    if (!noteEl.hidden) noteEl.append(setupCard(status, { footnote: 'The suggested questions below still work: they run the same checks directly, with no key.' }));
  }

  function renderChips() {
    chipsEl.replaceChildren();
    chipsEl.hidden = !A.suggestions.length;
    if (!A.suggestions.length) return;
    const stuck = ['no_rows', 'out_of_scope', 'error'].includes(A.result?.status);
    chipsEl.append(chipRow(stuck ? 'Try one of these' : A.result || A.loading ? 'Try another' : 'Try asking'));
  }

  // -------------------------------------------------------------- answer
  function answerCard(result) {
    const segments = result.answer?.segments?.length ? result.answer.segments : [{ text: result.answer?.text ?? '', cites: [] }];
    const numbers = new Map();
    const card = element('div', '', 'ans-card');
    card.append(renderAnswerText(segments, Boolean(result.model), key => {
      if (!numbers.has(key)) numbers.set(key, numbers.size + 1);
      const chip = element('button', String(numbers.get(key)), 'cite');
      chip.type = 'button';
      chip.dataset.key = key;
      chip.title = sourceName(key);
      chip.setAttribute('aria-label', `Go to source ${numbers.get(key)}: ${sourceName(key)}`);
      wireLift(chip, key, result);
      return chip;
    }));
    if (numbers.size) {
      const list = element('ol', '', 'ans-sources');
      list.setAttribute('aria-label', 'Sources');
      for (const [key, n] of numbers) {
        const item = element('li');
        const button = element('button', '', 'cite-src');
        button.type = 'button';
        button.append(element('span', String(n), 'n'), element('span', sourceName(key)));
        button.title = key;
        wireLift(button, key, result);
        item.append(button);
        list.append(item);
      }
      card.append(list);
    }
    return card;
  }

  function wireLift(node, key, result) {
    const on = () => host.onLift(key);
    const off = () => host.onLift(null);
    node.addEventListener('pointerenter', on);
    node.addEventListener('pointerleave', off);
    node.addEventListener('focus', on);
    node.addEventListener('blur', off);
    const visit = () => host.onNavigate(key, result);
    node.addEventListener('click', visit);
    if (node.tagName !== 'BUTTON') {
      node.addEventListener('keydown', event => {
        if (event.key === 'Enter') visit();
      });
    }
  }

  // -------------------------------------------------------------- agent trace
  function createTrace() {
    const root = element('section', '', 'ask-trace');
    root.setAttribute('aria-label', 'Agent trace');
    const planning = element('p', 'Planning…', 'trace-planning');
    root.append(planning);
    return { root, planning, turns: new Map(), steps: new Map(), output: element('div'),
      hovered: null, pinned: null, answer: null, highlighted: null };
  }

  function traceTurn(trace, n) {
    trace.planning.hidden = true;
    if (!trace.turns.has(n)) {
      const row = element('div', '', 'trace-turn');
      const plan = element('p', '', 'trace-plan');
      const parallel = element('p', 'in parallel', 'trace-parallel');
      const chips = element('div', '', 'trace-chips');
      const detail = element('div', '', 'trace-detail');
      plan.hidden = parallel.hidden = detail.hidden = true;
      row.append(plan, parallel, chips, detail);
      trace.root.append(row);
      trace.turns.set(n, { plan, parallel, chips, detail });
    }
    return trace.turns.get(n);
  }

  function stepArguments(step) {
    const args = step.arguments ?? {};
    if (step.tool === 'run_cypher') return step.purpose || args.purpose || '';
    return STEP_ARGUMENTS.map(key => args[key]).filter(Boolean).join(' · ');
  }

  function highlightTrace(trace) {
    const step = trace.hovered ?? trace.pinned;
    const result = step?.result ?? trace.answer;
    if (result === trace.highlighted) return;
    trace.highlighted = result;
    host.onResult(result);
  }

  function stepDetail(item) {
    const step = item.result ?? item.start;
    const cypher = step.tool === 'run_cypher' ? step.cypher || step.arguments?.cypher : '';
    const error = step.error;
    const detail = item.turn.detail;
    detail.replaceChildren();
    if (error) detail.append(element('p', error, 'trace-error'));
    if (cypher) {
      const pre = element('pre');
      pre.append(element('code', cypher));
      detail.append(pre);
    }
    detail.hidden = !error && !cypher;
  }

  function pinTraceStep(trace, item) {
    if (trace.pinned) {
      trace.pinned.button.setAttribute('aria-pressed', 'false');
      trace.pinned.turn.detail.hidden = true;
    }
    trace.pinned = item;
    if (item) {
      item.button.setAttribute('aria-pressed', 'true');
      stepDetail(item);
    }
  }

  function clearTraceHighlight() {
    const trace = A.trace;
    if (!trace) return;
    pinTraceStep(trace, null);
    trace.hovered = trace.answer = trace.highlighted = null;
  }

  function traceStep(trace, step) {
    const turn = traceTurn(trace, step.turn);
    const button = element('button', '', 'trace-chip');
    const argumentsText = stepArguments(step);
    const state = element('span', 'Running…', 'trace-state');
    const icon = element('span', '', 'trace-dot');
    icon.setAttribute('aria-hidden', 'true');
    button.type = 'button';
    button.dataset.status = 'running';
    button.setAttribute('aria-pressed', 'false');
    button.title = [step.tool, argumentsText].filter(Boolean).join(' · ');
    const name = element('b', step.tool, 'trace-tool');
    if (argumentsText) name.append(element('span', ' · ' + argumentsText, 'trace-args'));
    button.append(icon, name, state);
    const item = { button, state, turn, start: step, result: null };
    const enter = () => { trace.hovered = item; highlightTrace(trace); };
    const leave = () => {
      if (trace.hovered === item) { trace.hovered = null; highlightTrace(trace); }
    };
    button.addEventListener('pointerenter', enter);
    button.addEventListener('focus', enter);
    button.addEventListener('pointerleave', leave);
    button.addEventListener('blur', leave);
    button.addEventListener('click', () => {
      pinTraceStep(trace, trace.pinned === item ? null : item);
      highlightTrace(trace);
    });
    turn.chips.append(button);
    turn.parallel.hidden = turn.chips.children.length < 2;
    trace.steps.set(step.n, item);
    return item;
  }

  function renderTraceEvent(trace, type, event) {
    if (type === 'plan') {
      const turn = traceTurn(trace, event.turn);
      turn.plan.textContent = event.text;
      turn.plan.hidden = false;
    } else if (type === 'step_start') {
      traceStep(trace, event);
    } else if (type === 'step_end') {
      const item = trace.steps.get(event.n) ?? traceStep(trace, event);
      item.result = event;
      item.button.dataset.status = event.status;
      if (event.error) item.button.title = event.error;
      const prefix = event.status === 'error' ? 'Error · ' : '';
      item.state.textContent = `${prefix}${plural(event.row_count, 'row')} · ${formatMs(event.ms)}`;
      if (trace.pinned === item) stepDetail(item);
      if (trace.pinned === item || trace.hovered === item) highlightTrace(trace);
    }
  }

  function resultCard(result) {
    if (result.clientError !== undefined) {
      return stateCard('error', ICON.warn, 'Ask could not be reached', result.clientError);
    }
    const sentence = result.answer?.text ?? '';
    switch (result.status) {
      case 'answered':
        return answerCard(result);
      case 'no_rows':
        return stateCard('calm', ICON.empty, 'The graph has no rows for this', sentence);
      case 'out_of_scope':
        return stateCard('calm', ICON.scope, 'Out of scope', sentence);
      default:
        return stateCard('error', ICON.warn, 'Ask could not answer', sentence || 'Something went wrong while answering.');
    }
  }

  // -------------------------------------------------------------- evidence
  function formatCell(column, row) {
    const td = element('td');
    const text = cellText(column.name, row[column.name], column.keyLike);
    td.textContent = text;
    if (WRAP_COLUMNS.has(column.name)) td.classList.add('wrap');
    if (column.keyLike) td.classList.add('mono');
    if (['raw', 'says', 'should_say', 'expected', 'latest_raw'].includes(column.name)) td.classList.add('mono');
    return td;
  }

  function evidenceBlock(result) {
    const rows = (result.rows ?? []).map(evidenceRow);
    if (!rows.length) return null;
    const all = columnsOf(rows).sort((a, b) => rank(a.name) - rank(b.name) || a.order - b.order);
    // A column that says the same thing on every row (the field of a trace) adds nothing to a table.
    const constant = column => rows.length > 1 && CONSTANT_COLUMNS.has(column.name) && rows.every(row => JSON.stringify(row[column.name]) === JSON.stringify(rows[0][column.name]));
    const primary = all.filter(column => !column.keyLike && !constant(column)).slice(0, MAX_COLUMNS);
    const extra = all.length - primary.length;
    const columns = A.allColumns ? all : primary;
    const wrap = element('section', '', 'ev');
    const heading = element('h3', 'Evidence');
    heading.append(element('span', String(rows.length), 'count'));
    wrap.append(heading);

    if (rows.length === 1) {
      const list = element('dl', '', 'facts ev-facts');
      for (const column of columns) {
        const dd = element('dd', cellText(column.name, rows[0][column.name], column.keyLike));
        list.append(element('dt', column.name.replaceAll('_', ' ')), dd);
      }
      wrap.append(list);
    } else {
      const scroll = element('div', '', 'ev-scroll');
      const table = element('table', '', 'ev-table');
      const head = table.createTHead().insertRow();
      for (const column of columns) {
        const th = element('th', column.name.replaceAll('_', ' '));
        th.scope = 'col';
        head.append(th);
      }
      const body = table.createTBody();
      const shown = A.allRows ? rows : rows.slice(0, MAX_ROWS);
      for (const row of shown) {
        const tr = body.insertRow();
        const key = rowKey(row);
        if (key) {
          tr.dataset.key = key;
          tr.tabIndex = 0;
          wireLift(tr, key, result);
        }
        for (const column of columns) tr.append(formatCell(column, row));
      }
      scroll.append(table);
      wrap.append(scroll);
      if (rows.length > MAX_ROWS) {
        wrap.append(toggleButton(A.allRows ? 'Show fewer rows' : `Show all ${rows.length} rows`, () => { A.allRows = !A.allRows; renderOut(); }));
      }
    }
    if (extra > 0 || A.allColumns) {
      wrap.append(toggleButton(A.allColumns ? 'Hide technical columns' : `Show ${plural(extra, 'more column')}`, () => { A.allColumns = !A.allColumns; renderOut(); }));
    }
    return wrap;
  }

  function toggleButton(label, onClick) {
    const button = element('button', label, 'linkish');
    button.type = 'button';
    button.addEventListener('click', onClick);
    return button;
  }

  // -------------------------------------------------------------- how it was found
  function routeLabel(result) {
    const attempts = result.attempts ?? [];
    if (result.route === 'agent') return result.tool ? `Agent · ${result.tool}` : 'Agent';
    if (result.route === 'template') return 'Template · ' + result.tool;
    if (result.route === 'text2cypher') {
      if (result.status === 'error') return `Generated Cypher · ${plural(attempts.length, 'attempt')} failed`;
      const repairs = attempts.filter(attempt => attempt.outcome !== 'ok').length;
      return 'Generated Cypher' + (repairs ? ` · ${plural(repairs, 'repair')}` : '');
    }
    return 'No query run';
  }

  function paramsText(params) {
    return Object.entries(params ?? {}).map(([name, value]) => `$${name} = ${JSON.stringify(value)}`).join('\n');
  }

  function cypherBlock(result) {
    const details = element('details', '', 'cypher ask-cypher');
    const summary = element('summary');
    summary.append(element('span', 'How Shipset found this'), pill(routeLabel(result), result.route === 'text2cypher' ? 'gen' : 'tpl'));
    details.append(summary);
    if (result.cypher) {
      const code = element('pre');
      code.append(element('code', result.cypher.trim()));
      details.append(code);
      const params = paramsText(result.params);
      if (params) details.append(element('pre', params, 'params'));
    } else {
      details.append(element('p', result.route === 'refused'
        ? 'Nothing was run: the question is outside what Shipset can answer from the graph.'
        : 'Computed directly by Shipset from the checks, not by one Cypher statement.', 'note'));
    }
    return details;
  }

  function attemptsBlock(result) {
    const attempts = result.attempts ?? [];
    if (!attempts.length) return null;
    const details = element('details', '', 'cypher attempts');
    details.open = result.status === 'error';
    details.append(element('summary', `Generated query attempts · ${attempts.length}`));
    const list = element('ol', '', 'attempt-list');
    attempts.forEach((attempt, index) => {
      const item = element('li', '', 'attempt ' + attempt.outcome);
      const head = element('div', '', 'attempt-head');
      head.append(element('b', 'Attempt ' + (index + 1)), pill({ error: 'Error', empty: 'No rows', ok: 'Worked' }[attempt.outcome] ?? attempt.outcome, 'out ' + attempt.outcome));
      item.append(head);
      if (attempt.feedback) item.append(element('p', attempt.feedback, 'attempt-note'));
      if (attempt.cypher) {
        const code = element('pre');
        code.append(element('code', attempt.cypher.trim()));
        item.append(code);
      }
      list.append(item);
    });
    details.append(list);
    return details;
  }

  function footer(result) {
    const usage = result.usage ?? {};
    const parts = [];
    if (result.model) {
      const tokens = (usage.input_tokens ?? 0) + (usage.output_tokens ?? 0);
      parts.push(modelLabel(result.model), 'your key');
      if (result.elapsed_ms != null) parts.push(formatMs(result.elapsed_ms));
      if (tokens) parts.push(formatCount(tokens) + ' tokens');
    } else {
      parts.push('Template', 'no model');
      if (result.elapsed_ms != null) parts.push(formatMs(result.elapsed_ms));
    }
    if (Array.isArray(result.steps)) {
      parts.push(plural(result.steps.length, 'step'),
        plural(result.steps.filter(step => step.kind === 'tool').length, 'tool call'));
    }
    const badge = element('p', parts.join(' · '), 'ask-foot');
    if (result.model) {
      badge.title = `Input ${formatCount(usage.input_tokens ?? 0)}, output ${formatCount(usage.output_tokens ?? 0)}`
        + (usage.cache_read_input_tokens ? `, read from cache ${formatCount(usage.cache_read_input_tokens)}` : '');
    }
    return badge;
  }

  // -------------------------------------------------------------- render
  function questionEcho() {
    const echo = element('div', '', 'ask-q');
    echo.append(element('span', A.question));
    return echo;
  }

  function skeleton() {
    const box = element('div', '', 'skeleton');
    box.setAttribute('aria-hidden', 'true');
    ['92%', '78%', '54%'].forEach(width => {
      const line = element('i');
      line.style.width = width;
      box.append(line);
    });
    return box;
  }

  function renderOut() {
    renderChips();
    if (A.trace) {
      const { root, planning, output, turns } = A.trace;
      if (root.parentNode !== outEl) {
        outEl.replaceChildren(questionEcho(), root, output);
        scrollToQuestion();
      }
      if (A.loading) return;
      planning.hidden = true;
      root.hidden = !turns.size;
      output.replaceChildren();
      appendResult(output, A.result);
      return;
    }
    outEl.replaceChildren();
    if (A.loading) {
      outEl.append(questionEcho(), skeleton(), element('p', 'Asking the graph…', 'ask-wait'));
      return;
    }
    const result = A.result;
    if (!result) {
      if (available() || A.status) {
        outEl.append(element('p', available()
          ? 'Ask in plain words. Every sentence of the answer points at the values it came from, and they light up on the cards.'
          : 'Pick a question above. The answer lists the rows it found and lights them up on the cards.', 'ask-hint'));
      }
      return;
    }
    outEl.append(questionEcho());
    appendResult(outEl, result);
    scrollToQuestion();
  }

  function appendResult(output, result) {
    output.append(resultCard(result));
    if (result.clientError === undefined) {
      const evidence = evidenceBlock(result);
      if (evidence) output.append(evidence);
      if (result.route && result.route !== 'refused') output.append(cypherBlock(result));
      const attempts = attemptsBlock(result);
      if (attempts) output.append(attempts);
      output.append(footer(result));
    }
  }

  function scrollToQuestion() {
    scroller.scrollTop += outEl.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 4;
  }

  // -------------------------------------------------------------- running
  async function run(question, tool = null) {
    const mine = ++A.seq;
    A.pending?.abort();
    if (A.result && !A.loading) {
      const entry = element('article', '', 'ask-history-entry');
      entry.append(questionEcho(), resultCard(A.result));
      historyEl.append(entry);
    }
    const trace = A.trace = tool ? null : createTrace();
    const controller = A.pending = trace ? new AbortController() : null;
    A.loading = true;
    A.question = question;
    A.allColumns = false;
    A.allRows = false;
    host.onResult(null);
    renderNote();
    renderOut();
    let result;
    try {
      result = tool
        ? await postJson('/api/tools/' + encodeURIComponent(tool.tool), tool.arguments)
        : await streamAsk(question, controller.signal, (type, event) => {
          if (mine === A.seq) renderTraceEvent(trace, type, event);
        });
      if (!result.question) result.question = question;
    } catch (error) {
      if (mine !== A.seq) return;
      if (error.status === 503 && (trace || error.body?.error === 'ask_unavailable')) {
        A.status = { available: false, reason: error.body?.detail, model: null, provider: A.status?.provider ?? null };
        result = { status: 'error', clientError: ASK_UNAVAILABLE };
      } else result = { status: 'error', clientError: trace ? STREAM_FAILED : error.message };
    }
    if (mine !== A.seq) return;
    A.pending = null;
    A.loading = false;
    A.result = result;
    renderNote();
    renderOut();
    const answer = result.clientError === undefined ? result : null;
    if (trace) {
      trace.answer = answer;
      highlightTrace(trace);
    } else host.onResult(answer);
  }

  function runSuggestion(suggestion) {
    if (A.loading) return Promise.resolve();
    return available() ? run(suggestion.text) : run(suggestion.text, suggestion);
  }

  function explain(finding) {
    const question = `Why is the ${documentName(finding.document_type).toLowerCase()} ${fieldName(finding.field)} wrong in ${finding.shipment_ref}?`;
    return available()
      ? run(question)
      : run(question, { tool: 'explain_finding', arguments: { finding_key: finding.key } });
  }

  async function loadSuggestions() {
    try {
      A.suggestions = await request('/api/ask/suggestions');
    } catch {
      A.suggestions = [];
    }
    renderChips();
    if (!A.result && !A.loading) renderOut();
  }

  function setStatus(status) {
    A.status = status;
    renderNote();
    renderOut();
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    const question = input.value.trim();
    if (!question || !available() || A.loading) return;
    input.value = '';
    run(question);
  });

  renderNote();
  renderOut();
  return {
    loadSuggestions, setStatus, explain, run, clearTraceHighlight,
    get result() { return A.result; },
  };
}
