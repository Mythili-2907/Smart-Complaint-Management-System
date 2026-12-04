(() => {
  const body = document.body;
  const themeButton = document.querySelector('[data-theme-toggle]');
  const savedTheme = localStorage.getItem('smartcare-theme');
  if (savedTheme === 'dark') body.classList.add('dark-mode');
  const refreshThemeLabel = () => {
    if (themeButton) {
      const dark = body.classList.contains('dark-mode');
      themeButton.textContent = dark ? '☀' : '☾';
      themeButton.setAttribute('aria-label', dark ? 'Switch to light mode' : 'Switch to dark mode');
    }
  };
  refreshThemeLabel();
  themeButton?.addEventListener('click', () => {
    body.classList.toggle('dark-mode');
    localStorage.setItem('smartcare-theme', body.classList.contains('dark-mode') ? 'dark' : 'light');
    refreshThemeLabel();
  });

  const navToggle = document.querySelector('[data-nav-toggle]');
  const nav = document.querySelector('[data-nav]');
  navToggle?.addEventListener('click', () => {
    const open = nav.classList.toggle('nav-open');
    navToggle.setAttribute('aria-expanded', String(open));
  });
  document.querySelectorAll('[data-dismiss]').forEach(button => button.addEventListener('click', () => button.closest('.alert')?.remove()));

  document.querySelectorAll('[data-counter-for]').forEach(counter => {
    const target = document.getElementById(counter.dataset.counterFor);
    if (!target) return;
    const update = () => { counter.textContent = `${target.value.length} / ${target.maxLength}`; };
    target.addEventListener('input', update); update();
  });

  document.querySelectorAll('[data-confirm]').forEach(form => form.addEventListener('submit', event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  }));

  document.querySelectorAll('[data-copy]').forEach(button => button.addEventListener('click', async () => {
    const value = button.dataset.copy;
    const message = document.querySelector('[data-copy-message]');
    try {
      await navigator.clipboard.writeText(value);
      if (message) message.textContent = 'Tracking ID copied to clipboard.';
      button.textContent = 'Copied ✓';
    } catch (_) {
      const selection = document.getElementById('tracking-id');
      if (selection) {
        const range = document.createRange(); range.selectNodeContents(selection);
        const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      }
      if (message) message.textContent = 'Select and copy the tracking ID shown above.';
    }
  }));

  const suggestButton = document.querySelector('[data-suggest-category]');
  suggestButton?.addEventListener('click', async () => {
    const description = document.getElementById('description')?.value || '';
    const output = document.querySelector('[data-category-suggestion]');
    if (description.trim().length < 5) {
      if (output) output.textContent = 'Please describe the issue first.';
      return;
    }
    suggestButton.disabled = true;
    suggestButton.textContent = 'Checking…';
    try {
      const response = await fetch('/api/classify', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ description })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Could not suggest a category.');
      const categoryField = document.getElementById('complaint');
      if (categoryField) categoryField.value = data.category;
      if (output) output.textContent = `Suggested: ${data.category} · ${data.priority} priority. Please verify.`;
    } catch (error) {
      if (output) output.textContent = error.message || 'Suggestion unavailable. Choose a category manually.';
    } finally {
      suggestButton.disabled = false;
      suggestButton.textContent = 'Suggest category from description';
    }
  });

  const geoButton = document.querySelector('[data-geolocate]');
  geoButton?.addEventListener('click', () => {
    const message = document.querySelector('[data-geo-message]');
    if (!navigator.geolocation) {
      if (message) message.textContent = 'Location is not supported by this browser.';
      return;
    }
    geoButton.disabled = true; geoButton.textContent = 'Getting location…';
    navigator.geolocation.getCurrentPosition(position => {
      document.getElementById('latitude').value = position.coords.latitude.toFixed(6);
      document.getElementById('longitude').value = position.coords.longitude.toFixed(6);
      if (message) message.textContent = 'Approximate coordinates added. You can still submit without them.';
      geoButton.disabled = false; geoButton.textContent = 'Location added ✓';
    }, () => {
      if (message) message.textContent = 'Could not access location. Check browser permission or enter the area manually.';
      geoButton.disabled = false; geoButton.textContent = 'Try location again';
    }, { enableHighAccuracy: false, timeout: 8000, maximumAge: 60000 });
  });
})();
