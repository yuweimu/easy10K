(() => {
  const root = document.getElementById('home-trends');
  if (!root) return;
  const companies = JSON.parse(document.getElementById('home-trend-data').textContent);
  const shuffle = document.getElementById('home-trend-shuffle');
  const grid = root.querySelector('.home-trend-grid');
  const dataSection = root.querySelector('.home-trend-data');
  const empty = root.querySelector('.home-trend-empty');
  const cards = [
    { key: 'revenue', growth: 'revenue_growth_pct', title: '营业收入', statement: 'income-statement',
      series: [{ key: 'revenue', label: '营业收入', color: '#6854ad' }] },
    { key: 'net_profit', growth: 'net_profit_growth_pct', title: '净利润', statement: 'income-statement',
      series: [{ key: 'net_profit', label: '净利润', color: '#326fa3' }] },
    { key: 'free_cash_flow', growth: 'free_cash_flow_growth_pct', title: '自由现金流', statement: 'cash-flow-statement',
      series: [{ key: 'operating_cash_flow', label: '经营现金流', color: '#8ca8c4' },
               { key: 'free_cash_flow', label: '自由现金流', color: '#197b66' }] },
  ];
  let currentIndex = -1;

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
    const left = width < 240 ? 34 : 46, right = 8, top = 12, bottom = 24;
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('aria-label', `${company.stock_name}，${config.title}年度趋势，单位${unit.label}`);
    svg.replaceChildren();

    const values = reports.flatMap(report => config.series.map(series => numeric(report[series.key])))
      .filter(value => value !== null).map(value => value / unit.divisor);
    const minimum = Math.min(0, ...values);
    const maximum = Math.max(0, ...values);
    const step = niceStep(maximum - minimum || 1);
    const axisMin = Math.floor(minimum / step) * step;
    const axisMax = Math.ceil(maximum / step) * step || step;
    const y = value => top + (axisMax - value) / (axisMax - axisMin) * plotHeight;
    for (let tick = axisMin; tick <= axisMax + step / 10; tick += step) {
      const position = y(tick);
      svg.append(svgNode('line', { x1: left, y1: position, x2: width - right, y2: position,
        stroke: Math.abs(tick) < step / 10 ? '#b9c2d2' : '#e8ebf2', 'stroke-width': 1 }));
      svg.append(svgNode('text', { x: left - 8, y: position + 4, 'text-anchor': 'end',
        fill: '#515c70', 'font-size': 11 }, formatAmount(tick.toFixed(8)).replace(/\.00$/, '')));
    }

    const groupWidth = plotWidth / reports.length;
    const shortYears = width < 240 || groupWidth < 30;
    const labelStep = Math.max(1, Math.ceil((shortYears ? 18 : 32) / groupWidth));
    const barWidth = Math.min(config.series.length === 1 ? 28 : 16,
      groupWidth / (config.series.length + 1.5));
    reports.forEach((report, index) => {
      const center = left + groupWidth * (index + .5);
      const lastIndex = reports.length - 1;
      if (index === 0 || index === lastIndex || (index % labelStep === 0 && lastIndex - index >= labelStep)) {
        svg.append(svgNode('text', { x: center, y: height - 11, 'text-anchor': 'middle',
          fill: '#515c70', 'font-size': 11 }, report.reporting_date.slice(shortYears ? 2 : 0, 4)));
      }
      config.series.forEach((series, seriesIndex) => {
        const raw = report[series.key];
        const value = numeric(raw);
        const x = center + (seriesIndex - (config.series.length - 1) / 2) * (barWidth + 3) - barWidth / 2;
        if (value === null) {
          svg.append(svgNode('text', { x: x + barWidth / 2, y: y(0) - 6,
            'text-anchor': 'middle', fill: '#596579', 'font-size': 11 }, '—'));
          return;
        }
        const label = `${report.reporting_date.slice(0, 4)} 年${series.label}：${formatAmount(raw)} 元`;
        const bar = svgNode('rect', { x, y: Math.min(y(0), y(value / unit.divisor)), width: barWidth,
          height: Math.max(1, Math.abs(y(value / unit.divisor) - y(0))), rx: 3, fill: series.color,
          tabindex: 0, role: 'img', 'aria-label': label, 'data-bar': '' });
        bar.append(svgNode('title', {}, label));
        svg.append(bar);
      });
    });
  }

  function renderDataTable(company) {
    const body = root.querySelector('tbody');
    body.replaceChildren();
    root.querySelector('caption').textContent = `${company.stock_name}（${company.stock_code}）年度数据 · 单位：元`;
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
    if (currentIndex < 0) return;
    const company = companies[currentIndex];
    cards.forEach(config => {
      const card = root.querySelector(`[data-trend-card="${config.key}"]`);
      drawChart(card.querySelector('svg'), company, config, unitFor(company.reports, config.series));
    });
  }

  function showCompany(index) {
    currentIndex = index;
    const company = companies[index];
    const latest = company.reports.at(-1);
    const firstYear = company.reports[0].reporting_date.slice(0, 4);
    const latestYear = latest.reporting_date.slice(0, 4);
    const stockLink = document.getElementById('home-trend-stock');
    stockLink.textContent = company.stock_name;
    stockLink.href = `/stocks/${company.stock_code}/ratio-analysis?lang=zh`;
    document.getElementById('home-trend-code').textContent = company.stock_code;
    document.getElementById('home-trend-period').textContent = `${firstYear}–${latestYear} · 最近 ${company.reports.length} 期年报`;
    grid.hidden = false;
    dataSection.hidden = false;
    empty.hidden = true;

    cards.forEach(config => {
      const card = root.querySelector(`[data-trend-card="${config.key}"]`);
      const unit = unitFor(company.reports, config.series);
      card.querySelector('a').href = `/stocks/${company.stock_code}/${config.statement}?lang=zh`;
      card.querySelector('[data-latest-label]').textContent = `${latestYear} 年${config.key === 'free_cash_flow' ? '自由现金流' : ''}`;
      const amount = card.querySelector('[data-latest-value]');
      const unitLabel = document.createElement('small');
      unitLabel.textContent = unit.label;
      amount.replaceChildren(document.createTextNode(formatAmount(latest[config.key], unit.power)), unitLabel);
      const growth = numeric(latest[config.growth]);
      const change = card.querySelector('[data-trend-change]');
      change.textContent = growth === null ? '同比暂无数据'
        : `同比 ${growth > 0 ? '+' : ''}${formatAmount(latest[config.growth])}%`;
      change.dataset.direction = growth > 0 ? 'positive' : growth < 0 ? 'negative' : 'neutral';
      drawChart(card.querySelector('svg'), company, config, unit);
    });
    renderDataTable(company);
  }

  shuffle.disabled = companies.length < 2;
  shuffle.addEventListener('click', () => {
    if (companies.length < 2) return;
    showCompany((currentIndex + 1 + Math.floor(Math.random() * (companies.length - 1))) % companies.length);
  });
  if (companies.length) {
    showCompany(Math.floor(Math.random() * companies.length));
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(redrawCharts).observe(grid);
    else window.addEventListener('resize', redrawCharts);
  }
})();
