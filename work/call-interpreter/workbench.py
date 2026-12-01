"""The desktop call workspace and its shared navigation."""

import math
import tkinter as tk
from tkinter import ttk

from languages import LANGUAGES


PAPER = "#F5F4EF"
RAIL = "#102D28"
FOREST = "#17443A"
LIME = "#C5F188"
INK = "#202D28"
MUTED = "#62716A"
BORDER = "#D9DFD5"
WHITE = "#FFFFFF"
FONT = "Microsoft YaHei UI"
LATIN = "Segoe UI"


def rounded(canvas, box, radius, color, outline="", width=1):
    left, top, right, bottom = box
    r = max(0, min(radius, (right - left) / 2, (bottom - top) / 2))
    points = (left+r, top, right-r, top, right, top, right, top+r,
              right, bottom-r, right, bottom, right-r, bottom, left+r, bottom,
              left, bottom, left, bottom-r, left, top+r, left, top)
    return canvas.create_polygon(points, smooth=True, splinesteps=14, fill=color,
                                 outline=outline, width=width)


def icon(canvas, name, x, y, size, color, width=1.65):
    """Draw a centered, 24-unit line icon at the requested physical size."""
    scale = size / 24
    def xy(points):
        return tuple((x if n % 2 == 0 else y) + (v - 12) * scale
                     for n, v in enumerate(points))

    def line(*points, smooth=False):
        canvas.create_line(*xy(points), fill=color, width=max(1, width*scale),
                           capstyle=tk.ROUND, joinstyle=tk.ROUND, smooth=smooth)

    def oval(*points):
        canvas.create_oval(*xy(points), outline=color, width=max(1, width*scale))

    if name == "wave":
        for dx, length in ((3, 4), (7.5, 11), (12, 18), (16.5, 8), (21, 13)):
            line(dx, 12-length/2, dx, 12+length/2)
    elif name == "sliders":
        for cy, knob in ((6, 8), (12, 16), (18, 10)):
            line(3, cy, knob-2.8, cy)
            line(knob+2.8, cy, 21, cy)
            oval(knob-2.3, cy-2.3, knob+2.3, cy+2.3)
    elif name == "book":
        line(12, 6, 8, 4, 3, 4, 3, 18, 8, 18, 12, 20,
             16, 18, 21, 18, 21, 4, 16, 4, 12, 6, 12, 20)
    elif name == "swap":
        line(3, 8, 21, 8, 17, 4)
        line(21, 16, 3, 16, 7, 20)
    elif name == "go":
        line(4, 12, 20, 12)
        line(14, 6, 20, 12, 14, 18)
    elif name == "start":
        canvas.create_polygon(*xy((7, 4, 20, 12, 7, 20)), fill=color)
    elif name == "stop":
        canvas.create_rectangle(*xy((6, 6, 18, 18)), outline="", fill=color)
    elif name == "clock":
        oval(3, 3, 21, 21)
        line(12, 6, 12, 12, 16.5, 14.5)
    elif name == "phone":
        line(4, 4, 7, 3, 10, 8, 8, 10, 10, 14, 14, 17, 16, 15,
             21, 18, 20, 21, 17, 21, 11, 18, 6, 13, 3, 7, 4, 4)
    elif name == "outgoing":
        line(6, 17.5, 18, 5.5)
        line(8, 5.5, 18, 5.5, 18, 15.5)
    elif name == "incoming":
        line(18, 6.5, 6, 18.5)
        line(16, 18.5, 6, 18.5, 6, 8.5)
    elif name == "info":
        oval(3, 3, 21, 21)
        line(12, 11, 12, 16)
        canvas.create_oval(*xy((11, 7, 13, 9)), fill=color, outline="")
    elif name == "captions":
        left, top, right, bottom = xy((2.5, 4, 21.5, 19))
        rounded(canvas, (left, top, right, bottom), 3*scale, "", color,
                max(1, width*scale))
        line(6.5, 10, 17, 10)
        line(6.5, 14, 13, 14)


class Action(tk.Canvas):
    """A keyboard-operable canvas control with a visible focus indicator."""

    def __init__(self, parent, ui, text, symbol, command, background, palette, height):
        super().__init__(parent, bg=background, width=1, height=ui.px(height),
                         bd=0, highlightthickness=0, takefocus=True, cursor="hand2")
        self.ui = ui
        self.label, self.symbol, self.command = text, symbol, command
        self.palette = palette
        self.selected = self.hover = self.pressed = self.focused = False
        self.enabled = True
        self.bind("<Configure>", self.paint)
        for event, attr, value in (("<Enter>", "hover", True), ("<Leave>", "hover", False),
                                   ("<FocusIn>", "focused", True), ("<FocusOut>", "focused", False)):
            self.bind(event, lambda _, a=attr, v=value: self.change(a, v))
        self.bind("<ButtonPress-1>", self.on_press)
        self.bind("<ButtonRelease-1>", self.on_release)
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda _: self.invoke())

    def change(self, key, value):
        setattr(self, key, value)
        self.paint()

    def on_press(self, _):
        if self.enabled:
            self.focus_set()
            self.change("pressed", True)

    def on_release(self, event):
        pressed = self.pressed
        self.change("pressed", False)
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def invoke(self):
        if self.enabled:
            self.command()
        return "break"

    def set_action(self, text, symbol, enabled):
        if (text, symbol, enabled) == (self.label, self.symbol, self.enabled):
            return
        self.label, self.symbol, self.enabled = text, symbol, enabled
        self.configure(cursor="hand2" if enabled else "", takefocus=enabled)
        self.paint()

    def paint(self, _=None):
        self.delete("all")
        w, h, p = self.winfo_width(), self.winfo_height(), self.ui.px
        if w < 4 or h < 4:
            return
        base, hot, chosen, fg, on = self.palette
        color = chosen if self.selected or self.pressed else (hot if self.hover else base)
        fg = on if self.selected else fg
        if not self.enabled:
            color, fg = "#47675B", "#D4DDD2"
        rounded(self, (1, 1, w-2, h-2), p(7), color,
                "#8FC995" if self.focused and self.enabled else "")
        is_nav = base == RAIL
        color_icon = LIME if is_nav and self.selected else fg
        if is_nav:
            icon(self, self.symbol, p(23), h/2, p(19), color_icon)
            self.create_text(p(43), h/2, text=self.label, anchor="w", fill=fg,
                             font=self.ui.font(14, self.selected))
        else:
            icon(self, self.symbol, p(22), h/2, p(15), fg, 2)
            self.create_text(p(38), h/2, text=self.label, anchor="w", fill=fg,
                             font=self.ui.font(14, True))


class LevelMeter(tk.Canvas):
    def __init__(self, parent, ui, color):
        super().__init__(parent, bg=WHITE, bd=0, highlightthickness=0, takefocus=False,
                         width=1, height=ui.px(13))
        self.ui, self.color, self.value = ui, color, 0.0
        self.bind("<Configure>", self.paint)

    def __getitem__(self, key):
        return self.value if key == "value" else super().__getitem__(key)

    def __setitem__(self, key, value):
        if key != "value":
            super().__setitem__(key, value)
            return
        value = max(0.0, min(100.0, float(value)))
        if value != self.value:
            self.value = value
            self.paint()

    def paint(self, _=None):
        self.delete("all")
        w, h, p = self.winfo_width(), self.winfo_height(), self.ui.px
        if w <= 2:
            return
        segments = max(5, min(18, w // p(5)))
        step = w / segments
        for i in range(segments):
            color = self.color if self.value > i * 100 / segments else "#E1E6DF"
            self.create_rectangle(round(i*step), h//2-p(2), round((i+1)*step)-p(2),
                                  h//2+p(2), fill=color, outline="")


class Workbench:
    def __init__(self, root, app):
        self.root, self.app = root, app
        self.scale = max(.9, min(3, root.winfo_fpixels("1i") / 96,
                                 root.winfo_screenwidth() / 810, root.winfo_screenheight() / 620))
        self.transcripts, self.empty, self.meters = {}, {}, []
        self.phase, self.ready, self.elapsed = "idle", False, "00:00"
        self.language_code = app.language_code
        self.compact = False
        root.configure(bg=PAPER)
        self.shell = tk.Frame(root, bg=PAPER)
        self.shell.pack(fill="both", expand=True)
        self.shell.columnconfigure(1, weight=1)
        self.shell.rowconfigure(0, weight=1)
        self.sidebar = tk.Frame(self.shell, width=self.px(173), bg=RAIL)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.columnconfigure(0, weight=1)
        self.sidebar.rowconfigure(4, weight=1)
        self.make_nav()
        self.body = tk.Frame(self.shell, bg=PAPER)
        self.body.grid(row=0, column=1, sticky="nsew")
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        self.home = tk.Frame(self.body, bg=PAPER)
        self.settings_host = tk.Frame(self.body, bg=PAPER)
        self.channels_host = tk.Frame(self.body, bg=PAPER)
        self.make_home()
        self.show_page("home")
        self.shell.bind("<Configure>", self.resize)
        self.update_state("idle", False, "00:00")

    def px(self, value):
        return round(value * self.scale)

    def font(self, size, bold=False, face=FONT):
        return (face, -self.px(size), "bold" if bold else "normal")

    def make_nav(self):
        p = self.px
        brand = tk.Canvas(self.sidebar, bg=RAIL, highlightthickness=0, bd=0,
                          width=1, height=p(114), takefocus=False)
        brand.grid(row=0, column=0, sticky="ew")
        rounded(brand, (p(19), p(33), p(59), p(73)), p(10), LIME)
        icon(brand, "wave", p(39), p(53), p(26), RAIL, 2.75)
        brand.create_text(p(68), p(44), text="声桥", anchor="w",
                          font=self.font(25, True), fill="#F0F4E9")
        brand.create_text(p(68), p(68), text="双向通话翻译", anchor="w",
                          font=self.font(11), fill="#ACBFB4")
        self.nav = {}
        palette = (RAIL, "#1B3B33", "#2A4B3D", "#BFCCC2", "#EFF8DD")
        for row, (page, text, symbol, command) in enumerate((
                ("home", "实时通话", "wave", self.app.show_home),
                ("channels", "通话方式", "phone", self.app.show_channels),
                ("settings", "连接设置", "sliders", self.app.show_settings)), 1):
            control = Action(self.sidebar, self, text, symbol, command, RAIL, palette, 43)
            control.grid(row=row, column=0, sticky="ew", padx=p(13), pady=(0, p(6)))
            self.nav[page] = control
        rule = tk.Frame(self.sidebar, bg="#315046", height=max(1, p(1)))
        rule.grid(row=5, column=0, sticky="ew", padx=p(19), pady=(0, p(7)))
        self.tutorial_button = Action(self.sidebar, self, "新手教程", "go", self.app.open_tutorial,
                                      RAIL, palette, 39)
        self.tutorial_button.grid(row=6, column=0, sticky="ew", padx=p(13), pady=(0, p(3)))
        help_button = Action(self.sidebar, self, "使用说明", "book", self.app.open_help,
                             RAIL, palette, 39)
        help_button.grid(row=7, column=0, sticky="ew", padx=p(13), pady=(0, p(14)))

    def make_home(self):
        p = self.px
        self.content = tk.Frame(self.home, bg=PAPER)
        self.content.pack(fill="both", expand=True, padx=p(30), pady=(p(24), p(16)))
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(3, weight=1)
        header = tk.Frame(self.content, bg=PAPER)
        header.grid(row=0, column=0, sticky="ew", pady=(0, p(17)))
        tk.Label(header, text="实时通话", bg=PAPER, fg=INK, font=self.font(30, True),
                 bd=0, padx=0, pady=0).pack(side="left")
        self.badge = tk.Canvas(header, bg=PAPER, bd=0, highlightthickness=0,
                               width=p(93), height=p(30))
        self.badge.pack(side="right")
        self.badge.bind("<Configure>", self.paint_badge)
        language_controls = tk.Frame(header, bg=PAPER)
        language_controls.pack(side="right", padx=(p(12), p(14)))
        tk.Label(language_controls, text="客户语言", font=self.font(13), fg=INK,
                 bg=PAPER, bd=0, padx=0, pady=0).pack(side="left", padx=(0, p(8)))
        self.language_box = ttk.Combobox(
            language_controls, textvariable=self.app.language_name, values=tuple(LANGUAGES.values()),
            state="readonly", width=10, font=self.font(14), style="Connect.TCombobox")
        self.language_box.pack(side="left")
        self.language_box.bind("<<ComboboxSelected>>", self.app.select_language)

        self.hero = tk.Canvas(self.content, bd=0, highlightthickness=0, bg=PAPER,
                              height=p(196), width=1)
        self.hero.grid(row=1, column=0, sticky="ew")
        self.hero.bind("<Configure>", self.paint_hero)
        palette = (LIME, "#D4F7A4", "#B3DF77", RAIL, RAIL)
        self.primary_button = Action(self.hero, self, "连接设置", "go", self.app.primary_action,
                                     FOREST, palette, 40)
        self.section = tk.Frame(self.content, bg=PAPER)
        self.section.grid(row=2, column=0, sticky="ew", pady=(p(23), p(12)))
        self.section.columnconfigure(0, weight=1)
        tk.Label(self.section, text="对话字幕", bg=PAPER, fg=INK, bd=0,
                 padx=0, pady=0, font=self.font(20, True)).grid(row=0, column=0, sticky="w")
        self.quota_button = tk.Button(
            self.section, textvariable=self.app.quota.caption, command=self.app.show_quota,
            font=self.font(13, True), fg=FOREST, bg="#E9EFE4", activeforeground=RAIL,
            activebackground="#D9E6D1", bd=0, relief="flat", cursor="hand2", takefocus=True,
            highlightthickness=1, highlightbackground="#D6DFD1", highlightcolor=FOREST,
            padx=p(10), pady=p(3), wraplength=p(365), justify="right")
        self.quota_button.grid(row=0, column=1, sticky="e", padx=(p(8), 0))
        cards = tk.Frame(self.content, bg=PAPER)
        cards.grid(row=3, column=0, sticky="nsew")
        cards.rowconfigure(0, weight=1)
        cards.columnconfigure((0, 1), weight=1, uniform="channels")
        self.channel(cards, 0, "发给客户", "客户听到的译音", LANGUAGES[self.language_code], "outgoing",
                     "#E7EEDC", "#4C6741", "#70915B")
        self.channel(cards, 1, "播到耳机", "我听到的译音", "中文", "incoming",
                     "#F7EBDD", "#925F38", "#A78058")
        footer = tk.Frame(self.content, bg=PAPER)
        footer.grid(row=4, column=0, sticky="ew", pady=(p(13), 0))
        footer.columnconfigure(1, weight=1)
        info = tk.Canvas(footer, bg=PAPER, bd=0, highlightthickness=0,
                         width=p(18), height=p(21))
        info.grid(row=0, column=0, sticky="nw", padx=(0, p(6)))
        icon(info, "info", p(9), p(10), p(16), MUTED)
        self.feedback = tk.Label(footer, bg=PAPER, fg="#51615A",
                                 font=self.font(12), bd=0, padx=0, pady=0,
                                 justify="left", anchor="w", wraplength=p(620))
        self.feedback.grid(row=0, column=1, sticky="ew")
        def update_feedback(*_):
            text = self.app.status.get() or "先在「通话方式」检查线路。选好客户语言并开始翻译后，再到通话软件拨号。"
            self.feedback.configure(text=text)
        self.app.status.trace_add("write", update_feedback)
        update_feedback()
        footer.bind("<Configure>", lambda e: self.feedback.configure(
            wraplength=max(p(150), e.width - p(24))))

    def channel(self, parent, col, key, title, language, symbol, tint, accent, meter):
        p = self.px
        card = tk.Canvas(parent, bg=PAPER, bd=0, highlightthickness=0, width=1, height=1)
        card.grid(row=0, column=col, sticky="nsew",
                  padx=(0, p(7)) if col == 0 else (p(7), 0))
        inside = tk.Frame(card, bg=WHITE)
        inside.place(x=p(3), y=p(3), relwidth=1, width=-p(6), relheight=1, height=-p(6))
        inside.columnconfigure(0, weight=1)
        inside.rowconfigure(1, weight=1)
        header = tk.Frame(inside, bg=WHITE)
        header.grid(row=0, column=0, sticky="ew", padx=p(16), pady=(p(15), p(10)))
        tile = tk.Canvas(header, bg=WHITE, highlightthickness=0, bd=0,
                         width=p(29), height=p(29))
        tile.pack(side="left", padx=(0, p(9)))
        rounded(tile, (0, 0, p(29), p(29)), p(7), tint)
        icon(tile, symbol, p(14.5), p(14.5), p(19), accent, 2)
        tk.Label(header, text=title, font=self.font(16, True), bg=WHITE, fg=INK, bd=0,
                 padx=0, pady=0).pack(side="left")
        language_badge = tk.Label(header, text=language, font=self.font(11), bg="#F1F3EE",
                                  fg="#526057", bd=0, padx=p(6), pady=p(2))
        language_badge.pack(side="right")
        field = tk.Frame(inside, bg=WHITE)
        field.grid(row=1, column=0, sticky="nsew", padx=p(15))
        text = tk.Text(field, width=1, height=1, font=self.font(15), fg=INK, bg=WHITE,
                       selectbackground="#C7E7B7", selectforeground=INK,
                       padx=p(3), pady=p(7), wrap="word", spacing2=p(4),
                       cursor="arrow", state="disabled", bd=0, highlightthickness=0)
        text.pack(fill="both", expand=True)
        placeholder = tk.Frame(field, bg=WHITE)
        mark = tk.Canvas(placeholder, bg=WHITE, width=p(32), height=p(24),
                         bd=0, highlightthickness=0)
        mark.pack(pady=(0, p(5)))
        icon(mark, "captions", p(16), p(12), p(24), "#A5B1A7", 1.35)
        empty_caption = tk.Label(placeholder, text=f"等待{language}译文", font=self.font(12),
                                 bg=WHITE, fg=MUTED, bd=0, pady=0)
        empty_caption.pack()
        if key == "发给客户":
            self.outgoing_badge, self.outgoing_hint = language_badge, empty_caption
        placeholder.place(relx=.5, rely=.5, anchor="center")
        self.transcripts[key], self.empty[key] = text, placeholder
        meter_box = tk.Frame(inside, bg=WHITE)
        meter_box.grid(row=2, column=0, sticky="ew", padx=p(16), pady=(p(4), p(13)))
        tk.Frame(meter_box, bg="#E9ECE6", height=max(1, p(1))).grid(
            row=0, column=0, columnspan=4, sticky="ew", pady=(0, p(10)))
        pair = []
        for idx, caption in enumerate(("输入", "译音")):
            column = idx * 2
            tk.Label(meter_box, text=caption, font=self.font(11), fg=MUTED,
                     bg=WHITE, bd=0, padx=0, pady=0).grid(
                         row=1, column=column, sticky="w", padx=(p(12) if idx else 0, p(7)))
            bar = LevelMeter(meter_box, self, meter)
            bar.grid(row=1, column=column+1, sticky="ew")
            meter_box.columnconfigure(column+1, weight=1, uniform="levels")
            pair.append(bar)
        self.meters.append(pair)
        def draw_card(e):
            card.delete("all")
            if e.width > p(16) and e.height > p(16):
                rounded(card, (1, 1, e.width-2, e.height-2), p(10), WHITE, BORDER)
        card.bind("<Configure>", draw_card)

    def paint_badge(self, _=None):
        self.badge.delete("all")
        p = self.px
        text, background, dot, label = {
            "idle": (("可以开始", "#E6EDDD", "#5E8248", "#45613F") if self.ready else
                     ("等待设置", "#F0E7D4", "#A47831", "#785B2B")),
            "configuring": ("配置声卡", "#F0E7D4", "#A47831", "#785B2B"),
            "checking": ("线路自检", "#F0E7D4", "#A47831", "#785B2B"),
            "testing_api": ("连接测试", "#F0E7D4", "#A47831", "#785B2B"),
            "enrolling": ("录入声纹", "#F0E7D4", "#A47831", "#785B2B"),
            "connecting": ("正在连接", "#F0E7D4", "#A47831", "#785B2B"),
            "live": ("翻译中", "#E0EED9", "#4D803B", "#3B6834"),
            "stopping": ("正在结束", "#E9ECE6", "#738074", "#526057"),
        }[self.phase]
        w, h = self.badge.winfo_width(), self.badge.winfo_height()
        if w < 4 or h < 4:
            return
        rounded(self.badge, (1, 1, w-1, h-1), h/2, background)
        cx = p(19) if len(text) == 4 else p(24)
        self.badge.create_oval(cx-p(3), h/2-p(3), cx+p(3), h/2+p(3), fill=dot, outline="")
        self.badge.create_text(cx+p(10), h/2, anchor="w", text=text,
                               font=self.font(12), fill=label)

    def paint_hero(self, _=None):
        c, p = self.hero, self.px
        w, h = c.winfo_width(), c.winfo_height()
        if w < p(150) or h < p(80):
            return
        c.delete("all")
        rounded(c, (1, 1, w-1, h-1), p(14), FOREST)
        margin = p(24 if self.compact else 29)
        c.create_text(margin, h*.232, anchor="w", text="双向语音翻译", fill="#C9DBC9",
                      font=self.font(13))
        route_size = 29 if self.compact else 34
        left = c.create_text(margin, h*.477, anchor="w", text="普通话", fill="#F4F7ED",
                             font=self.font(route_size, True))
        pos = c.bbox(left)[2] + p(19)
        icon(c, "swap", pos, h*.481, p(23), "#ADCEC0", 1.55)
        right = c.create_text(pos + p(19), h*.477, anchor="w", text=LANGUAGES[self.language_code],
                              fill="#F4F7ED", font=self.font(route_size, True))
        end = c.bbox(right)[2]
        y = h*.775
        button_w, button_h = p(118), p(39)
        self.primary_button.place(x=margin, y=round(y-button_h/2), width=button_w,
                                  height=button_h)
        divider = margin + button_w + p(17)
        c.create_line(divider, y-p(8), divider, y+p(8), fill="#547166")
        icon(c, "clock", divider+p(19), y, p(16), "#C0D4C3")
        c.create_text(divider+p(34), y, anchor="w", text=self.elapsed, tags="clock",
                      fill="#E0EAE0", font=self.font(16, False, "Consolas"))
        art_left = max(end+p(21), w*.54)
        art_right = w - (p(18) if self.compact else p(24))
        if art_right-art_left >= p(106):
            self.audio_print(c, art_left, p(17), art_right, h-p(17))

    def audio_print(self, c, x1, y1, x2, y2):
        """Draw two crossing voices and the current language pair."""
        p = self.px
        width, height = x2-x1, y2-y1
        rounded(c, (x1, y1, x2, y2), p(6), "#143F35", "#386252")
        for n in range(1, 10):
            x = x1 + width*n/10
            c.create_line(x, y1+p(1), x, y2-p(1), fill="#1E4A3C")
        for n in range(1, 6):
            y = y1 + height*n/6
            c.create_line(x1+p(1), y, x2-p(1), y, fill="#1E4A3C")
        for a, b in ((x1+p(9), y1+p(9)), (x2-p(9), y2-p(9))):
            c.create_line(a-p(3), b, a+p(3), b, fill="#6B8B73")
            c.create_line(a, b-p(3), a, b+p(3), fill="#6B8B73")
        for strand, color in ((0, "#5DA98E"), (1, "#C1D990")):
            for lane in range(-7, 8):
                points = []
                for j in range(73):
                    t = j/72
                    x = x1+p(10) + (width-p(20))*t
                    edge = math.sin(math.pi*t)**.88
                    angle = 2.35*math.pi*t + .17 + strand*math.pi + lane*.087
                    center = (.118 if strand == 0 else -.118) * (1-2*t)
                    y = y1 + height*(.52 + center + edge*(.25*math.sin(angle)
                                                           + lane*.011))
                    points.extend((x, y))
                c.create_line(points, fill=color, width=max(1, p(.78)))
        for t, label in ((.0, "ZH"), (1.0, self.language_code.upper())):
            c.create_text(x1+p(12) if t == 0 else x2-p(12),
                          y2-p(11) if t == 0 else y1+p(11),
                          anchor="w" if t == 0 else "e", text=label, fill="#A9C6AD",
                          font=self.font(10, True, LATIN))

    def resize(self, event):
        compact = event.width < self.px(925) or event.height < self.px(640)
        if self.compact == compact:
            return
        self.compact = compact
        p = self.px
        self.sidebar.configure(width=p(151 if compact else 173))
        self.content.pack_configure(padx=p(20 if compact else 30),
                                    pady=(p(17 if compact else 24), p(12 if compact else 16)))
        self.hero.configure(height=p(170 if compact else 196))
        self.section.grid_configure(pady=(p(16 if compact else 23), p(9 if compact else 12)))
        self.paint_hero()

    def show_page(self, page):
        if page not in self.nav:
            raise ValueError(f"Unknown workbench page: {page}")
        self.page = page
        for key, frame in (("home", self.home), ("channels", self.channels_host),
                           ("settings", self.settings_host)):
            active = page == key
            if active:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_remove()
            self.nav[key].change("selected", active)

    def set_language(self, code):
        name = LANGUAGES[code]
        self.language_code = code
        self.outgoing_hint.configure(text=f"等待{name}译文")
        if not self.transcripts["发给客户"].compare("end-1c", ">", "1.0"):
            self.outgoing_badge.configure(text=name)
        self.paint_hero()

    def set_quota_visible(self, visible):
        if visible:
            self.quota_button.grid()
        else:
            self.quota_button.grid_remove()

    def update_state(self, phase, ready, elapsed):
        redraw_badge = (phase, ready) != (self.phase, self.ready)
        if phase != self.phase:
            self.language_box.configure(state="readonly" if phase == "idle" else "disabled")
        self.phase, self.ready = phase, ready
        if elapsed != self.elapsed:
            self.elapsed = elapsed
            self.hero.itemconfigure("clock", text=elapsed)
        if redraw_badge:
            self.paint_badge()
        text, symbol, enabled = {
            "idle": ("开始翻译", "start", True) if ready else ("连接设置", "go", True),
            "configuring": ("配置中", "sliders", False),
            "checking": ("自检中", "sliders", False),
            "testing_api": ("测试中", "sliders", False),
            "enrolling": ("录入中", "sliders", False),
            "connecting": ("取消连接", "stop", True),
            "live": ("结束翻译", "stop", True),
            "stopping": ("正在结束", "stop", False),
        }[phase]
        self.primary_button.set_action(text, symbol, enabled)

    def sync_empty(self):
        for key, text in self.transcripts.items():
            placeholder = self.empty[key]
            has_text = text.compare("end-1c", ">", "1.0")
            if has_text and placeholder.winfo_manager():
                placeholder.place_forget()
            elif not has_text and not placeholder.winfo_manager():
                placeholder.place(relx=.5, rely=.5, anchor="center")
