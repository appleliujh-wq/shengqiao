"""Offline checks for the Banana setup flow, without a Windows audio driver."""

from collections import defaultdict
import unittest
from unittest.mock import Mock, patch

import banana_setup as banana


class FakeRemote:
    def __init__(self):
        self.params = defaultdict(float, {"Strip[3].A1": 1, "Strip[4].B1": 1, "Strip[1].A3": 1})
        self.names = defaultdict(str)
        self.outputs = ["耳机 (USB Audio)"]
        self.installed_version = 0x02010202
        self.set_routes = Mock(side_effect=self.params.update)
        self.set_a1 = Mock(side_effect=self.assign)
        self.number = self.params.__getitem__
        self.string = self.names.__getitem__
        self.sync = Mock()

    def assign(self, name):
        self.names[banana._A1_NAME] = f"MME: {name}" if name else ""
        self.params[banana._A1_RATE] = 48000 if name else 0

    def version(self):
        return self.installed_version

    def mme_outputs(self):
        return self.outputs


class BananaSetupTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote()
        self.headset = self.remote.outputs[0]

    def configure(self, approved=()):
        return banana._configure(self.remote, self.headset, approved)

    def test_fresh_and_repeat(self):
        summary = self.configure()
        self.assertIn(self.headset, summary)
        for key, value in banana._VIRTUAL_ROUTE.items():
            self.assertEqual(self.remote.number(key), value)
        self.assertEqual(self.remote.number("Strip[1].A3"), 1)
        self.configure()
        self.remote.set_a1.assert_called_once_with(self.headset)
        self.assertEqual(self.remote.set_routes.call_count, 1)

    def test_existing_working_output_is_preserved(self):
        self.remote.assign("扬声器")
        self.assertIn("扬声器", self.configure())
        self.remote.set_a1.assert_not_called()

    def test_internal_clock_and_older_release(self):
        self.remote.outputs *= 2  # Identical names cannot distinguish two devices.
        self.assertIn("内部时钟", self.configure())
        self.remote.set_a1.assert_not_called()
        self.remote.installed_version = 0x02000300
        with self.assertRaisesRegex(banana.BananaSetupError, "MME"):
            self.configure()

    def test_hardware_conflict_does_not_modify_the_mixer(self):
        # A hardware strip can carry network or ASIO input with an empty device name.
        self.remote.params["Strip[0].B2"] = 1
        with self.assertRaisesRegex(banana.BananaRouteConflict, "硬件输入 1 → B2") as caught:
            self.configure()
        self.assertEqual(caught.exception.routes, ("Strip[0].B2",))
        self.remote.set_routes.assert_not_called()
        self.remote.set_a1.assert_not_called()

    def test_factory_sends_are_cleared_only_after_approval(self):
        factory = tuple(f"Strip[{i}].B1" for i in range(3))
        self.remote.params.update(dict.fromkeys(factory, 1))
        self.remote.params["Strip[0].A1"] = 1
        with self.assertRaises(banana.BananaRouteConflict) as caught:
            self.configure()
        self.assertEqual(caught.exception.routes, factory)
        self.configure(caught.exception.routes)
        self.assertEqual(self.remote.set_routes.call_count, 1)
        written = self.remote.set_routes.call_args.args[0]
        self.assertTrue(all(written[k] == self.remote.number(k) == 0 for k in factory))
        self.assertEqual(self.remote.number("Strip[0].A1"), 1)
        self.assertNotIn("Strip[0].A1", written)

    def test_approval_cannot_clear_new_or_inactive_routes(self):
        approved = ("Strip[0].B1",)
        self.remote.params.update({"Strip[0].B1": 1, "Strip[1].B2": 1})
        with self.assertRaises(banana.BananaRouteConflict) as caught:
            self.configure(approved)
        self.assertEqual(caught.exception.routes, ("Strip[0].B1", "Strip[1].B2"))
        self.remote.set_routes.assert_not_called()
        self.remote.set_a1.assert_not_called()
        # Strip 2 was muted after presenting the dialog. Preserve its saved send.
        self.remote.params["Strip[1].Mute"] = 1
        self.configure(caught.exception.routes + ("Strip[1].A3",))
        written = self.remote.set_routes.call_args.args[0]
        self.assertNotIn("Strip[1].B2", written)
        self.assertNotIn("Strip[1].A3", written)
        self.assertEqual(self.remote.number("Strip[1].B2"), 1)

    def test_new_send_after_batch_is_reported_and_original_approval_is_restored(self):
        self.remote.params["Strip[0].B1"] = 1
        def add_send(values):
            self.remote.params.update(values)
            self.remote.params["Strip[2].B2"] = 1
        self.remote.set_routes.side_effect = add_send
        with self.assertRaises(banana.BananaRouteConflict) as caught:
            self.configure(("Strip[0].B1",))
        self.assertEqual(caught.exception.routes, ("Strip[0].B1", "Strip[2].B2"))
        self.assertEqual(self.remote.number("Strip[0].B1"), 1)
        self.assertEqual(self.remote.number("Strip[2].B2"), 1)
        self.assertEqual(self.remote.string(banana._A1_NAME), "")

    def test_refuses_self_referential_a1(self):
        self.remote.assign("Voicemeeter Input (VB-Audio Voicemeeter VAIO)")
        with self.assertRaisesRegex(banana.BananaSetupError, "虚拟声卡"):
            self.configure()
        self.remote.set_routes.assert_not_called()

    def test_existing_wrong_edition_is_not_replaced(self):
        remote = banana._Remote.__new__(banana._Remote)
        remote.IsParametersDirty = Mock(return_value=0)
        remote.RunVoicemeeter = Mock()
        def standard(kind):
            kind._obj.value = 1
            return 0
        remote.GetVoicemeeterType = standard
        with self.assertRaisesRegex(banana.BananaSetupError, "其他版本"):
            remote.connect(launch=False)
        remote.RunVoicemeeter.assert_not_called()

    def test_fault_after_partial_write_restores_both_strips_and_output(self):
        self.remote.params["Strip[1].B2"] = 1
        original = self.remote.params.copy()
        def reject_once(values):
            if self.remote.set_routes.call_count == 1:
                self.remote.params.update(values)
                raise banana.BananaSetupError("模拟写入失败")
            self.remote.params.update(values)
        self.remote.set_routes.side_effect = reject_once
        with self.assertRaisesRegex(banana.BananaSetupError, "模拟写入失败"):
            self.configure(("Strip[1].B2",))
        for key in banana._VIRTUAL_ROUTE:
            self.assertEqual(self.remote.number(key), original[key])
        self.assertEqual(self.remote.string(banana._A1_NAME), "")
        self.assertEqual(self.remote.number("Strip[1].B2"), 1)

    def test_start_stopped_banana_and_always_logout(self):
        for login, launch in ((0, False), (1, True)):
            with self.subTest(login=login), patch.object(banana, "_Remote") as constructor:
                remote = constructor.return_value
                remote.Login.return_value = login
                with patch.object(banana, "_configure", side_effect=banana.BananaSetupError("test")):
                    with self.assertRaisesRegex(banana.BananaSetupError, "test"):
                        banana.configure_banana(self.headset)
                remote.connect.assert_called_once_with(launch=launch)
                remote.Logout.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
