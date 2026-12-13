# TikTok Live Sniper (experiment)

ดูสเปกและกฎความปลอดภัยใน [CLAUDE.md](CLAUDE.md) — ค่าเริ่มต้นคือ **dry-run** เสมอ

## ติดตั้งบน MacBook Air M1

### 1. Homebrew (ถ้ายังไม่มี)
```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
# M1 ติดตั้งที่ /opt/homebrew — เพิ่มเข้า PATH ตามที่ installer บอก:
echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile && eval "$(/opt/homebrew/bin/brew shellenv)"
```

### 2. adb, scrcpy, Tesseract
```bash
brew install android-platform-tools   # adb (native arm64)
brew install scrcpy                   # mirror จอ + ใช้กับวิธี C
brew install tesseract tesseract-lang # OCR ราคา (วิธี C) — tesseract-lang มีภาษาไทย (tha)
adb version && scrcpy --version && tesseract --list-langs | grep -E "tha|eng"
```

### 3. โหลดโค้ด + Python
```bash
brew install python@3.12 git
cd ~
git clone -b claude/gallant-archimedes-1lp8eg https://github.com/gear5467/tiktok-auto.git Tiktok-auto
cd ~/Tiktok-auto
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
```

### 4. เปิด USB debugging บน vivo
1. ตั้งค่า → เกี่ยวกับโทรศัพท์ (หรือ ข้อมูลซอฟต์แวร์) → แตะ **หมายเลขเวอร์ชัน (Build number)** 7 ครั้ง
2. ตั้งค่า → การตั้งค่าเพิ่มเติม → **ตัวเลือกสำหรับนักพัฒนา** → เปิด **การแก้ไขจุดบกพร่อง USB**
3. vivo/OriginOS/Funtouch มีตัวเลือกเพิ่ม เปิดด้วย (ไม่งั้นกด/inject input ไม่ได้):
   - **USB debugging (Security settings)** / "อนุญาตให้จำลองการแตะ" ถ้ามี
   - ปิด **"ตรวจสอบแอปผ่าน USB"** ถ้ามันบล็อกการติดตั้ง ATX agent ของ uiautomator2
4. ต่อสาย USB **ที่ส่งข้อมูลได้** → บนมือถือกด "อนุญาต" + ติ๊ก "อนุญาตจากคอมนี้เสมอ"
5. ตรวจ:
```bash
adb devices          # ต้องขึ้น <serial>  device  (ถ้าเป็น unauthorized ให้ดูหน้าจอมือถือ)
scrcpy --max-fps 60  # ต้องเห็นจอมือถือบน Mac
```

### ปัญหาที่เจอบ่อย
| อาการ | แก้ |
| --- | --- |
| `adb devices` ว่าง | เปลี่ยนสาย (สายชาร์จอย่างเดียวใช้ไม่ได้), เปลี่ยนโหมด USB เป็น "ถ่ายโอนไฟล์" |
| `unauthorized` | `adb kill-server && adb start-server` แล้วกดอนุญาตบนมือถือใหม่ |
| `INJECT_EVENTS permission` | เปิดตัวเลือก USB debugging (Security settings) ของ vivo |
| Accessibility/agent โดนปิดเอง | ตั้งค่าแบต → ปิด battery optimization ให้ AutoJs6 / ATX |

## Phase 0: Recon (read-only)
```bash
source .venv/bin/activate
python -m recon.capture            # กด Enter ทีละขั้น: 01_live, 02_card, 02b_no_card, 03_detail, 04_checkout
python -m recon.capture --steps 02b_no_card --out recon/captures/<run เดิม>   # เพิ่มขั้นเดียวในโฟลเดอร์เดิม
python -m recon.analyze recon/captures/<โฟลเดอร์ที่ได้> --keyword "ชื่อสินค้าที่ร้าน pin"
```
- เดิน flow **ด้วยมือ** สคริปต์แค่เก็บ screenshot + XML + activity ไม่กดอะไรบนมือถือ
- ที่หน้า checkout **ห้ามกดสั่งซื้อ** — เก็บเสร็จแล้วกดย้อนกลับเอง
- ผลลัพธ์: `recon/flow.md` (อ่านเอง) และ `recon/selectors.json` (บอทใช้)
- ครั้งแรก uiautomator2 จะติดตั้ง agent ลงมือถือ ถ้า vivo ถามให้กดอนุญาต
- ถ้าไลฟ์เปลี่ยนเร็ว กด `r` เพื่อถ่ายซ้ำขั้นนั้นได้
- `flow.md` มีที่อยู่จัดส่ง (เบอร์โทร mask แล้ว) — ตรวจก่อน commit
- `recon/known_selectors.json` = selector ที่ยืนยันจาก dump จริงแล้ว (total_price, wu8, OrderSubmitActivity, โซนการ์ด)
  analyze จะตรวจซ้ำกับ dump ใหม่ทุกครั้ง ถ้าไม่ผ่านจะขึ้น NOT_FOUND — แก้ไฟล์นี้เมื่อ TikTok อัปเดตแล้ว id เปลี่ยน
- โซนการ์ด default y=2220-2500 (px จอจริง 1260x2800, ตัดแถบเครื่องมือ y≥2506 เสมอ) เปลี่ยนได้ด้วย `--card-zone Y0 Y1`, ไม่ใช้ known: `--no-known`

## shared/
- `load_config(path, arm=False)` — validate config; armed เฉพาะเมื่อ CLI ส่ง `--arm`
- `EventLogger(method)` — เขียน `logs/<method>_<run_id>.jsonl`
- `parse_price(text)` — รองรับ ฿ / คอมมา / ทศนิยม / บาท / THB / เลขไทย; คืน `None` ถ้าอ่านไม่ได้หรือกำกวม
- `check_detail(...)` — gate ที่หน้ารายละเอียดก่อนกด "ซื้อเลย" (kill switch + จำนวนออเดอร์ + keyword, ไม่เช็กราคา)
- `check_tap_point(...)` — gate ก่อนกดการ์ดตามพิกัด (ขนาดจอ, โซนการ์ด, ห้ามโดนปุ่ม X)
- `check_order(cfg, price=, title=, orders_done=, killed=)` — gate กฎ 5 ข้อก่อนกดสั่งซื้อ

## ⚠️ ความเสี่ยง
บอทแบบนี้ผิด ToS ของ TikTok ได้ — ใช้บัญชีรอง, อย่ารันถี่, และถือเป็นการทดลอง
