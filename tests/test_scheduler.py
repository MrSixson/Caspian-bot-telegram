import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from publisher import due_daily_slot, recruitment_due

TZ = ZoneInfo("Asia/Tehran")


class ScheduleTests(unittest.TestCase):
    def test_daily_noon_slot_inside_grace_window(self):
        now = datetime(2026, 12, 21, 12, 20, tzinfo=TZ)
        self.assertEqual(due_daily_slot(now, {"fired": []}), "2026-12-21 12:00")

    def test_daily_slot_not_repeated(self):
        now = datetime(2026, 12, 21, 12, 20, tzinfo=TZ)
        self.assertIsNone(due_daily_slot(now, {"fired": ["2026-12-21 12:00"]}))

    def test_old_daily_slot_is_skipped(self):
        now = datetime(2026, 12, 21, 13, 00, tzinfo=TZ)
        self.assertIsNone(due_daily_slot(now, {"fired": []}))

    def test_friday_recruitment_slot(self):
        now = datetime(2026, 12, 25, 19, 20, tzinfo=TZ)
        self.assertEqual(recruitment_due(now, {"fired": []}), "2026-12-25 recruit")

    def test_recruitment_not_repeated(self):
        now = datetime(2026, 12, 25, 19, 20, tzinfo=TZ)
        self.assertIsNone(recruitment_due(now, {"fired": ["2026-12-25 recruit"]}))

    def test_recruitment_only_on_friday(self):
        now = datetime(2026, 12, 24, 19, 20, tzinfo=TZ)
        self.assertIsNone(recruitment_due(now, {"fired": []}))


if __name__ == "__main__":
    unittest.main()
