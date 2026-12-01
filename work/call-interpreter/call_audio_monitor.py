"""Run the selected calling application's device checks off the Tk thread."""

import queue
import threading
import winreg

from whatsapp_routing import AlibabaRouter, WhatsAppRouter


_PREFERENCES = r"Software\Shengqiao"
_CHANNELS = ("whatsapp", "alibaba", "phone")


def last_channel():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PREFERENCES) as key:
            value = winreg.QueryValueEx(key, "CallChannel")[0]
            if value in _CHANNELS:
                return value
    except OSError:
        pass
    return "whatsapp"


class CallAudioMonitor:
    def __init__(self, publish, factories=None, *, remember_channel=False):
        self.publish = publish
        self.factories = factories if factories is not None else {"whatsapp": WhatsAppRouter, "alibaba": AlibabaRouter}
        self.remember_channel = remember_channel
        self.selection = (last_channel() if remember_channel else "whatsapp", 0)
        self.commands = queue.Queue()
        self.thread = None

    def select(self, channel):
        previous, revision = self.selection
        if previous != channel:
            self.selection = (channel, revision + 1)
            if self.remember_channel and channel in _CHANNELS:
                try:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _PREFERENCES) as key:
                        winreg.SetValueEx(key, "CallChannel", 0, winreg.REG_SZ, channel)
                except OSError:
                    pass  # Restricted Windows accounts can still use the selection for this run.
            self.check()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name="Call audio")
            self.thread.start()
            self.check()

    def check(self):
        if self.thread is not None:
            self.commands.put(("check", self.selection))

    def open(self):
        self.start()
        self.commands.put(("open", self.selection))

    def warm_browser(self):
        self.start()
        self.commands.put(("warm", self.selection))

    def confirm_browser(self):
        self.start()
        self.commands.put(("confirm", self.selection))

    def close(self):
        if self.thread is not None:
            self.select(None)
            self.commands.put(("stop", self.selection))

    def _run(self):
        routers = {}
        previous = None
        timeout = None
        while True:
            try:
                command, selection = self.commands.get(timeout=timeout)
            except queue.Empty:
                command, selection = "check", self.selection
            if command == "stop":
                return
            channel, _ = selection
            if selection != self.selection:
                continue
            if channel not in self.factories:
                timeout = None
                continue
            try:
                if channel not in routers:
                    routers[channel] = self.factories[channel]()
                router = routers[channel]
                if command == "open":
                    status = router.open()
                elif command == "warm":
                    status = router.warm_browser()
                elif command == "confirm" and channel == "alibaba":
                    status = router.confirm_browser()
                else:
                    status = router.reconcile()
                state, message = status.state, status.text
                if command in ("open", "warm") and state == "waiting":
                    timeout = 0.4
                elif channel == "alibaba":
                    # Its separate call process can appear after the chat window is ready.
                    timeout = 2
                else:
                    timeout = 12 if state == "ready" else 3 if state == "needs_audio" else 5
            except Exception as exc:
                message = f"自动配置暂未完成。{exc}" if str(exc) else "自动配置暂未完成，稍后会重试。"
                state, timeout = "error", 5
            result = (selection, state, message)
            if selection == self.selection and result != previous:
                self.publish(("channel_route", message, selection, state))
                previous = result
