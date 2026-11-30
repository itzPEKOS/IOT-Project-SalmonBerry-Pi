"""ทดสอบ AI Insights: compute_facts, template, validation, InsightsService, และ /api/insights endpoint"""
import asyncio
import json
import time
from dataclasses import dataclass

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import Settings, create_app
from backend.insights import (
    InsightsService,
    collect_allowed_numbers,
    compute_facts,
    generate_template_insights,
    validate_and_unmask_gemini_insights,
)

# ==============================================================================
# ข้อมูลตัวอย่าง
# ==============================================================================

def _round(result="GAME_OVER", mode="rlgl", reason="camera", caught_part="torso",
           caught_red_s=1.5, red_light_count=2, closest_call=0.6, player="ALICE",
           ended_at=1000):
    return {
        "result": result, "mode": mode, "reason": reason, "caught_part": caught_part,
        "caught_red_s": caught_red_s, "red_light_count": red_light_count,
        "closest_call": closest_call, "player": player, "ended_at": ended_at,
    }


WIN = dict(result="WIN", mode="rlgl", reason=None, caught_part=None,
           caught_red_s=None, red_light_count=3, closest_call=0.4,
           player="ALICE", ended_at=2000)
LOSS_CAMERA = _round(caught_part="torso", player="BOB", ended_at=1500)
LOSS_LEG = _round(caught_part="left_leg", player="ALICE", ended_at=1800)
LOSS_IMU = _round(result="GAME_OVER", mode="rlgl", reason="imu", caught_part=None,
                   caught_red_s=None, red_light_count=1, closest_call=1.1, player="BOB", ended_at=1900)


# ==============================================================================
# 1. compute_facts
# ==============================================================================

class TestComputeFacts:
    def test_empty_rounds(self):
        facts = compute_facts([])
        assert facts["overview"]["total_rounds"] == 0
        assert not facts["enough_data"]
        assert facts["top_caught_part"] is None
        assert facts["caught_timing"] is None
        assert facts["stillest_player"] is None
        assert facts["loss_reasons"] is None

    def test_less_than_3_rounds(self):
        facts = compute_facts([_round(), _round()])
        assert not facts["enough_data"]

    def test_excludes_aborted_and_in_progress(self):
        aborted = {**_round(), "result": "ABORTED"}
        in_prog = {**_round(), "result": None}
        facts = compute_facts([aborted, in_prog, _round()])
        # only 1 rlgl finished round → not enough
        assert not facts["enough_data"]

    def test_excludes_sniper_mode(self):
        sniper = {**_round(), "mode": "sniper"}
        facts = compute_facts([sniper, sniper, sniper])
        assert facts["overview"]["total_rounds"] == 0
        assert not facts["enough_data"]

    def test_overview_counts(self):
        rounds = [WIN, LOSS_CAMERA, LOSS_LEG]
        facts = compute_facts(rounds)
        assert facts["overview"]["total_rounds"] == 3
        assert facts["overview"]["wins"] == 1
        assert facts["overview"]["losses"] == 2
        assert facts["enough_data"]

    def test_top_caught_part_single_winner(self):
        rounds = [
            _round(caught_part="torso"),
            _round(caught_part="torso"),
            _round(caught_part="left_leg"),
            WIN,
        ]
        facts = compute_facts(rounds)
        tcp = facts["top_caught_part"]
        assert tcp is not None
        assert tcp["parts"] == ["torso"]
        assert tcp["count"] == 2
        assert tcp["total"] == 3

    def test_top_caught_part_tie(self):
        rounds = [
            _round(caught_part="torso"),
            _round(caught_part="left_leg"),
            WIN,
        ]
        facts = compute_facts(rounds)
        tcp = facts["top_caught_part"]
        assert tcp is not None
        assert sorted(tcp["parts"]) == ["left_leg", "torso"]
        assert tcp["count"] == 1

    def test_top_caught_part_needs_2_samples(self):
        # มี caught_part แค่ 1 รอบ → ไม่แสดง
        rounds = [_round(caught_part="torso"), WIN, WIN]
        facts = compute_facts(rounds)
        assert facts["top_caught_part"] is None

    def test_caught_timing(self):
        rounds = [
            _round(caught_red_s=2.0),
            _round(caught_red_s=4.0),
            WIN,
        ]
        facts = compute_facts(rounds)
        ct = facts["caught_timing"]
        assert ct is not None
        assert ct["median_s"] == 3.0
        assert ct["min_s"] == 2.0
        assert ct["count"] == 2

    def test_caught_timing_needs_2_samples(self):
        rounds = [_round(caught_red_s=2.0, caught_part="torso"), WIN, WIN]
        facts = compute_facts(rounds)
        assert facts["caught_timing"] is None

    def test_stillest_player_needs_2_eligible(self):
        # มีแค่คนเดียวที่เข้าเกณฑ์
        rounds = [WIN, LOSS_CAMERA, LOSS_LEG]  # ALICE เท่านั้นที่มี closest_call >= 2 รอบ
        facts = compute_facts(rounds)
        assert facts["stillest_player"] is None

    def test_stillest_player_two_players(self):
        alice1 = {**WIN, "closest_call": 0.3, "red_light_count": 2, "player": "ALICE"}
        alice2 = {**WIN, "closest_call": 0.5, "red_light_count": 2, "player": "ALICE", "ended_at": 2100}
        bob1 = {**WIN, "closest_call": 0.6, "red_light_count": 2, "player": "BOB", "ended_at": 2200}
        bob2 = {**WIN, "closest_call": 0.8, "red_light_count": 2, "player": "BOB", "ended_at": 2300}
        facts = compute_facts([alice1, alice2, bob1, bob2])
        sp = facts["stillest_player"]
        assert sp is not None
        assert sp["player"] == "ALICE"  # median 0.4 < BOB median 0.7

    def test_loss_reasons(self):
        rounds = [
            _round(reason="camera"),
            _round(reason="camera"),
            _round(reason="imu"),
            WIN,
        ]
        facts = compute_facts(rounds)
        lr = facts["loss_reasons"]
        assert lr is not None
        assert lr["counts"]["camera"] == 2
        assert lr["counts"]["imu"] == 1
        assert lr["total_losses"] == 3


# ==============================================================================
# 2. generate_template_insights
# ==============================================================================

class TestTemplateInsights:
    def test_not_enough_data(self):
        facts = compute_facts([])
        result = generate_template_insights(facts)
        assert len(result) == 1
        assert result[0]["title"] == "NEED MORE DATA"

    def test_max_4_items(self):
        rounds = [
            _round(caught_part="torso", caught_red_s=2.0),
            _round(caught_part="left_leg", caught_red_s=3.0),
            WIN,
        ] + [
            {**WIN, "closest_call": 0.3, "player": "ALICE", "ended_at": i}
            for i in range(3, 6)
        ] + [
            {**WIN, "closest_call": 0.6, "player": "BOB", "ended_at": i + 100}
            for i in range(3, 6)
        ]
        facts = compute_facts(rounds)
        result = generate_template_insights(facts)
        assert len(result) <= 4

    def test_text_length_limit(self):
        rounds = [WIN, LOSS_CAMERA, LOSS_LEG]
        facts = compute_facts(rounds)
        result = generate_template_insights(facts)
        for item in result:
            assert len(item["text"]) <= 160, f"Too long: {item['text']}"
            assert len(item["title"]) <= 32

    def test_fallback_win_rate(self):
        # ถ้าไม่มี fact พิเศษ ต้องมี overview fallback
        rounds = [WIN, WIN, WIN]
        facts = compute_facts(rounds)
        result = generate_template_insights(facts)
        titles = [i["title"] for i in result]
        assert "WIN RATE" in titles or len(result) >= 1


# ==============================================================================
# 3. collect_allowed_numbers & validate_and_unmask_gemini_insights
# ==============================================================================

class TestValidation:
    def _make_facts(self):
        rounds = [
            _round(caught_part="torso", caught_red_s=2.0),
            _round(caught_part="torso", caught_red_s=4.0),
            WIN,
        ]
        return compute_facts(rounds)

    def test_valid_insights_pass(self):
        facts = self._make_facts()
        raw = [{"title": "MOST CAUGHT", "text": "Torso gave players away 2 of 2 times."}]
        result = validate_and_unmask_gemini_insights(raw, facts, {})
        assert result is not None
        assert result[0]["title"] == "MOST CAUGHT"

    def test_invented_number_rejected(self):
        facts = self._make_facts()
        # ตัวเลข 999 ไม่มีใน facts
        raw = [{"title": "MADE UP", "text": "Players ran 999 metres on average."}]
        result = validate_and_unmask_gemini_insights(raw, facts, {})
        assert result is None

    def test_too_many_items_rejected(self):
        facts = self._make_facts()
        raw = [{"title": f"T{i}", "text": "ok"} for i in range(5)]
        assert validate_and_unmask_gemini_insights(raw, facts, {}) is None

    def test_zero_items_rejected(self):
        facts = self._make_facts()
        assert validate_and_unmask_gemini_insights([], facts, {}) is None

    def test_text_too_long_rejected(self):
        facts = self._make_facts()
        raw = [{"title": "T", "text": "x" * 181}]
        assert validate_and_unmask_gemini_insights(raw, facts, {}) is None

    def test_title_too_long_rejected(self):
        facts = self._make_facts()
        raw = [{"title": "T" * 33, "text": "ok"}]
        assert validate_and_unmask_gemini_insights(raw, facts, {}) is None

    def test_player_name_unmasked(self):
        facts = self._make_facts()
        player_map = {"P1": "ALICE"}
        raw = [{"title": "STILLEST", "text": "P1 barely moved."}]
        result = validate_and_unmask_gemini_insights(raw, facts, player_map)
        assert result is not None
        assert "ALICE" in result[0]["text"]
        assert "P1" not in result[0]["text"]

    def test_not_a_list_rejected(self):
        facts = self._make_facts()
        assert validate_and_unmask_gemini_insights({"insights": []}, facts, {}) is None


# ==============================================================================
# 4. InsightsService
# ==============================================================================

@dataclass
class FakeSettings:
    gemini_api_key: str | None = "FAKE_KEY"
    gemini_model: str = "gemini-2.5-flash"
    isolated: bool = False


class FakeStore:
    def __init__(self, rounds):
        self._rounds = rounds

    def all_finished(self, mode=None):
        return self._rounds


def _gemini_response(insights):
    """สร้าง HTTP response จำลองของ Gemini"""
    body = json.dumps({
        "candidates": [{
            "content": {
                "parts": [{"text": json.dumps({"insights": insights})}]
            }
        }]
    })
    return httpx.Response(200, content=body.encode(), headers={"content-type": "application/json"})


class TestInsightsService:
    def _make_rounds(self, n=3, mode="rlgl"):
        return [
            {**_round(), "mode": mode, "result": "GAME_OVER",
             "caught_part": "torso" if i % 2 == 0 else "left_leg",
             "caught_red_s": 2.0 + i * 0.5,
             "ended_at": 1000 + i * 100}
            for i in range(n)
        ]

    def _run(self, coro):
        return asyncio.get_event_loop().run_until_complete(coro)

    def test_not_enough_data_returns_template(self):
        store = FakeStore([])
        svc = InsightsService(FakeSettings(gemini_api_key=None))
        result = self._run(svc.get_insights(store))
        assert result["source"] == "template"
        assert not result["enough_data"]

    def test_no_api_key_returns_template(self):
        store = FakeStore(self._make_rounds(5))
        svc = InsightsService(FakeSettings(gemini_api_key=None))
        result = self._run(svc.get_insights(store))
        assert result["source"] == "template"
        assert result["enough_data"]

    def test_isolated_mode_returns_template(self):
        store = FakeStore(self._make_rounds(5))
        svc = InsightsService(FakeSettings(isolated=True))
        result = self._run(svc.get_insights(store))
        assert result["source"] == "template"

    def test_gemini_success(self):
        rounds = self._make_rounds(5)
        store = FakeStore(rounds)
        insights = [{"title": "MOST CAUGHT", "text": "Torso gave players away 3 of 5 times."}]
        transport = httpx.MockTransport(lambda req: _gemini_response(insights))
        client = httpx.AsyncClient(transport=transport)
        svc = InsightsService(FakeSettings(), client=client)
        result = self._run(svc.get_insights(store))
        assert result["source"] == "gemini"
        assert result["insights"][0]["title"] == "MOST CAUGHT"

    def test_gemini_http_error_falls_back_to_template(self):
        store = FakeStore(self._make_rounds(5))
        transport = httpx.MockTransport(lambda req: httpx.Response(500))
        client = httpx.AsyncClient(transport=transport)
        svc = InsightsService(FakeSettings(), client=client)
        result = self._run(svc.get_insights(store))
        assert result["source"] == "template"

    def test_gemini_timeout_falls_back_to_template(self):
        def raise_timeout(req):
            raise httpx.TimeoutException("timed out")

        store = FakeStore(self._make_rounds(5))
        transport = httpx.MockTransport(raise_timeout)
        client = httpx.AsyncClient(transport=transport)
        svc = InsightsService(FakeSettings(), client=client)
        result = self._run(svc.get_insights(store))
        assert result["source"] == "template"

    def test_gemini_bad_json_falls_back(self):
        def bad_json(req):
            return httpx.Response(200, content=b"not json", headers={"content-type": "application/json"})

        store = FakeStore(self._make_rounds(5))
        transport = httpx.MockTransport(bad_json)
        client = httpx.AsyncClient(transport=transport)
        svc = InsightsService(FakeSettings(), client=client)
        result = self._run(svc.get_insights(store))
        assert result["source"] == "template"

    def test_cache_prevents_duplicate_calls(self):
        rounds = self._make_rounds(5)
        call_count = 0

        def counting_transport(req):
            nonlocal call_count
            call_count += 1
            insights = [{"title": "MOST CAUGHT", "text": "Torso 3 of 5 times."}]
            return _gemini_response(insights)

        store = FakeStore(rounds)
        transport = httpx.MockTransport(counting_transport)
        client = httpx.AsyncClient(transport=transport)
        svc = InsightsService(FakeSettings(), client=client)
        self._run(svc.get_insights(store))
        self._run(svc.get_insights(store))
        assert call_count == 1  # เรียก Gemini แค่ครั้งเดียว

    def test_cooldown_prevents_retry_on_failure(self):
        call_count = 0

        def counting_error(req):
            nonlocal call_count
            call_count += 1
            return httpx.Response(500)

        base_rounds = self._make_rounds(5)
        store = FakeStore(base_rounds)
        transport = httpx.MockTransport(counting_error)
        client = httpx.AsyncClient(transport=transport)
        # ต้องเริ่ม t > 60 เพราะ _last_gemini_failure เริ่มต้นเป็น 0.0
        # และ cooldown check คือ (now - last_failure) < 60s → ถ้า t=0.0 จะเข้า cooldown เลย
        t = 100.0
        svc = InsightsService(FakeSettings(), client=client, clock=lambda: t)

        # ครั้งแรก: เรียก Gemini แล้วล้มเหลว → ตั้ง last_failure = 100.0
        self._run(svc.get_insights(store))
        assert call_count == 1

        # เปลี่ยนข้อมูล (cache_key ใหม่) แต่ยังอยู่ใน cooldown (t=130 → 30s หลัง failure)
        rounds_v2 = self._make_rounds(5)
        rounds_v2[-1] = {**rounds_v2[-1], "ended_at": 99999}
        store._rounds = rounds_v2
        t = 130.0
        self._run(svc.get_insights(store))
        assert call_count == 1  # ไม่เรียกอีก

        # หลัง cooldown หมด → เปลี่ยนข้อมูลอีกครั้งเพื่อทำให้ cache miss
        rounds_v3 = self._make_rounds(5)
        rounds_v3[-1] = {**rounds_v3[-1], "ended_at": 88888}
        store._rounds = rounds_v3
        t = 161.0  # 61s หลัง failure ที่ t=100
        self._run(svc.get_insights(store))
        assert call_count == 2  # เรียกใหม่

    def test_key_not_in_url(self):
        """API key ต้องไม่อยู่ใน URL"""
        requests_made = []

        def capture(req):
            requests_made.append(req)
            return httpx.Response(500)

        store = FakeStore(self._make_rounds(5))
        transport = httpx.MockTransport(capture)
        client = httpx.AsyncClient(transport=transport)
        svc = InsightsService(FakeSettings(gemini_api_key="SECRET_KEY"), client=client)
        self._run(svc.get_insights(store))
        for req in requests_made:
            assert "SECRET_KEY" not in str(req.url)
            assert req.headers.get("x-goog-api-key") == "SECRET_KEY"

    def test_player_name_not_in_prompt(self):
        """ชื่อผู้เล่นต้องไม่ถูกส่งออกไปใน prompt"""
        requests_made = []

        def capture(req):
            requests_made.append(req)
            return httpx.Response(500)

        rounds = self._make_rounds(5)
        # เพิ่มรอบที่มี stillest player
        for i in range(3):
            rounds.append({
                **WIN, "player": "ALICE", "closest_call": 0.3, "red_light_count": 2, "ended_at": 9000 + i
            })
        for i in range(3):
            rounds.append({
                **WIN, "player": "BOB", "closest_call": 0.5, "red_light_count": 2, "ended_at": 9100 + i
            })
        store = FakeStore(rounds)
        transport = httpx.MockTransport(capture)
        client = httpx.AsyncClient(transport=transport)
        svc = InsightsService(FakeSettings(), client=client)
        self._run(svc.get_insights(store))
        for req in requests_made:
            body = req.content.decode()
            assert "ALICE" not in body, "Player name leaked in prompt"
            assert "BOB" not in body, "Player name leaked in prompt"


# ==============================================================================
# 5. /api/insights endpoint
# ==============================================================================

class TestInsightsEndpoint:
    def _make_client(self, rounds=None, gemini_api_key=None):
        settings = Settings(db_path=None, mqtt_host=None,
                            gemini_api_key=gemini_api_key, gemini_model="gemini-2.5-flash")

        # ใส่ FakeInsightsService เพื่อไม่เรียก Gemini จริง
        from backend.insights import InsightsService, generate_template_insights, compute_facts

        class FakeSvc:
            async def get_insights(self, store, mode="rlgl"):
                r = rounds or []
                facts = compute_facts(r)
                return {
                    "source": "template",
                    "generated_at": 0,
                    "rounds_used": len(r),
                    "enough_data": facts["enough_data"],
                    "insights": generate_template_insights(facts),
                    "facts": facts,
                }

        app = create_app(settings, publisher=lambda *a: None, insights_service=FakeSvc())
        return TestClient(app)

    def test_returns_200(self):
        client = self._make_client()
        resp = client.get("/api/insights")
        assert resp.status_code == 200

    def test_response_schema(self):
        client = self._make_client()
        data = client.get("/api/insights").json()
        assert "source" in data
        assert "insights" in data
        assert "facts" in data
        assert "enough_data" in data
        assert "rounds_used" in data

    def test_not_enough_data(self):
        client = self._make_client(rounds=[])
        data = client.get("/api/insights").json()
        assert data["enough_data"] is False
        assert data["rounds_used"] == 0

    def test_source_template_when_no_key(self):
        client = self._make_client(gemini_api_key=None)
        data = client.get("/api/insights").json()
        assert data["source"] == "template"


# ==============================================================================
# 6. แยกตามเกม: red light / sniper / just dance เรียก Gemini แยกกัน
# ==============================================================================

def _duel(result="GAME_OVER", runner="ALICE", sniper="BOB", shots=6, hits=3, lives_left=0, first_hit=4.0,
          ended_at=1000, dodges=1):
    log = [{"n": 1, "t": 1.0, "hit": 0, "lock_s": 0.1}]
    if hits:
        log.append({"n": 2, "t": first_hit, "hit": 1, "lock_s": 0.6})
    return {"mode": "sniper", "result": result, "reason": "hits" if result == "GAME_OVER" else "survived",
            "player": runner, "sniper": sniper, "shots": shots, "hits": hits, "misses": shots - hits,
            "lives_left": lives_left, "dodges": dodges, "duration_s": 30.0, "ended_at": ended_at,
            "shot_log": json.dumps(log)}


def _dance(player="ALICE", score=3000, perfect=8, good=4, misses=4, max_combo=6, ended_at=1000, missed_pose="SPLIT"):
    log = [{"n": 1, "t": 2.0, "pose": "HANDS UP", "result": "perfect"},
           {"n": 2, "t": 6.0, "pose": missed_pose, "result": "miss"},
           {"n": 3, "t": 10.0, "pose": "STAR", "result": "good"}]
    return {"mode": "dance", "result": "WIN", "reason": "complete", "player": player, "score": score,
            "perfect": perfect, "good": good, "misses": misses, "max_combo": max_combo, "poses": 16,
            "grade": "B", "ended_at": ended_at, "pose_log": json.dumps(log)}


class TestSniperFacts:
    def test_only_sniper_rounds_count(self):
        facts = compute_facts([_duel(), _round(), _dance()], mode="sniper")
        assert facts["mode"] == "sniper"
        assert facts["overview"]["total_rounds"] == 1

    def test_overview_and_accuracy(self):
        rounds = [_duel(), _duel(result="WIN", hits=1, lives_left=2), _duel(shots=4, hits=3)]
        facts = compute_facts(rounds, mode="sniper")
        assert facts["enough_data"]
        assert facts["overview"] == {"total_rounds": 3, "runner_wins": 1, "sniper_wins": 2}
        assert facts["accuracy"] == {"hits": 7, "shots": 16, "rate": 0.438}

    def test_first_hit_timing(self):
        rounds = [_duel(first_hit=3.0), _duel(first_hit=5.0), _duel(first_hit=9.0), _duel(hits=0)]
        facts = compute_facts(rounds, mode="sniper")
        assert facts["first_hit"] == {"median_s": 5.0, "fastest_s": 3.0, "count": 3}

    def test_top_sniper_needs_two_snipers(self):
        one = [_duel(sniper="BOB"), _duel(sniper="BOB"), _duel(sniper="BOB")]
        assert compute_facts(one, mode="sniper")["top_sniper"] is None
        two = one + [_duel(sniper="CAT", hits=1), _duel(sniper="CAT", hits=1)]
        top = compute_facts(two, mode="sniper")["top_sniper"]
        assert top["player"] == "BOB" and top["accuracy"] == 0.5 and top["total_eligible_players"] == 2

    def test_top_runner_by_survival(self):
        rounds = [_duel(runner="ALICE", result="WIN", lives_left=2), _duel(runner="ALICE", result="WIN", lives_left=1),
                  _duel(runner="DAN"), _duel(runner="DAN", result="WIN", lives_left=1)]
        top = compute_facts(rounds, mode="sniper")["top_runner"]
        assert top["player"] == "ALICE" and top["survived"] == 2 and top["rounds_count"] == 2

    def test_template_uses_sniper_numbers(self):
        rounds = [_duel(), _duel(result="WIN", hits=1, lives_left=2), _duel()]
        items = generate_template_insights(compute_facts(rounds, mode="sniper"))
        assert len(items) >= 2 and all(len(i["text"]) <= 160 for i in items)


class TestDanceFacts:
    def test_judgements_and_hardest_pose(self):
        rounds = [_dance(), _dance(), _dance(missed_pose="SPLIT")]
        facts = compute_facts(rounds, mode="dance")
        assert facts["mode"] == "dance" and facts["enough_data"]
        assert facts["judgements"] == {"perfect": 24, "good": 12, "miss": 12, "total": 48}
        assert facts["hardest_pose"] == {"pose": "SPLIT", "misses": 3, "attempts": 3}

    def test_best_dancer_and_combo(self):
        rounds = [_dance(player="ALICE", score=4000, max_combo=9), _dance(player="ALICE", score=3800),
                  _dance(player="BOB", score=2000), _dance(player="BOB", score=2200)]
        facts = compute_facts(rounds, mode="dance")
        assert facts["best_dancer"]["player"] == "ALICE"
        assert facts["best_dancer"]["median_score"] == 3900
        assert facts["best_combo"] == {"player": "ALICE", "combo": 9}

    def test_old_rounds_without_pose_log(self):
        rounds = [{**_dance(), "pose_log": None}, {**_dance(), "pose_log": "[]"}, {**_dance(), "pose_log": "[]"}]
        assert compute_facts(rounds, mode="dance")["hardest_pose"] is None

    def test_template_mentions_dance(self):
        rounds = [_dance(), _dance(), _dance()]
        items = generate_template_insights(compute_facts(rounds, mode="dance"))
        assert len(items) >= 2 and all(len(i["text"]) <= 160 for i in items)


class TestPerGameService:
    def _run(self, coro):
        return asyncio.get_event_loop().run_until_complete(coro)

    class ModeStore:
        def __init__(self, rounds):
            self.rounds = rounds

        def all_finished(self, mode=None):
            return [r for r in self.rounds if mode is None or r["mode"] == mode]

    def _rounds(self):
        rlgl = [_round(ended_at=1000 + i) for i in range(3)]
        sniper = [_duel(ended_at=2000 + i) for i in range(3)]
        dance = [_dance(ended_at=3000 + i) for i in range(3)]
        return rlgl + sniper + dance

    def test_each_game_calls_gemini_separately_and_caches(self):
        prompts = []

        def reply(req):
            prompts.append(json.loads(req.content)["contents"][0]["parts"][0]["text"])
            return _gemini_response([{"title": "TIP", "text": "Keep practising."}])

        store = self.ModeStore(self._rounds())
        svc = InsightsService(FakeSettings(), client=httpx.AsyncClient(transport=httpx.MockTransport(reply)))
        for mode in ("rlgl", "sniper", "dance", "rlgl", "sniper", "dance"):
            result = self._run(svc.get_insights(store, mode=mode))
            assert result["mode"] == mode and result["source"] == "gemini"
        assert len(prompts) == 3  # เกมละครั้ง ครั้งถัดไปใช้ cache
        assert "Red Light" in prompts[0] and "Sniper" in prompts[1] and "Just Dance" in prompts[2]
        assert '"mode": "sniper"' in prompts[1]

    def test_names_of_both_sniper_players_are_hidden(self):
        bodies = []

        def capture(req):
            bodies.append(req.content.decode())
            return httpx.Response(500)

        rounds = [_duel(runner="ALICE", sniper="BOB"), _duel(runner="ALICE", sniper="BOB"),
                  _duel(runner="DAN", sniper="EVE"), _duel(runner="DAN", sniper="EVE", hits=1)]
        svc = InsightsService(FakeSettings(), client=httpx.AsyncClient(transport=httpx.MockTransport(capture)))
        self._run(svc.get_insights(self.ModeStore(rounds), mode="sniper"))
        assert bodies and not any(name in bodies[0] for name in ("ALICE", "BOB", "DAN", "EVE"))

    def test_gemini_is_tried_again_after_the_cooldown_without_new_rounds(self):
        calls, now = [], [100.0]

        def fail(req):
            calls.append(1)
            return httpx.Response(500)

        store = self.ModeStore(self._rounds())
        svc = InsightsService(FakeSettings(), client=httpx.AsyncClient(transport=httpx.MockTransport(fail)),
                              clock=lambda: now[0])
        self._run(svc.get_insights(store, mode="rlgl"))
        now[0] = 130.0
        self._run(svc.get_insights(store, mode="rlgl"))
        assert len(calls) == 1
        now[0] = 161.0
        self._run(svc.get_insights(store, mode="rlgl"))
        assert len(calls) == 2

    def test_endpoint_picks_the_game(self):
        settings = Settings(db_path=None, mqtt_host=None, gemini_api_key=None)
        client = TestClient(create_app(settings, publisher=lambda *a: None))
        with client:
            assert client.get("/api/insights?mode=dance").json()["mode"] == "dance"
            assert client.get("/api/insights").json()["mode"] == "rlgl"
            assert client.get("/api/insights?mode=chess").status_code == 422


class TestAllowedNumbers:
    def test_percent_from_a_rate_is_allowed(self):
        facts = compute_facts([_duel(), _duel(result="WIN", hits=1, lives_left=2), _duel(shots=4, hits=3)],
                              mode="sniper")
        assert validate_and_unmask_gemini_insights(
            [{"title": "AIM", "text": "Snipers hit 44% of shots (7 of 16)."}], facts, {}) is not None
        assert validate_and_unmask_gemini_insights(
            [{"title": "AIM", "text": "Snipers hit 77% of shots."}], facts, {}) is None
