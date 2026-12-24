"""Перезбирає assets/oui.txt.gz (рядки «AABBCC<TAB>Виробник») з реєстру IEEE.

Реєстр береться з пакунка netaddr (ліцензія BSD), бо сам IEEE скриптам його не віддає:

    pip download --no-deps netaddr
    python tools/build_oui.py netaddr-*.whl
"""
import gzip
import re
import sys
import zipfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "assets" / "oui.txt.gz"

# юридичні форми й загальні слова: на схемі потрібне «Hikvision», а не «Hangzhou … Co.,Ltd.»
_TAIL = re.compile(
    r"[\s,.]+(?:inc|incorporated|corp|corporation|co|company|ltd|limited|llc|gmbh|ag|sa|s\.a|srl|s\.r\.l|spa|s\.p\.a|"
    r"bv|b\.v|nv|ab|oy|as|a/s|kg|plc|pte|pty|sas|sro|s\.r\.o|kk|k\.k|technology|technologies|technolog|tech|"
    r"electronics|electronic|international|intl|networks|network|systems|system|communications|communication|"
    r"digital|holdings|group|industries|industrial|products|enterprise|trading|foundation|"
    r"\(shanghai\)|\(shenzhen\)|\(china\)|\(suzhou\)|usa)[\s,.]*$", re.I)
_CITY = re.compile(r"^(?:hangzhou|shenzhen|zhejiang|beijing|shanghai|guangzhou|guangdong|dongguan|nanjing|chengdu|"
                   r"wuhan|xiamen|fujian|hui ?zhou|sichuan|suzhou|zhuhai|hefei|jiangsu)\s+(?=\S)", re.I)
_FIX = {"hewlett packard": "HP", "hewlett packard enterprise": "HPE", "cisco": "Cisco", "vmware": "VMware",
        "tp-link": "TP-Link", "d-link": "D-Link", "routerboard.com": "MikroTik", "asustek computer": "ASUS",
        "giga-byte": "Gigabyte", "super micro computer": "Supermicro", "samsung": "Samsung",
        "lcfc(hefei)": "LCFC (Lenovo)", "raspberry pi": "Raspberry Pi", "ubiquiti": "Ubiquiti",
        "micro-star intl": "MSI", "micro-star": "MSI", "intel corporate": "Intel", "qnap": "QNAP", "synology": "Synology"}


def short(name: str) -> str:
    n = re.sub(r"\s+", " ", name).strip()
    while True:
        m = _TAIL.sub("", n).strip(" ,.")
        if m == n or not m:
            break
        n = m
    n = _CITY.sub("", n)
    n = re.sub(r"^(Aruba|Dahua|Yealink|Realtek|Hikvision|Prama Hikvision|Ruckus|Hon Hai|Extreme|Motorola|LG)\b.*", r"\1", n, flags=re.I)
    if n.lower() in _FIX:
        return _FIX[n.lower()]
    if n.isupper() and len(n) > 4:
        n = n.title()
    return n[:26].strip()


def main():
    with zipfile.ZipFile(sys.argv[1]) as z:
        raw = z.read("netaddr/eui/oui.txt").decode("utf-8", "replace")
    rows = {}
    for m in re.finditer(r"^([0-9A-F]{2})-([0-9A-F]{2})-([0-9A-F]{2})\s+\(hex\)\s+(.+?)\s*$", raw, re.M):
        rows["".join(m.group(1, 2, 3))] = short(m.group(4))
    text = "".join(f"{k}\t{v}\n" for k, v in sorted(rows.items()) if v and v not in ("Private", "IEEE Registration Authorit"))
    OUT.write_bytes(gzip.compress(text.encode("utf-8"), 9, mtime=0))
    print(len(rows), "записів,", OUT.stat().st_size, "байт")


if __name__ == "__main__":
    main()
