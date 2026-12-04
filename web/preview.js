// What-if preview (SPEC 7.9, 7.11): the change engine ran inside a transaction that was rolled back.
// Pure helpers: which stale paths to animate, the sentence for the banner and the side panel.

import { documentName, fieldName } from './lineage.js';
import { element, listText, plural } from './util.js';

export const PREVIEW_LEAD = 'Preview: nothing saved.';

// The C1 findings whose path starts at a source value this change rewrites.
export function ripplePaths(result, findings) {
  if (result.noop) return [];
  const changed = new Set(result.fields.map(field => [result.shipment_ref, field.document_type, field.field].join('/')));
  return findings.filter(finding => finding.check === 'C1'
    && changed.has(finding.path_node_keys[0].split('@')[0]));
}

const changedNames = result => listText([...new Set(result.fields.map(field => fieldName(field.field)))]);

// The text after "Preview: nothing saved." in the banner above the cards.
export function previewSentence(result) {
  if (result.noop) return 'Those values are already current, so nothing would change.';
  const added = result.new_findings ?? [];
  const stale = added.filter(finding => finding.check === 'C1');
  const others = added.length - stale.length;
  const docs = new Set(stale.map(finding => finding.document_type));
  const parts = [];
  if (stale.length) {
    const what = stale.length === docs.size ? plural(docs.size, 'document') : `${plural(stale.length, 'value')} in ${plural(docs.size, 'document')}`;
    parts.push(`${what} would still show the old ${changedNames(result)}`);
  }
  if (others) parts.push(`${plural(others, 'other check')} would fail`);
  if (!parts.length) return `No other document copied the ${changedNames(result)}, so nothing else would go stale.`;
  return parts.join(' and ') + '.';
}

// A final amber view when nothing ripples (for example a totals change): the rows each new finding names.
export function staticPreviewView(lin, result) {
  const view = lin.emptyView();
  for (const finding of result.new_findings ?? []) {
    for (const key of finding.path_node_keys) {
      if (lin.has(key)) {
        view.rows.add(key);
        view.warn.add(key);
        view.reveal.add(key);
      }
    }
  }
  return view;
}

function changeList(fields) {
  const list = element('ul', '', 'changes');
  for (const field of fields) {
    const item = element('li');
    const change = element('span', '', 'what');
    change.append(element('s', field.old), element('b', field.new));
    item.append(element('span', documentName(field.document_type) + ' · ' + fieldName(field.field), 'where'), change);
    list.append(item);
  }
  return list;
}

function staleItem(finding) {
  const item = element('li', '', 'stale-item');
  const head = element('span', '', 'stale-head');
  head.append(element('b', documentName(finding.document_type)), element('span', fieldName(finding.field)), element('i', finding.check, 'chk'));
  item.append(head);
  if (finding.expected !== null && finding.expected !== undefined) {
    const change = element('span', '', 'what');
    change.append(element('s', finding.says), element('b', finding.expected));
    item.append(change);
  } else item.append(element('span', finding.message, 'stale-msg'));
  return item;
}

// The right-hand panel while a preview is on screen.
export function previewDetail(result) {
  const parts = [
    element('span', 'Preview · nothing saved', 'eyebrow warn'),
    element('h2', result.noop ? 'Nothing would change' : documentName(result.document_type) + ' would change'),
  ];
  if (result.noop) parts.push(element('p', result.message, 'message'));
  if (result.fields.length) parts.push(changeList(result.fields));
  if (result.lines?.length) {
    const lines = element('p', 'Line items changed: ' + listText(result.lines.map(line => `${documentName(line.document_type)} line ${line.no}`)) + '.', 'note');
    parts.push(lines);
  }
  const added = result.new_findings ?? [];
  if (!result.noop) {
    const heading = element('h3', 'Would go out of date');
    heading.append(element('span', String(added.length), 'count'));
    parts.push(heading);
    if (added.length) {
      const list = element('ul', '', 'stale-list');
      added.forEach(finding => list.append(staleItem(finding)));
      parts.push(list);
    } else parts.push(element('p', 'No other document copied these values.', 'note'));
  }
  parts.push(element('p', result.noop
    ? 'Discard to go back to the cards.'
    : 'The store is untouched. Apply change saves it for real, or Discard to go back.', 'next'));
  return parts;
}
