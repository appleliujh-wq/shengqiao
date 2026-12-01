"""Nonmodal first-use guide in the workbench's navigation rail."""

import tkinter as tk

from workbench import LIME, RAIL


class TutorialView(tk.Frame):
    def __init__(self, parent, home, *, on_start, on_skip, on_back, on_next, on_finish):
        super().__init__(home.sidebar, bg=RAIL)
        self.brand = home.sidebar.grid_slaves(row=0, column=0)[0]
        self.on_start, self.on_next, self.on_finish = on_start, on_next, on_finish
        self.px = p = home.px
        self._width = 0
        self.columnconfigure(0, weight=1)

        content = tk.Frame(self, bg=RAIL)
        content.grid(row=0, column=0, sticky="ew", padx=p(12), pady=(p(16), p(10)))
        content.columnconfigure(0, weight=1)
        heading = tk.Frame(content, bg=RAIL)
        heading.grid(row=0, column=0, sticky="ew", pady=(0, p(7)))
        tk.Label(heading, text="新手教程", bg=RAIL, fg=LIME, font=home.font(13, True),
                 bd=0, padx=0, pady=0).pack(side="left")
        self.count = tk.Label(heading, bg=RAIL, fg="#B8CBC2", font=home.font(12),
                              bd=0, padx=0, pady=0)
        self.count.pack(side="right")
        tk.Frame(content, height=max(1, p(1)), bg="#35564B").grid(row=1, column=0, sticky="ew")
        self.title = tk.Label(content, bg=RAIL, fg="#F1F7EE", font=home.font(17, True),
                              bd=0, padx=0, pady=0, anchor="w", justify="left")
        self.title.grid(row=2, column=0, sticky="ew", pady=(p(9), p(5)))
        self.instruction = tk.Label(content, bg=RAIL, fg="#DBE7DF", font=home.font(14),
                                    bd=0, padx=0, pady=0, anchor="w", justify="left")
        self.instruction.grid(row=3, column=0, sticky="ew")

        def button(frame, text, command, primary=False):
            bg = LIME if primary else RAIL
            btn = tk.Button(
                frame, text=text, command=command, bg=bg, fg=RAIL if primary else "#DFEADF",
                activebackground="#D5F7A6" if primary else "#2C5145",
                activeforeground=RAIL if primary else "#FFFFFF",
                font=home.font(14 if primary else 13, primary), relief="flat", overrelief="flat",
                highlightthickness=1, highlightbackground=bg, highlightcolor="#64BDB4",
                bd=0, padx=p(5), pady=p(3), cursor="hand2", takefocus=True)

            def enter(_):
                btn.invoke()
                return "break"

            btn.bind("<Return>", enter)
            return btn

        self.primary_button = button(content, "跟着教程", on_start, True)
        self.primary_button.grid(row=4, column=0, sticky="ew", pady=(p(11), p(3)))
        secondary = tk.Frame(content, bg=RAIL)
        secondary.grid(row=5, column=0, sticky="ew")
        secondary.columnconfigure(0, weight=1)
        self.back_button = button(secondary, "上一步", on_back)
        self.back_button.grid(row=0, column=0, sticky="w")
        self.skip_button = button(secondary, "跳过", on_skip)
        self.skip_button.grid(row=0, column=1, sticky="e")
        self._wrap(int(home.sidebar.cget("width")))
        self.bind("<Configure>", lambda event: self._wrap(event.width))

    def _wrap(self, width):
        if width <= 1 or width == self._width:
            return
        self._width = width
        wrap = max(self.px(40), width - self.px(24))
        self.title.configure(wraplength=wrap)
        self.instruction.configure(wraplength=wrap)

    def _show(self):
        self.brand.grid_remove()
        self.grid(row=0, column=0, sticky="ew")

    def show_welcome(self):
        self.count.configure(text="")
        self.title.configure(text="第一次用声桥？")
        self.instruction.configure(text="跟着教程连接耳机、设置翻译，再试一试通话线路。跳过后也能从左栏重新打开。")
        self.primary_button.configure(text="跟着教程", command=self.on_start)
        self.back_button.grid_remove()
        self._show()
        self.primary_button.focus_set()

    def show_step(self, number, total, title, instruction):
        self.count.configure(text=f"{number} / {total}")
        self.title.configure(text=title)
        self.instruction.configure(text=instruction)
        last = number == total
        self.primary_button.configure(text="完成" if last else "下一步",
                                      command=self.on_finish if last else self.on_next)
        self.back_button.grid()
        self._show()

    def hide(self):
        self.grid_remove()
        self.brand.grid()
