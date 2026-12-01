"""
pi_client.py: งานฝั่ง Pi (gateway) สำหรับโหมด RLGL
    กล้อง → MediaPipe Pose → motion_detector → MQTT  rlgl/gateway/vision
                                             → HTTP  ภาพสด MJPEG (มีโครงร่าง + จุดที่ขยับ)
    และฟัง rlgl/game/state จาก Game Engine เพื่อรู้ว่าเมื่อไหร่ calibrate / เริ่มจับไฟแดง

บน Pi จริง (ในโฟลเดอร์ pi/):  python3 pi_client.py --backend http://<IP laptop>:8000
    broker อยู่บน Pi เอง (--broker ค่าเริ่มต้น localhost), กล้อง CSI เป็นค่าเริ่มต้น
    ภาพสด: http://<IP Pi>:8000/stream   สถานะ: http://<IP Pi>:8000/status
    state ของเกมมาจาก game engine บน laptop (laptop/engine)

ทดสอบบน laptop ด้วยเว็บแคม: python pi_client.py --source 0 --broker <IP Pi>
ไม่มี broker ก็ลองได้:        python pi_client.py --source 0 --sim   (สลับไฟเองในเครื่อง ไม่ส่ง MQTT)

ข้อความที่ส่ง (ตาม docs/mqtt-contract.md: JSON ชั้นเดียว, จริง/เท็จ = 1/0, ทุกข้อความมี device_id, seq, ts, round_id):
    rlgl/gateway/vision  QoS 0  ทุกเฟรมช่วง RED_LIGHT: motion_score, confidence, fps, inference_ms
                                (+ moved, part, joint, joint_x, joint_y, valid, n_joints)
                         QoS 1  event="moved" ตอนจับได้ครั้งแรกของรอบ / event="calibrated" ตอน calibrate เสร็จ
                         QoS 0  นอกไฟแดงส่งสรุป fps ทุก 1 วินาที (event="heartbeat")
    rlgl/gateway/progress QoS 0 เกม 1: ระยะของผู้เล่นจากกล้อง (แทน ultrasonic) ~5 ครั้ง/วินาที ตลอดเกมที่เห็นตัว (--distance-states):
                                distance_cm (เหลืออีกกี่ cm ถึงเส้นชัย), progress (0 = เส้นเริ่ม, 1 = เส้นชัย), scale, source="camera"
                         QoS 1  ตอน calibrate เสร็จ: distance_cm = --track-cm, progress 0 (ตำแหน่งตอน calibrate = เส้นเริ่ม)
    rlgl/gateway/replay  QoS 1  ส่งคลิปของรอบสำเร็จแล้ว: round_id, video_url, moved_at (วินาทีในคลิปที่กล้องจับได้ว่าขยับ, null = ไม่ได้แพ้เพราะกล้อง),
                                ended_at (วินาทีในคลิปที่เกมจบ), duration, result, reason, part, joint, motion_score,
                                clip_started_at / moved_ts (epoch ms)  → หน้าเว็บตั้ง video.currentTime = moved_at ได้เลย
    rlgl/sniper/aim      QoS 0  โหมด Sniper (state SNIPER) ~10 ครั้ง/วินาที: in_box (1/0 = crosshair แตะตัวอยู่), lock_s, lock_limit_s,
                                offset_px (อีกกี่ px ถึงแตะตัว), part (head / torso / left_arm / right_arm / left_leg / right_leg),
                                player_seen, x, y (จุดกลางลำตัว 0-1), locked (1 = lock ครบเวลา พร้อมยิง), mode ("body"),
                                hit_margin (0.15), margin_px, dist_px  · --aim-mode box แบบเดิมส่ง box_w, box_h แทน
                                โดน = crosshair กลางภาพแตะหัว ลำตัว แขน หรือขา (เผื่อ 15% ของความยาวลำตัว) ต่อเนื่องครบ lock_limit_s
                                ภาพสดระบายพื้นที่ที่ยิงโดนได้บนตัว: เขียว = ยังไม่แตะ, เหลือง = กำลังนับ, แดง = lock ครบ
                                ยิง: คนคุมกดปุ่ม joystick → game engine ดูข้อความนี้ล่าสุด lock ครบ = โดน ไม่ครบ = พลาด
                                (engine --auto-fire = โดนเองเมื่อ lock ครบ) โดนแล้วต้องหลุดก่อนถึงโดนนัดถัดไป
    rlgl/dance/touch     QoS 0  โหมด JUST DANCE (state DANCE) ~10 ครั้ง/วินาที และทันทีที่แตะเป้าใหม่: pose_n, touched ("lh,rf" = เป้าที่แตะแล้ว),
                                targets ("lh:x:y:r,..." ตำแหน่งเป้าบนภาพที่กลับซ้าย-ขวาแล้ว 0-1, r = รัศมีเทียบความกว้างภาพ), player_seen
                                ท่าลาก (slider): drag ("rh;r;x:y;x:y;..." เส้นทางบนภาพที่กลับแล้ว), follow (0-1 สัดส่วนที่อยู่บนลูกบอล),
                                on (1 = อยู่บนลูกบอลตอนนี้), drag_done (1 = ลูกบอลถึงปลายเส้น → engine ตัดสินท่านี้ทันที)
                                ภาพทั้งรอบ dance กลับซ้าย-ขวาเหมือนกระจก (หน้าเว็บไม่ต้องกลับอีก) คลิปวาดเป้า + ผลแต่ละท่าลงภาพ
    rlgl/status/<device_id>  QoS 1 retain  status = online / offline (offline ส่งโดย broker อัตโนมัติถ้าหลุด = LWT)
รับ:
    rlgl/game/state      {"state": "CALIBRATE" | "GREEN_LIGHT" | "TRANSITION" | "RED_LIGHT" | "WIN" | "GAME_OVER" | "IDLE", "round_id": "r012"}
                         Game Engine ต้องส่ง RED_LIGHT หลังหมดช่วงผ่อนผันแล้ว (Pi เริ่มเก็บท่าตั้งต้นทันทีที่ได้รับ)
    rlgl/game/result     {"result": "GAME_OVER" | "WIN", "reason": "camera" | ..., "round_id": "r012"}

ภาพสด (HTTP บน Pi, ให้หน้าเว็บฝังได้ เช่นตอน calibrate ให้ผู้เล่นเห็นว่ากล้องเห็นตัวไหม):
    GET http://<IP Pi>:8000/stream        MJPEG ต่อเนื่อง (มีโครงร่าง)  ใช้ <img src="http://<IP Pi>:8000/stream">
    GET http://<IP Pi>:8000/snapshot.jpg  ภาพเดียวล่าสุด
    GET http://<IP Pi>:8000/status        JSON: state, player_seen, visible_joints, calib_frames, fps, ...
    และ MQTT rlgl/gateway/vision event="heartbeat" (ทุก 0.5 วิตอน CALIBRATE): player_seen, visible_joints, calib_frames

คลิปรีเพลย์ (HTTP) รอบละ 1 คลิป:
    --clip full  (ค่าเริ่มต้น) อัดทั้งเกมลงไฟล์ระหว่างเล่น พอ GAME_OVER / WIN อัดต่ออีก --post วินาทีแล้วส่ง
    --clip short คลิป --pre วินาทีก่อนขยับ + --post วินาทีหลังขยับ ส่งทันทีที่จับได้
    ไฟล์อยู่ใน captures/replays/ (วิดีโอ + .json สีไฟรายเฟรม / moved_at) แล้วส่งไปที่:
      --backend    backend ของเว็บ: POST <backend>/clips  (round_id, video = MP4 H.264, meta = .json) ตาม docs/mqtt-contract.md
                   backend จะประกาศ rlgl/game/media ให้หน้าเว็บเอง  ส่งไม่ได้ → เก็บไฟล์ไว้และลองใหม่เรื่อยๆ
      --replay-url replay_server.py (ตัวทดสอบ มีหน้าดู timeline) แล้วแจ้ง rlgl/gateway/replay
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import queue
from collections import deque
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlparse

import cv2
import numpy as np

from motion_detector import JOINTS, DetectorConfig, MotionDetector
from test_motion import MediaPipePose, draw_mp_all, put

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None

STATE_COLOR = {"GREEN_LIGHT": (0, 200, 0), "TRANSITION": (0, 200, 255), "RED_LIGHT": (0, 0, 255),
               "CALIBRATE": (255, 160, 0), "GAME_OVER": (0, 0, 255), "WIN": (0, 200, 0), "SNIPER": (60, 60, 220),
               "DANCE": (200, 80, 180)}


# ---------------------------------------------------------------- camera
class Camera:
    """picam = กล้อง CSI บน Pi (picamera2), ตัวเลข = เว็บแคม/USB, ชื่อไฟล์ = เล่นวิดีโอวนซ้ำแทนกล้อง (ไว้ทดสอบ)"""

    def __init__(self, source, w, h):
        self.picam = self.cap = None
        self.file, self.fps, self.t_start, self.n = False, 15.0, None, 0
        if source != "picam" and not str(source).isdigit():
            if not os.path.exists(source):
                raise RuntimeError(f"ไม่พบไฟล์วิดีโอ {source}")
            self.cap = cv2.VideoCapture(source)
            if not self.cap.isOpened():
                raise RuntimeError(f"เปิดไฟล์วิดีโอ {source} ไม่ได้")
            self.file = True
            fps = self.cap.get(cv2.CAP_PROP_FPS) or 0
            # ไฟล์ .webm บางไฟล์บอก fps ผิด (เช่น 1000) → ใช้เวลาของแต่ละเฟรมในไฟล์แทน ถ้าไม่มีค่อยใช้ fps
            self.fps = fps if 1 <= fps <= 60 else 15.0
            print(f"ใช้ไฟล์วิดีโอแทนกล้อง: {source} (ไฟล์บอก {fps:.1f} fps, เล่นตามเวลาในไฟล์ วนซ้ำ)")
            return
        if source == "picam":
            from picamera2 import Picamera2
            self.picam = Picamera2()
            self.picam.configure(self.picam.create_video_configuration(main={"size": (w, h), "format": "RGB888"}))
            self.picam.start()
            time.sleep(1.0)
        else:
            backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
            self.cap = cv2.VideoCapture(int(source), backend)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            if not self.cap.isOpened():
                raise RuntimeError(f"เปิดกล้อง {source} ไม่ได้ ลอง --source 1")

    def read(self):
        if self.picam is not None:
            return self.picam.capture_array()
        if self.file:
            return self._read_file()
        ok, f = self.cap.read()
        return f if ok else None

    def _read_file(self):
        """เล่นไฟล์ให้เหมือนกล้องจริง: ภาพที่ได้ตรงกับเวลาจริงเสมอ
        ประมวลผลไม่ทัน → ข้ามเฟรม (กล้องจริงก็ทิ้งเฟรม), เร็วเกิน → รอ  ไม่อย่างนั้นคลิปที่อัดจะเร็วหรือช้ากว่าจริง"""
        if self.t_start is None:
            self.t_start = time.perf_counter()
        elapsed = time.perf_counter() - self.t_start
        f = None
        while True:
            ok, fr = self.cap.read()
            if not ok:  # จบไฟล์ → วนกลับต้นไฟล์
                if f is not None:
                    return f
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                self.t_start, self.n, elapsed = time.perf_counter(), 0, 0.0
                ok, fr = self.cap.read()
                if not ok:
                    return None
            self.n += 1
            ts = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if ts <= 0 and self.n > 1:
                ts = (self.n - 1) / self.fps
            f = fr
            if ts >= elapsed - 0.5 / self.fps:  # เฟรมนี้ถึงเวลาแล้ว (หรือยังไม่ถึง → รอ)
                wait = ts - elapsed
                if wait > 0:
                    time.sleep(wait)
                return f

    def close(self):
        if self.picam is not None:
            self.picam.stop()
        if self.cap is not None:
            self.cap.release()


# ---------------------------------------------------------------- MQTT
class Link:
    """ห่อ paho-mqtt: ใส่ device_id/seq/ts ให้ทุกข้อความ, ตั้ง LWT, รับ game state"""

    def __init__(self, args):
        self.dev, self.seq, self.round_id = args.device_id, 0, None
        self.latest_state, self.latest_result, self.lock = None, None, threading.Lock()
        self.connected, self.cli = False, None
        if args.sim or mqtt is None:
            if mqtt is None and not args.sim:
                print("ไม่พบ paho-mqtt (pip install paho-mqtt) ทำงานแบบไม่ส่ง MQTT")
            return
        cid = f"{self.dev}-{os.getpid()}"
        try:
            self.cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
        except AttributeError:  # paho-mqtt 1.x
            self.cli = mqtt.Client(client_id=cid)
        self.status_topic = f"rlgl/status/{self.dev}"
        if args.mqtt_user:
            self.cli.username_pw_set(args.mqtt_user, args.mqtt_pass or None)
        self.cli.will_set(self.status_topic, self._wrap({"status": "offline"}), qos=1, retain=True)
        self.cli.on_connect = self._on_connect
        self.cli.on_disconnect = lambda *a: setattr(self, "connected", False)
        self.cli.on_message = self._on_message
        self.cli.reconnect_delay_set(1, 5)
        self.cli.connect_async(args.broker, args.port, keepalive=10)
        self.cli.loop_start()
        print(f"MQTT → {args.broker}:{args.port} as {cid}")

    def _wrap(self, data):
        self.seq += 1
        return json.dumps({"device_id": self.dev, "seq": self.seq, "ts": int(time.time() * 1000),
                           "round_id": self.round_id, **data}, ensure_ascii=False)

    def _on_connect(self, c, *args):
        self.connected = True
        c.subscribe([("rlgl/game/state", 1), ("rlgl/game/result", 1)])
        c.publish(self.status_topic, self._wrap({"status": "online"}), qos=1, retain=True)
        print("MQTT connected")

    def _on_message(self, c, u, msg):
        try:
            data = json.loads(msg.payload)
        except ValueError:
            return
        with self.lock:
            if msg.topic == "rlgl/game/result":
                self.latest_result = data
            else:
                self.latest_state = data

    def take_result(self):
        with self.lock:
            r, self.latest_result = self.latest_result, None
        return r

    def take_state(self):
        with self.lock:
            s, self.latest_state = self.latest_state, None
        return s

    def publish(self, topic, data, qos=0):
        if self.cli is not None:
            self.cli.publish(topic, self._wrap(data), qos=qos)

    def close(self):
        if self.cli is not None:
            self.cli.publish(self.status_topic, self._wrap({"status": "offline"}), qos=1, retain=True).wait_for_publish(2)
            self.cli.loop_stop()
            self.cli.disconnect()


class SniperAim:
    """โหมด Sniper: คนคุม joystick หันกล้องเล็งผู้เล่น แล้วกดปุ่มยิง game engine เป็นคนตัดสินว่าโดนไหม Pi แค่รายงานว่า lock อยู่ไหม

    mode="body" (ค่าเริ่มต้น): crosshair กลางภาพต้อง "แตะตัว" ผู้เล่นต่อเนื่องครบ limit วินาที = lock (กดยิงตอนนี้ = โดน)
        ส่วนที่ยิงโดนได้ (hit_zones): ลำตัว = รูปสี่เหลี่ยมไหล่-สะโพก, หัว = วงกลม, คอ, แขน = ไหล่-ศอก-ข้อมือ, ขา = สะโพก-เข่า-ข้อเท้า
        เผื่อระยะ margin = 15% ของความยาวลำตัวรอบทุกส่วน (คิดตามขนาดตัวในภาพ ยืนใกล้หรือไกลก็ยากเท่ากัน) ทุกส่วนโดน = หัก 1 ชีวิตเท่ากัน
        ใช้เฉพาะจุดที่โมเดลมั่นใจ >= min_conf ส่วนที่มองไม่เห็นยิงไม่โดน
    mode="box" (แบบเดิม): จุดกลางลำตัวอยู่ใน hit box กลางภาพ กว้าง box_w สูง box_h ของภาพ
    หลุดหรือมองไม่เห็นตัวสั้นๆ ไม่เกิน grace วินาที ไม่รีเซ็ตเวลา (กันโมเดลพลาดบางเฟรม) แต่เวลาก็ไม่เดินต่อ"""
    TORSO = [JOINTS.index(n) for n in ("l_shoulder", "r_shoulder", "l_hip", "r_hip")]
    HEAD = [JOINTS.index(n) for n in ("nose", "l_eye", "r_eye", "l_ear", "r_ear")]
    BODY = [JOINTS.index(n) for n in ("l_shoulder", "r_shoulder", "r_hip", "l_hip")]  # เรียงรอบรูป
    SHOULDERS = [JOINTS.index(n) for n in ("l_shoulder", "r_shoulder")]
    HIPS = [JOINTS.index(n) for n in ("l_hip", "r_hip")]
    LIMBS = tuple((part, [JOINTS.index(n) for n in names]) for part, names in (
        ("left_arm", ("l_shoulder", "l_elbow", "l_wrist")), ("right_arm", ("r_shoulder", "r_elbow", "r_wrist")),
        ("left_leg", ("l_hip", "l_knee", "l_ankle")), ("right_leg", ("r_hip", "r_knee", "r_ankle"))))
    HEAD_R = 0.22        # รัศมีหัว = 22% ของความยาวลำตัว (ถ้าจุดบนหัวกระจายกว้างกว่านี้ใช้ค่านั้น)
    ZONE_COLOR = {"idle": (80, 220, 80), "aim": (0, 200, 255), "locked": (0, 0, 255)}  # BGR: เขียว / เหลือง / แดง

    def __init__(self, box_w=0.22, box_h=0.34, limit=0.5, grace=0.25, rate_hz=10.0, min_conf=0.5,
                 mode="body", margin=0.15, min_margin_px=6.0):
        self.box_w, self.box_h, self.limit, self.grace = box_w, box_h, limit, grace
        self.period, self.min_conf = 1.0 / rate_hz, min_conf
        self.mode, self.margin, self.min_margin_px = mode, margin, min_margin_px
        self.reset()

    def reset(self):
        self.lock_t0 = self.last_in = None
        self.lock_s, self.in_box, self.locked, self.hits = 0.0, False, False, 0  # hits = ค่าจาก game engine
        self.point = self.part = None
        self.offset_px = None
        self.zones = None
        self.shots = 0
        self.next_pub = 0.0
        self.last = None

    def body_point(self, cur):
        """จุดกลางตัว: กลางลำตัว (ไหล่ + สะโพกที่เห็น) ถ้าไม่เห็นลำตัวใช้หัว คืน (x, y, part) หน่วยพิกเซล"""
        if cur is None:
            return None
        xy, conf = np.asarray(cur[0], float), np.asarray(cur[1], float)
        for idx, part in ((self.TORSO, "torso"), (self.HEAD, "head")):
            ok = [j for j in idx if conf[j] >= self.min_conf]
            if len(ok) >= (2 if part == "torso" else 1):
                x, y = xy[ok].mean(axis=0)
                return float(x), float(y), part
        return None

    def body_scale(self, xy, ok):
        """ความยาวลำตัวในภาพ (px) ใช้เทียบขนาดตัว: กลางไหล่ → กลางสะโพก, ไม่เห็นสะโพกใช้ความกว้างไหล่ x 1.6,
        ไม่เห็นทั้งคู่ใช้ 35% ของความสูงจุดที่เห็น"""
        sh = [j for j in self.SHOULDERS if ok[j]]
        hp = [j for j in self.HIPS if ok[j]]
        if sh and hp:
            return float(np.linalg.norm(xy[sh].mean(axis=0) - xy[hp].mean(axis=0)))
        if len(sh) == 2:
            return float(np.linalg.norm(xy[sh[0]] - xy[sh[1]]) * 1.6)
        seen = xy[ok]
        if len(seen) >= 2:
            return float(np.ptp(seen[:, 1]) * 0.35)
        return 0.0

    def hit_zones(self, cur):
        """ส่วนของร่างกายที่ยิงโดนได้ คืน {"r": margin px, "polys": [(part, จุด)], "segs": [(part, a, b)],
        "circles": [(part, กลาง, รัศมี)]} หรือ None ถ้าไม่เห็นตัว (รูปทรงยังไม่รวม margin)"""
        if cur is None:
            return None
        xy, conf = np.asarray(cur[0], float), np.asarray(cur[1], float)
        ok = conf >= self.min_conf
        if not ok.any():
            return None
        scale = self.body_scale(xy, ok)
        zones = {"r": max(self.min_margin_px, self.margin * scale), "polys": [], "segs": [], "circles": []}
        body = [j for j in self.BODY if ok[j]]
        if len(body) >= 3:
            zones["polys"].append(("torso", xy[body]))
        elif len(body) == 2:
            zones["segs"].append(("torso", xy[body[0]], xy[body[1]]))
        elif len(body) == 1:
            zones["circles"].append(("torso", xy[body[0]], 0.0))
        head = [j for j in self.HEAD if ok[j]]
        if head:
            c = xy[head].mean(axis=0)
            spread = max(float(np.linalg.norm(xy[j] - c)) for j in head)
            zones["circles"].append(("head", c, max(self.HEAD_R * scale, spread)))
            sh = [j for j in self.SHOULDERS if ok[j]]
            if sh:  # คอ: กลางไหล่ → กลางหัว (นับเป็นลำตัว)
                zones["segs"].append(("torso", xy[sh].mean(axis=0), c))
        for part, chain in self.LIMBS:
            for a, b in zip(chain, chain[1:]):
                if ok[a] and ok[b]:
                    zones["segs"].append((part, xy[a], xy[b]))
        return zones

    @staticmethod
    def _seg_dist(p, a, b):
        ab = b - a
        t = 0.0 if not ab.any() else float(np.clip(np.dot(p - a, ab) / np.dot(ab, ab), 0.0, 1.0))
        return float(np.linalg.norm(p - (a + t * ab)))

    def nearest(self, zones, p):
        """ระยะจากจุด p ถึงขอบส่วนที่ใกล้ที่สุด (0 = อยู่บนตัว ยังไม่รวม margin) คืน (ระยะ px, part)"""
        best = (float("inf"), None)
        for part, c, r in zones["circles"]:  # หัวก่อน: ถ้าระยะเท่ากับคอ ให้นับเป็นหัว
            best = min(best, (max(0.0, float(np.linalg.norm(p - c)) - r), part), key=lambda x: x[0])
        for part, pts in zones["polys"]:
            hull = cv2.convexHull(np.asarray(pts, np.float32))
            d = -cv2.pointPolygonTest(hull, (float(p[0]), float(p[1])), True)  # บวก = อยู่นอกรูป
            best = min(best, (max(0.0, d), part), key=lambda x: x[0])
        for part, a, b in zones["segs"]:
            best = min(best, (self._seg_dist(p, a, b), part), key=lambda x: x[0])
        return best

    def update(self, t, cur, shape):
        """เรียกทุกเฟรมตอน SNIPER คืน (ข้อความที่ควรส่งตอนนี้ หรือ None, เพิ่ง lock ครบไหม)"""
        h, w = shape[:2]
        p = self.body_point(cur)
        was_in = self.in_box
        self.zones = self.hit_zones(cur) if self.mode == "body" else None
        dist = None
        if p is None:
            self.point = self.part = self.offset_px = None
            inside = False
        elif self.mode == "body":
            self.point = (p[0], p[1])
            if self.zones is None:
                self.part, self.offset_px, inside = None, None, False
            else:
                d, self.part = self.nearest(self.zones, np.array([w / 2, h / 2], float))
                dist = d
                self.offset_px = max(0.0, d - self.zones["r"])  # เหลืออีกกี่ px ถึงจะแตะตัว
                inside = d <= self.zones["r"]
        else:
            x, y, part = p
            self.point, self.part = (x, y), part
            self.offset_px = float(np.hypot(x - w / 2, y - h / 2))
            inside = abs(x - w / 2) <= self.box_w * w / 2 and abs(y - h / 2) <= self.box_h * h / 2
        if inside:
            if self.lock_t0 is None:
                self.lock_t0 = t
            self.last_in = t
            self.lock_s = t - self.lock_t0
        elif self.lock_t0 is not None and t - self.last_in > self.grace:
            self.lock_t0, self.lock_s = None, 0.0   # หลุดจริง → เริ่มนับใหม่ และพร้อมโดนยิงครั้งถัดไป
            self.locked = False
        self.in_box = inside
        just_hit = False  # = เพิ่ง lock ครบ (พร้อมยิง)
        if self.lock_s >= self.limit and not self.locked:
            self.locked, just_hit = True, True
        msg = {"in_box": int(inside), "lock_s": round(self.lock_s, 2), "lock_limit_s": self.limit,
               "offset_px": None if self.offset_px is None else round(self.offset_px),
               "part": self.part, "player_seen": int(p is not None), "locked": int(self.locked),
               "x": None if p is None else round(p[0] / w, 3), "y": None if p is None else round(p[1] / h, 3),
               "mode": self.mode}
        if self.mode == "body":
            msg["hit_margin"] = self.margin
            msg["margin_px"] = None if self.zones is None else round(self.zones["r"], 1)
            msg["dist_px"] = None if dist is None else round(dist, 1)
        else:
            msg["box_w"], msg["box_h"] = self.box_w, self.box_h
        self.last = msg
        if t >= self.next_pub or inside != was_in or just_hit:  # ส่งตามรอบ + ทันทีที่แตะ/หลุดหรือครบเวลา
            self.next_pub = t + self.period
            return msg, just_hit
        return None, just_hit

    def zone_mask(self, shape):
        """ภาพขาวดำของพื้นที่ที่ยิงโดนได้ (รวม margin แล้ว) ขนาดเท่าภาพ"""
        mask = np.zeros(shape[:2], np.uint8)
        z = self.zones
        if z is None:
            return mask
        r = max(1, int(round(z["r"])))
        for _, pts in z["polys"]:
            hull = cv2.convexHull(np.asarray(pts, np.float32)).astype(np.int32)
            cv2.fillPoly(mask, [hull], 255)
            cv2.polylines(mask, [hull], True, 255, 2 * r, cv2.LINE_8)
            for q in hull[:, 0]:
                cv2.circle(mask, (int(q[0]), int(q[1])), r, 255, -1)
        for _, a, b in z["segs"]:
            pa, pb = (int(round(a[0])), int(round(a[1]))), (int(round(b[0])), int(round(b[1])))
            cv2.line(mask, pa, pb, 255, 2 * r, cv2.LINE_8)
            cv2.circle(mask, pa, r, 255, -1)
            cv2.circle(mask, pb, r, 255, -1)
        for _, c, rad in z["circles"]:
            cv2.circle(mask, (int(round(c[0])), int(round(c[1]))), int(round(rad)) + r, 255, -1)
        return mask

    def draw_zones(self, img, alpha=0.32):
        """ระบายพื้นที่ที่ยิงโดนได้บนตัวผู้เล่น (เขียว = ยังไม่แตะ, เหลือง = crosshair แตะตัวกำลังนับ, แดง = lock ครบ ยิงได้)
        วาดก่อนโครงร่าง ใช้ทั้งภาพสดและคลิป"""
        if self.mode != "body" or self.zones is None:
            return
        mask = self.zone_mask(img.shape)
        on = mask > 0
        if not on.any():
            return
        color = self.ZONE_COLOR["locked" if self.locked else "aim" if self.in_box else "idle"]
        img[on] = (img[on] * (1 - alpha) + np.array(color, float) * alpha).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(img, contours, -1, color, 2, cv2.LINE_AA)

    def draw(self, img, show_box=True):
        """วาดจุดเล็ง (และ crosshair + hit box / วงเล็ง + แถบ lock ถ้า show_box) ใช้กับคลิปที่อัด"""
        h, w = img.shape[:2]
        color = (0, 0, 255) if self.locked else (0, 200, 255) if self.in_box else (0, 200, 0)
        if show_box:
            if self.mode == "body":
                cv2.circle(img, (w // 2, h // 2), 10, color, 2, cv2.LINE_AA)
            else:
                bw, bh = int(self.box_w * w / 2), int(self.box_h * h / 2)
                cv2.rectangle(img, (w // 2 - bw, h // 2 - bh), (w // 2 + bw, h // 2 + bh), color, 2)
            cv2.line(img, (w // 2, 36), (w // 2, h), (0, 0, 255), 1)
            cv2.line(img, (0, h // 2), (w, h // 2), (0, 0, 255), 1)
            frac = min(1.0, self.lock_s / self.limit)
            cv2.rectangle(img, (10, h - 30), (10 + int((w - 20) * frac), h - 14), color, -1)
            cv2.rectangle(img, (10, h - 30), (w - 10, h - 14), (255, 255, 255), 1)
            where = f"  {self.part}" if self.in_box and self.part else ""
            put(img, f"{'LOCKED - FIRE!' if self.locked else 'LOCK'} {self.lock_s:.1f}/{self.limit:.1f}s{where}  HITS {self.hits}",
                h - 38, (255, 255, 255), 0.55)
        if self.point is not None and self.mode != "body":
            cx, cy = map(int, self.point)
            cv2.circle(img, (cx, cy), 9, color, 3)
            cv2.circle(img, (cx, cy), 2, color, -1)


class DanceTargets:
    """โหมด JUST DANCE: วางเป้าของท่าบนภาพตามตัวผู้เล่น แล้วดูว่าข้อมือ / ข้อเท้า / เอวแตะเป้าไหนแล้ว (game engine เป็นคนให้คะแนน)
    engine ส่งท่ามาใน rlgl/game/state: pose_n, pose = "lh:dx:dy,rh:dx:dy" (หน่วย = ความยาวลำตัว วัดจากกึ่งกลางไหล่,
    dx บวก = ขวาของผู้เล่น, dy บวก = ลงล่าง) Pi วางเป้าตามตำแหน่งและขนาดตัวตอนเริ่มท่า เป้าไม่เลื่อนตามตัวระหว่างท่า
    แตะ = ข้อมือ (มือ), ข้อเท้า (เท้า) หรือกึ่งกลางสะโพก (เอว) ที่โมเดลมั่นใจ >= min_conf เข้าไปในวงเป้า แตะแล้วนับค้าง
    ต้อง "เข้า" วงหลังท่าเริ่มเท่านั้น: ถ้าตอนเป้าโผล่ส่วนนั้นอยู่ในวงอยู่แล้ว (เช่นเป้าอยู่ที่เดิมกับท่าก่อน) ต้องออกจากวงก่อน
    (อยู่นอกวง หรือมองไม่เห็น ติดกัน arm_frames เฟรม) แล้วค่อยแตะใหม่ จึงนับ
    ท่าลาก (slider แบบ osu!) = "rh=dx:dy;dx:dy;..." วงเริ่มโผล่ drag_lead_s แล้วลูกบอลวิ่งตามเส้นใน drag_slide_s
    ทุกเฟรมระหว่างลูกบอลวิ่ง: ส่วนของร่างกายอยู่ในวงตาม (follow) ไหม → follow = สัดส่วนเฟรมที่อยู่บนลูกบอล
    ภาพของรอบ dance กลับซ้าย-ขวาเหมือนกระจก (ภาพสดและคลิป) ตำแหน่งเป้าที่ส่งออกเป็นพิกัดบนภาพที่กลับแล้ว (0-1)"""
    JOINT = {"lh": "l_wrist", "rh": "r_wrist", "lf": "l_ankle", "rf": "r_ankle", "lk": "l_knee", "rk": "r_knee"}
    PARTS = ("lh", "rh", "lf", "rf", "lk", "rk", "w", "hd")
    # MediaPipe 33 จุด: มือ = ข้อมือ + โคนนิ้วก้อย + โคนนิ้วชี้ + นิ้วโป้ง (กำมือก็ยังเห็น), เท้า = ข้อเท้า + ส้น + ปลายเท้า
    MP_POINTS = {"lh": (15, 17, 19, 21), "rh": (16, 18, 20, 22), "lf": (27, 29, 31), "rf": (28, 30, 32)}
    HEAD = [JOINTS.index(n) for n in ("nose", "l_eye", "r_eye")]
    SIDE = {"l": (255, 209, 71), "r": (138, 92, 255), "w": (60, 201, 255), "h": (232, 241, 244)}
    # BGR: ฟ้า = ซ้าย, ชมพู = ขวา, เหลือง = เอว, ขาว = หัว
    TOUCHED = (107, 227, 59)                            # BGR: เขียว = แตะแล้ว / อยู่บนลูกบอล
    MISSED = (78, 59, 255)                              # BGR: แดง = หลุดลูกบอล
    SHOULDERS = [JOINTS.index(n) for n in ("l_shoulder", "r_shoulder")]
    HIPS = [JOINTS.index(n) for n in ("l_hip", "r_hip")]

    def __init__(self, radius=0.22, min_radius_px=14.0, min_conf=0.4, rate_hz=10.0, follow=1.7, drag_size=0.75,
                 arm_frames=2, min_gap=2.6):
        self.radius, self.min_radius_px, self.min_conf = radius, min_radius_px, min_conf
        self.arm_frames = arm_frames  # เป้าที่ส่วนนั้นอยู่ในวงตั้งแต่ต้น: ต้องอยู่นอกวงติดกันกี่เฟรมก่อนนับการแตะ
        self.min_gap = min_gap  # จุดกึ่งกลางวงในท่าเดียวกันห่างกันอย่างน้อยกี่เท่าของรัศมี (กันวงทับ / อยู่ชิดกันที่ขอบภาพ)
        self.follow_scale = follow  # วงตามลูกบอล = รัศมีลูกบอล × ค่านี้ (ใหญ่กว่าที่เห็นนิดหน่อยให้ตามทัน)
        self.drag_size = drag_size  # ท่าลาก: รางและลูกบอลเล็กกว่าเป้าแตะ
        self.flip_votes = 0         # เฟรมติดกันที่ทิศของตัวไม่ตรงกับ axes ปัจจุบัน (กันสลับเพราะโมเดลพลาดเฟรมเดียว)
        self.period = 1.0 / rate_hz
        self.anchor = None  # (x, y, ความยาวลำตัว) ล่าสุดที่เห็น ใช้ตอนเริ่มท่าแล้วมองไม่เห็นตัว
        # ทิศ "ขวาของผู้เล่น" และ "ลงล่าง" บนภาพดิบ: กล้องตั้งปกติ = ((-1, 0), (0, 1)) (ภาพไม่กลับ ขวาของผู้เล่นอยู่ซ้ายภาพ)
        # กล้องติดกลับหัว = ((1, 0), (0, -1)) หาเองจากไหล่และสะโพกทุกครั้งที่เห็นตัว จึงไม่ต้องตั้งค่า
        self.axes = ((-1.0, 0.0), (0.0, 1.0))
        self.reset()

    def reset(self):
        self.pose_n, self.targets, self.touched, self.drag = None, [], [], None
        self.info, self.judgement = "", ""
        self.next_pub, self.last = 0.0, None

    def body_anchor(self, cur):
        """(กึ่งกลางไหล่ x, y, ความยาวลำตัว) ในพิกัดภาพดิบ หรือ None ถ้าไม่เห็นไหล่"""
        if cur is None:
            return None
        xy, conf = np.asarray(cur[0], float), np.asarray(cur[1], float)
        sh = [j for j in self.SHOULDERS if conf[j] >= self.min_conf]
        hp = [j for j in self.HIPS if conf[j] >= self.min_conf]
        if not sh:
            return None
        ax, ay = xy[sh].mean(axis=0)
        if hp:
            scale = float(np.linalg.norm(xy[sh].mean(axis=0) - xy[hp].mean(axis=0)))
        elif len(sh) == 2:
            scale = float(np.linalg.norm(xy[sh[0]] - xy[sh[1]]) * 1.6)
        else:
            return None
        return (float(ax), float(ay), scale) if scale > 8 else None

    def body_axes(self, cur):
        """ทิศขวาของผู้เล่นและทิศลงล่างบนภาพดิบ (ปัดเป็นแนวนอน / แนวตั้ง) จากไหล่ขวา - ไหล่ซ้าย และไหล่ → สะโพก
        ใช้วางเป้าให้ถูกด้านแม้กล้องติดกลับหัว (ภาพดิบหัวกลับ ซ้าย-ขวาสลับ) คืน None ถ้าเห็นไม่พอ"""
        if cur is None:
            return None
        xy, conf = np.asarray(cur[0], float), np.asarray(cur[1], float)
        ls, rs = self.SHOULDERS
        if conf[ls] < self.min_conf or conf[rs] < self.min_conf:
            return None
        mid = (xy[ls] + xy[rs]) / 2
        hp = [j for j in self.HIPS if conf[j] >= self.min_conf]
        hd = [j for j in self.HEAD if conf[j] >= self.min_conf]
        if hp:
            down = xy[hp].mean(axis=0) - mid
        elif hd:  # ไม่เห็นสะโพก: หัวอยู่ฝั่งตรงข้ามกับ "ลงล่าง"
            down = mid - xy[hd].mean(axis=0)
        else:
            return None
        right = xy[rs] - xy[ls]
        if abs(down[1]) >= abs(down[0]):  # ตัวตั้ง (ปกติ / กลับหัว)
            return ((float(np.sign(right[0]) or -1.0), 0.0), (0.0, float(np.sign(down[1]) or 1.0)))
        return ((0.0, float(np.sign(right[1]) or 1.0)), (float(np.sign(down[0]) or 1.0), 0.0))  # กล้องตะแคง

    def joint_points(self, part, cur, full=None):
        """จุดบนภาพดิบที่นับว่าเป็นส่วนนั้น (จุดไหนเข้าวงก็นับ) [] ถ้ามองไม่ชัด
        มือ / เท้า: ใช้ 33 จุดของ MediaPipe ถ้ามี (ข้อมือ นิ้ว / ข้อเท้า ส้น ปลายเท้า) ไม่มีใช้ข้อมือ / ข้อเท้า
        เอว = กึ่งกลางสะโพก, หัว = จมูก (หรือกลางตา)"""
        if cur is None:
            return []
        xy, conf = np.asarray(cur[0], float), np.asarray(cur[1], float)
        if part == "w":
            hp = [j for j in self.HIPS if conf[j] >= self.min_conf]
            return [xy[hp].mean(axis=0)] if hp else []
        if part == "hd":
            hd = [j for j in self.HEAD if conf[j] >= self.min_conf]
            return [xy[hd[0]] if hd[0] == self.HEAD[0] else xy[hd].mean(axis=0)] if hd else []
        pts = []
        if full is not None and part in self.MP_POINTS:
            fxy, fvis = np.asarray(full[0], float), np.asarray(full[1], float)
            pts = [fxy[i] for i in self.MP_POINTS[part] if i < len(fvis) and fvis[i] >= self.min_conf]
        j = JOINTS.index(self.JOINT[part])
        if conf[j] >= self.min_conf:
            pts.append(xy[j])
        return pts

    def near(self, part, cur, full, x, y, r):
        return any(np.hypot(p[0] - x, p[1] - y) <= r for p in self.joint_points(part, cur, full))

    def watch_orientation(self, cur):
        """ทิศของตัวผู้เล่นบนภาพ อัปเดตทุกเฟรม ต้องเห็นทิศใหม่ติดกัน 5 เฟรมถึงจะเปลี่ยน"""
        axes = self.body_axes(cur)
        if axes is None or axes == self.axes:
            self.flip_votes = 0
            return
        self.flip_votes += 1
        if self.flip_votes >= 5:
            self.axes, self.flip_votes = axes, 0

    def set_pose(self, pose_n, text, cur, shape, now=0.0, lead=0.8, slide=2.0):
        """เริ่มท่าใหม่: แปลงเป้าเป็นตำแหน่งบนภาพ (ภาพดิบ: ขวาของผู้เล่นอยู่ซ้ายของภาพ)"""
        h, w = shape[:2]
        anchor = self.body_anchor(cur) or self.anchor or (w / 2, h * 0.3, h * 0.25)
        self.anchor = anchor
        (rx, ry), (dx_, dy_) = self.axes
        ax, ay, scale = anchor
        r = max(self.min_radius_px, self.radius * scale)

        def place(dx, dy):  # ขวาของผู้เล่น dx และลงล่าง dy (หน่วยความยาวลำตัว) → พิกัดภาพดิบ
            x = ax + (dx * rx + dy * dx_) * scale
            y = ay + (dx * ry + dy * dy_) * scale
            return min(max(x, r), w - r), min(max(y, r), h - r)
        self.pose_n, self.targets, self.touched, self.drag = pose_n, [], [], None
        for item in str(text or "").split(","):
            if "=" in item:  # ท่าลาก
                part, _, path = item.partition("=")
                pts = []
                for pair in path.split(";"):
                    try:
                        dx, dy = (float(v) for v in pair.split(":"))
                    except ValueError:
                        continue
                    pts.append(place(dx, dy))
                if part in self.PARTS and len(pts) >= 2:
                    self.drag = {"part": part, "pts": pts, "r": max(self.min_radius_px * 0.8, r * self.drag_size), "t0": now, "lead": float(lead or 0.8),
                                 "slide": max(0.1, float(slide or 2.0)), "samples": 0, "hits": 0, "on": False,
                                 "done": False, "ball": pts[0]}
                continue
            bits = item.split(":")
            if len(bits) != 3 or bits[0] not in self.PARTS:
                continue
            try:
                x, y = place(float(bits[1]), float(bits[2]))
            except ValueError:
                continue
            # armed = นับการแตะได้แล้ว (ส่วนนั้นอยู่นอกวงมาแล้ว) out = เฟรมติดกันที่อยู่นอกวง
            self.targets.append({"part": bits[0], "x": x, "y": y, "r": r, "armed": False, "out": 0})
        self.spread(self.targets, w, h, self.min_gap * r)
        self.next_pub = 0.0

    @staticmethod
    def spread(targets, w, h, min_sep, rounds=40):
        """ดันวงที่อยู่ใกล้กันเกิน min_sep (px) ให้ห่างออกจากกัน แล้วเก็บไว้ในภาพ
        engine ออกแบบท่าให้ห่างกันแล้ว แต่ตัวผู้เล่นอยู่ชิดขอบภาพ วงที่ถูกบีบเข้าขอบอาจมาซ้อนกัน"""
        for _ in range(rounds):
            moved = False
            for i, a in enumerate(targets):
                for b in targets[i + 1:]:
                    gx, gy = b["x"] - a["x"], b["y"] - a["y"]
                    dist = float(np.hypot(gx, gy))
                    if dist >= min_sep - 0.5:
                        continue
                    if dist < 1e-6:  # ทับกันพอดี: แยกตามแนวนอน
                        gx, gy, dist = 1.0, 0.0, 1.0
                    push = (min_sep - dist) / 2
                    ux, uy = gx / dist, gy / dist
                    a["x"], a["y"] = a["x"] - ux * push, a["y"] - uy * push
                    b["x"], b["y"] = b["x"] + ux * push, b["y"] + uy * push
                    moved = True
            for t in targets:
                t["x"] = min(max(t["x"], t["r"]), w - t["r"])
                t["y"] = min(max(t["y"], t["r"]), h - t["r"])
            if not moved:
                break

    @staticmethod
    def point_at(pts, p):
        """จุดบนเส้น (หลายท่อน) ที่ระยะ p (0-1) ของความยาวทั้งเส้น"""
        seg = [float(np.hypot(b[0] - a[0], b[1] - a[1])) for a, b in zip(pts, pts[1:])]
        total = sum(seg)
        if total <= 0:
            return pts[0]
        left = min(1.0, max(0.0, p)) * total
        for (a, b), length in zip(zip(pts, pts[1:]), seg):
            if left <= length and length > 0:
                k = left / length
                return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
            left -= length
        return pts[-1]

    def update(self, t, cur, shape, full=None):
        """เรียกทุกเฟรมตอน DANCE (full = 33 จุดของ MediaPipe ถ้ามี) คืนข้อความ rlgl/dance/touch ที่ควรส่งตอนนี้ หรือ None"""
        h, w = shape[:2]
        if cur is not None:
            seen = self.body_anchor(cur)
            if seen:
                self.anchor = seen
        new = False
        for tg in self.targets:
            if tg["part"] in self.touched:
                continue
            inside = self.near(tg["part"], cur, full, tg["x"], tg["y"], tg["r"])
            if not tg["armed"]:
                # ยังไม่นับ: รอให้ส่วนนั้นออกจากวง (หรือหายจากภาพ) ติดกัน arm_frames เฟรมก่อน กันแตะติดทันทีตอนเป้าโผล่ทับตัว
                tg["out"] = 0 if inside else tg["out"] + 1
                tg["armed"] = tg["out"] >= self.arm_frames
                continue
            if inside:
                self.touched.append(tg["part"])
                new = True
        d = self.drag
        if d is not None and not d["done"]:
            el = t - d["t0"]
            prog = (el - d["lead"]) / d["slide"]
            d["ball"] = self.point_at(d["pts"], prog)
            if 0 <= prog <= 1:
                d["on"] = self.near(d["part"], cur, full, d["ball"][0], d["ball"][1], d["r"] * self.follow_scale)
                d["samples"] += 1
                d["hits"] += int(d["on"])
            elif prog > 1:
                d["done"], d["on"], new = True, False, True
        if self.pose_n is None:
            return None
        msg = {"pose_n": self.pose_n, "touched": ",".join(self.touched), "player_seen": int(cur is not None),
               "targets": ",".join(f"{tg['part']}:{1 - tg['x'] / w:.3f}:{tg['y'] / h:.3f}:{tg['r'] / w:.3f}"
                                   for tg in self.targets)}
        if d is not None:
            msg.update(drag=f"{d['part']};{d['r'] / w:.3f};" + ";".join(f"{1 - x / w:.3f}:{y / h:.3f}" for x, y in d["pts"]),
                       follow=round(d["hits"] / d["samples"], 2) if d["samples"] else 0.0,
                       on=int(d["on"]), drag_done=int(d["done"]))
        self.last = msg
        if new or t >= self.next_pub:
            self.next_pub = t + self.period
            return msg
        return None

    def on_state(self, msg):
        """ข้อความบนคลิป: ท่าที่เท่าไหร่ และผลของท่าล่าสุด"""
        name = msg.get("pose_name") or ""
        self.info = f"POSE {msg.get('pose_n', '-')}/{msg.get('poses_total', '-')} {name}   SCORE {msg.get('score', 0)}"
        if msg.get("last_judgement") and msg.get("phase") == "gap":
            self.judgement = f"{str(msg['last_judgement']).upper()} +{msg.get('last_points', 0)}  COMBO x{msg.get('combo', 0)}"
        elif msg.get("phase") == "pose":
            self.judgement = ""

    @property
    def upside_down(self):
        """กล้องติดกลับหัว (หน้าเว็บหมุนภาพ 180° เอง ด้วย RLGL_STREAM_ROTATE=180) ข้อความบนคลิปต้องเขียนกลับหัวไว้"""
        return self.axes[1][1] < 0

    def color(self, part):
        return self.SIDE["w" if part == "w" else "h" if part == "hd" else part[0]]

    def draw(self, img, mirrored=True):
        """วาดเป้าบนภาพ (mirrored = ภาพกลับซ้าย-ขวาแล้ว): มือ / เอว = วงกลม, เท้า = สี่เหลี่ยม, แตะแล้ว = เขียวทึบ
        ท่าลาก = รางสีเข้มขอบขาว + วงเริ่ม + ลูกบอลและวงตาม (เขียว = อยู่บนลูกบอล, แดง = หลุด)"""
        w = img.shape[1]
        fx = (lambda x: w - x) if mirrored else (lambda x: x)
        d = self.drag
        if d is not None:
            pts = np.array([[int(round(fx(x))), int(round(y))] for x, y in d["pts"]], np.int32)
            r = int(round(d["r"]))
            cv2.polylines(img, [pts], False, (240, 240, 240), 2 * r + 8, cv2.LINE_AA)
            cv2.polylines(img, [pts], False, (40, 20, 30), 2 * r, cv2.LINE_AA)
            sx, sy = pts[0]
            cv2.circle(img, (int(sx), int(sy)), r, self.color(d["part"]), 4, cv2.LINE_AA)
            bx, by = int(round(fx(d["ball"][0]))), int(round(d["ball"][1]))
            cv2.circle(img, (bx, by), int(r * 0.8), self.color(d["part"]), -1, cv2.LINE_AA)
            follow_col = self.TOUCHED if d["on"] else self.MISSED if d["samples"] else (200, 200, 200)
            cv2.circle(img, (bx, by), int(r * self.follow_scale), follow_col, 3, cv2.LINE_AA)
            if d["samples"]:
                label = f"{round(100 * d['hits'] / d['samples'])}%"
                tx = bx + int(r * self.follow_scale) + 8
                tx = tx if tx + 70 < w else bx - int(r * self.follow_scale) - 78
                for col, th in (((0, 0, 0), 4), (follow_col, 2)):
                    cv2.putText(img, label, (tx, by + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.7, col, th, cv2.LINE_AA)
        for tg in self.targets:
            x = int(round(fx(tg["x"])))
            y, r = int(round(tg["y"])), int(round(tg["r"]))
            done = tg["part"] in self.touched
            color = self.TOUCHED if done else self.color(tg["part"])
            round_shape = tg["part"] not in ("lf", "rf", "lk", "rk")
            overlay = img.copy()
            if round_shape:
                cv2.circle(overlay, (x, y), r, color, -1, cv2.LINE_AA)
            else:
                cv2.rectangle(overlay, (x - r, y - r), (x + r, y + r), color, -1)
            cv2.addWeighted(overlay, 0.85 if done else 0.3, img, 0.15 if done else 0.7, 0, dst=img)
            if round_shape:
                cv2.circle(img, (x, y), r, color, 4, cv2.LINE_AA)
            else:
                cv2.rectangle(img, (x - r, y - r), (x + r, y + r), color, 4)

    def draw_info(self, img):
        if self.info:
            put(img, self.info, 62, (255, 255, 255), 0.6)
        if self.judgement:
            color = (0, 0, 255) if self.judgement.startswith("MISS") else (107, 227, 59)
            put(img, self.judgement, 92, color, 0.8)


class CameraDistance:
    """ระยะของผู้เล่นจากกล้อง (เกม 1) แทน ultrasonic: ยิ่งเดินเข้าใกล้กล้อง ตัวยิ่งใหญ่ในภาพ
    ตอน CALIBRATE ผู้เล่นยืนที่เส้นเริ่ม → จำขนาดตัว (= ระยะ 0 m ที่เดินมา) แล้วเทียบขนาดตอนหลัง
    ขนาดตัว = หลายระยะบนตัวที่ไม่ค่อยเปลี่ยนตามท่า (ไหล่ สะโพก ลำตัว ตา หู) แต่ละอันเทียบกับค่าตอน calibrate ของมันเอง
    แล้วเอาค่ากลาง: เดินใกล้จนขาหลุดจอก็ยังใช้ไหล่ / หัวได้ หันข้างนิด ๆ ก็ยังมีลำตัวช่วย
    ระยะจริงจากกล้อง ∝ 1 / ขนาดในภาพ (กล้องรูเข็ม):
        กล้องถึงตัว ตอนเริ่ม = track_cm + offset_cm (offset = กล้องอยู่หลังจุดแตะเส้นชัยเท่าไร)
        ระยะที่เหลือถึงเส้นชัย = (track_cm + offset_cm) / scale - offset_cm"""

    PAIRS = {"shoulders": (5, 6), "hips": (11, 12), "torso_l": (5, 11), "torso_r": (6, 12), "eyes": (1, 2), "ears": (3, 4)}

    def __init__(self, track_cm=300.0, offset_cm=40.0, min_conf=0.5, smooth=5, jump=1.6, confirm=8):
        self.track_cm, self.offset_cm, self.min_conf = float(track_cm), float(offset_cm), min_conf
        self.base = {}                        # ขนาดแต่ละคู่ตอนยืนที่เส้นเริ่ม (px)
        self.samples = {}                     # ตอน CALIBRATE: ชื่อ → [px]
        self.recent = deque(maxlen=smooth)    # scale ล่าสุดไว้หาค่ากลาง (ลดกระตุก)
        self.jump, self.confirm = jump, confirm
        self.odd = []                         # ค่าที่กระโดดจากเดิมเกิน jump เท่า (อาจเป็นคนอื่น) รอดูว่าต่อเนื่องไหม
        self.last = None                      # ข้อความล่าสุดที่ส่ง / เหตุผลที่ไม่ส่ง (ไว้พิมพ์บอกบนจอ Pi)
        self.why = "ยังไม่ calibrate"

    def sizes(self, cur, shape=None):
        """{ชื่อ: ระยะ px} เฉพาะคู่ที่ทั้งสองจุดมั่นใจและอยู่ในภาพ"""
        if cur is None:
            return {}
        xy, conf = np.asarray(cur[0], dtype=float), np.asarray(cur[1], dtype=float)
        h, w = (shape[0], shape[1]) if shape is not None else (np.inf, np.inf)
        ok = (conf >= self.min_conf) & (xy[:, 0] >= 0) & (xy[:, 1] >= 0) & (xy[:, 0] < w) & (xy[:, 1] < h)
        out = {}
        for name, (a, b) in self.PAIRS.items():
            if ok[a] and ok[b]:
                d = float(np.hypot(*(xy[a] - xy[b])))
                if d > 2:
                    out[name] = d
        return out

    # ----- calibrate (ผู้เล่นยืนที่เส้นเริ่ม)
    def start_calibration(self):
        self.samples, self.base = {}, {}
        self.recent.clear()
        self.odd, self.last, self.why = [], None, "กำลัง calibrate"

    def add_calibration(self, cur, shape=None):
        for name, d in self.sizes(cur, shape).items():
            self.samples.setdefault(name, []).append(d)

    def finish_calibration(self, min_frames=5):
        self.base = {k: float(np.median(v)) for k, v in self.samples.items() if len(v) >= min_frames}
        self.samples = {}
        self.recent.clear()
        self.odd = []
        self.why = "รอผู้เล่น" if self.base else "calibrate ไม่ได้: กล้องไม่เห็นไหล่ / ลำตัว (จะจำใหม่ตอนเห็นตัวครั้งแรก)"
        return bool(self.base)

    @property
    def ready(self):
        return bool(self.base)

    # ----- ระหว่างเล่น
    def scale(self, cur, shape=None):
        """ขนาดตัวตอนนี้ / ตอนเริ่ม (1 = ที่เส้นเริ่ม, 2 = ใกล้กล้องเข้ามาครึ่งทาง) ค่ากลางของทุกคู่ ไม่พอ = None"""
        now = self.sizes(cur, shape)
        ratios = [now[k] / self.base[k] for k in now if k in self.base]
        # เดินใกล้มากจนเห็นแค่ช่วงบน: เหลือไหล่ / ลำตัวข้างเดียวก็ยังพอ แต่ตา / หู / สะโพกอย่างเดียวเล็กไป ไม่เชื่อ
        if len(ratios) < 2 and not any(k in self.base for k in now if k in ("shoulders", "torso_l", "torso_r")):
            return None
        if not ratios:
            return None
        return float(np.median(ratios))

    def update(self, cur, shape=None):
        """คืนข้อความ rlgl/gateway/progress หรือ None (เห็นตัวไม่พอ / ค่ากระโดดผิดปกติ)
        ยังไม่มีค่าตอนเส้นเริ่ม (calibrate ไม่เห็นตัว / Pi เพิ่งเปิดกลางรอบ): จำขนาดที่เห็นครั้งแรกเป็นเส้นเริ่มแทน"""
        if not self.ready:
            self.add_calibration(cur, shape)
            if not any(len(v) >= 5 for v in self.samples.values()) or not self.finish_calibration():
                self.why = "ยังไม่ได้จำขนาดตัวที่เส้นเริ่ม (ไม่เห็นตัว)"
                return None
            print(f"distance: ไม่ได้ calibrate มาก่อน ใช้ตำแหน่งตอนนี้เป็นเส้นเริ่ม {self.describe()}")
        s = self.scale(cur, shape)
        if s is None:
            self.why = "ไม่เห็นตัว / เห็นไม่พอ (ไหล่ ลำตัว)"
            return None
        ref = float(np.median(self.recent)) if self.recent else None
        if ref is not None and not (1 / self.jump <= s / ref <= self.jump):
            # กระโดดทีเดียวเกิน 1.6 เท่า: น่าจะเป็นคนอื่น (เช่นตอนกล้องหันหนี) ต้องเจอค่าใหม่ติดกัน confirm เฟรมถึงเชื่อ
            self.odd.append(s)
            if len(self.odd) < self.confirm or max(self.odd) / min(self.odd) > 1.3:
                if max(self.odd) / min(self.odd) > 1.3:
                    self.odd = self.odd[-1:]
                self.why = f"ข้ามค่าที่กระโดด ({ref:.2f} → {s:.2f})"
                return None
            self.recent.clear()
            self.recent.extend(self.odd[-self.recent.maxlen:])
        else:
            self.recent.append(s)
        self.odd = []
        s = float(np.median(self.recent))
        far = self.track_cm + self.offset_cm
        left = min(self.track_cm, max(0.0, far / max(s, 1e-3) - self.offset_cm))
        self.last = {"distance_cm": round(left, 1), "progress": round(1 - left / self.track_cm, 3), "scale": round(s, 3),
                     "source": "camera"}
        self.why = None
        return self.last

    def describe(self):
        return ", ".join(f"{k} {v:.0f}px" for k, v in self.base.items())

    def status(self):
        """บรรทัดสถานะไว้พิมพ์บนจอ Pi ทุก 1 วินาที"""
        if self.why or self.last is None:
            return f"distance: {self.why or 'รอ'}"
        m = self.last
        return f"distance: เดินมาแล้ว {self.track_cm - m['distance_cm']:.0f}/{self.track_cm:.0f} cm ({m['progress'] * 100:.0f}%)  ตัวใหญ่ขึ้น ×{m['scale']:.2f}"

    def start_msg(self):
        """ตอน calibrate เสร็จ: ผู้เล่นอยู่ที่เส้นเริ่ม = ยังไม่ได้เดิน"""
        return {"distance_cm": round(self.track_cm, 1), "progress": 0.0, "scale": 1.0, "source": "camera"}


class SimGame:
    """--sim: เป็น Game Engine จำลองในเครื่อง (ไม่มี broker)
    CALIBRATE → (เขียว → เหลือง → แดง) วนไป  ขยับตอนไฟแดง = GAME_OVER, รอดไฟแดงครบ win_after ครั้ง = WIN
    จบแล้วพัก `over` วินาที แล้วเริ่มเกมใหม่ (round_id + 1)"""
    DUR = {"GREEN_LIGHT": 4.0, "TRANSITION": 1.5, "RED_LIGHT": 4.0}
    NEXT = {"CALIBRATE": "GREEN_LIGHT", "GREEN_LIGHT": "TRANSITION", "TRANSITION": "RED_LIGHT"}

    def __init__(self, calib, win_after=3, over=4.0, mode="rlgl", sniper_s=60.0, lives=3):
        self.calib, self.win_after, self.over = calib, win_after, over
        self.mode, self.sniper_s, self.max_lives = mode, sniper_s, lives
        self.lives = lives
        self.state, self.t_end, self.n, self.survived = None, 0.0, 1, 0
        self.stamp = time.strftime("%H%M%S")
        self.changed, self.result = False, None

    def _set(self, st, dur):
        self.state, self.t_end, self.changed = st, time.perf_counter() + dur, True

    def caught(self, info):
        if self.state == "RED_LIGHT":
            self.result = {"result": "GAME_OVER", "cause": "camera", **info}
            self._set("GAME_OVER", self.over)

    def hit(self):
        """sniper: Pi บอกว่าโดนยิง (เหมือน game engine นับจาก lock_s)"""
        if self.state == "SNIPER" and self.lives > 0:
            self.lives -= 1
            print(f"  [sim] HIT! เหลือ {self.lives} ชีวิต")
            if self.lives <= 0:
                self.result = {"result": "GAME_OVER", "cause": "hits", "reason": "hits"}
                self._set("GAME_OVER", self.over)

    def take_result(self):
        r, self.result = self.result, None
        return r

    def take_state(self):
        now = time.perf_counter()
        if self.state is None:
            self._set("CALIBRATE", self.calib)
        elif now >= self.t_end:
            if self.mode == "sniper" and self.state == "CALIBRATE":
                self.lives = self.max_lives
                self._set("SNIPER", self.sniper_s)
            elif self.state == "SNIPER":
                self.result = {"result": "WIN", "cause": "survived", "reason": "survived"}  # runner รอดครบเวลา
                self._set("WIN", self.over)
            elif self.state in self.NEXT:
                nxt = self.NEXT[self.state]
                self._set(nxt, self.DUR[nxt])
            elif self.state == "RED_LIGHT":
                self.survived += 1
                if self.win_after and self.survived >= self.win_after:
                    self.result = {"result": "WIN", "cause": "finish", "red_lights": self.survived}
                    self._set("WIN", self.over)
                else:
                    self._set("GREEN_LIGHT", self.DUR["GREEN_LIGHT"])
            else:  # GAME_OVER / WIN → เกมใหม่
                self.n, self.survived, self.lives = self.n + 1, 0, self.max_lives
                if self.mode == "sniper":
                    self._set("SNIPER", self.sniper_s)
                else:
                    self._set("GREEN_LIGHT", self.DUR["GREEN_LIGHT"])
        if not self.changed:
            return None
        self.changed = False
        return {"state": self.state, "round_id": f"sim{self.stamp}_{self.n}", "mode": self.mode, "lives": self.lives}


# ---------------------------------------------------------------- replay
def safe_round_id(rid):
    """round_id ใช้ได้เฉพาะ A-Z a-z 0-9 _ - (ตามข้อตกลง)"""
    if rid is None or str(rid) == "":
        rid = "local_" + time.strftime("%Y%m%d_%H%M%S")
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(rid))[:64]


def epoch_ms(t_perf):
    """แปลงเวลา time.perf_counter() เป็น epoch มิลลิวินาที (แบบเดียวกับ ts ใน MQTT)"""
    return int((time.time() - (time.perf_counter() - t_perf)) * 1000)


def clip_info(meta, video, codec):
    """ข้อมูลสรุปของคลิป (JSON ชั้นเดียว) ใช้ทั้งใน rlgl/gateway/replay และสถานะ"""
    return {"round_id": safe_round_id(meta["round_id"]), "file": os.path.basename(video), "codec": codec,
            "result": meta.get("result"), "reason": meta.get("cause"),
            "moved_at": meta.get("camera_moved_at"), "ended_at": meta.get("ended_at"), "duration": meta.get("duration"),
            "part": meta.get("part"), "joint": meta.get("joint"), "motion_score": meta.get("score"),
            "clip_started_at": meta.get("clip_started_at"), "moved_ts": meta.get("moved_ts")}


def post_clip(url, round_id, video_path, json_path=None, token=None):
    """POST แบบ multipart: round_id + video (+ meta ถ้ามี)"""
    import requests
    mime = "video/mp4" if video_path.endswith(".mp4") else "video/webm"
    with open(video_path, "rb") as v:
        files = {"video": (os.path.basename(video_path), v, mime)}
        m = open(json_path, "rb") if json_path else None
        try:
            if m:
                files["meta"] = (os.path.basename(json_path), m, "application/json")
            r = requests.post(url, data={"round_id": str(round_id)}, files=files, timeout=(5, 120),
                              headers={"X-Upload-Token": token} if token else {})
        finally:
            if m:
                m.close()
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


class Uploader:
    """ส่งคลิปออกจาก Pi (เธรดแยก ไม่ทำให้กล้องช้า)
    backend   : POST <backend>/clips ตาม docs/mqtt-contract.md (ต้องเป็น MP4 H.264)
    replay_url: replay_server.py สำหรับทดสอบ
    ส่งไม่สำเร็จ → เก็บไฟล์ไว้ ลองใหม่ทุก 5, 10, 15 … (สูงสุด 60) วินาที จนกว่าจะได้"""

    def __init__(self, args, link):
        self.backend = args.backend.rstrip("/") + "/clips" if args.backend else None
        self.token, self.replay_url, self.link = args.upload_token, args.replay_url, link
        self.q, self.last, self.pending = queue.Queue(), None, 0
        if not (self.backend or self.replay_url):
            print("คำเตือน: ไม่ได้ใส่ --backend หรือ --replay-url คลิปจะถูกเก็บไว้ใน captures/replays อย่างเดียว")
        threading.Thread(target=self._loop, daemon=True).start()

    def submit(self, video, json_path, info):
        todo = []
        if self.backend:
            if video.endswith(".mp4") and info.get("codec") in ("h264", "avc1"):
                todo.append("backend")
            else:
                print(f"** ไม่ส่งเข้า backend: backend รับเฉพาะ MP4 H.264 แต่คลิปนี้เป็น {info.get('codec')} "
                      "ติดตั้ง ffmpeg บน Pi (sudo apt install ffmpeg)")
        if self.replay_url:
            todo.append("replay")
        self.last = {**info, "uploaded": False, "todo": list(todo)}
        if todo:
            self.q.put({"video": video, "json": json_path, "info": info, "todo": todo, "targets": list(todo),
                        "tries": 0, "next": 0.0})

    def _loop(self):
        jobs = []
        while True:
            try:
                jobs.append(self.q.get(timeout=1.0))
            except queue.Empty:
                pass
            self.pending = len(jobs)
            for job in list(jobs):
                if time.time() < job["next"]:
                    continue
                self._try(job)
                if not job["todo"]:
                    jobs.remove(job)
                else:
                    job["tries"] += 1
                    job["next"] = time.time() + min(60, 5 * job["tries"])
                    print(f"  จะลองส่ง {os.path.basename(job['video'])} ใหม่ในอีก {job['next'] - time.time():.0f} วินาที "
                          f"(ไฟล์อยู่ใน captures/replays)")

    def _try(self, job):
        info, rid = job["info"], job["info"]["round_id"]
        for target in list(job["todo"]):
            try:
                if target == "backend":
                    res = post_clip(self.backend, rid, job["video"], job["json"], token=self.token)
                    info["video_url"] = res.get("url")
                    print(f"ส่งคลิปเข้า backend แล้ว: {info['video_url']}")
                else:
                    res = post_clip(self.replay_url, rid, job["video"], job["json"])
                    info.update(url=urljoin(self.replay_url, res.get("url", "")),
                                page=urljoin(self.replay_url, res.get("page", "")))
                    print("replay uploaded:", info["page"])
                job["todo"].remove(target)
            except Exception as e:
                name = "backend" if target == "backend" else "replay_server"
                print(f"ส่งคลิปไป {name} ไม่สำเร็จ: {str(e)[:200]}")
        self.last = {**info, "uploaded": not job["todo"], "todo": list(job["todo"])}
        main = "backend" if self.backend and "backend" in job["targets"] else "replay"
        if main not in job["todo"] and not job.get("announced") and self.link is not None:
            # ส่งคลิปเข้าที่หลักสำเร็จ → บอกหน้าเว็บว่าคลิปพร้อม + ขยับวินาทีที่เท่าไร (ไม่รอ replay_server ที่เป็นตัวเสริม)
            job["announced"] = True
            msg = {k: v for k, v in info.items() if k not in ("file", "codec")}
            self.link.publish("rlgl/gateway/replay", msg, qos=1)
            print(f"ประกาศ rlgl/gateway/replay: moved_at={info.get('moved_at')} s, ended_at={info.get('ended_at')} s")


class VideoSink:
    """เขียนวิดีโอทีละเฟรม: ffmpeg → H.264 .mp4 (ดีที่สุด), ไม่มี ffmpeg → OpenCV VP8 .webm"""

    def __init__(self, base, w, h, fps):
        self.proc = self.vw = None
        ff = shutil.which("ffmpeg")
        if ff:
            self.path, self.codec = base + ".mp4", "h264"
            cmd = [ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:g}",
                   "-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p",
                   "-movflags", "+faststart", self.path]
            try:
                self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
                return
            except OSError as e:
                print("เปิด ffmpeg ไม่ได้:", e)
        for fourcc, ext in (("VP80", "webm"), ("avc1", "mp4"), ("mp4v", "mp4")):
            path = f"{base}.{ext}"
            vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*fourcc), fps, (w, h))
            if vw.isOpened():
                self.vw, self.path, self.codec = vw, path, fourcc.lower()
                if fourcc == "mp4v":
                    print("คำเตือน: ได้คลิป mp4v ซึ่งเบราว์เซอร์มักเล่นไม่ได้ ติดตั้ง ffmpeg เพื่อให้ได้ H.264")
                return
            vw.release()
        raise RuntimeError("ไม่มีตัวเขียนวิดีโอที่ใช้ได้ (ติดตั้ง ffmpeg: sudo apt install ffmpeg)")

    def write(self, img):
        if self.proc:
            self.proc.stdin.write(img.tobytes())
        else:
            self.vw.write(img)

    def close(self):
        if self.proc:
            self.proc.stdin.close()
            err = self.proc.stderr.read().decode(errors="ignore")
            if self.proc.wait(timeout=120) != 0:
                print("ffmpeg error:", err[-300:])
        else:
            self.vw.release()
        return os.path.exists(self.path) and os.path.getsize(self.path) > 1000


class RoundTake:
    """การอัด 1 เกม: เธรดแยกเขียนวิดีโอ เวลาในคลิปตรงกับเวลาจริง (เฟรมไม่ทันก็ซ้ำเฟรมเดิม)"""

    def __init__(self, rec, t0, round_id):
        self.rec, self.t0, self.round_id = rec, t0, round_id
        self.q = queue.Queue(maxsize=60)
        self.frames, self.event, self.end, self.stop_at = [], None, None, None
        self.hits = []  # sniper: เวลาที่โดนยิงแต่ละครั้ง
        self.dropped = 0
        self.base = os.path.join(rec.dir, f"{round_id}_{time.strftime('%Y%m%d_%H%M%S')}")
        self.th = threading.Thread(target=self._writer, daemon=True)
        self.th.start()

    def add(self, t, img, meta):
        try:
            self.q.put_nowait((t, img))
        except queue.Full:
            self.dropped += 1
        self.frames.append({"t": round(t - self.t0, 3), **meta})

    def _writer(self):
        sink, written, fps = None, 0, self.rec.fps
        self.video = self.codec = None
        try:
            while True:
                item = self.q.get()
                if item is None:
                    break
                t, img = item
                if sink is None:
                    h, w = img.shape[:2]
                    sink = VideoSink(self.base, w, h, fps)
                target = int((t - self.t0) * fps) + 1  # เฟรมที่ควรมีถึงเวลานี้
                while written < target:
                    sink.write(img)
                    written += 1
            if sink and sink.close():
                self.video, self.codec = sink.path, sink.codec
        except Exception as e:
            print("เขียนวิดีโอไม่สำเร็จ:", e)
        self.n_written = written
        self.rec._finished(self)


class RoundRecorder:
    """อัดทั้งเกมลงไฟล์ระหว่างเล่น แล้วส่งไป laptop ครั้งเดียวตอนจบ (GAME_OVER / WIN)"""

    def __init__(self, args, uploader):
        self.fps, self.width, self.post, self.max_len = args.rec_fps, args.rec_width, args.post, args.max_len
        self.uploader = uploader
        self.take = None
        self.dir = os.path.join("captures", "replays")
        os.makedirs(self.dir, exist_ok=True)

    @property
    def active(self):
        return self.take is not None

    def start(self, t, round_id):
        round_id = safe_round_id(round_id)
        if self.take and self.take.round_id == round_id:
            return
        if self.take:  # เกมเปลี่ยนโดยไม่มีผลจบ → ปิดคลิปเก่าก่อน
            self.finish(t, {"result": None, "cause": "interrupted"}, post=0)
            self.poll(t)
        self.take = RoundTake(self, t, round_id)
        print(f"เริ่มอัดเกม round {round_id}")

    def moved(self, t, info):
        if self.take and self.take.event is None:
            self.take.event = {"t": t, **info}

    def hit(self, t, info):
        """sniper: โดนยิง 1 ครั้ง (จุดที่หน้าเว็บควรกระโดดไปคือครั้งสุดท้าย)"""
        if self.take:
            self.take.hits.append({"t": t, **info})

    def finish(self, t, info, post=None):
        if self.take and self.take.end is None:
            self.take.end = {"t": t, **info}
            self.take.stop_at = t + (self.post if post is None else post)

    def add(self, t, img, meta):
        if not self.take:
            return
        h, w = img.shape[:2]
        if self.width and w > self.width:
            nh = int(round(h * self.width / w / 2)) * 2
            img = cv2.resize(img, (self.width // 2 * 2, nh), interpolation=cv2.INTER_AREA)
        self.take.add(t, img, meta)

    def poll(self, t):
        tk = self.take
        if tk is None:
            return
        if tk.stop_at is None and t - tk.t0 > self.max_len:
            print(f"เกมยาวเกิน {self.max_len:.0f} วินาที ตัดคลิปเลย")
            self.finish(t, {"result": None, "cause": "max_len"}, post=0)
        if tk.stop_at is not None and t >= tk.stop_at:
            self.take = None
            tk.q.put(None)  # ให้เธรดเขียนไฟล์ปิดคลิปแล้วอัปโหลด

    def close(self):
        tk = self.take
        if tk:
            self.finish(time.perf_counter(), {"result": None, "cause": "stopped"}, post=0)
            self.poll(time.perf_counter())
            tk.th.join(timeout=60)

    def _finished(self, tk):
        if not tk.video:
            print("ทำคลิปไม่สำเร็จ")
            return
        fps = self.fps
        dur = tk.n_written / fps
        end, ev = tk.end or {}, tk.event or {}
        if tk.hits and not ev:  # sniper: ใช้ครั้งที่โดนยิงล่าสุดเป็นจุดที่แพ้
            ev = tk.hits[-1]
        mark = ev.get("t", end.get("t"))
        res = {k: v for k, v in end.items() if k != "t"}
        meta = {"kind": "full_round", "round_id": tk.round_id, "result": res.get("result"), "cause": res.get("cause"),
                "part": ev.get("part", res.get("part")), "joint": ev.get("joint", res.get("joint")),
                "score": ev.get("score", res.get("score")),
                "moved_at": None if mark is None else round(min(mark - tk.t0, dur), 3),
                "camera_moved_at": None if "t" not in ev else round(min(ev["t"] - tk.t0, dur), 3),
                "moved_ts": None if "t" not in ev else epoch_ms(ev["t"]),
                "ended_at": None if end.get("t") is None else round(min(end["t"] - tk.t0, dur), 3),
                "clip_started_at": epoch_ms(tk.t0),
                "hits_at": [round(min(hh["t"] - tk.t0, dur), 3) for hh in tk.hits],
                "duration": round(dur, 3), "fps": fps, "video": os.path.basename(tk.video), "codec": tk.codec,
                "dropped_frames": tk.dropped, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                "frames": [f for f in tk.frames if f["t"] <= dur]}
        with open(tk.base + ".json", "w", encoding="utf-8") as fp:
            json.dump(meta, fp, ensure_ascii=False)
        size = os.path.getsize(tk.video) / 1e6
        print(f"replay saved: {tk.video} ({dur:.1f} s, {size:.1f} MB, event at {meta['moved_at']} s)")
        self.uploader.submit(tk.video, tk.base + ".json", clip_info(meta, tk.video, tk.codec))


# ---------------------------------------------------------------- short clip (--clip short)
def write_video(jpgs, fps, base):
    """เขียนคลิปที่เบราว์เซอร์เล่นได้: ffmpeg → H.264 .mp4 (ดีที่สุด), ไม่มี ffmpeg → OpenCV VP8 .webm
    คืน (path, codec) หรือ (None, None)"""
    ff = shutil.which("ffmpeg")
    if ff:
        cmd = [ff, "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", f"{fps:.2f}", "-c:v", "mjpeg", "-i", "-",
               "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", base + ".mp4"]
        try:
            p = subprocess.run(cmd, input=b"".join(jpgs), capture_output=True, timeout=120)
            if p.returncode == 0 and os.path.getsize(base + ".mp4") > 1000:
                return base + ".mp4", "h264"
            print("ffmpeg error:", p.stderr.decode(errors="ignore")[-300:])
        except (OSError, subprocess.TimeoutExpired) as e:
            print("ffmpeg failed:", e)
    first = cv2.imdecode(np.frombuffer(jpgs[0], np.uint8), cv2.IMREAD_COLOR)
    h, w = first.shape[:2]
    for fourcc, ext in (("VP80", "webm"), ("avc1", "mp4"), ("mp4v", "mp4")):
        path = f"{base}.{ext}"
        vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*fourcc), fps, (w, h))
        if not vw.isOpened():
            continue
        for j in jpgs:
            vw.write(cv2.imdecode(np.frombuffer(j, np.uint8), cv2.IMREAD_COLOR))
        vw.release()
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            if fourcc == "mp4v":
                print("คำเตือน: ได้คลิป mp4v ซึ่งเบราว์เซอร์มักเล่นไม่ได้ ติดตั้ง ffmpeg เพื่อให้ได้ H.264")
            return path, fourcc.lower()
    return None, None


class ReplayRecorder:
    """เก็บเฟรมย้อนหลังในหน่วยความจำ แล้วตัดคลิปรอบละ 1 คลิปเมื่อมีเหตุการณ์ (ขยับ / GAME_OVER / WIN)"""

    def __init__(self, args, uploader):
        self.pre, self.post, self.uploader = args.pre, args.post, uploader
        self.buf = deque()
        self.pending, self.done = None, set()
        self.dir = os.path.join("captures", "replays")
        os.makedirs(self.dir, exist_ok=True)

    def mark(self, t, round_id, info):
        """จดเวลาเหตุการณ์ (ครั้งแรกของรอบเท่านั้น)"""
        key = round_id if round_id is not None else "none"
        if self.pending is not None or key in self.done:
            return False
        self.pending = {"t": t, "round_id": round_id, **info}
        return True

    def poll(self, t):
        p = self.pending
        if p is None or t < p["t"] + self.post:
            return
        self.pending = None
        self.done.add(p["round_id"] if p["round_id"] is not None else "none")
        frames = [f for f in self.buf if p["t"] - self.pre <= f[0] <= p["t"] + self.post]
        if len(frames) >= 5:
            threading.Thread(target=self._finalize, args=(p, frames), daemon=True).start()

    def _finalize(self, p, frames):
        t0, t1 = frames[0][0], frames[-1][0]
        fps = (len(frames) - 1) / (t1 - t0) if t1 > t0 else 15.0
        rid = safe_round_id(p["round_id"])
        base = os.path.join(self.dir, f"{rid}_{time.strftime('%Y%m%d_%H%M%S')}")
        video, codec = write_video([f[1] for f in frames], fps, base)
        if not video:
            print("ทำคลิปไม่สำเร็จ")
            return
        meta = {"round_id": p["round_id"], "result": p.get("result"), "cause": p.get("cause"), "part": p.get("part"),
                "joint": p.get("joint"), "score": p.get("score"), "moved_at": round(p["t"] - t0, 3),
                "camera_moved_at": round(p["t"] - t0, 3) if p.get("cause") == "camera" else None,
                "moved_ts": epoch_ms(p["t"]) if p.get("cause") == "camera" else None,
                "ended_at": None if p.get("cause") == "camera" else round(p["t"] - t0, 3),
                "clip_started_at": epoch_ms(t0), "duration": round(t1 - t0, 3), "fps": round(fps, 2), "video": os.path.basename(video), "codec": codec,
                "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                "frames": [{"t": round(f[0] - t0, 3), **f[2]} for f in frames]}
        with open(base + ".json", "w", encoding="utf-8") as fp:
            json.dump(meta, fp, ensure_ascii=False)
        print(f"replay saved: {video} ({len(frames)} frames, {fps:.1f} fps, event at {meta['moved_at']} s)")
        self.uploader.submit(video, base + ".json", clip_info(meta, video, codec))

    # ให้เรียกแบบเดียวกับ RoundRecorder ได้
    active = False

    def start(self, t, round_id):
        pass

    def moved(self, t, info):
        self.mark(t, safe_round_id(info.pop("round_id", None)), {"result": "GAME_OVER", "cause": "camera", **info})

    def hit(self, t, info):
        pass

    def finish(self, t, info, post=None):
        if info.get("result") in ("GAME_OVER", "WIN"):
            self.mark(t, safe_round_id(info.pop("round_id", None)), info)

    def add(self, t, img, meta):
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            self.buf.append((t, buf.tobytes(), meta))
            while self.buf and t - self.buf[0][0] > self.pre + self.post + 2:
                self.buf.popleft()

    def close(self):
        pass


# ---------------------------------------------------------------- overlay
def draw_overlay(img, state, det, r, cur, caught, fps, infer_ms, connected):
    h, w = img.shape[:2]
    if det.mode == "judge" and det.ref is not None:
        ok = det.ref_ok
        for j in np.flatnonzero(ok):  # ท่าตั้งต้น (เส้นประสีฟ้า = จุดตอนเริ่มไฟแดง)
            x, y = det.ref[j]
            cv2.rectangle(img, (int(x) - 3, int(y) - 3), (int(x) + 3, int(y) + 3), (255, 200, 0), 1)
    if r is not None and r.valid and r.joint and cur is not None:
        j = JOINTS.index(r.joint)
        cx, cy = map(int, cur[0][j])
        color = (0, 0, 255) if r.score > 1 else (0, 200, 255) if r.score > 0.6 else (0, 200, 0)
        if det.ref is not None:
            rx, ry = map(int, det.ref[j])
            cv2.line(img, (rx, ry), (cx, cy), color, 2, cv2.LINE_AA)
        cv2.rectangle(img, (cx - 16, cy - 16), (cx + 16, cy + 16), color, 3)
        label = f"{r.part}/{r.joint} {r.score:.2f}"
        (tw, _), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        lx = cx + 22 if cx + 22 + tw < w else cx - 22 - tw
        for col, th in (((0, 0, 0), 4), (color, 2)):
            cv2.putText(img, label, (lx, cy + 6), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, th, cv2.LINE_AA)
    bar = STATE_COLOR.get(state, (120, 120, 120))
    cv2.rectangle(img, (0, 0), (w, 36), bar, -1)
    put(img, f"{state or 'WAITING FOR GAME STATE'}   FPS {fps:4.1f}   infer {infer_ms:4.0f} ms", 26, (255, 255, 255), 0.6)
    if det.mode == "ref":
        put(img, "building reference pose...", 62, (0, 200, 255))
    elif r is not None and r.mode == "judge":
        put(img, "no player" if not r.valid else f"score {r.score:.2f} / 1.00", 62,
            (0, 0, 255) if (r.score or 0) > 1 else (255, 255, 255))
    if caught:
        cv2.rectangle(img, (0, h - 44), (w, h), (0, 0, 255), -1)
        put(img, f"MOVED: {caught['part']} / {caught['joint']}  score {caught['score']:.2f}", h - 14, (255, 255, 255), 0.7)
    cv2.circle(img, (w - 16, 18), 7, (0, 220, 0) if connected else (0, 0, 255), -1)


# ---------------------------------------------------------------- app
class App:
    def __init__(self, args):
        self.args = args
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.jpg, self.jseq = None, 0
        self.status = {"state": None}
        self.running = True

    def run(self):
        a = self.args
        link = SimGame(a.calib, a.sim_win, mode=a.sim_mode) if a.sim else Link(a)
        aim = SniperAim(box_w=a.box_w, box_h=a.box_h, limit=a.lock_limit, mode=a.aim_mode, margin=a.hit_margin)
        dance = DanceTargets(radius=a.dance_radius)
        dist = CameraDistance(track_cm=a.track_cm, offset_cm=a.finish_offset_cm)
        t_dist = t_dist_log = 0.0
        mode = None  # โหมดของรอบ (จาก rlgl/game/state) รอบ dance ภาพกลับซ้าย-ขวา
        mq = None if a.sim else link
        det = MotionDetector(DetectorConfig(k_sigma=a.k))
        up = Uploader(a, mq)
        rec = None if a.no_replay else (ReplayRecorder(a, up) if a.clip == "short" else RoundRecorder(a, up))
        cam = Camera(a.source, a.width, a.height)
        pose = MediaPipePose(a.variant)
        state, rid, caught, r = None, None, None, None
        fps = infer_ms = 0.0
        t_prev = t_beat = time.perf_counter()
        t_last_frame = t_warn = time.perf_counter()
        os.makedirs("captures", exist_ok=True)
        print(f"เปิดกล้อง/วิดีโอแล้ว ({a.source}) รอภาพเฟรมแรก…")
        try:
            while self.running:
                frame = cam.read()
                if frame is None:
                    if time.perf_counter() - t_last_frame > 3 and time.perf_counter() - t_warn > 3:
                        t_warn = time.perf_counter()
                        print(f"** อ่านภาพจากกล้อง '{a.source}' ไม่ได้มา {time.perf_counter() - t_last_frame:.0f} วินาที "
                              "เช็ก: ls /dev/video* / v4l2-ctl --list-devices / ลอง --source 1 หรือ --source <ไฟล์วิดีโอ>")
                    time.sleep(0.05)
                    continue
                t_last_frame = time.perf_counter()
                t0 = time.perf_counter()
                cur = pose(frame)
                dt = (time.perf_counter() - t0) * 1000
                infer_ms = 0.9 * infer_ms + 0.1 * dt if infer_ms else dt
                now = time.perf_counter()
                fps = 0.9 * fps + 0.1 / max(now - t_prev, 1e-6) if fps else 1 / max(now - t_prev, 1e-6)
                t_prev = now

                # ----- game state from engine (or --sim)
                msg = link.take_state()
                if msg and msg.get("mode"):
                    mode = msg["mode"]
                if msg and msg.get("state") == "DANCE":
                    if msg.get("pose_n") and msg.get("pose_n") != dance.pose_n:
                        dance.set_pose(msg["pose_n"], msg.get("pose"), cur, frame.shape, now=time.perf_counter(),
                                       lead=msg.get("drag_lead_s"), slide=msg.get("drag_slide_s"))
                        print(f"  pose {msg['pose_n']}/{msg.get('poses_total')}: {msg.get('pose_name')}  ({msg.get('pose')})")
                    dance.on_state(msg)
                if msg and state == "SNIPER" and msg.get("state") in ("SNIPER", "GAME_OVER", "WIN"):
                    # game engine เป็นคนตัดสินว่ายิงโดน: ดูจำนวน hits / shots ใน state
                    hits, shots = msg.get("hits"), msg.get("shots")
                    if isinstance(hits, int) and hits > aim.hits:
                        for _ in range(hits - aim.hits):
                            print(f"  >>> HIT! โดนยิง (ครั้งที่ {hits}) ชีวิตเหลือ {msg.get('lives')}")
                            if rec is not None:
                                rec.hit(now, {"round_id": rid, "part": aim.part, "joint": None, "score": None})
                        aim.hits = hits
                    elif isinstance(shots, int) and shots > aim.shots and msg.get("last_shot") == "miss":
                        print(f"  ... ยิงพลาด (นัดที่ {shots})")
                    if isinstance(shots, int):
                        aim.shots = shots
                if msg and msg.get("state") and msg["state"] != state:
                    new = msg["state"]
                    rid = msg.get("round_id", rid)
                    if mq:
                        mq.round_id = rid
                    if state == "CALIBRATE" and dist.finish_calibration() and mq:
                        # ระยะของเกม 1: ตำแหน่งตอน calibrate = เส้นเริ่ม (เดินมาแล้ว 0 m)
                        mq.publish("rlgl/gateway/progress", dist.start_msg(), qos=1)
                        print(f"distance: จำขนาดตัวที่เส้นเริ่มแล้ว {dist.describe()}")
                    elif state == "CALIBRATE":
                        print(f"distance: {dist.why}")
                    if state == "CALIBRATE":
                        info = det.finish_calibration()
                        print("calibrated:", {k: info.get(k) for k in ("frames", "noise_factor", "ok", "msg")})
                        if mq:
                            mq.publish("rlgl/gateway/vision", {"event": "calibrated", **{k: info.get(k) for k in ("frames", "noise_factor", "ok", "msg")}}, qos=1)
                    if state == "RED_LIGHT":
                        det.stop()
                    if new == "CALIBRATE":
                        det.start_calibration()
                        dist.start_calibration()
                    if new == "RED_LIGHT":
                        det.start_red()
                        caught = None
                    if new in ("GREEN_LIGHT", "CALIBRATE", "IDLE"):
                        caught = None
                    if new == "SNIPER" or state == "SNIPER":
                        aim.reset()
                    if state == "DANCE" and new != "DANCE":
                        dance.reset()
                    print(f"state: {state} → {new}  (round {rid})")
                    state = new
                    if rec is not None:
                        if new in ("CALIBRATE", "GREEN_LIGHT", "TRANSITION", "RED_LIGHT", "SNIPER", "DANCE"):
                            rec.start(now, rid)  # เริ่มอัดตอนเกมเริ่ม (ถ้าอัดรอบนี้อยู่แล้วไม่ทำอะไร)
                        elif new in ("GAME_OVER", "WIN"):
                            res = link.take_result() or msg
                            rec.finish(now, {"round_id": rid, "result": new,
                                             "cause": res.get("reason") or res.get("cause") or ("finish" if new == "WIN" else None),
                                             "part": res.get("part"), "joint": res.get("joint"), "score": res.get("score")})
                        elif new == "IDLE":
                            rec.finish(now, {"result": None, "cause": "idle"}, post=0)

                r = det.update(now, cur)
                if state == "CALIBRATE":
                    dist.add_calibration(cur, frame.shape)
                elif state in a.distance_states and mode in (None, "rlgl"):
                    # ระยะของเกม 1 จากขนาดตัวในภาพ ส่ง 5 ครั้ง/วินาที (ไม่เห็นตัว เช่นตอน servo หันกล้องหนี = ค้างค่าเดิม)
                    d_msg = dist.update(cur, frame.shape)
                    if d_msg is not None and mq and now - t_dist >= 0.2:
                        t_dist = now
                        mq.publish("rlgl/gateway/progress", d_msg, qos=0)
                    if now - t_dist_log >= 1.0:
                        t_dist_log = now
                        print(f"  [{state}] {dist.status()}")

                # ----- publish
                visible = 0 if cur is None else int((np.asarray(cur[1]) > 0.5).sum())  # จุดบนตัว (จาก 17) ที่กล้องเห็นชัด
                calib_frames = len(det.calib_buf) if state == "CALIBRATE" else None
                if state == "RED_LIGHT" and mq:
                    d = r.to_dict()
                    data = {"event": "frame", "motion_score": d["score"], "confidence": d["confidence"],
                            "fps": round(fps, 1), "inference_ms": round(infer_ms, 1), "moved": int(bool(d["moved"])),
                            "valid": int(bool(d["valid"])), "part": d["part"], "joint": d["joint"], "n_joints": d["n_joints"]}
                    if r.joint and cur is not None:
                        x, y = cur[0][JOINTS.index(r.joint)]
                        data["joint_x"] = round(float(x) / frame.shape[1], 3)
                        data["joint_y"] = round(float(y) / frame.shape[0], 3)
                    mq.publish("rlgl/gateway/vision", data, qos=0)
                    if r.triggered:
                        mq.publish("rlgl/gateway/vision", {**data, "event": "moved"}, qos=1)
                elif mq and now - t_beat >= (0.5 if state == "CALIBRATE" else 1.0):
                    t_beat = now  # ตอน calibrate ส่งถี่ขึ้น ให้หน้าเว็บบอกผู้เล่นได้ว่ากล้องเห็นตัวไหม
                    mq.publish("rlgl/gateway/vision", {"event": "heartbeat", "state": state, "player_seen": int(cur is not None),
                                                       "visible_joints": visible, "calib_frames": calib_frames,
                                                       "fps": round(fps, 1), "inference_ms": round(infer_ms, 1)}, qos=0)
                if state == "SNIPER":
                    aim_msg, just_hit = aim.update(now, cur, frame.shape)
                    if aim_msg is not None and mq:
                        mq.publish("rlgl/sniper/aim", aim_msg, qos=0)
                    if just_hit:
                        print(f"  LOCKED: {aim.part} อยู่ในกรอบครบ {aim.limit:.1f} s → กดปุ่มยิงได้")
                        if a.sim:  # --sim ไม่มีคนคุม: ยิงให้เองทันทีที่ lock ครบ
                            aim.hits += 1
                            print(f"  >>> HIT! (sim ยิงเอง) ครั้งที่ {aim.hits}")
                            if rec is not None:
                                rec.hit(now, {"round_id": rid, "part": aim.part, "joint": None, "score": None})
                            link.hit()
                if mode == "dance":
                    dance.watch_orientation(cur)
                if state == "DANCE":
                    dance_msg = dance.update(now, cur, frame.shape, pose.all_points)
                    if dance_msg is not None and mq:
                        mq.publish("rlgl/dance/touch", dance_msg, qos=0)
                if r.triggered:
                    caught = {"part": r.part, "joint": r.joint, "score": r.score}
                    if rec is not None:
                        rec.moved(now, {"round_id": rid, "part": r.part, "joint": r.joint, "score": round(r.score, 3)})
                    if a.sim:
                        link.caught({"part": r.part, "joint": r.joint, "score": round(r.score, 3)})
                    print(f"  >>> MOVED: {r.part}/{r.joint} score={r.score:.2f}")

                # ----- video
                vis = frame.copy()
                if state == "SNIPER":
                    aim.draw_zones(vis)  # พื้นที่ที่ยิงโดนได้ ระบายใต้โครงร่าง
                draw_mp_all(vis, pose.all_points)
                connected = bool(mq and mq.connected) or a.sim
                dance_round = mode == "dance" and state not in (None, "IDLE")
                if dance_round:
                    # รอบ dance: ภาพกลับซ้าย-ขวาเหมือนกระจกทั้งรอบ (calibrate ถึงหน้าผล) ข้อความที่วาดทีหลังจึงอ่านได้ปกติ
                    # ภาพสด: โครงร่างอย่างเดียว (หน้าเว็บวาดเป้าและ HUD เอง) · คลิป: + เป้า + ท่า / คะแนน / ผลของท่า
                    vis = cv2.flip(vis, 1)
                    rec_img = vis.copy()
                    if state == "DANCE":
                        dance.draw(rec_img)
                    if dance.upside_down:  # กล้องกลับหัว: เขียนข้อความบนภาพที่หมุนแล้วหมุนกลับ หน้าเว็บหมุนคลิปอีกทีจะอ่านได้ปกติ
                        rec_img = cv2.rotate(rec_img, cv2.ROTATE_180)
                    draw_overlay(rec_img, state, det, r, None, caught, fps, infer_ms, connected)
                    dance.draw_info(rec_img)
                    if dance.upside_down:
                        rec_img = cv2.rotate(rec_img, cv2.ROTATE_180)
                    if a.stream_box:
                        if state == "DANCE":
                            dance.draw(vis)
                        draw_overlay(vis, state, det, r, None, caught, fps, infer_ms, connected)
                        dance.draw_info(vis)
                elif state == "SNIPER":
                    # คลิปที่อัด: แถบสถานะ + hit box + แถบ lock ครบ
                    # ภาพสด: โครงร่าง + พื้นที่ที่ยิงโดนได้ (หน้าเว็บวาด crosshair, วงเล็ง และป้ายสถานะทับเองอยู่แล้ว)
                    rec_img = vis.copy()
                    draw_overlay(rec_img, state, det, r, cur, caught, fps, infer_ms, connected)
                    aim.draw(rec_img, show_box=True)
                    if a.stream_box:
                        draw_overlay(vis, state, det, r, cur, caught, fps, infer_ms, connected)
                    aim.draw(vis, show_box=a.stream_box)
                else:
                    draw_overlay(vis, state, det, r, cur, caught, fps, infer_ms, connected)
                    rec_img = vis
                if r.triggered:
                    cv2.imwrite(os.path.join("captures", f"moved_r{rid}_{int(time.time())}.jpg"), vis)
                ok, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, a.quality])
                if rec is not None:
                    fmeta = {"state": state, "score": None if r.score is None else round(r.score, 3),
                             "part": r.part, "joint": r.joint, "moved": r.moved}
                    if state == "SNIPER" and aim.last:
                        fmeta.update(in_box=aim.last["in_box"], lock_s=aim.last["lock_s"], part=aim.last["part"])
                    if state == "DANCE" and dance.last:
                        fmeta.update(pose_n=dance.last["pose_n"], touched=dance.last["touched"],
                                     follow=dance.last.get("follow"))
                    rec.add(now, rec_img, fmeta)
                    rec.poll(now)
                with self.lock:
                    if ok:
                        self.jpg, self.jseq = buf.tobytes(), self.jseq + 1
                    self.status = {"state": state, "round_id": rid, "player_seen": cur is not None,
                                   "visible_joints": visible, "calib_frames": calib_frames, "fps": round(fps, 1), "infer_ms": round(infer_ms, 1),
                                   "mqtt": bool(mq and mq.connected), "sim": a.sim, "detector": r.to_dict(),
                                   "caught": caught, "recording": bool(rec and rec.active),
                                   "aim": aim.last if state == "SNIPER" else None,
                                   "dance": dance.last if state == "DANCE" else None,
                                   "last_clip": up.last, "clips_waiting": up.pending}
                    self.cond.notify_all()
        finally:
            if rec is not None:
                rec.close()
            cam.close()
            pose.landmarker.close()
            if mq:
                mq.close()


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Pi client · RLGL</title>
<style>body{margin:0;background:#0E0F1F;color:#F4F1E8;font-family:system-ui,sans-serif;display:flex;gap:16px;padding:16px;flex-wrap:wrap}
img{width:720px;max-width:100%;border:4px solid #05060F}pre{background:#0A0B17;padding:12px;font-size:12px;max-height:540px;overflow:auto;width:420px;white-space:pre-wrap}
h3{margin:0 0 8px;font-size:14px;color:#8F93C9}.err{color:#FF3B4E}</style></head><body>
<div><img src="/stream"><p style="color:#8F93C9;font-size:13px">ฟ้า = ท่าตั้งต้น · กรอบสี = จุดที่ขยับมากสุด (เขียว &lt; 0.6, เหลือง &lt; 1, แดง = เกินเกณฑ์)</p></div>
<div><h3>LOCAL STATUS (/status)</h3><pre id="st"></pre>
<h3>MQTT rlgl/# (ws://<span id="ws"></span>)</h3><pre id="log">connecting…</pre></div>
<script src="https://unpkg.com/mqtt@5/dist/mqtt.min.js"></script>
<script>
async function poll(){try{document.getElementById('st').textContent=JSON.stringify(await (await fetch('/status')).json(),null,1)}catch(e){}setTimeout(poll,500)}poll();
const q=new URLSearchParams(location.search);const ws=q.get('ws')||location.hostname+':9001';document.getElementById('ws').textContent=ws;
const log=document.getElementById('log');const lines=[];
try{const c=mqtt.connect('ws://'+ws);c.on('connect',()=>{log.textContent='connected';c.subscribe('rlgl/#')});
c.on('error',e=>{log.innerHTML='<span class=err>MQTT websocket error: '+e.message+'</span>'});
c.on('message',(t,m)=>{let s=m.toString();if(s.length>220)s=s.slice(0,220)+'…';lines.unshift(t+'  '+s);lines.length=Math.min(lines.length,60);log.textContent=lines.join('\\n')})}
catch(e){log.innerHTML='<span class=err>mqtt.js not loaded (no internet?)</span>'}
</script></body></html>"""


def make_handler(app):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, ctype, body):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = urlparse(self.path).path
            if p == "/":
                self._send(200, "text/html; charset=utf-8", PAGE.encode())
            elif p == "/status":
                with app.lock:
                    s = json.dumps(app.status, ensure_ascii=False, default=str).encode()
                self._send(200, "application/json", s)
            elif p == "/snapshot.jpg":
                with app.lock:
                    jpg = app.jpg
                if jpg:
                    self._send(200, "image/jpeg", jpg)
                else:
                    self._send(503, "text/plain", b"no frame yet")
            elif p == "/stream":
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                last = -1
                try:
                    while True:
                        with app.cond:
                            app.cond.wait_for(lambda: app.jseq != last, timeout=2.0)
                            jpg, last = app.jpg, app.jseq
                        if jpg:
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode()
                                             + b"\r\n\r\n" + jpg + b"\r\n")
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
            else:
                self._send(404, "text/plain", b"not found")

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="picam", help='"picam" = กล้อง CSI บน Pi, ตัวเลข = เว็บแคม (laptop ใช้ 0), ชื่อไฟล์ = วิดีโอทดสอบ')
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--variant", choices=["lite", "full", "heavy"], default="lite")
    ap.add_argument("--k", type=float, default=4.5, help="ความไวของตัวตรวจการขยับ")
    ap.add_argument("--broker", default=os.environ.get("MQTT_HOST", "localhost"), help="IP ของ broker (laptop)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", 1883)))
    ap.add_argument("--device-id", default="gateway-01")
    ap.add_argument("--mqtt-user", default=os.environ.get("MQTT_USER"), help="บัญชี MQTT (หรือ env MQTT_USER)")
    ap.add_argument("--mqtt-pass", default=os.environ.get("MQTT_PASSWORD"), help="รหัส MQTT (หรือ env MQTT_PASSWORD)")
    ap.add_argument("--http-port", type=int, default=8000)
    ap.add_argument("--quality", type=int, default=70)
    ap.add_argument("--sim", action="store_true", help="สลับไฟเองในเครื่อง ไม่ใช้ MQTT")
    ap.add_argument("--sim-mode", choices=["rlgl", "sniper"], default="rlgl", help="(--sim) เกมไหน")
    ap.add_argument("--aim-mode", choices=["body", "box"], default="body",
                    help="sniper: body = crosshair ต้องแตะตัว (หัว ลำตัว แขน ขา) · box = จุดกลางลำตัวอยู่ใน hit box แบบเดิม")
    ap.add_argument("--hit-margin", type=float, default=0.15,
                    help="sniper (body): เผื่อระยะรอบตัวกี่ส่วนของความยาวลำตัว (0.15 = 15%%)")
    ap.add_argument("--box-w", type=float, default=0.22, help="sniper: ความกว้าง hit box ของ --aim-mode box (สัดส่วนของภาพ ต้องตรงกับหน้าเว็บ)")
    ap.add_argument("--box-h", type=float, default=0.34, help="sniper: ความสูง hit box ของ --aim-mode box (สัดส่วนของภาพ)")
    ap.add_argument("--lock-limit", type=float, default=0.5, help="sniper: crosshair แตะตัว / อยู่ในกรอบกี่วินาที = lock (กดยิงตอนนี้ = โดน)")
    ap.add_argument("--stream-box", action="store_true",
                    help="sniper / dance: วาดแถบสถานะ + hit box / เป้าลงภาพสดด้วย (ปกติหน้าเว็บวาดเอง)")
    ap.add_argument("--dance-radius", type=float, default=0.22,
                    help="JUST DANCE: รัศมีเป้าเทียบความยาวลำตัว (ใหญ่ขึ้น = แตะง่ายขึ้น)")
    ap.add_argument("--track-cm", type=float, default=300.0,
                    help="เกม 1: ระยะจากเส้นเริ่มถึงเส้นชัย (ต้องเท่ากับ RLGL_TRACK_CM ของ backend)")
    ap.add_argument("--finish-offset-cm", type=float, default=40.0,
                    help="เกม 1: กล้องอยู่หลังจุดที่ผู้เล่นยืนแตะเส้นชัยกี่ cm (ใช้แปลงขนาดตัวเป็นระยะ)")
    ap.add_argument("--distance-states", default="COUNTDOWN,GREEN_LIGHT,TRANSITION,RED_LIGHT",
                    help="เกม 1: ส่งระยะจากกล้องช่วงไหน (คั่นด้วย ,) ค่าที่กระโดดเกิน 1.6 เท่า (เช่นกล้องหันไปเจอคนดู) จะถูกข้าม "
                         "ถ้ายังมีปัญหาตอน servo หันหนีให้ใช้แค่ RED_LIGHT")
    ap.add_argument("--calib", type=float, default=5.0, help="(--sim) วินาทีที่ให้ยืนนิ่งตอนเริ่ม")
    ap.add_argument("--backend", default=os.environ.get("RLGL_BACKEND"),
                    help="backend ของเว็บ เช่น http://172.20.10.3:8000 (ส่งคลิปไปที่ /clips)")
    ap.add_argument("--upload-token", default=os.environ.get("RLGL_UPLOAD_TOKEN"), help="ถ้า backend ตั้ง RLGL_UPLOAD_TOKEN")
    ap.add_argument("--replay-url", default=None, help="replay_server.py สำหรับทดสอบ เช่น http://172.20.10.2:5000/api/replay")
    ap.add_argument("--clip", choices=["full", "short"], default="full", help="full = ทั้งเกม, short = รอบจังหวะที่ขยับ")
    ap.add_argument("--pre", type=float, default=8.0, help="(--clip short) วินาทีก่อนขยับ")
    ap.add_argument("--post", type=float, default=2.0, help="คลิป: อัดต่ออีกกี่วินาทีหลังจบเกม / หลังขยับ")
    ap.add_argument("--rec-fps", type=float, default=10.0, help="คลิป: fps ของวิดีโอ")
    ap.add_argument("--rec-width", type=int, default=480, help="คลิป: ย่อภาพให้กว้างเท่านี้ (0 = ไม่ย่อ)")
    ap.add_argument("--max-len", type=float, default=300.0, help="คลิป: ยาวสุดกี่วินาที (กันลืมปิด)")
    ap.add_argument("--sim-win", type=int, default=3, help="(--sim) รอดไฟแดงกี่ครั้งถึงชนะ (0 = ไม่มีชนะ)")
    ap.add_argument("--no-replay", action="store_true", help="ไม่ต้องทำคลิป")
    args = ap.parse_args()
    args.distance_states = tuple(x.strip().upper() for x in args.distance_states.split(",") if x.strip())

    app = App(args)
    server = None
    for port in [args.http_port] + [p for p in (8080, 8081, 8888, 5000, 5050, 9090) if p != args.http_port]:
        try:
            server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(app))
            break
        except OSError as e:  # Windows: port ถูกใช้หรือถูกจองไว้ (WinError 10013 / 10048)
            print(f"port {port} ใช้ไม่ได้ ({e.__class__.__name__}) ลอง port ถัดไป")
    if server is None:
        raise SystemExit("หา port ว่างไม่เจอ ลองระบุเองด้วย --http-port 8123")
    server.daemon_threads = True
    worker = threading.Thread(target=app.run, daemon=True)
    worker.start()
    print(f"ภาพสด: http://localhost:{server.server_address[1]}   (Ctrl+C เพื่อหยุด)")
    try:
        while worker.is_alive():
            server.timeout = 0.5
            server.handle_request()
    except KeyboardInterrupt:
        pass
    app.running = False
    worker.join(timeout=20)  # รอปิดไฟล์คลิปที่อัดค้างอยู่
    server.server_close()


if __name__ == "__main__":
    main()
