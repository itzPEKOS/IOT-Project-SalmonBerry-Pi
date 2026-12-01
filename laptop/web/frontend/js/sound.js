// เสียงของเกม: ไฟล์จากโฟลเดอร์ sfx/ ที่ root ของ repo (backend เปิดให้ที่ /sfx/<ชื่อไฟล์>)
// browser ไม่ยอมเล่นเสียงจนกว่าจะมีการคลิกหรือกดปุ่มบนหน้าครั้งแรก: เพลงที่สั่งไว้ก่อนหน้านั้นจะเริ่มเองหลังคลิก

const BASE = "/sfx/";
const EFFECTS = {
  click: { file: "ui_click.wav", volume: 0.4 },
  countdown: { file: "countdown.wav", volume: 0.9 },  // ปี๊บทุก 1 วิ: 3, 2, 1 แล้ว GO ที่ 3.0 วิ (ตรงกับ count_s 3 วิ)
  shoot: { file: "sniper_shoot.wav", volume: 0.8 },
  hit: { file: "sniper_hit.wav", volume: 0.9 },
  win: { file: "win.wav", volume: 0.9 },
  lose: { file: "lose.wav", volume: 0.9 },
  green: { file: "voice_green.wav", volume: 1.0 },  // เกม 1: เสียงพูด "Green light" ตอนไฟเขียว
  red: { file: "voice_red.wav", volume: 1.0 },      // เกม 1: เสียงพูด "Red light" ตอนกดเปลี่ยนเป็นไฟแดง (เริ่มช่วงเตือน)
  // เกม 3 JUST DANCE (ดังทับเพลงเต้น)
  dance_hit: { file: "dance_hit.ogg", volume: 0.5 },          // แตะโดนวงกลม (ท่ายังไม่ครบ)
  dance_perfect: { file: "dance_perfect.wav", volume: 0.8 },  // ผลท่า PERFECT
  dance_good: { file: "dance_good.wav", volume: 0.8 },        // ผลท่า GOOD
  dance_miss: { file: "dance_combobreak.ogg", volume: 0.7 },  // ผลท่า MISS (combo หาย)
};
const GO_TAIL_MS = 500;  // ปี๊บ GO ของ countdown.wav ยาวเลย GO ไปครึ่งวินาที: "Green light" แรกรอให้ปี๊บจบก่อน
// เพลงพื้นหลัง: ชื่อ → รายการไฟล์ (หลายไฟล์ = เล่นต่อกันวนไป)
const MUSIC = {
  lobby: ["bgm_christmas_1.mp3", "bgm_christmas_2.mp3"],  // หน้าเลือกเกม, calibrate, scoreboard
  rlgl: ["bgm_squidgame.mp3"],                             // เกม 1: เล่นตอนไฟเขียว หยุดตอนเตือน/ไฟแดง
  sniper: ["bgm_christmas_3.mp3"],                         // เกม 2: ตลอดช่วง SNIPER
  dance: ["dance.mp3"],                                    // เกม 3: เพลง 1 นาที ท่าตรงจังหวะ (sfx/dance.json) ไม่วน
};
// เพลงของ JUST DANCE มาจาก engine (state.song ตามระดับ EASY / MEDIUM): track "song:<ไฟล์>" ไม่วน และตามเวลาเกม
const SONG = "song:";
const filesOf = (track) => MUSIC[track] ?? (track?.startsWith(SONG) ? [track.slice(SONG.length)] : []);
const synced = (track) => track === "dance" || !!track?.startsWith(SONG);
// เพลงห่างจากเวลาเกมเกินนี้ถึงจะกระโดด (น้อยไปจะกระโดดบ่อยจนเพลงสะดุด / ได้ยินท่อนเดิมซ้ำ)
const SYNC_TOLERANCE_S = 0.3;
const MUSIC_VOLUME = 0.35;
// จอผู้เล่นกับจอคนดูจำการเปิด/ปิดเสียงแยกกัน: เปิดเสียงบนจอคนดูในเครื่องเดียวกันแล้วจอผู้เล่นจะไม่มีเพลงซ้อนสองชุด
const STORAGE_KEY = { display: "rlgl-sound", viewer: "rlgl-sound-viewer" };
const CHANNEL = "rlgl-sound-owner";

export class Sound {
  constructor({ enabled = true, role = "display" } = {}) {
    this.storageKey = STORAGE_KEY[role] ?? STORAGE_KEY.display;
    let saved = null;
    try { saved = localStorage.getItem(this.storageKey); } catch { /* ใช้ค่าตั้งต้น */ }
    this.enabled = saved === null ? enabled : saved === "on";
    this.unlocked = false;
    this.effects = {};
    this.playing = new Set();  // เสียงสั้นที่กำลังดังอยู่ (ไว้หยุดกลางคัน เช่นตัดเสียง GO ตอนเพลงเต้นเริ่ม)
    // เปิดหน้าเว็บหลายแท็บใน browser เดียวกัน (run.cmd เปิดแท็บใหม่ทุกครั้ง แท็บเก่าต่อใหม่เอง) เพลงจะดังซ้อนกันทุกแท็บ
    // จึงให้ดังแท็บเดียว: แท็บที่ผู้ใช้คลิกล่าสุดเป็นเจ้าของเสียง แท็บอื่นเงียบ (silenced) จนกว่าเจ้าของจะปิดแท็บหรือปิดเสียง
    this.id = Math.random().toString(36).slice(2);
    this.silenced = false;
    this.onchange = null;      // เรียกเมื่อ silenced เปลี่ยน (ให้หน้าเว็บวาดปุ่มเสียงใหม่)
    try {
      this.channel = new BroadcastChannel(CHANNEL);
      this.channel.onmessage = (e) => this.onPeer(e.data);
      addEventListener("pagehide", () => this.release());
    } catch { this.channel = null; }
    this.track = null;   // ชื่อเพลงที่ควรเล่นตอนนี้ (null = เงียบ)
    this.index = 0;      // ไฟล์ที่เท่าไรในรายการของเพลงนั้น
    this.music = new Audio();
    this.music.preload = "auto";
    this.music.volume = MUSIC_VOLUME;
    this.music.addEventListener("ended", () => this.next());
    this.timers = new Set();
  }

  /** เรียกทุกครั้งที่ผู้ใช้คลิก/กดปุ่มในแท็บนี้: ครั้งแรกปลดล็อกเสียง และแท็บนี้กลายเป็นแท็บเดียวที่มีเสียง */
  unlock() {
    if (this.enabled) this.claim();
    if (this.unlocked) return;
    this.unlocked = true;
    for (const [name, e] of Object.entries(EFFECTS)) {
      const audio = new Audio(BASE + e.file);
      audio.preload = "auto";
      this.effects[name] = audio;
    }
    this.resume();
  }

  setEnabled(on) {
    this.enabled = on;
    try { localStorage.setItem(this.storageKey, on ? "on" : "off"); } catch { /* ไม่จำก็ได้ */ }
    if (on) {
      this.claim();
      this.resume();  // ถ้าตอนนี้ควรหยุดอยู่ (ไฟแดง) render ถัดไปจะหยุดให้เอง
    } else {
      this.quiet();
      this.release();
    }
  }

  quiet() {
    this.music.pause();
    this.cancelScheduled();
    this.stop();
  }

  /** แท็บนี้เป็นเจ้าของเสียง: บอกแท็บอื่นให้เงียบ */
  claim() {
    this.setSilenced(false);
    this.channel?.postMessage({ type: "claim", id: this.id });
  }

  /** เลิกเป็นเจ้าของ (ปิดแท็บ / ปิดเสียง): แท็บอื่นกลับมามีเสียงได้ */
  release() {
    if (!this.silenced) this.channel?.postMessage({ type: "release", id: this.id });
  }

  onPeer(msg) {
    if (!msg || msg.id === this.id) return;
    if (msg.type === "claim") {
      this.owner = msg.id;
      this.setSilenced(true);
      this.quiet();
    } else if (msg.type === "release" && msg.id === this.owner) {
      this.owner = null;
      this.setSilenced(false);
      this.resume();
    }
  }

  setSilenced(on) {
    if (this.silenced === on) return;
    this.silenced = on;
    this.onchange?.();
  }

  /** เล่นเสียงสั้น (เล่นซ้อนกันได้ เช่นยิงรัว) */
  play(name, delayMs = 0) {
    if (!this.enabled || !this.unlocked || this.silenced || !EFFECTS[name]) return;
    if (delayMs > 0) {
      const timer = setTimeout(() => { this.timers.delete(timer); this.play(name); }, delayMs);
      this.timers.add(timer);
      return;
    }
    const base = this.effects[name] ?? new Audio(BASE + EFFECTS[name].file);
    const audio = base.paused ? base : base.cloneNode();
    audio.volume = EFFECTS[name].volume;
    audio.currentTime = EFFECTS[name].start ?? 0;
    const entry = { name, audio };
    this.playing.add(entry);
    audio.addEventListener("ended", () => this.playing.delete(entry), { once: true });
    audio.play().catch(() => this.playing.delete(entry));
  }

  /** หยุดเสียงสั้นที่กำลังดัง (name = เฉพาะเสียงนั้น, ไม่ใส่ = ทุกเสียง) */
  stop(name) {
    for (const entry of [...this.playing]) {
      if (name && entry.name !== name) continue;
      entry.audio.pause();
      this.playing.delete(entry);
    }
  }

  cancelScheduled() {
    for (const timer of this.timers) clearTimeout(timer);
    this.timers.clear();
  }

  /** ตั้งเพลงพื้นหลังตามหน้าจอ (เรียกทุกครั้งที่วาดหน้า): track ใหม่ = เริ่มเพลงนั้นจากต้น,
   * track เดิม = เล่นต่อจากจุดเดิม, pause = หยุดไว้โดยจำตำแหน่ง (เช่นไฟแดง), track null = เงียบ */
  apply({ track, pause }) {
    if (track !== this.track) {
      this.track = track;
      this.index = 0;
      this.music.pause();
      if (track === null) return;
      const files = filesOf(track);
      if (!files.length) { this.track = null; return; }
      this.music.src = BASE + files[0];
    }
    if (track === null) return;
    if (pause) {
      if (!this.music.paused) this.music.pause();
    } else if (this.music.paused) {
      this.resume();
    }
  }

  resume() {
    if (!this.enabled || !this.unlocked || this.silenced || this.track === null) return;
    // เพลงเต้น (ไม่วน) จบแล้วแต่รอบยังเป็น DANCE อยู่: อย่าเริ่มเพลงใหม่จากต้น
    if (synced(this.track) && this.music.ended) return;
    this.music.play().catch(() => {});
  }

  /** เพลงที่ต้องตรงกับเกม (JUST DANCE): ถ้าเวลาเพลงห่างจากเวลาเกมเกิน SYNC_TOLERANCE_S ให้กระโดดไปตรงเวลาเกม */
  sync(seconds) {
    if (!synced(this.track) || !Number.isFinite(seconds) || seconds < 0) return;
    const m = this.music;
    if (Number.isFinite(m.duration) && seconds >= m.duration) return;
    if (Math.abs(m.currentTime - seconds) > SYNC_TOLERANCE_S && m.readyState >= 1) m.currentTime = seconds;
  }

  next() {
    if (this.track === null || synced(this.track)) return;
    const list = filesOf(this.track);
    this.index = (this.index + 1) % list.length;
    this.music.src = BASE + list[this.index];
    this.resume();
  }
}

/** JUST DANCE: เวลาที่เพลงเริ่ม (ms ตามนาฬิกาเครื่องนี้) จาก song_t ในข้อความ state ของ engine
 * ข้อความแต่ละอันมาถึงช้าไม่เท่ากัน ถ้าเทียบกับข้อความล่าสุดเสมอ เวลาเกมจะแกว่งตามความหน่วงของเน็ตแล้วเพลงกระโดดไปมา
 * จึงเก็บค่าที่เร็วที่สุดของรอบ (= ข้อความที่มาช้าน้อยที่สุด) คืน prev เดิมถ้าข้อความนี้ใช้ไม่ได้ */
export function songStart(prev, payload, receivedMs) {
  if (payload?.state !== "DANCE" || typeof payload.song_t !== "number" || !Number.isFinite(payload.song_t)) return prev ?? null;
  const at = receivedMs - payload.song_t * 1000;
  if (prev && prev.round === payload.round_id) return { round: prev.round, at: Math.min(prev.at, at) };
  return { round: payload.round_id, at };
}

/** เพลงพื้นหลังที่ควรเปิดตามหน้าจอและ state
 * คืน { track, pause } : track = ชื่อเพลง (null = ไม่มีเพลง), pause = หยุดชั่วคราวแต่จำตำแหน่ง */
/** เสียงพูดของเกม 1 ตอนไฟเปลี่ยน: was = state ก่อนหน้าในรอบเดียวกัน (null = เพิ่งต่อเข้ามา ไม่เล่น)
 * กดเปลี่ยนเป็นแดง → "Red light" ตั้งแต่ช่วงเตือน (TRANSITION 1.5 วิ) พูดจบพอดีตอนแดง, แดง → เขียว → "Green light"
 * คืน { name, delayMs } หรือ null */
export function lightVoice(was, state) {
  if (!was || was === state) return null;
  if (state === "GREEN_LIGHT") return { name: "green", delayMs: was === "COUNTDOWN" ? GO_TAIL_MS : 0 };
  if (state === "TRANSITION" && was === "GREEN_LIGHT") return { name: "red", delayMs: 0 };
  if (state === "RED_LIGHT" && was === "GREEN_LIGHT") return { name: "red", delayMs: 0 };  // ไม่มีช่วงเตือน
  return null;
}

/** เสียงของ JUST DANCE จากข้อความ state สองอันติดกันในรอบเดียวกัน (engine ส่ง state ทันทีที่แตะโดน / ตัดสินท่า)
 * ผลท่าใหม่ (นับ perfect / good / miss เพิ่ม) → เสียงผล, แตะโดนวงกลมเพิ่มในท่าเดิมแต่ยังไม่ครบ → เสียงแตะ
 * คืนชื่อเสียง หรือ null */
export function danceSound(before, payload) {
  if (!before || before.round_id !== payload?.round_id || before.state !== "DANCE") return null;
  const up = (key) => Number.isFinite(payload[key]) && Number.isFinite(before[key]) && payload[key] > before[key];
  if (up("perfect")) return "dance_perfect";
  if (up("good")) return "dance_good";
  if (up("miss")) return "dance_miss";
  if (payload.state !== "DANCE" || payload.pose_n !== before.pose_n) return null;
  const parts = (msg) => String(msg?.touched ?? "").split(",").map((p) => p.trim()).filter(Boolean);
  const was = new Set(parts(before));
  return parts(payload).some((p) => !was.has(p)) ? "dance_hit" : null;
}

export function musicFor({ tab, screen, state, song }) {
  if (tab === "board") return { track: "lobby", pause: false };
  if (screen === "setup" || screen === "calibrate") return { track: "lobby", pause: false };
  if (screen === "play") {
    if (state === "GREEN_LIGHT") return { track: "rlgl", pause: false };
    return { track: "rlgl", pause: true };  // นับถอยหลัง, เตือน, ไฟแดง: หยุดเพลงไว้
  }
  if (screen === "sniper") return { track: "sniper", pause: state !== "SNIPER" };
  // JUST DANCE: เพลงตามระดับที่ engine บอก (state.song) นับถอยหลังเงียบ เริ่มเพลงพร้อม GO
  const songFile = typeof song === "string" && /^[\w.-]+\.mp3$/.test(song) ? song : null;
  if (screen === "dance") return { track: songFile ? SONG + songFile : "dance", pause: state !== "DANCE" };
  return { track: null, pause: false };     // หน้าผล: เงียบให้ได้ยินเสียงชนะ/แพ้
}
