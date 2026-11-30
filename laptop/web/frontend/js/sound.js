// เสียงของเกม: ไฟล์จากโฟลเดอร์ sfx/ ที่ root ของ repo (backend เปิดให้ที่ /sfx/<ชื่อไฟล์>)
// browser ไม่ยอมเล่นเสียงจนกว่าจะมีการคลิกหรือกดปุ่มบนหน้าครั้งแรก: เพลงที่สั่งไว้ก่อนหน้านั้นจะเริ่มเองหลังคลิก

const BASE = "/sfx/";
const EFFECTS = {
  click: { file: "click.wav", volume: 0.45 },
  countdown: { file: "count_down.mp3", volume: 0.9 },  // ปี๊บทุก 1 วิ: 3, 2, 1 แล้ว GO ที่ 3.0 วิ (ตรงกับ count_s 3 วิ)
  shoot: { file: "shoot.mp3", volume: 0.8 },
  hit: { file: "hit.mp3", volume: 0.9, start: 0.6 },    // ไฟล์เงียบ 0.6 วิแรก: ข้ามไป ให้ดังทันทีที่โดน
  win: { file: "win.mp3", volume: 0.9 },
  lose: { file: "lose.mp3", volume: 0.9, start: 0.3 },
};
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
const SYNC_TOLERANCE_S = 0.15;
const MUSIC_VOLUME = 0.35;
const STORAGE_KEY = "rlgl-sound";

export class Sound {
  constructor({ enabled = true } = {}) {
    let saved = null;
    try { saved = localStorage.getItem(STORAGE_KEY); } catch { /* ใช้ค่าตั้งต้น */ }
    this.enabled = saved === null ? enabled : saved === "on";
    this.unlocked = false;
    this.effects = {};
    this.track = null;   // ชื่อเพลงที่ควรเล่นตอนนี้ (null = เงียบ)
    this.index = 0;      // ไฟล์ที่เท่าไรในรายการของเพลงนั้น
    this.music = new Audio();
    this.music.preload = "auto";
    this.music.volume = MUSIC_VOLUME;
    this.music.addEventListener("ended", () => this.next());
    this.timers = new Set();
  }

  /** เรียกตอนผู้ใช้คลิก/กดปุ่มครั้งแรก */
  unlock() {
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
    try { localStorage.setItem(STORAGE_KEY, on ? "on" : "off"); } catch { /* ไม่จำก็ได้ */ }
    if (on) this.resume();  // ถ้าตอนนี้ควรหยุดอยู่ (ไฟแดง) render ถัดไปจะหยุดให้เอง
    else {
      this.music.pause();
      this.cancelScheduled();
    }
  }

  /** เล่นเสียงสั้น (เล่นซ้อนกันได้ เช่นยิงรัว) */
  play(name, delayMs = 0) {
    if (!this.enabled || !this.unlocked || !EFFECTS[name]) return;
    if (delayMs > 0) {
      const timer = setTimeout(() => { this.timers.delete(timer); this.play(name); }, delayMs);
      this.timers.add(timer);
      return;
    }
    const base = this.effects[name] ?? new Audio(BASE + EFFECTS[name].file);
    const audio = base.paused ? base : base.cloneNode();
    audio.volume = EFFECTS[name].volume;
    audio.currentTime = EFFECTS[name].start ?? 0;
    audio.play().catch(() => {});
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
    if (!this.enabled || !this.unlocked || this.track === null) return;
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

/** เพลงพื้นหลังที่ควรเปิดตามหน้าจอและ state
 * คืน { track, pause } : track = ชื่อเพลง (null = ไม่มีเพลง), pause = หยุดชั่วคราวแต่จำตำแหน่ง */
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
