"""The first-call walkthrough uses the same pages and controls as a normal call."""

from tkinter import messagebox

from tutorial_state import TutorialState
from tutorial_view import TutorialView


STEPS = (
    ("service", "接入翻译服务",
     "选好翻译服务，粘贴自己的 API Key。希望下次自动填入，就勾选「在这台电脑记住 API Key」并点「保存」。"),
    ("audio", "试一下耳机",
     "把带麦克风的耳机接到电脑，核对「我的麦克风」和「我的耳机」，然后点「测试耳机」听提示音。"),
    ("channels", "选择通话方式",
     "在对应页签打开 WhatsApp、阿里巴巴国际站消息中心，或用「普通电话」连接自己的网络电话账户。"),
    ("channels", "检查双向线路",
     "点「测试本机线路」，等两路都通过。用 WhatsApp 或国际站时，也请看上方的自动配置结果。"),
    ("home", "开始第一次通话",
     "选好「客户语言」，点「开始翻译」，连接后再拨电话。双方各说一句确认听到译音。结束时先挂电话，再点「结束翻译」。"),
)


class FirstCallTutorial:
    def __init__(self, app, path=None):
        self.app = app
        self.state = TutorialState(path)
        self.step = None
        self.view = TutorialView(
            app.root, app.home, on_start=lambda: self.go(0), on_skip=lambda: self.dismiss("skipped"),
            on_back=self.back, on_next=self.next, on_finish=lambda: self.dismiss("completed"),
        )

    def offer(self):
        if self.state.should_offer():
            self.open()

    def open(self):
        if self.step is None:
            self.view.show_welcome()
        else:
            self.go(self.step)

    def go(self, index):
        if not 0 <= index < len(STEPS):
            return
        self.step = index
        page, title, instruction = STEPS[index]
        if page == "channels":
            self.app.show_channels()
        elif page == "home":
            self.app.show_home()
            if self.app.channels.active_tab == "alibaba":
                instruction = "选好「客户语言」并点「开始翻译」。连接后点国际站客户聊天右上角的电话，双方各说一句。结束时先挂断，再结束翻译。"
        else:
            self.app.show_settings(page)
        self.view.show_step(index + 1, len(STEPS), title, instruction)

    def back(self):
        if self.step == 0:
            self.step = None
            self.view.show_welcome()
        elif self.step is not None:
            self.go(self.step - 1)

    def next(self):
        if self.step is not None:
            self.go(self.step + 1)

    def dismiss(self, outcome):
        saved = self.state.dismiss(outcome)
        self.step = None
        self.view.hide()
        if not saved:
            messagebox.showwarning("新手教程", "本次已关闭教程。电脑未能保存这个选择，下次打开时可能会再提示。",
                                   parent=self.app.root)
