import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk


CANVAS = "#F5F4EF"
PAPER = "#FFFFFF"
INK = "#202D28"
FOREST = "#17443A"
SECONDARY = "#465F55"
MUTED = "#586C61"
LINE = "#D7DED6"
TEAL = "#1E6555"
TINT = "#E8F1E9"
FONT = "Microsoft YaHei UI"
VOLC_KEY_URL = "https://console.volcengine.com/speech/new/setting/apikeys?projectName=default"


class SettingsView(tk.Frame):
    """Settings tabs share variables and actions with the translation window."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=CANVAS)
        self.app = app
        self.px = app.home.px
        self.font = app.home.font
        p = self.px
        self.buttons = []
        self.selectors = []
        self._voice_provider = next(iter(app.keys))
        self._device_font = tkfont.Font(self, family=FONT, size=-p(14))
        self._style = ttk.Style(self)
        self._style.theme_use("clam")
        self._styles()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.header = tk.Frame(self, bg=CANVAS)
        self.header.grid(row=0, column=0, sticky="ew", padx=p(30), pady=(p(26), 0))
        self.header.columnconfigure(0, weight=1)
        self._label(self.header, "连接设置", 30, True).grid(row=0, column=0, sticky="w")
        ttk.Button(self.header, text="返回实时通话", command=app.show_home, takefocus=True,
                   style="ConnectBack.TButton").grid(row=0, column=1, sticky="e")

        self.tab_bar = tk.Frame(self, bg=CANVAS)
        self.tab_bar.grid(row=1, column=0, sticky="ew", padx=p(30), pady=(p(16), p(14)))
        self.tab_buttons = {}
        tabs = (("service", "服务与音色"), ("audio", "音频设备"), ("speaker", "我的声音"),
                ("quota", "AI 额度"))
        for index, (name, title) in enumerate(tabs):
            button = tk.Button(self.tab_bar, text=title, command=lambda n=name: self.select_tab(n),
                               font=self.font(14, True), relief="flat", overrelief="flat",
                               padx=p(16), pady=p(4), bd=0, highlightthickness=1,
                               highlightcolor=TEAL, cursor="hand2", takefocus=True)
            button.pack(side="left", padx=(0, p(6)))
            button.bind("<Left>", lambda event, n=tabs[index - 1][0]: self._focus_tab(n))
            button.bind("<Right>", lambda event, n=tabs[(index + 1) % len(tabs)][0]: self._focus_tab(n))
            self.tab_buttons[name] = button

        self.body = tk.Frame(self, bg=CANVAS)
        self.body.grid(row=2, column=0, sticky="nsew", padx=p(30), pady=(0, p(16)))
        self.body.columnconfigure(0, weight=1)
        self.pages = {}
        for name in self.tab_buttons:
            page = tk.Frame(self.body, bg=CANVAS)
            page.grid(row=0, column=0, sticky="new")
            page.columnconfigure(0, weight=1)
            self.pages[name] = page
        self._service_page(self.pages["service"])
        self._audio_page(self.pages["audio"])
        self._speaker_page(self.pages["speaker"])
        self._quota_page(self.pages["quota"])
        self._compact = None
        self.bind("<Configure>", self._resize)
        self.provider_changed()
        self.select_tab("service")

    def _label(self, parent, text="", size=14, bold=False, color=INK, **options):
        return tk.Label(parent, text=text, font=self.font(size, bold), fg=color,
                        bg=parent.cget("bg"), anchor="w", justify="left",
                        borderwidth=0, highlightthickness=0, padx=0, pady=0, **options)

    def _styles(self):
        p = self.px
        style = self._style
        for name in ("Connect.TEntry", "Connect.TCombobox"):
            style.configure(name, padding=(p(7), p(4)), fieldbackground=PAPER, background="#EFF3EE",
                            foreground=INK, arrowcolor=TEAL, bordercolor=LINE,
                            lightcolor=LINE, darkcolor=LINE, arrowsize=p(14),
                            selectbackground=TEAL, selectforeground=PAPER)
            style.map(name, fieldbackground=[("disabled", "#F1F2EE"), ("readonly", PAPER)],
                      foreground=[("disabled", MUTED), ("readonly", INK)],
                      bordercolor=[("focus", TEAL)],
                      selectbackground=[("readonly", PAPER)], selectforeground=[("readonly", INK)])
        for name, bg, fg in (("Connect.TButton", "#EFF3EE", INK),
                             ("ConnectBack.TButton", CANVAS, TEAL)):
            style.configure(name, font=self.font(13), foreground=fg, background=bg,
                            padding=(p(9), p(4)), borderwidth=1, bordercolor=LINE,
                            lightcolor=bg, darkcolor=bg, focuscolor=TEAL, anchor="center")
            style.map(name, background=[("disabled", CANVAS), ("pressed", "#C5DCD0"),
                                         ("active", "#DFEAE2")], foreground=[("disabled", MUTED)])
        style.configure("Connect.TCheckbutton", font=self.font(13), foreground=SECONDARY,
                        background=PAPER, focuscolor=TEAL, indicatorsize=p(14),
                        indicatorforeground=TEAL, padding=(p(3), p(2)))
        style.map("Connect.TCheckbutton", background=[("active", PAPER)],
                  foreground=[("disabled", MUTED)])
        style.configure("Speaker.Connect.TCheckbutton", font=self.font(17, True), foreground=INK)

    def _card(self, parent, row, *, bg=PAPER, padx=17, pady=14):
        p = self.px
        card = tk.Frame(parent, bg=bg, highlightbackground=LINE, highlightthickness=1,
                        padx=p(padx), pady=p(pady))
        card.grid(row=row, column=0, sticky="ew", pady=(0, p(10)))
        return card

    def _service_page(self, page):
        p = self.px
        card = self._card(page, 0, padx=20, pady=18)
        card.columnconfigure(0, weight=1)
        self._label(card, "翻译服务", 16, True).grid(row=0, column=0, sticky="w")
        self.provider_box = ttk.Combobox(card, textvariable=self.app.provider, state="readonly",
                                         values=tuple(self.app.keys), font=self.font(15), width=1,
                                         style="Connect.TCombobox", takefocus=True)
        self.provider_box.grid(row=1, column=0, sticky="ew", pady=(p(7), 0))
        self.provider_box.bind("<<ComboboxSelected>>", self.app.select_provider)
        self.key_label = self._label(card, size=15, bold=True)
        self.key_label.grid(row=2, column=0, sticky="w", pady=(p(18), 0))
        self.key_entry = ttk.Entry(card, show="•", font=self.font(15), width=1, takefocus=True,
                                   style="Connect.TEntry")
        self.key_entry.grid(row=3, column=0, sticky="ew", pady=(p(7), 0))
        self.key_link = tk.Button(
            card, text="获取豆包语音 API Key  ↗  console.volcengine.com",
            command=lambda: self.app.open_external(VOLC_KEY_URL),
            font=(FONT, -p(13), "underline"), fg=TEAL, bg=PAPER,
            activeforeground=FOREST, activebackground=TINT, cursor="hand2", takefocus=True,
            relief="flat", bd=0, padx=0, pady=0, highlightthickness=1,
            highlightbackground=PAPER, highlightcolor=TEAL)
        self.key_link.grid(row=4, column=0, sticky="w", pady=(p(6), 0))
        storage = tk.Frame(card, bg=PAPER)
        storage.grid(row=5, column=0, sticky="ew", pady=(p(7), 0))
        self.remember_key_check = ttk.Checkbutton(
            storage, text="在这台电脑记住 API Key", command=self._toggle_key_storage,
            style="Connect.TCheckbutton", takefocus=True)
        self.remember_key_check.pack(side="left")
        self.save_key_button = ttk.Button(storage, text="保存", command=self.app.save_api_key,
                                          style="Connect.TButton", width=-1, takefocus=True)
        self.save_key_button.pack(side="left", padx=(p(10), 0))
        self.key_test_button = ttk.Button(storage, text="测试连接", command=self.app.test_api_connection,
                                          style="Connect.TButton", width=-1, takefocus=True)
        self.key_test_button.pack(side="left", padx=(p(6), 0))
        self.key_note = self._label(card, size=13, color=MUTED, wraplength=p(420))
        self.key_note.grid(row=6, column=0, sticky="ew", pady=(p(4), 0))
        connection = tk.Frame(card, bg=TINT, padx=p(8), pady=p(5))
        connection.grid(row=7, column=0, sticky="ew", pady=(p(8), 0))
        connection.columnconfigure(1, weight=1)
        self._label(connection, "服务连接", 13, True).grid(row=0, column=0, sticky="nw", padx=(0, p(10)))
        self.key_test_status = self._label(connection, size=13, color=INK, wraplength=p(325),
                                           textvariable=self.app.connection_status)
        self.key_test_status.grid(row=0, column=1, sticky="ew")
        self.voice_label = self._label(card, "我的复刻音色 ID（可选）", 15, True)
        self.voice_label.grid(row=8, column=0, sticky="w", pady=(p(13), 0))
        self.voice_entry = ttk.Entry(card, textvariable=self.app.speaker_id, font=self.font(15),
                                     width=1, style="Connect.TEntry", takefocus=True)
        self.voice_entry.grid(row=9, column=0, sticky="ew", pady=(p(7), 0))
        self.voice_hint = self._label(
            card, "留空即可用你的实时音色播报译文。已有豆包声音复刻 2.0 音色时可填入 ID。",
            13, color=MUTED, wraplength=p(420))
        self.voice_hint.grid(row=10, column=0, sticky="w", pady=(p(6), 0))

    def _audio_page(self, page):
        p = self.px
        card = self._card(page, 0, pady=11)
        card.columnconfigure(0, weight=1)
        heading = tk.Frame(card, bg=PAPER)
        heading.grid(row=0, column=0, sticky="ew", pady=(0, p(5)))
        heading.columnconfigure(0, weight=1)
        self._label(heading, "本机音频线路", 17, True).grid(row=0, column=0, sticky="w")
        self._button(heading, "刷新设备", self.app.refresh).grid(row=0, column=1)

        routes = tk.Frame(card, bg=PAPER)
        routes.grid(row=1, column=0, sticky="ew")
        routes.columnconfigure(2, weight=1)
        captions = ("我的麦克风", "发出的译音", "对方的声音", "我的耳机")
        for index, caption in enumerate(captions):
            row = index if index < 2 else index + 1
            if index in (0, 2):
                tag = self._label(routes, "发给客户" if index == 0 else "播到耳机", 12, True,
                                  color="#4C6741" if index == 0 else "#925F38")
                tag.configure(bg="#E7EEDC" if index == 0 else "#F7EBDD", padx=p(7), pady=p(3))
                tag.grid(row=row, column=0, rowspan=2, sticky="w", padx=(0, p(10)))
            self._label(routes, caption, 14, color=SECONDARY).grid(
                row=row, column=1, sticky="w", padx=(0, p(10)))
            combo = ttk.Combobox(routes, state="readonly", width=1, font=self._device_font,
                                 style="Device.Connect.TCombobox", height=9, takefocus=True)
            combo.configure(postcommand=lambda box=combo: self._size_device_list(box))
            combo.grid(row=row, column=2, sticky="ew", pady=p(3))
            self.selectors.append(combo)
        tk.Frame(routes, bg=LINE, height=1).grid(row=2, column=0, columnspan=3,
                                                 sticky="ew", pady=p(4))

        actions = tk.Frame(card, bg=PAPER)
        actions.grid(row=2, column=0, sticky="ew", pady=(p(9), 0))
        for column, (title, action) in enumerate((
                ("配置声卡", self.app.prepare_audio), ("测试耳机", lambda: self.app.tone(3)),
                ("测试通话麦克风", lambda: self.app.tone(1)))):
            self._button(actions, title, action).grid(row=0, column=column, padx=(0, p(5)))
        actions.columnconfigure(3, weight=1)
        self.mix_check = ttk.Checkbutton(actions, text="开始时配置声卡", variable=self.app.auto_mix,
                                         style="Connect.TCheckbutton", takefocus=True)
        self.mix_check.grid(row=0, column=3, sticky="e")

        external = self._card(page, 1, bg=TINT, pady=10)
        external.columnconfigure(0, weight=1, uniform="device")
        external.columnconfigure(1, weight=1, uniform="device")
        self._label(external, "在通话软件中选择", 15, True).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, p(5)))
        for column, (device, name) in enumerate((("扬声器", "Voicemeeter Input"),
                                                 ("麦克风", "Voicemeeter Out B2"))):
            pair = tk.Frame(external, bg=TINT)
            pair.grid(row=1, column=column, sticky="w")
            self._label(pair, device, 13, color=SECONDARY).pack(side="left", padx=(0, p(7)))
            self._label(pair, name, 14, True).pack(side="left")
        self.audio_status = self._label(page, size=13, color=SECONDARY,
                                        textvariable=self.app.status, wraplength=p(480))
        self.audio_status.grid(row=2, column=0, sticky="w")

    def _speaker_page(self, page):
        p = self.px
        card = self._card(page, 0, padx=18, pady=14)
        card.columnconfigure(0, weight=1)
        self.speaker_check = ttk.Checkbutton(
            card, text="只翻译我的声音", variable=self.app.voice_only, command=self.app.toggle_voice_only,
            style="Speaker.Connect.TCheckbutton", takefocus=True)
        self.speaker_check.grid(row=0, column=0, sticky="w")
        self.speaker_intro = self._label(
            card, "开启后，声桥在本机筛选你的麦克风，客户的声音照常译成中文。两个人同时说话时，同事的声音仍可能混入。",
            13, color=SECONDARY, wraplength=p(480))
        self.speaker_intro.grid(row=1, column=0, sticky="w", pady=(p(5), p(14)))

        self._label(card, "录入声纹", 15, True).grid(row=2, column=0, sticky="w")
        self.speaker_instructions = self._label(
            card, "现场录入时请独自朗读约 10 秒。也可以在家用 iPhone「语音备忘录」录 15–20 秒自己的说话声，再导入 M4A、WAV 或 MP3。",
            13, color=SECONDARY, wraplength=p(480))
        self.speaker_instructions.grid(row=3, column=0, sticky="w", pady=(p(5), p(8)))
        self.speaker_sample = self._label(
            card, "您好，很高兴和您通话。我想先了解您需要的产品和数量，再一起确认交货时间。您方便的时候，我们也可以谈谈运输安排。",
            14, wraplength=p(475))
        self.speaker_sample.configure(bg=TINT, padx=p(9), pady=p(7))
        self.speaker_sample.grid(row=4, column=0, sticky="ew")

        actions = tk.Frame(card, bg=PAPER)
        actions.grid(row=5, column=0, sticky="w", pady=(p(10), 0))
        self.speaker_record = ttk.Button(actions, text="录入我的声音", command=self.app.record_voice,
                                         style="Connect.TButton", takefocus=True)
        self.speaker_record.pack(side="left")
        self.speaker_import = ttk.Button(actions, text="导入录音文件", command=self.app.import_voice,
                                         style="Connect.TButton", takefocus=True)
        self.speaker_import.pack(side="left", padx=(p(7), 0))
        self.speaker_remove = ttk.Button(actions, text="删除声纹", command=self.app.remove_voice,
                                         style="Connect.TButton", takefocus=True)
        self.speaker_remove.pack(side="left", padx=(p(7), 0))
        self.speaker_status = self._label(card, size=14, bold=True, color=TEAL,
                                          textvariable=self.app.voice_status, wraplength=p(480))
        self.speaker_status.grid(row=6, column=0, sticky="w", pady=(p(8), 0))
        self.speaker_privacy = self._label(card, "声桥在本机提取并保存声纹。导入的原始录音会保留在你选择的位置。",
                                           12, color=MUTED, wraplength=p(480))
        self.speaker_privacy.grid(row=7, column=0, sticky="w", pady=(p(4), 0))
        self.update_voice_controls(busy=False, has_profile=False)

    def update_voice_controls(self, busy, has_profile):
        self.speaker_import.configure(state="disabled" if busy else "normal")
        self.speaker_record.configure(state="disabled" if busy else "normal",
                                      text="重新录入" if has_profile else "录入我的声音")
        state = "normal" if has_profile and not busy else "disabled"
        self.speaker_check.configure(state=state)
        self.speaker_remove.configure(state=state)

    def _quota_page(self, page):
        p = self.px
        quota = self.app.quota
        card = self._card(page, 0, padx=17, pady=12)
        card.columnconfigure(0, weight=1)
        heading = tk.Frame(card, bg=PAPER)
        heading.grid(row=0, column=0, sticky="ew")
        heading.columnconfigure(0, weight=1)
        self._label(heading, "火山引擎额度", 18, True).grid(row=0, column=0, sticky="w")
        ttk.Button(heading, text="官方控制台 ↗", command=self.app.open_quota_console,
                   style="Connect.TButton").grid(row=0, column=1, padx=(0, p(6)))
        self.quota_refresh = ttk.Button(heading, text="刷新额度", command=quota.refresh,
                                        style="Connect.TButton")
        self.quota_refresh.grid(row=0, column=2)

        options = tk.Frame(card, bg=PAPER)
        options.grid(row=1, column=0, sticky="ew", pady=(p(7), 0))
        options.columnconfigure(3, weight=1)
        self._label(options, "查询内容", 13, True).grid(row=0, column=0, padx=(0, p(6)))
        self.quota_mode_box = ttk.Combobox(
            options, textvariable=quota.mode, values=("同传资源包", "账户可用余额"),
            state="readonly", width=12, font=self.font(14), style="Connect.TCombobox")
        self.quota_mode_box.grid(row=0, column=1, sticky="w")
        self.quota_project_label = self._label(options, "项目", 13, True)
        self.quota_project_label.grid(row=0, column=2, padx=(p(15), p(6)))
        self.quota_project_entry = ttk.Entry(options, textvariable=quota.project, width=1,
                                             font=self.font(14), style="Connect.TEntry")
        self.quota_project_entry.grid(row=0, column=3, sticky="ew")
        self.quota_pack_row = tk.Frame(card, bg=PAPER)
        self.quota_pack_row.grid(row=2, column=0, sticky="ew", pady=(p(6), 0))
        self.quota_pack_row.columnconfigure(1, weight=1)
        self._label(self.quota_pack_row, "资源包", 13, True).grid(row=0, column=0, padx=(0, p(6)))
        self.quota_package_box = ttk.Combobox(
            self.quota_pack_row, textvariable=quota.choice, state="disabled", width=1,
            font=self.font(14), style="Connect.TCombobox")
        self.quota_package_box.grid(row=0, column=1, sticky="ew")
        self.quota_package_box.bind("<<ComboboxSelected>>", quota.select)
        self.quota_result = self._label(card, size=17, bold=True, color=TEAL,
                                        textvariable=quota.detail, wraplength=p(480))
        self.quota_result.grid(row=3, column=0, sticky="w", pady=(p(8), 0))
        self.quota_status_label = self._label(card, size=13, color=SECONDARY,
                                              textvariable=quota.status, wraplength=p(480))
        self.quota_status_label.grid(row=4, column=0, sticky="w", pady=(p(2), 0))
        self.quota_usage_label = self._label(card, size=13, color=SECONDARY,
                                             textvariable=quota.usage_caption, wraplength=p(480))
        self.quota_usage_label.grid(row=5, column=0, sticky="w", pady=(p(3), 0))

        tk.Frame(card, bg=LINE, height=1).grid(row=6, column=0, sticky="ew", pady=p(9))
        credentials = tk.Frame(card, bg=PAPER)
        credentials.grid(row=7, column=0, sticky="ew")
        credentials.columnconfigure((0, 1), weight=1, uniform="quota-keys")
        self._label(credentials, "查询授权（选填）", 15, True).grid(row=0, column=0, sticky="w")
        tk.Button(credentials, text="获取查询密钥 ↗", command=self.app.open_quota_keys,
                  font=(FONT, -p(13), "underline"), fg=TEAL, bg=PAPER, activeforeground=FOREST,
                  activebackground=TINT, cursor="hand2", bd=0, padx=0, pady=0,
                  highlightthickness=1, highlightbackground=PAPER,
                  highlightcolor=TEAL).grid(row=0, column=1, sticky="e")
        self._label(credentials, "Access Key ID", 13).grid(row=1, column=0, sticky="w", pady=(p(5), 0))
        self._label(credentials, "Secret Access Key", 13).grid(row=1, column=1, sticky="w", pady=(p(5), 0))
        self.quota_ak_entry = ttk.Entry(credentials, textvariable=quota.ak, width=1, font=self.font(13),
                                        style="Connect.TEntry")
        self.quota_ak_entry.grid(row=2, column=0, sticky="ew", padx=(0, p(9)), pady=(p(3), 0))
        self.quota_sk_entry = ttk.Entry(credentials, textvariable=quota.sk, width=1, show="•",
                                        font=self.font(13), style="Connect.TEntry")
        self.quota_sk_entry.grid(row=2, column=1, sticky="ew", pady=(p(3), 0))
        footer = tk.Frame(card, bg=PAPER)
        footer.grid(row=8, column=0, sticky="ew", pady=(p(6), 0))
        footer.columnconfigure(0, weight=1)
        self.quota_credential_hint = self._label(
            footer, "通话只需翻译 API Key。上面两项仅用于查询额度，请使用有查询权限的 IAM 密钥。查询密钥仅在本次使用。",
            12, color=MUTED, wraplength=p(360))
        self.quota_credential_hint.grid(row=0, column=0, sticky="w")
        self.quota_service_button = ttk.Button(footer, text="填写翻译 API Key", command=self._focus_service_key,
                                               style="Connect.TButton", width=-1, takefocus=True)
        self.quota_service_button.grid(row=0, column=1, sticky="e", padx=(p(7), 0))
        quota.mode.trace_add("write", self._show_quota_fields)
        self._show_quota_fields()

    def _show_quota_fields(self, *_):
        packages = self.app.quota.mode.get() == "同传资源包"
        for widget in (self.quota_project_label, self.quota_project_entry):
            if packages:
                widget.grid()
            else:
                widget.grid_remove()
        if packages and self.quota_package_box.cget("values"):
            self.quota_pack_row.grid()
        else:
            self.quota_pack_row.grid_remove()

    def quota_choices(self, labels):
        labels = tuple(labels)
        self.quota_package_box.configure(values=labels, state="readonly" if len(labels) > 1 else "disabled")
        self._show_quota_fields()

    def quota_loading(self, busy):
        self.quota_refresh.configure(text="正在查询…" if busy else "刷新额度",
                                     state="disabled" if busy else "normal")

    def _button(self, parent, text, action):
        button = ttk.Button(parent, text=text, command=action, style="Connect.TButton",
                            width=-1, takefocus=True)
        self.buttons.append(button)
        return button

    def _size_device_list(self, combo):
        # Tk allows a combobox popup to extend beyond the width of its entry.
        # Keep it within the app window, including on a secondary monitor.
        p = self.px
        choices = combo.cget("values")
        required = max((self._device_font.measure(item) for item in choices), default=0) + p(34)
        window = self.winfo_toplevel()
        width = combo.winfo_width()
        extra = max(0, min(required, window.winfo_width() - p(16)) - width)
        space_right = max(0, window.winfo_rootx() + window.winfo_width() - p(8) -
                          combo.winfo_rootx() - width)
        self._style.configure("Device.Connect.TCombobox",
                              postoffset=(-max(0, extra - space_right), 0, extra, 0))

    def provider_changed(self):
        provider = self.app.provider.get()
        self.key_entry.configure(textvariable=self.app.keys[provider])
        self.remember_key_check.configure(variable=self.app.remember_keys[provider])
        self.key_note.configure(textvariable=self.app.key_notes[provider])
        self.update_key_controls(self.app.phase != "idle")
        uses_voice_id = provider == self._voice_provider
        self.app.home.set_quota_visible(uses_voice_id)
        self.key_label.configure(text="豆包语音 API Key" if uses_voice_id else "OpenAI API Key")
        for widget in (self.key_link, self.voice_label, self.voice_entry, self.voice_hint):
            if uses_voice_id:
                widget.grid()
            else:
                widget.grid_remove()

    def _toggle_key_storage(self):
        self.app.toggle_key_storage()
        self.update_key_controls(self.app.phase != "idle")

    def update_key_controls(self, busy=False):
        self.remember_key_check.configure(state="disabled" if busy else "normal")
        can_save = not busy and self.app.remember_keys[self.app.provider.get()].get()
        self.save_key_button.configure(state="normal" if can_save else "disabled")
        testing = self.app.connection_busy
        can_test = not busy and not testing and bool(self.app.keys[self.app.provider.get()].get().strip())
        self.key_test_button.configure(text="测试中…" if testing else "测试连接",
                                       state="normal" if can_test else "disabled")

    def _focus_service_key(self):
        self.select_tab("service")
        self.key_entry.focus_set()

    def _focus_tab(self, name):
        self.select_tab(name)
        self.tab_buttons[name].focus_set()
        return "break"

    def select_tab(self, name):
        if name not in self.pages:
            raise ValueError(f"Unknown settings tab {name!r}")
        for tab, page in self.pages.items():
            active = tab == name
            if active:
                page.grid()
            else:
                page.grid_remove()
            self.tab_buttons[tab].configure(
                bg=FOREST if active else CANVAS, fg=PAPER if active else SECONDARY,
                activebackground=TEAL if active else TINT, activeforeground=PAPER if active else INK,
                highlightbackground=FOREST if active else LINE)

    def _resize(self, event):
        p = self.px
        compact = event.width < p(680) or event.height < p(565)
        margin = p(20 if compact else 30)
        if self._compact != compact:
            self._compact = compact
            self.header.grid_configure(padx=margin, pady=(p(17 if compact else 26), 0))
            self.tab_bar.grid_configure(padx=margin, pady=(p(10), p(10)) if compact else (p(16), p(14)))
            self.body.grid_configure(padx=margin, pady=(0, p(12 if compact else 16)))
        text_width = max(p(160), event.width - margin * 2 - p(44))
        for label in (self.key_note, self.voice_hint, self.speaker_intro, self.speaker_instructions,
                      self.speaker_status, self.speaker_privacy, self.quota_result,
                      self.quota_status_label, self.quota_usage_label):
            label.configure(wraplength=text_width)
        self.key_test_status.configure(wraplength=max(p(110), text_width - p(78)))
        self.quota_credential_hint.configure(
            wraplength=max(p(140), text_width - self.quota_service_button.winfo_reqwidth() - p(7)))
        self.speaker_sample.configure(wraplength=max(p(140), text_width - p(18)))
        self.audio_status.configure(wraplength=max(p(160), event.width - margin * 2))
