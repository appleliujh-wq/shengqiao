"""Call setup, routing status and preflight tests for each supported channel."""

import tkinter as tk
from tkinter import ttk

from connection_view import CANVAS, FOREST, INK, LINE, MUTED, PAPER, SECONDARY, TEAL, TINT


class CallChannels(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=CANVAS)
        self.app = app
        self.px = p = app.home.px
        self.font = app.home.font
        self.probe_buttons = []
        self.route_buttons = {}
        self.open_buttons = {}
        self.tab_buttons = {}
        self.pages = {}
        self.number_var = tk.StringVar(self, value="+51 ")

        self.content = tk.Frame(self, bg=CANVAS)
        self.content.pack(fill="both", expand=True, padx=p(30), pady=(p(24), p(16)))
        header = self._row(self.content)
        self._label(header, "通话方式", 30, True).pack(side="left")
        ttk.Button(header, text="返回实时通话", command=app.show_home,
                   style="ConnectBack.TButton", takefocus=True).pack(side="right")
        self.tabs = self._row(self.content, top=14, bottom=14)
        self.body = self._row(self.content)
        tabs = (("whatsapp", "WhatsApp"), ("alibaba", "阿里巴巴国际站"), ("phone", "普通电话"))
        for i, (name, title) in enumerate(tabs):
            button = tk.Button(
                self.tabs, text=title, command=lambda n=name: self.select_tab(n),
                font=self.font(14, True), relief="flat", overrelief="flat", bd=0,
                highlightthickness=1, highlightcolor=TEAL, padx=p(16), pady=p(4),
                cursor="hand2", takefocus=True)
            button.pack(side="left", padx=(0, p(6)))
            button.bind("<Left>", lambda _, n=tabs[i - 1][0]: self._focus_tab(n))
            button.bind("<Right>", lambda _, n=tabs[(i + 1) % len(tabs)][0]: self._focus_tab(n))
            self.tab_buttons[name] = button
            self.pages[name] = tk.Frame(self.body, bg=CANVAS)

        self._whatsapp(self.pages["whatsapp"])
        self._alibaba(self.pages["alibaba"])
        self._phone(self.pages["phone"])
        self.select_tab(self.app.call_monitor.selection[0])
        self._compact = None
        self.bind("<Configure>", self._resize)

    def _label(self, parent, text="", size=14, bold=False, color=INK, **options):
        return tk.Label(parent, text=text, font=self.font(size, bold), fg=color,
                        bg=parent.cget("bg"), anchor="w", justify="left",
                        bd=0, highlightthickness=0, padx=0, pady=0, **options)

    def _row(self, parent, top=0, bottom=0):
        row = tk.Frame(parent, bg=parent.cget("bg"))
        row.pack(fill="x", pady=(self.px(top), self.px(bottom)))
        return row

    def _card(self, page, title, bg=PAPER):
        p = self.px
        card = tk.Frame(page, bg=bg, highlightbackground=LINE, highlightthickness=1,
                        padx=p(15), pady=p(10))
        card.pack(fill="x", pady=(0, p(8)))
        head = self._row(card)
        self._label(head, title, 16, True).pack(side="left")
        return card, head

    def _button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=command, style="Connect.TButton",
                            width=-1, takefocus=True)
        button.pack(side="right", padx=(self.px(5), 0))
        return button

    def _paragraph(self, parent, text="", *, variable=None, color=SECONDARY, bold=False):
        label = self._label(parent, text, 13, bold, color, wraplength=self.px(450),
                            textvariable=variable)
        label.pack(fill="x", pady=(self.px(4), 0))

        def wrap(event):
            if event.width > 1 and event.width != int(label.cget("wraplength")):
                label.configure(wraplength=event.width)

        label.bind("<Configure>", wrap)

    def _routes(self, page, title, hint):
        card, head = self._card(page, title)
        self._button(head, "Windows 音量混合器", self.app.open_audio_mixer)
        self._button(head, "声桥音频设置", lambda: self.app.show_settings("audio"))
        devices = self._row(card, top=6, bottom=2)
        for caption, device in (("麦克风", "Voicemeeter Out B2"), ("扬声器", "Voicemeeter Input")):
            self._label(devices, caption, 13, color=MUTED).pack(side="left", padx=(0, self.px(5)))
            self._label(devices, device, 14, True).pack(side="left", padx=(0, self.px(15)))
        self._paragraph(card, hint)

    def _probe(self, page, instructions):
        card, head = self._card(page, "拨号前测试", bg=TINT)
        self.probe_buttons.append(self._button(head, "测试本机线路", self.app.check_call_routes))
        self._paragraph(card, "测试会检查声卡线路并播放两段测试音。")
        self._paragraph(card, variable=self.app.probe_status, color=FOREST, bold=True)
        self._paragraph(card, instructions)

    def _whatsapp(self, page):
        card, head = self._card(page, "打开电脑上的 WhatsApp")
        self.open_buttons["whatsapp"] = self._button(head, "打开 WhatsApp", self.app.call_monitor.open)
        self._paragraph(card, "已登录的电脑可以直接用。新电脑请用手机 WhatsApp 的「已关联设备」扫码，并在浏览器询问时允许使用麦克风。")
        self._automatic_routes(page, "whatsapp", "Windows 按应用分配声音。同一浏览器的其他标签页也共用通话线路，通话时请暂停其他音视频。")
        self._probe(page, "戴好耳机，回「实时通话」开始翻译，再在 WhatsApp 点语音通话。接通后和对方各说一句，确认两边都听到译音。"
                          "网页里没有通话按钮时，可使用 Windows 版 WhatsApp。")

    def _alibaba(self, page):
        card, head = self._card(page, "打开国际站客户聊天")
        self.open_buttons["alibaba"] = self._button(head, "打开消息中心", self.app.call_monitor.open)
        self._paragraph(card, "在「阿里卖家」工作台或国际站消息中心打开客户聊天。已经打开聊天窗口时，直接查看下方的设备状态。")
        self._automatic_routes(page, "alibaba", "通话窗口可能使用独立声卡设置。窗口出现后，声桥会再检查一次。通话时请暂停其他通话或同一浏览器里的音视频。")
        self._probe(page, "回「实时通话」选好客户语言，点「开始翻译」。连接后再点国际站聊天右上角的电话图标。首次试通时，请双方各说一句确认译音。")

    def _automatic_routes(self, page, channel, hint):
        card, head = self._card(page, "自动配置通话设备")
        self._button(head, "打开混合器", self.app.open_audio_mixer)
        self._button(head, "重新检测", self.app.call_monitor.check)
        self.route_buttons[channel] = self._button(head, "启用浏览器声音", self.app.call_monitor.warm_browser)
        self.show_route_action(channel, "waiting")
        self._paragraph(card, variable=self.app.route_status[channel], color=FOREST, bold=True)
        self._paragraph(card, hint)

    def show_route_action(self, channel, state):
        button = self.route_buttons[channel]
        if state == "needs_audio":
            button.configure(text="启用浏览器声音", command=self.app.call_monitor.warm_browser)
        elif state == "needs_confirmation" and channel == "alibaba":
            button.configure(text="确认此浏览器", command=self.app.call_monitor.confirm_browser)
        else:
            button.pack_forget()
            return
        button.pack(side="right", padx=(self.px(5), 0))

    def _phone(self, page):
        card, head = self._card(page, "连接网络电话账户")
        self.sip_setup_button = self._button(head, "打开 MicroSIP", self.app.open_sip_phone)
        self._button(head, "Localphone 费率", self.app.open_phone_rates)
        self._paragraph(card, "选择支持国际外呼的 SIP 服务商（如 Localphone），开户并充值。"
                              "在 MicroSIP 中添加账户，填入服务商提供的服务器、用户名和密码。"
                              "每分钟费率和来电显示由服务商决定。")
        self._routes(page, "设置 MicroSIP 通话设备",
                     "将耳机接到电脑，在 MicroSIP 的音频设置中选择上述设备。")
        self._probe(page, "返回「实时通话」开始翻译，再回到这里输入国际号码。点击「拨打普通电话」并确认后才会呼出。"
                          "结束时在 MicroSIP 挂断，再回声桥结束翻译。")

        dial = self._row(page)
        self._label(dial, "国际号码", 15, True).pack(side="left", padx=(0, self.px(9)))
        self.dial_button = self._button(dial, "拨打普通电话",
                                        lambda: self.app.dial_sip_number(self.number_var.get()))
        ttk.Entry(dial, textvariable=self.number_var, font=self.font(16), width=1,
                  takefocus=True, style="Connect.TEntry").pack(side="left", fill="x", expand=True)
        self._paragraph(page, variable=self.app.phone_status, color=SECONDARY)

    def select_tab(self, name):
        if name not in self.pages:
            raise ValueError(f"Unknown call channel {name!r}")
        if name != self.app.call_monitor.selection[0] and name in self.app.route_status:
            self.app.route_status[name].set("正在重新检查通话设备…")
            self.show_route_action(name, "waiting")
        self.app.call_monitor.select(name)
        self.active_tab = name
        for tab, page in self.pages.items():
            active = tab == name
            if active:
                page.pack(fill="x")
            else:
                page.pack_forget()
            self.tab_buttons[tab].configure(
                bg=FOREST if active else CANVAS, fg=PAPER if active else SECONDARY,
                activebackground=TEAL if active else TINT, activeforeground=PAPER if active else INK,
                highlightbackground=FOREST if active else LINE)

    def _focus_tab(self, name):
        self.select_tab(name)
        self.tab_buttons[name].focus_set()
        return "break"

    def _resize(self, event):
        p = self.px
        compact = event.width < p(710) or event.height < p(610)
        if self._compact != compact:
            self._compact = compact
            self.content.pack_configure(padx=p(20 if compact else 30),
                                        pady=(p(16 if compact else 24), p(10 if compact else 16)))
            self.tabs.pack_configure(pady=(p(8 if compact else 14), p(9 if compact else 14)))
