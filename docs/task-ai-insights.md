# งาน: AI Insights จากประวัติการเล่น บนหน้า scoreboard

เอกสารมอบงานสำหรับ AI ที่จะเขียนโค้ดส่วนนี้ ข้อมูลในหัวข้อ "ของที่มีอยู่" ตรวจจากโค้ดและฐานข้อมูลเมื่อ 29 พ.ย. 2026 (branch `restructure`, commit `13edfdf`)

## 1. เป้าหมาย

อ่านประวัติทุกรอบจากฐานข้อมูล แล้วแสดงการ์ด **AI INSIGHTS** บนหน้า scoreboard เช่น

* ส่วนไหนของร่างกายโดนจับบ่อยที่สุด
* โดยทั่วไปโดนจับกี่วินาทีหลังไฟแดง
* ใครนิ่งที่สุด

งานนี้คือส่วน **AI service (เกณฑ์ข้อ 7.2)** ของโปรเจกต์ ใช้ Gemini API

**กำหนดส่งโปรเจกต์: 2 ธ.ค. 2026 ก่อน 9:00 น.** (ต้องเหลือเวลาทำสไลด์และวิดีโอ) ให้ทำขอบเขตในเอกสารนี้ให้ใช้ได้จริงก่อน อย่าเพิ่มฟีเจอร์อื่น

อ่านก่อนเริ่ม: `CLAUDE.md`, `docs/ARCHITECTURE.md`, `laptop/web/README.md`

## 2. หลักการของงาน

1. **ตัวเลขทุกตัวคำนวณด้วยโค้ด Python** Gemini มีหน้าที่เรียบเรียงเป็นประโยคเท่านั้น ห้ามให้ Gemini นับ จัดอันดับ หรือคำนวณเอง
2. **ใช้ได้แม้ไม่มี Gemini** ถ้าไม่มี key, ไม่มีเน็ต, timeout, หรือคำตอบผิดรูปแบบ ต้องแสดงข้อความสำเร็จรูปที่สร้างจากตัวเลขชุดเดียวกัน
3. **ห้ามกระทบการเล่นเกม** การเรียก Gemini ต้องไม่บล็อก event loop ของ backend (หน้าเว็บรับ state ของเกมผ่าน loop เดียวกัน) และ game engine ไม่ต้องรู้จักฟีเจอร์นี้
4. **บอกตามจริง** หน้าเว็บต้องแสดงว่าข้อความมาจาก Gemini หรือเป็นสรุปอัตโนมัติ และข้อมูลไม่พอต้องบอกว่าไม่พอ ไม่สรุปเกินข้อมูล

## 3. ของที่มีอยู่

| ไฟล์ | สิ่งที่เกี่ยวข้อง |
| :--- | :--- |
| `laptop/web/backend/store.py` | SQLite ตาราง `rounds` และ `players` ประวัติรอบอยู่ที่นี่ **ไม่ต้องดึงจาก InfluxDB** |
| `laptop/web/backend/app.py` | FastAPI: `Settings.from_env()` อ่าน `laptop/infra/.env`, route ทั้งหมดอยู่ใน `create_app()` |
| `laptop/web/backend/tracker.py` | คำนวณ `closest_call`, `red_motion_max`, `red_acc_peak_max`, `red_light_count` ของแต่ละรอบ |
| `laptop/web/frontend/index.html` | หน้า scoreboard: `<main id="board">` ส่วนภาพรวมคือ `<section id="b-overview">` |
| `laptop/web/frontend/js/app.js` | `loadBoard()`, `renderBoard()`, ใช้ `api()` เรียก backend และ `esc()` กัน HTML |
| `laptop/web/frontend/js/logic.js` | `causeText()`, `partName()` (ใช้ตัวเดิมแปลงชื่อส่วนร่างกาย) |
| `laptop/web/frontend/css/style.css` | style เดิม: `.panel`, `.panel-head`, `.two-cards`, `.link-card` |

`Store` ใช้ SQLite connection เดียวจาก event loop ของ backend ให้อ่านข้อมูลบน event loop ตามเดิม อย่าส่ง connection ไปใช้ใน thread อื่น

### คอลัมน์ที่ใช้ได้

| คอลัมน์ | ความหมาย |
| :--- | :--- |
| `mode` | `rlgl` (ไฟเขียว/แดง) หรือ `sniper` |
| `result` | `WIN`, `GAME_OVER`, `ABORTED`, หรือว่าง (รอบที่ไม่จบ) ใช้เฉพาะ `WIN` และ `GAME_OVER` (ค่าคงที่ `FINISHED` ใน `store.py`) |
| `reason` | เหตุที่จบ: `camera`, `imu`, `both`, `finish_during_red`, `timeout`, `hits`, `touch` ฯลฯ |
| `caught_part` | ส่วนที่กล้องจับได้ มีเฉพาะตอนแพ้เพราะกล้อง ค่าที่พบ: `torso`, `left_leg`, `upper_body` (ชื่ออื่นตามรายการใน `CLAUDE.md` เช่น `head`, `left_arm`) |
| `caught_red_s` | วินาทีตั้งแต่เข้า state `RED_LIGHT` จนถูกจับ (ไม่รวมช่วงเตือน `TRANSITION` ก่อนหน้า) |
| `red_light_count` | จำนวนครั้งที่เข้าไฟแดงในรอบ |
| `closest_call` | คะแนนการขยับจากกล้องเทียบเกณฑ์ ค่าสูงสุดตอนไฟแดง (1.0 = ถึงเกณฑ์, ยิ่งน้อยยิ่งนิ่ง) |
| `red_acc_peak_max` | ความเร่งสูงสุดจากข้อมือตอนไฟแดง |
| `duration_s`, `player_id` | เวลาของรอบ และผู้เล่น (ว่าง = GUEST) |

### ข้อมูลตอนนี้มีน้อย

ใน `laptop/web/data/rlgl.db` มีรอบที่จบแล้ว 16 รอบ (rlgl 14, sniper 2) และส่วนใหญ่เป็นรอบทดสอบ

| คอลัมน์ | มีค่า (จาก 16 รอบ) |
| :--- | :--- |
| `duration_s`, `red_light_count` | 16 |
| `distance_cm` | 15 |
| `player_id` | 14 |
| `red_acc_peak_max` | 9 |
| `closest_call`, `red_motion_max` | 7 |
| `caught_red_s` | 5 |
| `caught_part` | 4 |
| `bpm_avg`, `bpm_max` | **0** (เซนเซอร์ชีพจรเสีย ห้ามทำ insight เรื่องชีพจร) |

โค้ดจึงต้องจัดการกรณีค่าว่างและตัวอย่างน้อยให้ถูกต้องเป็นเรื่องหลัก

## 4. สิ่งที่ต้องทำ

ค่าและรูปแบบในหัวข้อนี้เป็นแบบที่เสนอ ถ้าจะเปลี่ยนให้บอกเจ้าของงานพร้อมเหตุผล

### 4.1 คำนวณตัวเลข: `laptop/web/backend/insights.py` (ไฟล์ใหม่)

ฟังก์ชันแบบ pure รับรายการรอบ คืน dict (ทดสอบได้โดยไม่ต้องมี server) เพิ่ม method ใน `Store` สำหรับดึงรอบที่จบแล้วทั้งหมดของโหมดที่เลือก (`history()` แบ่งหน้า จึงไม่เหมาะ)

ทำเฉพาะโหมด `rlgl` เพราะ sniper ไม่มีไฟแดง รอบ `ABORTED` ไม่นับ

| fact | วิธีคำนวณ | แสดงเมื่อ |
| :--- | :--- | :--- |
| `top_caught_part` | ส่วนที่พบบ่อยสุดใน `caught_part` ของรอบ `GAME_OVER` พร้อมจำนวนและตัวหาร (รอบที่มี `caught_part`) ถ้าเสมอกันให้คืนทุกส่วนที่เสมอ | มีรอบที่มี `caught_part` อย่างน้อย 2 รอบ |
| `caught_timing` | median และค่าน้อยสุดของ `caught_red_s` พร้อมจำนวนตัวอย่าง | มีอย่างน้อย 2 ค่า |
| `stillest_player` | ผู้เล่นที่มีชื่อ และมีรอบที่ `red_light_count >= 1` กับมี `closest_call` อย่างน้อย 2 รอบ เลือกคนที่ median ของ `closest_call` ต่ำสุด | มีผู้เล่นเข้าเกณฑ์อย่างน้อย 2 คน (มีคนเดียวเรียกว่า "ที่สุด" ไม่ได้) |
| `loss_reasons` | จำนวนรอบที่แพ้ แยกตาม `reason` | มีรอบแพ้อย่างน้อย 1 รอบ |
| `overview` | จำนวนรอบ จำนวนชนะ | เสมอ |

ถ้ารอบที่จบแล้วน้อยกว่า 3 รอบ ให้ตอบว่าข้อมูลยังไม่พอ และไม่ต้องเรียก Gemini

### 4.2 API: `GET /api/insights`

```json
{
  "source": "gemini",
  "generated_at": 1795942497101,
  "rounds_used": 14,
  "enough_data": true,
  "insights": [
    {"title": "MOST CAUGHT", "text": "Legs give players away most often: 2 of 4 camera catches."}
  ],
  "facts": {}
}
```

* `source` เป็น `gemini` หรือ `template`
* `facts` คือตัวเลขจากข้อ 4.1 ส่งกลับด้วยเพื่อให้ตรวจเทียบกับข้อความได้
* ข้อความเป็น**ภาษาอังกฤษ** เพราะหน้าเว็บเป็นภาษาอังกฤษและใช้ฟอนต์ pixel
* สูงสุด 4 ข้อ ข้อละไม่เกินประมาณ 160 ตัวอักษร
* cache ผลไว้ในหน่วยความจำ สร้างใหม่เฉพาะเมื่อชุดข้อมูลเปลี่ยน (จำนวนรอบที่จบ หรือเวลาจบรอบล่าสุด)
* หลาย request พร้อมกันต้องเรียก Gemini แค่ครั้งเดียว และถ้าเรียกไม่สำเร็จให้เว้นอย่างน้อย 60 วินาทีก่อนลองใหม่ (`loadBoard()` ถูกเรียกซ้ำเป็นระยะ)

### 4.3 เรียก Gemini

* ใช้ `httpx.AsyncClient` ที่มีอยู่แล้วใน requirements ไม่ต้องลง SDK หรือ package ใหม่
* **เปิดเอกสารทางการของ Gemini API เพื่อดู endpoint, รูปแบบ request และชื่อโมเดลปัจจุบัน** อย่าใช้จากความจำ
* ค่าตั้งใหม่ใน `Settings`: `GEMINI_API_KEY` และ `GEMINI_MODEL` เพิ่มบรรทัดตัวอย่างแบบ comment ใน `laptop/infra/.env.example`
* ส่ง key ทาง **HTTP header** ห้ามใส่ใน URL และห้าม log key
* โหมด `isolated` (`RLGL_ISOLATED=1`) ต้องไม่อ่าน key และไม่เรียก Gemini (ดูว่า `from_env()` ตัดค่า Supabase ออกอย่างไร)
* timeout รวมไม่เกิน 5 วินาที (`docs/ARCHITECTURE.md` กำหนด 3–5 วินาที)
* **ห้ามส่งชื่อผู้เล่น วิดีโอ ภาพ หรือ `round_id` ออกไป** ส่งเฉพาะตัวเลขรวม แทนชื่อด้วยรหัสเช่น `P1` แล้วแทนกลับใน backend
* ขอคำตอบเป็น JSON แล้วตรวจก่อนใช้: รูปแบบถูก, จำนวนข้อและความยาวไม่เกิน, ไม่มีตัวเลขที่ไม่อยู่ใน facts ถ้าไม่ผ่านให้ใช้ template
* ระบุใน prompt ว่า: ใช้เฉพาะข้อมูลที่ให้ ห้ามแต่งตัวเลขหรือสาเหตุ ตัวอย่างน้อยห้ามพูดเป็นแนวโน้ม น้ำเสียงแบบโค้ชที่หยอกได้เล็กน้อยแต่ไม่ดูถูกผู้เล่นหรือร่างกายผู้เล่น

### 4.4 หน้าเว็บ

* เพิ่ม panel **AI INSIGHTS** ใน `#b-overview` ใต้ `.two-cards` ใช้ style เดิมของหน้า
* มีป้ายบอกที่มา: `GEMINI` หรือ `AUTO SUMMARY` และบอกว่าคิดจากกี่รอบ
* ข้อมูลไม่พอ: บอกว่าต้องเล่นเพิ่ม
* โหลดแยกจาก `loadBoard()` ส่วนอื่น: leaderboard และประวัติต้องแสดงทันที ไม่รอ insights และ insights ล้มเหลวต้องไม่ทำให้หน้าพัง
* ข้อความจาก API ใส่ผ่าน `esc()` หรือ `textContent` เท่านั้น
* `/api/insights` ไม่ต้องเรียกระหว่างเล่น

## 5. เทสต์

ผลก่อนเริ่มงาน: `laptop/web` ผ่าน 186 ข้อ, engine ผ่าน 67 ข้อ

จาก `laptop/web`:

```powershell
python -m pytest -q
```

เทสต์หน้าเว็บ:

```powershell
node --test tests/frontend/logic.test.mjs
```

จาก `laptop`:

```powershell
python -m pytest -q engine/tests
```

เทสต์ใหม่ (เช่น `tests/test_insights.py`) อย่างน้อยต้องครอบคลุม:

* ไม่มีรอบ, น้อยกว่า 3 รอบ, ค่าเป็นว่างทั้งคอลัมน์
* ไม่นับ `ABORTED`, รอบที่ไม่มีผล และ `sniper`
* เสมอกันใน `top_caught_part`, ผู้เล่นเข้าเกณฑ์คนเดียว
* ไม่มี key, timeout, HTTP error, JSON เสีย, มีตัวเลขที่แต่งขึ้น → ได้ `source: "template"`
* ข้อความที่ส่งไป Gemini ไม่มีชื่อผู้เล่น และ key ไม่อยู่ใน URL
* cache ไม่เรียกซ้ำเมื่อข้อมูลไม่เปลี่ยน
* โหมด `isolated` ไม่เรียก Gemini

**เทสต์ห้ามเรียก Gemini จริง** ใช้ `httpx.MockTransport` หรือ fake ที่ส่งเข้าไปแทน

ดูหน้าเว็บจริงด้วยข้อมูลจำลอง (ใช้ port 8001 เพื่อไม่ชนกับ backend ที่เจ้าของงานเปิดค้างไว้บน 8000):

```powershell
.\run.cmd -Sim -Port 8001
```

## 6. ข้อห้าม

* repo นี้เป็น **public**: ห้าม commit `.env`, API key, token, รหัส Wi-Fi, วิดีโอ (มีใบหน้า), หรือ `laptop/web/data/`
* ห้ามเปิดอ่านหรือพิมพ์ค่าใน `laptop/infra/.env` **เจ้าของงานจะใส่ `GEMINI_API_KEY` เอง**
* **ห้าม commit หรือ push** จนกว่าเจ้าของงานจะสั่ง
* ห้ามลบ แก้ หรือใส่ข้อมูลปลอมลงใน `laptop/web/data/rlgl.db` (ทดสอบด้วย `:memory:` หรือ `dev.db`)
* ห้ามปิดหรือ restart backend ที่รันอยู่บน port 8000 โดยไม่ถาม
* ไม่ต้องแก้ `laptop/engine/`, `pi/`, `esp32/`, `laptop/infra/telegraf/`
* ห้ามดาวน์โหลดหรือติดตั้งอะไรโดยไม่ถามก่อน
* เอกสาร คอมเมนต์ และการคุยกับเจ้าของงานใช้**ภาษาไทย** ชื่อตัวแปรและ API เป็นภาษาอังกฤษ

## 7. ถือว่าเสร็จเมื่อ

- [ ] `GET /api/insights` ตอบถูกต้องทั้งกรณีมีและไม่มี `GEMINI_API_KEY`
- [ ] ตัวเลขใน `facts` ตรงกับข้อมูลในฐานข้อมูล
- [ ] หน้า scoreboard แสดง panel พร้อมป้ายที่มา และส่วนอื่นของหน้าไม่ช้าลงเมื่อ Gemini ช้าหรือล่ม
- [ ] เทสต์เดิมและเทสต์ใหม่ผ่านทั้งหมด
- [ ] `laptop/web/README.md` อธิบาย endpoint และค่า `GEMINI_API_KEY`, `GEMINI_MODEL`
- [ ] `docs/ARCHITECTURE.md` อัปเดตสถานะข้อ 7.2 ตามที่ทำได้จริง (แผนเดิมเขียนว่าให้ Gemini พากย์ตอนจบเกม ให้แก้ให้ตรงกับของใหม่)
- [ ] รายงานเจ้าของงาน: ทำอะไรไป, ทดสอบอะไรแล้ว, อะไรยังไม่ได้ทดสอบ (โดยเฉพาะได้เรียก Gemini จริงหรือยัง)

## 8. สิ่งที่เจ้าของงานต้องทำเอง

1. สร้าง Gemini API key แล้วใส่ `GEMINI_API_KEY=...` ใน `laptop/infra/.env`
2. ปิดแล้วเปิด backend ใหม่
3. เล่นเกมให้มีข้อมูลพอ: อย่างน้อย 2 คน คนละหลายรอบ และมีรอบที่โดนกล้องจับ
