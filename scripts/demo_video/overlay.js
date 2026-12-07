// Demo-video overlay: cursor, captions, camera and title cards.
// Injected by record.py before every page load. Not loaded by the app itself.
(() => {
  if (window.__demo) return;
  const css = `
  #dv-root{position:fixed;inset:0;width:100%;height:100%;max-width:none;max-height:none;margin:0;padding:0;border:0;
    background:transparent;overflow:visible;pointer-events:none;z-index:2147483647;font-family:Inter,system-ui,sans-serif}
  .dv-cam{transition:transform var(--dv-cam-ms,900ms) cubic-bezier(.65,0,.35,1)}
  #dv-cursor{position:absolute;left:0;top:0;width:26px;height:26px;transform:translate(640px,360px);
    transition:transform var(--dv-ms,700ms) cubic-bezier(.65,0,.35,1);filter:drop-shadow(0 2px 3px rgba(0,0,0,.35))}
  #dv-cursor svg{width:26px;height:26px}
  .dv-ripple{position:absolute;width:14px;height:14px;margin:-7px 0 0 -7px;border-radius:50%;
    border:3px solid #2563eb;animation:dv-ripple .6s ease-out forwards}
  @keyframes dv-ripple{from{transform:scale(.4);opacity:1}to{transform:scale(4);opacity:0}}
  #dv-cap{position:absolute;left:50%;bottom:34px;transform:translate(-50%,20px);max-width:1180px;width:max-content;text-wrap:balance;opacity:0;
    background:rgba(15,23,42,.92);color:#fff;border-radius:14px;padding:14px 26px;text-align:center;
    font-size:25px;line-height:1.35;font-weight:600;letter-spacing:-.01em;
    transition:opacity .35s,transform .35s;box-shadow:0 12px 40px rgba(15,23,42,.35)}
  #dv-cap.on{opacity:1;transform:translate(-50%,0)}
  #dv-cap small{display:block;font-size:16px;font-weight:500;color:#cbd5e1;margin-top:4px}
  #dv-cap b{color:#fbbf24}
  #dv-spot{position:absolute;border-radius:12px;opacity:0;transition:all .5s cubic-bezier(.65,0,.35,1);
    box-shadow:0 0 0 9999px rgba(15,23,42,.45),0 0 0 3px #fbbf24 inset}
  #dv-spot.on{opacity:1}
  #dv-card{position:absolute;inset:0;background:radial-gradient(circle at 50% 40%,#16233f,#070b14 70%);
    color:#e2e8f0;display:flex;flex-direction:column;align-items:center;justify-content:center;
    opacity:0;transition:opacity .45s;text-align:center}
  #dv-card.on{opacity:1}
  .dv-big{font-size:96px;font-weight:800;letter-spacing:-.04em;color:#fff}
  .dv-mid{font-size:40px;font-weight:700;color:#fff;letter-spacing:-.02em}
  .dv-sub{font-size:24px;color:#94a3b8;margin-top:14px}
  .dv-tag{display:inline-block;font-size:18px;font-weight:600;letter-spacing:.06em;
    text-transform:uppercase;color:#fbbf24;border:1px solid rgba(251,191,36,.45);
    border-radius:999px;padding:6px 16px;margin-bottom:22px}
  .dv-in{opacity:0;transform:translateY(18px);animation:dv-in .6s cubic-bezier(.2,.8,.2,1) forwards}
  @keyframes dv-in{to{opacity:1;transform:none}}
  .dv-row{display:flex;gap:28px;margin-top:34px}
  .dv-doc{width:330px;background:#f8fafc;color:#0f172a;border-radius:10px;padding:18px 20px;text-align:left;
    box-shadow:0 20px 50px rgba(0,0,0,.5);font-size:17px}
  .dv-doc h4{margin:0 0 8px;font-size:14px;letter-spacing:.06em;text-transform:uppercase;color:#64748b}
  .dv-doc .pg{float:right;color:#94a3b8;font-weight:600}
  .dv-seal{font:700 30px ui-monospace,Menlo,Consolas,monospace;letter-spacing:.02em;margin-top:6px}
  .dv-seal i{font-style:normal;border-radius:5px;padding:0 3px;transition:all .4s}
  .dv-hit i{background:#dc2626;color:#fff;box-shadow:0 0 0 6px rgba(220,38,38,.25)}
  .dv-stack{position:relative;width:160px;height:200px;margin-bottom:10px}
  .dv-page{position:absolute;inset:0;background:#e2e8f0;border-radius:6px;box-shadow:0 6px 18px rgba(0,0,0,.4)}
  .dv-stat{display:flex;gap:60px;margin-top:30px}
  .dv-stat div{min-width:260px}
  .dv-stat .n{font-size:86px;font-weight:800;letter-spacing:-.04em}
  .dv-stat .l{font-size:20px;color:#94a3b8}
  .dv-red{color:#f87171}.dv-green{color:#4ade80}.dv-amber{color:#fbbf24}
  .dv-chips{display:flex;gap:12px;margin-top:28px;flex-wrap:wrap;justify-content:center;max-width:980px}
  .dv-chips span{border:1px solid #334155;border-radius:999px;padding:8px 16px;font-size:18px;color:#cbd5e1}
  #dv-chain{position:absolute;left:50%;top:22px;transform:translateX(-50%);display:flex;align-items:center;
    gap:6px;background:rgba(15,23,42,.92);border-radius:14px;padding:10px 14px;max-width:1240px;opacity:0;transition:opacity .35s;
    box-shadow:0 12px 40px rgba(15,23,42,.35);white-space:nowrap}
  #dv-chain.on{opacity:1}
  #dv-chain .pill{background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:9px;padding:5px 10px;
    font-size:14px;font-weight:600;opacity:0;transform:scale(.8);transition:all .35s cubic-bezier(.2,.8,.2,1)}
  #dv-chain .pill small{display:inline;margin-left:8px;font:500 12px ui-monospace,Menlo,Consolas,monospace;color:#94a3b8}
  #dv-chain .pill.on{opacity:1;transform:none}
  #dv-chain .pill.bad{border-color:#f87171;box-shadow:0 0 0 3px rgba(248,113,113,.25)}
  #dv-chain .pill.good{border-color:#4ade80;box-shadow:0 0 0 3px rgba(74,222,128,.25)}
  #dv-chain .arr{color:#64748b;font-size:16px;opacity:0;transition:opacity .3s}
  #dv-chain .arr.on{opacity:1}
  #dv-chain .tag{font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#fbbf24;margin-right:4px}

  .dv-wall{display:grid;grid-template-columns:repeat(23,44px);gap:5px;margin:8px 0 6px}
  .dv-wall img{width:44px;height:62px;object-fit:cover;border-radius:3px;background:#e2e8f0;opacity:0;
    transform:translateY(10px) scale(.9);transition:opacity .35s,transform .35s,filter .4s,box-shadow .4s}
  .dv-wall img.on{opacity:1;transform:none}
  .dv-wall img.dim{opacity:.16;filter:grayscale(1)}
  .dv-wall img.scan{box-shadow:0 0 0 3px #60a5fa;opacity:1}
  .dv-wall img.keep{box-shadow:0 0 0 3px #4ade80,0 0 18px rgba(74,222,128,.7);opacity:1;filter:none}
  .dv-wall img.hot{box-shadow:0 0 0 3px #f87171,0 0 22px rgba(248,113,113,.8);opacity:1;filter:none;
    transform:scale(1.35);z-index:2;position:relative}
  #dv-scan{position:absolute;inset:0;background:rgba(7,11,20,.86);display:flex;flex-direction:column;
    align-items:center;justify-content:center;color:#e2e8f0;opacity:0;transition:opacity .4s;text-align:center}
  #dv-scan.on{opacity:1}
  #dv-scan .hd{font-size:30px;font-weight:700;color:#fff;letter-spacing:-.01em}
  #dv-scan .ft{font-size:20px;color:#94a3b8;margin-top:8px;min-height:28px}
  #dv-scan .ft b{color:#4ade80}
  .dv-quotes{display:flex;flex-direction:column;gap:26px;margin-top:26px;align-items:center}
  .dv-quote{background:#fff;border-radius:10px;padding:14px 16px 12px;box-shadow:0 24px 60px rgba(0,0,0,.55);
    text-align:left;color:#0f172a}
  .dv-quote h4{margin:0 0 8px;font-size:14px;letter-spacing:.06em;text-transform:uppercase;color:#64748b}
  .dv-quote h4 .pg{float:right;margin-left:30px;color:#94a3b8}
  .dv-quote .img{position:relative;display:inline-block}
  .dv-quote img{display:block;border-radius:4px}
  .dv-quote .mark{position:absolute;border:4px solid #dc2626;border-radius:10px;opacity:0;
    transform:scale(1.6);transition:all .45s cubic-bezier(.2,.8,.2,1)}
  .dv-quote .mark.on{opacity:1;transform:none;box-shadow:0 0 0 9999px rgba(15,23,42,.08)}
  #dv-stamp{position:absolute;left:50%;top:44%;transform:translate(-50%,-50%) rotate(-8deg) scale(2.4);
    border:7px solid #dc2626;color:#dc2626;border-radius:14px;padding:10px 30px;font:900 64px Inter,system-ui,sans-serif;
    letter-spacing:.08em;background:rgba(255,255,255,.88);opacity:0;transition:opacity .2s}
  #dv-stamp.on{opacity:1;animation:dv-stamp .35s cubic-bezier(.3,1.6,.5,1) forwards}
  #dv-stamp small{display:block;font-size:20px;letter-spacing:.02em;font-weight:700;text-align:center;color:#7f1d1d}
  @keyframes dv-stamp{to{transform:translate(-50%,-50%) rotate(-8deg) scale(1)}}
  `;
  const arrow = '<svg viewBox="0 0 24 24"><path d="M4 2l16 9.5-7 1.6 4.3 7.6-3 1.7-4.3-7.6L4.6 19z" ' +
    'fill="#0f172a" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  let root;
  let pos = [640, 360];
  const cam = { k: 1, tx: 0, ty: 0 };
  const mount = () => {
    if (root && root.isConnected) return root;
    const style = document.createElement('style');
    style.textContent = css;
    document.documentElement.appendChild(style);
    root = document.createElement('div');
    root.id = 'dv-root';
    // A manual popover sits in the top layer, so captions stay above a modal dialog.
    root.setAttribute('popover', 'manual');
    root.innerHTML = `<div id="dv-spot"></div><div id="dv-card"></div><div id="dv-cap"></div><div id="dv-chain"></div><div id="dv-scan"></div><div id="dv-stamp"></div>` +
      `<div id="dv-cursor">${arrow}</div>`;
    document.documentElement.appendChild(root);
    raise();
    new MutationObserver(raise).observe(document.documentElement,
      { subtree: true, attributes: true, attributeFilter: ['open'] });
    root.querySelector('#dv-cursor').style.transform = `translate(${pos[0]}px,${pos[1]}px)`;
    return root;
  };
  function raise() {
    if (!root || !root.showPopover) return;
    try { if (root.matches(':popover-open')) root.hidePopover(); root.showPopover(); } catch (e) {}
  }
  const $ = sel => mount().querySelector(sel);
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  window.__demo = {
    mount,
    cam,
    async move(x, y, ms = 700) {
      const c = $('#dv-cursor');
      c.style.setProperty('--dv-ms', ms + 'ms');
      c.style.transform = `translate(${x - 4}px,${y - 2}px)`;
      pos = [x - 4, y - 2];
      await sleep(ms);
    },
    ripple(x, y) {
      const r = document.createElement('div');
      r.className = 'dv-ripple';
      r.style.left = x + 'px';
      r.style.top = y + 'px';
      mount().appendChild(r);
      setTimeout(() => r.remove(), 700);
    },
    caption(html, sub = '') {
      const c = $('#dv-cap');
      if (!html) { c.classList.remove('on'); return; }
      c.innerHTML = html + (sub ? `<small>${sub}</small>` : '');
      c.classList.add('on');
    },
    spot(rect, pad = 8) {
      const s = $('#dv-spot');
      if (!rect) { s.classList.remove('on'); return; }
      Object.assign(s.style, {
        left: rect.x - pad + 'px', top: rect.y - pad + 'px',
        width: rect.width + 2 * pad + 'px', height: rect.height + 2 * pad + 'px',
      });
      s.classList.add('on');
    },
    camera(rect, ms = 900) {
      // Zoom the page so rect (in unzoomed CSS px) fills most of the viewport.
      // A modal dialog is in the top layer, where the body's transform does not reach it.
      const dialog = document.querySelector('dialog[open]');
      const b = dialog || document.body;
      if (cam.el && cam.el !== b) cam.el.style.transform = '';
      cam.el = b;
      b.classList.add('dv-cam');
      b.style.setProperty('--dv-cam-ms', ms + 'ms');
      if (dialog) {
        const r = dialog.getBoundingClientRect();
        const k0 = cam.k || 1;
        const left = (r.left - cam.tx) / k0, top = (r.top - cam.ty) / k0;
        dialog.style.transformOrigin = `${-left}px ${-top}px`;
      } else {
        b.style.transformOrigin = '0 0';
      }
      if (!rect) { b.style.transform = ''; Object.assign(cam, { k: 1, tx: 0, ty: 0 }); return; }
      const W = innerWidth, H = innerHeight;
      const k = Math.min(2.0, Math.max(1, Math.min(W / rect.width, H / rect.height) * 0.86));
      const cx = rect.x + rect.width / 2, cy = rect.y + rect.height / 2;
      let tx = W / 2 - cx * k, ty = H / 2 - cy * k;
      tx = Math.min(0, Math.max(W - W * k, tx));
      ty = Math.min(0, Math.max(H - H * k, ty));
      b.style.transform = `translate(${tx}px,${ty}px) scale(${k})`;
      Object.assign(cam, { k, tx, ty });
    },
    card(html) {
      const c = $('#dv-card');
      if (!html) { c.classList.remove('on'); return; }
      c.innerHTML = html;
      c.classList.add('on');
    },
    async count(sel, to, ms = 1400) {
      const el = $('#dv-card').querySelector(sel);
      const t0 = performance.now();
      while (true) {
        const f = Math.min(1, (performance.now() - t0) / ms);
        el.textContent = Math.round(to * (1 - Math.pow(1 - f, 3)));
        if (f >= 1) break;
        await sleep(30);
      }
    },
    async chain(items, tag = '', ms = 650) {
      // items: [{label, sub, tone, arrow}] shown one after another; null hides the strip.
      const c = $('#dv-chain');
      if (!items) { c.classList.remove('on'); return; }
      c.innerHTML = tag ? `<span class="tag">${tag}</span>` : '';
      c.classList.add('on');
      for (const [i, item] of items.entries()) {
        if (i) {
          const a = document.createElement('span');
          a.className = 'arr';
          a.textContent = item.arrow || '←';
          c.appendChild(a);
          await sleep(30);
          a.classList.add('on');
        }
        const pill = document.createElement('span');
        pill.className = 'pill ' + (item.tone || '');
        pill.innerHTML = item.label + (item.sub ? `<small>${item.sub}</small>` : '');
        c.appendChild(pill);
        await sleep(30);
        pill.classList.add('on');
        await sleep(ms);
      }
    },
    wallHtml(urls) {
      return '<div class="dv-wall">' + urls.map((u, i) =>
        `<img data-p="${i + 1}" src="${u}">`).join('') + '</div>';
    },
    async wallIn(scope, ms = 1500) {
      // Reveal the thumbnails of a wall one after another within ms.
      const imgs = [...$(scope).querySelectorAll('.dv-wall img')];
      const step = ms / Math.max(1, imgs.length);
      for (const img of imgs) { img.classList.add('on'); await sleep(step); }
    },
    wallFocus(scope, pages, cls = 'hot') {
      $(scope).querySelectorAll('.dv-wall img').forEach(img => {
        const hit = pages.includes(+img.dataset.p);
        img.classList.toggle(cls, hit);
        img.classList.toggle('dim', !hit);
      });
    },
    async scan(urls, title, foot) {
      // Full-screen triage view: the packet's pages, read four at a time, four chunks at once.
      const s = $('#dv-scan');
      s.innerHTML = `<div class="hd">${title}</div>` + this.wallHtml(urls) + `<div class="ft">${foot}</div>`;
      s.classList.add('on');
      await this.wallIn('#dv-scan', 900);
      const imgs = [...s.querySelectorAll('.dv-wall img')];
      this._scanning = true;
      let chunk = 0;
      const chunks = Math.ceil(imgs.length / 4);
      while (this._scanning) {
        imgs.forEach(img => img.classList.remove('scan'));
        for (let lane = 0; lane < 4; lane++) {
          const c = (chunk + lane * Math.ceil(chunks / 4)) % chunks;
          imgs.slice(c * 4, c * 4 + 4).forEach(img => img.classList.add('scan'));
        }
        chunk = (chunk + 1) % Math.ceil(chunks / 4);
        await sleep(260);
      }
      imgs.forEach(img => img.classList.remove('scan'));
    },
    scanDone(pages, foot) {
      this._scanning = false;
      const s = $('#dv-scan');
      s.querySelectorAll('.dv-wall img').forEach(img => {
        const keep = pages.includes(+img.dataset.p);
        img.classList.remove('scan');
        img.classList.toggle('keep', keep);
        img.classList.toggle('dim', !keep);
      });
      if (foot) s.querySelector('.ft').innerHTML = foot;
    },
    scanOff() { this._scanning = false; $('#dv-scan').classList.remove('on'); },
    async marks(scope, delay = 500) {
      for (const m of $(scope).querySelectorAll('.mark')) { m.classList.add('on'); await sleep(delay); }
    },
    stamp(html) {
      const s = $('#dv-stamp');
      if (!html) { s.classList.remove('on'); return; }
      s.innerHTML = html;
      s.classList.remove('on');
      void s.offsetWidth;
      s.classList.add('on');
    },
    hit(sel) { $('#dv-card').querySelectorAll(sel).forEach(e => e.classList.add('dv-hit')); },
    cursor(show) { $('#dv-cursor').style.opacity = show ? '1' : '0'; },
  };
  if (document.readyState !== 'loading') mount();
  else document.addEventListener('DOMContentLoaded', mount);
})();
