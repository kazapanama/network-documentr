"""
vsdx — запис сторінок із topo_draw у файл Visio (.vsdx, Visio 2013+) без самого Visio.

Кожен пристрій — група: блок із текстом, іконка, чипи портів. Лінії — справжні з'єднувачі Visio,
приклеєні до точок з'єднання на чипах: посунеш пристрій у Visio — лінії підуть за ним.

Перевіряти зміни лише у справжньому Visio (COM: Documents.OpenEx, Page.Export): він відмовляється від файлів,
які за специфікацією правильні. Уже наступали: обов'язковий windows.xml; FontScale у кожному рядку Character;
рядків Character не більше, ніж справді вжито в тексті; зайві рядки геометрії майстра гасити Del="1".
"""

import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape, quoteattr

from topo_draw import CHIP_PT, COLORS, ICONS, LINE_PT, TITLE_PT, WIRE, Text, text_w

_NS = ('xmlns="http://schemas.microsoft.com/office/visio/2012/main" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xml:space="preserve"')
_HEAD = '<?xml version="1.0" encoding="utf-8"?>\n'
_REL = "http://schemas.microsoft.com/visio/2010/relationships/"


def _n(v) -> str:
    return f"{v:.5f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def _c(name, value, formula=None, unit=None) -> str:
    f = f" F={quoteattr(formula)}" if formula else ""
    u = f' U="{unit}"' if unit else ""
    return f"<Cell N=\"{name}\" V={quoteattr(_n(value))}{u}{f}/>"


def _geom(rows, ix=0, no_fill=False, no_line=False) -> str:
    """rows: [("M", x, y), ("L", x, y), ("E", cx, cy, rx, ry)] у координатах фігури (Y догори)."""
    out = [f'<Section N="Geometry" IX="{ix}">', _c("NoFill", int(no_fill)), _c("NoLine", int(no_line)), _c("NoShow", 0)]
    for i, r in enumerate(rows, 1):
        if r[0] == "E":
            _t, cx, cy, rx, ry = r
            out.append(f'<Row T="Ellipse" IX="{i}">' + _c("X", cx) + _c("Y", cy) + _c("A", cx + rx) + _c("B", cy)
                       + _c("C", cx) + _c("D", cy + ry) + "</Row>")
        else:
            out.append(f'<Row T="{"MoveTo" if r[0] == "M" else "LineTo"}" IX="{i}">' + _c("X", r[1]) + _c("Y", r[2])
                       + "</Row>")
    return "".join(out) + "</Section>"


def _rect(w, h) -> str:
    """Прямокутник, що розтягується разом із фігурою."""
    pts = [("M", 0, 0), ("L", 1, 0), ("L", 1, 1), ("L", 0, 1), ("L", 0, 0)]
    out = ['<Section N="Geometry" IX="0">', _c("NoFill", 0), _c("NoLine", 0), _c("NoShow", 0)]
    for i, (t, x, y) in enumerate(pts, 1):
        out.append(f'<Row T="{"MoveTo" if t == "M" else "LineTo"}" IX="{i}">' + _c("X", float(x * w), f"Width*{x}")
                   + _c("Y", float(y * h), f"Height*{y}") + "</Row>")
    return "".join(out) + "</Section>"


def _xform(x, y, w, h) -> str:
    """Центр фігури в (x, y) батька."""
    return (_c("PinX", x) + _c("PinY", y) + _c("Width", w) + _c("Height", h) + _c("LocPinX", w / 2, "Width*0.5")
            + _c("LocPinY", h / 2, "Height*0.5"))


def _chars(rows) -> str:
    out = ['<Section N="Character">']
    for i, (pt, bold, color) in enumerate(rows):
        out.append(f'<Row IX="{i}">' + _c("Font", "Calibri") + _c("Color", color) + _c("Style", 1 if bold else 0)
                   + _c("Case", 0) + _c("Pos", 0) + _c("FontScale", 1) + _c("Size", pt / 72, unit="PT")
                   + _c("DblUnderline", 0) + _c("Overline", 0) + _c("Strikethru", 0) + _c("Letterspace", 0)
                   + _c("ColorTrans", 0) + _c("LangID", "uk-UA") + "</Row>")
    return "".join(out) + "</Section>"


def _para(align) -> str:
    return '<Section N="Paragraph"><Row IX="0">' + _c("HorzAlign", {"left": 0, "center": 1, "right": 2}[align]) \
           + "</Row></Section>"


class _PageWriter:
    def __init__(self, page):
        self.p, self.shapes, self.connects, self.next_id = page, [], [], 1
        self.glue = {}                                   # id(chip) → (id групи, номер точки)
        for b in page.boxes:
            self._box(b)
        for w in page.wires:
            self._wire(w)
        for t in page.texts:
            self._text(t)
        for style, label, x, y in page.legend:
            self._legend(style, label, x, y)

    def _id(self) -> int:
        self.next_id += 1
        return self.next_id - 1

    def y(self, v) -> float:
        return self.p.h - v                              # у Visio вісь Y догори

    # ── пристрій ──────────────────────────────────────────────────────────────
    def _box(self, b):
        line, fill = COLORS[b.kind]
        gid = self._id()
        inner = []
        icon = 0.3 if b.align == "center" else 0.24
        # текст із іконкою ліворуч: для широкої смуги обидва по центру, для картки — від краю
        if b.align == "center":
            tw = max([text_w(b.title, TITLE_PT) * 1.08] + [text_w(x, LINE_PT) for x in b.lines]) + 0.1
            left = (b.w - tw - icon - 0.04) / 2
        else:
            tw, left = b.w - icon - 0.2, 0.09
        cx, cy = left + icon / 2, b.h / 2
        inner.append(self._icon(b.kind, cx, cy, icon, line))
        conn = []
        for ch in b.chips:
            ax, ay = ch.anchor
            if ch.w:                                     # точка з'єднання — на самому чипі: Visio обходить його
                cid = self._id()
                px, py = ax - ch.x, ch.h - (ay - ch.y)
                x, y = ch.x - b.x + ch.w / 2, b.h - (ch.y - b.y) - ch.h / 2
                inner.append(
                    f'<Shape ID="{cid}" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">' + _xform(x, y, ch.w, ch.h)
                    + _c("FillForegnd", "#FFFFFF") + _c("FillPattern", 1) + _c("LineColor", line)
                    + _c("LineWeight", 0.5 / 72) + _c("LinePattern", 1) + _c("VerticalAlign", 1)
                    + "".join(_c(m, 0.0) for m in ("LeftMargin", "RightMargin", "TopMargin", "BottomMargin"))
                    + _chars([(CHIP_PT, False, "#1E293B")]) + _para("center") + self._points([(px, py)], ch.w, ch.h)
                    + _rect(ch.w, ch.h)
                    + f'<Text><cp IX="0"/><pp IX="0"/>{escape(ch.text)}</Text></Shape>')
                self.glue[id(ch)] = (cid, 1)
            else:
                conn.append((ax - b.x, b.h - (ay - b.y)))
                self.glue[id(ch)] = (gid, len(conn))
        props = "".join(f'<Row N="Row_{i}">' + _c("Value", v, unit="STR") + _c("Label", k) + _c("Type", 0) + "</Row>"
                        for i, (k, v) in enumerate({"Назва": b.title, **b.data}.items(), 1))
        text = f'<cp IX="0"/><pp IX="0"/>{escape(b.title)}'
        if b.lines:
            text += '<cp IX="1"/>' + "".join("\n" + escape(x) for x in b.lines)
        tx = left + icon + 0.04
        self.shapes.append(
            f'<Shape ID="{gid}" NameU={quoteattr("Device." + str(gid))} Name={quoteattr(f"{b.title}.{gid}")} Type="Group" '
            'LineStyle="0" FillStyle="0" TextStyle="0">'
            + _xform(b.x + b.w / 2, self.y(b.y + b.h / 2), b.w, b.h)
            + _c("TxtPinX", tx, f"Width*{_n(tx / b.w)}") + _c("TxtPinY", b.h / 2, "Height*0.5")
            + _c("TxtWidth", tw) + _c("TxtHeight", b.h, "Height*1") + _c("TxtLocPinX", 0.0)
            + _c("TxtLocPinY", b.h / 2, "TxtHeight*0.5")
            + _c("ObjType", 1) + _c("SelectMode", 0) + _c("DisplayMode", 1)
            + _c("FillForegnd", "#FFFFFF" if b.ghost else fill) + _c("FillPattern", 1)
            + _c("LineColor", line) + _c("LineWeight", (1.0 if b.ghost else 1.5) / 72) + _c("LinePattern", 2 if b.ghost else 1)
            + _c("Rounding", 0.05) + _c("VerticalAlign", 1)
            + "".join(_c(m, 0.0) for m in ("LeftMargin", "RightMargin", "TopMargin", "BottomMargin"))
            + _chars([(TITLE_PT, True, "#1A2B4A"), (LINE_PT, False, "#475569")][:2 if b.lines else 1])
            + _para("left") + self._points(conn, b.w, b.h)
            + f'<Section N="Property">{props}</Section>' + _rect(b.w, b.h)
            + f"<Text>{text}</Text><Shapes>{''.join(inner)}</Shapes></Shape>")

    @staticmethod
    def _points(pts, w, h) -> str:
        """Точки з'єднання; координати прив'язано до розмірів фігури, щоб пережили її розтягування."""
        if not pts:
            return ""
        return '<Section N="Connection">' + "".join(
            f'<Row T="Connection" IX="{i}">' + _c("X", x, f"Width*{_n(x / w)}") + _c("Y", y, f"Height*{_n(y / h)}")
            + _c("DirX", 0) + _c("DirY", 0) + _c("Type", 0) + _c("AutoGen", 0) + "</Row>"
            for i, (x, y) in enumerate(pts)) + "</Section>"

    def _icon(self, kind, cx, cy, size, color) -> str:
        geoms = []
        for i, st in enumerate(ICONS[kind]):
            if st[0] == "e":
                _t, x, y, rx, ry = st
                rows = [("E", x * size, (1 - y) * size, rx * size, ry * size)]
            else:
                rows = [("M" if k == 0 else "L", x * size, (1 - y) * size) for k, (x, y) in enumerate(st[1])]
            geoms.append(_geom(rows, i, no_fill=True))
        return (f'<Shape ID="{self._id()}" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">'
                + _xform(cx, cy, size, size) + _c("LineColor", color) + _c("LineWeight", 1.0 / 72) + _c("LinePattern", 1)
                + _c("FillPattern", 0) + "".join(geoms) + "</Shape>")

    # ── з'єднувач ─────────────────────────────────────────────────────────────
    def _wire(self, w):
        sid = self._id()
        (ga, ia), (gb, ib) = self.glue[id(w.ca)], self.glue[id(w.cb)]
        pts = [(x, self.y(y)) for x, y in w.pts]
        (bx, by), (ex, ey) = pts[0], pts[-1]
        color, weight, pattern, _dash = WIRE[w.style]
        rows = [("M" if i == 0 else "L", x - bx, y - by) for i, (x, y) in enumerate(pts)]
        # у майстра три точки: зайву для прямої лінії треба вилучити явно, інакше вона успадкується
        spare = '<Row T="LineTo" IX="3" Del="1"/>' if len(rows) == 2 else ""
        pa = f"PAR(PNT(Sheet.{ga}!Connections.X{ia},Sheet.{ga}!Connections.Y{ia}))"
        pb = f"PAR(PNT(Sheet.{gb}!Connections.X{ib},Sheet.{gb}!Connections.Y{ib}))"
        self.shapes.append(
            f'<Shape ID="{sid}" NameU="Dynamic connector.{sid}" Name={quoteattr(f"Лінія.{sid}")} Type="Shape" Master="2">'
            + _c("PinX", (bx + ex) / 2, "Inh") + _c("PinY", (by + ey) / 2, "Inh")
            + _c("Width", ex - bx, "GUARD(EndX-BeginX)") + _c("Height", ey - by, "GUARD(EndY-BeginY)")
            + _c("LocPinX", (ex - bx) / 2, "Inh") + _c("LocPinY", (ey - by) / 2, "Inh")
            + _c("BeginX", bx, pa) + _c("BeginY", by, pa) + _c("EndX", ex, pb) + _c("EndY", ey, pb)
            + _c("BegTrigger", 2, f"_XFTRIGGER(Sheet.{ga}!EventXFMod)") + _c("EndTrigger", 2, f"_XFTRIGGER(Sheet.{gb}!EventXFMod)")
            + _c("LineColor", color) + _c("LineWeight", weight / 72) + _c("LinePattern", pattern) + _c("Rounding", 0.06)
            + _geom(rows, no_fill=True).replace("</Section>", spare + "</Section>") + "</Shape>")
        self.connects.append(f'<Connect FromSheet="{sid}" FromCell="BeginX" FromPart="9" ToSheet="{ga}" '
                             f'ToCell="Connections.X{ia}" ToPart="{99 + ia}"/>'
                             f'<Connect FromSheet="{sid}" FromCell="EndX" FromPart="12" ToSheet="{gb}" '
                             f'ToCell="Connections.X{ib}" ToPart="{99 + ib}"/>')

    # ── підписи ───────────────────────────────────────────────────────────────
    def _text(self, t):
        h = t.size / 72 * 1.4
        self.shapes.append(
            f'<Shape ID="{self._id()}" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">'
            + _xform(t.x + t.w / 2, self.y(t.y + h / 2), t.w, h) + _c("LinePattern", 0) + _c("FillPattern", 0)
            + _c("VerticalAlign", 1) + _c("LeftMargin", 0.0) + _c("RightMargin", 0.0)
            + _chars([(t.size, t.bold, t.color)]) + _para("left")
            + f'<Text><cp IX="0"/><pp IX="0"/>{escape(t.text)}</Text></Shape>')

    def _legend(self, style, label, x, y):
        color, weight, pattern, _d = WIRE[style]
        self.shapes.append(
            f'<Shape ID="{self._id()}" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">'
            + _xform(x + 0.22, self.y(y), 0.44, 0.02) + _c("LineColor", color) + _c("LineWeight", weight / 72)
            + _c("LinePattern", pattern) + _geom([("M", 0.0, 0.01), ("L", 0.44, 0.01)], no_fill=True) + "</Shape>")
        self._text(Text(x + 0.52, y - 0.08, text_w(label, 8) + 0.2, label, 8))

    def xml(self) -> str:
        conn = f"<Connects>{''.join(self.connects)}</Connects>" if self.connects else ""
        return f"{_HEAD}<PageContents {_NS}><Shapes>{''.join(self.shapes)}</Shapes>{conn}</PageContents>"


# ── Незмінні частини пакета ───────────────────────────────────────────────────

_LAYER = ('<Section N="Layer"><Row IX="0">' + _c("Name", "З'єднання") + _c("Color", 255) + _c("Status", 0) + _c("Visible", 1)
          + _c("Print", 1) + _c("Active", 0) + _c("Lock", 0) + _c("Snap", 1) + _c("Glue", 1) + _c("NameUniv", "Connector")
          + _c("ColorTrans", 0) + "</Row></Section>")


def _document() -> str:
    style = "".join([
        _c("EnableLineProps", 1), _c("EnableFillProps", 1), _c("EnableTextProps", 1), _c("HideForApply", 0),
        _c("LineWeight", 0.01), _c("LineColor", 0), _c("LinePattern", 1), _c("Rounding", 0.0), _c("EndArrowSize", 2),
        _c("BeginArrow", 0), _c("EndArrow", 0), _c("LineCap", 0), _c("BeginArrowSize", 2),
        _c("FillForegnd", 1), _c("FillBkgnd", 0), _c("FillPattern", 1), _c("ShdwForegnd", 0), _c("ShdwPattern", 0),
        _c("LeftMargin", 0.03), _c("RightMargin", 0.03), _c("TopMargin", 0.02), _c("BottomMargin", 0.02),
        _c("VerticalAlign", 1), _c("TextBkgnd", 0), _c("DefaultTabStop", 0.5), _c("TextDirection", 0),
        '<Section N="Character"><Row IX="0">', _c("Font", "Calibri"), _c("Color", 0), _c("Style", 0),
        _c("Case", 0), _c("Pos", 0), _c("FontScale", 1), _c("Size", 8 / 72, unit="PT"), _c("Letterspace", 0),
        _c("ColorTrans", 0), _c("LangID", "uk-UA"), "</Row></Section>",
        '<Section N="Paragraph"><Row IX="0">', _c("IndFirst", 0), _c("IndLeft", 0), _c("IndRight", 0),
        _c("SpLine", -1.2), _c("SpBefore", 0), _c("SpAfter", 0), _c("HorzAlign", 1), "</Row></Section>"])
    return (f'{_HEAD}<VisioDocument {_NS}><DocumentSettings TopPage="0" DefaultTextStyle="0" DefaultLineStyle="0" '
            'DefaultFillStyle="0" DefaultGuideStyle="0"><GlueSettings>9</GlueSettings><SnapSettings>65847</SnapSettings>'
            "<SnapExtensions>34</SnapExtensions><DynamicGridEnabled>1</DynamicGridEnabled></DocumentSettings>"
            f'<StyleSheets><StyleSheet ID="0" NameU="No Style" Name="No Style">{style}</StyleSheet></StyleSheets>'
            "</VisioDocument>")


def _master() -> str:
    """З'єднувач «Dynamic connector»: Visio впізнає його за NameU та BaseID і сам перекладає маршрут."""
    return (f'{_HEAD}<MasterContents {_NS}><Shapes><Shape ID="5" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">'
            + _c("PinX", 1.5, "GUARD((BeginX+EndX)/2)") + _c("PinY", 1.5, "GUARD((BeginY+EndY)/2)")
            + _c("Width", 1.0, "GUARD(EndX-BeginX)") + _c("Height", -1.0, "GUARD(EndY-BeginY)")
            + _c("LocPinX", 0.5, "GUARD(Width*0.5)") + _c("LocPinY", -0.5, "GUARD(Height*0.5)")
            + _c("Angle", 0, "GUARD(0DA)") + _c("FlipX", 0, "GUARD(FALSE)") + _c("FlipY", 0, "GUARD(FALSE)")
            + _c("ResizeMode", 0) + _c("BeginX", 1.0) + _c("BeginY", 2.0) + _c("EndX", 2.0) + _c("EndY", 1.0)
            + _c("LockHeight", 1) + _c("LockCalcWH", 1) + _c("NoAlignBox", 1) + _c("DynFeedback", 2) + _c("GlueType", 2)
            + _c("ObjType", 2) + _c("NoLiveDynamics", 1) + _c("ShapeSplittable", 1) + _c("LayerMember", "0")
            + _geom([("M", 0.0, 0.0), ("L", 0.0, -1.0), ("L", 1.0, -1.0)], no_fill=True)
            + "</Shape></Shapes></MasterContents>")


def _masters() -> str:
    return (f'{_HEAD}<Masters {_NS}><Master ID="2" NameU="Dynamic connector" IsCustomNameU="1" Name="Dynamic connector" '
            'IconSize="1" AlignName="2" MatchByName="1" IconUpdate="1" UniqueID="{002A9CFF-0000-0000-8E40-00608CF305B2}" '
            'BaseID="{F7290A45-E3AD-11D2-AE4F-006008C9F5A9}" PatternFlags="0" Hidden="0" MasterType="0">'
            '<PageSheet LineStyle="0" FillStyle="0" TextStyle="0">' + _c("PageWidth", 3.0) + _c("PageHeight", 3.0)
            + _c("PageScale", 1.0) + _c("DrawingScale", 1.0) + _c("DrawingSizeType", 4) + _c("DrawingScaleType", 0)
            + _LAYER + '</PageSheet><Rel r:id="rId1"/></Master></Masters>')


def _pages(pages) -> str:
    out, used = [], set()
    for i, p in enumerate(pages):
        name = base = p.name[:28] or "Сторінка"
        n = 2
        while name.lower() in used:                      # імена сторінок у Visio мають бути різні
            name, n = f"{base} ({n})", n + 1
        used.add(name.lower())
        landscape = p.w >= p.h
        out.append(
            f'<Page ID="{i}" NameU={quoteattr(name)} Name={quoteattr(name)} IsCustomName="1" IsCustomNameU="1" ViewScale="-1" '
            f'ViewCenterX="{_n(p.w / 2)}" ViewCenterY="{_n(p.h / 2)}"><PageSheet LineStyle="0" FillStyle="0" TextStyle="0">'
            + _c("PageWidth", float(p.w)) + _c("PageHeight", float(p.h)) + _c("PageScale", 1 / 25.4, unit="MM")
            + _c("DrawingScale", 1 / 25.4, unit="MM") + _c("DrawingSizeType", 3) + _c("DrawingScaleType", 0)
            + _c("DrawingResizeType", 1) + _c("RouteStyle", 1) + _c("LineJumpStyle", 0)
            + _c("PrintPageOrientation", 2 if landscape else 1) + _c("PaperKind", 9)
            + _c("OnPage", 1) + _c("PagesX", 1) + _c("PagesY", 1)            # друк: уся сторінка на один аркуш
            + "".join(_c(m, 0.25) for m in ("PageLeftMargin", "PageRightMargin", "PageTopMargin", "PageBottomMargin"))
            + _LAYER + f'</PageSheet><Rel r:id="rId{i + 1}"/></Page>')
    return f"{_HEAD}<Pages {_NS}>{''.join(out)}</Pages>"


def _rels(items) -> str:
    return (_HEAD + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="{t}" Target="{target}"/>' for i, (t, target) in enumerate(items, 1))
            + "</Relationships>")


def write_vsdx(pages: list, path: str, title: str = "Схема мережі"):
    """Записати сторінки у файл .vsdx."""
    ct = "application/vnd.ms-visio."
    types = [("/visio/document.xml", ct + "drawing.main+xml"), ("/visio/masters/masters.xml", ct + "masters+xml"),
             ("/visio/masters/master1.xml", ct + "master+xml"), ("/visio/pages/pages.xml", ct + "pages+xml"),
             ("/visio/windows.xml", ct + "windows+xml"),
             ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml")]
    types += [(f"/visio/pages/page{i}.xml", ct + "page+xml") for i in range(1, len(pages) + 1)]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    parts = {
        "[Content_Types].xml": _HEAD + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + "".join(f'<Override PartName="{p}" ContentType="{t}"/>' for p, t in types) + "</Types>",
        "_rels/.rels": _rels([(_REL + "document", "visio/document.xml"),
                              ("http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
                               "docProps/core.xml")]),
        "docProps/core.xml": _HEAD + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
            'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{escape(title)}</dc:title><dc:creator>network-documentr</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>',
        "visio/document.xml": _document(),
        "visio/_rels/document.xml.rels": _rels([(_REL + "masters", "masters/masters.xml"),
                                                (_REL + "pages", "pages/pages.xml"),
                                                (_REL + "windows", "windows.xml")]),
        # за специфікацією частина необов'язкова, але без неї Visio 2016+ відмовляється відкривати файл
        "visio/windows.xml": f'{_HEAD}<Windows ClientWidth="1600" ClientHeight="900" {_NS}><Window ID="0" '
            'WindowType="Drawing" WindowState="1073741824" WindowLeft="0" WindowTop="0" WindowWidth="1600" '
            f'WindowHeight="900" ContainerType="Page" Page="0" ViewScale="-1" ViewCenterX="{_n(pages[0].w / 2)}" '
            f'ViewCenterY="{_n(pages[0].h / 2)}"><ShowGrid>0</ShowGrid><ShowConnectionPoints>0</ShowConnectionPoints>'
            "</Window></Windows>",
        "visio/masters/masters.xml": _masters(),
        "visio/masters/_rels/masters.xml.rels": _rels([(_REL + "master", "master1.xml")]),
        "visio/masters/master1.xml": _master(),
        "visio/pages/pages.xml": _pages(pages),
        "visio/pages/_rels/pages.xml.rels": _rels([(_REL + "page", f"page{i}.xml") for i in range(1, len(pages) + 1)]),
    }
    for i, p in enumerate(pages, 1):
        parts[f"visio/pages/page{i}.xml"] = _PageWriter(p).xml()
        parts[f"visio/pages/_rels/page{i}.xml.rels"] = _rels([(_REL + "master", "../masters/master1.xml")])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, text)
