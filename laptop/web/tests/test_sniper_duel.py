"""โหมด sniper สองคน: runner + sniper, ทุกนัดที่ยิง (shot_log), อันดับ sniper และการดวลล่าสุด"""
import pytest

from backend.store import Store, clean_shot_log
from test_api import inject, make

SHOTS = [{"n": 1, "t": 3.0, "hit": 0, "lock_s": 0.4}, {"n": 2, "t": 6.2, "hit": 1, "lock_s": 1.1},
         {"n": 3, "t": 15.4, "hit": 1, "lock_s": 1.0}, {"n": 4, "t": 21.4, "hit": 1, "lock_s": 1.3}]


def duel(client, round_id, outcome="GAME_OVER", reason="hits", duration=21.4, shots=SHOTS, lives_left=0):
    for name in ("CALIBRATE", "SNIPER"):
        inject(client, "rlgl/game/state", {"round_id": round_id, "state": name, "mode": "sniper", "remaining_s": 60})
    hits = sum(s["hit"] for s in shots)
    inject(client, "rlgl/game/result", {
        "round_id": round_id, "mode": "sniper", "result": outcome, "reason": reason, "duration_s": duration,
        "hits": hits, "shots": len(shots), "misses": len(shots) - hits, "lives_left": lives_left,
        "limit_s": 60.0, "shot_log": shots})


def players(client, runner, sniper):
    client.post("/api/mode", json={"mode": "sniper"})
    if runner:
        assert client.post("/api/session", json={"name": runner}).status_code == 200
    if sniper:
        assert client.post("/api/session/sniper", json={"name": sniper}).status_code == 200


# ---------- เลือกผู้เล่นสองคน ----------

def test_the_session_has_a_runner_and_a_sniper(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", "salmon")
        body = client.get("/api/session").json()
        assert (body["mode"], body["player"]["name"], body["sniper"]["name"]) == ("sniper", "BERRY", "SALMON")
        assert body["sniper"] == {"name": "SALMON", "rounds_played": 0, "wins": 0, "accuracy": None,
                                  "best_ko_s": None, "rank": None}


def test_runner_and_sniper_must_be_different_players(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", None)
        assert client.post("/api/session/sniper", json={"name": "Berry"}).status_code == 409
        players(client, None, "salmon")
        assert client.post("/api/session", json={"name": "salmon"}).status_code == 409
        assert client.post("/api/session/sniper", json={"name": "bad name!"}).status_code == 422


def test_the_same_name_is_fine_again_in_red_light_mode(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", "salmon")
        client.post("/api/mode", json={"mode": "rlgl"})
        assert client.post("/api/session", json={"name": "salmon"}).status_code == 200


def test_swap_roles_switches_runner_and_sniper(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", "salmon")
        body = client.post("/api/session/swap").json()
        assert (body["player"]["name"], body["sniper"]["name"]) == ("SALMON", "BERRY")
        assert client.delete("/api/session/sniper").json()["sniper"] is None


def test_a_duel_is_saved_with_both_players_and_every_shot(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", "salmon")
        duel(client, "d1")
        row = client.get("/api/rounds/d1").json()
        assert (row["player"], row["sniper"], row["mode"], row["result"]) == ("BERRY", "SALMON", "sniper", "GAME_OVER")
        assert (row["shots"], row["hits"], row["misses"], row["lives_left"], row["limit_s"]) == (4, 3, 1, 0, 60.0)
        assert row["shot_log"] == SHOTS
        history = client.get("/api/rounds?mode=sniper").json()["rounds"]
        assert history[0]["sniper"] == "SALMON" and history[0]["shot_log"][1]["hit"] == 1


def test_a_sniper_chosen_during_calibration_applies_to_that_round(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", None)
        inject(client, "rlgl/game/state", {"round_id": "d1", "state": "CALIBRATE", "mode": "sniper"})
        client.post("/api/session/sniper", json={"name": "salmon"})
        client.post("/api/session/swap")
        inject(client, "rlgl/game/result", {"round_id": "d1", "mode": "sniper", "result": "WIN", "reason": "touch"})
        row = client.get("/api/rounds/d1").json()
        assert (row["player"], row["sniper"]) == ("SALMON", "BERRY")


def test_a_red_light_round_never_gets_a_sniper(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", "salmon")
        client.post("/api/mode", json={"mode": "rlgl"})
        inject(client, "rlgl/game/state", {"round_id": "g1", "state": "CALIBRATE", "mode": "rlgl"})
        inject(client, "rlgl/game/result", {"round_id": "g1", "mode": "rlgl", "result": "WIN", "reason": "touch"})
        row = client.get("/api/rounds/g1").json()
        assert (row["player"], row["sniper"], row["shot_log"]) == ("BERRY", None, [])


# ---------- shot_log ----------

@pytest.mark.parametrize("bad", ["x", [1], [{"t": -1, "hit": 1}], [{"t": 2, "hit": 2}], [{"t": "2", "hit": 1}],
                                 [{"t": float("nan"), "hit": 1}], [{"t": 1, "hit": 1}] * 201])
def test_a_malformed_shot_log_is_not_stored(bad):
    assert clean_shot_log(bad) is None


def test_the_shot_log_is_renumbered_in_time_order_and_lock_is_optional():
    text = clean_shot_log([{"t": 5, "hit": True}, {"t": 1.234, "hit": 0, "lock_s": "x"}])
    assert text == '[{"n":2,"t":1.23,"hit":0,"lock_s":null},{"n":1,"t":5.0,"hit":1,"lock_s":null}]'


# ---------- scoreboard ----------

def board_store(tmp_path):
    store = Store(tmp_path / "x.db")
    rid = {n: store.select_player(n)["id"] for n in ("BERRY", "SALMON", "KAOPOD", "NONG")}

    def play(round_id, runner, sniper, result, reason, duration, shots, hits, lives_left):
        store.start_round(round_id, rid[runner], "sniper", rid[sniper])
        store.finish_round({"round_id": round_id, "mode": "sniper", "result": result, "reason": reason,
                            "duration_s": duration, "shots": shots, "hits": hits, "misses": shots - hits,
                            "lives_left": lives_left})
    play("d1", "BERRY", "SALMON", "GAME_OVER", "hits", 21.4, 5, 3, 0)
    play("d2", "SALMON", "BERRY", "WIN", "survived", 60.0, 4, 1, 2)
    play("d3", "NONG", "KAOPOD", "GAME_OVER", "hits", 18.9, 4, 3, 0)
    play("d4", "KAOPOD", "SALMON", "WIN", "survived", 60.0, 2, 0, 3)
    play("d5", "BERRY", "KAOPOD", "GAME_OVER", "hits", 44.0, 6, 3, 0)
    store.start_round("g1", rid["BERRY"], "rlgl")
    store.finish_round({"round_id": "g1", "mode": "rlgl", "result": "WIN", "reason": "touch", "duration_s": 9.0})
    return store


def test_top_snipers_rank_by_accuracy_then_fastest_ko(tmp_path):
    store = board_store(tmp_path)
    ranking = store.sniper_ranking()
    assert [(r["rank"], r["player"], r["accuracy"], r["best_ko_s"], r["rounds"], r["wins"]) for r in ranking] == [
        (1, "KAOPOD", 0.6, 18.9, 2, 2), (2, "SALMON", 0.429, 21.4, 2, 1), (3, "BERRY", 0.25, None, 1, 0)]
    assert store.sniper_stats("salmon") == {"name": "SALMON", "rounds_played": 2, "wins": 1, "accuracy": 0.429,
                                            "best_ko_s": 21.4, "rank": 2}
    assert store.sniper_stats("nong")["rank"] is None


def test_top_runners_keep_the_most_lives_then_survive_longest(tmp_path):
    store = board_store(tmp_path)
    assert [(r["rank"], r["player"], r["lives_left"], r["duration_s"], r["survived"], r["rounds"], r["wins"])
            for r in store.runner_ranking()] == [
        (1, "KAOPOD", 3, 60.0, True, 1, 1), (2, "SALMON", 2, 60.0, True, 1, 1),
        (3, "BERRY", 0, 44.0, False, 2, 0), (4, "NONG", 0, 18.9, False, 1, 0)]


def test_recent_duels_name_the_winner_and_the_summary_counts_only_sniper_rounds(tmp_path):
    store = board_store(tmp_path)
    duels = store.duels(3)
    assert [(d["round_id"], d["runner"], d["sniper"], d["winner"]) for d in duels] == [
        ("d5", "BERRY", "KAOPOD", "sniper"), ("d4", "KAOPOD", "SALMON", "runner"), ("d3", "NONG", "KAOPOD", "sniper")]
    summary = store.sniper_summary()
    assert (summary["duels"], summary["players"], summary["sniper_wins"], summary["sniper_win_rate"],
            summary["accuracy"]) == (5, 4, 3, 0.6, round(10 / 21, 3))
    assert summary["best_runner"] == {"number": 4, "player": "KAOPOD", "lives_left": 3}


def test_an_empty_sniper_board(tmp_path):
    board = Store(None).sniper_board()
    assert board == {"summary": {"duels": 0, "players": 0, "sniper_wins": 0, "sniper_win_rate": None,
                                 "accuracy": None, "shots": 0, "hits": 0, "best_runner": None},
                     "runners": [], "snipers": [], "duels": []}


def test_the_board_endpoint(tmp_path):
    client, _ = make(tmp_path)
    with client:
        players(client, "berry", "salmon")
        duel(client, "d1")
        board = client.get("/api/sniper/board?limit=3").json()
        assert board["snipers"][0]["player"] == "SALMON" and board["duels"][0]["winner"] == "sniper"
        assert board["summary"]["duels"] == 1
        assert client.get("/api/sniper/board?limit=0").status_code == 422


def test_an_old_database_gets_the_sniper_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE players (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
        created_at INTEGER NOT NULL, selected_order INTEGER NOT NULL);
        CREATE TABLE rounds (id INTEGER PRIMARY KEY AUTOINCREMENT, round_id TEXT NOT NULL UNIQUE,
        player_id INTEGER, started_at INTEGER NOT NULL, ended_at INTEGER, duration_s REAL, result TEXT,
        reason TEXT, finish_state TEXT, caught_part TEXT, caught_red_s REAL, caught_score_ratio REAL,
        distance_cm REAL, bpm_rest REAL, bpm_avg REAL, bpm_max REAL, red_light_count INTEGER,
        red_motion_max REAL, red_acc_peak_max REAL, closest_call REAL, clip_file TEXT);
        INSERT INTO rounds (round_id, started_at, result) VALUES ('old', 1, 'WIN');""")
    db.commit()
    db.close()
    store = Store(path)
    row = store.round("old")
    assert (row["mode"], row["sniper"], row["shots"], row["shot_log"]) == ("rlgl", None, None, [])


# ---------- เสียง ----------

def test_game_sounds_are_served_from_the_sfx_folder(tmp_path):
    sfx = tmp_path / "sfx"
    sfx.mkdir()
    (sfx / "hit.mp3").write_bytes(b"ID3fake")
    client, _ = make(tmp_path, sfx_dir=sfx)
    with client:
        response = client.get("/sfx/hit.mp3")
        assert response.status_code == 200 and response.content == b"ID3fake"
        assert client.get("/sfx/none.mp3").status_code == 404


def test_the_page_still_works_without_an_sfx_folder(tmp_path):
    client, _ = make(tmp_path, sfx_dir=tmp_path / "missing")
    with client:
        assert client.get("/sfx/hit.mp3").status_code == 404
        assert client.get("/api/health").status_code == 200


# ---------- แคลอรีจาก IMU ข้อมือ ----------

from backend.calories import kcal_per_sample, met_from_imu


@pytest.mark.parametrize("acc, gyro, met", [(0.0, 0, 1.3), (0.045, 0, 1.3), (0.1, 0, 3.0), (0.43, 0, 6.0),
                                           (2.0, 0, 9.0), (0.1, 150, 3.75), (0.1, 900, 4.5), (None, "x", 1.3)])
def test_met_from_wrist_motion(acc, gyro, met):
    assert met_from_imu(acc, gyro) == pytest.approx(met)


def test_kcal_of_one_imu_message():
    # 6 MET, 60 kg, 0.05 s → 6 × 60 × 0.05 / 3600
    assert kcal_per_sample(0.43, 0, 60) == pytest.approx(0.005)


def test_a_round_summary_has_the_calories_from_the_wrist(tmp_path):
    client, recorder = make(tmp_path, player_weight_kg=60.0)
    with client:
        inject(client, "rlgl/game/state", {"round_id": "c1", "state": "CALIBRATE", "mode": "sniper"})
        inject(client, "rlgl/wrist/imu", {"acc_rms": 0.43, "acc_peak": 0.6, "gyro_rms": 0})  # calibrate: ไม่นับ
        inject(client, "rlgl/game/state", {"round_id": "c1", "state": "SNIPER", "mode": "sniper"})
        for _ in range(1200):  # 60 วินาที ที่ 6 MET
            inject(client, "rlgl/wrist/imu", {"acc_rms": 0.43, "acc_peak": 0.6, "gyro_rms": 0})
        inject(client, "rlgl/game/result", {"round_id": "c1", "mode": "sniper", "result": "WIN", "reason": "survived"})
        summary = recorder.of("rlgl/game/summary")[-1][1]
        assert summary["calories_kcal"] == pytest.approx(6.0)  # 6 MET × 60 kg × 1/60 ชม.
        assert client.get("/api/rounds/c1").json()["calories_kcal"] == pytest.approx(6.0)
