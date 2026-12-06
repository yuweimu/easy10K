(() => {
  const form = document.getElementById('stock-search');
  const input = form.querySelector('input');
  const list = document.getElementById('stock-search-suggestions');
  const language = document.documentElement.lang === 'en' ? 'en' : 'zh';
  const recentStocksKey = 'easy10k.recentStocks';
  let active = -1;
  let matches = [];
  let requestId = 0;

  function close() {
    requestId += 1;
    active = -1;
    matches = [];
    list.hidden = true;
    list.replaceChildren();
    input.removeAttribute('aria-activedescendant');
    input.setAttribute('aria-expanded', 'false');
  }

  function loadRecentCodes() {
    try {
      const stored = JSON.parse(localStorage.getItem(recentStocksKey) || '[]');
      return Array.isArray(stored)
        ? stored.filter(code => typeof code === 'string' && /^\d{6}$/.test(code)).slice(0, 8)
        : [];
    } catch (_) {
      return [];
    }
  }

  function rememberStock(code) {
    try {
      const recent = loadRecentCodes().filter(item => item !== code);
      localStorage.setItem(recentStocksKey, JSON.stringify([code, ...recent].slice(0, 10)));
    } catch (_) {
      // Recent-stock suggestions are optional when browser storage is unavailable.
    }
  }

  function render(stocks, showRecentHeading = false) {
    matches = stocks;
    list.replaceChildren();
    if (showRecentHeading && stocks.length) {
      const heading = document.createElement('div');
      heading.className = 'stock-suggestion-heading';
      heading.textContent = language === 'en' ? 'Recently viewed' : '最近访问';
      list.append(heading);
    }
    for (const stock of stocks) {
      const option = document.createElement('div');
      option.id = 'stock-option-' + stock.code;
      option.dataset.code = stock.code;
      option.className = 'stock-suggestion';
      option.setAttribute('role', 'option');
      option.setAttribute('aria-selected', 'false');
      const ticker = document.createElement('small');
      ticker.textContent = stock.code;
      option.append(document.createTextNode(stock.name), ticker);
      list.append(option);
    }
    list.hidden = !list.childElementCount;
    input.setAttribute('aria-expanded', String(!list.hidden));
  }

  async function suggest() {
    const query = input.value.trim();
    close();
    const recentCodes = query ? [] : loadRecentCodes();
    if (!query && !recentCodes.length) return;

    const thisRequest = requestId;
    try {
      const searchParams = new URLSearchParams({ text: query, count: '8' });
      if (recentCodes.length) searchParams.set('recent', recentCodes.join(','));
      const response = await fetch(`/api/stock-search?${searchParams.toString()}`, {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) return;
      const payload = await response.json();
      if (thisRequest !== requestId || input.value.trim() !== query) return;
      render(Array.isArray(payload.stocks) ? payload.stocks : [], !query);
    } catch (_) {
      if (thisRequest === requestId) render([]);
    }
  }

  function openStock(code) {
    rememberStock(code);
    window.location.assign('/stocks/' + encodeURIComponent(code) + '/balance-sheet?lang=' + language);
  }

  input.addEventListener('focus', suggest);
  input.addEventListener('input', () => {
    input.setCustomValidity('');
    suggest();
  });
  input.addEventListener('keydown', event => {
    if (event.isComposing) return;
    if (event.key === 'Enter' && active >= 0 && matches[active]) {
      event.preventDefault();
      openStock(matches[active].code);
      return;
    }
    if (event.key === 'Escape') { close(); return; }
    if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
    event.preventDefault();
    const options = list.querySelectorAll('[role="option"]');
    if (!options.length) return;
    if (active >= 0) options[active].setAttribute('aria-selected', 'false');
    active = event.key === 'ArrowDown' ? (active + 1) % options.length
      : (active <= 0 ? options.length - 1 : active - 1);
    options[active].setAttribute('aria-selected', 'true');
    input.setAttribute('aria-activedescendant', options[active].id);
    options[active].scrollIntoView({ block: 'nearest' });
  });
  list.addEventListener('mousedown', event => event.preventDefault());
  list.addEventListener('click', event => {
    const option = event.target.closest('[data-code]');
    if (option) openStock(option.dataset.code);
  });
  form.addEventListener('focusout', event => {
    if (!form.contains(event.relatedTarget)) close();
  });
  document.addEventListener('pointerdown', event => {
    if (!form.contains(event.target)) close();
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const query = input.value.trim();
    if (active >= 0 && matches[active]) {
      openStock(matches[active].code);
      return;
    }
    if (/^\d{6}$/.test(query)) {
      openStock(query);
      return;
    }
    try {
      const response = await fetch(`/api/stock-search?text=${encodeURIComponent(query)}&count=8`, {
        headers: { Accept: 'application/json' },
      });
      const stocks = response.ok ? (await response.json()).stocks : [];
      const exact = stocks?.find(stock => stock.name.toLowerCase() === query.toLowerCase());
      if (exact) { openStock(exact.code); return; }
    } catch (_) {
      // Use the same validation message when the search endpoint is unavailable.
    }
    input.setCustomValidity(language === 'en' ? 'Enter a six-digit stock code or select a company.' : '请输入六位股票代码，或从列表中选择公司。');
    input.reportValidity();
  });
})();
