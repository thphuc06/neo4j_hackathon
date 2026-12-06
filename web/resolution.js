// Two-channel link review: the identifier channel, the slot-weight channel, the decision history
// and the reviewer / adjudicator actions for one shortened plan identifier.
import { element, plural, postJson } from './util.js';

const methodNames = {
  'rule:two-channel-v1': 'Rule · ID + slot weight',
  'human:reviewer': 'Reviewer',
};
const statusNames = { confirmed: 'Linked', proposed: 'Review', rejected: 'Rejected' };
const tonnes = kg => `${(kg / 1000).toLocaleString('en', { maximumFractionDigits: 3 })} t`;
const signed = kg => `${kg > 0 ? '+' : kg < 0 ? '−' : '±'}${tonnes(Math.abs(kg))}`;

export function methodName(method = '') {
  if (methodNames[method]) return methodNames[method];
  const llm = /^llm:(.+)\+verify$/.exec(method);
  if (llm) return `${llm[1].replace('claude-', '').replace(/-(\d+)-(\d+)$/, ' $1.$2')} + verifier`;
  return method;
}

export function cellFor(detail, key) {
  return detail.resolution?.cells.find(cell => cell.key === key
    || cell.current?.key === key || cell.slot?.key === key) || null;
}

export function resolutionItems(detail) {
  const resolution = detail.resolution;
  if (!resolution) return [];
  const items = resolution.cells.filter(cell => cell.state === 'review').map(cell => ({
    title: `${cell.stub} → ${cell.current?.container_no || '?'}`,
    summary: cell.rule.flags.includes('id_fits_but_slot_weight_contradicts')
      ? 'Link review · ID fits, slot weight disagrees' : 'Link review · needs a second channel',
    candidate: true, linkCell: cell, records: [],
  }));
  const slots = resolution.slot_findings;
  if (slots.length) {
    const deltas = slots.map(item => item.delta_kg);
    items.push({
      title: `${plural(slots.length, 'deck slot')} under-declared`,
      summary: `Planned VGM ${tonnes(Math.min(...deltas))}–${tonnes(Math.max(...deltas))} below Figure 6`,
      candidate: false, slotFindings: slots, records: [],
    });
  }
  return items;
}

export function resolutionNote(detail) {
  const summary = detail.resolution?.summary;
  if (!summary?.cells) return '';
  const llm = Object.entries(summary.linked_by).filter(([method]) => method.startsWith('llm:'))
    .reduce((sum, [, count]) => sum + count, 0);
  return `${summary.linked} of ${summary.cells} plan IDs linked${llm ? ` (${llm} by adjudicator)` : ''} · ${summary.review} in review`;
}

function idStrip(cell, candidate) {
  const strip = element('div', '', 'link-chars');
  const stub = cell.stub.toUpperCase().replace(/[^A-Z0-9?]/g, '');
  const offset = stub.length === 9 ? 1 : 0;
  const number = candidate.container_no;
  const top = element('div', '', 'link-row'), bottom = element('div', '', 'link-row');
  top.append(element('span', 'Plan', 'link-row-label'));
  bottom.append(element('span', 'B/L', 'link-row-label'));
  for (let index = 0; index < number.length; index += 1) {
    const shown = index - offset;
    const a = shown >= 0 && shown < stub.length ? stub[shown] : '';
    const b = number[index];
    const tone = !a ? 'hidden' : a === '?' ? 'unread' : a === b ? 'same' : 'diff';
    const upper = element('span', a || '·', `link-char ${tone}`);
    const lower = element('span', b, `link-char ${tone}`);
    if (tone === 'diff') upper.title = lower.title = `Position ${index + 1}: ${a} on the plan, ${b} on the B/L`;
    top.append(upper);
    bottom.append(lower);
  }
  strip.append(top, bottom);
  return strip;
}

function weightScale(cell, candidate) {
  const box = element('div', '', 'link-scale');
  const marks = [['plan', 'Plan VGM', cell.plan_kg], ['bl', 'B/L cargo', candidate.kg]];
  if (cell.slot) marks.push(['slot', `Figure 6 · ${cell.slot.slot}`, cell.slot.kg]);
  const top = Math.max(30000, ...marks.map(mark => mark[2])) * 1.04;
  const track = element('div', '', 'link-track');
  for (const [tone, name, kg] of marks) {
    const pin = element('span', '', `link-pin ${tone}`);
    pin.style.left = `${(kg / top) * 100}%`;
    pin.title = `${name}: ${tonnes(kg)}`;
    track.append(pin);
  }
  const legend = element('div', '', 'link-scale-legend');
  for (const [tone, name, kg] of marks) {
    const item = element('span', '', 'link-scale-item');
    item.append(element('i', '', `link-pin-dot ${tone}`), `${name} ${tonnes(kg)}`);
    legend.append(item);
  }
  box.append(track, legend);
  return box;
}

function channel(name, verdict, tone, body) {
  const section = element('section', '', `link-channel ${tone}`);
  const head = element('header');
  head.append(element('strong', name), element('span', verdict, 'link-verdict'));
  section.append(head, body);
  return section;
}

function historyList(cell) {
  const list = element('ol', '', 'link-history');
  for (const decision of cell.history) {
    const item = element('li', '', `link-decision ${decision.status}`);
    item.dataset.current = String(!decision.superseded_by);
    const head = element('div', '', 'link-decision-head');
    head.append(element('span', `#${decision.seq}`, 'link-seq'),
      element('strong', methodName(decision.method)),
      element('span', statusNames[decision.status] || decision.status, `link-status ${decision.status}`));
    if (decision.container_no) head.append(element('span', decision.container_no, 'link-target'));
    item.append(head);
    if (decision.reason) item.append(element('p', decision.reason));
    if (decision.verifier) {
      const check = element('p', `${decision.verifier.accepted ? '✓' : '✗'} Verifier: ${decision.verifier.note}`,
        `link-verifier ${decision.verifier.accepted ? 'ok' : 'bad'}`);
      item.append(check);
    }
    const answer = decision.answer;
    if (answer?.tokens_in !== undefined) {
      const cost = answer.usd != null ? ` · $${answer.usd.toFixed(4)}` : '';
      item.append(element('p', `${answer.relation.replaceAll('_', ' ').toLowerCase()} · cites ${answer.evidence_ids.join(', ')} · ${answer.seconds} s · ${answer.tokens_in.toLocaleString('en')} in / ${answer.tokens_out.toLocaleString('en')} out${cost}`, 'link-meta'));
    }
    if (decision.superseded_by) item.append(element('p', `Superseded by #${decision.superseded_by.split('/').at(-1)}`, 'link-meta'));
    list.append(item);
  }
  return list;
}

export function linkFocus(cell) {
  const target = cell.current?.container_no || cell.rule.container_no;
  const candidate = cell.rule.candidates.find(item => item.container_no === target);
  const keys = [cell.key, cell.document_key, cell.slot?.key, cell.slot?.document_key,
    cell.current?.key, candidate?.key, candidate?.document_key].filter(Boolean);
  const agree = cell.state === 'linked';
  return {
    keys,
    comparison: candidate ? {
      a: candidate.key, b: cell.key, tone: agree ? 'ok' : 'preview',
      caption: { mark: agree ? 'Same container' : 'Link in review', text: cell.current?.reason || cell.rule.reason },
    } : null,
  };
}

export function renderLinkPanel(target, cell, detail, { canAdjudicate, onSaved, onError }) {
  const chosen = cell.current?.container_no || cell.rule.container_no;
  let selected = cell.rule.candidates.find(item => item.container_no === chosen) || cell.rule.candidates[0];
  const panel = element('div', '', 'link-panel');
  const title = element('h3', `${cell.stub} → ${selected?.container_no || 'no candidate'}`);
  const state = element('span', statusNames[cell.current?.status] || 'Unmatched', `link-status ${cell.current?.status || 'none'}`);
  title.append(' ', state);
  panel.append(title);
  const where = cell.slot ? `Slot ${cell.slot.slot} · row ${cell.slot.row} · tier ${cell.slot.tier}` : 'No slot position';
  panel.append(element('p', `${where} · planned ${tonnes(cell.plan_kg)}`, 'evidence-status'));

  const channels = element('div', '', 'link-channels');
  const draw = () => {
    if (!selected) {
      channels.replaceChildren(element('p', cell.rule.reason, 'evidence-status'));
      return;
    }
    const idTone = selected.level === 'exact' || selected.level === 'wildcard' ? 'ok' : selected.level === 'far' ? 'bad' : 'warn';
    const idVerdict = selected.mismatches ? `${plural(selected.mismatches, 'character')} differ` : selected.unread ? `${selected.unread} unread` : 'Every visible character agrees';
    const slotDelta = selected.slot_delta_kg;
    const weightTone = slotDelta == null ? 'warn' : Math.abs(slotDelta) <= detail.resolution.rule.tolerance_kg ? 'ok' : 'bad';
    const weightVerdict = slotDelta == null ? 'No independent weight' : `B/L ${signed(slotDelta)} vs Figure 6`;
    channels.replaceChildren(
      channel('Identifier', idVerdict, idTone, idStrip(cell, selected)),
      channel('Slot weight', weightVerdict, weightTone, weightScale(cell, selected)),
    );
  };
  draw();
  panel.append(channels);

  if (cell.rule.candidates.length > 1) {
    const list = element('div', '', 'link-candidates');
    list.append(element('span', 'Candidates', 'link-row-label'));
    for (const candidate of cell.rule.candidates) {
      const button = element('button', '', 'link-candidate');
      button.type = 'button';
      button.setAttribute('aria-pressed', String(candidate === selected));
      button.append(element('strong', candidate.container_no),
        element('span', `${candidate.score} pts · ${tonnes(candidate.kg)}`));
      button.addEventListener('click', () => {
        selected = candidate;
        title.firstChild.textContent = `${cell.stub} → ${candidate.container_no}`;
        list.querySelectorAll('button').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
        draw();
      });
      list.append(button);
    }
    panel.append(list);
  }

  panel.append(element('p', cell.rule.reason, 'link-rule'));
  const actions = element('div', '', 'link-actions');
  const status = element('p', '', 'evidence-status');
  const act = async (path, body, busy) => {
    status.textContent = busy;
    actions.querySelectorAll('button').forEach(button => { button.disabled = true; });
    try {
      const result = await postJson(path, body);
      onSaved(result.detail, result.decision);
    } catch (error) {
      status.textContent = error.message;
      status.classList.add('evidence-error');
      actions.querySelectorAll('button').forEach(button => { button.disabled = false; });
      onError?.(error);
    }
  };
  const base = { case_key: detail.case.key, plan_key: cell.key };
  if (cell.state !== 'linked') {
    const ask = element('button', 'Ask Haiku 5.5 + verifier', 'btn small primary');
    ask.type = 'button';
    ask.disabled = !canAdjudicate() || !cell.rule.candidates.length;
    ask.title = canAdjudicate() ? 'Haiku proposes; deterministic checks decide whether the link is kept.' : 'Needs the Anthropic API key.';
    ask.addEventListener('click', () => act('/api/evidence/links/adjudicate', base, 'Haiku is reading the evidence packet…'));
    actions.append(ask);
  }
  for (const [action, label] of [['confirm', 'Confirm link'], ['reject', 'Reject link']]) {
    if (action === 'confirm' && cell.state === 'linked' && cell.current?.container_no === selected?.container_no) continue;
    const button = element('button', label, 'btn small');
    button.type = 'button';
    button.disabled = !selected;
    button.addEventListener('click', () => act('/api/evidence/links/review',
      { ...base, action, container_no: selected?.container_no || null, note: '' }, 'Recording the decision…'));
    actions.append(button);
  }
  panel.append(actions, status);
  if (cell.history.length) {
    panel.append(element('h4', `Decision history · ${plural(cell.history.length, 'decision')}`), historyList(cell));
    panel.append(element('p', 'Decisions are never edited. Each new one supersedes the last, so the graph keeps who linked what, and why.', 'evidence-status'));
  }
  target.append(panel);
}

export function renderSlotFindings(target, slots) {
  const panel = element('div', '', 'link-panel');
  panel.append(element('h3', 'Planned VGM against Figure 6, slot by slot'));
  panel.append(element('p', 'This holds without linking any container: the plan and the investigation figure name the same deck slot.', 'evidence-status'));
  const list = element('ul', '', 'link-slots');
  for (const item of [...slots].sort((a, b) => b.delta_kg - a.delta_kg)) {
    const row = element('li');
    row.append(element('strong', item.slot), element('span', `${item.stub} · plan ${tonnes(item.plan_kg)} · Figure 6 ${tonnes(item.slot_kg)}`),
      element('span', signed(-item.delta_kg), 'link-delta'));
    row.dataset.key = item.plan_key;
    list.append(row);
  }
  panel.append(list);
  target.append(panel);
}
