import unittest

from miral_agent.actions import Action, parse_action, to_pixels
from miral_agent.agent import Agent
from miral_agent.capture import MockCapture
from miral_agent.executor import DryRunExecutor
from miral_agent.model import MockModel
from miral_agent.safety import needs_confirmation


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


class SafetyTests(unittest.TestCase):
    def test_sensitive_action_needs_confirmation(self):
        action = Action(type="click", x=10, y=10, reason="حذف الملف")
        self.assertIsNotNone(needs_confirmation(action, confirm_each=False))

    def test_low_risk_click_can_run_in_auto(self):
        action = Action(type="click", x=10, y=10, reason="فتح قائمة")
        self.assertIsNone(needs_confirmation(action, confirm_each=False))
        self.assertIsNotNone(needs_confirmation(action, confirm_each=True))


class LoopTests(unittest.TestCase):
    def test_mock_loop_completes(self):
        executor = DryRunExecutor()
        agent = Agent(MockCapture(), MockModel(), executor,
                      log=lambda _: None, step_delay=0)
        result = agent.run("هدف تجريبي")
        self.assertEqual(result.status, "done")
        self.assertEqual([a.type for a in executor.executed], ["click", "type"])


if __name__ == "__main__":
    unittest.main()
