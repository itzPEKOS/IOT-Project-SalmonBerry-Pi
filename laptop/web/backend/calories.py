"""ประมาณแคลอรีที่เผาผลาญระหว่างเล่น จาก IMU บนข้อมือ (ESP ข้อมือส่ง rlgl/wrist/imu 20 ครั้ง/วินาที)

ค่าที่ใช้: acc_rms = ความเร่งที่ไม่ใช่แรงโน้มถ่วง (g) และ gyro_rms = ความเร็วเชิงมุม (องศา/วินาที) ของช่วง 50 ms
1. ความเร่ง → MET ตามจุดตัดของ accelerometer ที่ข้อมือ (ENMO หน่วย mg):
   ต่ำกว่า 45 mg = ยืน/นั่ง, 45-100 = เบา, 100-430 = ปานกลาง, มากกว่า 430 = หนัก
2. gyro: การบิด/สะบัดแขนตอนหลบ เพิ่มได้สูงสุด 1.5 MET (หมุนเร็ว 300 องศา/วินาทีขึ้นไป = เต็ม)
3. kcal = MET × น้ำหนัก (kg) × เวลา (ชั่วโมง) ทุกข้อความ IMU = 0.05 วินาที

เป็นค่าประมาณสำหรับเกม ไม่ใช่ค่าทางการแพทย์ น้ำหนักตั้งได้ด้วย RLGL_PLAYER_WEIGHT_KG (ค่าเริ่มต้น 60)
หน้าเว็บคำนวณแบบเดียวกันใน frontend/js/logic.js (ค่าคงที่ต้องตรงกัน)
"""
import math

DEFAULT_WEIGHT_KG = 60.0
IMU_SAMPLE_S = 0.05
# (ความเร่ง mg, MET) ระหว่างจุดใช้เส้นตรง เกินจุดสุดท้ายใช้ค่าสุดท้าย
ACC_MET_POINTS = ((0, 1.3), (45, 1.3), (100, 3.0), (430, 6.0), (1000, 9.0))
GYRO_FULL_DPS = 300.0
GYRO_BONUS_MET = 1.5


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def met_from_imu(acc_rms_g, gyro_rms_dps):
    """MET ของช่วง 50 ms จากค่าข้อมือ (ค่าที่ไม่ใช่ตัวเลขถือเป็น 0)"""
    mg = max(0.0, acc_rms_g * 1000) if _number(acc_rms_g) else 0.0
    met = ACC_MET_POINTS[-1][1]
    for (x0, y0), (x1, y1) in zip(ACC_MET_POINTS, ACC_MET_POINTS[1:]):
        if mg <= x1:
            met = y0 + (y1 - y0) * (mg - x0) / (x1 - x0)
            break
    gyro = max(0.0, gyro_rms_dps) if _number(gyro_rms_dps) else 0.0
    return met + GYRO_BONUS_MET * min(1.0, gyro / GYRO_FULL_DPS)


def kcal_per_sample(acc_rms_g, gyro_rms_dps, weight_kg=DEFAULT_WEIGHT_KG):
    return met_from_imu(acc_rms_g, gyro_rms_dps) * weight_kg * IMU_SAMPLE_S / 3600
