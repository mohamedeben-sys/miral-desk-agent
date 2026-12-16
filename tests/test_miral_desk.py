import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from miral_agent.actions import Action, parse_action, to_pixels
from miral_agent.agent import Agent
from miral_agent.capture import MockCapture, frame_fingerprint
from miral_agent.config import Config, load_saved_config, save_config
from miral_agent.control import AgentControl, MouseTakeoverDetector
from miral_agent.executor import DryRunExecutor
from miral_agent.instant import parse_instant_command
from miral_agent.model import MockModel
from miral_agent.providers import by_name, privacy_text, provider_names
from miral_agent.runlog import RunLog, latest_run_dir, replay_table
from miral_agent.safety import needs_confirmation
from miral_agent.secrets_store import protect_secret, redact, unprotect_secret
from miral_agent.uia import UIElement, format_elements, list_foreground_elements


class ActionTests(unittest.TestCase):
    def test_parse_fenced_json(self):
        action = parse_action('```json\n{"type":"click","x":500,"y":250,"reason":"زر"}\n```')
        self.assertEqual((action.type, action.x, action.y), ("click", 500, 250))

    def test_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            Action(type="click", x=1200, y=10).validate()

    def test_coordinate_mapping(self):
        self.assertEqual(to_pixels(500, 500, 1920, 1080), (960, 540))
        self.assertEqual(to_pixels(1000, 1000, 1920, 1080), (1919, 1079))

    def test_new_actions_validate(self):
        Action(type="drag", x=1, y=2, x2=3, y2=4).validate()
        Action(type="middle_click", x=1, y=2).validate()
        Action(type="hold_key", key="ctrl").validate()
        Action(type="release_key", key="ctrl").validate()
        Action(type="hold_mouse", x=1, y=2).validate()
        Action(type="release_mouse").validate()
        Action(type="inspect", x=1, y=2, x2=300, y2=300).validate()
        Action(type="point", x=1, y=2).validate()
        Action(type="click_element", element=3).validate()
        Action(type="open_url", url="https://example.com").validate()
        Action(type="open_folder", path="C:/Users").validate()
        with self.assertRaises(ValueError):
            Action(type="open_url", url="file:///etc/passwd").validate()
        with self.assertRaises(ValueError):
            Action(type="click_element", element=0).validate()
        with self.assertRaises(ValueError):
            Action(type="drag", x=1, y=2).validate()


class SafetyTests(unittest.TestCase):
    def test_sensitive_action_needs_confirmation(self):
        action = Action(type="click", x=10, y=10, reason="حذف الملف")
        self.assertIsNotNone(needs_confirmation(action, confirm_each=False))

    def test_low_risk_click_can_run_in_auto(self):
        action = Action(type="click", x=10, y=10, reason="فتح قائمة")
        self.assertIsNone(needs_confirmation(action, confirm_each=False))
        self.assertIsNotNone(needs_confirmation(action, confirm_each=True))

    def test_open_url_and_folder_need_confirmation_point_does_not(self):
        self.assertIsNotNone(needs_confirmation(
            Action(type="open_url", url="https://example.com"), False))
        self.assertIsNotNone(needs_confirmation(
            Action(type="open_folder", path="/tmp"), False))
        self.assertIsNone(needs_confirmation(
            Action(type="point", x=1, y=2), False))
        self.assertIsNone(needs_confirmation(
            Action(type="inspect", x=1, y=2), False))


class LoopTests(unittest.TestCase):
    def test_mock_loop_completes(self):
        executor = DryRunExecutor()
        agent = Agent(MockCapture(), MockModel(), executor,
                      log=lambda _: None, step_delay=0)
        result = agent.run("هدف تجريبي")
        self.assertEqual(result.status, "done")
        self.assertEqual([a.type for a in executor.executed], ["click", "type"])

    def test_instant_command_skips_model(self):
        executor = DryRunExecutor()
        agent = Agent(MockCapture(), MockModel(), executor,
                      log=lambda _: None, step_delay=0,
                      confirm=lambda a, w: True)
        result = agent.run("مرر لأسفل")
        self.assertEqual(result.status, "done")
        self.assertEqual([a.type for a in executor.executed], ["scroll"])

    def test_stop_control(self):
        control = AgentControl()
        control.stop()
        agent = Agent(MockCapture(), MockModel(), DryRunExecutor(),
                      log=lambda _: None, step_delay=0, control=control)
        self.assertEqual(agent.run("هدف").status, "stopped")


class InstantTests(unittest.TestCase):
    def test_arabic_and_english(self):
        self.assertEqual(parse_instant_command("مرر لأسفل").amount, -5)
        self.assertEqual(parse_instant_command("scroll up").amount, 5)
        self.assertEqual(parse_instant_command("اكتب مرحبا بالعالم").text, "مرحبا بالعالم")
        self.assertEqual(parse_instant_command("type hello").text, "hello")
        self.assertEqual(parse_instant_command("افتح https://example.com").type, "open_url")
        self.assertEqual(parse_instant_command("افتح notepad").app, "notepad")
        self.assertEqual(parse_instant_command("التبويب التالي").key, "tab")
        self.assertIsNone(parse_instant_command("ابحث عن طقس الجزائر في المتصفح"))


class ControlTests(unittest.TestCase):
    def test_double_escape(self):
        c = AgentControl()
        self.assertFalse(c.press_escape(now=100.0))
        self.assertTrue(c.press_escape(now=100.4))
        self.assertTrue(c.stopped)
        c2 = AgentControl()
        self.assertFalse(c2.press_escape(now=100.0))
        self.assertFalse(c2.press_escape(now=101.0))

    def test_pause_resume(self):
        c = AgentControl()
        self.assertTrue(c.toggle_pause())
        self.assertTrue(c.paused)
        self.assertFalse(c.toggle_pause())

    def test_takeover_detector(self):
        d = MouseTakeoverDetector(threshold_px=60)
        self.assertFalse(d.check(0, 0))          # nothing noted yet
        d.note_agent_position(500, 500)
        self.assertFalse(d.check(520, 510))      # agent's own small drift
        self.assertTrue(d.check(900, 500))       # user grabbed the mouse


class SecretTests(unittest.TestCase):
    @staticmethod
    def fake_backend(protect, data):
        return data[::-1]  # reversible fake, tests only

    def test_protect_roundtrip_with_fake_backend(self):
        stored = protect_secret("sk-secret-123", backend=self.fake_backend)
        self.assertNotIn("sk-secret-123", stored)
        self.assertEqual(unprotect_secret(stored, backend=self.fake_backend),
                         "sk-secret-123")

    def test_redact(self):
        msg = redact("Authorization: Bearer abc123 key=sk-abcdefgh12345678",
                     "abc123")
        self.assertNotIn("abc123", msg)
        self.assertNotIn("sk-abcdefgh", msg)

    def test_legacy_plaintext_migrated_and_wiped(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / "MiralDesk" / "settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(json.dumps(
                {"base_url": "https://api.openai.com/v1",
                 "api_key": "sk-legacy-999", "model": "m"}), encoding="utf-8")
            with mock.patch("miral_agent.config.user_config_path",
                            return_value=settings), \
                 mock.patch.dict(os.environ, {}, clear=True):
                config = load_saved_config(secret_backend=self.fake_backend)
            self.assertEqual(config.api_key, "sk-legacy-999")
            on_disk = settings.read_text(encoding="utf-8")
            self.assertNotIn("sk-legacy-999", on_disk)
            self.assertIn("api_key_protected", on_disk)

    def test_save_never_writes_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / "settings.json"
            with mock.patch("miral_agent.config.user_config_path",
                            return_value=settings):
                save_config(Config(api_key="sk-new-111", model="m"),
                            secret_backend=self.fake_backend)
            self.assertNotIn("sk-new-111", settings.read_text(encoding="utf-8"))


class CaptureTests(unittest.TestCase):
    def test_mock_fingerprint_changes_and_jpeg(self):
        cap = MockCapture()
        a, b = cap.capture(), cap.capture()
        self.assertNotEqual(a.fingerprint, b.fingerprint)
        self.assertTrue(a.jpeg_bytes.startswith(b"\xff\xd8"))
        self.assertIn("image/jpeg", a.image_data_url)
        self.assertGreater(a.captured_at, 0)

    def test_fingerprint_same_image_same_hash(self):
        from PIL import Image
        img = Image.new("RGB", (100, 100), (10, 20, 30))
        self.assertEqual(frame_fingerprint(img), frame_fingerprint(img.copy()))


class ProviderAndUiaTests(unittest.TestCase):
    def test_providers(self):
        names = provider_names()
        for expected in ("OpenAI", "OpenRouter", "Ollama محلي (مجاني)",
                         "LM Studio محلي", "مخصص"):
            self.assertIn(expected, names)
        self.assertTrue(by_name("Ollama محلي (مجاني)").local)
        self.assertIn("لا تغادر", privacy_text(by_name("Ollama محلي (مجاني)"),
                                               "http://localhost:11434/v1"))

    def test_uia_format_and_password_masking(self):
        elements = [UIElement(1, "حفظ", "Button", 10, 20),
                    UIElement(2, "", "Edit", 30, 40, is_password=True)]
        text = format_elements(elements)
        self.assertIn("#1 [Button] حفظ", text)
        self.assertIn("#2", text)
        if os.name != "nt":
            self.assertEqual(list_foreground_elements(), [])


class RunLogTests(unittest.TestCase):
    def test_jsonl_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "20261216-120000"
            log = RunLog(run_dir)
            log.write({"step": 1, "action": "click", "outcome": "ok",
                       "timing_ms": {"capture": 10, "model": 20,
                                     "execute": 5, "total": 40}})
            self.assertEqual(latest_run_dir(root), run_dir)
            table = replay_table(run_dir)
            self.assertIn("click", table)
            self.assertIn("1 خطوة", table)


if __name__ == "__main__":
    unittest.main()
