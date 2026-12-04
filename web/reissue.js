// Re-issue tab (SPEC 7.9, 7.11): what to ask the document issuers to correct, ready to paste.

import { documentName, fieldName } from './lineage.js';
import { capitalise, copyText, element, ICON, plural } from './util.js';

const COPY_LABEL = 'Copy re-issue request';

function itemRow(item) {
  const row = element('li', '', 'ri-item' + (item.should_say == null ? ' action' : ''));
  row.append(element('span', capitalise(fieldName(item.field)), 'ri-field'), element('i', item.check, 'chk'));
  if (item.should_say != null) {
    const change = element('span', '', 'what');
    change.append(element('s', item.says), element('b', item.should_say));
    row.append(change);
  } else if (item.says) {
    row.append(element('code', item.says, 'ri-says'));
  }
  if (item.action) {
    const action = element('span', item.action, 'ri-action');
    action.dataset.check = item.check;
    row.append(action);
  }
  return row;
}

function documentBlock(doc) {
  const block = element('article', '', 'ri-doc');
  block.dataset.document = doc.document_type;
  const head = element('header', '', 'ri-head');
  const version = element('span', '', 'ri-version');
  version.append(element('b', 'v' + doc.version), element('i', '→'), element('b', 'v' + doc.next_version));
  version.setAttribute('aria-label', `version ${doc.version} to version ${doc.next_version}`);
  head.append(element('span', documentName(doc.document_type), 'ri-name'), version);
  const list = element('ul', '', 'ri-items');
  doc.items.forEach(item => list.append(itemRow(item)));
  block.append(head, list);
  return block;
}

export function createReissue({ root }) {
  let timer = 0;

  function copyButton(text) {
    const button = element('button', '', 'btn primary ri-copy');
    button.type = 'button';
    const label = element('span', COPY_LABEL);
    button.innerHTML = ICON.copy;
    button.append(label);
    const note = element('span', '', 'ri-copied');
    note.setAttribute('role', 'status');
    button.addEventListener('click', async () => {
      clearTimeout(timer);
      const ok = await copyText(text);
      button.classList.toggle('done', ok);
      button.querySelector('svg').outerHTML = ok ? ICON.check : ICON.copy;
      label.textContent = ok ? 'Copied' : 'Copy failed: select the text below';
      note.textContent = ok ? 'Copied to the clipboard' : '';
      if (!ok) root.querySelector('.ri-text')?.setAttribute('open', '');
      timer = setTimeout(() => {
        button.classList.remove('done');
        button.querySelector('svg').outerHTML = ICON.copy;
        label.textContent = COPY_LABEL;
        note.textContent = '';
      }, 2000);
    });
    return [button, note];
  }

  function render(data, ref) {
    clearTimeout(timer);
    root.replaceChildren();
    if (!data) {
      root.append(element('p', ref ? 'The re-issue list could not be loaded.' : 'Open a shipment to see its re-issue list.', 'note'));
      return 0;
    }
    if (!data.documents.length) {
      const card = element('div', '', 'state-card good');
      const icon = element('span', '', 'state-icon');
      icon.innerHTML = ICON.check;
      const text = element('div');
      text.append(
        element('h3', 'Nothing to re-issue'),
        element('p', `Every document of ${data.ref} agrees with its sources. If a supplier changes a source document, the documents that copied it appear here.`),
      );
      card.append(icon, text);
      root.append(card);
      return 0;
    }
    const count = data.documents.length;
    const head = element('div', '', 'ri-top');
    head.append(
      element('h3', `${plural(count, 'document')} to re-issue`),
      element('p', 'Paste this into your own email to whoever issues them. Shipset sends nothing.', 'note'),
    );
    root.append(head, ...copyButton(data.request_text));
    const list = element('div', '', 'ri-docs');
    data.documents.forEach(doc => list.append(documentBlock(doc)));
    root.append(list);
    const text = element('details', '', 'ri-text');
    text.append(element('summary', 'Request text'), element('pre', data.request_text));
    root.append(text);
    return count;
  }

  return { render };
}
