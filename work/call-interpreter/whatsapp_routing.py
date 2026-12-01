"""Identify the chosen calling application and verify both Windows audio routes."""

from dataclasses import dataclass
from pathlib import Path
import threading
import time

from whatsapp_windows import Desktop, same_image


@dataclass(frozen=True)
class RouteStatus:
    state: str  # waiting / needs_confirmation / needs_audio / ambiguous / ready / error
    text: str


_AUDIO_PAGE = Path(__file__).with_name("whatsapp-audio.html")


def _descends(pid, root, parents):
    seen = set()
    while pid and pid not in seen:
        if pid == root:
            return True
        seen.add(pid)
        pid = parents.get(pid)
    return False


class _CallRouter:
    """All automatic checks run without launching an application or starting a call."""

    def __init__(self, desktop=None, policy=None, clock=time.monotonic):
        self.desktop = desktop or self.desktop_factory()
        if policy is None:
            import windows_app_audio as policy
        self.policy = policy
        self.clock = clock
        self._previous = None
        self._previous_start = None
        self._verified = None
        self._opened = ""
        self._launch_until = 0
        self._lock = threading.Lock()
        self.waiting = RouteStatus("waiting", f"打开{self.service}，或切到它的聊天页，声桥会检查通话设备。")
        self.ambiguous = RouteStatus("ambiguous", f"检测到多个{self.service}窗口。请切到要通话的那个窗口。")

    def _choose(self, windows, previous=None, opened=""):
        confirmed = [w for w in windows if getattr(w, self.target_field)]
        calls = [w for w in confirmed if self.distinct_call_client and w.call_window]
        if calls:
            # A native call dialog owns the actual media independently of the inbox.
            focused = next((w for w in calls if w.foreground), None)
            if focused:
                return focused, None
            return (calls[0], None) if len({w.pid for w in calls}) == 1 else (None, self.ambiguous)
        focused = next((w for w in confirmed if w.foreground), None)
        if focused:
            return focused, None
        if previous:
            known = next((w for w in (*confirmed, *windows)
                          if w.pid == previous.pid and same_image(w.path, previous.path)), None)
            if known:
                return known, None
        if len({w.pid for w in confirmed}) > 1:
            return None, self.ambiguous
        if confirmed:
            return confirmed[0], None
        if opened:
            launched = [w for w in windows if not w.desktop and same_image(w.path, opened)]
            if len({w.pid for w in launched}) == 1:
                return self._unmatched_launch(launched[0])
            if launched:
                return None, RouteStatus("ambiguous", "同一浏览器有多个独立进程。请切到能识别的聊天页，或关闭其他浏览器实例后重试。")
        return None, self.waiting

    def _prior(self):
        if self._previous and self._previous_start and self.desktop.lifetime(self._previous.pid) == self._previous_start:
            return self._previous
        return None

    def _remember(self, target):
        self._previous = target
        self._previous_start = self.desktop.lifetime(target.pid) if target else None

    def _audio_processes(self, target, windows):
        sessions = self.policy.audio_session_pids() - {target.pid}
        if not sessions:
            return set(), set(), set()
        parents = self.desktop.parents()
        descendants = {pid for pid in sessions if _descends(pid, target.pid, parents)}
        dedicated = set()
        if self.distinct_call_client and target.desktop:
            # The native Alibaba calling client can be launched outside the inbox's process tree.
            dedicated = {pid for pid in sessions if self.desktop.dedicated_call_audio(target, pid, parents, windows)}
        related = dedicated | {pid for pid in descendants if self.desktop.same_audio_app(target, pid)}
        return related, dedicated, descendants - related

    def _launch(self):
        browser = self.desktop.default_browser()
        self.desktop.launch()
        return browser

    def _unmatched_launch(self, win):
        return win, None

    def open(self):
        """Focus the inbox or request the official platform only after an explicit click."""
        with self._lock:
            try:
                windows = self.desktop.windows()
                target, reason = self._choose([w for w in windows if getattr(w, self.target_field)], self._prior())
                if reason == self.ambiguous:
                    return reason
                if target:
                    self._remember(target)
                    if self.desktop.focus(target):
                        return RouteStatus("waiting", f"已切到 {target.label}，正在检查{self.service}通话设备。")
                    return RouteStatus("waiting", f"已找到 {target.label}，请切到{self.service}聊天页。")
                self._opened = self._launch()
                self._launch_until = self.clock() + 60
                self._remember(None)
                return RouteStatus("waiting", f"已请求打开{self.service}，正在等待窗口。")
            except (OSError, RuntimeError) as exc:
                return RouteStatus("error", f"打开{self.service}失败。{exc}")

    def warm_browser(self):
        """Open the bundled audio activation page only after the user asks for it."""
        with self._lock:
            try:
                windows = self.desktop.windows()
                target, reason = self._choose(windows, self._prior())
                if not target:
                    return reason
                if target.desktop:
                    return RouteStatus("waiting", f"请在{self.service}客户端播放一段语音或带声音的视频，让 Windows 识别音频设备。")
                if not _AUDIO_PAGE.is_file():
                    return RouteStatus("error", f"未找到随包的声音启用页。请在{self.service}播放一段语音或带声音的视频。")
                self.desktop.launch_audio_page(target, windows, _AUDIO_PAGE)
                self._remember(target)
                return RouteStatus("waiting", f"请在 {target.label} 刚打开的页面点「启用声音」，然后切回{self.service}。")
            except (OSError, RuntimeError) as exc:
                return RouteStatus("error", f"启用浏览器声音遇到问题：{exc}")

    def reconcile(self):
        with self._lock:
            try:
                opened = self._opened if self.clock() <= self._launch_until else ""
                windows = self.desktop.windows()
                target, reason = self._choose(windows, self._prior(), opened)
                if not target:
                    self._remember(None)
                    self._verified = None
                    return reason
                if not same_image(self.desktop.process_path(target.pid), target.path):
                    return self.waiting
                self._remember(target)
                if self._previous_start is None:
                    return self.waiting
                identity = (target.pid, self._previous_start)
                self._opened = ""
                native_international = self.distinct_call_client and target.desktop
                related, dedicated, unidentified = self._audio_processes(target, windows)
                verified = set()
                child_pending = False
                for pid in [target.pid, *sorted(related)]:
                    try:
                        self.policy.route_app(pid)
                        verified.add(pid)
                    except self.policy.AudioIdentityPending:
                        # Chromium can attribute its only routable session to an audio utility child.
                        if pid != target.pid:
                            child_pending = True
                if not same_image(self.desktop.process_path(target.pid), target.path) or self._prior() is None:
                    return self.waiting
                if self.distinct_call_client and unidentified:
                    return RouteStatus("waiting", "国际站窗口还有尚未识别的音频进程。请打开音量混合器，检查实际发声的通话程序。")
                if not verified or child_pending:
                    if not related and self._verified == identity:
                        return RouteStatus("waiting", f"上次已确认 {target.label} 的通话设备。当前音频空闲，下次发声时声桥会自动复核。")
                    if target.desktop:
                        if native_international and (target.call_window or dedicated):
                            return RouteStatus("waiting", "已找到国际站通话窗口。等待 Windows 建立音频会话后将自动配置。")
                        return RouteStatus("waiting", f"已找到 {target.label}。播放一段语音或带声音的视频后，声桥会自动检查设备。")
                    return RouteStatus("needs_audio", f"已找到 {target.label}。点「启用浏览器声音」，或在{self.service}播放一段语音，声桥随后会自动配置。")
                if not native_international or target.call_window or verified - dedicated:
                    self._verified = identity
                if native_international and not (target.call_window or dedicated):
                    return RouteStatus("waiting", "已确认国际站工作台的音频设备。通话程序出现后，声桥会单独检查它的麦克风和扬声器。")
                label = "国际站通话程序" if native_international else target.label
                return RouteStatus("ready", f"Windows 已确认 {label} 的扬声器为 Voicemeeter Input，麦克风为 Out B2。")
            except (OSError, RuntimeError) as exc:
                return RouteStatus("error", f"暂未完成自动配置：{exc}")


class WhatsAppRouter(_CallRouter):
    service = "WhatsApp"
    target_field = "whatsapp"
    desktop_factory = Desktop
    distinct_call_client = False


class AlibabaRouter(_CallRouter):
    service = "国际站"
    target_field = "alibaba"
    distinct_call_client = True

    def _launch(self):
        self._confirmation = None
        mode, path = self.desktop.launch()
        return path if mode == "browser" else ""

    def _unmatched_launch(self, win):
        started = self.desktop.lifetime(win.pid)
        if not started or not same_image(win.path, self.desktop.process_path(win.pid)):
            return None, self.waiting
        candidate = (win.pid, started)
        if self._confirmation is not None and self._confirmation != candidate:
            self._opened = ""
            return None, RouteStatus("waiting", "浏览器进程已更换。请重新打开国际站消息中心。")
        self._confirmation = candidate
        return None, RouteStatus("needs_confirmation", f"已请求 {win.label} 打开消息中心。看到国际站聊天页后，请点「确认此浏览器」。")

    def confirm_browser(self):
        """Bind an otherwise unrecognizable tab only to the browser the user just opened."""
        with self._lock:
            try:
                if not self._opened or self.clock() > self._launch_until:
                    return RouteStatus("waiting", "请重新打开国际站消息中心，再确认通话使用的浏览器。")
                windows = self.desktop.windows()
                if any(w.alibaba for w in windows):
                    return RouteStatus("waiting", "已识别国际站窗口，正在检查通话设备。")
                matches = [w for w in windows if not w.desktop and same_image(w.path, self._opened)]
                if len({w.pid for w in matches}) != 1:
                    self._confirmation = None
                    return self.ambiguous if matches else self.waiting
                win = matches[0]
                identity = (win.pid, self.desktop.lifetime(win.pid))
                if self._confirmation != identity or not same_image(self.desktop.process_path(win.pid), win.path):
                    self._opened = ""
                    return RouteStatus("waiting", "浏览器已更换。请重新打开国际站消息中心。")
                self._remember(win)
                self._opened = ""
                return RouteStatus("waiting", f"已选定 {win.label}，正在检查麦克风和扬声器。")
            except (OSError, RuntimeError) as exc:
                return RouteStatus("error", f"确认国际站浏览器失败。{exc}")

    @staticmethod
    def desktop_factory():
        from alibaba_windows import AlibabaDesktop
        return AlibabaDesktop()
