"""تست‌های قابلیت‌های تازه (درخواست‌های مالک)."""
import calendar
import glob
import unittest

import test_ui as ui  # Bot API ساختگی و ابزارهای BotFlow
import sarfix_core as core
import sarfix_users as users

base = ui.base


class Dates(unittest.TestCase):
    def test_every_date_is_jalali_tehran(self):
        ts = calendar.timegm((2025, 3, 20, 22, 0, 0))  # ۰۱:۳۰ اول فروردین در تهران
        self.assertEqual(users.date(ts), "1404/01/01")
        self.assertEqual(core.jalali_time(ts), "1404/01/01 01:30")
        self.assertEqual(users.date(None), "—")
        for path in glob.glob("sarfix_*.py"):
            source = open(path, encoding="utf-8").read()
            self.assertNotIn(" UTC", source, path)
            self.assertNotRegex(source, r"strftime\(['\"](%Y-%m-%d |%m-%d)", path)


if __name__ == "__main__":
    unittest.main()
