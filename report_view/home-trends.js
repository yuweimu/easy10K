(() => {
  const root = document.getElementById('home-trends');
  if (!root) return;
  const language = document.documentElement.lang === 'en' ? 'en' : 'zh';
  const t = (zh, en) => language === 'en' ? en : zh;
  const initial = JSON.parse(document.getElementById('home-trend-data').textContent);
  const shuffle = document.getElementById('home-trend-shuffle');
  const shuffleLabel = shuffle.querySelector('[data-shuffle-label]');
  const status = document.getElementById('home-trend-status');
  const grid = root.querySelector('.home-trend-grid');
  const dataSection = root.querySelector('.home-trend-data');
  const empty = root.querySelector('.home-trend-empty');
  const cards = [
    { key: 'revenue', growth: 'revenue_growth_pct', title: t('营业收入', 'Revenue'), statement: 'income-statement',
      series: [{ key: 'revenue', label: t('营业收入', 'Revenue'), color: 'var(--accent)' }] },
    { key: 'net_profit', growth: 'net_profit_growth_pct', title: t('净利润', 'Net profit'), statement: 'income-statement',
      series: [{ key: 'net_profit', label: t('净利润', 'Net profit'), color: 'var(--accent)' }] },
    { key: 'free_cash_flow', growth: 'free_cash_flow_growth_pct', title: t('自由现金流', 'Free cash flow'), statement: 'cash-flow-statement',
      series: [{ key: 'operating_cash_flow', label: t('经营现金流', 'Operating cash flow'), color: 'var(--chart-operating)' },
               { key: 'free_cash_flow', label: t('自由现金流', 'Free cash flow'), color: 'var(--accent)' }] },
  ];
  let currentCompany = null;
  let canSwitch = initial.can_switch === true;
  let loading = false;

  function numeric(raw) {
    if (raw === null || raw === undefined || raw === '') return null;
    const value = Number(String(raw).replaceAll(',', ''));
    return Number.isFinite(value) ? value : null;
  }

  // Format the saved decimal string exactly, truncating toward zero after scaling.
  function formatAmount(raw, power = 0) {
    if (numeric(raw) === null) return '—';
    const match = String(raw).replaceAll(',', '').match(/^(-?)(\d+)(?:\.(\d+))?$/);
    if (!match) return '—';
    const cents = BigInt(match[2]) * 100n + BigInt(((match[3] || '') + '00').slice(0, 2));
    const scaled = cents / (10n ** BigInt(power));
    const whole = (scaled / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    const fraction = (scaled % 100n).toString().padStart(2, '0');
    return `${match[1] && scaled !== 0n ? '-' : ''}${whole}.${fraction}`;
  }

  function unitFor(reports, series) {
    const maximum = Math.max(0, ...reports.flatMap(report => series.map(item => Math.abs(numeric(report[item.key]) || 0))));
    if (language === 'en') {
      return maximum >= 1000000000 ? { label: 'CNY bn', power: 9, divisor: 1000000000 }
        : maximum >= 1000000 ? { label: 'CNY m', power: 6, divisor: 1000000 }
        : maximum >= 1000 ? { label: 'CNY k', power: 3, divisor: 1000 }
        : { label: 'CNY', power: 0, divisor: 1 };
    }
    return maximum >= 100000000 ? { label: '亿元', power: 8, divisor: 100000000 }
      : maximum >= 10000 ? { label: '万元', power: 4, divisor: 10000 }
      : { label: '元', power: 0, divisor: 1 };
  }

  function svgNode(tag, attributes, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, String(value)));
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function niceStep(range) {
    const rough = range / 3;
    const magnitude = 10 ** Math.floor(Math.log10(rough));
    const fraction = rough / magnitude;
    return (fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10) * magnitude;
  }

  function drawChart(svg, company, config, unit) {
    const reports = company.reports;
    const width = Math.max(160, svg.clientWidth || 320);
    const height = svg.clientHeight || 150;
    const left = width < 240 ? 38 : 48, right = 10, top = 28, bottom = 28;
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('aria-label', t(`${company.stock_name}，${config.title}年度趋势，单位${unit.label}`,
      `${company.stock_name}, ${config.title} annual trend, ${unit.label}`));
    svg.replaceChildren();

    const values = reports.flatMap(report => config.series.map(series => numeric(report[series.key])))
      .filter(value => value !== null).map(value => value / unit.divisor);
    const minimum = Math.min(0, ...values);
    const maximum = Math.max(0, ...values);
    const step = niceStep(maximum - minimum || 1);
    const axisMin = Math.floor(minimum / step) * step;
    const axisMax = Math.ceil(maximum / step) * step || step;
    const y = value => top + (axisMax - value) / (axisMax - axisMin) * plotHeight;
    const zeroY = y(0);
    const axisRight = width - right;
    svg.append(svgNode('text', { x: left, y: 14, class: 'home-chart-unit' }, `单位：${unit.label}`));
    svg.append(svgNode('line', { x1: left, y1: top, x2: left, y2: height - bottom, class: 'home-chart-axis' }));
    for (let tick = axisMin; tick <= axisMax + step / 10; tick += step) {
      const position = y(tick);
      svg.append(svgNode('line', { x1: left, y1: position, x2: axisRight, y2: position,
        class: Math.abs(tick) < step / 10 ? 'home-chart-axis' : 'home-chart-grid' }));
      svg.append(svgNode('text', { x: left - 8, y: position + 4, 'text-anchor': 'end',
        'font-size': 11 }, formatAmount(tick.toFixed(8)).replace(/\.00$/, '')));
    }

    const groupWidth = plotWidth / reports.length;
    const shortYears = width < 240 || groupWidth < 30;
    const labelStep = Math.max(1, Math.ceil((shortYears ? 18 : 32) / groupWidth));
    reports.forEach((report, index) => {
      const center = left + groupWidth * (index + .5);
      const lastIndex = reports.length - 1;
      if (index === 0 || index === lastIndex || (index % labelStep === 0 && lastIndex - index >= labelStep)) {
        svg.append(svgNode('text', { x: center, y: height - 11, 'text-anchor': 'middle',
          'font-size': 11 }, report.reporting_date.slice(shortYears ? 2 : 0, 4)));
      }
    });
    config.series.forEach((series, seriesIndex) => {
      const points = reports.map((report, index) => {
        const raw = report[series.key];
        const value = numeric(raw);
        return value === null ? null : {
          x: left + groupWidth * (index + .5),
          y: y(value / unit.divisor),
          value,
          raw,
          year: report.reporting_date.slice(0, 4),
        };
      });
      const validPoints = points.filter(point => point !== null);
      if (validPoints.length > 1) {
        const linePath = validPoints.map((point, index) =>
          `${index === 0 ? 'M' : 'L'} ${point.x} ${point.y}`).join(' ');
        const areaPath = `${linePath} L ${validPoints[validPoints.length - 1].x} ${zeroY} L ${validPoints[0].x} ${zeroY} Z`;
        const gradientId = `home-trend-gradient-${config.key}-${seriesIndex}`;
        const defs = svg.querySelector('defs') || svg.insertBefore(svgNode('defs', {}), svg.firstChild);
        const gradient = svgNode('linearGradient', { id: gradientId, x1: '0', x2: '0', y1: '0', y2: '1' });
        gradient.append(svgNode('stop', { offset: '0%', 'stop-color': series.color, 'stop-opacity': '.22' }));
        gradient.append(svgNode('stop', { offset: '100%', 'stop-color': series.color, 'stop-opacity': '.02' }));
        defs.append(gradient);
        svg.append(svgNode('path', { class: 'home-chart-area', d: areaPath, fill: `url(#${gradientId})` }));
        svg.append(svgNode('path', { class: 'home-chart-line', d: linePath, stroke: series.color }));
      }
      points.forEach((point, index) => {
        if (!point) return;
        const label = t(`${point.year} 年${series.label}：${formatAmount(point.raw)} 元`,
          `${point.year} ${series.label}: CNY ${formatAmount(point.raw)}`);
        const circle = svgNode('circle', { class: 'home-chart-point', cx: point.x, cy: point.y,
          r: 3.5, stroke: series.color, tabindex: 0, role: 'img', 'aria-label': label });
        circle.append(svgNode('title', {}, label));
        svg.append(circle);
        if (config.series.length === 1 || index === points.length - 1) {
          const labelY = point.y < top + 18 ? point.y + 17 : point.y - 10 - seriesIndex * 12;
          svg.append(svgNode('text', { class: 'home-chart-point-label', x: point.x, y: labelY,
            'text-anchor': 'middle' }, formatAmount(point.raw, unit.power)));
        }
      });
    });
  }

  function renderDataTable(company) {
    const body = root.querySelector('tbody');
    body.replaceChildren();
    root.querySelector('caption').textContent = t(`${company.stock_name}（${company.stock_code}）年度数据 · 单位：元`,
      `${company.stock_name} (${company.stock_code}) · Annual data · CNY`);
    company.reports.forEach(report => {
      const row = document.createElement('tr');
      const year = document.createElement('th');
      year.scope = 'row';
      year.textContent = report.reporting_date.slice(0, 4);
      row.append(year);
      ['revenue', 'net_profit', 'operating_cash_flow', 'long_term_asset_payments', 'free_cash_flow'].forEach(key => {
        const cell = document.createElement('td');
        cell.textContent = formatAmount(report[key]);
        row.append(cell);
      });
      body.append(row);
    });
  }

  function redrawCharts() {
    if (!currentCompany) return;
    const company = currentCompany;
    cards.forEach(config => {
      const card = root.querySelector(`[data-trend-card="${config.key}"]`);
      drawChart(card.querySelector('svg'), company, config, unitFor(company.reports, config.series));
    });
  }

  function showCompany(company) {
    currentCompany = company;
    const latest = company.reports.at(-1);
    const firstYear = company.reports[0].reporting_date.slice(0, 4);
    const latestYear = latest.reporting_date.slice(0, 4);
    const stockLink = document.getElementById('home-trend-stock');
    stockLink.textContent = company.stock_name;
    stockLink.href = `/stocks/${company.stock_code}/ratio-analysis?lang=${language}`;
    document.getElementById('home-trend-code').textContent = company.stock_code;
    document.getElementById('home-trend-period').textContent = t(
      `${firstYear}–${latestYear} · 最近 ${company.reports.length} 期年报`,
      `${firstYear}–${latestYear} · Latest ${company.reports.length} annual report${company.reports.length === 1 ? '' : 's'}`);
    grid.hidden = false;
    dataSection.hidden = false;
    empty.hidden = true;
    status.hidden = true;

    cards.forEach(config => {
      const card = root.querySelector(`[data-trend-card="${config.key}"]`);
      const unit = unitFor(company.reports, config.series);
      card.querySelector('a').href = `/stocks/${company.stock_code}/${config.statement}?lang=${language}`;
      card.querySelector('[data-latest-label]').textContent = t(
        `${latestYear} 年${config.key === 'free_cash_flow' ? '自由现金流' : ''}`,
        `${latestYear}${config.key === 'free_cash_flow' ? ' · Free cash flow' : ''}`);
      const amount = card.querySelector('[data-latest-value]');
      const unitLabel = document.createElement('small');
      unitLabel.textContent = unit.label;
      amount.replaceChildren(document.createTextNode(formatAmount(latest[config.key], unit.power)), unitLabel);
      const growth = numeric(latest[config.growth]);
      const change = card.querySelector('[data-trend-change]');
      change.textContent = growth === null ? t('同比暂无数据', 'YoY unavailable')
        : `${t('同比', 'YoY')} ${growth > 0 ? '+' : ''}${formatAmount(latest[config.growth])}%`;
      change.dataset.direction = growth > 0 ? 'positive' : growth < 0 ? 'negative' : 'neutral';
      drawChart(card.querySelector('svg'), company, config, unit);
    });
    renderDataTable(company);
  }

  async function loadAnotherCompany() {
    if (loading || !canSwitch) return;
    loading = true;
    shuffle.disabled = true;
    shuffleLabel.textContent = t('加载中…', 'Loading…');
    root.setAttribute('aria-busy', 'true');
    status.hidden = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const url = new URL(root.dataset.randomUrl, window.location.origin);
      if (currentCompany) url.searchParams.set('exclude', currentCompany.stock_code);
      const response = await fetch(url, {
        headers: { Accept: 'application/json' }, cache: 'no-store', signal: controller.signal,
      });
      if (!response.ok) throw new Error('Trend snapshot request failed');
      const payload = await response.json();
      const company = payload.company;
      if (!company || !/^\d{6}$/.test(company.stock_code) || !Array.isArray(company.reports)
          || !company.reports.length || company.stock_code === currentCompany?.stock_code) {
        throw new Error('Invalid trend snapshot response');
      }
      canSwitch = payload.can_switch === true;
      showCompany(company);
    } catch {
      status.textContent = t('暂时无法切换企业，请重试。', 'Unable to switch companies. Please try again.');
      status.hidden = false;
    } finally {
      clearTimeout(timeout);
      loading = false;
      shuffle.disabled = !canSwitch;
      shuffleLabel.textContent = t('切换企业', 'Another company');
      root.removeAttribute('aria-busy');
    }
  }

  shuffle.disabled = !canSwitch;
  shuffle.addEventListener('click', loadAnotherCompany);
  if (initial.company) {
    showCompany(initial.company);
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(redrawCharts).observe(grid);
    else window.addEventListener('resize', redrawCharts);
  }
})();
