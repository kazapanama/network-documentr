"""Генерує examples/topology/ — вигадану мережу, на якій видно весь режим «Схема».

    python tools/make_topology_example.py
"""
import random
from pathlib import Path

R = random.Random(7)
OUT = Path(__file__).resolve().parent.parent / "examples" / "topology"
OUI = {"pc": ("d8bbc1", "7cd30a", "a4bb6d"), "phone": ("000b82", "805ec0"), "cam": ("4419b6", "3cef8c"),
       "print": ("3ca82a", "00206b"), "vm": ("005056",), "ap": ("e81cba",), "cisco": ("00425a",), "forti": ("906cac",)}


def mac(kind):
    return R.choice(OUI[kind]) + "".join(R.choice("0123456789abcdef") for _ in range(6))


dot = lambda m: f"{m[:4]}.{m[4:8]}.{m[8:]}"
col = lambda m: ":".join(m[i:i + 2] for i in range(0, 12, 2))

FGT, ESXI = mac("forti"), [mac("vm") for _ in range(9)]
# комутатор → {порт: [(vlan, mac)]}
access = {
    "SW-ACC-01": {f"Gi1/0/{i}": [(10, mac("pc"))] + ([(20, mac("phone"))] if i % 2 else []) for i in range(1, 13)},
    "SW-ACC-02": {f"Gi1/0/{i}": [(10, mac("pc"))] for i in range(1, 9)},
    "SG-WAREHOUSE": {f"gi{i}": [(40, mac("cam"))] for i in range(1, 7)},
    "S124FPTF23004921": {f"port{i}": [(10, mac("pc"))] for i in range(1, 7)},
    "SW-LAB": {f"Gi0/{i}": [(10, mac("pc"))] for i in range(1, 5)},
}
access["SW-ACC-01"]["Gi1/0/20"] = [(10, mac("pc")) for _ in range(7)]           # некерований комутатор
access["SW-ACC-01"]["Gi1/0/24"] = [(99, mac("ap"))] + [(30, mac("pc")) for _ in range(3)]
access["SW-ACC-02"]["Gi1/0/12"] = [(10, mac("print"))]
access["SW-ACC-02"]["Gi1/0/24"] = [(99, mac("ap"))] + [(30, mac("pc")) for _ in range(5)]
uplink = {"SW-ACC-01": "Po1", "SW-ACC-02": "Gi1/0/48", "SG-WAREHOUSE": "gi28", "S124FPTF23004921": "port24", "SW-LAB": "Gi0/24"}
core_port = {"SW-ACC-01": "Po1", "SW-ACC-02": "Te1/1/3", "SG-WAREHOUSE": "Gi1/0/10", "S124FPTF23004921": "Gi1/0/11"}
own = {n: mac("cisco") for n in access}
behind = {n: [e for v in ports.values() for e in v] for n, ports in access.items()}
servers = {"Te1/1/8": [(50, m) for m in ESXI], "Gi1/0/5": [(50, "001132" + "a1b2c3")]}
gw = [(v, FGT) for v in (10, 20, 30, 40, 50, 99)]


def ios_mac(host, rows):
    out = [f"{host}#show mac address-table", "          Mac Address Table", "-" * 43, "",
           "Vlan    Mac Address       Type        Ports", "----    -----------       --------    -----",
           " All    0100.0ccc.cccc    STATIC      CPU", " All    ffff.ffff.ffff    STATIC      CPU"]
    out += [f"{v:>4}    {dot(m)}    DYNAMIC     {p}" for v, m, p in sorted(rows)]
    return out + [f"Total Mac Addresses for this criterion: {len(rows) + 2}"]


def cdp(host, rows):
    out = [f"{host}#show cdp neighbors", "Capability Codes: R - Router, T - Trans Bridge, B - Source Route Bridge",
           "                  S - Switch, H - Host, I - IGMP, r - Repeater, P - Phone,",
           "                  D - Remote, C - CVTA, M - Two-port Mac Relay", "",
           "Device ID        Local Intrfce     Holdtme    Capability  Platform  Port ID"]
    for name, lp, caps, plat, rp in rows:
        tail = f"{lp:<18}{R.randint(120, 179):<11}{caps:>9}   {plat:<9} {rp}"
        out += [name, " " * 17 + tail] if len(name) > 16 else [f"{name:<17}{tail}"]
    return out + ["", f"Total cdp entries displayed : {len(rows)}"]


def lldp(host, rows):
    out = [f"{host}#show lldp neighbors", "Capability codes:",
           "    (R) Router, (B) Bridge, (T) Telephone, (C) DOCSIS Cable Device",
           "    (W) WLAN Access Point, (P) Repeater, (S) Station, (O) Other", "",
           "Device ID           Local Intf     Hold-time  Capability      Port ID"]
    out += [f"{n[:20]:<20}{lp:<15}{'120':<11}{caps:<16}{rp}" for n, lp, caps, rp in rows]
    return out + ["", f"Total entries displayed: {len(rows)}"]


def ether(host, rows):
    out = [f"{host}#show etherchannel summary", "Number of channel-groups in use: 1", "Number of aggregators:           1", "",
           "Group  Port-channel  Protocol    Ports", "------+-------------+-----------+" + "-" * 47]
    return out + [f"{po[2:]:<7}{po + '(SU)':<16}LACP      " + "    ".join(f"{p}(P)" for p in ps) for po, ps in rows]


def write(name, host, *blocks):
    text = "\n".join("\n".join(b) for b in blocks) + f"\n{host}#\n"
    (OUT / name).write_text(text, encoding="utf-8", newline="\n")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    # ядро: бачить усе
    rows = [(v, m, p) for n, p in core_port.items() for v, m in behind[n]]
    rows += [(v, m, p) for p, e in servers.items() for v, m in e] + [(v, m, "Gi1/0/1") for v, m in gw]
    rows += [(v, m, "Te1/1/3") for v, m in behind["SW-LAB"]]
    write("sw-core.txt", "SW-CORE", ios_mac("SW-CORE", rows),
          cdp("SW-CORE", [("SW-ACC-01.corp.local", "Ten 1/1/1", "S I", "WS-C2960X", "Ten 1/0/1"),
                          ("SW-ACC-01.corp.local", "Ten 1/1/2", "S I", "WS-C2960X", "Ten 1/0/2"),
                          ("SW-ACC-02.corp.local", "Ten 1/1/3", "S I", "WS-C2960X", "Gig 1/0/48"),
                          ("esxi-01.corp.local", "Ten 1/1/8", "S", "VMware ES", "vmnic4")]),
          lldp("SW-CORE", [("FGT-EDGE", "Gi1/0/1", "B,R", "port2"), ("S124FPTF23004921", "Gi1/0/11", "B,R", "port24"),
                           ("nas-backup", "Gi1/0/5", "", "0011.32a1.b2c3")]),
          ether("SW-CORE", [("Po1", ["Te1/1/1", "Te1/1/2"])]))
    # доступ 1: LAG до ядра, телефони, точка, некерований комутатор
    local = [(v, m, p) for p, e in access["SW-ACC-01"].items() for v, m in e]
    write("sw-acc-01.txt", "SW-ACC-01", ios_mac("SW-ACC-01", local + [(v, m, "Po1") for v, m in gw + behind["SW-ACC-02"][:6]]),
          cdp("SW-ACC-01", [("SW-CORE.corp.local", "Ten 1/0/1", "R S I", "C9300-48P", "Ten 1/1/1"),
                            ("SW-CORE.corp.local", "Ten 1/0/2", "R S I", "C9300-48P", "Ten 1/1/2")]),
          lldp("SW-ACC-01", [("FortiAP-431F", "Gi1/0/24", "B,W", col(access["SW-ACC-01"]["Gi1/0/24"][0][1]))]),
          ether("SW-ACC-01", [("Po1", ["Te1/0/1", "Te1/0/2"])]))
    # доступ 2: за ним ще лабораторний комутатор, який CDP не показує — знайдеться за таблицями MAC
    local = [(v, m, p) for p, e in access["SW-ACC-02"].items() for v, m in e]
    write("sw-acc-02.txt", "SW-ACC-02",
          ios_mac("SW-ACC-02", local + [(v, m, "Gi1/0/47") for v, m in behind["SW-LAB"]]
                  + [(v, m, "Gi1/0/48") for v, m in gw + behind["SW-ACC-01"][:8]]),
          cdp("SW-ACC-02", [("SW-CORE.corp.local", "Gig 1/0/48", "R S I", "C9300-48P", "Ten 1/1/3")]),
          lldp("SW-ACC-02", [("FortiAP-231F", "Gi1/0/24", "B,W", col(access["SW-ACC-02"]["Gi1/0/24"][0][1]))]))
    local = [(v, m, p) for p, e in access["SW-LAB"].items() for v, m in e]
    write("sw-lab.txt", "SW-LAB", ios_mac("SW-LAB", local + [(v, m, "Gi0/24") for v, m in gw + behind["SW-ACC-02"][:7]]))
    # Small Business: інший формат таблиці, зв'язок із ядром — теж лише за MAC
    host = "SG-WAREHOUSE"
    rows = [(v, m, p) for p, e in access[host].items() for v, m in e] + [(v, m, "gi28") for v, m in gw + behind["SW-ACC-01"][:5]]
    write("sg-warehouse.txt", host, [f"{host}#show mac address-table", "Flags: I - Internal usage VLAN", "Aging time is 300 sec", "",
                                     "    Vlan          Mac Address         Port       Type    ",
                                     "------------ --------------------- ---------- ---------- ",
                                     f"     1         {col(own[host])}       0         self    "]
          + [f"{v:>6}         {col(m)}      {p:<9}dynamic   " for v, m, p in sorted(rows)])
    # FortiSwitch
    host = "S124FPTF23004921"
    rows = [(v, m, p) for p, e in access[host].items() for v, m in e] + [(v, m, "port24") for v, m in gw + behind["SW-ACC-01"][:5]]
    out = [f"{host} # diagnose switch mac-address list", ""]
    for v, m, p in sorted(rows):
        out += [f"MAC: {col(m)}  VLAN: {v} Port: {p}(port-id {p[4:]})", "  Flags: 0x00000041 [ hit dynamic ]", ""]
    out += [f"MAC: {col(mac('forti'))}  VLAN: 4094 Port: internal(port-id 29)", "  Flags: 0x00000020 [ static ]", "",
            f"Total Displayed: {len(rows) + 1}", "", f"{host} # get switch lldp neighbors-summary", "",
            "Capability codes:", "\tR:Router, B:Bridge, T:Telephone, C:DOCSIS Cable Device",
            "\tW:WLAN Access Point, P:Repeater, S:Station, O:Other", "",
            "Portname    Status   Device-name                 TTL   Capability  MED-type  Port-ID",
            "__________  _______  __________________________  ____  __________  ________  _______",
            "port1       Up       -                           -     -           -         -",
            "port23      Down     -                           -     -           -         -",
            "port24      Up       SW-CORE.corp.local          120   BR          -         Gi1/0/11", "", f"{host} # "]
    (OUT / "fortiswitch.txt").write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
