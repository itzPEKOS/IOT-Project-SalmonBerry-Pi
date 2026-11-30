"""โหมด JUST DANCE: เลือกจากหน้าเว็บ, บันทึกคะแนน + ผลทุกท่า, แคลอรี, อันดับคะแนน"""
from backend.store import clean_pose_log
from test_api import inject, make
from test_players_api import choose, detail
from test_sniper_api import finish, state

POSE_LOG = [{"n": 1, "t": 1.2, "pose": "HANDS UP", "result": "perfect", "touched": 2, "targets": 2, "time_s": 1.2, "points": 300},
            {"n": 2, "t": 6.6, "pose": "STAR L", "result": "miss", "touched": 1, "targets": 3, "time_s": None, "points": 25},
            {"n": 3, "t": 8.9, "pose": "T-POSE", "result": "good", "touched": 2, "targets": 2, "time_s": 1.9, "points": 100},
            {"n": 4, "t": 12.6, "pose": "HIP SWAY", "result": "perfect", "kind": "drag", "part": "w", "follow": 0.9,
             "points": 330}]


def dance(client, round_id, score, player=None, **extra):
    if player:
        choose(client, player)
    state(client, "CALIBRATE", round_id, "dance")
    state(client, "DANCE", round_id, "dance", pose_n=1, score=0)
    body = dict(score=score, perfect=1, good=1, misses=1, max_combo=1, poses=3, grade="B", pose_log=POSE_LOG)
    body.update(extra)
    finish(client, round_id, "WIN", "complete", 11.4, "dance", **body)


def test_dance_mode_can_be_chosen(tmp_path):
    client, recorder = make(tmp_path)
    with client:
        assert client.post("/api/mode", json={"mode": "dance"}).json()["mode"] == "dance"
        assert recorder.of("rlgl/game/mode")[-1][1]["mode"] == "dance"


def test_a_dance_round_is_saved_with_score_pose_log_and_calories(tmp_path):
    client, _ = make(tmp_path)
    with client:
        choose(client, "berry")
        state(client, "CALIBRATE", "d1", "dance")
        state(client, "DANCE", "d1", "dance", pose_n=1)
        for _ in range(1200):  # 60 วินาที ข้อมือขยับปานกลาง
            inject(client, "rlgl/wrist/imu", {"acc_rms": 0.43, "gyro_rms": 0})
        inject(client, "rlgl/wrist/heartrate", {"bpm": 128})
        finish(client, "d1", "WIN", "complete", 60.8, "dance", score=425, perfect=1, good=1, misses=1,
               max_combo=1, poses=3, grade="B", pose_log=POSE_LOG)
        saved = detail(client, "d1").json()
        assert (saved["mode"], saved["player"], saved["result"], saved["score"], saved["grade"]) == \
               ("dance", "BERRY", "WIN", 425, "B")
        assert (saved["perfect"], saved["good"], saved["misses"], saved["max_combo"], saved["poses"]) == (1, 1, 1, 1, 3)
        assert [p["result"] for p in saved["pose_log"]] == ["perfect", "miss", "good", "perfect"]
        assert (saved["pose_log"][3]["kind"], saved["pose_log"][3]["part"], saved["pose_log"][3]["follow"]) == ("drag", "w", 0.9)
        assert saved["pose_log"][1]["time_s"] is None and saved["pose_log"][0]["pose"] == "HANDS UP"
        assert saved["calories_kcal"] == 6.0 and saved["bpm_max"] == 128
        assert saved["standing"] == {"rank": 1, "personal_best": True, "new_record": True, "beaten": None}


def test_the_dance_leaderboard_ranks_best_score_per_player(tmp_path):
    client, _ = make(tmp_path)
    with client:
        dance(client, "d1", 900, "berry")
        dance(client, "d2", 1500, "salmon")
        dance(client, "d3", 1200, "berry")
        entries = client.get("/api/leaderboard?mode=dance").json()["entries"]
        assert [(e["rank"], e["player"], e["score"]) for e in entries] == [(1, "SALMON", 1500), (2, "BERRY", 1200)]
        assert entries[0]["accuracy"] == round(2 / 3, 3)
        standing = detail(client, "d2").json()["standing"]
        assert standing["new_record"] and standing["beaten"] == {"player": "BERRY", "by_points": 600}
        assert client.get("/api/players/BERRY?mode=dance").json()["best_score"] == 1200
        history = client.get("/api/rounds?mode=dance").json()
        assert history["total"] == 3 and history["rounds"][0]["mode"] == "dance"
        # โหมดอื่นไม่ปน
        assert client.get("/api/leaderboard?mode=rlgl").json()["entries"] == []


def test_bad_pose_logs_are_not_stored():
    assert clean_pose_log([{"t": 1, "result": "great"}]) is None
    assert clean_pose_log([{"t": -1, "result": "miss"}]) is None
    assert clean_pose_log("x") is None and clean_pose_log([1]) is None
    assert clean_pose_log([{"t": 2, "result": "miss"}]) == ('[{"n":1,"t":2.0,"pose":null,"result":"miss","kind":"touch",'
                                                           '"part":null,"follow":null,"touched":null,"targets":null,'
                                                           '"time_s":null,"points":0}]')
    drag = clean_pose_log([{"t": 5, "result": "good", "kind": "drag", "part": "w", "follow": 1.7, "points": 100}])
    assert '"kind":"drag","part":"w","follow":1.0' in drag


def test_the_level_is_sent_to_the_engine_and_remembered(tmp_path):
    client, recorder = make(tmp_path)
    with client:
        body = client.post("/api/mode", json={"mode": "dance", "level": "medium"}).json()
        assert (body["mode"], body["level"]) == ("dance", "medium")
        assert recorder.of("rlgl/game/mode")[-1][1]["level"] == "medium"
        # เปลี่ยนโหมดโดยไม่บอกระดับ: ระดับเดิมยังอยู่
        assert client.post("/api/mode", json={"mode": "sniper"}).json()["level"] == "medium"
        assert client.post("/api/mode", json={"mode": "dance", "level": "insane"}).status_code == 422
        assert client.post("/api/mode", json={"mode": "dance", "level": "hard"}).json()["level"] == "hard"
        assert recorder.of("rlgl/game/mode")[-1][1]["level"] == "hard"


def test_easy_and_medium_have_separate_leaderboards(tmp_path):
    client, _ = make(tmp_path)
    with client:
        dance(client, "d1", 900, "berry")                    # engine รุ่นเก่า: ไม่มี level = easy
        dance(client, "d2", 3000, "salmon", level="medium")
        dance(client, "d3", 1200, "berry", level="easy")
        dance(client, "d4", 2000, "berry", level="medium")
        easy = client.get("/api/leaderboard?mode=dance").json()["entries"]
        medium = client.get("/api/leaderboard?mode=dance&level=medium").json()["entries"]
        assert [(e["player"], e["score"]) for e in easy] == [("BERRY", 1200)]
        assert [(e["player"], e["score"]) for e in medium] == [("SALMON", 3000), ("BERRY", 2000)]
        assert detail(client, "d4").json()["level"] == "medium" and detail(client, "d1").json()["level"] == "easy"
        # SALMON's 3000 on MEDIUM does not beat BERRY's EASY record
        assert detail(client, "d3").json()["standing"]["new_record"]
        assert detail(client, "d4").json()["standing"] == {"rank": 2, "personal_best": True, "new_record": False,
                                                           "beaten": None}
        assert client.get("/api/players/BERRY?mode=dance&level=medium").json()["best_score"] == 2000
        assert client.get("/api/players/BERRY?mode=dance").json()["best_score"] == 1200
        assert client.get("/api/rounds?mode=rlgl").json()["total"] == 0
        dance(client, "d5", 5000, "salmon", level="hard")
        hard = client.get("/api/leaderboard?mode=dance&level=hard").json()["entries"]
        assert [(e["player"], e["score"]) for e in hard] == [("SALMON", 5000)]
        assert detail(client, "d5").json()["level"] == "hard"
