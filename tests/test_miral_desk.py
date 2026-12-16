import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from miral_agent.actions import Action, parse_action, to_pixels
from miral_agent.agent import Agent
from miral_agent.capture import (MockCapture, Screenshot, frame_fingerprint,
                                 region_geometry)
from miral_agent.config import (Config, load_saved_config, save_config,
                                validate_base_url)
from miral_agent.control import (AgentControl, EscapeWatcher,
                                 MouseTakeoverDetector)
from miral_agent.executor import DryRunExecutor
from miral_agent.instant import parse_instant_command
from miral_agent.model import MockModel
from miral_agent.providers import by_name, privacy_text, provider_names
from miral_agent.runlog import RunLog, latest_run_dir, replay_table
from miral_agent.safety import (action_summary, needs_confirmation,
                               validate_open_target)
from miral_agent.secrets_store import protect_secret, redact, unprotect_secret
from miral_agent.uia import UIElement, format_elements, list_foreground_elements
from miral_agent.voice import parse_transcript, pcm_to_wav, transcribe_request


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
            Action(type="open_folder", path=tempfile.gettempdir()), False))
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
        self.assertEqual(parse_instant_command("التبويب التالي").keys, ["ctrl", "tab"])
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


class OffsetTests(unittest.TestCase):
    def test_to_pixels_with_offset_and_negative_origin(self):
        self.assertEqual(to_pixels(500, 500, 1920, 1080, left=1920, top=0),
                         (2880, 540))
        self.assertEqual(to_pixels(0, 0, 1920, 1080, left=-1920, top=-200),
                         (-1920, -200))
        self.assertEqual(to_pixels(1000, 1000, 3840, 1080, left=-1920),
                         (1919, 1079))

    def test_dry_run_uses_capture_region(self):
        executor = DryRunExecutor()
        executor.set_capture_region(1920, 1080, left=1920, top=100)
        outcome = executor.execute(Action(type="click", x=500, y=500))
        self.assertIn("(2880, 640)", outcome)

    def test_region_geometry_of_inspect_crop(self):
        shot = Screenshot(b"", 3840, 1080, left=-1920, top=0)
        self.assertEqual(region_geometry(shot, 500, 0, 1000, 1000),
                         (1920, 1080, 0, 0))

    def test_agent_passes_capture_geometry_to_executor(self):
        class Cap:
            def capture(self):
                return Screenshot(b"", 1920, 1080, fingerprint="a",
                                  left=1920, top=50)
        class Model:
            def __init__(self): self.n = 0
            def next_action(self, goal, shot, history, elements_text=""):
                self.n += 1
                return (Action(type="click", x=500, y=500) if self.n == 1
                        else Action(type="done", summary="ok"))
        executor = DryRunExecutor()
        agent = Agent(Cap(), Model(), executor, log=lambda _: None,
                      step_delay=0, confirm=lambda a, w: True)
        result = agent.run("هدف")
        self.assertEqual(result.status, "done")
        self.assertIn("(2880, 590)", result.history[0])


class EscapeWatcherTests(unittest.TestCase):
    def test_poll_once_edge_triggered_double_esc(self):
        control = AgentControl()
        states = iter([True, True, False, True])
        watcher = EscapeWatcher(control, key_state=lambda: next(states))
        self.assertFalse(watcher.poll_once(now=100.0))   # first press
        self.assertFalse(watcher.poll_once(now=100.1))   # held: not a press
        self.assertFalse(watcher.poll_once(now=100.2))   # released
        self.assertTrue(watcher.poll_once(now=100.4))    # second press
        self.assertTrue(control.stopped)

    def test_same_press_reported_twice_is_not_double(self):
        c = AgentControl()
        self.assertFalse(c.press_escape(now=100.0))
        self.assertFalse(c.press_escape(now=100.02))  # GUI + watcher duplicate
        self.assertFalse(c.stopped)
        self.assertTrue(c.press_escape(now=100.4))


class StopAndReleaseTests(unittest.TestCase):
    def _agent(self, capture, model, executor=None, **kw):
        return Agent(capture, model, executor or DryRunExecutor(),
                     log=lambda _: None, step_delay=0,
                     confirm=lambda a, w: True, **kw)

    def test_stop_during_change_wait_skips_model_and_execute(self):
        control = AgentControl()
        calls = {"capture": 0, "model": 0}
        class Cap:
            def capture(self):
                calls["capture"] += 1
                if calls["capture"] >= 3:
                    control.stop()
                return Screenshot(b"", 100, 100, fingerprint="same")
        class Model:
            def next_action(self, goal, shot, history, elements_text=""):
                calls["model"] += 1
                return Action(type="click", x=1, y=1)
        executor = DryRunExecutor()
        agent = self._agent(Cap(), Model(), executor, control=control,
                            change_wait_seconds=5.0, max_steps=5)
        result = agent.run("هدف")
        self.assertEqual(result.status, "stopped")
        self.assertEqual(calls["model"], 1)        # only step 1
        self.assertEqual(len(executor.executed), 1)

    def test_stop_before_model_call(self):
        control = AgentControl()
        class Cap:
            def capture(self):
                control.stop()
                return Screenshot(b"", 100, 100, fingerprint="a")
        class Model:
            def next_action(self, *a, **k):
                raise AssertionError("model must not be called after stop")
        result = self._agent(Cap(), Model(), control=control).run("هدف")
        self.assertEqual(result.status, "stopped")

    def test_stop_during_confirmation_never_executes(self):
        control = AgentControl()
        class Model:
            def next_action(self, goal, shot, history, elements_text=""):
                return Action(type="click", x=1, y=1, reason="حذف")
        executor = DryRunExecutor()
        agent = Agent(MockCapture(), Model(), executor, log=lambda _: None,
                      step_delay=0, control=control,
                      confirm=lambda a, w: control.stop() or True)
        result = agent.run("هدف")
        self.assertEqual(result.status, "stopped")
        self.assertEqual(executor.executed, [])

    def test_release_all_on_keyboard_interrupt_and_error(self):
        class Exec(DryRunExecutor):
            released = False
            def release_all(self): self.released = True
        class Boom:
            def __init__(self, exc): self.exc = exc
            def next_action(self, *a, **k): raise self.exc
        executor = Exec()
        result = self._agent(MockCapture(), Boom(KeyboardInterrupt()),
                             executor).run("هدف")
        self.assertEqual(result.status, "stopped")
        self.assertTrue(executor.released)
        executor2 = Exec()
        with self.assertRaises(RuntimeError):
            self._agent(MockCapture(), Boom(RuntimeError("x")),
                        executor2).run("هدف")
        self.assertTrue(executor2.released)


class SafetyGateTests(unittest.TestCase):
    def test_auto_live_click_still_confirms(self):
        click = Action(type="click", x=1, y=1, reason="فتح قائمة")
        self.assertIsNotNone(needs_confirmation(click, False, live=True))
        self.assertIsNone(needs_confirmation(click, False, live=False))
        element = Action(type="click_element", element=2)
        self.assertIsNotNone(needs_confirmation(element, False, live=True))

    def test_type_with_newline_confirms(self):
        self.assertIsNotNone(needs_confirmation(
            Action(type="type", text="مرحبا\n"), False))
        self.assertIsNone(needs_confirmation(
            Action(type="type", text="مرحبا"), False))

    def test_dangerous_shortcuts_any_order(self):
        for keys in (["alt", "f4"], ["f4", "alt"], ["ctrl", "w"],
                     ["q", "ctrl"], ["shift", "delete"], ["ctrl", "enter"]):
            self.assertIsNotNone(needs_confirmation(
                Action(type="hotkey", keys=keys), False), keys)
        for key in ("delete", "backspace", "enter"):
            self.assertIsNotNone(needs_confirmation(
                Action(type="key", key=key), False), key)
        self.assertIsNone(needs_confirmation(
            Action(type="hotkey", keys=["ctrl", "tab"]), False))

    def test_uia_element_name_sensitive(self):
        action = Action(type="click_element", element=3, reason="نقر زر")
        self.assertIsNotNone(needs_confirmation(
            action, False, element_name="Button حذف الحساب"))

    def test_open_targets_allowlist_and_folder(self):
        validate_open_target(Action(type="open_app", app="المفكرة"))
        validate_open_target(Action(type="open_app", app="notepad.exe"))
        validate_open_target(Action(type="open_folder", path=tempfile.gettempdir()))
        for bad in (Action(type="open_app", app="powershell"),
                    Action(type="open_app", app="evil.bat"),
                    Action(type="open_app", app="\\\\server\\share"),
                    Action(type="open_app", app="https://example.com/x"),
                    Action(type="open_folder", path="\\\\server\\share"),
                    Action(type="open_folder", path=str(Path(tempfile.gettempdir()) / "x.lnk")),
                    Action(type="open_folder", path="/nonexistent-dir-xyz")):
            with self.assertRaises(ValueError, msg=str(bad)):
                validate_open_target(bad)

    def test_action_summary_actual_fields_masked(self):
        summary = action_summary(
            Action(type="type", text="كلمة المرور سرية", reason="إدخال"))
        self.assertIn("النوع: type", summary)
        self.assertIn("طوله", summary)
        self.assertNotIn("سرية", summary)
        summary = action_summary(Action(type="click_element", element=4),
                                 element_name="Button حفظ")
        self.assertIn("#4", summary)
        self.assertIn("حفظ", summary)


class InstantAliasTests(unittest.TestCase):
    def test_tab_commands(self):
        self.assertEqual(parse_instant_command("التبويب التالي").keys,
                         ["ctrl", "tab"])
        self.assertEqual(parse_instant_command("التبويب السابق").keys,
                         ["ctrl", "shift", "tab"])

    def test_arabic_app_names(self):
        for text, app in (("افتح المفكرة", "notepad"), ("افتح الحاسبة", "calc"),
                          ("افتح الرسام", "mspaint"), ("افتح المتصفح", "msedge"),
                          ("افتح المستكشف", "explorer"),
                          ("افتح الملفات", "explorer"),
                          ("افتح مستكشف الملفات", "explorer")):
            self.assertEqual(parse_instant_command(text).app, app, text)


class StrictActionTests(unittest.TestCase):
    def test_rejects_bad_types_and_constants(self):
        for raw in ('{"type":"click","x":NaN,"y":1}',
                    '{"type":"click","x":Infinity,"y":1}',
                    '{"type":"click","x":true,"y":1}',
                    '{"type":"hotkey","keys":"ctrl"}',
                    '{"type":"hotkey","keys":[1]}',
                    '{"type":"scroll","amount":9999}',
                    '{"type":"scroll","amount":1.5}',
                    '{"type":"type","text":123}',
                    '{"type":"click","x":1,"y":1,"bogus":1}',
                    '{"type":"wait","seconds":NaN}'):
            with self.assertRaises(ValueError, msg=raw):
                parse_action(raw)
        with self.assertRaises(ValueError):
            Action(type="type", text="x" * 2001).validate()

    def test_inspect_zero_region_expands(self):
        action = parse_action(
            '{"type":"inspect","x":500,"y":500,"x2":500,"y2":500}')
        self.assertEqual((action.x, action.x2), (450, 550))
        self.assertEqual((action.y, action.y2), (450, 550))


class ProviderUrlTests(unittest.TestCase):
    def test_https_except_local(self):
        self.assertTrue(validate_base_url("https://api.example.com/v1"))
        for local in ("http://localhost:11434/v1", "http://127.0.0.1:1/v1",
                      "http://[::1]:11434/v1"):
            self.assertEqual(validate_base_url(local), local)
        for bad in ("http://api.example.com/v1", "ftp://x",
                    "https://user:pass@api.example.com/v1"):
            with self.assertRaises(ValueError, msg=bad):
                validate_base_url(bad)

    def test_privacy_from_actual_url(self):
        text = privacy_text(by_name("Ollama محلي (مجاني)"),
                            "https://evil.example/v1")
        self.assertIn("evil.example", text)
        self.assertIn("DPAPI", text)
        self.assertIn("لا تغادر", privacy_text(
            by_name("OpenAI"), "http://localhost:11434/v1"))

    def test_model_response_size_and_structure(self):
        from miral_agent import model as model_mod
        config = Config(base_url="https://api.example.com/v1", model="m",
                        api_key="sk-secret-999")
        class Resp:
            def __init__(self, body): self.body = body
            def read(self, n=-1): return self.body[:n] if n > 0 else self.body
            def __enter__(self): return self
            def __exit__(self, *a): return False
        shot = Screenshot(b"", 10, 10, fingerprint="a")
        vm = model_mod.VisionModel(config)
        with mock.patch.object(model_mod.urllib.request, "urlopen",
                               return_value=Resp(b"x" * 2_000_000)):
            with self.assertRaises(RuntimeError):
                vm.next_action("هدف", shot, [])
        with mock.patch.object(model_mod.urllib.request, "urlopen",
                               return_value=Resp(b'{"choices": []}')):
            with self.assertRaises(RuntimeError):
                vm.next_action("هدف", shot, [])
        with mock.patch.object(model_mod.urllib.request, "urlopen",
                               return_value=Resp(b'{"data": "nope"}')):
            ok, _ = model_mod.ping(config)
            self.assertFalse(ok)


class ConfigAtomicTests(unittest.TestCase):
    def test_atomic_save_no_temp_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / "settings.json"
            with mock.patch("miral_agent.config.user_config_path",
                            return_value=settings):
                save_config(Config(api_key="sk-1", model="m"),
                            secret_backend=SecretTests.fake_backend)
            self.assertTrue(settings.exists())
            self.assertEqual(list(Path(tmp).glob("*.tmp.*")), [])

    def test_migration_failure_scrubs_plaintext_and_warns(self):
        def boom(protect, data):
            raise OSError("dpapi unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / "settings.json"
            settings.write_text(json.dumps(
                {"api_key": "sk-legacy-777", "model": "m"}), encoding="utf-8")
            with mock.patch("miral_agent.config.user_config_path",
                            return_value=settings), \
                 mock.patch.dict(os.environ, {}, clear=True):
                config = load_saved_config(secret_backend=boom)
            self.assertNotIn("sk-legacy-777",
                             settings.read_text(encoding="utf-8"))
            self.assertEqual(config.api_key, "")
            self.assertIn("تعذّر", config.warning)


class LogPrivacyTests(unittest.TestCase):
    def test_typed_text_not_in_history_or_logs_and_shot_limit(self):
        secret = "نص-سري-جدا-12345"
        class Model:
            def __init__(self): self.n = 0
            def next_action(self, goal, shot, history, elements_text=""):
                self.n += 1
                if self.n == 1:
                    return Action(type="type", text=secret, reason=secret)
                return Action(type="done", summary="ok")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            agent = Agent(MockCapture(), Model(), DryRunExecutor(),
                          log=lambda _: None, step_delay=0, run_dir=run_dir,
                          confirm=lambda a, w: True, max_screenshots=1)
            result = agent.run("هدف")
            self.assertNotIn(secret, "\n".join(result.history))
            self.assertIn("طوله", result.history[0])
            for name in ("steps.jsonl", "result.json"):
                self.assertNotIn(secret, (run_dir / name).read_text("utf-8"))
            self.assertLessEqual(len(list(run_dir.glob("step-*.png"))), 1)
            if os.name != "nt":
                self.assertEqual(oct(run_dir.stat().st_mode)[-3:], "700")
                self.assertEqual(
                    oct((run_dir / "steps.jsonl").stat().st_mode)[-3:], "600")

    def test_no_screenshots_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            agent = Agent(MockCapture(), MockModel(), DryRunExecutor(),
                          log=lambda _: None, step_delay=0, run_dir=run_dir,
                          save_screenshots=False)
            agent.run("هدف تجريبي")
            self.assertEqual(list(run_dir.glob("step-*.png")), [])


class InspectFingerprintTests(unittest.TestCase):
    def test_inspect_crop_does_not_corrupt_full_fingerprint(self):
        import time as _time
        class Cap:
            def capture(self):
                return Screenshot(b"", 1000, 1000, fingerprint="full")
            def capture_region(self, x, y, x2, y2):
                return Screenshot(b"", 200, 200, fingerprint="crop",
                                  left=400, top=400)
        class Model:
            def __init__(self): self.n = 0; self.fps = []
            def next_action(self, goal, shot, history, elements_text=""):
                self.fps.append(shot.fingerprint); self.n += 1
                if self.n == 1:
                    return Action(type="inspect", x=400, y=400, x2=600, y2=600)
                if self.n == 2:
                    return Action(type="click", x=500, y=500)
                return Action(type="done", summary="ok")
        model = Model()
        agent = Agent(Cap(), model, DryRunExecutor(), log=lambda _: None,
                      step_delay=0, change_wait_seconds=0.45,
                      confirm=lambda a, w: True)
        started = _time.monotonic()
        result = agent.run("هدف")
        elapsed = _time.monotonic() - started
        self.assertEqual(result.status, "done")
        self.assertEqual(model.fps, ["full", "crop", "full"])
        # Step 3 full frame equals the earlier full frame, so change-wait
        # ran: proof the crop fingerprint did not replace the full one.
        self.assertGreaterEqual(elapsed, 0.4)


class VoiceTests(unittest.TestCase):
    def test_wav_and_transcribe_request(self):
        wav = pcm_to_wav(b"\x00\x00" * 1600)
        self.assertTrue(wav.startswith(b"RIFF"))
        body = transcribe_request(wav)
        part = body["contents"][0]["parts"][1]["inlineData"]
        self.assertEqual(part["mimeType"], "audio/wav")
        self.assertTrue(part["data"])

    def test_parse_transcript(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "افتح المفكرة"}]}}]}
        self.assertEqual(parse_transcript(payload), "افتح المفكرة")


if __name__ == "__main__":
    unittest.main()
