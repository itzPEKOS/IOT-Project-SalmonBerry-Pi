// ส่วนคำนวณของหน้าเว็บ ไม่แตะ DOM (เทสต์ด้วย node --test tests/frontend/)

export const PLAYING = ["GREEN_LIGHT", "TRANSITION", "RED_LIGHT", "SNIPER", "DANCE"];
const STATE = "rlgl/game/state";
const RESULT = "rlgl/game/result";
const HEART = "rlgl/wrist/heartrate";
const DISTANCE = "rlgl/gateway/distance";
const CAMERA_DISTANCE = "rlgl/gateway/progress";  // ระยะจากกล้อง (pi_client.py) ถ้ามีในรอบนี้ ใช้แทน ultrasonic
const VISION = "rlgl/gateway/vision";
const IMU = "rlgl/wrist/imu";
export const ROUND_LIMIT_S = 30; // ค่าเริ่มต้นของ game engine (เกม red light)
export const SNIPER_LIMIT_S = 60; // ค่าเริ่มต้นของ game engine โหมด sniper (--sniper-limit)
export const SNIPER_LIVES = 3;
export const DANCE_POSES = 16; // ค่าเริ่มต้นของ game engine โหมด JUST DANCE (--dance-poses)
export const DANCE_POSE_S = 3.0; // วินาทีต่อท่า (--dance-pose)
export const CLIP_POST_S = 2; // pi_client.py อัดต่อหลังจบรอบกี่วินาที (--post)
export const BPM_STALE_MS = 10_000;
export const CLOSE_CALL = 0.7; // คะแนนเทียบเกณฑ์ที่ถือว่าเฉียด

const pad = (n) => String(n).padStart(2, "0");
const isNumber = (v) => typeof v === "number" && Number.isFinite(v);

/** 17.94 -> "00:17.9" */
export function clock(seconds) {
  if (!isNumber(seconds)) return "--:--.-";
  const tenths = Math.round(Math.max(0, seconds) * 10);
  const minutes = Math.floor(tenths / 600);
  const rest = tenths - minutes * 600;
  return `${pad(minutes)}:${pad(Math.floor(rest / 10))}.${rest % 10}`;
}

/** 42 -> "00:42" */
export function countdown(seconds) {
  if (!isNumber(seconds)) return "--:--";
  const whole = Math.max(0, Math.round(seconds));
  return `${pad(Math.floor(whole / 60))}:${pad(whole % 60)}`;
}

export function roundLabel(number) {
  return isNumber(number) ? `#${pad(number)}` : "#--";
}

/** เลือกหน้าจอจาก state ล่าสุด */
export function screenFor({ connected, state, roundId, dismissedRound, mode }) {
  if (!connected) return "offline";
  if (state === "CALIBRATE" || state === "CALIBRATE_FAILED" || state === "READY") return "calibrate";
  if (state === "COUNTDOWN") return mode === "sniper" ? "sniper" : mode === "dance" ? "dance" : "play";
  if (state === "SNIPER") return "sniper";
  if (state === "DANCE") return "dance";
  if (PLAYING.includes(state)) return "play";
  if (state === "WIN" || state === "GAME_OVER") return dismissedRound === roundId ? "setup" : "result";
  return "setup";
}

/** ช่วงของการนับถอยหลัง จากข้อความ COUNTDOWN ที่ได้รับตอน receivedMs
 * intro = animation (progress 0-1), count = เลข 3-2-1, go = ถึงเวลาเริ่ม */
export function countdownPhase(message, receivedMs, nowMs) {
  const left = (message.starts_in_s ?? 0) - (nowMs - receivedMs) / 1000;
  const count = message.count_s ?? 3;
  const intro = message.intro_s ?? 0;
  if (left > count) return { phase: "intro", progress: intro > 0 ? Math.round((1 - (left - count) / intro) * 100) / 100 : 1 };
  if (left > 0) return { phase: "count", number: Math.ceil(left) };
  return { phase: "go" };
}

/** ความยาวรอบสำหรับแถบเวลา: ค่า remaining_s ที่มากที่สุดในรอบ (ต้นรอบ = เวลาเต็ม) อย่างน้อย ROUND_LIMIT_S */
export function roundLimit(previous, remaining) {
  return Math.max(previous ?? ROUND_LIMIT_S, isNumber(remaining) ? remaining : 0);
}

/** ปุ่มคุมเกมของคนคุม ตาม state ตอนนี้ (cmd ส่งไป POST /api/cmd)
 * start = ปุ่มเดียวกับ joystick: calibrate ใหม่ / เริ่มเล่น / เกม 1 สลับไฟ
 * touchOk = sensor แตะเส้นชัยใช้ได้ไหม (ถ้าไม่ได้ มีปุ่ม FINISH ให้กดแทน) */
export function controlsFor({ state, mode, touchOk }) {
  const abort = { cmd: "abort", label: "ABORT", kind: "" };
  const finish = touchOk ? [] : [{ cmd: "touch", label: "FINISH ⚑", kind: "" }];
  switch (state) {
    case "CALIBRATE":
    case "COUNTDOWN":
      return [abort];
    case "CALIBRATE_FAILED":
      return [{ cmd: "start", label: "CALIBRATE AGAIN", kind: "primary", key: "space" }, abort];
    case "READY":
      return [{ cmd: "start", label: "START ▶", kind: "primary", key: "space" }, abort];
    case "GREEN_LIGHT":
      return [{ cmd: "start", label: "RED LIGHT", kind: "red", key: "space" }, ...finish, abort];
    case "TRANSITION":
      return [{ cmd: "start", label: "TURNING RED…", kind: "red", disabled: true }, ...finish, abort];
    case "RED_LIGHT":
      return [{ cmd: "start", label: "GREEN LIGHT", kind: "green", key: "space" }, ...finish, abort];
    case "SNIPER":  // sniper ไม่มีการแตะเส้นชัย: รอดจนหมดเวลา = runner ชนะ
      return [{ cmd: "fire", label: "FIRE ✕", kind: "red", key: "space" }, abort];
    case "DANCE":  // เต้นจนครบทุกท่า (ไม่มีปุ่มระหว่างเล่น)
      return [abort];
    default:
      return [];
  }
}

export function partName(part) {
  return typeof part === "string" ? part.replaceAll("_", " ") : null;
}

/** ข้อความสาเหตุแพ้/ชนะ (ใช้ในตารางประวัติและหน้าผล) */
export function causeText(round) {
  const { result, reason } = round;
  if (result === "ABORTED") {
    return reason === "camera_lost" ? "Round cancelled · camera lost the player"
      : "Round cancelled · a device went offline";
  }
  if (round.mode === "dance") {
    if (!isNumber(round.score)) return "Dance complete";
    const { hit, poses } = danceStats(round);
    return `Score ${round.score.toLocaleString("en-US")} · ${hit ?? 0}/${poses ?? 0} poses${round.grade ? ` · grade ${round.grade}` : ""}`;
  }
  if (round.mode === "sniper") {
    const sniper = round.sniper ? ` ${round.sniper}` : "";
    if (result === "WIN") {
      const hits = round.hits ?? 0;
      const how = reason === "touch" ? "Runner touched the finish" : "Runner survived";
      return `${how} · ${hits === 0 ? "no hits" : hits === 1 ? "1 hit taken" : `${hits} hits taken`}`;
    }
    if (reason === "hits") return `Sniper${sniper} hit the runner ${round.hits ?? SNIPER_LIVES} times`;
    if (reason === "timeout") return "Time out · the runner did not reach the finish";
  }
  if (result === "WIN") return `Touched finish during ${(round.finish_state || "GREEN_LIGHT").replace("_LIGHT", "")}`;
  switch (reason) {
    case "camera": {
      const part = partName(round.caught_part);
      if (!part) return "Moved on RED · seen by the camera";
      const when = isNumber(round.caught_red_s) ? ` · ${round.caught_red_s} s into red` : "";
      return `Moved on RED · ${part} (camera)${when}`;
    }
    case "imu": return "Moved on RED · wrist IMU over threshold";
    case "both": return "Moved on RED · camera and wrist IMU";
    case "timeout": return "Time out before reaching the finish";
    case "finish_during_red": return "Touched the finish sensor during RED LIGHT";
    default: return reason ? `Game over · ${reason}` : "Game over";
  }
}

/** ระยะถึงเส้นชัยตอนนี้ (cm): ระยะจากกล้องของรอบนี้ก่อน (calibrate = เส้นเริ่ม แล้วอัปเดตตอนไฟแดง)
 * ยังไม่มีค่อยใช้ ultrasonic */
export function liveDistanceCm(camera, ultrasonic, roundId) {
  if (isNumber(camera?.distance_cm) && (!roundId || !camera.round_id || camera.round_id === roundId)) return camera.distance_cm;
  return isNumber(ultrasonic?.distance_cm) ? ultrasonic.distance_cm : null;
}

/** ระยะถึงเส้นชัย (cm) -> ระยะที่เดินมาแล้ว */
export function progress(distanceCm, trackCm) {
  if (!isNumber(distanceCm) || !isNumber(trackCm) || trackCm <= 0) return null;
  const covered = Math.min(trackCm, Math.max(0, trackCm - distanceCm));
  return { covered_m: Math.round(covered / 10) / 10, total_m: Math.round(trackCm / 10) / 10, ratio: covered / trackCm };
}

/** ชีพจรจาก rlgl/wrist/heartrate: bpm (ESP ยืนยันแล้ว) ก่อน ไม่มีค่อยใช้ bpm_est (ค่าประมาณจากคลื่น)
 * คืน { bpm (ปัดเป็นจำนวนเต็ม), estimated } หรือ null ถ้าไม่มีค่าในช่วง 45-180 (ช่วงเดียวกับ backend) */
export function heartReading(payload) {
  for (const [key, estimated] of [["bpm", false], ["bpm_est", true]]) {
    const value = payload?.[key];
    if (isNumber(value) && value >= 45 && value <= 180) return { bpm: Math.round(value), estimated };
  }
  return null;
}

export function bpmFresh(lastAtMs, nowMs) {
  return isNumber(lastAtMs) && nowMs - lastAtMs <= BPM_STALE_MS;
}

/** บันทึกข้อความระหว่างรอบ เพื่อวาด timeline หลังจบรอบ (เวลาเป็นวินาทีนับจาก state เล่นแรก) */
export class Recorder {
  constructor() {
    this.reset(null);
  }

  reset(roundId) {
    this.roundId = roundId;
    this.mode = "rlgl";
    this.startMs = null;
    this.changes = []; // [{state, ms}]
    this.endMs = null;
    this.samples = { bpm: [], distance: [], motion: [], gyro: [] };
    this.cameraDistance = false;  // รอบนี้มีระยะจากกล้องแล้ว: ไม่ใช้ ultrasonic
    this.hitsSeen = [];
    this.lastHits = 0;
    this.bpmRest = null;
    this.bpmEstimated = false;
    this.result = null;
    this.lastState = null;
  }

  message(topic, payload, nowMs) {
    if (topic === STATE) return this.onState(payload, nowMs);
    if (topic === RESULT) {
      if (payload.round_id === this.roundId && !this.result) {
        this.result = payload;
        this.endMs = this.endMs ?? nowMs;
      }
      return;
    }
    const playing = PLAYING.includes(this.lastState) && this.startMs !== null && !this.result;
    const heart = topic === HEART ? heartReading(payload) : null;
    if (heart) {
      if (this.lastState === "CALIBRATE") this.bpmRest = heart.bpm;
      if (playing) {
        this.samples.bpm.push({ t: this.at(nowMs), v: heart.bpm });
        this.bpmEstimated ||= heart.estimated;
      }
    } else if (topic === IMU && playing && isNumber(payload.gyro_rms)) {
      this.samples.gyro.push({ t: this.at(nowMs), v: payload.gyro_rms });
    } else if (topic === CAMERA_DISTANCE && isNumber(payload.distance_cm) && this.startMs !== null && !this.result
               && (!payload.round_id || payload.round_id === this.roundId)) {
      if (!this.cameraDistance) this.samples.distance = [];
      this.cameraDistance = true;
      this.samples.distance.push({ t: this.at(nowMs), cm: payload.distance_cm });
    } else if (topic === DISTANCE && playing && !this.cameraDistance && isNumber(payload.distance_cm)) {
      this.samples.distance.push({ t: this.at(nowMs), cm: payload.distance_cm });
    } else if (topic === VISION && playing && this.lastState === "RED_LIGHT") {
      // การขยับเทียบเกณฑ์: contract = score_ratio, pi_client.py เดิม = score, pi_client.py 28 พ.ย. = motion_score
      const ratio = [payload.score_ratio, payload.score, payload.motion_score].find(isNumber);
      if (isNumber(ratio)) this.samples.motion.push({ t: this.at(nowMs), v: ratio });
    }
  }

  onState(payload, nowMs) {
    if (payload.round_id && payload.round_id !== this.roundId) this.reset(payload.round_id);
    if (payload.mode) this.mode = payload.mode;
    const state = payload.state;
    if (PLAYING.includes(state) && !this.result) {
      if (this.startMs === null) this.startMs = nowMs;
      if (state !== this.lastState) this.changes.push({ state, ms: nowMs });
      if (isNumber(payload.hits) && payload.hits > this.lastHits) {
        this.hitsSeen.push({ t: this.at(nowMs), lives: payload.lives });
      }
    } else if (!PLAYING.includes(state) && PLAYING.includes(this.lastState) && this.endMs === null) {
      this.endMs = nowMs;
    }
    if (isNumber(payload.hits)) this.lastHits = payload.hits;
    this.lastState = state;
  }

  at(ms) {
    return Math.round((ms - this.startMs) / 100) / 10;
  }

  timeline() {
    const segments = this.changes.map((change, i) => {
      const next = this.changes[i + 1];
      const toMs = next ? next.ms : this.endMs;
      return { state: change.state, from: this.at(change.ms), to: toMs === null ? null : this.at(toMs) };
    });
    return {
      round_id: this.roundId,
      mode: this.mode,
      segments,
      end: this.startMs !== null && this.endMs !== null ? this.at(this.endMs) : null,
      bpm: [...this.samples.bpm],
      distance: [...this.samples.distance],
      motion: [...this.samples.motion],
      gyro: [...this.samples.gyro],
      hits: [...this.hitsSeen],
      bpm_rest: this.bpmRest,
      bpm_estimated: this.bpmEstimated,
      result: this.result,
    };
  }
}

/** ระยะตอนหยุดในช่วงไฟแดง: ค่าแรกที่วัดได้ในช่วงนั้น ถ้าไม่มีใช้ค่าล่าสุดก่อนไฟแดง */
function distanceDuring(timeline, from, to) {
  let before = null;
  for (const sample of timeline.distance) {
    if (sample.t >= from && sample.t <= to) return sample.cm;
    if (sample.t < from) before = sample.cm;
  }
  return before;
}

/** รายการ "what happened" สำหรับหน้าผล */
export function whatHappened(timeline, trackCm) {
  if (!timeline.segments.length) return [];
  const rows = [{ t: 0, kind: "start", title: "Start", detail: timeline.mode === "sniper" ? "Run for the button" : "Walk on GREEN" }];
  const result = timeline.result;
  const caughtOnRed = result && result.result === "GAME_OVER" && ["camera", "imu", "both"].includes(result.reason);
  const reds = timeline.segments.filter((s) => s.state === "RED_LIGHT");
  reds.forEach((red, index) => {
    const isLast = index === reds.length - 1;
    const to = red.to ?? Infinity;
    const scores = timeline.motion.filter((m) => m.t >= red.from && m.t <= to).map((m) => m.v);
    const peak = scores.length ? Math.max(...scores) : null;
    const where = progress(distanceDuring(timeline, red.from, to), trackCm);
    const atText = where ? ` at ${where.covered_m.toFixed(1)} m` : "";
    if (isLast && caughtOnRed) {
      rows.push({ t: red.from, kind: "bad", title: `Red light ${index + 1} - moved`,
        detail: peak !== null ? `Peak motion ${peak.toFixed(2)}${atText}` : `Caught${atText}` });
    } else if (peak !== null && peak >= CLOSE_CALL) {
      rows.push({ t: red.from, kind: "close", title: `Red light ${index + 1} - close call`,
        detail: `Max motion ${peak.toFixed(2)}${atText}` });
    } else {
      rows.push({ t: red.from, kind: "ok", title: `Red light ${index + 1} - survived`,
        detail: where ? `Froze at ${where.covered_m.toFixed(1)} m` : "Froze" });
    }
  });
  timeline.hits.forEach((hit, index) => {
    const lives = hit.lives;
    rows.push({ t: hit.t, kind: "bad", title: `Hit ${index + 1} - ${lives} ${lives === 1 ? "life" : "lives"} left`,
      detail: "Locked on and shot by the sniper" });
  });
  if (result && timeline.end !== null) {
    const sniper = timeline.mode === "sniper";
    if (result.result === "WIN") {
      rows.push({ t: timeline.end, kind: "ok", title: sniper ? "Runner survived" : "Touched the finish",
        detail: causeText({ ...result, mode: timeline.mode }) });
    } else if (result.result === "GAME_OVER") {
      const title = caughtOnRed ? "Caught" : result.reason === "timeout" ? "Time out" : "Game over";
      rows.push({ t: timeline.end, kind: "bad", title,
        detail: causeText({ ...result, mode: timeline.mode, caught_red_s: undefined }) });
    }
  }
  return rows.sort((a, b) => a.t - b.t);
}

// ---------------------------------------------------------------- sniper (สองคน)

const lifeWord = (n) => `${n} ${n === 1 ? "life" : "lives"}`;

/** ตัวเลขการยิงของรอบ: จาก shot_log ถ้ามี ไม่มีก็ใช้ยอดรวมที่ game engine ส่งมา */
export function shotStats(round) {
  const log = Array.isArray(round.shot_log) ? round.shot_log : [];
  const shots = log.length ? log.length : isNumber(round.shots) ? round.shots : null;
  const hits = log.length ? log.filter((s) => s.hit).length : isNumber(round.hits) ? round.hits : null;
  const misses = shots !== null && hits !== null ? shots - hits : isNumber(round.misses) ? round.misses : null;
  const accuracy = shots ? hits / shots : null;
  return { shots, hits, misses, accuracy };
}

export function percent(ratio) {
  return isNumber(ratio) ? `${Math.round(ratio * 100)}%` : "--";
}

/** ผลการดวล: ใครชนะ ข้อความเหตุผล และบรรทัดสถานะของแต่ละคน (ชื่อว่าง = ไม่ได้ใส่ชื่อ) */
export function duelOutcome(round) {
  const runner = round.player || "RUNNER";
  const sniper = round.sniper || "SNIPER";
  const winner = round.result === "WIN" ? "runner" : "sniper";
  const limit = isNumber(round.limit_s) ? round.limit_s : SNIPER_LIMIT_S;
  const lives = isNumber(round.lives_left) ? round.lives_left : null;
  const { hits } = shotStats(round);
  const time = clock(round.duration_s);
  if (winner === "runner") {
    // รอบเก่า (reason touch) runner ชนะด้วยการแตะเส้นชัย, ตอนนี้ runner ชนะเมื่อรอดจนหมดเวลา
    const touched = round.reason === "touch";
    return {
      winner, runner, sniper,
      reason: touched
        ? `${runner} touched the finish at ${time}${lives !== null ? ` with ${lifeWord(lives)} left` : ""}`
        : `${runner} survived ${Math.round(limit)} s${lives !== null ? ` with ${lifeWord(lives)} left` : ""}`,
      runnerStatus: touched ? `ESCAPED at ${time}` : `SURVIVED${lives !== null ? ` · ${lifeWord(lives)} left` : ""}`,
      sniperStatus: `Only ${hits ?? 0} / ${SNIPER_LIVES} hits`,
    };
  }
  if (round.reason === "timeout") {
    return {
      winner, runner, sniper,
      reason: `Time's up · ${runner} did not reach the finish in ${Math.round(limit)} s`,
      runnerStatus: `OUT OF TIME${lives !== null ? ` · ${lifeWord(lives)} left` : ""}`,
      sniperStatus: `Held the runner off for ${Math.round(limit)} s`,
    };
  }
  return {
    winner, runner, sniper,
    reason: `${sniper} hit ${runner} ${hits ?? SNIPER_LIVES} / ${SNIPER_LIVES} times · K.O. at ${time}`,
    runnerStatus: `ELIMINATED · 0 / ${SNIPER_LIVES} lives`,
    sniperStatus: `${hits ?? SNIPER_LIVES} hits in ${time}`,
  };
}

const LABEL_GAP_PCT = 7; // ป้าย "#n เวลา" ที่อยู่ใกล้กันกว่านี้จะซ้อนกัน: ซ่อนป้ายของนัดหลัง (จุดยังอยู่)

/** จุดบนแถบเวลาของแต่ละนัด (pct = ตำแหน่งเป็น % ของแถบ) และขอบเขตของแถบ
 * แถบยาวถึงเวลาจบปัดขึ้นเป็นหลักสิบ (ไม่เกินเวลาเต็มของรอบ) รอบที่จบเร็วจะไม่เบียดอยู่ซ้ายสุด */
export function shotMarks(round) {
  const end = isNumber(round.duration_s) ? round.duration_s : null;
  const limit = isNumber(round.limit_s) ? round.limit_s : SNIPER_LIMIT_S;
  const log = Array.isArray(round.shot_log) ? round.shot_log : [];
  const last = Math.max(end ?? 0, ...log.map((s) => s.t), 0);
  const span = end === null && !log.length ? limit : Math.min(Math.max(limit, last), Math.max(10, Math.ceil((last + 2) / 10) * 10));
  const pct = (t) => Math.round((Math.min(span, Math.max(0, t)) / span) * 1000) / 10;
  const step = span <= 20 ? 2 : span <= 40 ? 5 : 10;
  let labelled = -Infinity;
  const shots = log.map((s, i) => {
    const at = pct(s.t);
    const label = at - labelled >= LABEL_GAP_PCT;
    if (label) labelled = at;
    return { n: s.n ?? i + 1, t: s.t, hit: !!s.hit, lock_s: s.lock_s ?? null, pct: at, label };
  });
  return {
    span,
    end: end === null ? null : { t: end, pct: pct(end) },
    shots,
    ticks: Array.from({ length: Math.floor(span / step) + 1 }, (_, i) => ({ t: i * step, pct: pct(i * step) })),
  };
}

/** คลิปจาก Pi = ทั้งรอบ + CLIP_POST_S วินาทีหลังจบ: เวลาในคลิป = เวลาในรอบ + offset */
export function clipOffset(videoDuration, roundDuration, post = CLIP_POST_S) {
  if (!isNumber(videoDuration) || !isNumber(roundDuration)) return 0;
  return Math.max(0, videoDuration - post - roundDuration);
}

/** นัดก่อนหน้า (dir -1) หรือถัดไป (dir 1) จากเวลา t (วินาทีในรอบ) */
export function nearShot(shots, t, dir) {
  const eps = 0.25;
  if (dir > 0) return shots.find((s) => s.t > t + eps) ?? null;
  return [...shots].reverse().find((s) => s.t < t - eps) ?? null;
}

// ---------------------------------------------------------------- แคลอรีจาก IMU ข้อมือ
// สูตรเดียวกับ backend/calories.py (ค่าคงที่ต้องตรงกัน): ความเร่ง (mg) → MET ตามจุดตัดของ accelerometer ที่ข้อมือ
// + gyro เพิ่มได้ถึง 1.5 MET, kcal = MET × น้ำหนัก × เวลา, ทุกข้อความ IMU = 0.05 วินาที
export const IMU_SAMPLE_S = 0.05;
const ACC_MET_POINTS = [[0, 1.3], [45, 1.3], [100, 3.0], [430, 6.0], [1000, 9.0]];
const GYRO_FULL_DPS = 300;
const GYRO_BONUS_MET = 1.5;

export function metFromImu(accRmsG, gyroRmsDps) {
  const mg = isNumber(accRmsG) ? Math.max(0, accRmsG * 1000) : 0;
  let met = ACC_MET_POINTS[ACC_MET_POINTS.length - 1][1];
  for (let i = 0; i < ACC_MET_POINTS.length - 1; i++) {
    const [x0, y0] = ACC_MET_POINTS[i];
    const [x1, y1] = ACC_MET_POINTS[i + 1];
    if (mg <= x1) { met = y0 + ((y1 - y0) * (mg - x0)) / (x1 - x0); break; }
  }
  const gyro = isNumber(gyroRmsDps) ? Math.max(0, gyroRmsDps) : 0;
  return met + GYRO_BONUS_MET * Math.min(1, gyro / GYRO_FULL_DPS);
}

export function kcalPerSample(accRmsG, gyroRmsDps, weightKg = 60) {
  return (metFromImu(accRmsG, gyroRmsDps) * weightKg * IMU_SAMPLE_S) / 3600;
}

// ---------------------------------------------------------------- JUST DANCE
export const DANCE_PART_LABEL = { lh: "L HAND", rh: "R HAND", lf: "L FOOT", rf: "R FOOT", lk: "L KNEE", rk: "R KNEE", w: "WAIST", hd: "HEAD" };

/** ท่าจาก game engine "lh:-0.75:-1.00,rh:..." → [{part, dx, dy}] (dx บวก = ขวาของผู้เล่น หน่วย = ความยาวลำตัว) */
export function parsePose(text) {
  if (typeof text !== "string" || !text) return [];
  return text.split(",").map((item) => item.split(":")).filter((b) => b.length === 3 && DANCE_PART_LABEL[b[0]])
    .map(([part, dx, dy]) => ({ part, dx: Number(dx), dy: Number(dy) }))
    .filter((t) => Number.isFinite(t.dx) && Number.isFinite(t.dy));
}

/** เป้าจาก Pi "lh:x:y:r,..." → [{part, x, y, r}] (0-1 บนภาพที่กลับซ้าย-ขวาแล้ว, r เทียบความกว้างภาพ) */
export function parseTargets(text) {
  if (typeof text !== "string" || !text) return [];
  return text.split(",").map((item) => item.split(":")).filter((b) => b.length === 4 && DANCE_PART_LABEL[b[0]])
    .map(([part, x, y, r]) => ({ part, x: Number(x), y: Number(y), r: Number(r) }))
    .filter((t) => [t.x, t.y, t.r].every(Number.isFinite));
}

/** "lh,rf" → ["lh", "rf"] */
export function partsOf(text) {
  return typeof text === "string" ? text.split(",").map((p) => p.trim()).filter((p) => DANCE_PART_LABEL[p]) : [];
}

/** ท่าลาก (slider) จาก game engine "rh=1.20:-0.90;1.35:-0.30" → {part, pts: [{dx, dy}]} หรือ null */
export function parseDragPose(text) {
  if (typeof text !== "string") return null;
  const item = text.split(",").find((i) => i.includes("="));
  if (!item) return null;
  const [part, path] = item.split("=");
  const pts = path.split(";").map((p) => p.split(":").map(Number)).filter((p) => p.length === 2 && p.every(Number.isFinite))
    .map(([dx, dy]) => ({ dx, dy }));
  return DANCE_PART_LABEL[part] && pts.length >= 2 ? { part, pts } : null;
}

/** เส้นทาง slider จาก Pi "rh;0.055;x:y;x:y" → {part, r, pts: [{x, y}]} (0-1 บนภาพที่กลับแล้ว) หรือ null */
export function parseDragTargets(text) {
  if (typeof text !== "string" || !text) return null;
  const [part, r, ...rest] = text.split(";");
  const pts = rest.map((p) => p.split(":").map(Number)).filter((p) => p.length === 2 && p.every(Number.isFinite))
    .map(([x, y]) => ({ x, y }));
  return DANCE_PART_LABEL[part] && Number.isFinite(Number(r)) && pts.length >= 2 ? { part, r: Number(r), pts } : null;
}

/** จุดบนเส้นหลายท่อนที่ระยะ p (0-1) ของความยาวทั้งเส้น (สูตรเดียวกับ Pi) */
export function pointAt(pts, p) {
  const seg = pts.slice(1).map((b, i) => Math.hypot(b.x - pts[i].x, b.y - pts[i].y));
  const total = seg.reduce((a, b) => a + b, 0);
  if (!total) return { ...pts[0] };
  let left = Math.min(1, Math.max(0, p)) * total;
  for (let i = 0; i < seg.length; i++) {
    if (left <= seg[i] && seg[i] > 0) {
      const k = left / seg[i];
      return { x: pts[i].x + (pts[i + 1].x - pts[i].x) * k, y: pts[i].y + (pts[i + 1].y - pts[i].y) * k };
    }
    left -= seg[i];
  }
  return { ...pts[pts.length - 1] };
}

/** ความคืบหน้าของลูกบอล slider: < 0 = ยังอยู่ช่วงวงเริ่มโผล่, 0-1 = กำลังวิ่ง, > 1 = ถึงปลายเส้นแล้ว */
export function dragProgress(state, receivedMs, nowMs) {
  if (!state || !isNumber(state.pose_window_s) || !isNumber(state.pose_left_s)) return -1;
  const lead = isNumber(state.drag_lead_s) ? state.drag_lead_s : 0.8;
  const slide = isNumber(state.drag_slide_s) && state.drag_slide_s > 0 ? state.drag_slide_s : 2;
  const passed = state.phase === "pose" ? (nowMs - receivedMs) / 1000 : 0;
  const elapsed = state.pose_window_s - state.pose_left_s + passed;
  return state.phase === "pose" ? (elapsed - lead) / slide : 2;
}

/** ตำแหน่งจุดบนการ์ด NEXT (กว้าง w สูง h): กึ่งกลางไหล่อยู่ที่ (w/2, 0.3h) ความยาวลำตัว = 0.22h */
export function miniPose(text, w = 108, h = 72) {
  const unit = h * 0.22;
  const at = (dx, dy) => ({
    x: Math.round(Math.min(w - 6, Math.max(6, w / 2 + dx * unit))),
    y: Math.round(Math.min(h - 6, Math.max(6, h * 0.3 + dy * unit))),
  });
  return parsePose(text).map((t) => ({ part: t.part, ...at(t.dx, t.dy) }));
}

/** เส้น slider บนการ์ด NEXT (พิกัดเดียวกับ miniPose) หรือ null */
export function miniDrag(text, w = 108, h = 72) {
  const drag = parseDragPose(text);
  if (!drag) return null;
  const unit = h * 0.22;
  return { part: drag.part, pts: drag.pts.map((p) => ({
    x: Math.round(Math.min(w - 6, Math.max(6, w / 2 + p.dx * unit))),
    y: Math.round(Math.min(h - 6, Math.max(6, h * 0.3 + p.dy * unit))),
  })) };
}

/** ตัวเลขของรอบ dance: ท่าที่ผ่าน ความแม่น และจำนวนแต่ละผล จาก pose_log ถ้ามี ไม่มีใช้ยอดรวม */
export function danceStats(round) {
  const log = Array.isArray(round.pose_log) ? round.pose_log : [];
  const count = (r) => log.filter((p) => p.result === r).length;
  const perfect = log.length ? count("perfect") : isNumber(round.perfect) ? round.perfect : null;
  const good = log.length ? count("good") : isNumber(round.good) ? round.good : null;
  const miss = log.length ? count("miss") : isNumber(round.misses) ? round.misses : isNumber(round.miss) ? round.miss : null;
  const poses = log.length ? log.length : isNumber(round.poses) ? round.poses : [perfect, good, miss].every(isNumber) ? perfect + good + miss : null;
  const hit = isNumber(perfect) && isNumber(good) ? perfect + good : null;
  const times = log.filter((p) => isNumber(p.time_s)).map((p) => p.time_s);
  return { perfect, good, miss, poses, hit, accuracy: poses ? hit / poses : null,
    avg_time_s: times.length ? Math.round((times.reduce((a, b) => a + b, 0) / times.length) * 100) / 100 : null };
}

/** จุดบนแถบเวลาของแต่ละท่า (เหมือน shotMarks) */
export function poseMarks(round) {
  const end = isNumber(round.duration_s) ? round.duration_s : null;
  const log = Array.isArray(round.pose_log) ? round.pose_log : [];
  const limit = isNumber(round.limit_s) ? round.limit_s : DANCE_POSES * (DANCE_POSE_S + 0.8);
  const last = Math.max(end ?? 0, ...log.map((p) => p.t), 0);
  const span = end === null && !log.length ? limit : Math.max(10, Math.ceil((last + 1) / 10) * 10);
  const pct = (t) => Math.round((Math.min(span, Math.max(0, t)) / span) * 1000) / 10;
  const step = span <= 20 ? 2 : span <= 40 ? 5 : 10;
  return {
    span,
    end: end === null ? null : { t: end, pct: pct(end) },
    // t0 = ตอนเริ่มท่า (ใช้กระโดดในวิดีโอ): ตัดสิน t ลบเวลาที่ใช้แตะ (miss = ทั้งท่า)
    poses: log.map((p, i) => ({ ...p, n: p.n ?? i + 1, pct: pct(p.t),
      t0: Math.max(0, Math.round((p.t - (isNumber(p.time_s) ? p.time_s : DANCE_POSE_S)) * 10) / 10) })),
    ticks: Array.from({ length: Math.floor(span / step) + 1 }, (_, i) => ({ t: i * step, pct: pct(i * step) })),
  };
}

/** เวลาที่เหลือของท่า: pose_left_s ตอนได้ข้อความ ลบเวลาที่ผ่านไปตั้งแต่นั้น */
export function poseLeft(state, receivedMs, nowMs) {
  if (!state || state.phase !== "pose" || !isNumber(state.pose_left_s)) return 0;
  return Math.max(0, state.pose_left_s - (nowMs - receivedMs) / 1000);
}

/** joystick เลื่อนเลือกปุ่ม: จาก from (กรอบปุ่มที่เลือกอยู่) ไปปุ่มที่ใกล้ที่สุดในทิศ dir
 * rects = กรอบของปุ่มทั้งหมด {left, top, width, height} คืน index ใน rects หรือ -1 ถ้าทิศนั้นไม่มีปุ่ม
 * คะแนน = ระยะตามทิศ + ระยะเยื้องข้าง × 2 (ชอบปุ่มที่อยู่ตรงแนวมากกว่าปุ่มที่ใกล้แต่เยื้อง) */
export function pickNext(from, rects, dir) {
  const mid = (r) => ({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
  const c = mid(from);
  let best = -1, bestScore = Infinity;
  rects.forEach((r, i) => {
    const p = mid(r);
    const dx = p.x - c.x, dy = p.y - c.y;
    const along = { left: -dx, right: dx, up: -dy, down: dy }[dir];
    if (!(along > 4)) return;
    const across = dir === "left" || dir === "right" ? Math.abs(dy) : Math.abs(dx);
    const score = along + across * 2;
    if (score < bestScore) { best = i; bestScore = score; }
  });
  return best;
}
