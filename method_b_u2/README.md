# วิธี B — uiautomator2 (dry-run เท่านั้น)

```
เฝ้า j8y ในโซนการ์ด → กดการ์ดที่ (180,2360) ผ่าน check_tap_point()
→ หน้ารายละเอียด: อ่านชื่อสินค้า → check_detail() (kill / ออเดอร์ / keyword) — ไม่ผ่าน = back กลับไลฟ์
→ กด "ซื้อเลย" → [หน้าตัวเลือก: เลือกตัวแรกที่เลือกได้ในแต่ละกลุ่ม → ยืนยัน]
→ checkout (OrderSubmitActivity): อ่าน total_price (+ ตรวจ label total_title) → screenshot → check_order()
→ dry-run: หยุดที่นี่ (ไม่มีโค้ดกดปุ่มสั่งซื้อเลย — bot ไม่โหลด selector ของปุ่มนั้นด้วยซ้ำ)
```

## Selfcheck (อ่านอย่างเดียว — รันก่อนบอททุกครั้งที่เปลี่ยนเครื่อง/เวอร์ชัน)
```bash
python -m method_b_u2.selfcheck                  # เปิดไลฟ์ไว้ก่อน
python -m method_b_u2.selfcheck --kill-test 15   # + ทดสอบ volume down
python -m method_b_u2.selfcheck --bench          # เทียบเวลา lookup (fast vs default) + screenshot
```
เรียก find/activity/screen_size/screenshot จับเวลา ms แล้วพิมพ์ PASS/FAIL — click/tap/back ถูก SKIP (ไม่แตะจอ)
screenshot เก็บใน `logs/` (gitignored) ใช้ `--no-screenshot` ถ้าไม่ต้องการ

## รัน
```bash
source .venv/bin/activate
python -m method_b_u2.bot                       # ใช้ config.yaml + recon/selectors.json
python -m method_b_u2.bot --max-attempts 10     # หยุดหลังเจอการ์ด 10 ครั้ง
```
- **Kill switch**: กด `q` ใน terminal หรือ **volume down** บนมือถือ (ผ่าน `adb shell getevent`) หรือ Ctrl-C
- `--arm` ยังไม่รองรับ (exit code 2)
- log: `logs/method_b_<run_id>.jsonl` + screenshot ตอนตัดสินใจที่ `logs/method_b_<run_id>/decision_NNN.png`

## ทดสอบกับสินค้าปกติ (ตามสเปก "การวัดผล")
ตั้ง `config.yaml` ชั่วคราว: `keywords` = คำในชื่อสินค้าที่ร้านกำลัง pin, `max_price` สูงพอให้ผ่าน
ผลที่ถูกต้อง = `result: dry_run` (ถึง checkout แล้วหยุด)

| result | ความหมาย |
| --- | --- |
| `dry_run` | ถึง checkout + ทุกกฎผ่าน → หยุดตามที่ตั้งใจ |
| `kill_switch` | กด q / volume down / Ctrl-C |
| `max_attempts` | ครบจำนวนการ์ดที่กำหนด (ทุกครั้งถูกปฏิเสธแล้ว back) |
| `tap_point_refused` | ขนาดจอไม่ตรง recon หรือจุดกดอยู่ในโซนต้องห้าม |
| `lost_navigation` | กด back 5 ครั้งแล้วไม่กลับถึงไลฟ์ |

## event ใน log
`card_seen → tap_card → detail_seen → tap_buy → (info variant_*) → checkout_seen → price_read → screenshot → aborted(dry_run)`
ถ้าถูกปฏิเสธ: `detail_rejected` / `aborted` + `back` แล้วกลับไปเฝ้า (รอการ์ดหาย หรือครบ `retap_cooldown_ms` ก่อนกดซ้ำ)
action ทุกตัวมี `rtt_ms`; `run_end` มีสรุป rtt (p50/max) ต่อคำสั่ง
