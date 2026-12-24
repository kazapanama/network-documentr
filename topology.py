"""
topology — з виводів комутаторів у граф мережі. Чисті функції без GUI і без малювання.

    devices = parse_captures([("sw1.txt", text1), ("sw2.txt", text2)])
    topo    = build(devices)            # Topology: nodes, edges, notes

Що розуміє (кілька команд і кілька пристроїв в одному файлі — теж):
  Cisco     show mac address-table (IOS, IOS-XE, 4500/6500, NX-OS, Small Business),
            show cdp neighbors [detail], show lldp neighbors [detail],
            show etherchannel summary, show version / inventory, show running-config
  Fortinet  diagnose switch mac-address list, get switch lldp neighbors-summary / -detail,
            diagnose switch trunk list — на самому FortiSwitch,
            diagnose switch-controller switch-info mac-table | lldp … | trunk status — з FortiGate

Звідки береться зв'язок між двома пристроями, від найнадійнішого:
  1. CDP / LLDP;
  2. назва auto-ISL транка FortiSwitch (закінчення серійника сусіда);
  3. таблиці MAC: див. infer_facing().
"""

import gzip
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# ═════════════════════════════════════════════════════════════════════════════
#  ДРІБНІ ПОМІЧНИКИ: порти, MAC, імена
# ═════════════════════════════════════════════════════════════════════════════

_PORT_KINDS = [
    (r"gi|gig|gige|gigabitethernet", "Gi"),
    (r"fa|fas|fastethernet", "Fa"),
    (r"te|ten|tengig\w*", "Te"),
    (r"twe|twentyfivegig\w*", "Twe"),
    (r"tw|two|twogig\w*", "Tw"),
    (r"fi|fiv|fivegig\w*", "Fi"),
    (r"fo|for|fortygig\w*", "Fo"),
    (r"hu|hun|hundredgig\w*", "Hu"),
    (r"po|port-channel", "Po"),
    (r"vl|vlan", "Vlan"),
    (r"ap|app|appgig\w*", "Ap"),
    (r"mg|mgmt|management", "mgmt"),
    (r"xg", "Xg"),
]
_IF = (r"(?:Gig|Fas|Ten|Twe|Two|Fiv|For|Hun|Eth|App|Gi|Fa|Te|Tw|Fi|Fo|Hu|Et|Xg|mgmt|Mgmt|Po|Ser|Se)"
       r"[A-Za-z-]*\s?\d[\d/.:]*")


def norm_port(raw: str) -> str:
    """'GigabitEthernet1/0/1', 'Gig 1/0/1', 'gi1/0/1' → 'Gi1/0/1'; чужі назви ('port5', 'wan1') — як є."""
    s = re.sub(r"\s+", " ", (raw or "").strip().strip('"'))
    m = re.match(r"^([A-Za-z][A-Za-z-]*?) ?(\d[\d/.:]*)$", s)
    if not m:
        return s
    pfx, num = m.group(1).lower(), m.group(2)
    if pfx in ("eth", "et", "ethernet"):
        return ("Eth" + num) if "/" in num else s
    for rx, canon in _PORT_KINDS:
        if re.fullmatch(rx, pfx):
            return canon + num
    return s


_MAC = r"(?:[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}|[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5})"
_MAC_RE = re.compile(rf"^{_MAC}$")


def norm_mac(raw: str) -> str:
    """Будь-який запис MAC → 12 малих hex-цифр, '' якщо це не MAC."""
    raw = (raw or "").strip()
    return re.sub(r"[^0-9a-f]", "", raw.lower()) if _MAC_RE.match(raw) else ""


def fmt_mac(mac: str) -> str:
    return ":".join(mac[i:i + 2] for i in range(0, 12, 2))


def _is_shared_mac(mac: str) -> bool:
    """Віртуальні адреси HSRP / VRRP / GLBP: є на кількох пристроях одразу."""
    return mac.startswith(("00000c07ac", "00000c9ff", "00005e0001", "0007b400"))


def port_sort_key(port: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", port or "~")]


def compress_ports(ports: list) -> str:
    """['Gi1/0/49', 'Gi1/0/50', 'Te1/1/1'] → 'Gi1/0/49-50, Te1/1/1'."""
    out = []
    for p in sorted(dict.fromkeys(ports), key=port_sort_key):
        m = re.match(r"^(.*?)(\d+)$", p)
        if m and out and out[-1][0] == m.group(1) and out[-1][2] + 1 == int(m.group(2)):
            out[-1][2] += 1
        elif m:
            out.append([m.group(1), int(m.group(2)), int(m.group(2))])
        else:
            out.append([p, None, None])
    return ", ".join(p if lo is None else f"{p}{lo}" if lo == hi else f"{p}{lo}-{hi}" for p, lo, hi in out)


_DEFAULT_NAMES = {"switch", "router", "ciscoswitch", "fortiswitch", "fortigate"}


def name_key(name: str) -> str:
    """Ключ для порівняння імен: без домену, серійника в дужках і регістру."""
    n = re.sub(r"\([\w-]+\)$", "", (name or "").strip()).strip()
    if _MAC_RE.match(n):
        return norm_mac(n)
    if re.fullmatch(r"\d+(?:\.\d+){3}", n):
        return n
    m = re.match(r"^(AP[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4})", n, re.I)     # типове ім'я точки Cisco
    if m:
        return m.group(1).lower()
    return n.split(".")[0].lower()


def short_name(name: str) -> str:
    n = re.sub(r"\([\w-]+\)$", "", (name or "").strip()).strip()
    if re.fullmatch(r"\d+(?:\.\d+){3}", n) or _MAC_RE.match(n) or re.match(r"^AP[0-9a-f]{4}\.", n, re.I):
        return n
    return n.split(".")[0]


# ── Виробник за MAC ───────────────────────────────────────────────────────────
_oui = None


def vendor(mac: str) -> str:
    """Виробник за першими трьома байтами; '' — невідомий."""
    global _oui
    if len(mac) == 12 and int(mac[1], 16) & 2:
        return "випадковий MAC"           # локально призначений: Wi-Fi з приватною адресою або VM
    if _oui is None:
        _oui = {}
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        try:
            with gzip.open(os.path.join(base, "assets", "oui.txt.gz"), "rt", encoding="utf-8") as fh:
                for line in fh:
                    k, _, v = line.rstrip("\n").partition("\t")
                    _oui[k] = v
        except OSError:
            pass
    return _oui.get(mac[:6].upper(), "")


_VM_OUI = ("005056", "000c29", "000569", "00155d", "bc2411", "525400", "00163e", "080027", "506b8d")


# ═════════════════════════════════════════════════════════════════════════════
#  МОДЕЛЬ ДАНИХ
# ═════════════════════════════════════════════════════════════════════════════

@dataclass
class Neighbor:
    port: str                    # місцевий порт
    name: str = ""
    rport: str = ""              # порт на боці сусіда
    platform: str = ""
    ip: str = ""
    mac: str = ""                # chassis id, якщо це MAC
    kind: str = "host"
    proto: str = "cdp"           # cdp | lldp
    detail: bool = False
    truncated: bool = False      # IOS обрізає ім'я в таблиці LLDP до 20 символів


@dataclass
class Device:
    """Пристрій, чиї виводи завантажено."""
    name: str
    fdb: dict = field(default_factory=dict)        # mac → {port: {vlan, …}}
    own: set = field(default_factory=set)          # власні MAC пристрою
    neighbors: list = field(default_factory=list)
    portless: list = field(default_factory=list)   # LLDP detail старих IOS: сусід є, місцевого порту немає
    lag: dict = field(default_factory=dict)        # фізичний порт → Po / trunk
    ports: dict = field(default_factory=dict)      # порт → {desc, mode, vlan, trunk, shutdown}
    model: str = ""
    serial: str = ""
    ip: str = ""
    vendor: str = ""
    sources: list = field(default_factory=list)

    @property
    def key(self):
        return name_key(self.name)

    def has_data(self) -> bool:
        return bool(self.fdb or self.neighbors or self.own or self.ports)

    def add_mac(self, mac: str, port: str, vlan: str):
        self.fdb.setdefault(mac, {}).setdefault(port, set()).add(vlan)

    def lag_of(self, port: str) -> str:
        return self.lag.get(port, port)

    def merge(self, o: "Device"):
        for mac, ports in o.fdb.items():
            for p, vl in ports.items():
                self.fdb.setdefault(mac, {}).setdefault(p, set()).update(vl)
        self.own |= o.own
        self.neighbors += [n for n in o.neighbors if n not in self.neighbors]
        self.portless += o.portless
        self.lag.update(o.lag)
        self.ports.update(o.ports)
        for f in ("model", "serial", "ip", "vendor"):
            setattr(self, f, getattr(self, f) or getattr(o, f))
        self.sources += [s for s in o.sources if s not in self.sources]


# ═════════════════════════════════════════════════════════════════════════════
#  РОЗБІР ВИВОДІВ
# ═════════════════════════════════════════════════════════════════════════════

_CMD = (r"(?:do\s+)?(?:sh|sho|show|get|di|dia|diag|diagn|diagnose|exe|exec|execute|ter|term|terminal|conf|config|"
        r"configure|en|ena|enable|exit|end|quit|logout|ping|clear|wr|write|copy)\b")
_PROMPT = re.compile(r"^\s*([A-Za-z0-9_][\w.\-]{0,62})(?:\s?\([^()\n]{1,40}\))*\s?[#>$]\s?(.*)$")
_BARE = re.compile(rf"^\s*[#>$]\s?({_CMD}.*)$", re.I)


def clean_terminal(text: str) -> str:
    """Прибрати сліди терміналу: ANSI, --More-- із затиранням, самотні \\r."""
    text = text.replace("\r\n", "\n").replace("\ufeff", "")
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
    text = re.sub(r"[ \t]*<?-+ ?more ?-+>?[ \t]*", "", text, flags=re.I)
    text = re.sub(r"\r[ \t]*\r?", "", text)
    text = re.sub(r"\x08+[ \t]*\x08*", "", text)
    return text


def split_sections(text: str) -> list:
    """Розрізати запис терміналу по запрошеннях: [(hostname | None, команда, [рядки])]."""
    lines = text.split("\n")
    names = set()
    for ln in lines:
        m = _PROMPT.match(ln)
        if m and re.match(_CMD, m.group(2), re.I):
            names.add(m.group(1))
    out = [(None, "", [])]
    for ln in lines:
        m = _PROMPT.match(ln)
        if m and m.group(1) in names:
            out.append((m.group(1), m.group(2).strip(), []))
            continue
        b = _BARE.match(ln)
        if b:
            out.append((out[-1][0], b.group(1).strip(), []))
            continue
        out[-1][2].append(ln)
    return [s for s in out if s[1] or any(x.strip() for x in s[2])]


# ── Що це за сусід ────────────────────────────────────────────────────────────
def guess_kind(caps: str = "", platform: str = "", name: str = "", proto: str = "cdp") -> str:
    """switch | router | firewall | ap | phone | host — за моделлю, іменем і capability."""
    p, n = platform.lower(), name.lower()
    if re.match(r"^sep[0-9a-f]{12}", n) or re.search(r"\bphone\b|\bcp-\d{4}|polycom|yealink|grandstream gxp", p):
        return "phone"
    if re.search(r"vmware|esxi?\b|linux|windows|proxmox|hyper-v", p):
        return "host"
    if re.search(r"fortigate|^fgt?[-_\d]|\basa\d|\bfpr|firepower|palo alto|^pa-\d|\bsrx\d", p) or \
            re.search(r"^fgt?[-_\d]|fortigate|^fw[-_\d]|[-_]fw\d*$", n):
        return "firewall"
    if re.search(r"air-|fortiap|^fap[-_]?\d|aironet|c91\d\dax|cw91\d\d|unifi ?ap|\buap\b|aruba.*\bap\b", p) or \
            re.match(r"^(?:ap[0-9a-f]{4}\.|fortiap|fap[-_]?\d)", n):
        return "ap"
    if re.search(r"fortiswitch|^fs-?\d|catalyst|ws-c|c9[2-6]\d\d|nexus|n\dk|sg\d{3}|cbs\d", p):
        return "switch"
    if proto == "lldp":
        c = set(re.sub(r"[^A-Z]", "", caps.upper()))
        if "T" in c:
            return "phone"
        if "W" in c:
            return "ap"
        if "B" in c:
            return "switch"
        return "router" if "R" in c else "host"
    toks = set(caps.split()) | {w for w in re.findall(r"[A-Za-z-]+", caps) if len(w) > 2}
    if toks & {"P", "Phone", "VoIP-Phone"}:
        return "phone"
    if toks & {"S", "Switch"}:
        return "switch"
    if toks & {"R", "Router"}:
        return "router"
    if toks & {"T", "Trans-Bridge", "B", "Source-Route-Bridge"}:
        return "ap"
    return "host"


def _platform(raw: str) -> str:
    return re.sub(r"^cisco\s+(?=\S)", "", re.sub(r"\s+", " ", raw.strip()), flags=re.I)


def _model_from_descr(descr: str) -> str:
    """Модель із System Description (LLDP) — що вдасться витягти коротко."""
    d = " ".join(descr.split())
    for rx in (r"\b(Forti\w+-\w+)", r"\b(WS-[\w-]+)", r"Cisco IOS Software.*?, ([A-Z]+\d[\w-]*) Software",
               r"Cisco IOS.*?\b(Catalyst \d+)", r"Cisco (Nexus)", r"(Cisco IOS)",
               r"Cisco (IP Phone \w+)", r"\b((?:ex|qfx|srx|mx)\d[\w-]+)", r"\b(S\d{4}-[\w-]+)"):
        m = re.search(rx, d)
        if m:
            return m.group(1)
    return d.split(",")[0].split(" Version")[0][:28].strip()


# ── Рядки таблиці MAC ─────────────────────────────────────────────────────────
_TYPES = {"dynamic", "static", "self", "secure", "permanent", "learned", "learn", "system", "management", "igmp",
          "secured", "dynamic/static", "security"}
_OWN_PORT = re.compile(r"^(?:cpu|router|switch|sup-eth\S*|vl(?:an)?\d+|0)$", re.I)


def parse_mac_row(line: str, strict: bool = True):
    """Рядок таблиці MAC будь-якого формату Cisco → (mac, vlan, порт, свій?) або None.
    strict: без заголовка таблиці вимагаємо слово dynamic/static — щоб не чіпати сторонні рядки."""
    toks = line.split()
    i = next((n for n, t in enumerate(toks) if _MAC_RE.match(t)), None)
    if i is None:
        return None
    mac = norm_mac(toks[i])
    before, after = toks[:i], toks[i + 1:]
    types = [t for t in before + after if t.lower() in _TYPES]
    if not types and strict:
        return None
    typ = types[0].lower() if types else ""
    vlan = next((t for t in reversed(before) if re.fullmatch(r"\d{1,4}", t) or t.lower() in ("all", "n/a")), "")
    rest = [t for t in after if t.lower() not in _TYPES]
    if not vlan:                                             # 2900XL: MAC, тип, VLAN, порт
        vlan = next((t for t in rest if re.fullmatch(r"\d{1,4}", t)), "")
        if vlan:
            rest.remove(vlan)
    vlan = vlan if vlan.isdigit() else ""
    if int(mac[1], 16) & 1:                                  # multicast / broadcast
        return None
    joined = " ".join(rest)
    m = re.search(rf"(?:^|\s)({_IF}|port\d+)\s*$", joined, re.I) or \
        re.search(rf"(?:^|\s)({_IF}|port\d+)(?=\s|$)", joined, re.I)
    if m and not re.match(r"vl", m.group(1), re.I):
        return mac, vlan, norm_port(m.group(1)), False
    if typ in ("static", "self", "system", "management") and rest and \
            any(_OWN_PORT.match(t) for t in (rest[0], rest[-1])):
        return mac, vlan, "", True
    if typ == "self":
        return mac, vlan, "", True
    return None


_FORTI_MAC = re.compile(rf"MAC:\s*({_MAC})\s+VLAN:\s*(\d+)\s+(Port|Trunk):\s*(.+?)\s*\((?:port|trunk)-id\s*\d+\)", re.I)

# ── Рядки таблиць сусідів ─────────────────────────────────────────────────────
_CDP_TAIL = r"\s+(\d+)\s+((?:[RTBSHIrPDCMVsd]\s+)*)(\S.*)$"
_CDP_ROW = re.compile(rf"^(\S.*?)\s+({_IF}){_CDP_TAIL}")
_CDP_CONT = re.compile(rf"^({_IF}){_CDP_TAIL}")
_LLDP_TAIL = r"\s+(\d+)\s+(?:((?:[RBTCWPSO],?)+)\s+)?(\S.*)$"
_LLDP_ROW = re.compile(rf"^(\S.*?)\s*({_IF}){_LLDP_TAIL}")
_LLDP_CONT = re.compile(rf"^({_IF}){_LLDP_TAIL}")
_FORTI_LLDP = re.compile(r"^(\S+)\s+(Up|Down)\s+(\S.*?)\s+(\d+|-)\s+([A-Z]+|-)\s+(\S+)\s+(\S.*)$")


def _split_platform_port(rest: str):
    """'WS-C2960X Gig 1/0/1' → ('WS-C2960X', 'Gig 1/0/1'); 'IP Phone Port 1' → ('IP Phone', 'Port 1')."""
    t = rest.split()
    if len(t) >= 2 and t[-1][0].isdigit() and re.fullmatch(r"[A-Za-z][A-Za-z-]*", t[-2]):
        return " ".join(t[:-2]), " ".join(t[-2:])
    return " ".join(t[:-1]), t[-1]


def _cdp_neighbor(dev_id, lport, caps, rest) -> Neighbor:
    platform, rport = _split_platform_port(rest)
    platform = _platform(platform)
    return Neighbor(port=norm_port(lport), name=dev_id.strip(), rport=norm_port(rport), platform=platform,
                    kind=guess_kind(caps, platform, dev_id), proto="cdp")


def _lldp_neighbor(dev_id, lport, caps, rport) -> Neighbor:
    dev_id = dev_id.strip()
    mac = norm_mac(dev_id)
    return Neighbor(port=norm_port(lport), name="" if mac else dev_id, rport=norm_port(rport), mac=mac,
                    kind=guess_kind(caps or "", "", dev_id, "lldp"), proto="lldp", truncated=len(dev_id) >= 20)


def _parse_cdp_detail(block: str):
    dev = re.search(r"^Device[- ]ID:\s*(.+?)\s*$", block, re.M)
    itf = re.search(r"Interface:\s*(\S+?),?\s+Port ID \(outgoing port\):\s*(.+?)\s*$", block, re.M)
    if not dev or not itf:
        return None
    plat = re.search(r"Platform:\s*(.+?)\s*,\s*Capabilities:\s*(.*?)\s*$", block, re.M)
    ip = re.search(r"IP(?:v4)? address:\s*(\d+(?:\.\d+){3})", block, re.I)
    platform = _platform(plat.group(1)) if plat else ""
    return Neighbor(port=norm_port(itf.group(1)), name=dev.group(1), rport=norm_port(itf.group(2)),
                    platform=platform, ip=ip.group(1) if ip else "",
                    kind=guess_kind(plat.group(2) if plat else "", platform, dev.group(1)),
                    proto="cdp", detail=True)


def _parse_lldp_detail(block: str, port: str = ""):
    """Блок LLDP detail: IOS, NX-OS або FortiSwitch (там місцевий порт — у рядку «Neighbor learned on port»)."""
    def val(rx):
        m = re.search(rf"^\s*{rx}\s*:[ \t]*(\S.*?)\s*$", block, re.M | re.I)
        return m.group(1) if m and "not advertised" not in m.group(1).lower() else ""

    port = port or val(r"Local Intf") or val(r"Local Port id")
    chassis = val(r"Chassis id(?:\s*\([^)]*\))?")
    rport = re.sub(r"\s+\(\S+\)$", "", val(r"Port id(?:\s*\([^)]*\))?"))
    name = val(r"System Name")
    if not (chassis or name):
        return None
    m = re.search(r"System Description\s*:[ \t]*(.*?)(?=^\s*(?:Time |System Cap|Enabled|Management|$))", block,
                  re.M | re.S | re.I)
    descr = m.group(1) if m else ""
    if m and not descr.strip():                         # IOS: опис — з наступного рядка
        descr = block[m.end():].strip().split("\n")[0]
    if "not advertised" in descr or re.match(r"\s*(?:Time |System Cap)", descr):
        descr = ""
    platform = val(r"Model") if re.search(r"Manufacturer:\s*Cisco", block) else ""
    platform = platform or _model_from_descr(descr)
    ip = re.search(r"(?:Management Address(?:es)?|Management IP(?: Address)?)\s*:?\s*(?:IPv?4?:\s*)?"
                   r"(\d+(?:\.\d+){3})", block, re.I)
    caps = val(r"Enabled Capabilities") or val(r"System Capabilities")
    if re.search(r"[a-z]{3}", caps):                    # «Bridge, Router» словами
        caps = "".join(w[0].upper() for w in re.findall(r"[A-Za-z]+", caps))
    return Neighbor(port=norm_port(port), name=name, rport=norm_port(rport), platform=platform,
                    ip=ip.group(1) if ip else "", mac=norm_mac(chassis),
                    kind=guess_kind(caps, f"{platform} {descr}", name, "lldp"), proto="lldp", detail=True)


def _smb_table(lines: list, start: int, ruler: str, dev: Device) -> int:
    """Таблиця Small Business (LLDP або CDP): колонки задає рядок із дефісів, довгі клітинки переносяться."""
    spans = [m.span() for m in re.finditer(r"-+", ruler)]
    heads = []
    for ln in reversed(lines[max(0, start - 3):start]):
        if not ln.strip():
            break
        heads.insert(0, ln)
    cols = [" ".join(ln[a:b].strip() for ln in heads if ln[a:b].strip()).lower() for a, b in spans]

    def col(*names):
        return next((i for i, c in enumerate(cols) if any(n in c for n in names)), None)

    c_dev, c_name, c_caps, c_plat = col("device id"), col("system name"), col("capab"), col("platform")
    c_rport = col("port id")
    c_port = next((i for i, c in enumerate(cols) if c == "port" or "local" in c), None)
    if c_port is None or c_dev is None:
        return start
    rows, i = [], start + 1
    while i < len(lines) and lines[i].strip():
        cells = [lines[i][a:(spans[n + 1][0] if n + 1 < len(spans) else None)].strip()
                 for n, (a, _b) in enumerate(spans)]
        first = min(c_port, c_dev)
        if cells[first] and (cells[c_port] or not rows):
            rows.append(cells)
        elif rows:
            rows[-1] = [x + y for x, y in zip(rows[-1], cells)]
        i += 1
    proto = "cdp" if c_plat is not None else "lldp"
    for r in rows:
        name = r[c_name] if c_name is not None else r[c_dev]
        plat = re.sub(r"^cisco(?=[A-Z])", "", _platform(r[c_plat])) if c_plat is not None else ""
        mac = norm_mac(r[c_dev])
        caps = r[c_caps] if c_caps is not None else ""
        dev.neighbors.append(Neighbor(
            port=norm_port(r[c_port]), name=name if not norm_mac(name) else "",
            rport=norm_port(r[c_rport]) if c_rport is not None else "", platform=plat, mac=mac,
            kind=guess_kind(caps, plat, name, proto), proto=proto))
    return i - 1


def _parse_section(cmd: str, lines: list, dev: Device, device_by_name):
    """Скінченний автомат по рядках: стан перемикають заголовки таблиць, тож команда в записі не обов'язкова."""
    state = "mac" if re.search(r"mac[- ]?(?:addr|tab)", cmd, re.I) else ""
    pending, block, fport, trunk, po = "", [], "", "", ""

    def flush():
        nonlocal block
        if block:
            text = "\n".join(block)
            nb = _parse_cdp_detail(text) if state == "cdpd" else _parse_lldp_detail(text, fport)
            if nb:
                (dev.neighbors if nb.port else dev.portless).append(nb)
        block = []

    i = -1
    while i + 1 < len(lines):
        i += 1
        raw = lines[i].rstrip()
        s = raw.strip()
        if not s:
            if block:
                block.append("")
            continue
        low = s.lower()

        # інший керований FortiSwitch у виводі з FortiGate
        m = re.match(r"^Managed Switch\s*:\s*(\S+)", s) or re.match(r"^([A-Z][A-Z0-9]{15})\s*:?(?:\s+\d+\s*:?)?$", s)
        if m:
            flush()
            dev = device_by_name(m.group(1))
            dev.vendor = "FortiSwitch"
            if re.match(r"^S[0-9A-Z]{15}$", m.group(1)):
                dev.serial = dev.serial or m.group(1)
            continue

        # заголовки
        new = None
        if re.match(r"^device[- ]id\s+local", low):
            new = "cdp" if "platform" in low else "lldp"
        elif re.match(r"^portname\s+status", low):
            new = "flldp"
        elif re.match(r"^group\s+port-channel", low):
            new = "ether"
        elif low.startswith("switch trunk information"):
            new = "ftrunk"
        elif low.startswith("multicast entries"):
            new = "skip"
        elif "unicast entries" in low or re.search(r"mac address\b.*(?:type|port|table)|destination address\s+address type",
                                                   low):
            new = "mac"
        if new:
            flush()
            state, pending = new, ""
            continue
        if re.match(r"^-{3,}(?:\s+-{2,})+$", s) and state != "mac":
            head = " ".join(lines[max(0, i - 3):i]).lower()
            if "device id" in head:
                flush()
                i = _smb_table(lines, i, raw, dev)
                state = ""
                continue

        # блоки detail
        m = re.match(r"^Neighbor learned on port (\S+)", s)
        if m:
            flush()
            state, fport, block = "lldpd", m.group(1), [raw]
            continue
        if re.match(r"^Device[- ]ID:", s):
            flush()
            state, fport, block = "cdpd", "", [raw]
            continue
        if re.match(r"^(?:Local Intf|Chassis id)\s*:", s, re.I) and not (state == "lldpd" and fport and block):
            if state != "lldpd" or not block or low.startswith("local intf") or \
                    any(re.match(r"\s*Chassis id\s*:", b, re.I) for b in block):
                flush()
                state, fport, block = "lldpd", "", []
            block.append(raw)
            continue

        # таблиця MAC FortiSwitch не потребує заголовка
        m = _FORTI_MAC.search(s)
        if m:
            mac, port = norm_mac(m.group(1)), m.group(4).strip()
            dev.vendor = dev.vendor or "FortiSwitch"
            if port == "internal":
                dev.own.add(mac)
            elif not int(mac[1], 16) & 1:
                dev.add_mac(mac, port, m.group(2))
                if m.group(3).lower() == "trunk":
                    dev.lag.setdefault("\0" + port, port)      # знаємо, що це транк, хоч і без складу
            continue

        if state == "cdp":
            m = _CDP_CONT.match(s)
            if m and pending:
                dev.neighbors.append(_cdp_neighbor(pending, *m.group(1, 3, 4)))
                pending = ""
                continue
            m = _CDP_ROW.match(s)
            if m:
                dev.neighbors.append(_cdp_neighbor(*m.group(1, 2, 4, 5)))
                pending = ""
            else:
                pending = s
        elif state == "lldp":
            m = _LLDP_CONT.match(s)
            if m and pending:
                dev.neighbors.append(_lldp_neighbor(pending, m.group(1), m.group(3), m.group(4)))
                pending = ""
                continue
            m = _LLDP_ROW.match(s)
            if m:
                dev.neighbors.append(_lldp_neighbor(m.group(1), m.group(2), m.group(4), m.group(5)))
                pending = ""
            else:
                pending = s
        elif state == "flldp":
            m = _FORTI_LLDP.match(s)
            if m and m.group(2) == "Up" and not (m.group(3) == "-" and m.group(7) == "-"):
                nm = "" if m.group(3) == "-" else m.group(3)
                dev.vendor = dev.vendor or "FortiSwitch"
                dev.neighbors.append(Neighbor(port=m.group(1), name=nm, rport=norm_port(m.group(7)),
                                              mac=norm_mac(m.group(7)),
                                              kind=guess_kind(m.group(5).replace("-", ""), "", nm, "lldp"),
                                              proto="lldp"))
        elif state == "ether":
            m = re.match(r"^\d+\s+(Po\d+)\(", s)
            po = m.group(1) if m else po
            if po:
                for p in re.findall(rf"({_IF})\([A-Za-z]+\)", s):
                    if norm_port(p) != po:
                        dev.lag[norm_port(p)] = po
        elif state == "ftrunk":
            m = re.match(r"^Trunk Name:\s*(\S+)", s, re.I)
            if m:
                trunk = m.group(1)
            m = re.match(r"^Trunk MAC:\s*(\S+)", s, re.I)
            if m and norm_mac(m.group(1)):
                dev.own.add(norm_mac(m.group(1)))
            m = re.match(r"^(port\d+|\w+\d+)\s+(?:\d+ days|BLOCK|DOWN|\d+:)", s, re.I)
            if m and trunk:
                dev.lag[m.group(1)] = trunk
        elif state in ("cdpd", "lldpd"):
            block.append(raw)
        if state in ("", "mac", "ether", "cdpd", "lldpd"):
            row = parse_mac_row(s, strict=state != "mac")
            if row:
                mac, vlan, port, own = row
                if own:
                    if not _is_shared_mac(mac):
                        dev.own.add(mac)
                else:
                    dev.add_mac(mac, port, vlan)
    flush()


def _parse_device_facts(text: str, dev: Device, inventory=None, config=None):
    """Модель, серійник, власні MAC, а якщо у файлі є конфіг — ще й описи та режими портів."""
    for m in re.finditer(rf"^\s*(?:Base ethernet MAC Address|System MAC Address|Burn in MAC|MAC Address)\s*:\s*({_MAC})",
                         text, re.M | re.I):
        dev.own.add(norm_mac(m.group(1)))
    if inventory:
        inv = inventory(text)
        dev.model, dev.serial = dev.model or inv["model"], dev.serial or inv["serial"]
    m = re.search(r"^Version:\s*(Forti\S+)", text, re.M)
    if m:
        dev.model = m.group(1)
    if not config or not re.search(r"^\s*interface \S|^\s*config (?:system interface|switch (?:interface|physical-port))",
                                   text, re.M):
        return
    parsed = config(text)
    dev.ip = dev.ip or parsed.get("mgmt_ip", "")
    for i in parsed["interfaces"]:
        port = norm_port(i["name"])
        dev.ports[port] = {"desc": i["description"].strip('"'), "mode": i["mode"], "vlan": i["access_vlan"],
                           "trunk": i["trunk_vlans"], "shutdown": i["shutdown"], "ip": i["ip_address"]}
        m = re.search(r"^(\S+) member$", i["notes"], re.M)
        if m:
            dev.lag[port] = norm_port(m.group(1))


def parse_captures(files: list, inventory=None, config=None) -> list:
    """[(назва, текст)] → [Device]. Той самий hostname у різних файлах зливається в один пристрій.
    inventory / config — parse_version_inventory і parse_config з main (необов'язкові)."""
    merged = {}
    for fname, text in files:
        for dev in parse_text(text, fname, inventory, config):
            if dev.key in merged:
                merged[dev.key].merge(dev)
            else:
                merged[dev.key] = dev
    return list(merged.values())


def parse_text(text: str, fallback: str, inventory=None, config=None) -> list:
    """Один файл або вставка → пристрої, чиї виводи там є. fallback — ім'я, коли його немає в тексті."""
    text = clean_terminal(text)
    sections = split_sections(text)
    names = list(dict.fromkeys(n for n, _c, _l in sections if n))
    if len(names) == 1:
        default = names[0]
    else:
        m = re.search(r"^\s*hostname\s+(\S+)", text, re.M) or re.search(r'^\s*set hostname\s+"?([^"\n]+)"?', text, re.M) \
            or re.search(r"^System Name:\s+(\S+)", text, re.M)
        default = m.group(1).strip() if m and not names else fallback
    devices = {}

    def get(name):
        if name.lower() in _DEFAULT_NAMES:
            name = fallback                                   # кілька різних «Switch» не мають злитися
        return devices.setdefault(name_key(name), Device(name=name, sources=[fallback]))

    facts = defaultdict(list)
    for name, cmd, lines in sections:
        dev = get(name or default)
        _parse_section(cmd, lines, dev, get)
        facts[dev.key] += lines
    for key, lines in facts.items():
        _parse_device_facts("\n".join(lines), devices[key], inventory, config)
    for d in devices.values():
        d.name = short_name(d.name) or fallback
    return [d for d in devices.values() if d.has_data()]


# ═════════════════════════════════════════════════════════════════════════════
#  ПОБУДОВА СХЕМИ
# ═════════════════════════════════════════════════════════════════════════════

NET_KINDS = ("switch", "router", "firewall", "unknown")


@dataclass
class Node:
    id: str
    name: str
    kind: str = "switch"
    model: str = ""
    ip: str = ""
    dev: object = None           # Device, якщо його виводи завантажено
    hidden_macs: int = 0         # скільки MAC за ним видно, коли самого пристрою в нас немає
    hint: str = ""               # опис порту, за яким він знайшовся
    named: bool = True


@dataclass
class Edge:
    a: str
    b: str
    pa: list = field(default_factory=list)       # фізичні порти на боці a
    pb: list = field(default_factory=list)
    lag_a: str = ""
    lag_b: str = ""
    src: str = "cdp"             # cdp | lldp | isl | mac
    sure: bool = True


@dataclass
class PortUse:
    """Що видно на одному порту завантаженого комутатора (для сторінки пристрою)."""
    port: str
    desc: str = ""
    macs: list = field(default_factory=list)     # [(mac, [vlan, …])]
    nodes: list = field(default_factory=list)    # id сусідів
    uplink: bool = False


@dataclass
class Topology:
    nodes: dict
    edges: list
    ports: dict                  # id пристрою → [PortUse]
    notes: list


def _rank(port) -> int:
    """Наскільки «справжня» назва порту: None < MAC < довільний текст < назва інтерфейсу."""
    if not port:
        return -1
    if norm_mac(port) or re.fullmatch(r"[0-9A-Fa-f]{12}(?::P\d)?", port):
        return 0
    return 2 if re.fullmatch(rf"{_IF}|port\d+|wan\d*|internal\d*|lan\d*|dmz|[xa]\d+", port, re.I) else 1


def infer_facing(da: Device, db: Device):
    """Якими портами da і db дивляться один на одного, судячи лише з таблиць MAC.

    Якщо a — порт da у бік db, а b — порт db у бік da, то для кожної спільної адреси:
      · пристрій «позаду» db: da бачить його на a, а db — на якомусь іншому порту;
      · пристрій «позаду» da: навпаки;
      · пристрій між ними: обидва бачать його на a і b.
    Спільна адреса, яку видно і не на a, і не на b, означає, що пару вибрано неправильно.
    Повертає (порт_a | None, порт_b | None, скільки адрес між ними, чи певні ми).
    """
    pa_of = {m: next(iter(p)) for m, p in da.fdb.items() if len(p) == 1}
    pb_of = {m: next(iter(p)) for m, p in db.fdb.items() if len(p) == 1}
    own_a = Counter(pa_of[m] for m in db.own if m in pa_of)        # порт da, на якому видно сам db
    own_b = Counter(pb_of[m] for m in da.own if m in pb_of)
    fix_a = own_a.most_common(1)[0][0] if own_a else None
    fix_b = own_b.most_common(1)[0][0] if own_b else None

    cnt = Counter((pa_of[m], pb_of[m]) for m in pa_of.keys() & pb_of.keys())
    total = sum(cnt.values())
    row, col = Counter(), Counter()
    for (p, q), n in cnt.items():
        row[p] += n
        col[q] += n
    best = None
    for a in ([fix_a] if fix_a else list(row)):
        for b in ([fix_b] if fix_b else list(col)):
            both = cnt[(a, b)]
            behind_b, behind_a = row[a] - both, col[b] - both
            neither = total - behind_a - behind_b - both
            if neither > total * 0.1:
                continue
            strong = (behind_b > 0 or bool(own_a)) and (behind_a > 0 or bool(own_b))
            score = (strong, -neither, min(behind_a, behind_b), -both)
            if best is None or score > best[0]:
                best = (score, a, b, both, strong)
    if best and best[4]:
        return best[1], best[2], best[3], True
    if fix_a and fix_b:
        return fix_a, fix_b, cnt[(fix_a, fix_b)], True

    # видно лише з одного боку: клієнти da з різних його портів зібрані на одному порту db (чи навпаки)
    def one_sided(first):
        groups = defaultdict(set)
        for (p, q) in cnt:
            groups[q if first else p].add(p if first else q)
        good = [k for k, v in groups.items() if len(v) >= 2]
        return good[0] if len(good) == 1 else None
    a, b = fix_a or one_sided(False), fix_b or one_sided(True)
    if a and b:
        return None, None, 0, False                            # суперечливо — краще промовчати
    return a, b, 0, False


class _DSU(dict):
    def find(self, x):
        self.setdefault(x, x)
        while self[x] != x:
            self[x] = self[self[x]]
            x = self[x]
        return x

    def union(self, a, b):
        self[self.find(a)] = self.find(b)


def build(devices: list, many: int = 4) -> Topology:
    """Зібрати схему. many — від скількох MAC на порту без CDP/LLDP вважати, що там ще один комутатор."""
    nodes, notes = {}, []
    owner = {}                                                 # MAC → id пристрою
    for d in devices:
        kind = "switch" if d.fdb or d.vendor == "FortiSwitch" else guess_kind("S", d.model, d.name)
        nodes[d.key] = Node(d.key, d.name, kind, d.model or ("FortiSwitch" if d.vendor == "FortiSwitch" else ""),
                            d.ip, d)
        for m in d.own:
            owner[m] = d.key
    by_serial = {d.serial.lower(): d.key for d in devices if d.serial}

    # ── 1. CDP / LLDP ─────────────────────────────────────────────────────────
    records = []                                               # [a, порт_a, b, порт_b, src, sure]
    on_port = defaultdict(list)                                # (id, порт) → [(id сусіда, порт сусіда)]

    def record(a, pa, b, pb, src, sure=True):
        for r in records:
            if {r[0], r[2]} != {a, b}:
                continue
            i, j = (1, 3) if r[0] == a else (3, 1)
            if pa and r[i] == pa and (_rank(pb) < 2 or _rank(r[j]) < 2 or r[j] == pb):
                if _rank(pb) > _rank(r[j]):
                    r[j] = pb
                return
            if _rank(pb) > 0 and r[j] == pb and _rank(r[i]) < 1:
                r[i] = pa or r[i]
                return
        records.append([a, pa, b, pb, src, sure])

    def resolve(dev, nb):
        if nb.mac and nb.mac in owner:
            return owner[nb.mac]
        key = name_key(nb.name)
        here = on_port[(dev.key, nb.port)]
        if key in _DEFAULT_NAMES:
            key = f"{key}@{dev.key}:{nb.port}"
        if key in by_serial:
            return by_serial[key]
        if key and key not in nodes and nb.truncated:
            similar = [k for k in nodes if k.startswith(key)]
            if len(similar) == 1:
                return similar[0]
        if key and key in nodes:
            return key
        for nid, rport in here:                                # CDP і LLDP назвали той самий пристрій по-різному
            if nodes[nid].dev is None and (not key or (rport and rport == nb.rport)
                                           or nodes[nid].kind == nb.kind == "phone"):
                return nid
        if not key:
            key = nb.mac or f"?{dev.key}:{nb.port}"
        label = short_name(nb.name) or (vendor(nb.mac) if nb.mac else "") or "Невідомий сусід"
        nodes[key] = Node(key, label, nb.kind, named=bool(nb.name))
        return key

    for d in devices:                                          # detail без порту доповнює таблицю
        for x in d.portless:
            for nb in d.neighbors:
                if x.name and name_key(x.name).startswith(name_key(nb.name) or "\0"):
                    nb.platform, nb.ip, nb.mac = nb.platform or x.platform, nb.ip or x.ip, nb.mac or x.mac

    todo = [(d, nb) for d in devices for nb in d.neighbors]
    todo.sort(key=lambda t: (t[1].truncated, not t[1].name, t[1].proto, not t[1].detail))
    for d, nb in todo:
        nid = resolve(d, nb)
        if nid == d.key:
            continue
        n = nodes[nid]
        if nb.mac:
            owner.setdefault(nb.mac, nid)
        n.model = n.model if n.model and n.model != "FortiSwitch" else nb.platform or n.model
        n.ip = n.ip or nb.ip
        if n.dev is not None and not n.dev.fdb and n.dev.vendor != "FortiSwitch":
            n.kind = nb.kind if nb.kind in NET_KINDS else n.kind
        elif n.dev is None and n.kind == "host" and nb.kind != "host":
            n.kind = nb.kind
        elif n.dev is None and nb.kind == "firewall":
            n.kind = "firewall"
        if (nid, nb.rport) not in on_port[(d.key, nb.port)]:
            on_port[(d.key, nb.port)].append((nid, nb.rport))
        record(d.key, nb.port, nid, nb.rport or None, nb.proto)

    def lag_of(nid, port):
        d = nodes[nid].dev
        return d.lag_of(port) if d and port else port

    # ── 2. auto-ISL: транк FortiSwitch названо закінченням серійника сусіда ───
    for d in devices:
        for trunk in sorted(set(d.lag.values())):
            m = re.match(r"^(\w{8,})-\d+$", trunk)
            tail = (m.group(1) if m else trunk).lower()
            peer = next((o.key for o in devices if o is not d and
                         (o.key == tail or (m and (o.serial.lower().endswith(tail) or o.key.endswith(tail))))), None)
            if peer and not any(lag_of(d.key, p) == trunk for r in records if {r[0], r[2]} == {d.key, peer}
                                for p in ((r[1],) if r[0] == d.key else (r[3],))):
                records.append([d.key, trunk, peer, None, "isl", True])

    def pair_loose_ends():
        """A каже «мій p1 → B:?», B каже «мій q1 → A:?» — це один лінк."""
        pairs = {frozenset((r[0], r[2])) for r in records}
        for pair in pairs:
            if len(pair) != 2:
                continue
            a, b = sorted(pair)
            mine = [r for r in records if {r[0], r[2]} == {a, b}]
            for r in mine:
                if r[0] != a:
                    r[0], r[1], r[2], r[3] = r[2], r[3], r[0], r[1]
            left = sorted((r for r in mine if _rank(r[1]) > 0 >= _rank(r[3])), key=lambda r: port_sort_key(r[1]))
            right = sorted((r for r in mine if _rank(r[3]) > 0 >= _rank(r[1])), key=lambda r: port_sort_key(r[3]))
            same_lags = len({lag_of(a, r[1]) for r in left}) == 1 == len({lag_of(b, r[3]) for r in right})
            if left and right and (len(left) == len(right) or same_lags):
                for x, y in zip(left, right):
                    x[3] = y[3]
                    records.remove(y)
    pair_loose_ends()

    # ── 3. Таблиці MAC ────────────────────────────────────────────────────────
    def net_ports():
        """Порти, за якими вже відомо інший мережевий пристрій: (id, порт або LAG) → {id сусідів}."""
        out = defaultdict(set)
        for a, pa, b, pb, _s, _q in records:
            if nodes[b].kind in NET_KINDS and pa:
                out[(a, lag_of(a, pa))].add(b)
            if nodes[a].kind in NET_KINDS and pb:
                out[(b, lag_of(b, pb))].add(a)
        return out

    with_fdb = [d for d in devices if d.fdb]
    facing, sure_pairs, weak = {}, [], []
    for i, da in enumerate(with_fdb):
        for db in with_fdb[i + 1:]:
            a, b, between, ok = infer_facing(da, db)
            if a:
                facing[(da.key, db.key)] = a
            if b:
                facing[(db.key, da.key)] = b
            if ok:
                sure_pairs.append((da, db, a, b, between))
            elif a or b:
                weak.append((da, db, a, b))

    # Po / trunk без відомого складу: якщо за ним видно B, а CDP бачить B на портах без MAC — це члени
    for d in devices:
        used_ports = {p for ports in d.fdb.values() for p in ports}
        loose = [p for p in used_ports if re.match(r"^Po\d", p) or "\0" + p in d.lag]
        loose = [p for p in loose if not any(v == p and not k.startswith("\0") for k, v in d.lag.items())]
        groups = defaultdict(list)
        for a, pa, b, pb, _s, _q in records:
            me, port, peer = (a, pa, b) if a == d.key else (b, pb, a)
            if me == d.key and port and nodes[peer].kind in NET_KINDS and port not in used_ports and port not in d.lag \
                    and not re.match(r"^Po\d", port):
                groups[peer].append(port)
        for po in sorted(loose, key=port_sort_key):
            peer = next((k for k in groups if facing.get((d.key, k)) == po), None)
            if peer is None and len(loose) == 1:
                multi = [k for k, v in groups.items() if len(v) > 1]
                peer = multi[0] if len(multi) == 1 else None
            if peer:
                for p in groups.pop(peer):
                    d.lag[p] = po
            elif not d.lag or not any(r for r in records if po in (r[1], r[3]) and d.key in (r[0], r[2])):
                notes.append(f"{d.name}: невідомо, які порти входять у {po} — додайте "
                             + ("diagnose switch trunk list" if d.vendor == "FortiSwitch"
                                else "show etherchannel summary"))

    single = {d.key: {m: next(iter(p)) for m, p in d.fdb.items() if len(p) == 1} for d in with_fdb}

    def in_middle(c, da, db, a, b):
        """Чи стоїть c між da і db: обидва бачать його (або те, що бачить він) саме цими портами.
        Якщо сам c дивиться на обох одним портом — він не між ними, а поруч, на спільному сегменті."""
        ca, cb = facing.get((c.key, da.key)), facing.get((c.key, db.key))
        if ca and ca == cb:
            return False
        fa, fb = facing.get((da.key, c.key)), facing.get((db.key, c.key))
        if (fa and fa != a) or (fb and fb != b):
            return False
        if fa and fb:
            return True
        ma, mb = single[da.key], single[db.key]
        return any(ma.get(m) == a and mb.get(m) == b for m in single[c.key])

    known = net_ports()
    cand = []
    for da, db, a, b, between in sure_pairs:
        if known.get((da.key, a)) or known.get((db.key, b)):
            continue
        middle = any(in_middle(c, da, db, a, b) for c in with_fdb if c is not da and c is not db)
        if not middle:                                         # між ними немає відомого нам комутатора
            cand.append((da, db, a, b, between))
    for da, db, a, b, between in cand:
        records.append([da.key, a, db.key, b, "mac", True])
    between_of = {frozenset(((da.key, a), (db.key, b))): n for da, db, a, b, n in cand}

    # один кінець упирається в сусіда, якого знаємо лише з CDP: другий комутатор — десь за ним
    known = net_ports()
    for da, db, a, b, _n in sure_pairs:
        for x, px, y, py in ((da, a, db, b), (db, b, da, a)):
            via = [v for v in known.get((x.key, px), ()) if nodes[v].dev is None]
            if len(via) == 1 and not known.get((y.key, py)):
                records.append([via[0], None, y.key, py, "mac", False])
                known[(y.key, py)].add(via[0])

    # ── 4. Записи → ребра; спільний сегмент трьох і більше пристроїв = невидимий комутатор ─
    dsu = _DSU()

    def pnode(nid, port, peer, pport):
        if not port or _rank(port) == 0 or (nodes[nid].dev is None and nodes[nid].kind == "firewall"):
            return nid, f"?{peer}:{lag_of(peer, pport)}"        # HA-пара фаєрволів має однакові імена й порти
        return nid, lag_of(nid, port)

    keyed = []
    for r in records:
        a, b = pnode(r[0], r[1], r[2], r[3]), pnode(r[2], r[3], r[0], r[1])
        dsu.union(a, b)
        keyed.append((r, a, b))
    comps = defaultdict(list)
    for r, a, b in keyed:
        comps[dsu.find(a)].append((r, a, b))

    edges = []

    def ports_edge(recs, first):
        a = first
        b = next(x for r in recs for x in (r[0], r[2]) if x != a)
        pa, pb = [], []
        for r in recs:
            p, q = (r[1], r[3]) if r[0] == a else (r[3], r[1])
            if p and _rank(p) > 0 and p not in pa:
                pa.append(p)
            if q and _rank(q) > 0 and q not in pb:
                pb.append(q)
        la = {lag_of(a, p) for p in pa} - set(pa)
        lb = {lag_of(b, p) for p in pb} - set(pb)
        # LAG без відомого складу сам стоїть замість порту
        return Edge(a, b, pa, pb, next(iter(la), ""), next(iter(lb), ""),
                    recs[0][4], all(r[5] for r in recs))

    unknown_no = 0
    for recs in comps.values():
        members = list(dict.fromkeys(n for _r, a, b in recs for n in (a, b)))
        ids = list(dict.fromkeys(n[0] for n in members))
        net = [i for i in ids if nodes[i].kind != "phone" and nodes[i].named]
        between = sum(between_of.get(frozenset((a, b)), 0) for _r, a, b in recs)
        if len(ids) == 2 and between < 2:
            e = ports_edge([r for r, _a, _b in recs], recs[0][0][0])
            edges.append(e)
            continue
        if len(ids) > 2 and len(net) < 3 and between < 2:      # телефон + ПК за ним — не окремий комутатор
            for i in ids:
                mine = [r for r, _a, _b in recs if i in (r[0], r[2])]
                peers = {x for r in mine for x in (r[0], r[2])} - {i}
                if len(peers) == 1 and (nodes[i].dev is None or len(ids) == 2):
                    edges.append(ports_edge(mine, next(iter(peers))))
            continue
        unknown_no += 1
        uid = f"?u{unknown_no}"
        nodes[uid] = Node(uid, "Невідомий комутатор", "unknown", named=True)
        for nid, port in members:
            real = [p for r, a, b in recs for n, p in ((a, r[1]), (b, r[3])) if n == (nid, port) and _rank(p) > 0]
            real = list(dict.fromkeys(real))
            lag = {lag_of(nid, p) for p in real} - set(real)
            edges.append(Edge(uid, nid, [], real, "", next(iter(lag), ""), recs[0][0][4], True))

    # ── 5. Слабкі здогади — лише щоб приєднати те, що лишилося осторонь ───────
    comp = _DSU()
    for e in edges:
        comp.union(e.a, e.b)
    used = {(n, lag_of(n, p)) for e in edges for n, ps in ((e.a, e.pa), (e.b, e.pb)) for p in ps
            if nodes[e.b if n == e.a else e.a].kind in NET_KINDS}
    for da, db, a, b in weak:
        if comp.find(da.key) != comp.find(db.key) and (da.key, a) not in used and (db.key, b) not in used:
            edges.append(Edge(da.key, db.key, [a] if a else [], [b] if b else [], src="mac", sure=False))
            comp.union(da.key, db.key)
            used |= {(da.key, a), (db.key, b)}

    # ── 6. Що на портах: кінцеві пристрої, точки, невідомі комутатори ─────────
    links = defaultdict(set)                                    # (id, порт або LAG) → {id з того боку}
    for e in edges:
        for p in e.pa:
            links[(e.a, lag_of(e.a, p))].add(e.b)
        for p in e.pb:
            links[(e.b, lag_of(e.b, p))].add(e.a)
    ports, edge_macs, behind = {}, set(), defaultdict(set)
    for d in with_fdb + [d for d in devices if not d.fdb]:
        table = defaultdict(lambda: defaultdict(set))
        for mac, pp in d.fdb.items():
            for p, vl in pp.items():
                table[d.lag_of(p)][mac] |= vl
        names = set(table) | {p for n, p in links if n == d.key}
        uses = []
        for p in sorted(names, key=port_sort_key):
            peers = sorted(links.get((d.key, p), ()))
            uplink = any(nodes[x].kind in NET_KINDS for x in peers)
            phys = sorted((k for k, v in d.lag.items() if v == p and not k.startswith("\0")), key=port_sort_key)
            desc = d.ports.get(p, {}).get("desc", "") or \
                next((d.ports[k]["desc"] for k in phys if d.ports.get(k, {}).get("desc")), "")
            macs = sorted((m, sorted(v - {""}, key=int)) for m, v in table.get(p, {}).items())
            uses.append(PortUse(p, desc, macs, peers, uplink))
            if uplink:
                for x in peers:
                    if nodes[x].dev is None:
                        behind[x] |= {m for m, _v in macs}
                        nodes[x].hint = nodes[x].hint or desc
            else:
                edge_macs |= {m for m, _v in macs}
        ports[d.key] = uses

    for d in with_fdb:
        for u in ports[d.key]:
            if u.uplink or len(u.macs) < many or any(nodes[x].kind != "phone" for x in u.nodes):
                continue
            vms = sum(m.startswith(_VM_OUI) for m, _v in u.macs)
            uid = f"?{d.key}:{u.port}"
            virt = vms >= len(u.macs) * 0.6
            nodes[uid] = Node(uid, "Гіпервізор?" if virt else "Невідомий комутатор", "host" if virt else "unknown",
                              hint=u.desc, hidden_macs=len(u.macs))
            phys = sorted((k for k, v in d.lag.items() if v == u.port and not k.startswith("\0")), key=port_sort_key)
            edges.append(Edge(d.key, uid, phys or [u.port], [], u.port if phys else "", src="mac", sure=True))
            u.nodes.append(uid)
    for x, macs in behind.items():
        nodes[x].hidden_macs = len(macs - edge_macs - set(owner))

    # ── 7. Підказки ───────────────────────────────────────────────────────────
    linked = {n for e in edges for n in (e.a, e.b)}
    lonely = [d.name for d in devices if d.key not in linked]
    if lonely and len(devices) > 1:
        notes.append("Не знайдено, до чого під'єднано: " + ", ".join(lonely)
                     + " — допоможе show cdp neighbors або show lldp neighbors з цих пристроїв")
    absent = sorted(n.name for n in nodes.values() if n.dev is None and n.kind == "switch")
    if absent:
        notes.append("Видно в CDP/LLDP, але їхніх виводів немає: " + ", ".join(absent[:12])
                     + (f" і ще {len(absent) - 12}" if len(absent) > 12 else ""))
    if any(not e.sure for e in edges):
        notes.append("Пунктир — здогад за таблицями MAC, його варто перевірити")
    return Topology(nodes, edges, ports, list(dict.fromkeys(notes)))


def looks_like_capture(text: str) -> bool:
    """Чи є у файлі виводи для схеми (таблиця MAC, CDP, LLDP), а не лише конфіг."""
    return any(d.fdb or d.neighbors for d in parse_text(text, "x"))


def device_status(d: Device) -> str:
    """Рядок під назвою файлу: що з нього вдалося взяти."""
    parts = []
    if d.fdb:
        parts.append(f"MAC: {len(d.fdb)}")
    for proto in ("cdp", "lldp"):
        n = len({(x.port, name_key(x.name) or x.mac) for x in d.neighbors if x.proto == proto})
        if n:
            parts.append(f"{proto.upper()}: {n}")
    lags = len({v for k, v in d.lag.items() if not k.startswith("\0")})
    if lags:
        parts.append(f"LAG: {lags}")
    if d.ports:
        parts.append(f"порти з конфігу: {len(d.ports)}")
    return "  ·  ".join(parts) or "нічого для схеми не знайдено"
