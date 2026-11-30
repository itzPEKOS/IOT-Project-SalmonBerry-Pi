/*
 * KOKOWA Red Light Green Light — ESP32 #1 (wrist node, ติดตัวผู้เล่น)
 *
 * Board   : ESP32-S3-N16R8
 * Sensors : MPU-6050 (I2C: SDA GPIO8, SCL GPIO9)
 *           Heart rate optical (KY-039 / HW-502, analog S -> GPIO4)
 * Publish : rlgl/wrist/imu        20 Hz  {acc_rms, acc_peak, gyro_rms}
 *           rlgl/wrist/heartrate   1 Hz  {raw, signal, amp, bpm, valid,
 *                                         motion, q, bpm_est}
 *           rlgl/status/wrist-01   online/offline (retain + LWT)
 *
 * Library : PubSubClient (by Nick O'Leary) — ติดตั้งจาก Library Manager
 * Arduino : Board "ESP32S3 Dev Module", Flash Size 16MB, PSRAM "OPI PSRAM",
 *           USB CDC On Boot "Enabled" (ถ้าเสียบพอร์ต USB ไม่ใช่ COM)
 */

#include <ESPmDNS.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <Wire.h>
#include <math.h>
#include <sys/time.h>
#include <time.h>

// ===================== CONFIG (แก้ตรงนี้) =====================
const char *WIFI_SSID = "PAI";
const char *WIFI_PASS = "YOUR_PASSWORD";
// broker ใส่ได้หลายตัว (OR): ESP เลือกตัวที่อยู่วงเดียวกับ IP ของตัวเองก่อน
// ถ้าต่อไม่ได้ก็ลองตัวถัดไปวนไปเรื่อย ๆ ย้ายไปใช้ hotspot อื่นได้โดยไม่ต้องแก้โค้ด (ดู IP ของ Pi
// ด้วย: hostname -I) ชื่อที่ลงท้าย .local = ให้ ESP หา IP ของ Pi เองจากชื่อเครื่อง (mDNS)
// ใช้ตอน IP ของ Pi เปลี่ยน
const char *MQTT_HOSTS[] = {
    "192.168.137.212",     // hotspot ของ laptop (Windows)
    "172.20.10.2",         // hotspot iPhone
    "pi-6733162321.local", // สำรอง: หาจากชื่อเครื่อง Pi
};
const int MQTT_HOST_COUNT = sizeof(MQTT_HOSTS) / sizeof(MQTT_HOSTS[0]);
const uint16_t MQTT_PORT = 1883;
const char *DEVICE_ID = "wrist-01";
const char *NTP_SERVER = "pool.ntp.org"; // ถ้า hotspot ไม่มีเน็ต ใส่ IP ของ Pi แทนได้
                                         // (ถ้า Pi เปิด NTP server)

// ---- ขาสำหรับ ESP32-S3-N16R8 ----
const int PIN_SDA = 8; // I2C SDA -> MPU-6050 SDA
const int PIN_SCL = 9; // I2C SCL -> MPU-6050 SCL
const int PIN_HR =
    4; // ADC1_CH3 (บน S3 ต้องใช้ ADC1 = GPIO1-10 เพราะ ADC2 ใช้ไม่ได้ตอนเปิด Wi-Fi)
#ifdef RGB_BUILTIN
const int PIN_LED =
    RGB_BUILTIN; // RGB LED บนบอร์ด (GPIO48) — digitalWrite จะติดเป็นสีขาว
#else
const int PIN_LED = 2;
#endif

const bool HR_INVERT = false; // ถ้า BPM เพี้ยน/จับจังหวะผิด ลองสลับเป็น true
const float HR_MIN_AMP = 2.0; // (ADC counts, RMS) สัญญาณนิ่งกว่านี้ = ไม่มีนิ้ว/สายหลุด
const float HR_MIN_QUALITY =
    0.55; // 0-1 ความเป็นจังหวะซ้ำ ต่ำกว่านี้ไม่บอก BPM (สูง = เข้มงวดขึ้น)
const float HR_PEAK_RATIO = 0.85; // เลือกคาบสั้นสุดที่คะแนนถึงสัดส่วนนี้ของคะแนนสูงสุด
const int HR_OVERSAMPLE = 16;     // อ่าน ADC กี่ครั้งแล้วเฉลี่ยเป็น 1 sample (ลด noise)
const int HR_FINGER_RAW = 1000;  // raw ต่ำกว่านี้ = ไม่มีนิ้ว (บอร์ดนี้: ไม่มีนิ้ว ~300, วางนิ้ว 2600-4095)
const int HR_OFF_SAMPLES = 50;   // ต่ำกว่าเกณฑ์ติดกัน 0.5 วิ ถึงถือว่ายกนิ้วออก
const int HR_WINDOW = 800; // หาจังหวะจาก 8 วินาทีล่าสุด (100 Hz)
const int HR_MIN_SAMPLES = 600; // ต้องมีอย่างน้อย 6 วินาทีก่อนเริ่มคิด
const int HR_LAG_MIN = 33;      // คาบสั้นสุด 0.33 วิ (~180 BPM)
const float HR_CLIP =
    1.6; // สูงเกินกี่เท่าของยอดปกติ = สัญญาณกระโดด (นิ้วขยับ / แรงกดเปลี่ยน) ไม่ใช้ช่วงนั้น
const uint32_t HR_HOLD_MS =
    5000;                   // สัญญาณสะดุดชั่วครู่: ส่ง BPM ที่ยืนยันแล้วค่าล่าสุดต่อได้นานเท่านี้
const int HR_LAG_MAX = 150; // คาบยาวสุด 1.5 วิ (40 BPM)
const float MOTION_ACC_RMS =
    0.05; // (g) ข้อมือขยับเกินนี้ -> ติดธง motion (BPM ไม่น่าเชื่อ)

#define PLOT_HR 0 // 1 = พิมพ์สัญญาณชีพจรออก Serial Plotter ไว้จูน (ปิดตอนใช้งานจริง)
#define DEBUG_SERIAL                                                           \
    1 // 1 = พิมพ์ค่า sensor ลง Serial Monitor (IMU 2 ครั้ง/วิ, HR 1 ครั้ง/วิ) แม้ยังไม่ต่อ
      // MQTT
// ==============================================================

// 1 = ตอนวางนิ้ว ส่งค่า raw ทุก sample (100 Hz) ไปที่ rlgl/wrist/ppg ใช้บันทึกคลื่นจริงมาจูน จูนเสร็จตั้งเป็น 0
#define HR_SEND_WAVE 1

// ---- timing ----
const uint32_t SAMPLE_US = 10000;    // 100 Hz sampling (ทั้ง IMU และ HR)
const int IMU_WINDOW = 5;            // 5 samples = 50 ms -> publish 20 Hz
const uint32_t HR_PUBLISH_MS = 1000; // 1 Hz

// ---- MPU-6050 ----
const uint8_t MPU_ADDR = 0x68;
const float ACC_LSB = 8192.0f; // ±4 g
const float GYR_LSB = 65.5f;   // ±500 °/s

WiFiClient net;
PubSubClient mqtt(net);

char TOPIC_IMU[48], TOPIC_HR[48], TOPIC_STATUS[48];
char MSG_ONLINE[80], MSG_OFFLINE[80];

// calibration (ทำตอนเปิดเครื่อง ต้องวางนิ่ง ~2 วินาที)
float gyroBiasX = 0, gyroBiasY = 0, gyroBiasZ = 0;
float gravityMag = 1.0f;

// IMU window
float winAccSq = 0, winAccPeak = 0, winGyrSq = 0;
int winN = 0;
uint32_t imuSeq = 0;
int imuFailCount = 0;
uint32_t lastMotionMs = 0;

// heart rate
float hrBaseline = 0, hrSignal = 0;
float hrAmp = 0, hrQuality = 0; // RMS ของคลื่น และคะแนนความเป็นจังหวะซ้ำ 0-1
int hrRaw = 0;
int hrOff = 0; // จำนวน sample ติดกันที่ต่ำกว่า HR_FINGER_RAW
float hrBuf[HR_WINDOW]; // คลื่นที่กรองแล้ว (วนเขียนทับ)
int hrHead = 0, hrCount = 0, hrSinceCalc = 0;
int hrStable = 0; // ได้ค่าใกล้เคียงกันติดกันกี่รอบ
float hrLast = 0;
float hrEst = 0;     // ค่าประมาณล่าสุด (ยังไม่ยืนยัน) 0 = ไม่มี
float hrHeldBpm = 0; // BPM ที่ยืนยันแล้วค่าล่าสุด และเวลาที่ได้มา
uint32_t hrHeldAt = 0;
float bpm = 0;
uint32_t hrSeq = 0;

uint32_t nextSampleUs = 0;
uint32_t lastHrPubMs = 0;
uint32_t lastMqttTry = 0;
int mqttHostIdx = -1; // broker ที่กำลังลอง (index ใน MQTT_HOSTS)
IPAddress mqttNetIp; // IP ของ ESP ตอนเลือก broker ล่าสุด (เปลี่ยน = เพิ่งต่อ Wi-Fi ใหม่)

// =============================================================
//  Utilities
// =============================================================
bool timeSynced() { return time(nullptr) > 1700000000; }

// เขียน ts (epoch ms) ลง buf; ถ้ายังไม่ sync เวลา ใส่ null ให้ Pi ประทับเวลาตอนรับแทน
void formatTs(char *buf, size_t len) {
    if (!timeSynced()) {
        snprintf(buf, len, "null");
        return;
    }
    struct timeval tv;
    gettimeofday(&tv, nullptr);
    long long ms = (long long)tv.tv_sec * 1000LL + tv.tv_usec / 1000;
    snprintf(buf, len, "%lld", ms);
}

// =============================================================
//  MPU-6050 (อ่าน register ตรง ไม่ต้องลง library เพิ่ม)
// =============================================================
bool mpuWrite(uint8_t reg, uint8_t val) {
    Wire.beginTransmission(MPU_ADDR);
    Wire.write(reg);
    Wire.write(val);
    return Wire.endTransmission() == 0;
}

bool mpuInit() {
    Wire.beginTransmission(MPU_ADDR);
    Wire.write(0x75); // WHO_AM_I
    if (Wire.endTransmission(false) != 0)
        return false;
    Wire.requestFrom(MPU_ADDR, (uint8_t)1);
    if (Wire.available()) {
        uint8_t who = Wire.read();
        Serial.printf("[MPU] WHO_AM_I = 0x%02X\n",
                      who); // ของแท้ 0x68, บอร์ด clone อาจได้ 0x70/0x72 ก็ใช้ได้
    }
    bool ok = true;
    ok &= mpuWrite(0x6B, 0x01); // PWR_MGMT_1: ปลุก + ใช้ clock จาก gyro X
    delay(50);
    ok &= mpuWrite(0x1A, 0x03); // CONFIG: DLPF ~44 Hz (ตัด noise สั่น)
    ok &= mpuWrite(0x19, 0x09); // SMPLRT_DIV: 1 kHz / (1+9) = 100 Hz
    ok &= mpuWrite(0x1B, 0x08); // GYRO_CONFIG: ±500 °/s
    ok &= mpuWrite(0x1C, 0x08); // ACCEL_CONFIG: ±4 g
    return ok;
}

bool mpuRead(float &ax, float &ay, float &az, float &gx, float &gy, float &gz) {
    Wire.beginTransmission(MPU_ADDR);
    Wire.write(0x3B); // ACCEL_XOUT_H
    if (Wire.endTransmission(false) != 0)
        return false;
    if (Wire.requestFrom(MPU_ADDR, (uint8_t)14) != 14)
        return false;
    int16_t v[7];
    for (int i = 0; i < 7; i++) {
        uint8_t hi = Wire.read();
        uint8_t lo = Wire.read();
        v[i] = (int16_t)((hi << 8) | lo);
    }
    ax = v[0] / ACC_LSB;
    ay = v[1] / ACC_LSB;
    az = v[2] / ACC_LSB;
    // v[3] = temperature (ไม่ใช้)
    gx = v[4] / GYR_LSB;
    gy = v[5] / GYR_LSB;
    gz = v[6] / GYR_LSB;
    return true;
}

// วางนิ่ง ~2 วินาที: หา gyro bias และขนาดแรงโน้มถ่วงจริงของเซนเซอร์ตัวนี้
void mpuCalibrate() {
    Serial.println("[MPU] Calibrating... อย่าขยับ 2 วินาที");
    const int N = 200;
    double sgx = 0, sgy = 0, sgz = 0, sg = 0;
    int got = 0;
    for (int i = 0; i < N; i++) {
        float ax, ay, az, gx, gy, gz;
        if (mpuRead(ax, ay, az, gx, gy, gz)) {
            sgx += gx;
            sgy += gy;
            sgz += gz;
            sg += sqrtf(ax * ax + ay * ay + az * az);
            got++;
        }
        digitalWrite(PIN_LED, (i / 10) % 2); // กะพริบระหว่าง calibrate
        delay(10);
    }
    if (got > N / 2) {
        gyroBiasX = sgx / got;
        gyroBiasY = sgy / got;
        gyroBiasZ = sgz / got;
        gravityMag = sg / got;
    }
    Serial.printf("[MPU] bias gx=%.2f gy=%.2f gz=%.2f  |g|=%.3f\n", gyroBiasX,
                  gyroBiasY, gyroBiasZ, gravityMag);
}

void sampleImu(uint32_t nowMs) {
    float ax, ay, az, gx, gy, gz;
    if (!mpuRead(ax, ay, az, gx, gy, gz)) {
        if (++imuFailCount >= 20) { // อ่านพลาดติดกัน 0.2 s -> init ใหม่
            Serial.println("[MPU] read failed, re-init");
            mpuInit();
            imuFailCount = 0;
        }
        return;
    }
    imuFailCount = 0;

    // ความเร่งที่ไม่ใช่แรงโน้มถ่วง (หน่วย g): |a| - |g|
    float accDyn = fabsf(sqrtf(ax * ax + ay * ay + az * az) - gravityMag);
    // ความเร็วเชิงมุม (°/s) หลังหัก bias
    gx -= gyroBiasX;
    gy -= gyroBiasY;
    gz -= gyroBiasZ;
    float gyrMag2 = gx * gx + gy * gy + gz * gz;

    winAccSq += accDyn * accDyn;
    if (accDyn > winAccPeak)
        winAccPeak = accDyn;
    winGyrSq += gyrMag2;
    winN++;

    if (winN >= IMU_WINDOW) {
        float accRms = sqrtf(winAccSq / winN);
        float gyrRms = sqrtf(winGyrSq / winN);
        if (accRms > MOTION_ACC_RMS)
            lastMotionMs = nowMs;

#if DEBUG_SERIAL && !PLOT_HR
        static int dbgCount = 0;
        if (++dbgCount >= 10) { // ทุก 10 window = 0.5 s
            dbgCount = 0;
            Serial.printf(
                "[IMU] acc_rms=%.3f g  acc_peak=%.3f g  gyro_rms=%.1f dps\n",
                accRms, winAccPeak, gyrRms);
        }
#endif

        if (mqtt.connected()) {
            char ts[24], msg[200];
            formatTs(ts, sizeof ts);
            snprintf(msg, sizeof msg,
                     "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,"
                     "\"acc_rms\":%.4f,\"acc_peak\":%.4f,\"gyro_rms\":%.2f}",
                     DEVICE_ID, (unsigned long)++imuSeq, ts, accRms, winAccPeak,
                     gyrRms);
            mqtt.publish(TOPIC_IMU, msg); // QoS 0
        }
        winAccSq = winAccPeak = winGyrSq = 0;
        winN = 0;
    }
}

// =============================================================
//  Heart rate (KY-039 / HW-502): กรองสัญญาณ + หาจังหวะ
//  ไม่นับยอดคลื่นทีละลูก (noise และลูกคลื่นที่สองจะถูกนับเป็นจังหวะ) แต่ใช้ autocorrelation:
//  เลื่อนคลื่น 8 วินาทีไปทีละคาบ แล้วดูว่าคาบไหนคลื่นซ้อนทับตัวเองได้ดีที่สุด
//  noise ไม่ซ้ำตัวเอง คะแนนจึงต่ำและไม่บอก BPM
// =============================================================
void hrReset() {
    hrHead = hrCount = hrSinceCalc = hrStable = 0;
    hrAmp = hrQuality = hrLast = bpm = 0;
    hrEst = hrHeldBpm = 0;
}

void hrNoBeat() {
    hrStable = 0;
    hrLast = bpm = 0;
}

void hrEstimate() {
    static float y[HR_WINDOW];
    static float sum[HR_WINDOW + 1];
    static float score[HR_LAG_MAX + 2];
    const int n = hrCount;

    // เรียงจากเก่าไปใหม่ แล้วลบค่าเฉลี่ยรอบข้าง (~1.2 วิ) กำจัด baseline ที่ไหลช้า ๆ
    int start = (hrHead - n + HR_WINDOW) % HR_WINDOW;
    static float x[HR_WINDOW];
    for (int i = 0; i < n; i++)
        x[i] = hrBuf[(start + i) % HR_WINDOW];

    // ตัดยอดผิดปกติ: แบ่งเป็นช่วงละ 1 วินาที (มีชีพจรอย่างน้อย 1 ครั้ง)
    // ใช้ค่ากลางของยอดแต่ละช่วงเป็นยอดปกติ ช่วงที่นิ้วขยับมีเป็นส่วนน้อย จึงไม่ดึงค่ากลาง
    // และจะไม่กลบจังหวะของช่วงอื่น
    float peaks[HR_WINDOW / 100];
    const int blocks = n / 100;
    for (int k = 0; k < blocks; k++) {
        float top = 0;
        for (int i = n - (k + 1) * 100; i < n - k * 100; i++)
            if (fabsf(x[i]) > top)
                top = fabsf(x[i]);
        int j = k; // เรียงจากน้อยไปมาก
        while (j > 0 && peaks[j - 1] > top) {
            peaks[j] = peaks[j - 1];
            j--;
        }
        peaks[j] = top;
    }
    const float limit = HR_CLIP * peaks[(blocks - 1) / 2];
    // ไม่ใช้ช่วงที่กระโดด รวม 0.1 วิ ก่อนหน้า และ 1 วิ หลังจากนั้น (ตัวกรองยังไม่กลับเข้าที่)
    static bool good[HR_WINDOW];
    for (int i = 0; i < n; i++)
        good[i] = true;
    int badUntil = -1;
    for (int i = 0; i < n; i++) {
        if (fabsf(x[i]) > limit) {
            for (int j = i - 10 < 0 ? 0 : i - 10; j < i; j++)
                good[j] = false;
            badUntil = i + 100;
        }
        if (i <= badUntil)
            good[i] = false;
    }

    static int count[HR_WINDOW + 1];
    sum[0] = 0;
    count[0] = 0;
    for (int i = 0; i < n; i++) {
        sum[i + 1] = sum[i] + (good[i] ? x[i] : 0);
        count[i + 1] = count[i] + (good[i] ? 1 : 0);
    }
    const int HALF = 60;
    float energy = 0, recent = 0;
    int recentCount = 0;
    for (int i = 0; i < n; i++) {
        y[i] = 0; // ช่วงที่ไม่ใช้เป็น 0
        if (!good[i])
            continue;
        int a = i - HALF < 0 ? 0 : i - HALF;
        int b = i + HALF + 1 > n ? n : i + HALF + 1;
        y[i] = x[i] - (sum[b] - sum[a]) / (count[b] - count[a]);
        energy += y[i] * y[i];
        if (i >= n - 200) {
            recent += y[i] * y[i];
            recentCount++;
        }
    }
    if (count[n] < n / 2) { // กระโดดเกินครึ่งของข้อมูล เชื่อไม่ได้
        hrQuality = hrEst = 0;
        hrNoBeat();
        return;
    }
    hrAmp = sqrtf(energy / count[n]);
    // ถ้า 2 วินาทีล่าสุดแทบไม่มีข้อมูลที่ใช้ได้ ยังตัดสินไม่ได้ว่านิ้วหลุด
    float recentAmp = recentCount >= 50 ? sqrtf(recent / recentCount) : hrAmp;
    // สัญญาณนิ่งเกินไป หรือ 2 วินาทีล่าสุดเบาลงมาก (เพิ่งเอานิ้วออก)
    if (hrAmp < HR_MIN_AMP || recentAmp < 0.35f * hrAmp) {
        hrQuality = hrEst = 0;
        hrNoBeat();
        return;
    }

    for (int lag = HR_LAG_MIN - 1; lag <= HR_LAG_MAX + 1; lag++) {
        float ab = 0, aa = 0, bb = 0;
        for (int i = lag; i < n; i++) {
            if (!good[i] || !good[i - lag])
                continue;
            float p = y[i], q = y[i - lag];
            ab += p * q;
            aa += p * p;
            bb += q * q;
        }
        score[lag] = (aa > 0 && bb > 0) ? ab / sqrtf(aa * bb) : 0;
    }

    float best = 0;
    for (int lag = HR_LAG_MIN; lag <= HR_LAG_MAX; lag++)
        if (score[lag] >= score[lag - 1] && score[lag] > score[lag + 1] &&
            score[lag] > best)
            best = score[lag];
    hrQuality = best;
    if (best <= 0) {
        hrEst = 0;
        hrNoBeat();
        return;
    }
    // คาบสั้นสุดที่คะแนนใกล้ค่าสูงสุด (กันได้คาบ 2 เท่าของจริง)
    int pick = 0;
    for (int lag = HR_LAG_MIN; lag <= HR_LAG_MAX && pick == 0; lag++)
        if (score[lag] >= score[lag - 1] && score[lag] > score[lag + 1] &&
            score[lag] >= HR_PEAK_RATIO * best)
            pick = lag;
    // ประมาณยอดระหว่างจุดด้วยพาราโบลา
    float l = score[pick - 1], m = score[pick], r = score[pick + 1];
    float bend = l - 2 * m + r;
    float period = pick + (bend < 0 ? 0.5f * (l - r) / bend : 0);
    float estimate = 6000.0f / period; // 100 sample = 1 วินาที
    hrEst = estimate;
    if (best < HR_MIN_QUALITY) {
        hrNoBeat();
        return;
    }

    if (hrLast > 0 && fabsf(estimate - hrLast) <= 0.08f * hrLast) {
        if (hrStable < 100)
            hrStable++;
        bpm += 0.5f * (estimate - bpm);
    } else {
        hrStable = 0;
        bpm = estimate;
    }
    hrLast = estimate;
}

// บอก BPM เฉพาะเมื่อได้ค่าใกล้กัน 3 รอบติด (รอบละ 1 วินาที)
bool hrValid() { return hrStable >= 2 && bpm >= 40 && bpm <= 180; }

// ค่า bpm ที่ส่งเข้า broker: ค่าที่ยืนยันแล้ว หรือค่ายืนยันล่าสุดที่ยังไม่เก่าเกิน HR_HOLD_MS ไม่มี = 0
// ค่าที่ยังไม่ยืนยันไม่ใส่ใน bpm (เว็บและ Grafana จะถือเป็นชีพจรจริง) ส่งแยกเป็น bpm_est
float hrReportBpm(uint32_t nowMs) {
    if (hrValid()) {
        hrHeldBpm = bpm;
        hrHeldAt = nowMs;
        return bpm;
    }
    if (hrHeldBpm > 0 && nowMs - hrHeldAt <= HR_HOLD_MS)
        return hrHeldBpm;
    return 0;
}

void sampleHr(uint32_t nowMs) {
    (void)nowMs;
    uint32_t total = 0;
    for (int i = 0; i < HR_OVERSAMPLE; i++)
        total += analogRead(PIN_HR);
    hrRaw = (int)(total / HR_OVERSAMPLE);
    if (hrRaw >= HR_FINGER_RAW) {
        hrOff = 0;
    } else {
        if (hrOff < HR_OFF_SAMPLES)
            hrOff++;
        if (hrOff >= HR_OFF_SAMPLES) { // ไม่มีนิ้ว: ไม่คิดอะไร bpm และ bpm_est เป็น 0
            hrReset();
            hrBaseline = hrSignal = 0;
            return;
        }
    }
    float x = (float)total / HR_OVERSAMPLE;
    if (HR_INVERT)
        x = -x;

    if (hrBaseline == 0)
        hrBaseline = x;
    hrBaseline += (x - hrBaseline) * 0.02f; // DC (แสงรอบข้าง/ความหนานิ้ว) ~0.5 s
    float ac = x - hrBaseline;
    hrSignal += (ac - hrSignal) * 0.25f; // low-pass ~4-5 Hz ตัด noise

    hrBuf[hrHead] = hrSignal;
    hrHead = (hrHead + 1) % HR_WINDOW;
    if (hrCount < HR_WINDOW)
        hrCount++;
    if (++hrSinceCalc >= 100 && hrCount >= HR_MIN_SAMPLES) { // คิดใหม่ทุก 1 วินาที
        hrSinceCalc = 0;
        hrEstimate();
    }

#if PLOT_HR
    Serial.printf("signal:%.1f\n", hrSignal);
#endif
}

void publishHr(uint32_t nowMs) {
    bool valid = hrValid();
    float report = hrReportBpm(nowMs);
    bool motion = (lastMotionMs != 0 && nowMs - lastMotionMs < 1000);
#if DEBUG_SERIAL && !PLOT_HR
    char wifiStr[12];
    if (WiFi.status() == WL_CONNECTED)
        snprintf(wifiStr, sizeof wifiStr, "OK");
    else
        snprintf(wifiStr, sizeof wifiStr, "--(%d)", (int)WiFi.status());
    char mqttStr[12];
    if (mqtt.connected())
        snprintf(mqttStr, sizeof mqttStr, "OK");
    else
        snprintf(mqttStr, sizeof mqttStr, "--(%d)", mqtt.state());
    Serial.printf(
        "[HR ] raw=%d amp=%.1f q=%.2f est=%.0f bpm=%.0f valid=%d motion=%d | "
        "WiFi=%s MQTT=%s\n",
        hrRaw, hrAmp, hrQuality, hrEst, report, valid, motion, wifiStr,
        mqttStr);
#endif
    if (!mqtt.connected())
        return;
    char ts[24], msg[260];
    formatTs(ts, sizeof ts);
    snprintf(msg, sizeof msg,
             "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%s,"
             "\"raw\":%d,\"signal\":%.1f,\"amp\":%.1f,\"bpm\":%.1f,"
             "\"valid\":%s,\"motion\":%s,\"q\":%.2f,\"bpm_est\":%.1f}",
             DEVICE_ID, (unsigned long)++hrSeq, ts, hrRaw, hrSignal, hrAmp,
             report, valid ? "true" : "false", motion ? "true" : "false",
             hrQuality, hrEst);
    mqtt.publish(TOPIC_HR, msg); // QoS 0
}

// =============================================================
//  Wi-Fi / MQTT
// =============================================================
// เลือก broker ที่จะลองรอบนี้: เพิ่งได้ IP ใหม่ → เริ่มที่ตัวที่อยู่วงเดียวกัน (3 ส่วนแรกของ IP
// ตรงกัน) ไม่งั้นเลื่อนไปตัวถัดไป
int nextMqttHost() {
    IPAddress me = WiFi.localIP();
    if ((uint32_t)me != (uint32_t)mqttNetIp) {
        mqttNetIp = me;
        for (int i = 0; i < MQTT_HOST_COUNT; i++) {
            IPAddress ip;
            if (ip.fromString(MQTT_HOSTS[i]) && ip[0] == me[0] &&
                ip[1] == me[1] && ip[2] == me[2])
                return mqttHostIdx = i;
        }
    }
    mqttHostIdx = (mqttHostIdx + 1) % MQTT_HOST_COUNT;
    return mqttHostIdx;
}

// แปลง broker เป็น IP: ตัวเลข IP ใช้ได้เลย, ชื่อ .local หาผ่าน mDNS, ชื่ออื่นใช้ DNS คืน
// false ถ้าหาไม่เจอ
bool resolveMqttHost(const char *host, IPAddress &out) {
    if (out.fromString(host))
        return true;
    String name(host);
    if (!name.endsWith(".local"))
        return WiFi.hostByName(host, out) == 1;
    static bool mdnsStarted = false;
    if (!mdnsStarted)
        mdnsStarted = MDNS.begin(DEVICE_ID);
    name.remove(name.length() - 6); // ตัด ".local"
    out = MDNS.queryHost(name, 1500);
    return (uint32_t)out != 0;
}

bool mqttConnect() {
    const char *host = MQTT_HOSTS[nextMqttHost()];
    IPAddress ip;
    if (!resolveMqttHost(host, ip)) {
        Serial.printf("[MQTT] หา %s ไม่เจอ ลองตัวถัดไป\n", host);
        return false;
    }
    mqtt.setServer(ip, MQTT_PORT);
    Serial.printf("[MQTT] connecting to %s (%s:%u) ... ", host,
                  ip.toString().c_str(), MQTT_PORT);
    // LWT: ถ้าหลุดโดยไม่บอก broker จะประกาศ offline แทน (retain)
    bool ok = mqtt.connect(DEVICE_ID, nullptr, nullptr, TOPIC_STATUS, 1, true,
                           MSG_OFFLINE);
    if (ok) {
        mqtt.publish(TOPIC_STATUS, MSG_ONLINE, true);
        Serial.println("OK");
    } else {
        Serial.printf("fail (state %d)\n", mqtt.state());
    }
    return ok;
}

void handleNetwork() {
    if (WiFi.status() != WL_CONNECTED)
        return; // Wi-Fi จะ auto-reconnect เอง
    if (mqtt.connected()) {
        mqtt.loop();
        return;
    }
    if (millis() - lastMqttTry > 2000) { // ลองต่อใหม่ทุก 2 วินาที
        lastMqttTry = millis();
        mqttConnect();
        nextSampleUs = micros(); // connect อาจ block นิดหน่อย -> รีเซ็ตจังหวะ sample
    }
}

void updateLed() {
    if (mqtt.connected())
        digitalWrite(PIN_LED, HIGH); // ติดค้าง = ต่อ broker แล้ว
    else
        digitalWrite(PIN_LED, (millis() / 250) % 2); // กะพริบ = ยังไม่ต่อ
}

// =============================================================
void setup() {
    Serial.begin(115200);
    delay(200);
    pinMode(PIN_LED, OUTPUT);

    snprintf(TOPIC_IMU, sizeof TOPIC_IMU, "rlgl/wrist/imu");
    snprintf(TOPIC_HR, sizeof TOPIC_HR, "rlgl/wrist/heartrate");
    snprintf(TOPIC_STATUS, sizeof TOPIC_STATUS, "rlgl/status/%s", DEVICE_ID);
    snprintf(MSG_ONLINE, sizeof MSG_ONLINE,
             "{\"device_id\":\"%s\",\"status\":\"online\"}", DEVICE_ID);
    snprintf(MSG_OFFLINE, sizeof MSG_OFFLINE,
             "{\"device_id\":\"%s\",\"status\":\"offline\"}", DEVICE_ID);

    // Sensors
    Wire.begin(PIN_SDA, PIN_SCL);
    Wire.setClock(400000);
    if (!mpuInit())
        Serial.println("[MPU] init FAILED — เช็กสาย SDA/SCL/VCC/GND");
    mpuCalibrate();
    analogReadResolution(12); // 0-4095

    // Wi-Fi
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false); // ปิด power save -> latency ต่ำลง
    WiFi.setAutoReconnect(true);

    // สแกนดูว่า ESP32 มองเห็น Wi-Fi อะไรบ้าง (ESP32 เห็นเฉพาะ 2.4 GHz)
    Serial.println("[WiFi] scanning...");
    int nNet = WiFi.scanNetworks();
    bool found = false;
    for (int i = 0; i < nNet; i++) {
        bool match = (WiFi.SSID(i) == String(WIFI_SSID));
        if (match)
            found = true;
        Serial.printf("  %s \"%s\"  RSSI=%d dBm  ch=%d\n", match ? "->" : "  ",
                      WiFi.SSID(i).c_str(), WiFi.RSSI(i), WiFi.channel(i));
    }
    Serial.printf("[WiFi] SSID \"%s\" %s\n", WIFI_SSID,
                  found ? "FOUND" : "NOT FOUND (ชื่อผิด / เป็น 5 GHz / อยู่ไกลเกิน)");
    WiFi.scanDelete();

    WiFi.begin(WIFI_SSID, WIFI_PASS);
    Serial.print("[WiFi] connecting");
    uint32_t t0 = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) {
        delay(250);
        Serial.print(".");
    }
    if (WiFi.status() == WL_CONNECTED) {
        Serial.print(" OK, IP = ");
        Serial.println(WiFi.localIP());
    } else {
        Serial.printf(" not yet, status=%d (จะลองต่อเองเรื่อย ๆ)\n",
                      (int)WiFi.status());
        Serial.println(
            "        1=หา SSID ไม่เจอ, 4=ต่อไม่สำเร็จ (รหัสผิด?), 6=ยังไม่ได้ต่อ/รหัสผิด");
    }

    configTime(0, 0, NTP_SERVER); // ts เป็น epoch UTC ms

    // broker ตั้งตอนต่อใน mqttConnect() (ลองทีละตัวใน MQTT_HOSTS)
    mqtt.setKeepAlive(5); // หลุดแล้ว broker รู้ภายใน ~7 วินาที
    mqtt.setSocketTimeout(2);
    mqtt.setBufferSize(512);

    nextSampleUs = micros();
    lastHrPubMs = millis();
}

#if HR_SEND_WAVE
// รวม 50 ค่า (0.5 วินาที) ต่อข้อความ ส่งเฉพาะตอนมีนิ้ว
void sendHrWave() {
    static int wave[50];
    static int count = 0;
    static uint32_t waveSeq = 0;
    if (hrOff >= HR_OFF_SAMPLES) {
        count = 0;
        return;
    }
    wave[count++] = hrRaw;
    if (count < 50)
        return;
    count = 0;
    if (!mqtt.connected())
        return;
    char msg[400];
    int len = snprintf(msg, sizeof msg, "{\"device_id\":\"%s\",\"seq\":%lu,\"v\":[",
                       DEVICE_ID, (unsigned long)++waveSeq);
    for (int i = 0; i < 50; i++)
        len += snprintf(msg + len, sizeof msg - len, "%s%d", i ? "," : "", wave[i]);
    snprintf(msg + len, sizeof msg - len, "]}");
    mqtt.publish("rlgl/wrist/ppg", msg);
}
#endif

void loop() {
    // 1) sampling 100 Hz (ทำต่อแม้ Wi-Fi หลุด)
    uint32_t nowUs = micros();
    if ((int32_t)(nowUs - nextSampleUs) >= 0) {
        nextSampleUs += SAMPLE_US;
        if ((int32_t)(nowUs - nextSampleUs) > 50000)
            nextSampleUs = nowUs + SAMPLE_US; // ตามไม่ทัน -> ข้าม
        uint32_t nowMs = millis();
        sampleImu(nowMs);
        sampleHr(nowMs);
#if HR_SEND_WAVE
        sendHrWave();
#endif
    }

    // 2) heart rate publish 1 Hz
    if (millis() - lastHrPubMs >= HR_PUBLISH_MS) {
        lastHrPubMs += HR_PUBLISH_MS;
        publishHr(millis());
    }

    // 3) network + LED
    handleNetwork();
    updateLed();
}