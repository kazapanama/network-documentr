"""Режим «Схема»: розбір таблиць MAC / CDP / LLDP, побудова зв'язків, розкладка й запис .vsdx."""
import random
import re
import zipfile
from pathlib import Path

import pytest
from lxml import etree

import main
import topo_draw
import topology as T
from netsim import Net, random_net
from vsdx import write_vsdx

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "topology"


def dev(text, name="SW"):
    ds = T.parse_text(text, name, main.parse_version_inventory, main.parse_config)
    return ds[0] if ds else None


def table(d):
    return {(T.fmt_mac(m), p, v) for m, pp in d.fdb.items() for p, vv in pp.items() for v in vv}


# ── дрібниці ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [
    ("GigabitEthernet1/0/1", "Gi1/0/1"), ("Gig 1/0/1", "Gi1/0/1"), ("gi1/0/1", "Gi1/0/1"), ("Ten 1/1/1", "Te1/1/1"),
    ("TwentyFiveGigE1/0/1", "Twe1/0/1"), ("TwoGigabitEthernet1/0/5", "Tw1/0/5"), ("Port-channel15", "Po15"),
    ("Ethernet1/3", "Eth1/3"), ("eth0", "eth0"), ("port23", "port23"), ("wan1", "wan1"), ("Port 1", "Port 1"), ("", "")])
def test_norm_port(raw, want):
    assert T.norm_port(raw) == want


def test_compress_ports():
    assert T.compress_ports(["Gi1/0/50", "Gi1/0/49", "Te1/1/1"]) == "Gi1/0/49-50, Te1/1/1"
    assert T.compress_ports(["port5", "port6", "wan"]) == "port5-6, wan"


def test_name_key_strips_domain_and_serial():
    assert T.name_key("SW-Core.corp.local") == T.name_key("sw-core(FOC123)") == "sw-core"
    assert T.name_key("10.0.0.1") == "10.0.0.1"
    assert T.name_key("AP0011.2233.4455") != T.name_key("AP0011.2233.9999")


def test_vendor_lookup():
    assert T.vendor("00:0b:82:00:00:01".replace(":", "")) == "Grandstream"
    assert T.vendor("e81cba000001") == "Fortinet"
    assert T.vendor("da0000000001") == "випадковий MAC"


# ── таблиці MAC різних платформ ───────────────────────────────────────────────

MAC_TABLES = {
    "ios": ("""          Mac Address Table
Vlan    Mac Address       Type        Ports
----    -----------       --------    -----
 All    0100.0ccc.cccc    STATIC      CPU
   1    28af.fd99.82c7    STATIC      Vl1
  10    0011.2233.4455    DYNAMIC     Gi1/0/7
  10    0011.2233.4456    DYNAMIC     Po1
""", {("00:11:22:33:44:55", "Gi1/0/7", "10"), ("00:11:22:33:44:56", "Po1", "10")}, 1),
    "6500": ("""Legend: * - primary entry
  vlan   mac address     type    learn     age              ports
------+----------------+--------+-----+----------+--------------------------
*  777  0000.30a3.0167    static  No           -   Router
   666  30a3.30a3.a1c3   dynamic  Yes       1200   Te1/30
""", {("30:a3:30:a3:a1:c3", "Te1/30", "666")}, 1),
    "4500": ("""Unicast Entries
 vlan     mac address     type        protocols               port
---------+---------------+--------+---------------------+-------------------------
  10      0002.d180.67fb   dynamic ip,ipx,assigned,other Port-channel15
2099      deed.feed.fabd    static ip,ipx,assigned,other Switch
Multicast Entries
   1      ffff.ffff.ffff   system Gi1/13,Gi1/14
""", {("00:02:d1:80:67:fb", "Po15", "10")}, 1),
    "2900xl": ("""Non-static Address Table:
Destination Address  Address Type  VLAN  Destination Port
-------------------  ------------  ----  --------------------
0010.0de0.e289       Dynamic          1  FastEthernet0/1
""", {("00:10:0d:e0:e2:89", "Fa0/1", "1")}, 0),
    "nxos": ("""     VLAN       MAC Address       Type     age    Secure  NTFY     Ports
------------+-----------------+----------+-------+------+------+------------------
G    100      5087.89a1.de75     static     -        F      F    sup-eth1(R)
*    145        000e.000e.000e   dynamic    0        F      F    Eth1/10
""", {("00:0e:00:0e:00:0e", "Eth1/10", "145")}, 1),
    "sg300": ("""Flags: I - Internal usage VLAN
    Vlan          Mac Address         Port       Type
------------ --------------------- ---------- ----------
     1         00:08:32:0f:00:61       0         self
    300        00:1d:9c:a1:46:86      gi7      dynamic
""", {("00:1d:9c:a1:46:86", "Gi7", "300")}, 1),
    "fortiswitch": ("""S108EP # diagnose switch mac-address list
MAC: 90:6c:ac:1a:a7:b0  VLAN: 2 Port: port4(port-id 4)
  Flags: 0x00000041 [ hit dynamic ]
MAC: 70:4c:a5:27:b4:5c  VLAN: 4094 Trunk: FGT-PRIMARY(trunk-id 0)
  Flags: 0x000000c1 [ hit trunk dynamic ]
MAC: e8:1c:ba:3a:e1:a6  VLAN: 4094 Port: internal(port-id 11)
Total Displayed: 3
""", {("90:6c:ac:1a:a7:b0", "port4", "2"), ("70:4c:a5:27:b4:5c", "FGT-PRIMARY", "4094")}, 1),
}


@pytest.mark.parametrize("fmt", MAC_TABLES)
def test_mac_table_formats(fmt):
    text, want, own = MAC_TABLES[fmt]
    d = dev(text)
    assert table(d) == want
    assert len(d.own) == own


def test_mac_rows_without_header():
    assert table(dev("  10    0011.2233.4455    DYNAMIC     Gi0/1")) == {("00:11:22:33:44:55", "Gi0/1", "10")}


def test_config_and_arp_lines_are_not_mac_rows():
    assert T.parse_mac_row(" switchport port-security mac-address sticky 0011.2233.4455") is None
    assert T.parse_mac_row("Internet  10.0.0.1   5   0011.2233.4455  ARPA   Vlan10") is None


def test_pager_garbage_is_removed():
    text = ("SW1#show mac address-table\r\nVlan    Mac Address       Type        Ports\r\n"
            " --More-- \x08\x08\x08\x08\x08\x08\x08\x08\x08         \x08\x08\x08\x08\x08\x08\x08\x08\x08"
            "  10    0011.2233.4455    DYNAMIC     Gi0/1\r\n--More--\r         \r"
            "  10    0011.2233.4456    DYNAMIC     Gi0/2\r\nSW1#")
    d = dev(text)
    assert d.name == "SW1" and len(d.fdb) == 2


# ── сусіди ────────────────────────────────────────────────────────────────────

def nbs(d):
    return [(n.port, n.name, n.rport, n.kind) for n in d.neighbors]


def test_cdp_table_with_wrapped_names():
    d = dev("""Device ID        Local Intrfce     Holdtme    Capability  Platform  Port ID
SW-ACC-01.some.example.com
                 Ten 1/1/1         148             R S I  C9300-24U Ten 1/1/2
SEP04FE7F689D33  Gig 1/0/2         125             H P M  IP Phone  Port 1
AP-1             Gig 1/0/45        158             T B I  AIR-CAP35 Gig 0
esx1             Gig 1/0/46        158               S    VMware ES vmnic4
fw-old           Gig 1/0/47        158               R    ASA5516   Gig 0/1

Total cdp entries displayed : 5""")
    assert nbs(d) == [("Te1/1/1", "SW-ACC-01.some.example.com", "Te1/1/2", "switch"),
                      ("Gi1/0/2", "SEP04FE7F689D33", "Port 1", "phone"), ("Gi1/0/45", "AP-1", "Gi0", "ap"),
                      ("Gi1/0/46", "esx1", "vmnic4", "host"), ("Gi1/0/47", "fw-old", "Gi0/1", "firewall")]


def test_cdp_detail():
    d = dev("""Device ID: desktop-switch
Entry address(es):
  IP address: 10.1.1.2
Platform: cisco WS-C2960-8TC-L,  Capabilities: Switch IGMP
Interface: GigabitEthernet1/0/16,  Port ID (outgoing port): GigabitEthernet0/1
Holdtime : 164 sec
-------------------------
Device ID:dc-lf03(SAL19069XXX)
    IPv4 Address: 10.1.100.226
Platform: N9K-C9372TX, Capabilities: Router Switch IGMP
Interface: Ethernet1/1, Port ID (outgoing port): Ethernet1/2
""")
    assert nbs(d) == [("Gi1/0/16", "desktop-switch", "Gi0/1", "switch"), ("Eth1/1", "dc-lf03(SAL19069XXX)", "Eth1/2", "switch")]
    assert [(n.ip, n.platform) for n in d.neighbors] == [("10.1.1.2", "WS-C2960-8TC-L"), ("10.1.100.226", "N9K-C9372TX")]


def test_lldp_table_ios_including_glued_name():
    d = dev("""Device ID           Local Intf     Hold-time  Capability      Port ID
S2                  Fa0/13         120        B               Gi0/13
long_name_swt.josh-vGi0/2          120        R               Gi0/0
Polycom VVX 500     Gi1/0/2        120        T               0004.f2d1.2222
no-caps             Gi1/0/7        120                        Gi0/1
""")
    assert nbs(d) == [("Fa0/13", "S2", "Gi0/13", "switch"), ("Gi0/2", "long_name_swt.josh-v", "Gi0/0", "router"),
                      ("Gi1/0/2", "Polycom VVX 500", "0004.f2d1.2222", "phone"), ("Gi1/0/7", "no-caps", "Gi0/1", "host")]
    assert d.neighbors[1].truncated


def test_lldp_detail_ios():
    d = dev("""------------------------------------------------
Local Intf: Gi1/0/1
Chassis id: 94f1.2879.5555
Port id: Gi0/24
Port Description: uplink
System Name: SW-X.corp.local

System Description:
Cisco IOS Software, C2960X Software (C2960X-UNIVERSALK9-M), Version 15.2(4)E7

Time remaining: 97 seconds
System Capabilities: B,R
Enabled Capabilities: B
Management Addresses:
    IP: 192.168.1.81
""")
    n = d.neighbors[0]
    assert (n.port, n.name, n.rport, n.kind, n.platform, n.ip, n.mac) == \
        ("Gi1/0/1", "SW-X.corp.local", "Gi0/24", "switch", "C2960X", "192.168.1.81", "94f128795555")


def test_lldp_detail_without_local_port_enriches_table():
    text = """SW1#show lldp neighbors
Device ID           Local Intf     Hold-time  Capability      Port ID
SW-X                Gi1/0/1        120        B               Gi0/24
SW1#show lldp neighbors detail
Chassis id: 94f1.2879.5555
Port id: Gi0/24
System Name: SW-X.corp.local
System Description:
Cisco IOS Software, C2960X Software, Version 15.2
Management Addresses:
    IP: 192.168.1.81
SW1#"""
    t = T.build([dev(text)])
    assert (t.nodes["sw-x"].model, t.nodes["sw-x"].ip) == ("C2960X", "192.168.1.81")


def test_lldp_small_business_wrapped_cells():
    d = dev("""TP - Two Ports MAC Relay; S - S-VLAN; C - C-VLAN; O - Other

  Port        Device ID        Port ID       System Name    Capabilities  TTL
--------- ----------------- ------------- ----------------- ------------ -----
gi10      f8:b1:56:ac:07:64 f8:b1:56:ac:0                        O       3482
                            7:64
gi21      28:6f:7f:0b:75:a0      Gi0      Fjallarodgardsfor      B        105
                                          skola-AP03
""")
    assert nbs(d) == [("Gi10", "", "f8:b1:56:ac:07:64", "host"), ("Gi21", "Fjallarodgardsforskola-AP03", "Gi0", "switch")]


def test_fortiswitch_lldp_summary_and_trunks():
    d = dev("""S108EP # get switch lldp neighbors-summary
Portname    Status   Device-name                 TTL   Capability  MED-type  Port-ID
__________  _______  __________________________  ____  __________  ________  _______
port1       Down     -                           -     -           -         -
port2       Up       FortiAP-423E                120   BRW         -         e8:1c:ba:96:19:78
port5       Up       FGT-PRIMARY                 120   BR          -         internal6
port6       Up       FGT-PRIMARY                 120   BR          -         internal5
S108EP # diagnose switch trunk list
Switch Trunk Information, primary-Channel
Trunk Name: FLINK
Mode:  lacp-active (auto-isl)
Trunk MAC: E8:1C:BA:3A:E1:AB
Active Port  Up  Time
___________  ________________________
 port5       1 days,1 hours,12 mins,21 secs
 port6       1 days,1 hours,12 mins,24 secs
S108EP # """)
    assert nbs(d) == [("port2", "FortiAP-423E", "e8:1c:ba:96:19:78", "ap"), ("port5", "FGT-PRIMARY", "internal6", "firewall"),
                      ("port6", "FGT-PRIMARY", "internal5", "firewall")]
    assert d.lag == {"port5": "FLINK", "port6": "FLINK"}
    e = next(e for e in T.build([d]).edges if "fgt-primary" in (e.a, e.b))
    assert sorted(e.pa + e.pb) == ["internal5", "internal6", "port5", "port6"] and "FLINK" in (e.lag_a, e.lag_b)


def test_managed_fortiswitches_from_fortigate_and_isl_trunk_name():
    text = """FGT-LAB # diagnose switch-controller switch-info mac-table
Managed Switch : Core-1   0
MAC: d6:6a:6d:a6:5a:67  VLAN: 111 Trunk: 4EPTF18003538-0(trunk-id 4)
Managed Switch : S224EPTF18003538   0
MAC: d6:6a:6d:a6:5a:67  VLAN: 111 Port: port6(port-id 6)
FGT-LAB # """
    ds = T.parse_text(text, "x")
    assert [d.name for d in ds] == ["Core-1", "S224EPTF18003538"]
    t = T.build(ds)
    assert len(t.edges) == 1 and t.edges[0].src == "isl"


def test_etherchannel_summary():
    d = dev("""SW1#show etherchannel summary
Group  Port-channel  Protocol    Ports
------+-------------+-----------+-----------------------------------------------
1      Po1(SU)         LACP      Te6/4(P)       Te3/5(P)       Te9/4(P)
                                 Te5/5(P)
13     Po13(SU)        LACP      Te2/8(P)
SW1#show cdp neighbors
Device ID        Local Intrfce     Holdtme    Capability  Platform  Port ID
B                Ten 6/4           148             R S I  C9300-24U Ten 1/1/2
SW1#""")
    assert d.lag == {"Te6/4": "Po1", "Te3/5": "Po1", "Te9/4": "Po1", "Te5/5": "Po1", "Te2/8": "Po13"}


def test_several_devices_in_one_log_and_merge_by_hostname():
    net = Net(1).switch("A").switch("B").hosts("A", 2).hosts("B", 3)
    one = net.show_mac("A") + net.show_mac("B")
    ds = T.parse_captures([("log", one), ("later", "A#show lldp neighbors\nDevice ID           Local Intf     Hold-time  "
                                                   "Capability      Port ID\nX                   Gi0/9          120        B               Gi0/1\nA#")])
    assert [(d.name, len(d.fdb), len(d.neighbors)) for d in ds] == [("A", 2, 1), ("B", 3, 0)]


def test_default_hostname_does_not_merge_different_files():
    row = "Switch#show mac address-table\n  10    0011.2233.445{}    DYNAMIC     Gi0/1\nSwitch#"
    assert len(T.parse_captures([("floor1", row.format(1)), ("floor2", row.format(2))])) == 2


# ── побудова схеми ────────────────────────────────────────────────────────────

def links(t):
    return {frozenset(((e.a, tuple(e.pa)), (e.b, tuple(e.pb)))) for e in t.edges}


def truth(net):
    return {frozenset(((a.lower(), (pa,)), (b.lower(), (pb,)))) for a, pa, b, pb in net.links}


@pytest.mark.parametrize("seed", range(12))
def test_links_from_mac_tables_only(seed):
    net = random_net(seed, 3 + seed)
    t = T.build(T.parse_captures([(s, net.show_mac(s)) for s in net.sw]), many=99)
    assert links(t) == truth(net)
    assert all(e.src == "mac" for e in t.edges)


def test_no_invented_links_when_some_macs_aged_out():
    wrong = 0
    for seed in range(20):
        net = random_net(seed, 8)
        t = T.build(T.parse_captures([(s, net.show_mac(s, seen=0.85)) for s in net.sw]), many=99)
        wrong += len({x for x in links(t)} - truth(net))
    assert wrong == 0


def test_mac_links_work_across_vendors():
    net = Net(3).switch("CISCO").switch("FORTI").hosts("CISCO", 5).hosts("FORTI", 5)
    net.link("CISCO", "Gi1/0/48", "FORTI", "Gi1/0/24")
    t = T.build(T.parse_captures([("a", net.show_mac("CISCO")), ("b", net.forti_mac("FORTI"))]), many=99)
    assert links(t) == {frozenset((("cisco", ("Gi1/0/48",)), ("forti", ("port24",))))}


def test_missing_core_becomes_one_unknown_switch():
    net = Net(4).switch("CORE").hosts("CORE", 3)
    for i in range(4):
        net.switch(f"ACC{i}").hosts(f"ACC{i}", 5).link("CORE", f"Gi1/0/{40 + i}", f"ACC{i}", "Gi1/0/48")
    t = T.build(T.parse_captures([(s, net.show_mac(s)) for s in net.sw if s != "CORE"]), many=99)
    unknown = [n.id for n in t.nodes.values() if n.kind == "unknown"]
    assert len(unknown) == 1
    assert {e.b if e.a == unknown[0] else e.a for e in t.edges} == {"acc0", "acc1", "acc2", "acc3"}


@pytest.mark.parametrize("seed", range(8))
def test_cdp_and_mac_agree(seed):
    """CDP ввімкнено на половині комутаторів: разом мають дати ту саму мережу без подвійних ліній."""
    net = random_net(seed, 9)
    files = [(s, net.show_mac(s) + (net.show_cdp(s) if i % 2 else "")) for i, s in enumerate(net.sw)]
    assert links(T.build(T.parse_captures(files), many=99)) == truth(net)


def test_cdp_seen_from_both_sides_is_one_link():
    net = random_net(3, 6)
    assert links(T.build(T.parse_captures([(s, net.show_cdp(s)) for s in net.sw]))) == truth(net)


def test_port_channel_members_guessed_from_cdp_and_mac():
    net = Net(5).switch("A").switch("B").hosts("A", 4).hosts("B", 4)
    net.link("A", "Po1", "B", "Po7")
    cdp = "{0}#show cdp neighbors\nDevice ID        Local Intrfce     Holdtme    Capability  Platform  Port ID\n" \
          "{1}                Gig 1/0/49        148             R S I  C9300-24U Gig 1/0/51\n" \
          "{1}                Gig 1/0/50        148             R S I  C9300-24U Gig 1/0/52\n{0}#\n"
    t = T.build(T.parse_captures([("a", net.show_mac("A") + cdp.format("A", "B")), ("b", net.show_mac("B"))]), many=99)
    assert len(t.edges) == 1
    e = t.edges[0]
    assert {e.lag_a, e.lag_b} == {"Po1", "Po7"} or "Po1" in (e.lag_a, e.lag_b)
    assert ["Gi1/0/49", "Gi1/0/50"] in (e.pa, e.pb)


def test_unmanaged_switch_and_hypervisor_by_mac_count():
    rows = [f"  10    00aa.bb00.00{i:02d}    DYNAMIC     Gi0/1" for i in range(5)]
    rows += [f"  50    0050.5600.00{i:02d}    DYNAMIC     Gi0/2" for i in range(5)]
    rows += ["  10    00aa.bb00.0099    DYNAMIC     Gi0/3"]
    ds = T.parse_captures([("SW", "\n".join(rows))])
    t = T.build(ds, many=4)
    assert sorted((n.kind, n.name) for n in t.nodes.values() if n.dev is None) == \
        [("host", "Гіпервізор?"), ("unknown", "Невідомий комутатор")]
    assert len(T.build(ds, many=9).nodes) == 1


def test_phone_with_pc_behind_it_is_not_a_switch():
    d = """SW1#show cdp neighbors
Device ID        Local Intrfce     Holdtme    Capability  Platform  Port ID
SEP04FE7F689D33  Gig 1/0/2         125             H P M  IP Phone  Port 1
SW1#show mac address-table
  10    0011.2233.4455    DYNAMIC     Gi1/0/2
  20    04fe.7f68.9d33    DYNAMIC     Gi1/0/2
SW1#"""
    t = T.build([dev(d)])
    assert {n.kind for n in t.nodes.values()} == {"switch", "phone"}


def test_ha_firewall_pair_is_not_a_shared_segment():
    row = "{0}#show lldp neighbors\nDevice ID           Local Intf     Hold-time  Capability      Port ID\n" \
          "FGT-HA              Gi1/0/1        120        B,R             port1\n{0}#\n"
    t = T.build(T.parse_captures([("a", row.format("A")), ("b", row.format("B"))]))
    assert sorted(t.nodes) == ["a", "b", "fgt-ha"] and len(t.edges) == 2


def test_descriptions_come_from_running_config():
    text = """SW1#show running-config
hostname SW1
interface GigabitEthernet1/0/5
 description Printer 2F
 switchport access vlan 10
SW1#show mac address-table
  10    0011.2233.4455    DYNAMIC     Gi1/0/5
SW1#"""
    t = T.build([dev(text)])
    assert t.ports["sw1"][0].desc == "Printer 2F"
    page = topo_draw.make_pages(t)[0]
    assert any(b.title == "Printer 2F" for b in page.boxes)


# ── розкладка й файл ──────────────────────────────────────────────────────────

def mesh(seed):
    """Випадкова мережа з кільцями, подвійними лінками, точками й фаєрволами."""
    r = random.Random(seed)
    n = r.randint(1, 22)
    nodes = {f"n{i}": T.Node(f"n{i}", f"SW-{i:02d}", r.choice(["switch"] * 6 + ["firewall", "router", "ap", "host", "unknown"]))
             for i in range(n)}
    edges, port = [], {k: 0 for k in nodes}

    def join(a, b):
        for k in (a, b):
            port[k] += 1
        edges.append(T.Edge(a, b, [f"Gi1/0/{port[a]}"], [f"Gi1/0/{port[b]}"] if r.random() < .8 else [],
                            "Po1" if r.random() < .1 else "", "", r.choice(["cdp", "mac"]), r.random() < .9))
    hub = r.random() < .4
    for i in range(1, n):
        if r.random() < .95:
            join(f"n{0 if hub and r.random() < .8 else r.randrange(i)}", f"n{i}")
    for _ in range(r.randint(0, 6)):
        a, b = r.randrange(n), r.randrange(n)
        if a != b:
            join(f"n{a}", f"n{b}")
    return T.Topology(nodes, edges, {}, [])


@pytest.mark.parametrize("seed", range(60))
def test_layout_has_no_overlaps_and_wires_meet_their_ports(seed):
    t = mesh(seed)
    p = topo_draw.overview(t)
    assert len(p.boxes) == len(t.nodes) and len(p.wires) == len(t.edges)
    eps = 1e-6
    for i, a in enumerate(p.boxes):
        assert a.x >= 0 and a.y >= 0 and a.x + a.w <= p.w + eps and a.y + a.h <= p.h + eps
        for b in p.boxes[i + 1:]:
            assert a.x + a.w <= b.x + eps or b.x + b.w <= a.x + eps or a.y + a.h <= b.y + eps or b.y + b.h <= a.y + eps, \
                (a.title, b.title)
        for k, c in enumerate(a.chips):
            for d in a.chips[k + 1:]:
                assert c.side != d.side or c.x + c.w <= d.x + eps or d.x + d.w <= c.x + eps or \
                    c.y + c.h <= d.y + eps or d.y + d.h <= c.y + eps, (a.title, c.text, d.text)
    for w in p.wires:
        assert w.pts[0] == pytest.approx(w.ca.anchor) and w.pts[-1] == pytest.approx(w.cb.anchor)
        for (x1, y1), (x2, y2) in zip(w.pts, w.pts[1:]):         # лінія не проходить крізь чужі блоки
            for b in p.boxes:
                if b not in (w.a, w.b):
                    assert max(x1, x2) <= b.x + eps or min(x1, x2) >= b.x + b.w - eps or \
                        max(y1, y2) <= b.y + eps or min(y1, y2) >= b.y + b.h - eps, (w.a.title, w.b.title, b.title)


def example():
    files = [(f.stem, main.read_file_safe(str(f))) for f in sorted(EXAMPLES.glob("*.txt"))]
    return T.build(T.parse_captures(files, main.parse_version_inventory, main.parse_config))


def test_example_network():
    t = example()
    got = {frozenset((e.a, e.b)): e.src for e in t.edges}
    assert got[frozenset(("sw-core", "sw-acc-01"))] == "cdp"
    assert got[frozenset(("sw-core", "s124fptf23004921"))] == "lldp"
    assert got[frozenset(("sw-core", "sg-warehouse"))] == "mac"
    assert got[frozenset(("sw-acc-02", "sw-lab"))] == "mac"
    assert t.nodes["fgt-edge"].kind == "firewall" and len(got) == 11


def test_vsdx_package(tmp_path):
    pages = topo_draw.make_pages(example(), hide=("phone",))
    out = tmp_path / "net & co.vsdx"
    write_vsdx(pages, str(out))
    ns = {"v": "http://schemas.microsoft.com/office/visio/2012/main"}
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert "visio/windows.xml" in names                     # без нього Visio не відкриває файл
        assert sum(bool(re.fullmatch(r"visio/pages/page\d+\.xml", n)) for n in names) == len(pages) == 7
        for n in names:
            etree.fromstring(z.read(n))
        for i, p in enumerate(pages, 1):
            root = etree.fromstring(z.read(f"visio/pages/page{i}.xml"))
            ids = [s.get("ID") for s in root.iter("{%s}Shape" % ns["v"])]
            assert len(ids) == len(set(ids))
            points = {(s.get("ID"), f"Connections.X{k}") for s in root.iter("{%s}Shape" % ns["v"])
                      for k in range(1, len(s.findall("v:Section[@N='Connection']/v:Row", ns)) + 1)}
            glue = root.findall("v:Connects/v:Connect", ns)
            assert len(glue) == 2 * len(p.wires)
            assert all((c.get("ToSheet"), c.get("ToCell")) in points for c in glue)


def test_page_names_are_unique_and_text_is_escaped(tmp_path):
    t = T.Topology({k: T.Node(k, "A<&>\"B") for k in "xy"}, [T.Edge("x", "y", ["Gi0/1"], ["Gi0/2"])], {}, [])
    p = topo_draw.overview(t)
    write_vsdx([p, p], str(tmp_path / "x.vsdx"))
    with zipfile.ZipFile(tmp_path / "x.vsdx") as z:
        names = re.findall(r'<Page ID="\d" NameU="([^"]+)"', z.read("visio/pages/pages.xml").decode())
        assert len(set(names)) == 2
        assert "A&lt;&amp;&gt;" in z.read("visio/pages/page1.xml").decode()


def test_looks_like_capture():
    assert T.looks_like_capture(MAC_TABLES["ios"][0])
    assert not T.looks_like_capture((EXAMPLES.parent / "cisco-access-switch.txt").read_text(encoding="utf-8"))


def test_cdp_small_business_table_with_ruler():
    """Лінійка з дефісів під «Device ID  Local…» означає колонки Small Business, а не рядки IOS."""
    d = dev("""SG-1#show cdp neighbors
  Device ID        Local     Adv  Time To Capability   Platform         Port ID
                 Interface   Ver  Live
------------------ --------- ---- ------- ---------- ------------ -------------------
SW-CORE.corp.local gi28       2    150       S I     cisco        GigabitEthernet1/0/
                                                     C9300-48P    10
SG-1#""")
    assert nbs(d) == [("Gi28", "SW-CORE.corp.local", "Gi1/0/10", "switch")]
    assert d.neighbors[0].platform == "C9300-48P"


def test_cheatsheet_commands_are_pasteable():
    import cheatsheet
    for s in cheatsheet.SHEETS:
        cmds = s.commands().splitlines()
        assert cmds and not any("<" in c or "→" in c for c in cmds)
        assert all(T.re.match(T._CMD, c) for c in cmds)
