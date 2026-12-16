from __future__ import annotations

import argparse
import importlib.util
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .actions import Action
from .agent import Agent
from .capture import MockCapture, ScreenCapture
from .config import Config
from .executor import DryRunExecutor, RealExecutor
from .model import MockModel, VisionModel


def _confirm(action: Action, why: str) -> bool:
    print(f"\n⚠️  يحتاج هذا الإجراء موافقتك: {why}")
    print(f"    {action.type}: {action.reason}")
    answer = input("    تنفيذ؟ [y/N] ").strip().lower()
    return answer in {"y", "yes", "نعم"}


def _doctor() -> int:
    print(f"MiralDesk {__version__} على Python {sys.version.split()[0]}")
    ok = True
    for module in ("mss", "PIL", "pyautogui"):
        found = importlib.util.find_spec(module) is not None
        print(f"  {'✓' if found else '✗'} {module}")
        ok = ok and found
    config = Config.from_env()
    print(f"  النموذج: {config.model or '(غير مضبوط: عيّن MIRAL_MODEL)'}")
    print(f"  نقطة الاتصال: {config.base_url}")
    print(f"  مفتاح API: {'موجود' if config.api_key else 'غير موجود (قد لا يلزم محليًا)'}")
    if not ok:
        print("ثبّت الاعتماديات: pip install -r requirements.txt")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="miral-desk",
        description="وكيل MiralDesk: يرى الشاشة ويحرّك الماوس ولوحة المفاتيح بأمان",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="فحص الاعتماديات والإعدادات")
    run = sub.add_parser("run", help="تنفيذ هدف على الشاشة")
    run.add_argument("goal", help="الهدف بالعربية أو الإنجليزية")
    run.add_argument("--live", action="store_true",
                     help="تنفيذ حقيقي للماوس ولوحة المفاتيح (الافتراضي: تجريبي)")
    run.add_argument("--mock", action="store_true",
                     help="شاشة ونموذج تجريبيان دون أي مفتاح API")
    run.add_argument("--confirm-each", action="store_true",
                     help="طلب الموافقة قبل كل خطوة في الوضع الحقيقي")
    run.add_argument("--auto", action="store_true",
                     help="عدم تأكيد الخطوات منخفضة الخطورة (الحساسة تُؤكَّد دائمًا)")
    run.add_argument("--max-steps", type=int, default=None)
    run.add_argument("--model", default=None)
    run.add_argument("--base-url", default=None)
    args = parser.parse_args(argv)

    if args.command == "doctor":
        return _doctor()

    config = Config.from_env()
    if args.model:
        config.model = args.model
    if args.base_url:
        config.base_url = args.base_url.rstrip("/")
    max_steps = args.max_steps or config.max_steps

    if args.mock:
        capture, model = MockCapture(), MockModel()
    else:
        capture, model = ScreenCapture(config.screenshot_max_width), VisionModel(config)
    executor = RealExecutor() if args.live else DryRunExecutor()
    if args.live and not args.mock:
        print("وضع حقيقي: حرّك الماوس إلى زاوية الشاشة للإيقاف الفوري، أو Ctrl+C.")
    run_dir = Path("runs") / datetime.now().strftime("%Y%m%d-%H%M%S")
    agent = Agent(
        capture, model, executor, max_steps=max_steps,
        confirm_each=args.confirm_each or (args.live and not args.auto),
        confirm=_confirm, run_dir=run_dir, step_delay=config.step_delay,
    )
    try:
        result = agent.run(args.goal)
    except KeyboardInterrupt:
        print("\nأوقف المستخدم الوكيل.")
        return 130
    print(f"\nالنتيجة: {result.status} — {result.summary}")
    print(f"سجل التشغيل ولقطات الشاشة: {run_dir}")
    return 0 if result.status == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
