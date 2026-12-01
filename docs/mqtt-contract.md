# ข้อตกลง MQTT (ทุกคนในทีมใช้ชื่อ topic และ field ตามนี้)

## กติการ่วม

- payload เป็น JSON object แบบชั้นเดียว
- ทุกข้อความมี `device_id` (string), `seq` (ตัวเลขเพิ่มทีละ 1) และ `ts` (epoch มิลลิวินาที ถ้า ESP32 ยังไม่ sync เวลา ให้ใส่ `millis()` ได้ เพราะ dashboard ใช้เวลาตอนรับข้อความ)
- ข้อความจาก `game`, `uploader`, `backend` มี `round_id` (ใช้ได้เฉพาะ `A-Z a-z 0-9 _ -` และต้องไม่ซ้ำกันในแต่ละรอบ)
  game engine (`laptop/engine`) ส่ง `round_id` เป็น**ตัวเลข** (epoch วินาที) เพราะ `pi_client.py` จัดรูปแบบด้วย `:03d` backend แปลงเป็นข้อความเอง
- ค่าที่เป็นจริง/เท็จ ให้ส่งเป็น `1` / `0`
- ชื่อ state: `IDLE`, `CALIBRATE`, `CALIBRATE_FAILED`, `READY`, `COUNTDOWN`, `GREEN_LIGHT`, `TRANSITION`, `RED_LIGHT`, `SNIPER`, `DANCE`, `GAME_OVER`, `WIN`
  ลำดับ: `IDLE` → `CALIBRATE` → `READY` (หรือ `CALIBRATE_FAILED` ถ้า sensor ไม่ส่งข้อมูล) → `COUNTDOWN` → `GREEN_LIGHT` … ดูรายละเอียดใน `laptop/engine/README.md`

## Topic และ field

| Topic | ผู้ส่ง | QoS / retain | field (นอกจากกติการ่วม) |
|---|---|---|---|
| `rlgl/wrist/imu` | ESP32 #1 | 0 | `acc_rms` (g), `acc_peak` (g), `gyro_rms` (deg/s) |
| `rlgl/wrist/heartrate` | ESP32 #1 | 0 | ส่งทุก 1 วินาที: `bpm` (ค่าที่ยืนยันแล้ว หรือค่ายืนยันล่าสุดไม่เกิน 5 วินาที, `0` = ไม่มี ฝั่งรับใช้เฉพาะ 45-180), `valid` (ยืนยันได้ ณ ตอนนี้), `bpm_est` (ค่าประมาณที่ยังไม่ยืนยัน ห้ามแสดงเป็นชีพจรจริง), `q` (ความเป็นจังหวะ 0-1), `raw`, `signal`, `amp`, `motion` |
| `rlgl/wrist/ppg` | ESP32 #1 | 0 | `v` = ค่า raw 50 ค่าล่าสุด (100 Hz) ส่งทุก 0.5 วินาทีเฉพาะตอนวางนิ้ว ใช้จูนชีพจรเท่านั้น (`HR_SEND_WAVE`) ไม่มีบริการไหนใช้ |
| `rlgl/station/camera` | ESP32 #2 | 1 / retain | `pan`, `tilt` (องศา), `facing` = `player` (กล้องไม่หันหนีแล้ว: servo ไม่หมุนเองทั้งเกม 1 และตอน calibrate จอยหมุนได้เฉพาะ `SNIPER` และตอนว่าง) |
| `rlgl/station/button` | ESP32 #2 | 1 | `pressed` = 1 |
| `rlgl/station/nav` | ESP32 #2 | 0 | `dir` = `up` / `down` / `left` / `right` · เลื่อนจอย (แกน X GPIO3, แกน Y) ออกจากกลาง = ส่ง 1 ครั้ง ค้างไว้ส่งซ้ำ (รอ 0.45 วิ แล้วทุก 0.22 วิ) ยกเว้นตอน `SNIPER` (แกน Y หมุน servo) · หน้าเว็บ (จอผู้เล่น) ใช้เลื่อนไฮไลต์ปุ่มบนหน้าเลือกเกมและหน้าผล แล้วปุ่มจอย = กดปุ่มที่ไฮไลต์ |
| `rlgl/gateway/finish` | finish-01 (ESP32) | 0* | `touched` = 1, `round_id`, `state` (state ตอนแตะ), `elapsed_s` (วินาทีตั้งแต่ไฟเขียวแรกของรอบ, `null` = ยังไม่เริ่ม), `first` (1 = ครั้งแรกของรอบ), `press_count` |
| `rlgl/gateway/distance` | finish-01 (ESP32) | 0 | `distance_cm` (ไม่มี field นี้เมื่อวัดไม่ได้), `valid` (1/0), `round_id` ส่ง 10 Hz ตอนเล่น, 1 Hz ตอนว่าง |
| `rlgl/gateway/progress` | gateway-01 (Pi) | 0 / 1 | เกม 1: ระยะของผู้เล่นจากกล้อง (MediaPipe) `distance_cm` (เหลือกี่ cm ถึงเส้นชัย), `progress` (0 = เส้นเริ่ม, 1 = เส้นชัย), `scale` (ขนาดตัวเทียบตอน calibrate), `source` = `camera`, `round_id` · ตอน calibrate เสร็จส่ง QoS 1 ครั้งเดียว: ตำแหน่งตอน calibrate = เส้นเริ่ม (`progress` 0, `distance_cm` = `--track-cm`) · ส่ง ~5 Hz ตลอดเกม (COUNTDOWN / GREEN_LIGHT / TRANSITION / RED_LIGHT, `--distance-states`) เฉพาะตอนเห็นตัว ไม่เห็น (เช่น servo หันกล้องหนี) = ค้างค่าเดิม ค่าที่กระโดดเกิน 1.6 เท่าทีเดียว (กล้องเจอคนอื่น) ต้องต่อเนื่อง 8 เฟรมถึงเชื่อ · calibrate ไม่เห็นตัว: ใช้ตำแหน่งที่เห็นครั้งแรกเป็นเส้นเริ่ม · หน้าเว็บ / backend ใช้ค่านี้แทน `rlgl/gateway/distance` เมื่อรอบนั้นมีค่าจากกล้อง ขนาดตัว = ค่ากลางของ (ไหล่, สะโพก, ลำตัวซ้าย/ขวา, ตา, หู) เทียบกับตอน calibrate; ระยะ = (`track_cm` + `--finish-offset-cm`) / scale − offset |
| `rlgl/gateway/vision` | vision | 0 | `motion_score`, `confidence` (0-1), `fps`, `inference_ms` |
| `rlgl/gateway/replay` | vision | 1 | ส่งหลังอัปโหลดคลิปของรอบสำเร็จ: `round_id`, `video_url`, `moved_at` (วินาทีในคลิปที่กล้องจับได้ว่าขยับ, `null` = ไม่ได้แพ้เพราะกล้อง), `ended_at` (วินาทีในคลิปที่เกมจบ), `duration`, `result`, `reason`, `part`, `joint`, `motion_score`, `clip_started_at`, `moved_ts` (epoch ms) หน้าเว็บใช้ `video.currentTime = moved_at` กระโดดไปจังหวะที่ขยับได้ |
| `rlgl/game/state` | game | 1 / retain | `round_id`, `state`, `remaining_s` ส่งเมื่อเปลี่ยน และทุก 1 วินาทีระหว่างเล่น `COUNTDOWN` เพิ่ม `starts_in_s` (วินาทีจนถึงไฟเขียว), `intro_s`, `count_s` และ `CALIBRATE_FAILED` เพิ่ม `failed` (ชื่อ sensor คั่นด้วย `,`) |
| `rlgl/game/result` | game | 1 | `round_id`, `result`, `reason`, `started_at`, `ended_at` (epoch ms), `duration_s` |
| `rlgl/game/media` | backend | 1 | `round_id`, `status` = `ready`, `video_url`, `file` (ชื่อไฟล์จริงในที่เก็บ: Supabase = `<เลขรอบ 4 หลัก>_<round_id>.mp4` เช่น `0078_1795962741.mp4`, ในเครื่อง = `<round_id>.mp4`) |
| `rlgl/game/summary` | backend | 1 | `round_id`, `bpm_avg`, `bpm_max`, `red_motion_max`, `red_acc_peak_max`, `red_light_count`, `distance_cm` (ค่าสุดท้ายตอนเล่น), `finish_state` (ไฟตอนแตะเส้นชัย), `closest_call`, `calories_kcal` (ประมาณจาก `rlgl/wrist/imu` ระหว่างเล่น: ความเร่ง → MET + gyro เพิ่มได้ถึง 1.5 MET × น้ำหนัก `RLGL_PLAYER_WEIGHT_KG` ดู `laptop/web/backend/calories.py`) (ค่าที่ไม่มีข้อมูลจะไม่ถูกส่ง; `red_acc_peak_max` ไม่นับ 200 ms สุดท้ายก่อนเปลี่ยนเป็นไฟเขียว) |
| `rlgl/status/<device_id>` | ทุกอุปกรณ์ | 1 / retain, ตั้ง LWT | `status` = `online`, `offline` |

`device_id` ของแต่ละตัว: `wrist-01`, `station-01`, `finish-01`, `gateway-01`, `backend-01`, `web-01`, `game-01` (game engine บน laptop)
ตอนนี้ `pi_client.py` รายงานสถานะที่ `rlgl/status/pi` game engine รับทั้ง `pi` และ `gateway-01`

\* ESP32 ใช้ PubSubClient ซึ่ง publish ได้แค่ QoS 0 ถ้า MQTT หลุดตอนแตะ `finish-01` จะเก็บข้อความไว้แล้วส่งทันทีที่ต่อได้

**เริ่มรอบ:** ESP2 ส่ง `rlgl/station/button` `{"pressed": 1}` (ปุ่ม START บน joystick) หรือส่ง `rlgl/cmd/game` `{"cmd": "start"}` (`"abort"` = ยกเลิกรอบ) ปุ่มเดียวใช้ทั้งรอบ: ตอน `IDLE` / `WIN` / `GAME_OVER` ปุ่มจอยเป็นของหน้าเว็บ (กดปุ่มที่ไฮไลต์อยู่ เช่น NEXT: CALIBRATE / PLAY WITHOUT A NAME / PLAY AGAIN ซึ่งส่ง `rlgl/cmd/game` `start` เอง) engine ไม่สน (`python -m engine --button-starts` = แบบเดิม กดแล้วเริ่ม calibrate เลย), กดตอน `READY` = เริ่มนับถอยหลัง, กดตอน `CALIBRATE_FAILED` = calibrate ใหม่ (รอบเดิม) และระหว่างเล่นเกม 1: กดตอน `GREEN_LIGHT` = เตือน (`TRANSITION` 1.5 วิ) แล้วเป็น `RED_LIGHT`, กดตอน `RED_LIGHT` = กลับ `GREEN_LIGHT` (ไฟไม่สลับเองตามเวลา การหมุน joystick ใช้เฉพาะเกม 2) `rlgl/cmd/game` รับ `"red"` / `"green"` ด้วย
**หลังจบรอบ:** state `WIN` / `GAME_OVER` ค้างไว้จนรอบถัดไปเริ่ม (หน้าเว็บแสดงผลจนกว่าจะกด PLAY AGAIN) ส่วน `ABORTED` กลับ `IDLE` ทันที
**ลำดับ:** game engine ส่ง `rlgl/game/result` ก่อน state สุดท้ายเสมอ และใส่ `cause`, `part`, `score` (ชื่อที่ `pi_client.py` อ่าน) ซ้ำกับ `reason`, `caught_part`, `caught_score_ratio`

**ไม่มี LED:** หน้าเว็บเกมเป็นจอสถานะของผู้เล่น หน้าเว็บต่อกับ backend ผ่าน WebSocket (ไม่ต่อ MQTT เอง) และ **backend เป็นคน publish `rlgl/status/web-01`** ตามว่ามีจอผู้เล่นต่ออยู่ไหม
backend ตั้ง LWT ให้ `backend-01` เท่านั้น game engine จึงต้องให้ **`web-01` และ `backend-01` เป็น `online` ทั้งคู่** จึงเริ่มรอบได้ ถ้าตัวใด `offline` ระหว่างเล่นให้ยกเลิกรอบ (`reason` = `disconnect`)

## field เพิ่มเติมที่ design หน้าเว็บต้องใช้ (ข้อเสนอ: คนทำ Pi ยังไม่ได้ตกลง)

ไม่บังคับ backend รับและเก็บเมื่อมี ถ้าไม่ส่ง หน้าเว็บจะไม่มีข้อมูลส่วนนั้น

| Topic | field | ความหมาย |
|---|---|---|
| `rlgl/gateway/vision` | `score_ratio` | คะแนนการขยับหารด้วยเกณฑ์ (1.0 = ถึงเกณฑ์) ใช้ทำ `closest_call` และกราฟกล้องใน Grafana `pi_client.py` ส่งชื่อ `score` (และ `raw` แทน `motion_score`) backend, หน้าเว็บ และ Grafana รับได้ทั้งสองชื่อ |
| `rlgl/game/result` | `caught_part` | ส่วนร่างกายที่ขยับ: `head`, `left_arm`, `right_arm`, `torso`, `left_leg`, `right_leg` |
| `rlgl/game/result` | `caught_red_s` | โดนจับหลังเริ่มไฟแดงกี่วินาที |
| `rlgl/game/result` | `caught_score_ratio` | คะแนนสูงสุดตอนโดนจับ เทียบเกณฑ์ |
| `rlgl/game/result` | `bpm_rest` | ชีพจรขณะพักจากช่วง calibrate |
| `rlgl/game/calibration` (game ส่ง) | `round_id`, `progress` (0-1), `player_detected` (1/0), `camera_baseline_s`, `imu_baseline_s`, `baseline_s`, `done` (1/0), `required` (sensor ที่บังคับ คั่นด้วย `,`), `check_imu`, `check_heart`, `check_camera`, `check_distance`, `check_touch`, `check_station` (`ok` / `wait` / `fail` / `off`) และเมื่อ `done` = 1 มี `ok` (1/0), `failed` | ส่งระหว่าง `CALIBRATE` 2 ครั้ง/วินาที และครั้งสุดท้ายตอนเช็กเสร็จ ใช้ทำหน้า calibrate |

## โหมด Sniper

คนคุม joystick เล็งกล้อง pan-tilt ถ้าลำตัวผู้เล่นอยู่ในกรอบกลางภาพครบ **0.5 วินาที** = **LOCK** (engine `--lock-limit` เป็นคนตัดสิน ไม่ใช้ `lock_limit_s` ที่ Pi ส่งมา) แล้วคนคุม**กดปุ่ม joystick ยิง** (lock ครบตอนกด = โดน 1 ครั้ง, ยังไม่ครบ = พลาด, ยิงได้ทุก 0.5 วินาที, โดนแล้วผู้เล่นต้องหลุดกรอบก่อนจึงโดนนัดถัดไป; engine `--auto-fire` = โดนเองเมื่อ lock ครบแบบเดิม) ผู้เล่นมี 3 ชีวิตและ **60 วินาที** (engine `--sniper-limit`) **ไม่มีการแตะปุ่ม/เส้นชัย**: sniper ยิงโดนครบ 3 ครั้ง = sniper ชนะ (`GAME_OVER`, `hits`), รอดจนหมดเวลา = runner ชนะ (`WIN`, `survived`) ข้อความ `rlgl/gateway/finish` ระหว่าง `SNIPER` ไม่มีผล

เล่นสองคน: **runner** (คนวิ่ง) กับ **sniper** (คนคุม joystick) หน้าเว็บใส่ชื่อทั้งคู่และสลับบทบาทได้ (backend เก็บใน SQLite: `player_id` = runner, `sniper_id` = sniper) ไม่ต้องส่งชื่อทาง MQTT

| Topic | ผู้ส่ง | QoS / retain | field |
|---|---|---|---|
| `rlgl/game/mode` | backend | 1 / retain | `mode` = `rlgl`, `sniper` หรือ `dance` (เลือกจากหน้าเว็บ), `level` = `easy` / `medium` / `hard` (ระดับของ JUST DANCE) game engine อ่านค่านี้ก่อนเริ่มรอบ |
| `rlgl/game/state` | game | 1 / retain | เพิ่ม `mode` ทุกโหมด, state ระหว่างเล่น sniper คือ `SNIPER` และเพิ่ม `lives`, `hits`, `dodges`, `shots` (ยิงไปกี่นัด), `misses`, `last_shot` (`hit` / `miss`), `last_shot_t` (วินาทีจากเริ่มเล่น), `lock_limit_s` (0.5), `fire_cooldown_s` (0.5) ส่งทันทีเมื่อยิง ทุกโหมดมี `limit_s` (เวลาเต็มของรอบ: red light 30, sniper 60) |
| `rlgl/station/button` / `rlgl/cmd/game` | ESP / backend | 1 | ระหว่าง `SNIPER` ปุ่ม joystick = ยิง (`rlgl/cmd/game` `{"cmd": "fire"}` ก็ได้, บน engine กด `f`) |
| `rlgl/sniper/aim` | vision (`pi/pi_client.py`) | 0 | `round_id`, `in_box` (1/0 = crosshair กลางภาพแตะตัวผู้เล่นอยู่), `lock_s` (นับต่อเนื่องระหว่างแตะตัว), `lock_limit_s` (ค่าของ Pi `--lock-limit` ค่าเริ่มต้น 0.5 ใช้วาดคลิปเท่านั้น), `offset_px` (อีกกี่ px ถึงแตะตัว), `part` (`head`, `torso`, `left_arm`, `right_arm`, `left_leg`, `right_leg` = ส่วนที่แตะ / ใกล้ที่สุด) ส่ง 10 ครั้ง/วินาทีระหว่าง `SNIPER` และส่งทันทีเมื่อแตะ/หลุด เพิ่ม `player_seen` (1/0), `locked` (1 = ครบเวลาแล้ว), `x`, `y` (จุดกลางลำตัวในภาพ 0-1), `mode` (`body`), `hit_margin` (0.15), `margin_px`, `dist_px` · Pi ที่รัน `--aim-mode box` (แบบเดิม) ส่ง `box_w`, `box_h` แทน `hit_margin` **ไม่ส่ง `event: hit`** เพื่อไม่ให้ engine นับซ้ำ |
| `rlgl/game/result` | game | 1 | เพิ่ม `mode`, `hits`, `dodges`, `shots`, `misses`, `lives_left`, `limit_s`, `shot_log`; `reason` = `survived` (runner รอดจนหมดเวลา), `hits` (sniper ยิงครบ) · รอบเก่าอาจมี `touch` / `timeout` |

- state ของ sniper: `IDLE` → `CALIBRATE` → `SNIPER` → `WIN` / `GAME_OVER` (`WIN` = runner รอดจนหมดเวลา, `GAME_OVER` = sniper ยิงครบ 3 ครั้ง)
- `shot_log` = ทุกนัดที่ยิงในรอบ เรียงตามเวลา เช่น `[{"n": 1, "t": 3.0, "hit": 0, "lock_s": 0.4}, {"n": 2, "t": 6.2, "hit": 1, "lock_s": 1.1}]` (`t` = วินาทีนับจากเริ่ม `SNIPER`, `lock_s` = ล็อกอยู่นานเท่าไรตอนกดยิง, ข้อมูลเล็งเก่าเกิน 0.5 วินาที = `0`) หน้า replay ใช้วาดว่าโดนยิงตอนไหน backend รับไม่เกิน 200 นัด และ Telegraf ไม่เก็บ field นี้ลง InfluxDB
- `dodges` = จำนวนครั้งที่ข้อมือขยับเร็ว (นับจาก IMU บน game engine)
- **ภาพสด:** `pi_client.py` เปิด MJPEG ที่ `http://<IP ของ Pi>:8000/stream` ตั้งที่ backend ด้วย `RLGL_STREAM_URL=http://<IP ของ Pi>:8000/stream` ระหว่าง `SNIPER` ภาพสดมีโครงร่าง + **พื้นที่ที่ยิงโดนได้ระบายบนตัวผู้เล่น** (เขียว = crosshair ยังไม่แตะ, เหลือง = แตะอยู่กำลังนับ, แดง = lock ครบ ยิงได้) หน้าเว็บวาด crosshair และวงเล็งเล็กตรงกลางเอง (`mode: box` แบบเดิมวาดกรอบ HIT ZONE ตาม `box_w`, `box_h`) ส่วนคลิปที่อัดมีพื้นที่เดียวกัน + crosshair และแถบ lock วาดลงภาพ
- **วิธีตัดสิน (Pi):** ส่วนที่ยิงโดนได้ = ลำตัว (รูปสี่เหลี่ยมไหล่-สะโพก) + คอ + หัว (วงกลม) + แขน (ไหล่-ศอก-ข้อมือ) + ขา (สะโพก-เข่า-ข้อเท้า) ใช้เฉพาะจุดที่โมเดลมั่นใจ ≥ 0.5 และเผื่อระยะรอบทุกส่วน 15% ของความยาวลำตัวในภาพ (ยืนใกล้หรือไกลก็ยากเท่ากัน, อย่างน้อย 6 px) ถ้า crosshair กลางภาพแตะส่วนไหนก็ได้ต่อเนื่องครบ `lock_limit_s` = lock แล้ว**คนคุมต้องกดยิง**ตอนนั้นถึงจะโดน (engine นับ 1 hit ทุกส่วนเท่ากัน) หลุดหรือโมเดลพลาดไม่เกิน 0.25 วินาทีไม่รีเซ็ต ต้องหลุดนานกว่านั้นจึงเริ่มนับใหม่ ปรับได้ด้วย `--hit-margin`, `--lock-limit` (`--aim-mode box` + `--box-w`, `--box-h` = แบบเดิม: จุดกลางลำตัวอยู่ในกรอบกลางภาพ)
- **คลิป:** อัดทั้งรอบ `SNIPER` เหมือนเกม 1 ใน `.json` มี `hits_at` (วินาทีในคลิปที่โดนยิงแต่ละครั้ง) และ `moved_at` ของ `rlgl/gateway/replay` = ครั้งที่โดนยิงล่าสุด
- ถ้า game engine ยังไม่ส่ง `mode` backend จะบันทึกรอบตามโหมดที่เลือกบนหน้าเว็บ

`round_id` ต้องไม่ซ้ำแม้ game engine ปิดเปิดใหม่ เพราะ backend เก็บผลของแต่ละ `round_id` ถาวรและรับเฉพาะผลแรก (เช่น ใส่วันเวลาใน `round_id`)

## โหมด JUST DANCE (`mode` = `dance`, ผู้เล่นคนเดียว)

**ระดับ** (เลือกบนหน้าเว็บก่อนเล่น, `level` ใน `rlgl/game/mode`): `easy` = เพลง Last Christmas (`sfx/dance.mp3`, 116 BPM) ท่าละ 2-4 วง · `medium` = เพลง Christmas Tree Farm (`sfx/dance_treefarm.mp3`, 134 BPM, บีตแรกที่ 0.18 วินาที) ทุกท่าแตะมี 3-4 วง (มือ + เท้า / เข่า / เอว / หัวพร้อมกัน, คลัง 47 ท่า) ท่าลากราว 1 ใน 4 ท่า PERFECT ถ้าครบภายใน 60% ของเวลาแตะ · `hard` = เพลง A Nonsense Christmas (`sfx/dance_nonsense.mp3`, 139 BPM) ทุกท่าแตะมี 4 วง ท่าละ 6 บีต แตะ / ลากได้ 5 บีต (≈ 2.2 วินาที → 22 ท่า/นาที, ไม่ขึ้นกับ `--dance-pose-beats`) ท่าลากราว 1 ใน 3 ท่า · ทุกระดับ วงในท่าเดียวกันห่างกันอย่างน้อย 0.7 ความยาวลำตัว (engine) และ Pi ดันวงที่ชิดกันเกิน 2.6 เท่าของรัศมีให้ห่างออก (เช่นตอนตัวผู้เล่นอยู่ขอบภาพแล้ววงโดนบีบเข้าขอบ) เพลงและ bpm ของแต่ละระดับอยู่ใน `sfx/dance.json` (`levels`) ซึ่ง engine อ่านเอง อันดับคะแนนแยกตามระดับ

ท่าตรงจังหวะเพลง (1 นาที): นับ 4 บีตแรกให้ฟังจังหวะ แล้วท่าละ 8 บีต (`--dance-pose-beats`; EASY ≈ 4.1 วินาที → 14 ท่า, MEDIUM ≈ 3.6 วินาที → 16 ท่า) ทุกท่าเริ่มตรงบีต แตะ/ลากได้ 6 บีตแรก (`pose_s`) อีก 2 บีตโชว์ผล รอบจบตอนเพลงจบ ถ้าไม่มี `dance.json` หรือ `--dance-bpm 0` ใช้แบบเดิม: 16 ท่า (`--dance-poses`) ท่าละ 3 วินาที (`--dance-pose`) พัก 0.8 วินาที

ส่วนของร่างกายที่ใช้: `lh` / `rh` = มือซ้าย / ขวา, `lf` / `rf` = เท้าซ้าย / ขวา, `lk` / `rk` = เข่าซ้าย / ขวา, `w` = เอว (กึ่งกลางสะโพก), `hd` = หัว คลังมี 41 ท่า (แตะ 25 + ลาก 16 รวมท่ากลับซ้าย-ขวา) ทุกท่าอยู่ในท่าที่คนทำได้: เท้าอยู่ต่ำกว่าเอวเสมอ (dy ≥ 2.0), เข่า 1.2-1.9, หัว −0.7 ถึง −0.2, เอว 0.9-1.5, มือไม่เกินระยะแขน แตะครบภายในครึ่งแรกของเวลาแตะ = **PERFECT** (300), ครบก่อนหมดเวลา = **GOOD** (100), ไม่ครบ = **MISS** (25 ต่อเป้าที่แตะได้, combo หาย) แต่ละท่าที่ผ่านติดกันได้โบนัส +10% ต่อ combo (สูงสุด 2 เท่า) ครบทุกท่า = `WIN` (`reason` = `complete`) ไม่มีการแพ้ ปุ่ม joystick ระหว่าง `DANCE` ไม่มีผล

**ท่าลาก (slider แบบ osu!)** ปนอยู่ราว 1 ใน 3 ท่า (ไม่ติดกัน, engine `dance_drag_every`): วงเริ่มโผล่พร้อม approach circle 0.8 วินาที แล้วลูกบอลวิ่งตามเส้น 2 วินาที ผู้เล่นต้องเอามือหรือเอวที่กำหนดตามลูกบอลไป (อยู่ในวงตาม = รัศมีเป้า × 1.3) อยู่บนลูกบอล ≥ 80% ของทาง = PERFECT, ≥ 50% = GOOD, น้อยกว่า = MISS (ได้ 50 × สัดส่วน) ท่าลากมีเวลาทั้งหมด 3.2 วินาที (0.8 + 2 + รอผล 0.4) เช่น SWIPE, RAINBOW (มือ), HIP SWAY, HIP DIP (เอว)

| Topic | ผู้ส่ง | QoS | Field |
|---|---|---|---|
| `rlgl/game/state` | game | 1 / retain | โหมด dance ทุก state มี `level`, `song` (ไฟล์เพลงใน sfx/ หน้าเว็บเปิดไฟล์นี้), `song_title` · ระหว่าง `DANCE` เพิ่ม `pose_n` (0 = ช่วงนับจังหวะก่อนท่าแรก), `poses_total`, `song_t` (วินาทีของเพลงตอนส่ง หน้าเว็บใช้ให้เพลงตรงกับเกม), `bpm` (0 = ไม่ตรงจังหวะ), `pose_name`, `pose` (เป้าของท่า `"lh:-0.75:-1.00,rh:0.75:-1.00"` = ส่วน:dx:dy วัดจากกึ่งกลางไหล่ หน่วย = ความยาวลำตัว dx บวก = ขวาของผู้เล่น dy บวก = ลงล่าง · ท่าลาก = `"rh=1.20:-0.90;1.35:-0.30;..."` = ส่วน=จุดบนเส้นทาง), `pose_kind` (`touch` / `drag`), `pose_window_s` (เวลาทั้งท่า), ท่าลากเพิ่ม `drag_lead_s`, `drag_slide_s`, `follow` (สัดส่วนล่าสุดจาก Pi), `phase` (`pose` = กำลังแตะ / `gap` = โชว์ผล), `pose_left_s`, `pose_s`, `perfect_s`, `touched` (`"lh"` = เป้าที่ engine นับแล้ว), `next1`, `next2` (ท่าถัดไป รูปแบบเดียวกับ `pose`), `score`, `combo`, `max_combo`, `perfect`, `good`, `miss`, `last_judgement` (`perfect` / `good` / `miss`), `last_points`, `last_pose_n` ส่งทันทีเมื่อเริ่มท่า แตะเป้า และตัดสินท่า |
| `rlgl/dance/touch` | vision (`pi/pi_client.py`) | 0 | `round_id`, `pose_n`, `touched` (`"lh,rf"` = เป้าที่แตะแล้วในท่านี้ นับค้าง), `targets` (`"lh:x:y:r,..."` ตำแหน่งเป้าบนภาพที่กลับซ้าย-ขวาแล้ว 0-1 และรัศมีเทียบความกว้างภาพ หน้าเว็บวาดเป้าตามนี้), `player_seen` ส่ง 10 ครั้ง/วินาทีระหว่าง `DANCE` และทันทีที่แตะเป้าใหม่ engine นับเฉพาะ `pose_n` ของท่าปัจจุบัน · ท่าลากเพิ่ม `drag` (`"rh;r;x:y;x:y;..."` เส้นทางบนภาพที่กลับแล้ว), `follow` (0-1 สัดส่วนเฟรมที่อยู่บนลูกบอล), `on` (1 = อยู่บนลูกบอลตอนนี้), `drag_done` (1 = ลูกบอลถึงปลายเส้น → engine ตัดสินท่านั้นทันที) |
| `rlgl/game/result` | game | 1 | เพิ่ม `level`, `song_title`, `score`, `perfect`, `good`, `misses` (ท่าที่พลาด), `max_combo`, `poses`, `poses_total`, `grade` (`S` / `A` / `B` / `C` / `D` เทียบคะแนนเต็ม PERFECT ทุกท่า), `limit_s`, `pose_log` |

- `pose_log` = ผลทุกท่า เช่น `[{"n": 1, "t": 1.2, "pose": "HANDS UP", "result": "perfect", "kind": "touch", "touched": 2, "targets": 2, "time_s": 1.2, "points": 300}, {"n": 2, "t": 5.0, "pose": "HIP SWAY", "result": "good", "kind": "drag", "part": "w", "follow": 0.62, "points": 110}]` (`t` = วินาทีจากเริ่ม `DANCE` ตอนตัดสิน, `time_s` = ใช้เวลาแตะครบ, miss = `null`, ท่าลากมี `part` + `follow`) backend รับไม่เกิน 100 ท่า
- **Pi:** วางเป้าตามกึ่งกลางไหล่และความยาวลำตัวตอนเริ่มท่า (เป้าไม่เลื่อนตามระหว่างท่า) แตะ = จุดใดจุดหนึ่งของส่วนนั้นที่โมเดลมั่นใจ ≥ 0.4 อยู่ในวงเป้า: มือ = ข้อมือ + นิ้วก้อย/ชี้/โป้ง (MediaPipe 15-22 กำมือก็นับ), เท้า = ข้อเท้า + ส้นเท้า + ปลายเท้า (27-32), เข่า, หัว = จมูก + ตา, เอว = กึ่งกลางสะโพก (รัศมี 0.22 × ความยาวลำตัว ขั้นต่ำ 14 px, Pi `--dance-radius`) ทิศของตัวผู้เล่น (กล้องกลับหัวหรือไม่) ดูจากไหล่ → สะโพก (ไม่เห็นสะโพกใช้หัว → ไหล่) ต้องเห็นกลับด้านติดกัน 6 เฟรมถึงจะสลับ เป้าลากเล็กลงเหลือ 0.75 เท่า วงตามลูกบอล 1.7 เท่าของรัศมี ท่าลาก: Pi เดินลูกบอลตามเวลาที่ได้รับท่า (lead + slide จาก state) แล้วนับทุกเฟรมว่าส่วนนั้นอยู่ในวงตามไหม
- **ภาพ:** ทั้งรอบ dance Pi กลับภาพซ้าย-ขวาให้เหมือนกระจกแล้ว (ภาพสดและคลิป) หน้าเว็บจึงไม่ต้องกลับอีก ภาพสดมีแค่โครงร่าง หน้าเว็บวาดเป้า ป้าย และ HUD เอง คลิปมีเป้า ท่าที่เท่าไหร่ คะแนน และผลของแต่ละท่าวาดลงภาพ
- แคลอรีของรอบ = `calories_kcal` ใน `rlgl/game/summary` เหมือนโหมดอื่น (นับจาก IMU ข้อมือระหว่าง `DANCE`)
- ทดสอบโดยไม่มีอุปกรณ์: `python laptop/sim/simulate.py --via-backend http://127.0.0.1:8000 --mode dance --scenario mixed`

## `result` และ `reason`

| `result` | `reason` ที่ใช้ได้ |
|---|---|
| `WIN` | `touch` |
| `GAME_OVER` | `camera`, `imu`, `both`, `timeout`, `finish_during_red`, `hits` (sniper) |
| `ABORTED` (ยกเลิกรอบ แล้ว state กลับ `IDLE`) | `disconnect`, `camera_lost`, `operator` (คนคุมกดยกเลิก) |

## การส่งวิดีโอ (HTTP ไม่ใช่ MQTT)

**อัดทั้งรอบ:** Pi เขียน JPEG ทุกเฟรม (ชุดเดียวกับที่ส่งเป็นภาพสด MJPEG มีโครงร่างร่างกายวาดไว้ได้) ต่อกันลงไฟล์ในเครื่องตัวเอง ตั้งแต่เริ่มเล่นจนจบรอบ + 2 วินาที แล้วส่งไฟล์ทั้งก้อนครั้งเดียวหลังจบรอบ
laptop แปลงเป็น MP4 แล้วเก็บใน Supabase Storage **ไม่เก็บสำเนาไว้ใน laptop**

`POST http://<IP ของ laptop>:8000/clips` แบบ `multipart/form-data`

| ช่อง | ค่า |
|---|---|
| `round_id` | ตรงกับรอบใน `rlgl/game/state` |
| `video` | JPEG ต่อกันทั้งรอบ (ไฟล์ `.mjpeg` แต่ละเฟรมขึ้นต้นด้วย `FF D8`) หรือ MP4 แบบ H.264, `yuv420p` |
| `fps` | จำนวนเฟรมที่อัดได้ ÷ วินาทีที่อัดจริง (1-60, ไม่ส่ง = 15) ใช้กำหนดความยาวคลิปให้ตรงกับเวลาจริง |
| `meta` (ไม่บังคับ) | ไฟล์ JSON ของคลิปจาก Pi: `moved_at`, `ended_at`, `clip_started_at` และ `frames` (เวลา, state, motion score รายเฟรม) backend ตอนนี้ยังไม่ได้เก็บช่องนี้ |

- ถ้า backend ตั้ง `RLGL_UPLOAD_TOKEN` ต้องส่ง header `X-Upload-Token` ด้วย
- ตอบ `200` พร้อม `{"url": "..."}` **หลังเก็บขึ้น cloud สำเร็จแล้วเท่านั้น** ระหว่างนั้น laptop แปลงไฟล์และอัปโหลด อาจใช้เวลาหลายสิบวินาที ให้ตั้ง timeout อย่างน้อย 180 วินาที
- ถ้าได้ `503` (cloud หรือ internet ใช้ไม่ได้) หรือหลุดกลางทาง **ให้ Pi เก็บไฟล์ไว้และส่งใหม่ทีหลัง** ลบไฟล์บน Pi ได้เมื่อได้ `200` เท่านั้น
- `422` = ไฟล์เสียหรือค่าไม่ถูก ส่งซ้ำก็ไม่หาย (บันทึก log แล้วข้ามได้), `415` = ไม่ใช่ JPEG หรือ MP4, `413` = ใหญ่เกิน
- `video_url` ใน `rlgl/game/media` เป็นที่อยู่บน laptop (`/clips/<round_id>.mp4`) ไม่หมดอายุ เปิดแล้ว laptop จะส่งต่อไปยังลิงก์ชั่วคราวของ cloud

## ตัวอย่าง

```json
{"device_id":"gateway-01","seq":88,"ts":1795000000123,"round_id":"r012","state":"RED_LIGHT","remaining_s":41}
```

```json
{"device_id":"gateway-01","seq":90,"ts":1795000004500,"round_id":"r012","result":"GAME_OVER","reason":"camera","started_at":1794999985000,"ended_at":1795000004500,"duration_s":19.5}
```

## ภาพสดจากกล้อง (HTTP บน Pi)

`pi_client.py` เปิด HTTP ที่ port 8000 ของ Pi (ถ้า port ไม่ว่างจะเลื่อนไปตัวถัดไปและพิมพ์บอก)

| ที่อยู่ | ได้อะไร |
|---|---|
| `http://<IP ของ Pi>:8000/stream` | MJPEG ต่อเนื่อง วาดโครงร่างและจุดที่ขยับแล้ว ใช้ `<img src="...">` ได้เลย (เช่นตอน `CALIBRATE` ให้ผู้เล่นเห็นว่ากล้องเห็นตัวไหม) |
| `http://<IP ของ Pi>:8000/snapshot.jpg` | ภาพล่าสุดภาพเดียว |
| `http://<IP ของ Pi>:8000/status` | JSON: `state`, `player_seen`, `visible_joints`, `calib_frames`, `fps` |

ระหว่าง `CALIBRATE` Pi ส่ง `rlgl/gateway/vision` ที่มี `event` = `heartbeat` ทุก 0.5 วินาที พร้อม `player_seen` (1/0), `visible_joints` (เห็นกี่จุดจาก 17) และ `calib_frames`
