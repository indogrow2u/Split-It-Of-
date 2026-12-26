const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

// 1. Opening Cinema Shutter Wipe (00 -> 100%)
const shutter = document.getElementById('shutter');
const shutterCenter = document.getElementById('shutter-center');
const shutterCount = document.getElementById('shutter-count');

if (reduced || !shutter) {
  document.body.classList.add('loaded');
} else {
  let pct = 0;
  const tick = () => {
    pct = Math.min(100, pct + Math.ceil((100 - pct) * 0.22 + 2));
    if (shutterCount) shutterCount.textContent = `${String(pct).padStart(2, '0')}%`;
    if (pct < 100) {
      setTimeout(tick, 32);
    } else {
      setTimeout(() => {
        shutterCenter?.classList.add('done');
        shutter.classList.add('done');
        document.body.classList.add('loaded');
        setTimeout(() => {
          shutter.remove();
          shutterCenter?.remove();
        }, 950);
      }, 120);
    }
  };
  tick();
}

// 2. Custom Magnetic Cursor Ring
const cursor = document.getElementById('cursor-ring');
if (cursor && !reduced && window.matchMedia('(pointer: fine)').matches) {
  let cx = window.innerWidth / 2;
  let cy = window.innerHeight / 2;
  let tx = cx;
  let ty = cy;

  window.addEventListener(
    'pointermove',
    (e) => {
      tx = e.clientX;
      ty = e.clientY;
      cursor.classList.add('active');
    },
    { passive: true }
  );

  const follow = () => {
    cx += (tx - cx) * 0.18;
    cy += (ty - cy) * 0.18;
    cursor.style.left = `${cx}px`;
    cursor.style.top = `${cy}px`;
    requestAnimationFrame(follow);
  };
  follow();

  document.querySelectorAll('[data-cursor]').forEach((el) => {
    el.addEventListener('pointerenter', () => {
      cursor.classList.add('labeled');
      cursor.textContent = el.dataset.cursor;
    });
    el.addEventListener('pointerleave', () => {
      cursor.classList.remove('labeled');
      cursor.textContent = '';
    });
  });
}

// 3. Full-Bleed Live Lens Aperture & Reactive Signal Canvas in Hero
const canvas = document.getElementById('lens-canvas');
const hudCoords = document.getElementById('hud-coords');
if (canvas && !reduced) {
  const ctx = canvas.getContext('2d');
  let w = 0;
  let h = 0;
  let mx = 0.52;
  let my = 0.45;
  let smx = mx;
  let smy = my;

  const resize = () => {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = canvas.clientWidth;
    h = canvas.clientHeight;
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  resize();
  window.addEventListener('resize', resize);

  window.addEventListener(
    'pointermove',
    (e) => {
      mx = e.clientX / Math.max(1, window.innerWidth);
      my = e.clientY / Math.max(1, window.innerHeight);
      if (hudCoords) {
        hudCoords.textContent = `X:${String(Math.round(mx * 1920)).padStart(4, '0')} Y:${String(Math.round(my * 1080)).padStart(4, '0')}`;
      }
    },
    { passive: true }
  );

  let t = 0;
  const draw = () => {
    t += 0.008;
    smx += (mx - smx) * 0.05;
    smy += (my - smy) * 0.05;
    ctx.clearRect(0, 0, w, h);

    // Subtle full-bleed technical grid
    const gap = 80;
    ctx.strokeStyle = 'rgba(255,255,255,0.04)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = 0; x < w; x += gap) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
    }
    for (let y = 0; y < h; y += gap) {
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
    }
    ctx.stroke();

    // Rotating optical aperture rings reacting to cursor
    const cx = w * (0.28 + smx * 0.44);
    const cy = h * (0.28 + smy * 0.38);
    const rings = [
      { r: Math.min(w, h) * 0.42, speed: 0.4, dash: [4, 14], alpha: 0.14 },
      { r: Math.min(w, h) * 0.31, speed: -0.65, dash: [36, 18], alpha: 0.18 },
      { r: Math.min(w, h) * 0.21, speed: 0.9, dash: [2, 8], alpha: 0.22 },
    ];
    rings.forEach((ring) => {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(t * ring.speed);
      ctx.strokeStyle = `rgba(255,255,255,${ring.alpha})`;
      ctx.setLineDash(ring.dash);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(0, 0, ring.r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    });

    // Cinema tally-red crosshair center
    ctx.strokeStyle = 'rgba(217,56,30,0.65)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx - 18, cy);
    ctx.lineTo(cx + 18, cy);
    ctx.moveTo(cx, cy - 18);
    ctx.lineTo(cx, cy + 18);
    ctx.stroke();

    // Live audio/scene-delta oscilloscope wave across bottom
    ctx.beginPath();
    const baseY = h * 0.84;
    for (let x = 0; x <= w; x += 6) {
      const norm = x / w;
      const env = Math.sin(norm * Math.PI);
      const y =
        baseY +
        Math.sin(norm * 22 + t * 8) * 18 * env +
        Math.sin(norm * 54 - t * 14) * 9 * env +
        Math.cos(norm * 9 + t * 4) * 26 * (0.2 + Math.abs(norm - smx) * 0.3);
      if (x === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = 'rgba(217,56,30,0.34)';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    requestAnimationFrame(draw);
  };
  draw();
}

// 4. Scroll progress rail + hero parallax depth + non-stop 60fps ticker
const railFill = document.getElementById('rail-fill');
const kineticTrack = document.getElementById('kinetic-track');
const heroCenter = document.querySelector('.hero-center');
let lastScrollY = window.scrollY;
let scrollBoost = 0;

const onScroll = () => {
  const y = window.scrollY;
  const max = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
  if (railFill) railFill.style.width = `${Math.min(100, (y / max) * 100)}%`;
  const delta = Math.abs(y - lastScrollY);
  lastScrollY = y;
  scrollBoost = Math.min(5, scrollBoost + delta * 0.04);
  if (heroCenter && !reduced && y < window.innerHeight) {
    const p = y / Math.max(1, window.innerHeight);
    heroCenter.style.transform = `translate3d(0, ${(p * 48).toFixed(1)}px, 0) scale(${(1 - p * 0.035).toFixed(3)})`;
    heroCenter.style.opacity = String(Math.max(0.25, 1 - p * 0.72));
  }
};
onScroll();
window.addEventListener('scroll', onScroll, { passive: true });

// Keyboard shortcut: press 1 / 2 / 3 to switch inspector tabs
document.addEventListener('keydown', (e) => {
  if (['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) return;
  if (e.key === '1' || e.key === '2' || e.key === '3') {
    const idx = Number(e.key) - 1;
    if (typeof activateInsTab === 'function' && insTabs[idx]) {
      if (insAutoTimer) {
        clearInterval(insAutoTimer);
        insAutoTimer = setInterval(() => activateInsTab(insIdx + 1, true), 5000);
      }
      activateInsTab(idx, true);
    }
  }
});

// Download feedback toast
const dlToast = document.getElementById('dl-toast');
let toastTimer = null;
document.querySelectorAll('a[download]').forEach((link) => {
  link.addEventListener('click', () => {
    if (!dlToast) return;
    dlToast.classList.add('show');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => dlToast.classList.remove('show'), 3600);
  });
});

if (kineticTrack && !reduced) {
  let offset = 0;
  let lastTs = performance.now();
  const loopTicker = (now) => {
    const dt = Math.min(50, now - lastTs) / 16.667;
    lastTs = now;
    const halfWidth = kineticTrack.scrollWidth / 2;
    if (halfWidth > 0) {
      offset -= (0.95 + scrollBoost) * dt;
      scrollBoost *= 0.92;
      if (Math.abs(offset) >= halfWidth) {
        offset += halfWidth;
      }
      kineticTrack.style.transform = `translate3d(${offset.toFixed(2)}px, 0, 0)`;
    }
    requestAnimationFrame(loopTicker);
  };
  requestAnimationFrame(loopTicker);
}

// 5. Live 24fps broadcast timecode
const clockEl = document.getElementById('live-clock');
if (clockEl && !reduced) {
  let frame = 0;
  const pad = (n) => String(n).padStart(2, '0');
  setInterval(() => {
    frame = (frame + 1) % (24 * 408);
    const ff = frame % 24;
    const total = Math.floor(frame / 24);
    clockEl.textContent = `${pad(Math.floor(total / 3600))}:${pad(Math.floor(total / 60) % 60)}:${pad(total % 60)}:${pad(ff)}`;
  }, 42);
}

// 6. Interactive Filmstrip Scrubber
const frames = [
  { t: '00:00', d: 0.14, kept: true, note: 'Opening frame — wide studio shot' },
  { t: '00:24', d: 0.03, kept: false, note: 'Near-duplicate — skipped before VLM' },
  { t: '00:48', d: 0.22, kept: true, note: 'Scene change detected — title card' },
  { t: '01:12', d: 0.04, kept: false, note: 'Static hold — timestamp preserved' },
  { t: '01:36', d: 0.18, kept: true, note: 'Camera angle switch — group frame' },
  { t: '02:00', d: 0.06, kept: false, note: 'Gradual motion below 0.10 threshold' },
  { t: '02:24', d: 0.12, kept: true, note: 'Coverage frame — solo foreground' },
  { t: '02:48', d: 0.29, kept: true, note: 'Hard cut — new attire & formation' },
  { t: '03:12', d: 0.05, kept: false, note: 'Repeated background — merged note' },
  { t: '03:36', d: 0.19, kept: true, note: 'Scene change — trio choreography' },
  { t: '04:00', d: 0.04, kept: false, note: 'Near-identical thumbnail — deduped' },
  { t: '04:24', d: 0.24, kept: true, note: 'Scene change — red/black sequence' },
  { t: '04:48', d: 0.07, kept: false, note: 'Continuous shot — covered by anchor' },
  { t: '05:12', d: 0.16, kept: true, note: 'OCR text hit — signage recorded' },
  { t: '06:00', d: 0.21, kept: true, note: 'Scene change — group return' },
  { t: '06:48', d: 0.13, kept: true, note: 'Final observed frame — end of timeline' },
];
const strip = document.getElementById('filmstrip');
const scrubStage = document.getElementById('scrubber-stage');
const scrubHead = document.getElementById('scrub-head');
const scrubNote = document.getElementById('scrub-note');
const scrubDelta = document.getElementById('scrub-delta');

if (strip) {
  strip.innerHTML = frames
    .map(
      (f) => `
      <div class="frame-cell ${f.kept ? 'kept' : ''}" style="--delta:${Math.round(f.d * 290)}%">
        <span class="tag">${f.kept ? 'KEPT' : 'SKIP'}</span>
        <span class="num">${f.t}</span>
      </div>`
    )
    .join('');
}

const cells = strip ? Array.from(strip.querySelectorAll('.frame-cell')) : [];
let autoScrub = !reduced;
let scrubPct = 0.12;
const setScrub = (pct) => {
  const c = Math.max(0, Math.min(0.999, pct));
  const idx = Math.floor(c * frames.length);
  const f = frames[idx];
  if (scrubHead) {
    scrubHead.style.left = `${(c * 100).toFixed(2)}%`;
    scrubHead.setAttribute('data-tc', `${f.t}:00`);
  }
  if (scrubNote) scrubNote.textContent = f.note;
  if (scrubDelta) scrubDelta.textContent = `Δ ${f.d.toFixed(2)} ${f.kept ? '→ KEPT' : '→ DEDUPED'}`;
  cells.forEach((cell, i) => cell.classList.toggle('active', i === idx));
};
if (scrubStage) {
  const move = (e) => {
    autoScrub = false;
    const r = scrubStage.getBoundingClientRect();
    setScrub((e.clientX - r.left) / Math.max(1, r.width));
  };
  scrubStage.addEventListener('pointermove', move);
  scrubStage.addEventListener('pointerdown', move);
  scrubStage.addEventListener('pointerleave', () => {
    if (!reduced) autoScrub = true;
  });
}
setScrub(scrubPct);
if (!reduced) {
  setInterval(() => {
    if (!autoScrub) return;
    scrubPct = (scrubPct + 0.004) % 1;
    setScrub(scrubPct);
  }, 45);
}

// 7. Interactive Inspector Tabs with auto-cycling timer bar + re-triggered row cascade
const insTabs = Array.from(document.querySelectorAll('.ins-tab'));
const insPanes = document.querySelectorAll('.ins-pane');
let insIdx = 0;
let insAutoTimer = null;

function activateInsTab(index, restartAuto = true) {
  insIdx = index % insTabs.length;
  const target = insTabs[insIdx];
  const id = target.dataset.tab;
  insTabs.forEach((t) => {
    const on = t === target;
    t.classList.toggle('active', on);
    t.classList.remove('auto-progress');
    t.setAttribute('aria-selected', String(on));
  });
  if (!reduced && restartAuto) {
    void target.offsetWidth;
    target.classList.add('auto-progress');
  }
  insPanes.forEach((p) => {
    p.classList.remove('active');
    if (p.id === `ins-${id}`) {
      void p.offsetWidth;
      p.classList.add('active');
    }
  });
}

if (insTabs.length > 0) {
  activateInsTab(0, true);
  if (!reduced) {
    insAutoTimer = setInterval(() => activateInsTab(insIdx + 1, true), 5000);
  }
  insTabs.forEach((btn, i) => {
    btn.addEventListener('click', () => {
      if (insAutoTimer) {
        clearInterval(insAutoTimer);
        insAutoTimer = setInterval(() => activateInsTab(insIdx + 1, true), 5000);
      }
      activateInsTab(i, true);
    });
  });
}

// 8. Magnetic CTA buttons
if (!reduced) {
  document.querySelectorAll('.btn-hero').forEach((btn) => {
    btn.addEventListener('pointermove', (e) => {
      const r = btn.getBoundingClientRect();
      const dx = (e.clientX - (r.left + r.width / 2)) * 0.14;
      const dy = (e.clientY - (r.top + r.height / 2)) * 0.18;
      btn.style.transform = `translate(${dx.toFixed(1)}px, ${dy.toFixed(1)}px)`;
    });
    btn.addEventListener('pointerleave', () => {
      btn.style.transform = 'translate(0, 0)';
    });
  });
}

// 9. Smooth FAQ Accordion
document.querySelectorAll('.faq-item').forEach((item) => {
  const trigger = item.querySelector('.faq-trigger');
  trigger?.addEventListener('click', () => {
    const open = !item.classList.contains('open');
    document.querySelectorAll('.faq-item.open').forEach((o) => {
      o.classList.remove('open');
      o.querySelector('.faq-trigger')?.setAttribute('aria-expanded', 'false');
    });
    if (open) {
      item.classList.add('open');
      trigger.setAttribute('aria-expanded', 'true');
    }
  });
});

// 10. Scroll Reveal + Monospace Text Decode on Entry
const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/+-';
const scramble = (el) => {
  const final = el.dataset.decode || el.textContent;
  let step = 0;
  const id = setInterval(() => {
    el.textContent = final
      .split('')
      .map((ch, i) => (ch === ' ' || i < step ? ch : chars[Math.floor(Math.random() * chars.length)]))
      .join('');
    step += 0.65;
    if (step >= final.length) {
      el.textContent = final;
      clearInterval(id);
    }
  }, 24);
};

const reveals = document.querySelectorAll('.reveal');
if ('IntersectionObserver' in window) {
  const obs = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('in');
          if (!reduced) {
            entry.target.querySelectorAll('[data-decode]').forEach(scramble);
          }
          obs.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.12 }
  );
  reveals.forEach((el) => obs.observe(el));
} else {
  reveals.forEach((el) => el.classList.add('in'));
}

// 11. Copy button
document.querySelectorAll('.copy-btn').forEach((btn) => {
  btn.addEventListener('click', async () => {
    const el = document.getElementById(btn.dataset.copy);
    if (!el) return;
    try {
      await navigator.clipboard.writeText(el.textContent.trim());
    } catch {
      const ta = document.createElement('textarea');
      ta.value = el.textContent.trim();
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    const prev = btn.textContent;
    btn.classList.add('copied');
    btn.textContent = 'COPIED';
    setTimeout(() => {
      btn.classList.remove('copied');
      btn.textContent = prev;
    }, 1600);
  });
});
