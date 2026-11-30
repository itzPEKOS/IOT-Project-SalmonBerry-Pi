"""กติกาของเกม (ไม่ผูกกับ MQTT): รับข้อความจากอุปกรณ์ ตัดสินแพ้ชนะ แล้วส่ง state และผลออกทาง publish

กดปุ่มครั้งแรก:  IDLE → CALIBRATE (ยืนนิ่ง + เช็ก sensor)
                  ├─ ผ่าน → READY
                  └─ ไม่ผ่าน → CALIBRATE_FAILED (กดอีกครั้ง = calibrate ใหม่ รอบเดิม)
กดปุ่มครั้งที่สอง: READY → COUNTDOWN (animation + นับ 3-2-1) → เล่น
โหมด rlgl:   GREEN_LIGHT → TRANSITION → RED_LIGHT → GREEN_LIGHT … → WIN / GAME_OVER
             ค่าเริ่มต้น: คนคุมกดปุ่ม joystick เปลี่ยนไฟ (เขียว ─กด→ เตือน 1.5 วิ → แดง ─กด→ เขียว)
             lights="auto": สลับเองตามเวลาสุ่ม
โหมด sniper: SNIPER → WIN / GAME_OVER (ผู้เล่น 2 คน: runner หลบ, sniper เล็งและยิง · เวลา sniper_limit_s = 60 วิ)
             ไม่มีการแตะเส้นชัย: sniper ยิงโดนครบ 3 ชีวิต = GAME_OVER (sniper ชนะ), หมดเวลา = WIN (runner รอด)
             คนคุมเล็งกล้องด้วย joystick, Pi บอกว่าลำตัวอยู่ในกรอบนานแค่ไหน (lock_s) แล้วคนคุมกดปุ่มยิง:
             lock ครบ lock_limit_s (0.5 วิ) ตอนกด = โดน (−1 ชีวิต), ยังไม่ครบ = พลาด (sniper_fire=False = ยิงเองเมื่อ lock ครบ)
โหมด dance (JUST DANCE): DANCE → WIN (reason complete) เมื่อครบทุกท่า
             แต่ละท่ามีเป้า 2-4 จุด (lh/rh = มือซ้าย/ขวา, lf/rf = เท้าซ้าย/ขวา) ตำแหน่งเทียบกับตัวผู้เล่น (หน่วย = ความยาวลำตัว)
             Pi วางเป้าบนภาพตามตัวผู้เล่นตอนเริ่มท่า แล้วรายงานว่าแตะเป้าไหนแล้วทาง rlgl/dance/touch
             แตะครบภายในครึ่งแรกของเวลาท่า = PERFECT, ครบก่อนหมดเวลา = GOOD, ไม่ครบ = MISS (combo หาย)
WIN / GAME_OVER ค้างจนรอบถัดไปเริ่ม ยกเลิกรอบ (ABORTED) แล้วกลับ IDLE ทันที

เวลาทั้งหมดเป็นวินาทีจาก clock() (ค่าเริ่มต้น time.time) และรอบเดินด้วยการเรียก tick() ถี่ๆ (เช่น 20 ครั้ง/วินาที)
"""
import random
import time
from dataclasses import dataclass

STATE = "rlgl/game/state"
RESULT = "rlgl/game/result"
CALIBRATION = "rlgl/game/calibration"
MODE = "rlgl/game/mode"
VISION = "rlgl/gateway/vision"
FINISH = "rlgl/gateway/finish"
DISTANCE = "rlgl/gateway/distance"
IMU = "rlgl/wrist/imu"
HEARTRATE = "rlgl/wrist/heartrate"
BUTTON = "rlgl/station/button"
AIM = "rlgl/sniper/aim"
DANCE_TOUCH = "rlgl/dance/touch"
CMD = "rlgl/cmd/game"
STATUS_PREFIX = "rlgl/status/"
SUBSCRIPTIONS = [MODE, VISION, FINISH, DISTANCE, IMU, HEARTRATE, BUTTON, AIM, DANCE_TOUCH, CMD, STATUS_PREFIX + "+"]

MODES = ("rlgl", "sniper", "dance")
# สคริปต์บน Pi รายงานสถานะเป็น rlgl/status/pi (pi_client.py) ตาม contract คือ gateway-01 รับทั้งสองชื่อ
CAMERA_IDS = ("pi", "gateway-01")
STATION_ID = "station-01"
FINISH_ID = "finish-01"  # ESP ที่เส้นชัย: touch + ultrasonic
# ข้อมือไม่บังคับ: ถ้า ESP ข้อมือไม่อยู่ เกมยังเล่นได้ (ใช้กล้องตัดสินอย่างเดียว)
DEFAULT_REQUIRE = ("backend-01", "web-01", "pi")
# sensor ที่เช็กตอน calibrate: imu, heart = ESP ข้อมือ / camera = Pi / distance, touch = ESP เส้นชัย (finish-01)
# station = ESP สถานี (joystick, servo)
SENSORS = ("imu", "heart", "camera", "distance", "touch", "station")
PLAYING = ("GREEN_LIGHT", "TRANSITION", "RED_LIGHT", "SNIPER", "DANCE")
ACTIVE = ("CALIBRATE", "CALIBRATE_FAILED", "READY", "COUNTDOWN", *PLAYING)
BPM_MIN, BPM_MAX = 45, 180
EPS = 1e-3  # กันเวลาทศนิยมคลาดนิดเดียว (epoch วินาทีมีเลขหลักใหญ่) แล้วเปลี่ยนไฟช้าไปหนึ่ง tick

# ---------- JUST DANCE ----------
# เป้าของแต่ละท่า: (ส่วนของร่างกาย, dx, dy) วัดจากกึ่งกลางไหล่ หน่วย = ความยาวลำตัว (ไหล่ → สะโพก)
# dx บวก = ขวาของจอที่กลับซ้าย-ขวาแล้ว (= ขวาของผู้เล่น), dy บวก = ลงล่าง · สะโพกอยู่ราว dy 1.0 เท้าอยู่ราว dy 2.6
# lh / rh = มือซ้าย / ขวา (ข้อมือ), lf / rf = เท้าซ้าย / ขวา (ข้อเท้า), w = เอว (กึ่งกลางสะโพก ปกติอยู่ที่ 0, 1.0)
# ท่าแบบลาก (slider แบบ osu!): (ส่วนของร่างกาย, เส้นทาง) วงเริ่มโผล่ก่อน dance_drag_lead_s แล้วลูกบอลวิ่งตามเส้นใน
# dance_drag_slide_s ผู้เล่นต้องเอามือ / เอวตามลูกบอลไป คะแนนตามสัดส่วนเวลาที่อยู่บนลูกบอล (follow)
DANCE_PARTS = ("lh", "rh", "lf", "rf", "w")
DANCE_POSES = (
    ("HANDS UP", (("lh", -0.75, -1.0), ("rh", 0.75, -1.0)), None),
    ("T-POSE", (("lh", -1.3, 0.0), ("rh", 1.3, 0.0)), None),
    ("DISCO R", (("rh", 0.8, -1.0), ("lh", -0.6, 0.9)), None),
    ("DISCO L", (("lh", -0.8, -1.0), ("rh", 0.6, 0.9)), None),
    ("STEP R", (("rf", 1.0, 2.5), ("rh", 1.3, 0.0)), None),
    ("STEP L", (("lf", -1.0, 2.5), ("lh", -1.3, 0.0)), None),
    ("STAR L", (("lh", -1.0, -0.8), ("rh", 1.0, -0.8), ("lf", -0.9, 2.5)), None),
    ("STAR R", (("lh", -1.0, -0.8), ("rh", 1.0, -0.8), ("rf", 0.9, 2.5)), None),
    ("KNEE R", (("rf", 0.3, 1.9), ("lh", -0.9, -0.6)), None),
    ("KNEE L", (("lf", -0.3, 1.9), ("rh", 0.9, -0.6)), None),
    ("BIG X", (("lh", -1.0, -0.9), ("rh", 1.0, -0.9), ("lf", -0.9, 2.5), ("rf", 0.9, 2.5)), None),
    ("LOW", (("lh", -0.7, 1.3), ("rh", 0.7, 1.3)), None),
    ("LEAN L", (("w", -0.45, 1.0), ("rh", 0.9, -0.8)), None),
    ("LEAN R", (("w", 0.45, 1.0), ("lh", -0.9, -0.8)), None),
    ("SQUAT", (("w", 0.0, 1.45), ("lh", -0.7, 0.8), ("rh", 0.7, 0.8)), None),
    ("SWIPE R", (), ("rh", ((1.2, -0.9), (1.35, -0.3), (1.3, 0.3), (1.0, 0.8)))),
    ("SWIPE L", (), ("lh", ((-1.2, -0.9), (-1.35, -0.3), (-1.3, 0.3), (-1.0, 0.8)))),
    ("RAINBOW R", (), ("rh", ((-0.3, -1.0), (0.1, -1.15), (0.6, -1.05), (1.05, -0.65), (1.3, 0.05)))),
    ("RAINBOW L", (), ("lh", ((0.3, -1.0), (-0.1, -1.15), (-0.6, -1.05), (-1.05, -0.65), (-1.3, 0.05)))),
    ("HIP SWAY", (), ("w", ((-0.4, 1.0), (-0.15, 1.05), (0.15, 1.05), (0.4, 1.0)))),
    ("HIP DIP", (), ("w", ((0.35, 1.0), (0.15, 1.35), (-0.15, 1.35), (-0.35, 1.0)))),
)
DANCE_POINTS = {"perfect": 300, "good": 100}
DANCE_PARTIAL = 25  # MISS: ได้คะแนนปลอบใจต่อเป้าที่แตะแล้ว


def pose_text(targets, drag=None):
    """เป้าของท่า → ข้อความ (contract ใช้ JSON ชั้นเดียว): แตะ = "lh:-0.75:-1.00", ลาก = "rh=1.20:-0.90;1.35:-0.30;..."
    คั่นแต่ละรายการด้วย , เช่น "lh:-0.75:-1.00,rh:0.75:-1.00" """
    items = [f"{part}:{dx:.2f}:{dy:.2f}" for part, dx, dy in targets]
    if drag:
        part, path = drag
        items.append(f"{part}=" + ";".join(f"{dx:.2f}:{dy:.2f}" for dx, dy in path))
    return ",".join(items)


def dance_grade(score, poses):
    """เกรดจากคะแนนเทียบคะแนนเต็ม (PERFECT ทุกท่า ไม่รวมโบนัส combo)"""
    full = DANCE_POINTS["perfect"] * max(1, poses)
    ratio = score / full
    for grade, at in (("S", 1.2), ("A", 0.9), ("B", 0.65), ("C", 0.4)):
        if ratio >= at:
            return grade
    return "D"


@dataclass
class Config:
    calib_s: float = 5.0
    intro_s: float = 2.0             # animation ก่อนนับถอยหลัง
    count_s: float = 3.0             # นับ 3-2-1
    green_s: tuple = (3.0, 6.0)      # สุ่มความยาวไฟเขียวในช่วงนี้ (ผู้เล่นเดาจังหวะไม่ได้)
    transition_s: float = 1.5        # กล้องหัน = ช่วงผ่อนผัน ยังไม่จับ
    red_s: tuple = (3.0, 5.0)
    limit_s: float = 30.0            # เวลาเล่นทั้งรอบ นับจากไฟเขียวแรก (เกม red light)
    sniper_limit_s: float = 60.0     # เวลาเล่นของโหมด sniper นับจากเริ่ม SNIPER
    imu_acc_g: float = 0.3           # ไฟแดง: acc_peak เกินนี้ = ขยับ
    imu_gyro_dps: float = 50.0       # ไฟแดง: gyro_rms เกินนี้ = ขยับ
    imu_samples: int = 2             # ต้องเกินติดกันกี่ค่า (ESP ส่ง 20 ค่า/วินาที)
    imu_grace_s: float = 0.3         # ไม่นับค่าข้อมือช่วงแรกของไฟแดง (ค่าที่วัดตอนหันกล้องอาจมาถึงช้า)
    lives: int = 3
    lock_limit_s: float = 0.5        # sniper: อยู่ในกรอบครบเท่านี้ = lock (engine ตัดสินเอง ไม่ใช้ lock_limit_s ที่ Pi ส่งมา)
    sniper_fire: bool = True         # sniper: True = lock ครบแล้วคนคุมต้องกดปุ่มยิง, False = โดนเองทันทีที่ lock ครบ
    fire_cooldown_s: float = 0.5     # sniper: ยิงสองนัดต้องห่างกันอย่างน้อยเท่านี้ (กดรัวไม่ได้)
    aim_fresh_s: float = 0.5         # sniper: ใช้ข้อมูลเล็งจาก Pi ที่ใหม่กว่านี้เท่านั้นตอนตัดสินว่ายิงโดนไหม
    dodge_acc_g: float = 0.6         # sniper: acc_peak เกินนี้ = หลบ 1 ครั้ง
    dodge_gap_s: float = 0.5         # sniper: หลบสองครั้งต้องห่างกันอย่างน้อยเท่านี้
    require: tuple = DEFAULT_REQUIRE  # อุปกรณ์ที่ต้อง online ก่อนเริ่ม และถ้าหลุดระหว่างเล่นจะยกเลิกรอบ
    # sensor ที่ต้องส่งข้อมูลจริงตอน calibrate ถึงจะเล่นได้ ตัวอื่นเช็กและแสดงผล แต่ใช้ไม่ได้ก็ยังเล่นต่อ
    sensors: tuple = ("camera",)
    drop_failed: bool = True         # IMU ที่ใช้ไม่ได้ตอน calibrate ไม่ใช้ตัดสินในรอบนั้น (กันค่าเพี้ยนทำให้แพ้)
    imu_min_samples: int = 20        # calibrate: ต้องได้ IMU อย่างน้อยกี่ค่า
    camera_fresh_s: float = 2.0      # calibrate: กล้องต้องเห็นผู้เล่นภายในกี่วินาทีล่าสุด
    # เกม 1: "button" = คนคุมกดปุ่ม joystick เปลี่ยนไฟ (เขียว → เตือน transition_s → แดง, แดง → เขียว)
    #         "auto" = สลับเองตามเวลาสุ่ม green_s / red_s
    lights: str = "button"
    judge: tuple = ("camera", "imu")  # ใช้อะไรตัดสินการขยับตอนไฟแดง ("camera",) = กล้องอย่างเดียว
    dance_poses: int = 16            # dance: จำนวนท่าต่อรอบ
    dance_pose_s: float = 3.0        # dance: เวลาแตะเป้าให้ครบต่อท่า
    dance_gap_s: float = 0.8         # dance: พักโชว์ผล (PERFECT / GOOD / MISS) ก่อนท่าถัดไป
    dance_perfect: float = 0.5       # dance: ครบภายในสัดส่วนนี้ของ dance_pose_s = PERFECT
    dance_drag_lead_s: float = 0.8   # dance ท่าลาก: วงเริ่มโผล่ (approach circle หด) ก่อนลูกบอลออกวิ่ง
    dance_drag_slide_s: float = 2.0  # dance ท่าลาก: ลูกบอลวิ่งจากต้นถึงปลายเส้นในเวลานี้
    dance_drag_grace_s: float = 0.4  # dance ท่าลาก: รอผลจาก Pi หลังลูกบอลถึงปลายเส้น
    dance_follow_perfect: float = 0.8  # อยู่บนลูกบอล >= 80% ของทาง = PERFECT
    dance_follow_good: float = 0.5     # >= 50% = GOOD, น้อยกว่า = MISS
    dance_drag_every: int = 3        # ท่าลากโผล่ราว 1 ใน 3 ท่า (0 = ไม่มีท่าลาก)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def motion_ratio(payload):
    """การขยับเทียบเกณฑ์ (1.0 = เกณฑ์) แต่ละรุ่นของสคริปต์ Pi ใช้ชื่อต่างกัน:
    contract = score_ratio, pi_client.py เดิม = score, pi_client.py 28 พ.ย. = motion_score"""
    for key in ("score_ratio", "score", "motion_score"):
        if _number(payload.get(key)):
            return payload[key]
    return None


class Engine:
    def __init__(self, config, publish, clock=time.time, rng=None):
        self.c = config
        self.publish = publish  # publish(topic, body, qos=0, retain=False)
        self.clock = clock
        self.rng = rng or random.Random()
        self.devices = {}
        self.mode = "rlgl"  # โหมดที่เลือกบนหน้าเว็บ (rlgl/game/mode) ใช้กับรอบถัดไป
        self.state = "IDLE"
        self.round_id = None
        self.last_round_id = 0
        self.player_seen_at = None  # เก็บข้ามรอบ: Pi ส่ง heartbeat ตลอด
        self._clear_round()

    def _clear_round(self):
        self.round_mode = self.mode
        self.started = self.play_t0 = self.phase_end = self.red_t0 = None
        self.ended_elapsed = None
        self.next_state_at = self.next_calibration_at = None
        self.calib_t0 = None
        self.failed = []
        self.judge = tuple(self.c.judge)  # ใช้อะไรตัดสินในรอบนี้ (ตัด imu ออกถ้า calibrate แล้ว IMU ใช้ไม่ได้)
        self._clear_sensor_counts()
        self.imu_streak = 0
        self.caught = None      # ข้อความ moved จากกล้องในไฟแดงนี้
        self.imu_moved = False
        self.touched = False
        self.lives, self.hits, self.dodges = self.c.lives, 0, 0
        self.locked = False     # ยิงโดนแล้วต้องรอผู้เล่นหลุดกรอบก่อน (lock_s < limit) ถึงจะโดนนัดถัดไปได้
        self.shots, self.misses = 0, 0
        self.shot_log = []      # ทุกนัดที่ยิง [{"n", "t" (วินาทีจากเริ่มเล่น), "hit", "lock_s"}] ใช้วาด replay
        self.last_shot, self.last_fire = None, None
        self.aim, self.aim_at = None, None
        self.last_dodge = None
        self.dodge_armed = True
        self.dance_order = []   # ลำดับท่าของรอบ (index ใน DANCE_POSES)
        self.pose_n = 0         # ท่าที่กำลังเล่น (เริ่ม 1)
        self.pose_phase = None  # "pose" = กำลังแตะ, "gap" = โชว์ผล
        self.pose_t0 = self.pose_end = None
        self.pose_touched = {}  # ส่วนที่แตะแล้ว → วินาทีจากเริ่มท่า
        self.drag_follow = 0.0  # ท่าลาก: สัดส่วนทางที่อยู่บนลูกบอล (จาก Pi)
        self.score = self.combo = self.max_combo = 0
        self.judged = {"perfect": 0, "good": 0, "miss": 0}
        self.pose_log = []      # [{"n", "t", "pose", "result", "touched", "targets", "time_s", "points"}] ใช้วาด replay
        self.last_judgement = self.last_points = None

    def _clear_sensor_counts(self):
        self.bpm_rest = []
        self.imu_count = 0
        self.distance_count = 0

    # ---------- ข้อความเข้า ----------

    def message(self, topic, payload):
        now = self.clock()
        if topic.startswith(STATUS_PREFIX):
            self._on_status(topic[len(STATUS_PREFIX):], payload.get("status") == "online")
        elif topic == MODE:
            if payload.get("mode") in MODES:
                self.mode = payload["mode"]
        elif topic == BUTTON:
            if payload.get("pressed"):
                self.command("start")
        elif topic == CMD:
            if payload.get("cmd") in ("start", "abort", "touch", "green", "red", "fire"):
                self.command(payload["cmd"])
        elif topic == HEARTRATE:
            bpm = payload.get("bpm")
            if self.state == "CALIBRATE" and _number(bpm) and BPM_MIN <= bpm <= BPM_MAX:
                self.bpm_rest.append(bpm)
        elif topic == DISTANCE:
            if self.state == "CALIBRATE" and _number(payload.get("distance_cm")):
                self.distance_count += 1
        elif topic == VISION:
            self._on_vision(payload, now)
        elif topic == IMU:
            self._on_imu(payload, now)
        elif topic == FINISH:
            # sniper ไม่มีการแตะเส้นชัย: รอดจนหมดเวลา = ชนะ
            if (payload.get("touched") and self._same_round(payload) and self.state in PLAYING
                    and self.round_mode != "sniper"):
                self.touched = True
        elif topic == AIM:
            self._on_aim(payload, now)
        elif topic == DANCE_TOUCH:
            self._on_dance_touch(payload, now)

    def _same_round(self, payload):
        round_id = payload.get("round_id")
        return round_id is None or str(round_id) == str(self.round_id)

    def _on_status(self, device, online):
        self.devices[device] = online
        if online or self.state not in ACTIVE:
            return
        if device in CAMERA_IDS and "pi" in self.c.require and not self._camera_online():
            self._end("ABORTED", "camera_lost")
        elif device in self.c.require and device != "pi":
            self._end("ABORTED", "disconnect")

    def _camera_online(self):
        return any(self.devices.get(device) for device in CAMERA_IDS)

    def _on_vision(self, payload, now):
        if payload.get("player_seen") or payload.get("valid"):
            self.player_seen_at = now
        if (payload.get("event") == "moved" and self.state == "RED_LIGHT" and self._same_round(payload)
                and self.caught is None and "camera" in self.judge):
            self.caught = payload

    def _on_imu(self, payload, now):
        if self.state == "CALIBRATE":
            self.imu_count += 1
            return
        acc, gyro = payload.get("acc_peak"), payload.get("gyro_rms")
        acc = acc if _number(acc) else 0.0
        gyro = gyro if _number(gyro) else 0.0
        if self.state == "RED_LIGHT":
            if "imu" not in self.judge or now - self.red_t0 < self.c.imu_grace_s:
                return
            over = acc > self.c.imu_acc_g or gyro > self.c.imu_gyro_dps
            self.imu_streak = self.imu_streak + 1 if over else 0
            if self.imu_streak >= self.c.imu_samples:
                self.imu_moved = True
        elif self.state == "SNIPER":
            fast = acc >= self.c.dodge_acc_g
            if fast and self.dodge_armed and (self.last_dodge is None or now - self.last_dodge >= self.c.dodge_gap_s):
                self.dodges += 1
                self.last_dodge = now
                self.dodge_armed = False
            elif not fast:
                self.dodge_armed = True

    def _aim_limit(self, payload):
        """เวลาที่ต้องอยู่ในกรอบถึงจะ lock: engine เป็นคนกำหนด (Pi รุ่นเก่าส่ง lock_limit_s 1.0 มา ไม่ใช้ค่านั้น)
        Pi นับ lock_s ต่อไปเรื่อย ๆ ระหว่างอยู่ในกรอบ จึงเทียบกับเกณฑ์ที่สั้นกว่าของ Pi ได้"""
        return self.c.lock_limit_s

    def _on_aim(self, payload, now):
        if self.state != "SNIPER" or not self._same_round(payload) or self.lives <= 0:
            return
        if payload.get("event") == "hit":
            self._log_shot(True, payload.get("lock_s"))
            self._hit()
            return
        self.aim, self.aim_at = payload, now
        lock_s = payload.get("lock_s")
        if not _number(lock_s):
            return
        full = lock_s >= self._aim_limit(payload) - EPS
        if not full:
            self.locked = False  # หลุดกรอบแล้ว → นัดถัดไปโดนได้อีก
        elif not self.c.sniper_fire and not self.locked:
            self.locked = True
            self._log_shot(True, lock_s)
            self._hit()

    def _fire(self):
        """sniper: คนคุมกดปุ่มยิง โดนเมื่อข้อมูลเล็งล่าสุดจาก Pi บอกว่า lock ครบ (และยังไม่ได้ยิงโดน lock นี้)"""
        now = self.clock()
        if self.state != "SNIPER" or self.lives <= 0:
            return False, f"ยิงได้เฉพาะตอน SNIPER (ตอนนี้ {self.state})"
        if not self.c.sniper_fire:
            return False, "โหมดนี้ยิงเองเมื่อ lock ครบ"
        if self.last_fire is not None and now - self.last_fire < self.c.fire_cooldown_s - EPS:
            return False, "กำลัง reload"
        self.last_fire = now
        self.shots += 1
        aim = self.aim
        fresh = aim is not None and now - self.aim_at <= self.c.aim_fresh_s + EPS
        armed = (fresh and aim.get("in_box") and _number(aim.get("lock_s"))
                 and aim["lock_s"] >= self._aim_limit(aim) - EPS and not self.locked)
        self._log_shot(bool(armed), aim.get("lock_s") if fresh else 0.0)
        if armed:
            self.locked = True
            self.last_shot = "hit"
            self._hit()
        else:
            self.misses += 1
            self.last_shot = "miss"
            self._send_state()  # ส่งทันทีให้หน้าเว็บขึ้น MISS
        return True, self.last_shot

    def _log_shot(self, hit, lock_s):
        t = round(self.clock() - self.play_t0, 1) if self.play_t0 is not None else 0.0
        lock = round(lock_s, 2) if _number(lock_s) else None
        self.shot_log.append({"n": len(self.shot_log) + 1, "t": t, "hit": int(hit), "lock_s": lock})

    def _hit(self):
        self.hits += 1
        self.lives -= 1
        self._send_state()  # contract: ส่งทันทีเมื่อโดนยิง

    # ---------- JUST DANCE ----------

    def _pose(self, n=None):
        """(ชื่อ, เป้า) ของท่าที่ n (เริ่ม 1) None = เกินจำนวนท่า"""
        n = self.pose_n if n is None else n
        if not 1 <= n <= len(self.dance_order):
            return None
        return DANCE_POSES[self.dance_order[n - 1]]

    def _dance_begin(self, now):
        count = max(1, int(self.c.dance_poses))
        drags = [i for i, pose in enumerate(DANCE_POSES) if pose[2]]
        touches = [i for i, pose in enumerate(DANCE_POSES) if not pose[2]]
        every = max(0, int(self.c.dance_drag_every))
        order = [0]  # ท่าแรกง่าย ๆ: ยกมือสองข้าง
        while len(order) < count:
            # ท่าลากราว 1 ใน dance_drag_every ท่า (สุ่มตำแหน่ง แต่ไม่ติดกัน) ที่เหลือเป็นท่าแตะ
            drag = every and drags and not DANCE_POSES[order[-1]][2] and self.rng.random() < 1 / every
            pool = drags if drag else touches
            options = [i for i in pool if i != order[-1]] or pool
            order.append(self.rng.choice(options))
        self.dance_order = order
        self._next_pose(now)

    def _is_drag(self, pose=None):
        pose = pose or self._pose()
        return bool(pose and pose[2])

    def _pose_window(self, pose=None):
        if self._is_drag(pose):
            return self.c.dance_drag_lead_s + self.c.dance_drag_slide_s + self.c.dance_drag_grace_s
        return self.c.dance_pose_s

    def _next_pose(self, now):
        self.pose_n += 1
        self.pose_phase = "pose"
        self.pose_t0, self.pose_end = now, now + self._pose_window()
        self.pose_touched = {}
        self.drag_follow = 0.0
        self._send_state()

    def _on_dance_touch(self, payload, now):
        if self.state != "DANCE" or self.pose_phase != "pose" or not self._same_round(payload):
            return
        if payload.get("pose_n") is not None and payload.get("pose_n") != self.pose_n:
            return  # ข้อความของท่าก่อนหน้าที่มาถึงช้า
        pose = self._pose()
        if pose[2]:  # ท่าลาก: Pi บอกสัดส่วนที่ตามลูกบอลทัน และบอกเมื่อลูกบอลถึงปลายเส้น
            follow = payload.get("follow")
            if _number(follow):
                self.drag_follow = max(0.0, min(1.0, float(follow)))
            if payload.get("drag_done"):
                self._judge_pose(now, complete=None)
            return
        wanted = {part for part, _, _ in pose[1]}
        touched = {p.strip() for p in str(payload.get("touched") or "").split(",") if p.strip()}
        new = (touched & wanted) - set(self.pose_touched)
        if not new:
            return
        for part in sorted(new):
            self.pose_touched[part] = round(now - self.pose_t0, 2)
        if set(self.pose_touched) >= wanted:
            self._judge_pose(now, complete=True)
        else:
            self._send_state()  # หน้าเว็บเปลี่ยนเป้าที่แตะแล้วเป็นสีเขียวทันที

    def _judge_pose(self, now, complete):
        """complete = True (แตะครบ) / False (หมดเวลา) / None (ท่าลาก: ตัดสินจาก drag_follow)"""
        pose = self._pose()
        took = now - self.pose_t0
        if complete is None:
            return self._judge_drag(now, pose)
        if complete:
            result = "perfect" if took <= self.c.dance_pose_s * self.c.dance_perfect + EPS else "good"
            self.combo += 1
            self.max_combo = max(self.max_combo, self.combo)
            points = round(DANCE_POINTS[result] * (1 + min(self.combo - 1, 10) / 10))
        else:
            result = "miss"
            self.combo = 0
            points = DANCE_PARTIAL * len(self.pose_touched)
        self.score += points
        self.judged[result] += 1
        self.last_judgement, self.last_points = result, points
        t = round(now - self.play_t0, 1) if self.play_t0 is not None else 0.0
        self.pose_log.append({"n": self.pose_n, "t": t, "pose": pose[0], "result": result, "kind": "touch",
                              "touched": len(self.pose_touched), "targets": len(pose[1]),
                              "time_s": round(took, 2) if complete else None, "points": points})
        self.pose_phase = "gap"
        self.pose_end = now + self.c.dance_gap_s
        self._send_state()

    def _judge_drag(self, now, pose):
        follow = self.drag_follow
        if follow >= self.c.dance_follow_perfect - EPS:
            result = "perfect"
        elif follow >= self.c.dance_follow_good - EPS:
            result = "good"
        else:
            result = "miss"
        if result == "miss":
            self.combo = 0
            points = round(DANCE_PARTIAL * 2 * follow)
        else:
            self.combo += 1
            self.max_combo = max(self.max_combo, self.combo)
            points = round(DANCE_POINTS[result] * (1 + min(self.combo - 1, 10) / 10))
        self.score += points
        self.judged[result] += 1
        self.last_judgement, self.last_points = result, points
        t = round(now - self.play_t0, 1) if self.play_t0 is not None else 0.0
        self.pose_log.append({"n": self.pose_n, "t": t, "pose": pose[0], "result": result, "kind": "drag",
                              "part": pose[2][0], "follow": round(follow, 2), "touched": None, "targets": None,
                              "time_s": None, "points": points})
        self.pose_phase = "gap"
        self.pose_end = now + self.c.dance_gap_s
        self._send_state()

    def _dance_tick(self, now):
        """เดินเวลาของโหมด dance คืน True ถ้ารอบจบแล้ว"""
        if self.pose_end is None or now < self.pose_end - EPS:
            return False
        if self.pose_phase == "pose":
            self._judge_pose(now, complete=None if self._is_drag() else False)
            return False
        if self.pose_n >= len(self.dance_order):
            self._end("WIN", "complete")
            return True
        self._next_pose(now)
        return False

    def _dance_limit(self):
        """เวลาทั้งรอบ: ตามท่าที่สุ่มได้ (ท่าลากยาวกว่าท่าแตะนิดหน่อย) ก่อนเริ่มเล่นประมาณจากท่าแตะ"""
        if self.dance_order:
            return round(sum(self._pose_window(DANCE_POSES[i]) + self.c.dance_gap_s for i in self.dance_order), 1)
        return max(1, int(self.c.dance_poses)) * (self.c.dance_pose_s + self.c.dance_gap_s)

    # ---------- เช็ก sensor ----------

    def _sensor_ok(self, name, now):
        if name == "imu":
            return self.imu_count >= self.c.imu_min_samples
        if name == "heart":
            return bool(self.bpm_rest)
        if name == "camera":
            return self.player_seen_at is not None and now - self.player_seen_at <= self.c.camera_fresh_s
        if name == "distance":
            return self.distance_count > 0
        if name == "touch":  # touch ส่งข้อมูลเฉพาะตอนแตะ จึงเช็กได้แค่ว่า ESP เส้นชัย online
            return bool(self.devices.get(FINISH_ID))
        if name == "station":  # joystick + servo: ESP สถานีเดิม หรือ ESP เส้นชัยที่รวมไว้แล้ว
            return bool(self.devices.get(STATION_ID) or self.devices.get(FINISH_ID))
        return False

    def sensor_checks(self, done):
        """{ชื่อ sensor: ok / wait (ยังไม่ครบ) / fail (calibrate จบแล้วยังไม่ครบ) / off (ไม่บังคับและไม่มีข้อมูล)}"""
        now = self.clock()
        checks = {}
        for name in SENSORS:
            if self._sensor_ok(name, now):
                checks[name] = "ok"
            elif name in self.c.sensors:
                checks[name] = "fail" if done else "wait"
            else:
                checks[name] = "off"
        return checks

    # ---------- คำสั่ง ----------

    def missing(self):
        """อุปกรณ์ที่ต้องมีแต่ยังไม่ online"""
        names = []
        for device in self.c.require:
            ok = self._camera_online() if device == "pi" else self.devices.get(device)
            if not ok:
                names.append(device)
        return names

    def command(self, name):
        """คืน (สำเร็จไหม, round_id หรือเหตุผลที่ทำไม่ได้)"""
        if name == "start":
            return self._press()
        if name == "abort":
            return self.abort("operator")
        if name == "touch":
            self.message(FINISH, {"touched": 1})
            return True, self.round_id
        if name in ("green", "red"):
            return self._light_key(name)
        if name == "fire":
            return self._fire()
        return False, f"ไม่รู้จักคำสั่ง {name}"

    def _press(self):
        """ปุ่มเดียว: เริ่ม calibrate / calibrate ใหม่ / เริ่มนับถอยหลัง ตาม state ตอนนี้"""
        if self.state == "READY":
            self._set("COUNTDOWN", self.c.intro_s + self.c.count_s)
            return True, self.round_id
        if self.state == "SNIPER" and self.c.sniper_fire:
            return self._fire()  # ระหว่าง sniper ปุ่ม joystick = ยิง
        if self.state == "DANCE":
            return False, "กำลังเต้นอยู่ (กด ABORT เพื่อยกเลิกรอบ)"
        if self.state in ("GREEN_LIGHT", "TRANSITION", "RED_LIGHT") and self._button_lights():
            return self._toggle_light()
        if self.state not in ("IDLE", "WIN", "GAME_OVER", "CALIBRATE_FAILED"):
            return False, f"กำลัง {self.state} รอบ {self.round_id} อยู่"
        missing = self.missing()
        if missing:
            return False, "ยังไม่ online: " + ", ".join(missing)
        if self.state == "CALIBRATE_FAILED":
            self._calibrate()  # รอบเดิม: ยังไม่ได้เริ่มเล่น
        else:
            self._begin()
        return True, self.round_id

    def _button_lights(self):
        return self.c.lights == "button" and self.round_mode == "rlgl"

    def _toggle_light(self):
        """ปุ่ม joystick ระหว่างเล่นเกม 1: เขียว → เตือน (เหลือง) → แดง, แดง → เขียว"""
        if self.state == "GREEN_LIGHT":
            self._set("TRANSITION", self.c.transition_s)  # หมดเวลาแล้วเป็นแดงเอง (_next_phase)
            return True, self.round_id
        if self.state == "RED_LIGHT":
            self._set("GREEN_LIGHT")
            return True, self.round_id
        return False, "กำลังเตือนเปลี่ยนเป็นไฟแดง รอสักครู่"

    def _light_key(self, name):
        """ปุ่ม r / g บนคีย์บอร์ด (หรือ rlgl/cmd/game) ใช้แทนปุ่ม joystick แบบระบุสีได้"""
        if not self._button_lights():
            return False, "สลับไฟเองได้เฉพาะเกม 1 ที่ใช้ปุ่มเปลี่ยนไฟ (ไม่ได้เปิดด้วย --auto-lights)"
        if self.state not in ("GREEN_LIGHT", "TRANSITION", "RED_LIGHT"):
            return False, f"ยังไม่ได้เริ่มเล่น (state ตอนนี้ {self.state})"
        if name == "red":
            return self._toggle_light() if self.state == "GREEN_LIGHT" else (True, self.round_id)
        if self.state != "GREEN_LIGHT":
            self._set("GREEN_LIGHT")
        return True, self.round_id

    def abort(self, reason):
        """ยกเลิกรอบที่กำลังเล่น เช่น reason = operator หรือ disconnect (หลุดจาก broker)"""
        if self.state not in ACTIVE:
            return False, "ไม่มีรอบที่กำลังเล่น"
        self._end("ABORTED", reason)
        return True, self.round_id

    def announce(self):
        """ตอนเปิดโปรแกรม: ล้าง state เก่าที่ค้างใน broker (retained)"""
        self.state, self.round_id = "IDLE", None
        self._send_state()

    # ---------- เดินเวลา ----------

    def _begin(self):
        now = self.clock()
        self.round_id = max(int(now), self.last_round_id + 1)  # ตัวเลข ไม่ซ้ำแม้ปิดเปิดโปรแกรมใหม่
        self.last_round_id = self.round_id
        self._clear_round()
        self.started = now
        self._calibrate()

    def _calibrate(self):
        now = self.clock()
        self._clear_sensor_counts()
        self.failed = []
        self.calib_t0 = now
        self.next_calibration_at = now
        self._set("CALIBRATE", self.c.calib_s)

    def _set(self, state, duration=None):
        now = self.clock()
        self.state = state
        self.phase_end = None if duration is None else now + duration
        self.caught, self.imu_moved, self.imu_streak = None, False, 0
        if state == "RED_LIGHT":
            self.red_t0 = now
        self._send_state()

    def tick(self):
        now = self.clock()
        if self.state not in ACTIVE:
            return
        if self.state in PLAYING and self._judge(now):
            return
        if self.phase_end is not None and now >= self.phase_end - EPS:
            self._next_phase()
        elif self.state == "CALIBRATE" and now >= self.next_calibration_at - EPS:
            self._send_calibration(min(1.0, (now - self.calib_t0) / self.c.calib_s), done=False)
            self.next_calibration_at += 0.5
        if now >= self.next_state_at - EPS:
            self._send_state()

    def _judge(self, now):
        """ตัดสินแพ้ชนะ คืน True ถ้ารอบจบแล้ว"""
        if self.state == "DANCE":
            return self._dance_tick(now)
        if self.state == "RED_LIGHT" and (self.caught or self.imu_moved):
            reason = "both" if self.caught and self.imu_moved else "camera" if self.caught else "imu"
            self._end("GAME_OVER", reason)
        elif self.state == "SNIPER" and self.lives <= 0:
            self._end("GAME_OVER", "hits")
        elif self.state == "SNIPER" and now - self.play_t0 >= self._limit() - EPS:
            self._end("WIN", "survived")  # runner รอดครบเวลา
        elif self.touched:
            if self.state == "RED_LIGHT":
                self._end("GAME_OVER", "finish_during_red")
            else:
                self._end("WIN", "touch")
        elif self.play_t0 is not None and now - self.play_t0 >= self._limit() - EPS:
            self._end("GAME_OVER", "timeout")
        else:
            return False
        return True

    def _next_phase(self):
        if self.state == "CALIBRATE":
            checks = self.sensor_checks(done=True)
            self.failed = [name for name in SENSORS if checks[name] == "fail"]
            drop_imu = self.c.drop_failed and checks["imu"] != "ok"
            self.judge = tuple(j for j in self.c.judge if not (drop_imu and j == "imu"))
            self._send_calibration(1.0, done=True, checks=checks)
            self._set("CALIBRATE_FAILED" if self.failed else "READY")
        elif self.state == "COUNTDOWN":
            self.play_t0 = self.clock()
            if self.round_mode == "sniper":
                self._set("SNIPER")
            elif self.round_mode == "dance":
                self.state = "DANCE"
                self.phase_end = None
                self._dance_begin(self.play_t0)
            elif self._button_lights():
                self._set("GREEN_LIGHT")  # ค้างไว้จนคนคุมกดปุ่ม
            else:
                self._set("GREEN_LIGHT", self.rng.uniform(*self.c.green_s))
        elif self.state == "GREEN_LIGHT":
            self._set("TRANSITION", self.c.transition_s)
        elif self.state == "TRANSITION":
            self._set("RED_LIGHT", None if self._button_lights() else self.rng.uniform(*self.c.red_s))
        elif self.state == "RED_LIGHT":
            self._set("GREEN_LIGHT", self.rng.uniform(*self.c.green_s))

    def _limit(self):
        """เวลาเล่นของรอบนี้: sniper ใช้ sniper_limit_s, red light ใช้ limit_s"""
        mode = self.round_mode if self.round_id else self.mode
        if mode == "dance":
            return self._dance_limit()
        return self.c.sniper_limit_s if mode == "sniper" else self.c.limit_s

    def _elapsed(self):
        if self.ended_elapsed is not None:
            return self.ended_elapsed
        if self.play_t0 is None:
            return 0.0
        return min(self.clock() - self.play_t0, self._limit())

    # ---------- ข้อความออก ----------

    def _send_state(self, **extra):
        now = self.clock()
        body = {"round_id": self.round_id, "mode": self.round_mode if self.round_id else self.mode,
                "state": self.state, "remaining_s": max(0, round(self._limit() - self._elapsed())),
                "limit_s": self._limit()}
        if self.round_id and self.round_mode == "sniper":
            body.update(lives=self.lives, hits=self.hits, dodges=self.dodges)
            if self.c.sniper_fire:
                body.update(shots=self.shots, misses=self.misses, last_shot=self.last_shot)
            if self.shot_log:
                body["last_shot_t"] = self.shot_log[-1]["t"]
            body.update(lock_limit_s=self.c.lock_limit_s, fire_cooldown_s=self.c.fire_cooldown_s)
        if self.round_id and self.round_mode == "dance":
            body.update(self._dance_fields(now))
        if self.state == "COUNTDOWN":
            # หน้าเว็บใช้ starts_in_s คำนวณเวลาไฟเขียว: intro_s แรกเป็น animation แล้วนับ count_s ถอยหลัง
            body.update(starts_in_s=round(max(0.0, self.phase_end - now), 1), intro_s=self.c.intro_s,
                        count_s=self.c.count_s)
        if self.state == "CALIBRATE_FAILED":
            body["failed"] = ",".join(self.failed)
        body.update(extra)
        self.publish(STATE, body, qos=1, retain=True)
        self.next_state_at = now + 1.0

    def _dance_fields(self, now):
        body = {"score": self.score, "combo": self.combo, "max_combo": self.max_combo,
                "perfect": self.judged["perfect"], "good": self.judged["good"], "miss": self.judged["miss"],
                "poses_total": max(1, int(self.c.dance_poses)), "pose_s": self.c.dance_pose_s,
                "pose_gap_s": self.c.dance_gap_s, "perfect_s": round(self.c.dance_pose_s * self.c.dance_perfect, 2)}
        pose = self._pose() if self.state == "DANCE" else None
        if pose:
            wanted = [part for part, _, _ in pose[1]]
            body.update(pose_n=self.pose_n, pose_name=pose[0], pose=pose_text(pose[1], pose[2]), phase=self.pose_phase,
                        pose_kind="drag" if pose[2] else "touch", pose_window_s=round(self._pose_window(pose), 2),
                        pose_left_s=round(max(0.0, self.pose_end - now), 2) if self.pose_end else 0.0,
                        touched=",".join(p for p in wanted if p in self.pose_touched))
            if pose[2]:
                body.update(drag_lead_s=self.c.dance_drag_lead_s, drag_slide_s=self.c.dance_drag_slide_s,
                            follow=round(self.drag_follow, 2))
            for k in (1, 2):  # ท่าถัดไปสองท่า (หน้าเว็บโชว์ NEXT)
                nxt = self._pose(self.pose_n + k)
                body[f"next{k}"] = pose_text(nxt[1], nxt[2]) if nxt else ""
        if self.last_judgement:
            body.update(last_judgement=self.last_judgement, last_points=self.last_points,
                        last_pose_n=self.pose_log[-1]["n"] if self.pose_log else None)
        return body

    def _send_calibration(self, progress, done, checks=None):
        now = self.clock()
        checks = checks or self.sensor_checks(done=False)
        seen = self.player_seen_at is not None and now - self.player_seen_at <= self.c.camera_fresh_s
        elapsed = round(progress * self.c.calib_s, 1)
        body = {"round_id": self.round_id, "progress": round(progress, 2), "player_detected": int(seen),
                "camera_baseline_s": elapsed, "imu_baseline_s": elapsed, "baseline_s": self.c.calib_s,
                "done": int(done), "required": ",".join(self.c.sensors)}
        body.update({f"check_{name}": status for name, status in checks.items()})
        if done:
            failed = [name for name in SENSORS if checks[name] == "fail"]
            skipped = [name for name in SENSORS if checks[name] == "off"]  # ไม่บังคับและใช้ไม่ได้: เล่นต่อโดยไม่ใช้
            body.update(ok=int(not failed), failed=",".join(failed), skipped=",".join(skipped))
        self.publish(CALIBRATION, body)

    def _end(self, result, reason):
        now = self.clock()
        self.ended_elapsed = round(self._elapsed(), 1)
        body = {"round_id": self.round_id, "mode": self.round_mode, "result": result, "reason": reason,
                "started_at": int(self.started * 1000), "ended_at": int(now * 1000),
                "duration_s": self.ended_elapsed, "cause": reason}  # cause = ชื่อที่ pi_client.py อ่าน
        if self.bpm_rest:
            body["bpm_rest"] = round(sum(self.bpm_rest) / len(self.bpm_rest))
        if self.state == "RED_LIGHT" and reason in ("camera", "imu", "both"):
            body["caught_red_s"] = round(now - self.red_t0, 1)
        if self.caught and reason in ("camera", "both"):
            part, score = self.caught.get("part"), motion_ratio(self.caught)
            if part:
                body["caught_part"] = body["part"] = part
            if _number(score):
                body["caught_score_ratio"] = body["score"] = round(score, 2)
        if self.round_mode == "dance":
            done = len(self.pose_log)
            body.update(score=self.score, perfect=self.judged["perfect"], good=self.judged["good"],
                        misses=self.judged["miss"], max_combo=self.max_combo, poses=done,
                        poses_total=max(1, int(self.c.dance_poses)), limit_s=self._dance_limit(),
                        grade=dance_grade(self.score, done), pose_log=list(self.pose_log))
        if self.round_mode == "sniper":
            body.update(hits=self.hits, dodges=self.dodges, lives_left=self.lives, limit_s=self._limit(),
                        shots=self.shots if self.c.sniper_fire else len(self.shot_log),
                        misses=self.misses, shot_log=list(self.shot_log))
        # ส่งผลก่อน state สุดท้าย: pi_client.py อ่านผลล่าสุดตอนได้ state GAME_OVER / WIN
        self.publish(RESULT, body, qos=1)
        self.phase_end = None
        # WIN / GAME_OVER ค้างไว้ (หน้าเว็บแสดงผลจนกว่าจะกด PLAY AGAIN หรือรอบใหม่เริ่ม) ยกเลิกรอบกลับ IDLE
        self.state = "IDLE" if result == "ABORTED" else result
        self._send_state(result=result, reason=reason)
