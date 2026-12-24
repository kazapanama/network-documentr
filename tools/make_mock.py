"""dist/mock/ — вигадана мережа рівно в тому вигляді, в якому її треба знімати (див. cheatsheet.py).

    python tools/make_mock.py

Мережа та сама, що в examples/topology, але записи повніші: з detail, show version і get system status.
"""
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import make_topology_example as ex  # noqa: E402
import main as app  # noqa: E402
import topo_draw  # noqa: E402
import topology  # noqa: E402
from vsdx import write_vsdx  # noqa: E402

OUT = ROOT / "dist" / "mock"
IP = {"SW-CORE": "10.99.0.1", "SW-ACC-01": "10.99.0.11", "SW-ACC-02": "10.99.0.12", "esxi-01": "10.50.0.21",
      "FGT-EDGE": "10.99.0.254", "S124FPTF23004921": "10.99.0.31", "nas-backup": "10.50.0.40",
      "FortiAP-431F": "10.99.0.61", "FortiAP-231F": "10.99.0.62"}
MODEL = {"SW-CORE": ("C9300-48P", "FOC2301A0AA"), "SW-ACC-01": ("WS-C2960X-48FPS-L", "FOC2302B0BB"),
         "SW-ACC-02": ("WS-C2960X-48TS-L", "FOC2303C0CC"), "SW-LAB": ("WS-C2960-24TT-L", "FOC1504D0DD")}
DESCR = {"FGT-EDGE": "FortiGate-100F v7.4.4,build2662", "S124FPTF23004921": "FortiSwitch-124F-POE v7.4.3,build0830",
         "nas-backup": "Linux nas-backup 4.4.302+", "FortiAP-431F": "FortiAP-431F v7.4.2", "FortiAP-231F": "FortiAP-231F v7.4.2"}
CHASSIS = {"FGT-EDGE": ex.dot(ex.FGT), "S124FPTF23004921": "906c.ac00.0031"}
KIND = {"Ten": "TenGigabitEthernet", "Gig": "GigabitEthernet"}


def long_port(p):
    return re.sub(r"^(Ten|Gig) ", lambda m: KIND[m.group(1)], p)


def cdp_detail(host, rows):
    out = [f"{host}#show cdp neighbors detail"]
    for name, lp, caps, plat, rp in rows:
        short = name.split(".")[0]
        caps = {"R S I": "Router Switch IGMP", "S I": "Switch IGMP", "S": "Switch"}[caps]
        plat = "VMware ESX" if plat.startswith("VM") else "cisco " + MODEL[short][0]
        out += ["-" * 25, f"Device ID: {name}", "Entry address(es): ", f"  IP address: {IP[short]}",
                f"Platform: {plat},  Capabilities: {caps} ",
                f"Interface: {long_port(lp)},  Port ID (outgoing port): {long_port(rp)}", "Holdtime : 151 sec", ""]
    return out + [f"Total cdp entries displayed : {len(rows)}"]


def lldp_both(host, rows):
    out = ex.lldp(host, rows) + [f"{host}#show lldp neighbors detail"]
    for name, lp, caps, rp in rows:
        out += ["-" * 48, f"Local Intf: {lp}", f"Chassis id: {CHASSIS.get(name, rp)}",
                f"Port id: {rp}", "Port Description - not advertised", f"System Name: {name}", "",
                "System Description: ", DESCR[name], "", "Time remaining: 97 seconds",
                f"System Capabilities: {caps or 'S'}", f"Enabled Capabilities: {caps or 'S'}", "Management Addresses:",
                f"    IP: {IP[name]}", ""]
    return out + [f"Total entries displayed: {len(rows)}"]


def version(host):
    model, serial = MODEL[host]
    return [f"{host}#show version", "Cisco IOS Software, Version 15.2(7)E8, RELEASE SOFTWARE (fc3)",
            f"{host} uptime is 21 weeks, 3 days", f"Model number                    : {model}",
            f"System serial number            : {serial}"]


README = """ПРИКЛАД ДЛЯ РЕЖИМУ «СХЕМА МЕРЕЖІ»  (мережа вигадана)

1. Запусти network-documentr.exe, перемкнись на «Схема мережі».
2. Виділи всі файли в папці «виводи» і кинь їх у вікно програми.
3. «Намалювати схему». Далі можна «Зберегти для Visio…».

Що має вийти, лежить поруч: «результат.vsdx».

ЩО Є ЩО
  sw-core.txt        ядро, Catalyst        повний набір команд
  sw-acc-01.txt      доступ, Catalyst      два кабелі до ядра складено в Po1
  sw-acc-02.txt      доступ, Catalyst      за ним ще один комутатор
  sw-lab.txt         старий Catalyst       CDP вимкнено, є лише таблиця MAC
  sg-warehouse.txt   Cisco SG (вебка)      знято через SSH після ввімкнення у вебці
  fortiswitch.txt    FortiSwitch           знято з нього самого

НА ЩО ПОДИВИТИСЯ
  Суцільна лінія            пристрої самі назвали один одного (CDP, LLDP)
  Помаранчевий пунктир      sw-lab: зв'язок виведено лише з таблиць MAC
  Невідомий комутатор       sw-acc-01, порт Gi1/0/20: за ним 7 комп'ютерів, а сам він мовчить

Свої файли роби такими самими: один комутатор = один .txt із записом термінала
разом із рядками запрошення (SW-CORE#show ...), бо з них береться назва.
Що вводити на якому пристрої, підкаже кнопка «Що вводити?» у програмі.
"""


def main():
    raw = OUT / "виводи"
    if OUT.exists():
        shutil.rmtree(OUT)
    raw.mkdir(parents=True)
    ex.OUT = raw
    brief_cdp, brief_lldp, brief_write = ex.cdp, ex.lldp, ex.write

    def write(name, host, *blocks):
        extra = [[f"{host}#terminal length 0"]] if host in MODEL else [[f"{host}#terminal datadump"]]
        tail = [version(host)] if host in MODEL else [
            [f"{host}#show lldp neighbors", "", "System capability legend:", "B - Bridge; R - Router; W - Wlan Access Point; T - telephone;",
             "", "  Port        Device ID        Port ID       System Name    Capabilities  TTL ",
             "--------- ----------------- ------------- ----------------- ------------ ----- ",
             "gi28      00:42:5a:10:20:30   Gi1/0/10         SW-CORE          B, R      113  "]]
        brief_write(name, host, *extra, *blocks, *tail)

    lldp = ex.lldp
    ex.cdp, ex.write = cdp_detail, write

    def full_lldp(host, rows):
        ex.lldp = lldp
        try:
            return lldp_both(host, rows)
        finally:
            ex.lldp = full_lldp
    ex.lldp = full_lldp
    ex.main()
    ex.cdp, ex.lldp, ex.write = brief_cdp, brief_lldp, brief_write
    fsw = raw / "fortiswitch.txt"
    host = "S124FPTF23004921"
    fsw.write_text(f"{host} # get system status\nVersion: FortiSwitch-124F-POE v7.4.3,build0830,240513 (GA)\n"
                   f"Serial-Number: {host}\nHostname: {host}\n\n" + fsw.read_text(encoding="utf-8"),
                   encoding="utf-8", newline="\n")
    (OUT / "ПРОЧИТАЙ.txt").write_text(README, encoding="utf-8-sig", newline="\r\n")

    files = [(p.stem, p.read_text(encoding="utf-8")) for p in sorted(raw.glob("*.txt"))]
    devices = topology.parse_captures(files, app.parse_version_inventory, app.parse_config)
    topo = topology.build(devices, 4)
    write_vsdx(topo_draw.make_pages(topo, ["phone"], True), str(OUT / "результат.vsdx"))
    for d in devices:
        print(d.name, "|", d.model, d.serial, "|", topology.device_status(d))
    for e in topo.edges:
        print(f"  {e.a} {e.pa} — {e.b} {e.pb}  {e.src}{'' if e.sure else ' ?'}")
    print(topo.notes)


if __name__ == "__main__":
    main()
