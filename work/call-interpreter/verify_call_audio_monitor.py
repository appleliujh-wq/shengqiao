"""Switching platforms must never publish a late result from another channel."""

import queue
import threading
import unittest
from unittest.mock import Mock, patch

import call_audio_monitor
from call_audio_monitor import CallAudioMonitor
from whatsapp_routing import RouteStatus


class MonitorTest(unittest.TestCase):
    def test_restores_last_channel_and_skips_registering_a_shutdown_as_a_choice(self):
        registry = call_audio_monitor.winreg
        with patch.object(registry, "OpenKey"), patch.object(registry, "QueryValueEx", return_value=("alibaba", 1)), \
                patch.object(registry, "CreateKey"), patch.object(registry, "SetValueEx") as write:
            monitor = CallAudioMonitor(lambda event: None, remember_channel=True)
            self.assertEqual(monitor.selection[0], "alibaba")
            monitor.select("phone")
            monitor.select(None)
            self.assertEqual(write.call_count, 1)
            self.assertEqual(write.call_args.args[-1], "phone")

    def test_change_during_check_and_return_from_the_dialer(self):
        started, resume = threading.Event(), threading.Event()
        results = queue.Queue()
        whatsapp, alibaba = Mock(), Mock()
        monitor = CallAudioMonitor(results.put, {"whatsapp": lambda: whatsapp, "alibaba": lambda: alibaba})

        def wait_for_switch():
            started.set()
            resume.wait(3)
            return RouteStatus("ready", "WhatsApp")

        whatsapp.reconcile.side_effect = wait_for_switch
        alibaba.reconcile.return_value = RouteStatus("waiting", "国际站工作台")
        alibaba.open.return_value = RouteStatus("waiting", "打开国际站")
        try:
            monitor.start()
            self.assertTrue(started.wait(2))
            monitor.select("alibaba")
            resume.set()
            self.assertEqual(results.get(timeout=3), ("channel_route", "国际站工作台", monitor.selection, "waiting"))
            monitor.open()
            self.assertEqual(results.get(timeout=3)[1], "打开国际站")
            whatsapp.open.assert_not_called()
            monitor.select("phone")
            monitor.select("whatsapp")
            self.assertEqual(results.get(timeout=3), ("channel_route", "WhatsApp", monitor.selection, "ready"))
            self.assertEqual(alibaba.open.call_count, 1)
        finally:
            resume.set()
            monitor.close()
            monitor.thread.join(3)
        self.assertFalse(monitor.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
