#!/usr/bin/env python3
"""中継基板のプリント基板 (発注用のガーバーデータ) を作る。

    pip install gerbonara
    python hardware/pcb/make_pcb.py

- 回路・部品の行・線の番号は hardware/wiring/make_diagrams.py のデータをそのまま使う。
  ストリップ基板で作る中継基板と、回路・線の番号・行の番号が同じになる
- 並べ方は、手ではんだ付けしやすいようにストリップ基板より広げてある (r3):
    - 部品の列の間隔は 5.08mm (ストリップ基板と r2 までは 2.54mm)。行の間隔は 2.54mm のまま
    - 線をはんだ付けする穴は、基板の上と下のふちに 2 段の互いちがいに並べる (穴どうしは 7mm 以上はなれる)
    - 行は裏面の横の配線。線の穴へは、部品の列の間を通る表面の縦の配線でつなぐ。
      縦の配線と行は、小さな穴 (ビア) でつながる
- 出力:
    hardware/pcb/hub_child/ , hub_master/      ガーバーデータ (1 層ずつのファイル)
    hardware/pcb/hayaoshi-hub-child-r3.zip など  基板メーカーにそのままアップロードする zip
    docs/images/pcb/*.svg                       表と裏の見た目
- 書き出したファイルを読み直して、銅はくのつながり・すき間・穴・印刷の重なりを調べる。
  問題があればエラーで止まる
"""
from __future__ import annotations

import math
import re
import sys
import warnings
import zipfile
from pathlib import Path

warnings.simplefilter("ignore")

from gerbonara import ExcellonFile, GerberFile  # noqa: E402
from gerbonara.apertures import CircleAperture  # noqa: E402
from gerbonara.cad.primitives import Board, Graphics, Line, Newstroke, Pad, THTPad, ThroughViaStack  # noqa: E402
from gerbonara.utils import MM  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "wiring"))
import make_diagrams as wd  # noqa: E402

REV = "r3"
IMG = HERE.parents[1] / "docs" / "images" / "pcb"

P = 2.54  # 行の間隔 (部品の足が上下に並ぶ間隔)
COL_P = 5.08  # 部品の列の間隔
BAND_GAP = 5.08  # いちばん上 (下) の行から、線の穴の 1 段目まで
BAND_P = 5.08  # 線の穴の 1 段目と 2 段目の間
EDGE = 0.8  # 基板の端から文字までの余白
HOLE_PART, PAD_PART = 1.0, 1.9  # 部品の足: 穴の直径, パッドの直径
HOLE_DIODE, PAD_DIODE = 1.1, 2.0  # ダイオードは足が太い
HOLE_WIRE, PAD_WIRE = 1.3, 2.8  # 線をはんだ付けする穴
HOLE_VIA, PAD_VIA = 0.7, 1.4  # 表と裏の配線をつなぐ穴 (ビア)。はんだ付けはしない
WIRE_LABEL_GAP = 0.35  # 線の穴のパッドと、その番号の印刷のすき間
TRACE_POWER, TRACE_SIGNAL = 1.2, 0.6  # 配線の幅
POWER_NETS = {"gnd", "5v", "bat", "led5", "mcu5"}
SILK_W = 0.16  # 印刷の線の太さ (0.15mm より細いと印刷されないことがある)
F_WIRE, F_ROW, F_PART = 1.3, 1.0, 1.0  # 文字の高さ: 線の番号 / 行の番号 / 部品の値 (1mm 以上が読みやすい)
MIN_WIRE_PITCH = 7.0  # 線の穴どうしの中心の間隔の下限
MIN_PART_PITCH = 5.0  # となりの列の部品の穴との間隔の下限 (同じ部品の足どうしは除く)
MIN_GAP = 0.3  # 別の配線どうしのすき間の下限
MIN_EDGE = 0.5  # 銅はくと基板の端のすき間の下限
MIN_RING = 0.3  # 穴のまわりの銅はくの幅の下限
MIN_SILK = 0.1  # 印刷と、パッド・ビアのすき間の下限

# 部品の足の穴を、自分の行の線からずらして置く所: {端子: (列, 行)}。同じ列の中でだけずらせる。
# ずらした穴は、まっすぐな短い配線で自分の行につなぐ。行がそのまま銅はくになっているストリップ基板では
# できないので、注文する基板だけの工夫。
# - Cc.1: セラミックコンデンサ 0.1µF は足の間隔が 5.08mm。7 行と 4 行の間 (7.62mm) のままだと、
#   足を広げないと入らない。7 行側の足の穴を 6 行の高さに置いて、穴の間隔を 5.08mm にする
#   (h 列の 6 行の所には、ほかの配線が通っていない)
PAD_MOVE = {"Cc.1": ("h", 6)}

NAMING = {
    "top copper": "{board_name}.GTL", "bottom copper": "{board_name}.GBL",
    "top mask": "{board_name}.GTS", "bottom mask": "{board_name}.GBS",
    "top silk": "{board_name}.GTO", "bottom silk": "{board_name}.GBO",
    "top paste": "{board_name}.GTP", "bottom paste": "{board_name}.GBP",
    "inner copper": "{board_name}.G{layer_number}", "mechanical outline": "{board_name}.GKO",
    "drill unknown": "{board_name}.DRL", "drill plated": "{board_name}-PTH.DRL",
    "drill nonplated": "{board_name}-NPTH.DRL", "other comments": "{board_name}.GM2",
}
_font = Newstroke()


def text_width(s: str, size: float) -> float:
    xs = [x for stroke in _font.render(s, size=size) for x, _y in stroke]
    return max(xs) if xs else 0.0


def text_strokes(x, y, s, size, h="center", rot=0.0, flip=False) -> list:
    """文字を折れ線の集まりにする (図の座標。下向きが +y)。(x, y) は文字の上下の中央。
    rot は反時計回り (ラジアン)、flip は裏面用 (左右反転)"""
    w = text_width(s, size)
    ox = {"left": 0.0, "center": -w / 2, "right": -w}[h]
    cos, sin = math.cos(rot), math.sin(rot)
    out = []
    for stroke in _font.render(s, size=size):
        pts = []
        for gx, gy in stroke:  # フォントは下向きが +y で、文字は y = -size 〜 0 にある
            lx, ly = gx + ox, -(gy + 0.55 * size)
            if flip:
                lx = -lx
            pts.append((x + lx * cos - ly * sin, y - (lx * sin + ly * cos)))
        out.append(pts)
    return out


class Design:
    """1 枚の基板。座標は左上が原点・下向きが +y (図と同じ向き)。書き出すときに上下を反転する"""

    def __init__(self, kind: str):
        self.kind = kind
        self.master = kind == "master"
        self.name = f"hayaoshi-hub-{kind}-{REV}"
        self.rows = wd.ROWS_MASTER if self.master else wd.ROWS_CHILD
        self.info = wd.row_info(self.master)
        wires = wd.MASTER_WIRES if self.master else wd.CHILD_WIRES
        self.parts = wd.parts_for(self.master)
        self.jumpers = [p for p in self.parts if p.kind == "jumper"]
        short_jumpers = [j for j in self.jumpers if j.pins[0][1] == j.pins[1][1] and abs(j.pins[0][2] - j.pins[1][2]) == 1]

        # 部品が使う列を、あいだをつめて 5.08mm おきに並べる (使っていない列は飛ばす)
        used = sorted({wd.COLS.index(c) for p in self.parts if p not in self.jumpers or p in short_jumpers
                       for _n, c, _r in p.pins})
        self.col_slot = {ci: k for k, ci in enumerate(used)}
        self.x0 = EDGE + 1.35 + 2.6  # いちばん左の列の x。行の番号はそのすぐ左に印刷する
        self.row_x = self.x0 - 2.6
        self.y0 = EDGE + F_WIRE + WIRE_LABEL_GAP + PAD_WIRE / 2 + BAND_P + BAND_GAP  # 1 行の y

        # 行のつながり (ジャンパーでつながっている行は同じ仲間)
        self.row_group = {r: r for r in range(1, self.rows + 1)}
        for j in self.jumpers:
            a, b = self.row_group[j.pins[0][2]], self.row_group[j.pins[1][2]]
            for r in self.row_group:
                if self.row_group[r] == b:
                    self.row_group[r] = a

        # 線の穴: {線の番号: (帯 "T" 上 / "B" 下, 通りの番号, 行)}
        self.wire_pos, self.n_street = self.place_wires(wires)
        last_part_x = max(self.x(ci) for ci in used)
        self.W = round(max(self.street_x(self.n_street - 1) + PAD_WIRE / 2 + EDGE, last_part_x + 5.0 + EDGE), 1)
        label_room = PAD_WIRE / 2 + WIRE_LABEL_GAP + F_WIRE
        self.H = round(self.y(self.rows) + BAND_GAP + BAND_P + label_room + 0.7 + F_ROW + EDGE, 1)

        # パッド: {(x, y): (穴, パッド, 端子の名前)}
        self.pads: dict = {}
        self.pad_row: dict = {}  # 端子の名前 → つながる行 (穴をずらしてあっても、もとの行)
        self.pin_pos: dict = {}  # 端子の名前 → 穴の位置
        moved = []  # [(x, 穴の y, 行の y, 行)]
        for p in self.parts:
            if p.kind == "jumper":
                continue
            hole, pad = (HOLE_DIODE, PAD_DIODE) if p.kind == "diode" else (HOLE_PART, PAD_PART)
            for pin, c, r in p.pins:
                name = f"{p.key}.{pin}"
                mc, mr = PAD_MOVE.get(name, (c, r))
                assert mc == c, f"{name}: 穴をずらせるのは同じ列の中だけです"
                pos = self.xy(mc, mr)
                assert pos not in self.pads, f"穴が重なっています: {name}"
                self.pads[pos] = (hole, pad, name)
                self.pad_row[name], self.pin_pos[name] = r, pos
                if mr != r:
                    moved.append((pos[0], pos[1], self.y(r), r))
        for num, (band, n, row) in self.wire_pos.items():
            pos = (round(self.street_x(n), 4), round(self.band_y(band, n), 4))
            assert pos not in self.pads, f"穴が重なっています: 線 {num}"
            self.pads[pos] = (HOLE_WIRE, PAD_WIRE, f"W{num}")
            self.pad_row[f"W{num}"], self.pin_pos[f"W{num}"] = row, pos

        # 配線: [(x1, y1, x2, y2, 幅)]。行は裏、通り (縦) は表。ビアが表と裏をつなぐ
        self.bottom: list = []
        self.top: list = []
        self.vias: dict = {}  # {(x, y): 行}
        by_street: dict = {}
        for num, (band, n, row) in self.wire_pos.items():
            by_street.setdefault(n, {})[band] = (num, row)
        for n, ends in sorted(by_street.items()):
            x = round(self.street_x(n), 4)
            t, b = ends.get("T"), ends.get("B")
            if t and b and self.row_group[t[1]] == self.row_group[b[1]]:
                # 上と下の線の穴が同じ仲間: 1 本の縦の配線でつなぐ (行をまたぐジャンパーの代わりにもなる)
                self.top.append((x, self.band_y("T", n), x, self.band_y("B", n), self.width(t[1])))
                self.vias[(x, round(self.y(t[1]), 4))] = t[1]
                self.vias[(x, round(self.y(b[1]), 4))] = b[1]
                continue
            if t and b:
                assert t[1] < b[1], f"通り {n}: 上の線 {t[0]} ({t[1]} 行) が、下の線 {b[0]} ({b[1]} 行) より下の行にあります"
            for band, end in (("T", t), ("B", b)):
                if end:
                    self.top.append((x, self.band_y(band, n), x, self.y(end[1]), self.width(end[1])))
                    self.vias[(x, round(self.y(end[1]), 4))] = end[1]
        for r in range(1, self.rows + 1):
            # その行につながる穴の x (ずらした穴も、同じ x で行の線まで配線を下ろすので入れる)
            xs = [x for (x, _y), (_h, _d, name) in self.pads.items() if self.pad_row[name] == r and not name.startswith("W")]
            xs += [x for (x, _y), row in self.vias.items() if row == r]
            xs += [self.x(wd.COLS.index(c)) for j in short_jumpers for _n, c, rr in j.pins if rr == r]
            if len(set(xs)) >= 2:
                self.bottom.append((min(xs), self.y(r), max(xs), self.y(r), self.width(r)))
        for j in short_jumpers:  # となりの行どうしのジャンパー: 裏でまっすぐつなぐ
            (_n1, c1, r1), (_n2, _c2, r2) = j.pins
            x = self.x(wd.COLS.index(c1))
            self.bottom.append((x, self.y(r1), x, self.y(r2), TRACE_POWER))
        for x, y_pad, y_row, r in moved:  # ずらした穴から、自分の行の線まで
            self.bottom.append((x, y_pad, x, y_row, self.width(r)))

    def place_wires(self, wires: list) -> tuple:
        """線の穴の場所を決める。
        - 行の番号が小さい方の半分を上の帯、大きい方の半分を下の帯に置く。こうすると、どの通りでも
          「上の帯へ行く縦の配線」が「下の帯へ行く縦の配線」より上にあるので、ぶつからない
        - 上の帯は左から行の小さい順、下の帯は左から行の大きい順に並べる
        - 穴は 2 段の互いちがい: 偶数番の通りは内側の段、奇数番の通りは外側の段"""
        ends = []
        for w in wires:
            hub_ends = [e for e in (w.a, w.b) if e[0] == "hub"]
            assert len(hub_ends) <= 1, f"線 {w.num}: 両はしが中継基板の線には対応していません"
            ends += [(row, w.num) for _hub, row, _side in hub_ends]
        ends.sort()
        half = (len(ends) + 1) // 2
        top, bottom = ends[:half], sorted(ends[half:], reverse=True)
        pos = {num: ("T", n, row) for n, (row, num) in enumerate(top)}
        pos.update({num: ("B", n, row) for n, (row, num) in enumerate(bottom)})
        return pos, max(len(top), len(bottom))

    def width(self, row: int) -> float:
        return TRACE_POWER if self.info[row][1] in POWER_NETS else TRACE_SIGNAL

    def x(self, ci: int) -> float:
        return self.x0 + self.col_slot[ci] * COL_P

    def y(self, row: float) -> float:
        return self.y0 + (row - 1) * P

    def xy(self, col: str, row: float) -> tuple:
        return (round(self.x(wd.COLS.index(col)), 4), round(self.y(row), 4))

    def street_x(self, n: int) -> float:
        """通り (表面の縦の配線が通る所) の x。部品の列と列のちょうど真ん中"""
        return self.x0 + COL_P / 2 + n * COL_P

    def band_y(self, band: str, n: int) -> float:
        step = BAND_GAP + (n % 2) * BAND_P
        return self.y(1) - step if band == "T" else self.y(self.rows) + step

    # ---- 期待するつながり (行とジャンパーから求める) ----
    def expected_nets(self) -> set:
        groups: dict = {}
        for name, row in self.pad_row.items():
            groups.setdefault(self.row_group[row], set()).add(name)
        return {frozenset(g) for g in groups.values()}

    # ---- 基板を組み立てる ----
    def build(self) -> Board:
        b = Board(self.W, self.H, corner_radius=1.5)
        fy = lambda y: self.H - y  # noqa: E731  ガーバーは上向きが +y
        silk = CircleAperture(SILK_W, unit=MM)
        top_silk: list = []
        bottom_silk: list = []
        lands = [(x, y, dia / 2) for (x, y), (_h, dia, _n) in self.pads.items()] + [(x, y, PAD_VIA / 2) for x, y in self.vias]

        def line(x1, y1, x2, y2):
            top_silk.append(Line(x1, fy(y1), x2, fy(y2), aperture=silk, unit=MM))

        def poly(pts, close=False):
            pts = list(pts) + ([pts[0]] if close else [])
            for (x1, y1), (x2, y2) in zip(pts[:-1], pts[1:]):
                line(x1, y1, x2, y2)

        def room(strokes) -> float:
            """文字と、いちばん近いパッド・ビアのすき間"""
            return min((math.hypot(px - lx, py - ly) - r - SILK_W / 2 for pts in strokes for px, py in pts for lx, ly, r in lands),
                       default=9.9)

        def text(x, y, s, size, h="center", rot=0.0, flip=False):
            """文字を線で描く。ライブラリの Text は文字が上下逆さになるので使わない"""
            for pts in text_strokes(x, y, s, size, h, rot, flip):
                for (x1, y1), (x2, y2) in zip(pts[:-1], pts[1:]):
                    (bottom_silk if flip else top_silk).append(Line(x1, fy(y1), x2, fy(y2), aperture=silk, unit=MM))

        def text_clear(s, size, places):
            """places = [(x, y, 回転)] の中で、パッドやビアにかからない最初の場所に文字を描く"""
            for x, y, rot in places:
                if room(text_strokes(x, y, s, size, rot=rot)) >= 0.25:
                    return text(x, y, s, size, rot=rot)
            raise SystemExit(f"{self.name}: 「{s}」を印刷できる場所がありません")

        stacks: dict = {}
        for (x, y), (hole, dia, _name) in self.pads.items():
            stack = stacks.setdefault((hole, dia), THTPad.circle(hole, dia, paste=False))
            b.add(Pad(x, fy(y), stack))
        # ビア。tented=False にすると、はんだ付け用の窓 (マスクの開口) を作らない = 緑の膜でおおわれる
        # (ライブラリの Via は基板に追加できないので、同じ形のパッドとして置く)
        via = ThroughViaStack(HOLE_VIA, PAD_VIA, tented=False)
        for x, y in self.vias:
            b.add(Pad(x, fy(y), via))
        lines = lambda traces: [Line(x1, fy(y1), x2, fy(y2), aperture=CircleAperture(w, unit=MM), unit=MM)  # noqa: E731
                                for x1, y1, x2, y2, w in traces]
        b.add(Graphics(0, 0, bottom_copper=lines(self.bottom), top_copper=lines(self.top)))

        # 行の番号 (部品のすぐ左) と、線の番号 (それぞれの穴の外側 = 基板のふち側)
        text(self.row_x, self.y(1) - 1.9, "ROW", F_ROW)
        for r in range(1, self.rows + 1):
            text(self.row_x, self.y(r), str(r), F_ROW)
        off = PAD_WIRE / 2 + WIRE_LABEL_GAP + F_WIRE / 2
        for num, (band, n, _row) in self.wire_pos.items():
            x, y = self.pin_pos[f"W{num}"]
            text(x, y - off if band == "T" else y + off, str(num), F_WIRE)

        # 部品の形と値
        for p in self.parts:
            if p.kind == "jumper":
                continue
            pts = [self.pin_pos[f"{p.key}.{n}"] for n, _c, _r in p.pins]
            (xa, ya), (xb, yb) = pts[0], pts[-1]
            x, top, bot = xa, min(ya, yb), max(ya, yb)
            cy = (top + bot) / 2
            label = wd.PCB_LABEL[p.label]
            if p.kind in ("res", "diode", "ccap"):
                half = (bot - top) / 2 - 1.3 if p.kind != "ccap" else min(1.75, (bot - top) / 2 - 1.25)
                poly([(x - 0.9, cy - half), (x + 0.9, cy - half), (x + 0.9, cy + half), (x - 0.9, cy + half)], close=True)
                if p.kind == "ccap" and cy - half > top + 1.3:  # 足の線 (穴と胴体の間があいているときだけ)
                    line(x, top + 1.3, x, cy - half)
                    line(x, cy + half, x, bot - 1.3)
                ty = cy
                if p.kind == "diode":  # 帯 = カソード (K) 側
                    ky = [yy for (n, _c, _r), (_xx, yy) in zip(p.pins, pts) if n == "K"][0]
                    sgn = -1 if ky < cy else 1
                    for d in (0.25, 0.45, 0.65):
                        line(x - 0.9, cy + sgn * (half - d), x + 0.9, cy + sgn * (half - d))
                    ty = cy - sgn * 0.4
                text(x, ty, label, F_PART, rot=math.pi / 2)
            elif p.kind == "ecap":
                r, n = 5.0, 90  # 直径 10mm の円。パッドやビアにかかる所は描かない
                ring = [(x + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]
                for q1, q2 in zip(ring[:-1], ring[1:]):
                    if all(math.hypot((q1[0] + q2[0]) / 2 - lx, (q1[1] + q2[1]) / 2 - ly) > lr + 0.45 for lx, ly, lr in lands):
                        line(*q1, *q2)
                for (n, _c, _r), (px, py) in zip(p.pins, pts):  # + − は、それぞれの穴の外側 (円の中)
                    text(px, py + (2.0 if py > cy else -2.0), "+" if n == "+" else "-", 1.6)
                text_clear(label, F_PART, [(x, cy, 0.0), (x + 2.9, cy, math.pi / 2), (x - 2.9, cy, math.pi / 2)])
            elif p.kind == "npn":
                # 3 つの穴を囲む枠。右の二重線が「印字のある平らな面」
                # (右どなりの通りにビアが来ることがあるので、右側は穴のすぐ外におさめる)
                poly([(x - 0.6, top - 1.4), (x + 1.2, top - 1.4), (x + 1.2, bot + 1.4), (x - 0.6, bot + 1.4),
                      (x - 1.6, bot + 0.4), (x - 1.6, top - 0.4)], close=True)
                line(x + 1.48, top - 1.4, x + 1.48, bot + 1.4)
                for (n, _c, _r), (px, py) in zip(p.pins, pts):
                    text_clear(n, F_ROW, [(px + 3.95, py, 0.0), (px - 3.95, py, 0.0)])
                text_clear(label, F_PART, [(x + 5.6, cy, math.pi / 2), (x - 5.6, cy, math.pi / 2), (x, top - 2.6, 0.0)])

        title = f"HAYAOSHI MK.1 HUB {'MASTER' if self.master else 'CHILD'} {REV}"
        text(self.W / 2, self.H - EDGE - F_ROW / 2, title, F_ROW)
        text(self.W / 2, self.H - EDGE - F_ROW / 2, "github.com/furdabu/hayaoshi-buzzer", F_ROW, flip=True)
        b.add(Graphics(0, 0, top_silk=top_silk, bottom_silk=bottom_silk))
        return b


# ============================================================================
#  書き出したファイルを読み直して調べる
# ============================================================================
def seg_dist(a, b) -> float:
    """線分 a=(x1,y1,x2,y2) と b の中心線どうしの最短距離"""
    def pt_seg(px, py, x1, y1, x2, y2):
        dx, dy = x2 - x1, y2 - y1
        if dx == 0 and dy == 0:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    def cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    a, b = a[:4], b[:4]
    a1, a2, b1, b2 = a[:2], a[2:4], b[:2], b[2:4]
    d1, d2, d3, d4 = cross(b1, b2, a1), cross(b1, b2, a2), cross(a1, a2, b1), cross(a1, a2, b2)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 * d2 != 0 and d3 * d4 != 0:
        return 0.0
    return min(pt_seg(*a1, *b), pt_seg(*a2, *b), pt_seg(*b1, *a), pt_seg(*b2, *a))


def shapes_of(path: Path) -> list:
    """ガーバーの図形を (x1, y1, x2, y2, 太さ) の線分にする (丸いパッドは長さ 0 の線分)"""
    out = []
    for o in GerberFile.open(path).objects:
        d = getattr(o.aperture, "diameter", None)
        assert d is not None, f"{path.name}: 丸以外の形があります"
        name = type(o).__name__
        if name == "Flash":
            out.append((o.x, o.y, o.x, o.y, d))
        elif name == "Line":
            out.append((o.x1, o.y1, o.x2, o.y2, d))
        elif name == "Arc":
            n = 48
            cx, cy = o.x1 + o.cx, o.y1 + o.cy
            r = math.hypot(o.cx, o.cy)
            a0, a1 = math.atan2(o.y1 - cy, o.x1 - cx), math.atan2(o.y2 - cy, o.x2 - cx)
            sweep = (a0 - a1) % (2 * math.pi) if o.clockwise else (a1 - a0) % (2 * math.pi)
            sweep = sweep or 2 * math.pi
            sign = -1 if o.clockwise else 1
            pts = [(cx + r * math.cos(a0 + sign * sweep * i / n), cy + r * math.sin(a0 + sign * sweep * i / n)) for i in range(n + 1)]
            out += [(*p, *q, d) for p, q in zip(pts[:-1], pts[1:])]
        else:
            raise AssertionError(f"{path.name}: 知らない図形 {name}")
    return out


def check(d: Design, out_dir: Path) -> list:
    fy = lambda y: d.H - y  # noqa: E731
    msgs = []
    layers = {"表": shapes_of(out_dir / f"{d.name}.GTL"), "裏": shapes_of(out_dir / f"{d.name}.GBL")}
    drills = [(o.x, o.y, o.tool.diameter) for o in ExcellonFile.open(out_dir / f"{d.name}-PTH.DRL").objects]
    nodes = [(side, i) for side, shapes in layers.items() for i in range(len(shapes))]
    shape = {(side, i): s for side, shapes in layers.items() for i, s in enumerate(shapes)}
    is_flash = lambda s: s[0] == s[2] and s[1] == s[3]  # noqa: E731

    # 1. つながり: 同じ面で重なっている図形と、同じ穴の表と裏のパッドをまとめる
    parent = {n: n for n in nodes}

    def find(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for side, shapes in layers.items():
        for i in range(len(shapes)):
            for j in range(i + 1, len(shapes)):
                if seg_dist(shapes[i], shapes[j]) < (shapes[i][4] + shapes[j][4]) / 2 - 1e-6:
                    parent[find((side, i))] = find((side, j))

    def flash_at(side, x, y):
        hit = [i for i, s in enumerate(layers[side]) if is_flash(s) and math.hypot(s[0] - x, s[1] - y) < 1e-3]
        assert len(hit) == 1, f"穴 ({x:.2f}, {y:.2f}) の{side}にパッドがありません"
        return (side, hit[0])

    ring = 9.9
    for x, y, dia in drills:
        top, bottom = flash_at("表", x, y), flash_at("裏", x, y)
        parent[find(top)] = find(bottom)  # 穴の中のめっきが表と裏をつなぐ
        ring = min(ring, (shape[top][4] - dia) / 2, (shape[bottom][4] - dia) / 2)
    nets: dict = {}
    for (x, y), (_hole, _dia, name) in d.pads.items():
        nets.setdefault(find(flash_at("裏", x, fy(y))), set()).add(name)
    actual, want = {frozenset(g) for g in nets.values()}, d.expected_nets()
    if actual != want:
        for g in sorted(want - actual, key=sorted):
            msgs.append("つながっていない / 違う: " + ", ".join(sorted(g)))
        for g in sorted(actual - want, key=sorted):
            msgs.append("基板ではこうなっている: " + ", ".join(sorted(g)))
    if {find(n) for n in nodes} != set(nets):
        msgs.append("どの部品や線の穴にもつながっていない銅はくがあります")

    # 2. 別の配線どうしのすき間 (面ごと)
    gap = (9.9, None, None)
    for side, shapes in layers.items():
        for i in range(len(shapes)):
            for j in range(i + 1, len(shapes)):
                if find((side, i)) != find((side, j)):
                    g = seg_dist(shapes[i], shapes[j]) - (shapes[i][4] + shapes[j][4]) / 2
                    if g < gap[0]:
                        gap = (g, f"{side} {shapes[i][:4]}", f"{shapes[j][:4]}")
    if gap[0] < MIN_GAP:
        msgs.append(f"配線のすき間が {gap[0]:.2f}mm しかありません ({gap[1]} と {gap[2]})")

    # 3. 穴の数と、穴のまわりの銅はく
    if len(drills) != len(d.pads) + len(d.vias):
        msgs.append(f"穴の数が合いません (穴 {len(drills)} 個、パッド {len(d.pads)} + ビア {len(d.vias)})")
    if ring < MIN_RING:
        msgs.append(f"穴のまわりの銅はくが {ring:.2f}mm しかありません")

    # 4. 基板の端までのすき間
    every = layers["表"] + layers["裏"]
    edge = min(min(s[0], s[2], d.W - s[0], d.W - s[2], s[1], s[3], d.H - s[1], d.H - s[3]) - s[4] / 2 for s in every)
    if edge < MIN_EDGE:
        msgs.append(f"銅はくが基板の端から {edge:.2f}mm しか離れていません")

    # 5. 印刷がパッドやビアに重なっていないか、基板からはみ出していないか
    silk = shapes_of(out_dir / f"{d.name}.GTO")
    lands = [s for s in layers["表"] if is_flash(s)]
    over = min((seg_dist(s, t) - (s[4] + t[4]) / 2 for s in silk for t in lands), default=9.9)
    if over < MIN_SILK:
        msgs.append(f"印刷がパッドかビアに近すぎます ({over:.2f}mm)")
    out = min(min(s[0], s[2], d.W - s[0], d.W - s[2], s[1], s[3], d.H - s[1], d.H - s[3]) - s[4] / 2
              for s in silk + shapes_of(out_dir / f"{d.name}.GBO"))
    if out < 0.3:
        msgs.append(f"印刷が基板の端に近すぎます ({out:.2f}mm)")

    # 6. 穴どうしの間隔 (中心から中心): 線の穴どうし / 線の穴と部品の穴 / となりの列の部品の穴どうし
    wire = [(x, y, n) for (x, y), (_h, _d, n) in d.pads.items() if n.startswith("W")]
    part = [(x, y, n) for (x, y), (_h, _d, n) in d.pads.items() if not n.startswith("W")]
    dist = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1])  # noqa: E731
    pitch = min((dist(a, b), a[2], b[2]) for i, a in enumerate(wire) for b in wire[i + 1:])
    if pitch[0] < MIN_WIRE_PITCH - 1e-6:
        msgs.append(f"線の穴 {pitch[1]} と {pitch[2]} の間隔が {pitch[0]:.2f}mm しかありません")
    to_part = min((dist(a, b), a[2], b[2]) for a in wire for b in part)
    if to_part[0] < MIN_PART_PITCH - 1e-6:
        msgs.append(f"線の穴 {to_part[1]} と部品の穴 {to_part[2]} の間隔が {to_part[0]:.2f}mm しかありません")
    cols = min((abs(a[0] - b[0]), a[2], b[2]) for i, a in enumerate(part) for b in part[i + 1:] if abs(a[0] - b[0]) > 1e-6)
    if cols[0] < MIN_PART_PITCH - 1e-6:
        msgs.append(f"部品の穴 {cols[1]} と {cols[2]} の列の間隔が {cols[0]:.2f}mm しかありません")

    tools = sorted({t for _x, _y, t in drills})
    print(f"  {d.name}: {d.W:.1f} x {d.H:.1f}mm, 穴 {len(drills)} 個 (直径 {', '.join(f'{t:.1f}' for t in tools)}mm。"
          f"うちビア {len(d.vias)} 個), つながり {len(want)} 組, 配線のすき間 最小 {gap[0]:.2f}mm, 端まで {edge:.2f}mm, "
          f"印刷とパッド {over:.2f}mm")
    print(f"      線の穴 {len(wire)} 個 (通り {d.n_street} 本): いちばん近い穴どうし {pitch[0]:.2f}mm ({pitch[1]} と {pitch[2]}), "
          f"部品の穴まで {to_part[0]:.2f}mm ({to_part[1]} と {to_part[2]})。部品の列の間隔 {cols[0]:.2f}mm")
    return msgs


def fix_gerber_syntax(path: Path) -> None:
    """gerbonara 1.6 は G75 の行末の * を書かない。きびしい読み取りソフトでも読めるように補い、
    すべての行が * か *% で終わっていることを確かめる"""
    lines = path.read_text().splitlines()
    lines = ["G75*" if ln.strip() == "G75" else ln for ln in lines]
    bad = [ln for ln in lines if ln.strip() and not ln.rstrip().endswith(("*", "*%"))]
    assert not bad, f"{path.name}: ガーバーの文法に合わない行があります {bad[:3]}"
    path.write_text("\n".join(lines) + "\n")


def export(d: Design) -> None:
    board = d.build()
    out_dir = HERE / f"hub_{d.kind}"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.iterdir():
        old.unlink()
    board.layer_stack().save_to_directory(out_dir, naming_scheme=NAMING, board_name=d.name)
    for f in list(out_dir.iterdir()):  # 使わない層 (はんだペースト・めっきなしの穴) は入れない
        if f.suffix in (".GTP", ".GBP") or f.name.endswith("-NPTH.DRL"):
            f.unlink()
        elif f.suffix != ".DRL":
            fix_gerber_syntax(f)
    IMG.mkdir(parents=True, exist_ok=True)
    for side in ("top", "bottom"):
        svg = str(board.pretty_svg(side=side))
        svg = re.sub(r'<svg width="[^"]+" height="[^"]+"', f'<svg width="{d.W * 14:.0f}" height="{d.H * 14:.0f}"', svg, count=1)
        (IMG / f"hub_{d.kind}_{side}.svg").write_text(svg, encoding="utf-8")
    problems = check(d, out_dir)
    if problems:
        raise SystemExit(f"{d.name}: 基板データに問題があります\n  " + "\n  ".join(problems))
    with zipfile.ZipFile(HERE / f"{d.name}.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out_dir.iterdir()):
            info = zipfile.ZipInfo(f.name, date_time=(2026, 1, 1, 0, 0, 0))  # 中身が同じなら zip も同じになるように
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, f.read_bytes())


def main() -> None:
    print("中継基板のプリント基板を作成:")
    for old in HERE.glob("hayaoshi-hub-*.zip"):  # 前の版の zip は残さない
        if REV not in old.name:
            old.unlink()
    for kind in ("child", "master"):
        export(Design(kind))
    print(f"  zip は {HERE.name}/ に、見た目の図は docs/images/pcb/ に書き出しました")


if __name__ == "__main__":
    main()
