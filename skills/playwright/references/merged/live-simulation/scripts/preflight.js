(() => {
  const res = {
    smallTargets: [],
    autoZoomInputs: [],
    overflow: document.documentElement.scrollWidth > window.innerWidth,
    missingAriaIcons: [],
    reverseTabnabbing: [],
    safeAreaMissing: [],
    vramBlurCount: 0,
    storageLeaks: [],
    nakedDecimals: []
  };

  document.querySelectorAll('*').forEach(el => {
    const s = window.getComputedStyle(el);
    const r = el.getBoundingClientRect();
    const isVisible = r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden';

    // 1. Touch targets < 44px
    if (isVisible && (r.width < 44 || r.height < 44) && (el.tagName === 'BUTTON' || el.getAttribute('role') === 'button' || (el.tagName === 'A' && el.innerText.trim().length < 5))) {
      res.smallTargets.push({ tag: el.tagName, text: el.innerText.trim().slice(0, 25), w: Math.round(r.width), h: Math.round(r.height) });
    }
    // 2. iOS auto-zoom trap (<16px input font size)
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName) && !['hidden', 'checkbox', 'radio'].includes(el.type)) {
      if (parseFloat(s.fontSize) < 15.9) res.autoZoomInputs.push({ name: el.name || el.id, size: s.fontSize });
    }
    // 3. Missing ARIA label on icon buttons
    if (el.tagName === 'BUTTON' && !el.innerText.trim() && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby')) {
      res.missingAriaIcons.push({ html: el.outerHTML.slice(0, 50) });
    }
    // 4. Reverse tabnabbing on target="_blank"
    if (el.tagName === 'A' && el.getAttribute('target') === '_blank' && !el.relList.contains('noopener')) {
      res.reverseTabnabbing.push({ href: el.getAttribute('href') });
    }
    // 5. Missing safe-area-inset on fixed bottom elements
    if (s.position === 'fixed' && s.bottom === '0px' && !s.paddingBottom.includes('safe-area-inset')) {
      res.safeAreaMissing.push({ el: el.className || el.tagName });
    }
    // 6. GPU VRAM backdrop blur count
    if (isVisible && s.backdropFilter && s.backdropFilter !== 'none') res.vramBlurCount++;
  });

  // 7. Storage token & PHI inspection
  ['localStorage', 'sessionStorage'].forEach(st => {
    try {
      for (let i = 0; i < window[st].length; i++) {
        const k = window[st].key(i);
        const v = window[st].getItem(k);
        if (/Bearer |eyJ[a-zA-Z0-9_-]{10,}|password|patient_name|mrn|diagnosis/i.test(k + v)) {
          res.storageLeaks.push({ store: st, key: k });
        }
      }
    } catch(e) {}
  });

  // 8. ISMP Naked decimals (.5) or trailing zeros (5.0)
  document.querySelectorAll('input[type="number"], input[data-clinical-dose]').forEach(inp => {
    if (/^\.\d+$/.test(inp.value) || /^\d+\.0+$/.test(inp.value)) res.nakedDecimals.push({ id: inp.id || inp.name, val: inp.value });
  });

  return res;
})();
