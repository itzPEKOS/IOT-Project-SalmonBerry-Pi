/*
 * KOKOWA Red Light Green Light — ESP32 เส้นชัย + จอยสติ๊ก (finish node)
 *
 * Board   : ESP32-S3-N16R8 (บอร์ดเดียวกับ wrist)
 * Sensors : เซนเซอร์สัมผัสโลหะ KY-036 ที่เส้นชัย   DO -> GPIO5 (AO -> GPIO4 ไม่ได้ใช้ในโค้ด)
 *           Ultrasonic (ขา SDA/SCL ใช้แบบ GPIO)  ECHO (SDA) -> GPIO6, TRIG (SCL) -> GPIO7
 *           Joystick                             แกน Y -> GPIO1 (ADC1), แกน X -> GPIO3 (ADC1), ปุ่ม SW -> GPIO16
 *           Servo กล้อง                          สายสีส้ม -> GPIO8
 *                                                เกม 1: หันตามไฟ (ไฟเขียว = หันหนี, ช่วงเตือน/ไฟแดง = หันหา)
 *                                                เกม 2: หมุนตามแกน Y ของจอย
 *
 * Publish : rlgl/gateway/distance   10 Hz ตอนเล่น, 1 Hz ตอนว่าง   {distance_cm, valid, round_id}
 *           rlgl/gateway/finish     ทุกครั้งที่แตะ (กันเด้ง 500 ms)
 *                                   {touched=1, round_id, state, elapsed_s, first, press_count}
 *           rlgl/station/button     กดปุ่มจอย 1 ครั้ง = ส่ง 1 ครั้ง {pressed=1}
 *                                   game engine: calibrate / เริ่มเล่น / เกม 1 เปลี่ยนไฟ
 *           rlgl/station/camera     มุม servo ตอนเกม 2 (retain) {pan, tilt, facing}
 *           rlgl/station/nav        เลื่อนจอย = เลื่อนเลือกปุ่มบนหน้าเว็บ {dir: up/down/left/right}
 *                                   ส่งตอนดันออกจากกลาง 1 ครั้ง ค้างไว้ส่งซ้ำ (ยกเว้นตอน SNIPER ที่แกน Y หมุน servo)
 *           rlgl/status/finish-01   online/offline (retain + LWT)
 * Subscribe: rlgl/game/state        round_id / state, จับเวลาตั้งแต่เริ่มเล่น, เปิด servo เฉพาะ SNIPER
 *
 * ตาม docs/mqtt-contract.md: JSON ชั้นเดียว, จริง/เท็จ = 1/0, มี device_id / seq / ts (epoch ms, ยังไม่ sync = null)
 *
 * ต่อสาย
 *   KY-036   + -> 3V3 (ห้ามใช้ 5V), G -> GND, D0 -> GPIO5, A0 -> GPIO4 (ไม่ใช้)
 *            หมุน potentiometer บนโมดูลจนไฟ LED บนบอร์ดติดเฉพาะตอนแตะ
 *   Ultrasonic (RCWL-1601 / HC-SR04 รุ่นที่มีป้าย SDA/SCL) ต้องอยู่ในโหมด GPIO (ค่าเริ่มต้นของโมดูล)
 *            SCL = TRIG -> GPIO7, SDA = ECHO -> GPIO6
 *            ถ้าเลี้ยง 5V: ECHO ต้องผ่านตัวแบ่งแรงดัน (1kΩ ต่ออนุกรม, 2kΩ ลง GND) ก่อนเข้า GPIO6
 *            ถ้าเลี้ยง 3.3V ได้: ต่อ VCC 3V3 แล้วต่อ ECHO ตรงได้
 *   Joystick VCC -> 3V3, GND -> GND, VRy -> GPIO1, VRx -> GPIO3, SW -> GPIO16
 *            ห้ามต่อแกนเข้า GPIO11-20 (ADC2) เพราะใช้ analogRead ไม่ได้ตอนเปิด Wi-Fi
 *   Servo    น้ำตาล/ดำ -> GND, แดง -> 5V (VBUS หรือแหล่งจ่ายแยก, GND ร่วมกับ ESP), ส้ม -> GPIO8
 *
 * Library : PubSubClient (Nick O'Leary), ESP32Servo (Kevin Harrington) — ติดตั้งจาก Library Manager
 * Arduino : Board "ESP32S3 Dev Module", USB CDC On Boot "Enabled" (ถ้าเสียบพอร์ต USB ไม่ใช่ COM)
 */

#include <WiFi.h>
#include <ESPmDNS.h>
#include <PubSubClient.h>
#include <ESP32Servo.h>
#include <time.h>
#include <sys/time.h>
#include <string.h>
#include <math.h>

// ===================== CONFIG (แก้ตรงนี้) =====================
const char* WIFI_SSID = "PAI";
const char* WIFI_PASS = "PalmPaiPle1";    // ใส่รหัสจริงตอนแฟลช แต่อย่า commit รหัสจริง (repo เป็น public)
// broker ใส่ได้หลายตัว (OR): ESP เลือกตัวที่อยู่วงเดียวกับ IP ของตัวเองก่อน ถ้าต่อไม่ได้ก็ลองตัวถัดไปวนไปเรื่อย ๆ
// ย้ายไปใช้ hotspot อื่นได้โดยไม่ต้องแก้โค้ด (ดู IP ของ Pi ด้วย: hostname -I)
// ชื่อที่ลงท้าย .local = ให้ ESP หา IP ของ Pi เองจากชื่อเครื่อง (mDNS) ใช้ตอน IP ของ Pi เปลี่ยน
const char* MQTT_HOSTS[] = {
  "192.168.137.212",        // hotspot ของ laptop (Windows)
  "172.20.10.2",            // hotspot iPhone
  "pi-6733162321.local",    // สำรอง: หาจากชื่อเครื่อง Pi
};
const int MQTT_HOST_COUNT = sizeof(MQTT_HOSTS) / sizeof(MQTT_HOSTS[0]);
const uint16_t MQTT_PORT = 1883;
const char* DEVICE_ID = "finish-01";
const char* NTP_SERVER = "pool.ntp.org";    // ถ้า hotspot ไม่มีเน็ต ts จะเป็น null (backend ใช้เวลาตอนรับแทน)

// ---- ขา (ESP32-S3) ----
const int PIN_TOUCH    = 5;    // KY-036 DO
const int PIN_TOUCH_AO = 4;    // KY-036 AO (ไม่ได้ใช้)
const int PIN_ECHO     = 6;    // ultrasonic ขา SDA = ECHO
const int PIN_TRIG     = 7;    // ultrasonic ขา SCL = TRIG
const int PIN_SERVO    = 8;    // servo สายสีส้ม
const int PIN_JOY_Y    = 15;    // joystick แกน Y: ต้องเป็นขา ADC1 (GPIO1-10) ย้ายสายจาก GPIO15 มาที่นี่
const int PIN_JOY_X    = 3;    // joystick แกน X (ADC1) ใช้เลื่อนซ้าย/ขวาบนหน้าเว็บ
const int PIN_JOY_SW   = 16;   // joystick ปุ่มกด (กด = LOW)
#ifdef RGB_BUILTIN
const int PIN_LED = RGB_BUILTIN;
#else
const int PIN_LED = 2;
#endif

const bool  TOUCH_ACTIVE_HIGH = true;   // KY-036 / TTP223 = true, ปุ่มกดลง GND = false
const uint32_t TOUCH_DEBOUNCE_MS = 500; // แตะซ้ำภายในเวลานี้ไม่นับ
const uint32_t TOUCH_RELEASE_MS  = 150; // ไม่เจอสัญญาณแตะนานเท่านี้ = ปล่อยมือแล้ว (ต้อง > 20 ms ของไฟ 50 Hz)
const uint32_t PENDING_MAX_AGE_MS = 5000; // การแตะที่ส่งไม่ทันเกินเวลานี้ทิ้ง (กันชนะผิดรอบ)

const float DIST_MIN_CM = 2.0;          // ultrasonic วัดได้ประมาณ 2-400 cm
const float DIST_MAX_CM = 400.0;

const uint32_t BUTTON_DEBOUNCE_MS = 300; // ignore repeated joystick button presses
const int  JOY_DEADZONE   = 300;         // ค่าห่างจากตรงกลางน้อยกว่านี้ = ปล่อยมือ (0-4095)
const bool JOY_INVERT     = false;       // true = ดันขึ้นแล้วหมุนกลับทาง
// เลื่อนเลือกปุ่มบนหน้าเว็บ (rlgl/station/nav): ดันแล้วทิศกลับ ให้สลับค่าข้างล่าง (ดูใน Serial Monitor: [JOY] nav ...)
const int  NAV_PUSH       = 1300;        // ดันห่างจากกลางเกินนี้ = เลื่อน 1 ช่อง (0-2048)
const int  NAV_RELEASE    = 700;         // กลับมาใกล้กลางกว่านี้ = ปล่อยแล้ว (ดันใหม่ได้)
const uint32_t NAV_REPEAT_FIRST_MS = 450; // ดันค้าง: รอเท่านี้ก่อนเลื่อนซ้ำ
const uint32_t NAV_REPEAT_MS       = 220; // แล้วเลื่อนซ้ำทุก ๆ เท่านี้
const bool NAV_INVERT_X   = false;       // true = ซ้าย/ขวากลับด้าน
const bool NAV_INVERT_Y   = false;       // true = ขึ้น/ลงกลับด้าน
const bool NAV_SWAP_XY    = false;       // true = ติดจอยหมุน 90° (ขึ้นลงกลายเป็นซ้ายขวา)
// Continuous-rotation servo command values calibrated on this unit.
// These values are pulse widths in microseconds, not positional angles.
// If the calibration numbers were angle-style values (92/100/80), convert
// them to measured pulse widths before using this pulse-based output.
const int  SERVO_STOP_US = 1500;
const int  SERVO_CW_US   = 1550;
const int  SERVO_CCW_US  = 1450;
// เกม 1: กล้องหันตามไฟ (กดปุ่ม → engine เปลี่ยน state → servo หมุนตาม state)
const float SERVO_TRAVEL_DEG = 180.0f;  // shared estimated travel range for both games
const uint32_t SERVO_TURN_MS = 1200;     // slower estimated one-way travel time; tune to the mechanism
const float SERVO_HOME_POS = 0.0f;       // estimated position at boot, facing player

#define DEBUG_SERIAL 1  // 1 = พิมพ์ระยะ/การแตะ/จอยลง Serial Monitor
// ==============================================================

// ---- timing ----
const uint32_t PING_MS          = 60;    // ยิงคลื่นทุก 60 ms (ต้องเว้นอย่างน้อย ~60 ms กันเสียงสะท้อนเก่า)
const uint32_t ECHO_TIMEOUT_US  = 30000; // ไม่มีเสียงสะท้อนใน 30 ms (~5 m) = วัดไม่ได้
const uint32_t DIST_PLAY_MS     = 100;   // ส่งระยะ 10 Hz ตอนเล่น
const uint32_t DIST_IDLE_MS     = 1000;  // 1 Hz ตอนว่าง
const int      MEDIAN_N         = 7;     // median 7 ค่าล่าสุด (~0.4 วิ) ตัดค่ากระโดดทีละค่า
// ทำให้ระยะนิ่ง: ค่าที่ส่งออก = median → ตัดค่ากระโดดไกล → ค่าเฉลี่ยแบบนุ่ม (EMA)
const uint32_t DIST_HOLD_MS     = 600;   // วัดไม่ได้บางครั้ง (เสียงสะท้อนหาย) ยังส่งค่าล่าสุดได้นานเท่านี้ ไม่กระพริบเป็น --
const float    DIST_JUMP_CM     = 60.0;  // median เปลี่ยนเกินนี้ทันที = น่าจะสะท้อนผิดที่ (ผนัง/พื้น) ยังไม่เชื่อ
const int      DIST_JUMP_CONFIRM = 4;    // ...จนกว่าจะเห็นค่าใหม่แบบนี้ติดกันกี่ครั้ง (คนเดินไปจริง)
const float    DIST_SMOOTH      = 0.35;  // 0-1: น้อย = นิ่งแต่ตามช้า, มาก = ตามไวแต่สั่น
const uint32_t SERVO_EVERY_MS   = 20;    // อัปเดต servo 50 ครั้ง/วินาที
const uint32_t CAMERA_PUB_MS    = 200;   // ส่งมุมกล้องให้หน้าเว็บไม่เกิน 5 ครั้ง/วินาที
const uint16_t MQTT_BUFFER      = 2048;  // ขนาดข้อความ MQTT สูงสุดที่รับ/ส่งได้ (state ของ JUST DANCE ~850 ไบต์)

WiFiClient   net;
PubSubClient mqtt(net);
Servo        camServo;

char TOPIC_DIST[48], TOPIC_FINISH[48], TOPIC_STATUS[48];
const char* TOPIC_STATE  = "rlgl/game/state";
const char* TOPIC_BUTTON = "rlgl/station/button";
const char* TOPIC_CAMERA = "rlgl/station/camera";
const char* TOPIC_NAV    = "rlgl/station/nav";
char MSG_ONLINE[80], MSG_OFFLINE[80];

// ---- game state (จาก rlgl/game/state) ----
char gameState[24] = "IDLE";
char roundId[72]   = "";        // ว่าง = ไม่รู้ (ส่ง null)
uint32_t roundStartMs = 0;      // millis() ตอนเริ่มเล่น (ไฟเขียวแรก หรือ SNIPER)
bool roundStarted = false;

// ---- ultrasonic (วัดด้วย interrupt ไม่ block loop) ----
volatile uint32_t echoRiseUs = 0;
volatile uint32_t echoWidthUs = 0;
volatile bool     echoReady = false;
uint32_t lastPingMs = 0, pingSentUs = 0;
bool     waitingEcho = false;
float    distBuf[MEDIAN_N];
int      distCount = 0, distIdx = 0;
bool     lastDistValid = false;
uint32_t lastGoodMs = 0;                 // เวลาที่วัดได้ล่าสุด
float    smoothCm = -1;                  // ระยะที่กรองแล้ว (-1 = ยังไม่มี)
int      jumpCount = 0;
uint32_t distSeq = 0, lastDistPubMs = 0;

// ---- touch (จับเวลาใน interrupt ให้แม่นแม้ loop ติดตอนต่อ MQTT) ----
volatile uint32_t touchEdgeMs = 0;
volatile bool     touchEdge = false;
volatile uint32_t touchLastActiveMs = 0;   // เจอสัญญาณแตะครั้งล่าสุด (KY-036 กะพริบ 50 Hz ระหว่างแตะ)
volatile bool     touchHeld = false;       // กำลังแตะค้างอยู่ → ไม่นับเป็นการแตะใหม่
uint32_t lastTouchMs = 0;
uint32_t finishSeq = 0;
int      pressCount = 0;        // จำนวนครั้งที่แตะระหว่างเล่นในรอบนี้

// แตะตอน MQTT หลุด → เก็บไว้ส่งทีหลัง (เก็บล่าสุด 4 ครั้ง, เก่าเกิน PENDING_MAX_AGE_MS ทิ้ง)
const int PENDING_MAX = 4;
char     pendingMsg[PENDING_MAX][300];
uint32_t pendingAtMs[PENDING_MAX];
int      pendingN = 0;

// ---- joystick + servo ----
bool     swPrev = HIGH;
uint32_t lastSwMs = 0, buttonSeq = 0;
int      joyCenter = 2048;      // วัดตอนเปิดเครื่อง (ปล่อยจอยไว้ตรงกลาง)
int      joyCenterX = 2048;     // แกน X ตรงกลาง (วัดตอนเปิดเครื่องเหมือนกัน)
const char* navHeld = nullptr;  // ทิศที่กำลังดันค้าง (nullptr = ปล่อยอยู่)
uint32_t navNextMs = 0, lastNavReadMs = 0, navSeq = 0;
int      servoAngle = 0, lastPubAngle = -1; // estimated pan, 0=player, SERVO_TRAVEL_DEG=away
float    servoPos = SERVO_HOME_POS;
int      servoCommand = SERVO_STOP_US;
bool     game1TurnActive = false;
int      game1Target = 0;
uint32_t lastServoMs = 0, lastCameraPubMs = 0, cameraSeq = 0;

uint32_t lastMqttTry = 0;
int mqttHostIdx = -1;      // broker ที่กำลังลอง (index ใน MQTT_HOSTS)
IPAddress mqttNetIp;       // IP ของ ESP ตอนเลือก broker ล่าสุด (เปลี่ยน = เพิ่งต่อ Wi-Fi ใหม่)

// =============================================================
//  Utilities
// =============================================================
bool timeSynced() { return time(nullptr) > 1700000000; }

// ts (epoch ms) ของเวลา millis() ที่กำหนด; ยังไม่ sync เวลา = "null"
void formatTsAt(uint32_t atMs, char* buf, size_t len) {
  if (!timeSynced()) { snprintf(buf, len, "null"); return; }
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  long long nowMs = (long long)tv.tv_sec * 1000LL + tv.tv_usec / 1000;
  long long ms = nowMs - (long long)(millis() - atMs);
  snprintf(buf, len, "%lld", ms);
}

// round_id เป็น JSON: "1795842406" หรือ null
void formatRoundId(char* buf, size_t len) {
  if (roundId[0] == '\0') snprintf(buf, len, "null");
  else snprintf(buf, len, "\"%s\"", roundId);
}

// ดึงค่าของ key จาก JSON ชั้นเดียวแบบง่าย (รองรับ "key": "str", "key":123, "key": null)
// คืน true ถ้าเจอ key; out = "" ถ้าเป็น null
bool jsonGet(const char* json, const char* key, char* out, size_t len) {
  char pat[40];
  snprintf(pat, sizeof pat, "\"%s\"", key);
  const char* p = strstr(json, pat);
  if (!p) return false;
  p += strlen(pat);
  while (*p == ' ' || *p == '\t') p++;
  if (*p != ':') return false;
  p++;
  while (*p == ' ' || *p == '\t') p++;
  size_t n = 0;
  if (*p == '"') {
    p++;
    while (*p && *p != '"' && n + 1 < len) out[n++] = *p++;
  } else if (strncmp(p, "null", 4) == 0) {
    n = 0;
  } else {
    while (*p && *p != ',' && *p != '}' && *p != ' ' && n + 1 < len) out[n++] = *p++;
  }
  out[n] = '\0';
  return true;
}

bool stateIs(const char* s) { return strcmp(gameState, s) == 0; }

// ช่วงที่ส่งระยะถี่ (10 Hz)
bool isPlaying() {
  return stateIs("CALIBRATE") || stateIs("COUNTDOWN") || stateIs("GREEN_LIGHT") ||
         stateIs("TRANSITION") || stateIs("RED_LIGHT") || stateIs("SNIPER");
}

// ช่วงที่การแตะเส้นชัยมีผล (นับ first / press_count)
bool isRunning() {
  return stateIs("GREEN_LIGHT") || stateIs("TRANSITION") || stateIs("RED_LIGHT") || stateIs("SNIPER");
}

// =============================================================
//  Interrupts
// =============================================================
void IRAM_ATTR onEcho() {
  uint32_t now = micros();
  if (digitalRead(PIN_ECHO)) {
    echoRiseUs = now;
  } else if (echoRiseUs != 0) {
    echoWidthUs = now - echoRiseUs;
    echoRiseUs = 0;
    echoReady = true;
  }
}

void IRAM_ATTR onTouch() {
  bool active = digitalRead(PIN_TOUCH) == (TOUCH_ACTIVE_HIGH ? HIGH : LOW);
  if (!active) return;
  uint32_t now = millis();
  touchLastActiveMs = now;
  if (!touchHeld) {            // เริ่มแตะใหม่ (ไม่ใช่สัญญาณกะพริบระหว่างแตะค้าง)
    touchHeld = true;
    if (!touchEdge) {
      touchEdgeMs = now;
      touchEdge = true;
    }
  }
}

// =============================================================
//  Ultrasonic
// =============================================================
void sendPing() {
  echoReady = false;
  echoRiseUs = 0;
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);
  pingSentUs = micros();
  waitingEcho = true;
}

float medianDist() {
  float tmp[MEDIAN_N];
  for (int i = 0; i < distCount; i++) tmp[i] = distBuf[i];
  for (int i = 1; i < distCount; i++) {          // insertion sort (มีแค่ 5 ค่า)
    float v = tmp[i];
    int j = i - 1;
    while (j >= 0 && tmp[j] > v) { tmp[j + 1] = tmp[j]; j--; }
    tmp[j + 1] = v;
  }
  return tmp[distCount / 2];
}

// กรองทุกครั้งที่วัดได้ (~16 ครั้ง/วิ): ค่ากระโดดไกลทันทีไม่เชื่อจนกว่าจะเห็นซ้ำ แล้วค่อย ๆ ขยับตาม (EMA)
void filterDistance(float m) {
  if (smoothCm < 0) { smoothCm = m; jumpCount = 0; return; }
  if (fabsf(m - smoothCm) > DIST_JUMP_CM) {
    if (++jumpCount < DIST_JUMP_CONFIRM) return;   // ยังไม่เชื่อ: ส่งค่าเดิมไปก่อน
    smoothCm = m;                                  // เห็นซ้ำหลายครั้ง = ย้ายจริง
    jumpCount = 0;
    return;
  }
  jumpCount = 0;
  smoothCm += DIST_SMOOTH * (m - smoothCm);
}

void handleUltrasonic(uint32_t nowMs) {
  if (waitingEcho) {
    if (echoReady) {
      waitingEcho = false;
      float cm = echoWidthUs / 58.0f;              // เสียง 343 m/s ไป-กลับ
      if (cm >= DIST_MIN_CM && cm <= DIST_MAX_CM) {
        distBuf[distIdx] = cm;
        distIdx = (distIdx + 1) % MEDIAN_N;
        if (distCount < MEDIAN_N) distCount++;
        lastDistValid = true;
        lastGoodMs = nowMs;
        filterDistance(medianDist());
      } else {
        lastDistValid = false;
      }
    } else if (micros() - pingSentUs > ECHO_TIMEOUT_US) {
      waitingEcho = false;                         // ไม่มีเสียงสะท้อน (ไกลเกิน / หันผิดทาง)
      lastDistValid = false;
    }
  }
  if (!waitingEcho && nowMs - lastPingMs >= PING_MS) {
    lastPingMs = nowMs;
    sendPing();
  }
}

void publishDistance(uint32_t nowMs) {
  uint32_t every = isPlaying() ? DIST_PLAY_MS : DIST_IDLE_MS;
  if (nowMs - lastDistPubMs < every) return;
  lastDistPubMs = nowMs;
  // วัดไม่ได้แค่บางครั้งไม่นับ: ยังใช้ค่าล่าสุดได้ภายใน DIST_HOLD_MS
  int32_t sinceGood = (int32_t)(nowMs - lastGoodMs);  // มีเครื่องหมาย: กันค่าติดลบกลายเป็นเลขใหญ่
  bool valid = distCount > 0 && smoothCm >= 0 && sinceGood <= (int32_t)DIST_HOLD_MS;
  if (!valid && distCount > 0 && sinceGood > (int32_t)DIST_HOLD_MS) {
    distCount = 0;                                 // หายไปนาน: เริ่มกรองใหม่เมื่อวัดได้อีก
    smoothCm = -1;
  }
  float cm = valid ? smoothCm : 0;

#if DEBUG_SERIAL
  static uint32_t lastDbg = 0;
  if (nowMs - lastDbg >= 500) {
    lastDbg = nowMs;
    Serial.printf("[DIST] %s  joyY=%d pan_est=%d cmd_us=%d state=%s round=%s | WiFi=%s MQTT=%s\n",
                  valid ? String(cm, 1).c_str() : "--", analogRead(PIN_JOY_Y), servoAngle,
                  servoCommand, gameState, roundId[0] ? roundId : "-",
                  WiFi.status() == WL_CONNECTED ? "OK" : "--", mqtt.connected() ? "OK" : "--");
  }
#endif
  if (!mqtt.connected()) return;
  char ts[24], rid[80], msg[256];
  formatTsAt(nowMs, ts, sizeof ts);
  formatRoundId(rid, sizeof rid);
  if (valid) {
    snprintf(msg, sizeof msg,
             "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,\"round_id\":%s,\"distance_cm\":%.1f,\"valid\":1}",
             DEVICE_ID, (unsigned long)++distSeq, ts, rid, cm);
  } else {  // วัดไม่ได้: ไม่ใส่ distance_cm (กราฟจะไม่ตกไปที่ 0)
    snprintf(msg, sizeof msg,
             "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,\"round_id\":%s,\"valid\":0}",
             DEVICE_ID, (unsigned long)++distSeq, ts, rid);
  }
  mqtt.publish(TOPIC_DIST, msg);                   // QoS 0
}

// =============================================================
//  Touch / finish
// =============================================================
void handleTouch() {
  if (touchHeld && millis() - touchLastActiveMs > TOUCH_RELEASE_MS) touchHeld = false;  // ปล่อยมือแล้ว
  if (!touchEdge) return;
  uint32_t atMs = touchEdgeMs;                     // เวลาตอนแตะจริง (จาก interrupt)
  touchEdge = false;
  if (lastTouchMs != 0 && atMs - lastTouchMs < TOUCH_DEBOUNCE_MS) return;
  lastTouchMs = atMs;
  if (isRunning()) pressCount++;                   // นับเฉพาะตอนเล่น (แตะตอนรอไม่ทำให้ first เพี้ยน)

  char ts[24], rid[80], elapsed[20], msg[300];
  formatTsAt(atMs, ts, sizeof ts);
  formatRoundId(rid, sizeof rid);
  if (roundStarted) snprintf(elapsed, sizeof elapsed, "%.3f", (atMs - roundStartMs) / 1000.0f);
  else snprintf(elapsed, sizeof elapsed, "null");
  snprintf(msg, sizeof msg,
           "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,\"round_id\":%s,\"touched\":1,"
           "\"state\":\"%s\",\"elapsed_s\":%s,\"first\":%d,\"press_count\":%d}",
           DEVICE_ID, (unsigned long)++finishSeq, ts, rid, gameState, elapsed,
           pressCount == 1 ? 1 : 0, pressCount);

  Serial.printf("[TOUCH] แตะเส้นชัย! state=%s round=%s elapsed=%s s (ครั้งที่ %d)\n",
                gameState, roundId[0] ? roundId : "-", elapsed, pressCount);
  if (mqtt.connected() && mqtt.publish(TOPIC_FINISH, msg)) return;

  // ไม่รู้รอบ (ยังไม่ได้รับ state) → ไม่เก็บ เพราะส่งทีหลังแล้ว game engine จะนับเป็นของรอบไหนก็ได้
  if (roundId[0] == '\0') {
    Serial.println("[TOUCH] MQTT ยังไม่ต่อ และยังไม่รู้รอบ ไม่เก็บการแตะนี้");
    return;
  }
  // ส่งไม่ได้ → เก็บไว้ (เต็มแล้วทิ้งอันเก่าสุด)
  if (pendingN == PENDING_MAX) {
    for (int i = 1; i < PENDING_MAX; i++) {
      strcpy(pendingMsg[i - 1], pendingMsg[i]);
      pendingAtMs[i - 1] = pendingAtMs[i];
    }
    pendingN--;
  }
  strncpy(pendingMsg[pendingN], msg, sizeof pendingMsg[0] - 1);
  pendingMsg[pendingN][sizeof pendingMsg[0] - 1] = '\0';
  pendingAtMs[pendingN] = atMs;
  pendingN++;
  Serial.println("[TOUCH] MQTT ยังไม่ต่อ เก็บไว้ส่งทีหลัง");
}

void flushPending() {
  int sent = 0, dropped = 0;
  for (int i = 0; i < pendingN; i++) {
    if (millis() - pendingAtMs[i] > PENDING_MAX_AGE_MS) { dropped++; continue; }   // เก่าเกิน ทิ้ง
    if (mqtt.publish(TOPIC_FINISH, pendingMsg[i])) sent++;
  }
  pendingN = 0;
  if (sent || dropped) Serial.printf("[TOUCH] ส่งการแตะที่ค้างไว้ %d ครั้ง, ทิ้ง %d ครั้ง (เก่าเกิน)\n", sent, dropped);
}

// =============================================================
//  Joystick button publishes the MQTT game-control event; Y controls the servo in SNIPER.
// =============================================================
void handleJoystickButton(uint32_t nowMs) {
  bool sw = digitalRead(PIN_JOY_SW);               // pressed = LOW (INPUT_PULLUP)
  if (swPrev == HIGH && sw == LOW && nowMs - lastSwMs > BUTTON_DEBOUNCE_MS) {
    lastSwMs = nowMs;
    Serial.printf("[JOY] button pressed (state=%s)\n", gameState);
    if (mqtt.connected()) {
      char ts[24], rid[80], msg[200];
      formatTsAt(nowMs, ts, sizeof ts);
      formatRoundId(rid, sizeof rid);
      snprintf(msg, sizeof msg, "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,\"round_id\":%s,\"pressed\":1}",
               DEVICE_ID, (unsigned long)++buttonSeq, ts, rid);
      mqtt.publish(TOPIC_BUTTON, msg);
    } else {
      Serial.println("[JOY] MQTT disconnected; button event not sent");
    }
  }
  swPrev = sw;
}

// =============================================================
//  เลื่อนจอย = เลื่อนเลือกปุ่มบนหน้าเว็บ (หน้าเว็บตัดสินเองว่าหน้าไหนใช้ ระหว่างเกมไม่สน)
// =============================================================
void publishNav(const char* dir, uint32_t nowMs, int dx, int dy) {
#if DEBUG_SERIAL
  Serial.printf("[JOY] nav %s (dx=%d dy=%d)\n", dir, dx, dy);
#endif
  if (!mqtt.connected()) return;
  char ts[24], msg[160];
  formatTsAt(nowMs, ts, sizeof ts);
  snprintf(msg, sizeof msg, "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,\"dir\":\"%s\"}",
           DEVICE_ID, (unsigned long)++navSeq, ts, dir);
  mqtt.publish(TOPIC_NAV, msg);
}

void handleJoystickNav(uint32_t nowMs) {
  if (stateIs("SNIPER")) { navHeld = nullptr; return; }   // SNIPER: แกน Y ใช้หมุน servo
  if (nowMs - lastNavReadMs < 20) return;
  lastNavReadMs = nowMs;
  int dx = analogRead(PIN_JOY_X) - joyCenterX;
  int dy = analogRead(PIN_JOY_Y) - joyCenter;
  if (NAV_SWAP_XY) { int t = dx; dx = dy; dy = t; }
  if (NAV_INVERT_X) dx = -dx;
  if (NAV_INVERT_Y) dy = -dy;
  int mag = max(abs(dx), abs(dy));
  if (mag < NAV_RELEASE) { navHeld = nullptr; return; }
  if (mag < NAV_PUSH) return;                       // ระหว่างกลางกับเกณฑ์: ไม่ทำอะไร (กันสั่น)
  const char* dir = abs(dx) > abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up");
  if (navHeld == nullptr || strcmp(navHeld, dir) != 0) {  // ดันใหม่ / เปลี่ยนทิศ: เลื่อนทันที
    navHeld = dir;
    navNextMs = nowMs + NAV_REPEAT_FIRST_MS;
    publishNav(dir, nowMs, dx, dy);
  } else if (nowMs >= navNextMs) {                  // ดันค้าง: เลื่อนซ้ำ
    navNextMs = nowMs + NAV_REPEAT_MS;
    publishNav(dir, nowMs, dx, dy);
  }
}

void publishCamera(uint32_t nowMs, bool force) {
  if (!mqtt.connected()) return;
  if (!force && (servoAngle == lastPubAngle || nowMs - lastCameraPubMs < CAMERA_PUB_MS)) return;
  lastCameraPubMs = nowMs;
  lastPubAngle = servoAngle;
  char ts[24], msg[200];
  formatTsAt(nowMs, ts, sizeof ts);
  // facing ตาม docs/mqtt-contract.md: away = หันหนี, turning = กำลังหัน, player = หันหาผู้เล่น
  const char* facing = servoAngle >= (int)lroundf(SERVO_TRAVEL_DEG) ? "away" : servoAngle == 0 ? "player" : "turning";
  if (stateIs("SNIPER")) facing = "player";
  snprintf(msg, sizeof msg, "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,\"pan\":%d,\"tilt\":90,\"facing\":\"%s\"}",
           DEVICE_ID, (unsigned long)++cameraSeq, ts, servoAngle, facing);
  mqtt.publish(TOPIC_CAMERA, msg, true);           // retain: หน้าเว็บที่เพิ่งเปิดเห็นมุมล่าสุด
}

// เกม 1: มุมที่กล้องควรหันตาม state (หมุนตาม state ไม่ใช่ตามปุ่ม: กดจาก joystick, เว็บ หรือ engine ก็หันเหมือนกัน)
int targetAngleForState() {
  if (stateIs("GREEN_LIGHT")) return (int)lroundf(SERVO_TRAVEL_DEG); // ไฟเขียว: หันหนี
  return 0; // ช่วงเตือน, ไฟแดง, calibrate, รอ: หันหาผู้เล่น
}

// กล้องไม่หมุนเองเลย (ทั้ง calibrate, นับถอยหลัง และตอนเล่นเกม 1) หมุนได้เฉพาะตอน SNIPER ด้วยจอย
// อยากให้เกม 1 หันหนีตอนไฟเขียวอีก: เปลี่ยนเป็น return stateIs("GREEN_LIGHT") || stateIs("TRANSITION") || stateIs("RED_LIGHT");
bool isRlglServoState() {
  return false;
}

void handleServo(uint32_t nowMs) {
  if (nowMs - lastServoMs < SERVO_EVERY_MS) return;
  lastServoMs = nowMs;
  if (isRlglServoState()) {                         // RLGL: move only in active game states received by MQTT
    int target = targetAngleForState();
    if (target != game1Target || !game1TurnActive) {
      game1Target = target;
      game1TurnActive = true;
    }
    float remaining = target - servoPos;
    if (fabsf(remaining) < 0.5f) {
      servoPos = target;
      servoAngle = target;
      if (servoCommand != SERVO_STOP_US) {
        servoCommand = SERVO_STOP_US;
        camServo.writeMicroseconds(SERVO_STOP_US);
      }
      game1TurnActive = false;
      publishCamera(nowMs, true);
    } else {
      int command = remaining > 0 ? SERVO_CW_US : SERVO_CCW_US;
      if (servoCommand != command) {
        servoCommand = command;
        camServo.writeMicroseconds(command);
      }
      float step = SERVO_TRAVEL_DEG * SERVO_EVERY_MS / SERVO_TURN_MS;
      servoPos += remaining > 0 ? fminf(remaining, step) : fmaxf(remaining, -step);
      servoAngle = constrain((int)lroundf(servoPos), 0, (int)lroundf(SERVO_TRAVEL_DEG));
      publishCamera(nowMs, false);
    }
    return;
  }
  if (!stateIs("SNIPER")) {                        // IDLE / results: keep the continuous servo stopped
    game1TurnActive = false;
    if (servoCommand != SERVO_STOP_US) {
      servoCommand = SERVO_STOP_US;
      camServo.writeMicroseconds(SERVO_STOP_US);
    }
    return;
  }
  int d = analogRead(PIN_JOY_Y) - joyCenter;       // 0-4095
  if (JOY_INVERT) d = -d;
  int command = abs(d) < JOY_DEADZONE ? SERVO_STOP_US : (d > 0 ? SERVO_CW_US : SERVO_CCW_US);
  if (command != servoCommand) {
    servoCommand = command;
    camServo.writeMicroseconds(command);
  }
  if (command != SERVO_STOP_US) {
    float step = SERVO_TRAVEL_DEG * SERVO_EVERY_MS / SERVO_TURN_MS;
    // SNIPER rotation is not limited; clamp only the estimated pan telemetry.
    servoPos = constrain(servoPos + (command == SERVO_CW_US ? step : -step), 0.0f, SERVO_TRAVEL_DEG);
    servoAngle = (int)lroundf(servoPos);
  }
  publishCamera(nowMs, false);
}

// =============================================================
//  MQTT: รับ state ของเกม
// =============================================================
void onMqttMessage(char* topic, byte* payload, unsigned int len) {
  if (strcmp(topic, TOPIC_STATE) != 0) return;
  static char json[MQTT_BUFFER];                   // static: ไม่กิน stack ของ loop
  unsigned int n = len < sizeof json - 1 ? len : sizeof json - 1;
  memcpy(json, payload, n);
  json[n] = '\0';

  char st[24], rid[72];
  if (!jsonGet(json, "state", st, sizeof st) || st[0] == '\0') return;
  bool hasRid = jsonGet(json, "round_id", rid, sizeof rid);
  if (!hasRid) rid[0] = '\0';

  bool newRound = strcmp(rid, roundId) != 0;
  if (newRound) {                                  // รอบใหม่ → รีเซ็ตการจับเวลาและนับการแตะ
    strncpy(roundId, rid, sizeof roundId - 1);
    roundId[sizeof roundId - 1] = '\0';
    roundStarted = false;
    pressCount = 0;
  }
  if (strcmp(st, "IDLE") == 0) {
    roundStarted = false;
    pressCount = 0;
  }
  // เริ่มจับเวลาตอนเริ่มเล่นจริง: ไฟเขียวแรก (เกม 1) หรือ SNIPER (เกม 2)
  if ((strcmp(st, "GREEN_LIGHT") == 0 || strcmp(st, "SNIPER") == 0) && !roundStarted) {
    roundStartMs = millis();
    roundStarted = true;
  }
  if (strcmp(st, gameState) != 0 || newRound) {
    Serial.printf("[GAME] state %s -> %s  round=%s\n", gameState, st, roundId[0] ? roundId : "-");
  }
  bool enteringSniper = strcmp(st, "SNIPER") == 0 && strcmp(gameState, "SNIPER") != 0;
  strncpy(gameState, st, sizeof gameState - 1);
  gameState[sizeof gameState - 1] = '\0';
  if (enteringSniper) publishCamera(millis(), true);   // บอกหน้าเว็บมุมเริ่มต้น
}

// =============================================================
//  Wi-Fi / MQTT
// =============================================================
// เลือก broker ที่จะลองรอบนี้: เพิ่งได้ IP ใหม่ → เริ่มที่ตัวที่อยู่วงเดียวกัน (3 ส่วนแรกของ IP ตรงกัน) ไม่งั้นเลื่อนไปตัวถัดไป
int nextMqttHost() {
  IPAddress me = WiFi.localIP();
  if ((uint32_t)me != (uint32_t)mqttNetIp) {
    mqttNetIp = me;
    for (int i = 0; i < MQTT_HOST_COUNT; i++) {
      IPAddress ip;
      if (ip.fromString(MQTT_HOSTS[i]) && ip[0] == me[0] && ip[1] == me[1] && ip[2] == me[2]) return mqttHostIdx = i;
    }
  }
  mqttHostIdx = (mqttHostIdx + 1) % MQTT_HOST_COUNT;
  return mqttHostIdx;
}

// แปลง broker เป็น IP: ตัวเลข IP ใช้ได้เลย, ชื่อ .local หาผ่าน mDNS, ชื่ออื่นใช้ DNS คืน false ถ้าหาไม่เจอ
bool resolveMqttHost(const char* host, IPAddress& out) {
  if (out.fromString(host)) return true;
  String name(host);
  if (!name.endsWith(".local")) return WiFi.hostByName(host, out) == 1;
  static bool mdnsStarted = false;
  if (!mdnsStarted) mdnsStarted = MDNS.begin(DEVICE_ID);
  name.remove(name.length() - 6);  // ตัด ".local"
  out = MDNS.queryHost(name, 1500);
  return (uint32_t)out != 0;
}

bool mqttConnect() {
  const char* host = MQTT_HOSTS[nextMqttHost()];
  IPAddress ip;
  if (!resolveMqttHost(host, ip)) {
    Serial.printf("[MQTT] หา %s ไม่เจอ ลองตัวถัดไป\n", host);
    return false;
  }
  mqtt.setServer(ip, MQTT_PORT);
  Serial.printf("[MQTT] connecting to %s (%s:%u) ... ", host, ip.toString().c_str(), MQTT_PORT);
  bool ok = mqtt.connect(DEVICE_ID, nullptr, nullptr, TOPIC_STATUS, 1, true, MSG_OFFLINE);
  if (ok) {
    mqtt.publish(TOPIC_STATUS, MSG_ONLINE, true);
    // QoS 0: ไม่ต้องตอบรับ ถ้าข้อความไหนรับไม่ได้ broker ก็ยังส่งข้อความถัดไปให้
    // (QoS 1 + ข้อความใหญ่เกิน buffer = ESP ไม่ตอบรับ ครบ 20 ข้อความ broker หยุดส่ง state ให้ตัวนี้เลย)
    // retain → ได้ state ปัจจุบันทันทีตอนต่อ และ engine ส่ง state ซ้ำทุกวินาทีระหว่างเล่น
    mqtt.subscribe(TOPIC_STATE, 0);
    Serial.println("OK");
    flushPending();
  } else {
    Serial.printf("fail (state %d)\n", mqtt.state());
  }
  return ok;
}

void handleNetwork() {
  if (WiFi.status() != WL_CONNECTED) return;     // Wi-Fi จะ auto-reconnect เอง
  if (mqtt.connected()) { mqtt.loop(); return; }
  if (millis() - lastMqttTry > 2000) {           // ลองต่อใหม่ทุก 2 วินาที
    lastMqttTry = millis();
    mqttConnect();
  }
}

void updateLed() {
  if (millis() - lastTouchMs < 300 && lastTouchMs != 0) digitalWrite(PIN_LED, LOW);  // ดับวูบ = เพิ่งแตะ
  else if (mqtt.connected()) digitalWrite(PIN_LED, HIGH);                          // ติดค้าง = ต่อ broker แล้ว
  else digitalWrite(PIN_LED, (millis() / 250) % 2);                                // กะพริบ = ยังไม่ต่อ
}

// =============================================================
void setup() {
  Serial.begin(115200);
  delay(1000); // allow the USB CDC serial monitor to attach
  Serial.println("\n[BOOT] ESP32 finish node sketch started");
  Serial.flush();
  pinMode(PIN_LED, OUTPUT);

  snprintf(TOPIC_DIST,   sizeof TOPIC_DIST,   "rlgl/gateway/distance");
  snprintf(TOPIC_FINISH, sizeof TOPIC_FINISH, "rlgl/gateway/finish");
  snprintf(TOPIC_STATUS, sizeof TOPIC_STATUS, "rlgl/status/%s", DEVICE_ID);
  snprintf(MSG_ONLINE,  sizeof MSG_ONLINE,  "{\"device_id\":\"%s\",\"status\":\"online\"}",  DEVICE_ID);
  snprintf(MSG_OFFLINE, sizeof MSG_OFFLINE, "{\"device_id\":\"%s\",\"status\":\"offline\"}", DEVICE_ID);

  // Sensors
  pinMode(PIN_TRIG, OUTPUT);
  digitalWrite(PIN_TRIG, LOW);
  pinMode(PIN_ECHO, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_ECHO), onEcho, CHANGE);
  pinMode(PIN_TOUCH, TOUCH_ACTIVE_HIGH ? INPUT_PULLDOWN : INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(PIN_TOUCH), onTouch, CHANGE);

  // Joystick button and Y axis setup; leave joystick centered during startup.
  pinMode(PIN_JOY_SW, INPUT_PULLUP);
  analogReadResolution(12);
  long sum = 0, sumX = 0;
  for (int i = 0; i < 32; i++) { sum += analogRead(PIN_JOY_Y); sumX += analogRead(PIN_JOY_X); delay(2); }
  joyCenter = sum / 32;
  joyCenterX = sumX / 32;
  Serial.printf("[JOY] center Y = %d, X = %d\n", joyCenter, joyCenterX);

  // Servo
  ESP32PWM::allocateTimer(0);
  camServo.setPeriodHertz(50);
  camServo.attach(PIN_SERVO, 1000, 2000);
  camServo.writeMicroseconds(SERVO_STOP_US);
  servoCommand = SERVO_STOP_US;

  // Wi-Fi
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);                          // ปิด power save -> latency ต่ำลง
  WiFi.setAutoReconnect(true);

  // บอกเหตุผลเมื่อต่อ Wi-Fi ไม่ได้ (15/202 = รหัสผิด, 201 = หา SSID ไม่เจอ, 203/205 = hotspot ไม่รับเพิ่ม)
  WiFi.onEvent([](WiFiEvent_t e, WiFiEventInfo_t info) {
    Serial.printf("[WiFi] หลุด/ต่อไม่ได้ reason=%d\n", info.wifi_sta_disconnected.reason);
  }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);

  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("[WiFi] connecting");
  Serial.flush();
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) {
    delay(250);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print(" OK, IP = ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.printf(" not yet, status=%d (จะลองต่อเองเรื่อย ๆ)\n", (int)WiFi.status());
  }

  configTime(0, 0, NTP_SERVER);                  // ts เป็น epoch UTC ms

  // broker ตั้งตอนต่อใน mqttConnect() (ลองทีละตัวใน MQTT_HOSTS)
  mqtt.setCallback(onMqttMessage);
  mqtt.setKeepAlive(5);                          // หลุดแล้ว broker รู้ภายใน ~7 วินาที
  mqtt.setSocketTimeout(2);
  mqtt.setBufferSize(MQTT_BUFFER);               // state ของ JUST DANCE ยาวได้ ~850 ไบต์
  Serial.println("[BOOT] setup complete; waiting for MQTT game state");
  Serial.flush();
}

void loop() {
  uint32_t nowMs = millis();
  handleUltrasonic(nowMs);   // ไม่ block: ยิงคลื่นแล้วรอผลจาก interrupt
  handleTouch();             // เวลาแตะถูกจดใน interrupt แล้ว
  handleJoystickButton(nowMs);
  handleJoystickNav(nowMs);
  handleServo(nowMs);
  publishDistance(nowMs);
  handleNetwork();
  updateLed();
}
