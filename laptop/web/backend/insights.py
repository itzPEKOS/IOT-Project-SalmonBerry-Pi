"""AI Insights: สรุปและวิเคราะห์ประวัติการเล่นด้วยสถิติและ Gemini API แยกตามเกม (red light / sniper / just dance)

หลักการ:
1. ตัวเลขทุกตัวคำนวณด้วย Python (Gemini มีหน้าที่เรียบเรียงเป็นประโยคเท่านั้น)
2. ทำงานได้แม้ไม่มี Gemini (fallback template)
3. ปลอดภัย: ไม่ส่งชื่อผู้เล่น, video, image, หรือ round_id ออกไป
4. เรียก Gemini แยกเกมละครั้ง และเรียกใหม่เฉพาะเมื่อเกมนั้นมีรอบใหม่จบ (cache แยกตามเกม)
5. ไม่เรียกตอนจบเกม: เรียกตอนมีคนเปิดหน้า scoreboard ของเกมนั้น (GET /api/insights?mode=...)
"""
import asyncio
import copy
import json
import logging
import re
import statistics
import time
from collections import Counter
from typing import Any

import httpx

log = logging.getLogger("uvicorn.error")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT_S = 5.0
FAILURE_COOLDOWN_S = 60.0
MIN_ROUNDS = 3       # น้อยกว่านี้ไม่สรุป
MIN_SHOTS = 5        # sniper: ยิงรวมอย่างน้อยเท่านี้ถึงคิดความแม่น
MIN_POSE_TRIES = 3   # dance: ท่าต้องโผล่อย่างน้อยเท่านี้ถึงเทียบว่ายากไหม

GAMES = {
    "rlgl": "Red Light Green Light: one player walks to the finish on green and must freeze on red; "
            "a camera (pose model) and a wrist motion sensor catch anyone who moves on red.",
    "sniper": "Sniper duel: a runner dodges for 60 seconds while a sniper aims a pan-tilt camera with a joystick "
              "and fires; three hits and the sniper wins, survive the time and the runner wins.",
    "dance": "Just Dance: one player hits on-screen pose targets with their body in time with the music; "
             "each pose is judged PERFECT, GOOD or MISS and builds a combo.",
}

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


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _log_list(value) -> list:
    """shot_log / pose_log จากฐานข้อมูลเป็นข้อความ JSON (หรือ list แล้ว) รอบเก่าอาจไม่มี"""
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value:
        try:
            data = json.loads(value)
        except ValueError:
            return []
        return data if isinstance(data, list) else []
    return []


def _finished(rounds, mode):
    return [r for r in rounds if r.get("mode") == mode and r.get("result") in ("WIN", "GAME_OVER")]


# ==============================================================================
# 1. Pure Fact Calculation
# ==============================================================================

def compute_facts(rounds: list[dict[str, Any]], mode: str = "rlgl") -> dict[str, Any]:
    """คำนวณสถิติจากรอบที่จบแล้ว (WIN, GAME_OVER) ของเกมที่เลือก"""
    games = {"rlgl": _rlgl_facts, "sniper": _sniper_facts, "dance": _dance_facts}
    if mode not in games:
        raise ValueError(f"unknown game: {mode}")
    played = _finished(rounds, mode)
    return {"mode": mode, **games[mode](played), "enough_data": len(played) >= MIN_ROUNDS}


def _rlgl_facts(rlgl_rounds):
    total_rounds = len(rlgl_rounds)
    wins = sum(1 for r in rlgl_rounds if r.get("result") == "WIN")
    losses = sum(1 for r in rlgl_rounds if r.get("result") == "GAME_OVER")
    win_rate = round(wins / total_rounds, 3) if total_rounds > 0 else 0.0

    # top_caught_part: รอบ GAME_OVER ที่มี caught_part (อย่างน้อย 2 รอบ)
    caught_parts = [r["caught_part"] for r in rlgl_rounds if r.get("result") == "GAME_OVER" and r.get("caught_part")]
    top_caught_part = None
    if len(caught_parts) >= 2:
        counts = Counter(caught_parts)
        max_count = max(counts.values())
        top_caught_part = {"parts": sorted(p for p, c in counts.items() if c == max_count),
                           "count": max_count, "total": len(caught_parts)}

    # caught_timing: median และ min ของ caught_red_s (อย่างน้อย 2 ค่า)
    timings = [float(r["caught_red_s"]) for r in rlgl_rounds if _num(r.get("caught_red_s"))]
    caught_timing = None
    if len(timings) >= 2:
        caught_timing = {"median_s": round(float(statistics.median(timings)), 1),
                         "min_s": round(float(min(timings)), 1), "count": len(timings)}

    # stillest_player: ผู้เล่นที่มีชื่อ, red_light_count >= 1, closest_call อย่างน้อย 2 รอบ แสดงเมื่อเข้าเกณฑ์อย่างน้อย 2 คน
    player_calls: dict[str, list[float]] = {}
    for r in rlgl_rounds:
        p, red_count, call = r.get("player"), r.get("red_light_count"), r.get("closest_call")
        if p and _num(red_count) and red_count >= 1 and _num(call):
            player_calls.setdefault(p, []).append(float(call))
    eligible = {p: calls for p, calls in player_calls.items() if len(calls) >= 2}
    stillest_player = None
    if len(eligible) >= 2:
        medians = {p: statistics.median(calls) for p, calls in eligible.items()}
        best = min(sorted(medians), key=lambda p: medians[p])  # เสมอกันเรียงตามชื่อ
        stillest_player = {"player": best, "median_score": round(float(medians[best]), 3),
                           "rounds_count": len(eligible[best]), "total_eligible_players": len(eligible)}

    loss_list = [r.get("reason") or "unknown" for r in rlgl_rounds if r.get("result") == "GAME_OVER"]
    loss_reasons = {"counts": dict(Counter(loss_list)), "total_losses": len(loss_list)} if loss_list else None

    return {
        "overview": {"total_rounds": total_rounds, "wins": wins, "losses": losses, "win_rate": win_rate},
        "top_caught_part": top_caught_part,
        "caught_timing": caught_timing,
        "stillest_player": stillest_player,
        "loss_reasons": loss_reasons,
    }


def _sniper_facts(duels):
    """WIN = runner รอดจนหมดเวลา, GAME_OVER = sniper ยิงโดนครบ"""
    shots = sum(int(r["shots"]) for r in duels if _num(r.get("shots")))
    hits = sum(int(r["hits"]) for r in duels if _num(r.get("hits")))
    accuracy = {"hits": hits, "shots": shots, "rate": round(hits / shots, 3)} if shots >= MIN_SHOTS else None

    firsts = []
    for r in duels:
        hit_times = [s.get("t") for s in _log_list(r.get("shot_log")) if s.get("hit") and _num(s.get("t"))]
        if hit_times:
            firsts.append(float(min(hit_times)))
    first_hit = None
    if len(firsts) >= 2:
        first_hit = {"median_s": round(float(statistics.median(firsts)), 1), "fastest_s": round(min(firsts), 1),
                     "count": len(firsts)}

    # top_sniper: ความแม่นสูงสุด (คนละอย่างน้อย 2 รอบ ยิงรวมอย่างน้อย MIN_SHOTS) ต้องเข้าเกณฑ์อย่างน้อย 2 คน
    by_sniper: dict[str, list] = {}
    for r in duels:
        if r.get("sniper") and _num(r.get("shots")):
            by_sniper.setdefault(r["sniper"], []).append(r)
    snipers = {}
    for name, rows in by_sniper.items():
        s = sum(int(r["shots"]) for r in rows)
        h = sum(int(r["hits"]) for r in rows if _num(r.get("hits")))
        if len(rows) >= 2 and s >= MIN_SHOTS:
            snipers[name] = {"accuracy": round(h / s, 3), "hits": h, "shots": s, "rounds_count": len(rows)}
    top_sniper = None
    if len(snipers) >= 2:
        best = min(sorted(snipers), key=lambda n: -snipers[n]["accuracy"])
        top_sniper = {"player": best, **snipers[best], "total_eligible_players": len(snipers)}

    # top_runner: รอดบ่อยสุด แล้วชีวิตเหลือเฉลี่ยมากสุด (คนละอย่างน้อย 2 รอบ) ต้องเข้าเกณฑ์อย่างน้อย 2 คน
    by_runner: dict[str, list] = {}
    for r in duels:
        if r.get("player"):
            by_runner.setdefault(r["player"], []).append(r)
    runners = {}
    for name, rows in by_runner.items():
        if len(rows) >= 2:
            lives = [float(r["lives_left"]) for r in rows if _num(r.get("lives_left"))]
            runners[name] = {"survived": sum(1 for r in rows if r.get("result") == "WIN"), "rounds_count": len(rows),
                             "avg_lives_left": round(sum(lives) / len(lives), 1) if lives else 0.0}
    top_runner = None
    if len(runners) >= 2:
        best = min(sorted(runners), key=lambda n: (-runners[n]["survived"] / runners[n]["rounds_count"],
                                                   -runners[n]["avg_lives_left"]))
        top_runner = {"player": best, **runners[best], "total_eligible_players": len(runners)}

    return {
        "overview": {"total_rounds": len(duels),
                     "runner_wins": sum(1 for r in duels if r.get("result") == "WIN"),
                     "sniper_wins": sum(1 for r in duels if r.get("result") == "GAME_OVER")},
        "accuracy": accuracy,
        "first_hit": first_hit,
        "top_sniper": top_sniper,
        "top_runner": top_runner,
    }


def _dance_facts(rounds):
    scores = [float(r["score"]) for r in rounds if _num(r.get("score"))]
    overview = {"total_rounds": len(rounds), "avg_score": round(sum(scores) / len(scores)) if scores else None}

    perfect = sum(int(r["perfect"]) for r in rounds if _num(r.get("perfect")))
    good = sum(int(r["good"]) for r in rounds if _num(r.get("good")))
    miss = sum(int(r["misses"]) for r in rounds if _num(r.get("misses")))
    total = perfect + good + miss
    judgements = {"perfect": perfect, "good": good, "miss": miss, "total": total} if total else None

    # hardest_pose: ท่าที่พลาดบ่อยสุดเมื่อเทียบกับจำนวนครั้งที่โผล่ (โผล่อย่างน้อย MIN_POSE_TRIES ครั้ง)
    tries, misses = Counter(), Counter()
    for r in rounds:
        for pose in _log_list(r.get("pose_log")):
            name = pose.get("pose")
            if isinstance(name, str) and name:
                tries[name] += 1
                misses[name] += pose.get("result") == "miss"
    candidates = [n for n in tries if tries[n] >= MIN_POSE_TRIES and misses[n] > 0]
    hardest_pose = None
    if candidates:
        name = min(sorted(candidates), key=lambda n: -misses[n] / tries[n])
        hardest_pose = {"pose": name, "misses": misses[name], "attempts": tries[name]}

    # best_dancer: ค่ากลางของคะแนนสูงสุด (คนละอย่างน้อย 2 รอบ) ต้องเข้าเกณฑ์อย่างน้อย 2 คน
    by_player: dict[str, list[float]] = {}
    for r in rounds:
        if r.get("player") and _num(r.get("score")):
            by_player.setdefault(r["player"], []).append(float(r["score"]))
    eligible = {p: s for p, s in by_player.items() if len(s) >= 2}
    best_dancer = None
    if len(eligible) >= 2:
        medians = {p: statistics.median(s) for p, s in eligible.items()}
        best = min(sorted(medians), key=lambda p: -medians[p])
        best_dancer = {"player": best, "median_score": round(medians[best]), "rounds_count": len(eligible[best]),
                       "total_eligible_players": len(eligible)}

    combos = [r for r in rounds if r.get("player") and _num(r.get("max_combo")) and r["max_combo"] >= 2]
    best_combo = None
    if combos:
        top = max(combos, key=lambda r: r["max_combo"])
        best_combo = {"player": top["player"], "combo": int(top["max_combo"])}

    return {"overview": overview, "judgements": judgements, "hardest_pose": hardest_pose,
            "best_dancer": best_dancer, "best_combo": best_combo}


# ==============================================================================
# 2. Template Insights Generation (Fallback / Auto Summary)
# ==============================================================================

def _pct(part, whole):
    return round(part / whole * 100) if whole else 0


def generate_template_insights(facts: dict[str, Any]) -> list[dict[str, str]]:
    """สร้างข้อความสรุปสำเร็จรูปจาก facts สูงสุด 4 ข้อ ความยาวข้อละ <= 160 chars"""
    if not facts.get("enough_data"):
        return [{"title": "NEED MORE DATA", "text": f"Play at least {MIN_ROUNDS} rounds to unlock AI insights."}]
    mode = facts.get("mode", "rlgl")
    items = {"rlgl": _rlgl_template, "sniper": _sniper_template, "dance": _dance_template}[mode](facts)
    return [{"title": title, "text": text[:160]} for title, text in items][:4]


def _rlgl_template(facts):
    items = []
    top_part = facts.get("top_caught_part")
    if top_part:
        parts_str = format_parts_list(top_part["parts"])
        cnt, tot = top_part["count"], top_part["total"]
        if len(top_part["parts"]) == 1:
            items.append(("MOST CAUGHT", f"{parts_str} gave players away most often: {cnt} of {tot} camera catches."))
        else:
            items.append(("MOST CAUGHT", f"{parts_str} tied for most caught: {cnt} of {tot} camera catches each."))
    timing = facts.get("caught_timing")
    if timing:
        items.append(("FREEZE TIMING", f"Players moving on red were caught in a median {timing['median_s']}s "
                                       f"(fastest: {timing['min_s']}s across {timing['count']} catches)."))
    stillest = facts.get("stillest_player")
    if stillest:
        items.append(("STILLEST PLAYER", f"{stillest['player']} stayed the stillest under red light with a "
                                         f"{stillest['median_score']:.2f} median score across "
                                         f"{stillest['rounds_count']} rounds."))
    losses = facts.get("loss_reasons")
    if losses and losses["total_losses"] >= 1:
        top_reason, top_count = max(losses["counts"].items(), key=lambda item: item[1])
        label = REASON_NAMES.get(top_reason, top_reason.replace("_", " "))
        items.append(("MAIN HAZARD", f"{label} was the main hazard, causing {top_count} of "
                                     f"{losses['total_losses']} eliminations."))
    overview = facts["overview"]
    if len(items) < 2:
        tot, wins = overview["total_rounds"], overview["wins"]
        items.append(("WIN RATE", f"Players have won {wins} of {tot} rounds ({_pct(wins, tot)}% win rate)."))
    return items


def _sniper_template(facts):
    items = []
    o = facts["overview"]
    items.append(("WHO WINS", f"Runners survived {o['runner_wins']} of {o['total_rounds']} duels; "
                              f"snipers won {o['sniper_wins']}."))
    acc = facts.get("accuracy")
    if acc:
        items.append(("AIM", f"Snipers hit {acc['hits']} of {acc['shots']} shots "
                             f"({_pct(acc['hits'], acc['shots'])}% accuracy)."))
    first = facts.get("first_hit")
    if first:
        items.append(("FIRST BLOOD", f"The first hit lands after a median {first['median_s']}s "
                                     f"(fastest {first['fastest_s']}s)."))
    top = facts.get("top_sniper")
    if top:
        items.append(("SHARPSHOOTER", f"{top['player']} is the sharpest sniper: {top['hits']} hits from "
                                      f"{top['shots']} shots."))
    runner = facts.get("top_runner")
    if runner and len(items) < 4:
        items.append(("HARDEST TARGET", f"{runner['player']} survived {runner['survived']} of "
                                        f"{runner['rounds_count']} duels as the runner."))
    return items


def _dance_template(facts):
    items = []
    o = facts["overview"]
    if o.get("avg_score") is not None:
        items.append(("AVERAGE SCORE", f"Dancers average {o['avg_score']} points across {o['total_rounds']} rounds."))
    j = facts.get("judgements")
    if j:
        items.append(("ON THE BEAT", f"{_pct(j['perfect'], j['total'])}% of poses were PERFECT and "
                                     f"{_pct(j['miss'], j['total'])}% were missed ({j['total']} poses)."))
    hard = facts.get("hardest_pose")
    if hard:
        items.append(("TOUGHEST MOVE", f"{hard['pose']} is the toughest pose: missed {hard['misses']} of "
                                       f"{hard['attempts']} times."))
    best = facts.get("best_dancer")
    if best:
        items.append(("TOP DANCER", f"{best['player']} leads with a median of {best['median_score']} points "
                                    f"over {best['rounds_count']} rounds."))
    combo = facts.get("best_combo")
    if combo and len(items) < 4:
        items.append(("LONGEST COMBO", f"{combo['player']} holds the longest combo: {combo['combo']} poses in a row."))
    return items


# ==============================================================================
# 3. Validation & Privacy Masking
# ==============================================================================

def collect_allowed_numbers(facts: dict[str, Any]) -> set[float]:
    """ตัวเลขที่ Gemini ใช้ได้: ทุกตัวใน facts (ปัดเป็นจำนวนเต็ม / 1-2 ตำแหน่ง), สัดส่วนเป็น %,
    % ของจำนวนต่อจำนวนในกลุ่มเดียวกัน (เช่น ชนะ 2 จาก 3 = 67%) และ 1-4 สำหรับลำดับข้อ"""
    allowed: set[float] = {1.0, 2.0, 3.0, 4.0}

    def add(value):
        if not _num(value):
            return
        v = float(value)
        for x in (v, round(v, 2), round(v, 1), float(round(v)), float(int(v))):
            allowed.add(round(x, 2))
        if 0 < v <= 1:  # สัดส่วน เช่น accuracy 0.438 → 44%
            allowed.add(float(round(v * 100)))

    def walk(node):
        if isinstance(node, dict):
            counts = [v for v in node.values() if _num(v) and float(v).is_integer() and v >= 0]
            for a in counts:  # % ระหว่างจำนวนในกลุ่มเดียวกัน
                for b in counts:
                    if b:
                        allowed.add(float(_pct(a, b)))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        else:
            add(node)

    walk(facts)
    return allowed


def mask_players(facts: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """แทนชื่อผู้เล่นทุกตัวใน facts ด้วย P1, P2, ... คืน (facts ที่ปิดชื่อ, {P1: ชื่อจริง})"""
    masked = copy.deepcopy(facts)
    names: dict[str, str] = {}

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "player" and isinstance(value, str):
                    code = next((c for c, n in names.items() if n == value), None)
                    if code is None:
                        code = f"P{len(names) + 1}"
                        names[code] = value
                    node[key] = code
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(masked)
    return masked, names


def validate_and_unmask_gemini_insights(
    raw_insights: Any,
    facts: dict[str, Any],
    player_map: dict[str, str],
) -> list[dict[str, str]] | None:
    """ตรวจสอบความถูกต้องของ JSON จาก Gemini แทนชื่อผู้เล่นกลับ และตรวจจับตัวเลขแต่ง"""
    if not isinstance(raw_insights, list) or not (1 <= len(raw_insights) <= 4):
        return None
    allowed_numbers = collect_allowed_numbers(facts)
    cleaned: list[dict[str, str]] = []
    for item in raw_insights:
        if not isinstance(item, dict):
            return None
        title, text = item.get("title"), item.get("text")
        if not isinstance(title, str) or not isinstance(text, str):
            return None
        title, text = title.strip().upper(), text.strip()
        if not title or len(title) > 32 or not text or len(text) > 180:
            return None
        # ตัวเลขใน text ต้องมาจาก facts (ไม่นับเลขในรหัส P1, P2)
        for num_str in re.findall(r"(?<![A-Za-z])\d+(?:\.\d+)?\b", text):
            val = round(float(num_str), 2)
            if val not in allowed_numbers:
                log.warning("Gemini generated a number not in the facts: %s", num_str)
                return None
        # แทนชื่อผู้เล่นกลับ (P10 ก่อน P1 กันแทนผิด)
        for placeholder in sorted(player_map, key=len, reverse=True):
            text = re.sub(rf"\b{re.escape(placeholder)}\b", player_map[placeholder], text)
        cleaned.append({"title": title, "text": text[:160]})
    return cleaned


# ==============================================================================
# 4. Insights Service (Caching, Lock, Gemini Call)
# ==============================================================================

class InsightsService:
    """cache แยกตามเกม: เรียก Gemini ใหม่เฉพาะเมื่อเกมนั้นมีรอบจบเพิ่ม
    ถ้าเรียกไม่สำเร็จ ใช้ข้อความสำเร็จรูปไปก่อน แล้วลองใหม่ได้หลัง FAILURE_COOLDOWN_S วินาที"""

    def __init__(self, settings, client: httpx.AsyncClient | None = None, clock=time.time):
        self.settings = settings
        self.client = client
        self.clock = clock
        self.lock = asyncio.Lock()
        self._cache: dict[str, tuple[tuple, dict[str, Any], bool]] = {}  # เกม -> (ข้อมูลชุดไหน, ผล, ต้องลองใหม่ไหม)
        self._last_gemini_failure: float | None = None

    def _in_cooldown(self):
        return self._last_gemini_failure is not None and \
            self.clock() - self._last_gemini_failure < FAILURE_COOLDOWN_S

    async def get_insights(self, store, mode: str = "rlgl") -> dict[str, Any]:
        async with self.lock:
            rounds = store.all_finished(mode=mode)
            facts = compute_facts(rounds, mode)
            played = facts["overview"]["total_rounds"]
            data_key = (played, max((r.get("ended_at") or 0 for r in rounds), default=0))

            cached = self._cache.get(mode)
            if cached and cached[0] == data_key and not (cached[2] and not self._in_cooldown()):
                return cached[1]

            key = getattr(self.settings, "gemini_api_key", None)
            isolated = getattr(self.settings, "isolated", False)
            insights, source, retry = None, "template", False
            if facts["enough_data"] and key and not isolated:
                if self._in_cooldown():
                    retry = True  # Gemini เพิ่งล้มเหลว: ใช้ template ไปก่อน แล้วลองใหม่หลัง cooldown
                else:
                    insights = await self._call_gemini(facts, key)
                    if insights is None:
                        self._last_gemini_failure = self.clock()
                        retry = True
                    else:
                        source = "gemini"

            result = {
                "mode": mode,
                "source": source,
                "generated_at": int(self.clock() * 1000),
                "rounds_used": played,
                "enough_data": facts["enough_data"],
                "insights": insights or generate_template_insights(facts),
                "facts": facts,
            }
            self._cache[mode] = (data_key, result, retry)
            return result

    async def _call_gemini(self, facts: dict[str, Any], api_key: str) -> list[dict[str, str]] | None:
        """ส่งคำขอไปยัง Gemini API โดยปิดบังชื่อผู้เล่น และส่ง key ทาง header เท่านั้น"""
        facts_payload, player_map = mask_players(facts)
        model = getattr(self.settings, "gemini_model", "gemini-2.5-flash")
        url = f"{GEMINI_API_BASE}/{model}:generateContent"

        prompt = (
            "You are an energetic, witty game coach for a physical IoT party game.\n"
            f"The game: {GAMES[facts['mode']]}\n"
            "Summarize the following game facts into 2 to 4 punchy, concise insight bullet points in English.\n"
            "Player names are hidden as P1, P2, ...; refer to players only by these codes.\n\n"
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
            "generationConfig": {"response_mime_type": "application/json", "temperature": 0.2},
        }
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

        try:
            if self.client is not None:
                resp = await self.client.post(url, headers=headers, json=request_body, timeout=TIMEOUT_S)
            else:
                async with httpx.AsyncClient() as client:
                    resp = await client.post(url, headers=headers, json=request_body, timeout=TIMEOUT_S)
            if resp.status_code != 200:
                log.warning("Gemini API returned status %d (%s)", resp.status_code, facts["mode"])
                return None
            candidates = resp.json().get("candidates", [])
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            if not parts:
                return None
            parsed = json.loads(parts[0].get("text", ""))
            if isinstance(parsed, dict) and "insights" in parsed:
                candidate_list = parsed["insights"]
            elif isinstance(parsed, list):
                candidate_list = parsed
            else:
                return None
            return validate_and_unmask_gemini_insights(candidate_list, facts, player_map)
        except Exception as err:
            log.warning("Gemini API call failed (%s): %s", facts["mode"], err)
            return None
