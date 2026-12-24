"""Іграшкова мережа для тестів: дерево комутаторів, хости на портах → виводи show mac / cdp, як їх дав би пристрій."""
import random


class Net:
    def __init__(self, seed=0):
        self.r = random.Random(seed)
        self.sw = {}                 # ім'я → {порт: ("sw", сусід, його порт) | ("host", mac, vlan)}
        self.links = []              # (a, порт_a, b, порт_b)

    def switch(self, name):
        self.sw[name] = {}
        return self

    def mac(self):
        return "00" + "".join(self.r.choice("0123456789abcdef") for _ in range(10))

    def link(self, a, pa, b, pb):
        self.sw[a][pa] = ("sw", b, pb)
        self.sw[b][pb] = ("sw", a, pa)
        self.links.append((a, pa, b, pb))
        return self

    def hosts(self, name, n, vlan=10, first=1):
        for i in range(n):
            self.sw[name][f"Gi1/0/{first + i}"] = ("host", self.mac(), vlan)
        return self

    def _hosts_behind(self, name, came_from):
        out = []
        for port, what in self.sw[name].items():
            if what[0] == "host":
                out.append((what[1], what[2]))
            elif what[1] != came_from:
                out += self._hosts_behind(what[1], name)
        return out

    def fdb(self, name, seen=1.0):
        rows = []
        for port, what in self.sw[name].items():
            hs = [(what[1], what[2])] if what[0] == "host" else self._hosts_behind(what[1], name)
            rows += [(vlan, mac, port) for mac, vlan in hs if self.r.random() < seen]
        return rows

    def show_mac(self, name, seen=1.0):
        dot = lambda m: f"{m[:4]}.{m[4:8]}.{m[8:]}"
        out = [f"{name}#show mac address-table", "          Mac Address Table",
               "-------------------------------------------", "",
               "Vlan    Mac Address       Type        Ports", "----    -----------       --------    -----",
               " All    0100.0ccc.cccc    STATIC      CPU"]
        out += [f"{v:>4}    {dot(m)}    DYNAMIC     {p}" for v, m, p in self.fdb(name, seen)]
        return "\n".join(out + [f"{name}#", ""])

    def forti_mac(self, name, seen=1.0):
        col = lambda m: ":".join(m[i:i + 2] for i in range(0, 12, 2))
        out = [f"{name} # diagnose switch mac-address list"]
        for v, m, p in self.fdb(name, seen):
            port = "port" + p.split("/")[-1]
            out += [f"MAC: {col(m)}  VLAN: {v} Port: {port}(port-id {port[4:]})", "  Flags: 0x00000041 [ hit dynamic ]", ""]
        return "\n".join(out + [f"{name} # ", ""])

    def show_cdp(self, name):
        out = [f"{name}#show cdp neighbors",
               "Capability Codes: R - Router, T - Trans Bridge, B - Source Route Bridge", "",
               "Device ID        Local Intrfce     Holdtme    Capability  Platform  Port ID"]
        for port, what in self.sw[name].items():
            if what[0] == "sw":
                out += [f"{what[1]}.corp.local", f"                 Gig {port[2:]}         155             R S I  WS-C2960X Gig {what[2][2:]}"]
        return "\n".join(out + [f"{name}#", ""])


def random_net(seed, n):
    net = Net(seed)
    names = [f"SW{i:02d}" for i in range(n)]
    for s in names:
        net.switch(s).hosts(s, net.r.randint(2, 12))
    for i in range(1, n):
        a = names[net.r.randrange(max(0, i - 4), i)]
        net.link(a, f"Gi1/0/{30 + len(net.sw[a])}", names[i], "Gi1/0/48")
    return net
