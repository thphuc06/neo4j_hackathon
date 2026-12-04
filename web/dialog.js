// The change dialog (SPEC 7.9, 7.12): a replacement document, a supplier email, or a form of fields.
// Email and Edit fields end in the same editable list, which becomes a drafted replacement document
// through POST .../changes/draft. Every mode can preview its impact or apply the change.

import { setupCard } from './ask.js';
import { documentName, FIELD_ORDER, fieldName, LINE_FIELDS } from './lineage.js';
import { capitalise, element, plural, postJson, request, shipmentUrl } from './util.js';

const $ = id => document.getElementById(id);
const MEASURES = [['cartons', 'Cartons'], ['net_kg', 'Net kg'], ['gross_kg', 'Gross kg']];
const STATUS_LABEL = {
  proposed: 'Proposed',
  already_current: 'Already current',
  not_grounded: 'Not in the email',
  invalid: 'Can’t use',
};
const rank = field => {
  const i = FIELD_ORDER.indexOf(field);
  return i < 0 ? FIELD_ORDER.length : i;
};

export function createChangeDialog({ dialog, host }) {
  const D = { mode: 'document', editors: { email: null, fields: null }, busy: false, emailOff: '', context: null };

  // -------------------------------------------------------------- graph values
  function sourceTypes() {
    return D.context.graph.nodes
      .filter(node => node.label === 'Document' && node.props.role === 'source')
      .map(node => node.props.type);
  }

  // The current values and lines of one source document, straight from the graph JSON.
  function currentContent(type) {
    const { ref, graph } = D.context;
    const prefix = `${ref}/${type}/`;
    const rows = graph.nodes
      .filter(node => node.label === 'Value' && node.key.startsWith(prefix) && node.props.current !== false)
      .map(node => ({ field: node.props.field, current: String(node.props.raw) }))
      .sort((a, b) => rank(a.field) - rank(b.field) || a.field.localeCompare(b.field));
    // Lines come from GET .../graph?lines=1, loaded when the dialog opens; the page's own graph
    // JSON carries lines only on finding paths.
    const lineNodes = (D.context.linesGraph ?? graph).nodes;
    const lines = lineNodes
      .filter(node => node.label === 'Line' && node.key.startsWith(prefix + 'line/') && node.props.current !== false)
      .sort((a, b) => a.props.no - b.props.no)
      .map(node => ({
        no: node.props.no,
        description: node.props.description ?? '',
        current: {
          cartons: String(node.props.cartons ?? ''),
          net_kg: String(node.props.net_kg_raw ?? node.props.net_kg ?? ''),
          gross_kg: String(node.props.gross_kg_raw ?? node.props.gross_kg ?? ''),
        },
      }));
    return { rows, lines };
  }

  function fieldsEditor(type) {
    const { rows, lines } = currentContent(type);
    return {
      kind: 'fields', type, notes: [], banner: '', empty: '',
      // Totals that sum line items, but the graph JSON of this view carries no lines to edit.
      hint: !lines.length && rows.some(row => LINE_FIELDS[row.field])
        ? 'Line items are not loaded in this form. Use Email or Document to change them.' : '',
      rows: rows.map(row => ({
        field: row.field, label: fieldName(row.field), current: row.current, value: row.current,
        status: '', quote: '', message: '', checked: false, editable: true,
      })),
      lines: lines.map(line => ({
        no: line.no, description: line.description, current: line.current, value: { ...line.current },
        status: '', quote: '', message: '', checked: false, editable: true,
      })),
    };
  }

  function emailEditor(result) {
    const usable = status => status === 'proposed' || status === 'already_current';
    const mentioned = result.model_ref && result.model_ref !== 'unknown' && result.model_ref !== result.ref ? result.model_ref : '';
    const unclear = result.unclear ?? [];
    return {
      kind: 'email', type: result.document_type, notes: unclear, hint: '',
      banner: mentioned && !unclear.some(note => note.includes(mentioned))
        ? `The email mentions ${mentioned}. It was pasted into ${result.ref}, so everything is checked against ${result.ref}.` : '',
      empty: result.proposals.length || result.lines.length ? '' : 'Nothing actionable in this email.',
      rows: result.proposals.map(item => ({
        field: item.field, label: fieldName(item.field), current: item.current_raw, value: item.new_raw,
        status: item.status, quote: item.quote ?? '', message: item.message ?? '',
        checked: item.status === 'proposed', editable: usable(item.status),
      })),
      lines: result.lines.map(item => ({
        no: item.no, description: '', current: item.current_raw, value: { ...item.new_raw },
        status: item.status, quote: item.quote ?? '', message: item.message ?? '',
        checked: item.status === 'proposed', editable: usable(item.status),
      })),
    };
  }

  // -------------------------------------------------------------- the editable list
  const rowChanged = row => row.value.trim() !== '' && row.value.trim() !== row.current;
  const lineChanged = line => MEASURES.some(([key]) => line.value[key].trim() !== '' && line.value[key].trim() !== line.current[key]);

  function checkbox(label, checked, disabled, onChange) {
    const box = element('input');
    box.type = 'checkbox';
    box.checked = checked;
    box.disabled = disabled;
    box.className = 'fe-check';
    box.setAttribute('aria-label', label);
    box.addEventListener('change', () => onChange(box.checked));
    return box;
  }

  function textInput(value, readOnly, label, onInput) {
    const field = element('input', '', 'fe-input');
    field.type = 'text';
    field.value = value;
    field.readOnly = readOnly;
    field.spellcheck = false;
    field.setAttribute('aria-label', label);
    field.addEventListener('input', () => onInput(field.value));
    field.addEventListener('keydown', event => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      act('preview');
    });
    return field;
  }

  function statusChip(status) {
    return status ? element('span', STATUS_LABEL[status] ?? status, 'chipstat ' + status) : null;
  }

  function fieldRow(editor, row) {
    const item = element('li', '', 'fe-row' + (row.status ? ' ' + row.status : '') + (row.editable ? '' : ' off'));
    const hint = element('span', '', 'fe-was');
    const paint = () => {
      item.classList.toggle('changed', row.checked && rowChanged(row));
      hint.textContent = row.value.trim() !== row.current && row.current ? 'was ' + row.current : '';
    };
    const box = checkbox(`Include ${row.label}`, row.checked, !row.editable, on => { row.checked = on; paint(); updateButtons(); });
    const main = element('div', '', 'fe-main');
    const top = element('div', '', 'fe-top');
    top.append(element('span', capitalise(row.label), 'fe-label'), ...[statusChip(row.status)].filter(Boolean));
    const input = textInput(row.value, !row.editable, `New ${row.label}`, value => {
      row.value = value;
      if (row.editable) {
        row.checked = rowChanged(row);
        box.checked = row.checked;
      }
      paint();
      updateButtons();
    });
    main.append(top, input, hint);
    if (editor.kind === 'email') {
      if (row.quote) main.append(element('blockquote', row.quote, 'fe-quote'));
      if (row.message && row.status !== 'proposed') main.append(element('p', row.message, 'fe-msg'));
    }
    paint();
    item.append(box, main);
    return item;
  }

  function lineRow(editor, line) {
    const item = element('li', '', 'fe-row fe-line' + (line.status ? ' ' + line.status : '') + (line.editable ? '' : ' off'));
    const paint = () => item.classList.toggle('changed', line.checked && lineChanged(line));
    const box = checkbox(`Include line ${line.no}`, line.checked, !line.editable, on => { line.checked = on; paint(); updateButtons(); });
    const main = element('div', '', 'fe-main');
    const top = element('div', '', 'fe-top');
    top.append(element('span', 'Line ' + line.no, 'fe-label'), ...[statusChip(line.status)].filter(Boolean));
    if (line.description) top.append(element('span', line.description, 'fe-desc'));
    const grid = element('div', '', 'fe-measures');
    for (const [key, label] of MEASURES) {
      const cell = element('label', '', 'fe-measure');
      cell.append(element('span', label), textInput(line.value[key], !line.editable, `Line ${line.no} ${label}`, value => {
        line.value[key] = value;
        if (line.editable) {
          line.checked = lineChanged(line);
          box.checked = line.checked;
        }
        paint();
        updateButtons();
      }));
      if (line.current[key] !== '') cell.title = `Now ${line.current[key]}`;
      grid.append(cell);
    }
    main.append(top, grid);
    if (editor.kind === 'email') {
      if (line.quote) main.append(element('blockquote', line.quote, 'fe-quote'));
      if (line.message && line.status !== 'proposed') main.append(element('p', line.message, 'fe-msg'));
    }
    paint();
    item.append(box, main);
    return item;
  }

  function renderEditor(container, editor) {
    container.replaceChildren();
    if (!editor) return;
    if (editor.banner) container.append(element('p', editor.banner, 'fe-banner'));
    if (editor.empty) {
      const empty = element('p', editor.empty, 'fe-empty');
      container.append(empty);
    } else {
      const head = element('div', '', 'fe-head');
      const count = editor.rows.length + editor.lines.length;
      head.append(
        element('b', documentName(editor.type)),
        element('span', editor.kind === 'email'
          ? `${plural(count, 'proposed change')}. Edit anything, tick what to keep.`
          : 'Change a value to tick it. Only ticked values go into the new document.'),
      );
      container.append(head);
      const list = element('ul', '', 'fe-list');
      editor.rows.forEach(row => list.append(fieldRow(editor, row)));
      container.append(list);
      if (editor.lines.length) {
        container.append(element('p', 'Line items', 'fe-sect'));
        const lines = element('ul', '', 'fe-list');
        editor.lines.forEach(line => lines.append(lineRow(editor, line)));
        container.append(lines);
      }
      if (editor.hint) container.append(element('p', editor.hint, 'fe-hint'));
      const asDocument = element('button', 'Open as a document', 'linkish');
      asDocument.type = 'button';
      asDocument.addEventListener('click', openAsDocument);
      container.append(asDocument);
    }
    if (editor.notes.length) {
      const notes = element('div', '', 'fe-notes');
      notes.append(element('p', 'Not clear from the email', 'fe-sect'));
      const list = element('ul');
      editor.notes.forEach(note => list.append(element('li', note)));
      notes.append(list);
      container.append(notes);
    }
  }

  function payloadOf(editor) {
    const fields = {};
    const lines = {};
    for (const row of editor.rows) if (row.checked && row.editable && rowChanged(row)) fields[row.field] = row.value.trim();
    for (const line of editor.lines) {
      if (!line.checked || !line.editable) continue;
      const measures = {};
      for (const [key] of MEASURES) {
        const value = line.value[key].trim();
        if (value !== '' && value !== line.current[key]) measures[key] = value;
      }
      if (Object.keys(measures).length) lines[line.no] = measures;
    }
    if (!Object.keys(fields).length && !Object.keys(lines).length) return null;
    return { document_type: editor.type, fields, ...(Object.keys(lines).length ? { lines } : {}) };
  }

  // -------------------------------------------------------------- modes
  function emailAvailable() {
    const status = D.context.askStatus;
    return !D.emailOff && (!status || status.available || status.reason === 'no_relate_binary');
  }

  function renderEmailNote() {
    const note = $('email-note');
    note.replaceChildren();
    note.hidden = emailAvailable();
    if (note.hidden) return;
    const status = D.emailOff ? { reason: D.emailOff } : D.context.askStatus;
    note.append(setupCard(status, {
      title: 'Email reading is off',
      lead: 'Reading a supplier email needs your Anthropic API key:',
      footnote: 'Edit fields gives you the same flow by hand: change the values and Shipset drafts the document.',
    }));
  }

  function setMode(mode) {
    D.mode = mode;
    for (const tab of dialog.querySelectorAll('.mode-tab')) {
      const on = tab.dataset.mode === mode;
      tab.setAttribute('aria-selected', String(on));
      tab.tabIndex = on ? 0 : -1;
    }
    for (const name of ['document', 'email', 'fields']) $('mode-' + name).hidden = name !== mode;
    $('email-text').disabled = !emailAvailable();
    $('email-extract').disabled = !emailAvailable() || D.busy;
    $('draft-view').hidden = mode === 'document' || $('draft-text').textContent === '';
    hideError();
    updateButtons();
  }

  function updateButtons() {
    const editor = D.mode === 'document' ? null : D.editors[D.mode];
    const ready = D.mode === 'document'
      ? true
      : Boolean(editor) && !editor.empty && payloadOf(editor) !== null && (D.mode !== 'email' || emailAvailable());
    $('preview-change').disabled = D.busy || host.isBusy() || !ready;
    $('submit-change').disabled = D.busy || host.isBusy() || !ready;
    $('cancel-change').disabled = D.busy || host.isBusy();
    $('email-extract').disabled = D.busy || !emailAvailable();
    $('preview-change').title = ready ? '' : 'Change at least one value first';
    $('submit-change').title = $('preview-change').title;
  }

  function setBusy(busy, label = '') {
    D.busy = busy;
    $('change-form').classList.toggle('busy', busy);
    $('submit-change').textContent = busy && label === 'apply' ? 'Applying…' : 'Apply change';
    $('preview-change').lastChild.textContent = busy && label === 'preview' ? 'Previewing…' : 'Preview impact';
    $('email-extract').textContent = busy && label === 'extract' ? 'Reading…' : 'Extract changes';
    updateButtons();
  }

  function showError(message) {
    $('change-error').textContent = message;
    $('change-error').hidden = false;
  }
  function hideError() {
    $('change-error').hidden = true;
  }

  // -------------------------------------------------------------- actions
  function showDraft(draft) {
    $('draft-text').textContent = draft.text;
    $('draft-view').hidden = D.mode === 'document';
  }

  async function draftOf(editor) {
    const body = payloadOf(editor);
    if (!body) throw new Error('Change at least one value first.');
    const draft = await postJson(shipmentUrl(D.context.ref, 'changes/draft'), body);
    showDraft(draft);
    return draft;
  }

  async function gather() {
    if (D.mode === 'document') {
      const text = $('change-text').value;
      if (!text.trim()) throw new Error('Paste the replacement document first.');
      return { type: $('change-type').value, text };
    }
    return draftOf(D.editors[D.mode]);
  }

  async function act(kind) {
    if (D.busy || host.isBusy() || $('submit-change').disabled) return;
    setBusy(true, kind);
    hideError();
    try {
      const payload = await gather();
      await host.submit(kind, payload);
    } catch (error) {
      showError(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function openAsDocument() {
    if (D.busy) return;
    setBusy(true, 'draft');
    hideError();
    try {
      const draft = await draftOf(D.editors[D.mode]);
      $('change-type').value = draft.type;
      $('change-text').value = draft.text;
      setMode('document');
    } catch (error) {
      showError(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function extract() {
    const text = $('email-text').value.trim();
    if (!text) {
      showError('Paste the supplier email first.');
      return;
    }
    setBusy(true, 'extract');
    hideError();
    try {
      const result = await postJson('/api/extract', { ref: D.context.ref, text });
      D.editors.email = emailEditor(result);
      renderEditor($('email-editor'), D.editors.email);
      $('email-text').rows = 3;
    } catch (error) {
      if (error.status === 503 && error.body?.error === 'ask_unavailable') {
        D.emailOff = error.body.detail || 'no_key';
        renderEmailNote();
        setMode('email');
      } else showError(error.message);
    } finally {
      setBusy(false);
    }
  }

  function selectFieldsType() {
    D.editors.fields = fieldsEditor($('fields-type').value);
    renderEditor($('fields-editor'), D.editors.fields);
    updateButtons();
  }

  // -------------------------------------------------------------- public
  function open(context, scenario) {
    D.context = context;
    D.editors = { email: null, fields: null };
    D.emailOff = '';
    const types = sourceTypes();
    const options = () => types.map(type => new Option(documentName(type), type));
    $('change-type').replaceChildren(...options());
    $('fields-type').replaceChildren(...options());
    if (scenario) $('change-type').value = scenario.type;
    $('change-text').value = scenario?.text ?? '';
    $('fields-type').value = scenario?.type ?? types[0] ?? '';
    $('email-text').value = '';
    $('email-text').rows = 6;
    $('email-editor').replaceChildren();
    $('draft-text').textContent = '';
    $('change-shipment').textContent = context.ref;
    selectFieldsType();
    renderEmailNote();
    setBusy(false);
    setMode('document');
    dialog.showModal();
    loadLines(context);
  }

  // Fetch the source documents' current line items for the Edit fields form, then rebuild the
  // form if the clerk has not started editing it.
  async function loadLines(context) {
    try {
      const linesGraph = await request(shipmentUrl(context.ref, 'graph?lines=1'));
      if (D.context !== context) return;
      D.context = { ...context, linesGraph };
      const editor = D.editors.fields;
      const touched = editor && [...editor.rows, ...editor.lines].some(item => item.checked);
      if (!touched) selectFieldsType();
    } catch {
      // Keep the form without line items; its hint already says to use Email or Document.
    }
  }

  function close() {
    if (dialog.open) dialog.close();
  }

  for (const tab of dialog.querySelectorAll('.mode-tab')) {
    tab.addEventListener('click', () => setMode(tab.dataset.mode));
    tab.addEventListener('keydown', event => {
      const tabs = [...dialog.querySelectorAll('.mode-tab')];
      const at = tabs.indexOf(tab);
      const next = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!next) return;
      event.preventDefault();
      const target = tabs[(at + next + tabs.length) % tabs.length];
      target.focus();
      setMode(target.dataset.mode);
    });
  }
  $('fields-type').addEventListener('change', selectFieldsType);
  $('email-extract').addEventListener('click', extract);
  $('preview-change').addEventListener('click', () => act('preview'));
  $('change-form').addEventListener('submit', event => {
    event.preventDefault();
    act('apply');
  });
  $('cancel-change').addEventListener('click', close);
  dialog.addEventListener('cancel', event => { if (D.busy || host.isBusy()) event.preventDefault(); });

  return { open, close, showError, updateButtons };
}

