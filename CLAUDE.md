# TikTok Live Sniper — Project rules

โปรเจกต์ทดลอง: บอท 3 วิธี (A: AutoJs6, B: uiautomator2, C: scrcpy+OpenCV) กดซื้อสินค้า flash ใน TikTok Shop Live
บน vivo (Android) แล้ววัดว่าวิธีไหนเร็ว/เสถียรสุด สำหรับเรียนรู้เท่านั้น ไม่ใช่เพื่อขายต่อ

## กฎความปลอดภัย 5 ข้อ (ห้ามละเมิด ห้ามทำให้อ่อนลง)

1. **Dry-run เป็นค่าเริ่มต้น** — ไปถึงหน้า checkout แล้วหยุด จะกดสั่งซื้อจริงได้ต้องส่ง `--arm` ทาง CLI เท่านั้น
   (`armed: true` ในไฟล์ config อย่างเดียวไม่พอ — `load_config()` จะ ignore)
2. **Price ceiling** — อ่านราคาบนหน้า checkout ก่อนกดเสมอ ถ้า > `max_price` หรืออ่านไม่ได้/กำกวม → ยกเลิก
3. **Max orders = 1** — สั่งสำเร็จ 1 ครั้งแล้วหยุดตัวเองทันที (config loader reject ค่าอื่น)
4. **Keyword match** — ชื่อสินค้าต้องมีคำใน `keywords` ถึงจะเริ่มกด
5. **Kill switch** — `q` บนคอม หรือ volume down บนมือถือ หยุดทันที

ทุก action เขียน log JSONL (timestamp ms) และ screenshot ตอนตัดสินใจกดสั่งซื้อ

### ข้อบังคับสำหรับโค้ด
- ก่อนกดปุ่มสั่งซื้อสุดท้าย **ต้อง** เรียก `shared.safety.check_order()` และกดเฉพาะเมื่อ `.ok is True`
  (วิธี A เป็น JS ต้อง port logic เดียวกันและมี test เทียบผล)
- ค่าที่ไม่แน่ใจ (ราคา None, OCR confidence ต่ำ, หลายราคาในข้อความเดียว) = ยกเลิก ห้ามเดา
- ห้ามแก้ test ด้านความปลอดภัยให้ผ่านโดยลดเงื่อนไข ถ้าต้องเปลี่ยนให้ถามผู้ใช้ก่อน
- ห้ามใช้ `dump_hierarchy()` ใน hot loop ของวิธี B

## โครงสร้าง
```
config.yaml       keywords, max_price, armed, max_orders, poll_interval_ms, step_timeout_ms
shared/           config.py (loader), logger.py (JSONL), price.py (parser), safety.py (5 rules gate)
recon/            Phase 0: capture UI dump + screenshot -> flow.md
method_a_autojs/  AutoJs6 (JavaScript บนมือถือ)
method_b_u2/      Python + uiautomator2
method_c_cv/      Python + scrcpy + OpenCV (+ Tesseract OCR)
templates/        รูปปุ่มสำหรับวิธี C
logs/             <method>_<run_id>.jsonl (gitignored)
bench/            compare.py สรุปผล 3 วิธี
tests/            pytest
```

## Log format
1 บรรทัดต่อ event: `{"ts_ms": int, "method": str, "event": str, "detail": {...}}`
events: `run_start, run_end, card_seen, tap_card, tap_buy, checkout_seen, price_read, order_tapped, aborted, screenshot, rtt, error, info`

## คำสั่ง
- test: `python3 -m pytest -q`
- ลำดับงาน: Task 1 Setup → 2 Recon → 3 วิธี B → 4 วิธี A → 5 วิธี C → 6 Bench
