"""AI Insights: สรุปและวิเคราะห์ประวัติการเล่นด้วยสถิติและ Gemini API

หลักการ:
1. ตัวเลขทุกตัวคำนวณด้วย Python (Gemini มีหน้าที่เรียบเรียงเป็นประโยคเท่านั้น)
2. ทำงานได้แม้ไม่มี Gemini (fallback template)
3. ปลอดภัย: ไม่ส่งชื่อผู้เล่น, video, image, หรือ round_id ออกไป
4. Concurrency: ล็อกไม่ให้เรียกซ้ำพร้อมกัน และ cache ตามการเปลี่ยนแปลงของข้อมูล
"""
import asyncio
import copy
from collections import Counter
import json
import logging
import re
import statistics
import time
from typing import Any

import httpx

log = logging.getLogger("uvicorn.error")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT_S = 5.0
FAILURE_COOLDOWN_S = 60.0

BODY_PARTS = {
    "torso": "Torso",
    "left_leg": "Left leg",
    "right_leg": "Right leg",
    "left_arm": "Left arm",
    "right_arm": "Right arm",
    "head": "Head",
    "upper_body": "Upper body",
    "lower_body": "Lower body",
}

REASON_NAMES = {
    "camera": "Camera detection",
    "imu": "Wrist movement",
    "both": "Camera and wrist",
    "timeout": "Time running out",
    "finish_during_red": "Touching finish on red",
}


def format_part(part: str) -> str:
    return BODY_PARTS.get(part.lower(), part.replace("_", " ").capitalize())


def format_parts_list(parts: list[str]) -> str:
    formatted = [format_part(p) for p in parts]
    if len(formatted) == 1:
        return formatted[0]
    if len(formatted) == 2:
        return f"{formatted[0]} and {formatted[1]}"
    return ", ".join(formatted[:-1]) + f", and {formatted[-1]}"


# ==============================================================================
# 1. Pure Fact Calculation
# ==============================================================================

def compute_facts(rounds: list[dict[str, Any]]) -> dict[str, Any]:
    """คำนวณสถิติตัวเลขจากรอบที่จบแล้วทั้งหมดในโหมด rlgl"""
    # กรองเฉพาะรอบ rlgl ที่จบแล้ว (WIN, GAME_OVER)
    rlgl_rounds = [
        r for r in rounds
        if r.get("mode") == "rlgl" and r.get("result") in ("WIN", "GAME_OVER")
    ]

    total_rounds = len(rlgl_rounds)
    wins = sum(1 for r in rlgl_rounds if r.get("result") == "WIN")
    losses = sum(1 for r in rlgl_rounds if r.get("result") == "GAME_OVER")
    win_rate = round(wins / total_rounds, 3) if total_rounds > 0 else 0.0

    enough_data = total_rounds >= 3

    # top_caught_part: รอบ GAME_OVER ที่มี caught_part (อย่างน้อย 2 รอบ)
    caught_parts = [
        r["caught_part"] for r in rlgl_rounds
        if r.get("result") == "GAME_OVER" and r.get("caught_part")
    ]
    if len(caught_parts) >= 2:
        counts = Counter(caught_parts)
        max_count = max(counts.values())
        top_parts = sorted([p for p, c in counts.items() if c == max_count])
        top_caught_part = {
            "parts": top_parts,
            "count": max_count,
            "total": len(caught_parts),
        }
    else:
        top_caught_part = None

    # caught_timing: median และ min ของ caught_red_s (อย่างน้อย 2 ค่า)
    timings = [
        float(r["caught_red_s"]) for r in rlgl_rounds
        if r.get("caught_red_s") is not None and isinstance(r.get("caught_red_s"), (int, float))
    ]
    if len(timings) >= 2:
        caught_timing = {
            "median_s": round(float(statistics.median(timings)), 1),
            "min_s": round(float(min(timings)), 1),
            "count": len(timings),
        }
    else:
        caught_timing = None

    # stillest_player: ผู้เล่นที่มีชื่อ, red_light_count >= 1, closest_call อย่างน้อย 2 รอบ
    # แสดงเมื่อมีผู้เล่นเข้าเกณฑ์อย่างน้อย 2 คน
    player_calls: dict[str, list[float]] = {}
    for r in rlgl_rounds:
        p = r.get("player")
        red_count = r.get("red_light_count")
        call = r.get("closest_call")
        if p and isinstance(red_count, (int, float)) and red_count >= 1 and isinstance(call, (int, float)):
            player_calls.setdefault(p, []).append(float(call))

    eligible = {p: calls for p, calls in player_calls.items() if len(calls) >= 2}
    if len(eligible) >= 2:
        medians = {p: statistics.median(calls) for p, calls in eligible.items()}
        # เลือกคนที่ median ต่ำสุด ถ้าเสมอกันเรียงตามชื่อ
        best_player = min(sorted(medians.keys()), key=lambda p: medians[p])
        stillest_player = {
            "player": best_player,
            "median_score": round(float(medians[best_player]), 3),
            "rounds_count": len(eligible[best_player]),
            "total_eligible_players": len(eligible),
        }
    else:
        stillest_player = None

    # loss_reasons: จำนวนรอบที่แพ้ แยกตาม reason (อย่างน้อย 1 รอบ)
    loss_list = [
        r.get("reason") or "unknown" for r in rlgl_rounds
        if r.get("result") == "GAME_OVER"
    ]
    if len(loss_list) >= 1:
        loss_reasons = {
            "counts": dict(Counter(loss_list)),
            "total_losses": len(loss_list),
        }
    else:
        loss_reasons = None

    return {
        "overview": {
            "total_rounds": total_rounds,
            "wins": wins,
            "losses": losses,
            "win_rate": win_rate,
        },
        "enough_data": enough_data,
        "top_caught_part": top_caught_part,
        "caught_timing": caught_timing,
        "stillest_player": stillest_player,
        "loss_reasons": loss_reasons,
    }


# ==============================================================================
# 2. Template Insights Generation (Fallback / Auto Summary)
# ==============================================================================

def generate_template_insights(facts: dict[str, Any]) -> list[dict[str, str]]:
    """สร้างข้อความสรุปสำเร็จรูปจาก facts สูงสุด 4 ข้อ ความยาวข้อละ <= 160 chars"""
    if not facts.get("enough_data"):
        return [{
            "title": "NEED MORE DATA",
            "text": "Play at least 3 rounds to unlock AI insights."
        }]

    insights: list[dict[str, str]] = []

    # 1. Top caught part
    top_part = facts.get("top_caught_part")
    if top_part:
        parts_str = format_parts_list(top_part["parts"])
        cnt, tot = top_part["count"], top_part["total"]
        if len(top_part["parts"]) == 1:
            text = f"{parts_str} gave players away most often: {cnt} of {tot} camera catches."
        else:
            text = f"{parts_str} tied for most caught: {cnt} of {tot} camera catches each."
        insights.append({"title": "MOST CAUGHT", "text": text[:160]})

    # 2. Caught timing
    timing = facts.get("caught_timing")
    if timing:
        med, mn, cnt = timing["median_s"], timing["min_s"], timing["count"]
        text = f"Players moving on red were caught in a median {med}s (fastest: {mn}s across {cnt} catches)."
        insights.append({"title": "FREEZE TIMING", "text": text[:160]})

    # 3. Stillest player
    stillest = facts.get("stillest_player")
    if stillest:
        p, score, n_rounds = stillest["player"], stillest["median_score"], stillest["rounds_count"]
        text = f"{p} stayed the stillest under red light with a {score:.2f} median score across {n_rounds} rounds."
        insights.append({"title": "STILLEST PLAYER", "text": text[:160]})

    # 4. Loss reasons
    losses = facts.get("loss_reasons")
    if losses and losses["total_losses"] >= 1:
        counts = losses["counts"]
        tot = losses["total_losses"]
        top_reason, top_count = max(counts.items(), key=lambda item: item[1])
        reason_label = REASON_NAMES.get(top_reason, top_reason.replace("_", " "))
        text = f"{reason_label} was the main hazard, causing {top_count} of {tot} eliminations."
        insights.append({"title": "MAIN HAZARD", "text": text[:160]})

    # Fallback overview if fewer than 2 items
    overview = facts.get("overview", {})
    if len(insights) < 2 and overview.get("total_rounds", 0) >= 3:
        tot = overview["total_rounds"]
        wins = overview["wins"]
        pct = round((wins / tot) * 100) if tot > 0 else 0
        text = f"Players have won {wins} of {tot} rounds ({pct}% win rate)."
        insights.append({"title": "WIN RATE", "text": text[:160]})

    return insights[:4]


# ==============================================================================
# 3. Validation & Privacy Masking
# ==============================================================================

def collect_allowed_numbers(facts: dict[str, Any]) -> set[float]:
    """รวบรวมตัวเลขทั้งหมดที่ปรากฏใน facts เพื่อใช้ตรวจสอบว่า Gemini ไม่แต่งตัวเลขขึ้นเอง"""
    allowed: set[float] = set()

    def add_num(val: Any):
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            allowed.add(round(float(val), 2))
            allowed.add(float(int(val)))

    # Overview
    ov = facts.get("overview", {})
    for k in ("total_rounds", "wins", "losses"):
        if k in ov:
            add_num(ov[k])
    if ov.get("total_rounds"):
        tot = ov["total_rounds"]
        add_num(round((ov.get("wins", 0) / tot) * 100))
        add_num(round((ov.get("losses", 0) / tot) * 100))

    # Top caught part
    tcp = facts.get("top_caught_part")
    if tcp:
        add_num(tcp.get("count"))
        add_num(tcp.get("total"))
        add_num(len(tcp.get("parts", [])))

    # Caught timing
    ct = facts.get("caught_timing")
    if ct:
        add_num(ct.get("median_s"))
        add_num(round(ct.get("median_s", 0)))
        add_num(ct.get("min_s"))
        add_num(round(ct.get("min_s", 0)))
        add_num(ct.get("count"))

    # Stillest player
    sp = facts.get("stillest_player")
    if sp:
        add_num(sp.get("median_score"))
        add_num(round(sp.get("median_score", 0), 2))
        add_num(round(sp.get("median_score", 0), 1))
        add_num(sp.get("rounds_count"))
        add_num(sp.get("total_eligible_players"))

    # Loss reasons
    lr = facts.get("loss_reasons")
    if lr:
        add_num(lr.get("total_losses"))
        for c in lr.get("counts", {}).values():
            add_num(c)

    # ตัวเลขขนาดเล็ก 1..4 สำหรับ bullet หรือ rank
    for n in (1, 2, 3, 4):
        allowed.add(float(n))

    return allowed


def validate_and_unmask_gemini_insights(
    raw_insights: Any,
    facts: dict[str, Any],
    player_map: dict[str, str],
) -> list[dict[str, str]] | None:
    """ตรวจสอบความถูกต้องของ JSON จาก Gemini แทนชื่อผู้เล่นกลับ และตรวจจับตัวเลขแต่ง"""
    if not isinstance(raw_insights, list):
        return None
    if not (1 <= len(raw_insights) <= 4):
        return None

    allowed_numbers = collect_allowed_numbers(facts)
    cleaned: list[dict[str, str]] = []

    for item in raw_insights:
        if not isinstance(item, dict):
            return None
        title = item.get("title")
        text = item.get("text")
        if not isinstance(title, str) or not isinstance(text, str):
            return None
        title = title.strip().upper()
        text = text.strip()
        if not title or len(title) > 32:
            return None
        if not text or len(text) > 180:
            return None

        # ตรวจสอบตัวเลขใน text
        found_numbers = re.findall(r"\b\d+(?:\.\d+)?\b", text)
        for num_str in found_numbers:
            val = round(float(num_str), 2)
            if val not in allowed_numbers and float(int(val)) not in allowed_numbers:
                log.warning("Gemini generated unexpected number %s not in facts: %s", num_str, allowed_numbers)
                return None

        # แทนชื่อผู้เล่นกลับ (P1 -> Real Name)
        for placeholder, real_name in player_map.items():
            text = text.replace(placeholder, real_name)

        cleaned.append({"title": title, "text": text[:160]})

    return cleaned


# ==============================================================================
# 4. Insights Service (Caching, Lock, Gemini Call)
# ==============================================================================

class InsightsService:
    def __init__(self, settings, client: httpx.AsyncClient | None = None, clock=time.time):
        self.settings = settings
        self.client = client
        self.clock = clock
        self.lock = asyncio.Lock()
        self._cache: dict[str, Any] | None = None
        self._cache_key: tuple[int, int] | None = None
        self._last_gemini_failure: float = 0.0

    async def get_insights(self, store) -> dict[str, Any]:
        async with self.lock:
            # ดึงรอบที่จบแล้วทั้งหมดในโหมด rlgl จาก SQLite
            rounds = store.all_finished(mode="rlgl")
            facts = compute_facts(rounds)

            last_ended = max((r.get("ended_at") or 0 for r in rounds), default=0)
            cache_key = (len(rounds), last_ended)

            if self._cache_key == cache_key and self._cache is not None:
                return self._cache

            now_ms = int(self.clock() * 1000)

            # ข้อมูลไม่พอ (< 3 รอบ)
            if not facts.get("enough_data"):
                result = {
                    "source": "template",
                    "generated_at": now_ms,
                    "rounds_used": len(rounds),
                    "enough_data": False,
                    "insights": generate_template_insights(facts),
                    "facts": facts,
                }
                self._cache = result
                self._cache_key = cache_key
                return result

            # ถ้าไม่มี key, เป็น isolated mode, หรือเพิ่งล้มเหลวไม่เกิน 60s -> ใช้ template
            key = getattr(self.settings, "gemini_api_key", None)
            isolated = getattr(self.settings, "isolated", False)
            in_cooldown = (self.clock() - self._last_gemini_failure) < FAILURE_COOLDOWN_S

            if not key or isolated or in_cooldown:
                result = {
                    "source": "template",
                    "generated_at": now_ms,
                    "rounds_used": len(rounds),
                    "enough_data": True,
                    "insights": generate_template_insights(facts),
                    "facts": facts,
                }
                self._cache = result
                self._cache_key = cache_key
                return result

            # เรียก Gemini
            gemini_result = await self._call_gemini(facts, key)
            if gemini_result is not None:
                result = {
                    "source": "gemini",
                    "generated_at": now_ms,
                    "rounds_used": len(rounds),
                    "enough_data": True,
                    "insights": gemini_result,
                    "facts": facts,
                }
            else:
                self._last_gemini_failure = self.clock()
                result = {
                    "source": "template",
                    "generated_at": now_ms,
                    "rounds_used": len(rounds),
                    "enough_data": True,
                    "insights": generate_template_insights(facts),
                    "facts": facts,
                }

            self._cache = result
            self._cache_key = cache_key
            return result

    async def _call_gemini(self, facts: dict[str, Any], api_key: str) -> list[dict[str, str]] | None:
        """ส่งคำขอไปยัง Gemini API โดยปิดบังชื่อผู้เล่น และส่ง key ทาง header เท่านั้น"""
        # เตรียม masked facts (แทนชื่อผู้เล่นด้วย P1)
        facts_payload = copy.deepcopy(facts)
        player_map: dict[str, str] = {}
        if facts_payload.get("stillest_player") and facts_payload["stillest_player"].get("player"):
            real_name = facts_payload["stillest_player"]["player"]
            facts_payload["stillest_player"]["player"] = "P1"
            player_map["P1"] = real_name

        model = getattr(self.settings, "gemini_model", "gemini-2.5-flash")
        url = f"{GEMINI_API_BASE}/{model}:generateContent"

        prompt = (
            "You are an energetic, witty game coach for a physical Red Light Green Light IoT game.\n"
            "Summarize the following game facts into 2 to 4 punchy, concise insight bullet points in English.\n\n"
            "Game Facts:\n"
            f"{json.dumps(facts_payload, indent=2)}\n\n"
            "STRICT RULES:\n"
            "1. Use ONLY the numbers and facts provided. Do NOT invent, extrapolate, or calculate new numbers.\n"
            "2. If sample counts are small, do NOT speak as if there is a sweeping general trend.\n"
            "3. Tone: Coach-like, witty and encouraging. Never mock players or body parts.\n"
            "4. Each insight text must be under 160 characters. Title must be UPPERCASE (max 32 chars).\n"
            "5. Return ONLY a JSON object matching this schema:\n"
            '{"insights": [{"title": "UPPERCASE SHORT TITLE", "text": "Insight text under 160 chars."}]}\n'
        )

        request_body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "response_mime_type": "application/json",
                "temperature": 0.2,
            },
        }

        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }

        try:
            if self.client is not None:
                resp = await self.client.post(url, headers=headers, json=request_body, timeout=TIMEOUT_S)
            else:
                async with httpx.AsyncClient() as client:
                    resp = await client.post(url, headers=headers, json=request_body, timeout=TIMEOUT_S)

            if resp.status_code != 200:
                log.warning("Gemini API returned status %d", resp.status_code)
                return None

            data = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                return None
            parts = candidates[0].get("content", {}).get("parts", [])
            if not parts:
                return None
            raw_text = parts[0].get("text", "")
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict) and "insights" in parsed:
                candidate_list = parsed["insights"]
            elif isinstance(parsed, list):
                candidate_list = parsed
            else:
                return None

            return validate_and_unmask_gemini_insights(candidate_list, facts, player_map)

        except Exception as err:
            log.warning("Gemini API call failed: %s", err)
            return None
