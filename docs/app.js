/* Lomaan's Table — front-end controller.
   Boots Pyodide, loads the real engine + bots + runner, then drives a
   6-max no-rebuy Sit-and-Go where one seat is the human. */

"use strict";

const PY_FILES = [
  "py/eval7.py",
  "py/game.py",
  "py/runner.py",
  "py/bots/preflop_equity.json",
  "py/bots/bot_lomaan.py",
  "py/bots/bot_lomaan_improved.py",
  "py/bots/bot_shark.py",
  "py/bots/bot_posexploiter.py",
  "py/bots/bot_triplebarrel.py",
  "py/bots/bot_callingstation.py",
  "py/bots/bot_maniac.py",
  "py/bots/bot_minraise.py",
];

const SUIT = { s: "♠", h: "♥", d: "♦", c: "♣" };
const AVATAR_GLYPH = {
  you: "★", robot_1: "▣", robot_2: "✦", robot_3: "◆", robot_4: "◈",
  robot_5: "▲", robot_6: "⬡", robot_7: "●",
};

// Pace: every bot decision is shown for this long before the next one.
const BOT_DELAY = 2000;

// Action sound effects (played after any player takes the action). Created
// lazily on first use so nothing touches the network at page-load time.
const SFX = {};
let soundOn = true;
function playSound(action) {
  if (!soundOn) return;
  const key = action === "all-in" ? "raise" : action; // map labels -> 4 files
  if (!["check", "call", "raise", "fold"].includes(key)) return;
  try {
    let a = SFX[key];
    if (!a) { a = SFX[key] = new Audio("audio/" + key + ".mp3"); a.volume = 0.6; }
    a.currentTime = 0;
    a.play().catch(() => {});
  } catch (e) {}
}

let pyodide = null;
let runner = null;     // python module proxy
let table = null;      // python Table proxy
let ROSTER = [];
let busy = false;

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ─────────────────────────── Boot ─────────────────────────── */
async function boot() {
  try {
    setLoader("Loading Python runtime…");
    pyodide = await loadPyodide({
      indexURL: "https://cdn.jsdelivr.net/pyodide/v0.26.2/full/",
    });
    setLoader("Loading the poker engine & bots…");
    pyodide.FS.mkdir("/app");
    pyodide.FS.mkdir("/app/bots");
    const texts = await Promise.all(
      // revalidate every load so an updated engine/bot is never served stale
      PY_FILES.map((f) => fetch(f, { cache: "no-cache" }).then((r) => {
        if (!r.ok) throw new Error("fetch failed: " + f);
        return r.text();
      }))
    );
    PY_FILES.forEach((f, i) => {
      const dest = "/app/" + f.replace("py/", "");
      pyodide.FS.writeFile(dest, texts[i]);
    });
    pyodide.runPython(
      "import sys\n" +
      "sys.path.insert(0,'/app')\n" +
      "sys.path.insert(0,'/app/bots')\n"
    );
    runner = pyodide.pyimport("runner");
    ROSTER = JSON.parse(runner.roster());
    buildSetup();
    wireTableControls();
    $("loader").classList.add("hidden");
    $("setup").classList.remove("hidden");
  } catch (e) {
    setLoader("Failed to start: " + e.message + ". Try reloading.");
    console.error(e);
  }
}
function setLoader(msg) { $("loaderMsg").textContent = msg; }

// Table-view controls: sound toggle + back-to-menu. Set up once, after boot.
let aborted = false;
const ICON = {
  soundOn:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M19 5a9 9 0 0 1 0 14"/></svg>',
  soundOff:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H2v6h4l5 4z"/><line x1="22" y1="9" x2="16" y2="15"/><line x1="16" y1="9" x2="22" y2="15"/></svg>',
  menu:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>',
};
function refreshSoundBtn() {
  const b = $("btnSound");
  b.innerHTML = soundOn ? ICON.soundOn : ICON.soundOff;
  b.classList.toggle("muted", !soundOn);
  b.title = soundOn ? "Mute action sounds" : "Un-mute action sounds";
}
function wireTableControls() {
  refreshSoundBtn();
  $("btnMenu").innerHTML = ICON.menu + "<span>Menu</span>";
  $("btnSound").onclick = () => { soundOn = !soundOn; refreshSoundBtn(); };
  $("btnMenu").onclick = () => {
    if (!window.confirm("Leave this match and return to the menu?")) return;
    aborted = true;                          // stops any in-flight hand loop
    $("actionBar").classList.add("hidden");
    $("handBar").classList.add("hidden");
    $("centerMsg").classList.add("hidden");
    $("tableWrap").classList.add("hidden");
    setHint("");
    $("setup").classList.remove("hidden");
  };
}

/* ─────────────────────────── Setup screen ─────────────────────────── */
const HARDEST = ["lomaan_improved", "lomaan", "shark", "posexploiter", "triplebarrel"];
let selected = new Set(HARDEST);
let matchLen = 100;

function buildSetup() {
  const grid = $("botPicker");
  grid.innerHTML = "";
  ROSTER.forEach((b) => {
    const el = document.createElement("button");
    el.type = "button";
    el.className = "bot-card" + (selected.has(b.id) ? " sel" : "");
    el.dataset.id = b.id;
    el.innerHTML =
      `<div class="bc-top"><div class="av">${AVATAR_GLYPH[b.avatar] || "▣"}</div>` +
      `<div><div class="bn">${b.name}</div><div class="tag">${b.tag}</div></div></div>` +
      `<div class="bl">${b.blurb}</div>` +
      `<div class="check">✓</div>`;
    el.onclick = () => toggleBot(b.id);
    grid.appendChild(el);
  });
  $("btnHardest").onclick = () => { selected = new Set(HARDEST); refreshPicker(); };
  $("btnRandom").onclick = randomize;
  $("btnClear").onclick = () => { selected = new Set(); refreshPicker(); };
  $("lenPicker").querySelectorAll("button").forEach((b) => {
    b.onclick = () => {
      matchLen = parseInt(b.dataset.len, 10);
      $("lenPicker").querySelectorAll("button").forEach((x) => x.classList.remove("sel"));
      b.classList.add("sel");
    };
  });
  $("btnStart").onclick = startMatch;
  buildQuickButtons();
}
function toggleBot(id) {
  if (selected.has(id)) selected.delete(id);
  else { if (selected.size >= 5) return; selected.add(id); }
  refreshPicker();
}
function randomize() {
  const ids = ROSTER.map((b) => b.id);
  for (let i = ids.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1)); [ids[i], ids[j]] = [ids[j], ids[i]];
  }
  const n = 2 + Math.floor(Math.random() * 4); // 2..5 opponents
  selected = new Set(ids.slice(0, n));
  refreshPicker();
}
function refreshPicker() {
  $("botPicker").querySelectorAll(".bot-card").forEach((el) => {
    el.classList.toggle("sel", selected.has(el.dataset.id));
  });
  $("btnStart").disabled = selected.size < 1;
}

/* ─────────────────────────── Start a match ─────────────────────────── */
async function startMatch() {
  const name = ($("playerName").value || "You").slice(0, 14);
  const oppIds = [...selected];
  // seat 0 = human; then opponents clockwise
  const specs = [{ kind: "human", name, avatar: "you" }];
  oppIds.forEach((id) => {
    const meta = ROSTER.find((b) => b.id === id);
    specs.push({ kind: "bot", id, name: meta.name, avatar: meta.avatar });
  });
  const seed = Math.floor(Math.random() * 1e9);
  runner.new_match(JSON.stringify(specs), 0, matchLen, seed);
  table = runner.TABLE;
  aborted = false;

  $("setup").classList.add("hidden");
  $("tableWrap").classList.remove("hidden");
  layoutSeats(specs.length);
  render();
  await runHand();
}

/* ─────────────────────────── Seat geometry ─────────────────────────── */
// human always bottom-center; others spread across the top arc.
const SEAT_POS = {
  2: [[50, 92], [50, 12]],
  3: [[50, 92], [16, 30], [84, 30]],
  4: [[50, 92], [12, 52], [50, 10], [88, 52]],
  5: [[50, 92], [11, 60], [30, 12], [70, 12], [89, 60]],
  6: [[50, 92], [10, 62], [22, 20], [50, 9], [78, 20], [90, 62]],
};
let seatXY = [];
function layoutSeats(n) {
  seatXY = SEAT_POS[n] || SEAT_POS[6];
  const seats = $("seats");
  seats.innerHTML = "";
  for (let i = 0; i < n; i++) {
    const d = document.createElement("div");
    d.className = "seat";
    d.id = "seat" + i;
    d.style.left = seatXY[i][0] + "%";
    d.style.top = seatXY[i][1] + "%";
    seats.appendChild(d);
  }
}

/* ─────────────────────────── Rendering ─────────────────────────── */
function cardHTML(cstr, small, faceDown) {
  if (faceDown) return `<div class="card back ${small ? "sm" : ""}">★</div>`;
  if (!cstr) return "";
  const r = cstr[0], s = cstr[1];
  const red = s === "h" || s === "d";
  return `<div class="card ${red ? "red" : ""} ${small ? "sm" : ""}">` +
    `<span>${r === "T" ? "10" : r}</span><span class="su">${SUIT[s]}</span></div>`;
}

function render() {
  const snap = table.snapshot().toJs({ dict_converter: Object.fromEntries });
  // clear bet chips from the previous render (they are absolutely-positioned
  // siblings of the seat divs and would otherwise pile up across streets/hands)
  $("seats").querySelectorAll(".betchips").forEach((e) => e.remove());
  // board
  const board = $("board");
  board.innerHTML = snap.board.length
    ? snap.board.map((c) => cardHTML(c, false, false)).join("")
    : `<span style="color:rgba(255,255,255,.4);font-size:12px;letter-spacing:.1em">— pre-flop —</span>`;
  $("potPill").textContent = (snap.board.length ? snap.street.toUpperCase() + " · " : "") + "Pot " + fmt(snap.pot);
  $("streetPill").textContent = "";

  snap.seats.forEach((s) => {
    const el = $("seat" + s.seat);
    if (!el) return;
    el.className = "seat" +
      (s.is_human ? " you" : "") +
      (s.seat === snap.active_seat ? " acting" : "") +
      (s.folded ? " folded" : "") +
      (!s.alive ? " dead" : "");

    let cards = "";
    if (s.in_hand || s.cards) {
      const faceDown = !s.is_human && !s.cards;
      const cs = s.cards || [null, null];
      cards = `<div class="cards">${cardHTML(cs[0], true, faceDown)}${cardHTML(cs[1], true, faceDown)}</div>`;
    } else {
      cards = `<div class="cards"></div>`;
    }
    const la = s.last_action
      ? `<div class="lastact ${s.last_action.replace("-", "")}">${s.last_action}</div>`
      : `<div class="lastact"></div>`;
    const dealer = s.is_dealer ? `<div class="dealerbtn">D</div>` : "";
    const stackTxt = s.alive ? fmt(s.stack) : "OUT";
    el.innerHTML =
      cards +
      `<div class="pod">${dealer}` +
      `<div class="nm"><span class="av">${AVATAR_GLYPH[s.avatar] || "▣"}</span>${s.name}</div>` +
      `<div class="st">${stackTxt}</div>` +
      `<div class="timer"></div></div>` +
      la;

    // bet chips in front of the seat (toward table centre)
    if (s.bet > 0 && s.in_hand) {
      const [x, y] = seatXY[s.seat];
      const cx = 50, cy = 50;
      const f = (s.seat === 0) ? 0.46 : 0.42; // push chips clear of the pods/cards
      const bx = x + (cx - x) * f, by = y + (cy - y) * f;
      const chip = document.createElement("div");
      chip.className = "betchips";
      chip.style.left = bx + "%"; chip.style.top = by + "%";
      chip.style.position = "absolute"; chip.style.transform = "translate(-50%,-50%)";
      chip.textContent = fmt(s.bet);
      $("seats").appendChild(chip);
    }
  });

  renderStandings(snap);
}

function renderStandings(snap) {
  const st = table.standings().toJs({ dict_converter: Object.fromEntries });
  const ul = $("standings");
  ul.innerHTML = st.map((r) =>
    `<li class="${r.alive ? "" : "dead"} ${r.is_human ? "you" : ""}">` +
    `<span class="dot ${r.alive ? "alive" : ""}"></span>` +
    `<span class="nm">${r.name}</span>` +
    `<span class="ch">${fmt(r.stack)}</span></li>`
  ).join("");
  const left = snap.hand_limit ? Math.max(0, snap.hand_limit - snap.hand_no) : null;
  $("matchInfo").innerHTML = snap.hand_limit
    ? `Hand <b>${snap.hand_no}</b> of ${snap.hand_limit}<br>${left} to play · blinds ${snap.small_blind}/${snap.big_blind}`
    : `Last one standing<br>Hand <b>${snap.hand_no}</b> · blinds ${snap.small_blind}/${snap.big_blind}`;
}

function fmt(n) { return (n | 0).toLocaleString("en-US"); }
function setHint(t) { $("lastEvent").innerHTML = t || ""; }

/* ─────────────────────────── Hand loop ─────────────────────────── */
async function runHand() {
  if (aborted) return;
  $("handBar").classList.add("hidden");
  const started = table.start_hand().toJs({ dict_converter: Object.fromEntries });
  if (started.kind === "match_over") return showMatchOver(started);
  render();
  await sleep(420);
  if (aborted) return;
  await pumpLoop();
}

async function pumpLoop() {
  while (true) {
    if (aborted) return;                     // user returned to the menu
    const ev = table.pump().toJs({ dict_converter: Object.fromEntries });
    if (ev.kind === "await_human") {
      showActionBar(ev.request);
      return; // wait for click; resumes via humanMove()
    }
    if (ev.kind === "bot_action") {
      render();
      playSound(ev.action);
      setHint(`<b>${nameOf(ev.seat)}</b> ${labelPhrase(ev.action, ev.amount)}.`);
      await sleep(BOT_DELAY);
      if (aborted) return;
      if (ev.hand_ending) break;
      continue;
    }
    if (ev.kind === "human_done") { render(); await sleep(260); if (aborted) return; if (ev.hand_ending) break; continue; }
    if (ev.kind === "hand_over") { return endHand(ev.result); }
    if (ev.kind === "idle") break;
  }
  // hand ended after last action -> pull the hand_over event
  const fin = table.pump().toJs({ dict_converter: Object.fromEntries });
  if (fin.kind === "hand_over") return endHand(fin.result);
  render();
}

function nameOf(seat) {
  const specs = table.specs.toJs ? table.specs.toJs() : null;
  const snap = table.snapshot().toJs({ dict_converter: Object.fromEntries });
  return snap.seats[seat].name;
}
function labelPhrase(a, amt) {
  if (a === "fold") return "folds";
  if (a === "check") return "checks";
  if (a === "call") return amt ? `calls ${fmt(amt)}` : "calls";
  if (a === "raise") return `raises to ${fmt(amt)}`;
  if (a === "all-in") return `is all-in for ${fmt(amt)}`;
  return a;
}

async function endHand(result) {
  render();
  // showdown / winner banner
  const cm = $("centerMsg");
  let msg = "";
  if (result.winners && result.winners.length) {
    const w = result.winners.map((x) => nameOf(x.seat)).filter((v, i, a) => a.indexOf(v) === i);
    const amt = result.winners.reduce((s, x) => s + x.amount, 0);
    if (result.showdown) {
      msg = `<span class="win">${w.join(" & ")}</span> win ${fmt(amt)} at showdown`;
    } else {
      msg = `<span class="win">${w.join(" & ")}</span> take ${fmt(amt)}`;
    }
  }
  cm.innerHTML = msg;
  cm.classList.remove("hidden");
  await sleep(result.showdown ? 2300 : 1500);
  if (aborted) return;
  cm.classList.add("hidden");

  const nxt = table.next_hand().toJs({ dict_converter: Object.fromEntries });
  if (nxt.kind === "match_over") return showMatchOver(nxt);
  render();
  await sleep(250);
  if (aborted) return;
  await runHand();
}

/* ─────────────────────────── Human action bar ─────────────────────────── */
let curView = null;
function showActionBar(view) {
  curView = view;
  render();
  const bar = $("actionBar");
  bar.classList.remove("hidden");
  const owed = view.owed, stack = view.stack;
  const canCheck = view.can_check;

  // Call / Check button
  const callBtn = $("btnCall");
  if (canCheck) { callBtn.textContent = "Check"; callBtn.dataset.mode = "check"; }
  else {
    const toCall = Math.min(owed, stack);
    callBtn.textContent = toCall >= stack ? `Call all-in ${fmt(toCall)}` : `Call ${fmt(toCall)}`;
    callBtn.dataset.mode = "call";
  }

  // Raise availability
  const minTo = view.min_raise_to, maxTo = view.max_raise_to;
  const raiseBtn = $("btnRaise");
  const canRaise = maxTo > view.current_bet && stack > owed; // can put in more than a call
  $("betControls").style.display = canRaise ? "flex" : "none";
  if (canRaise) {
    const lo = Math.min(minTo, maxTo), hi = maxTo;
    const rng = $("betRange"), num = $("betNum");
    // slider moves in 50-chip steps (anchored at the minimum legal raise) so
    // it's easy to operate; the exact min and the all-in max stay reachable.
    rng.min = lo; rng.max = hi; rng.step = 50; rng.value = lo;
    num.min = lo; num.max = hi; num.step = 50; num.value = lo;
    rng.oninput = () => { num.value = rng.value; syncRaiseLabel(); };
    num.oninput = () => {
      let v = clamp(parseInt(num.value || lo, 10), lo, hi); rng.value = v; syncRaiseLabel();
    };
    raiseBtn.style.display = "";
    syncRaiseLabel();
  } else {
    raiseBtn.style.display = "none";
  }

  $("btnFold").onclick = () => humanMove(canCheck ? { action: "check" } : { action: "fold" }, true);
  // (folding when you can check just checks — never fold for free)
  $("btnFold").textContent = canCheck ? "Check" : "Fold";
  if (canCheck) { $("btnCall").style.display = "none"; }
  else { $("btnCall").style.display = ""; }
  $("btnCall").onclick = () =>
    humanMove(canCheck ? { action: "check" } : { action: "call" });
  raiseBtn.onclick = () => {
    const to = clamp(parseInt($("betNum").value, 10), minTo, maxTo);
    humanMove(to >= maxTo ? { action: "all_in" } : { action: "raise", amount: to });
  };
}
function syncRaiseLabel() {
  const to = parseInt($("betNum").value, 10);
  const maxTo = curView.max_raise_to;
  $("btnRaise").textContent = to >= maxTo ? "All-in" : "Raise to " + fmt(to);
}
function buildQuickButtons() {
  const row = $("quickRow");
  row.innerHTML = "";
  [["½ pot", 0.5], ["¾ pot", 0.75], ["Pot", 1], ["All-in", "ai"]].forEach(([lbl, f]) => {
    const b = document.createElement("button");
    b.textContent = lbl;
    b.onclick = () => {
      if (!curView) return;
      const v = curView;
      let to;
      if (f === "ai") to = v.max_raise_to;
      else {
        const potAfter = v.pot + v.owed;
        to = v.current_bet + Math.round((potAfter * f) / 50) * 50; // snap to 50
      }
      to = clamp(to, Math.min(v.min_raise_to, v.max_raise_to), v.max_raise_to);
      $("betNum").value = to; $("betRange").value = to; syncRaiseLabel();
    };
    row.appendChild(b);
  });
}
function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

async function humanMove(action) {
  $("actionBar").classList.add("hidden");
  const ev = table.human_action(pyodide.toPy(action)).toJs({ dict_converter: Object.fromEntries });
  render();
  if (ev.action) playSound(ev.action);
  await sleep(220);
  if (aborted) return;
  if (ev.hand_ending) {
    const fin = table.pump().toJs({ dict_converter: Object.fromEntries });
    if (fin.kind === "hand_over") return endHand(fin.result);
  }
  await pumpLoop();
}

/* ─────────────────────────── Match over ─────────────────────────── */
function showMatchOver(ev) {
  $("actionBar").classList.add("hidden");
  $("centerMsg").classList.add("hidden");
  const st = ev.standings;
  const bar = $("handBar");
  bar.classList.remove("hidden");
  const top = st[0];
  const youRow = st.find((r) => r.is_human);
  const title = youRow && youRow.rank === 1
    ? "You won the table ♠"
    : `${top.name} wins the table`;
  bar.innerHTML =
    `<div class="final"><h2>${title}</h2><ol>` +
    st.map((r) =>
      `<li class="${r.rank === 1 ? "win" : ""} ${r.is_human ? "you" : ""}">` +
      `<span class="pos">${r.rank}</span>` +
      `<span class="nm">${r.name}${r.alive ? "" : " · busted"}</span>` +
      `<span class="dl ${r.delta >= 0 ? "pos" : "neg"}">${r.delta >= 0 ? "+" : ""}${fmt(r.delta)}</span></li>`
    ).join("") +
    `</ol><button id="btnAgain">New match</button></div>`;
  $("btnAgain").onclick = () => {
    bar.classList.add("hidden");
    $("tableWrap").classList.add("hidden");
    $("setup").classList.remove("hidden");
  };
  setHint("");
}

boot();
