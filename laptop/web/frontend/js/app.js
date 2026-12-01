// หน้าเว็บเกม: รับข้อมูลสดจาก backend ทาง /ws แล้ววาดหน้าตาม state
// เปิดเป็นจอผู้เล่น: http://<laptop>:8000/          (role=display ส่ง ping ให้ game engine รู้ว่าจอยังอยู่)
// เปิดเป็นจอคนดู:   http://<laptop>:8000/?role=viewer
import {
  DANCE_PART_LABEL, DANCE_POSES, DANCE_POSE_S, PLAYING, ROUND_LIMIT_S, Recorder, SNIPER_LIMIT_S, SNIPER_LIVES, bpmFresh,
  causeText, clipOffset, clock, controlsFor, countdown, countdownPhase, danceStats, dragProgress, duelOutcome, kcalPerSample,
  miniDrag, miniPose, nearShot, parseDragPose, parseDragTargets, parsePose, parseTargets, partName, partsOf, percent,
  liveDistanceCm, pickNext, pointAt, poseLeft, poseMarks, progress, roundLabel, roundLimit,
  screenFor, shotMarks, shotStats, whatHappened,
  heartReading,
} from "./logic.js";
import { fillSprites, sprite } from "./sprites.js";
import { bpmChart, timelineChart } from "./charts.js";
import { Sound, danceSound, lightVoice, musicFor, songStart } from "./sound.js";

const params = new URLSearchParams(location.search);
const ROLE = params.get("role") === "viewer" ? "viewer" : "display";
const GYRO_LIMIT_DPS = 50; // เกณฑ์ gyro ของ game engine ตอนไฟแดง (ค่าเริ่มต้น --imu-gyro)
const GO_FLASH_MS = 900;   // โชว์ "GO!" ค้างหลังไฟเขียวแรก
// ช่วงที่ถือว่ากำลังเล่น: ล็อกจอผู้เล่นไว้ที่หน้าเกม
const BUSY = ["CALIBRATE", "CALIBRATE_FAILED", "READY", "COUNTDOWN", ...PLAYING];
const AIM_STALE_MS = 1500;
const HIT_FLASH_MS = 1800;
const MISS_FLASH_MS = 1000;
const DANCE_STALE_MS = 1500;  // เป้าจาก Pi เก่ากว่านี้ไม่วาด
// ชิปสถานะการเชื่อมต่อ (rlgl/status/<id>) เฉพาะอุปกรณ์ที่ใช้จริง: ESP สถานี (station-01) ไม่มีแล้ว
// joystick + servo ย้ายไปอยู่ ESP เส้นชัย (finish-01)
const DEVICES = [["wrist-01", "ESP WRIST"], ["finish-01", "ESP FINISH"], ["gateway-01", "PI CAMERA"], ["broker", "BROKER"]];
const T = {
  state: "rlgl/game/state", result: "rlgl/game/result", summary: "rlgl/game/summary", media: "rlgl/game/media",
  mode: "rlgl/game/mode", calibration: "rlgl/game/calibration", heart: "rlgl/wrist/heartrate",
  distance: "rlgl/gateway/distance", vision: "rlgl/gateway/vision", aim: "rlgl/sniper/aim",
  progress: "rlgl/gateway/progress", nav: "rlgl/station/nav", button: "rlgl/station/button",
  camera: "rlgl/station/camera", imu: "rlgl/wrist/imu", dance: "rlgl/dance/touch",
};

// เสียง: จอผู้เล่นเปิดเสียงเป็นค่าตั้งต้น จอคนดูปิดไว้ (กดปุ่ม SOUND ที่มุมบนเปลี่ยนได้ และจำไว้ใน browser นั้น)
const sound = new Sound({ enabled: ROLE === "display", role: ROLE });

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const num = (v) => typeof v === "number" && Number.isFinite(v);

const app = {
  latest: {},
  connected: false,
  config: { stream_url: null, grafana_url: null, track_cm: 300, player_weight_kg: 60 },
  kcal: { roundId: null, total: 0, samples: 0 },  // แคลอรีของรอบนี้ นับสดจาก IMU ข้อมือระหว่างเล่น
  session: { player: null, sniper: null, next_round_number: null, mode: "rlgl" },
  tab: "live",
  sub: "overview",
  dismissed: null,
  recorder: new Recorder(),
  bpmPoints: [],
  bpmAt: null,
  aimAt: null,
  lastHitAt: 0,
  lastHitPart: null,
  lastMissAt: 0,
  round: null,          // ข้อมูลรอบปัจจุบันจาก /api/rounds/<id>
  broker: null,
  screen: null,
  recent: [],
  board: { lbMode: "rlgl", lbLevel: "easy", result: "all", mode: "", page: 1, history: null, overview: null, detailId: null, detail: null },
};

// ---------------------------------------------------------------- HTTP
async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${response.status}`);
  }
  return response.json();
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });

async function loadSession() {
  try { app.session = await api("/api/session"); } catch { /* backend ยังไม่พร้อม */ }
  schedule();
}

async function loadRecent() {
  try { app.recent = (await api("/api/players?limit=4")).players.map((p) => p.name); } catch { app.recent = []; }
  schedule();
}

const roundFetches = new Map();
async function loadRound(roundId) {
  if (!roundId) return;
  clearTimeout(roundFetches.get(roundId));
  roundFetches.set(roundId, setTimeout(async () => {
    try {
      const data = await api(`/api/rounds/${encodeURIComponent(roundId)}`);
      if (currentRoundId() === roundId) app.round = data;
    } catch { /* รอบยังไม่ถูกบันทึก */ }
    schedule();
  }, 150));
}

async function pollHealth() {
  try { app.broker = (await api("/api/health")).mqtt_connected; } catch { app.broker = null; }
  schedule();
}

// ---------------------------------------------------------------- WebSocket
let socket, heartbeat, retryTimer;
function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws?role=${ROLE}`);
  socket.onopen = () => {
    app.connected = true;
    heartbeat = setInterval(() => socket.readyState === 1 && socket.send("ping"), 2000);
    loadSession();
    schedule();
  };
  socket.onmessage = (event) => {
    const data = JSON.parse(event.data);
    const now = Date.now();
    if (data.type === "snapshot") {
      app.latest = { ...data.messages };
      const state = app.latest[T.state];
      if (state) {
        app.recorder.message(T.state, state, now);
        loadRound(state.round_id);
      }
    } else {
      onMessage(data.topic, data.payload, now);
    }
    schedule();
  };
  socket.onclose = () => {
    app.connected = false;
    clearInterval(heartbeat);
    schedule();
    clearTimeout(retryTimer);
    retryTimer = setTimeout(connect, 1000);
  };
}

function currentRoundId() {
  return app.latest[T.state]?.round_id ?? null;
}

// เสียงตามเหตุการณ์ในเกม (เฉพาะข้อความสด ไม่เล่นตอนเพิ่งต่อเข้ามาแล้วได้ snapshot)
function soundFor(before, payload) {
  const was = before?.round_id === payload.round_id ? before?.state : null;
  const state = payload.state;
  if (state === "COUNTDOWN" && was !== "COUNTDOWN") {
    // countdown.wav เริ่มพร้อมเลข 3 (หลัง animation intro_s)
    const lead = num(payload.starts_in_s) && num(payload.count_s) ? payload.starts_in_s - payload.count_s : 0;
    sound.play("countdown", Math.max(0, lead * 1000));
  } else if (was === "COUNTDOWN" && state === "DANCE") {
    // JUST DANCE: เพลงเริ่มตรง GO พอดี ตัดเสียงนับถอยหลัง (ปี๊บ GO ยาวเลย GO ไปอีกครึ่งวินาที) ไม่ให้ดังทับเพลง
    sound.cancelScheduled();
    sound.stop("countdown");
  } else if (was === "COUNTDOWN" && state !== "COUNTDOWN" && !PLAYING.includes(state)) {
    sound.cancelScheduled();  // ยกเลิกรอบระหว่างนับถอยหลัง
  }
  const voice = lightVoice(was, state);
  if (voice) {
    if (voice.name === "red") sound.cancelScheduled();     // "Green light" ที่รอปี๊บ GO จบยังไม่ทันพูด: ไม่ต้องพูดแล้ว
    sound.stop(voice.name === "green" ? "red" : "green");  // กดสลับเร็ว ๆ: ไม่พูดทับกัน
    sound.play(voice.name, voice.delayMs);
  }
  if (before?.round_id === payload.round_id) {
    const shotsUp = num(payload.shots) && num(before?.shots) && payload.shots > before.shots;
    const hitsUp = num(payload.hits) && num(before?.hits) && payload.hits > before.hits;
    if (shotsUp) sound.play("shoot");
    if (hitsUp) sound.play("hit", shotsUp ? 150 : 0);
  }
  const dance = danceSound(before, payload);  // JUST DANCE: แตะโดนวงกลม / PERFECT / GOOD / MISS
  if (dance) {
    if (dance !== "dance_hit") sound.stop("dance_perfect"), sound.stop("dance_good");  // ท่าติดกันเร็ว: ไม่ให้เสียงผลซ้อนกัน
    sound.play(dance);
  }
  if ((state === "WIN" || state === "GAME_OVER") && was && was !== state) {
    // sniper มีผู้ชนะเสมอ (runner รอด หรือ sniper ยิงครบ) → เสียงชนะ, เกม 1 แพ้ → เสียงแพ้
    sound.play(payload.mode === "sniper" || state === "WIN" ? "win" : "lose", 300);
  }
}

function onMessage(topic, payload, now) {
  if (topic === T.nav && payload.dir) joyNav(payload.dir);
  if (topic === T.button && payload.pressed) joyPress();
  const before = app.latest[T.state];
  if (topic === T.state) soundFor(before, payload);
  if (topic === T.state && before?.round_id !== payload.round_id) {
    for (const key of [T.result, T.summary, T.media, T.calibration, T.aim, T.dance]) delete app.latest[key];
    app.judge = null;
    app.round = null;
    app.bpmPoints = app.bpmPoints.filter((p) => now - p.ms < 60_000);
    loadRound(payload.round_id);
    loadSession();
  }
  if (topic === T.state && num(payload.hits) && num(before?.hits) && payload.hits > before.hits) {
    app.lastHitAt = now;
    app.lastHitPart = app.latest[T.aim]?.part ?? null;  // ส่วนที่โดน (หัว / ลำตัว / แขน / ขา) จากข้อมูลเล็งล่าสุดของ Pi
  }
  if (topic === T.state && num(payload.misses) && num(before?.misses) && payload.misses > before.misses) app.lastMissAt = now;
  if (topic === T.state && payload.state === "CALIBRATE" && before?.state !== "CALIBRATE") loadRound(payload.round_id);
  if (topic === T.state) {
    if (before?.round_id !== payload.round_id) app.limit = null;
    app.stateAt = now;
    app.song = songStart(app.song, payload, now);  // JUST DANCE: เวลาเริ่มเพลงที่นิ่ง ไม่แกว่งตามเน็ต
    if (payload.state !== "IDLE") app.limit = roundLimit(app.limit, payload.remaining_s);
    if (num(payload.limit_s) && payload.state !== "IDLE") app.limit = payload.limit_s;  // engine บอกเวลาเต็มของรอบ
    if (before?.state === "COUNTDOWN" && ["GREEN_LIGHT", "SNIPER", "DANCE"].includes(payload.state)) app.goAt = now;
    // JUST DANCE: ผลของท่าล่าสุด (PERFECT / GOOD / MISS) โชว์ค้างช่วงพักก่อนท่าถัดไป
    if (payload.last_pose_n && payload.last_pose_n !== before?.last_pose_n && before?.round_id === payload.round_id) {
      app.judge = { n: payload.last_pose_n, result: payload.last_judgement, points: payload.last_points, at: now };
    }
  }
  const heart = topic === T.heart ? heartReading(payload) : null;
  if (heart) {
    app.bpmAt = now;
    app.heart = heart;  // { bpm, estimated }: ค่าประมาณจะมีป้าย EST. บนหน้าเว็บ
    app.bpmPoints.push({ ms: now, v: heart.bpm });
    if (app.bpmPoints.length > 400) app.bpmPoints.splice(0, app.bpmPoints.length - 400);
  }
  if (topic === T.aim) app.aimAt = now;
  if (topic === T.dance) app.danceAt = now;
  if (topic === T.imu) {
    const state = app.latest[T.state];
    if (state && PLAYING.includes(state.state)) {
      if (app.kcal.roundId !== state.round_id) app.kcal = { roundId: state.round_id, total: 0, samples: 0 };
      app.kcal.total += kcalPerSample(payload.acc_rms, payload.gyro_rms, app.config.player_weight_kg);
      app.kcal.samples += 1;
    }
  }
  if (topic === T.mode && payload.mode) app.session = { ...app.session, mode: payload.mode };
  app.latest[topic] = payload;
  app.recorder.message(topic, payload, now);
  if ([T.result, T.summary, T.media].includes(topic) && payload.round_id === currentRoundId()) {
    loadRound(payload.round_id);
    if (topic === T.result) { loadSession(); if (app.tab === "board") loadBoard(); }
  }
}

// ---------------------------------------------------------------- render loop
let pending = false;
function schedule() {
  if (pending) return;
  pending = true;
  requestAnimationFrame(() => { pending = false; render(); });
}

function render() {
  const state = app.latest[T.state];
  const playing = state && BUSY.includes(state.state);
  // จอผู้เล่นห้ามค้างอยู่ที่ scoreboard ระหว่างเล่น
  if (ROLE === "display" && playing && app.tab !== "live") setTab("live");
  $("#tab-board").disabled = ROLE === "display" && playing;
  $("#offline").hidden = app.connected;
  renderChips();
  renderSubline();
  if (app.tab === "live") renderLive();
  sound.apply(musicFor({ tab: app.tab, screen: app.screen, state: state?.state, song: state?.song }));
  renderSoundButton();
  renderJoy();
}

// ---------------------------------------------------------------- joystick บนหน้าเว็บ
// เลื่อนจอย (rlgl/station/nav จาก ESP เส้นชัย) = เลื่อนไฮไลต์ไปปุ่มถัดไปตามทิศ, กดปุ่มจอย = กดปุ่มที่ไฮไลต์
// ใช้เฉพาะจอผู้เล่น หน้าเลือกเกม และหน้าผล ระหว่างเกม (calibrate → จบรอบ) ปุ่มจอยคุมเกมผ่าน game engine เหมือนเดิม
// ลูกศร / Enter บนคีย์บอร์ดใช้แทนจอยได้ (ไว้ลองตอนไม่มีจอย)
const JOY_SCREENS = ["setup", "result", "duel", "dres"];
const JOY_SKIP = "#res-board, #dr-board";  // ไปแท็บ scoreboard แล้วจอยใช้ต่อไม่ได้: ใช้เมาส์
const JOY_ATTRS = ["mode", "level", "name", "role"];
const joy = { key: null, shown: false, screen: null };

function joyScope() {
  if (ROLE !== "display") return null;
  if (!$("#video-modal").hidden) return $("#video-modal");
  if (app.tab !== "live" || !JOY_SCREENS.includes(app.screen)) return null;
  return $(`#v-${app.screen}`);
}

function joyItems(scope) {
  return [...scope.querySelectorAll("button, input")]
    .filter((el) => !el.disabled && !el.matches(JOY_SKIP) && el.offsetParent !== null);
}

function joyKey(el) {
  if (el.id) return `#${el.id}`;
  const attr = JOY_ATTRS.find((a) => el.dataset[a] !== undefined);
  return attr ? `${el.tagName}[data-${attr}="${el.dataset[attr]}"]` : el.textContent.trim();
}

function joyDefault(items) {
  // หน้าเลือกเกม: เกมที่เลือกอยู่ · หน้าผล / วิดีโอ: ปุ่มหลัก (PLAY AGAIN / CLOSE)
  return items.find((el) => el.matches(".game-card.active")) ?? items.find((el) => el.matches(".primary")) ?? items[0] ?? null;
}

function joyTarget(scope) {
  const items = joyItems(scope);
  if (joy.screen !== scope.id) { joy.screen = scope.id; joy.key = null; }  // เปลี่ยนหน้า: เริ่มที่ปุ่มหลักของหน้านั้น
  const cur = items.find((el) => joyKey(el) === joy.key) ?? joyDefault(items);
  if (cur) joy.key = joyKey(cur);
  return { items, cur };
}

function joyNav(dir) {
  const scope = joyScope();
  if (!scope) return;
  const { items, cur } = joyTarget(scope);
  if (!cur) return;
  if (joy.shown) {
    const at = cur.getBoundingClientRect();
    const others = items.filter((el) => el !== cur);
    const next = others[pickNext(at, others.map((el) => el.getBoundingClientRect()), dir)];
    if (next) joy.key = joyKey(next);
  }
  joy.shown = true;  // ดันครั้งแรก: แค่โชว์ว่าเลือกอะไรอยู่
  renderJoy(true);
}

function joyPress() {
  const scope = joyScope();
  if (!scope) return;
  const { cur } = joyTarget(scope);
  if (!cur) return;
  if (!joy.shown) { joy.shown = true; renderJoy(true); return; }  // กดครั้งแรก: โชว์ไฮไลต์ก่อน ไม่กดมั่ว
  if (cur.tagName === "INPUT") cur.focus(); else cur.click();
  schedule();
}

function renderJoy(scroll = false) {
  const scope = joyScope();
  const cur = scope && joy.shown ? joyTarget(scope).cur : null;
  for (const el of $$(".joy-focus")) if (el !== cur) el.classList.remove("joy-focus");
  if (!cur) return;
  cur.classList.add("joy-focus");
  if (scroll) cur.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function renderSoundButton() {
  const button = $("#sound-toggle");
  // เปิดหลายแท็บ: เสียงดังแค่แท็บที่คลิกล่าสุด แท็บอื่นบอกว่าเสียงอยู่อีกแท็บ (คลิกที่หน้านี้เพื่อย้ายเสียงมา)
  const text = !sound.enabled ? "♪ SOUND OFF" : sound.silenced ? "♪ SOUND IN OTHER TAB" : "♪ SOUND ON";
  if (button.textContent !== text) button.textContent = text;
  button.classList.toggle("off", !sound.enabled || sound.silenced);
}

function deviceStatus(id) {
  if (id === "broker") return app.broker === null ? "unknown" : app.broker ? "online" : "offline";
  return app.latest[`rlgl/status/${id}`]?.status ?? "unknown";
}

function chipsHtml() {
  return DEVICES.map(([id, label]) => `<span class="chip ${deviceStatus(id)}"><i></i>${label}</span>`).join("");
}

function renderChips() {
  const html = chipsHtml();
  const top = $("#device-chips");
  if (top.innerHTML !== html) top.innerHTML = html;
}

/** ข้อความต่อท้ายเมื่อชีพจรของรอบเป็นค่าประมาณ (bpm_est) ไม่ใช่ค่าที่ ESP ยืนยัน */
function bpmEst(data) {
  return data?.bpm_estimated ? " · estimate" : "";
}

// ชื่อเกมมุมซ้ายบน: ตามเกมของรอบที่กำลังแสดง (หรือเกมที่เลือกไว้)
const GAME_TITLES = {
  rlgl: ['<span class="red">RED LIGHT</span> · <span class="green">GREEN LIGHT</span>', "Red Light · Green Light"],
  sniper: ['<span class="red">SNIPER</span> DUEL', "Sniper Duel"],
  dance: ['<span class="yellow">JUST</span> <span class="cyan">DANCE</span>', "Just Dance"],
};

function renderTitle() {
  const state = app.latest[T.state];
  const playing = state && state.state !== "IDLE" && app.screen !== "setup" && app.tab !== "board";
  const mode = (playing ? state.mode || app.round?.mode : null) || app.session.mode || "rlgl";
  const [html, text] = GAME_TITLES[mode] ?? GAME_TITLES.rlgl;
  const h1 = $(".brand h1");
  if (h1.dataset.mode !== mode) {
    h1.dataset.mode = mode;
    h1.innerHTML = html;
    document.title = text;
  }
}

function renderSubline() {
  renderTitle();
  const state = app.latest[T.state];
  let text;
  if (app.tab === "board") {
    const o = app.board.overview;
    text = o ? `${o.counts.all} rounds played${o.last_ended_at ? ` · last round ${timeOfDay(o.last_ended_at)}` : ""}` : "scoreboard";
  } else if (state && state.state !== "IDLE" && app.screen !== "setup") {
    const sniperMode = (state.mode || app.round?.mode || app.session.mode) === "sniper";
    const player = app.round?.player ?? "guest";
    text = sniperMode
      ? `sniper mode · round ${roundLabel(app.round?.number).slice(1)} · ${player} (runner) vs ${app.round?.sniper ?? "guest"} (sniper)`
      : `round ${roundLabel(app.round?.number).slice(1)} · player: ${player}`;
  } else if (app.session.mode === "sniper") {
    const s = app.session;
    text = `sniper mode · round ${roundLabel(s.next_round_number).slice(1)} · ${s.player?.name ?? "runner?"} vs ${s.sniper?.name ?? "sniper?"}`;
  } else {
    const who = app.session.player ? `player: ${app.session.player.name}` : "new player";
    text = `round ${roundLabel(app.session.next_round_number).slice(1)} · ${who}`;
  }
  $("#subline").textContent = text;
}

const timeOfDay = (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

// ---------------------------------------------------------------- tabs
function setTab(tab) {
  app.tab = tab;
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $("#live").hidden = tab !== "live";
  $("#board").hidden = tab !== "board";
  if (tab === "board") { streams(null); loadBoard(); } else { app.screen = null; }
  schedule();
}

// ---------------------------------------------------------------- live screens
function renderLive() {
  const state = app.latest[T.state];
  const screen = screenFor({
    connected: app.connected, state: state?.state, roundId: state?.round_id, dismissedRound: app.dismissed,
    mode: state?.mode,
  });
  let shown = screen === "offline" ? app.screen ?? "setup" : screen;
  // โหมด sniper มีหน้าผลของตัวเอง: บอกชัดว่า runner หรือ sniper ชนะ
  if (shown === "result" && (state?.mode || app.round?.mode) === "sniper") shown = "duel";
  if (shown === "result" && (state?.mode || app.round?.mode) === "dance") shown = "dres";
  if (shown !== app.screen) {
    app.screen = shown;
    for (const name of ["setup", "calibrate", "play", "sniper", "dance", "result", "duel", "dres"]) $(`#v-${name}`).hidden = name !== shown;
    if (shown === "setup") { loadRecent(); loadSession(); }
    streams(shown);
  }
  ({ setup: renderSetup, calibrate: renderCalibrate, play: renderPlay, sniper: renderSniper, dance: renderDance,
    result: renderResult, duel: renderDuel, dres: renderDanceResult })[shown]?.();
  renderControls();
}

// ภาพสดจาก Pi: เปิด connection เฉพาะหน้าที่ต้องใช้ เพื่อไม่ให้ Pi ส่งภาพเปล่า ๆ
function streams(screen) {
  for (const holder of $$("[data-stream]")) {
    const visible = !!screen && holder.closest("section")?.id === `v-${screen}`;
    attachStream(holder, visible);
  }
}

function attachStream(holder, on) {
  let img = $("img", holder);
  let placeholder = $(".placeholder", holder);
  if (!placeholder) {
    placeholder = document.createElement("div");
    placeholder.className = "placeholder";
    holder.prepend(placeholder);
  }
  const url = app.config.stream_url;
  if (!on || !url) {
    if (img) { img.src = ""; img.remove(); }
    placeholder.hidden = false;
    placeholder.innerHTML = url
      ? `${sprite("camera", 6)}<div class="label">CAMERA PAUSED</div>`
      : `${sprite("camera", 6)}<div class="label">NO CAMERA STREAM SET</div><div class="small muted">Set RLGL_STREAM_URL to the Pi's MJPEG address and restart the backend</div>`;
    return;
  }
  if (img) return;
  img = document.createElement("img");
  img.alt = "Live camera from the Pi";
  placeholder.hidden = false;
  placeholder.innerHTML = `${sprite("camera", 6)}<div class="label">CONNECTING TO THE PI CAMERA…</div><div class="small muted">${esc(url)}</div>`;
  img.onload = () => { placeholder.hidden = true; };
  img.onerror = () => {
    placeholder.hidden = false;
    placeholder.innerHTML = `${sprite("camera", 6)}<div class="label red">NO SIGNAL FROM THE PI CAMERA</div><div class="small muted">${esc(url)} · retrying</div>`;
    img.remove();
    setTimeout(() => { if (holder.closest("section") && !holder.closest("section").hidden) attachStream(holder, true); }, 4000);
  };
  // ใส่เลขกันแคชทุกครั้ง: ถ้าใช้ URL เดิม browser จะเอาเฟรมสุดท้ายของ <img> ตัวก่อน (เช่นหน้า calibrate) มาแสดงค้าง
  // แทนที่จะเปิด stream ใหม่ ภาพในหน้า sniper / play เลยนิ่งเหมือนกล้องค้าง
  img.src = `${url}${url.includes("?") ? "&" : "?"}v=${Date.now()}`;
  holder.prepend(img);
}

// Pi แบบใหม่ (aim.mode = "body"): โดน = crosshair แตะตัว Pi ระบายพื้นที่ที่ยิงโดนได้ลงบนภาพเอง หน้าเว็บวาดแค่วงเล็งเล็กๆ ตรงกลาง
// Pi แบบเก่า (ไม่มี mode / "box"): กรอบ HIT ZONE ต้องตรงกับกรอบที่ Pi ใช้ตัดสิน (สัดส่วนของ "ภาพ" ไม่ใช่ของกล่อง scope)
// ภาพแสดงแบบ object-fit: contain จึงมีขอบดำเมื่อสัดส่วนไม่เท่ากัน → คำนวณขนาดภาพที่แสดงจริงแล้วตั้งขนาดกรอบเป็น px
function fitHitbox(holder, aim) {
  const box = holder && $(".hitbox", holder);
  if (!box) return;
  const reticle = aim?.mode === "body";
  box.classList.toggle("reticle", reticle);
  if (reticle) { box.style.width = ""; box.style.height = ""; return; }
  const img = $("img", holder);
  const bw = num(aim?.box_w) ? aim.box_w : 0.22, bh = num(aim?.box_h) ? aim.box_h : 0.34;
  if (!img || !img.naturalWidth || !holder.clientWidth) {
    box.style.width = `${bw * 100}%`; box.style.height = `${bh * 100}%`;
    return;
  }
  const scale = Math.min(holder.clientWidth / img.naturalWidth, holder.clientHeight / img.naturalHeight);
  box.style.width = `${Math.round(bw * img.naturalWidth * scale)}px`;
  box.style.height = `${Math.round(bh * img.naturalHeight * scale)}px`;
}

function stepper(active) {
  const steps = ["GAME + NAMES", "CALIBRATE", "PLAY"];
  return steps.map((label, i) => {
    const n = i + 1;
    const cls = n < active ? "done" : n === active ? "now" : "";
    const line = i < steps.length - 1 ? `<div class="step-line ${n < active ? "done" : ""}"></div>` : "";
    return `<div class="step ${cls}"><span>${n < active ? "✓" : n}</span><span>${label}</span></div>${line}`;
  }).join("");
}

function segbar(el, count, on, extra = () => "") {
  if (el.children.length !== count) el.innerHTML = "<i></i>".repeat(count);
  [...el.children].forEach((seg, i) => { seg.className = `${i < on ? "on" : ""} ${extra(i, on)}`.trim(); });
}

// ---- 1) เลือกเกม + ใส่ชื่อ (ไม่มีคำอธิบาย: การ์ดเกมสองใบ กดใบเดียวก็เลือกเกม)
let lastSetupKey = "";
let setupMsg = "";  // ข้อความผิดพลาด (ชื่อใช้ไม่ได้ ฯลฯ) ว่าง = ไม่แสดง
function renderSetup() {
  const mode = app.session.mode || "rlgl";
  const level = app.session.level || "easy";
  const key = JSON.stringify([mode, level, app.recent, app.session.player, app.session.sniper, app.latest[T.result], app.connected,
    DEVICES.map(([id]) => deviceStatus(id)), setupMsg]);
  if (key === lastSetupKey) return;
  lastSetupKey = key;
  const duel = mode === "sniper";
  $("#v-setup [data-stepper]").innerHTML = stepper(1);
  $$("#v-setup [data-mode]").forEach((b) => {
    const on = b.dataset.mode === mode;
    b.classList.toggle("active", on);
    b.setAttribute("aria-checked", String(on));
  });
  $("#level-picker").hidden = mode !== "dance";
  $$("#level-picker [data-level]").forEach((b) => {
    const on = b.dataset.level === level;
    b.classList.toggle("active", on);
    b.setAttribute("aria-checked", String(on));
  });
  $("#solo-setup").hidden = duel;
  $("#duel-setup").hidden = !duel;
  $("#swap-roles").hidden = !duel;
  $("#guest").textContent = duel ? "PLAY WITHOUT NAMES" : "PLAY WITHOUT A NAME";
  if (duel) renderDuelSetup();
  else {
    const input = $("#name");
    const saved = app.session.player?.name ?? "";
    if (document.activeElement !== input) input.value = saved;
    $("#recent").innerHTML = app.recent.filter((n) => n !== saved)
      .map((n) => `<button class="chip-btn" data-name="${esc(n)}">${esc(n)}</button>`).join("");
  }
  $("#name-status").textContent = setupMsg;

  const result = app.latest[T.result];
  const cancelled = result?.result === "ABORTED" && result.round_id === currentRoundId();
  $("#cancelled").hidden = !cancelled;
  if (cancelled) $("#cancelled-text").textContent = causeText(result);

  $("#device-chips-2").innerHTML = chipsHtml();
  const down = DEVICES.filter(([id]) => deviceStatus(id) !== "online").length;
  const summary = $("#device-summary");
  summary.textContent = down === 0 ? "ALL ONLINE" : `${down} NOT ONLINE`;
  summary.className = `label ${down === 0 ? "green" : "red"}`;
}

async function submitName(raw) {
  const name = (raw ?? $("#name").value).trim().toUpperCase();
  if (!name) { setupMsg = "Type a name first"; schedule(); return; }
  try {
    app.session = await post("/api/session", { name });
    $("#name").value = name;
    setupMsg = "";
    loadRecent();
  } catch (error) {
    setupMsg = `Name not accepted: ${error.message}`;
  }
  lastSetupKey = "";
  schedule();
}

// ---- 1b) โหมด sniper: runner + sniper
const ROLE_API = { runner: "/api/session", sniper: "/api/session/sniper" };

function roleName(role) {
  return (role === "runner" ? app.session.player : app.session.sniper)?.name ?? null;
}

function renderDuelSetup() {
  for (const role of ["runner", "sniper"]) {
    const input = $(`#${role}-name`);
    const saved = roleName(role);
    if (document.activeElement !== input) input.value = saved ?? "";
    const other = roleName(role === "runner" ? "sniper" : "runner");
    $(`[data-recent="${role}"]`).innerHTML = app.recent.filter((n) => n !== other && n !== saved).slice(0, 3)
      .map((n) => `<button class="chip-btn" data-role="${role}" data-name="${esc(n)}">${esc(n)}</button>`).join("");
  }
}

async function submitRole(role, raw) {
  const input = $(`#${role}-name`);
  const name = (raw ?? input.value).trim().toUpperCase();
  if (!name) { setupMsg = `Type the ${role} name first`; lastSetupKey = ""; schedule(); return false; }
  if (name === roleName(role)) { setupMsg = ""; return true; }
  try {
    app.session = await post(ROLE_API[role], { name });
    setupMsg = "";
    input.value = name;
    loadRecent();
    return true;
  } catch (error) {
    setupMsg = error.message;
    return false;
  } finally {
    lastSetupKey = "";
    schedule();
  }
}

async function startDuel() {
  for (const role of ["runner", "sniper"]) {
    const typed = $(`#${role}-name`).value.trim();
    if (typed || !roleName(role)) {
      if (!(await submitRole(role))) return;
    }
  }
  sendCmd("start");
}

async function swapRoles() {
  try { app.session = await post("/api/session/swap", {}); setupMsg = ""; } catch (error) { setupMsg = error.message; }
  for (const role of ["runner", "sniper"]) $(`#${role}-name`).value = roleName(role) ?? "";
  lastSetupKey = "";
  schedule();
}

async function chooseMode(mode, level) {
  try {
    app.session = await post("/api/mode", level ? { mode, level } : { mode });
    setupMsg = "";
  } catch (error) {
    // backend รุ่นเก่า (ยังไม่ได้รีสตาร์ตหลังอัปเดตโค้ด) ไม่รู้จักโหมดใหม่ → ตอบ 422 แล้วโหมดเด้งกลับ
    setupMsg = error.message === "HTTP 422" || /mode/i.test(error.message)
      ? `This backend does not know ${mode === "dance" ? "JUST DANCE" : mode} yet · restart the backend and the game engine, then press Ctrl+F5`
      : `Could not switch game: ${error.message}`;
  }
  lastSetupKey = "";
  schedule();
}

// ---- ปุ่มคุมเกม: หน้าเว็บ → POST /api/cmd → rlgl/cmd/game → game engine
let opsMessage = "";
async function sendCmd(cmd) {
  try {
    await post("/api/cmd", { cmd });
    opsMessage = "";
  } catch (error) {
    opsMessage = `Not sent: ${error.message}`;
  }
  lastOpsKey = "";
  schedule();
}

function currentControls() {
  const state = app.latest[T.state];
  if (!state || ROLE !== "display") return [];
  const cal = app.latest[T.calibration]?.round_id === state.round_id ? app.latest[T.calibration] : null;
  // ยังไม่รู้ผลเช็ก touch (engine รุ่นเก่า) ถือว่าใช้ได้ ไม่แสดงปุ่ม FINISH
  const touchOk = cal && cal.check_touch ? cal.check_touch === "ok" : true;
  return controlsFor({ state: state.state, mode: state.mode, touchOk });
}

let lastOpsKey = "";
function renderControls() {
  const controls = currentControls();
  const key = JSON.stringify([app.screen, controls, opsMessage]);
  if (key === lastOpsKey) return;
  lastOpsKey = key;
  const hasSpace = controls.some((c) => c.key === "space" && !c.disabled);
  const html = controls.map((c) => `<button class="btn ${c.kind}" data-cmd="${c.cmd}" ${c.disabled ? "disabled" : ""}>${esc(c.label)}</button>`).join("")
    + (controls.length && hasSpace ? '<span class="hint">or press SPACE / the joystick button</span>' : "")
    + (opsMessage ? `<span class="msg">${esc(opsMessage)}</span>` : "");
  for (const box of $$("[data-ops]")) box.innerHTML = box.closest("section")?.id === `v-${app.screen}` ? html : "";
}

// ---- 2) calibrate (เช็ก sensor) → READY หรือ CALIBRATE_FAILED
const SENSOR_ROWS = [
  ["imu", "Wrist motion (MPU6050)", "ESP wrist · gyro + accelerometer"],
  ["heart", "Heart rate (KY-039)", "ESP wrist · finger sensor"],
  ["camera", "Camera (MediaPipe)", "Pi 5 · sees your whole body"],
  ["distance", "Distance (ultrasonic)", "ESP finish · ultrasonic"],
  ["touch", "Finish touch", "ESP finish · metal plate"],
  ["station", "Joystick + servo", "ESP finish · button + camera servo"],
];
const CHECK_CLASS = { ok: "ok", wait: "wait", fail: "bad", off: "off" };

function renderCalibrate() {
  const state = app.latest[T.state];
  const ready = state.state === "READY";
  const failed = state.state === "CALIBRATE_FAILED";
  // เกม 2 แสดงภาพกล้องกลับซ้าย-ขวา (เหมือนกระจก) ตั้งแต่ calibrate
  $("#v-calibrate [data-stream]").classList.toggle("mirror", (state.mode || app.session.mode) === "sniper");
  $("#v-calibrate [data-stepper]").innerHTML = stepper(ready ? 3 : 2);
  const roundId = currentRoundId();
  const cal = app.latest[T.calibration]?.round_id === roundId ? app.latest[T.calibration] : null;
  const now = Date.now();

  const badge = $("#cal-badge");
  if (cal?.player_detected) { badge.textContent = "PLAYER DETECTED"; badge.className = "badge"; }
  else if (cal) { badge.textContent = "NO PLAYER IN VIEW"; badge.className = "badge bad"; }
  else { badge.textContent = "WAITING FOR THE PI"; badge.className = "badge warn"; }

  const pct = ready || failed ? 100 : num(cal?.progress) ? Math.round(cal.progress * 100) : null;
  segbar($("#cal-bar"), 25, pct === null ? 0 : Math.round((pct / 100) * 25));
  $("#cal-pct").textContent = pct === null ? "--%" : `${pct}%`;
  $("#cal-bar-label").textContent = ready ? "CALIBRATED" : failed ? "CHECK FAILED" : "CALIBRATING";
  const hold = $("#cal-hold");
  hold.hidden = ready || failed || !(num(cal?.progress) && num(cal?.baseline_s));
  if (!hold.hidden) $("#cal-left").textContent = String(Math.max(0, Math.ceil((1 - cal.progress) * cal.baseline_s)));

  // ผลเช็กของแต่ละ sensor มาจาก game engine (check_<ชื่อ> = ok / wait / fail / off)
  const heartNow = bpmFresh(app.bpmAt, now) ? app.heart : null;
  const distance = app.latest[T.distance]?.distance_cm;
  const value = {
    imu: { ok: "OK", wait: "...", fail: "NO DATA", off: "NOT USED" },
    heart: { ok: heartNow ? `${heartNow.bpm} BPM${heartNow.estimated ? " EST." : ""}` : "OK", wait: "...", fail: "NO PULSE", off: "NOT USED" },
    camera: { ok: "OK", wait: "...", fail: "NOT SEEN", off: "NOT USED" },
    distance: { ok: num(distance) ? `${(distance / 100).toFixed(2)} m` : "OK", wait: "...", fail: "NO DATA", off: "NOT USED" },
    touch: { ok: "ONLINE", wait: "...", fail: "OFFLINE", off: "USE FINISH BUTTON" },
    station: { ok: "ONLINE", wait: "...", fail: "OFFLINE", off: "NOT USED" },
  };
  $("#checks").innerHTML = SENSOR_ROWS.map(([key, title, text]) => {
    const status = cal?.[`check_${key}`] ?? "wait";
    return `<div class="check ${CHECK_CLASS[status] ?? "wait"}"><i></i>
      <div><b>${esc(title)}</b><span class="small">${esc(text)}</span></div><span class="val">${esc(value[key][status] ?? "--")}</span></div>`;
  }).join("");

  const box = $("#cal-status");
  const names = Object.fromEntries(SENSOR_ROWS.map(([key, title]) => [key, title.split(" (")[0]]));
  const skipped = String(cal?.skipped || "").split(",").filter(Boolean).map((k) => names[k] ?? k);
  if (ready) {
    box.className = "cal-status ok";
    box.innerHTML = skipped.length
      ? `<b>READY</b><span>Playing without: ${esc(skipped.join(", "))}</span>`
      : "<b>ALL SENSORS OK</b><span>Ready to start</span>";
  } else if (failed) {
    const list = String(state.failed || cal?.failed || "").split(",").filter(Boolean).map((k) => names[k] ?? k).join(", ");
    box.className = "cal-status bad";
    box.innerHTML = `<b>CHECK FAILED</b><span>${esc(list || "a sensor")} · fix it, then press START to calibrate again</span>`;
  } else {
    box.className = "cal-status";
    box.innerHTML = "<b>CHECKING SENSORS…</b><span>Stand still with your whole body in view</span>";
  }
  // เลือก JUST DANCE แล้วแต่ game engine เริ่มรอบเป็นโหมดอื่น = engine ยังเป็นโค้ดเก่า (ไม่รู้จักโหมดนี้)
  const picked = app.session.mode;
  const level = app.session.level;
  if (picked === "dance" && state.mode === "dance" && level && state.level !== level) {
    box.className = "cal-status bad";
    box.innerHTML = `<b>THE GAME ENGINE STARTED ${esc(LEVEL_NAME[state.level] ?? "JUST DANCE")}</b><span>You picked ${esc(LEVEL_NAME[level] ?? level)} ·
      press ◀ CHANGE GAME, restart the game engine (python -m engine) so it knows the levels, then try again</span>`;
  }
  if (picked && state.mode && picked !== state.mode) {
    box.className = "cal-status bad";
    box.innerHTML = `<b>THE GAME ENGINE STARTED ${esc(MODE_NAME[state.mode] ?? state.mode)}</b><span>You picked ${esc(MODE_NAME[picked] ?? picked)} ·
      press ◀ CHANGE GAME, restart the game engine (python -m engine) so it knows this game, then try again</span>`;
  }
}

const MODE_NAME = { rlgl: "RED LIGHT GREEN LIGHT", sniper: "SNIPER", dance: "JUST DANCE" };
const LEVEL_NAME = { easy: "EASY", medium: "MEDIUM", hard: "HARD" };

/** กลับไปหน้าเลือกเกม: ถ้ามีรอบค้างอยู่ (calibrate / พร้อมเล่น) ยกเลิกรอบก่อน */
async function backToSetup() {
  const state = app.latest[T.state]?.state;
  if (state && BUSY.includes(state)) await sendCmd("abort");
  app.dismissed = currentRoundId();
  lastSetupKey = "";
  setTab("live");
  schedule();
}

// นับถอยหลังทับหน้าเกม: animation → 3, 2, 1 → GO!
function renderCountdown(section) {
  const state = app.latest[T.state];
  const overlay = $(".cd-overlay", section);
  const now = Date.now();
  let phase = null;
  if (state.state === "COUNTDOWN") phase = countdownPhase(state, app.stateAt ?? now, now);
  else if (app.goAt && now - app.goAt < GO_FLASH_MS) phase = { phase: "go" };
  overlay.hidden = !phase;
  if (!phase) return;
  const key = phase.phase === "count" ? `count-${phase.number}` : phase.phase;
  if (overlay.dataset.key !== key) {
    overlay.dataset.key = key;
    if (phase.phase === "intro") {
      overlay.innerHTML = `<div class="cd-intro"><div class="cd-runner">${sprite(state.mode === "dance" ? "dancer" : "runner", 8)}</div>
        <div class="cd-title">GET READY!</div><div class="cd-sub">${state.mode === "sniper" ? `Runner: dodge the crosshair · survive ${SNIPER_LIMIT_S} s`
          : state.mode === "dance" ? "Touch every target with the named hand / foot" : "Walk on GREEN · freeze on RED"}</div></div>`;
    } else if (phase.phase === "count") {
      overlay.innerHTML = `<div class="cd-num">${phase.number}</div>`;
    } else {
      overlay.innerHTML = '<div class="cd-num go">GO!</div>';
    }
  }
  schedule(); // วาดต่อจนนับครบ
}

// ---- 3) ไฟเขียว/แดง
const BANNERS = {
  GREEN_LIGHT: ["green", "on-g", "GREEN LIGHT", "Walk to the finish"],
  TRANSITION: ["yellow", "on-y", "SLOW DOWN!", "Red light in a moment · get ready to freeze"],
  RED_LIGHT: ["red", "on-r", "RED LIGHT", "Freeze! The camera is watching"],
  COUNTDOWN: ["grey", "", "GET READY", "The round starts in a moment"],
};

let trackBuilt = false;
function buildTrack() {
  const track = $("#play-track");
  const metres = Math.floor(app.config.track_cm / 100);
  let html = '<div class="ground"></div><div class="ticks">';
  for (let m = 0; m <= metres; m++) html += `<span class="tick" style="left:${4 + (m * 100 / app.config.track_cm) * 88}%">${m}m</span>`;
  html += "</div>";
  for (let i = 0; i < 14; i++) html += `<span class="star" style="left:${(i * 37) % 97}%;top:${12 + ((i * 53) % 55)}%"></span>`;
  html += '<span class="start">START<br>▮<br>▮<br>▮</span>';
  html += `<span class="finish">· FINISH<br>${sprite("flag", 5)}</span>`;
  html += `<span class="runner" id="runner" style="left:4%"><span class="tag" id="frozen" hidden>FROZEN?</span><span id="runner-art"></span></span>`;
  track.innerHTML = html;
  trackBuilt = true;
}

let runnerFrame = 0;
function renderPlay() {
  const state = app.latest[T.state];
  const [color, lightClass, title, sub] = BANNERS[state.state] ?? BANNERS.GREEN_LIGHT;
  $("#play-banner").className = `banner ${color}`;
  $("#play-light").className = `light ${lightClass}`;
  $("#play-title").textContent = title;
  $("#play-sub").textContent = sub;
  $("#play-time").textContent = countdown(state.remaining_s);
  const limit = app.limit ?? ROUND_LIMIT_S;
  segbar($("#play-timebar"), 20, num(state.remaining_s) ? Math.ceil((state.remaining_s / limit) * 20) : 0);
  $("#play-limit").textContent = `Round limit ${Math.round(limit)} s`;

  if (!trackBuilt) buildTrack();
  const where = progress(liveDistanceCm(app.latest[T.progress], app.latest[T.distance], state.round_id), app.config.track_cm);
  $("#play-dist").textContent = where ? `${where.covered_m.toFixed(1)} m / ${where.total_m.toFixed(1)} m` : `-- m / ${(app.config.track_cm / 100).toFixed(1)} m`;
  $("#play-pct").textContent = where ? `${Math.round(where.ratio * 100)}%` : "--%";
  const segs = where ? Math.round(where.ratio * 25) : 0;
  segbar($("#play-distbar"), 25, segs, (i, on) => (i === on - 1 ? "head" : ""));
  $("#runner").style.left = `${4 + (where ? where.ratio : 0) * 88}%`;
  const walking = state.state === "GREEN_LIGHT";
  const art = walking && runnerFrame % 2 ? "runner2" : "runner";
  const runnerArt = $("#runner-art");
  if (runnerArt.dataset.art !== art) { runnerArt.dataset.art = art; runnerArt.innerHTML = sprite(art, 6); }
  $("#frozen").hidden = state.state !== "RED_LIGHT";
  renderHearts($("#v-play"));
  renderCountdown($("#v-play"));
}

function renderHearts(section) {
  const timeline = app.recorder.timeline();
  const values = timeline.round_id === currentRoundId() ? timeline.bpm.map((b) => b.v) : [];
  const fresh = bpmFresh(app.bpmAt, Date.now());
  const bpm = fresh ? app.heart?.bpm : null;
  const estimated = (fresh && app.heart?.estimated) || timeline.bpm_estimated;
  const rest = timeline.bpm_rest ?? app.round?.bpm_rest;
  const facts = [
    values.length ? `AVG ${Math.round(values.reduce((a, b) => a + b, 0) / values.length)}` : null,
    values.length ? `MAX ${Math.max(...values)}` : null,
    num(rest) ? `REST ${Math.round(rest)}` : null,
  ].filter(Boolean).join(" · ");
  for (const panel of $$("[data-heart]", section)) {
    if (!panel.dataset.built) {
      const compact = panel.hasAttribute("data-compact");
      panel.innerHTML = `<div style="text-align:center">${sprite("heart", compact ? 6 : 8)}<br><span class="live-tag" data-live>■ LIVE</span></div>
        <div><div class="label" data-hlabel>HEART RATE</div><div class="bpm"><span data-bpm>--</span><small>BPM</small></div><div class="label" data-facts style="color:var(--text)"></div></div>
        ${compact ? "" : '<canvas class="chart" data-chart></canvas>'}`;
      if (compact) panel.style.gridTemplateColumns = "auto 1fr";
      panel.dataset.built = "1";
    }
    $("[data-bpm]", panel).textContent = bpm ?? "--";
    $("[data-hlabel]", panel).textContent = estimated ? "HEART RATE · EST." : "HEART RATE";
    $("[data-facts]", panel).textContent = facts || (fresh ? "" : "no reading for 10 s");
    const tag = $("[data-live]", panel);
    tag.textContent = fresh ? "■ LIVE" : "NO SIGNAL";
    tag.className = `live-tag ${fresh ? "" : "stale"}`;
    const chart = $("[data-chart]", panel);
    if (chart) bpmChart(chart, app.bpmPoints, Date.now());
  }
}

// ---- 4) sniper
// ส่วนของตัวที่ crosshair แตะ (aim.part จาก Pi) ภาพเกม 2 กลับซ้าย-ขวา จึงไม่บอกว่าซ้ายหรือขวา
function aimPartName(part) {
  if (!part) return "";
  if (part === "head") return "HEAD";
  if (part === "torso") return "BODY";
  if (part.endsWith("_arm")) return "ARM";
  if (part.endsWith("_leg")) return "LEG";
  return part.toUpperCase();
}

function renderSniper() {
  const state = app.latest[T.state];
  const now = Date.now();
  const aim = app.latest[T.aim]?.round_id === state.round_id && now - (app.aimAt ?? 0) < AIM_STALE_MS ? app.latest[T.aim] : null;
  const justHit = now - app.lastHitAt < HIT_FLASH_MS;
  const justMiss = now - app.lastMissAt < MISS_FLASH_MS;
  const fireMode = num(state.shots);  // engine แบบกดยิง ส่ง shots / misses มาด้วย
  const lock = aim && num(aim.lock_s) ? aim.lock_s : 0;
  // เกณฑ์ lock มาจาก game engine (0.5 วิ) ก่อน: Pi รุ่นเก่ายังส่ง lock_limit_s 1.0
  const limit = num(state.lock_limit_s) ? state.lock_limit_s : aim && num(aim.lock_limit_s) ? aim.lock_limit_s : 0.5;

  let tag, alert, title, text;
  const armed = fireMode && aim && lock >= limit && aim.in_box;
  const hitPart = aimPartName(app.lastHitPart);
  const aimPart = aim?.in_box ? aimPartName(aim.part) : "";
  if (justHit) { tag = ["hit", "HIT! −1 LIFE"]; alert = "red"; title = hitPart ? `HIT! · ${hitPart}` : "HIT!"; text = fireMode ? "The sniper fired while you were locked on" : "You stayed in the crosshair too long"; }
  else if (armed) { tag = ["hit", "LOCKED · FIRE!"]; alert = "red"; title = aimPart ? `LOCKED · ${aimPart}` : "LOCKED ON!"; text = "The sniper can fire now · MOVE!"; }
  else if (justMiss) { tag = ["safe", "MISSED!"]; alert = "grey"; title = "MISSED!"; text = "The sniper fired too early · keep moving"; }
  else if (!aim) { tag = ["safe", "NO AIM DATA"]; alert = "grey"; title = "WAITING…"; text = "No aim data from the Pi yet"; }
  else if (aim.in_box) { tag = ["", `! LOCKING ON · ${lock.toFixed(1)} s`]; alert = "yellow"; title = aimPart ? `AIM ON ${aimPart}` : "LOCKING ON!"; text = "MOVE! Get out of the crosshair"; }
  else { tag = ["safe", "SAFE"]; alert = "green"; title = "SAFE"; text = "Keep dodging until the time runs out"; }
  $("#sn-alert").className = `hud hud-alert ${alert}`;
  $("#sn-flash").classList.toggle("on", justHit);
  $("#sn-alert-title").textContent = title;
  $("#sn-alert-text").textContent = text;
  $("#sn-box").classList.toggle("locked", !!aim?.in_box);
  fitHitbox($("#v-sniper [data-stream]"), aim);
  // แถบยาวเต็มจอ 40 ช่อง: 60% แรก = ยังไม่ครบ lock, 40% หลัง (สีแดง) = ใกล้ครบ / ครบแล้ว
  segbar($("#sn-lockbar"), 40, Math.round(Math.min(1, lock / limit) * 40), (i) => (i >= 24 ? "hot" : ""));
  $("#sn-lock").textContent = armed ? "LOCKED · FIRE!" : `${lock.toFixed(1)} / ${limit.toFixed(1)} s`;


  const lives = num(state.lives) ? state.lives : 3;
  const total = Math.max(3, lives + (state.hits ?? 0));
  const livesKey = `${lives}/${total}`;
  const livesEl = $("#sn-lives");
  if (livesEl.dataset.key !== livesKey) {
    livesEl.dataset.key = livesKey;
    // เลือด = หัวใจ 1 ดวงต่อ 1 ชีวิต (ดวงที่เสียไปเป็นสีเทา)
    livesEl.innerHTML = Array.from({ length: total }, (_, i) => `<span class="${i < lives ? "" : "lost"}">${sprite("heart", 6)}</span>`).join("");
  }
  const hits = state.hits ?? 0;
  $("#sn-hits").textContent = `${hits} HIT${hits === 1 ? "" : "S"} TAKEN`;
  $("#sn-time").textContent = countdown(state.remaining_s);
  // แถบเวลาที่เหลือ: runner ต้องรอดจนหมด
  const fullTime = app.limit ?? SNIPER_LIMIT_S;
  segbar($("#sn-timebar"), 30, num(state.remaining_s) ? Math.ceil((state.remaining_s / fullTime) * 30) : 0);
  $("#sn-time").classList.toggle("low", num(state.remaining_s) && state.remaining_s <= 10);
  const kcal = app.kcal.roundId === state.round_id && app.kcal.samples ? app.kcal.total : null;
  $("#sn-kcal").textContent = kcal === null ? "--" : kcal.toFixed(1);
  renderHearts($("#v-sniper"));
  renderCountdown($("#v-sniper"));
}

// ---- 4b) JUST DANCE: เป้าซ้อนบนภาพสด (Pi กลับซ้าย-ขวาให้แล้ว) + HUD
const PIXEL_HAND = ["...x.x...", ".x.x.x.x.", ".x.x.x.x.", ".xxxxxxx.", "xxxxxxxx.", "xxxxxxxx.", ".xxxxxxx.", "..xxxxx..", "..xxxxx.."];
const PIXEL_FOOT = ["xx.x.x.", "xx.....", ".......", ".xxxxx.", "xxxxxxx", "xxxxxxx", ".xxxxx.", ".xxxx..", ".xxxx..", "..xxx.."];
const PIXEL_WAIST = ["xxxxxxxxx", "xxxxxxxxx", "xxxx.xxxx", "xxx...xxx", "xxx...xxx", "xxx...xxx", "xxx...xxx"];
const PIXEL_KNEE = ["xxx....", "xxx....", "xxx....", "xxxx...", ".xxxxx.", "..xxxxx", "....xxx", "....xxx"];
const PIXEL_HEAD = ["..xxxxx..", ".xxxxxxx.", "xxxxxxxxx", "xx.xxx.xx", "xxxxxxxxx", "xxx...xxx", ".xxxxxxx.", "..xxxxx.."];
const iconCache = {};
/** ไอคอนมือ / เท้าแบบ pixel (สีตาม currentColor) มือซ้ายกับขวากลับด้านกัน */
function partIcon(part) {
  if (iconCache[part]) return iconCache[part];
  const rows = part === "w" ? PIXEL_WAIST : part === "hd" ? PIXEL_HEAD : part.endsWith("k") ? PIXEL_KNEE
    : part.endsWith("h") ? PIXEL_HAND : PIXEL_FOOT;
  const flip = part === "rh" || part === "lf" || part === "lk";
  const w = rows[0].length, h = rows.length;
  let rects = "";
  rows.forEach((r, y) => [...r].forEach((ch, x) => { if (ch === "x") rects += `<rect x="${flip ? w - 1 - x : x}" y="${y}" width="1" height="1"/>`; }));
  iconCache[part] = `<svg viewBox="0 0 ${w} ${h}" fill="currentColor" shape-rendering="crispEdges" aria-hidden="true">${rects}</svg>`;
  return iconCache[part];
}

/** ตำแหน่งภาพที่แสดงจริงในกล่อง (object-fit: contain มีขอบดำเมื่อสัดส่วนไม่เท่ากัน) */
function shownImage(holder) {
  const img = $("img", holder);
  const W = holder.clientWidth, H = holder.clientHeight;
  if (!img || !img.naturalWidth) return { left: 0, top: 0, width: W, height: H };
  const scale = Math.min(W / img.naturalWidth, H / img.naturalHeight);
  const width = img.naturalWidth * scale, height = img.naturalHeight * scale;
  return { left: (W - width) / 2, top: (H - height) / 2, width, height };
}

/** เป้าแตะ: วงสีตามข้าง + วง approach ที่หดเข้ามาตามเวลาที่เหลือของท่า (แบบ osu!) */
function targetHtml(t, rect, cls, approach) {
  const d = Math.max(40, Math.round(t.r * 2 * rect.width));
  const x = Math.round(rect.left + t.x * rect.width), y = Math.round(rect.top + t.y * rect.height);
  const label = cls === "hit" ? "HIT!" : cls === "miss" ? "MISS" : DANCE_PART_LABEL[t.part];
  return `<div class="dt ${t.part[0]} ${cls}" style="left:${x}px;top:${y}px;--d:${d}px;--a:${approach.toFixed(3)}"><div class="ring"></div>
    <div class="disc">${partIcon(t.part)}</div><span class="tag">${label}</span></div>`;
}

const SIDE_COLOR = { l: "var(--cyan)", r: "var(--pink)", w: "var(--yellow)", h: "var(--text)" };
const FOLLOW_SCALE = 1.7;  // วงตามลูกบอล = รัศมีลูกบอล × ค่านี้ (เท่ากับ Pi)
/** slider (ท่าลาก) แบบ osu!: รางสีเข้มขอบขาว, วงเริ่ม + approach circle, ลูกบอลวิ่งตามเส้น + วงตาม (เขียว = ตามทัน) */
function sliderHtml(drag, rect, state, msg, judged, now) {
  const px = drag.pts.map((p) => ({ x: rect.left + p.x * rect.width, y: rect.top + p.y * rect.height }));
  const r = Math.max(14, drag.r * rect.width);
  const color = SIDE_COLOR[drag.part[0]] ?? "var(--cyan)";
  const prog = dragProgress(state, app.stateAt ?? now, now);
  const ball = pointAt(px, prog);
  const d = px.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ");
  const end = px[px.length - 1];
  const lead = num(state.drag_lead_s) ? state.drag_lead_s : 0.8;
  const leadLeft = prog < 0 ? Math.min(1, (-prog * (num(state.drag_slide_s) ? state.drag_slide_s : 2)) / lead) : 0;
  const followed = num(msg?.follow) ? msg.follow : num(state.follow) ? state.follow : 0;
  const result = judged?.result;
  const followColor = result ? (result === "miss" ? "var(--red)" : "var(--green)") : prog < 0 ? "rgba(244,241,232,.5)"
    : msg?.on ? "var(--green)" : "var(--red)";
  const svg = `<svg class="dn-slider" width="100%" height="100%">
    <path d="${d}" fill="none" stroke="#f4f1e8" stroke-width="${(2 * r + 6).toFixed(1)}" stroke-linecap="round" stroke-linejoin="round" opacity=".95"/>
    <path d="${d}" fill="none" stroke="#1c0f1e" stroke-width="${(2 * r).toFixed(1)}" stroke-linecap="round" stroke-linejoin="round" opacity=".88"/>
    <circle cx="${end.x}" cy="${end.y}" r="${r * 0.9}" fill="none" stroke="#f4f1e8" stroke-width="3" opacity=".7"/>
    ${prog < 0 ? `<circle cx="${px[0].x}" cy="${px[0].y}" r="${(r * (1 + 1.6 * leadLeft)).toFixed(1)}" fill="none" stroke="${color}" stroke-width="5"/>` : ""}
    ${prog >= 0 ? `<circle cx="${ball.x}" cy="${ball.y}" r="${(r * 0.85).toFixed(1)}" fill="${color}" stroke="#05060f" stroke-width="3"/>
      <circle cx="${ball.x}" cy="${ball.y}" r="${(r * FOLLOW_SCALE).toFixed(1)}" fill="none" stroke="${followColor}" stroke-width="4"/>` : ""}
  </svg>`;
  // วงเริ่ม (ไอคอน + ป้ายว่าใช้อะไรลาก) โชว์จนลูกบอลออกวิ่ง, % ที่ตามทันอยู่ข้างลูกบอล
  const start = prog < 0 ? `<div class="dt ${drag.part[0]} start" style="left:${px[0].x}px;top:${px[0].y}px;--d:${Math.round(2 * r)}px">
      <div class="disc">${partIcon(drag.part)}</div><span class="tag">${DANCE_PART_LABEL[drag.part]}</span></div>` : "";
  const pct = prog >= 0 ? `<span class="dn-follow" style="left:${ball.x + r * FOLLOW_SCALE + 8}px;top:${ball.y}px;color:${followColor}">${Math.round(followed * 100)}%</span>` : "";
  return svg + start + pct;
}

function renderDanceTargets(state, now) {
  const box = $("#dn-targets");
  const holder = $("#v-dance [data-stream]");
  const msg = app.latest[T.dance];
  const fresh = msg && msg.round_id === state.round_id && msg.pose_n === state.pose_n && now - (app.danceAt ?? 0) < DANCE_STALE_MS;
  // กล้องติดกลับหัว (RLGL_STREAM_ROTATE=180): ภาพถูกหมุน 180° ด้วย CSS ตำแหน่งเป้าจาก Pi (พิกัดบนภาพก่อนหมุน) ต้องหมุนตาม
  const turn = app.config.stream_rotate === 180 ? (p) => ({ ...p, x: 1 - p.x, y: 1 - p.y }) : (p) => p;
  const targets = state.state === "DANCE" && fresh ? parseTargets(msg.targets).map(turn) : [];
  let drag = state.state === "DANCE" && fresh ? parseDragTargets(msg.drag) : null;
  if (drag) drag = { ...drag, pts: drag.pts.map(turn) };
  const touched = new Set([...partsOf(state.touched), ...(fresh ? partsOf(msg.touched) : [])]);
  const judged = state.phase === "gap" && app.judge?.n === state.pose_n ? app.judge : null;
  const missed = judged?.result === "miss";
  const rect = shownImage(holder);
  const poseS = num(state.pose_s) ? state.pose_s : DANCE_POSE_S;
  const approach = 1 + 1.2 * Math.min(1, poseLeft(state, app.stateAt ?? now, now) / poseS);
  const html = (drag ? sliderHtml(drag, rect, state, msg, judged, now) : "")
    + targets.map((t) => targetHtml(t, rect, touched.has(t.part) ? "hit" : missed ? "miss" : "", approach)).join("");
  if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
}

function miniCard(text, label) {
  const dots = miniPose(text).map((d) => `<i class="${d.part[0]} ${d.part.endsWith("f") ? "f" : ""}" style="left:${d.x}px;top:${d.y}px"></i>`).join("");
  const drag = miniDrag(text);
  const path = drag ? `<svg width="108" height="72"><polyline points="${drag.pts.map((p) => `${p.x},${p.y}`).join(" ")}" fill="none"
      stroke="${SIDE_COLOR[drag.part[0]]}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="${drag.pts[0].x}" cy="${drag.pts[0].y}" r="6" fill="#f4f1e8"/></svg>` : "";
  return `<div class="dn-mini"><div class="card"><span class="head"></span><span class="body"></span>${path}${dots}</div><span class="label">${esc(label)}${drag ? " · SLIDE" : ""}</span></div>`;
}

const JUDGE_TEXT = { perfect: ["green", "PERFECT!"], good: ["cyan", "GOOD!"], miss: ["red", "MISS"] };
function renderDance() {
  const state = app.latest[T.state];
  const now = Date.now();
  const total = num(state.poses_total) ? state.poses_total : DANCE_POSES;
  const n = num(state.pose_n) ? state.pose_n : 0;
  const wanted = parsePose(state.pose);
  const touched = partsOf(state.touched);
  $("#dn-name").textContent = app.round?.player ?? app.session.player?.name ?? "PLAYER";
  $("#dn-game").textContent = state.level ? `· JUST DANCE · ${LEVEL_NAME[state.level] ?? state.level}` : "· JUST DANCE";
  $("#dn-pose").textContent = `POSE ${n || "-"} / ${total}`;
  $("#dn-pose-name").textContent = state.pose_name ?? "";
  $("#dn-score").textContent = (state.score ?? 0).toLocaleString("en-US");
  $("#dn-combo").textContent = `×${state.combo ?? 0}`;
  $("#dn-time").textContent = countdown(state.remaining_s);
  const fullTime = num(state.limit_s) ? state.limit_s : app.limit ?? DANCE_POSES * (DANCE_POSE_S + 0.8);
  segbar($("#dn-timebar"), 30, num(state.remaining_s) ? Math.ceil((state.remaining_s / fullTime) * 30) : 0);
  $("#dn-time").classList.toggle("low", num(state.remaining_s) && state.remaining_s <= 10);
  $("#dn-counts").innerHTML = [["PERFECT", state.perfect, "green"], ["GOOD", state.good, "cyan"], ["MISS", state.miss, "red"]]
    .map(([label, v, c]) => `<div><span class="label ${c}">${label}</span><b>${num(v) ? v : 0}</b></div>`).join("");
  const kcal = app.kcal.roundId === state.round_id && app.kcal.samples ? app.kcal.total : null;
  $("#dn-kcal").textContent = kcal === null ? "--" : kcal.toFixed(1);

  // ป้ายกลางจอ: ต้องแตะกี่เป้า + เวลาของท่า / ผลของท่าที่เพิ่งจบ
  const alert = $("#dn-alert");
  const poseS = num(state.pose_s) ? state.pose_s : DANCE_POSE_S;
  let cls = "yellow", title = "GET READY", text = "Stand where the camera sees your whole body", left = 0;
  const judged = state.state === "DANCE" && state.phase === "gap" && app.judge?.n === n ? app.judge : null;
  if (state.state === "DANCE" && !n) {  // ช่วงนับจังหวะก่อนท่าแรก (ตรงจังหวะเพลง)
    title = "LISTEN TO THE BEAT…";
    text = "The first move drops on the beat";
  } else if (judged) {
    const [c, word] = JUDGE_TEXT[judged.result] ?? ["grey", "…"];
    cls = c;
    title = judged.points ? `${word}  +${judged.points}` : word;
    const followed = state.pose_kind === "drag" && num(state.follow) ? ` · ${Math.round(state.follow * 100)}% followed` : "";
    text = judged.result === "miss"
      ? (state.pose_kind === "drag" ? `slider${followed} · combo lost` : `${touched.length} / ${wanted.length} touched · combo lost`)
      : `combo ×${state.combo ?? 0}${followed} · next pose coming`;
  } else if (state.state === "DANCE" && state.pose_kind === "drag") {
    const drag = parseDragPose(state.pose);
    const what = drag ? DANCE_PART_LABEL[drag.part] : "HAND";
    const prog = dragProgress(state, app.stateAt ?? now, now);
    const msg = app.latest[T.dance];
    const followed = msg?.pose_n === n && num(msg.follow) ? msg.follow : 0;
    left = poseLeft(state, app.stateAt ?? now, now);
    title = prog < 0 ? `${what} ON THE CIRCLE!` : `FOLLOW WITH ${what}!`;
    text = prog < 0 ? "the ball starts in a moment" : `${Math.round(followed * 100)}% on the ball · keep going`;
  } else if (state.state === "DANCE") {
    left = poseLeft(state, app.stateAt ?? now, now);
    title = wanted.length ? `TOUCH ALL ${wanted.length}!` : "DANCE!";
    text = `${touched.length} / ${wanted.length} touched · ${left.toFixed(1)} s left`;
  }
  // ไม่มีข้อความ rlgl/dance/touch จาก Pi ในรอบนี้ = Pi ยังรัน pi_client.py รุ่นที่ไม่มี JUST DANCE (หรือไม่ได้รัน)
  const piMsg = app.latest[T.dance];
  const piOk = piMsg && piMsg.round_id === state.round_id && now - (app.danceAt ?? 0) < 2000;
  if (state.state === "DANCE" && n && !judged && !piOk && left < poseS - 1) {
    cls = "grey";
    title = "NO TARGETS FROM THE PI";
    text = "The Pi is not sending rlgl/dance/touch · copy the new pi_client.py to the Pi and restart it";
  }
  alert.className = `hud hud-alert dn-alert ${cls}`;
  $("#dn-alert-title").textContent = title;
  $("#dn-alert-text").textContent = text;
  const windowS = num(state.pose_window_s) ? state.pose_window_s : poseS;
  segbar($("#dn-posebar"), 20, judged ? 20 : Math.ceil((left / windowS) * 20));
  const flash = $("#dn-flash");
  const flashOn = !!judged && now - judged.at < 900 && judged.result !== "good";
  flash.classList.toggle("on", flashOn);
  flash.classList.toggle("good", flashOn && judged.result === "perfect");

  const nextHtml = [state.next1, state.next2].map((t, i) => (t ? miniCard(t, `POSE ${n + i + 1}`) : "")).join("");
  const nextBox = $("#dn-next");
  if (nextBox.dataset.html !== nextHtml) { nextBox.innerHTML = nextHtml; nextBox.dataset.html = nextHtml; }
  // เพลงตรงกับเวลาเกม: engine ส่ง song_t (วินาทีตั้งแต่เริ่มเต้น) มากับทุก state
  if (state.state === "DANCE" && app.song?.round === state.round_id) sound.sync((now - app.song.at) / 1000);
  renderDanceTargets(state, now);
  renderHearts($("#v-dance"));
  renderCountdown($("#v-dance"));
  if (state.state === "DANCE") schedule();  // เวลาของท่าเดินทุกเฟรม
}

// ---- 5b) ผลรอบ JUST DANCE
function poseTrackHtml(data) {
  const marks = poseMarks(data);
  if (!marks.poses.length) return '<div class="empty">No poses recorded for this round</div>';
  let labelled = -Infinity;
  return `<div class="bar"></div>${marks.end ? `<div class="played dance" style="width:${marks.end.pct}%"></div>` : ""}
    ${marks.ticks.map((t) => `<span class="tick" style="left:${t.pct}%">${t.t}s</span>`).join("")}
    ${marks.poses.map((p) => {
      const label = p.pct - labelled >= 7;
      if (label) labelled = p.pct;
      return `<i class="mark ${p.result}" style="left:${p.pct}%" title="#${p.n} ${p.pose ?? ""} ${p.result.toUpperCase()} +${p.points}"></i>
        ${label ? `<span class="mlabel" style="left:${Math.min(96, Math.max(3, p.pct))}%">#${p.n}</span>` : ""}`;
    }).join("")}
    ${marks.end ? `<div class="end ${marks.end.pct > 85 ? "right" : ""}" style="left:${marks.end.pct}%"><span>END</span></div>` : ""}`;
}

let lastDanceResKey = "";
function renderDanceResult() {
  const { roundId, round, data } = roundData();
  if (!(round?.pose_log?.length) && Array.isArray(app.latest[T.result]?.pose_log) && app.latest[T.result].round_id === roundId) {
    data.pose_log = app.latest[T.result].pose_log;
  }
  const media = app.latest[T.media]?.round_id === roundId ? app.latest[T.media] : null;
  const video = round?.video_url ?? media?.video_url ?? null;
  const kcal = kcalOf(data, roundId);
  const key = JSON.stringify([roundId, data, video, kcal]);
  if (key === lastDanceResKey) return;
  lastDanceResKey = key;
  const done = !!data.result;
  const stats = danceStats(data);
  $("#dr-grade").textContent = data.grade ?? "-";
  $("#dr-title").textContent = done ? "DANCE COMPLETE!" : "FINISHING…";
  const levelText = data.level ? ` · ${LEVEL_NAME[data.level] ?? data.level}${data.song_title ? ` (${data.song_title})` : ""}` : "";
  $("#dr-sub").textContent = done ? `${data.player ?? app.session.player?.name ?? "Player"}${levelText} · ${causeText({ ...data, mode: "dance" })}` : "Waiting for the result…";
  $("#dr-score").textContent = num(data.score) ? data.score.toLocaleString("en-US") : "--";
  const standing = round?.standing;
  const ribbon = $("#dr-ribbon");
  ribbon.hidden = !standing;
  if (standing) {
    ribbon.textContent = standing.new_record ? (standing.beaten ? `★ NEW RECORD · +${standing.beaten.by_points} over ${standing.beaten.player}` : "★ NEW RECORD · #1 ON THE BOARD")
      : standing.personal_best ? `★ PERSONAL BEST · RANK #${standing.rank}` : `RANK #${standing.rank}`;
  }
  $("#dr-cards").innerHTML = [
    ["ACCURACY", percent(stats.accuracy), stats.poses ? `${stats.hit} of ${stats.poses} poses` : "poses touched in time"],
    ["PERFECT/GOOD/MISS", [stats.perfect, stats.good, stats.miss].map((v) => (num(v) ? v : "-")).join("/"),
      num(stats.avg_time_s) ? `avg ${stats.avg_time_s.toFixed(1)} s to touch all` : "per pose"],
    ["MAX COMBO", num(data.max_combo) ? `×${data.max_combo}` : "--", "poses in a row"],
    ["CALORIES", num(kcal) ? kcal.toFixed(1) : "--", "kcal · from wrist motion"],
    ["HEART RATE", num(data.bpm_avg) || num(data.bpm_max) ? `${num(data.bpm_avg) ? Math.round(data.bpm_avg) : "--"}/${num(data.bpm_max) ? Math.round(data.bpm_max) : "--"}` : "--", `avg / max BPM${bpmEst(data)}`],
  ].map(([label, value, text]) => `<div class="panel card"><div class="label">${esc(label)}</div><div class="v">${esc(value)}</div><p>${esc(text)}</p></div>`).join("");
  $("#dr-legend").innerHTML = `<span><i class="green"></i>PERFECT ×${stats.perfect ?? 0}</span><span><i class="cyan"></i>GOOD ×${stats.good ?? 0}</span>
    <span><i class="red"></i>MISS ×${stats.miss ?? 0}</span>`;
  $("#dr-track").innerHTML = done ? poseTrackHtml(data) : '<div class="empty">The pose timeline appears when the round ends</div>';
  confettiOn($("#dr-banner"), done ? roundId : null);
  $("#dr-replay").disabled = !round;
  $("#dr-status").textContent = video ? "Replay ready · see every pose" : "Waiting for the replay from the Pi…";
}

// ---- 5) ผลรอบ
let lastTimelineKey = "";
function renderResult() {
  const roundId = currentRoundId();
  const result = app.latest[T.result]?.round_id === roundId ? app.latest[T.result] : null;
  const round = app.round?.round_id === roundId ? app.round : null;
  const summary = app.latest[T.summary]?.round_id === roundId ? app.latest[T.summary] : {};
  const data = { ...(result || {}), ...summary, ...(round || {}) };
  const mode = data.mode || app.latest[T.state]?.mode || "rlgl";
  const won = (data.result || app.latest[T.state]?.state) === "WIN";

  $("#res-banner").className = `result-banner ${won ? "win" : "lose"}`;
  $("#res-sprite").innerHTML = sprite(won ? "trophy" : "skull", 8);
  $("#res-title").textContent = won ? "YOU WIN!" : "GAME OVER";
  $("#res-sub").textContent = data.result ? causeText({ ...data, mode }) : "Waiting for the result…";
  $("#res-time-label").textContent = won ? "FINISH TIME" : "TIME";
  $("#res-time").textContent = clock(data.duration_s);

  const standing = round?.standing;
  const ribbon = $("#res-ribbon");
  ribbon.hidden = !standing;
  if (standing) {
    ribbon.textContent = standing.new_record ? `★ NEW RECORD · #1 ON THE LEADERBOARD`
      : standing.personal_best ? `★ PERSONAL BEST · RANK #${standing.rank}` : `RANK #${standing.rank}`;
  }
  confetti(won);

  const heartCard = ["HEART RATE", num(data.bpm_avg) || num(data.bpm_max) ? `${num(data.bpm_avg) ? Math.round(data.bpm_avg) : "--"}/${num(data.bpm_max) ? Math.round(data.bpm_max) : "--"}` : "--", `avg / max BPM${bpmEst(data)}`];
  let cards;
  if (mode === "sniper") {
    cards = [
      [won ? "FINISH TIME" : "TIME", clock(data.duration_s), won ? beatenText(standing) : causeText({ ...data, mode })],
      ["HITS TAKEN", num(data.hits) ? `${data.hits}/3` : "--", num(data.shots) ? `${data.shots} shot${data.shots === 1 ? "" : "s"} fired · ${data.misses ?? 0} missed` : "1 s inside the hit box = 1 hit"],
      ["DODGES", num(data.dodges) ? String(data.dodges) : "--", "quick moves from the wrist IMU"],
      heartCard,
    ];
  } else if (won) {
    cards = [
      ["FINISH TIME", clock(data.duration_s), beatenText(standing)],
      ["RED LIGHTS SURVIVED", num(data.red_light_count) ? String(data.red_light_count) : "--", "never crossed the line"],
      ["CLOSEST CALL", num(data.closest_call) ? data.closest_call.toFixed(2) : "--", "highest motion score on RED (limit 1.0)"],
      heartCard,
    ];
  } else {
    const by = { camera: "CAMERA", imu: "WRIST", both: "BOTH", timeout: "TIME", finish_during_red: "FINISH" }[data.reason] ?? "--";
    cards = [
      ["CAUGHT BY", by, causeText({ ...data, mode })],
      ["BODY PART", partName(data.caught_part)?.toUpperCase() ?? "--", num(data.caught_red_s) ? `${data.caught_red_s} s into RED LIGHT` : "where the move was seen"],
      ["RED LIGHTS", num(data.red_light_count) ? String(data.red_light_count) : "--", "red lights in this round"],
      heartCard,
    ];
  }
  $("#res-cards").innerHTML = cards.map(([label, value, text]) => `<div class="panel card"><div class="label">${esc(label)}</div>
    <div class="v">${esc(value)}</div><p>${esc(text)}</p></div>`).join("");

  // timeline จากข้อมูลที่หน้านี้เห็นระหว่างรอบ
  const timeline = app.recorder.timeline();
  const has = timeline.round_id === roundId && timeline.segments.length > 0;
  $("#tl-canvas").hidden = !has;
  $("#tl-legend").hidden = !has;
  $("#tl-empty").hidden = has;
  $("#tl-title").textContent = has && timeline.end !== null ? `ROUND TIMELINE · ${timeline.end.toFixed(1)} s` : "ROUND TIMELINE";
  const key = JSON.stringify([roundId, timeline.end, timeline.segments.length, timeline.bpm.length, timeline.gyro.length, $("#tl-canvas").clientWidth, !!timeline.result]);
  if (has && key !== lastTimelineKey) {
    lastTimelineKey = key;
    timelineChart($("#tl-canvas"), timeline, app.config.track_cm, GYRO_LIMIT_DPS);
    $("#tl-legend").innerHTML = [
      ["#47d1ff", "distance (ultrasonic)"], ["#ff5c8a", "heart rate"], ["#8b6cff", "wrist gyro (whole round)"],
      ...(mode === "sniper" ? [["#ff3b4e", "hit"]]
        : [["#3be36b", "camera: still (RED only)"], ["#ffc93c", "close call"], ["#ff3b4e", "moved (≥ 1.0)"]]),
    ].map(([c, t]) => `<span><i style="background:${c}"></i>${t}</span>`).join("");
  }
  const rows = has ? whatHappened(timeline, app.config.track_cm) : [];
  $("#res-happened").innerHTML = rows.length ? rows.map((r) => `<div class="row"><span class="t">${r.t.toFixed(1)}s</span><i class="k-${r.kind}"></i>
    <div><b>${esc(r.title)}</b><span>${esc(r.detail)}</span></div></div>`).join("")
    : '<div class="empty">Not recorded on this screen</div>';

  const media = app.latest[T.media]?.round_id === roundId ? app.latest[T.media] : null;
  const video = round?.video_url ?? media?.video_url ?? null;
  $("#res-replay").disabled = !video;
  $("#tl-replay").disabled = !video;
  $("#res-replay").dataset.url = video ?? "";
  $("#res-video-status").textContent = video ? "Replay ready" : "Waiting for the replay from the Pi…";
}

// ---- 6) ผลรอบ sniper: VS banner
function roundData() {
  const roundId = currentRoundId();
  const result = app.latest[T.result]?.round_id === roundId ? app.latest[T.result] : null;
  const round = app.round?.round_id === roundId ? app.round : null;
  const summary = app.latest[T.summary]?.round_id === roundId ? app.latest[T.summary] : {};
  const data = { ...(result || {}), ...summary, ...(round || {}) };
  if (!(round?.shot_log?.length) && Array.isArray(result?.shot_log)) data.shot_log = result.shot_log;
  return { roundId, result, round, data };
}

/** แคลอรีของรอบ: ค่าที่ backend สรุปไว้ (rlgl/game/summary) ถ้ายังไม่มาใช้ค่าที่หน้านี้นับสด */
function kcalOf(data, roundId) {
  if (num(data.calories_kcal)) return data.calories_kcal;
  return app.kcal.roundId === roundId && app.kcal.samples ? app.kcal.total : null;
}

function statCard(label, value, sub) {
  return `<div class="stat-card"><div class="label">${esc(label)}</div><div class="v">${esc(value)}</div><p>${esc(sub)}</p></div>`;
}

function vsSide(role, name, isWin, status, done) {
  const accent = role === "runner" ? "cyan" : "red";
  const avatar = role === "runner" ? sprite("runner", 6) : sprite("crosshair", 7);
  const tag = !done ? "" : isWin ? '<span class="role-tag yellow">★ WINNER</span>'
    : `<span class="role-tag lost">${role === "runner" ? "ELIMINATED" : "DEFEATED"}</span>`;
  return `<div class="avatar" style="${isWin ? `border-color:var(--${accent})` : ""}">${avatar}</div>
    <div class="who"><div class="tags"><span class="role-tag ${isWin || !done ? accent : "dim"}">${role.toUpperCase()}</span>${tag}</div>
      <div class="name">${esc(name)}</div><div class="status ${isWin ? accent : ""}">${esc(status)}</div></div>
    ${isWin ? `<div class="trophy">${sprite("trophy", 7)}</div>` : ""}`;
}

function shotTrackHtml(data, winner) {
  const marks = shotMarks(data);
  if (!marks.shots.length && !marks.end) return '<div class="empty">No shots recorded for this round</div>';
  const endLabel = winner === "runner" ? (data.reason === "touch" ? "FINISH" : "TIME UP") : data.reason === "timeout" ? "TIME" : "K.O.";
  const labelPct = (pct) => Math.min(96, Math.max(3, pct));
  return `<div class="bar"></div>${marks.end ? `<div class="played ${winner === "runner" ? "runner" : ""}" style="width:${marks.end.pct}%"></div>` : ""}
    ${marks.ticks.map((t) => `<span class="tick" style="left:${t.pct}%">${t.t}s</span>`).join("")}
    ${marks.shots.map((s) => `<i class="mark ${s.hit ? "hit" : ""}" style="left:${s.pct}%" title="#${s.n} ${s.hit ? "HIT" : "MISS"} ${s.t.toFixed(1)} s"></i>
      ${s.label ? `<span class="mlabel ${s.hit ? "hit" : ""}" style="left:${labelPct(s.pct)}%">#${s.n} ${s.t.toFixed(1)}</span>` : ""}`).join("")}
    ${marks.end ? `<div class="end ${marks.end.pct > 85 ? "right" : ""}" style="left:${marks.end.pct}%"><span>${endLabel}</span></div>` : ""}`;
}

let lastDuelKey = "";
function renderDuel() {
  const { roundId, round, data } = roundData();
  const done = !!data.result;
  const out = duelOutcome(data);
  const stats = shotStats(data);
  const media = app.latest[T.media]?.round_id === roundId ? app.latest[T.media] : null;
  const video = round?.video_url ?? media?.video_url ?? null;
  const key = JSON.stringify([roundId, data, video]);
  if (key === lastDuelKey) return;
  lastDuelKey = key;

  for (const role of ["runner", "sniper"]) {
    const side = $(`#duel-${role}`);
    const isWin = done && out.winner === role;
    side.className = `vs-side ${role === "sniper" ? "right" : ""} ${done ? (isWin ? "win" : "lose") : ""}`;
    side.innerHTML = vsSide(role, role === "runner" ? out.runner : out.sniper, isWin,
      done ? (role === "runner" ? out.runnerStatus : out.sniperStatus) : role === "runner" ? "Runner" : "Sniper", done);
  }
  const reason = $("#duel-reason");
  reason.textContent = done ? out.reason : "Waiting for the result…";
  reason.className = `vs-reason ${!done ? "wait" : out.winner === "runner" ? "runner" : ""}`;

  const lives = num(data.lives_left) ? data.lives_left : null;
  const escaped = data.result === "WIN";
  $("#duel-rstats").className = `panel duel-panel ${done && out.winner === "runner" ? "win cyan" : ""}`;
  $("#duel-rstats").innerHTML = `<div class="head"><i style="background:var(--cyan)"></i><span class="label ${out.winner === "runner" ? "cyan" : ""}">${esc(out.runner)} · RUNNER</span></div>
    <div class="stat-cards">${[
      statCard(escaped && data.reason === "touch" ? "ESCAPE" : "SURVIVED", num(data.duration_s) ? data.duration_s.toFixed(1) : "--", `sec · of ${Math.round(num(data.limit_s) ? data.limit_s : SNIPER_LIMIT_S)}`),
      statCard("LIVES", lives !== null ? `${lives}/${SNIPER_LIVES}` : "--", lives === null ? "" : lives === 0 ? "all lost" : `${SNIPER_LIVES - lives} hit${SNIPER_LIVES - lives === 1 ? "" : "s"} taken`),
      statCard("CALORIES", num(kcalOf(data, roundId)) ? kcalOf(data, roundId).toFixed(1) : "--", "kcal · from wrist motion"),
      statCard("AVG BPM", num(data.bpm_avg) ? String(Math.round(data.bpm_avg)) : "--", num(data.bpm_max) ? `peak ${Math.round(data.bpm_max)}${bpmEst(data)}` : "heart rate"),
    ].join("")}</div>`;
  $("#duel-sstats").className = `panel duel-panel ${done && out.winner === "sniper" ? "win red" : ""}`;
  $("#duel-sstats").innerHTML = `<div class="head"><i style="background:var(--red)"></i><span class="label ${out.winner === "sniper" ? "red" : ""}">${esc(out.sniper)} · SNIPER</span></div>
    <div class="stat-cards">${[
      statCard("SHOTS", stats.shots ?? "--", stats.misses === null ? "" : `${stats.misses} missed`),
      statCard("HITS", stats.hits ?? "--", `needed ${SNIPER_LIVES}`),
      statCard("ACCURACY", percent(stats.accuracy), "hits / shots"),
      statCard("KO TIME", data.reason === "hits" && num(data.duration_s) ? data.duration_s.toFixed(1) : "—", data.reason === "hits" ? "sec to 3 hits" : "no K.O."),
    ].join("")}</div>`;

  $("#duel-legend").innerHTML = `<span><i class="red"></i>HIT ×${stats.hits ?? 0}</span><span><i></i>MISS ×${stats.misses ?? 0}</span>
    <span><i class="yellow"></i>${out.winner === "runner" ? (data.reason === "touch" ? "FINISH" : "TIME UP") : data.reason === "timeout" ? "TIME" : "K.O."}</span>`;
  $("#duel-track").innerHTML = done ? shotTrackHtml(data, out.winner) : '<div class="empty">The shot timeline appears when the round ends</div>';
  $("#duel-replay").disabled = !round;
  $("#duel-status").textContent = video ? "Replay ready · see every shot" : "Waiting for the replay from the Pi…";
}

function beatenText(standing) {
  if (!standing) return "time from GREEN to the finish";
  if (standing.beaten) return `${standing.beaten.by_s} s faster than ${standing.beaten.player}`;
  if (standing.new_record) return "first record on the board";
  return standing.personal_best ? "your personal best" : `rank #${standing.rank} on the board`;
}

const confettiDone = new WeakMap();
function confettiOn(banner, id) {
  if (confettiDone.get(banner) === id) return;
  confettiDone.set(banner, id);
  $$(".confetti", banner).forEach((c) => c.remove());
  if (!id) return;
  const colors = ["#ff3b4e", "#ffc93c", "#47d1ff", "#f4f1e8", "#3be36b"];
  for (let i = 0; i < 18; i++) {
    const c = document.createElement("i");
    c.className = "confetti";
    c.style.left = `${35 + ((i * 37) % 60)}%`;
    c.style.top = `${8 + ((i * 29) % 80)}%`;
    c.style.background = colors[i % colors.length];
    c.style.transform = `rotate(${(i * 23) % 90}deg)`;
    banner.append(c);
  }
}

let confettiFor = null;
function confetti(on) {
  const banner = $("#res-banner");
  const id = on ? currentRoundId() : null;
  if (confettiFor === id) return;
  confettiFor = id;
  $$(".confetti", banner).forEach((c) => c.remove());
  if (!on) return;
  const colors = ["#ff3b4e", "#ffc93c", "#47d1ff", "#f4f1e8", "#ff5c8a"];
  for (let i = 0; i < 18; i++) {
    const c = document.createElement("i");
    c.className = "confetti";
    c.style.left = `${35 + ((i * 37) % 60)}%`;
    c.style.top = `${8 + ((i * 29) % 80)}%`;
    c.style.background = colors[i % colors.length];
    c.style.transform = `rotate(${(i * 23) % 90}deg)`;
    banner.append(c);
  }
}

function openVideo(url) {
  if (!url) return;
  const video = $("#modal-video");
  video.src = url;
  video.playbackRate = 1;
  $("#modal-slow").textContent = "SLOW-MO 0.25×";
  $("#video-modal").hidden = false;
  video.play().catch(() => {});
}

function closeVideo() {
  const video = $("#modal-video");
  video.pause();
  video.removeAttribute("src");
  video.load();
  $("#video-modal").hidden = true;
}

// ---------------------------------------------------------------- scoreboard
async function loadInsights() {
  // ไม่โหลด insights ระหว่างเล่น (เพื่อไม่กินทรัพยากรของ event loop)
  const state = app.latest[T.state];
  const playing = state && PLAYING.includes(state.state);
  if (playing) return;

  const list = $("#ai-insights-list");
  const badge = $("#ai-insights-badge");
  const sub = $("#ai-insights-sub");
  const roundsEl = $("#ai-insights-rounds");
  // insights แยกตามเกม: ตามแท็บที่เลือกบน leaderboard (RED LIGHT / SNIPER / JUST DANCE)
  const mode = app.board.lbMode;
  const game = { rlgl: "Red Light", sniper: "Sniper", dance: "Just Dance" }[mode] ?? mode;
  try {
    const data = await api(`/api/insights?mode=${encodeURIComponent(mode)}`);
    if (!data || app.board.lbMode !== mode) return;  // เปลี่ยนแท็บระหว่างรอ: ไม่แสดงของเกมเก่า

    // badge source
    const isGemini = data.source === "gemini";
    badge.textContent = isGemini ? "GEMINI" : "AUTO SUMMARY";
    badge.className = `badge-source${isGemini ? " gemini" : ""}`;
    if (data.rounds_used != null) roundsEl.textContent = `${data.rounds_used} round${data.rounds_used === 1 ? "" : "s"}`;

    if (!data.enough_data || !data.insights?.length) {
      sub.textContent = `${game} · play at least 3 rounds to unlock insights`;
      list.innerHTML = '<div class="empty">Not enough data yet. Play more rounds!</div>';
      return;
    }

    sub.textContent = `${game} · AI reads every finished round and sums up the patterns as coaching tips`;
    list.innerHTML = data.insights.map((item) =>
      `<div class="insight-card"><div class="ic-title">${esc(item.title)}</div><div class="ic-text">${esc(item.text)}</div></div>`
    ).join("");
  } catch {
    // insights failure must never break the rest of the board
    list.innerHTML = '<div class="empty">Could not load insights right now.</div>';
  }
}

async function loadBoard() {
  const b = app.board;
  try {
    const [lb, all, sniper] = await Promise.all([
      api(`/api/leaderboard?limit=7&mode=${b.lbMode}${b.lbMode === "dance" ? `&level=${b.lbLevel}` : ""}`),
      api("/api/rounds?page=1&page_size=1"),
      b.lbMode === "sniper" ? api("/api/sniper/board?limit=5") : null,
    ]);
    b.overview = { entries: lb.entries, counts: all.counts, last_ended_at: all.last_ended_at, last: all.rounds[0] ?? null };
    b.sniper = sniper;
    const q = new URLSearchParams({ result: b.result, page: b.page, page_size: 7 });
    if (b.mode) q.set("mode", b.mode);
    b.history = await api(`/api/rounds?${q}`);
    if (b.sub === "detail" && b.detailId) b.detail = await api(`/api/rounds/${encodeURIComponent(b.detailId)}`);
  } catch (error) {
    b.error = error.message;
  }
  renderBoard();
  // โหลด insights แบบ non-blocking: leaderboard/history แสดงก่อนเสมอ
  loadInsights();
  schedule();
}

function setSub(sub) {
  app.board.sub = sub;
  $$(".subtab").forEach((t) => t.classList.toggle("active", t.dataset.sub === sub));
  for (const name of ["overview", "history", "detail"]) $(`#b-${name}`).hidden = name !== sub;
  if (sub !== "detail") $("#d-video").pause();
  renderBoard();
}

async function openDetail(roundId) {
  app.board.detailId = roundId;
  app.board.detail = null;
  setSub("detail");
  try { app.board.detail = await api(`/api/rounds/${encodeURIComponent(roundId)}`); } catch { /* ไม่พบรอบ */ }
  renderBoard();
}

function renderBoard() {
  const b = app.board;
  const o = b.overview;
  const last = o?.last;
  const sub = $("#sub-detail");
  sub.textContent = last ? `LAST ROUND ${roundLabel(last.number)}` : "LAST ROUND";
  sub.disabled = !last && !b.detailId;

  // overview
  $$("[data-lb]").forEach((x) => x.classList.toggle("active", x.dataset.lb === b.lbMode));
  const sniperBoard = b.lbMode === "sniper";
  const danceBoard = b.lbMode === "dance";
  $("#lb-title").textContent = sniperBoard ? "SNIPER · 2 PLAYERS"
    : danceBoard ? `JUST DANCE · ${LEVEL_NAME[b.lbLevel] ?? "EASY"} · TOP SCORES` : "FASTEST FINISH · TOP 7";
  $("#lb-levels").hidden = !danceBoard;
  $$("[data-lblevel]").forEach((x) => x.classList.toggle("active", x.dataset.lblevel === b.lbLevel));
  $("#lb-hint").textContent = sniperBoard ? "Runner vs sniper · updated after every round"
    : danceBoard ? "Best score per dancer · PERFECT 300 · GOOD 100 · combo bonus" : "Wins only · time from GREEN to touching the finish sensor";
  $("#lb").hidden = sniperBoard;
  $("#sb").hidden = !sniperBoard;
  if (sniperBoard) renderSniperBoard(b.sniper);
  $("#lb").innerHTML = o?.entries?.length ? o.entries.map((e) => danceBoard
    ? `<div class="board-row"><span class="rank">#${e.rank}</span>
      <span class="name">${esc(e.player)}</span><span class="time">${num(e.score) ? e.score.toLocaleString("en-US") : "--"}</span>
      <span class="bpmx">${e.grade ? `GRADE ${esc(e.grade)}` : ""}${num(e.accuracy) ? ` · ${percent(e.accuracy)} HIT` : ""}</span></div>`
    : `<div class="board-row"><span class="rank">#${e.rank}</span>
      <span class="name">${esc(e.player)}</span><span class="time">${clock(e.duration_s)}</span>
      <span class="bpmx">${num(e.bpm_max) ? `MAX ${Math.round(e.bpm_max)} BPM` : ""}</span></div>`).join("")
    : '<div class="empty">No wins yet in this mode. Play a round and put your name here.</div>';
  if (last) {
    $("#last-label").textContent = `LAST ROUND · ${roundLabel(last.number)}`;
    $("#last-title").textContent = last.mode === "sniper"
      ? `${last.player ?? "GUEST"} vs ${last.sniper ?? "GUEST"} - ${last.result === "WIN" ? "RUNNER WINS" : "SNIPER WINS"}`
      : last.mode === "dance" ? `${last.player ?? "GUEST"} - JUST DANCE ${num(last.score) ? last.score.toLocaleString("en-US") : ""}`
        : `${last.player ?? "GUEST"} - ${last.result === "WIN" ? "WIN" : "GAME OVER"}`;
    $("#last-text").textContent = causeText(last);
    $("#last-card").style.borderColor = last.result === "WIN" ? "var(--green)" : "var(--red)";
  }
  $("#last-open").disabled = !last;
  $("#hist-count").textContent = o ? `${o.counts.all} round${o.counts.all === 1 ? "" : "s"} played` : "--";

  // history
  const h = b.history;
  $$("[data-result]").forEach((x) => {
    x.classList.toggle("active", x.dataset.result === b.result);
    const n = h?.counts ? { all: h.counts.all, win: h.counts.wins, loss: h.counts.losses }[x.dataset.result] : null;
    x.textContent = `${{ all: "ALL", win: "WINS", loss: "LOSSES" }[x.dataset.result]}${n === null ? "" : ` ${n}`}`;
  });
  $$("[data-hmode]").forEach((x) => x.classList.toggle("active", x.dataset.hmode === b.mode));
  $("#h-rows").innerHTML = h?.rounds?.length ? h.rounds.map((r) => {
    const win = r.result === "WIN";
    const duel = r.mode === "sniper";
    const danced = r.mode === "dance";
    const who = duel ? `${esc(r.player ?? "GUEST")} <span class="vsname">vs</span> <span class="red">${esc(r.sniper ?? "GUEST")}</span>` : esc(r.player ?? "GUEST");
    const badge = duel ? `<span class="badge-res ${win ? "runner" : "sniper"}">${win ? "RUNNER" : "SNIPER"}</span>`
      : danced ? `<span class="badge-res dance">${esc(r.grade ? `GRADE ${r.grade}` : "DANCE")}</span>`
        : `<span class="badge-res ${win ? "win" : "lose"}">${win ? "WIN" : "LOSE"}</span>`;
    return `<tr><td class="num">${roundLabel(r.number)}${duel ? '<br><span class="mode-tag">SNIPER</span>' : danced ? '<br><span class="mode-tag">DANCE</span>' : ""}</td>
      <td>${who}</td>
      <td>${badge}</td>
      <td class="t">${clock(r.duration_s)}</td><td class="b">${num(r.bpm_max) ? Math.round(r.bpm_max) : "--"}</td>
      <td class="cause ${win ? "" : "lose"}">${esc(causeText(r))}</td>
      <td><button class="link" data-open="${esc(r.round_id)}">▶ REPLAY</button></td></tr>`;
  }).join("") : '<tr><td colspan="7"><div class="empty">No rounds here yet</div></td></tr>';
  if (h) {
    const pages = Math.max(1, Math.ceil(h.total / h.page_size));
    $("#h-showing").textContent = `Showing ${h.rounds.length} of ${h.total} rounds`;
    const start = Math.max(1, Math.min(h.page - 2, pages - 4));
    const numbers = [];
    for (let p = start; p <= Math.min(pages, start + 4); p++) numbers.push(`<button data-page="${p}" class="${p === h.page ? "current" : ""}">${p}</button>`);
    $("#h-pages").innerHTML = `<button data-page="${h.page - 1}" ${h.page <= 1 ? "disabled" : ""}>◀ PREV</button>${numbers.join("")}
      <button data-page="${h.page + 1}" ${h.page >= pages ? "disabled" : ""}>NEXT ▶</button>`;
  }

  if (b.sub === "detail") renderDetail();
}

function renderSniperBoard(board) {
  if (!board) { $("#sb-summary").innerHTML = ""; return; }
  const s = board.summary;
  $("#sb-summary").innerHTML = [
    ["DUELS", String(s.duels), `${s.players} player${s.players === 1 ? "" : "s"}`],
    ["SNIPER WINS", percent(s.sniper_win_rate), `${s.sniper_wins} of ${s.duels}`],
    ["AVG ACCURACY", percent(s.accuracy), `${s.hits} hits / ${s.shots} shots`],
    ["BEST RUNNER", s.best_runner ? `${s.best_runner.lives_left ?? 0}/${SNIPER_LIVES}` : "--",
      s.best_runner ? `${s.best_runner.player ?? "GUEST"} · lives left · ${roundLabel(s.best_runner.number)}` : "nobody survived yet"],
  ].map(([l, v, t]) => `<div class="panel card"><div class="label">${esc(l)}</div><div class="v">${esc(v)}</div><p>${esc(t)}</p></div>`).join("");
  $("#sb-runners").innerHTML = board.runners.length ? board.runners.map((r) => `<div class="sb-row runners"><span class="rank">${r.rank}</span>
      <span class="name">${esc(r.player)}</span><span class="num ${r.survived ? "green" : "red"}">${r.survived ? `${Math.round(r.duration_s ?? SNIPER_LIMIT_S)} s ✓` : clock(r.duration_s)}</span>
      <span class="num cyan">${r.lives_left}/${SNIPER_LIVES}</span></div>`).join("")
    : '<div class="empty">No sniper rounds yet</div>';
  $("#sb-snipers").innerHTML = board.snipers.length ? board.snipers.map((r) => `<div class="sb-row snipers"><span class="rank">${r.rank}</span>
      <span class="name">${esc(r.player)}</span><span class="num red">${percent(r.accuracy)}</span>
      <span class="num cyan">${num(r.best_ko_s) ? `${r.best_ko_s.toFixed(1)}s` : "—"}</span><span class="sm">${r.rounds}</span></div>`).join("")
    : '<div class="empty">No sniper rounds yet</div>';
  $("#sb-duels").innerHTML = board.duels.length ? board.duels.map((d) => {
    const runnerWon = d.winner === "runner";
    const detail = runnerWon ? `${d.reason === "touch" ? "Escaped" : "Survived"}${num(d.lives_left) ? ` · ${d.lives_left} ${d.lives_left === 1 ? "life" : "lives"} left` : ""}`
      : d.reason === "timeout" ? "Time out · runner held off" : `${d.hits ?? SNIPER_LIVES}/${SNIPER_LIVES} hits${num(d.shots) && d.shots ? ` · ${percent(d.hits / d.shots)} accuracy` : ""}`;
    return `<button class="duel-row-item" data-open="${esc(d.round_id)}"><div class="l1"><span class="rd">${roundLabel(d.number)}</span>
      <span class="rn">${esc(d.runner ?? "GUEST")}</span><span class="vs">VS</span><span class="sn">${esc(d.sniper ?? "GUEST")}</span>
      <span class="win ${runnerWon ? "runner" : ""}">★ ${runnerWon ? "RUNNER" : "SNIPER"}</span></div>
      <div class="l2"><span>${esc(detail)}</span><span class="t">${num(d.duration_s) ? `${d.duration_s.toFixed(1)} s` : ""}</span></div></button>`;
  }).join("") : '<div class="empty">No duels yet · pick SNIPER on the setup screen</div>';
}

// ---- replay ของรอบ sniper: เลนเวลา (state, lock ตอนยิง, นัดที่ยิง) + เส้นเวลาที่ตามวิดีโอ
let lanesKey = "";
function renderLanes(d) {
  const lanes = $("#d-lanes");
  const key = JSON.stringify([d.round_id, d.shot_log, d.duration_s]);
  if (key === lanesKey && lanes.dataset.kind === "sniper") return;
  lanesKey = key;
  lanes.dataset.kind = "sniper";
  const marks = shotMarks(d);
  const out = duelOutcome(d);
  const endPct = marks.end ? marks.end.pct : 100;
  const lockLimit = 0.5;  // เกณฑ์ lock ของ game engine
  const lockMax = 1.3;
  lanes.innerHTML = `<div class="ticks">${marks.ticks.map((t) => `<span style="left:${t.pct}%">${t.t}s</span>`).join("")}</div>
    <div class="lane"><span class="lane-label">STATE</span><div class="band" style="left:0;width:${endPct}%">SNIPER</div>
      ${marks.end ? `<div class="band end ${out.winner === "runner" ? "runner" : ""}" style="left:${endPct}%;width:${Math.max(0, 100 - endPct)}%">${out.winner === "runner" ? (d.reason === "touch" ? "FINISH" : "TIME UP") : d.reason === "timeout" ? "TIME" : "K.O."}</div>` : ""}</div>
    <div class="lane lock"><span class="lane-label">LOCK</span><div class="thr" style="bottom:${(lockLimit / lockMax) * 100}%"><span>LOCKED ≥ ${lockLimit} s</span></div>
      ${marks.shots.filter((s) => num(s.lock_s)).map((s) => `<i class="lockbar ${s.lock_s >= lockLimit ? "full" : ""}" style="left:${s.pct}%;height:${Math.min(100, (s.lock_s / lockMax) * 100)}%" title="lock ${s.lock_s.toFixed(1)} s"></i>`).join("")}</div>
    <div class="lane shots"><span class="lane-label">SHOTS</span>
      ${marks.shots.map((s) => `<button class="shot ${s.hit ? "hit" : ""}" data-shot="${s.t}" style="left:${s.pct}%" title="#${s.n} ${s.hit ? "HIT" : "MISS"} at ${s.t.toFixed(1)} s"></button>
        ${s.label ? `<span class="slabel ${s.hit ? "hit" : ""}" style="left:${Math.min(97, Math.max(3, s.pct))}%">#${s.n} ${s.hit ? "HIT" : "MISS"}</span>` : ""}`).join("")}</div>
    <div class="playhead" id="d-playhead" style="left:100px"></div>`;
  lanes.dataset.span = marks.span;
}

function shotRowsHtml(d) {
  const shots = shotMarks(d).shots;
  if (!shots.length) return '<div class="empty">No shots were fired</div>';
  let lives = SNIPER_LIVES;
  return shots.map((s) => {
    let detail;
    if (s.hit) { lives -= 1; detail = lives <= 0 ? "K.O. · game over" : `Life ${lives + 1} → ${lives}`; }
    else detail = num(s.lock_s) && s.lock_s > 0 ? "Too early" : "Out of the zone";
    const sub = num(s.lock_s) ? `lock ${s.lock_s.toFixed(1)} s${s.hit ? "" : " · not locked"}` : "lock not recorded";
    return `<button class="shot-row ${s.hit ? "hit" : ""}" data-shot="${s.t}"><span class="n">#${s.n}</span>
      <span class="tag">${s.hit ? "HIT" : "MISS"}</span><div><b>${esc(detail)}</b><span class="sub">${esc(sub)}</span></div>
      <span class="t">${s.t.toFixed(1)} s</span></button>`;
  }).join("");
}

/** เวลาในรอบ ↔ เวลาในคลิป (คลิป = ทั้งรอบ + CLIP_POST_S วินาที) */
function clipShift(d) {
  const video = $("#d-video");
  return clipOffset(video.duration, d.duration_s);
}

function seekRound(t) {
  const d = app.board.detail;
  const video = $("#d-video");
  if (!d || !num(video.duration)) return;
  video.currentTime = Math.min(video.duration, Math.max(0, t + clipShift(d) - 1.5));  // เริ่มก่อนยิง 1.5 วินาที
  video.play().catch(() => {});
}

/** จุดที่กระโดดไปในวิดีโอได้ของรอบ: sniper = นัดที่ยิง, dance = ตอนเริ่มแต่ละท่า */
function jumpMarks(d) {
  if (d?.mode === "dance") return poseMarks(d).poses.map((p) => ({ ...p, t: p.t0 }));
  return d ? shotMarks(d).shots : [];
}

function updatePlayhead() {
  const d = app.board.detail;
  const lanes = $("#d-lanes");
  const head = $("#d-playhead");
  if (!d || !["sniper", "dance"].includes(d.mode) || lanes.hidden || !head) return;
  const video = $("#d-video");
  const span = Number(lanes.dataset.span) || SNIPER_LIMIT_S;
  const t = num(video.duration) ? video.currentTime - clipShift(d) : 0;
  const inner = lanes.clientWidth - 100 - 16;
  head.style.left = `${100 + Math.min(1, Math.max(0, t / span)) * inner}px`;
  const shots = jumpMarks(d);
  const now = shots.filter((s) => s.t <= t + 0.3).at(-1);
  $$("#d-shots .shot-row, #d-lanes .shot").forEach((el) => el.classList.toggle("now", !!now && Number(el.dataset.shot) === now.t && t - now.t < 3));
}

function renderDetail() {
  const d = app.board.detail;
  if (!d) { $("#d-title").textContent = "ROUND"; $("#d-sub").textContent = "loading…"; return; }
  const isLast = app.board.overview?.last?.round_id === d.round_id;
  const won = d.result === "WIN";
  $("#d-title").textContent = `${isLast ? "LAST ROUND" : "ROUND"} · ${roundLabel(d.number)}`;
  $("#d-sub").textContent = [d.player ?? "GUEST", d.ended_at ? new Date(d.ended_at).toLocaleString() : null, d.mode === "sniper" ? "sniper mode" : "red light mode"].filter(Boolean).join(" · ");
  const video = $("#d-video");
  if (d.video_url) {
    if (video.dataset.src !== d.video_url) { video.src = d.video_url; video.dataset.src = d.video_url; video.playbackRate = 1; }
    video.hidden = false; $("#d-novideo").hidden = true;
  } else {
    video.pause(); video.removeAttribute("src"); video.dataset.src = ""; video.hidden = true; $("#d-novideo").hidden = false;
  }
  for (const id of ["#d-play", "#d-jump", "#d-slow", "#d-prev", "#d-next"]) $(id).disabled = !d.video_url;

  const duel = d.mode === "sniper";
  const danced = d.mode === "dance";
  video.classList.toggle("mirror", duel);  // คลิปเกม 2 กลับซ้าย-ขวาเหมือนภาพตอนเล่น (คลิป dance Pi กลับมาให้แล้ว)
  if (danced) return renderDanceDetail(d, won, isLast);
  $("#d-replay-label").textContent = duel ? "REPLAY · WHEN WAS THE RUNNER SHOT?" : "REPLAY · WHERE DID YOU MOVE?";
  $("#d-lanes").hidden = !duel;
  $("#d-shots").hidden = !duel;
  $("#d-cause").hidden = duel;
  $("#d-prev").hidden = !duel;
  $("#d-next").hidden = !duel;
  $("#d-prev").textContent = "◀ PREV SHOT";
  $("#d-next").textContent = "NEXT SHOT ▶";
  $("#d-jump").textContent = duel ? (won ? "JUMP TO THE END" : "JUMP TO K.O.") : "JUMP TO DECISION";
  if (duel) {
    const out = duelOutcome(d);
    const stats = shotStats(d);
    $("#d-sub").textContent = [`${out.runner} (runner) vs ${out.sniper} (sniper)`, d.ended_at ? new Date(d.ended_at).toLocaleString() : null].filter(Boolean).join(" · ");
    $("#d-result").textContent = `${out.winner === "runner" ? out.runner : out.sniper} WINS`;
    $("#d-result").style.color = out.winner === "runner" ? "var(--cyan)" : "var(--red)";
    $("#d-sentence").textContent = out.reason;
    $("#d-shots").innerHTML = `<div class="panel-head" style="margin:0"><span class="title-m yellow">SHOTS</span>
      <span class="small muted">${stats.shots ?? 0} fired · ${stats.hits ?? 0} hit · ${stats.misses ?? 0} missed</span></div>${shotRowsHtml(d)}`;
    renderLanes(d);
    updatePlayhead();
    $("#d-mini").innerHTML = [
      ["TIME", clock(d.duration_s), ""], ["ACCURACY", percent(stats.accuracy), "red"],
      ["CALORIES", num(d.calories_kcal) ? `${d.calories_kcal.toFixed(1)} kcal` : "--", "yellow"], [`MAX BPM${d.bpm_estimated ? " EST." : ""}`, num(d.bpm_max) ? String(Math.round(d.bpm_max)) : "--", "pink"],
    ].map(([k, v, c]) => `<div><div class="label">${k}</div><div class="v ${c}">${esc(v)}</div></div>`).join("");
    setGrafana(d);
    return;
  }

  $("#d-result").textContent = won ? "YOU WIN!" : "GAME OVER";
  $("#d-result").style.color = won ? "var(--green)" : "var(--red)";
  const who = d.player ?? "The player";
  $("#d-sentence").textContent = won ? `${who} finished in ${clock(d.duration_s)}.`
    : d.reason === "camera" && num(d.caught_red_s) ? `${who} was caught by the camera ${d.caught_red_s} s after the light turned red.`
      : `${who}: ${causeText(d)}.`;
  const rows = [];
  if (d.mode === "sniper") {
    rows.push(["Result", causeText(d)], ["Hits taken", num(d.hits) ? `${d.hits} of 3 lives` : "--"], ["Dodges", num(d.dodges) ? String(d.dodges) : "--"]);
  } else if (won) {
    rows.push(["Finished during", (d.finish_state || "--").replace("_", " ")], ["Red lights survived", num(d.red_light_count) ? String(d.red_light_count) : "--"],
      ["Closest call", num(d.closest_call) ? `${d.closest_call.toFixed(2)} × threshold` : "--"]);
  } else {
    const camera = ["camera", "both"].includes(d.reason), wrist = ["imu", "both"].includes(d.reason);
    rows.push(["Cause", causeText(d).split(" · ")[0]]);
    if (camera || wrist) rows.push(["Detected by", `Camera ${camera ? "✓" : "✗"} · Wrist ${wrist ? "✓" : "✗"}`]);
    if (d.caught_part) rows.push(["Body part", partName(d.caught_part)]);
    if (num(d.caught_red_s)) rows.push(["When", `${d.caught_red_s} s into RED LIGHT`]);
    if (num(d.caught_score_ratio)) rows.push(["Peak score", `${d.caught_score_ratio.toFixed(2)} × threshold`]);
  }
  $("#d-cause").style.borderColor = won ? "var(--green)" : "var(--red)";
  $("#d-cause").innerHTML = `<div class="label ${won ? "green" : "red"}">${won ? "RESULT" : "CAUSE"}</div>` +
    rows.map(([k, v]) => `<div class="kv"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join("");
  const where = progress(d.distance_cm, app.config.track_cm);
  $("#d-mini").innerHTML = [
    ["TIME", clock(d.duration_s), ""], ["DISTANCE", where ? `${where.covered_m.toFixed(1)} m` : "--", ""],
    [`AVG BPM${d.bpm_estimated ? " EST." : ""}`, num(d.bpm_avg) ? String(Math.round(d.bpm_avg)) : "--", "pink"], [`MAX BPM${d.bpm_estimated ? " EST." : ""}`, num(d.bpm_max) ? String(Math.round(d.bpm_max)) : "--", "pink"],
  ].map(([k, v, c]) => `<div><div class="label">${k}</div><div class="v ${c}">${esc(v)}</div></div>`).join("");
  setGrafana(d);
}

// ---- replay ของรอบ JUST DANCE: เลนเวลา (ทุกท่า สีตามผล) + รายการท่า กดแล้วกระโดดไปตอนเริ่มท่านั้น
let danceLanesKey = "";
function renderDanceLanes(d) {
  const lanes = $("#d-lanes");
  const key = JSON.stringify([d.round_id, d.pose_log, d.duration_s]);
  if (key === danceLanesKey && lanes.dataset.kind === "dance") return;
  danceLanesKey = key;
  lanes.dataset.kind = "dance";
  lanesKey = "";  // ให้เลนของ sniper วาดใหม่ถ้าเปิดรอบ sniper ทีหลัง
  const marks = poseMarks(d);
  const endPct = marks.end ? marks.end.pct : 100;
  let labelled = -Infinity;
  lanes.innerHTML = `<div class="ticks">${marks.ticks.map((t) => `<span style="left:${t.pct}%">${t.t}s</span>`).join("")}</div>
    <div class="lane"><span class="lane-label">STATE</span><div class="band dance" style="left:0;width:${endPct}%">DANCE</div>
      ${marks.end ? `<div class="band end" style="left:${endPct}%;width:${Math.max(0, 100 - endPct)}%">END</div>` : ""}</div>
    <div class="lane shots"><span class="lane-label">POSES</span>
      ${marks.poses.map((p) => {
        const label = p.pct - labelled >= 6;
        if (label) labelled = p.pct;
        return `<button class="shot ${p.result}" data-shot="${p.t0}" style="left:${p.pct}%" title="#${p.n} ${esc(p.pose ?? "")} ${p.result.toUpperCase()} +${p.points}"></button>
          ${label ? `<span class="slabel ${p.result}" style="left:${Math.min(97, Math.max(3, p.pct))}%">#${p.n}</span>` : ""}`;
      }).join("")}</div>
    <div class="playhead" id="d-playhead" style="left:100px"></div>`;
  lanes.dataset.span = marks.span;
}

function poseRowsHtml(d) {
  const poses = poseMarks(d).poses;
  if (!poses.length) return '<div class="empty">No poses recorded</div>';
  return poses.map((p) => {
    const detail = p.kind === "drag" ? `slider · ${DANCE_PART_LABEL[p.part] ?? "hand"} · ${num(p.follow) ? Math.round(p.follow * 100) : 0}% on the ball`
      : p.result === "miss" ? `${p.touched ?? 0} / ${p.targets ?? "?"} touched` : `all ${p.targets ?? ""} touched in ${num(p.time_s) ? p.time_s.toFixed(1) : "?"} s`;
    return `<button class="shot-row ${p.result}" data-shot="${p.t0}"><span class="n">#${p.n}</span>
      <span class="tag">${p.result.toUpperCase()}</span><div><b>${esc(p.pose ?? "POSE")}</b><span class="sub">${esc(detail)} · +${p.points}</span></div>
      <span class="t">${p.t0.toFixed(1)} s</span></button>`;
  }).join("");
}

function renderDanceDetail(d, won, isLast) {
  const stats = danceStats(d);
  $("#d-replay-label").textContent = "REPLAY · EVERY POSE";
  $("#d-lanes").hidden = false;
  $("#d-shots").hidden = false;
  $("#d-cause").hidden = true;
  $("#d-prev").hidden = false;
  $("#d-next").hidden = false;
  $("#d-prev").textContent = "◀ PREV POSE";
  $("#d-next").textContent = "NEXT POSE ▶";
  $("#d-jump").textContent = "JUMP TO THE END";
  $("#d-sub").textContent = [d.player ?? "GUEST", d.ended_at ? new Date(d.ended_at).toLocaleString() : null, "just dance"].filter(Boolean).join(" · ");
  $("#d-result").textContent = num(d.score) ? `${d.score.toLocaleString("en-US")} PTS` : "JUST DANCE";
  $("#d-result").style.color = "var(--pink)";
  $("#d-sentence").textContent = `${d.player ?? "The player"}: ${causeText(d)}${num(d.max_combo) ? ` · max combo ×${d.max_combo}` : ""}.`;
  $("#d-shots").innerHTML = `<div class="panel-head" style="margin:0"><span class="title-m yellow">POSES</span>
    <span class="small muted">${stats.perfect ?? 0} perfect · ${stats.good ?? 0} good · ${stats.miss ?? 0} miss</span></div>${poseRowsHtml(d)}`;
  renderDanceLanes(d);
  updatePlayhead();
  $("#d-mini").innerHTML = [
    ["SCORE", num(d.score) ? d.score.toLocaleString("en-US") : "--", "yellow"], ["ACCURACY", percent(stats.accuracy), "green"],
    ["CALORIES", num(d.calories_kcal) ? `${d.calories_kcal.toFixed(1)} kcal` : "--", "yellow"], [`MAX BPM${d.bpm_estimated ? " EST." : ""}`, num(d.bpm_max) ? String(Math.round(d.bpm_max)) : "--", "pink"],
  ].map(([k, v, c]) => `<div><div class="label">${k}</div><div class="v ${c}">${esc(v)}</div></div>`).join("");
  setGrafana(d);
}

function setGrafana(d) {
  const grafana = app.config.grafana_url || `http://${location.hostname}:3000/d/rlgl-main`;
  const range = d.started_at && d.ended_at ? `${grafana.includes("?") ? "&" : "?"}from=${d.started_at - 5000}&to=${d.ended_at + 5000}` : "";
  $("#d-grafana").href = grafana + range;
}

// ---------------------------------------------------------------- events
function bindEvents() {
  // เสียง: browser ให้เล่นได้หลังผู้ใช้คลิกหรือกดปุ่มครั้งแรก, ปุ่มทุกปุ่มมีเสียงคลิก
  let tookSound = false;  // คลิกนี้ดึงเสียงกลับมาจากแท็บอื่น (ปุ่ม SOUND IN OTHER TAB = ย้ายเสียงมา ไม่ใช่ปิดเสียง)
  for (const type of ["pointerdown", "keydown"]) {
    document.addEventListener(type, () => { tookSound = sound.silenced; sound.unlock(); }, true);
  }
  sound.onchange = schedule;  // แท็บอื่นเอาเสียงไป / คืนเสียง: วาดปุ่มเสียงใหม่
  document.addEventListener("click", (e) => { if (e.target.closest("button:not(:disabled)")) sound.play("click"); }, true);
  $("#sound-toggle").addEventListener("click", () => {
    if (!tookSound) sound.setEnabled(!sound.enabled);
    tookSound = false;
    schedule();
  });
  // จอ sniper เต็มหน้าต่างอยู่แล้ว ดับเบิลคลิกที่ภาพ = เต็มจอจริง (ซ่อนแถบ browser) กด Esc หรือดับเบิลคลิกอีกครั้งเพื่อออก
  for (const id of ["#v-sniper", "#v-dance"]) {
    $(id).addEventListener("dblclick", () => {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      else document.documentElement.requestFullscreen?.().catch(() => {});
    });
  }
  $$(".tab").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));
  $$(".subtab").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.sub === "detail") { const last = app.board.overview?.last; if (last && !app.board.detailId) return openDetail(last.round_id); }
    setSub(b.dataset.sub);
  }));

  const input = $("#name");
  input.addEventListener("input", () => {
    const clean = input.value.toUpperCase().replace(/[^A-Z0-9_-]/g, "").slice(0, 10);
    if (clean !== input.value) input.value = clean;
  });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") submitName(); });
  $("#name-go").addEventListener("click", async () => {
    if (app.session.mode === "sniper") return startDuel();
    // มีชื่อในช่อง = บันทึกชื่อก่อน แล้วสั่ง calibrate (ช่องว่าง + มีผู้เล่นอยู่แล้ว = calibrate เลย)
    if ($("#name").value.trim() || !app.session.player) {
      await submitName();
      if (!app.session.player) return;
    }
    sendCmd("start");
  });
  $("#recent").addEventListener("click", (e) => { const n = e.target.closest("[data-name]")?.dataset.name; if (n) submitName(n); });
  $("#guest").addEventListener("click", async () => {
    try { app.session = await api("/api/session", { method: "DELETE" }); } catch { /* ignore */ }
    if (app.session.mode === "sniper") {
      try { app.session = await api("/api/session/sniper", { method: "DELETE" }); } catch { /* ignore */ }
    }
    input.value = ""; lastSetupKey = ""; schedule();
    sendCmd("start");
  });
  $$("#v-setup [data-mode]").forEach((b) => b.addEventListener("click", () => chooseMode(b.dataset.mode)));
  $$("#level-picker [data-level]").forEach((b) => b.addEventListener("click", () => chooseMode("dance", b.dataset.level)));
  for (const role of ["runner", "sniper"]) {
    const box = $(`#${role}-name`);
    box.addEventListener("input", () => {
      const clean = box.value.toUpperCase().replace(/[^A-Z0-9_-]/g, "").slice(0, 10);
      if (clean !== box.value) box.value = clean;
    });
    box.addEventListener("keydown", (e) => { if (e.key === "Enter") submitRole(role); });
    box.addEventListener("change", () => { if (box.value.trim()) submitRole(role); });
  }
  $("#duel-setup").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-role][data-name]");
    if (chip) submitRole(chip.dataset.role, chip.dataset.name);
  });
  $("#swap-roles").addEventListener("click", swapRoles);
  $("#duel-again").addEventListener("click", () => { app.dismissed = currentRoundId(); lastSetupKey = ""; schedule(); });
  $("#duel-swap").addEventListener("click", async () => { await swapRoles(); app.dismissed = currentRoundId(); schedule(); });
  $("#duel-replay").addEventListener("click", () => { const id = currentRoundId(); if (id) { setTab("board"); openDetail(id); } });

  $("#res-again").addEventListener("click", () => { app.dismissed = currentRoundId(); lastSetupKey = ""; schedule(); });
  $("#cal-back").addEventListener("click", backToSetup);
  $("#board-back").addEventListener("click", () => setTab("live"));
  $("#dr-again").addEventListener("click", () => { app.dismissed = currentRoundId(); lastSetupKey = ""; schedule(); });
  $("#dr-board").addEventListener("click", () => {
    app.board.lbMode = "dance";
    app.board.lbLevel = roundData().data.level ?? app.session.level ?? "easy";
    setTab("board"); setSub("overview");
  });
  $("#dr-replay").addEventListener("click", () => { const id = currentRoundId(); if (id) { setTab("board"); openDetail(id); } });
  $("#res-board").addEventListener("click", () => { setTab("board"); setSub("overview"); });
  $("#res-replay").addEventListener("click", () => openVideo($("#res-replay").dataset.url));
  $("#tl-replay").addEventListener("click", () => openVideo($("#res-replay").dataset.url));
  $("#modal-close").addEventListener("click", closeVideo);
  // ใช้เมาส์ / จอสัมผัส: ซ่อนไฮไลต์ของจอย · ลูกศร + Enter บนคีย์บอร์ด = จอย (ตอนไม่ได้พิมพ์อยู่)
  document.addEventListener("pointerdown", () => { if (joy.shown) { joy.shown = false; renderJoy(); } });
  document.addEventListener("keydown", (e) => {
    const dir = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" }[e.key];
    if (e.target.closest("input, textarea") || !joyScope() || (!dir && e.key !== "Enter")) return;
    if (e.key === "Enter" && e.target.closest("button")) return;  // เบราว์เซอร์กดปุ่มที่ focus อยู่ให้เองแล้ว
    e.preventDefault();
    if (dir) joyNav(dir); else joyPress();
  });
  $("#video-modal").addEventListener("click", (e) => { if (e.target.id === "video-modal") closeVideo(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#video-modal").hidden) closeVideo(); });
  // ปุ่ม SPACE = ปุ่มหลัก (START / สลับไฟ) ยกเว้นตอนพิมพ์ในช่องข้อความ
  document.addEventListener("keydown", (e) => {
    if (e.code !== "Space" || e.repeat || e.target.closest("input, textarea, button")) return;
    const main = currentControls().find((c) => c.key === "space" && !c.disabled);
    if (!main || app.tab !== "live") return;
    e.preventDefault();
    sendCmd(main.cmd);
  });
  document.addEventListener("click", (e) => {
    const cmd = e.target.closest("[data-ops] [data-cmd]")?.dataset.cmd;
    if (cmd) sendCmd(cmd);
  });
  $("#modal-slow").addEventListener("click", () => toggleSlow($("#modal-video"), $("#modal-slow")));
  $("#modal-video").addEventListener("click", (e) => {
    if (e.currentTarget.controls) return;  // มีปุ่มควบคุมของเบราว์เซอร์อยู่แล้ว
    if (e.currentTarget.paused) e.currentTarget.play().catch(() => {}); else e.currentTarget.pause();
  });

  $$("[data-lb]").forEach((b) => b.addEventListener("click", () => { app.board.lbMode = b.dataset.lb; loadBoard(); }));
  $$("[data-lblevel]").forEach((b) => b.addEventListener("click", () => { app.board.lbLevel = b.dataset.lblevel; loadBoard(); }));
  $("#last-open").addEventListener("click", () => { const last = app.board.overview?.last; if (last) openDetail(last.round_id); });
  $("#hist-open").addEventListener("click", () => setSub("history"));
  $$("[data-result]").forEach((b) => b.addEventListener("click", () => { app.board.result = b.dataset.result; app.board.page = 1; loadBoard(); }));
  $$("[data-hmode]").forEach((b) => b.addEventListener("click", () => { app.board.mode = b.dataset.hmode; app.board.page = 1; loadBoard(); }));
  $("#h-pages").addEventListener("click", (e) => { const p = e.target.closest("[data-page]"); if (p && !p.disabled) { app.board.page = Number(p.dataset.page); loadBoard(); } });
  $("#h-rows").addEventListener("click", (e) => { const id = e.target.closest("[data-open]")?.dataset.open; if (id) openDetail(id); });
  $("#sb-duels").addEventListener("click", (e) => { const id = e.target.closest("[data-open]")?.dataset.open; if (id) openDetail(id); });
  for (const box of ["#d-lanes", "#d-shots"]) {
    $(box).addEventListener("click", (e) => { const t = e.target.closest("[data-shot]")?.dataset.shot; if (t !== undefined) seekRound(Number(t)); });
  }
  const shotNow = () => { const d = app.board.detail; const v = $("#d-video"); return d && num(v.duration) ? v.currentTime - clipShift(d) + 1.5 : 0; };
  $("#d-prev").addEventListener("click", () => { const s = nearShot(jumpMarks(app.board.detail), shotNow(), -1); if (s) seekRound(s.t); });
  $("#d-next").addEventListener("click", () => { const s = nearShot(jumpMarks(app.board.detail), shotNow(), 1); if (s) seekRound(s.t); });
  $("#d-back").addEventListener("click", () => setSub("history"));
  $("#d-again").addEventListener("click", () => { app.dismissed = currentRoundId(); setTab("live"); });

  const video = $("#d-video");
  $("#d-play").addEventListener("click", () => (video.paused ? video.play() : video.pause()));
  video.addEventListener("play", () => { $("#d-play").textContent = "❚❚ PAUSE"; });
  video.addEventListener("pause", () => { $("#d-play").textContent = "▶ PLAY"; });
  // คลิป = ทั้งรอบ + 2 วินาทีหลังจบ: กระโดดไป 1 วินาทีก่อนจุดตัดสิน
  $("#d-jump").addEventListener("click", () => {
    if (!num(video.duration)) return;
    const d = app.board.detail;
    if (["sniper", "dance"].includes(d?.mode) && num(d.duration_s)) return seekRound(d.duration_s);
    video.currentTime = Math.max(0, video.duration - 3);
    video.play().catch(() => {});
  });
  video.addEventListener("timeupdate", updatePlayhead);
  video.addEventListener("loadedmetadata", updatePlayhead);
  $("#d-slow").addEventListener("click", () => toggleSlow(video, $("#d-slow")));
  window.addEventListener("resize", () => { lastTimelineKey = ""; schedule(); });
}

function toggleSlow(video, button) {
  const slow = video.playbackRate !== 0.25;
  video.playbackRate = slow ? 0.25 : 1;
  button.textContent = slow ? "NORMAL SPEED 1×" : "SLOW-MO 0.25×";
}

// ---------------------------------------------------------------- start
async function start() {
  fillSprites();
  bindEvents();
  try { app.config = { ...app.config, ...(await api("/api/config")) }; } catch { /* ใช้ค่าตั้งต้น */ }
  // กล้องติดกลับหัว (RLGL_STREAM_ROTATE=180): หมุนภาพสดและคลิปบนหน้าเว็บ
  const upsideDown = app.config.stream_rotate === 180;
  document.body.classList.toggle("rot180", upsideDown);
  // ปุ่มควบคุมของ <video> จะกลับหัวตามภาพ จึงซ่อนไว้ แล้วให้คลิกที่วิดีโอเพื่อเล่น/หยุดแทน
  $("#modal-video").controls = !upsideDown;
  connect();
  pollHealth();
  setInterval(pollHealth, 5000);
  // วาดซ้ำเป็นระยะ: ค่าชีพจรเก่า, เป้าเล็งหมดอายุ, ขาวิ่งของ sprite
  setInterval(() => { runnerFrame++; schedule(); }, 350);
  setTab("live");
}

start();
