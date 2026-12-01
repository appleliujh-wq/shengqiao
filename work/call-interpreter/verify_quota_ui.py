"""Exercise Tk quota queries with deterministic read-only service responses."""

import os
import re
import threading
import time
import tkinter as tk
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import interpreter as app
import quota_monitor
from quota_cloud import QuotaAmount, QuotaError


def package(label, remaining, unit='Token'):
    remaining = Decimal(remaining)
    return QuotaAmount(label, unit, remaining + 9, Decimal(9), remaining)


class QuotaWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.destroy_window)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pack_query = self.enter_patch(quota_monitor, 'query_quota')
        self.funds_query = self.enter_patch(quota_monitor, 'query_balance')
        with patch.dict(os.environ, {'OPENAI_API_KEY': '', 'VOLC_SPEECH_API_KEY': ''}), \
                patch.object(app.App, 'refresh'):
            self.window = app.App(self.root, voice_path=Path(tmp.name) / 'speaker.npz')
        self.q = self.window.quota
        self.view = self.window.settings

    def enter_patch(self, module, name):
        patched = patch.object(module, name)
        result = patched.start()
        self.addCleanup(patched.stop)
        return result

    def destroy_window(self):
        if getattr(self, 'window', None) is not None:
            try:
                if self.root.winfo_exists():
                    self.close_window()
            except tk.TclError:
                pass

    def close_window(self):
        # Each test owns a different Tk root; remove the app's recurring chat poll
        # before teardown so the next root cannot encounter its deleted callback.
        for timer in self.root.tk.call('after', 'info'):
            if self.root.tk.call('after', 'info', timer)[0].endswith('poll'):
                self.root.after_cancel(timer)
        self.window.close()

    def wait_until(self, condition):
        deadline = time.monotonic() + 4
        while not condition():
            self.root.update()
            if time.monotonic() >= deadline:
                self.fail(f'Quota query timed out. Status: {self.q.status.get()}')
            time.sleep(.005)

    def credentials(self):
        self.q.ak.set('test-access')
        self.q.sk.set('test-secret')

    def select_mode(self, mode):
        self.view.quota_mode_box.set(mode)
        self.view.quota_mode_box.event_generate('<<ComboboxSelected>>')

    def refresh(self):
        self.view.quota_refresh.invoke()
        self.wait_until(lambda: not self.view.quota_refresh.instate(['disabled']))

    def test_unqueried_no_packages_and_exhausted_are_distinct(self):
        self.window.home.quota_button.invoke()
        self.assertTrue(self.view.pages['quota'].grid_info())
        initial = self.q.caption.get()
        self.assertNotRegex(initial, r'\d')
        self.refresh()
        self.pack_query.assert_not_called()
        self.credentials()
        self.pack_query.return_value = ()
        self.refresh()
        self.pack_query.assert_called_with('test-access', 'test-secret', 'default')
        empty = self.q.caption.get()
        self.assertNotEqual(initial, empty)
        self.assertNotRegex(empty, r'(?<!\d)0(?:\.0+)?\s*Token')
        self.assertFalse(self.view.quota_pack_row.grid_info())
        self.pack_query.return_value = (package('语音输入', '0'),)
        self.refresh()
        self.assertNotEqual(self.q.caption.get(), empty)
        self.assertIn('0', self.q.caption.get())
        self.assertIn('Token', self.q.caption.get())
        self.assertIsNotNone(self.q.timer)

    def test_selected_group_and_balance_keep_their_own_units(self):
        self.credentials()
        self.pack_query.return_value = (package('语音输入', '5678'), package('文本输出', '12345'))
        self.window.set_phase('live')
        self.refresh()
        labels = self.view.quota_package_box.cget('values')
        self.assertEqual(len(labels), 2)
        target = next(label for label in labels if '文本输出' in label)
        self.view.quota_package_box.set(target)
        self.view.quota_package_box.event_generate('<<ComboboxSelected>>')
        self.assertIn('12345', self.q.caption.get().replace(',', ''))
        self.assertIn('Token', self.q.caption.get())
        self.assertTrue(self.view.quota_refresh.instate(['!disabled']))
        self.funds_query.return_value = Decimal('65.43')
        self.select_mode('账户可用余额')
        self.assertNotIn('12345', self.q.caption.get().replace(',', ''))
        self.refresh()
        self.funds_query.assert_called_with('test-access', 'test-secret')
        self.assertIn('65.43', self.q.caption.get())
        self.assertNotIn('Token', self.q.caption.get())
        self.assertFalse(self.view.quota_pack_row.grid_info())
        self.assertEqual(self.window.phase, 'live')
        self.window.set_phase('idle')

    def test_failed_refresh_marks_stale_and_changing_key_invalidates_data(self):
        self.credentials()
        self.pack_query.side_effect = [(package('文本输入', '12345'),), QuotaError('模拟服务暂时不可用')]
        self.refresh()
        self.assertIn('12345', self.q.caption.get().replace(',', ''))
        fresh_status = self.q.status.get()
        self.refresh()
        self.assertIn('12345', self.q.caption.get().replace(',', ''))
        self.assertIn('模拟服务暂时不可用', self.q.status.get())
        self.assertNotEqual(self.q.status.get(), fresh_status)
        self.assertIn('上次', self.q.caption.get())
        stamp = re.search(r'\d\d:\d\d(?::\d\d)?', fresh_status)
        self.assertIsNotNone(stamp, fresh_status)
        self.assertIn(stamp.group(), self.q.status.get())
        retry_timer = self.q.timer
        self.q.sk.set('different-test-secret')
        self.assertNotIn('12345', (self.q.caption.get() + self.q.detail.get()).replace(',', ''))
        self.assertIsNone(self.q.timer)
        self.assertNotIn(retry_timer, self.root.tk.call('after', 'info'))
        self.assertFalse(self.view.quota_pack_row.grid_info())

    def test_old_project_completion_cannot_replace_new_project(self):
        self.credentials()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def query(access, secret, project):
            if project == 'default':
                entered.set()
                if not release.wait(3):
                    raise AssertionError('test worker was not released')
                return (package('旧项目', '333'),)
            return (package('新项目', '555'),)

        self.pack_query.side_effect = query
        with patch.object(self.q, 'complete', wraps=self.q.complete) as complete:
            self.view.quota_refresh.invoke()
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.view.quota_refresh.instate(['disabled']))
            self.q.project.set('second')
            self.assertFalse(self.view.quota_refresh.instate(['disabled']))
            self.refresh()
            self.assertIn('555', self.q.caption.get())
            release.set()
            self.wait_until(lambda: complete.call_count == 2)
            self.assertIn('555', self.q.caption.get())
            self.assertNotIn('333', self.q.detail.get())

    def test_automatic_refresh_and_window_close(self):
        self.credentials()
        entered, release, published = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_query(*_):
            entered.set()
            if not release.wait(3):
                raise AssertionError('test worker was not released')
            return (package('语音输入', '999'),)

        emit = self.q.publish

        def publish_result(event):
            emit(event)
            if entered.is_set():
                published.set()

        with patch.object(quota_monitor, 'POLL_MS', 25), patch.object(self.q, 'publish', publish_result):
            self.pack_query.return_value = (package('语音输入', '111'),)
            self.refresh()
            self.pack_query.side_effect = slow_query
            self.wait_until(entered.is_set)
            self.assertEqual(self.pack_query.call_count, 2)
            self.close_window()
            self.assertTrue(self.q.closed)
            self.assertIsNone(self.q.timer)
            release.set()
            self.assertTrue(published.wait(2))
            event = self.window.events.get_nowait()
            self.assertEqual(event[0], 'quota_result')
            self.q.complete(*event[1:])  # Late completions must not touch a destroyed Tcl window.


if __name__ == '__main__':
    unittest.main()
