// Refresh only the daily screen. Keep board searches, scroll position and open reports intact.
(() => {
  const panel = document.querySelector('#daily-screen');
  const picker = () => panel.querySelector('#daily-date');
  let previous = null;
  let pending;
  let displayed = picker().value;
  async function refresh() {
    const day = picker().value;
    pending?.abort();
    const request = pending = new AbortController();
    const timer = setTimeout(() => request.abort(), 15000);
    try {
      const reply = await fetch('/daily?day=' + encodeURIComponent(day), {
        cache: 'no-store', signal: request.signal, redirect: 'error'
      });
      if (!reply.ok) throw Error();
      const markup = await reply.text();
      if (pending !== request) return;
      if (markup !== previous) {
        const open = [...panel.querySelectorAll('details[open]')].map(box => box.id);
        const focus = document.activeElement === picker();
        const template = document.createElement('template');
        template.innerHTML = markup;
        if (!template.content.querySelector('#daily-date')) throw Error();
        panel.replaceChildren(template.content);
        for (const id of open) {
          const detail = document.getElementById(id);
          if (detail) detail.open = true;
        }
        if (focus) picker().focus({preventScroll:true});
        previous = markup;
        displayed = picker().value;
      }
      panel.querySelector('.daily-refresh').textContent = 'Auto · 60s';
    } catch {
      if (pending !== request) return;
      picker().value = displayed;
      panel.querySelector('.daily-refresh').textContent = 'Refresh failed · retrying';
    } finally {
      clearTimeout(timer);
    }
  }
  panel.addEventListener('change', event => {
    if (event.target === picker()) refresh();
  });
  setInterval(() => { if (!document.hidden) refresh(); }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
})();
