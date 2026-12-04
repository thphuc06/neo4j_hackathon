// Ask tab (SPEC 7.9, 7.10): a question box, suggestion chips and a cited answer whose citations
// light up their rows on the cards. Chips run the template tools directly, so they work without a key.

import { documentName, fieldName } from './lineage.js';
import {
  element, formatCount, formatMs, humanKey, ICON, looksLikeKey, modelLabel, plural, postJson, request,
} from './util.js';

const MAX_ROWS = 8;
const MAX_COLUMNS = 4;
// Evidence columns read left to right in this order; unknown columns follow in the order received.
const COLUMN_ORDER = ['document', 'field', 'check', 'raw', 'says', 'should_say', 'expected', 'latest_raw',
  'up_to_date', 'status', 'severity', 'message', 'at', 'actor', 'summary', 'step'];
const WRAP_COLUMNS = new Set(['message', 'summary']);
const CONSTANT_COLUMNS = new Set(['field', 'ref', 'check', 'severity', 'status']);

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
  const keys = [...(result.node_keys ?? []), ...(result.path_keys ?? [])];
  for (const segment of result.answer?.segments ?? []) keys.push(...(segment.cites ?? []));
  return [...new Set(keys.filter(key => typeof key === 'string'))];
}

const isEmpty = value => value === null || value === undefined || value === ''
  || (Array.isArray(value) && !value.length);
const isKeyValue = value => (Array.isArray(value) ? value.every(isKeyValue) : looksLikeKey(value));

function columnsOf(rows) {
  const names = [];
  for (const row of rows) for (const name of Object.keys(row)) if (!names.includes(name)) names.push(name);
  return names
    .filter(name => rows.some(row => !isEmpty(row[name])))
    .map((name, order) => ({ name, order, keyLike: rows.every(row => isEmpty(row[name]) || isKeyValue(row[name])) }));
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
  if (raw) return String(value);
  if (name === 'document' || name === 'source_document') return documentName(String(value));
  if (name === 'field') return fieldName(String(value));
  if (looksLikeKey(value)) return humanKey(value);
  return String(value);
}

const rowKey = row => [row.key, row.about, row.finding_key].find(looksLikeKey) ?? null;

export function createAsk({ form, input, submitButton, chipsEl, noteEl, outEl, scroller, host }) {
  const A = { status: null, suggestions: [], result: null, question: '', loading: false, seq: 0, ref: null, allColumns: false, allRows: false };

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
    input.placeholder = !status ? 'Loading…' : available() ? 'Ask about this shipment…' : 'Needs ANTHROPIC_API_KEY';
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
    const keyed = Boolean(result.model);
    const numbers = new Map();
    const card = element('div', '', 'ans-card');
    const text = element('p', '', 'ans-text');
    // The API splits an answer into cited spans and the plain text between them, so judge
    // citation per sentence: a sentence is "not cited" only when none of its spans cites a row.
    const pieces = [];
    let sentence = 0;
    segments.forEach((segment, index) => {
      const parts = String(segment.text ?? '').split(/(?<=[.!?])(\s+)/).filter(Boolean);
      const cites = [...new Set(segment.cites ?? [])];
      let lastText = parts.length - 1;
      while (lastText > 0 && parts[lastText].trim() === '') lastText -= 1;
      parts.forEach((part, i) => {
        pieces.push({ part, sentence, cites: i === lastText ? cites : [], segment: index });
        if (/[.!?]$/.test(part.trimEnd()) && !/^\s+$/.test(part)) sentence += 1;
      });
      if (!parts.length && cites.length) pieces.push({ part: '', sentence, cites, segment: index });
    });
    const cited = new Set(pieces.filter(p => p.cites.length).map(p => p.sentence));
    pieces.forEach((piece, i) => {
      const uncited = keyed && !cited.has(piece.sentence) && piece.part.trim() !== '';
      text.append(element('span', piece.part, 'seg' + (uncited ? ' uncited' : '')));
      piece.cites.forEach(key => {
        if (!numbers.has(key)) numbers.set(key, numbers.size + 1);
        const chip = element('button', String(numbers.get(key)), 'cite');
        chip.type = 'button';
        chip.dataset.key = key;
        chip.title = humanKey(key);
        chip.setAttribute('aria-label', `Source ${numbers.get(key)}: ${humanKey(key)}`);
        wireLift(chip, key);
        text.append(chip);
      });
      const next = pieces[i + 1];
      const endOfSentence = !next || next.sentence !== piece.sentence;
      if (uncited && endOfSentence) text.append(element('em', 'not cited', 'nocite'));
    });
    card.append(text);
    if (numbers.size) {
      const list = element('ol', '', 'ans-sources');
      list.setAttribute('aria-label', 'Sources');
      for (const [key, n] of numbers) {
        const item = element('li');
        const button = element('button', '', 'cite-src');
        button.type = 'button';
        button.append(element('span', String(n), 'n'), element('span', humanKey(key)));
        button.title = key;
        wireLift(button, key);
        item.append(button);
        list.append(item);
      }
      card.append(list);
    }
    return card;
  }

  function wireLift(node, key) {
    const on = () => host.onLift(key);
    const off = () => host.onLift(null);
    node.addEventListener('pointerenter', on);
    node.addEventListener('pointerleave', off);
    node.addEventListener('focus', on);
    node.addEventListener('blur', off);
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
    const rows = result.rows ?? [];
    if (!rows.length) return null;
    const all = columnsOf(rows);
    // A column that says the same thing on every row (the field of a trace) adds nothing to a table.
    const constant = column => rows.length > 1 && CONSTANT_COLUMNS.has(column.name) && rows.every(row => JSON.stringify(row[column.name]) === JSON.stringify(rows[0][column.name]));
    const primary = all.filter(column => !column.keyLike && !constant(column))
      .sort((a, b) => rank(a.name) - rank(b.name) || a.order - b.order).slice(0, MAX_COLUMNS);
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
          wireLift(tr, key);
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
    outEl.append(questionEcho(), resultCard(result));
    if (result.clientError === undefined) {
      const evidence = evidenceBlock(result);
      if (evidence) outEl.append(evidence);
      if (result.route && result.route !== 'refused') outEl.append(cypherBlock(result));
      const attempts = attemptsBlock(result);
      if (attempts) outEl.append(attempts);
      outEl.append(footer(result));
    }
    scroller.scrollTop += outEl.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 4;
  }

  // -------------------------------------------------------------- running
  async function run(question, tool = null) {
    const mine = ++A.seq;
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
        : await postJson('/api/ask', { question, ref: A.ref });
      if (!result.question) result.question = question;
    } catch (error) {
      if (error.status === 503 && error.body?.error === 'ask_unavailable') {
        A.status = { available: false, reason: error.body.detail, model: null, provider: A.status?.provider ?? null };
        result = { status: 'error', clientError: 'Free-text questions are not available. Use one of the suggested questions instead.' };
      } else result = { status: 'error', clientError: error.message };
    }
    if (mine !== A.seq) return;
    A.loading = false;
    A.result = result;
    renderNote();
    renderOut();
    host.onResult(result.clientError === undefined ? result : null);
  }

  function runSuggestion(suggestion) {
    if (A.loading) return Promise.resolve();
    return available() ? run(suggestion.text) : run(suggestion.text, suggestion);
  }

  function explain(finding) {
    const question = `Why is the ${documentName(finding.document_type).toLowerCase()} ${fieldName(finding.field)} wrong?`;
    return available()
      ? run(question)
      : run(question, { tool: 'explain_finding', arguments: { finding_key: finding.key } });
  }

  async function loadSuggestions(ref) {
    try {
      A.suggestions = await request('/api/ask/suggestions' + (ref ? '?ref=' + encodeURIComponent(ref) : ''));
    } catch {
      A.suggestions = [];
    }
    renderChips();
    if (!A.result && !A.loading) renderOut();
  }

  // The shipment, its state or the whole store changed: an old answer would describe a past state.
  function refresh(ref) {
    A.seq++;
    A.ref = ref;
    A.loading = false;
    A.result = null;
    A.question = '';
    renderNote();
    renderOut();
    return loadSuggestions(ref);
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
    refresh, setStatus, explain, run,
    get result() { return A.result; },
  };
}
