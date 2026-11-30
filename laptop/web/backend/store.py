"""ชื่อผู้เล่นและผลแต่ละรอบใน SQLite (ค่าจาก sensor ตามเวลายังอยู่ใน InfluxDB)

โหมด sniper เล่นสองคน: player_id = runner (คนวิ่ง), sniper_id = sniper (คนเล็งและยิง)
ทุกนัดที่ยิงเก็บใน shot_log (JSON) ใช้วาด replay ว่าโดนยิงตอนไหน
โหมด JUST DANCE เล่นคนเดียว: score, perfect, good, misses (ท่าที่พลาด), max_combo, grade และผลทุกท่าใน pose_log (JSON)

อันดับ เวลาดีที่สุด และ new record ไม่เก็บแยก คำนวณตอนเรียกดู
ใช้จาก thread เดียว (event loop ของ backend)
"""
import json
import math
import pathlib
import re
import sqlite3
import time

NAME = re.compile(r"[A-Z0-9_-]{1,10}")
ROUND_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
RESULTS = {"WIN", "GAME_OVER", "ABORTED"}
MODES = ("rlgl", "sniper", "dance")
LEVELS = ("easy", "medium", "hard")  # JUST DANCE: ระดับความยาก (รอบเก่าที่ไม่มีระดับ = easy)
DEFAULT_LEVEL = "easy"
DEFAULT_MODE = "rlgl"
FINISHED = "result IN ('WIN', 'GAME_OVER')"
TEXT_MAX = 32

# field ที่รับจากข้อความ MQTT และชนิดที่ยอมรับ ค่าที่ผิดชนิดถูกเก็บเป็นว่าง
RESULT_FIELDS = {"reason": str, "duration_s": float, "caught_part": str, "caught_red_s": float,
                 "caught_score_ratio": float, "bpm_rest": float, "hits": float, "dodges": float,
                 "shots": float, "misses": float, "lives_left": float, "limit_s": float,
                 "score": float, "perfect": float, "good": float, "max_combo": float, "poses": float, "grade": str,
                 "level": str}
# คอลัมน์ที่เพิ่มทีหลัง: ฐานข้อมูลเก่าจะถูกเพิ่มให้ตอนเปิด
ADDED_COLUMNS = {"mode": f"TEXT NOT NULL DEFAULT '{DEFAULT_MODE}'", "bpm_estimated": "INTEGER", "hits": "INTEGER", "dodges": "INTEGER",
                 "sniper_id": "INTEGER REFERENCES players(id)", "shots": "INTEGER", "misses": "INTEGER",
                 "lives_left": "INTEGER", "limit_s": "REAL", "shot_log": "TEXT", "calories_kcal": "REAL",
                 "score": "INTEGER", "perfect": "INTEGER", "good": "INTEGER", "max_combo": "INTEGER",
                 "poses": "INTEGER", "grade": "TEXT", "pose_log": "TEXT", "level": "TEXT"}
SHOT_LOG_MAX = 200  # นัดต่อรอบที่เก็บได้ (60 วิ ยิงได้ไม่เกิน 120 นัดเพราะ reload 0.5 วิ)
POSE_LOG_MAX = 100  # ท่าต่อรอบที่เก็บได้ (ค่าเริ่มต้น 16 ท่า)
JUDGEMENTS = ("perfect", "good", "miss")
SUMMARY_FIELDS = {"bpm_avg": float, "bpm_max": float, "bpm_estimated": float, "red_light_count": float, "red_motion_max": float,
                  "red_acc_peak_max": float, "closest_call": float, "distance_cm": float,
                  "finish_state": str, "calories_kcal": float}

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT    NOT NULL UNIQUE,
    created_at       INTEGER NOT NULL,
    selected_order   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS rounds (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id           TEXT    NOT NULL UNIQUE,
    player_id          INTEGER REFERENCES players(id),
    started_at         INTEGER NOT NULL,
    ended_at           INTEGER,
    duration_s         REAL,
    result             TEXT,
    reason             TEXT,
    finish_state       TEXT,
    caught_part        TEXT,
    caught_red_s       REAL,
    caught_score_ratio REAL,
    distance_cm        REAL,
    bpm_rest           REAL,
    bpm_avg            REAL,
    bpm_max            REAL,
    red_light_count    INTEGER,
    red_motion_max     REAL,
    red_acc_peak_max   REAL,
    closest_call       REAL,
    clip_file          TEXT
);
"""

SELECT_ROUND = """
SELECT r.id AS number, r.round_id, r.mode, p.name AS player, s.name AS sniper, r.started_at, r.ended_at,
       r.duration_s, r.result, r.reason, r.finish_state, r.caught_part, r.caught_red_s, r.caught_score_ratio,
       r.distance_cm, r.bpm_rest, r.bpm_avg, r.bpm_max, r.bpm_estimated, r.red_light_count, r.red_motion_max,
       r.red_acc_peak_max, r.closest_call, r.hits, r.dodges, r.shots, r.misses, r.lives_left, r.limit_s,
       r.shot_log, r.calories_kcal, r.score, r.perfect, r.good, r.max_combo, r.poses, r.grade, r.pose_log,
       r.clip_file, CASE WHEN r.mode = 'dance' THEN COALESCE(r.level, 'easy') END AS level
FROM rounds r LEFT JOIN players p ON p.id = r.player_id LEFT JOIN players s ON s.id = r.sniper_id
"""
SNIPER_DONE = f"r.mode = 'sniper' AND r.{FINISHED}"
DANCE_DONE = f"r.mode = 'dance' AND r.{FINISHED} AND r.score IS NOT NULL"


def clean_mode(raw):
    """คืนชื่อโหมดที่ใช้ได้ หรือ None"""
    return raw if raw in MODES else None


def clean_level(raw):
    """คืนระดับ JUST DANCE ที่ใช้ได้ หรือ None"""
    return raw if raw in LEVELS else None


def clean_name(raw):
    """คืนชื่อที่ใช้ได้ (ตัวพิมพ์ใหญ่) หรือ None"""
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    # เช็กก่อน upper() เพราะตัวอักษรบางตัวนอก ASCII กลายเป็น ASCII หลังแปลง
    if not name.isascii():
        return None
    name = name.upper()
    return name if NAME.fullmatch(name) else None


def valid_round_id(value):
    return isinstance(value, str) and bool(ROUND_ID.fullmatch(value))


def clean_shot_log(value):
    """รายการนัดจาก game engine → ข้อความ JSON ที่เก็บได้ หรือ None ถ้ารูปแบบผิด
    แต่ละนัด: t = วินาทีจากเริ่มเล่น, hit = 0/1, lock_s = เวลาที่ล็อกอยู่ตอนยิง (ไม่มีได้)"""
    if not isinstance(value, list) or len(value) > SHOT_LOG_MAX:
        return None
    shots = []
    for i, shot in enumerate(value, start=1):
        if not isinstance(shot, dict):
            return None
        t, hit, lock = shot.get("t"), shot.get("hit"), shot.get("lock_s")
        if _typed(t, float) is None or t < 0 or not isinstance(hit, (bool, int)) or hit not in (0, 1):
            return None
        lock = _typed(lock, float)
        shots.append({"n": i, "t": round(float(t), 2), "hit": int(hit),
                      "lock_s": round(float(lock), 2) if lock is not None and lock >= 0 else None})
    return json.dumps(sorted(shots, key=lambda s: s["t"]), separators=(",", ":"))


def clean_pose_log(value):
    """ผลแต่ละท่าจาก game engine → ข้อความ JSON ที่เก็บได้ หรือ None ถ้ารูปแบบผิด
    แต่ละท่า: t = วินาทีจากเริ่มเล่นตอนตัดสิน, result = perfect / good / miss, kind = touch (แตะเป้า) / drag (ลากตาม slider),
    touched / targets = เป้าที่แตะได้ / ทั้งหมด, time_s = ใช้เวลาแตะครบ (miss = ไม่มี),
    part + follow = ท่าลาก: ส่วนที่ใช้ลากและสัดส่วนที่อยู่บนลูกบอล (0-1), points = คะแนนที่ได้"""
    if not isinstance(value, list) or len(value) > POSE_LOG_MAX:
        return None
    poses = []
    for i, pose in enumerate(value, start=1):
        if not isinstance(pose, dict):
            return None
        t, result = _typed(pose.get("t"), float), pose.get("result")
        if t is None or t < 0 or result not in JUDGEMENTS:
            return None
        touched, targets = _typed(pose.get("touched"), float), _typed(pose.get("targets"), float)
        took, points = _typed(pose.get("time_s"), float), _typed(pose.get("points"), float)
        follow = _typed(pose.get("follow"), float)
        poses.append({"n": i, "t": round(float(t), 2), "pose": _typed(pose.get("pose"), str), "result": result,
                      "kind": "drag" if pose.get("kind") == "drag" else "touch",
                      "part": _typed(pose.get("part"), str),
                      "follow": round(min(1.0, max(0.0, float(follow))), 2) if follow is not None else None,
                      "touched": int(touched) if touched is not None and touched >= 0 else None,
                      "targets": int(targets) if targets is not None and targets > 0 else None,
                      "time_s": round(float(took), 2) if took is not None and took >= 0 else None,
                      "points": int(points) if points is not None and points >= 0 else 0})
    return json.dumps(sorted(poses, key=lambda p: p["t"]), separators=(",", ":"))


def _with_shots(row):
    """แปลง shot_log / pose_log จากข้อความ JSON เป็น list"""
    if row is not None:
        for key in ("shot_log", "pose_log"):
            if key not in row:
                continue
            try:
                row[key] = json.loads(row[key]) if row[key] else []
            except ValueError:
                row[key] = []
    return row


def _typed(value, kind):
    if kind is str:
        return value[:TEXT_MAX] if isinstance(value, str) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


class Store:
    def __init__(self, path=None, clock=time.time):
        """path=None เก็บในหน่วยความจำ (หายเมื่อปิดโปรแกรม)"""
        if path is not None:
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        if path is not None:
            self.db.execute("PRAGMA journal_mode = WAL")
            self.db.execute("PRAGMA synchronous = NORMAL")
        with self.db:
            self.db.executescript(SCHEMA)
            existing = {row["name"] for row in self.db.execute("PRAGMA table_info(rounds)")}
            for column, definition in ADDED_COLUMNS.items():
                if column not in existing:
                    self.db.execute(f"ALTER TABLE rounds ADD COLUMN {column} {definition}")

    def close(self):
        self.db.close()

    def _now_ms(self):
        return int(self.clock() * 1000)

    def _one(self, sql, *args):
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _all(self, sql, *args):
        return [dict(row) for row in self.db.execute(sql, args)]

    # ---------- ผู้เล่น ----------

    def select_player(self, name):
        """สร้างผู้เล่นถ้ายังไม่มี และจำว่าเพิ่งถูกเลือก"""
        name = clean_name(name)
        if name is None:
            raise ValueError("invalid player name")
        with self.db:
            self.db.execute(
                "INSERT INTO players (name, created_at, selected_order) "
                "VALUES (?, ?, (SELECT COALESCE(MAX(selected_order), 0) + 1 FROM players)) "
                "ON CONFLICT(name) DO UPDATE SET selected_order = excluded.selected_order",
                (name, self._now_ms()))
        return self._one("SELECT id, name FROM players WHERE name = ?", name)

    def recent_players(self, limit=4):
        return self._all("SELECT name FROM players ORDER BY selected_order DESC LIMIT ?", limit)

    def player_id(self, name):
        row = self._one("SELECT id FROM players WHERE name = ?", clean_name(name))
        return row["id"] if row else None

    def player_stats(self, name, mode=DEFAULT_MODE, level=DEFAULT_LEVEL):
        """ตัวเลขของผู้เล่นในโหมดนั้น"""
        player = self._one("SELECT id, name FROM players WHERE name = ?", clean_name(name))
        if player is None:
            return None
        if mode == "dance":
            return self.dance_stats(player, level)
        counts = self._one(
            f"SELECT COUNT(*) AS rounds_played, COALESCE(SUM(result = 'WIN'), 0) AS wins "
            f"FROM rounds WHERE player_id = ? AND mode = ? AND {FINISHED}", player["id"], mode)
        entry = next((e for e in self._ranking(mode=mode) if e["player"] == player["name"]), None)
        return {"name": player["name"], **counts,
                "best_s": entry["duration_s"] if entry else None,
                "rank": entry["rank"] if entry else None}

    # ---------- รอบการเล่น ----------

    def start_round(self, round_id, player_id, mode=DEFAULT_MODE, sniper_id=None):
        """บันทึกรอบใหม่ ถ้ามีรอบนี้แล้วไม่เปลี่ยนอะไร คืน True เมื่อสร้างใหม่
        sniper_id ใช้กับโหมด sniper เท่านั้น"""
        if not valid_round_id(round_id):
            return False
        mode = clean_mode(mode) or DEFAULT_MODE
        with self.db:
            # ไม่ใช้ INSERT OR IGNORE: id (เลขรอบ) จะไม่กระโดดเมื่อมีข้อความซ้ำ
            cursor = self.db.execute(
                "INSERT INTO rounds (round_id, player_id, sniper_id, started_at, mode) "
                "SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM rounds WHERE round_id = ?)",
                (round_id, player_id, sniper_id if mode == "sniper" else None, self._now_ms(), mode, round_id))
        return cursor.rowcount == 1

    def next_number(self):
        """เลขรอบที่รอบถัดไปจะได้ (ไม่มีการลบรอบ)"""
        return self._one("SELECT COALESCE(MAX(id), 0) + 1 AS number FROM rounds")["number"]

    def assign_player(self, round_id, player_id, sniper_id=None):
        """เปลี่ยนผู้เล่นของรอบที่ยังไม่มีผล (sniper เปลี่ยนเฉพาะรอบโหมด sniper)"""
        with self.db:
            self.db.execute("UPDATE rounds SET player_id = ?, "
                            "sniper_id = CASE WHEN mode = 'sniper' THEN ? ELSE NULL END "
                            "WHERE round_id = ? AND result IS NULL", (player_id, sniper_id, round_id))

    def finish_round(self, payload):
        """บันทึกผลจาก rlgl/game/result ผลแรกของรอบเท่านั้นที่ถูกเก็บ"""
        round_id, result = payload.get("round_id"), payload.get("result")
        if not valid_round_id(round_id) or result not in tuple(RESULTS):
            return
        # เผื่อ backend ไม่ได้เห็นตอนเริ่มรอบ
        self.start_round(round_id, None, clean_mode(payload.get("mode")) or DEFAULT_MODE)
        values = {field: _typed(payload.get(field), kind) for field, kind in RESULT_FIELDS.items()}
        values["level"] = clean_level(values.get("level")) if payload.get("mode") == "dance" else None
        values.update(result=result, ended_at=self._now_ms(), shot_log=clean_shot_log(payload.get("shot_log")),
                      pose_log=clean_pose_log(payload.get("pose_log")))
        self._update(round_id, values, only_if="result IS NULL")

    def save_summary(self, payload):
        values = {field: _typed(payload.get(field), kind) for field, kind in SUMMARY_FIELDS.items()}
        values = {field: value for field, value in values.items() if value is not None}
        if values and valid_round_id(payload.get("round_id")):
            self._update(payload["round_id"], values)

    def clip_name(self, round_id):
        """ชื่อคลิปใน cloud (ไม่มี .mp4): เลขรอบ 4 หลักนำหน้า เรียงตามชื่อแล้วได้ลำดับรอบ เช่น 0078_1795962741
        ต่อท้ายด้วย round_id กันชื่อชน (เลขรอบเริ่มนับใหม่ถ้าฐานข้อมูลถูกล้าง) รอบที่ไม่มีในฐานข้อมูลใช้ round_id อย่างเดียว"""
        row = self._one("SELECT id FROM rounds WHERE round_id = ?", round_id)
        return f"{row['id']:04d}_{round_id}" if row else round_id

    def set_clip(self, round_id, filename):
        self._update(round_id, {"clip_file": filename})

    def _update(self, round_id, values, only_if="1"):
        # ชื่อคอลัมน์มาจากค่าคงที่ในไฟล์นี้เท่านั้น ส่วนค่าส่งเป็น parameter
        columns = ", ".join(f"{field} = ?" for field in values)
        with self.db:
            self.db.execute(f"UPDATE rounds SET {columns} WHERE round_id = ? AND {only_if}",
                            (*values.values(), round_id))

    def clip_rounds(self):
        """round_id ที่มีวิดีโอแล้ว ใหม่สุดก่อน"""
        return [row["round_id"] for row in self.db.execute(
            "SELECT round_id FROM rounds WHERE clip_file IS NOT NULL ORDER BY COALESCE(ended_at, started_at) DESC, id DESC")]

    def round(self, round_id):
        return _with_shots(self._one(SELECT_ROUND + " WHERE r.round_id = ?", round_id))

    # ---------- ประวัติ ----------

    def history(self, result="all", page=1, page_size=7, mode=None):
        """mode=None คือทุกโหมด"""
        where = {"all": f"r.{FINISHED}", "win": "r.result = 'WIN'", "loss": "r.result = 'GAME_OVER'"}[result]
        # ค่า mode ส่งเป็น parameter ทุกครั้ง: NULL = ไม่กรอง
        same_mode = "(? IS NULL OR mode = ?)"
        counts = self._one(
            "SELECT COALESCE(SUM(result = 'WIN'), 0) AS wins, "
            "COALESCE(SUM(result = 'GAME_OVER'), 0) AS losses, MAX(ended_at) AS last_ended_at "
            f"FROM rounds WHERE {FINISHED} AND {same_mode}", mode, mode)
        total = {"all": counts["wins"] + counts["losses"], "win": counts["wins"], "loss": counts["losses"]}[result]
        rounds = [_with_shots(row) for row in self._all(
            SELECT_ROUND + f" WHERE {where} AND (? IS NULL OR r.mode = ?) "
                           "ORDER BY r.ended_at DESC, r.id DESC LIMIT ? OFFSET ?",
            mode, mode, page_size, (page - 1) * page_size)]
        return {"rounds": rounds, "page": page, "page_size": page_size, "total": total,
                "counts": {"all": counts["wins"] + counts["losses"], "wins": counts["wins"],
                           "losses": counts["losses"]},
                "last_ended_at": counts["last_ended_at"]}

    def all_finished(self, mode=DEFAULT_MODE):
        """ดึงรอบที่จบแล้วทั้งหมด (WIN, GAME_OVER) ในโหมดที่กำหนด"""
        return self._all(SELECT_ROUND + f" WHERE r.{FINISHED} AND (? IS NULL OR r.mode = ?) "
                                          "ORDER BY r.ended_at, r.id", mode, mode)

    # ---------- อันดับ ----------

    def _wins(self, mode):
        """รอบที่ชนะของผู้เล่นที่มีชื่อในโหมดนั้น เรียงตามลำดับที่จบ"""
        return self._all(
            "SELECT r.id, r.round_id, p.name AS player, r.duration_s, r.bpm_max, r.ended_at "
            "FROM rounds r JOIN players p ON p.id = r.player_id "
            "WHERE r.result = 'WIN' AND r.duration_s IS NOT NULL AND r.mode = ? ORDER BY r.ended_at, r.id", mode)

    def _ranking(self, wins=None, mode=DEFAULT_MODE):
        """เวลาดีที่สุดคนละหนึ่งแถว เวลาเท่ากันให้คนที่ทำได้ก่อนอยู่บน"""
        best = {}
        for order, win in enumerate(self._wins(mode) if wins is None else wins):
            current = best.get(win["player"])
            if current is None or win["duration_s"] < current[1]["duration_s"]:
                best[win["player"]] = (order, win)
        ordered = sorted(best.values(), key=lambda item: (item[1]["duration_s"], item[0]))
        return [{"rank": rank, "player": win["player"], "duration_s": win["duration_s"],
                 "bpm_max": win["bpm_max"], "round_id": win["round_id"]}
                for rank, (_, win) in enumerate(ordered, start=1)]

    def leaderboard(self, limit=7, mode=DEFAULT_MODE, level=DEFAULT_LEVEL):
        if mode == "dance":
            return self.dance_ranking(level)[:limit]
        return self._ranking(mode=mode)[:limit]

    def standing(self, round_id):
        """ผลของรอบที่ชนะ เทียบกับรอบที่จบก่อนหน้าในโหมดเดียวกันเท่านั้น คืน None ถ้าแพ้หรือไม่มีชื่อ"""
        row = self._one("SELECT mode FROM rounds WHERE round_id = ?", round_id)
        if row is None:
            return None
        if row["mode"] == "dance":
            return self.dance_standing(round_id)
        wins = self._wins(row["mode"])
        position = next((i for i, w in enumerate(wins) if w["round_id"] == round_id), None)
        if position is None:
            return None
        this, earlier = wins[position], wins[:position]
        own = [w["duration_s"] for w in earlier if w["player"] == this["player"]]
        record = min(earlier, key=lambda w: w["duration_s"], default=None)
        new_record = record is None or this["duration_s"] < record["duration_s"]
        beaten = None
        if new_record and record is not None and record["player"] != this["player"]:
            beaten = {"player": record["player"], "by_s": round(record["duration_s"] - this["duration_s"], 1)}
        rank = next(e["rank"] for e in self._ranking(wins[:position + 1]) if e["player"] == this["player"])
        return {"rank": rank, "personal_best": not own or this["duration_s"] < min(own),
                "new_record": new_record, "beaten": beaten}

    # ---------- โหมด sniper (สองคน) ----------
    # sniper ชนะ = ยิงโดนครบ 3 ชีวิต (GAME_OVER), runner ชนะ = รอดจนหมดเวลา (WIN)

    def _snipers(self):
        rows = self._all(
            "SELECT p.name AS player, COUNT(*) AS rounds, COALESCE(SUM(r.result = 'GAME_OVER'), 0) AS wins, "
            "COALESCE(SUM(r.shots), 0) AS shots, COALESCE(SUM(r.hits), 0) AS hits, "
            "MIN(CASE WHEN r.reason = 'hits' THEN r.duration_s END) AS best_ko_s, MAX(r.ended_at) AS last_at "
            f"FROM rounds r JOIN players p ON p.id = r.sniper_id WHERE {SNIPER_DONE} GROUP BY p.id")
        for row in rows:
            row["accuracy"] = round(row["hits"] / row["shots"], 3) if row["shots"] else None
        # แม่นกว่าอยู่บน แล้วยิงครบ 3 นัดเร็วกว่า แล้วเล่นมากกว่า
        rows.sort(key=lambda r: (r["accuracy"] is None, -(r["accuracy"] or 0), r["best_ko_s"] is None,
                                 r["best_ko_s"] or 0, -r["rounds"], r["player"]))
        for rank, row in enumerate(rows, start=1):
            row["rank"] = rank
        return rows

    def sniper_ranking(self, limit=5):
        """TOP SNIPERS: ความแม่น (โดน / ยิง) แล้วเวลายิงครบที่เร็วที่สุด"""
        return [{k: row[k] for k in ("rank", "player", "accuracy", "best_ko_s", "shots", "hits", "rounds", "wins")}
                for row in self._snipers()[:limit]]

    def runner_ranking(self, limit=5):
        """TOP RUNNERS: รอบที่ดีที่สุดของแต่ละคน = ชีวิตเหลือมากที่สุด แล้วรอดได้นานที่สุด (ทำได้ก่อนอยู่บน)"""
        rows = self._all(
            "SELECT p.name AS player, r.round_id, r.result, r.duration_s, COALESCE(r.lives_left, 0) AS lives_left, "
            "r.ended_at FROM rounds r JOIN players p ON p.id = r.player_id "
            f"WHERE {SNIPER_DONE} ORDER BY r.ended_at, r.id")
        best, counts = {}, {}
        key = lambda r: (r["lives_left"], r["duration_s"] or 0)
        for row in rows:
            c = counts.setdefault(row["player"], [0, 0])
            c[0] += 1
            c[1] += row["result"] == "WIN"
            if row["player"] not in best or key(row) > key(best[row["player"]]):
                best[row["player"]] = row
        ordered = sorted(best.values(), key=lambda r: (-r["lives_left"], -(r["duration_s"] or 0), r["ended_at"] or 0))
        return [{"rank": i, "player": r["player"], "lives_left": r["lives_left"], "duration_s": r["duration_s"],
                 "survived": r["result"] == "WIN", "round_id": r["round_id"],
                 "rounds": counts[r["player"]][0], "wins": counts[r["player"]][1]}
                for i, r in enumerate(ordered[:limit], start=1)]

    def duels(self, limit=5):
        """รอบ sniper ล่าสุด: ใครเป็น runner ใครเป็น sniper ใครชนะ"""
        rows = self._all(
            "SELECT r.id AS number, r.round_id, p.name AS runner, s.name AS sniper, r.result, r.reason, "
            "r.duration_s, r.hits, r.shots, r.misses, r.lives_left, r.ended_at "
            "FROM rounds r LEFT JOIN players p ON p.id = r.player_id LEFT JOIN players s ON s.id = r.sniper_id "
            f"WHERE {SNIPER_DONE} ORDER BY r.ended_at DESC, r.id DESC LIMIT ?", limit)
        for row in rows:
            row["winner"] = "runner" if row["result"] == "WIN" else "sniper"
        return rows

    def sniper_summary(self):
        totals = self._one(
            "SELECT COUNT(*) AS duels, COALESCE(SUM(r.result = 'GAME_OVER'), 0) AS sniper_wins, "
            "COALESCE(SUM(r.shots), 0) AS shots, COALESCE(SUM(r.hits), 0) AS hits "
            f"FROM rounds r WHERE {SNIPER_DONE}")
        players = self._one(
            "SELECT COUNT(*) AS n FROM (SELECT player_id AS id FROM rounds r WHERE " + SNIPER_DONE +
            " AND player_id IS NOT NULL UNION SELECT sniper_id FROM rounds r WHERE " + SNIPER_DONE +
            " AND sniper_id IS NOT NULL)")["n"]
        best = self._one(
            "SELECT r.id AS number, p.name AS player, r.lives_left FROM rounds r "
            "LEFT JOIN players p ON p.id = r.player_id "
            f"WHERE {SNIPER_DONE} AND r.result = 'WIN' "
            "ORDER BY COALESCE(r.lives_left, 0) DESC, r.ended_at, r.id LIMIT 1")
        duels = totals["duels"]
        return {"duels": duels, "players": players, "sniper_wins": totals["sniper_wins"],
                "sniper_win_rate": round(totals["sniper_wins"] / duels, 3) if duels else None,
                "accuracy": round(totals["hits"] / totals["shots"], 3) if totals["shots"] else None,
                "shots": totals["shots"], "hits": totals["hits"], "best_runner": best}

    def sniper_board(self, limit=5):
        return {"summary": self.sniper_summary(), "runners": self.runner_ranking(limit),
                "snipers": self.sniper_ranking(limit), "duels": self.duels(limit)}

    def sniper_stats(self, name):
        """ตัวเลขของผู้เล่นตอนเป็น sniper (สำหรับการ์ดหน้าใส่ชื่อ)"""
        player = self._one("SELECT id, name FROM players WHERE name = ?", clean_name(name))
        if player is None:
            return None
        row = next((r for r in self._snipers() if r["player"] == player["name"]), None)
        return {"name": player["name"], "rounds_played": row["rounds"] if row else 0,
                "wins": row["wins"] if row else 0, "accuracy": row["accuracy"] if row else None,
                "best_ko_s": row["best_ko_s"] if row else None, "rank": row["rank"] if row else None}

    # ---------- โหมด JUST DANCE (คนเดียว) ----------
    # อันดับ = คะแนนสูงสุดของแต่ละคน (คะแนนเท่ากัน คนที่ทำได้ก่อนอยู่บน) แยกตามระดับ (EASY / MEDIUM คนละตาราง)

    def _dance_rounds(self, level=DEFAULT_LEVEL):
        return self._all(
            "SELECT r.id, r.round_id, p.name AS player, r.score, r.grade, r.perfect, r.good, r.misses, r.max_combo, "
            "r.poses, r.calories_kcal, r.ended_at FROM rounds r JOIN players p ON p.id = r.player_id "
            f"WHERE {DANCE_DONE} AND COALESCE(r.level, 'easy') = ? ORDER BY r.ended_at, r.id", level)

    @staticmethod
    def _dance_best(rows):
        best = {}
        for order, row in enumerate(rows):
            current = best.get(row["player"])
            if current is None or row["score"] > current[1]["score"]:
                best[row["player"]] = (order, row)
        ordered = sorted(best.values(), key=lambda item: (-item[1]["score"], item[0]))
        out = []
        for rank, (_, r) in enumerate(ordered, start=1):
            hit = (r["perfect"] or 0) + (r["good"] or 0)
            out.append({"rank": rank, "player": r["player"], "score": r["score"], "grade": r["grade"],
                        "accuracy": round(hit / r["poses"], 3) if r["poses"] else None, "max_combo": r["max_combo"],
                        "calories_kcal": r["calories_kcal"], "round_id": r["round_id"]})
        return out

    def dance_ranking(self, level=DEFAULT_LEVEL):
        """TOP DANCERS ของระดับนั้น: คะแนนดีที่สุดคนละหนึ่งแถว"""
        return self._dance_best(self._dance_rounds(level))

    def dance_standing(self, round_id):
        """รอบนี้เทียบกับรอบ dance ระดับเดียวกันที่จบก่อนหน้า: อันดับ, สถิติส่วนตัว, สถิติใหม่ (คะแนน)"""
        row = self._one("SELECT COALESCE(level, 'easy') AS level FROM rounds WHERE round_id = ?", round_id)
        rows = self._dance_rounds(row["level"] if row else DEFAULT_LEVEL)
        position = next((i for i, r in enumerate(rows) if r["round_id"] == round_id), None)
        if position is None:
            return None
        this, earlier = rows[position], rows[:position]
        own = [r["score"] for r in earlier if r["player"] == this["player"]]
        record = max(earlier, key=lambda r: r["score"], default=None)
        new_record = record is None or this["score"] > record["score"]
        beaten = None
        if new_record and record is not None and record["player"] != this["player"]:
            beaten = {"player": record["player"], "by_points": this["score"] - record["score"]}
        rank = next(e["rank"] for e in self._dance_best(rows[:position + 1]) if e["player"] == this["player"])
        return {"rank": rank, "personal_best": not own or this["score"] > max(own), "new_record": new_record,
                "beaten": beaten}

    def dance_stats(self, player, level=DEFAULT_LEVEL):
        counts = self._one(f"SELECT COUNT(*) AS rounds_played FROM rounds r WHERE r.player_id = ? AND {DANCE_DONE} "
                           "AND COALESCE(r.level, 'easy') = ?", player["id"], level)
        entry = next((e for e in self.dance_ranking(level) if e["player"] == player["name"]), None)
        return {"name": player["name"], "rounds_played": counts["rounds_played"], "wins": counts["rounds_played"],
                "best_score": entry["score"] if entry else None, "best_s": None,
                "rank": entry["rank"] if entry else None}
