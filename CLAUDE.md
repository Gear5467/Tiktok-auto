# TikTok Live Sniper — Project rules

โปรเจกต์ทดลอง: บอท 3 วิธี (A: AutoJs6, B: uiautomator2, C: scrcpy+OpenCV) กดซื้อสินค้า flash ใน TikTok Shop Live
บน vivo (Android) แล้ววัดว่าวิธีไหนเร็ว/เสถียรสุด สำหรับเรียนรู้เท่านั้น ไม่ใช่เพื่อขายต่อ

## กฎความปลอดภัย 5 ข้อ (ห้ามละเมิด ห้ามทำให้อ่อนลง)

1. **Dry-run เป็นค่าเริ่มต้น** — ไปถึงหน้า checkout แล้วหยุด จะกดสั่งซื้อจริงได้ต้องส่ง `--arm` ทาง CLI เท่านั้น
   (`armed: true` ในไฟล์ config อย่างเดียวไม่พอ — `load_config()` จะ ignore)
2. **Price ceiling** — อ่านราคาบนหน้า checkout ก่อนกดเสมอ ถ้า > `max_price` หรืออ่านไม่ได้/กำกวม → ยกเลิก
3. **Max orders = 1** — สั่งสำเร็จ 1 ครั้งแล้วหยุดตัวเองทันที (config loader reject ค่าอื่น)
4. **Keyword match** — ชื่อสินค้าต้องมีคำใน `keywords` ก่อนกด "ซื้อเลย" และก่อนกดสั่งซื้อ
   (ข้อยกเว้นที่ผู้ใช้อนุมัติ 2026-12-13: การ์ด pin ไม่มี text ใน UI tree จึง**กดการ์ดได้โดยยังไม่เช็ก keyword**
   เพราะแค่เปิดหน้ารายละเอียด — keyword ถูกบังคับที่หน้ารายละเอียดด้วย `check_detail()` และซ้ำที่ checkout)
5. **Kill switch** — `q` บนคอม หรือ volume down บนมือถือ หยุดทันที

ทุก action เขียน log JSONL (timestamp ms) และ screenshot ตอนตัดสินใจกดสั่งซื้อ

### ข้อบังคับสำหรับโค้ด
- Flow: กดการ์ด (ตามพิกัด ผ่าน `check_tap_point()`) → หน้ารายละเอียด **ต้อง** ผ่าน `shared.safety.check_detail()`
  (kill switch + จำนวนออเดอร์ + keyword — **ไม่เช็กราคา**) ก่อนกด "ซื้อเลย"
  → checkout **ต้อง** ผ่าน `shared.safety.check_order()` (ราคาจาก `id/total_price`) ก่อนกดสั่งซื้อ กดเฉพาะเมื่อ `.ok is True`
- ไม่ผ่านที่หน้ารายละเอียดหรือ checkout (keyword/ราคา) → กด back กลับไลฟ์แล้วเฝ้าต่อ (log `detail_rejected`/`aborted` + `back`)
  ยกเว้น `kill_switch` / `max_orders_reached` → หยุดบอท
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
- จอจริง vivo 1260x2800 px (พิกัดทั้งหมดเป็น px จอจริง ห้ามวัดจากภาพที่ถูกย่อ)
- การ์ด pin บนไลฟ์: โซน y=2220-2500 **ไม่มี text และไม่มี node ให้กด** → กดการ์ดได้โดยไม่เช็ก keyword (ดูกฎข้อ 4)
- แถบเครื่องมือล่างของไลฟ์ (`is7`, `cs8`, `ttlive_toolbar_default`) เริ่ม y=2506 → ตัด node ที่ y≥2506 ออกเสมอ
- ตรวจว่าการ์ดโผล่ = วิธี B ใช้ `recon/selectors.json` → `card_presence.selector` = `id/j8y` ในโซน (`resourceId_in_zone`)
  ไม่ใช้ hybrid/วิธี C สำหรับการ์ด ต้องผ่านการเทียบ `02_card` vs `02b_no_card` (มีการ์ด=เจอ, ไม่มี=ไม่เจอ)
  ถ้า `card_presence.selector` เป็น `null` ห้ามเดา id เอง — ให้ถามผู้ใช้/ดู flow.md
- **ห้ามกดที่ `j8y`** (เป็นตัวตรวจเท่านั้น) — กดการ์ดตามพิกัด `card_presence.tap_point` (x=180, y=2360 = กลางรูปสินค้า
  ฝั่งซ้าย บนจอ 1260x2800) ต้องผ่าน `check_tap_point()` ก่อนกดทุกครั้ง (จอต้องเป็นขนาดเดียวกับ recon)
- **ห้ามกดใน `no_tap_rects`** (มุมขวาบนของการ์ด = ปุ่ม X ปิดการ์ด, rect ประมาณ [900,2220,1260,2330])
- คอมเมนต์แชท (`id/text`, `id/fbx`, `id/pwo` และลูกของมัน) ทับโซนการ์ด → ห้ามนับเป็นข้อความ/ปุ่มของการ์ด
  (ไม่งั้นคอมเมนต์ "ไอแพดยังมีไหม" จะถูกเข้าใจว่าเป็นการ์ด iPad)
- **ห้ามอ่านราคาจากหน้ารายละเอียด** (ผู้ใช้ตัดสิน 2026-12-13): ราคาลดแยกเป็น 3 node "฿" "318" ".36" ส่วนราคาเต็มขีดฆ่า
  "฿699.00" เป็น node เดียว อ่านแล้วได้ราคาผิด → กฎข้อ 2 (ราคา) บังคับที่ checkout ด้วย `id/total_price` เท่านั้น
- `recon/captures/` (screenshot มีที่อยู่/เบอร์) ถูก gitignore — ห้าม commit
- ชื่อสินค้า checkout = `id/taj` เท่านั้น — **ห้ามใช้ `id/wnz`** (ชื่อร้าน เช่น "KarlynOfficial" บังเอิญมีคำเดียวกับ keyword)
  ถ้าไม่เจอ taj ห้าม fallback ไป wnz (`checkout_title.forbidden_rids`, export เป็น `title_forbidden_rids`)
- ชื่อสินค้าหน้ารายละเอียดไม่มี resource-id: ใช้ selector `keyword_in_container` = TextView ที่มี text และจุดกลางอยู่ใน
  container `id/ga3` (ต้องเจอ ga3 แค่ 1 node, ไม่นับ `exclude_rids` เช่น wnz) ผ่านถ้ามี ≥1 node ที่มี keyword
  (ชื่อจริงขึ้นต้น "【Karlyn】" และถูกตัดท้ายด้วย "…") — ข้อความนอก ga3 (รีวิว/สินค้าแนะนำ) ไม่นับ

### วิธี B (`method_b_u2/`) — Task 3
- **dry-run เท่านั้น**: `Sniper` ปฏิเสธ config ที่ armed, CLI `--arm` exit 2, และไม่โหลด selector ปุ่มสั่งซื้อเลย
  การเพิ่มการกดสั่งซื้อจริงต้องเป็นงานแยกที่ผู้ใช้สั่งชัดเจน
- หน้าตัวเลือก (ไซส์/สี) หลังกด "ซื้อเลย": เลือกตัวแรกที่ enabled และไม่มีคำว่า หมด/out of stock ในแต่ละกลุ่ม
  ถ้ามีตัวที่ selected อยู่แล้วห้ามกดซ้ำ (อาจเป็นการยกเลิกเลือก) → กดยืนยัน; ไม่มี selector `variant` = abort + back
- ชื่อสินค้าที่หน้ารายละเอียด/checkout มาจาก `detail_title`/`checkout_title` ใน selectors.json (ต้อง analyze ด้วย --keyword
  ที่ตรงกับชื่อสินค้าที่ใช้ทำ recon) ถ้าไม่มี bot ไม่ยอมเริ่ม
- back กลับไลฟ์: ห้ามกด back เมื่ออยู่ที่ไลฟ์แล้ว (จะออกจากไลฟ์) — ตรวจ activity ก่อนกดทุกครั้ง
- ถูกปฏิเสธแล้วห้ามกดการ์ดเดิมวนทันที: รอการ์ดหาย หรือครบ `retap_cooldown_ms`
- uiautomator2 3.11.1: `UiObject.info_list` เป็น **method** (`q.info_list()`) ไม่ใช่ property (มี test ตรวจกับ lib จริง)
  error อื่นที่ไม่ใช่ UiObjectNotFoundError ห้ามกลืนเป็น "ไม่เจอ" — ให้ raise แล้วบอทหยุด
- `selfcheck.py` ต้อง read-only: เรียกได้แค่ find/activity/screen_size/screenshot ผ่าน `ReadOnlyDevice`
  click/tap/back = SKIP (มี test ตรวจ) — `--bench` เทียบวิธี lookup/screenshot (อ่านอย่างเดียว, คืนค่า Configurator เดิมเมื่อจบ)
- ความเร็ว u2: server รอ UI idle ก่อนทุก query (ไลฟ์ไม่เคย idle) และรอ waitForSelectorTimeout ต่อ instance ใน info_list
  → `U2Device` ตั้ง Configurator `waitForIdleTimeout=0, waitForSelectorTimeout=0` (FAST_CONFIG) ตอนเริ่ม
- info_list อาจมี `null` (node หายระหว่าง count กับ fetch เช่นแชทเลื่อน) → ข้าม ห้ามพัง
- เฝ้าการ์ด = `.info` ตัวแรก (`"first": True`, 1 RPC) ; TextView หาเฉพาะลูกของ container (`"within"` = `.child()`)
  ไม่ใช่ทั้งจอ — ผู้เรียกยังกรองด้วย bounds เสมอ (ถ้า server ไม่รองรับ child chain จะ fallback ทั้งจอได้อย่างปลอดภัย)

### Task 4 (AutoJs6) — ต้อง port `shared/` เป็น JS
- port `shared/safety.py` (`checkDetail`, `checkOrder`, `checkTapPoint`, `keywordMatch`) และ `shared/price.py` (`parsePrice`, `parsePrices`,
  `hasCurrency`) เป็น JS ใน `method_a_autojs/` ให้พฤติกรรมเหมือนกันทุกจุด (รวม NFKC, เลขไทย, กำกวม → null)
- ใช้ test case ชุดเดียวกับ Python: `tests/cases/price_cases.json` และ `tests/cases/safety_cases.json`
  (JS test อ่านไฟล์ JSON นี้โดยตรง รันด้วย Node บน Mac) ห้าม copy case ไปเขียนแยก
- เพิ่ม/แก้ case ที่ไฟล์ JSON เท่านั้น เพื่อให้ Python และ JS ถูกทดสอบด้วยชุดเดียวกันเสมอ
- รูปแบบ selector ใน `recon/selectors.json` (`resourceId`, `resourceId_in_zone`, `text_startswith` + `not`,
  `label_inline`, `label_row`, `keyword_in_container`)
  และการตรวจ `require_label` ต้อง implement ใน JS
  ให้ตรงกับ `recon.analyze.resolve()`

## โครงสร้าง
```
config.yaml       keywords, max_price, armed, max_orders, poll_interval_ms, step_timeout_ms, retap_cooldown_ms
shared/           config.py (loader), logger.py (JSONL), price.py (parser), safety.py (5 rules gate)
recon/            Phase 0: capture.py (read-only) -> captures/; analyze.py + known_selectors.json -> flow.md + selectors.json
method_a_autojs/  AutoJs6 (JavaScript บนมือถือ)
method_b_u2/      Python + uiautomator2: bot.py (CLI), flow.py (Sniper), device.py, selectors.py, killswitch.py, selfcheck.py
method_c_cv/      Python + scrcpy + OpenCV (+ Tesseract OCR)
templates/        รูปปุ่มสำหรับวิธี C
logs/             <method>_<run_id>.jsonl (gitignored)
bench/            compare.py สรุปผล 3 วิธี
tests/            pytest; tests/cases/*.json = test case ที่ใช้ร่วมกับ JS
```

## Log format
1 บรรทัดต่อ event: `{"ts_ms": int, "method": str, "event": str, "detail": {...}}`
events: `run_start, run_end, card_seen, tap_card, detail_seen, detail_rejected, back, tap_buy, checkout_seen, price_read, order_tapped, aborted, screenshot, rtt, error, info`

## คำสั่ง
- test: `python3 -m pytest -q`
- ลำดับงาน: Task 1 Setup → 2 Recon → 3 วิธี B → 4 วิธี A → 5 วิธี C → 6 Bench
