"""早押しボタンのケース (3D プリント用) を生成するスクリプト

    pip install build123d
    python enclosure.py            # ../stl と ../step に全パーツを出力
    python enclosure.py display_mount_test       # 試し刷り用の部品 (名前を書いたときだけ出力)
    python enclosure.py display_rests_retrofit   # v1 の親機の箱に後から貼る受け (同上)
    python enclosure.py paw_test                 # 肉球のはまり具合を試す部品 (同上)

寸法は下の Params を書き換えると全パーツに反映されます。
手持ちのボタンや半球カバーに合わせて、まず button_hole_d と cover_od を確認してください。

座標系: X = 左右, Y = 奥行き (マイナス側 = 手前 / 操作する人の側), Z = 高さ
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

from build123d import (
    Align,
    Box,
    Cone,
    Cylinder,
    Ellipse,
    Part,
    Plane,
    Polygon,
    Pos,
    RectangleRounded,
    Rot,
    export_step,
    export_stl,
    extrude,
    offset,
    Axis,
)

MIN = (Align.CENTER, Align.CENTER, Align.MIN)


@dataclass
class Params:
    # ---- 箱 ----
    wall: float = 2.4  # 側面の厚さ
    floor: float = 2.4  # 底の厚さ
    plate_t: float = 3.0  # 天板の厚さ (アーケードボタンは 3mm 前後の板に取り付ける想定)
    corner_r: float = 6.0  # 角の丸み

    # ---- ネジ (M3 タッピングビス x 10mm 程度) ----
    post_d: float = 8.0  # 箱の四隅のネジ柱
    pilot_d: float = 2.6  # 下穴 (M3 タッピング)
    clear_d: float = 3.4  # 天板側の通し穴
    csink_d: float = 6.6  # 皿ネジの頭

    # ---- ボタン ----
    # 採用している 60mm ボタン (12V LED, マイクロスイッチ付き) の取付穴は 23.5mm。
    # 3D プリントの穴は少し小さく仕上がるので 0.5mm 大きくしている。別のボタンを使うときは実物を測って合わせる。
    button_hole_d: float = 24.0
    # ボタンの裏には、回らないようにする出っ張りが 2 本ある (実物を測った値: 直径 4mm,
    # 中心どうしの間 37.7mm, ボタンの中心をはさんで向かい合わせ, 高さは天板の厚さと同じ 3mm)。
    # これを通す穴を天板にあける。取付穴と同じく、穴は 0.5mm 大きくしている
    button_peg_pitch: float = 37.7  # 2 本の出っ張りの中心どうしの間
    button_peg_hole_d: float = 4.5  # 出っ張りを通す穴の直径
    button_peg_angle: float = 0.0  # 2 本を並べる向き (0 = 左右, 90 = 前後)

    # ---- ランプ (中央に WS2812B 7 連丸型基板 + 乳白の半球カバー) ----
    cover_od: float = 68.0  # 半球カバーのふちの外径 (購入品は 68mm。届いたら測って合わせる)
    socket_h: float = 6.0  # カバーのふちを差し込む受けの高さ
    socket_wall: float = 2.0  # 受けの壁の厚さ
    fit: float = 0.3  # カバーと受けのすき間 (片側)。ゆるければ小さく、入らなければ大きく
    led_board_d: float = 23.0  # WS2812B 7 連丸型基板の直径
    led_board_t: float = 1.6  # 基板の厚さ (くぼみの深さ)
    pedestal_h: float = 4.0  # 基板を載せる台の高さ (LED がカバーの中心付近にくるように)
    # 半球カバーの代わりに 3D プリントするドーム (購入品と同じ外径で、同じ受けに入る)
    dome_wall: float = 1.6  # 白/半透明の PLA・PETG で印刷すると光が拡散する
    dome_cyl_h: float = 16.0  # 円筒部の高さ
    dome_top_d: float = 24.0  # 頂部の平らな部分の直径 (斜面は 45° でサポート不要)

    # ---- 電源 (電池・充電・電源ボタン) ----
    # 18650 電池ボックス (1 本用) を挟むレール
    # 並列タイプの 18650 電池ボックス (子機は 1 本用、親機は 3 本用) の幅。届いたら測って合わせる
    child_holder_w: float = 21.0
    master_holder_w: float = 61.0
    cell_rail_len: float = 60.0
    cell_rail_h: float = 8.0
    rail_t: float = 1.6
    # TP4056 Type-C 充電モジュール (保護回路付き, 約 28 x 17mm) を置く台
    charger_w: float = 17.4  # 基板の幅 + すき間
    charger_l: float = 28.0  # 基板の長さ (短い基板はホットボンドで押さえる)
    charger_ledge_h: float = 3.0  # 基板を載せる段の高さ
    charger_rail_h: float = 6.5
    # Type-C の穴 (基板上のコネクタの中心は 床 + 段 + 基板厚 + 1.65mm あたり)
    usbc_w: float = 10.0
    usbc_h: float = 4.6
    usbc_z: float = 5.9  # 床の上面からコネクタ中心までの高さ
    usbc_recess_w: float = 13.5  # 外側のくぼみ (プラグの根元が奥まで入るように)
    usbc_recess_h: float = 7.5
    usbc_recess_d: float = 1.0
    # 電源ボタン (16mm 金属押しボタン, 自己保持型)
    power_button_d: float = 16.2
    power_button_z: float = 34.0  # 箱の底からの高さ

    # --- 親機の 4 桁表示 (TM1637 0.36 インチ, 基板 42 x 24mm) を当てる受け ---
    # 表示部を窓に差し込み、基板の表の四隅を受けに当てて、ホットボンドで留める (ネジは使わない)
    display_board_w: float = 42.0  # 基板の幅
    display_board_h: float = 24.0  # 基板の高さ
    # 壁の内側の面から基板の表までの距離。表示部の高さ 7.2mm から壁の厚さ 2.4mm を引くと 4.8mm。
    # 0.2mm 足して、表示部の表が壁の外の面より少し引っ込むようにしている
    display_standoff: float = 5.0
    display_rest_w: float = 5.5  # 受けの幅
    display_rest_over: float = 0.75  # 受けが基板のふちより外にはみ出す長さ (左右・上下とも)
    display_rest_h_lower: float = 5.5  # 下の受けの高さ
    # 上の受けの高さ。すぐ下に基板のピンヘッダーと配線が来るので、低くしてある
    # (高くすると、下の斜面を大きく切り欠くことになり、印刷しにくい)
    display_rest_h_upper: float = 2.65
    # ピンヘッダーと配線のために空けておく範囲 (窓の中心から上下に)。
    # 基板の表から壁の内側の面まで、奥行きは全部空ける
    display_header_clear_z: float = 6.1
    # 後付けの受け (display_rests_retrofit): 受けのない v1 の箱に、あとから接着する部品
    # 受けの高さ。接着剤の厚み (0.2mm くらい) を見込んで、display_standoff より少し低い
    display_retrofit_h: float = 4.8
    display_retrofit_frame_t: float = 0.6  # 4 つの受けをつなぐ枠の厚さ
    display_retrofit_frame_w: float = 2.0  # 枠の線の幅

    # --- 肉球のもよう: 奥 (ランプ側) の壁に彫るくぼみと、そこにはめ込む別の色の部品 (paw_inlay) ---
    paw_width: float = 34.0  # 肉球の全体の幅。0 にすると、くぼみを作らない
    paw_depth: float = 1.0  # くぼみの深さ (壁の厚さ 2.4mm のうち)
    paw_fit: float = 0.2  # はめ込む部品を、くぼみより片側これだけ小さくする (きつければ大きく、ゆるければ小さく)
    paw_inlay_t: float = 1.0  # はめ込む部品の厚さ (くぼみの深さと同じなら、壁と同じ高さになる)


# 子機の箱: 幅 x 奥行き x 高さ (天板を除く)
CHILD_SIZE = (110.0, 180.0, 60.0)
CHILD_BUTTON = (0.0, -42.0)
CHILD_LAMP = (0.0, 45.0)
# 電源まわりの配置 (電池は右の壁沿い, 充電口と電源ボタンは手前 = ボタンを押す人の側の壁)。
# 奥 = ランプ側の壁は、見る人に向く面なので穴をあけない。
# 前の版は充電口と電源ボタンが奥の壁にあった。箱の形そのものは、前の版を 180° 回したものと同じ
# (ふたは四隅のネジ穴が対称なので、前の版の箱にも逆向きに付けられる)
CHILD_CELLS = dict(center=(39.5, 10.0), axis="y", holder="child")
CHILD_CHARGER_X = 22.0  # 手前の壁での充電口の位置
CHILD_POWER_X = -24.0  # 手前の壁での電源ボタンの位置
CHILD_PAWS = [(0.0, 30.0)]  # 奥の壁の肉球の真ん中: (左右の位置, 箱の底からの高さ)

# 親機の箱
MASTER_SIZE = (210.0, 160.0, 60.0)
MASTER_BUTTONS = [(-50.0, -38.0), (50.0, -38.0)]  # 司会者から見て 左: 不正解(青) / 右: 正解(赤)
MASTER_LAMPS = [(0.0, 38.0)]  # 中央のランプ 1 個 (正解 = 赤 / 不正解 = 青 に光る)
# TM1637 0.36 インチ 4 桁表示の窓。実物の表示部に合わせた大きさ
# (31 x 15mm で印刷したら、上下左右に 0.25mm ずつすき間があった)
DISPLAY_WINDOW = (30.5, 14.5)
DISPLAY_WINDOW_V1 = (31.0, 15.0)  # v1 の箱 (受けなし) の窓。後付けの受けは、この窓に合わせて貼る
DISPLAY_Z = MASTER_SIZE[2] / 2  # 箱の底から、窓 (表示部) の中心までの高さ
SPEAKER_SLOTS = (7, 2.6, 30.0, 5.2)  # 本数, 幅, 高さ, 間隔
# 電源まわりの配置 (3 本用の並列電池ボックスを左奥に, 充電口と電源ボタンは右の壁)
# 電池は左のボタンの真下を避け、スピーカーにも当たらない位置にしている
MASTER_CELLS = dict(center=(-55.0, 17.6), axis="x", holder="master")
MASTER_CHARGER_Y = 0.0  # 右の壁での充電口の位置
MASTER_POWER_Y = 40.0  # 右の壁での電源ボタンの位置
MASTER_PAWS = [(-62.0, 30.0), (62.0, 30.0)]  # 奥の壁の肉球 (スピーカーの穴の左右)


# ---------------------------------------------------------------------------
#  部品
# ---------------------------------------------------------------------------
def rounded_prism(w: float, d: float, h: float, r: float) -> Part:
    return extrude(RectangleRounded(w, d, r), amount=h)


def post_positions(w: float, d: float, p: Params) -> list[tuple[float, float]]:
    inset = p.wall + p.post_d / 2 - 1.0
    return [(sx * (w / 2 - inset), sy * (d / 2 - inset)) for sx in (-1, 1) for sy in (-1, 1)]


def base_box(size: tuple[float, float, float], p: Params) -> Part:
    """底と側面。天板は上からネジで留める。"""
    w, d, h = size
    outer = rounded_prism(w, d, h, p.corner_r)
    inner = Pos(0, 0, p.floor) * rounded_prism(
        w - 2 * p.wall, d - 2 * p.wall, h, max(p.corner_r - p.wall, 0.5)
    )
    body = outer - inner

    for x, y in post_positions(w, d, p):
        sx, sy = math.copysign(1, x), math.copysign(1, y)
        post = Pos(x, y, 0) * Cylinder(p.post_d / 2, h, align=MIN)
        # 柱と角の壁の間を埋める
        gusset_w = w / 2 - abs(x)
        gusset_d = d / 2 - abs(y)
        gusset = Pos(x + sx * gusset_w / 2, y + sy * gusset_d / 2, 0) * Box(
            gusset_w, gusset_d, h, align=MIN
        )
        body += post + (gusset & outer)
        body -= Pos(x, y, p.floor + 1.0) * Cylinder(p.pilot_d / 2, h, align=MIN)
    return body


def wall_cutout_y(x: float, wall_y: float, z: float, w: float, h: float, p: Params) -> Part:
    """前後の壁 (Y 方向に垂直な壁) の四角い穴"""
    return Pos(x, wall_y, z) * Box(w, p.wall * 4, h)


def lamp_seat(p: Params) -> Part:
    """天板の上のランプ部分: 半球カバーのふちを差し込む丸い受けと、中央の LED 基板の台。"""
    r_in = p.cover_od / 2 + p.fit
    socket = Cylinder(r_in + p.socket_wall, p.socket_h, align=MIN) - Pos(0, 0, -1) * Cylinder(
        r_in, p.socket_h + 2, align=MIN
    )
    # 受けの内側の上端を面取りしてカバーを差し込みやすくする
    socket -= Pos(0, 0, p.socket_h - 1.0) * Cone(r_in, r_in + 1.0, 1.01, align=MIN)

    # LED 基板の台 (上面のくぼみに基板を置く)
    pedestal = Cylinder(p.led_board_d / 2 + 3.0, p.pedestal_h, align=MIN)
    pedestal -= Pos(0, 0, p.pedestal_h - p.led_board_t) * Cylinder(
        p.led_board_d / 2 + 0.3, p.led_board_t + 1, align=MIN
    )
    return socket + pedestal


def lamp_hole(p: Params, height: float) -> Part:
    """天板と台を貫通する配線穴。LED 基板は 3 本のリブで下から支える。"""
    r_hole = p.led_board_d / 2 - 0.5
    hole = Pos(0, 0, -1) * Cylinder(r_hole, height + 2, align=MIN)
    rib_len = 2.5
    for angle in (90, 210, 330):
        rib = Rot(0, 0, angle) * Pos(r_hole - rib_len / 2 + 0.5, 0, -1) * Box(
            rib_len + 1.0, 3.0, height - p.led_board_t + 1, align=MIN
        )
        hole -= rib
    return hole


def button_peg_positions(x: float, y: float, p: Params) -> list[tuple[float, float]]:
    """ボタン (中心 x, y) の回り止めの出っ張り 2 本の中心"""
    a = math.radians(p.button_peg_angle)
    dx, dy = math.cos(a) * p.button_peg_pitch / 2, math.sin(a) * p.button_peg_pitch / 2
    return [(x - dx, y - dy), (x + dx, y + dy)]


def top_plate(
    size: tuple[float, float, float],
    buttons: list[tuple[float, float]],
    lamps: list[tuple[float, float]],
    p: Params,
) -> Part:
    w, d, _ = size
    t = p.plate_t
    plate = rounded_prism(w, d, t, p.corner_r)

    for x, y in post_positions(w, d, p):
        plate -= Pos(x, y, -1) * Cylinder(p.clear_d / 2, t + 2, align=MIN)
        # 皿ネジ用の面取り (90°)
        cs_h = (p.csink_d - p.clear_d) / 2
        plate -= Pos(x, y, t - cs_h) * Cone(p.clear_d / 2, p.csink_d / 2 + 0.01, cs_h + 0.01, align=MIN)

    for x, y in buttons:
        plate -= Pos(x, y, -1) * Cylinder(p.button_hole_d / 2, t + 2, align=MIN)
        # ボタンの裏の回り止めの出っ張り 2 本を通す穴 (ボタンのふちに隠れる)
        for px, py in button_peg_positions(x, y, p):
            plate -= Pos(px, py, -1) * Cylinder(p.button_peg_hole_d / 2, t + 2, align=MIN)

    for x, y in lamps:
        plate += Pos(x, y, t) * lamp_seat(p)
        plate -= Pos(x, y, 0) * lamp_hole(p, t + p.pedestal_h)
    return plate


def lamp_dome(p: Params) -> Part:
    """半球カバーの代わりに 3D プリントするドーム (任意)。購入品と同じ外径なので同じ受けに入る。
    開口部を下にしてそのまま印刷できる (サポート不要)。"""
    r = p.cover_od / 2
    top_r = p.dome_top_d / 2
    cone_h = r - top_r  # 45°
    solid = Cylinder(r, p.dome_cyl_h, align=MIN) + Pos(0, 0, p.dome_cyl_h) * Cone(
        r, top_r, cone_h, align=MIN
    )
    solid = solid.clean()
    bottom = solid.faces().sort_by(Axis.Z)[0]
    return offset(solid, amount=-p.dome_wall, openings=bottom)


# ---------------------------------------------------------------------------
#  電源まわりの部品
#  局所座標: 壁の内側の面が y = 0、箱の内側が y < 0、床の上面が z = 0
#  place_on_wall() で実際の壁の位置・向きに移す
# ---------------------------------------------------------------------------
def place_on_wall(part: Part, wall: str, along: float, size: tuple[float, float, float], p: Params) -> Part:
    """wall: "+y" (背面) / "-y" (手前) / "+x" (右) / "-x" (左)。
    along = 壁に沿った位置 (前後の壁なら X 座標、左右の壁なら Y 座標)。
    部品は局所 x について左右対称に作るので、回転で左右が入れ替わっても問題ない。"""
    w, d, _ = size
    if wall == "+y":
        return Pos(along, d / 2 - p.wall, p.floor) * part
    if wall == "-y":
        return Pos(along, -d / 2 + p.wall, p.floor) * Rot(0, 0, 180) * part
    if wall == "+x":
        return Pos(w / 2 - p.wall, along, p.floor) * Rot(0, 0, -90) * part
    if wall == "-x":
        return Pos(-w / 2 + p.wall, along, p.floor) * Rot(0, 0, 90) * part
    raise ValueError(wall)


def charger_cradle(p: Params) -> Part:
    """TP4056 Type-C モジュールを載せる台。コネクタ側を壁に突き当てて差し込む。"""
    w, length, t = p.charger_w, p.charger_l + 1.0, p.rail_t
    rails = Part()
    for sx in (-1, 1):
        rails += Pos(sx * (w / 2 + t / 2), -length / 2, 0) * Box(t, length, p.charger_rail_h, align=MIN)
        # 基板を載せる段
        rails += Pos(sx * (w / 2 - 0.6), -length / 2, 0) * Box(1.2, length, p.charger_ledge_h, align=MIN)
    # 奥のストッパー (プラグを挿すときに基板が逃げないように)
    rails += Pos(0, -length - t / 2, 0) * Box(w + 2 * t, t, p.charger_rail_h, align=MIN)
    return rails


def charger_port_cut(p: Params) -> Part:
    """壁を貫通する Type-C の穴と、外側のくぼみ"""
    hole = Pos(0, p.wall / 2, p.usbc_z - p.usbc_h / 2) * Box(p.usbc_w, p.wall * 3, p.usbc_h, align=MIN)
    recess = Pos(0, p.wall - p.usbc_recess_d / 2 + 0.5, p.usbc_z - p.usbc_recess_h / 2) * Box(
        p.usbc_recess_w, p.usbc_recess_d + 1.0, p.usbc_recess_h, align=MIN
    )
    return hole + recess


def power_button_cut(p: Params) -> Part:
    """壁を貫通する電源ボタンの丸穴"""
    z = p.power_button_z - p.floor
    return Pos(0, p.wall / 2, z) * Rot(90, 0, 0) * Cylinder(p.power_button_d / 2, p.wall * 3)


def display_rests(p: Params) -> Part:
    """4 桁表示の基板の表を当てる受け 4 個 (局所座標)。表示部は基板の中央にある前提。
    受けの下は 45° の斜面で壁につなげてあるので、サポートなしで印刷できる。"""
    s = p.display_standoff
    zc = DISPLAY_Z - p.floor
    x_out = p.display_board_w / 2 + p.display_rest_over  # 受けの外側の端
    z_out = p.display_board_h / 2 + p.display_rest_over
    spans = [
        (zc - z_out, zc - z_out + p.display_rest_h_lower),  # 下の受け (下の端, 上の端)
        (zc + z_out - p.display_rest_h_upper, zc + z_out),  # 上の受け
    ]
    rests = Part()
    for sx in (-1, 1):
        x0 = sx * x_out - (p.display_rest_w if sx > 0 else 0)
        for bottom, top in spans:
            # 横から見た形 (y, z)。壁の中に 0.5mm 食い込ませて、壁と一体にする
            side = Plane.YZ * Polygon(
                (0.5, top), (-s, top), (-s, bottom), (0.5, bottom - s - 0.5), align=None
            )
            rests += Pos(x0, 0, 0) * extrude(side, amount=p.display_rest_w)
        # 基板のピンヘッダーは、左右どちらかの短い辺の中ほどに付いている。ピンと配線が当たらないように、
        # 上の受けの斜面をその高さの範囲だけ切り欠く (左右どちら向きの基板でも付くように両側)
        rests -= Pos(sx * (x_out - p.display_rest_w / 2), (1.0 - s - 0.5) / 2, zc) * Box(
            p.display_rest_w + 2, s + 1.5, 2 * p.display_header_clear_z
        )
    return rests


def convex_hull(points: list) -> list:
    """点の集まりを外側からぐるっと囲む多角形 (反時計回り)"""
    pts = sorted(set(points))

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list = []
    upper: list = []
    for q in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    for q in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    return lower[:-1] + upper[:-1]


def paw_shapes(width: float, shrink: float = 0.0) -> list:
    """肉球の 5 つの形 (大きな 1 個 + 指 4 個) を、平らな面として返す。
    原点は肉球の真ん中、+y が上。width は全体の幅。shrink だけ内側に細らせる (はめ込む部品用)"""
    s = width / 0.95  # 下の数字は、全体の幅が 0.95 になる割合で書いてある
    shapes = []
    # 大きな 1 個: 3 つの円を包む、角の丸い三角
    pts = []
    for (cx, cy), r in (((0.0, -0.05), 0.17), ((-0.17, -0.30), 0.15), ((0.17, -0.30), 0.15)):
        r = r * s - shrink
        for k in range(96):
            a = 2 * math.pi * k / 96
            pts.append((round(cx * s + r * math.cos(a), 4), round(cy * s + r * math.sin(a), 4)))
    shapes.append(Polygon(*convex_hull(pts), align=None))
    # 指 4 個: だ円 (内側の 2 本は少し、外側の 2 本は大きく外へかたむける)
    for (cx, cy), rx, ry, angle in (
        ((-0.15, 0.33), 0.105, 0.14, 8), ((0.15, 0.33), 0.105, 0.14, -8),
        ((-0.37, 0.12), 0.095, 0.13, 25), ((0.37, 0.12), 0.095, 0.13, -25),
    ):
        shapes.append(Pos(cx * s, cy * s) * Rot(0, 0, angle) * Ellipse(rx * s - shrink, ry * s - shrink))
    return shapes


def paw_cuts(size: tuple[float, float, float], paws: list, p: Params) -> Part:
    """奥の壁に、外から paw_depth だけ肉球を彫るための形。paws = [(左右の位置, 箱の底からの高さ)]"""
    _, d, _ = size
    flat = Part()
    for face in paw_shapes(p.paw_width):
        flat += extrude(face, amount=p.paw_depth + 0.5)
    cuts = Part()
    for x, z in paws:
        # 平らに作った形 (厚みが +z) を壁に立てる: (x, y, z) → (x, -z, y)。壁の外へ 0.5mm はみ出させて彫る
        cuts += Pos(x, d / 2 + 0.5, z) * Rot(90, 0, 0) * flat
    return cuts


def paw_inlay(p: Params) -> Part:
    """肉球のくぼみにはめ込む部品 (5 個組)。箱とちがう色で印刷して、もようにする。
    肉球の並びのまま平らに置いてあるので、この向きで印刷する。子機に 1 組、親機に 2 組"""
    inlay = Part()
    for face in paw_shapes(p.paw_width, p.paw_fit):
        inlay += extrude(face, amount=p.paw_inlay_t)
    return inlay


def cell_rails(p: Params, holder_w: float, axis: str) -> Part:
    """電池ボックスを両側から挟むレール。axis = 電池の向き"""
    gap = holder_w + 0.6
    rails = Part()
    for sy in (-1, 1):
        rails += Pos(0, sy * (gap / 2 + p.rail_t / 2), 0) * Box(
            p.cell_rail_len, p.rail_t, p.cell_rail_h, align=MIN
        )
    if axis == "y":
        rails = Rot(0, 0, 90) * rails
    return rails


def charger_vents(p: Params) -> Part:
    """充電モジュールの熱を逃がす穴: 基板の下の床に 3 本、Type-C の上の壁に 5 本 (局所座標)"""
    vents = Part()
    for x in (-5.0, 0.0, 5.0):
        vents += Pos(x, -p.charger_l / 2 - 1, -p.floor - 1) * Box(2.0, p.charger_l - 8, p.floor + 2, align=MIN)
    z0 = p.usbc_z + p.usbc_recess_h / 2 + 3
    for x in (-6.0, -3.0, 0.0, 3.0, 6.0):
        vents += Pos(x, p.wall / 2, z0) * Box(1.8, p.wall * 3, 10.0, align=MIN)
    return vents


def battery_features(
    body: Part,
    size: tuple[float, float, float],
    cells: dict,
    charger_wall: str,
    charger_along: float,
    power_wall: str,
    power_along: float,
    p: Params,
) -> Part:
    # 電池ボックスのレール (center = 並べた電池全体の中心)
    cx, cy = cells["center"]
    holder_w = p.child_holder_w if cells["holder"] == "child" else p.master_holder_w
    body += Pos(cx, cy, p.floor) * cell_rails(p, holder_w, cells["axis"])
    body += place_on_wall(charger_cradle(p), charger_wall, charger_along, size, p)
    body -= place_on_wall(charger_port_cut(p), charger_wall, charger_along, size, p)
    body -= place_on_wall(charger_vents(p), charger_wall, charger_along, size, p)
    body -= place_on_wall(power_button_cut(p), power_wall, power_along, size, p)
    return body


# ---------------------------------------------------------------------------
#  組み合わせ
# ---------------------------------------------------------------------------
def child_base(p: Params) -> Part:
    body = base_box(CHILD_SIZE, p)
    # 手前の壁: Type-C 充電口と電源ボタン / 右の壁沿い: 電池
    body = battery_features(
        body, CHILD_SIZE, CHILD_CELLS, "-y", CHILD_CHARGER_X, "-y", CHILD_POWER_X, p
    )
    # 奥の壁 (ランプ側): 肉球のくぼみ
    if p.paw_width > 0:
        body -= paw_cuts(CHILD_SIZE, CHILD_PAWS, p)
    return body


def child_top(p: Params) -> Part:
    return top_plate(CHILD_SIZE, [CHILD_BUTTON], [CHILD_LAMP], p)


def master_base(p: Params) -> Part:
    """親機の箱 (v2)。v1 とのちがいは、4 桁表示の窓の大きさ (31 x 15 → 30.5 x 14.5mm) と、
    表示の基板を当てる受け 4 個。v1 を印刷済みなら、display_rests_retrofit を貼れば受けを足せる。"""
    w, d, h = MASTER_SIZE
    body = base_box(MASTER_SIZE, p)
    # 手前の壁: 4 桁表示の窓 (司会者から見える) と、基板を当てる受け
    dw, dh = DISPLAY_WINDOW
    body -= wall_cutout_y(0, -d / 2 + p.wall / 2, DISPLAY_Z, dw, dh, p)
    body += place_on_wall(display_rests(p), "-y", 0, MASTER_SIZE, p)
    # 奥の壁: スピーカーのスリット (観客側)
    n, sw, sh, pitch = SPEAKER_SLOTS
    for i in range(n):
        x = (i - (n - 1) / 2) * pitch
        body -= wall_cutout_y(x, d / 2 - p.wall / 2, h / 2, sw, sh, p)
    # 右の壁: Type-C 充電口と電源ボタン / 左奥: 電池 3 本
    body = battery_features(
        body, MASTER_SIZE, MASTER_CELLS, "+x", MASTER_CHARGER_Y, "+x", MASTER_POWER_Y, p
    )
    # 奥の壁 (ランプ側): 肉球のくぼみ (スピーカーのスリットの左右)
    if p.paw_width > 0:
        body -= paw_cuts(MASTER_SIZE, MASTER_PAWS, p)
    return body


def master_top(p: Params) -> Part:
    return top_plate(MASTER_SIZE, MASTER_BUTTONS, MASTER_LAMPS, p)


def display_mount_test(p: Params) -> Part:
    """試し刷り用: 親機の箱から、4 桁表示のまわりの壁と床だけを切り出したもの。
    箱の本体を印刷する前に、表示の基板が窓と受けに合うかを確かめる。箱と同じ向き (床が下) で印刷する。"""
    _, d, _ = MASTER_SIZE
    width = p.display_board_w + 2 * p.display_rest_over + 12
    depth = p.wall + 20
    height = DISPLAY_Z + p.display_board_h / 2 + p.display_rest_over + 4
    keep = Pos(0, -d / 2 + depth / 2, 0) * Box(width, depth, height, align=MIN)
    # 切り出したあと、壁の外の面が y = 0 に来るように動かす
    return Pos(0, d / 2, 0) * (master_base(p) & keep)


def display_rests_retrofit(p: Params) -> Part:
    """後付けの受け: 受けのない v1 の親機の箱 (窓 31 x 15mm) に、あとから接着する部品。
    4 つの受けを薄い枠でつないである。枠の内側は v1 の窓と同じ大きさ。
    印刷の向き: 壁に貼る平らな面が下。
    座標: x = 左右, y = 上下 (箱に付けたときの上が +y), z = 壁からの高さ"""
    ww, wh = DISPLAY_WINDOW_V1
    t, fw, h = p.display_retrofit_frame_t, p.display_retrofit_frame_w, p.display_retrofit_h
    x_out = p.display_board_w / 2 + p.display_rest_over
    y_out = p.display_board_h / 2 + p.display_rest_over
    # 枠: 窓のまわりを一周する線
    part = Box(ww + 2 * fw, wh + 2 * fw, t, align=MIN) - Pos(0, 0, -1) * Box(ww, wh, t + 2, align=MIN)
    for sx in (-1, 1):
        # 枠の縦の線を、上の受けまで伸ばす (0.5mm 重ねて一体にする)
        y0 = wh / 2 + fw - 0.5
        part += Pos(sx * (ww / 2 + fw / 2), (y0 + y_out) / 2, 0) * Box(fw, y_out - y0, t, align=MIN)
        xc = sx * (x_out - p.display_rest_w / 2)
        lower, upper = p.display_rest_h_lower, p.display_rest_h_upper
        part += Pos(xc, -y_out + lower / 2, 0) * Box(p.display_rest_w, lower, h, align=MIN)
        part += Pos(xc, y_out - upper / 2, 0) * Box(p.display_rest_w, upper, h, align=MIN)
    # 上の目印: 枠の上の辺の真ん中にある小さな三角 (とがった方が上)
    y1 = wh / 2 + fw
    part += extrude(Polygon((-1.5, y1 - 0.5), (1.5, y1 - 0.5), (0, y1 + 1.5), align=None), amount=t)
    return part


def paw_test(p: Params) -> Part:
    """試し刷り用: 子機の箱から、肉球のまわりの壁と床だけを切り出したもの。
    箱の本体を印刷する前に、はめ込む部品 (paw_inlay) がくぼみに合うかを確かめる。箱と同じ向き (床が下) で印刷する。"""
    _, d, _ = CHILD_SIZE
    x, z = CHILD_PAWS[0]
    half = p.paw_width / 2 + 6
    depth = p.wall + 16
    height = z + p.paw_width * 0.5 + 5
    keep = Pos(x, d / 2 - depth / 2, 0) * Box(2 * half, depth, height, align=MIN)
    # 切り出したあと、肉球が真ん中、壁の外の面が y = 0 に来るように動かす
    return Pos(-x, -d / 2, 0) * (child_base(p) & keep)


PARTS = {
    "child_base": child_base,
    "child_top": child_top,
    "master_base": master_base,
    "master_top": master_top,
    "lamp_dome": lamp_dome,
    "paw_inlay": paw_inlay,
}
# 必要な人だけが使う部品。名前を書いたときだけ出力する (python enclosure.py display_mount_test)
EXTRA_PARTS = {
    "display_mount_test": display_mount_test,
    "display_rests_retrofit": display_rests_retrofit,
    "paw_test": paw_test,
}


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stl", type=Path, default=here.parent / "stl")
    ap.add_argument("--step", type=Path, default=here.parent / "step")
    ap.add_argument("parts", nargs="*", default=list(PARTS))
    args = ap.parse_args()

    p = Params()
    args.stl.mkdir(parents=True, exist_ok=True)
    args.step.mkdir(parents=True, exist_ok=True)
    for name in args.parts:
        part = {**PARTS, **EXTRA_PARTS}[name](p)
        bb = part.bounding_box()
        print(
            f"{name:22s}  {bb.size.X:6.1f} x {bb.size.Y:6.1f} x {bb.size.Z:6.1f} mm"
            f"  volume {part.volume / 1000:6.1f} cm3  valid={part.is_valid}"
        )
        export_stl(part, str(args.stl / f"{name}.stl"), tolerance=0.02, angular_tolerance=0.15)
        export_step(part, str(args.step / f"{name}.step"))


if __name__ == "__main__":
    main()
