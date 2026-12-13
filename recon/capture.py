"""Phase 0 recon: capture screenshot + UI hierarchy XML + current activity per step.

READ-ONLY. This script never taps, swipes, types or presses keys on the phone.
You walk the TikTok flow by hand; the script only records what is on screen.
Stop at the checkout screen — never tap the place-order button during recon.

Usage (on the Mac with the vivo connected):
    python -m recon.capture                       # steps 01_live, 02_card, 02b_no_card, 03_detail, 03b_variant, 04_checkout
    python -m recon.capture --steps 02b_no_card --out recon/captures/<existing run>   # add one step
    python -m recon.capture --serial <adb serial> --out recon/captures/run1
    python -m recon.capture --steps 01_live 02_card 02b_card_open 03_detail 04_checkout

Per step it writes  <NN_name>.png, <NN_name>.xml, <NN_name>.json  into --out.
At each prompt: Enter = capture, s = skip step, q = quit.
After a capture: Enter = next step, r = retake this step.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

DEFAULT_STEPS = ["01_live", "02_card", "02b_no_card", "03_detail", "03b_variant", "04_checkout"]

HINTS = {
    "01_live": "เปิดไลฟ์ร้าน รอจน product card / ตะกร้าสินค้าแสดงบนจอ",
    "02_card": "ให้ product card ที่ร้าน pin เด้งขึ้นมา (ยังไม่ต้องกด) หรือเปิดรายการสินค้าในไลฟ์",
    "02b_no_card": "ไลฟ์ที่ไม่มีการ์ด pin (หรือกด X ปิดการ์ดด้วยมือ) — ให้จออยู่ไลฟ์เดิม แชทยังวิ่งได้ "
                   "| เก็บเสร็จแล้วรอ/เปิดการ์ดกลับมาก่อนไปขั้นถัดไป",
    "03_detail": "กด card ด้วยมือ ไปหน้ารายละเอียดสินค้า (เห็นปุ่มซื้อ)",
    "03b_variant": "กด \"ซื้อเลย\" ด้วยมือ ให้หน้าต่างเลือกตัวเลือก (ไซส์/สี) เด้งขึ้น — ยังไม่ต้องเลือกอะไร",
    "04_checkout": "เลือกตัวเลือกแรก + กดยืนยันด้วยมือ ไปหน้า checkout แล้วหยุด — ห้ามกดปุ่มสั่งซื้อ",
}

ROOT = Path(__file__).resolve().parent


def capture_step(d, out: Path, name: str) -> dict:
    """Capture one screen. Only read operations on `d`."""
    t0 = time.perf_counter()
    xml = d.dump_hierarchy(compressed=False, pretty=True)
    t_dump = time.perf_counter()
    d.screenshot(str(out / f"{name}.png"))
    t_shot = time.perf_counter()
    cur = d.app_current()
    info = d.info
    meta = {
        "step": name,
        "captured_at": datetime.now().isoformat(timespec="milliseconds"),
        "package": cur.get("package"),
        "activity": cur.get("activity"),
        "display": {
            "width": info.get("displayWidth"),
            "height": info.get("displayHeight"),
            "rotation": info.get("displayRotation"),
        },
        "timing_ms": {
            "dump_hierarchy": round((t_dump - t0) * 1000, 1),
            "screenshot": round((t_shot - t_dump) * 1000, 1),
        },
    }
    (out / f"{name}.xml").write_text(xml, encoding="utf-8")
    (out / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial", help="adb serial (default: the only connected device)")
    ap.add_argument("--out", type=Path, help="output dir (default: recon/captures/<timestamp>)")
    ap.add_argument("--steps", nargs="+", default=DEFAULT_STEPS)
    args = ap.parse_args(argv)

    import uiautomator2 as u2  # imported here so tests/analysis don't need it

    out = args.out or ROOT / "captures" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)

    print("connecting to device ...")
    d = u2.connect(args.serial)
    dev = d.device_info
    (out / "device.json").write_text(json.dumps(dev, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"device: {dev.get('brand')} {dev.get('model')} (Android {dev.get('version')}, sdk {dev.get('sdk')})")
    print(f"warming up (first dump is slow) ...")
    d.dump_hierarchy()
    print(f"saving to {out}\n")
    print("!! recon เป็น read-only — เดิน flow ด้วยมือ และห้ามกดปุ่มสั่งซื้อที่หน้า checkout !!\n")

    i = 0
    while i < len(args.steps):
        name = args.steps[i]
        print(f"[{name}] {HINTS.get(name, '')}")
        ans = input("  Enter = capture, s = skip, q = quit > ").strip().lower()
        if ans == "q":
            break
        if ans == "s":
            i += 1
            continue
        meta = capture_step(d, out, name)
        print(f"  saved {name}: {meta['package']} / {meta['activity']}  "
              f"(dump {meta['timing_ms']['dump_hierarchy']} ms, shot {meta['timing_ms']['screenshot']} ms)")
        if input("  Enter = next step, r = retake > ").strip().lower() == "r":
            continue
        i += 1

    print(f"\ndone. next:  python -m recon.analyze {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
