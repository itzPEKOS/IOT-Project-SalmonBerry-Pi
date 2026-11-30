"""สร้าง dashboards/rlgl.json  แก้ panel ที่ไฟล์นี้แล้วรัน: python make_dashboard.py"""
import json
import pathlib

DATASOURCE = {"type": "influxdb", "uid": "rlgl-influx"}
RANGE = "|> range(start: v.timeRangeStart, stop: v.timeRangeStop)"
panels = []


# ชีพจรที่ใช้ได้ (InfluxDB เก็บทุกค่า รวม bpm 0 ตอนวัดไม่ได้) กราฟแสดงเฉพาะช่วงนี้
BPM_OK = "r._value >= 45.0 and r._value <= 180.0"


def source(measurement, field, where=None):
    """field เป็นชื่อเดียว หรือ tuple ของชื่อที่ความหมายเดียวกัน (อุปกรณ์แต่ละรุ่นส่งคนละชื่อ)
    where = เงื่อนไขกรองค่าเพิ่ม (Flux) เช่น BPM_OK"""
    names = (field,) if isinstance(field, str) else field
    match = " or ".join(f'r._field == "{name}"' for name in names)
    query = (f'from(bucket: "rlgl")\n  {RANGE}\n'
             f'  |> filter(fn: (r) => r._measurement == "{measurement}" and ({match}))')
    if where:
        query += f'\n  |> filter(fn: (r) => {where})'
    return query


def add(kind, title, query, x, y, w, h, **extra):
    panel = {
        "id": len(panels) + 1,
        "type": kind,
        "title": title,
        "datasource": DATASOURCE,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [{"refId": "A", "datasource": DATASOURCE, "query": query}],
    }
    panel.update(extra)
    panels.append(panel)


def row(title, y):
    panels.append({"id": len(panels) + 1, "type": "row", "title": title,
                   "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "collapsed": False})


def steps(*pairs):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in pairs]}


def latest(measurement, field, where=None):
    return (source(measurement, field, where) +
            '\n  |> group()\n  |> sort(columns: ["_time"])\n  |> last()\n  |> keep(columns: ["_value"])')


def stat(title, measurement, field, x, y, w=4, unit=None, mappings=None, thresholds=None, text_field=False, where=None):
    defaults = {"thresholds": thresholds or steps((None, "blue")), "noValue": "--"}
    if unit:
        defaults["unit"] = unit
    if mappings:
        defaults["mappings"] = [{"type": "value", "options": mappings}]
    options = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/" if text_field else "", "values": False},
               "colorMode": "background" if mappings else "value", "graphMode": "none"}
    add("stat", title, latest(measurement, field, where), x, y, w, 4,
        fieldConfig={"defaults": defaults, "overrides": []}, options=options)


def series(title, measurement, field, x, y, w=12, fn="mean", unit=None, limit=None, name=None, empty=None,
           where=None):
    query = (source(measurement, field, where) +
             '\n  |> group()'  # หลายชื่อ field รวมเป็นเส้นเดียว
             f'\n  |> aggregateWindow(every: v.windowPeriod, fn: {fn}, createEmpty: false)'
             '\n  |> keep(columns: ["_time", "_value"])')
    defaults = {"displayName": name or field, "custom": {"lineWidth": 2, "fillOpacity": 8, "showPoints": "never", "insertNulls": 5000, "spanNulls": False}}
    if unit:
        defaults["unit"] = unit
    if empty:
        defaults["noValue"] = empty  # ข้อความแทน "No data"
    if limit is not None:
        defaults["thresholds"] = steps((None, "green"), (limit, "red"))
        defaults["custom"]["thresholdsStyle"] = {"mode": "line"}
    add("timeseries", title, query, x, y, w, 7, fieldConfig={"defaults": defaults, "overrides": []})


def table(title, query, x, y, w, h, window=None, overrides=None, columns=None):
    extra = {"fieldConfig": {"defaults": {}, "overrides": overrides or []}}
    if columns:
        extra["transformations"] = [{"id": "organize", "options": {
            "indexByName": {name: position for position, name in enumerate(columns)}}}]
    if window:
        extra["timeFrom"] = window
    add("table", title, query, x, y, w, h, **extra)


def history(measurement, columns):
    keep = ", ".join(f'"{c}"' for c in ["_time"] + columns)
    return (f'from(bucket: "rlgl")\n  {RANGE}\n'
            f'  |> filter(fn: (r) => r._measurement == "{measurement}")\n'
            '  |> keep(columns: ["_time", "_field", "_value"])\n'
            '  |> map(fn: (r) => ({r with _value: string(v: r._value)}))\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
            '  |> group()\n'
            f'  |> keep(columns: [{keep}])\n'
            '  |> sort(columns: ["_time"], desc: true)\n'
            '  |> limit(n: 50)')


def heart_chart(x, y, w=12):
    """ชีพจร 2 เส้น: bpm_est = ค่าประมาณจากคลื่นที่ ESP คำนวณทุกวินาที (ยังไม่ยืนยัน อาจคลาดได้),
    bpm = ค่าที่ ESP ยืนยันแล้ว (ได้ค่าใกล้กันหลายวินาทีติด) แสดงเฉพาะช่วง 45-180"""
    query = (source("heartrate", ("bpm", "bpm_est"), BPM_OK) +
             '\n  |> group(columns: ["_field"])'
             '\n  |> aggregateWindow(every: v.windowPeriod, fn: mean, createEmpty: false)'
             '\n  |> keep(columns: ["_time", "_field", "_value"])'
             '\n  |> group()'
             '\n  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'
             '\n  |> sort(columns: ["_time"])')

    def line(field, label, color, **custom):
        properties = [{"id": "displayName", "value": label},
                      {"id": "color", "value": {"mode": "fixed", "fixedColor": color}}]
        properties += [{"id": f"custom.{key}", "value": value} for key, value in custom.items()]
        return {"matcher": {"id": "byName", "options": field}, "properties": properties}

    defaults = {"noValue": "ยังไม่มีชีพจร (วางนิ้วบนเซนเซอร์ แล้วรอประมาณ 10 วินาที)",
                "custom": {"lineWidth": 2, "fillOpacity": 0, "showPoints": "auto", "insertNulls": 5000,
                           "spanNulls": False}}
    overrides = [line("bpm_est", "BPM ประมาณ", "orange", lineWidth=2),
                 line("bpm", "BPM ยืนยันแล้ว", "green", lineWidth=3)]
    add("timeseries", "ชีพจร (BPM): ส้ม = ค่าประมาณจากคลื่น, เขียว = ยืนยันแล้ว", query, x, y, w, 7,
        fieldConfig={"defaults": defaults, "overrides": overrides})


TOUCH_TEXT = {"0": {"text": "ไม่แตะ", "color": "#808080"}, "1": {"text": "แตะ", "color": "green"}}


def touch_panels(y):
    """เส้นชัย (KY-036 บน ESP เส้นชัย): ESP ส่ง rlgl/gateway/finish เฉพาะตอนแตะ (touched = 1)
    ช่วงที่ไม่มีข้อความ = ไม่แตะ"""
    touched = ('from(bucket: "rlgl")\n  {range}\n'
               '  |> filter(fn: (r) => r._measurement == "finish" and r._field == "touched")\n'
               '  |> toFloat()\n  |> group()')
    # สถานะตอนนี้: แตะภายใน 2 วินาทีล่าสุด = แตะ (ESP กันเด้ง 0.5 วินาที แตะ 1 ครั้งส่ง 1 ข้อความ)
    now_query = touched.format(range="|> range(start: -2s)") + '\n  |> count()\n  |> map(fn: (r) => ({_value: if r._value > 0 then 1 else 0}))'
    add("stat", "เส้นชัย (แตะ / ไม่แตะ)", now_query, 0, y, 6, 7,
        fieldConfig={"defaults": {
            "noValue": "ไม่แตะ", "color": {"mode": "fixed", "fixedColor": "#808080"},
            "mappings": [{"type": "value", "options": TOUCH_TEXT}],
            "thresholds": steps((None, "#808080"), (1, "green"))}, "overrides": []},
        options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                 "colorMode": "background", "graphMode": "none", "textMode": "value"})
    # ตามเวลา: แตะในช่วงไหน (ช่วงที่ไม่มีข้อความเติม 0 = ไม่แตะ)
    timeline = (touched.format(range=RANGE) +
                '\n  |> aggregateWindow(every: v.windowPeriod, fn: max, createEmpty: true)'
                '\n  |> fill(value: 0.0)\n  |> keep(columns: ["_time", "_value"])')
    add("state-timeline", "เส้นชัย: แตะเมื่อไร (เขียว = แตะ)", timeline, 6, y, 18, 7,
        fieldConfig={"defaults": {
            "displayName": "เส้นชัย", "color": {"mode": "thresholds"},
            "mappings": [{"type": "value", "options": TOUCH_TEXT}],
            "thresholds": steps((None, "#808080"), (1, "green")),
            "custom": {"fillOpacity": 85, "lineWidth": 0}}, "overrides": []},
        options={"showValue": "never", "mergeValues": True, "rowHeight": 0.8,
                 "legend": {"showLegend": False}})


STATE_COLORS = {
    "IDLE": "#808080", "CALIBRATE": "#808080", "GREEN_LIGHT": "green", "TRANSITION": "red",
    "RED_LIGHT": "red", "GAME_OVER": "dark-red", "WIN": "blue",
}

row("สด: เกมและผู้เล่น", 0)
stat("สถานะเกม", "game_state", "state", 0, 1, w=8, text_field=True,
     mappings={k: {"color": v, "text": k} for k, v in STATE_COLORS.items()})
stat("เวลาที่เหลือ", "game_state", "remaining_s", 8, 1, unit="suffix: s")
stat("ชีพจร (BPM ประมาณ)", "heartrate", "bpm_est", 12, 1, where=BPM_OK,
     thresholds=steps((None, "green"), (120, "orange"), (150, "red")))
stat("ระยะผู้เล่น", "distance", "distance_cm", 16, 1, unit="suffix: cm")
stat("FPS กล้อง", "vision", "fps", 20, 1)

heart_chart(0, 5)
series("ระยะผู้เล่น", "distance", "distance_cm", 12, 5, name="cm")
# เส้นเกณฑ์เป็นค่าตัวอย่าง ต้องปรับตามผล calibrate
series("ข้อมือ: acc_peak (เส้นเกณฑ์ตัวอย่าง 0.3 g)", "imu", "acc_peak", 0, 12, fn="max", limit=0.3, name="acc_peak (g)")
series("ข้อมือ: gyro_rms", "imu", "gyro_rms", 12, 12, fn="max", name="gyro_rms (deg/s)")
# การขยับเทียบเกณฑ์ที่ Pi ปรับเองตอน calibrate (1.0 = ถึงเกณฑ์) ส่งเฉพาะช่วงไฟแดง
# แต่ละรุ่นของสคริปต์ Pi ใช้ชื่อต่างกัน: contract = score_ratio, pi_client.py เดิม = score, 28 พ.ย. = motion_score
series("กล้อง: การขยับเทียบเกณฑ์ตอนไฟแดง (เส้นแดง 1.0 = เกณฑ์ของ Pi)", "vision", ("score", "score_ratio", "motion_score"), 0, 19,
       fn="max", limit=1.0, name="score (× เกณฑ์)",
       empty="ยังไม่มีไฟแดงในช่วงเวลานี้ (Pi ส่งค่านี้เฉพาะตอนไฟแดง)")
series("กล้อง: FPS", "vision", "fps", 12, 19, name="fps")

# สัญญาณดิบของเซนเซอร์ชีพจร (ADC 0-4095): วางนิ้ว ~3000-4000, ไม่มีนิ้ว ~300, ค้างที่ 4095 หรือ 0 = สายหรือแรงดันผิด
series("ชีพจร: สัญญาณดิบจากเซนเซอร์ (raw, 0-4095)", "heartrate", "raw", 0, 26, w=24, name="raw")

touch_panels(33)

row("ประวัติ (ตารางย้อนหลัง 7 วัน)", 40)
table("ผลแต่ละรอบ", history("game_result", ["round_id", "result", "reason", "duration_s"]), 0, 41, 12, 9, window="7d",
      columns=["_time", "result", "reason", "duration_s", "round_id"])
table("สรุปของรอบ", history("game_summary", ["round_id", "bpm_avg", "bpm_max", "red_motion_max",
                                             "red_acc_peak_max", "red_light_count"]), 12, 41, 12, 9, window="7d",
      columns=["_time", "bpm_avg", "bpm_max", "red_motion_max", "red_acc_peak_max", "red_light_count", "round_id"])
table("คลิปวิดีโอ", history("media", ["round_id", "status", "video_url"]), 0, 50, 12, 8, window="7d",
      columns=["_time", "round_id", "status", "video_url"],
      overrides=[{"matcher": {"id": "byName", "options": "video_url"},
                  "properties": [{"id": "links", "value": [{"title": "เปิดวิดีโอ", "url": "${__value.raw}",
                                                           "targetBlank": True}]}]}])
table("สถานะอุปกรณ์",
      source("device_status", "status") +
      '\n  |> group(columns: ["device_id"])\n  |> sort(columns: ["_time"])\n  |> last()\n  |> group()'
      '\n  |> keep(columns: ["device_id", "_value", "_time"])\n  |> rename(columns: {_value: "status"})',
      12, 50, 12, 8, window="7d", columns=["device_id", "status", "_time"])

dashboard = {
    "uid": "rlgl-main",
    "title": "Red Light / Green Light",
    "timezone": "browser",
    "schemaVersion": 40,
    "refresh": "1s",
    "time": {"from": "now-5m", "to": "now"},
    "timepicker": {"refresh_intervals": ["1s", "5s", "10s", "30s", "1m"]},
    "panels": panels,
}

target = pathlib.Path(__file__).resolve().parent / "dashboards" / "rlgl.json"
target.parent.mkdir(exist_ok=True)
target.write_text(json.dumps(dashboard, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"{target.name}: {len(panels)} panels")
