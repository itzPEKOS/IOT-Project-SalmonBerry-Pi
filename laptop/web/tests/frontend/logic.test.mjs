// เทสต์ส่วนคำนวณของหน้าเว็บ (ไม่ต้องใช้ browser)
// รันจากโฟลเดอร์ laptop/web:  node --test tests/frontend/
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  clock, countdown, screenFor, causeText, partName, progress, bpmFresh, Recorder, whatHappened, roundLabel, liveDistanceCm, pickNext,
  countdownPhase, roundLimit, controlsFor, duelOutcome, shotStats, shotMarks, clipOffset, nearShot, percent,
  SNIPER_LIMIT_S, heartReading,
} from "../../frontend/js/logic.js";

test("clock shows minutes, seconds and tenths", () => {
  assert.equal(clock(17.94), "00:17.9");
  assert.equal(clock(61.25), "01:01.3");
  assert.equal(clock(0), "00:00.0");
  assert.equal(clock(null), "--:--.-");
  assert.equal(clock(59.97), "01:00.0"); // ปัดแล้วต้องไม่เป็น 00:60.0
});

test("countdown shows whole seconds and never goes below zero", () => {
  assert.equal(countdown(42), "00:42");
  assert.equal(countdown(60), "01:00");
  assert.equal(countdown(-3), "00:00");
  assert.equal(countdown(undefined), "--:--");
});

test("round label pads the number", () => {
  assert.equal(roundLabel(7), "#07");
  assert.equal(roundLabel(124), "#124");
  assert.equal(roundLabel(null), "#--");
});

test("operator buttons follow the game state", () => {
  const ops = (state, extra = {}) => controlsFor({ state, mode: "rlgl", touchOk: true, ...extra }).map((b) => b.cmd + (b.disabled ? "-" : ""));
  assert.deepEqual(ops("IDLE"), []);
  assert.deepEqual(ops("CALIBRATE"), ["abort"]);
  assert.deepEqual(ops("CALIBRATE_FAILED"), ["start", "abort"]);
  assert.deepEqual(ops("READY"), ["start", "abort"]);
  assert.deepEqual(ops("COUNTDOWN"), ["abort"]);
  assert.deepEqual(ops("GREEN_LIGHT"), ["start", "abort"]);
  assert.deepEqual(ops("TRANSITION"), ["start-", "abort"]);
  assert.deepEqual(ops("RED_LIGHT"), ["start", "abort"]);
  assert.deepEqual(ops("SNIPER", { mode: "sniper" }), ["fire", "abort"]);
  assert.deepEqual(ops("WIN"), []);
});

test("the main button says what pressing it will do", () => {
  const main = (state) => controlsFor({ state, mode: "rlgl", touchOk: true })[0];
  assert.equal(main("READY").label, "START ▶");
  assert.equal(main("CALIBRATE_FAILED").label, "CALIBRATE AGAIN");
  assert.equal(main("GREEN_LIGHT").label, "RED LIGHT");
  assert.equal(main("RED_LIGHT").label, "GREEN LIGHT");
  assert.equal(main("GREEN_LIGHT").key, "space");
});

test("a finish button appears only when the touch sensor is not working", () => {
  const cmds = (touchOk) => controlsFor({ state: "GREEN_LIGHT", mode: "rlgl", touchOk }).map((b) => b.cmd);
  assert.deepEqual(cmds(true), ["start", "abort"]);
  assert.deepEqual(cmds(false), ["start", "touch", "abort"]);
  // sniper ไม่มีการแตะเส้นชัย จึงไม่มีปุ่ม FINISH แม้ sensor ใช้ไม่ได้
  assert.deepEqual(controlsFor({ state: "SNIPER", mode: "sniper", touchOk: false }).map((b) => b.cmd), ["fire", "abort"]);
});

test("calibrate, a failed check and ready all show the calibrate screen", () => {
  const base = { connected: true, roundId: "r1", dismissedRound: null };
  for (const state of ["CALIBRATE", "CALIBRATE_FAILED", "READY"]) {
    assert.equal(screenFor({ ...base, state }), "calibrate", state);
  }
});

test("the countdown shows on the game screen of the chosen mode", () => {
  const base = { connected: true, roundId: "r1", dismissedRound: null, state: "COUNTDOWN" };
  assert.equal(screenFor({ ...base, mode: "rlgl" }), "play");
  assert.equal(screenFor({ ...base, mode: "sniper" }), "sniper");
  assert.equal(screenFor(base), "play");
});

test("countdown phases: intro animation, then 3-2-1, then GO", () => {
  // ได้ state COUNTDOWN ตอน 10_000 ms: เหลือ 5 วิ = intro 2 + นับ 3
  const msg = { state: "COUNTDOWN", starts_in_s: 5, intro_s: 2, count_s: 3 };
  assert.deepEqual(countdownPhase(msg, 10_000, 10_000), { phase: "intro", progress: 0 });
  assert.deepEqual(countdownPhase(msg, 10_000, 11_000), { phase: "intro", progress: 0.5 });
  assert.deepEqual(countdownPhase(msg, 10_000, 12_100), { phase: "count", number: 3 });
  assert.deepEqual(countdownPhase(msg, 10_000, 13_500), { phase: "count", number: 2 });
  assert.deepEqual(countdownPhase(msg, 10_000, 14_999), { phase: "count", number: 1 });
  assert.deepEqual(countdownPhase(msg, 10_000, 15_200), { phase: "go" });
  // ข้อความที่ส่งซ้ำทุกวินาทีมี starts_in_s ใหม่: ผลต้องตรงกัน
  assert.deepEqual(countdownPhase({ ...msg, starts_in_s: 2 }, 13_000, 13_500), { phase: "count", number: 2 });
});

test("the time bar uses the longest time left seen in the round", () => {
  assert.equal(roundLimit(null, 30), 30);
  assert.equal(roundLimit(30, 21), 30);
  assert.equal(roundLimit(30, 60), 60); // engine ตั้งเวลาเล่นยาวกว่า 30 วิ
  assert.equal(roundLimit(null, undefined), 30);
});

test("the recorder keeps the wrist gyro for the whole round and the camera score on red only", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "COUNTDOWN" }],
    [500, "rlgl/wrist/imu", { gyro_rms: 99 }],  // ก่อนเริ่มเล่น: ไม่เก็บ
    [1000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [1500, "rlgl/wrist/imu", { gyro_rms: 62.5, acc_peak: 0.4 }],
    [1600, "rlgl/gateway/vision", { score: 3.0 }],  // ไฟเขียว: กล้องไม่เก็บ
    [4000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [4500, "rlgl/wrist/imu", { gyro_rms: 3.1 }],
    [4600, "rlgl/gateway/vision", { score: 0.4 }],
    [5000, "rlgl/game/result", { round_id: "r1", result: "GAME_OVER", reason: "imu" }],
    [5100, "rlgl/wrist/imu", { gyro_rms: 40 }],  // หลังจบ: ไม่เก็บ
  ]);
  const t = rec.timeline();
  assert.deepEqual(t.gyro, [{ t: 0.5, v: 62.5 }, { t: 3.5, v: 3.1 }]);
  assert.deepEqual(t.motion, [{ t: 3.6, v: 0.4 }]);
});

test("the screen follows the game state", () => {
  const base = { connected: true, roundId: "r1", dismissedRound: null };
  assert.equal(screenFor({ ...base, state: undefined }), "setup");
  assert.equal(screenFor({ ...base, state: "IDLE" }), "setup");
  assert.equal(screenFor({ ...base, state: "CALIBRATE" }), "calibrate");
  for (const state of ["GREEN_LIGHT", "TRANSITION", "RED_LIGHT"]) {
    assert.equal(screenFor({ ...base, state }), "play", state);
  }
  assert.equal(screenFor({ ...base, state: "SNIPER" }), "sniper");
  assert.equal(screenFor({ ...base, state: "WIN" }), "result");
  assert.equal(screenFor({ ...base, state: "GAME_OVER" }), "result");
});

test("a dismissed result goes back to the name screen only for that round", () => {
  const base = { connected: true, state: "GAME_OVER", roundId: "r1" };
  assert.equal(screenFor({ ...base, dismissedRound: "r1" }), "setup");
  assert.equal(screenFor({ ...base, dismissedRound: "r0" }), "result");
});

test("a lost connection always wins over the last colour", () => {
  assert.equal(screenFor({ connected: false, state: "GREEN_LIGHT", roundId: "r1" }), "offline");
  assert.equal(screenFor({ connected: false, state: "RED_LIGHT", roundId: "r1" }), "offline");
});

test("body part names are readable", () => {
  assert.equal(partName("right_arm"), "right arm");
  assert.equal(partName("head"), "head");
  assert.equal(partName(null), null);
});

test("cause text explains every result", () => {
  assert.equal(causeText({ result: "WIN", reason: "touch", finish_state: "GREEN_LIGHT" }),
    "Touched finish during GREEN");
  assert.equal(causeText({ result: "WIN", reason: "touch", finish_state: "TRANSITION" }),
    "Touched finish during TRANSITION");
  assert.equal(causeText({ result: "GAME_OVER", reason: "camera", caught_part: "right_arm", caught_red_s: 3.8 }),
    "Moved on RED · right arm (camera) · 3.8 s into red");
  assert.equal(causeText({ result: "GAME_OVER", reason: "camera" }), "Moved on RED · seen by the camera");
  assert.equal(causeText({ result: "GAME_OVER", reason: "imu" }), "Moved on RED · wrist IMU over threshold");
  assert.equal(causeText({ result: "GAME_OVER", reason: "both" }), "Moved on RED · camera and wrist IMU");
  assert.equal(causeText({ result: "GAME_OVER", reason: "timeout" }), "Time out before reaching the finish");
  assert.equal(causeText({ result: "GAME_OVER", reason: "finish_during_red" }),
    "Touched the finish sensor during RED LIGHT");
  assert.equal(causeText({ result: "ABORTED", reason: "disconnect" }), "Round cancelled · a device went offline");
  assert.equal(causeText({ result: "ABORTED", reason: "camera_lost" }), "Round cancelled · camera lost the player");
});

test("cause text for sniper rounds", () => {
  assert.equal(causeText({ mode: "sniper", result: "WIN", reason: "touch", hits: 1 }),
    "Runner touched the finish · 1 hit taken");
  assert.equal(causeText({ mode: "sniper", result: "WIN", reason: "touch", hits: 0 }),
    "Runner touched the finish · no hits");
  assert.equal(causeText({ mode: "sniper", result: "GAME_OVER", reason: "hits", hits: 3 }),
    "Sniper hit the runner 3 times");
  assert.equal(causeText({ mode: "sniper", result: "GAME_OVER", reason: "hits", hits: 3, sniper: "SALMON" }),
    "Sniper SALMON hit the runner 3 times");
  assert.equal(causeText({ mode: "sniper", result: "GAME_OVER", reason: "timeout" }),
    "Time out · the runner did not reach the finish");
});

test("progress turns the ultrasonic distance into metres walked", () => {
  assert.deepEqual(progress(110, 300), { covered_m: 1.9, total_m: 3.0, ratio: 190 / 300 });
  assert.deepEqual(progress(400, 300), { covered_m: 0, total_m: 3.0, ratio: 0 });
  assert.deepEqual(progress(-5, 300), { covered_m: 3.0, total_m: 3.0, ratio: 1 });
  assert.equal(progress(undefined, 300), null);
});

test("heart rate is stale after 10 seconds", () => {
  assert.equal(bpmFresh(1000, 10_999), true);
  assert.equal(bpmFresh(1000, 11_001), false);
  assert.equal(bpmFresh(null, 5000), false);
});

// ---------- บันทึกรอบระหว่างเล่น (ใช้ทำ timeline หน้าผล) ----------

function feed(recorder, steps) {
  for (const [ms, topic, payload] of steps) recorder.message(topic, payload, ms);
}

const S = "rlgl/game/state";

test("the recorder builds light segments from the first playing state", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "CALIBRATE" }],
    [5000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [5500, S, { round_id: "r1", state: "GREEN_LIGHT" }], // ส่งซ้ำทุกวินาที ไม่ใช่ช่วงใหม่
    [8000, S, { round_id: "r1", state: "TRANSITION" }],
    [9000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [12000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [15000, S, { round_id: "r1", state: "WIN" }],
  ]);
  const t = rec.timeline();
  assert.equal(t.round_id, "r1");
  assert.deepEqual(t.segments, [
    { state: "GREEN_LIGHT", from: 0, to: 3 },
    { state: "TRANSITION", from: 3, to: 4 },
    { state: "RED_LIGHT", from: 4, to: 7 },
    { state: "GREEN_LIGHT", from: 7, to: 10 },
  ]);
  assert.equal(t.end, 10);
});

test("the recorder keeps samples with their time and drops the calibration ones", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "CALIBRATE" }],
    [1000, "rlgl/wrist/heartrate", { bpm: 76 }],
    [2000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [2500, "rlgl/wrist/heartrate", { bpm: 98 }],
    [3000, "rlgl/gateway/distance", { distance_cm: 250 }],
    [4000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [4500, "rlgl/gateway/vision", { score_ratio: 0.4, motion_score: 0.02 }],
    [4600, "rlgl/gateway/vision", { fps: 18 }], // ไม่มีคะแนน ไม่เก็บ
  ]);
  const t = rec.timeline();
  assert.deepEqual(t.bpm, [{ t: 0.5, v: 98 }]);
  assert.deepEqual(t.distance, [{ t: 1, cm: 250 }]);
  assert.deepEqual(t.motion, [{ t: 2.5, v: 0.4 }]);
  assert.equal(t.bpm_rest, 76);
});

test("a new round id starts a fresh recording", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [1000, "rlgl/wrist/heartrate", { bpm: 90 }],
    [5000, S, { round_id: "r2", state: "CALIBRATE" }],
  ]);
  const t = rec.timeline();
  assert.equal(t.round_id, "r2");
  assert.deepEqual(t.bpm, []);
  assert.deepEqual(t.segments, []);
});

test("what happened lists each red light and the ending", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [1000, "rlgl/gateway/distance", { distance_cm: 280 }],
    [3000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [3500, "rlgl/gateway/distance", { distance_cm: 210 }],
    [3600, "rlgl/gateway/vision", { score_ratio: 0.3 }],
    [6000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [8000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [8200, "rlgl/gateway/vision", { score_ratio: 0.82 }],
    [10000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [11000, "rlgl/gateway/distance", { distance_cm: 50 }],
    [12000, "rlgl/game/result", { round_id: "r1", result: "WIN", reason: "touch" }],
  ]);
  const rows = whatHappened(rec.timeline(), 300);
  assert.deepEqual(rows.map((r) => [r.t, r.kind, r.title]), [
    [0, "start", "Start"],
    [3, "ok", "Red light 1 - survived"],
    [8, "close", "Red light 2 - close call"],
    [12, "ok", "Touched the finish"],
  ]);
  assert.equal(rows[1].detail, "Froze at 0.9 m");
  assert.equal(rows[2].detail, "Max motion 0.82 at 0.9 m");
});

test("camera distance from the Pi wins over ultrasonic for its own round", () => {
  const cam = { round_id: "r2", distance_cm: 180, progress: 0.4 };
  assert.equal(liveDistanceCm(cam, { distance_cm: 30 }, "r2"), 180);
  assert.equal(liveDistanceCm(cam, { distance_cm: 30 }, "r3"), 30);   // กล้องของรอบเก่า
  assert.equal(liveDistanceCm(null, { distance_cm: 30 }, "r3"), 30);  // ยังไม่มีกล้อง = ultrasonic
  assert.equal(liveDistanceCm(null, null, "r3"), null);
});

test("once the camera measures the round, ultrasonic samples are dropped", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [1000, "rlgl/gateway/distance", { distance_cm: 280 }],
    [3000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [3500, "rlgl/gateway/progress", { round_id: "r1", distance_cm: 210, progress: 0.3 }],
    [4000, "rlgl/gateway/distance", { distance_cm: 20 }],
    [4200, "rlgl/gateway/progress", { round_id: "old", distance_cm: 5 }],
    [6000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [8000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [8300, "rlgl/gateway/progress", { round_id: "r1", distance_cm: 120, progress: 0.6 }],
  ]);
  assert.deepEqual(rec.timeline().distance, [{ t: 3.5, cm: 210 }, { t: 8.3, cm: 120 }]);
  const rows = whatHappened(rec.timeline(), 300);
  assert.equal(rows[1].detail, "Froze at 0.9 m");
  assert.equal(rows[2].detail, "Froze at 1.8 m");
});

test("the timeline also reads the Pi field name score", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [1000, "rlgl/gateway/vision", { event: "frame", score: 4.0 }],
    [3000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [3500, "rlgl/gateway/vision", { event: "frame", score: 0.57, raw: 0.02 }],
    [3600, "rlgl/gateway/vision", { event: "frame", score: null }],
    [6000, S, { round_id: "r1", state: "GREEN_LIGHT" }],
  ]);
  assert.deepEqual(rec.timeline().motion, [{ t: 3.5, v: 0.57 }]);
});

test("the timeline also reads motion_score from the new pi client", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "RED_LIGHT" }],
    [500, "rlgl/gateway/vision", { event: "frame", motion_score: 0.61, valid: 1 }],
  ]);
  assert.deepEqual(rec.timeline().motion, [{ t: 0.5, v: 0.61 }]);
});

test("what happened marks the red light where the player was caught", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "GREEN_LIGHT" }],
    [3000, S, { round_id: "r1", state: "RED_LIGHT" }],
    [4500, "rlgl/gateway/vision", { score_ratio: 2.4 }],
    [5000, "rlgl/game/result", { round_id: "r1", result: "GAME_OVER", reason: "camera", caught_part: "left_leg" }],
    [5100, S, { round_id: "r1", state: "GAME_OVER" }],
  ]);
  const rows = whatHappened(rec.timeline(), 300);
  assert.deepEqual(rows.map((r) => [r.t, r.kind, r.title]), [
    [0, "start", "Start"],
    [3, "bad", "Red light 1 - moved"],
    [5, "bad", "Caught"],
  ]);
  assert.equal(rows[2].detail, "Moved on RED · left leg (camera)");
});

test("sniper rounds list each hit", () => {
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "s1", mode: "sniper", state: "SNIPER", lives: 3, hits: 0 }],
    [1000, S, { round_id: "s1", mode: "sniper", state: "SNIPER", lives: 3, hits: 0 }],
    [4200, S, { round_id: "s1", mode: "sniper", state: "SNIPER", lives: 2, hits: 1 }],
    [5000, S, { round_id: "s1", mode: "sniper", state: "SNIPER", lives: 2, hits: 1 }],
    [9000, "rlgl/game/result", { round_id: "s1", mode: "sniper", result: "WIN", reason: "touch", hits: 1 }],
  ]);
  const t = rec.timeline();
  assert.equal(t.mode, "sniper");
  assert.deepEqual(t.hits, [{ t: 4.2, lives: 2 }]);
  const rows = whatHappened(t, 300);
  assert.deepEqual(rows.map((r) => [r.t, r.kind, r.title]), [
    [0, "start", "Start"],
    [4.2, "bad", "Hit 1 - 2 lives left"],
    [9, "ok", "Runner survived"],
  ]);
});

// ---------- sniper สองคน ----------

const SHOTS = [{ n: 1, t: 3, hit: 0, lock_s: 0.4 }, { n: 2, t: 6.2, hit: 1, lock_s: 1.1 },
  { n: 3, t: 15.4, hit: 1, lock_s: 1 }, { n: 4, t: 21.4, hit: 1, lock_s: 1.3 }];

test("the sniper round lasts 60 s by default", () => {
  assert.equal(SNIPER_LIMIT_S, 60);
});

test("a K.O. names the sniper as the winner", () => {
  const out = duelOutcome({ player: "BERRY", sniper: "SALMON", result: "GAME_OVER", reason: "hits", duration_s: 21.4, shot_log: SHOTS });
  assert.equal(out.winner, "sniper");
  assert.equal(out.reason, "SALMON hit BERRY 3 / 3 times · K.O. at 00:21.4");
  assert.equal(out.runnerStatus, "ELIMINATED · 0 / 3 lives");
  assert.equal(out.sniperStatus, "3 hits in 00:21.4");
});

test("surviving until the time runs out names the runner as the winner", () => {
  const out = duelOutcome({ player: "BERRY", sniper: "SALMON", result: "WIN", reason: "survived", duration_s: 60, limit_s: 60, lives_left: 2, hits: 1 });
  assert.equal(out.winner, "runner");
  assert.equal(out.reason, "BERRY survived 60 s with 2 lives left");
  assert.equal(out.runnerStatus, "SURVIVED · 2 lives left");
  assert.equal(out.sniperStatus, "Only 1 / 3 hits");
});

test("old rounds won by touching the finish keep their wording", () => {
  const out = duelOutcome({ player: "BERRY", sniper: "SALMON", result: "WIN", reason: "touch", duration_s: 24.6, lives_left: 2, hits: 1 });
  assert.equal(out.reason, "BERRY touched the finish at 00:24.6 with 2 lives left");
  assert.equal(causeText({ mode: "sniper", result: "WIN", reason: "survived", hits: 1 }), "Runner survived · 1 hit taken");
});

test("a time out is a sniper win and guests get role names", () => {
  const out = duelOutcome({ result: "GAME_OVER", reason: "timeout", duration_s: 60, limit_s: 60, lives_left: 1 });
  assert.deepEqual([out.winner, out.runner, out.sniper], ["sniper", "RUNNER", "SNIPER"]);
  assert.equal(out.reason, "Time's up · RUNNER did not reach the finish in 60 s");
  assert.equal(out.runnerStatus, "OUT OF TIME · 1 life left");
});

test("shot stats come from the shot log, or the totals when there is no log", () => {
  assert.deepEqual(shotStats({ shot_log: SHOTS }), { shots: 4, hits: 3, misses: 1, accuracy: 0.75 });
  assert.deepEqual(shotStats({ shots: 5, hits: 2 }), { shots: 5, hits: 2, misses: 3, accuracy: 0.4 });
  assert.deepEqual(shotStats({}), { shots: null, hits: null, misses: null, accuracy: null });
  assert.equal(percent(0.666), "67%");
  assert.equal(percent(null), "--");
});

test("shot marks fit the round and hide labels that would overlap", () => {
  const marks = shotMarks({ duration_s: 21.4, limit_s: 60, shot_log: [...SHOTS, { n: 5, t: 21.0, hit: 0 }] });
  assert.equal(marks.span, 30);  // จบที่ 21.4 วิ: แถบยาวถึง 30 วิ ไม่ใช่ 60
  assert.deepEqual(marks.end, { t: 21.4, pct: 71.3 });
  assert.deepEqual(marks.shots.map((s) => [s.n, s.pct, s.hit, s.label]),
    [[1, 10, false, true], [2, 20.7, true, true], [3, 51.3, true, true], [4, 71.3, true, true], [5, 70, false, false]]);
  assert.deepEqual(marks.ticks.map((t) => t.t), [0, 5, 10, 15, 20, 25, 30]);
  const timeout = shotMarks({ duration_s: 60, limit_s: 60, shot_log: [] });
  assert.equal(timeout.span, 60);
  assert.deepEqual(timeout.ticks.map((t) => t.t), [0, 10, 20, 30, 40, 50, 60]);
});

test("labels close together keep only the first", () => {
  const marks = shotMarks({ duration_s: 30, limit_s: 60, shot_log: [{ t: 10, hit: 1 }, { t: 11, hit: 0 }, { t: 20, hit: 1 }] });
  assert.deepEqual(marks.shots.map((s) => s.label), [true, false, true]);
});

test("clip time = round time + the part recorded before play started", () => {
  assert.equal(clipOffset(30.4, 21.4), 7);      // 30.4 - 2 - 21.4
  assert.equal(clipOffset(10, 21.4), 0);        // คลิปสั้นกว่ารอบ: ไม่ติดลบ
  assert.equal(clipOffset(NaN, 21.4), 0);
});

test("previous and next shot from the playhead", () => {
  const shots = shotMarks({ duration_s: 21.4, shot_log: SHOTS }).shots;
  assert.equal(nearShot(shots, 6.2, 1).t, 15.4);
  assert.equal(nearShot(shots, 6.2, -1).t, 3);
  assert.equal(nearShot(shots, 0, -1), null);
  assert.equal(nearShot(shots, 21.4, 1), null);
});

// ---------- เสียง ----------
import { danceSound, lightVoice, musicFor, songStart } from "../../frontend/js/sound.js";

test("just dance sounds: circle touched, then PERFECT / GOOD / MISS", () => {
  const s = (o) => ({ round_id: 7, state: "DANCE", pose_n: 3, perfect: 1, good: 0, miss: 0, touched: "", ...o });
  assert.equal(danceSound(s(), s({ touched: "left_hand" })), "dance_hit");
  assert.equal(danceSound(s({ touched: "left_hand" }), s({ touched: "left_hand" })), null);           // ไม่ได้แตะเพิ่ม
  assert.equal(danceSound(s({ touched: "left_hand" }), s({ touched: "left_hand,right_foot" })), "dance_hit");
  assert.equal(danceSound(s({ touched: "left_hand" }), s({ touched: "left_hand,head", perfect: 2 })), "dance_perfect");  // แตะครบ = เสียงผลอย่างเดียว
  assert.equal(danceSound(s(), s({ good: 1 })), "dance_good");
  assert.equal(danceSound(s(), s({ miss: 1 })), "dance_miss");
  assert.equal(danceSound(s({ touched: "head" }), s({ pose_n: 4 })), null);                          // ท่าใหม่: ไม่ใช่การแตะ
  assert.equal(danceSound(s({ touched: "head" }), s({ pose_n: 4, touched: "head" })), null);
  assert.equal(danceSound(s(), s({ state: "WIN", perfect: 2 })), "dance_perfect");                    // ท่าสุดท้ายตัดสินตอนจบรอบ
  assert.equal(danceSound(null, s({ perfect: 5 })), null);                                           // เพิ่งเปิดหน้าเว็บกลางรอบ
  assert.equal(danceSound(s({ round_id: 6 }), s({ perfect: 5 })), null);                             // รอบใหม่
  assert.equal(danceSound(s({ state: "COUNTDOWN" }), s({ touched: "head" })), null);
});

test("red light / green light voice plays when the light changes", () => {
  assert.deepEqual(lightVoice("COUNTDOWN", "GREEN_LIGHT"), { name: "green", delayMs: 500 });  // รอปี๊บ GO จบ
  assert.deepEqual(lightVoice("RED_LIGHT", "GREEN_LIGHT"), { name: "green", delayMs: 0 });
  assert.deepEqual(lightVoice("GREEN_LIGHT", "TRANSITION"), { name: "red", delayMs: 0 });    // กดปุ่ม = เริ่มพูดเลย
  assert.deepEqual(lightVoice("GREEN_LIGHT", "RED_LIGHT"), { name: "red", delayMs: 0 });
  assert.equal(lightVoice("TRANSITION", "RED_LIGHT"), null);  // พูดไปแล้วตอนเริ่มเตือน
  assert.equal(lightVoice(null, "GREEN_LIGHT"), null);        // เพิ่งเปิดหน้าเว็บกลางเกม
  assert.equal(lightVoice("GREEN_LIGHT", "GREEN_LIGHT"), null);
  assert.equal(lightVoice("COUNTDOWN", "DANCE"), null);
  assert.equal(lightVoice("COUNTDOWN", "SNIPER"), null);
});

test("dance song start time keeps the least delayed message and does not jitter", () => {
  const a = songStart(null, { round_id: 7, state: "DANCE", song_t: 1.0 }, 10_000);
  assert.deepEqual(a, { round: 7, at: 9_000 });
  // ข้อความถัดไปมาช้ากว่า (เน็ตหน่วง 0.25 วิ): เวลาเริ่มเพลงไม่ขยับตาม
  const b = songStart(a, { round_id: 7, state: "DANCE", song_t: 2.0 }, 11_250);
  assert.deepEqual(b, { round: 7, at: 9_000 });
  // ข้อความที่มาเร็วกว่าเดิม: ใช้ค่านั้น
  assert.deepEqual(songStart(b, { round_id: 7, state: "DANCE", song_t: 3.0 }, 11_900), { round: 7, at: 8_900 });
  // รอบใหม่เริ่มนับใหม่ / ข้อความที่ไม่ใช่ DANCE ไม่เปลี่ยนค่า
  assert.deepEqual(songStart(b, { round_id: 8, state: "DANCE", song_t: 0 }, 50_000), { round: 8, at: 50_000 });
  assert.equal(songStart(b, { round_id: 7, state: "WIN" }, 70_000), b);
  assert.equal(songStart(null, { round_id: 7, state: "COUNTDOWN" }, 1), null);
});

test("background music follows the screen and pauses on red light", () => {
  assert.deepEqual(musicFor({ tab: "board", screen: null }), { track: "lobby", pause: false });
  assert.deepEqual(musicFor({ tab: "live", screen: "setup" }), { track: "lobby", pause: false });
  assert.deepEqual(musicFor({ tab: "live", screen: "play", state: "GREEN_LIGHT" }), { track: "rlgl", pause: false });
  assert.deepEqual(musicFor({ tab: "live", screen: "play", state: "RED_LIGHT" }), { track: "rlgl", pause: true });
  assert.deepEqual(musicFor({ tab: "live", screen: "play", state: "COUNTDOWN" }), { track: "rlgl", pause: true });
  assert.deepEqual(musicFor({ tab: "live", screen: "sniper", state: "SNIPER" }), { track: "sniper", pause: false });
  assert.deepEqual(musicFor({ tab: "live", screen: "duel", state: "GAME_OVER" }), { track: null, pause: false });
  // JUST DANCE: นับถอยหลังเงียบ เพลงเริ่มพร้อม GO
  assert.deepEqual(musicFor({ tab: "live", screen: "dance", state: "COUNTDOWN" }), { track: "dance", pause: true });
  assert.deepEqual(musicFor({ tab: "live", screen: "dance", state: "DANCE" }), { track: "dance", pause: false });
  // เพลงตามระดับที่ engine บอก (EASY / MEDIUM) ชื่อไฟล์แปลก ๆ ไม่เอา
  assert.deepEqual(musicFor({ tab: "live", screen: "dance", state: "DANCE", song: "dance_treefarm.mp3" }),
    { track: "song:dance_treefarm.mp3", pause: false });
  assert.deepEqual(musicFor({ tab: "live", screen: "dance", state: "COUNTDOWN", song: "../x.mp3" }), { track: "dance", pause: true });
});

test("dance part labels cover knees and head", () => {
  assert.equal(DANCE_PART_LABEL.lk, "L KNEE");
  assert.equal(DANCE_PART_LABEL.rk, "R KNEE");
  assert.equal(DANCE_PART_LABEL.hd, "HEAD");
  const t = parsePose("rk:0.25:1.25,hd:0.45:-0.4");
  assert.deepEqual(t.map((x) => x.part), ["rk", "hd"]);
});

// ---------- แคลอรี (ต้องตรงกับ backend/calories.py) ----------
import { metFromImu, kcalPerSample } from "../../frontend/js/logic.js";

test("calories from the wrist use the same numbers as the backend", () => {
  const close = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} vs ${b}`);
  for (const [acc, gyro, met] of [[0, 0, 1.3], [0.045, 0, 1.3], [0.1, 0, 3.0], [0.43, 0, 6.0], [2, 0, 9.0],
    [0.1, 150, 3.75], [0.1, 900, 4.5], [null, "x", 1.3]]) close(metFromImu(acc, gyro), met);
  close(kcalPerSample(0.43, 0, 60), 0.005);
});

// ---------------------------------------------------------------- JUST DANCE
import { DANCE_PART_LABEL, causeText as causeText2, controlsFor as controlsFor2, danceStats, miniPose, parsePose, parseTargets, partsOf, poseLeft,
  poseMarks, screenFor as screenFor2 } from "../../frontend/js/logic.js";

test("dance: screens and controls", () => {
  assert.equal(screenFor2({ connected: true, state: "DANCE" }), "dance");
  assert.equal(screenFor2({ connected: true, state: "COUNTDOWN", mode: "dance" }), "dance");
  assert.deepEqual(controlsFor2({ state: "DANCE" }).map((c) => c.cmd), ["abort"]);
});

test("dance: pose and target strings from the engine and the Pi", () => {
  assert.deepEqual(parsePose("lh:-0.75:-1.00,rh:0.75:-1.00,xx:1:1,bad"), [{ part: "lh", dx: -0.75, dy: -1 }, { part: "rh", dx: 0.75, dy: -1 }]);
  assert.deepEqual(parseTargets("lh:0.383:0.104:0.055,rf:x:1:1"), [{ part: "lh", x: 0.383, y: 0.104, r: 0.055 }]);
  assert.deepEqual(partsOf("lh, rf,zz"), ["lh", "rf"]);
  assert.deepEqual(parsePose(null), []);
  const mini = miniPose("lh:-0.75:-1.00,rf:1.00:2.50");
  assert.ok(mini[0].x < 54 && mini[0].y < 21.6 && mini[1].x > 54 && mini[1].y > 50);
});

test("dance: stats, marks and cause text", () => {
  const round = { mode: "dance", result: "WIN", score: 725, grade: "B", duration_s: 11.4, pose_log: [
    { n: 1, t: 1.2, result: "perfect", time_s: 1.2, points: 300 }, { n: 2, t: 6.6, result: "miss", time_s: null, points: 25 },
    { n: 3, t: 8.9, result: "good", time_s: 1.9, points: 100 }] };
  const stats = danceStats(round);
  assert.deepEqual([stats.perfect, stats.good, stats.miss, stats.poses, stats.hit], [1, 1, 1, 3, 2]);
  assert.equal(stats.avg_time_s, 1.55);
  const marks = poseMarks(round);
  assert.equal(marks.span, 20);
  assert.deepEqual(marks.poses.map((p) => p.t0), [0, 3.6, 7]);
  assert.equal(causeText2(round), "Score 725 · 2/3 poses · grade B");
  assert.equal(danceStats({ perfect: 2, good: 1, misses: 1 }).poses, 4);
});

test("dance: pose time left counts down from the last state message", () => {
  assert.equal(poseLeft({ phase: "pose", pose_left_s: 3 }, 1000, 2500), 1.5);
  assert.equal(poseLeft({ phase: "gap", pose_left_s: 3 }, 1000, 1000), 0);
  assert.equal(poseLeft({ phase: "pose", pose_left_s: 1 }, 0, 5000), 0);
});

import { dragProgress, miniDrag, parseDragPose, parseDragTargets, pointAt } from "../../frontend/js/logic.js";

test("dance sliders: paths from the engine and the Pi, ball position and timing", () => {
  const pose = "rh=1.20:-0.90;1.35:-0.30";
  assert.deepEqual(parseDragPose(pose), { part: "rh", pts: [{ dx: 1.2, dy: -0.9 }, { dx: 1.35, dy: -0.3 }] });
  assert.equal(parseDragPose("lh:-0.75:-1.00"), null);
  assert.deepEqual(parseDragTargets("w;0.055;0.4:0.5;0.6:0.5"), { part: "w", r: 0.055, pts: [{ x: 0.4, y: 0.5 }, { x: 0.6, y: 0.5 }] });
  assert.equal(parseDragTargets("zz;1;0:0;1:1"), null);
  const pts = [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }];
  assert.deepEqual(pointAt(pts, 0.25), { x: 5, y: 0 });
  assert.deepEqual(pointAt(pts, 0.75), { x: 10, y: 5 });
  assert.deepEqual(pointAt(pts, 2), { x: 10, y: 10 });
  const state = { phase: "pose", pose_window_s: 3.2, pose_left_s: 3.2, drag_lead_s: 0.8, drag_slide_s: 2 };
  assert.equal(dragProgress(state, 0, 0), -0.4);
  assert.equal(dragProgress(state, 0, 1800), 0.5);
  assert.equal(dragProgress({ ...state, phase: "gap" }, 0, 0), 2);
  assert.equal(miniDrag(pose).pts.length, 2);
});

test("heart rate falls back to the estimate and says so", () => {
  assert.deepEqual(heartReading({ bpm: 72, bpm_est: 90 }), { bpm: 72, estimated: false });
  assert.deepEqual(heartReading({ bpm: 0, bpm_est: 81.6 }), { bpm: 82, estimated: true });
  assert.equal(heartReading({ bpm: 0, bpm_est: 0 }), null);
  assert.equal(heartReading({ bpm: 0, bpm_est: 230 }), null);
  const rec = new Recorder();
  feed(rec, [
    [0, S, { round_id: "r1", state: "CALIBRATE" }],
    [1000, "rlgl/wrist/heartrate", { bpm: 0, bpm_est: 70 }],
    [2000, S, { round_id: "r1", state: "DANCE" }],
    [2500, "rlgl/wrist/heartrate", { bpm: 0, bpm_est: 96 }],
  ]);
  const t = rec.timeline();
  assert.deepEqual(t.bpm, [{ t: 0.5, v: 96 }]);
  assert.equal(t.bpm_rest, 70);
  assert.equal(t.bpm_estimated, true);
});

test("joystick moves to the nearest button in that direction", () => {
  const box = (left, top, width = 100, height = 50) => ({ left, top, width, height });
  // ┌game A┐ ┌game B┐
  // ┌game C┐
  // ┌──── NEXT ────────┐
  const rects = [box(0, 0), box(120, 0), box(0, 70), box(0, 140, 220, 40)];
  assert.equal(pickNext(rects[0], rects, "right"), 1);
  assert.equal(pickNext(rects[0], rects, "down"), 2);
  assert.equal(pickNext(rects[1], rects, "down"), 2 + 1);  // ใต้ B ตรง ๆ คือปุ่มยาว ไม่ใช่ C ที่เยื้อง
  assert.equal(pickNext(rects[2], rects, "up"), 0);
  assert.equal(pickNext(rects[0], rects, "left"), -1);     // ไม่มีอะไรทางซ้าย: อยู่ที่เดิม
  assert.equal(pickNext(rects[3], rects, "up"), 2);
});
