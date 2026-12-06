const demo = new URLSearchParams(location.search).get('demo') === '1';
document.body.dataset.workspace = demo ? 'demo' : 'real';

if (demo) {
  document.getElementById('case-filter-label').textContent = 'Shipment';
  await import('./app.js');
} else {
  await import('./real-workspace.js?v=motion-2');
}
