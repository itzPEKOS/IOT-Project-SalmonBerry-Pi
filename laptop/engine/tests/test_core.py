"""กติกาของ game engine (ไม่ต่อ MQTT จริง: ป้อนข้อความเข้าและดูข้อความที่ส่งออก)"""
import random

import pytest

from engine.core import (AIM, BUTTON, CALIBRATION, CMD, DANCE_LIBRARY, DANCE_MIN_GAP, DANCE_POSES, DANCE_POSES_HARD, DANCE_POSES_MEDIUM, DANCE_TOUCH, DISTANCE, FINISH, HEARTRATE, IMU,
                         MODE, RESULT, STATE, SUBSCRIPTIONS, VISION, Config, Engine, dance_grade)

START_T = 1795686400.0


class Clock:
    def __init__(self):
        self.t = START_T

    def __call__(self):
        return self.t


def make(**overrides):
    # test ทั่วไปไม่บังคับ sensor (sensors=()) test เรื่องเช็ก sensor ระบุเอง
    # และใช้ไฟสลับเองตามเวลา (lights="auto") test ของการกดปุ่มเปลี่ยนไฟระบุ lights="button" เอง
    # drop_failed=False: ใช้ IMU ตัดสินเสมอ (test ทั่วไปไม่ได้ป้อน IMU ตอน calibrate)
    settings = dict(calib_s=5.0, green_s=(4.0, 4.0), transition_s=1.5, red_s=(3.0, 3.0), limit_s=60.0,
                    intro_s=2.0, count_s=3.0, sensors=(), lights="auto", drop_failed=False)
    settings.update(overrides)
    clock, out = Clock(), []
    engine = Engine(Config(**settings), publish=lambda topic, body, qos=0, retain=False: out.append(
        (topic, body, qos, retain)), clock=clock, rng=random.Random(1))
    return engine, clock, out


def online(engine, *devices, status="online"):
    for device in devices:
        engine.message(f"rlgl/status/{device}", {"device_id": device, "status": status})


def ready(engine):
    online(engine, "backend-01", "web-01", "pi", "wrist-01")


def run(engine, clock, seconds, step=0.05):
    for _ in range(round(seconds / step)):
        clock.t += step
        engine.tick()


def run_with_sensors(engine, clock, seconds, imu=True, bpm=72, player=True, distance=None, step=0.05):
    """เดินเวลาพร้อมป้อนข้อมูล sensor: IMU 20 ครั้ง/วิ, ชีพจรและกล้อง 1 ครั้ง/วิ"""
    for i in range(round(seconds / step)):
        clock.t += step
        if imu:
            engine.message(IMU, {"acc_peak": 0.04, "gyro_rms": 2.0})
        if i % 20 == 0:
            if bpm is not None:
                engine.message(HEARTRATE, {"bpm": bpm})
            engine.message(VISION, {"event": "heartbeat", "player_seen": player, "visible_joints": 17 if player else 0})
            if distance is not None:
                engine.message(DISTANCE, {"distance_cm": distance})
        engine.tick()


def sent(out, topic):
    return [body for t, body, _, _ in out if t == topic]


def states(out):
    names = []
    for body in sent(out, STATE):
        if not names or names[-1] != body["state"]:
            names.append(body["state"])
    return names


def start(engine, clock, out):
    """กดครั้งแรก: เริ่ม calibrate"""
    ready(engine)
    ok, round_id = engine.command("start")
    assert ok, round_id
    return round_id


def to_green(engine, clock, out):
    """calibrate 5 วิ → READY → กดเริ่ม → นับถอยหลัง 5 วิ → ไฟเขียวแรก"""
    round_id = start(engine, clock, out)
    run(engine, clock, 5.05)
    assert engine.state == "READY"
    assert engine.command("start")[0]
    run(engine, clock, 5.0)
    assert engine.state == "GREEN_LIGHT"
    return round_id


def to_red(engine, clock, out):
    """ไฟเขียว 4 + หัน 1.5 แล้วเข้าไฟแดงครั้งแรก"""
    round_id = to_green(engine, clock, out)
    run(engine, clock, 5.55)
    assert engine.state == "RED_LIGHT"
    return round_id


def result(out):
    bodies = sent(out, RESULT)
    assert len(bodies) == 1, bodies
    return bodies[0]


# ---------- เริ่มรอบ ----------

def test_announce_clears_an_old_retained_state():
    engine, _, out = make()
    engine.announce()
    topic, body, qos, retain = out[-1]
    assert (topic, body["state"], qos, retain) == (STATE, "IDLE", 1, True)


def test_the_default_round_is_30_seconds_and_only_the_camera_is_required():
    config = Config()
    assert config.limit_s == 30.0
    assert config.sensors == ("camera",)
    assert "wrist-01" not in config.require


def test_start_is_refused_until_the_screen_backend_and_camera_are_online():
    engine, _, out = make()
    online(engine, "backend-01", "web-01")
    ok, reason = engine.command("start")
    assert not ok
    assert "pi" in reason and "wrist-01" not in reason
    assert sent(out, STATE) == []


def test_the_wrist_is_not_needed_to_start():
    engine, _, _ = make(require=Config.require)
    online(engine, "backend-01", "web-01", "pi")
    assert engine.command("start")[0]


def test_the_pi_may_report_as_gateway_01():
    engine, _, _ = make()
    online(engine, "backend-01", "web-01", "gateway-01", "wrist-01")
    assert engine.command("start")[0]


def test_required_devices_can_be_turned_off_for_testing():
    engine, _, _ = make(require=())
    assert engine.command("start")[0]


def test_start_sends_calibrate_with_a_numeric_round_id_and_the_chosen_mode():
    engine, clock, out = make()
    engine.message(MODE, {"mode": "sniper"})
    round_id = start(engine, clock, out)
    body = sent(out, STATE)[-1]
    assert body["state"] == "CALIBRATE"
    assert body["round_id"] == round_id == int(START_T)
    assert body["mode"] == "sniper"
    assert out[-1][2:] == (1, True)  # QoS 1, retain


def test_round_ids_never_repeat_even_when_rounds_start_in_the_same_second():
    engine, clock, out = make()
    first = start(engine, clock, out)
    engine.command("abort")
    second = engine.command("start")[1]
    assert second > first


def test_the_web_command_starts_a_round_and_the_station_button_does_with_button_starts():
    for topic, body, cfg in ((CMD, {"cmd": "start"}, {}), (BUTTON, {"pressed": 1}, {"button_in_menus": True})):
        engine, _, out = make(**cfg)
        ready(engine)
        engine.message(topic, body)
        assert engine.state == "CALIBRATE", topic


def test_the_station_button_on_menu_screens_is_left_to_the_web():
    # หน้าเมนู / หน้าผล: ปุ่มจอย = กดปุ่มที่ไฮไลต์บนหน้าเว็บ (หน้าเว็บส่ง start เองถ้าเลือก START / PLAY AGAIN)
    engine, clock, out = make()
    ready(engine)
    engine.message(BUTTON, {"pressed": 1})
    assert engine.state == "IDLE"
    engine.command("start")
    assert engine.state == "CALIBRATE"
    run(engine, clock, 5.05)
    engine.message(BUTTON, {"pressed": 1})  # READY: ปุ่มจอย = START เหมือนเดิม
    assert engine.state == "COUNTDOWN"
    engine.command("abort")
    engine.message(BUTTON, {"pressed": 1})
    assert engine.state in ("GAME_OVER", "IDLE") and engine.state != "CALIBRATE"


def test_start_is_ignored_while_calibrating_or_counting_down():
    engine, clock, out = make()
    first = start(engine, clock, out)
    assert not engine.command("start")[0]
    run(engine, clock, 5.05)
    engine.command("start")
    run(engine, clock, 1.0)
    assert engine.state == "COUNTDOWN"
    assert not engine.command("start")[0]
    assert engine.round_id == first


# ---------- calibrate และเช็ก sensor ----------

def test_calibration_progress_is_sent_twice_a_second_with_the_resting_heart_rate():
    engine, clock, out = make()
    round_id = start(engine, clock, out)
    engine.message(VISION, {"event": "heartbeat", "player_seen": True})
    for bpm in (70, 0, 74):  # 0 = ESP ยังวัดไม่ได้
        engine.message(HEARTRATE, {"bpm": bpm})
    run(engine, clock, 5.0)
    progress = sent(out, CALIBRATION)
    assert 9 <= len(progress) <= 11
    assert progress[0]["round_id"] == round_id
    assert progress[0]["player_detected"] == 1
    assert progress[-1]["progress"] == 1.0
    assert progress[-1]["done"] == 1
    assert progress[-1]["baseline_s"] == 5.0
    engine.command("abort")
    assert result(out)["bpm_rest"] == 72


def test_calibration_passes_when_every_required_sensor_sends_data():
    engine, clock, out = make(sensors=("imu", "heart", "camera"))
    start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05)
    assert engine.state == "READY"
    final = sent(out, CALIBRATION)[-1]
    assert (final["done"], final["ok"], final["failed"]) == (1, 1, "")
    assert (final["check_imu"], final["check_heart"], final["check_camera"]) == ("ok", "ok", "ok")
    # sensor ที่ไม่บังคับ: off ถ้าไม่มีข้อมูล
    assert (final["check_distance"], final["check_touch"], final["check_station"]) == ("off", "off", "off")


def test_live_checks_show_wait_until_a_sensor_has_sent_enough():
    engine, clock, out = make(sensors=("imu", "heart", "camera"))
    start(engine, clock, out)
    run_with_sensors(engine, clock, 0.5, bpm=None)
    early = sent(out, CALIBRATION)[-1]
    assert early["check_heart"] == "wait"
    assert early["check_camera"] == "ok"
    assert early["done"] == 0


@pytest.mark.parametrize("missing, kwargs", [("imu", {"imu": False}), ("heart", {"bpm": 0}),
                                             ("camera", {"player": False})])
def test_calibration_fails_when_a_required_sensor_is_silent(missing, kwargs):
    engine, clock, out = make(sensors=("imu", "heart", "camera"))
    round_id = start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05, **kwargs)
    assert engine.state == "CALIBRATE_FAILED"
    final = sent(out, CALIBRATION)[-1]
    assert (final["done"], final["ok"], final["failed"]) == (1, 0, missing)
    assert final[f"check_{missing}"] == "fail"
    assert sent(out, STATE)[-1]["round_id"] == round_id
    assert sent(out, RESULT) == []


def test_pressing_again_after_a_failed_check_recalibrates_the_same_round():
    engine, clock, out = make(sensors=("imu", "heart", "camera"))
    round_id = start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05, imu=False)
    assert engine.state == "CALIBRATE_FAILED"
    ok, again = engine.command("start")
    assert ok and again == round_id
    assert engine.state == "CALIBRATE"
    run_with_sensors(engine, clock, 5.05)
    assert engine.state == "READY"


def test_distance_and_station_can_be_required_later():
    engine, clock, out = make(sensors=("imu", "heart", "camera", "distance", "station"))
    start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05, distance=290)
    final = sent(out, CALIBRATION)[-1]
    assert final["check_distance"] == "ok"
    assert final["check_station"] == "fail" and final["failed"] == "station"
    online(engine, "station-01")
    engine.command("start")
    run_with_sensors(engine, clock, 5.05, distance=290)
    assert engine.state == "READY"


def test_the_finish_esp_counts_as_the_touch_sensor():
    engine, clock, out = make(sensors=("imu", "heart", "camera", "touch"))
    start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05)
    assert sent(out, CALIBRATION)[-1]["check_touch"] == "fail"
    online(engine, "finish-01")
    engine.command("start")
    run_with_sensors(engine, clock, 5.05)
    assert engine.state == "READY"
    assert sent(out, CALIBRATION)[-1]["check_touch"] == "ok"


# ---------- READY และนับถอยหลัง ----------

def test_ready_waits_for_the_second_press():
    engine, clock, out = make()
    start(engine, clock, out)
    run(engine, clock, 65.0)
    assert engine.state == "READY"
    assert sent(out, STATE)[-1]["remaining_s"] == 60


def test_the_second_press_plays_the_intro_and_counts_down_before_green():
    engine, clock, out = make(intro_s=2.0, count_s=3.0)
    start(engine, clock, out)
    run(engine, clock, 5.05)
    engine.command("start")
    body = sent(out, STATE)[-1]
    assert (body["state"], body["starts_in_s"], body["intro_s"], body["count_s"]) == ("COUNTDOWN", 5.0, 2.0, 3.0)
    run(engine, clock, 4.9)
    assert engine.state == "COUNTDOWN"
    run(engine, clock, 0.15)
    assert engine.state == "GREEN_LIGHT"
    assert sent(out, STATE)[-1]["remaining_s"] == 60  # เวลาเล่นเริ่มนับตอนไฟเขียว


def test_after_calibrate_the_lights_cycle_green_turn_red():
    engine, clock, out = make()
    to_green(engine, clock, out)
    run(engine, clock, 4 + 1.5 + 3 + 0.05)
    assert states(out) == ["CALIBRATE", "READY", "COUNTDOWN", "GREEN_LIGHT", "TRANSITION", "RED_LIGHT",
                           "GREEN_LIGHT"]


def test_the_state_is_repeated_every_second_with_the_time_left():
    engine, clock, out = make()
    to_green(engine, clock, out)
    before = len(sent(out, STATE))
    run(engine, clock, 3.0)
    green = sent(out, STATE)[before - 1:]
    assert all(body["state"] == "GREEN_LIGHT" for body in green)
    assert len(green) >= 3
    assert green[0]["remaining_s"] == 60
    assert green[-1]["remaining_s"] == 57


# ---------- ตัดสินไฟแดง ----------

def test_camera_movement_on_red_is_game_over_with_the_body_part():
    engine, clock, out = make()
    round_id = to_red(engine, clock, out)
    run(engine, clock, 1.0)
    engine.message(VISION, {"event": "moved", "round_id": round_id, "part": "left_arm", "joint": "left_wrist",
                            "score": 1.374})
    engine.tick()
    body = result(out)
    assert body["result"] == "GAME_OVER" and body["reason"] == "camera"
    assert body["caught_part"] == "left_arm"
    assert body["caught_score_ratio"] == 1.37
    assert body["caught_red_s"] == pytest.approx(1.0, abs=0.15)
    # ชื่อ field ที่ pi_client.py อ่านตอนทำคลิป
    assert (body["cause"], body["part"], body["score"]) == ("camera", "left_arm", 1.37)
    assert states(out)[-1] == "GAME_OVER"


def test_the_new_pi_client_sends_the_ratio_as_motion_score():
    # pi_client.py (28 พ.ย.) ส่ง motion_score = การขยับเทียบเกณฑ์ (1.0 = เกณฑ์)
    engine, clock, out = make()
    round_id = to_red(engine, clock, out)
    engine.message(VISION, {"event": "moved", "round_id": round_id, "part": "right_leg", "motion_score": 1.528,
                            "moved": 1, "valid": 1})
    engine.tick()
    body = result(out)
    assert (body["caught_part"], body["caught_score_ratio"], body["score"]) == ("right_leg", 1.53, 1.53)


def test_the_result_is_sent_before_the_final_state():
    # pi_client.py อ่านผลล่าสุดตอนได้ state GAME_OVER
    engine, clock, out = make()
    round_id = to_red(engine, clock, out)
    engine.message(VISION, {"event": "moved", "round_id": round_id, "part": "head", "score": 1.2})
    engine.tick()
    topics = [t for t, *_ in out]
    assert topics.index(RESULT) < len(topics) - 1
    assert topics[-1] == STATE


def test_camera_movement_outside_red_or_from_an_old_round_is_ignored():
    engine, clock, out = make()
    round_id = to_green(engine, clock, out)
    run(engine, clock, 1.0)
    engine.message(VISION, {"event": "moved", "round_id": round_id, "part": "head", "score": 2.0})
    run(engine, clock, 4.6)
    assert engine.state == "RED_LIGHT"
    engine.message(VISION, {"event": "moved", "round_id": round_id - 1, "part": "head", "score": 2.0})
    engine.tick()
    assert sent(out, RESULT) == []


def test_wrist_movement_on_red_needs_two_samples_in_a_row():
    engine, clock, out = make()
    to_red(engine, clock, out)
    run(engine, clock, 0.5)
    engine.message(IMU, {"acc_peak": 0.6, "gyro_rms": 10})
    engine.message(IMU, {"acc_peak": 0.05, "gyro_rms": 3})
    engine.tick()
    assert sent(out, RESULT) == []
    engine.message(IMU, {"acc_peak": 0.1, "gyro_rms": 80})
    engine.message(IMU, {"acc_peak": 0.5, "gyro_rms": 5})
    engine.tick()
    body = result(out)
    assert (body["result"], body["reason"]) == ("GAME_OVER", "imu")
    assert "caught_part" not in body


def test_wrist_samples_right_after_the_light_turns_red_are_ignored():
    # ค่าที่วัดตอนยังหันกล้องอยู่อาจมาถึงช้า
    engine, clock, out = make(imu_grace_s=0.3)
    to_red(engine, clock, out)
    for _ in range(3):
        engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 100})
    engine.tick()
    assert sent(out, RESULT) == []


def test_camera_and_wrist_together_is_reason_both():
    engine, clock, out = make()
    round_id = to_red(engine, clock, out)
    run(engine, clock, 0.5)
    engine.message(IMU, {"acc_peak": 0.7, "gyro_rms": 5})
    engine.message(IMU, {"acc_peak": 0.7, "gyro_rms": 5})
    engine.message(VISION, {"event": "moved", "round_id": round_id, "part": "torso", "score": 1.1})
    engine.tick()
    assert result(out)["reason"] == "both"


def test_movement_on_green_and_during_the_countdown_is_allowed():
    engine, clock, out = make()
    start(engine, clock, out)
    run(engine, clock, 5.05)
    engine.command("start")
    for _ in range(5):
        engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 120})
    run(engine, clock, 6.0)
    assert engine.state == "GREEN_LIGHT"
    for _ in range(5):
        engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 120})
    engine.tick()
    assert sent(out, RESULT) == []


# ---------- เส้นชัยและเวลา ----------

def test_touching_the_finish_on_green_wins():
    engine, clock, out = make()
    round_id = to_green(engine, clock, out)
    run(engine, clock, 2.0)
    engine.message(FINISH, {"touched": 1, "round_id": round_id})
    engine.tick()
    body = result(out)
    assert (body["result"], body["reason"]) == ("WIN", "touch")
    assert body["duration_s"] == pytest.approx(2.0, abs=0.1)  # นับจากไฟเขียวแรก
    assert body["started_at"] == int(START_T * 1000)
    assert states(out)[-1] == "WIN"


def test_touching_the_finish_before_green_does_nothing():
    engine, clock, out = make()
    start(engine, clock, out)
    run(engine, clock, 5.05)
    engine.command("touch")
    engine.command("start")
    engine.command("touch")
    engine.tick()
    assert sent(out, RESULT) == []


def test_touching_the_finish_on_red_is_game_over():
    engine, clock, out = make()
    to_red(engine, clock, out)
    engine.command("touch")
    engine.tick()
    assert (result(out)["result"], result(out)["reason"]) == ("GAME_OVER", "finish_during_red")


def test_running_out_of_time_is_game_over():
    engine, clock, out = make(limit_s=10.0)
    to_green(engine, clock, out)
    run(engine, clock, 10.1)
    body = result(out)
    assert (body["result"], body["reason"]) == ("GAME_OVER", "timeout")
    assert body["duration_s"] == 10.0


def test_the_result_stays_until_the_next_round_starts():
    # หน้าเว็บแสดงผลรอบจนกว่าจะกด PLAY AGAIN หรือรอบใหม่เริ่ม จึงไม่กลับ IDLE เอง
    engine, clock, out = make()
    first = to_green(engine, clock, out)
    run(engine, clock, 1.0)
    engine.command("touch")
    run(engine, clock, 120.0)
    assert engine.state == "WIN"
    assert sent(out, STATE)[-1]["state"] == "WIN"
    clock.t += 1
    ok, second = engine.command("start")
    assert ok and second > first
    assert sent(out, STATE)[-1]["state"] == "CALIBRATE"


# ---------- ยกเลิกรอบ ----------

@pytest.mark.parametrize("device, reason", [("web-01", "disconnect"), ("backend-01", "disconnect"),
                                            ("pi", "camera_lost")])
def test_a_device_dropping_out_mid_round_aborts_it(device, reason):
    engine, clock, out = make()
    to_green(engine, clock, out)
    online(engine, device, status="offline")
    engine.tick()
    body = result(out)
    assert (body["result"], body["reason"]) == ("ABORTED", reason)
    assert engine.state == "IDLE"
    assert sent(out, STATE)[-1]["state"] == "IDLE"


def test_a_device_dropping_out_while_ready_also_aborts():
    engine, clock, out = make()
    start(engine, clock, out)
    run(engine, clock, 5.05)
    online(engine, "pi", status="offline")
    assert (result(out)["result"], engine.state) == ("ABORTED", "IDLE")


def test_the_wrist_dropping_out_does_not_stop_the_round():
    engine, clock, out = make()
    to_green(engine, clock, out)
    online(engine, "wrist-01", status="offline")
    engine.tick()
    assert sent(out, RESULT) == [] and engine.state == "GREEN_LIGHT"


# ---------- sensor ที่ไม่บังคับ ----------

def test_a_missing_optional_sensor_still_lets_the_round_start():
    engine, clock, out = make(sensors=("camera",))
    start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05, imu=False, bpm=0)
    assert engine.state == "READY"
    final = sent(out, CALIBRATION)[-1]
    assert (final["ok"], final["check_camera"], final["check_imu"], final["check_heart"]) == (1, "ok", "off", "off")
    assert final["skipped"] == "imu,heart,distance,touch,station"


def test_without_imu_at_calibrate_the_wrist_does_not_judge_red():
    engine, clock, out = make(sensors=("camera",), drop_failed=True)
    start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05, imu=False)
    engine.command("start")
    run(engine, clock, 5.0 + 5.55)
    assert engine.state == "RED_LIGHT"
    run(engine, clock, 0.5)
    for _ in range(4):  # ค่าเพี้ยนจาก IMU ที่ calibrate ไม่ผ่าน ต้องไม่ทำให้แพ้
        engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 150})
    engine.tick()
    assert sent(out, RESULT) == []


def test_with_imu_at_calibrate_the_wrist_still_judges_red():
    engine, clock, out = make(sensors=("camera",), drop_failed=True)
    start(engine, clock, out)
    run_with_sensors(engine, clock, 5.05)
    engine.command("start")
    run(engine, clock, 5.0 + 5.55)
    run(engine, clock, 0.5)
    engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 150})
    engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 150})
    engine.tick()
    assert result(out)["reason"] == "imu"


def test_the_operator_can_abort():
    engine, clock, out = make()
    start(engine, clock, out)
    engine.message(CMD, {"cmd": "abort"})
    assert (result(out)["result"], engine.state) == ("ABORTED", "IDLE")


def test_losing_the_broker_aborts_with_reason_disconnect():
    engine, clock, out = make()
    start(engine, clock, out)
    assert engine.abort("disconnect")[0]
    assert result(out)["reason"] == "disconnect"
    assert not engine.abort("disconnect")[0]  # ไม่มีรอบแล้ว


# ---------- โหมด sniper ----------

def sniper_round(**overrides):
    engine, clock, out = make(**overrides)
    engine.message(MODE, {"mode": "sniper"})
    round_id = start(engine, clock, out)
    run(engine, clock, 5.05)
    assert engine.state == "READY"
    engine.command("start")
    run(engine, clock, 5.0)
    assert engine.state == "SNIPER"
    return engine, clock, out, round_id


def lock(engine, round_id, seconds):
    engine.message(AIM, {"round_id": round_id, "in_box": 1, "lock_s": seconds, "lock_limit_s": 1.0})


def test_sniper_starts_with_three_lives_after_the_countdown():
    engine, _, out, _ = sniper_round()
    body = sent(out, STATE)[-1]
    assert (body["state"], body["mode"], body["lives"], body["hits"], body["dodges"]) == ("SNIPER", "sniper", 3, 0, 0)
    assert "COUNTDOWN" in states(out)


def test_auto_fire_a_full_lock_is_one_hit_and_is_sent_at_once():
    engine, clock, out, round_id = sniper_round(sniper_fire=False)
    lock(engine, round_id, 0.5)
    lock(engine, round_id, 1.0)
    lock(engine, round_id, 1.0)  # ยังล็อกอยู่ ไม่นับซ้ำ
    body = sent(out, STATE)[-1]
    assert (body["lives"], body["hits"]) == (2, 1)
    lock(engine, round_id, 0.0)
    lock(engine, round_id, 1.0)
    assert sent(out, STATE)[-1]["hits"] == 2


def test_auto_fire_three_hits_lose_the_sniper_round():
    engine, clock, out, round_id = sniper_round(sniper_fire=False)
    for _ in range(3):
        lock(engine, round_id, 1.0)
        lock(engine, round_id, 0.0)
    engine.tick()
    body = result(out)
    assert (body["result"], body["reason"], body["mode"], body["hits"]) == ("GAME_OVER", "hits", "sniper", 3)


def test_fast_wrist_moves_count_as_dodges_and_never_lose():
    engine, clock, out, round_id = sniper_round(dodge_gap_s=0.5)
    for _ in range(4):
        engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 150})
        engine.message(IMU, {"acc_peak": 0.1, "gyro_rms": 5})
        run(engine, clock, 0.6)
    engine.command("abort")
    body = result(out)
    assert (body["dodges"], body["hits"]) == (4, 0)


def test_the_runner_wins_when_the_sniper_clock_runs_out():
    engine, clock, out, _ = sniper_round(sniper_limit_s=20.0)
    run(engine, clock, 20.1)
    assert (result(out)["result"], result(out)["reason"]) == ("WIN", "survived")
    assert engine.state == "WIN"


def test_touching_the_finish_does_nothing_in_sniper():
    engine, clock, out, round_id = sniper_round()
    engine.message(FINISH, {"touched": 1, "round_id": round_id})
    engine.command("touch")
    run(engine, clock, 1.0)
    assert engine.state == "SNIPER" and sent(out, RESULT) == []


def test_half_a_second_in_the_box_is_enough_to_hit():
    assert Config().lock_limit_s == 0.5
    engine, clock, out, round_id = sniper_round()
    # Pi รุ่นเก่าส่ง lock_limit_s 1.0 มา: engine ใช้เกณฑ์ของตัวเอง (0.5 วิ)
    engine.message(AIM, {"round_id": round_id, "in_box": 1, "lock_s": 0.55, "lock_limit_s": 1.0})
    press(engine)
    body = sent(out, STATE)[-1]
    assert (body["hits"], body["lives"], body["lock_limit_s"], body["fire_cooldown_s"]) == (1, 2, 0.5, 0.5)


def test_sniper_rounds_last_60_seconds_and_red_light_keeps_its_own_limit():
    assert Config().sniper_limit_s == 60.0 and Config().limit_s == 30.0
    engine, clock, out, _ = sniper_round(limit_s=30.0)
    body = sent(out, STATE)[-1]
    assert (body["remaining_s"], body["limit_s"]) == (60, 60.0)
    run(engine, clock, 59.0)
    assert engine.state == "SNIPER"  # ยังไม่หมดเวลาแม้เกิน 30 วิของเกม red light
    run(engine, clock, 1.1)
    assert (result(out)["reason"], result(out)["duration_s"], result(out)["limit_s"]) == ("survived", 60.0, 60.0)


def test_red_light_rounds_still_use_limit_s():
    engine, clock, out = make(limit_s=30.0)
    to_green(engine, clock, out)
    assert sent(out, STATE)[-1]["limit_s"] == 30.0


# ---------- เกม 1: คนคุมกดปุ่ม joystick เปลี่ยนไฟ ----------

def press(engine):
    """กดปุ่ม START บน joystick (ESP2) หนึ่งครั้ง"""
    engine.message(BUTTON, {"pressed": 1})


def test_lights_change_by_the_joystick_button_by_default():
    assert Config().lights == "button"


def test_green_stays_until_the_button_then_yellow_then_red_until_the_next_press():
    engine, clock, out = make(lights="button", transition_s=1.5)
    to_green(engine, clock, out)
    run(engine, clock, 20.0)
    assert engine.state == "GREEN_LIGHT"
    press(engine)
    assert engine.state == "TRANSITION"  # เตือน 1.5 วิ ให้ผู้เล่นหยุดก่อน
    run(engine, clock, 1.55)
    assert engine.state == "RED_LIGHT"
    run(engine, clock, 20.0)
    assert engine.state == "RED_LIGHT"
    press(engine)
    assert engine.state == "GREEN_LIGHT"
    assert states(out)[-4:] == ["GREEN_LIGHT", "TRANSITION", "RED_LIGHT", "GREEN_LIGHT"]


def test_a_press_during_the_yellow_warning_is_ignored():
    engine, clock, out = make(lights="button")
    to_green(engine, clock, out)
    press(engine)
    ok, _ = engine.command("start")
    assert not ok and engine.state == "TRANSITION"


def test_red_by_button_is_judged_by_camera_and_wrist():
    engine, clock, out = make(lights="button")
    round_id = to_green(engine, clock, out)
    press(engine)
    run(engine, clock, 2.5)
    assert engine.state == "RED_LIGHT"
    engine.message(VISION, {"event": "moved", "round_id": round_id, "part": "head", "motion_score": 1.2})
    engine.tick()
    assert (result(out)["result"], result(out)["reason"]) == ("GAME_OVER", "camera")


def test_the_30_second_limit_still_applies_with_the_button():
    engine, clock, out = make(lights="button", limit_s=30.0)
    to_green(engine, clock, out)
    run(engine, clock, 30.1)
    assert (result(out)["result"], result(out)["reason"]) == ("GAME_OVER", "timeout")


def test_keyboard_r_and_g_do_the_same_as_the_button():
    engine, clock, out = make(lights="button")
    to_green(engine, clock, out)
    assert engine.command("red")[0]
    assert engine.state == "TRANSITION"
    run(engine, clock, 1.55)
    assert not engine.command("red")[0] or engine.state == "RED_LIGHT"
    assert engine.command("green")[0]
    assert engine.state == "GREEN_LIGHT"
    engine.message(CMD, {"cmd": "red"})
    assert engine.state == "TRANSITION"


def test_r_and_g_only_work_with_button_lights_while_playing():
    engine, clock, out = make(lights="auto")
    to_green(engine, clock, out)
    assert not engine.command("red")[0]
    engine, clock, out = make(lights="button")
    start(engine, clock, out)
    assert not engine.command("red")[0]  # ยัง calibrate อยู่
    assert engine.state == "CALIBRATE"


def test_the_button_in_sniper_fires_and_misses_without_a_lock():
    engine, clock, out, _ = sniper_round(lights="button")
    press(engine)
    body = sent(out, STATE)[-1]
    assert engine.state == "SNIPER"
    assert (body["lives"], body["hits"], body["shots"], body["misses"], body["last_shot"]) == (3, 0, 1, 1, "miss")


# ---------- sniper: lock ครบแล้วกดปุ่มยิง ----------

def test_sniper_fire_is_the_default():
    assert Config().sniper_fire is True


def test_a_full_lock_alone_does_not_hit():
    engine, clock, out, round_id = sniper_round()
    lock(engine, round_id, 1.0)
    lock(engine, round_id, 2.5)
    assert sent(out, STATE)[-1]["lives"] == 3


def test_fire_after_a_full_lock_hits_once_per_lock():
    engine, clock, out, round_id = sniper_round()
    lock(engine, round_id, 1.2)
    press(engine)
    body = sent(out, STATE)[-1]
    assert (body["lives"], body["hits"], body["last_shot"]) == (2, 1, "hit")
    press(engine)  # กดรัวภายใน cooldown: ไม่นับ
    assert sent(out, STATE)[-1]["shots"] == 1
    run(engine, clock, 0.3)
    lock(engine, round_id, 1.6)  # ยังอยู่ใน lock เดิม
    run(engine, clock, 0.3)
    press(engine)
    body = sent(out, STATE)[-1]
    assert (body["lives"], body["misses"], body["last_shot"]) == (2, 1, "miss")
    lock(engine, round_id, 0.0)  # หลุดกรอบ แล้วล็อกใหม่
    lock(engine, round_id, 1.0)
    run(engine, clock, 0.6)
    lock(engine, round_id, 1.0)
    press(engine)
    assert (sent(out, STATE)[-1]["hits"], sent(out, STATE)[-1]["lives"]) == (2, 1)


def test_fire_before_the_lock_is_full_is_a_miss():
    engine, clock, out, round_id = sniper_round()
    lock(engine, round_id, 0.3)
    press(engine)
    body = sent(out, STATE)[-1]
    assert (body["lives"], body["misses"]) == (3, 1)


def test_fire_on_old_aim_data_is_a_miss():
    engine, clock, out, round_id = sniper_round()
    lock(engine, round_id, 1.0)
    run(engine, clock, 1.0)  # Pi เงียบไป 1 วินาที (เกิน aim_fresh_s)
    press(engine)
    assert sent(out, STATE)[-1]["lives"] == 3


def test_three_fired_hits_lose_the_round_and_the_result_has_shots():
    engine, clock, out, round_id = sniper_round()
    for _ in range(3):
        lock(engine, round_id, 1.0)
        engine.message(CMD, {"cmd": "fire"})
        lock(engine, round_id, 0.0)
        run(engine, clock, 0.6)
    body = result(out)
    assert (body["result"], body["reason"], body["hits"], body["shots"], body["misses"]) == ("GAME_OVER", "hits", 3, 3, 0)


def test_camera_only_ignores_the_wrist():
    engine, clock, out = make(judge=("camera",))
    to_red(engine, clock, out)
    run(engine, clock, 0.5)
    for _ in range(5):
        engine.message(IMU, {"acc_peak": 0.9, "gyro_rms": 150})
    engine.tick()
    assert sent(out, RESULT) == []


def test_the_joystick_on_the_finish_esp_counts_as_the_station():
    # joystick + servo ย้ายจาก ESP สถานี (station-01) ไปอยู่ ESP เส้นชัย (finish-01)
    engine, clock, out = make(sensors=("camera", "station"))
    start(engine, clock, out)
    online(engine, "finish-01")
    run_with_sensors(engine, clock, 5.05)
    assert sent(out, CALIBRATION)[-1]["check_station"] == "ok"
    assert engine.state == "READY"


def test_every_shot_is_logged_with_its_time_hit_and_lock():
    engine, clock, out, round_id = sniper_round()
    run(engine, clock, 2.0)
    lock(engine, round_id, 0.4)
    press(engine)                      # 2.0 s: พลาด (ยังไม่ครบ lock)
    run(engine, clock, 3.0)
    lock(engine, round_id, 1.1)
    press(engine)                      # 5.0 s: โดน
    assert sent(out, STATE)[-1]["last_shot_t"] == 5.0
    for _ in range(2):
        lock(engine, round_id, 0.0)
        run(engine, clock, 1.0)
        lock(engine, round_id, 1.0)
        press(engine)
    engine.tick()
    body = result(out)
    assert body["shot_log"] == [
        {"n": 1, "t": 2.0, "hit": 0, "lock_s": 0.4},
        {"n": 2, "t": 5.0, "hit": 1, "lock_s": 1.1},
        {"n": 3, "t": 6.0, "hit": 1, "lock_s": 1.0},
        {"n": 4, "t": 7.0, "hit": 1, "lock_s": 1.0},
    ]
    assert (body["shots"], body["misses"], body["hits"], body["lives_left"]) == (4, 1, 3, 0)


def test_a_shot_on_stale_aim_logs_no_lock():
    engine, clock, out, round_id = sniper_round()
    lock(engine, round_id, 1.0)
    run(engine, clock, 1.0)
    press(engine)
    engine.command("abort")
    assert result(out)["shot_log"] == [{"n": 1, "t": 1.0, "hit": 0, "lock_s": 0.0}]


def test_auto_fire_hits_are_logged_too():
    engine, clock, out, round_id = sniper_round(sniper_fire=False)
    run(engine, clock, 3.0)
    lock(engine, round_id, 1.0)
    engine.command("abort")
    body = result(out)
    assert (body["shots"], body["shot_log"]) == (1, [{"n": 1, "t": 3.0, "hit": 1, "lock_s": 1.0}])


def test_a_red_light_result_has_no_sniper_fields():
    engine, clock, out = make()
    to_green(engine, clock, out)
    engine.command("abort")
    assert "shot_log" not in result(out) and "lives_left" not in result(out)


# ---------- โหมด JUST DANCE ----------

def dance_round(**overrides):
    settings = {"dance_poses": 4, "dance_pose_s": 3.0, "dance_gap_s": 0.8, "dance_drag_every": 0, **overrides}
    engine, clock, out = make(**settings)
    engine.message(MODE, {"mode": "dance"})
    round_id = start(engine, clock, out)
    run(engine, clock, 5.05)
    assert engine.state == "READY"
    engine.command("start")
    run(engine, clock, 5.0)
    assert engine.state == "DANCE"
    return engine, clock, out, round_id


def wanted(body):
    return [t.split(":")[0] for t in body["pose"].split(",") if "=" not in t]


def touch(engine, round_id, parts, pose_n=None):
    engine.message(DANCE_TOUCH, {"round_id": round_id, "pose_n": pose_n if pose_n is not None else engine.pose_n,
                                 "touched": ",".join(parts)})


def test_dance_topic_is_subscribed_and_the_first_pose_is_hands_up():
    assert DANCE_TOUCH in SUBSCRIPTIONS
    engine, _, out, _ = dance_round()
    body = sent(out, STATE)[-1]
    assert (body["state"], body["mode"], body["pose_n"], body["poses_total"]) == ("DANCE", "dance", 1, 4)
    assert body["pose_name"] == "HANDS UP" and wanted(body) == ["lh", "rh"]
    assert body["phase"] == "pose" and body["pose_left_s"] == 3.0 and body["touched"] == ""
    assert body["next1"] and body["score"] == 0 and body["limit_s"] == 4 * 3.8


def test_touching_every_target_fast_is_perfect_and_builds_a_combo():
    engine, clock, out, round_id = dance_round()
    run(engine, clock, 0.5)
    touch(engine, round_id, ["lh"])
    assert sent(out, STATE)[-1]["touched"] == "lh"  # ส่งทันทีที่แตะเป้าแรก
    touch(engine, round_id, ["lh", "rh"])
    body = sent(out, STATE)[-1]
    assert (body["last_judgement"], body["last_points"], body["combo"], body["perfect"]) == ("perfect", 300, 1, 1)
    assert body["phase"] == "gap"
    run(engine, clock, 0.85)
    assert engine.pose_n == 2 and engine.pose_phase == "pose"
    run(engine, clock, 0.2)
    touch(engine, round_id, wanted(sent(out, STATE)[-1]))
    body = sent(out, STATE)[-1]
    assert (body["last_judgement"], body["combo"], body["last_points"]) == ("perfect", 2, 330)  # combo bonus +10%


def test_late_touch_is_good_and_timeout_is_miss_that_resets_the_combo():
    engine, clock, out, round_id = dance_round()
    run(engine, clock, 2.0)  # เกินครึ่งของ 3 วิ
    touch(engine, round_id, ["lh", "rh"])
    assert engine.last_judgement == "good" and engine.score == 100 and engine.combo == 1
    run(engine, clock, 0.85)
    first = wanted(sent(out, STATE)[-1])[0]
    touch(engine, round_id, [first])
    run(engine, clock, 3.05)
    assert engine.last_judgement == "miss" and engine.combo == 0
    assert engine.score == 100 + 25  # แตะได้ 1 เป้า = คะแนนปลอบใจ 25
    assert engine.pose_log[-1]["touched"] == 1 and engine.pose_log[-1]["time_s"] is None


def test_touches_for_an_old_pose_or_another_round_are_ignored():
    engine, clock, out, round_id = dance_round()
    touch(engine, round_id, ["lh", "rh"], pose_n=7)
    touch(engine, "999", ["lh", "rh"])
    assert engine.pose_touched == {} and engine.score == 0


def test_the_round_ends_with_a_result_and_pose_log_after_the_last_pose():
    engine, clock, out, round_id = dance_round(dance_poses=3)
    for _ in range(3):
        run(engine, clock, 0.3)
        touch(engine, round_id, wanted(sent(out, STATE)[-1]))
        run(engine, clock, 0.85)
    result = sent(out, RESULT)[-1]
    assert (result["result"], result["reason"], result["mode"]) == ("WIN", "complete", "dance")
    assert (result["perfect"], result["good"], result["misses"], result["max_combo"], result["poses"]) == (3, 0, 0, 3, 3)
    assert result["score"] == 300 + 330 + 360 and result["grade"] == "A"
    assert [p["n"] for p in result["pose_log"]] == [1, 2, 3]
    assert all(p["result"] == "perfect" and p["points"] > 0 for p in result["pose_log"])
    assert engine.state == "WIN"


def test_the_joystick_does_nothing_while_dancing_and_abort_works():
    engine, clock, out, round_id = dance_round()
    ok, why = engine.command("start")
    assert not ok and engine.state == "DANCE"
    assert engine.command("abort")[0] and engine.state == "IDLE"


def reasonable(name, part, dx, dy):
    """ตำแหน่งที่ร่างกายทำได้จริง: เท้าต่ำกว่าสะโพก, เข่าระดับเข่า, หัวระดับหัว, มือไม่เกินระยะเอื้อมจากไหล่ข้างนั้น"""
    import math
    if part in ("lf", "rf"):
        assert dy >= 2.0, (name, part, dy)
    elif part in ("lk", "rk"):
        assert 1.2 <= dy <= 1.9, (name, part, dy)
    elif part == "hd":
        assert -0.7 <= dy <= -0.2 and abs(dx) <= 0.5, (name, part, dx, dy)
    elif part == "w":
        assert 0.9 <= dy <= 1.5 and abs(dx) <= 0.5, (name, part, dx, dy)
    else:
        shoulder = -0.35 if part == "lh" else 0.35
        bending = 1.2 <= dy <= 1.8 and abs(dx) <= 0.5  # ก้มแตะเข่าได้
        assert math.hypot(dx - shoulder, dy) <= 1.25 or bending, (name, part, dx, dy)
    assert abs(dx) <= 1.4, (name, part, dx)


def test_dance_grade_and_pose_library_are_reachable():
    assert dance_grade(0, 16) == "D" and dance_grade(300 * 16, 16) == "A" and dance_grade(6000, 16) == "S"
    names = [p[0] for p in DANCE_POSES]
    assert names[0] == "HANDS UP" and len(set(names)) == len(names) and len(DANCE_POSES) >= 35
    for name, targets, drag in DANCE_POSES:
        if drag:
            part, path = drag
            assert not targets and part in ("lh", "rh", "lk", "rk", "w", "hd") and 2 <= len(path) <= 12, name
            for dx, dy in path:
                reasonable(name, part, dx, dy)
            continue
        assert 2 <= len(targets) <= 4, name
        assert len({p for p, _, _ in targets}) == len(targets), name
        for part, dx, dy in targets:
            reasonable(name, part, dx, dy)
    used = {t[0] for _, ts, _ in DANCE_POSES for t in ts} | {d[0] for _, _, d in DANCE_POSES if d}
    assert used == {"lh", "rh", "lf", "rf", "lk", "rk", "w", "hd"}
    assert sum(1 for _, _, d in DANCE_POSES if d) >= 14


def test_medium_poses_have_more_circles_and_are_reachable():
    names = [p[0] for p in DANCE_POSES_MEDIUM]
    assert len(set(names)) == len(names) and len(DANCE_POSES_MEDIUM) >= 40
    touches = [(n, ts) for n, ts, d in DANCE_POSES_MEDIUM if not d]
    for name, targets in touches:
        assert 3 <= len(targets) <= 4, name  # MEDIUM: วงเยอะขึ้น ทุกท่ามี 3-4 วง
        assert len({p for p, _, _ in targets}) == len(targets), name
        for part, dx, dy in targets:
            reasonable(name, part, dx, dy)
    easy = [len(ts) for _, ts, d in DANCE_POSES if not d]
    medium = [len(ts) for _, ts in touches]
    assert sum(medium) / len(medium) > sum(easy) / len(easy) + 0.5


MEDIUM_SONG = {"dance_bpm": 134.0, "dance_offset_s": 0.18, "dance_song_s": 60.0,
               "dance_song_file": "dance_treefarm.mp3", "dance_song_title": "Christmas Tree Farm"}


def test_level_from_the_web_picks_the_song_and_the_pose_library():
    engine, clock, out = make(dance_bpm=116.0, dance_song_file="dance.mp3", dance_song_title="Last Christmas",
                              dance_levels={"medium": MEDIUM_SONG})
    engine.message(MODE, {"mode": "dance", "level": "medium"})
    idle = sent(out, STATE)[-1]
    assert (idle["level"], idle["song"], idle["song_title"]) == ("medium", "dance_treefarm.mp3", "Christmas Tree Farm")
    round_id = start(engine, clock, out)
    run(engine, clock, 5.05)
    engine.command("start")
    run(engine, clock, 5.0)
    assert engine.state == "DANCE" and engine.c.dance_bpm == 134.0 and engine.c.dance_perfect == 0.6
    body = sent(out, STATE)[-1]
    assert body["level"] == "medium" and body["bpm"] == 134.0 and body["song"] == "dance_treefarm.mp3"
    # เพลงเร็วขึ้น = ท่ามากขึ้นในเวลาเท่ากัน: (60 - 0.18) / (60/134) = 133 beat → (133 - 4) / 8 = 16 ท่า
    assert body["poses_total"] == 16
    assert engine.poses is DANCE_POSES_MEDIUM
    run(engine, clock, 2.0)
    assert engine.pose_n == 1 and engine._pose()[0] == "HANDS UP KNEE R" and len(wanted(sent(out, STATE)[-1])) == 3
    engine.command("abort")
    result = sent(out, RESULT)[-1]
    assert result["level"] == "medium" and result["song_title"] == "Christmas Tree Farm"
    # เลือก easy กลับ: รอบถัดไปใช้เพลงและคลังท่าเดิม ระดับที่ไม่รู้จักไม่เปลี่ยนอะไร
    engine.message(MODE, {"mode": "dance", "level": "easy"})
    engine.message(MODE, {"mode": "dance", "level": "insane"})
    assert engine.level == "easy" and round_id
    engine.command("start")  # รอบใหม่ (หลังจบรอบ) ใช้ระดับที่เลือกล่าสุด
    assert engine.round_level == "easy" and engine.c.dance_song_file == "dance.mp3" and engine.poses is DANCE_POSES
    assert sent(out, STATE)[-1]["level"] == "easy"


def test_circles_in_one_pose_are_never_close_together():
    import itertools
    import math
    for level, library in DANCE_LIBRARY.items():
        for name, targets, drag in library:
            for (pa, xa, ya), (pb, xb, yb) in itertools.combinations(targets, 2):
                gap = math.hypot(xa - xb, ya - yb)
                assert gap >= DANCE_MIN_GAP, (level, name, pa, pb, round(gap, 2))
    assert DANCE_MIN_GAP > 2 * 0.22  # วงรัศมี 0.22 ไม่ทับกัน


def test_hard_poses_have_four_circles_and_are_reachable():
    names = [p[0] for p in DANCE_POSES_HARD]
    assert len(set(names)) == len(names) and len(DANCE_POSES_HARD) >= 40
    for name, targets, drag in DANCE_POSES_HARD:
        if drag:
            continue
        assert len(targets) == 4 and len({p for p, _, _ in targets}) == 4, name
        for part, dx, dy in targets:
            reasonable(name, part, dx, dy)


HARD_SONG = {"dance_bpm": 139.0, "dance_offset_s": 0.03, "dance_song_s": 60.0,
             "dance_song_file": "dance_nonsense.mp3", "dance_song_title": "A Nonsense Christmas"}


def test_hard_level_is_faster_with_more_poses_and_drags_still_fit():
    engine, clock, out = make(dance_bpm=116.0, dance_levels={"medium": MEDIUM_SONG, "hard": HARD_SONG})
    engine.message(MODE, {"mode": "dance", "level": "hard"})
    start(engine, clock, out)
    run(engine, clock, 5.05)
    engine.command("start")
    run(engine, clock, 5.0)
    c = engine.c
    assert engine.state == "DANCE" and engine.poses is DANCE_POSES_HARD and c.dance_song_file == "dance_nonsense.mp3"
    beat = 60 / 139.0
    # ท่าละ 6 บีต: (60 - 0.03) / beat ≈ 138.9 บีต → (138.9 - 4) / 6 = 22 ท่า (EASY 14, MEDIUM 16)
    body = sent(out, STATE)[-1]
    assert body["poses_total"] == 22 and body["level"] == "hard"
    assert abs(body["pose_s"] - round(5 * beat, 2)) < 0.02
    # ท่าลาก: ลูกบอลไปจนสุดเส้น + เวลาเผื่อ ต้องจบก่อนหมดเวลาแตะ
    assert engine._drag_lead() + engine._drag_slide() + c.dance_drag_grace_s <= engine._pose_window()
    run(engine, clock, 2.0)
    assert engine.pose_n == 1 and engine._pose()[0] == "BIG X" and len(wanted(sent(out, STATE)[-1])) == 4


def test_other_modes_ignore_the_dance_level():
    engine, clock, out = make(dance_levels={"medium": MEDIUM_SONG})
    engine.message(MODE, {"mode": "sniper", "level": "medium"})
    body = sent(out, STATE)[-1]
    assert "level" not in body and "song" not in body
    start(engine, clock, out)
    assert engine.c.dance_bpm == 0.0


def test_beat_synced_poses_start_on_the_beat_and_the_round_lasts_the_song():
    bpm = 120.0  # 1 beat = 0.5 s, 1 ท่า = 8 beat = 4 s, intro 4 beat = 2 s
    engine, clock, out, round_id = dance_round(dance_bpm=bpm, dance_song_s=60.0, dance_drag_every=0)
    t0 = engine.play_t0
    body = sent(out, STATE)[-1]
    assert engine.pose_n == 0 and body["poses_total"] == 14 and body["limit_s"] == 58.0 and body["bpm"] == 120.0
    run(engine, clock, 2.0)
    assert engine.pose_n == 1 and abs(engine.pose_t0 - (t0 + 2.0)) < 1e-6
    assert sent(out, STATE)[-1]["pose_window_s"] == 3.0
    touch(engine, round_id, ["lh", "rh"])  # แตะครบเร็ว: ท่าถัดไปยังเริ่มตรง beat ไม่เร็วขึ้น
    assert engine.pose_phase == "gap" and abs(engine.pose_end - (t0 + 6.0)) < 1e-6
    run(engine, clock, 4.0)
    assert engine.pose_n == 2 and abs(engine.pose_t0 - (t0 + 6.0)) < 1e-6
    assert "song_t" in sent(out, STATE)[-1]
    run(engine, clock, 53.0)
    result = sent(out, RESULT)[-1]
    assert result["reason"] == "complete" and result["poses"] == 14 and result["duration_s"] == 58.0


def drag_round(**overrides):
    """รอบที่ท่าที่ 2 เป็นท่าลากแน่นอน (dance_drag_every=1 = ท่าลากทุกครั้งที่ท่าก่อนหน้าไม่ใช่ท่าลาก)"""
    engine, clock, out, round_id = dance_round(dance_drag_every=1, **overrides)
    run(engine, clock, 0.2)
    touch(engine, round_id, ["lh", "rh"])
    run(engine, clock, 0.85)
    assert engine.pose_n == 2 and engine._is_drag()
    return engine, clock, out, round_id


def follow(engine, round_id, ratio, done=0):
    engine.message(DANCE_TOUCH, {"round_id": round_id, "pose_n": engine.pose_n, "touched": "", "follow": ratio,
                                 "drag_done": done})


def test_a_drag_pose_sends_the_slider_path_and_timing():
    engine, clock, out, round_id = drag_round()
    body = sent(out, STATE)[-1]
    assert body["pose_kind"] == "drag" and "=" in body["pose"] and ";" in body["pose"]
    assert (body["drag_lead_s"], body["drag_slide_s"], body["pose_window_s"]) == (0.8, 2.0, 3.2)
    assert body["touched"] == "" and body["follow"] == 0


def test_following_the_ball_most_of_the_way_is_perfect_when_the_pi_says_done():
    engine, clock, out, round_id = drag_round()
    run(engine, clock, 1.5)
    follow(engine, round_id, 0.5)
    assert engine.pose_phase == "pose"  # ยังไม่จบเส้น
    run(engine, clock, 1.4)
    follow(engine, round_id, 0.86, done=1)
    log = engine.pose_log[-1]
    assert (log["result"], log["kind"], log["follow"], log["part"]) == ("perfect", "drag", 0.86, DANCE_POSES[engine.dance_order[1]][2][0])
    assert engine.combo == 2 and log["points"] == 330


def test_a_drag_without_a_done_message_is_judged_at_the_end_with_the_last_follow():
    engine, clock, out, round_id = drag_round()
    follow(engine, round_id, 0.6)
    run(engine, clock, 3.25)
    assert engine.pose_log[-1]["result"] == "good"
    engine2, clock2, _, round_id2 = drag_round()
    follow(engine2, round_id2, 0.2)
    run(engine2, clock2, 3.25)
    assert engine2.pose_log[-1]["result"] == "miss" and engine2.combo == 0 and engine2.pose_log[-1]["points"] == 10


def test_drag_poses_are_mixed_in_but_never_twice_in_a_row():
    engine, clock, out, round_id = dance_round(dance_poses=40, dance_drag_every=3)
    kinds = [bool(DANCE_POSES[i][2]) for i in engine.dance_order]
    assert kinds[0] is False and 5 <= sum(kinds) <= 20
    assert not any(a and b for a, b in zip(kinds, kinds[1:]))
    assert engine._dance_limit() == round(sum((3.2 if k else 3.0) + 0.8 for k in kinds), 1)


def test_resting_heart_rate_uses_the_estimate_when_nothing_is_confirmed():
    engine, clock, out = make()
    start(engine, clock, out)
    engine.message(VISION, {"event": "heartbeat", "player_seen": True})
    for est in (70, 74):
        engine.message(HEARTRATE, {"bpm": 0, "bpm_est": est})
    engine.message(HEARTRATE, {"bpm": 0, "bpm_est": 0})
    run(engine, clock, 5.0)
    engine.command("abort")
    assert result(out)["bpm_rest"] == 72
