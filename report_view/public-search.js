(() => {
  const form = document.getElementById('stock-search');
  const input = form.querySelector('input');
  const list = document.getElementById('stock-search-suggestions');
  const companies = Object.entries(JSON.parse(document.getElementById('stock-search-directory').textContent));
  const language = document.documentElement.lang === 'en' ? 'en' : 'zh';
  let active = -1;

  function close() {
    active = -1;
    list.hidden = true;
    input.removeAttribute('aria-activedescendant');
    input.setAttribute('aria-expanded', 'false');
  }

  function suggest() {
    close();
    list.replaceChildren();
    const query = input.value.trim().toLowerCase();
    for (const [code, name] of companies) {
      if (!code.includes(query) && !name.toLowerCase().includes(query)) continue;
      const option = document.createElement('div');
      option.id = 'stock-option-' + code;
      option.dataset.code = code;
      option.className = 'stock-suggestion';
      option.setAttribute('role', 'option');
      option.setAttribute('aria-selected', 'false');
      const ticker = document.createElement('small');
      ticker.textContent = code;
      option.append(document.createTextNode(name), ticker);
      list.append(option);
      if (list.childElementCount === 8) break;
    }
    list.hidden = !list.childElementCount;
    input.setAttribute('aria-expanded', String(!list.hidden));
  }

  function openStock(code) {
    window.location.assign('/stocks/' + encodeURIComponent(code) + '/balance-sheet?lang=' + language);
  }

  input.addEventListener('focus', suggest);
  input.addEventListener('input', () => {
    input.setCustomValidity('');
    suggest();
  });
  input.addEventListener('keydown', event => {
    if (event.isComposing) return;
    if (event.key === 'Enter' && active >= 0) {
      event.preventDefault();
      openStock(list.children[active].dataset.code);
      return;
    }
    if (event.key === 'Escape') { close(); return; }
    if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
    event.preventDefault();
    if (list.hidden) suggest();
    const options = list.children;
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
  form.addEventListener('submit', event => {
    event.preventDefault();
    const query = input.value.trim();
    const code = active >= 0 ? list.children[active].dataset.code
      : /^\d{6}$/.test(query) ? query
      : companies.find(([, name]) => name.toLowerCase() === query.toLowerCase())?.[0];
    if (code) { openStock(code); return; }
    input.setCustomValidity(language === 'en' ? 'Enter a six-digit stock code or select a company.' : '请输入六位股票代码，或从列表中选择公司。');
    input.reportValidity();
  });
})();
