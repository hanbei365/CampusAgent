#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
L3-b 界面层：Tkinter 图形界面（亮色 · 圆角 · 流式）
=================================================

    ┌──────────────┬─────────────────────────────────┬───────────────────────┐
    │ ◈ 校园生活助手   Function-Calling Agent          [MODEL] [离线] ● 就绪 │
    ├──────────────┬─────────────────────────────────┬───────────────────────┤
    │ ＋ 新对话     │ ╭ CHAT 对话 ──────────────────╮ │ ╭ TRACE  3 条 折叠 ╮ │
    │ 最近会话      │ │ ◈ 助手 20:17        复制     │ │ │ ▾ 01 query_acti…  │ │
    │ ▸ 周三安排    │ │ 你好，我是校园生活助手…       │ │ │   date=2026-11-25 │ │
    │ ▸ 周四有空吗  │ │            ╭ 你 20:17 ───╮  │ │ │   2 条活动        │ │
    │               │ │            │ 我周三下午… │  │ │ │ ▸ 02 query_sche…  │ │
    └──────────────┴─────────────────────────────────┴───────────────────────┘

四项交互：
    1. 左侧会话列表：新建 / 切换，每个会话独立保存消息与工具轨迹
    2. 消息悬停显示「复制」，点击写入剪贴板
    3. 流式输出 + 打字机：Agent.run_stream 逐块产字，界面按固定节奏吐字
    4. 工具调用卡片可折叠（单卡点击 / 顶部一键全部折叠）
"""
from __future__ import annotations

import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any, Callable

import app as agent_app

# ---------------------------------------------------------------------------
# 亮色主题
# ---------------------------------------------------------------------------
BG = "#F6F7FB"
CARD = "#FFFFFF"
SOFT = "#F8F9FC"
HOVER = "#EEF0F6"
BORDER = "#E1E5EE"
BORDER_SOFT = "#EDF0F5"
FIELD_BORDER = "#E6EAF2"
SEPARATOR = "#E9ECF3"
SELECTED = "#E4E8F1"
SELECTED_HOVER = "#DBE0EB"
INK = "#172033"
MUTED = "#526079"
DIM = "#78849A"
ACCENT = "#4F46E5"
ACCENT_HOVER = "#6359F5"
ACCENT_SOFT = "#EEF2FF"
ACCENT_LINE = "#C9D2FF"
OK = "#12B76A"
WARN = "#F79009"
ERR = "#F04438"

CHAT_WRAP = 0.60
BODY_WRAP = 0.88
TYPE_TICK = 16      # 打字机每帧毫秒
TYPE_CHARS = 2      # 每帧吐几个字

PLACEHOLDER = "问点什么…   Enter 发送 · Shift+Enter 换行"
TRACE_EMPTY = "尚无工具调用\n发一个问题，这里会显示模型的每一步"
GREETING = (
    "你好，我是校园生活助手。\n"
    "试试：我周三下午想参加一个人工智能相关的讲座，但我四点要去吃饭，请帮我安排一下。"
)




#: 由实际 DPI 算出的缩放系数（96dpi = 1.0），启动时在 ChatApp 里赋值
SCALE = 1.0


def S(value: float) -> int:
    """把 96dpi 下的逻辑像素换算成当前 DPI 下的物理像素。"""
    return int(round(value * SCALE))


def _mix_color(color_a: str, color_b: str, t: float) -> str:
    """按比例混合两个 #RRGGBB 颜色。"""
    try:
        a = color_a.lstrip("#")
        b = color_b.lstrip("#")
        ra, ga, ba = int(a[0:2], 16), int(a[2:4], 16), int(a[4:6], 16)
        rb, gb, bb = int(b[0:2], 16), int(b[2:4], 16), int(b[4:6], 16)
        t = max(0.0, min(1.0, t))
        return "#%02X%02X%02X" % (
            round(ra + (rb - ra) * t),
            round(ga + (gb - ga) * t),
            round(ba + (bb - ba) * t),
        )
    except Exception:
        return color_a


def _enable_dpi_awareness() -> None:
    """必须在创建 Tk 之前调用：否则 Windows 会把整个窗口位图放大，字就糊了。

    只取"系统级"感知（不跟随窗口跨屏切 DPI），对单屏/笔记本够用；
    代价是从 150% 的屏幕拖到 100% 的屏幕时不会重排。
    """
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    """任务栏之外的可用区域；拿不到就退回整屏。"""
    try:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            width, height = rect.right - rect.left, rect.bottom - rect.top
            if width > 600 and height > 400:
                return rect.left, rect.top, width, height
    except Exception:  # 非 Windows / 取不到就忽略
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def plan_layout(screen_w: int, screen_h: int,
                work_w: int | None = None, work_h: int | None = None) -> dict[str, Any]:
    """把屏幕尺寸换算成窗口尺寸与面板参数。纯函数，方便单测。

    规则：
      * 用工作区（去掉任务栏）再留 40px 边距，避免贴着屏幕边缘；
      * 小屏（宽 < 1400 或高 < 820）直接铺满工作区，别让窗口比内容还小；
      * 窗口越窄侧栏越窄；宽度不足 1080 时把轨迹栏收成窄条，把宽度让给对话。
    """
    work_w = work_w or screen_w
    work_h = work_h or screen_h
    avail_w = max(800, work_w - 40)
    avail_h = max(560, work_h - 40)
    compact = work_w < 1400 or work_h < 820

    width = min(1260, avail_w)
    height = min(700, avail_h)
    if compact:
        width, height = avail_w, avail_h

    sidebar = max(160, int(round(width / 5)))
    trace_min = 280 if width >= 1180 else 248
    base_font = 11 if width >= 960 else 10

    return {
        "width": int(width),
        "height": int(height),
        "compact": compact,
        "sidebar": int(sidebar),
        "trace_min": int(trace_min),
        "collapse_trace": width < 1080,
        "base_font": base_font,
    }


def _family(root: tk.Misc, candidates: tuple[str, ...], fallback: str) -> str:
    try:
        available = set(tkfont.families(root))
    except tk.TclError:
        available = set()
    for name in candidates:
        if name in available:
            return name
    return fallback


# 字体栈对齐 DSH（DeepSeek Harness）的 Web UI：
#   --dsh-font-family-text-default = -apple-system, BlinkMacSystemFont, "Segoe UI",
#       "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Helvetica Neue", Helvetica, Arial
#   --dsh-font-family-code-default = "SF Mono", "JetBrains Mono", "Fira Code", Consolas, ...
# Windows 上正文落在 Segoe UI，中文由系统字体链接回退到雅黑；等宽优先 JetBrains Mono。
# 注意：不能把 Segoe UI 放第一位——Tk 会把中文"字体链接"到日文字体（Meiryo / Yu Gothic），
# 出现和制汉字字形、标点按日文位置摆放。这里显式用雅黑，拉丁部分雅黑本身就是 Segoe 风格。
TEXT_FAMILIES = ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI",
                 "PingFang SC", "Hiragino Sans GB", "Arial")
MONO_FAMILIES = ("JetBrains Mono", "Fira Code", "Consolas", "Courier New")


def _mono(root: tk.Misc, size: int) -> tkfont.Font:
    # 按使用要求全站统一 Segoe UI：不再用 Consolas 混排，避免中西文两种字形打架
    return tkfont.Font(root=root, family=_family(root, TEXT_FAMILIES, "TkDefaultFont"), size=size)


def _ui(root: tk.Misc, size: int, weight: str = "normal") -> tkfont.Font:
    return tkfont.Font(root=root, family=_family(root, TEXT_FAMILIES, "TkDefaultFont"),
                       size=size, weight=weight)


def _round_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list[float]:
    return [
        x1 + r, y1, x2 - r, y1, x2, y1,
        x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2,
        x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def _rounded_rect_points(x1: float, y1: float, x2: float, y2: float, r: float,
                         corners=("tl", "tr", "br", "bl"), steps: int = 7) -> list[float]:
    """生成只圆指定角的矩形路径（按顺时针方向）。"""
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts: list[float] = []

    def arc(cx: float, cy: float, start: float, end: float) -> None:
        for i in range(steps + 1):
            angle = math.radians(start + (end - start) * i / steps)
            pts.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))

    if "tl" in corners:
        arc(x1 + r, y1 + r, 180, 270)
    else:
        pts.extend((x1, y1))
    if "tr" in corners:
        arc(x2 - r, y1 + r, 270, 360)
    else:
        pts.extend((x2, y1))
    if "br" in corners:
        arc(x2 - r, y2 - r, 0, 90)
    else:
        pts.extend((x2, y2))
    if "bl" in corners:
        arc(x1 + r, y2 - r, 90, 180)
    else:
        pts.extend((x1, y2))
    return pts


# ---------------------------------------------------------------------------
# 圆角容器
# ---------------------------------------------------------------------------

class RoundedBox(tk.Canvas):
    def __init__(self, master: tk.Misc, *, radius: int = 16, fill: str = CARD,
                 outline: str = BORDER, padx: int = 10, pady: int = 10,
                 mode: str = "fill", glow: int = 0, outline_width: float = 1.0,
                 flush: bool = False, round_corners: str = "all") -> None:
        super().__init__(master, bg=master.cget("bg"), highlightthickness=0, bd=0, takefocus=0)
        self.radius = radius
        self.fill = fill
        self.outline = outline
        self.padx, self.pady = padx, pady
        self.mode = mode
        self.glow = max(0, int(glow))
        self.outline_width = outline_width
        self._bg = master.cget("bg")
        self.flush = bool(flush)
        self._inner_hold_width = None
        if flush and round_corners != "all":
            self.round_corners = tuple(
                c for c in ("tl", "tr", "br", "bl") if c in round_corners)
        else:
            self.round_corners = ("tl", "tr", "br", "bl")

        self.inner = tk.Frame(self, bg=fill)
        self._window = self.create_window(self.padx + self.glow, self.pady + self.glow,
                                          window=self.inner, anchor="nw")
        # 尺寸不能初始化成 1x1：canvas 高 1 时窗口项不映射，inner 收不到 Configure，
        # 高度自适应会死锁。保留默认尺寸，让首帧之后的 Configure 收敛即可。
        self.inner.bind("<Configure>", self._content_changed, add="+")
        self.bind("<Configure>", self._canvas_changed, add="+")

    def set_inner_hold(self, width) -> None:
        """临时固定内部内容宽度（动画时由外层裁剪）；None 表示恢复跟随。"""
        self._inner_hold_width = None if width is None else max(1, int(round(width)))
        try:
            canvas_w = self.winfo_width()
            if self.flush and canvas_w > 1:
                inset = self.padx + self.glow
                inner_w = (self._inner_hold_width if self._inner_hold_width is not None
                           else max(1, canvas_w - inset))
                self.itemconfigure(self._window, width=inner_w)
        except Exception:
            pass

    def _content_changed(self, event) -> None:
        if self.mode in ("fill", "fit"):
            height = event.height + (self.pady + self.glow) * 2
            if int(str(self.cget("height"))) != height:
                self.configure(height=height)
        if self.mode == "fit":
            width = event.width + (self.padx + self.glow) * 2
            if int(str(self.cget("width"))) != width:
                self.configure(width=width)
        self._draw()

    def _canvas_changed(self, event) -> None:
        if self.flush:
            # 右下直接贴到父容器边缘，只留左上圆角
            if self._inner_hold_width is not None:
                inner_w = self._inner_hold_width
            else:
                inner_w = max(1, event.width - (self.padx + self.glow))
            inner_h = max(1, event.height - (self.pady + self.glow))
            if self.mode == "stretch":
                self.itemconfigure(self._window, width=inner_w, height=inner_h)
            elif self.mode == "fill":
                self.itemconfigure(self._window, width=inner_w)
            self._draw()
            return
        inner_w = max(1, event.width - (self.padx + self.glow) * 2)
        inner_h = max(1, event.height - (self.pady + self.glow) * 2)
        if self.mode == "stretch":
            self.itemconfigure(self._window, width=inner_w, height=inner_h)
        elif self.mode == "fill":
            self.itemconfigure(self._window, width=inner_w)
        self._draw()

    def _draw(self) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        if width < 6 or height < 6:
            return
        self.delete("shape")
        if self.flush:
            radius = max(2.0, min(self.radius, width / 2, height / 2))
            points = _rounded_rect_points(0, 0, width, height, radius, self.round_corners)
            self.create_polygon(points, smooth=False, fill=self.fill,
                                outline=self.outline, width=self.outline_width,
                                tags="shape")
            self.tag_lower("shape")
            return
        margin = self.glow
        if margin > 0:
            steps = 4
            for i in range(steps):
                frac = i / (steps - 1)
                inset = margin * frac
                radius = max(2.0, self.radius + (margin - inset) * 0.75)
                radius = min(radius, max(2.0, (min(width, height) - 2 * inset - 2) / 2))
                color = _mix_color(self._bg, "#D7DEEA", 0.10 + 0.56 * frac)
                self.create_polygon(
                    _round_points(inset + 0.5, inset + 0.5,
                                  width - inset - 0.5, height - inset - 0.5, radius),
                    smooth=True, fill=color, outline="", tags="shape",
                )
        inset = margin
        radius = max(2.0, min(self.radius,
                              (height - inset * 2 - 2) / 2,
                              (width - inset * 2 - 2) / 2))
        self.create_polygon(
            _round_points(inset + 1, inset + 1, width - inset - 1, height - inset - 1, radius),
            smooth=True, fill=self.fill, outline=self.outline, width=self.outline_width,
            tags="shape",
        )
        self.tag_lower("shape")

    def restyle(self, fill: str | None = None, outline: str | None = None) -> None:
        if fill:
            self.fill = fill
            self.inner.configure(bg=fill)
            self._recolor(self.inner, fill)
        if outline is not None:
            self.outline = outline
        self._draw()

    @staticmethod
    def _recolor(widget: tk.Misc, color: str) -> None:
        try:
            widget.configure(bg=color)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            RoundedBox._recolor(child, color)


# ---------------------------------------------------------------------------
# 圆角按钮
# ---------------------------------------------------------------------------

class PillButton(tk.Canvas):
    def __init__(self, master: tk.Misc, text: str, command, *, fill: str = ACCENT,
                 fg: str = "#FFFFFF", hover: str | None = None, outline: str = "",
                 radius: int = 14, padx: int = 14, pady: int = 6,
                 font: tkfont.Font | None = None, width: int | None = None,
                 height: int | None = None, bg: str | None = None,
                 arrow: bool = False, plus: bool = False) -> None:
        super().__init__(master, bg=bg or master.cget("bg"), highlightthickness=0,
                         bd=0, cursor="hand2", takefocus=0)
        self._command = command
        self._fill = fill
        self._hover = hover or fill
        self._fg = fg
        self._outline = outline
        self._font = font
        self._text = text
        self._arrow = arrow
        self._plus = plus
        self._enabled = True
        self._width = width or (font.measure(text) + padx * 2 if font else 80)
        self._height = height or (font.metrics("linespace") + pady * 2 if font else 30)
        self.configure(width=self._width, height=self._height)
        self._radius = max(4, int(round(radius * 1.5)))
        self._draw(fill)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", lambda _e: self._draw(self._hover if self._enabled else self._fill))
        self.bind("<Leave>", lambda _e: self._draw(self._fill))

    def _on_click(self, _event) -> None:
        if self._enabled and self._command:
            self._command()

    def set_width(self, width: int) -> None:
        if width <= 0 or int(width) == self._width:
            return
        self._width = int(width)
        self.configure(width=self._width)
        self._draw(self._fill)

    def _draw_arrow(self, cx: float, cy: float) -> None:
        half = max(6.0, self._height * 0.22)
        wing = half * 0.62
        width = max(1, int(round(self._height * 0.036)))
        self.create_line(cx, cy + half, cx, cy - half, fill=self._fg, width=width,
                         capstyle="round")
        self.create_line(cx - wing, cy - half + wing, cx, cy - half,
                         fill=self._fg, width=width, capstyle="round")
        self.create_line(cx + wing, cy - half + wing, cx, cy - half,
                         fill=self._fg, width=width, capstyle="round")

    def _draw_plus(self, cx: float, cy: float) -> None:
        arm = max(3.0, self._height * 0.16)
        width = max(1, int(round(self._height * 0.036)))
        self.create_line(cx - arm, cy, cx + arm, cy, fill=self._fg, width=width,
                         capstyle="round")
        self.create_line(cx, cy - arm, cx, cy + arm, fill=self._fg, width=width,
                         capstyle="round")

    def _draw(self, fill: str) -> None:
        self.delete("all")
        width, height = self._width, self._height
        radius = min(self._radius, height / 2, width / 2)
        if abs(width - height) <= 2 and self._radius * 2 >= min(width, height) - 1:
            # 半径占满短边时画真正的圆/椭圆（polygon 平滑出来是圆角方形）
            self.create_oval(1, 1, width - 1, height - 1, fill=fill,
                             outline=self._outline if self._outline else fill,
                             width=1 if self._outline else 0)
        else:
            self.create_polygon(
                _round_points(1, 1, width - 1, height - 1, radius),
                smooth=True, fill=fill, outline=self._outline, width=1,
            )
        if self._arrow:
            self._draw_arrow(width / 2, height / 2)
        elif self._plus:
            self._draw_plus(width / 2, height / 2)
        else:
            self.create_text(width / 2, height / 2 + 1, text=self._text,
                             fill=self._fg, font=self._font)

    def set_style(self, *, fill: str | None = None, fg: str | None = None,
                  text: str | None = None, hover: str | None = None,
                  outline: str | None = None) -> None:
        if fill is not None:
            self._fill, self._hover = fill, hover or fill
        if fg is not None:
            self._fg = fg
        if text is not None:
            self._text = text
        if outline is not None:
            self._outline = outline
        self._draw(self._fill)

    def set_enabled(self, enabled: bool, *, fill: str | None = None,
                    fg: str | None = None) -> None:
        self._enabled = enabled
        if fill:
            self._fill = fill
        if fg:
            self._fg = fg
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw(self._fill)


# ---------------------------------------------------------------------------
# 滚动容器
# ---------------------------------------------------------------------------

class ScrollPane(tk.Frame):
    def __init__(self, master: tk.Misc, bg: str = CARD, on_resize=None) -> None:
        super().__init__(master, bg=bg)
        self.on_resize = on_resize
        self._bar_shown = False

        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.bar = ttk.Scrollbar(self, orient="vertical", style="Light.Vertical.TScrollbar",
                                 command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)

        self.inner = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.inner.bind("<Configure>", self._sync_scroll)
        self.canvas.bind("<Configure>", self._sync_width)
        self.canvas.bind_all("<MouseWheel>", self._on_wheel, add="+")

    def _content_height(self) -> int:
        bbox = self.canvas.bbox("all")
        return (bbox[3] - bbox[1]) if bbox else 0

    def _scrollable(self) -> bool:
        """内容真正超出一屏才算可滚动（之前留了 +2px 容差，滚动条隐藏时仍能滚 1~2px）。"""
        return self._content_height() > self.canvas.winfo_height()

    def _sync_scroll(self, _event=None) -> None:
        bbox = self.canvas.bbox("all")
        self.canvas.configure(scrollregion=bbox)
        needs = bool(bbox) and self._scrollable()
        if needs and not self._bar_shown:
            self.bar.place(relx=1.0, rely=0.0, anchor="ne", relheight=1.0, width=S(8))
            self._bar_shown = True
        elif not needs and self._bar_shown:
            self.bar.place_forget()
            self._bar_shown = False
        if not needs:
            self.canvas.yview_moveto(0.0)

    def _sync_width(self, event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)
        if self.on_resize:
            self.on_resize(event.width)
        self._sync_scroll()

    def _on_wheel(self, event) -> None:
        if not self._scrollable():
            return
        node = self.winfo_containing(event.x_root, event.y_root)
        while node is not None:
            if node is self:
                steps = int(-event.delta / 120)
                if steps:
                    self.canvas.yview_scroll(steps, "units")
                return
            node = getattr(node, "master", None)

    def scroll_to_end(self) -> None:
        self.canvas.update_idletasks()
        self.canvas.yview_moveto(1.0)


# ---------------------------------------------------------------------------
# 自适应高度的只读文本块
# ---------------------------------------------------------------------------

class WrapText(tk.Text):
    """Label 的 wraplength 对中英混排（"2 条活动：…"）会算错换行，
    用 Text 的 displaylines 计数来撑高度，换行由 Tk 自己做，最稳。"""

    def __init__(self, master: tk.Misc, *, bg: str, fg: str, font: tkfont.Font) -> None:
        super().__init__(master, wrap="char", bd=0, highlightthickness=0, padx=S(0), pady=S(0),
                         bg=bg, fg=fg, font=font, height=1, width=1,
                         cursor="arrow", takefocus=0, spacing1=0, spacing3=0)
        self.configure(state="disabled")
        self._fitting = False
        self._text = ""
        self._measured: tuple[str, int] | None = None
        self.bind("<Configure>", lambda _e: self._fit_height(), add="+")

    def set_text(self, text: str) -> None:
        self._text = str(text)
        self._measured = None
        self.configure(state="normal")
        self.delete("1.0", "end")
        self.insert("1.0", self._text)
        self.configure(state="disabled")
        self._fit_height()

    def _fit_height(self) -> None:
        if self._fitting:
            return
        key = (self._text, self.winfo_width())
        if key == self._measured:   # 宽度和内容都没变就不再折腾，避免和容器互相触发
            return
        self._measured = key
        self._fitting = True
        try:
            # 必须先把高度撑开：displaylines 只统计"已布局"的行，
            # 高度为 1 时永远只数到 1 行，正文会被裁掉
            self.configure(height=40)
            self.update_idletasks()
            info = self.dlineinfo("end-1c")
            if info:
                line_height = max(1, info[3])
                count = max(1, int(round(info[1] / line_height)) + 1)
            else:
                count = 1
            self.configure(height=count)
        except tk.TclError:
            pass
        finally:
            self._fitting = False


# ---------------------------------------------------------------------------
# 会话数据
# ---------------------------------------------------------------------------

class Session:
    def __init__(self, title: str = "新对话") -> None:
        self.title = title
        self.title_generated = False
        self.title_attempted = False
        self.stamp = time.strftime("%H:%M")
        self.timestamp = time.time()
        self.pinned = False
        self.archived = False
        self.items: list[dict[str, Any]] = []   # {"kind", "text"}
        self.trace: list[dict[str, Any]] = []   # {"name", "args", "result", "failed", "collapsed"}
        # 模型实际使用的消息历史，与界面展示记录分开保存。
        self.history: list[dict[str, Any]] = []


def _clone_history(history: Any) -> list[dict[str, Any]]:
    """复制并验证可 JSON 持久化的模型消息，避免在线程间共享可变对象。"""
    if not isinstance(history, list):
        return []
    try:
        copied = json.loads(json.dumps(history, ensure_ascii=False))
    except (TypeError, ValueError):
        return []
    if not isinstance(copied, list):
        return []
    valid = [
        message for message in copied
        if isinstance(message, dict)
        and message.get("role") in {"system", "user", "assistant", "tool"}
    ]
    # Agent.run_stream 会刷新 history[0] 的 system prompt；保证它始终位于首位。
    if valid and valid[0].get("role") != "system":
        valid.insert(0, {"role": "system", "content": ""})
    return valid

MAX_HISTORY_MESSAGES = 60


def _trim_history(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只保留最近 N 条上下文，并从 user 消息处截断，避免把 tool 结果和它的调用拆开。"""
    if len(history) <= MAX_HISTORY_MESSAGES + 1:
        return history
    system = history[0] if history and history[0].get("role") == "system" else None
    rest = history[1:] if system else history
    start = max(0, len(rest) - MAX_HISTORY_MESSAGES)
    while start < len(rest) and rest[start].get("role") != "user":
        start += 1
    if start >= len(rest):
        start = max(0, len(rest) - MAX_HISTORY_MESSAGES)
    return ([system] if system else []) + rest[start:]



# ---------------------------------------------------------------------------
# Windows 文件拖放（ctypes 子类化窗口过程）
# ---------------------------------------------------------------------------
class _DropFilesHook:
    """接受拖到窗口上的文件（WM_DROPFILES）。

    tkinter 本身不支持系统拖放；这里给顶层窗口挂上 WS_EX_ACCEPTFILES，
    并拦截 WM_DROPFILES 取出文件路径，再通过 after_idle 回调主线程处理。
    """

    WM_DROPFILES = 0x0233
    GWLP_WNDPROC = -4

    def __init__(self, root: tk.Tk, handler) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self.root = root
        self.handler = handler
        self.user32 = ctypes.windll.user32
        self.shell32 = ctypes.windll.shell32

        self.user32.GetParent.argtypes = [wintypes.HWND]
        self.user32.GetParent.restype = wintypes.HWND
        hwnd = self.user32.GetParent(root.winfo_id())
        if not hwnd:
            raise RuntimeError("窗口尚未创建")
        self.hwnd = hwnd

        self._proc_type = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self.shell32.DragQueryFileW.argtypes = [
            wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        self.shell32.DragQueryFileW.restype = wintypes.UINT
        self.shell32.DragFinish.argtypes = [wintypes.HANDLE]
        self.shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        self.user32.CallWindowProcW.argtypes = [
            ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.CallWindowProcW.restype = ctypes.c_ssize_t

        set_proc = getattr(self.user32, "SetWindowLongPtrW", None)
        if set_proc is not None:
            set_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            set_proc.restype = ctypes.c_void_p
        else:
            set_proc = self.user32.SetWindowLongW
            set_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            set_proc.restype = ctypes.c_long
        self._set_proc = set_proc

        @self._proc_type
        def proc(hwnd, msg, wparam, lparam):
            if msg == self.WM_DROPFILES:
                try:
                    self._handle(wparam)
                except Exception:
                    pass
                return 0
            return self.user32.CallWindowProcW(
                ctypes.c_void_p(self._old), hwnd, msg, wparam, lparam)

        self._proc = proc
        self._old = self._set_proc(
            hwnd, self.GWLP_WNDPROC, ctypes.cast(proc, ctypes.c_void_p)) or 0
        self.shell32.DragAcceptFiles(hwnd, True)

    def _handle(self, wparam) -> None:
        from ctypes import wintypes

        hdrop = wintypes.HANDLE(wparam)
        count = self.shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
        paths: list[str] = []
        for index in range(count):
            length = self.shell32.DragQueryFileW(hdrop, index, None, 0)
            buffer = self._ctypes.create_unicode_buffer(length + 1)
            self.shell32.DragQueryFileW(hdrop, index, buffer, length + 1)
            if buffer.value:
                paths.append(buffer.value)
        self.shell32.DragFinish(hdrop)
        if paths:
            self.handler(paths)


def _relative_time(timestamp: Any) -> str:
    """距离当前时间：刚刚 / x分钟 / x小时 / x天。"""
    try:
        seconds = max(0.0, time.time() - float(timestamp))
    except (TypeError, ValueError):
        return "刚刚"
    if seconds < 60:
        return "刚刚"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes}分钟"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}小时"
    return f"{hours // 24}天"


def _timestamp_from_stamp(stamp: Any) -> float:
    """旧会话只有 "HH:MM"：按今天的这个时间还原（未来时间视为昨天）。"""
    try:
        hour, minute = (int(part) for part in str(stamp).split(":")[:2])
    except (TypeError, ValueError):
        return time.time()
    now = time.localtime()
    value = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hour, minute, 0, 0, 0, -1))
    if value > time.time() + 60:
        value -= 86400
    return value


class _Tooltip:
    """悬停 1 秒后显示的黑底白字圆角提示，出现/消失各约 0.1 秒渐变。"""

    def __init__(self, app: "ChatApp") -> None:
        self.app = app
        self.root = app.root
        self.win = None
        self.canvas = None
        self._show_job = None
        self._fade_job = None
        self._check_job = None
        self._alpha = 0.0
        self._fade_token = 0
        self._text_provider = None
        self._anchor_provider = None
        self._transparent_bg = "#FF00FE"
        self._canvas_bg = "#000000"

    def schedule(self, text_provider, anchor_provider) -> None:
        self.hide()
        self._text_provider = text_provider
        self._anchor_provider = anchor_provider
        self._show_job = self.root.after(1000, self._show)

    def hide(self) -> None:
        if self._show_job is not None:
            try:
                self.root.after_cancel(self._show_job)
            except Exception:
                pass
            self._show_job = None
        if self._check_job is not None:
            try:
                self.root.after_cancel(self._check_job)
            except Exception:
                pass
            self._check_job = None
        if self.win is not None:
            self._fade_out()

    def destroy(self) -> None:
        for job in (self._show_job, self._fade_job, self._check_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self._show_job = self._fade_job = self._check_job = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
        self.win = None
        self.canvas = None

    def _ensure_window(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            return
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        transparent = self._transparent_bg
        try:
            win.configure(bg=transparent)
            win.attributes("-transparentcolor", transparent)
            canvas_bg = transparent
        except Exception:
            canvas_bg = "#000000"
            try:
                win.configure(bg=canvas_bg)
            except Exception:
                pass
        self._canvas_bg = canvas_bg
        canvas = tk.Canvas(win, bg=canvas_bg, highlightthickness=0, bd=0)
        canvas.pack()
        win.withdraw()
        self.win = win
        self.canvas = canvas

    def _show(self) -> None:
        self._show_job = None
        if self.win is not None:
            return
        try:
            text = self._text_provider() if callable(self._text_provider) else str(self._text_provider or "")
            anchor = self._anchor_provider()
        except Exception:
            return
        if not text:
            return
        self._ensure_window()
        canvas = self.canvas
        font = self.app.f_small
        text_w = font.measure(text)
        w = max(S(26), text_w + S(18))
        h = S(28)
        radius = min(S(8), (h - 2) / 2)
        canvas.delete("all")
        canvas.configure(width=w, height=h)
        canvas.create_polygon(_round_points(1, 1, w - 1, h - 1, radius),
                              smooth=True, fill="#000000", outline="")
        canvas.create_text(w / 2, h / 2 + 1, text=text, fill="#FFFFFF", font=font)
        cx, ay, placement = anchor
        y = ay - h - S(6) if placement == "above" else ay + S(6)
        x = cx - w // 2
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = max(S(4), min(int(x), max(S(4), screen_w - w - S(4))))
        y = max(S(4), min(int(y), max(S(4), screen_h - h - S(4))))
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._alpha = 0.0
        try:
            self.win.attributes("-alpha", 0.0)
        except Exception:
            pass
        self.win.deiconify()
        self.win.lift()
        self._animate(1.0)
        self._check_job = self.root.after(200, self._watch_foreground)

    def _watch_foreground(self) -> None:
        self._check_job = None
        if self.win is None:
            return
        try:
            if not self.app._app_is_foreground():
                self.hide()
                return
        except Exception:
            pass
        self._check_job = self.root.after(200, self._watch_foreground)

    def _animate(self, target: float, on_done=None) -> None:
        if self._fade_job is not None:
            try:
                self.root.after_cancel(self._fade_job)
            except Exception:
                pass
            self._fade_job = None
        self._fade_token += 1
        token = self._fade_token
        start = self._alpha
        steps = 10
        state = {"step": 0}

        def tick():
            if token != self._fade_token or self.win is None:
                return
            state["step"] += 1
            step = state["step"]
            self._alpha = start + (target - start) * (step / steps)
            try:
                self.win.attributes("-alpha", self._alpha)
            except Exception:
                pass
            if step < steps:
                self._fade_job = self.root.after(10, tick)
            else:
                self._fade_job = None
                if on_done:
                    on_done()

        tick()

    def _fade_out(self) -> None:
        if self.win is None:
            return

        def finish():
            if self.win is not None:
                try:
                    self.win.destroy()
                except Exception:
                    pass
                self.win = None
                self.canvas = None
                self._alpha = 0.0

        self._animate(0.0, finish)


class _NavIconButton(tk.Canvas):
    """参考图样式的侧栏面板图标按钮：悬停圆角底色，点击后图标本身不变。"""

    def __init__(self, master: tk.Misc, app: "ChatApp", side: str, command, *,
                 bg: str = BG) -> None:
        self.app = app
        self._side = "right" if side == "right" else "left"
        self._command = command
        self._bg = bg
        self._size = S(30)
        self._hover = False
        super().__init__(master, width=self._size, height=self._size, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", lambda _e: self._command())
        self._draw()

    def _set_hover(self, hover: bool) -> None:
        if hover != self._hover:
            self._hover = hover
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        size = self._size
        if self._hover:
            r = min(S(10), (size - 2) / 2)
            self.create_polygon(_round_points(1, 1, size - 1, size - 1, r),
                                smooth=True, fill=HOVER, outline="")
        name = f"panel_{self._side}_{'black' if self._hover else 'gray'}"
        image = self.app._ui_icon(name, target_logical=20, sizes=(20, 25, 30, 35, 40))
        if image is not None:
            self.create_image(size / 2, size / 2, image=image, anchor="center")
            return
        # 资源缺失时的细线兜底
        color = INK if self._hover else MUTED
        width = max(1, int(round(size * 0.04)))
        inset = size * 0.24
        self.create_polygon(_round_points(inset, inset, size - inset, size - inset,
                                          inset * 0.45),
                            smooth=True, outline=color, fill="", width=width)
        div_x = inset * 2.2 if self._side == "left" else size - inset * 2.2
        self.create_line(div_x, inset, div_x, size - inset, fill=color, width=width)


class _CaptionButton(tk.Canvas):
    """窗口控制按钮：无边框，图标按当前 DPI 预渲染；关闭键悬停红色。"""

    def __init__(self, master: tk.Misc, app: "ChatApp", kind: str, command, *,
                 bg: str = BG) -> None:
        self.app = app
        self._kind = kind
        self._command = command
        self._bg = bg
        self._bw = S(44)
        self._bh = S(36)
        self._hover = False
        super().__init__(master, width=self._bw, height=self._bh, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", lambda _e: self._command())
        self._draw()

    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self._draw()

    def _set_hover(self, hover: bool) -> None:
        if hover != self._hover:
            self._hover = hover
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._bw, self._bh
        if self._hover:
            fill = "#E81123" if self._kind == "close" else HOVER
            self.create_rectangle(0, 0, w, h, fill=fill, outline="")
        color_name = "white" if (self._hover and self._kind == "close") else "black"
        kind_name = {"minimize": "min", "maximize": "max"}.get(self._kind, self._kind)
        image = self.app._ui_icon(
            f"caption_{kind_name}_{color_name}",
            target_logical=16, sizes=(16, 20, 24, 28, 32),
        )
        if image is not None:
            self.create_image(w / 2, h / 2, image=image, anchor="center")
            return
        # 资源缺失时的兜底
        color = "#FFFFFF" if (self._hover and self._kind == "close") else INK
        cx, cy = w / 2, h / 2
        s = max(3.5, min(w, h) * 0.13)
        lw = max(1, int(round(min(w, h) * 0.024)))
        if self._kind == "minimize":
            self.create_line(cx - s, cy, cx + s, cy, fill=color, width=lw)
        elif self._kind == "maximize":
            self.create_rectangle(cx - s, cy - s, cx + s, cy + s, outline=color, width=lw)
        elif self._kind == "restore":
            self.create_rectangle(cx - s + 2, cy - s - 1, cx + s, cy + s - 2,
                                  outline=color, width=lw)
            self.create_rectangle(cx - s, cy - s + 2, cx + s - 2, cy + s,
                                  outline=color, width=lw)
        elif self._kind == "close":
            self.create_line(cx - s, cy - s, cx + s, cy + s, fill=color, width=lw,
                             capstyle="round")
            self.create_line(cx + s, cy - s, cx - s, cy + s, fill=color, width=lw,
                             capstyle="round")


class _SessionRow(tk.Canvas):
    """左侧会话条目：单行 Canvas 自绘。

    普通态：黑色名称 + 灰色相对时间（置顶时右侧带实心图钉，时间左移）。
    悬停态：背景加深，时间隐藏，右侧 1/5 区域显示归档/置顶两个线条图标；
    名称放不下时在左侧 4/5 区域内向左滚动一次，到右端停下。
    """

    def __init__(self, master: tk.Misc, app: "ChatApp", index: int,
                 session: "Session") -> None:
        self.app = app
        self.index = index
        self.session = session
        self._height = S(32)
        self._hover = False
        self._hover_job = None
        self._anim_job = None
        self._marquee = None
        self._marquee_win = None
        self._marquee_x0 = 0
        self._marquee_target = 0.0
        self._marquee_offset = 0.0
        self._drawn_width = 0
        self._icon_hover = None
        super().__init__(master, height=self._height, bg=BG, highlightthickness=0,
                         bd=0, cursor="hand2", takefocus=0)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Destroy>", self._on_destroy_row, add="+")

    # -- 绘制 --------------------------------------------------------------
    def _on_configure(self, event) -> None:
        if event.width == self._drawn_width:
            return
        self._drawn_width = event.width
        if event.width > 1:
            if self.app._is_animating_layout():
                return
            if self._hover:
                self._draw_hover()
            else:
                self._draw_normal()

    def refresh_layout(self) -> None:
        width = self.winfo_width()
        if width <= 1:
            return
        self._drawn_width = width
        if self._hover:
            self._draw_hover()
        else:
            self._draw_normal()

    def _bg_shape(self, fill: str, outline: str) -> None:
        width = max(self.winfo_width(), 2)
        self.create_polygon(
            _round_points(1, 1, width - 1, self._height - 1, S(15)),
            smooth=True, fill=fill, outline=outline, width=1,
        )

    def _ellipsize(self, text: str, font: tkfont.Font, max_width: float) -> str:
        if font.measure(text) <= max_width:
            return text
        ellipsis = "…"
        if font.measure(ellipsis) > max_width:
            return ""
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if font.measure(text[:mid] + ellipsis) <= max_width:
                low = mid
            else:
                high = mid - 1
        return text[:low] + ellipsis

    def _draw_pin(self, cx: float, cy: float, *, filled: bool, color: str) -> None:
        width = max(1, S(1.2))
        head = [cx - S(4), cy - S(6), cx + S(4), cy - S(6),
                cx + S(2), cy - S(1), cx - S(2), cy - S(1)]
        self.create_polygon(head, fill=color if filled else "",
                            outline=color, width=width, joinstyle="round",
                            tags=("icons",))
        self.create_line(cx, cy - S(1), cx, cy + S(6), fill=color, width=width,
                         capstyle="round", tags=("icons",))

    def _draw_archive(self, cx: float, cy: float, color: str) -> None:
        width = max(1, S(1.2))
        self.create_polygon(
            [cx - S(6), cy - S(6), cx + S(6), cy - S(6),
             cx + S(6), cy - S(2), cx - S(6), cy - S(2)],
            fill="", outline=color, width=width, tags=("icons",))
        self.create_line(cx - S(5), cy - S(2), cx - S(5), cy + S(6),
                         cx + S(5), cy + S(6), cx + S(5), cy - S(2),
                         fill=color, width=width, joinstyle="round", tags=("icons",))
        self.create_line(cx - S(2), cy + S(2), cx + S(2), cy + S(2),
                         fill=color, width=width, tags=("icons",))

    def _draw_normal(self) -> None:
        self._destroy_marquee()
        self.delete("all")
        width = max(self.winfo_width(), 2)
        height = self._height
        # 当前会话背景加深；未选中时与侧栏空白处同色
        fill = SELECTED if self.index == getattr(self.app, "current", -1) else BG
        self._bg_shape(fill, "")            # 无边框

        pad = S(12)
        name_font = self.app.f_small
        time_font = self.app.f_tiny
        right = width - pad
        if getattr(self.session, "pinned", False):
            icon = self.app._ui_icon("pin_filled_gray")
            if icon is not None:
                cx = right - S(7)
                self.create_image(cx, height / 2, image=icon, anchor="center")
                right = cx - S(7) - S(6)
            else:
                cx = right - S(6)
                self._draw_pin(cx, height / 2, filled=True, color=MUTED)
                right = cx - S(6) - S(6)
        time_text = _relative_time(getattr(self.session, "timestamp", time.time()))
        self.create_text(right, height / 2, text=time_text, anchor="e",
                         fill=MUTED, font=time_font)
        time_width = time_font.measure(time_text)
        name_right = right - time_width - S(8)
        available = max(0, name_right - pad)
        title = self._ellipsize(self.session.title, name_font, available)
        self.create_text(pad, height / 2, text=title, anchor="w", fill=INK, font=name_font)

    def _draw_hover(self) -> None:
        self._destroy_marquee()
        self.delete("all")
        width = max(self.winfo_width(), 2)
        height = self._height
        fill = SELECTED_HOVER if self.index == getattr(self.app, "current", -1) else HOVER
        self._bg_shape(fill, "")            # 无边框
        self._draw_icons(width, height)

        icon_area = width / 5.0
        pad = S(12)
        x0 = pad
        x1 = width - icon_area - S(4)
        available = max(0, int(x1 - x0))
        font = self.app.f_small
        if font.measure(self.session.title) <= available:
            self.create_text(x0, height / 2, text=self.session.title, anchor="w",
                             fill=INK, font=font)
            return
        self._start_marquee(x0, available, fill, font)

    def _draw_icons(self, width: float, height: float) -> None:
        """右侧 1/5：高分辨率归档 + 置顶图标；默认灰色，鼠标移到某个图标上变黑。"""
        icon_area = width / 5.0
        archive_hover = self._icon_hover == "archive"
        pin_hover = self._icon_hover == "pin"
        archive = self.app._ui_icon("archive_black" if archive_hover else "archive_gray")
        if archive is not None:
            self.create_image(width - icon_area * 0.75, height / 2, image=archive,
                              anchor="center", tags=("icons",))
        else:
            self._draw_archive(width - icon_area * 0.75, height / 2,
                               INK if archive_hover else MUTED)
        pinned = getattr(self.session, "pinned", False)
        if pinned:
            pin_name = "pin_filled_black" if pin_hover else "pin_filled_gray"
        else:
            pin_name = "pin_outline_black" if pin_hover else "pin_outline_gray"
        pin = self.app._ui_icon(pin_name)
        if pin is not None:
            self.create_image(width - icon_area * 0.25, height / 2, image=pin,
                              anchor="center", tags=("icons",))
        else:
            self._draw_pin(width - icon_area * 0.25, height / 2, filled=pinned,
                           color=INK if pin_hover else MUTED)

    def _redraw_icons(self) -> None:
        if not self._hover:
            return
        self.delete("icons")
        self._draw_icons(max(self.winfo_width(), 2), self._height)

    def _on_motion(self, event) -> None:
        if not self._hover:
            return
        width = max(self.winfo_width(), 2)
        x = event.x
        if self._marquee is not None and event.widget is self._marquee:
            x += self._marquee_x0
        hovered = None
        if x >= width * 0.8:
            hovered = "archive" if x < width * 0.9 else "pin"
        if hovered != self._icon_hover:
            self._icon_hover = hovered
            self._redraw_icons()
            self._sync_icon_tooltip()

    def _sync_icon_tooltip(self) -> None:
        hovered = self._icon_hover if self._hover else None
        if hovered is None:
            self.app.tooltip.hide()
            return
        if hovered == "archive":
            provider = lambda: "归档对话"
            frac = 0.85
        else:
            provider = lambda: ("取消置顶" if getattr(self.session, "pinned", False) else "置顶会话")
            frac = 0.95

        def anchor():
            width = max(self.winfo_width(), 2)
            return (self.winfo_rootx() + width * frac, self.winfo_rooty(), "above")

        self.app.tooltip.schedule(provider, anchor)

    def _start_marquee(self, x0: int, available: int, fill: str, font: tkfont.Font) -> None:
        height = self._height
        self._marquee_x0 = x0
        self._marquee = tk.Canvas(self, bg=fill, highlightthickness=0, bd=0, cursor="hand2")
        self._marquee_text = self._marquee.create_text(
            S(0), height / 2, text=self.session.title, anchor="w", fill=INK, font=font)
        self._marquee_win = self.create_window(x0, 0, window=self._marquee,
                                               anchor="nw", width=max(1, available), height=height)
        self._marquee.bind("<Enter>", self._enter)
        self._marquee.bind("<Leave>", self._leave)
        self._marquee.bind("<Button-1>", self._on_click)
        self._marquee.bind("<Motion>", self._on_motion)
        self._marquee_target = max(1.0, float(font.measure(self.session.title) - available))
        self._marquee_offset = 0.0
        # 约 80 帧/秒，速度约 67 逻辑 px/s（比上一版稍慢）
        self._marquee_step = max(0.4, 0.8 * SCALE)
        self._tick_marquee()

    def _tick_marquee(self) -> None:
        if self._marquee is None:
            return
        self._marquee_offset = min(self._marquee_target,
                                   self._marquee_offset + self._marquee_step)
        self._marquee.coords(self._marquee_text, -self._marquee_offset, self._height / 2)
        if self._marquee_offset < self._marquee_target:
            self._anim_job = self.after(12, self._tick_marquee)
        else:
            self._anim_job = None

    def _destroy_marquee(self) -> None:
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        if self._marquee is not None:
            try:
                self._marquee.destroy()
            except Exception:
                pass
            self._marquee = None
            self._marquee_win = None

    # -- 事件 --------------------------------------------------------------
    def _enter(self, _event=None) -> None:
        self.app.tooltip.hide()
        if self._hover_job is not None:
            try:
                self.after_cancel(self._hover_job)
            except Exception:
                pass
            self._hover_job = None
        if not self._hover:
            self._hover = True
            self._icon_hover = None
            if self.winfo_width() > 1:
                self._draw_hover()
                if _event is not None:
                    self._on_motion(_event)

    def _leave(self, _event=None) -> None:
        if self._hover_job is not None:
            try:
                self.after_cancel(self._hover_job)
            except Exception:
                pass
        self._hover_job = self.after(80, self._do_leave)

    def _do_leave(self) -> None:
        self._hover_job = None
        if not self._hover:
            return
        self._hover = False
        self._icon_hover = None
        self.app.tooltip.hide()
        self._draw_normal()

    def _on_destroy_row(self, event) -> None:
        if event.widget is not self:
            return
        try:
            self.app.tooltip.hide()
        except Exception:
            pass
        for job in (self._hover_job, self._anim_job):
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._hover_job = self._anim_job = None

    def _on_click(self, event) -> str:
        width = self.winfo_width()
        x = event.x
        if self._marquee is not None and event.widget is self._marquee:
            x = event.x + self._marquee_x0
        if self._hover and x >= width * 0.8:
            self.app.tooltip.hide()
            if x < width * 0.9:
                self.app.archive_session(self.index)
            else:
                self.app.toggle_pin_session(self.index)
            return "break"
        self.app.select_session(self.index)
        return "break"

    def refresh_time(self) -> None:
        if not self._hover and self.winfo_exists():
            self._draw_normal()


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class ChatApp:
    def __init__(self, root: tk.Tk, model: str | None = None,
                 use_mock: bool | None = None, max_turns: int = agent_app.MAX_TURNS,
                 plan: dict[str, Any] | None = None, use_api: bool | None = None) -> None:
        self.root = root
        self.max_turns = max_turns

        # 参数为 None 时，恢复上次在界面里选过的模型与通道（settings.json）
        saved = getattr(agent_app, "UI_CONFIG", {}) or {}
        if use_api is None:
            use_api = bool(saved.get("use_api", False))
        if use_mock is None:
            use_mock = bool(saved.get("use_mock", False))
        if use_mock:
            use_api = False

        saved_local = str(saved.get("model_local") or "").strip()
        saved_api = str(saved.get("model_api") or "").strip()
        if use_api:
            self._model_local = saved_local or agent_app.DEFAULT_MODEL
            self._model_api = (model or "").strip() or saved_api
        else:
            self._model_local = (model or "").strip() or saved_local or agent_app.DEFAULT_MODEL
            self._model_api = saved_api
        model = self._model_api if use_api else self._model_local

        self.model_var = tk.StringVar(value=model or "")
        self.model_display_var = tk.StringVar(value=model or "未选择")
        self.model_var.trace_add("write", self._sync_model_display)
        self._model_menu = None
        self._menu_pos_job = None
        self._menu_focus_job = None
        self._sidebar_anim_job = None
        self._input_height_job = None
        self._trace_anim_job = None
        self._window_anim_job = None
        self.sidebar_visible = True
        self._maximized = False
        self._window_anim_job = None
        self._normal_geometry = None
        self._smooth_timer_on = False
        self._move_offset = None
        self._resize_edge = None
        self._resize_start = None
        self._ui_icon_cache: dict[str, Any] = {}

        self.use_mock = bool(use_mock)
        self.use_api = bool(use_api)

        # API 提供的模型列表：完全来自 /models 响应
        self._api_models: list[str] = []
        self._models_loading = False
        self._models_error = ""
        self._model_queue: queue.Queue = queue.Queue()

        self.events: queue.Queue = queue.Queue()
        self._drop_queue: queue.Queue = queue.Queue()
        self._drop_job = None
        self._time_job = None
        self._session_rows: list[_SessionRow] = []
        self._title_pending = 0
        self._stream_session_index: int | None = None
        self.busy = False
        self.started_at = 0.0

        self.sessions: list[Session] = []
        self.current = 0

        # 流式输出状态
        self._stream_item: dict[str, Any] | None = None
        self._stream_pending = ""
        self._typing_job = None
        self._dots_job = None
        self._poll_job = None
        self._dots = 0
        self._finish_requested = False

        self.attachments: list[dict[str, Any]] = []
        self.images: list[dict[str, Any]] = []
        self._thumbs: list[Any] = []
        self._wrap_targets: list[tuple[tk.Label, float]] = []
        self._feed_width = 720
        self._hint_visible = True

        global SCALE
        dpi = float(root.winfo_fpixels("1i")) or 96.0
        SCALE = max(1.0, dpi / 96.0)
        # 让 point 字号按真实 DPI 渲染（Tk 默认按 96dpi 算）
        root.tk.call("tk", "scaling", dpi / 72.0)

        if plan is None:
            _, _, work_w, work_h = _work_area(root)
            plan = plan_layout(
                int(root.winfo_screenwidth() / SCALE),
                int(root.winfo_screenheight() / SCALE),
                int(work_w / SCALE),
                int(work_h / SCALE),
            )
        self.plan = plan
        self.sidebar_w = S(plan["sidebar"])
        self._sidebar_anim_job = None
        self._sidebar_anim_width = float(self.sidebar_w)
        self._sidebar_anim_pad = float(S(16))
        self._trace_anim_job = None
        self._trace_anim_width = 0.0
        self.trace_min = S(plan["trace_min"])
        base = plan["base_font"]

        self.f_ui = _ui(root, base)
        self.f_ui_bold = _ui(root, base, "bold")
        self.f_small = _ui(root, base - 1)
        self.f_tiny = _ui(root, base - 2)
        self.f_title = _ui(root, base + 5, "bold")
        self.f_brand = _ui(root, base + 3, "bold")
        self.f_mark = _ui(root, base + 6, "bold")
        self.f_mono = _mono(root, base - 1)
        self.f_mono_sm = _mono(root, base - 2)

        self.tooltip = _Tooltip(self)

        root.bind("<Destroy>", self._on_destroy, add="+")
        root.overrideredirect(True)
        root.title("校园生活助手")
        self._apply_window_icon()
        win_w, win_h = S(plan["width"]), S(plan["height"])
        work_x, work_y, work_w, work_h = _work_area(root)
        pos_x = work_x + max(0, (work_w - win_w) // 2)
        pos_y = work_y + max(0, (work_h - win_h) // 2)
        root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        root.minsize(S(min(880, plan["width"])), S(min(520, plan["height"])))
        root.configure(bg=BG)

        self._style()
        self._build_titlebar()
        self._build_header()
        self._build_sidebar()
        self._build_main()
        try:
            root.update_idletasks()
        except Exception:
            pass
        self._enable_taskbar_button()
        self._set_window_rounded(True)
        self._begin_smooth_timer()

        self._save_job = None
        restored = self._restore_sessions()
        if not restored:
            self.sessions.append(self._make_session())
            self.current = 0
        else:
            visible = self._ordered_sessions()
            if not visible:
                self.sessions.append(self._make_session())
                self.current = len(self.sessions) - 1
            elif getattr(self.sessions[self.current], "archived", False):
                self.current = visible[0][0]
        self._refresh_sessions()
        self._render_session()
        self._paint_mock()
        self._set_send_enabled(False)

        if agent_app.api_key_present() and str(agent_app.API_CONFIG.get("base_url") or "").strip():
            self.root.after(80, self._ensure_api_models)

        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self.root.bind("<Unmap>", self._on_root_unmap, add="+")
        self.root.bind("<Motion>", self._on_root_motion, add="+")
        self.root.bind("<ButtonPress-1>", self._on_root_press, add="+")
        self.root.bind("<B1-Motion>", self._on_root_drag, add="+")
        self.root.bind("<ButtonRelease-1>", self._on_root_release, add="+")
        self.root.bind_all("<Button-1>", self._on_global_click, add="+")
        self._time_job = self.root.after(60000, self._refresh_relative_times)

        # 轨迹栏默认折叠，点击右侧图标展开
        self.toggle_trace(animate=False)

        # Windows 原生文件拖放：拖进窗口的文件会挂成附件
        self._drop_hook = None
        if sys.platform == "win32":
            try:
                self.root.update_idletasks()
                self._drop_hook = _DropFilesHook(self.root, self._drop_queue.put)
            except Exception:
                self._drop_hook = None
            if self._drop_hook is not None:
                self._drop_job = self.root.after(120, self._poll_drops)

    def _apply_window_icon(self) -> None:
        """设置窗口/任务栏图标。

        Tk 的 iconbitmap 在 150% 缩放下只给任务栏 16px 小图标，再放大就发糊；
        这里再按当前 DPI 用 LoadImage + WM_SETICON 明确设置大/小图标。
        """
        ico = os.path.join(agent_app.PROJECT_DIR, "icon.ico")
        try:
            if os.path.exists(ico):
                self.root.iconbitmap(default=ico)
        except tk.TclError:
            pass
        if sys.platform == "win32" and os.path.exists(ico):
            try:
                self.root.update_idletasks()
            except Exception:
                pass
            self._apply_windows_icon(ico)

    def _apply_windows_icon(self, ico: str) -> None:
        import ctypes
        from ctypes import wintypes

        try:
            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            hwnd = user32.GetParent(self.root.winfo_id())
            if not hwnd:
                return
            try:
                user32.GetDpiForWindow.argtypes = [wintypes.HWND]
                user32.GetDpiForWindow.restype = wintypes.UINT
                dpi = user32.GetDpiForWindow(hwnd) or 96
            except Exception:
                dpi = 96
            scale = dpi / 96.0
            # 任务栏图标实际是 24px 逻辑尺寸（150% 缩放 → 36px）：直接用任务栏尺寸的 HICON，
            # 避免给 72px 后由资源管理器缩小显示导致发糊
            big_px = max(24, int(round(24 * scale)))
            small_px = max(16, int(round(16 * scale)))

            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.SendMessageW.argtypes = [
                wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            ]
            user32.SendMessageW.restype = ctypes.c_ssize_t

            image_icon = 1          # IMAGE_ICON
            lr_loadfromfile = 0x0010
            wm_seticon = 0x0080
            icons = []
            for px in (big_px, small_px):
                hicon = user32.LoadImageW(None, ico, image_icon, px, px, lr_loadfromfile)
                if hicon:
                    icons.append(int(hicon))
            if len(icons) == 2:
                self._windows_icons = icons          # 保持 HICON 存活
                user32.SendMessageW(hwnd, wm_seticon, 1, icons[0])   # ICON_BIG
                user32.SendMessageW(hwnd, wm_seticon, 0, icons[1])   # ICON_SMALL
        except Exception:
            pass

    # -- ttk ---------------------------------------------------------------
    def _style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Light.Vertical.TScrollbar",
            background="#D5DAE2", troughcolor=CARD, bordercolor=CARD,
            lightcolor="#D5DAE2", darkcolor="#D5DAE2", arrowcolor=DIM,
            relief="flat", width=S(8), arrowsize=S(8), gripcount=0,
        )
        style.map(
            "Light.Vertical.TScrollbar",
            background=[("active", "#B9C0CB")],
            arrowcolor=[("active", MUTED)],
            lightcolor=[("active", "#B9C0CB")],
            darkcolor=[("active", "#B9C0CB")],
        )

    # -- 顶栏 --------------------------------------------------------------
    def _build_titlebar(self) -> None:
        bar = tk.Frame(self.root, bg=BG, height=S(36))
        bar.grid(row=0, column=0, columnspan=2, sticky="ew")
        bar.grid_propagate(False)
        self.titlebar = bar

        self.sidebar_toggle_btn = _NavIconButton(bar, self, "left", self.toggle_sidebar)
        self.sidebar_toggle_btn.pack(side="left", padx=(S(8), S(4)))
        self._attach_tooltip(self.sidebar_toggle_btn,
                             lambda: "收起侧边栏" if self.sidebar_visible else "打开侧边栏",
                             placement="below")

        drag = tk.Frame(bar, bg=BG)
        drag.pack(side="left", fill="both", expand=True)
        self.titlebar_drag = drag
        drag.configure(cursor="fleur")
        drag.bind("<ButtonPress-1>", self._start_window_move)
        drag.bind("<B1-Motion>", self._drag_window)
        drag.bind("<Double-Button-1>", lambda _e: self._toggle_maximize())

        self.close_btn = _CaptionButton(bar, self, "close", self._close_window)
        self.close_btn.pack(side="right", fill="y")
        self.max_btn = _CaptionButton(bar, self, "maximize", self._toggle_maximize)
        self.max_btn.pack(side="right", fill="y")
        self.min_btn = _CaptionButton(bar, self, "minimize", self._minimize_window)
        self.min_btn.pack(side="right", fill="y")

    def _enable_taskbar_button(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            user32.SetWindowLongW.restype = ctypes.c_long
            user32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.UINT]
            ex = user32.GetWindowLongW(hwnd, -20)        # GWL_EXSTYLE
            ex = (ex & ~0x00000080) | 0x00040000        # 去 TOOLWINDOW，加 APPWINDOW
            user32.SetWindowLongW(hwnd, -20, ex)
            user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0027)
        except Exception:
            pass

    def _begin_smooth_timer(self) -> None:
        """Windows 默认计时器约 15ms 一格，动画会发顿；临时提高到 1ms 让逐帧更顺。"""
        if getattr(self, "_smooth_timer_on", False) or sys.platform != "win32":
            return
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
            self._smooth_timer_on = True
        except Exception:
            self._smooth_timer_on = False

    def _end_smooth_timer(self) -> None:
        if not getattr(self, "_smooth_timer_on", False):
            return
        try:
            import ctypes
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass
        self._smooth_timer_on = False

    def _flush_frame(self) -> None:
        """强制整窗立即重绘，避免快速动画留下上一帧残影。"""
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                user32.GetParent.argtypes = [wintypes.HWND]
                user32.GetParent.restype = wintypes.HWND
                hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW
                user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0100)
                return
            except Exception:
                pass
        try:
            self.root.update_idletasks()
        except Exception:
            pass

    def _flush_layout_frame(self) -> None:
        """先让 Tk 应用布局变化，再强制整窗立即重绘。"""
        try:
            self.root.update_idletasks()
        except Exception:
            pass
        self._flush_frame()

    def _set_window_rounded(self, rounded: bool) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            pref = ctypes.c_int(2 if rounded else 1)  # ROUND / DO_NOT_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
        except Exception:
            pass

    def _start_window_move(self, event) -> None:
        if self._maximized or self._window_anim_job is not None:
            return
        self._move_offset = (event.x_root - self.root.winfo_x(),
                             event.y_root - self.root.winfo_y())

    def _drag_window(self, event) -> None:
        if self._move_offset is None or self._maximized:
            return
        x = event.x_root - self._move_offset[0]
        y = event.y_root - self._move_offset[1]
        self.root.geometry(f"+{x}+{y}")

    def _minimize_window(self) -> None:
        self.tooltip.hide()
        self._close_model_menu()
        if self._window_anim_job is not None:
            try:
                self.root.after_cancel(self._window_anim_job)
            except Exception:
                pass
            self._window_anim_job = None
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            user32.ShowWindowAsync(hwnd, 6)             # 异步最小化，避免在窗口过程里重入
        except Exception:
            try:
                self.root.iconify()
            except Exception:
                pass

    def _animate_window(self, target: tuple[int, int, int, int]) -> None:
        """最大化 / 还原时用 0.1 秒动画过渡窗口位置与尺寸。"""
        if self._window_anim_job is not None:
            try:
                self.root.after_cancel(self._window_anim_job)
            except Exception:
                pass
            self._window_anim_job = None
        start = (self.root.winfo_x(), self.root.winfo_y(),
                 self.root.winfo_width(), self.root.winfo_height())
        tx, ty, tw, th = (int(v) for v in target)
        if (tx, ty, tw, th) == start:
            self._set_window_rounded(not self._maximized)
            return
        began = time.time()
        duration = 0.1
        frame = [0]

        def tick() -> None:
            self._window_anim_job = None
            t = max(0.0, min(1.0, (time.time() - began) / duration))
            eased = 1 - (1 - t) ** 3
            x = int(round(start[0] + (tx - start[0]) * eased))
            y = int(round(start[1] + (ty - start[1]) * eased))
            w = int(round(start[2] + (tw - start[2]) * eased))
            h = int(round(start[3] + (th - start[3]) * eased))
            try:
                self.root.geometry(f"{w}x{h}+{x}+{y}")
                self._flush_frame()
            except Exception:
                pass
            if t >= 1.0:
                self._set_window_rounded(not self._maximized)
                try:
                    self.root.after_idle(self._sync_after_window_anim)
                except Exception:
                    pass
                return
            frame[0] += 1
            delay = began + frame[0] * 0.008 - time.time()
            self._window_anim_job = self.root.after(max(1, int(round(delay * 1000))), tick)

        tick()

    def _sync_after_window_anim(self) -> None:
        try:
            target = max(S(160), int(round(self.root.winfo_width() / 5.0)))
            self.sidebar_w = target
            self.sidebar.configure(width=target)
            self.new_chat_btn.set_width(max(S(80), target - S(16)))
        except Exception:
            pass
        if self.trace_open and self._trace_anim_job is None:
            try:
                trace_width = self._trace_target_width()
                self._trace_anim_width = float(trace_width)
                self._set_trace_columns(trace_width, True)
            except Exception:
                pass
        self._refresh_after_layout_animation()

    def _toggle_maximize(self) -> None:
        self.tooltip.hide()
        try:
            was_animating = self._window_anim_job is not None
            if not self._maximized:
                if not was_animating:
                    self._normal_geometry = (self.root.winfo_x(), self.root.winfo_y(),
                                             self.root.winfo_width(), self.root.winfo_height())
                wx, wy, ww, wh = _work_area(self.root)
                target = (wx, wy, ww, wh)
                self._maximized = True
            else:
                normal = self._normal_geometry or (
                    self.root.winfo_x(), self.root.winfo_y(),
                    self.root.winfo_width(), self.root.winfo_height())
                target = tuple(int(v) for v in normal)
                self._maximized = False
            try:
                self.max_btn.set_kind("restore" if self._maximized else "maximize")
            except Exception:
                pass
            self._set_window_rounded(not self._maximized)
            self._animate_window(target)
        except Exception:
            pass

    def _close_window(self) -> None:
        self.tooltip.destroy()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _edge_at(self, x_root: int, y_root: int) -> str:
        if self._maximized or self._window_anim_job is not None:
            return ""
        m = S(6)
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        left = x_root - x <= m
        right = x + w - x_root <= m
        top = y_root - y <= m
        bottom = y + h - y_root <= m
        if bottom and left:
            return "sw"
        if bottom and right:
            return "se"
        if top and left:
            return "nw"
        if top and right:
            return "ne"
        if left:
            return "w"
        if right:
            return "e"
        if bottom:
            return "s"
        if top:
            return "n"
        return ""

    def _on_root_motion(self, event) -> None:
        if event.widget is not self.root:
            return
        edge = self._edge_at(event.x_root, event.y_root)
        cursor = {
            "w": "size_we", "e": "size_we", "s": "size_ns", "n": "size_ns",
            "nw": "size_nw_se", "se": "size_nw_se",
            "ne": "size_ne_sw", "sw": "size_ne_sw",
        }.get(edge, "")
        try:
            self.root.configure(cursor=cursor)
        except Exception:
            pass

    def _on_root_press(self, event) -> None:
        if event.widget is not self.root or self._maximized:
            return
        edge = self._edge_at(event.x_root, event.y_root)
        if not edge:
            return
        self._resize_edge = edge
        self._resize_start = (event.x_root, event.y_root,
                              self.root.winfo_x(), self.root.winfo_y(),
                              self.root.winfo_width(), self.root.winfo_height())

    def _on_root_drag(self, event) -> None:
        if event.widget is not self.root or not self._resize_edge or not self._resize_start:
            return
        px, py, x, y, w, h = self._resize_start
        dx, dy = event.x_root - px, event.y_root - py
        edge = self._resize_edge
        min_w = S(min(880, self.plan["width"]))
        min_h = S(min(520, self.plan["height"]))
        if "e" in edge:
            w = max(min_w, w + dx)
        if "s" in edge:
            h = max(min_h, h + dy)
        if "w" in edge:
            new_w = max(min_w, w - dx)
            x += w - new_w
            w = new_w
        if "n" in edge:
            new_h = max(min_h, h - dy)
            y += h - new_h
            h = new_h
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _on_root_release(self, event) -> None:
        if event.widget is not self.root:
            return
        self._resize_edge = None
        self._resize_start = None

    def _attach_tooltip(self, widget: tk.Misc, text_provider, placement: str = "above") -> None:
        def enter(_event=None) -> None:
            def anchor():
                cx = widget.winfo_rootx() + widget.winfo_width() // 2
                if placement == "above":
                    return cx, widget.winfo_rooty(), "above"
                return cx, widget.winfo_rooty() + widget.winfo_height(), "below"
            self.tooltip.schedule(text_provider, anchor)

        widget.bind("<Enter>", enter, add="+")
        widget.bind("<Leave>", lambda _e: self.tooltip.hide(), add="+")
        widget.bind("<Button-1>", lambda _e: self.tooltip.hide(), add="+")

    def _ui_icon(self, name: str, target_logical: float = 14,
                 sizes: tuple[int, ...] = (14, 18, 21, 25, 28)):
        cache = self._ui_icon_cache
        if name in cache:
            return cache[name]
        target = S(target_logical)
        base = agent_app.PROJECT_DIR
        candidates = []
        for size in sizes:
            path = os.path.join(base, f"ui_{name}_{size}.png")
            if os.path.exists(path):
                candidates.append((abs(size - target), path))
        image = None
        try:
            if candidates:
                candidates.sort(key=lambda item: item[0])
                image = tk.PhotoImage(master=self.root, file=candidates[0][1])
        except Exception:
            image = None
        cache[name] = image
        return image

    def _build_header(self) -> None:
        bar = tk.Frame(self.root, bg=BG, height=S(60))
        bar.grid(row=1, column=1, sticky="ew")
        bar.grid_propagate(False)
        self.root.grid_columnconfigure(0, weight=0)
        self.root.grid_columnconfigure(1, weight=1)

        self.trace_toggle_btn = _NavIconButton(bar, self, "right", self.toggle_trace)
        self.trace_toggle_btn.pack(side="right", padx=(S(0), S(10)))
        self._attach_tooltip(self.trace_toggle_btn,
                             lambda: "收起工具轨迹" if getattr(self, "trace_open", True) else "展开工具轨迹",
                             placement="below")

        self.status = tk.Label(bar, text="● 就绪", bg=BG, fg=OK, font=self.f_small)
        self.status.pack(side="right", padx=(S(0), S(12)))

        self.mock_btn = PillButton(
            bar, "离线演示", self._toggle_mock, fill=CARD, fg=MUTED, hover=HOVER,
            outline=BORDER, radius=S(13), padx=S(12), pady=S(5), font=self.f_small,
        )
        self.mock_btn.pack(side="right", padx=(S(0), S(8)))


    def _sync_model_display(self, *_args: Any) -> None:
        value = self.model_var.get().strip()
        self.model_display_var.set(value or "未选择")

    def _remember_model(self) -> None:
        """把输入框里的模型名记到当前模式名下。"""
        name = self.model_var.get().strip()
        if not name:
            return
        if self.use_api:
            self._model_api = name
        else:
            self._model_local = name
        self._save_ui_state()

    def _save_ui_state(self) -> None:
        """把当前模型与通道选择写进 settings.json，重启后恢复。"""
        state = {
            "model_local": self._model_local,
            "model_api": self._model_api,
            "use_api": bool(self.use_api),
            "use_mock": bool(self.use_mock),
        }
        if all(agent_app.UI_CONFIG.get(key) == value for key, value in state.items()):
            return
        try:
            agent_app.save_settings(None, None, **state)
        except Exception:
            pass

    def _apply_mode(self) -> None:
        """按当前模式恢复对应模型名，并刷新两个开关的样式。"""
        if self.use_api:
            self.model_var.set(self._model_api or "")
        else:
            self.model_var.set(self._model_local or agent_app.DEFAULT_MODEL)
        self._paint_mock()

    def _toggle_mock(self) -> None:
        self._remember_model()
        was_api = self.use_api
        self.use_mock = not self.use_mock
        if self.use_mock:
            self.use_api = False
        # 从 API 切回来时要恢复本地模型名，否则会把 deepseek-chat 发给 Ollama
        if was_api or self.use_mock:
            self._apply_mode()
        else:
            self._paint_mock()
        self._save_ui_state()

    # -- 模型下拉 ----------------------------------------------------------
    LOCAL_MODELS = ("qwen3:8b", "qwen2.5vl:7b", "llava:13b", "minicpm-v")

    def _toggle_model_menu(self) -> None:
        if self._model_menu is not None:
            self._close_model_menu()
            return
        self._open_model_menu()

    def _open_model_menu(self) -> None:
        try:
            self.tooltip.hide()
        except Exception:
            pass
        self._ensure_api_models()
        try:
            self.model_arrow.configure(text="▴")
        except Exception:
            pass
        menu = tk.Toplevel(self.root)
        menu.overrideredirect(True)
        # 主窗口活动时靠 topmost 保证可见；切到别的软件后由焦点轮询自动关闭，避免浮在别人窗口上
        menu.attributes("-topmost", True)
        menu.configure(bg=BORDER)
        self._model_menu = menu

        body = tk.Frame(menu, bg=CARD)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        current = self.model_var.get().strip()

        def caption(text: str) -> None:
            tk.Label(body, text=text, bg=CARD, fg=DIM, font=self.f_tiny,
                     anchor="w").pack(fill="x", padx=S(10), pady=(S(8), S(2)))

        def add_row(parent, name: str, is_api: bool) -> None:
            active = name == current
            base_color = ACCENT_SOFT if active else CARD
            row = tk.Frame(parent, bg=base_color, cursor="hand2")
            row.pack(fill="x", padx=S(6), pady=S(1))
            label = tk.Label(row, text=name, bg=base_color,
                             fg=ACCENT if active else INK, font=self.f_mono_sm, anchor="w")
            label.pack(fill="x", padx=S(8), pady=S(5))

            def pick(_event=None, model_name=name, api=is_api) -> None:
                self._choose_model(model_name, api)
                self._close_model_menu()

            def hover(bg: str):
                row.configure(bg=bg)
                label.configure(bg=bg)

            for widget in (row, label):
                widget.bind("<Button-1>", pick)
                widget.bind("<Enter>", lambda _e, c=base_color: hover(HOVER if not active else c))
                widget.bind("<Leave>", lambda _e, c=base_color: hover(c))

        def info_row(text: str, color: str = DIM) -> None:
            tk.Label(body, text=text, bg=CARD, fg=color, font=self.f_tiny,
                     anchor="w", justify="left", wraplength=S(240)).pack(
                fill="x", padx=S(14), pady=S(2))

        caption("本地 · Ollama")
        for name in self.LOCAL_MODELS:
            add_row(body, name, False)

        # API 模型：数量与名称完全由接口 GET /models 的返回决定
        count = len(self._api_models)
        caption(f"API · 接口返回 {count} 个模型" if count else "API · 接口返回")
        if count:
            holder = tk.Frame(body, bg=CARD)
            holder.pack(fill="x", padx=S(6), pady=S(1))
            visible_rows = min(count, 8)
            canvas = tk.Canvas(holder, bg=CARD, highlightthickness=0, bd=0,
                               width=S(250), height=visible_rows * S(30))
            inner = tk.Frame(canvas, bg=CARD)
            window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
            inner.bind("<Configure>",
                       lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.bind("<Configure>",
                        lambda e: canvas.itemconfigure(window_id, width=e.width))
            canvas.pack(side="left", fill="x", expand=True)
            if count > visible_rows:
                bar = tk.Scrollbar(holder, orient="vertical", command=canvas.yview)
                bar.pack(side="right", fill="y")
                canvas.configure(yscrollcommand=bar.set)
            for name in self._api_models:
                add_row(inner, name, True)
        elif self._models_loading:
            info_row("正在从接口获取模型列表…")
        elif self._models_error:
            info_row(f"获取模型失败：{self._models_error}", ERR)
        else:
            info_row("还没有获取到模型：点下面的「刷新」")

        refresh = tk.Label(body, text="↻ 刷新 API 模型列表", bg=CARD, fg=ACCENT,
                           font=self.f_tiny, anchor="w", cursor="hand2")
        refresh.pack(fill="x", padx=S(14), pady=(S(4), S(2)))

        def do_refresh(_event=None) -> None:
            self._close_model_menu()
            self._fetch_api_models()

        refresh.bind("<Button-1>", do_refresh)

        add_api = tk.Label(body, text="＋ 添加 API", bg=CARD, fg=ACCENT,
                           font=self.f_tiny, anchor="w", cursor="hand2")
        add_api.pack(fill="x", padx=S(14), pady=(S(2), S(2)))

        def do_add_api(_event=None) -> None:
            self._close_model_menu()
            self.open_api_dialog()

        add_api.bind("<Button-1>", do_add_api)

        caption("自定义")
        custom = tk.Frame(body, bg=CARD)
        custom.pack(fill="x", padx=S(8), pady=(S(2), S(8)))
        entry = tk.Entry(custom, bg=SOFT, fg=INK, insertbackground=ACCENT, relief="flat",
                         highlightthickness=1, highlightbackground=FIELD_BORDER,
                         highlightcolor=FIELD_BORDER, font=self.f_mono_sm)
        entry.pack(side="left", fill="x", expand=True, ipady=S(4))
        if current:
            entry.insert(0, current)
        tk.Button(custom, text="应用", command=lambda: self._apply_custom_model(entry.get()),
                  bg=ACCENT, fg="#FFFFFF", bd=0, font=self.f_tiny, padx=S(8),
                  activebackground=ACCENT_HOVER, activeforeground="#FFFFFF").pack(
            side="left", padx=(S(6), S(0)))
        entry.bind("<Return>", lambda _e: self._apply_custom_model(entry.get()))

        self._position_model_menu()
        menu.bind("<Escape>", lambda _e: self._close_model_menu())
        self.root.bind_all("<Button-1>", self._close_menu_if_outside, add="+")
        entry.focus_set()
        self._menu_focus_job = self.root.after(120, self._watch_menu_focus)

    def _position_model_menu(self) -> None:
        """按模型选择键当前的位置摆放菜单（窗口移动/缩放、菜单内容变化时也调用）。"""
        menu = self._model_menu
        if menu is None:
            return
        menu.update_idletasks()
        width = max(menu.winfo_reqwidth(), S(250))
        height = menu.winfo_reqheight()
        x = self.model_chip.winfo_rootx() + self.model_chip.winfo_width() - width
        y = self.model_chip.winfo_rooty() - height - S(6)
        if y < 0:                      # 上面的空间不够时才向下弹
            y = self.model_chip.winfo_rooty() + self.model_chip.winfo_height() + S(4)
        menu.geometry(f"{width}x{height}+{max(S(4), x)}+{y}")

    # -- API 模型列表（来自 GET /models）------------------------------------
    def _ensure_api_models(self) -> None:
        if self._api_models or self._models_loading:
            return
        if not agent_app.api_key_present():
            self._models_error = "还没有 API Key：点 MODEL →「＋ 添加 API」填写"
            return
        if not str(agent_app.API_CONFIG.get("base_url") or "").strip():
            self._models_error = "还没有接口地址：点 MODEL →「＋ 添加 API」填写"
            return
        self._models_error = ""
        self._fetch_api_models()

    def _fetch_api_models(self) -> None:
        if self._models_loading:
            return
        self._models_loading = True
        self._models_error = ""

        def worker() -> None:
            try:
                models = agent_app.list_api_models()
                self._model_queue.put({"models": models, "error": ""})
            except Exception as exc:  # 网络/HTTP 错误都展示在菜单里
                self._model_queue.put({"models": [], "error": str(exc)})

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(80, self._drain_model_results)

    def _drain_model_results(self) -> None:
        try:
            payload = self._model_queue.get_nowait()
        except queue.Empty:
            if self._models_loading:
                self.root.after(80, self._drain_model_results)
            return
        self._apply_api_models(payload)

    def _apply_api_models(self, payload: dict[str, Any]) -> None:
        models = [str(name).strip() for name in (payload.get("models") or [])
                  if str(name).strip()]
        self._api_models = models
        self._models_loading = False
        self._models_error = str(payload.get("error") or "")
        if models and not self._model_api.strip():
            self._model_api = models[0]
            if self.use_api:
                self.model_var.set(self._model_api)
            self._save_ui_state()
        if self._model_menu is not None:
            self._close_model_menu()
            self._open_model_menu()

    def _close_menu_if_outside(self, event) -> None:
        menu = self._model_menu
        if menu is None:
            return
        try:
            node = event.widget
            while node is not None:
                if node is menu or node is self.model_chip:
                    return
                node = getattr(node, "master", None)
        except Exception:
            pass
        self._close_model_menu()

    def _close_model_menu(self) -> None:
        menu = self._model_menu
        self._model_menu = None
        if self._menu_pos_job is not None:
            try:
                self.root.after_cancel(self._menu_pos_job)
            except Exception:
                pass
            self._menu_pos_job = None
        if self._menu_focus_job is not None:
            try:
                self.root.after_cancel(self._menu_focus_job)
            except Exception:
                pass
            self._menu_focus_job = None
        try:
            self.model_arrow.configure(text="▾")
        except Exception:
            pass
        if menu is not None:
            try:
                menu.destroy()
            except tk.TclError:
                pass
        try:
            self.root.unbind_all("<Button-1>")
        except tk.TclError:
            pass

    def _paint_model_chip(self, hover: bool = False) -> None:
        try:
            self.model_chip.restyle(fill=HOVER if hover else CARD)
        except Exception:
            pass

    def _choose_model(self, name: str, is_api: bool) -> None:
        name = name.strip()
        if not name:
            return
        # 通道完全由所选模型决定：API 模型 -> API，本地模型 -> Ollama
        self.use_api = bool(is_api)
        self.use_mock = False          # 手动选模型后退出离线演示
        self._paint_mock()
        self.model_var.set(name)
        self._remember_model()

    def _apply_custom_model(self, text: str) -> None:
        self._choose_model(text, self.use_api)
        self._close_model_menu()

    # -- API Key 弹窗 ------------------------------------------------------
    def open_api_dialog(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("添加 API")
        dialog.configure(bg=BG)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()

        body = tk.Frame(dialog, bg=BG, padx=S(18), pady=S(14))
        body.pack(fill="both", expand=True)

        tk.Label(body, text="OpenAI 兼容接口", bg=BG, fg=INK,
                 font=self.f_ui_bold).pack(anchor="w")
        tk.Label(body, text="支持通义千问 / DeepSeek / 本地 vLLM 等任何 OpenAI 兼容接口。\n"
                            "保存后会从接口的 /models 获取可用模型列表；Key 只保存在本机 settings.json。",
                 bg=BG, fg=DIM, font=self.f_tiny).pack(anchor="w", pady=(S(2), S(10)))

        key_var = tk.StringVar(value=agent_app.API_CONFIG.get("api_key", ""))
        base_var = tk.StringVar(value=agent_app.API_CONFIG.get("base_url") or "")

        def make_field(label: str, var: tk.StringVar, show: str = "") -> tk.Entry:
            tk.Label(body, text=label, bg=BG, fg=MUTED,
                     font=self.f_small).pack(anchor="w", pady=(S(6), S(2)))
            holder = tk.Frame(body, bg=CARD, highlightthickness=1,
                              highlightbackground=FIELD_BORDER, highlightcolor=FIELD_BORDER)
            holder.pack(fill="x")
            field = tk.Entry(holder, textvariable=var, bd=0, relief="flat", bg=CARD,
                             fg=INK, insertbackground=ACCENT, font=self.f_mono_sm, show=show)
            field.pack(fill="x", padx=S(8), pady=S(6), ipady=S(1))
            return field

        key_entry = make_field("API Key", key_var, show="•")
        make_field("接口地址（以 /v1 结尾）", base_var)

        show_var = tk.BooleanVar(value=False)

        def toggle_show() -> None:
            key_entry.configure(show="" if show_var.get() else "•")

        tk.Checkbutton(body, text="显示 Key", variable=show_var, command=toggle_show,
                       bg=BG, fg=MUTED, activebackground=BG, activeforeground=INK,
                       selectcolor=CARD, font=self.f_tiny).pack(anchor="w", pady=(S(6), S(0)))

        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x", pady=(S(14), S(0)))

        def save() -> None:
            key = key_var.get().strip()
            base = base_var.get().strip()
            if not key or not base:
                from tkinter import messagebox

                messagebox.showwarning(
                    "缺少信息",
                    "请填写 API Key 和接口地址（OpenAI 兼容，通常以 /v1 结尾）。",
                    parent=dialog)
                return
            agent_app.save_settings(key, base)
            dialog.destroy()
            self._api_models = []
            self._models_error = ""
            self._models_loading = False
            self._fetch_api_models()
            self._notice("已保存 API 配置，正在获取可用模型列表…再点 MODEL 选择接口返回的模型。")

        tk.Button(buttons, text="保存", command=save, bg=ACCENT, fg="#FFFFFF", bd=0,
                  font=self.f_ui_bold, padx=S(18), pady=S(6),
                  activebackground=ACCENT_HOVER, activeforeground="#FFFFFF").pack(side="right")
        tk.Button(buttons, text="取消", command=dialog.destroy, bg=CARD, fg=MUTED, bd=0,
                  font=self.f_small, padx=S(14), pady=S(6)).pack(side="right", padx=(S(0), S(8)))

        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + S(90)
        dialog.geometry(f"+{x}+{y}")
        key_entry.focus_set()

    def _notice(self, text: str) -> None:
        """在对话里插一条系统提示（同时写进会话数据，切走再切回还在）。"""
        item = {"kind": "system", "text": text}
        self.sessions[self.current].items.append(item)
        self._render_item(item)

    def _paint_mock(self) -> None:
        if self.use_mock:
            self.mock_btn.set_style(fill="#E4E9FF", fg=ACCENT, text="离线演示 · 开",
                                    hover="#D8DFFF", outline=ACCENT_LINE)
        else:
            self.mock_btn.set_style(fill=CARD, fg=MUTED, text="离线演示",
                                    hover=HOVER, outline=BORDER)

    # -- 左侧会话列表 ------------------------------------------------------
    def _load_brand_logo(self):
        """侧栏左上角的新图标：按当前 DPI 选预渲染好的 PNG（避免 Tk 缩放发糊）。"""
        target = S(30)
        base = agent_app.PROJECT_DIR
        candidates = []
        for size in (30, 38, 45, 53, 60):
            path = os.path.join(base, f"logo_{size}.png")
            if os.path.exists(path):
                candidates.append((abs(size - target), path))
        try:
            if candidates:
                candidates.sort(key=lambda item: item[0])
                image = tk.PhotoImage(master=self.root, file=candidates[0][1])
                self._brand_logo = image
                return image
            png = os.path.join(base, "icon.png")
            if os.path.exists(png):
                original = tk.PhotoImage(master=self.root, file=png)
                factor = max(1, int(round(original.width() / max(1, target))))
                image = original.subsample(factor) if factor > 1 else original
                self._brand_logo_original = original
                self._brand_logo = image
                return image
        except Exception:
            pass
        return None

    def toggle_sidebar(self) -> None:
        self.sidebar_visible = not self.sidebar_visible
        self.tooltip.hide()
        self._animate_sidebar()

    def _animate_sidebar(self) -> None:
        """0.2 秒展开/收起会话侧栏，中间会话区随之被挤开/恢复。"""
        if self._sidebar_anim_job is not None:
            try:
                self.root.after_cancel(self._sidebar_anim_job)
            except Exception:
                pass
            self._sidebar_anim_job = None
        target_open = self.sidebar_visible
        try:
            self.sidebar.grid()
            self.sidebar.configure(width=max(1, int(round(self._sidebar_anim_width))))
            self.sidebar.grid_configure(padx=(max(0, int(round(self._sidebar_anim_pad))), 0))
        except Exception:
            pass
        start_w = float(self._sidebar_anim_width)
        start_pad = float(self._sidebar_anim_pad)
        start_time = time.time()
        duration = 0.2

        def open_target():
            try:
                width = max(S(160), int(round(self.root.winfo_width() / 5.0)))
            except Exception:
                width = self.sidebar_w
            return float(width), float(S(16))

        frame = [0]

        def tick() -> None:
            self._sidebar_anim_job = None
            elapsed = time.time() - start_time
            t = max(0.0, min(1.0, elapsed / duration))
            eased = 1 - (1 - t) ** 3
            if target_open:
                goal_w, goal_pad = open_target()
                w = start_w + (goal_w - start_w) * eased
                pad = start_pad + (goal_pad - start_pad) * eased
            else:
                w = start_w * (1 - eased)
                pad = start_pad * (1 - eased)
            self._sidebar_anim_width = w
            self._sidebar_anim_pad = pad
            try:
                self.sidebar.configure(width=max(1, int(round(w))))
                self.sidebar.grid_configure(padx=(max(0, int(round(pad))), 0))
                self._flush_layout_frame()
            except Exception:
                pass
            if t >= 1.0:
                try:
                    if target_open:
                        goal_w, goal_pad = open_target()
                        self.sidebar_w = int(round(goal_w))
                        self._sidebar_anim_width = goal_w
                        self._sidebar_anim_pad = goal_pad
                        self.sidebar.configure(width=self.sidebar_w)
                        self.sidebar.grid_configure(padx=(int(round(goal_pad)), 0))
                        self.new_chat_btn.set_width(max(S(80), self.sidebar_w - S(16)))
                    else:
                        self._sidebar_anim_width = 0.0
                        self._sidebar_anim_pad = 0.0
                        self.sidebar.grid_remove()
                except Exception:
                    pass
                self._refresh_after_layout_animation()
                return
            frame[0] += 1
            delay = start_time + frame[0] * 0.008 - time.time()
            self._sidebar_anim_job = self.root.after(max(1, int(round(delay * 1000))), tick)

        tick()

    def _build_sidebar(self) -> None:
        side = tk.Frame(self.root, bg=BG, width=self.sidebar_w)
        side.grid(row=1, column=0, rowspan=2, sticky="nsew",
                  padx=(S(16), S(0)), pady=(S(0), S(12)))
        side.grid_propagate(False)
        side.pack_propagate(False)        # 子控件用 pack：不关掉的话宽度会被 ScrollPane 撑大
        self.root.grid_rowconfigure(2, weight=1)
        self.sidebar = side

        # 左上角：专门留给名称和图标
        brand = tk.Frame(side, bg=BG)
        brand.pack(fill="x", padx=(S(8), S(8)), pady=(S(20), S(14)))
        logo = self._load_brand_logo()
        if logo is not None:
            tk.Label(brand, bg=BG, image=logo).pack(side="left", padx=(S(4), S(10)))
        else:
            tk.Label(brand, text="◈", bg=BG, fg=ACCENT,
                     font=self.f_mark).pack(side="left", padx=(S(4), S(8)))
        titles = tk.Frame(brand, bg=BG)
        titles.pack(side="left", anchor="w")
        tk.Label(titles, text="校园生活助手", bg=BG, fg=INK,
                 font=self.f_brand).pack(anchor="w")
        tk.Label(titles, text="Function-Calling Agent", bg=BG, fg=DIM,
                 font=self.f_mono_sm).pack(anchor="w", pady=(S(1), S(0)))

        self.new_chat_btn = PillButton(
            side, "＋  新对话", self.new_session, fill=CARD, fg=INK, hover=HOVER,
            outline=BORDER, radius=S(12), padx=S(12), pady=S(9), font=self.f_small,
            width=self.sidebar_w - S(16),
        )
        self.new_chat_btn.pack(padx=(S(8), S(8)), pady=(S(4), S(12)))

        tk.Label(side, text="最近会话", bg=BG, fg=DIM, font=self.f_small).pack(
            anchor="w", padx=(S(20), S(0)), pady=(S(0), S(4)))

        self.session_list = ScrollPane(side, bg=BG)
        self.session_list.pack(fill="both", expand=True)

    def _refresh_sessions(self) -> None:
        for widget in self.session_list.inner.winfo_children():
            widget.destroy()
        self._session_rows = []
        for index, session in self._ordered_sessions():
            row = _SessionRow(self.session_list.inner, self, index, session)
            row.pack(fill="x", padx=S(8), pady=(S(3), S(0)))
            self._session_rows.append(row)

    def _ordered_sessions(self) -> list[tuple[int, Session]]:
        """置顶的在前，其余按原顺序；归档的不显示。"""
        visible = [(index, session) for index, session in enumerate(self.sessions)
                   if not getattr(session, "archived", False)]
        pinned = [item for item in visible if getattr(item[1], "pinned", False)]
        others = [item for item in visible if not getattr(item[1], "pinned", False)]
        return pinned + others

    def _on_root_configure(self, event) -> None:
        """窗口移动/缩放时：模型菜单跟随窗口；侧栏宽度保持为窗口宽度的 1/5。"""
        if event.widget is not self.root:
            return
        try:
            self.tooltip.hide()
        except Exception:
            pass
        if self._model_menu is not None:
            self._position_model_menu()
            if self._menu_pos_job is None:
                self._menu_pos_job = self.root.after_idle(self._sync_menu_position)
        if event.width < S(400):
            return
        if self.trace_open and self._trace_anim_job is None:
            try:
                trace_width = self._trace_target_width()
                if abs(trace_width - self._trace_anim_width) >= 2:
                    self._trace_anim_width = float(trace_width)
                    self._set_trace_columns(trace_width, True)
            except Exception:
                pass
        target = max(S(160), int(round(event.width / 5.0)))
        if self._sidebar_anim_job is not None:
            self.sidebar_w = target
            return
        if abs(target - self.sidebar_w) < 2:
            return
        self.sidebar_w = target
        try:
            self.sidebar.configure(width=target)
            self.new_chat_btn.set_width(max(S(80), target - S(16)))
        except Exception:
            pass

    def _on_root_unmap(self, event) -> None:
        """主窗口最小化/隐藏时，别让悬浮的模型菜单/提示留在屏幕上。"""
        if event.widget is self.root:
            self._close_model_menu()
            try:
                self.tooltip.hide()
            except Exception:
                pass

    def _sync_menu_position(self) -> None:
        self._menu_pos_job = None
        if self._model_menu is not None:
            self._position_model_menu()

    def _app_is_foreground(self) -> bool:
        """当前前台窗口是否属于本程序（用于判断是否要关掉悬浮的模型菜单）。"""
        if sys.platform != "win32":
            return True
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetForegroundWindow.argtypes = []
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return int(pid.value) == os.getpid()
        except Exception:
            return True

    def _watch_menu_focus(self) -> None:
        """定时检查前台窗口：切到别的软件时关掉模型菜单，避免它一直浮在别的窗口之上。"""
        self._menu_focus_job = None
        if self._model_menu is None:
            return
        if not self._app_is_foreground():
            self._close_model_menu()
            return
        self._menu_focus_job = self.root.after(150, self._watch_menu_focus)

    def _refresh_relative_times(self) -> None:
        self._time_job = None
        for row in getattr(self, "_session_rows", []):
            try:
                if row.winfo_exists():
                    row.refresh_time()
            except Exception:
                pass
        self._time_job = self.root.after(60000, self._refresh_relative_times)

    def select_session(self, index: int) -> None:
        if self.busy or not (0 <= index < len(self.sessions)) or index == self.current:
            return
        self.current = index
        self._refresh_sessions()
        self._render_session()
        self._schedule_save()

    def toggle_pin_session(self, index: int) -> None:
        if not (0 <= index < len(self.sessions)):
            return
        session = self.sessions[index]
        session.pinned = not getattr(session, "pinned", False)
        self._refresh_sessions()
        try:                       # 置顶后回到列表最顶端
            self.session_list.canvas.yview_moveto(0.0)
        except Exception:
            pass
        self._schedule_save()

    def archive_session(self, index: int, confirm: bool = True) -> None:
        if self.busy or not (0 <= index < len(self.sessions)):
            return
        session = self.sessions[index]
        if confirm:
            from tkinter import messagebox

            if not messagebox.askyesno(
                    "归档对话", f"确定归档「{session.title}」？", parent=self.root):
                return
        session.archived = True
        visible = self._ordered_sessions()
        if not visible:
            self.sessions.append(self._make_session())
            self.current = len(self.sessions) - 1
        elif getattr(self.sessions[self.current], "archived", False):
            self.current = visible[0][0]
        self._refresh_sessions()
        self._render_session()
        self._save_now()

    def delete_session(self, index: int, confirm: bool = True) -> None:
        """删除一个会话；删掉当前会话就切到相邻的，删空了自动补一个新会话。"""
        if self.busy or not (0 <= index < len(self.sessions)):
            return
        session = self.sessions[index]
        if confirm:
            from tkinter import messagebox

            if not messagebox.askyesno(
                    "删除对话", f"确定删除「{session.title}」？此操作不可撤销。", parent=self.root):
                return

        self.sessions.pop(index)
        if not self.sessions:
            self.sessions.append(self._make_session())
            self.current = 0
        elif index < self.current:
            self.current -= 1
        elif index == self.current:
            self.current = min(index, len(self.sessions) - 1)

        self._refresh_sessions()
        self._render_session()
        self._save_now()          # 删除是不可撤销操作，立刻落盘

    # -- 会话持久化 --------------------------------------------------------
    def _session_payload(self) -> dict:
        sessions = []
        for session in self.sessions[:30]:          # 只留最近 30 个，避免文件无限长
            sessions.append({
                "title": session.title,
                "title_generated": bool(getattr(session, "title_generated", False)),
                "title_attempted": bool(getattr(session, "title_attempted", False)),
                "stamp": session.stamp,
                "timestamp": float(getattr(session, "timestamp", time.time())),
                "pinned": bool(getattr(session, "pinned", False)),
                "archived": bool(getattr(session, "archived", False)),
                "items": [{"kind": str(item.get("kind", "system")),
                           "text": str(item.get("text", ""))} for item in session.items[-200:]],
                "trace": [{"name": str(rec.get("name", "")),
                           "args": str(rec.get("args", "")),
                           "result": str(rec.get("result", "")),
                           "failed": bool(rec.get("failed")),
                           "collapsed": bool(rec.get("collapsed"))}
                          for rec in session.trace[-200:]],
                # history 是下一轮真正发送给模型的上下文，不等同于 items。
                "history": _trim_history(_clone_history(session.history)),
            })
        return {"version": agent_app.SESSIONS_VERSION, "current": self.current,
                "sessions": sessions}

    def _restore_sessions(self) -> bool:
        data = agent_app.load_sessions()
        if not data:
            return False
        sessions: list[Session] = []
        for raw in data.get("sessions") or []:
            if not isinstance(raw, dict):
                continue
            session = Session(str(raw.get("title") or "新对话"))
            # 旧版本没有这两个字段：视为"已经有标题"，不要重命名老会话
            session.title_generated = bool(raw.get("title_generated", True))
            session.title_attempted = bool(raw.get("title_attempted", True))
            session.stamp = str(raw.get("stamp") or session.stamp)
            session.pinned = bool(raw.get("pinned", False))
            session.archived = bool(raw.get("archived", False))
            try:
                raw_ts = raw.get("timestamp")
                session.timestamp = (float(raw_ts) if raw_ts is not None
                                     else _timestamp_from_stamp(session.stamp))
            except (TypeError, ValueError):
                session.timestamp = _timestamp_from_stamp(session.stamp)
            for item in raw.get("items") or []:
                if not isinstance(item, dict):
                    continue
                kind = item.get("kind")
                if kind not in ("user", "assistant", "system", "error"):
                    continue
                session.items.append({"kind": kind, "text": str(item.get("text") or "")})
            for rec in raw.get("trace") or []:
                if not isinstance(rec, dict):
                    continue
                session.trace.append({
                    "name": str(rec.get("name") or "?"),
                    "args": str(rec.get("args") or ""),
                    "result": str(rec.get("result") or ""),
                    "failed": bool(rec.get("failed")),
                    "collapsed": bool(rec.get("collapsed")),
                })

            # 旧版本把会话名硬截成 14 字并带省略号；能从第一条用户消息还原出完整名称
            if session.title.endswith("…"):
                for item in session.items:
                    if item.get("kind") != "user":
                        continue
                    text = str(item.get("text") or "")
                    for marker in ("\n\n附件：", "\n\n图片："):
                        if marker in text:
                            text = text.split(marker, 1)[0]
                    full = " ".join(text.split())
                    if full and not full.startswith(("附件：", "图片：")):
                        session.title = full
                    break

            # 新版本直接恢复模型历史；旧版本没有 history 时，尽量从已保存的
            # 用户/助手文本迁移。旧记录不含工具调用原始结构，因此只能恢复文本上下文。
            session.history = _trim_history(_clone_history(raw.get("history")))
            if not session.history:
                legacy_messages = []
                for item in session.items:
                    kind = item.get("kind")
                    text = str(item.get("text") or "")
                    if kind in ("user", "assistant") and text and text != GREETING:
                        legacy_messages.append({"role": kind, "content": text})
                if legacy_messages:
                    session.history = [{"role": "system", "content": ""}, *legacy_messages]

            if not session.items:
                session.items.append({"kind": "system",
                                      "text": "支持查询校园活动与已有日程，并自动计算时间冲突"})
            sessions.append(session)

        if not sessions:
            return False
        self.sessions = sessions
        try:
            index = int(data.get("current", 0))
        except (TypeError, ValueError):
            index = 0
        self.current = max(0, min(index, len(sessions) - 1))
        return True

    def _schedule_save(self) -> None:
        """防抖：流式输出时会调用很多次，攒 600ms 再写盘。"""
        if self._save_job is not None:
            try:
                self.root.after_cancel(self._save_job)
            except Exception:
                pass
        self._save_job = self.root.after(600, self._save_now)

    def _save_now(self) -> None:
        self._save_job = None
        agent_app.save_sessions(self._session_payload())

    def new_session(self) -> None:
        if self.busy:
            return
        self.sessions.insert(0, self._make_session())
        self.current = 0
        self._refresh_sessions()
        self._render_session()
        self._schedule_save()

    def _make_session(self) -> Session:
        session = Session()
        session.items.append({"kind": "system", "text": "支持查询校园活动与已有日程，并自动计算时间冲突"})
        session.items.append({"kind": "assistant", "text": GREETING})
        return session

    # -- 主区域 ------------------------------------------------------------
    def _build_main(self) -> None:
        content = tk.Frame(self.root, bg=BG)
        content.grid(row=2, column=1, sticky="nsew", padx=(S(12), 0), pady=(S(0), 0))
        content.grid_rowconfigure(0, weight=1)
        content.grid_columnconfigure(0, weight=1)

        body = tk.Frame(content, bg=BG)
        body.grid(row=0, column=0, sticky="nsew")
        self.body = body
        body.grid_columnconfigure(0, weight=70)
        body.grid_columnconfigure(1, minsize=1)
        body.grid_columnconfigure(2, weight=30, minsize=self.trace_min)
        body.grid_rowconfigure(0, weight=1)

        self.chat_card = RoundedBox(body, radius=S(18), padx=S(8), pady=S(8),
                                     outline="", mode="stretch", flush=True,
                                     round_corners="tl")
        self.chat_card.grid(row=0, column=0, sticky="nsew")
        self._panel_head(self.chat_card.inner, "CHAT", "对话")
        tk.Frame(self.chat_card.inner, bg=SEPARATOR, height=1).pack(
            side="top", fill="x", padx=S(6), pady=(S(0), S(2)))
        self.feed = ScrollPane(self.chat_card.inner, bg=CARD, on_resize=self._on_feed_resize)
        self.feed.pack(fill="both", expand=True)

        self.trace_sep = tk.Frame(body, bg=SEPARATOR, width=1)
        self.trace_sep.grid(row=0, column=1, sticky="ns")
        self.trace_card = RoundedBox(body, radius=S(18), padx=S(8), pady=S(8),
                                     outline="", mode="stretch", flush=True, round_corners="")
        self.trace_card.grid(row=0, column=2, sticky="nsew")
        self._chat_req_width = max(1, self.chat_card.winfo_reqwidth())
        self._trace_req_width = max(1, self.trace_card.winfo_reqwidth())
        head = self._panel_head(self.trace_card.inner, "TRACE", "工具轨迹")

        self.trace_count = tk.Label(head, text="0 条", bg=CARD, fg=DIM, font=self.f_mono_sm)
        self.trace_count.pack(side="right", padx=(S(6), S(4)))
        self.fold_btn = tk.Label(head, text="全部折叠", bg=CARD, fg=MUTED,
                                 font=self.f_tiny, cursor="hand2")
        self.fold_btn.pack(side="right", padx=(S(0), S(4)))
        self.fold_btn.bind("<Button-1>", lambda _e: self._toggle_all_cards())
        self.fold_btn.bind("<Enter>", lambda _e: self.fold_btn.configure(fg=ACCENT))
        self.fold_btn.bind("<Leave>", lambda _e: self.fold_btn.configure(fg=MUTED))

        self.trace = ScrollPane(self.trace_card.inner, bg=CARD)
        self.trace.pack(fill="both", expand=True)

        self.trace_open = True
        self._build_composer(self.chat_card.inner)

    def _on_destroy(self, event) -> None:
        """关窗口时取消挂着的 after 任务，避免销毁后还回调。"""
        if event.widget is not self.root:
            return
        try:
            self._save_now()
        except Exception:
            pass
        self._end_smooth_timer()
        try:
            self.tooltip.destroy()
        except Exception:
            pass
        for job in (self._poll_job, self._typing_job, self._dots_job, self._drop_job,
                    self._time_job, self._menu_pos_job, self._menu_focus_job,
                    self._sidebar_anim_job, self._input_height_job,
                    self._trace_anim_job, self._window_anim_job):
            if job:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self._poll_job = self._typing_job = self._dots_job = self._drop_job = None
        self._time_job = None
        self._menu_pos_job = None
        self._menu_focus_job = None

    def _set_trace_count(self, count: int) -> None:
        self.trace_count.configure(text=f"{count} 条")

    def _trace_target_width(self) -> int:
        """按原来的布局比例算出轨迹栏完全展开时的宽度。"""
        try:
            body_w = self.body.winfo_width()
            if body_w < 10:
                return max(self.trace_min, 1)
            base0 = max(1, int(getattr(self, "_chat_req_width", 1)))
            base2 = max(int(getattr(self, "_trace_req_width", 1)), self.trace_min)
            extra = body_w - 1 - base0 - base2
            width = base2 + extra * 0.30
            return max(self.trace_min, int(round(width)))
        except Exception:
            return max(self.trace_min, 1)

    def _set_trace_columns(self, width: float, visible: bool) -> None:
        try:
            if visible:
                if not self.trace_card.grid_info():
                    self.trace_sep.grid()
                    self.trace_card.grid()
                    self.body.grid_columnconfigure(0, weight=1)
                    self.body.grid_columnconfigure(1, minsize=1)
                    self.body.grid_columnconfigure(2, weight=0)
                w = max(1, int(round(width)))
                self.trace_card.configure(width=w)
                self.body.grid_columnconfigure(2, minsize=w)
            else:
                self.trace_sep.grid_remove()
                self.trace_card.grid_remove()
                self.body.grid_columnconfigure(0, weight=70)
                self.body.grid_columnconfigure(1, minsize=0)
                self.body.grid_columnconfigure(2, weight=0, minsize=0)
        except Exception:
            pass

    def _animate_trace(self, start_width: float) -> None:
        """轨迹栏展开 / 收起动画：0.2 秒内改变宽度，把对话区挤开或恢复。"""
        if self._trace_anim_job is not None:
            try:
                self.root.after_cancel(self._trace_anim_job)
            except Exception:
                pass
            self._trace_anim_job = None
        target_open = self.trace_open
        start_w = max(0.0, float(start_width))
        start_time = time.time()
        duration = 0.2
        self._set_trace_columns(max(1, start_w), True)

        frame = [0]

        def tick() -> None:
            self._trace_anim_job = None
            elapsed = time.time() - start_time
            t = max(0.0, min(1.0, elapsed / duration))
            eased = 1 - (1 - t) ** 3
            if target_open:
                goal = float(self._trace_target_width())
                current = start_w + (goal - start_w) * eased
            else:
                current = start_w * (1 - eased)
            self._trace_anim_width = current
            if t >= 1.0:
                if target_open:
                    goal = float(self._trace_target_width())
                    self._trace_anim_width = goal
                    self._set_trace_columns(goal, True)
                else:
                    self._trace_anim_width = 0.0
                    self._set_trace_columns(0, False)
                self._refresh_after_layout_animation()
                return
            self._set_trace_columns(current, True)
            self._flush_layout_frame()
            frame[0] += 1
            delay = start_time + frame[0] * 0.008 - time.time()
            self._trace_anim_job = self.root.after(max(1, int(round(delay * 1000))), tick)

        tick()

    def toggle_trace(self, animate: bool = True) -> None:
        """轨迹栏收起 / 展开（带 0.2 秒宽度动画）；收起时完全隐藏。"""
        self.trace_open = not self.trace_open
        self.tooltip.hide()
        if not animate:
            if self._trace_anim_job is not None:
                try:
                    self.root.after_cancel(self._trace_anim_job)
                except Exception:
                    pass
                self._trace_anim_job = None
            if self.trace_open:
                goal = float(self._trace_target_width())
                self._trace_anim_width = goal
                self._set_trace_columns(goal, True)
            else:
                self._trace_anim_width = 0.0
                self._set_trace_columns(0, False)
            return
        try:
            current = float(self.trace_card.winfo_width()) if self.trace_card.grid_info() else 0.0
        except Exception:
            current = self._trace_anim_width
        self._animate_trace(current)

    def _panel_head(self, master: tk.Misc, code: str, name: str) -> tk.Frame:
        head = tk.Frame(master, bg=CARD, height=S(38))
        head.pack(side="top", fill="x", padx=S(6))
        head.pack_propagate(False)
        tk.Label(head, text=code, bg=CARD, fg=DIM, font=self.f_mono_sm).pack(side="left", padx=(S(8), S(8)))
        tk.Label(head, text=name, bg=CARD, fg=MUTED, font=self.f_small).pack(side="left")
        return head

    def _build_composer(self, parent: tk.Misc) -> None:
        foot = tk.Frame(parent, bg=CARD)
        self.foot = foot
        foot.place(relx=0.0, rely=1.0, anchor="sw", relwidth=1.0)
        try:
            foot.lift()
        except Exception:
            pass
        foot.bind("<Configure>", self._on_composer_configure, add="+")

        self._input_lines = 2
        self._input_content_lines = 2
        self._input_width = 0
        self._input_height_job = None
        self.input_card = RoundedBox(foot, radius=S(24), padx=S(14), pady=S(10),
                                     fill=CARD, outline=FIELD_BORDER, mode="fill", glow=S(6))
        self.input_card.pack(side="top", fill="x", padx=S(18), pady=(S(6), S(10)))

        self.attach_bar = tk.Frame(self.input_card.inner, bg=CARD)

        row = tk.Frame(self.input_card.inner, bg=CARD)
        row.pack(fill="x")
        self.composer_row = row
        self.input = tk.Text(row, height=2, wrap="word", bg=CARD, fg=INK, bd=0,
                             padx=S(2), pady=S(2), font=self.f_ui, insertbackground=ACCENT,
                             highlightthickness=0)
        self.input.pack(side="left", fill="both", expand=True)
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<FocusIn>", self._focus_in)
        self.input.bind("<FocusOut>", self._focus_out)
        self.input.bind("<KeyRelease>", self._sync_placeholder)
        self.input.bind("<KeyPress>", self._on_key_press)
        self.input.bind("<<Modified>>", self._on_input_modified)
        self.input.bind("<Configure>", self._on_input_configure, add="+")
        self.input.bind("<MouseWheel>", self._on_input_wheel)
        self.input.bind("<Double-Button-1>", self._on_input_double_click)
        self.input.bind("<Triple-Button-1>", self._on_input_double_click)
        # 粘贴不产生 KeyRelease，发送键状态要单独刷新
        self.input.bind("<<Paste>>", lambda _e: self.root.after(1, self._sync_placeholder))
        self.input.tag_configure("placeholder", foreground=DIM)

        # 底部工具行（与输入文字分行，互不挤占）
        tools = tk.Frame(self.input_card.inner, bg=CARD)
        tools.pack(fill="x", pady=(S(6), S(0)))
        self.tools_row = tools

        self.attach_btn = PillButton(
            tools, "", self.pick_files, fill="#EEF0F6", fg=MUTED, hover="#DEE3EC",
            outline="", radius=S(17), width=S(34), height=S(34), plus=True,
        )
        self.attach_btn.pack(side="left", padx=(S(2), S(0)), anchor="s")
        self._attach_tooltip(self.attach_btn, lambda: "添加附件", placement="above")

        self.send_btn = PillButton(
            tools, "", self.send, fill=ACCENT, fg="#FFFFFF", hover=ACCENT_HOVER, arrow=True,
            radius=S(18), width=S(36), height=S(36), font=_ui(self.root, 13, "bold"),
        )
        # 先打包发送键（最右），右端留白，避免靠近卡片边缘被裁
        self.send_btn.pack(side="right", padx=(S(8), S(8)), anchor="s")
        self._attach_tooltip(self.send_btn, lambda: "发送消息", placement="above")

        # 模型选择按钮：放在发送按钮左侧（圆角、无描边，未悬停时与输入区同色）
        self.model_chip = RoundedBox(tools, radius=S(18), fill=CARD, outline="",
                                     padx=S(10), pady=S(4), mode="fit")
        self.model_chip.pack(side="right", padx=(S(2), S(10)), anchor="s")
        model_caption = tk.Label(self.model_chip.inner, text="MODEL", bg=CARD, fg=DIM,
                                 font=self.f_mono_sm)
        model_caption.pack(side="left", padx=(S(2), S(6)))
        self.model_label = tk.Label(self.model_chip.inner, textvariable=self.model_display_var,
                                    bg=CARD, fg=INK, font=self.f_mono)
        self.model_label.pack(side="left")
        self.model_arrow = tk.Label(self.model_chip.inner, text="▾", bg=CARD, fg=MUTED,
                                    font=self.f_tiny, width=1)
        self.model_arrow.pack(side="left", padx=(S(6), S(0)))
        for widget in (self.model_chip, self.model_chip.inner, model_caption,
                       self.model_label, self.model_arrow):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda _e: self._toggle_model_menu())
        self._bind_hover(self.model_chip,
                         lambda: self._paint_model_chip(True),
                         lambda: self._paint_model_chip(False))

        # 占位提示作为 Text 自己的文字（带 tag），不再往 Text 里塞子控件：
        # 子控件会挡住点击、并在每次按键 place/place_forget 时打乱插入点。
        self._show_placeholder()

        hint = tk.Frame(foot, bg=CARD)
        hint.pack(side="top", fill="x", pady=(S(6), S(0)))
        tk.Label(hint, text="工具结果由模型自己读取 · 界面只负责展示轨迹",
                 bg=CARD, fg=DIM, font=self.f_small).pack(side="left", padx=(S(2), S(0)))

        clear_link = tk.Label(hint, text="清空当前对话", bg=CARD, fg=MUTED,
                              font=self.f_small, cursor="hand2")
        clear_link.pack(side="right", padx=(S(0), S(2)))
        clear_link.bind("<Button-1>", lambda _e: self.clear())
        clear_link.bind("<Enter>", lambda _e: clear_link.configure(fg=ACCENT))
        clear_link.bind("<Leave>", lambda _e: clear_link.configure(fg=MUTED))

    # -- 渲染 --------------------------------------------------------------
    def _render_session(self) -> None:
        for widget in self.feed.inner.winfo_children():
            widget.destroy()
        for widget in self.trace.inner.winfo_children():
            widget.destroy()
        self._wrap_targets.clear()

        session = self.sessions[self.current]
        for item in session.items:
            self._render_item(item)
        if session.trace:
            self._hint_visible = False
            for index, record in enumerate(session.trace, start=1):
                self._build_tool_card(record, index)
        else:
            self._hint_visible = True
            self._trace_hint = tk.Label(self.trace.inner, text=TRACE_EMPTY, bg=CARD, fg=DIM,
                                        font=self.f_small, justify="center")
            self._trace_hint.pack(pady=S(44))
        self._set_trace_count(len(session.trace))
        self._scroll_end()

    def _render_item(self, item: dict[str, Any]) -> None:
        kind = item["kind"]
        if kind == "user":
            self._render_user(item)
        elif kind == "assistant":
            item["_label"] = self._render_assistant(item)
        elif kind == "system":
            self._render_system(item["text"])
        else:
            self._render_error(item["text"])

    def _track(self, label: tk.Label, factor: float) -> tk.Label:
        self._wrap_targets.append((label, factor))
        label.configure(wraplength=max(200, int(self._feed_width * factor)))
        return label

    def _is_animating_layout(self) -> bool:
        for name in ("_sidebar_anim_job", "_trace_anim_job", "_window_anim_job"):
            if getattr(self, name, None) is not None:
                return True
        return False

    def _refresh_after_layout_animation(self) -> None:
        try:
            self.root.after_idle(self._refresh_after_layout_animation_now)
        except Exception:
            pass

    def _refresh_after_layout_animation_now(self) -> None:
        for row in list(getattr(self, "_session_rows", [])):
            try:
                row.refresh_layout()
            except Exception:
                pass
        try:
            self._ensure_feed_bottom()
            self.feed._sync_scroll()
        except Exception:
            pass
        try:
            self._on_feed_resize(self.feed.canvas.winfo_width())
        except Exception:
            pass

    def _on_feed_resize(self, width: int) -> None:
        self._feed_width = width
        if self._is_animating_layout():
            return
        for label, factor in self._wrap_targets:
            if label.winfo_exists():
                wrap = max(200, int(width * factor))
                if int(str(label.cget("wraplength"))) != wrap:
                    label.configure(wraplength=wrap)

    def _composer_overlay_height(self) -> int:
        try:
            height = self.foot.winfo_height()
        except Exception:
            height = 0
        return max(S(96), int(height)) + S(4)

    def _ensure_feed_bottom(self) -> None:
        if not hasattr(self, "feed"):
            return
        spacer = getattr(self, "_feed_bottom", None)
        try:
            alive = spacer is not None and bool(spacer.winfo_exists())
        except Exception:
            alive = False
        if not alive:
            spacer = tk.Frame(self.feed.inner, bg=CARD)
            self._feed_bottom = spacer
        try:
            spacer.pack_forget()
        except Exception:
            pass
        try:
            spacer.configure(height=self._composer_overlay_height())
            spacer.pack(fill="x")
        except Exception:
            pass

    def _on_composer_configure(self, _event=None) -> None:
        # 只有输入框高度变化才需要更新底部留白；宽度变化（侧栏/轨迹/窗口动画）直接忽略
        try:
            height = int(_event.height) if _event is not None else self.foot.winfo_height()
        except Exception:
            height = 0
        if height == getattr(self, "_composer_last_height", None):
            return
        self._composer_last_height = height
        if self._is_animating_layout():
            return
        try:
            at_bottom = self.feed.canvas.yview()[1] >= 0.999
        except Exception:
            at_bottom = False
        self._ensure_feed_bottom()
        try:
            self.feed._sync_scroll()
            if at_bottom:
                self.feed.scroll_to_end()
        except Exception:
            pass

    def _scroll_end(self) -> None:
        self._ensure_feed_bottom()
        self.feed.scroll_to_end()

    def _render_system(self, text: str) -> None:
        label = tk.Label(self.feed.inner, text=text, bg=CARD, fg=DIM, font=self.f_small,
                         justify="center")
        label.pack(pady=(S(14), S(2)), padx=S(20))
        self._track(label, 0.76)

    def _render_user(self, item: dict[str, Any]) -> None:
        row = tk.Frame(self.feed.inner, bg=CARD)
        row.pack(fill="x", padx=S(18), pady=(S(14), S(2)))

        bubble = RoundedBox(row, radius=S(14), fill=ACCENT_SOFT, outline="",
                            padx=S(14), pady=S(10), mode="fit")
        bubble.pack(side="right")

        head = tk.Frame(bubble.inner, bg=ACCENT_SOFT)
        head.pack(fill="x")
        tk.Label(head, text="你", bg=ACCENT_SOFT, fg=ACCENT, font=self.f_small).pack(side="left")
        tk.Label(head, text=time.strftime("%H:%M"), bg=ACCENT_SOFT, fg="#8B93D6",
                 font=self.f_mono_sm).pack(side="left", padx=(S(8), S(0)))

        label = tk.Label(bubble.inner, text=item["text"], bg=ACCENT_SOFT, fg="#1D2439",
                         font=self.f_small, justify="left", anchor="w")
        label.pack(anchor="w", pady=(S(4), S(0)))
        self._track(label, CHAT_WRAP)
        self._attach_copy(row, head, lambda: item["text"], bg=ACCENT_SOFT)
        self._scroll_end()

    def _render_assistant(self, item: dict[str, Any]) -> tk.Label:
        row = tk.Frame(self.feed.inner, bg=CARD)
        row.pack(fill="x", padx=S(18), pady=(S(12), S(2)))
        head = tk.Frame(row, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="◈", bg=CARD, fg=ACCENT, font=self.f_small).pack(side="left")
        tk.Label(head, text="助手", bg=CARD, fg=ACCENT,
                 font=self.f_small).pack(side="left", padx=(S(4), S(0)))
        tk.Label(head, text=time.strftime("%H:%M"), bg=CARD, fg=DIM,
                 font=self.f_mono_sm).pack(side="left", padx=(S(8), S(0)))

        label = tk.Label(row, text=item.get("text", ""), bg=CARD, fg=INK,
                         font=self.f_small, justify="left", anchor="w")
        label.pack(anchor="w", pady=(S(4), S(0)), fill="x")
        self._track(label, BODY_WRAP)
        self._attach_copy(row, head, lambda: item.get("text", ""), bg=CARD)
        self._scroll_end()
        return label

    def _render_error(self, text: str) -> None:
        row = tk.Frame(self.feed.inner, bg=CARD)
        row.pack(fill="x", padx=S(18), pady=(S(12), S(2)))
        tk.Label(row, text="! 错误", bg=CARD, fg=ERR, font=self.f_ui_bold).pack(anchor="w")
        label = tk.Label(row, text=text, bg=CARD, fg="#B42318", font=self.f_ui,
                         justify="left", anchor="w")
        label.pack(anchor="w", pady=(S(4), S(0)), fill="x")
        self._track(label, BODY_WRAP)
        self._scroll_end()

    # -- 悬停复制 ----------------------------------------------------------
    def _attach_copy(self, row: tk.Frame, parent: tk.Frame, get_text: Callable[[], str],
                     bg: str) -> None:
        chip = tk.Label(parent, text="复制", bg=bg, fg=DIM, font=self.f_tiny, cursor="hand2")

        def show() -> None:
            if not chip.winfo_ismapped():
                chip.pack(side="right", padx=(S(6), S(0)))

        def hide() -> None:
            if chip.winfo_ismapped():
                chip.pack_forget()

        def copy(_event=None) -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(get_text() or "")
            chip.configure(text="已复制", fg=OK)
            self.root.after(1200, lambda: chip.winfo_exists()
                            and chip.configure(text="复制", fg=DIM))

        chip.bind("<Button-1>", copy)
        self._bind_hover(row, show, hide)

    def _bind_hover(self, widget: tk.Misc, on_show, on_hide) -> None:
        """整块消息上的悬停：鼠标在子控件间移动会连续触发 Leave/Enter，
        用 90ms 的延迟取消来避免按钮闪烁。"""
        state: dict[str, Any] = {"job": None}

        def enter(_event=None) -> None:
            if state["job"]:
                self.root.after_cancel(state["job"])
                state["job"] = None
            on_show()

        def leave(_event=None) -> None:
            if state["job"]:
                self.root.after_cancel(state["job"])
            state["job"] = self.root.after(90, on_hide)

        for child in self._descendants(widget):
            child.bind("<Enter>", enter, add="+")
            child.bind("<Leave>", leave, add="+")

    @staticmethod
    def _descendants(widget: tk.Misc):
        yield widget
        for child in widget.winfo_children():
            yield from ChatApp._descendants(child)

    # -- 轨迹卡片（可折叠）-------------------------------------------------
    def _build_tool_card(self, record: dict[str, Any], index: int) -> None:
        if self._hint_visible:
            try:
                self._trace_hint.pack_forget()
            except (AttributeError, tk.TclError):
                pass
            self._hint_visible = False

        card = RoundedBox(self.trace.inner, radius=S(12), fill=SOFT, outline=BORDER_SOFT,
                          padx=S(12), pady=S(10), mode="fill")
        card.pack(fill="x", padx=S(10), pady=(S(8), S(0)))
        body = card.inner

        header = tk.Frame(body, bg=SOFT)
        header.pack(fill="x")

        chevron = tk.Label(header, text="▾", bg=SOFT, fg=DIM, font=self.f_tiny)
        chevron.pack(side="left")
        tk.Label(header, text=f"{index:02d}", bg=SOFT, fg=DIM,
                 font=self.f_mono_sm).pack(side="left", padx=(S(4), S(0)))
        tk.Label(header, text=record["name"], bg=SOFT, fg=ACCENT,
                 font=self.f_mono).pack(side="left", padx=(S(8), S(0)))
        summary = tk.Label(header, text="", bg=SOFT, fg=MUTED, font=self.f_tiny)
        dot = tk.Label(header, text="●", bg=SOFT, font=self.f_tiny,
                       fg=ERR if record.get("failed") else (OK if record.get("result") else WARN))
        dot.pack(side="right")

        detail = tk.Frame(body, bg=SOFT)
        args_label = tk.Label(detail, text=record["args"], bg=SOFT, fg=MUTED,
                              font=self.f_mono_sm, justify="left", anchor="w")
        args_label.pack(fill="x")
        # 结果含中英混排，用 WrapText（Text）而不是 Label，避免换行算错
        result_label = WrapText(detail, bg=SOFT,
                                fg=ERR if record.get("failed") else "#344054",
                                font=self.f_small)
        result_label.pack(fill="x", pady=(S(5), S(0)))
        result_label.set_text(record.get("result") or "运行中…")

        def fit(event) -> None:
            # 用卡片宽度而不是 detail 宽度：detail 首次 Configure 时可能还是 1px，
            # 会把 wraplength 钉死在 120，长中文没法回绕。
            width = max(140, event.width - 6)
            if int(str(args_label.cget("wraplength"))) != width:
                args_label.configure(wraplength=width)

        body.bind("<Configure>", fit, add="+")

        def apply() -> None:
            if record.get("collapsed"):
                detail.pack_forget()
                chevron.configure(text="▸")
                summary.configure(text=_clip(record.get("result") or "运行中", 20))
                summary.pack(side="left", padx=(S(8), S(0)))
            else:
                summary.pack_forget()
                chevron.configure(text="▾")
                detail.pack(fill="x", pady=(S(6), S(0)))

        def toggle(_event=None) -> None:
            record["collapsed"] = not record.get("collapsed", False)
            apply()

        for widget in [header, *header.winfo_children()]:
            widget.bind("<Button-1>", toggle)

        record["_ui"] = {"apply": apply, "dot": dot, "result": result_label,
                         "summary": summary, "toggle": toggle}
        record.setdefault("collapsed", False)
        apply()
        self.trace.scroll_to_end()

    def _update_tool_card(self, record: dict[str, Any], result: str) -> None:
        record["result"] = result
        record["failed"] = '"error"' in result
        ui = record.get("_ui")
        if ui:
            ui["dot"].configure(fg=ERR if record["failed"] else OK)
            ui["result"].configure(fg=ERR if record["failed"] else "#344054")
            ui["result"].set_text(result)
            ui["apply"]()

    def _toggle_all_cards(self) -> None:
        session = self.sessions[self.current]
        if not session.trace:
            return
        collapse = any(not record.get("collapsed") for record in session.trace)
        for record in session.trace:
            record["collapsed"] = collapse
            ui = record.get("_ui")
            if ui:
                ui["apply"]()
        self.fold_btn.configure(text="全部展开" if collapse else "全部折叠")

    # -- 流式输出 ----------------------------------------------------------
    # -- 附件 --------------------------------------------------------------
    def pick_files(self) -> None:
        from tkinter import filedialog

        paths = filedialog.askopenfilenames(
            parent=self.root, title="选择要读取的文本文件",
            filetypes=[("文档 / 图片", "*.pdf *.docx *.txt *.md *.csv *.json *.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                       ("图片", "*.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                       ("文本文件", "*.txt *.md *.csv *.json *.log *.py *.yml *.yaml"),
                       ("所有文件", "*.*")],
        )
        for path in paths:
            self.add_attachment(path)

    def _poll_drops(self) -> None:
        """主线程轮询拖放进来的文件（WndProc 回调里只入队，不碰 Tk）。"""
        try:
            while True:
                self._on_files_dropped(self._drop_queue.get_nowait())
        except queue.Empty:
            pass
        self._drop_job = self.root.after(120, self._poll_drops)

    def _on_files_dropped(self, paths: list[str]) -> None:
        """拖进窗口的文件：与「＋ 附件」一样挂到输入框上方。"""
        for path in paths:
            if os.path.isfile(path):
                self.add_attachment(path)

    def add_attachment(self, path: str) -> None:
        """读一个文件挂到输入框上方；读取失败直接在对话里报错。"""
        if len(self.attachments) >= 5:
            self._render_error("一条消息最多附加 5 个文件")
            return
        name = os.path.basename(path)
        ext = os.path.splitext(path)[1].lower()
        if ext in agent_app.IMAGE_EXTS:
            b64, error = agent_app.read_image(path)
            if error:
                self._render_error(f"图片「{name}」读取失败：{error}")
                return
            self.images.append({
                "name": name,
                "b64": b64,
                "bytes": os.path.getsize(path),
                "thumb": self._make_thumb(path),
            })
            self._refresh_attachments()
            return

        content, error = agent_app.read_document(path)
        if error:
            self._render_error(f"附件「{name}」读取失败：{error}")
            return
        self.attachments.append({
            "name": name,
            "content": content,
            "chars": len(content),
            "bytes": len(content.encode("utf-8")),
        })
        self._refresh_attachments()

    def _make_thumb(self, path: str):
        """32px 缩略图，挂在 chip 上；Pillow 不可用就退化成纯文字。"""
        try:
            from PIL import Image, ImageTk

            with Image.open(path) as image:
                image.thumbnail((S(34), S(34)))
                thumb = ImageTk.PhotoImage(image)
            self._thumbs.append(thumb)
            return thumb
        except Exception:
            return None

    def _remove_attachment(self, index: int) -> None:
        if 0 <= index < len(self.attachments):
            self.attachments.pop(index)
            self._refresh_attachments()

    def _remove_image(self, index: int) -> None:
        if 0 <= index < len(self.images):
            self.images.pop(index)
            self._refresh_attachments()

    def _refresh_attachments(self) -> None:
        for widget in self.attach_bar.winfo_children():
            widget.destroy()
        if not self.attachments and not self.images:
            self.attach_bar.pack_forget()
        else:
            self.attach_bar.pack(fill="x", pady=(S(0), S(8)), before=self.composer_row)
            for index, item in enumerate(self.attachments):
                chip = RoundedBox(self.attach_bar, radius=S(9), fill=ACCENT_SOFT,
                                  outline=ACCENT_LINE, padx=S(10), pady=S(4), mode="fit")
                chip.pack(side="left", padx=(S(0), S(6)))
                tk.Label(chip.inner, text=f"{item['name']}  {_fmt_size(item['bytes'])}",
                         bg=ACCENT_SOFT, fg="#33407A", font=self.f_tiny).pack(side="left")
                close = tk.Label(chip.inner, text="×", bg=ACCENT_SOFT, fg=MUTED,
                                 font=self.f_small, cursor="hand2")
                close.pack(side="left", padx=(S(6), S(0)))
                close.bind("<Button-1>", lambda _event, i=index: self._remove_attachment(i))
            for index, item in enumerate(self.images):
                chip = RoundedBox(self.attach_bar, radius=S(9), fill="#FDF2F8",
                                  outline="#FBCFE8", padx=S(8), pady=S(4), mode="fit")
                chip.pack(side="left", padx=(S(0), S(6)))
                if item.get("thumb") is not None:
                    tk.Label(chip.inner, image=item["thumb"], bg="#FDF2F8").pack(
                        side="left", padx=(S(0), S(6)))
                tk.Label(chip.inner, text=f"{item['name']}  {_fmt_size(item['bytes'])}",
                         bg="#FDF2F8", fg="#9D174D", font=self.f_tiny).pack(side="left")
                close = tk.Label(chip.inner, text="×", bg="#FDF2F8", fg=MUTED,
                                 font=self.f_small, cursor="hand2")
                close.pack(side="left", padx=(S(6), S(0)))
                close.bind("<Button-1>", lambda _event, i=index: self._remove_image(i))
        self._sync_placeholder()

    def send(self) -> None:
        if self.busy:
            return
        text = self._input_text().strip()
        if not text and not self.attachments and not self.images:
            return
        if self.use_api and not self.model_var.get().strip():
            self._notice("还没有可用的 API 模型：点 MODEL 选择接口返回的模型，或在「自定义」里填模型名。")
            return
        self.input.delete("1.0", "end")
        self.input.mark_set("insert", "1.0")
        self.input.focus_set()

        attachments = list(self.attachments)
        images = list(self.images)
        display = text
        extras = []
        if attachments:
            extras.append("附件：" + "、".join(item["name"] for item in attachments))
        if images:
            extras.append("图片：" + "、".join(item["name"] for item in images))
        if extras:
            display = (text + "\n\n" if text else "") + "\n".join(extras)
            self.attachments.clear()
            self.images.clear()
            self._refresh_attachments()

        session_index = self.current
        session = self.sessions[session_index]
        history_snapshot = _trim_history(_clone_history(session.history))
        if session.title == "新对话":
            # 会话名称保存完整的第一条消息；普通列表按宽度省略，悬停滚动时用完整名称
            if text:
                raw_title = text
            elif attachments:
                raw_title = attachments[0]["name"]
            elif images:
                raw_title = images[0]["name"]
            else:
                raw_title = "新对话"
            session.title = " ".join(raw_title.split()) or "新对话"
            session.title_generated = False
            session.title_attempted = False
            self._refresh_sessions()

        item = {"kind": "user", "text": display}
        session.timestamp = time.time()
        session.items.append(item)
        self._render_user(item)
        self._schedule_save()

        self.busy = True
        self.started_at = time.time()
        self._set_send_enabled(False)
        self._set_status("● 思考中", WARN)
        self._stream_item = None
        self._stream_pending = ""
        self._finish_requested = False
        self._stream_session_index = session_index

        self._remember_model()
        model = self.model_var.get().strip() or agent_app.DEFAULT_MODEL
        if images and not self.use_mock and not agent_app.looks_multimodal(model):
            hint = (
                f"当前模型 {model} 可能不认识图片。识别图片需要视觉模型，"
                "例如 ollama pull qwen2.5vl:7b 后把模型名改成 qwen2.5vl:7b。"
            )
            item_hint = {"kind": "system", "text": hint}
            session.items.append(item_hint)
            self._render_item(item_hint)
        use_mock = bool(self.use_mock)
        use_api = bool(self.use_api)
        threading.Thread(target=self._worker,
                         args=(text, model, use_mock, attachments, images,
                               [item["b64"] for item in images], use_api,
                               history_snapshot, session_index),
                         daemon=True).start()
        self._poll_job = self.root.after(50, self._poll)

    def _worker(self, text: str, model: str, use_mock: bool,
                attachments: list[dict[str, Any]] | None = None,
                images: list[dict[str, Any]] | None = None,
                image_data: list[str] | None = None,
                use_api: bool = False,
                history: list[dict[str, Any]] | None = None,
                session_index: int | None = None) -> None:
        agent = None
        try:
            if use_mock:
                backend = agent_app.MockBackend()
            elif use_api:
                backend = agent_app.make_api_backend()
            else:
                backend = None
            agent = agent_app.Agent(
                model=model,
                backend=backend,
                max_turns=self.max_turns,
            )
            # 每轮仍可创建短生命周期 Agent，但从当前 Session 恢复历史。
            agent.history = _trim_history(_clone_history(history))
            for kind, payload in agent.run_stream(text, attachments, image_data):
                self.events.put(("stream", kind, payload))
            self.events.put(("history", session_index, _clone_history(agent.history)))
            self.events.put(("done", None))
        except Exception as exc:
            if agent is not None:
                self.events.put(("history", session_index, _clone_history(agent.history)))
            self.events.put(("fail", f"{type(exc).__name__}: {exc}"))

    def _poll(self) -> None:
        try:
            while True:
                message = self.events.get_nowait()
                if message[0] == "stream":
                    self._on_stream(message[1], message[2])
                elif message[0] == "history":
                    session_index, history = message[1], message[2]
                    if (isinstance(session_index, int)
                            and 0 <= session_index < len(self.sessions)):
                        self.sessions[session_index].history = _clone_history(history)
                        self._schedule_save()
                elif message[0] == "done":
                    self._finish_stream()
                elif message[0] == "fail":
                    self._fail_stream(message[1])
                elif message[0] == "title":
                    self._title_pending = max(0, self._title_pending - 1)
                    self._apply_generated_title(message[1], message[2], message[3])
                elif message[0] == "title_fail":
                    self._title_pending = max(0, self._title_pending - 1)
        except queue.Empty:
            pass
        if self.busy or self._title_pending > 0:
            self._poll_job = self.root.after(40, self._poll)
        else:
            self._poll_job = None

    def _on_stream(self, kind: str, payload: Any) -> None:
        session = self.sessions[self.current]
        if kind == "turn":
            # 上一轮如果吐过文字（模型边想边说），先把那段定格成一条消息
            if self._stream_item and self._stream_item["text"].strip():
                self._finish_item(self._stream_item)
                self._stream_item = None
            self._set_status(f"● 推理中 · 第 {payload} 轮", WARN)
            if self._stream_item is None:
                self._begin_assistant()
        elif kind == "delta":
            if self._stream_item is None:
                self._begin_assistant()
            self._stop_thinking()
            self._stream_pending += str(payload)
            if self._typing_job is None:
                self._typing_job = self.root.after(TYPE_TICK, self._type_tick)
        elif kind == "tool_call":
            record = {"name": payload.get("name", "?"),
                      "args": _fmt_args(payload.get("args")),
                      "result": "", "failed": False, "collapsed": False}
            session.trace.append(record)
            self._set_trace_count(len(session.trace))
            self._build_tool_card(record, len(session.trace))
            self._schedule_save()
        elif kind == "tool_result":
            if session.trace:
                self._update_tool_card(session.trace[-1], _summarize(payload.get("result", "")))
        elif kind == "error":
            self._stop_thinking()
            item = {"kind": "error", "text": str(payload)}
            session.items.append(item)
            self._render_error(item["text"])

    def _begin_assistant(self) -> None:
        item = {"kind": "assistant", "text": ""}
        self.sessions[self.current].items.append(item)
        item["_label"] = self._render_assistant(item)
        self._stream_item = item
        self._start_thinking()

    def _start_thinking(self) -> None:
        self._stop_thinking()
        self._dots = 1
        self._dots_job = self.root.after(320, self._animate_dots)

    def _animate_dots(self) -> None:
        self._dots_job = None
        item = self._stream_item
        if not item or item["text"] or self._stream_pending:
            return
        self._dots = self._dots % 3 + 1
        item["_label"].configure(text="·" * self._dots, fg=DIM)
        self._dots_job = self.root.after(320, self._animate_dots)

    def _stop_thinking(self) -> None:
        if self._dots_job is not None:
            self.root.after_cancel(self._dots_job)
            self._dots_job = None
        if self._stream_item and not self._stream_item["text"]:
            self._stream_item["_label"].configure(text="", fg=INK)

    def _type_tick(self) -> None:
        self._typing_job = None
        item = self._stream_item
        if item is None:
            return
        if self._stream_pending:
            step = TYPE_CHARS if len(self._stream_pending) < 80 else TYPE_CHARS * 3
            chunk, self._stream_pending = self._stream_pending[:step], self._stream_pending[step:]
            item["text"] += chunk
            item["_label"].configure(text=item["text"] + "▌", fg=INK)
            self._scroll_end()
            self._typing_job = self.root.after(TYPE_TICK, self._type_tick)
        else:
            item["_label"].configure(text=item["text"], fg=INK)
            if self._finish_requested:
                self._complete_stream()

    def _finish_item(self, item: dict[str, Any]) -> None:
        item["_label"].configure(text=item["text"], fg=INK)

    def _finish_stream(self) -> None:
        """模型已经说完，但打字机可能还在吐字——等缓冲区播完再收尾。"""
        self._finish_requested = True
        self._stop_thinking()
        if self._typing_job is None and not self._stream_pending:
            self._complete_stream()

    def _complete_stream(self) -> None:
        if self._typing_job is not None:
            self.root.after_cancel(self._typing_job)
            self._typing_job = None
        self._finish_requested = False
        self._stop_thinking()

        item = self._stream_item
        if item is not None:
            if self._stream_pending:
                item["text"] += self._stream_pending
                self._stream_pending = ""
            self._finish_item(item)
        self._stream_item = None

        self.busy = False
        session_index = self._stream_session_index
        self._stream_session_index = None
        self._set_send_enabled(bool(self._input_text().strip()))
        self._set_status(f"● 就绪 · {time.time() - self.started_at:.1f}s", OK)
        self._scroll_end()
        self._save_now()          # 一条回答结束，立刻落盘
        self._maybe_generate_title(session_index)

    def _maybe_generate_title(self, session_index: int | None) -> None:
        """第一条回答完成后，异步让模型给会话起一个短标题；失败就保留占位标题。"""
        if session_index is None or getattr(self, "use_mock", False):
            return
        if not (0 <= session_index < len(self.sessions)):
            return
        session = self.sessions[session_index]
        if getattr(session, "title_generated", False) or getattr(session, "title_attempted", False):
            return
        if str(session.title) == "新对话":
            return
        user_text = ""
        assistant_text = ""
        for item in session.items:
            kind = item.get("kind")
            text = str(item.get("text") or "").strip()
            if kind == "user" and not user_text:
                user_text = text
            elif kind == "assistant" and not assistant_text and text and text != GREETING:
                assistant_text = text
            if user_text and assistant_text:
                break
        if not user_text or not assistant_text:
            return
        session.title_attempted = True
        expected_title = str(session.title)
        model = self.model_var.get().strip() or agent_app.DEFAULT_MODEL
        use_api = bool(self.use_api)
        self._title_pending += 1
        threading.Thread(
            target=self._title_worker,
            args=(session_index, expected_title, user_text, assistant_text, model, use_api),
            daemon=True,
        ).start()
        if self._poll_job is None:
            self._poll_job = self.root.after(40, self._poll)

    def _title_worker(self, session_index: int, expected_title: str,
                      user_text: str, assistant_text: str,
                      model: str, use_api: bool) -> None:
        title = ""
        try:
            title = agent_app.generate_session_title(
                user_text, assistant_text, model=model, use_api=use_api)
        except Exception:
            title = ""
        if title:
            self.events.put(("title", session_index, expected_title, title))
        else:
            self.events.put(("title_fail",))

    def _apply_generated_title(self, session_index: int, expected_title: str,
                               title: str) -> None:
        if not (0 <= session_index < len(self.sessions)):
            return
        session = self.sessions[session_index]
        title = str(title or "").strip()
        if not title or str(session.title) != expected_title:
            return
        session.title = title
        session.title_generated = True
        self._refresh_sessions()
        self._save_now()

    def _fail_stream(self, message: str) -> None:
        if self._typing_job is not None:
            self.root.after_cancel(self._typing_job)
            self._typing_job = None
        self._stop_thinking()
        self._stream_item = None
        self._stream_session_index = None

        item = {"kind": "error", "text": message}
        self.sessions[self.current].items.append(item)
        self._render_error(message)

        self.busy = False
        self._set_send_enabled(bool(self._input_text().strip()))
        self._set_status("● 出错", ERR)

    # -- 状态 / 输入框 -----------------------------------------------------
    def _set_status(self, text: str, color: str) -> None:
        self.status.configure(text=text, foreground=color)

    def _input_text(self) -> str:
        """去掉占位文字后的真实输入。

        占位文字是 Text 里的真实内容，程序化插入（测试、剪贴板）可能和它并存，
        所以这里统一剔除，避免把提示语当成用户问题发出去。
        """
        text = self.input.get("1.0", "end-1c")
        if PLACEHOLDER in text:
            text = text.replace(PLACEHOLDER, "")
        return text

    def _placeholder_shown(self) -> bool:
        return self.input.get("1.0", "end-1c") == PLACEHOLDER

    def _show_placeholder(self) -> None:
        if self._input_text().strip() or self._placeholder_shown():
            return
        self.input.delete("1.0", "end")
        self.input.insert("1.0", PLACEHOLDER)
        self.input.tag_add("placeholder", "1.0", "end-1c")
        self.input.mark_set("insert", "1.0")

    def _clear_placeholder(self) -> None:
        if self._placeholder_shown():
            self.input.delete("1.0", "end")
            self.input.mark_set("insert", "1.0")

    def _on_key_press(self, event) -> None:
        # 占位文字就在插入点前面，直接输入会插到它中间；先清掉再让按键落进去
        if self._placeholder_shown() and event.keysym not in (
            "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Escape",
        ):
            self._clear_placeholder()

    def _sync_placeholder(self, _event=None) -> None:
        # 只在失焦时补占位文字，绝不在打字过程中改 Text 内容
        if not self._input_text().strip() and self.root.focus_get() is not self.input:
            self._show_placeholder()
        if not self.busy:
            has_text = bool(self._input_text().strip())
            self._set_send_enabled(has_text or bool(self.attachments) or bool(self.images))

    def _set_send_enabled(self, enabled: bool) -> None:
        self.send_btn.set_enabled(enabled)
        self.send_btn.set_style(
            fill=ACCENT if enabled else "#E4E7EC",
            fg="#FFFFFF" if enabled else "#98A2B3",
            hover=ACCENT_HOVER if enabled else "#E4E7EC",
        )

    def _focus_in(self, _event=None) -> None:
        self._clear_placeholder()
        self._schedule_input_height()

    def _focus_out(self, _event=None) -> None:
        if not self._input_text().strip():
            self._show_placeholder()
        self._schedule_input_height()

    def _on_global_click(self, event) -> None:
        """点击输入框以外的任意位置时，主动取消输入焦点（含光标）。"""
        try:
            if event.widget is self.input:
                return
            if self.root.focus_get() is self.input:
                self.input.tag_remove("sel", "1.0", "end")
                self.root.focus_set()
        except Exception:
            pass

    def _input_line_count(self) -> int:
        try:
            result = self.input.count("1.0", "end-1c", "displaylines")
            if result is None:
                return 1
            if isinstance(result, tuple):
                return int(result[0]) + 1
            return int(result) + 1
        except Exception:
            return 1

    def _schedule_input_height(self) -> None:
        if self._input_height_job is not None:
            return
        try:
            self._input_height_job = self.root.after(1, self._update_input_height)
        except Exception:
            self._input_height_job = None

    def _update_input_height(self) -> None:
        self._input_height_job = None
        try:
            content_lines = self._input_line_count()
        except Exception:
            content_lines = 1
        self._input_content_lines = max(1, content_lines)
        visible = max(2, min(10, self._input_content_lines))
        if visible != self._input_lines:
            self._input_lines = visible
            try:
                self.input.configure(height=visible)
            except Exception:
                pass
        if self._input_content_lines <= 10:
            try:
                self.input.yview_moveto(0.0)
            except Exception:
                pass

    def _on_input_modified(self, _event=None) -> None:
        try:
            self.input.edit_modified(False)
        except Exception:
            pass
        self._schedule_input_height()

    def _on_input_configure(self, event) -> None:
        if event.width != self._input_width:
            self._input_width = event.width
            self._schedule_input_height()

    def _on_input_wheel(self, event):
        if self._input_content_lines > 10:
            steps = int(-event.delta / 120)
            if steps:
                self.input.yview_scroll(steps, "units")
        return "break"

    def _on_input_double_click(self, event):
        """双击时保持普通插入光标，不出现可复制的蓝色选中长条。"""
        try:
            index = self.input.index(f"@{event.x},{event.y}")
            self.input.tag_remove("sel", "1.0", "end")
            self.input.mark_set("insert", index)
            self.input.see("insert")
            self.input.focus_set()
        except Exception:
            pass
        return "break"

    # -- 交互 --------------------------------------------------------------
    def _on_return(self, event) -> str | None:
        if event.state & 0x0001:
            return None
        self.send()
        return "break"

    def clear(self, confirm: bool = True) -> None:
        if self.busy:
            return
        if confirm:
            from tkinter import messagebox

            if not messagebox.askyesno(
                    "清空对话",
                    "确定清空当前对话？对话内容和工具记录都会被清空，不可撤销。",
                    parent=self.root):
                return
        session = self.sessions[self.current]
        fresh = self._make_session()
        session.items = fresh.items
        session.trace = fresh.trace
        session.history = []
        session.title = fresh.title
        session.title_generated = fresh.title_generated
        session.title_attempted = fresh.title_attempted
        self._refresh_sessions()
        self._render_session()
        self._schedule_save()

    # -- 测试 / 导出用视图 --------------------------------------------------
    def transcript(self) -> str:
        return "\n".join(item["text"] for item in self.sessions[self.current].items)

    def trace_text(self) -> str:
        return "\n".join(
            f"{index:02d} {item['name']} | {item['args']} | {item['result']}"
            for index, item in enumerate(self.sessions[self.current].trace, start=1)
        )


# ---------------------------------------------------------------------------
# 格式化
# ---------------------------------------------------------------------------

def _fmt_size(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < 1024 * 1024:
        return f"{num / 1024:.1f} KB"
    return f"{num / (1024 * 1024):.1f} MB"


def _clip(text: str, limit: int) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _fmt_args(args: Any) -> str:
    if not isinstance(args, dict) or not args:
        return "无参数"
    parts = []
    for key, value in args.items():
        rendered = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        parts.append(f"{key}={rendered}")
    return " · ".join(parts)


def _summarize(raw: str) -> str:
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return str(raw)[:120]
    if not isinstance(data, dict):
        return str(raw)[:120]
    if "error" in data:
        return "错误：" + str(data["error"])[:90]
    if "activities" in data:
        titles = "、".join(str(a.get("title", "")) for a in data["activities"][:2])
        return f"{data.get('count', 0)} 条活动：{titles}" if titles else "0 条活动"
    if "schedule" in data:
        titles = "、".join(str(s.get("title", "")) for s in data["schedule"][:2])
        return f"{data.get('count', 0)} 条日程：{titles}" if titles else "无日程"
    if "conflicts" in data:
        conflicts = data["conflicts"]
        if not conflicts:
            windows = data.get("free_windows") or []
            return "无冲突" + (f" · 空档 {windows[0]['range']}" if windows else "")
        first = conflicts[0]
        return f"{len(conflicts)} 处冲突 · {first.get('activity', '')} {first.get('overlap', '')}"
    return str(raw)[:120]


def _set_app_user_model_id() -> None:
    """让 Windows 任务栏把本程序识别为独立应用（而不是 python.exe 的图标）。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CampusAgent.App")
    except Exception:
        pass


def launch(model: str | None = None, use_mock: bool | None = None,
           max_turns: int = agent_app.MAX_TURNS, use_api: bool | None = None) -> None:
    agent_app.load_settings()
    _set_app_user_model_id()
    _enable_dpi_awareness()   # 必须早于 tk.Tk()
    root = tk.Tk()
    ChatApp(root, model=model, use_mock=use_mock, max_turns=max_turns, use_api=use_api)
    root.mainloop()


if __name__ == "__main__":
    launch()
