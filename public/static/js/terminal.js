/* FundedEdge terminal — live candles and fills.
 *
 * Data comes from Binance's public market endpoints (no key, no account). The
 * browser owns the stream; the server re-reads the price when it books the fill,
 * so a doctored form cannot invent a price.
 */
(function () {
  const root = document.getElementById('terminal');
  if (!root || !window.LightweightCharts) return;

  const MARKETS = JSON.parse(root.dataset.symbols || '{}');
  const symbols = Object.keys(MARKETS);
  if (!symbols.length) return;

  const REST_HOSTS = ['https://data-api.binance.vision', 'https://api.binance.com'];
  const WS_HOSTS = ['wss://stream.binance.com:9443/stream?streams=',
                    'wss://data-stream.binance.vision/stream?streams='];
  const el = {
    chart: document.getElementById('chart'),
    price: document.getElementById('lastPrice'),
    change: document.getElementById('priceChange'),
    pick: document.getElementById('symbolPick'),
    feed: document.getElementById('feedState'),
    formPrice: document.getElementById('formPrice'),
    formSymbol: document.getElementById('formSymbol'),
    size: document.getElementById('sizeInput'),
    chips: document.getElementById('sizeChips'),
    tf: document.getElementById('timeframes'),
    list: document.getElementById('openList'),
  };

  const state = { symbol: symbols[0], tf: '15m', prices: {}, ws: null, poll: null, retry: null, bars: [] };

  const fmt = (v) => v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 5 : 2 });
  const money = (v) => Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  /* ---------------- chart ---------------- */
  const chart = LightweightCharts.createChart(el.chart, {
    layout: {
      background: { color: 'transparent' },
      textColor: 'rgba(255,255,255,.55)',
      fontFamily: 'Poppins, system-ui, sans-serif',
      fontSize: 11,
    },
    grid: {
      vertLines: { color: 'rgba(255,255,255,.045)' },
      horzLines: { color: 'rgba(255,255,255,.045)' },
    },
    rightPriceScale: { borderColor: 'rgba(255,255,255,.08)', scaleMargins: { top: 0.12, bottom: 0.12 } },
    timeScale: { borderColor: 'rgba(255,255,255,.08)', timeVisible: true, secondsVisible: false, rightOffset: 4 },
    crosshair: {
      mode: LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: 'rgba(61,170,254,.5)', width: 1, style: 2, labelBackgroundColor: '#0781fe' },
      horzLine: { color: 'rgba(61,170,254,.5)', labelBackgroundColor: '#0781fe' },
    },
    handleScale: { axisPressedMouseMove: true },
  });

  const series = chart.addCandlestickSeries({
    upColor: '#00c951',
    downColor: '#fb2c36',
    wickUpColor: '#00c951',
    wickDownColor: '#fb2c36',
    borderVisible: false,
    priceLineColor: 'rgba(61,170,254,.6)',
    priceLineStyle: 2,
  });

  function fit() {
    if (!el.chart) return;
    const w = el.chart.clientWidth || 600;
    chart.applyOptions({ width: w, height: w < 520 ? 300 : 400 });
  }
  fit();
  window.addEventListener('resize', fit);
  if (window.ResizeObserver) new ResizeObserver(fit).observe(el.chart);

  /* ---------------- data ---------------- */
  async function getJSON(url) {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) throw new Error(res.status);
    return res.json();
  }

  async function loadHistory(symbol, tf) {
    for (const host of REST_HOSTS) {
      try {
        const rows = await getJSON(`${host}/api/v3/klines?symbol=${symbol}&interval=${tf}&limit=400`);
        return rows.map((k) => ({
          time: Math.floor(k[0] / 1000),
          open: +k[1], high: +k[2], low: +k[3], close: +k[4],
        }));
      } catch (e) { /* try the next host */ }
    }
    return null;
  }

  function paintHeader() {
    const p = state.prices[state.symbol];
    if (!p) return;
    el.price.textContent = '$' + fmt(p);
    if (state.bars.length > 1) {
      const first = state.bars[0].close;
      const pct = ((p - first) / first) * 100;
      el.change.textContent = (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%';
      el.change.className = 'term-change ' + (pct >= 0 ? 'up' : 'down');
    }
    if (el.formPrice) el.formPrice.value = p;
  }

  function setPrice(symbol, price) {
    if (!price || !isFinite(price)) return;
    state.prices[symbol] = price;
    if (symbol === state.symbol) paintHeader();
    paintPositions();
  }

  async function selectMarket(symbol, tf) {
    if (symbol) state.symbol = symbol;
    if (tf) state.tf = tf;
    if (el.formSymbol) el.formSymbol.value = state.symbol;
    el.feed.textContent = 'Loading';
    el.feed.className = 'live-dot';
    const bars = await loadHistory(state.symbol, state.tf);
    if (!bars) {
      el.feed.textContent = 'Feed offline';
      el.feed.className = 'live-dot off';
      return;
    }
    state.bars = bars;
    series.setData(bars);
    setPrice(state.symbol, bars[bars.length - 1].close);
    chart.timeScale().fitContent();
    connect();
  }

  /* ---------------- stream ---------------- */
  function connect(hostIndex) {
    const idx = hostIndex || 0;
    if (state.ws) { try { state.ws.close(); } catch (e) {} state.ws = null; }
    if (state.retry) { clearTimeout(state.retry); state.retry = null; }
    const streams = symbols.map((s) => `${s.toLowerCase()}@kline_${state.tf}`).join('/');
    let ws;
    try {
      ws = new WebSocket(WS_HOSTS[idx] + streams);
    } catch (e) {
      if (idx + 1 < WS_HOSTS.length) { connect(idx + 1); return; }
      startPolling();
      return;
    }
    state.ws = ws;
    ws.onopen = () => {
      el.feed.textContent = 'Live';
      el.feed.className = 'live-dot on';
      if (state.poll) { clearInterval(state.poll); state.poll = null; }
    };
    ws.onmessage = (msg) => {
      let payload;
      try { payload = JSON.parse(msg.data); } catch (e) { return; }
      const k = payload && payload.data && payload.data.k;
      if (!k) return;
      setPrice(k.s, +k.c);
      if (k.s === state.symbol) {
        const bar = { time: Math.floor(k.t / 1000), open: +k.o, high: +k.h, low: +k.l, close: +k.c };
        const last = state.bars[state.bars.length - 1];
        if (last && bar.time === last.time) {
          state.bars[state.bars.length - 1] = bar;
        } else if (!last || bar.time > last.time) {
          state.bars.push(bar);
          if (state.bars.length > 600) state.bars.shift();
        }
        try { series.update(bar); } catch (e) {}
        paintHeader();
      }
    };
    ws.onerror = () => {
      if (idx + 1 < WS_HOSTS.length) { connect(idx + 1); } else { startPolling(); }
    };
    ws.onclose = () => {
      el.feed.textContent = 'Polling';
      el.feed.className = 'live-dot off';
      startPolling();
      state.retry = setTimeout(connect, 15000);
    };
  }

  function startPolling() {
    if (state.poll) return;
    pollPrices();
    state.poll = setInterval(pollPrices, 8000);
  }

  async function pollPrices() {
    for (const host of REST_HOSTS) {
      try {
        const all = await getJSON(`${host}/api/v3/ticker/price`);
        all.forEach((t) => { if (MARKETS[t.symbol]) setPrice(t.symbol, +t.price); });
        return;
      } catch (e) { /* next host */ }
    }
  }

  /* ---------------- open positions ---------------- */
  function paintPositions() {
    if (!el.list) return;
    el.list.querySelectorAll('li[data-symbol]').forEach((row) => {
      const symbol = row.dataset.symbol;
      const price = state.prices[symbol];
      const entry = parseFloat(row.dataset.entry);
      const qty = parseFloat(row.dataset.qty);
      const dir = row.dataset.side === 'buy' ? 1 : -1;
      const cell = row.querySelector('.pnl');
      const hidden = row.querySelector('.close-price');
      if (price && isFinite(price)) {
        if (hidden) hidden.value = price;
        const pnl = (price - entry) * qty * dir;
        if (cell) {
          cell.textContent = (pnl >= 0 ? '+$' : '-$') + money(pnl);
          cell.className = 'pnl ' + (pnl >= 0 ? 'up' : 'down');
        }
      }
    });
  }

  /* ---------------- controls ---------------- */
  if (el.pick) {
    el.pick.addEventListener('change', () => selectMarket(el.pick.value, null));
  }
  if (el.tf) {
    el.tf.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-tf]');
      if (!btn) return;
      el.tf.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b === btn));
      selectMarket(null, btn.dataset.tf);
    });
  }
  if (el.chips) {
    el.chips.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-size]');
      if (!btn) return;
      el.size.value = btn.dataset.size;
      el.chips.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b === btn));
    });
  }
  if (el.size) {
    el.size.addEventListener('input', () => {
      if (el.chips) el.chips.querySelectorAll('button').forEach((b) => b.classList.remove('on'));
    });
  }

  selectMarket(state.symbol, state.tf);
  startPolling(); // covers the moment before the socket is up
})();
