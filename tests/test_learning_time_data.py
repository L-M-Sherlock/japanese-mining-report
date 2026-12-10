from datetime import date, timedelta
import json
import re
import unittest

from scripts.generate_learning_time_data import (
    SERIES,
    _vocab_source_bucket,
    render_trend_html,
    summarize_daily,
    summarize_vocabulary,
)


class StudyTimeAggregationTests(unittest.TestCase):
    def test_partial_week_uses_only_its_actual_days(self):
        start = date(2026, 9, 1)
        rows = [
            {"d": (start + timedelta(days=i)).isoformat(),
             "a": 60.0 if i < 7 else 120.0, "j": 0.0, "n": 0.0, "r": 0.0, "b": 0.0}
            for i in range(10)
        ]
        result = summarize_daily(rows)
        self.assertEqual([row["days"] for row in result["weeklyMinutesPerDay"]], [7, 3])
        self.assertEqual([row["a"] for row in result["weeklyMinutesPerDay"]], [1.0, 2.0])
        self.assertEqual(result["totalsSeconds"]["a"], 780.0)
        self.assertAlmostEqual(result["cumulativeHours"][-1]["a"], 780 / 3600)

    def test_recent_28_days_and_cumulative_preserve_daily_seconds(self):
        start = date(2026, 8, 1)
        rows = [
            {"d": (start + timedelta(days=i)).isoformat(),
             "a": i + 0.12345, "j": 0.0, "n": 19.23456, "r": 5.98765, "b": 0.987654}
            for i in range(35)
        ]
        result = summarize_daily(rows)
        self.assertEqual(result["recent28Days"]["start"], "2026-08-08")
        self.assertEqual(result["recent28Days"]["days"], 28)
        expected = sum(row[key] for row in rows[-28:] for key in SERIES) / 28 / 60
        self.assertAlmostEqual(result["recent28Days"]["meanMinutesPerDay"], expected)
        self.assertEqual(len(result["cumulativeHours"]), 36)
        for key in SERIES:
            for i in range(1, len(result["cumulativeHours"])):
                increment = result["cumulativeHours"][i][key] - result["cumulativeHours"][i - 1][key]
                self.assertAlmostEqual(increment * 3600, rows[i - 1][key])

    def test_render_trend_html_embeds_exact_data_and_summary(self):
        start = date(2025, 8, 29)
        rows = [
            {"d": (start + timedelta(days=i)).isoformat(),
             "a": 3600.0, "j": 600.0, "n": 1200.0, "r": 1800.0, "b": 300.0}
            for i in range(10)
        ]
        summary = summarize_daily(rows)
        payload = {"start": rows[0]["d"], "end": rows[-1]["d"], "dayCount": len(rows), **summary}
        rendered = render_trend_html(payload)
        self.assertTrue(rendered.startswith("<!doctype html>"))
        self.assertIn("2025-08-29—2025-09-07 · 共 10 天 · 每周日均分钟（末周 3 天）", rendered)
        self.assertIn(f"截至 2025-09-07 累计 {summary['totalHours']:.1f} 小时", rendered)
        weekly_match = re.search(r"const weeklyInput = (\[.*?\]);", rendered)
        cumulative_match = re.search(r"const cumulativeInput = (\[.*?\]);", rendered)
        self.assertIsNotNone(weekly_match)
        self.assertIsNotNone(cumulative_match)
        self.assertEqual(json.loads(weekly_match.group(1)), summary["weeklyMinutesPerDay"])
        self.assertEqual(json.loads(cumulative_match.group(1)), summary["cumulativeHours"])

    def test_vocab_source_bucket_groups_audiobook_with_novel(self):
        self.assertEqual(_vocab_source_bucket("anime"), "anime")
        self.assertEqual(_vocab_source_bucket("novel"), "novel")
        self.assertEqual(_vocab_source_bucket("audiobook"), "novel")
        self.assertEqual(_vocab_source_bucket("other"), "other")

    def test_summarize_vocabulary_and_render_html(self):
        start = date(2025, 8, 29)
        time_rows = [
            {"d": (start + timedelta(days=i)).isoformat(),
             "a": 3600.0, "j": 0.0, "n": 0.0, "r": 0.0, "b": 0.0}
            for i in range(10)
        ]
        vocab_rows = [
            {"d": (start + timedelta(days=i)).isoformat(),
             "addedAnime": 12 if i >= 3 else 0,
             "addedNovel": 6 if i >= 3 else 0,
             "addedOther": 2 if i >= 3 else 0,
             "kaishi": 30 if i < 5 else 0,
             "studiedAnime": 6 if i >= 5 else 0,
             "studiedNovel": 3 if i >= 5 else 0,
             "studiedOther": 1 if i >= 5 else 0}
            for i in range(10)
        ]
        vocab = summarize_vocabulary(
            vocab_rows,
            studied_mining_current=48,
            unstudied_mining_current=92,
            unstudied_by_source={"anime": 54, "novel": 28, "other": 10},
            other_japanese_first_cards=15,
        )
        self.assertEqual(vocab["totals"]["addedMining"], 140)
        self.assertEqual(vocab["totals"]["addedAnime"], 84)
        self.assertEqual(vocab["totals"]["addedNovel"], 42)
        self.assertEqual(vocab["totals"]["addedOther"], 14)
        self.assertEqual(vocab["totals"]["studiedKaishi"], 150)
        self.assertEqual(vocab["totals"]["studiedMining"], 50)
        self.assertEqual(vocab["totals"]["studiedAnime"], 30)
        self.assertEqual(vocab["totals"]["studiedNovel"], 15)
        self.assertEqual(vocab["totals"]["studiedOther"], 5)
        self.assertEqual(vocab["totals"]["studiedTotal"], 200)
        self.assertEqual(vocab["totals"]["studiedMiningRecoveredHistorical"], 2)
        self.assertEqual(vocab["totals"]["unstudiedMiningCurrent"], 92)
        self.assertEqual(vocab["totals"]["allJapaneseFirstCards"], 215)
        self.assertEqual([w["days"] for w in vocab["weeklyPerDay"]], [7, 3])
        self.assertEqual(vocab["cumulativeCounts"][-1]["added"], 140)
        self.assertEqual(vocab["cumulativeCounts"][-1]["addedAnime"], 84)
        self.assertEqual(vocab["cumulativeCounts"][-1]["studied"], 200)
        self.assertEqual(vocab["cumulativeCounts"][-1]["studiedNovel"], 15)

        payload = {
            "start": time_rows[0]["d"],
            "end": time_rows[-1]["d"],
            "dayCount": len(time_rows),
            "vocabulary": vocab,
            **summarize_daily(time_rows),
        }
        rendered = render_trend_html(payload)
        self.assertIn("开始学日语以来的单词添加趋势", rendered)
        self.assertIn("开始学日语以来的单词记忆趋势", rendered)
        self.assertIn("累计添加 <strong>140 条</strong>", rendered)
        self.assertIn("动画累计 <strong>84 条</strong>", rendered)
        self.assertIn("轻小说累计 <strong>42 条</strong>", rendered)
        self.assertIn("累计已记忆 <strong>200 张</strong>", rendered)
        self.assertIn("动画累计 <strong>30 张</strong>", rendered)
        self.assertIn("轻小说累计 <strong>15 张</strong>", rendered)
        vw_match = re.search(r"const vocabWeeklyInput = (\[.*?\]);", rendered)
        vc_match = re.search(r"const vocabCumulativeInput = (\[.*?\]);", rendered)
        self.assertIsNotNone(vw_match)
        self.assertIsNotNone(vc_match)
        self.assertEqual(json.loads(vw_match.group(1)), vocab["weeklyPerDay"])
        self.assertEqual(json.loads(vc_match.group(1)), vocab["cumulativeCounts"])


if __name__ == "__main__":
    unittest.main()
