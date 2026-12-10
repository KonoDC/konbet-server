const tg = window.Telegram?.WebApp;
tg?.ready();
tg?.expand();

// Backend base URL — point this at wherever server.py is running.
const API_BASE = "https://konbet-server.onrender.com";
const initData = tg?.initData || `debug:${Date.now() % 100000}`; // fallback for testing outside Telegram

let state = {
  balance: 0,
  tab: "mines",
  mines: { gameId: null, minesCount: 5, bet: 100, grid: Array(25).fill("hidden"), active: false, multiplier: 1 },
  slots: { bet: 100, spinning: false },
  upgrade: { bet: 100, target: 2.0 },
};

async function api(path, body) {
  const res = await fetch(API_BASE + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Init-Data": initData },
    body: JSON.stringify(body || {}),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "error" }));
    throw new Error(err.detail || "request failed");
  }
  return res.json();
}

function setBalance(b) {
  state.balance = b;
  document.getElementById("balance").textContent = b.toLocaleString("ru-RU");
}

async function init() {
  try {
    const data = await api("/api/auth");
    setBalance(data.balance);
  } catch (e) {
    document.getElementById("screen").innerHTML = `<div class="card">Ошибка подключения к серверу: ${e.message}</div>`;
    return;
  }
  render();
}

// ---------------------------------------------------------------------------
// Tabs
// ---------------------------------------------------------------------------
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.tab = btn.dataset.tab;
    render();
  });
});

function render() {
  if (state.tab === "mines") renderMines();
  if (state.tab === "upgrade") renderUpgrade();
  if (state.tab === "slots") renderSlots();
}

// ---------------------------------------------------------------------------
// MINES
// ---------------------------------------------------------------------------
function renderMines() {
  const m = state.mines;
  const screen = document.getElementById("screen");

  const betChips = [50, 100, 250, 500, 1000]
    .map((v) => `<button class="chip ${m.bet === v ? "selected" : ""}" data-bet="${v}">${v}</button>`)
    .join("");

  const mineChips = [3, 5, 10, 15]
    .map((v) => `<button class="chip ${m.minesCount === v ? "selected" : ""}" data-mines="${v}">${v} 💣</button>`)
    .join("");

  const gridHtml = m.grid
    .map((cellState, i) => {
      let cls = "cell";
      let content = "";
      if (cellState === "safe") { cls += " revealed"; content = "💎"; }
      else if (cellState === "mine") { cls += " mine"; content = "💣"; }
      else if (m.active) { cls += " clickable"; }
      return `<div class="${cls}" data-cell="${i}">${content}</div>`;
    })
    .join("");

  screen.innerHTML = `
    <div class="card">
      ${m.active ? `<div class="mult-display">x${m.multiplier.toFixed(2)}</div>` : ""}
      <div class="mines-grid">${gridHtml}</div>
      ${!m.active ? `
        <label class="small">Ставка</label>
        <div class="row">${betChips}</div>
        <label class="small" style="margin-top:12px">Количество мин</label>
        <div class="row">${mineChips}</div>
        <button class="primary" id="mines-start">Начать игру (${m.bet})</button>
      ` : `
        <button class="primary" id="mines-cashout">Забрать ${Math.floor(m.bet * m.multiplier)}</button>
      `}
    </div>
  `;

  screen.querySelectorAll("[data-bet]").forEach((el) =>
    el.addEventListener("click", () => { m.bet = +el.dataset.bet; renderMines(); })
  );
  screen.querySelectorAll("[data-mines]").forEach((el) =>
    el.addEventListener("click", () => { m.minesCount = +el.dataset.mines; renderMines(); })
  );

  const startBtn = document.getElementById("mines-start");
  if (startBtn) startBtn.addEventListener("click", minesStart);

  const cashoutBtn = document.getElementById("mines-cashout");
  if (cashoutBtn) cashoutBtn.addEventListener("click", minesCashout);

  if (m.active) {
    screen.querySelectorAll(".cell.clickable").forEach((el) =>
      el.addEventListener("click", () => minesReveal(+el.dataset.cell))
    );
  }
}

async function minesStart() {
  const m = state.mines;
  if (m.bet > state.balance) return tg?.showAlert ? tg.showAlert("Недостаточно звёзд") : alert("Недостаточно звёзд");
  try {
    const data = await api("/api/mines/start", { bet: m.bet, mines_count: m.minesCount });
    m.gameId = data.game_id;
    m.active = true;
    m.multiplier = 1;
    m.grid = Array(25).fill("hidden");
    setBalance(data.balance);
    renderMines();
  } catch (e) {
    alert(e.message);
  }
}

async function minesReveal(cell) {
  const m = state.mines;
  try {
    const data = await api("/api/mines/reveal", { game_id: m.gameId, cell });
    if (data.result === "mine") {
      data.mine_positions.forEach((i) => { m.grid[i] = "mine"; });
      m.active = false;
      setBalance(data.balance);
      renderMines();
      tg?.HapticFeedback?.notificationOccurred("error");
    } else {
      m.grid[cell] = "safe";
      m.multiplier = data.multiplier;
      setBalance(data.balance);
      if (data.all_cleared) {
        m.active = false;
        tg?.showAlert ? tg.showAlert(`Все клетки открыты! Выигрыш: ${data.potential_payout}`) : null;
      }
      renderMines();
      tg?.HapticFeedback?.impactOccurred("light");
    }
  } catch (e) {
    alert(e.message);
  }
}

async function minesCashout() {
  const m = state.mines;
  try {
    const data = await api("/api/mines/cashout", { game_id: m.gameId });
    setBalance(data.balance);
    m.active = false;
    renderMines();
  } catch (e) {
    alert(e.message);
  }
}

// ---------------------------------------------------------------------------
// UPGRADE (double-or-nothing style)
// ---------------------------------------------------------------------------
function renderUpgrade() {
  const u = state.upgrade;
  const chance = (97 / u.target).toFixed(2);
  const screen = document.getElementById("screen");
  const betChips = [50, 100, 250, 500, 1000]
    .map((v) => `<button class="chip ${u.bet === v ? "selected" : ""}" data-bet="${v}">${v}</button>`)
    .join("");

  screen.innerHTML = `
    <div class="card">
      <div class="mult-display">x${u.target.toFixed(2)}</div>
      <input type="range" min="1.1" max="20" step="0.1" value="${u.target}" id="target-slider">
      <div class="row" style="justify-content:space-between; color:var(--text-dim); font-size:13px;">
        <span>Шанс победы: ${chance}%</span>
        <span>Выплата: ${Math.floor(u.bet * u.target)}</span>
      </div>
      <label class="small" style="margin-top:16px">Ставка</label>
      <div class="row">${betChips}</div>
      <button class="primary" id="upgrade-play">Апгрейднуть</button>
    </div>
    <div id="upgrade-result"></div>
  `;

  screen.querySelectorAll("[data-bet]").forEach((el) =>
    el.addEventListener("click", () => { u.bet = +el.dataset.bet; renderUpgrade(); })
  );
  document.getElementById("target-slider").addEventListener("input", (e) => {
    u.target = +e.target.value;
    renderUpgrade();
  });
  document.getElementById("upgrade-play").addEventListener("click", upgradePlay);
}

async function upgradePlay() {
  const u = state.upgrade;
  if (u.bet > state.balance) return alert("Недостаточно звёзд");
  try {
    const data = await api("/api/upgrade/play", { bet: u.bet, target_multiplier: u.target });
    setBalance(data.balance);
    const banner = document.getElementById("upgrade-result");
    banner.innerHTML = data.won
      ? `<div class="result-banner win">🎉 Успех! +${data.payout}</div>`
      : `<div class="result-banner lose">💥 Не повезло. -${u.bet}</div>`;
    tg?.HapticFeedback?.notificationOccurred(data.won ? "success" : "error");
  } catch (e) {
    alert(e.message);
  }
}

// ---------------------------------------------------------------------------
// SLOTS
// ---------------------------------------------------------------------------
function renderSlots() {
  const s = state.slots;
  const screen = document.getElementById("screen");
  const betChips = [50, 100, 250, 500, 1000]
    .map((v) => `<button class="chip ${s.bet === v ? "selected" : ""}" data-bet="${v}">${v}</button>`)
    .join("");

  screen.innerHTML = `
    <div class="card">
      <div class="slots-reels" id="reels">
        <div class="reel">❓</div><div class="reel">❓</div><div class="reel">❓</div>
      </div>
      <div id="slots-result"></div>
      <label class="small">Ставка</label>
      <div class="row">${betChips}</div>
      <button class="primary" id="slots-spin" ${s.spinning ? "disabled" : ""}>Крутить</button>
    </div>
  `;

  screen.querySelectorAll("[data-bet]").forEach((el) =>
    el.addEventListener("click", () => { s.bet = +el.dataset.bet; renderSlots(); })
  );
  document.getElementById("slots-spin").addEventListener("click", slotsSpin);
}

async function slotsSpin() {
  const s = state.slots;
  if (s.bet > state.balance) return alert("Недостаточно звёзд");
  s.spinning = true;
  const reels = document.querySelectorAll(".reel");
  reels.forEach((r) => r.classList.add("spinning"));
  document.getElementById("slots-spin").disabled = true;

  try {
    const data = await api("/api/slots/spin", { bet: s.bet });
    await new Promise((r) => setTimeout(r, 500)); // small spin animation delay
    reels.forEach((r, i) => { r.textContent = data.reels[i]; r.classList.remove("spinning"); });
    setBalance(data.balance);
    const resultDiv = document.getElementById("slots-result");
    resultDiv.innerHTML = data.payout > 0
      ? `<div class="result-banner win">🎉 Выигрыш +${data.payout}</div>`
      : `<div class="result-banner lose">Повезёт в другой раз</div>`;
    tg?.HapticFeedback?.notificationOccurred(data.payout > 0 ? "success" : "error");
  } catch (e) {
    alert(e.message);
  } finally {
    s.spinning = false;
    document.getElementById("slots-spin").disabled = false;
  }
}

init();
