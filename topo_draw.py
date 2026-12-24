"""
topo_draw — розкладка схеми по сторінках. Вхід: Topology, вихід: [Page] у дюймах, вісь Y донизу.
Ті самі сторінки малює і vsdx.py (файл Visio), і вікно попереднього перегляду в main.py.

Перша сторінка — уся мережа: ядро широкою смугою, під ним усе, що до нього ввімкнено, над ним —
маршрутизатори й фаєрволи. Кожна лінія виходить із «чипа» з назвою порту на краю блока.
Далі по сторінці на комутатор: порт → що до нього під'єднано.
"""

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from topology import NET_KINDS, compress_ports, fmt_mac, port_sort_key, vendor

# ── Примітиви сторінки ────────────────────────────────────────────────────────


@dataclass
class Chip:
    """Назва порту на краю блока; side — t/b/l/r, (x, y) — лівий верхній кут."""
    text: str
    side: str
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0

    @property
    def anchor(self):
        return {"t": (self.x + self.w / 2, self.y), "b": (self.x + self.w / 2, self.y + self.h),
                "l": (self.x, self.y + self.h / 2), "r": (self.x + self.w, self.y + self.h / 2)}[self.side]


@dataclass
class Box:
    id: str
    kind: str
    title: str
    lines: list
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0
    chips: list = field(default_factory=list)
    ghost: bool = False                              # виводів цього пристрою не завантажено
    data: dict = field(default_factory=dict)         # Shape Data у Visio
    align: str = "center"


@dataclass
class Wire:
    a: Box
    ca: Chip
    b: Box
    cb: Chip
    pts: list
    style: str = "link"                              # link | lag | mac | guess


@dataclass
class Text:
    x: float
    y: float
    w: float
    text: str
    size: float = 8
    bold: bool = False
    color: str = "#475569"


@dataclass
class Page:
    name: str
    w: float = 0
    h: float = 0
    boxes: list = field(default_factory=list)
    wires: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    legend: list = field(default_factory=list)       # [(стиль лінії, підпис, x, y)]


# kind → (рамка / іконка, заливка)
COLORS = {
    "switch":   ("#2C4A7C", "#E8EFF8"),
    "router":   ("#0F766E", "#E3F4F1"),
    "firewall": ("#B42318", "#FDECEA"),
    "ap":       ("#6D28D9", "#F1EBFD"),
    "phone":    ("#A16207", "#FBF3DC"),
    "host":     ("#475569", "#F3F5F8"),
    "unknown":  ("#B45309", "#FFF7E8"),
}
WIRE = {  # стиль → (колір, товщина в pt, візерунок Visio, dash для Canvas)
    "link":  ("#334155", 1.25, 1, None),
    "lag":   ("#334155", 2.75, 1, None),
    "mac":   ("#B45309", 1.25, 2, (6, 3)),
    "guess": ("#94A3B8", 1.0, 3, (2, 3)),
}
WIRE_LABEL = {"link": "за CDP / LLDP", "lag": "агрегований канал (LAG)", "mac": "за таблицями MAC",
              "guess": "здогад, варто перевірити"}

# Іконки в одиничному квадраті (Y донизу): ("l", точки) — ламана, ("e", cx, cy, rx, ry) — еліпс
ICONS = {
    "switch": [("l", [(.0, .2), (1, .2), (1, .8), (0, .8), (0, .2)]),
               ("l", [(.2, .4), (.8, .4)]), ("l", [(.66, .29), (.8, .4), (.66, .51)]),
               ("l", [(.8, .62), (.2, .62)]), ("l", [(.34, .51), (.2, .62), (.34, .73)])],
    "router": [("e", .5, .5, .5, .5), ("l", [(.5, .08), (.5, .4)]), ("l", [(.4, .28), (.5, .4), (.6, .28)]),
               ("l", [(.5, .92), (.5, .6)]), ("l", [(.4, .72), (.5, .6), (.6, .72)]),
               ("l", [(.4, .5), (.08, .5)]), ("l", [(.2, .4), (.08, .5), (.2, .6)]),
               ("l", [(.6, .5), (.92, .5)]), ("l", [(.8, .4), (.92, .5), (.8, .6)])],
    "firewall": [("l", [(0, .1), (1, .1), (1, .9), (0, .9), (0, .1)]), ("l", [(0, .37), (1, .37)]),
                 ("l", [(0, .63), (1, .63)]), ("l", [(.5, .1), (.5, .37)]), ("l", [(.25, .37), (.25, .63)]),
                 ("l", [(.75, .37), (.75, .63)]), ("l", [(.5, .63), (.5, .9)])],
    "ap": [("l", [(.1, .75), (.9, .75), (.9, .95), (.1, .95), (.1, .75)]), ("l", [(.5, .75), (.5, .55)]),
           ("l", [(.36, .52), (.4, .42), (.5, .38), (.6, .42), (.64, .52)]),
           ("l", [(.22, .46), (.3, .27), (.5, .2), (.7, .27), (.78, .46)]),
           ("l", [(.06, .4), (.2, .12), (.5, .02), (.8, .12), (.94, .4)])],
    "phone": [("l", [(.08, .35), (.92, .35), (1, .95), (0, .95), (.08, .35)]),
              ("l", [(.0, .3), (.05, .08), (.95, .08), (1, .3), (.74, .3), (.7, .22), (.3, .22), (.26, .3), (0, .3)]),
              ("l", [(.32, .55), (.68, .55)]), ("l", [(.3, .7), (.7, .7)])],
    "host": [("l", [(0, .1), (1, .1), (1, .7), (0, .7), (0, .1)]), ("l", [(.5, .7), (.5, .9)]),
             ("l", [(.25, .9), (.75, .9)])],
    "unknown": [("l", [(0, .2), (1, .2), (1, .8), (0, .8), (0, .2)]),
                ("l", [(.38, .42), (.41, .33), (.5, .29), (.6, .33), (.62, .42), (.5, .52), (.5, .59)]),
                ("e", .5, .69, .025, .025)],
}

CHIP_H, CHIP_PT, TITLE_PT, LINE_PT = 0.19, 7, 10, 8


def text_w(s: str, pt: float) -> float:
    """Ширина рядка Calibri в дюймах — з невеликим запасом."""
    wide = sum(1.45 if c in "MWЖШЩЮФмшщюж@%" else 1.15 if c.isupper() or c.isdigit() else .55 if c in "il.,:/-|· '" else 1
               for c in s)
    return wide * pt / 72 * 0.5


def chip_text(ports: list, lag: str) -> str:
    txt = compress_ports(ports)
    if lag and txt:
        return f"{lag}: {txt}"
    return txt or lag or "?"


def _chip(text, side):
    if not text:                                     # порт невідомий: лінія входить просто в край блока
        return Chip("", side)
    return Chip(text, side, w=max(0.34, text_w(text, CHIP_PT) + 0.12), h=CHIP_H)


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    return f"{n} {few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many}"


# ═════════════════════════════════════════════════════════════════════════════
#  СТОРІНКА 1 — УСЯ МЕРЕЖА
# ═════════════════════════════════════════════════════════════════════════════

GAP, MARGIN, CHANNEL, TRACK = 0.35, 0.6, 0.75, 0.16


def _node_box(topo, n) -> Box:
    lines = []
    if n.model or n.ip:
        lines.append(" · ".join(x for x in (n.model, n.ip) if x))
    data = {"Модель": n.model, "IP": n.ip}
    if n.dev is not None:
        data["Серійний номер"] = n.dev.serial
        uses = topo.ports.get(n.id, [])
        ends = [u for u in uses if u.macs and not u.uplink]
        if n.dev.fdb:
            vl = {v for u in ends for _m, vv in u.macs for v in vv}
            txt = plural(len(ends), "порт", "порти", "портів") + " з пристроями"
            if vl:
                vl = sorted(vl, key=int)
                txt += " · VLAN " + (", ".join(vl) if len(vl) <= 5 else f"{', '.join(vl[:4])} +{len(vl) - 4}")
            lines.append(txt)
    else:
        if n.hidden_macs > 1:
            lines.append(f"за ним {n.hidden_macs} MAC")
        if n.hint:
            lines.append(f"порт: {n.hint}"[:40])
    title = n.name if len(n.name) <= 34 else n.name[:33] + "…"
    b = Box(n.id, n.kind, title, lines, ghost=n.dev is None, data={k: v for k, v in data.items() if v})
    b.w = max(1.5, max([text_w(title, TITLE_PT) * 1.08] + [text_w(x, LINE_PT) for x in lines]) + 0.62)
    b.h = 0.34 + 0.15 * max(1, len(lines))
    return b


def _assign_tracks(segs):
    """Доріжки для горизонтальних відрізків каналу → ([доріжка кожного], скільки їх).
    segs: (x1, x2, …, кінці), кінець — (x, чи йде вниз). Пробуємо різні порядки й беремо той,
    де вертикалі не лягають одна на одну і перетинів найменше."""
    rnd, idx = random.Random(1), range(len(segs))

    def cost(tr):
        over = cross = 0
        for i in idx:
            for x, down in segs[i][4]:
                for j in idx:
                    if i == j:
                        continue
                    past = tr[j] > tr[i] if down else tr[j] < tr[i]     # чи йде вертикаль повз доріжку j
                    if past and segs[j][0] < x < segs[j][1]:
                        cross += 1
                    for x2, down2 in segs[j][4]:
                        if abs(x - x2) < 0.05 and down != down2 and past:
                            over += 1
        return over, cross

    best = None
    orders = [sorted(idx, key=lambda i: segs[i][1] - segs[i][0]), sorted(idx, key=lambda i: segs[i][0]),
              sorted(idx, key=lambda i: -segs[i][1])]
    orders += [rnd.sample(idx, len(idx)) for _ in range(40 if 1 < len(segs) < 40 else 0)]
    for order in orders:
        used, tr = [], [0] * len(segs)
        for i in order:
            lo, hi = segs[i][:2]
            k = next((k for k, sp in enumerate(used) if all(hi + .1 < a or lo - .1 > b for a, b in sp)), None)
            if k is None:
                used.append([])
                k = len(used) - 1
            used[k].append((lo, hi))
            tr[i] = k
        for t in (tr, [len(used) - 1 - k for k in tr]):
            c = (*cost(t), len(used))
            if best is None or c < best[0]:
                best = (c, t, len(used))
        if best[0][:2] == (0, 0):
            break
    return best[1], best[2]


class _Layout:
    """Одна зв'язна частина мережі. Дерево від ядра вкладається рекурсивно: діти поруч, батько — смугою
    над ними, тож лінії до дітей прямовисні. Решта зв'язків (кільця, подвійні під'єднання) іде каналами
    між поверхами, кожен своєю доріжкою."""

    def __init__(self, topo, ids, edges):
        self.topo, self.ids, self.edges = topo, ids, edges
        self.box = {i: _node_box(topo, topo.nodes[i]) for i in ids}
        self.adj = defaultdict(list)
        for e in edges:
            self.adj[e.a].append(e)
            self.adj[e.b].append(e)
        self.row, self.kids, self.tree_edge, self.order = {}, defaultdict(list), {}, {}
        self.chips = {}                                     # (id(edge), вузол) → Chip
        self.stack = {}                                     # вузол → номер ряду в стосі листків
        self.wires = []
        self._levels()
        self._extras()
        self._place()
        self._vertical()
        self._route()

    def _other(self, e, i):
        return e.b if e.a == i else e.a

    def _port_key(self, e, i):
        ports, lag = (e.pa, e.lag_a) if e.a == i else (e.pb, e.lag_b)
        return port_sort_key(ports[0] if ports else lag)

    def _eccentricity(self, i) -> int:
        """Відстань до найдальшого вузла: ядро має бути посередині ланцюжка, а не скраю."""
        dist, queue = {i: 0}, [i]
        for x in queue:
            for e in self.adj[x]:
                y = self._other(e, x)
                if y not in dist:
                    dist[y] = dist[x] + 1
                    queue.append(y)
        return max(dist.values())

    # ── поверхи ───────────────────────────────────────────────────────────────
    def _levels(self):
        kind = {i: self.topo.nodes[i].kind for i in self.ids}
        net = {i: {self._other(e, i) for e in self.adj[i] if kind[self._other(e, i)] in NET_KINDS} for i in self.ids}
        prefer = {"switch": 2, "unknown": 1, "router": 1, "firewall": 1}

        def rank(i):
            return (kind[i] in NET_KINDS, len(net[i]), prefer.get(kind[i], 0), self.topo.nodes[i].dev is not None,
                    len(self.adj[i]))
        best = max(rank(i)[:2] for i in self.ids)
        far = {i: self._eccentricity(i) for i in self.ids if rank(i)[:2] == best}
        top = min(far, key=lambda i: (far[i], [-x for x in rank(i)[2:]], port_sort_key(self.topo.nodes[i].name)))
        cores = [top]
        for i in sorted(self.ids, key=rank, reverse=True):  # друге ядро: та сама роль і спільні сусіди
            shared = net[i] & net[top]
            if i != top and kind[i] == kind[top] and len(shared) >= 2 and len(shared) >= 0.5 * len(net[top] - {i}):
                cores.append(i)
        cores = sorted(cores[:3], key=lambda i: port_sort_key(self.topo.nodes[i].name))
        for n, c in enumerate(cores):
            self.row[c] = 0
            self.order[c] = n
        queue = list(cores)
        while queue:
            i = queue.pop(0)
            for e in sorted(self.adj[i], key=lambda e: self._port_key(e, i)):
                j = self._other(e, i)
                if j in self.row:
                    continue
                parent = i
                up = self.row[i] < 0 or (self.row[i] == 0 and kind[i] == "switch" and kind[j] in ("firewall", "router"))
                if self.row[i] == 0 and len(cores) > 1:     # під'єднаного до обох ядер віддаємо тому, де менше дітей
                    cs = [c for c in cores if any(self._other(x, j) == c for x in self.adj[j])]
                    parent = min(cs, key=lambda c: (len(self.kids[c]), self.order[c]))
                te = min((x for x in self.adj[j] if self._other(x, j) == parent), key=lambda x: self._port_key(x, parent))
                self.row[j] = self.row[parent] + (-1 if up else 1)
                self.tree_edge[j] = te
                self.kids[parent].append(j)
                queue.append(j)
        self.cores = cores
        if len(cores) > 1:                                  # спільні діти — ближче до середини між ядрами
            for c in cores:
                self.kids[c].sort(key=lambda j: (sum(self.order[x] for x in self._cores_of(j)) / len(self._cores_of(j)),
                                                 self._port_key(self.tree_edge[j], c)))

        def walk(i, seq):
            self.order[i] = len(seq)
            seq.append(i)
            for j in self.kids[i]:
                walk(j, seq)
        seq = []
        for c in cores:
            walk(c, seq)

    def _cores_of(self, j):
        return [self._other(e, j) for e in self.adj[j] if self._other(e, j) in self.cores] or [self.cores[0]]

    # ── зв'язки поза деревом: з якого боку блока виходять ─────────────────────
    def _extras(self):
        tree = {id(e) for e in self.tree_edge.values()}
        self.extra = [e for e in self.edges if id(e) not in tree]
        busy = {n for e in self.extra for n in (e.a, e.b)}
        parent = {j: i for i, js in self.kids.items() for j in js}

        def leaf(i):
            return not self.kids[i] and i not in busy and i not in self.cores
        for i in list(self.kids):                           # багато листків — кілька рядів сходинками
            for up in (True, False):
                js = [j for j in self.kids[i] if (self.row[j] < 0) == up]
                leaves = [j for j in js if leaf(j)]
                rows = 1 if len(leaves) <= 6 else 2 if len(leaves) <= 12 else 3 if len(leaves) <= 30 else 4
                if rows > 1:
                    for n, j in enumerate(leaves):          # порти на смузі йдуть зліва направо за номером
                        size = min(rows, len(leaves) - n // rows * rows)
                        self.stack[j] = size - 1 - n % rows
        self.side = {}
        for e in self.extra:
            a, b = sorted((e.a, e.b), key=lambda i: self.order[i])
            ra, rb = self.row[a], self.row[b]
            sib = self.kids[parent[a]] if a in parent and parent.get(a) == parent.get(b) else \
                self.cores if a in self.cores and b in self.cores else []
            line = [x for x in sib if x not in self.stack and self.row[x] == ra]
            if ra == rb and a in line and b in line and line.index(b) - line.index(a) == 1:
                self.side[id(e)] = {a: "r", b: "l"}
            elif ra == rb:
                self.side[id(e)] = {a: "b", b: "b"} if ra >= 0 else {a: "t", b: "t"}
            else:
                self.side[id(e)] = {a: "b", b: "t"} if ra < rb else {a: "t", b: "b"}
        for e in self.edges:
            for i, ports, lag in ((e.a, e.pa, e.lag_a), (e.b, e.pb, e.lag_b)):
                if id(e) in tree:
                    child = next(j for j, x in self.tree_edge.items() if x is e)
                    s = ("b" if self.row[child] > 0 else "t") if i != child else ("t" if self.row[child] > 0 else "b")
                else:
                    s = self.side[id(e)][i]
                known = ports or lag or self.topo.nodes[i].dev is not None
                self.chips[(id(e), i)] = _chip(chip_text(ports, lag) if known else "", s)

    # ── горизонталь ───────────────────────────────────────────────────────────
    def _side_chips(self, i, side):
        """Чипи недеревних зв'язків на цьому боці: (ліві, праві) — за тим, де співрозмовник."""
        left, right = [], []
        for e in self.extra:
            if i in (e.a, e.b) and self.chips[(id(e), i)].side == side:
                j = self._other(e, i)
                (left if self.order[j] < self.order[i] else right).append((self.order[j], self.chips[(id(e), i)]))
        return [c for _o, c in sorted(left, key=lambda t: -t[0])], [c for _o, c in sorted(right, key=lambda t: t[0])]

    def _forest(self, i, up):
        """Діти вузла i з одного боку → (список [(вузол, x)], xs їхніх деревних чипів, ширина)."""
        items, links, x = [], [], 0.0
        kids = [j for j in self.kids[i] if (self.row[j] < 0) == up]
        plain = [j for j in kids if j not in self.stack]
        stacked = [j for j in kids if j in self.stack]
        prev = None
        for j in plain:
            sub, lx, w = self._subtree(j)
            if prev is not None:
                x += GAP
                between = [e for e in self.extra if {e.a, e.b} == {prev, j} and self.side[id(e)].get(j) == "l"]
                if between:
                    x += max(self.chips[(id(e), prev)].w + self.chips[(id(e), j)].w for e in between) + 0.3
            items += [(k, kx + x) for k, kx in sub]
            links.append((x + lx, self.tree_edge[j]))
            x += w
            prev = j
        rows = max((self.stack[j] for j in stacked), default=-1) + 1
        for g in range(0, len(stacked), rows or 1):
            group = stacked[g:g + rows]
            if x:
                x += GAP
            step = max(max(self.chips[(id(self.tree_edge[j]), j)].w, self.chips[(id(self.tree_edge[j]), i)].w)
                       for j in group) + 0.12
            right = 0
            for j in group:                                 # верхній — найправіше: лінії нижніх ідуть лівіше від нього
                lx = x + (len(group) - 1 - self.stack[j]) * step
                items.append((j, lx))
                links.append((lx + step / 2, self.tree_edge[j]))
                right = max(right, lx + self.box[j].w)
            x = right
        return items, sorted(links, key=lambda t: t[0]), x

    def _subtree(self, i):
        """Блок вузла з усім, що під (і над) ним → ([(вузол, x)], x деревного чипа, ширина)."""
        b, core = self.box[i], i in self.cores
        sides = {}
        for up, s in ((False, "b"), (True, "t")):
            items, links, w = self._forest(i, up)
            left, right = self._side_chips(i, s)
            sides[s] = [items, links, w, left, right]
        up_dir = self.row[i] < 0
        away, toward = ("t", "b") if up_dir else ("b", "t")

        def span(s, x0=0.0):
            """Смуга блока, потрібна чипам на боці s, коли діти зсунуті на x0."""
            _it, links, _w, left, right = sides[s]
            if links:
                lo = x0 + links[0][0] - self.chips[(id(links[0][1]), i)].w / 2
                hi = x0 + links[-1][0] + self.chips[(id(links[-1][1]), i)].w / 2
            else:
                lo = hi = x0
            lo -= sum(c.w + 0.08 for c in left)
            hi += sum(c.w + 0.08 for c in right)
            return lo - 0.08, hi + 0.08
        lo, hi = span(away)
        shift = {away: 0.0, toward: 0.0}
        if core:                                            # ядро має ще й верхній ліс — центруємо над нижнім
            lo2, hi2 = span(toward)
            if sides[away][1] and sides[toward][1]:
                shift[toward] = (lo + hi) / 2 - (lo2 + hi2) / 2
            lo2, hi2 = span(toward, shift[toward])
            lo, hi = (min(lo, lo2), max(hi, hi2)) if sides[away][1] else (lo2, hi2)
            tree_w = 0
        else:
            own = self.chips[(id(self.tree_edge[i]), i)]
            _it, _l, _w, left, right = sides[toward]
            tree_w = own.w + sum(c.w + 0.08 for c in left + right) + 0.16
        need = max(b.w, tree_w)
        if hi - lo < need:
            mid = (lo + hi) / 2
            lo, hi = mid - need / 2, mid + need / 2
        b.w = hi - lo
        items, x_min, x_max = [(i, lo)], lo, hi
        for s in ("b", "t"):
            for k, kx in sides[s][0]:
                items.append((k, kx + shift[s]))
            if sides[s][0]:
                x_min, x_max = min(x_min, shift[s]), max(x_max, shift[s] + sides[s][2])
        # чипи цього вузла — відносно його лівого краю
        for s in ("b", "t"):
            _it, links, _w, left, right = sides[s]
            if s == toward and not core:
                own = self.chips[(id(self.tree_edge[i]), i)]
                total = own.w + sum(c.w + 0.08 for c in left + right)
                cur = (b.w - total) / 2
                for c in left[::-1] + [own] + right:
                    c.x = cur
                    cur += c.w + 0.08
                link_x = lo + own.x + own.w / 2
                continue
            for lx, e in links:
                c = self.chips[(id(e), i)]
                c.x = lx + shift[s] - c.w / 2 - lo
            xs = [self.chips[(id(e), i)] for _lx, e in links]
            cur = min((c.x for c in xs), default=b.w / 2) - 0.08
            for c in left:
                cur -= c.w
                c.x = cur
                cur -= 0.08
            cur = max((c.x + c.w for c in xs), default=b.w / 2) + 0.08
            for c in right:
                c.x = cur
                cur += c.w + 0.08
        if core:
            link_x = (lo + hi) / 2
        return [(k, kx - x_min) for k, kx in items], link_x - x_min, x_max - x_min

    def _place(self):
        x, prev = 0.0, None
        for c in self.cores:
            items, _lx, w = self._subtree(c)
            if prev is not None:
                x += GAP * 2
                between = [e for e in self.extra if {e.a, e.b} == {prev, c}]
                if between:
                    x += max(self.chips[(id(e), prev)].w + self.chips[(id(e), c)].w for e in between) + 0.3
            for k, kx in items:
                self.box[k].x = kx + x
            x += w
            prev = c
        for j in self.stack:                                # у стосі чип — на лівому краю блока
            own = self.chips[(id(self.tree_edge[j]), j)]
            i = self._other(self.tree_edge[j], j)
            p = self.chips[(id(self.tree_edge[j]), i)]
            own.x = self.box[i].x + p.x + p.w / 2 - own.w / 2 - self.box[j].x
            if own.x < 0.02:
                self.box[j].x += own.x - 0.02
                own.x = 0.02
        for (_e, i), c in self.chips.items():
            if c.side in "tb":
                c.x += self.box[i].x
        lo = min(b.x for b in self.box.values())
        for b in self.box.values():
            b.x -= lo
        for c in self.chips.values():
            if c.side in "tb":
                c.x -= lo
        self.w = max(b.x + b.w for b in self.box.values())

    # ── вертикаль ─────────────────────────────────────────────────────────────
    def _vertical(self):
        rows = sorted(set(self.row.values()))
        for i, b in self.box.items():                       # місце під бічні чипи
            n = sum(1 for e in self.extra if i in (e.a, e.b) and self.chips[(id(e), i)].side in "lr")
            b.h = max(b.h, n * (CHIP_H + 0.08) + 0.12)
        self.high = {r: max(self.box[i].h for i in self.ids if self.row[i] == r) for r in rows}
        self.lanes = 0
        # горизонтальні відрізки в каналі під поверхом r: рахуємо доріжки
        self.seg = defaultdict(list)
        for e in self.extra:
            s = self.side[id(e)]
            if set(s.values()) == {"l", "r"}:
                continue
            up, low = sorted((e.a, e.b), key=lambda i: self.row[i])
            cu, cl = self.chips[(id(e), up)], self.chips[(id(e), low)]
            xu, xl = cu.x + cu.w / 2, cl.x + cl.w / 2
            if self.row[up] == self.row[low]:
                ch = self.row[up] if cu.side == "b" else self.row[up] - 1
                d = cu.side == "t"
                self.seg[ch].append((min(xu, xl), max(xu, xl), e, 0, ((xu, d), (xl, d))))
            elif self.row[low] - self.row[up] == 1:
                self.seg[self.row[up]].append((min(xu, xl), max(xu, xl), e, 0, ((xu, False), (xl, True))))
            else:                                           # через поверх — об'їзд праворуч від схеми
                self.lanes += 1
                lane = self.w + 0.25 * self.lanes
                self.seg[self.row[up]].append((xu, lane, e, 0, ((xu, False), (lane, True))))
                self.seg[self.row[low] - 1].append((xl, lane, e, 1, ((xl, True), (lane, False))))
        self.track, self.lane = {}, {}
        ntracks = {}
        for ch, segs in self.seg.items():
            tracks, ntracks[ch] = _assign_tracks(segs)
            for (_lo, _hi, e, part, _ends), k in zip(segs, tracks):
                self.track[(id(e), part)] = k
        n = 0
        for e in self.extra:
            if abs(self.row[e.a] - self.row[e.b]) > 1:
                n += 1
                self.lane[id(e)] = self.w + 0.25 * n
        self.w += 0.25 * self.lanes
        y, self.y = 0.0, {}
        self.chan = {}
        if rows[0] - 1 in ntracks:                          # канал над найвищим поверхом
            self.chan[rows[0] - 1] = 0.1
            y = 0.3 + ntracks[rows[0] - 1] * TRACK
        for r in rows:
            depth = max((self.stack.get(i, 0) for i in self.ids if self.row[i] == r), default=0)
            step = self.high[r] + CHIP_H + 0.22
            top = y + (CHIP_H if any(c.side == "t" for (_e, i), c in self.chips.items() if self.row[i] == r) else 0)
            if r < 0:                                       # верхні поверхи ростуть угору
                top += depth * step
            self.y[r] = top
            for i in self.ids:
                if self.row[i] == r:
                    k = self.stack.get(i, 0)
                    self.box[i].y = top + (k * step if r >= 0 else -k * step)
                    if r < 0:
                        self.box[i].y += self.high[r] - self.box[i].h
            bottom = top + self.high[r] + (depth * step if r >= 0 else 0) + CHIP_H
            self.chan[r] = bottom + 0.22
            y = bottom + CHANNEL + ntracks.get(r, 0) * TRACK
        self.h = max(b.y + b.h for b in self.box.values()) + CHIP_H + (0.3 + ntracks.get(rows[-1], 0) * TRACK
                                                                       if rows[-1] in ntracks else 0)
        count = defaultdict(int)
        for e in self.edges:
            for i in (e.a, e.b):
                c, b = self.chips[(id(e), i)], self.box[i]
                if c.side == "t":
                    c.y = b.y - c.h
                elif c.side == "b":
                    c.y = b.y + b.h
        for e in self.extra:                                # бічні чипи пари — на одній висоті
            s = self.side[id(e)]
            if set(s.values()) == {"l", "r"}:
                a, b = (e.a, e.b) if s[e.a] == "r" else (e.b, e.a)
                k = count[(a, b)]
                count[(a, b)] += 1
                y = max(self.box[a].y, self.box[b].y) + 0.08 + k * (CHIP_H + 0.08)
                ca, cb = self.chips[(id(e), a)], self.chips[(id(e), b)]
                ca.x, ca.y = self.box[a].x + self.box[a].w, y
                cb.x, cb.y = self.box[b].x - cb.w, y

    # ── лінії ─────────────────────────────────────────────────────────────────
    def _route(self):
        for e in self.edges:
            a, b = (e.a, e.b) if self.row[e.a] <= self.row[e.b] else (e.b, e.a)
            ca, cb = self.chips[(id(e), a)], self.chips[(id(e), b)]
            p, q = ca.anchor, cb.anchor
            if e not in self.extra:
                pts = [p, (p[0], q[1])] if abs(p[0] - q[0]) < 0.005 else \
                    [p, (p[0], (p[1] + q[1]) / 2), (q[0], (p[1] + q[1]) / 2), q]
            elif {ca.side, cb.side} == {"l", "r"}:
                pts = [p, q]
            else:
                y1 = self.chan[self.row[a] if ca.side == "b" else self.row[a] - 1] + self.track[(id(e), 0)] * TRACK
                if id(e) in self.lane:
                    x = self.lane[id(e)]
                    y2 = self.chan[self.row[b] - 1] + self.track[(id(e), 1)] * TRACK
                    pts = [p, (p[0], y1), (x, y1), (x, y2), (q[0], y2), q]
                else:
                    pts = [p, (p[0], y1), (q[0], y1), q]
            self.wires.append(Wire(self.box[a], ca, self.box[b], cb, pts, wire_style(e)))
        for (_e, i), c in self.chips.items():
            self.box[i].chips.append(c)


def wire_style(e) -> str:
    if not e.sure:
        return "guess"
    if e.src == "mac":
        return "mac"
    return "lag" if e.lag_a or e.lag_b or max(len(e.pa), len(e.pb)) > 1 else "link"


def _shift(lay, dx, dy):
    for b in lay.box.values():
        b.x += dx
        b.y += dy
        for c in b.chips:
            c.x += dx
            c.y += dy
    for w in lay.wires:
        w.pts = [(x + dx, y + dy) for x, y in w.pts]


def overview(topo, hide=(), title="Схема мережі") -> Page:
    """Сторінка з усією мережею. hide — види сусідів, яких не показувати (phone, ap, host)."""
    keep = {i for i, n in topo.nodes.items() if n.dev is not None or (n.kind not in hide and n.named)}
    edges = [e for e in topo.edges if e.a in keep and e.b in keep]
    comp = {}
    adj = defaultdict(set)
    for e in edges:
        adj[e.a].add(e.b)
        adj[e.b].add(e.a)
    for i in topo.nodes:
        if i in keep and i not in comp:
            stack = [i]
            while stack:
                j = stack.pop()
                if j not in comp:
                    comp[j] = i
                    stack += adj[j] - comp.keys()
    groups = defaultdict(list)
    for i, c in comp.items():
        groups[c].append(i)
    lays = [_Layout(topo, ids, [e for e in edges if comp[e.a] == c]) for c, ids in groups.items()]
    lays.sort(key=lambda l: (-len(l.ids), l.ids[0]))

    page = Page("Схема")
    x, y, line_h = MARGIN, MARGIN + 0.65, 0.0
    limit = max([l.w for l in lays] + [15.0])
    for l in lays:                                          # незв'язані частини — рядками, як слова в тексті
        if x > MARGIN and x + l.w > MARGIN + limit:
            x, y, line_h = MARGIN, y + line_h + 0.8, 0.0
        _shift(l, x, y)
        page.boxes += l.box.values()
        page.wires += l.wires
        x += l.w + 0.9
        line_h = max(line_h, l.h)
        page.w = max(page.w, x - 0.9 + MARGIN)
    page.h = y + line_h + 0.75
    styles = [s for s in WIRE if any(w.style == s for w in page.wires)]
    page.w = max(page.w, 2 * MARGIN + sum(0.6 + text_w(WIRE_LABEL[s], 8) + 0.3 for s in styles), 7.5)
    page.texts.append(Text(MARGIN, MARGIN - 0.2, page.w - 2 * MARGIN, title, 18, True, "#1A2B4A"))
    devs = sum(1 for i in keep if topo.nodes[i].dev is not None)
    page.texts.append(Text(MARGIN, MARGIN + 0.14, page.w - 2 * MARGIN,
                           f"{date.today():%d.%m.%Y} · " + plural(len(keep), "пристрій", "пристрої", "пристроїв")
                           + f", з {devs} зібрано виводи", 9))
    _legend(page, styles)
    return page


def _legend(page, styles):
    x, y = MARGIN, page.h - 0.38
    for s in styles:
        page.legend.append((s, WIRE_LABEL[s], x, y))
        x += 0.6 + text_w(WIRE_LABEL[s], 8) + 0.3


# ═════════════════════════════════════════════════════════════════════════════
#  СТОРІНКА ПРИСТРОЮ — ПОРТ → ЩО ДО НЬОГО ПІД'ЄДНАНО
# ═════════════════════════════════════════════════════════════════════════════

CARD_W, MAX_MACS = 3.3, 6


def _card(topo, dev_node, u) -> Box:
    edges = [e for e in topo.edges if dev_node.id in (e.a, e.b)]
    if u.uplink:
        peer = topo.nodes[next(x for x in u.nodes if topo.nodes[x].kind in NET_KINDS)]
        ports, lag = [], ""
        for e in edges:
            if peer.id in (e.a, e.b):
                mine, theirs, tl = (e.pa, e.pb, e.lag_b) if e.a == dev_node.id else (e.pb, e.pa, e.lag_a)
                if any(dev_node.dev.lag_of(p) == u.port for p in mine):
                    ports, lag = theirs, tl
        lines = [x for x in (f"порт {chip_text(ports, lag)}" if ports or lag else "",
                             " · ".join(x for x in (peer.model, peer.ip) if x)) if x]
        if u.macs:
            lines.append(f"видно {len(u.macs)} MAC")
        return Box(f"{dev_node.id}|{u.port}", peer.kind, peer.name, lines, ghost=peer.dev is None, align="left")
    node = next((topo.nodes[x] for x in u.nodes if topo.nodes[x].kind != "phone"),
                topo.nodes[u.nodes[0]] if u.nodes else None)
    lines = []
    for mac, vl in u.macs[:MAX_MACS]:
        lines.append(" · ".join(x for x in (fmt_mac(mac), vendor(mac), "VLAN " + ", ".join(vl) if vl else "") if x))
    if len(u.macs) > MAX_MACS:
        lines.append(f"і ще {len(u.macs) - MAX_MACS} MAC")
    vendors = [v for v in dict.fromkeys(vendor(m) for m, _v in u.macs) if v and v != "випадковий MAC"]
    if node:
        title, kind = node.name, node.kind
        info = " · ".join(x for x in (node.model, node.ip) if x)
        if info:
            lines.insert(0, info)
        if u.desc and u.desc != title:
            lines.insert(0, u.desc)
    elif u.desc:
        title, kind = u.desc, "host"
    else:
        title, kind = vendors[0] if len(vendors) == 1 else "Пристрій" if len(u.macs) == 1 else \
            plural(len(u.macs), "пристрій", "пристрої", "пристроїв"), "host"
    return Box(f"{dev_node.id}|{u.port}", kind, title[:44], [x[:62] for x in lines], align="left")


def device_page(topo, node) -> Page:
    """Комутатор стовпом посередині, порти з пристроями — ліворуч і праворуч по порядку."""
    uses = [u for u in topo.ports.get(node.id, []) if u.macs or u.nodes]
    if not uses:
        return None
    page = Page(node.name)
    cards = []
    for u in uses:
        b = _card(topo, node, u)
        b.w, b.h = CARD_W, 0.29 + 0.14 * len(b.lines)
        b.w = max(CARD_W, max([text_w(b.title, TITLE_PT) * 1.08] + [text_w(x, LINE_PT) for x in b.lines]) + 0.5)
        cards.append((u, b))
    card_w = max(b.w for _u, b in cards)
    total = sum(b.h + 0.12 for _u, b in cards)
    left, acc = [], 0.0
    while cards and (acc < total / 2 or not left):
        u, b = cards.pop(0)
        left.append((u, b))
        acc += b.h + 0.12
    phys = {v: [k for k in node.dev.lag if node.dev.lag[k] == v and not k.startswith("\0")] for v in node.dev.lag.values()}
    chips = {u.port: _chip(chip_text(phys.get(u.port) or [u.port], u.port if phys.get(u.port) else ""), "l")
             for u in uses}
    cw = max(c.w for c in chips.values())
    top = MARGIN + 0.75
    main = _node_box(topo, node)
    main.id += "|page"
    gap = 0.7
    x_mid = MARGIN + (card_w + gap + cw)
    height = max(sum(b.h + 0.12 for _u, b in col) for col in (left, cards) if col) - 0.12
    main.x, main.y, main.h = x_mid, top, max(height, main.h)
    page.boxes.append(main)
    for col, side in ((left, "l"), (cards, "r")):
        y = top
        for u, b in col:
            b.w = card_w
            b.x = MARGIN if side == "l" else main.x + main.w + cw + gap
            b.y = y
            c = chips[u.port]
            c.side = side
            c.x = main.x - c.w if side == "l" else main.x + main.w
            c.y = y + b.h / 2 - CHIP_H / 2
            main.chips.append(c)
            end = Chip("", "r" if side == "l" else "l", b.x + b.w if side == "l" else b.x, y + b.h / 2, 0, 0)
            b.chips.append(end)
            style = "link"
            if u.nodes:
                es = [e for e in topo.edges if {e.a, e.b} == {node.id, u.nodes[0]}]
                style = wire_style(es[0]) if es else "link"
            page.wires.append(Wire(main, c, b, end, [c.anchor, end.anchor], style))
            page.boxes.append(b)
            y += b.h + 0.12
    page.w = (main.x + main.w + cw + gap + card_w if cards else main.x + main.w) + MARGIN
    page.h = top + main.h + MARGIN
    ends = sum(1 for u in uses if not u.uplink)
    page.texts.append(Text(MARGIN, MARGIN - 0.2, page.w - 2 * MARGIN, node.name, 18, True, "#1A2B4A"))
    page.texts.append(Text(MARGIN, MARGIN + 0.14, page.w - 2 * MARGIN,
                           " · ".join(x for x in (node.model, node.ip,
                                                  plural(ends, "порт", "порти", "портів") + " з кінцевими пристроями",
                                                  f"{date.today():%d.%m.%Y}") if x), 9))
    return page


def make_pages(topo, hide=(), details=True) -> list:
    """Усі сторінки файлу. Коли пристрій один і зв'язків немає, оглядова сторінка нічого не показує — її немає."""
    pages = []
    if len(topo.nodes) > 1 or not details:
        pages.append(overview(topo, hide))
    if details:
        for n in topo.nodes.values():
            if n.dev is not None:
                p = device_page(topo, n)
                if p:
                    pages.append(p)
    if not pages and topo.nodes:
        pages.append(overview(topo, hide))
    return pages
