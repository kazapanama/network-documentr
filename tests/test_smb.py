"""
Tests for Cisco Small Business (SG/SF 200–550, CBS) support: detection, parser, audit, web hints.
"""
import textwrap

from audit import (
    run_audit, report_text, smb_info, smb_blocks, smb_canon_iface, smb_ports, smb_range_cmds, web_hint,
)
from main import parse_config, parse_version_inventory, read_file_safe, classify_interfaces, format_load_status

SG350 = read_file_safe("examples/cisco-sg350.txt")

# Серія 300 (прошивка 1.x): імена малими літерами, типовий режим порту — trunk; усе налаштовано як слід,
# окрім запасного порту gi2
SG300 = textwrap.dedent("""\
    config-file-header
    switch-a1
    v1.4.11.5 / R800_NIK_1_4_220_026
    CLI v1.0
    set system mode switch
    file SSD indicator encrypted
    @
    ssd-control-start
    ssd config
    ssd file passphrase control unrestricted
    no ssd file integrity control
    ssd-control-end cb0a3fdb1f3a1af4e4430033719968c0
    !
    vlan database
    vlan 10,20
    exit
    hostname switch-a1
    no ip http server
    management access-list ADM
    permit ip-source 10.0.0.0 mask 255.255.255.0
    exit
    management access-class ADM
    logging host 10.0.0.5
    username netadmin password encrypted 0f4d0db3668dd58c privilege 15
    ip ssh server
    snmp-server community Xk9qPz ro 10.0.0.5 view Default
    clock timezone EET +2
    sntp server 10.0.0.1 poll
    errdisable recovery cause stp-bpdu-guard
    banner login #Authorized access only#
    !
    interface vlan 10
     name MGMT
     ip address 10.0.10.2 255.255.255.0
    !
    interface gigabitethernet1
     description PC
     switchport mode access
     switchport access vlan 20
     spanning-tree bpduguard enable
    !
    interface gigabitethernet2
     description spare
    !
    interface gigabitethernet10
     description Uplink
     switchport trunk allowed vlan add 10,20
     switchport trunk native vlan 10
    !
    interface Port-channel1
     description to-core
     switchport trunk allowed vlan add 10,20
     switchport trunk native vlan 10
    !
    exit
    ip default-gateway 10.0.10.1
""")


def audit(text):
    return run_audit(text, parse_config(text))


class TestDetection:
    def test_header(self):
        assert smb_info(SG350) == {"fw": "2.5.5.47", "gen": 2, "header": True}
        assert smb_info(SG300)["gen"] == 1

    def test_fragment_by_markers(self):
        info = smb_info("vlan database\nvlan 10\nexit\ninterface gigabitethernet1\n switchport mode access\n")
        assert info == {"fw": "", "gen": 1, "header": False}

    def test_ios_and_fortinet_are_not_smb(self):
        assert smb_info(read_file_safe("examples/cisco-access-switch.txt")) is None
        assert smb_info(read_file_safe("examples/fortigate.conf")) is None
        assert smb_info("interface Vlan10\n ip address 10.0.0.1 255.255.255.0\n") is None

    def test_canon_iface(self):
        assert smb_canon_iface("gigabitethernet1") == "GigabitEthernet1"
        assert smb_canon_iface("gi1/0/12") == "GigabitEthernet1/0/12"
        assert smb_canon_iface("fa7") == "FastEthernet7"
        assert smb_canon_iface("te1/0/1") == "TenGigabitEthernet1/0/1"
        assert smb_canon_iface("vlan 10") == "Vlan10"
        assert smb_canon_iface("Port-Channel 1") == "Port-channel1"
        assert smb_canon_iface("oob") == "oob"

    def test_blocks(self):
        b = dict(smb_blocks(SG300))
        assert b["vlan database"] == ["vlan 10,20"]
        assert b["management access-list ADM"] == ["permit ip-source 10.0.0.0 mask 255.255.255.0"]
        assert b["interface gigabitethernet2"] == ["description spare"]
        assert "ip default-gateway 10.0.10.1" in b      # глобальний рядок після останнього інтерфейсу
        assert "exit" not in b

    def test_ports_and_range(self):
        names = ["GigabitEthernet1", "GigabitEthernet2", "GigabitEthernet5", "Port-channel1"]
        assert smb_ports(names) == "gi1-2, gi5, po1"
        assert smb_range_cmds(names, ["shutdown"]) == "interface range gi1-2,gi5,po1\n shutdown"
        assert smb_range_cmds(["GigabitEthernet9"], ["shutdown"]) == "interface gi9\n shutdown"
        assert smb_range_cmds(["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"], ["x"]) == "interface range gi1/0/1-2\n x"


class TestParser:
    def test_gen2(self):
        p = parse_config(SG350)
        assert p["hostname"] == "SW-OFFICE-2"
        assert p["mgmt_ip"] == "192.168.1.254"
        by = {i["name"]: i for i in p["interfaces"]}
        assert by["GigabitEthernet1"]["mode"] == "access" and by["GigabitEthernet1"]["access_vlan"] == "10"
        assert by["GigabitEthernet5"]["mode"] == "access"            # типовий режим 2.x
        assert by["GigabitEthernet23"]["mode"] == "trunk"
        assert by["GigabitEthernet24"]["trunk_vlans"] == "10,20,99"
        assert by["Vlan1"]["iface_class"] == "logical" and by["Vlan1"]["row_kind"] == "vlan"
        physical, logical = classify_interfaces(p["interfaces"])
        assert len(physical) == 7 and len(logical) == 5

    def test_gen2_port_security(self):
        by = {i["name"]: i for i in parse_config(SG350)["interfaces"]}
        assert "PortSec max:1 violation:discard" in by["GigabitEthernet4"]["notes"]
        assert by["GigabitEthernet3"]["port_security_max"] == "2"

    def test_vlans_from_database_with_names(self):
        vlans = {v["id"]: v for v in parse_config(SG350)["vlans"]}
        assert list(vlans) == ["10", "20", "77", "99"]
        assert vlans["10"]["name"] == "USERS" and vlans["77"]["name"] == "OLD-PROJECT"
        assert vlans["77"]["used"] is True          # транк gi23 без списку несе всі VLAN

    def test_gen1_default_mode_is_trunk(self):
        p = parse_config(SG300)
        by = {i["name"]: i for i in p["interfaces"]}
        assert by["GigabitEthernet1"]["mode"] == "access"
        assert by["GigabitEthernet2"]["mode"] == "trunk"
        assert by["GigabitEthernet10"]["trunk_vlans"] == "10,20" and by["GigabitEthernet10"]["native_vlan"] == "10"
        assert by["Port-channel1"]["row_kind"] == "po"
        assert p["mgmt_ip"] == "10.0.10.2"
        assert "Po: 1" in format_load_status(p) and "VLAN: 1" in format_load_status(p)

    def test_inventory_without_commas(self):
        text = 'NAME: "1"  DESCR: "SG250-26 26-Port Gigabit Smart Switch"\nPID: SG250-26-K9  VID: V02  SN: PSZ12345ABC\n'
        assert parse_version_inventory(text) == {"model": "SG250-26-K9", "serial": "PSZ12345ABC"}

    def test_inventory_ios_format_still_works(self):
        text = "PID: WS-C2960X-48TS-L , VID: V05  , SN: FOC1234X5YZ\n"
        assert parse_version_inventory(text) == {"model": "WS-C2960X-48TS-L", "serial": "FOC1234X5YZ"}


class TestAuditGen2:
    rep = audit(SG350)

    def test_platform(self):
        assert self.rep.platform == "smb"
        assert self.rep.vendor == "Cisco Small Business 2.5.5.47"
        assert "Display Mode" in self.rep.web_note

    def test_expected_codes(self):
        expected = {
            "telnet-enabled", "snmp-default-community", "http-server", "mgmt-no-acl", "session-no-timeout",
            "default-user", "snmp-no-acl", "no-ntp", "no-syslog", "no-banner", "no-default-gateway",
            "access-vlan1", "access-no-bpduguard", "trunk-all-vlans", "trunk-native1", "portsec-not-enabled",
            "access-no-portsec", "no-description", "vlan-undefined", "svi-vlan1", "no-errdisable-recovery",
        }
        assert expected == self.rep.codes(), expected ^ self.rep.codes()

    def test_no_ios_only_checks(self):
        assert not {"port-dtp", "trunk-dtp", "port-empty", "ssh-v1", "vty-no-acl", "no-timezone",
                    "ssh-disabled"} & self.rep.codes()

    def test_ports(self):
        assert self.rep.get("access-vlan1").where == ["gi5"]
        assert self.rep.get("access-no-bpduguard").where == ["gi1, gi3-5"]
        assert self.rep.get("trunk-all-vlans").where == ["gi23"]
        assert self.rep.get("trunk-native1").where == ["gi23-24"]
        assert self.rep.get("portsec-not-enabled").where == ["gi3"]
        assert self.rep.get("access-no-portsec").where == ["gi1-2, gi5"]
        assert self.rep.get("no-description").where == ["gi3"]
        assert self.rep.get("vlan-undefined").where == ["VLAN 30: gi4"]

    def test_fix_uses_smb_syntax(self):
        assert self.rep.get("access-no-bpduguard").fix == "interface range gi1,gi3-5\n spanning-tree bpduguard enable"
        assert "port security max <N>" in self.rep.get("access-no-portsec").fix
        assert self.rep.get("vlan-undefined").fix == "vlan database\n vlan 30\n exit"
        assert self.rep.get("telnet-enabled").fix == "no ip telnet server"
        assert self.rep.get("http-server").fix.startswith("ip http secure-server\nno ip http server")

    def test_console_only_timeout_is_low(self):
        f = self.rep.get("session-no-timeout")
        assert f.sev == "low" and f.where == ["line console"]

    def test_port_security_in_use_keeps_category_on(self):
        assert "portsec" not in self.rep.default_off

    def test_notes(self):
        assert any("типовими налаштуваннями" in s for s in self.rep.skipped)

    def test_every_finding_has_web_hint(self):
        missing = [f.code for f in self.rep.findings if not f.web]
        assert missing == []

    def test_web_hints_for_new_gui(self):
        assert self.rep.get("telnet-enabled").web.startswith("Security → TCP/UDP Services")
        assert self.rep.get("access-no-portsec").web.startswith("Security → Port Security")
        assert "Native VLAN ID" in self.rep.get("trunk-native1").web
        assert "IPv4 Static Routes" in self.rep.get("no-default-gateway").web

    def test_report_text_has_web_section(self):
        txt = report_text(self.rep, "SW-OFFICE-2")
        assert "   У вебінтерфейсі:\n      Security → TCP/UDP Services" in txt
        assert "Display Mode" in txt


class TestAuditGen1:
    rep = audit(SG300)

    def test_only_spare_port_flagged(self):
        assert self.rep.filtered().codes() == {"access-vlan1", "access-no-bpduguard"}
        assert self.rep.get("access-vlan1").where == ["gi2"]
        assert self.rep.get("access-no-bpduguard").where == ["gi2"]

    def test_trunk_without_list_is_not_all_vlans_on_1x(self):
        assert "trunk-all-vlans" not in self.rep.codes()

    def test_port_security_unused_is_off_by_default(self):
        assert "portsec" in self.rep.default_off
        assert self.rep.get("access-no-portsec").where == ["gi1-2"]
        assert "access-no-portsec" not in self.rep.filtered().codes()

    def test_web_hints_for_old_gui(self):
        text = SG300.replace("ip default-gateway 10.0.10.1\n", "").replace("sntp server 10.0.0.1 poll\n", "")
        rep = audit(text)
        assert rep.get("no-default-gateway").web.startswith("Administration → Management Interface")
        assert "Clock Source: SNTP" in rep.get("no-ntp").web
        assert "Running → Startup" in rep.web_note

    def test_global_findings(self):
        text = SG300.replace("no ip http server\n", "").replace("ip ssh server\n", "") \
                    .replace("management access-class ADM\n", "").replace("clock timezone EET +2\n", "") \
                    .replace("hostname switch-a1\n", "hostname switch1a2b3c\nno spanning-tree\n"
                                                     "no passwords complexity enable\n") \
                    .replace("snmp-server community Xk9qPz ro 10.0.0.5 view Default",
                             "encrypted snmp-server community 7Hb6xWsaKS rw view Default")
        codes = audit(text).codes()
        assert {"http-server", "ssh-disabled", "mgmt-no-acl", "no-timezone", "default-hostname", "stp-disabled",
                "no-password-complexity", "snmp-rw", "snmp-no-acl"} <= codes
        assert "snmp-default-community" not in codes      # зашифровану назву не вгадуємо


class TestFragment:
    def test_no_header_skips_globals(self):
        text = "interface gigabitethernet1\n switchport mode access\n!\ninterface vlan 1\n ip address 10.0.0.2 255.255.255.0\n"
        rep = audit(text)
        assert rep.platform == "smb"
        assert not {"no-ntp", "http-server", "mgmt-no-acl"} & rep.codes()
        assert "access-vlan1" in rep.codes()
        assert any("config-file-header" in s for s in rep.skipped)

    def test_unknown_generation_shows_both_paths(self):
        assert web_hint("smb", "trunk-native1", 0).count("\n") == 1
        assert web_hint("smb", "trunk-native1", 1) != web_hint("smb", "trunk-native1", 2)
        assert web_hint("ios", "vty-telnet") == ""
