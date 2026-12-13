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
- Recon (`recon/`) เป็น read-only: ห้ามมีการ click/tap/swipe/press/shell input ใด ๆ (มี test ตรวจ) และห้ามกดสั่งซื้อทุกกรณี
- Selector ยอดชำระ: ใช้จาก `recon/selectors.json` → `checkout_total` เท่านั้น ถ้าเป็น `null` (NOT FOUND) บอทต้อง abort
  ที่ checkout ด้วย `price_unreadable` ห้ามเดา selector เอง ห้ามอ่านราคาจาก node ราคาสินค้า (อาจเป็นราคาเต็มขีดฆ่า)

### ค่าจาก recon จริง (`recon/known_selectors.json`, dump 20261213-203243, TikTok TH `com.ss.android.ugc.trill`)
- ยอดที่ต้องจ่าย = `id/total_price` เท่านั้น และต้องเจอ label `id/total_title` ขึ้นต้น "ยอดรวม" (เช่น "ยอดรวม (1 รายการ)")
  ใน dump เดียวกันด้วย (`require_label`) ไม่งั้น abort
- **ห้ามใช้ `id/desc` ("ยอดรวมค่าสินค้า")** — เป็นยอดค่าสินค้า ไม่ใช่ยอดที่ต้องจ่าย (ไม่รวมค่าส่ง/ส่วนลด) ห้ามใช้ fallback ไปหา node นี้
- ปุ่มสั่งซื้อ: `id/wu8` หรือ text ขึ้นต้น "สั่งซื้อ" (ไม่ใช่ "สรุปคำสั่งซื้อ" ซึ่งเป็นหัวข้อ) ถ้าทั้งสองเจอแต่ชี้คนละปุ่ม = abort
  `wu8` เป็น id ที่ถูก obfuscate จะเปลี่ยนเมื่อ TikTok อัปเดต → ทำ recon ใหม่ทุกครั้งก่อนไลฟ์
- ถึงหน้า checkout แล้ว = activity มีคำว่า `OrderSubmitActivity` (ใช้เป็นเงื่อนไขก่อนอ่านราคา/กดสั่งซื้อ)
- การ์ด pin บนไลฟ์ (โซน y≈2045-2305 บนจอ 2400px) **ไม่มี text ใน UI tree** → keyword match ก่อนกดการ์ดต้องใช้ OCR (วิธี C)
  แผนเสนอ: hybrid — C เฝ้า/OCR การ์ด, B ทำต่อตั้งแต่หน้ารายละเอียด (ตรวจ keyword ซ้ำจาก tree) รอผู้ใช้ยืนยัน
  ห้ามกดการ์ดโดยไม่ผ่าน keyword match เว้นแต่ผู้ใช้อนุญาตชัดเจน (เป็นการผ่อนกฎข้อ 4)
- `recon/captures/` (screenshot มีที่อยู่/เบอร์) ถูก gitignore — ห้าม commit

### Task 4 (AutoJs6) — ต้อง port `shared/` เป็น JS
- port `shared/safety.py` (`checkPrice`/`checkOrder`, `keywordMatch`) และ `shared/price.py` (`parsePrice`, `parsePrices`,
  `hasCurrency`) เป็น JS ใน `method_a_autojs/` ให้พฤติกรรมเหมือนกันทุกจุด (รวม NFKC, เลขไทย, กำกวม → null)
- ใช้ test case ชุดเดียวกับ Python: `tests/cases/price_cases.json` และ `tests/cases/safety_cases.json`
  (JS test อ่านไฟล์ JSON นี้โดยตรง รันด้วย Node บน Mac) ห้าม copy case ไปเขียนแยก
- เพิ่ม/แก้ case ที่ไฟล์ JSON เท่านั้น เพื่อให้ Python และ JS ถูกทดสอบด้วยชุดเดียวกันเสมอ
- รูปแบบ selector ใน `recon/selectors.json` (`resourceId`, `text_startswith` + `not`, `label_inline`, `label_row`)
  และการตรวจ `require_label` ต้อง implement ใน JS
  ให้ตรงกับ `recon.analyze.resolve()`

## โครงสร้าง
```
config.yaml       keywords, max_price, armed, max_orders, poll_interval_ms, step_timeout_ms
shared/           config.py (loader), logger.py (JSONL), price.py (parser), safety.py (5 rules gate)
recon/            Phase 0: capture.py (read-only) -> captures/; analyze.py + known_selectors.json -> flow.md + selectors.json
method_a_autojs/  AutoJs6 (JavaScript บนมือถือ)
method_b_u2/      Python + uiautomator2
method_c_cv/      Python + scrcpy + OpenCV (+ Tesseract OCR)
templates/        รูปปุ่มสำหรับวิธี C
logs/             <method>_<run_id>.jsonl (gitignored)
bench/            compare.py สรุปผล 3 วิธี
tests/            pytest; tests/cases/*.json = test case ที่ใช้ร่วมกับ JS
```

## Log format
1 บรรทัดต่อ event: `{"ts_ms": int, "method": str, "event": str, "detail": {...}}`
events: `run_start, run_end, card_seen, tap_card, tap_buy, checkout_seen, price_read, order_tapped, aborted, screenshot, rtt, error, info`

## คำสั่ง
- test: `python3 -m pytest -q`
- ลำดับงาน: Task 1 Setup → 2 Recon → 3 วิธี B → 4 วิธี A → 5 วิธี C → 6 Bench
