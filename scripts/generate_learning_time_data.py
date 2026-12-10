#!/usr/bin/env python3
"""Export daily, weekly and cumulative study time using the diary's definitions."""

from __future__ import annotations

import argparse
import html
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.book_media import load_audiobook_names
from scripts.generate_anniversary_diary import (
    DEFAULT_ANKI_DB,
    DEFAULT_BACKUPS_DIR,
    DEFAULT_BOOKS_DIR,
    DEFAULT_READING_SCRIPT,
    DEFAULT_START,
    TIME_ZONE,
    allocate_anime_days,
    date_range,
    day_bounds_ms,
    exclude_historical_card,
    find_field_ord,
    find_missing_card_ids,
    find_note_type_id,
    load_anki_days,
    load_mining_records,
    load_reading_days,
    make_db_snapshot,
    recover_historical_card_identities,
    register_unicase,
    resolved_deck_label,
)
from scripts.visualize_lapis_sources import (
    classify_source_category,
    extract_source_label,
    strip_misc_html,
)

SERIES = ("a", "j", "n", "r", "b")
VOCAB_SERIES = (
    "addedAnime",
    "addedNovel",
    "addedOther",
    "added",
    "kaishi",
    "studiedAnime",
    "studiedNovel",
    "studiedOther",
    "mining",
    "studied",
)
DEFAULT_HTML_OUTPUT = Path("output/japanese_learning_all_time_trend.html")


def _vocab_source_bucket(raw_category: str) -> str:
    if raw_category == "anime":
        return "anime"
    if raw_category in {"novel", "audiobook"}:
        return "novel"
    return "other"


def _safe_json_for_script(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")


def render_trend_html(payload: dict) -> str:
    """Render a standalone interactive all-time trend HTML page from the exported payload."""
    start = html.escape(str(payload["start"]))
    end = html.escape(str(payload["end"]))
    day_count = int(payload["dayCount"])
    weekly = payload["weeklyMinutesPerDay"]
    cumulative = payload["cumulativeHours"]
    totals = payload["totalsHours"]
    total_hours = float(payload["totalHours"])
    mean_min = round(float(payload["meanMinutesPerDay"]))
    recent_min = round(float(payload["recent28Days"]["meanMinutesPerDay"]))
    peak_min = round(float(payload["peakWeek"]["totalMinutesPerDay"]))
    last_week_days = int(weekly[-1]["days"])
    partial_suffix = f"（末周 {last_week_days} 天）" if last_week_days < 7 else ""
    weekly_json = _safe_json_for_script(weekly)
    cumulative_json = _safe_json_for_script(cumulative)
    vocab = payload.get("vocabulary")
    vocab_weekly_json = _safe_json_for_script(vocab["weeklyPerDay"]) if vocab else "null"
    vocab_cumulative_json = _safe_json_for_script(vocab["cumulativeCounts"]) if vocab else "null"
    vocab_section_html = ""
    if vocab:
        vt = vocab["totals"]
        v_recent = vocab["recent28Days"]
        recovered_note = (
            f"（含 {int(vt['studiedMiningRecoveredHistorical']):,} 张备份恢复的历史挖词卡）"
            if int(vt.get("studiedMiningRecoveredHistorical", 0)) > 0
            else ""
        )
        vocab_section_html = f"""
  <section id="jp-study-vocab-added-section" class="jp-study-section" aria-labelledby="jp-study-vocab-added-heading">
    <header class="jp-study-header">
      <h2 id="jp-study-vocab-added-heading">开始学日语以来的单词添加趋势</h2>
      <div class="text-small text-muted">{start}—{end} · 共 {day_count} 天 · 每周日均条数{partial_suffix}</div>
      <div class="text-small text-muted">按现存词句挖掘卡（Lapis）笔记创建日统计，区分动画、轻小说（含关联有声书卷册）与其他；Kaishi 1.5k 为预制基础词库，不计入手动添加</div>
      <div class="jp-study-summary" aria-label="单词添加摘要">
        <span>累计添加 <strong>{int(vt['addedMining']):,} 条</strong></span>
        <span>全期日均 <strong>{float(vocab['meanAddedPerDay']):.1f} 条</strong></span>
        <span>最近 4 周 <strong>{float(v_recent['meanAddedPerDay']):.1f} 条</strong></span>
      </div>
      <div class="jp-study-summary jp-study-category-totals" aria-label="单词添加来源累计">
        <span>动画累计 <strong>{int(vt['addedAnime']):,} 条</strong></span>
        <span>轻小说累计 <strong>{int(vt['addedNovel']):,} 条</strong></span>
        <span>其他累计 <strong>{int(vt['addedOther']):,} 条</strong></span>
      </div>
    </header>

    <div class="jp-study-legend viz-row" role="group" aria-label="切换添加来源类别">
      <button type="button" data-vocab-added-series="addedAnime" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-n" aria-hidden="true"></span>动画</button>
      <button type="button" data-vocab-added-series="addedNovel" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-r" aria-hidden="true"></span>轻小说</button>
      <button type="button" data-vocab-added-series="addedOther" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-b" aria-hidden="true"></span>其他</button>
      <span class="jp-study-total-key"><span class="jp-study-line-key" aria-hidden="true"></span>总计</span>
    </div>

    <section class="jp-study-panel" aria-labelledby="jp-study-vocab-added-weekly-heading">
      <h3 id="jp-study-vocab-added-weekly-heading" class="jp-study-panel-title">每周日均添加单词</h3>
      <div class="jp-study-chart-shell" data-vocab-added-chart="weekly">
        <svg role="img" aria-labelledby="jp-study-vocab-added-weekly-title jp-study-vocab-added-weekly-desc">
          <title id="jp-study-vocab-added-weekly-title">每周日均添加词句挖掘卡</title>
          <desc id="jp-study-vocab-added-weekly-desc">堆叠面积图展示每周日均来自动画、轻小说（含关联有声书卷册）及其他的新增词句挖掘卡数量，并以折线展示总计。</desc>
        </svg>
      </div>
    </section>

    <section class="jp-study-panel" aria-labelledby="jp-study-vocab-added-cumulative-heading">
      <div class="jp-study-panel-heading">
        <h3 id="jp-study-vocab-added-cumulative-heading" class="jp-study-panel-title">累计添加单词</h3>
        <span class="text-small text-muted">截至 {end} 累计 {int(vt['addedMining']):,} 条</span>
      </div>
      <div class="jp-study-chart-shell" data-vocab-added-chart="cumulative">
        <svg role="img" aria-labelledby="jp-study-vocab-added-cumulative-title jp-study-vocab-added-cumulative-desc">
          <title id="jp-study-vocab-added-cumulative-title">累计添加词句挖掘卡</title>
          <desc id="jp-study-vocab-added-cumulative-desc">堆叠面积图展示来自动画、轻小说（含关联有声书卷册）及其他的累计新增词句挖掘卡数量，并以折线展示累计总计。</desc>
        </svg>
      </div>
    </section>
  </section>

  <section id="jp-study-vocab-studied-section" class="jp-study-section" aria-labelledby="jp-study-vocab-studied-heading">
    <header class="jp-study-header">
      <h2 id="jp-study-vocab-studied-heading">开始学日语以来的单词记忆趋势</h2>
      <div class="text-small text-muted">{start}—{end} · 共 {day_count} 天 · 每周日均张数{partial_suffix}</div>
      <div class="text-small text-muted">按词汇卡（Kaishi 1.5k + 词句挖掘卡）首次进入复习日统计{recovered_note}，其中轻小说含关联有声书卷册；不含蓝宝书语法/例文、jlab 及数字与计数等非词汇卡（同期另新学 {int(vt['otherJapaneseFirstCards']):,} 张）</div>
      <div class="jp-study-summary" aria-label="单词记忆摘要">
        <span>累计已记忆 <strong>{int(vt['studiedTotal']):,} 张</strong></span>
        <span>全期日均 <strong>{float(vocab['meanStudiedPerDay']):.1f} 张</strong></span>
        <span>最近 4 周 <strong>{float(v_recent['meanStudiedPerDay']):.1f} 张</strong></span>
        <span>现存挖词待学 <strong>{int(vt['unstudiedMiningCurrent']):,} 张</strong></span>
      </div>
      <div class="jp-study-summary jp-study-category-totals" aria-label="单词记忆来源累计">
        <span>Kaishi 1.5k <strong>{int(vt['studiedKaishi']):,} 张</strong></span>
        <span>动画累计 <strong>{int(vt['studiedAnime']):,} 张</strong></span>
        <span>轻小说累计 <strong>{int(vt['studiedNovel']):,} 张</strong></span>
        <span>其他累计 <strong>{int(vt['studiedOther']):,} 张</strong></span>
      </div>
    </header>

    <div class="jp-study-legend viz-row" role="group" aria-label="切换记忆来源类别">
      <button type="button" data-vocab-studied-series="kaishi" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-a" aria-hidden="true"></span>Kaishi 1.5k</button>
      <button type="button" data-vocab-studied-series="studiedAnime" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-n" aria-hidden="true"></span>动画</button>
      <button type="button" data-vocab-studied-series="studiedNovel" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-r" aria-hidden="true"></span>轻小说</button>
      <button type="button" data-vocab-studied-series="studiedOther" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-b" aria-hidden="true"></span>其他</button>
      <span class="jp-study-total-key"><span class="jp-study-line-key" aria-hidden="true"></span>总计</span>
    </div>

    <section class="jp-study-panel" aria-labelledby="jp-study-vocab-studied-weekly-heading">
      <h3 id="jp-study-vocab-studied-weekly-heading" class="jp-study-panel-title">每周日均记忆单词</h3>
      <div class="jp-study-chart-shell" data-vocab-studied-chart="weekly">
        <svg role="img" aria-labelledby="jp-study-vocab-studied-weekly-title jp-study-vocab-studied-weekly-desc">
          <title id="jp-study-vocab-studied-weekly-title">每周日均首次记忆单词</title>
          <desc id="jp-study-vocab-studied-weekly-desc">堆叠面积图展示每周日均首次记忆的 Kaishi 1.5k、动画、轻小说（含关联有声书卷册）及其他词汇卡数量，并以折线展示总计。</desc>
        </svg>
      </div>
    </section>

    <section class="jp-study-panel" aria-labelledby="jp-study-vocab-studied-cumulative-heading">
      <div class="jp-study-panel-heading">
        <h3 id="jp-study-vocab-studied-cumulative-heading" class="jp-study-panel-title">累计记忆单词</h3>
        <span class="text-small text-muted">截至 {end} 累计 {int(vt['studiedTotal']):,} 张</span>
      </div>
      <div class="jp-study-chart-shell" data-vocab-studied-chart="cumulative">
        <svg role="img" aria-labelledby="jp-study-vocab-studied-cumulative-title jp-study-vocab-studied-cumulative-desc">
          <title id="jp-study-vocab-studied-cumulative-title">累计首次记忆单词</title>
          <desc id="jp-study-vocab-studied-cumulative-desc">堆叠面积图展示 Kaishi 1.5k、动画、轻小说（含关联有声书卷册）及其他的累计首次记忆词汇卡数量，并以折线展示累计总计。</desc>
        </svg>
      </div>
    </section>
  </section>"""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>开始学日语以来的学习时间趋势（{start}—{end}）</title>
  <style>
    :root {{
      color-scheme: light dark;
      --background: #ffffff;
      --foreground: #171717;
      --muted-foreground: #6b6b6b;
      --border: #e5e5e5;
      --popover: #ffffff;
      --popover-foreground: #171717;
      --destructive: #dc2626;
      --viz-series-1: #339cff;
      --viz-series-2: #f3883b;
      --viz-series-3: #5dc977;
      --viz-series-4: #eb77b1;
      --viz-series-5: #9b79ec;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --background: #181818;
        --foreground: #f2f2f2;
        --muted-foreground: #a3a3a3;
        --border: #323232;
        --popover: #242424;
        --popover-foreground: #f2f2f2;
        --destructive: #f87171;
        --viz-series-1: #83c3ff;
        --viz-series-2: #f59a56;
        --viz-series-3: #74d58b;
        --viz-series-4: #f08fc0;
        --viz-series-5: #aa91ef;
      }}
    }}
    *, *::before, *::after {{
      box-sizing: border-box;
    }}
    body {{
      margin: 0;
      padding: 24px 20px 36px;
      background: var(--background);
      color: var(--foreground);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
      font-size: 14px;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }}
    .jp-study-page {{
      max-width: 960px;
      margin: 0 auto;
    }}
    .text-small {{
      font-size: 12px;
      line-height: 1.5;
    }}
    .text-muted {{
      color: var(--muted-foreground);
    }}
    .text-destructive {{
      color: var(--destructive);
    }}
    .viz-row {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
    }}
    #jp-study-all-time-trend {{
      position: relative;
      width: 100%;
      color: var(--foreground);
    }}
    #jp-study-all-time-trend .jp-study-header {{
      margin-bottom: 10px;
    }}
    #jp-study-all-time-trend h2 {{
      margin: 0 0 4px;
      font-size: 20px;
      font-weight: 600;
      line-height: 1.3;
    }}
    #jp-study-all-time-trend .jp-study-summary {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px 18px;
      margin-top: 8px;
      color: var(--foreground);
    }}
    #jp-study-all-time-trend .jp-study-summary strong {{
      font-weight: 600;
    }}
    #jp-study-all-time-trend .jp-study-legend {{
      justify-content: flex-start;
      gap: 6px 14px;
      margin-bottom: 6px;
    }}
    #jp-study-all-time-trend .jp-study-legend button {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 2px;
      border: 0;
      background: transparent;
      color: var(--foreground);
      font: inherit;
      cursor: pointer;
    }}
    #jp-study-all-time-trend .jp-study-legend button[aria-pressed="false"] {{
      color: var(--muted-foreground);
      text-decoration: line-through;
    }}
    #jp-study-all-time-trend .jp-study-swatch {{
      width: 11px;
      height: 11px;
      display: inline-block;
    }}
    #jp-study-all-time-trend .jp-study-swatch-a {{ background: var(--viz-series-1); }}
    #jp-study-all-time-trend .jp-study-swatch-j {{ background: var(--viz-series-2); }}
    #jp-study-all-time-trend .jp-study-swatch-n {{ background: var(--viz-series-4); }}
    #jp-study-all-time-trend .jp-study-swatch-r {{ background: var(--viz-series-3); }}
    #jp-study-all-time-trend .jp-study-swatch-b {{ background: var(--viz-series-5); }}
    #jp-study-all-time-trend .jp-study-total-key {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 2px;
    }}
    #jp-study-all-time-trend .jp-study-line-key {{
      width: 17px;
      border-top: 2px solid var(--foreground);
    }}
    #jp-study-all-time-trend .jp-study-panel + .jp-study-panel {{
      margin-top: 22px;
    }}
    #jp-study-all-time-trend .jp-study-panel-heading {{
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 3px 10px;
    }}
    #jp-study-all-time-trend .jp-study-panel-title {{
      margin: 0 0 2px;
      font-size: 16px;
      font-weight: 600;
    }}
    #jp-study-all-time-trend .jp-study-chart-shell {{
      position: relative;
      width: 100%;
    }}
    #jp-study-all-time-trend svg {{
      display: block;
      width: 100%;
      height: auto;
      overflow: visible;
    }}
    #jp-study-all-time-trend .jp-study-frame {{
      fill: none;
      stroke: var(--border);
    }}
    #jp-study-all-time-trend .jp-study-grid line {{
      stroke: var(--border);
      stroke-opacity: 0.55;
    }}
    #jp-study-all-time-trend .jp-study-grid path,
    #jp-study-all-time-trend .jp-study-axis path,
    #jp-study-all-time-trend .jp-study-axis line {{
      stroke: var(--border);
    }}
    #jp-study-all-time-trend .jp-study-axis text,
    #jp-study-all-time-trend .axis-title,
    #jp-study-all-time-trend .jp-study-end-label {{
      fill: var(--foreground);
      font-size: 12px;
    }}
    #jp-study-all-time-trend .jp-study-area {{
      fill-opacity: 0.66;
      stroke-width: 1.25;
    }}
    #jp-study-all-time-trend .jp-study-area-a {{ fill: var(--viz-series-1); stroke: var(--viz-series-1); }}
    #jp-study-all-time-trend .jp-study-area-j {{ fill: var(--viz-series-2); stroke: var(--viz-series-2); }}
    #jp-study-all-time-trend .jp-study-area-n {{ fill: var(--viz-series-4); stroke: var(--viz-series-4); }}
    #jp-study-all-time-trend .jp-study-area-r {{ fill: var(--viz-series-3); stroke: var(--viz-series-3); }}
    #jp-study-all-time-trend .jp-study-area-b {{ fill: var(--viz-series-5); stroke: var(--viz-series-5); }}
    #jp-study-all-time-trend .jp-study-total-line {{
      fill: none;
      stroke: var(--foreground);
      stroke-width: 2;
    }}
    #jp-study-all-time-trend .jp-study-section {{
      margin-top: 34px;
      padding-top: 26px;
      border-top: 1px solid var(--border);
    }}
    #jp-study-all-time-trend .jp-study-line-key-added {{
      border-top-color: var(--viz-series-2);
    }}
    #jp-study-all-time-trend .jp-study-added-line {{
      fill: none;
      stroke: var(--viz-series-2);
      stroke-width: 2.2;
    }}
    #jp-study-all-time-trend .jp-study-end-label-added {{
      fill: var(--viz-series-2);
      font-size: 12px;
      font-weight: 500;
    }}
    #jp-study-all-time-trend .jp-study-hover-guide {{
      stroke: var(--foreground);
      stroke-width: 1;
      stroke-opacity: 0.55;
      pointer-events: none;
    }}
    #jp-study-all-time-trend .jp-study-hover-marker {{
      stroke: var(--background);
      stroke-width: 1.5;
      pointer-events: none;
    }}
    #jp-study-all-time-trend .jp-study-hover-total {{
      fill: var(--foreground);
    }}
    #jp-study-all-time-trend .jp-study-tooltip {{
      position: absolute;
      z-index: 5;
      min-width: 168px;
      padding: 8px 10px;
      border: 1px solid var(--border);
      border-radius: 6px;
      background: var(--popover);
      color: var(--popover-foreground);
      box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12);
      font-size: 12px;
      pointer-events: none;
    }}
    #jp-study-all-time-trend .jp-study-tooltip-date {{
      margin-bottom: 5px;
      font-weight: 600;
    }}
    #jp-study-all-time-trend .jp-study-tooltip-row {{
      display: flex;
      justify-content: space-between;
      gap: 16px;
    }}
    #jp-study-all-time-trend .jp-study-tooltip-label {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }}
    #jp-study-all-time-trend .jp-study-tooltip-value {{
      font-variant-numeric: tabular-nums;
    }}
    #jp-study-all-time-trend .jp-study-tooltip-total {{
      margin-top: 4px;
      padding-top: 4px;
      border-top: 1px solid var(--border);
      font-weight: 600;
    }}
    @media (max-width: 480px) {{
      body {{
        padding: 16px 12px 28px;
      }}
      #jp-study-all-time-trend .jp-study-summary {{
        gap: 5px 12px;
      }}
      #jp-study-all-time-trend .jp-study-legend {{
        gap: 2px 9px;
      }}
    }}
    @media (pointer: coarse) {{
      #jp-study-all-time-trend .jp-study-legend button {{ min-height: 44px; }}
    }}
  </style>
</head>
<body>
<main class="jp-study-page">
<div id="jp-study-all-time-trend" class="jp-study-all-time-trend">
  <header class="jp-study-header">
    <h2>开始学日语以来的学习时间趋势</h2>
    <div class="text-small text-muted">{start}—{end} · 共 {day_count} 天 · 每周日均分钟{partial_suffix}</div>
    <div class="text-small text-muted">TV/OVA 按 24 分钟/集，剧场版按字幕进度估算</div>
    <div class="text-small text-muted">字幕区分：2026-02-21《高木同学》剧场版起计为无字幕，此前计为日语字幕</div>
    <div class="text-small text-muted">有声书按关联阅读器计时归类，含听读；与轻小说时长不重复累计</div>
    <div class="jp-study-summary" aria-label="全程学习摘要">
      <span>全期日均 <strong>{mean_min} 分钟</strong></span>
      <span>最近 4 周 <strong>{recent_min} 分钟</strong></span>
      <span>峰值周 <strong>{peak_min} 分钟</strong></span>
    </div>
    <div class="jp-study-summary jp-study-category-totals" aria-label="学习全程分类累计时间">
      <span>背单词累计 <strong>{float(totals["a"]):.1f} 小时</strong></span>
      <span>日语字幕看番累计 <strong>{float(totals["j"]):.1f} 小时</strong></span>
      <span>无字幕看番累计 <strong>{float(totals["n"]):.1f} 小时</strong></span>
      <span>读轻小说累计 <strong>{float(totals["r"]):.1f} 小时</strong></span>
      <span>听有声书累计 <strong>{float(totals["b"]):.1f} 小时</strong></span>
    </div>
  </header>

  <div class="jp-study-legend viz-row" role="group" aria-label="切换学习类别">
    <button type="button" data-series="a" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-a" aria-hidden="true"></span>背单词</button>
    <button type="button" data-series="j" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-j" aria-hidden="true"></span>看番（日语字幕）</button>
    <button type="button" data-series="n" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-n" aria-hidden="true"></span>看番（无字幕）</button>
    <button type="button" data-series="r" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-r" aria-hidden="true"></span>读轻小说</button>
    <button type="button" data-series="b" aria-pressed="true"><span class="jp-study-swatch jp-study-swatch-b" aria-hidden="true"></span>听有声书</button>
    <span class="jp-study-total-key"><span class="jp-study-line-key" aria-hidden="true"></span>总计</span>
  </div>

  <section class="jp-study-panel" aria-labelledby="jp-study-weekly-heading">
    <h3 id="jp-study-weekly-heading" class="jp-study-panel-title">每周日均时间</h3>
    <div class="jp-study-chart-shell" data-chart="weekly">
      <svg role="img" aria-labelledby="jp-study-weekly-title jp-study-weekly-desc">
        <title id="jp-study-weekly-title">学习全程每周日均学习时间</title>
        <desc id="jp-study-weekly-desc">堆叠面积图展示每周日均背单词、日语字幕看番、无字幕看番、读轻小说和听有声书分钟数，并以折线展示总计。</desc>
      </svg>
    </div>
  </section>

  <section class="jp-study-panel" aria-labelledby="jp-study-cumulative-heading">
    <div class="jp-study-panel-heading">
      <h3 id="jp-study-cumulative-heading" class="jp-study-panel-title">累计学习时间</h3>
      <span class="text-small text-muted">截至 {end} 累计 {total_hours:.1f} 小时</span>
    </div>
    <div class="jp-study-chart-shell" data-chart="cumulative">
      <svg role="img" aria-labelledby="jp-study-cumulative-title jp-study-cumulative-desc">
        <title id="jp-study-cumulative-title">学习全程累计学习时间</title>
        <desc id="jp-study-cumulative-desc">堆叠面积图展示背单词、日语字幕看番、无字幕看番、读轻小说和听有声书的累计小时数，并以折线展示累计总计。</desc>
      </svg>
    </div>
  </section>
{vocab_section_html}
  <div class="tooltip jp-study-tooltip" role="tooltip" hidden></div>
</div>
</main>

<script>
(() => {{
  async function start() {{
    const root = document.getElementById('jp-study-all-time-trend');
    if (!root) return;
    const sources = [
      'https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js',
      'https://unpkg.com/d3@7.9.0/dist/d3.min.js'
    ];
    if (!window.d3?.scaleTime) {{
      for (const src of sources) {{
        try {{
          await new Promise((resolve, reject) => {{
            const script = document.createElement('script');
            const timer = setTimeout(() => {{
              script.remove();
              reject(new Error('Chart library load timed out'));
            }}, 10000);
            script.src = src;
            script.onload = () => {{ clearTimeout(timer); resolve(); }};
            script.onerror = () => {{
              clearTimeout(timer);
              script.remove();
              reject(new Error('Chart library could not be loaded'));
            }};
            document.head.appendChild(script);
          }});
          if (window.d3?.scaleTime) break;
        }} catch (_) {{
          // Try the other approved CDN; do not run the chart without D3.
        }}
      }}
    }}
    if (!window.d3?.scaleTime) {{
      const status = document.createElement('div');
      status.setAttribute('role', 'alert');
      status.className = 'text-small text-destructive';
      status.textContent = '图表依赖加载失败，请联网后重新加载。';
      root.appendChild(status);
      return;
    }}
    initialize(window.d3);
  }}

  function initialize(d3) {{
    const root = document.getElementById('jp-study-all-time-trend');
    if (!root) return;
    if (typeof root.jpStudyCleanup === 'function') root.jpStudyCleanup();
    const cleanups = [];
    root.jpStudyCleanup = () => cleanups.splice(0).forEach(cleanup => cleanup());
    const tooltip = root.querySelector('.jp-study-tooltip');
    const parseDate = d3.timeParse('%Y-%m-%d');
    const weeklyInput = {weekly_json};
    const cumulativeInput = {cumulative_json};
    const order = ['a', 'j', 'n', 'r', 'b'];
    const meta = {{
      a: {{ label: '背单词', color: 'var(--viz-series-1)' }},
      j: {{ label: '看番（日语字幕）', color: 'var(--viz-series-2)' }},
      n: {{ label: '看番（无字幕）', color: 'var(--viz-series-4)' }},
      r: {{ label: '读轻小说', color: 'var(--viz-series-3)' }},
      b: {{ label: '听有声书', color: 'var(--viz-series-5)' }}
    }};
    const active = new Set(order);
    const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const weeklyData = weeklyInput.map(d => ({{ ...d, date: parseDate(d.d) }}));
    const cumulativeData = cumulativeInput.map(d => ({{ ...d, date: parseDate(d.d) }}));

    const configs = {{
      weekly: {{
        values: weeklyData,
        yTitle: '分钟 / 天',
        xTitle: '周（起始日期）',
        valueUnit: '分',
        totalUnit: '分 / 天',
        datePrefix: '约',
        normalHeight: 360,
        narrowHeight: 300,
        endLabel: false
      }},
      cumulative: {{
        values: cumulativeData,
        yTitle: '累计小时',
        xTitle: '日期',
        valueUnit: '小时',
        totalUnit: '小时',
        datePrefix: '截至',
        normalHeight: 310,
        narrowHeight: 270,
        endLabel: true
      }}
    }};

    function interpolateAt(values, targetDate) {{
      const bisect = d3.bisector(d => d.date).left;
      const index = bisect(values, targetDate);
      if (index <= 0) return {{ ...values[0] }};
      if (index >= values.length) return {{ ...values[values.length - 1] }};
      const left = values[index - 1];
      const right = values[index];
      const span = right.date - left.date;
      const t = span > 0 ? (targetDate - left.date) / span : 0;
      const result = {{ date: targetDate }};
      order.forEach(key => {{ result[key] = left[key] + (right[key] - left[key]) * t; }});
      return result;
    }}

    function renderTooltip(kind, config, sample, clientX, clientY) {{
      const keys = order.filter(key => active.has(key));
      const total = d3.sum(keys, key => sample[key]);
      tooltip.innerHTML = `
        <div class="jp-study-tooltip-date">${{config.datePrefix}} ${{d3.timeFormat('%Y-%m-%d')(sample.date)}}</div>
        ${{keys.map(key => `<div class="jp-study-tooltip-row"><span class="jp-study-tooltip-label"><span class="jp-study-swatch jp-study-swatch-${{key}}"></span>${{meta[key].label}}</span><span class="jp-study-tooltip-value">${{sample[key].toFixed(1)}} ${{config.valueUnit}}</span></div>`).join('')}}
        <div class="jp-study-tooltip-row jp-study-tooltip-total"><span>总计</span><span class="jp-study-tooltip-value">${{total.toFixed(1)}} ${{config.totalUnit}}</span></div>`;
      tooltip.dataset.owner = kind;
      tooltip.hidden = false;
      const rootBox = root.getBoundingClientRect();
      const tipBox = tooltip.getBoundingClientRect();
      let left = clientX - rootBox.left + 12;
      let top = clientY - rootBox.top - tipBox.height - 12;
      if (left + tipBox.width > rootBox.width) left = clientX - rootBox.left - tipBox.width - 12;
      if (top < 0) top = clientY - rootBox.top + 12;
      if (top + tipBox.height > rootBox.height) top = rootBox.height - tipBox.height;
      tooltip.style.left = `${{Math.max(0, left)}}px`;
      tooltip.style.top = `${{Math.max(0, top)}}px`;
    }}

    function createChart(kind) {{
      const config = configs[kind];
      const shellNode = root.querySelector(`[data-chart="${{kind}}"]`);
      const chartSvg = d3.select(shellNode.querySelector('svg'));
      chartSvg.selectAll('g').remove();
      let dimensions = null;
      let touchPinned = false;
      let resizeFrame = 0;
      let drawnWidth = 0;

      const base = chartSvg.append('g');
      const gridG = base.append('g').attr('class', 'jp-study-grid');
      const areasG = base.append('g');
      const totalPath = base.append('path').attr('class', 'jp-study-total-line');
      const xAxisG = base.append('g').attr('class', 'jp-study-axis');
      const yAxisG = base.append('g').attr('class', 'jp-study-axis');
      const frame = base.append('rect').attr('class', 'jp-study-frame').attr('data-chart-frame', '');
      const xTitle = base.append('text').attr('class', 'axis-title').attr('data-axis', 'x').attr('text-anchor', 'middle').text(config.xTitle);
      const yTitle = base.append('text').attr('class', 'axis-title').attr('data-axis', 'y').attr('text-anchor', 'middle').text(config.yTitle);
      const endLabel = base.append('text').attr('class', 'jp-study-end-label').attr('text-anchor', 'end');
      const guide = base.append('line').attr('class', 'jp-study-hover-guide').attr('data-chart-hover-guide', '').style('display', 'none');
      const markersG = base.append('g');
      const overlay = base.append('rect')
        .attr('fill', 'transparent')
        .attr('data-chart-hit', '')
        .attr('data-chart-hover-overlay', 'cross-series')
        .style('cursor', 'crosshair');

      function clearHover() {{
        touchPinned = false;
        guide.style('display', 'none');
        markersG.selectAll('*').remove();
        if (tooltip.dataset.owner === kind) tooltip.hidden = true;
      }}

      function updateHover(event) {{
        if (!dimensions) return;
        const [px] = d3.pointer(event, chartSvg.node());
        const xPos = Math.max(dimensions.margin.left, Math.min(dimensions.width - dimensions.margin.right, px));
        const sample = interpolateAt(config.values, dimensions.x.invert(xPos));
        const keys = order.filter(key => active.has(key));
        let cumulativeSum = 0;
        const markerData = keys.map(key => {{
          const value = sample[key];
          const midpoint = cumulativeSum + value / 2;
          cumulativeSum += value;
          return {{ key, midpoint }};
        }});
        guide.style('display', null)
          .attr('x1', xPos).attr('x2', xPos)
          .attr('y1', dimensions.margin.top).attr('y2', dimensions.height - dimensions.margin.bottom);
        markersG.selectAll('circle.jp-study-hover-marker')
          .data(markerData, d => d.key)
          .join('circle')
          .attr('class', d => `jp-study-hover-marker jp-study-hover-marker-${{d.key}}`)
          .attr('data-chart-hover-marker', '')
          .attr('r', 4)
          .attr('cx', xPos)
          .attr('cy', d => dimensions.y(d.midpoint))
          .attr('fill', d => meta[d.key].color);
        markersG.selectAll('circle.jp-study-hover-total')
          .data([{{ total: cumulativeSum }}])
          .join('circle')
          .attr('class', 'jp-study-hover-marker jp-study-hover-total')
          .attr('data-chart-hover-marker', '')
          .attr('r', 4)
          .attr('cx', xPos)
          .attr('cy', d => dimensions.y(d.total));
        renderTooltip(kind, config, sample, event.clientX, event.clientY);
      }}

      function draw(animate = false) {{
        const width = Math.round(shellNode.getBoundingClientRect().width);
        if (width < 160) return;
        drawnWidth = width;
        const height = width < 480 ? config.narrowHeight : config.normalHeight;
        const margin = width < 480
          ? {{ top: 14, right: 16, bottom: 58, left: 64 }}
          : {{ top: 16, right: 24, bottom: 58, left: 68 }};
        chartSvg.attr('viewBox', `0 0 ${{width}} ${{height}}`);
        const keys = order.filter(key => active.has(key));
        const xExtent = d3.extent(config.values, d => d.date);
        const x = d3.scaleTime()
          .domain([d3.timeDay.offset(xExtent[0], -3), d3.timeDay.offset(xExtent[1], 3)])
          .range([margin.left, width - margin.right]);
        const maxTotal = d3.max(config.values, d => d3.sum(keys, key => d[key])) || 1;
        const y = d3.scaleLinear()
          .domain([0, maxTotal * 1.08])
          .nice()
          .range([height - margin.bottom, margin.top]);
        const stack = d3.stack().keys(keys)(config.values);
        const area = d3.area()
          .x(d => x(d.data.date))
          .y0(d => y(d[0]))
          .y1(d => y(d[1]))
          .curve(d3.curveMonotoneX);
        const totalLine = d3.line()
          .x(d => x(d.date))
          .y(d => y(d3.sum(keys, key => d[key])))
          .curve(d3.curveMonotoneX);
        chartSvg.interrupt();
        areasG.selectAll('path').interrupt();
        totalPath.interrupt();
        const transition = animate && !prefersReduced ? chartSvg.transition().duration(260) : null;

        const areaSelection = areasG.selectAll('path.jp-study-area')
          .data(stack, d => d.key)
          .join(
            enter => enter.append('path').attr('class', d => `jp-study-area jp-study-area-${{d.key}}`),
            update => update,
            exit => exit.remove()
          );
        if (transition) {{
          areaSelection.transition(transition).attr('d', area);
          totalPath.transition(transition).attr('d', totalLine(config.values));
        }} else {{
          areaSelection.attr('d', area);
          totalPath.attr('d', totalLine(config.values));
        }}

        const xInterval = width < 480 ? d3.timeMonth.every(4) : d3.timeMonth.every(2);
        const yTickCount = width < 480 ? 4 : 6;
        const xAxis = d3.axisBottom(x).ticks(xInterval).tickFormat(d3.timeFormat('%Y-%m'));
        const yAxis = d3.axisLeft(y).ticks(yTickCount).tickFormat(d => `${{d}}`);
        const yGrid = d3.axisLeft(y).ticks(yTickCount).tickSize(-(width - margin.left - margin.right)).tickFormat('');
        gridG.attr('transform', `translate(${{margin.left}},0)`).call(yGrid).call(g => g.select('.domain').remove());
        xAxisG.attr('transform', `translate(0,${{height - margin.bottom}})`).call(xAxis);
        yAxisG.attr('transform', `translate(${{margin.left}},0)`).call(yAxis);
        xAxisG.selectAll('text').attr('fill', 'var(--foreground)').attr('font-size', 12);
        yAxisG.selectAll('text').attr('fill', 'var(--foreground)').attr('font-size', 12);

        frame.attr('x', margin.left).attr('y', margin.top)
          .attr('width', width - margin.left - margin.right)
          .attr('height', height - margin.top - margin.bottom);
        xTitle.attr('x', (margin.left + width - margin.right) / 2).attr('y', height - 10);
        yTitle.attr('transform', `translate(16,${{(margin.top + height - margin.bottom) / 2}}) rotate(-90)`);
        overlay.attr('x', margin.left).attr('y', margin.top)
          .attr('width', width - margin.left - margin.right)
          .attr('height', height - margin.top - margin.bottom);

        if (config.endLabel) {{
          const last = config.values[config.values.length - 1];
          const endTotal = d3.sum(keys, key => last[key]);
          endLabel.style('display', null)
            .attr('x', x(last.date) - 6)
            .attr('y', Math.max(margin.top + 12, y(endTotal) - 7))
            .text(`${{endTotal.toFixed(1)}} 小时`);
        }} else {{
          endLabel.style('display', 'none');
        }}

        dimensions = {{ width, height, margin, x, y }};
      }}

      overlay.on('pointermove', event => {{
        if (!touchPinned && event.pointerType !== 'touch') updateHover(event);
      }}).on('pointerleave', () => {{
        if (!touchPinned) clearHover();
      }}).on('pointerdown', event => {{
        if (event.pointerType !== 'touch') return;
        if (touchPinned) clearHover();
        else {{ updateHover(event); touchPinned = true; }}
      }});
      const scheduleResize = () => {{
        if (resizeFrame) return;
        resizeFrame = requestAnimationFrame(() => {{
          resizeFrame = 0;
          const width = Math.round(shellNode.getBoundingClientRect().width);
          if (width !== drawnWidth) draw(false);
        }});
      }};
      if (typeof ResizeObserver === 'function') {{
        const observer = new ResizeObserver(scheduleResize);
        observer.observe(shellNode);
        cleanups.push(() => observer.disconnect());
      }} else {{
        window.addEventListener('resize', scheduleResize);
        cleanups.push(() => window.removeEventListener('resize', scheduleResize));
      }}
      cleanups.push(() => {{
        cancelAnimationFrame(resizeFrame);
        chartSvg.interrupt();
        chartSvg.selectAll('*').interrupt();
      }});
      draw(false);
      return {{ draw, clearHover }};
    }}

    const charts = [createChart('weekly'), createChart('cumulative')];
    root.querySelectorAll('[data-series]').forEach(button => {{
      const toggle = () => {{
        const key = button.dataset.series;
        if (active.has(key) && active.size === 1) return;
        if (active.has(key)) active.delete(key); else active.add(key);
        button.setAttribute('aria-pressed', active.has(key) ? 'true' : 'false');
        charts.forEach(chart => {{
          chart.clearHover();
          chart.draw(true);
        }});
      }};
      button.addEventListener('click', toggle);
      cleanups.push(() => button.removeEventListener('click', toggle));
    }});

    const vocabWeeklyInput = {vocab_weekly_json};
    const vocabCumulativeInput = {vocab_cumulative_json};
    if (Array.isArray(vocabWeeklyInput) && Array.isArray(vocabCumulativeInput)) {{
      const vocabWeeklyData = vocabWeeklyInput.map(d => ({{ ...d, date: parseDate(d.d) }}));
      const vocabCumulativeData = vocabCumulativeInput.map(d => ({{ ...d, date: parseDate(d.d) }}));

      function createStackedVocabGroup(groupConfig) {{
        const groupOrder = groupConfig.order;
        const groupMeta = groupConfig.meta;
        const groupActive = new Set(groupOrder);

        function interpolateGroupAt(values, targetDate) {{
          const bisect = d3.bisector(d => d.date).left;
          const index = bisect(values, targetDate);
          if (index <= 0) return {{ ...values[0] }};
          if (index >= values.length) return {{ ...values[values.length - 1] }};
          const left = values[index - 1];
          const right = values[index];
          const span = right.date - left.date;
          const t = span > 0 ? (targetDate - left.date) / span : 0;
          const result = {{ date: targetDate }};
          groupOrder.forEach(key => {{ result[key] = left[key] + (right[key] - left[key]) * t; }});
          return result;
        }}

        function renderGroupTooltip(ownerKey, cfg, sample, clientX, clientY) {{
          const keys = groupOrder.filter(key => groupActive.has(key));
          const total = d3.sum(keys, key => sample[key]);
          tooltip.innerHTML = `
            <div class="jp-study-tooltip-date">${{cfg.datePrefix}} ${{d3.timeFormat('%Y-%m-%d')(sample.date)}}</div>
            ${{keys.map(key => `<div class="jp-study-tooltip-row"><span class="jp-study-tooltip-label"><span class="jp-study-swatch ${{groupMeta[key].swatchClass}}"></span>${{groupMeta[key].label}}</span><span class="jp-study-tooltip-value">${{cfg.formatValue(sample[key])}}</span></div>`).join('')}}
            <div class="jp-study-tooltip-row jp-study-tooltip-total"><span>总计</span><span class="jp-study-tooltip-value">${{cfg.formatTotal(total)}}</span></div>`;
          tooltip.dataset.owner = ownerKey;
          tooltip.hidden = false;
          const rootBox = root.getBoundingClientRect();
          const tipBox = tooltip.getBoundingClientRect();
          let left = clientX - rootBox.left + 12;
          let top = clientY - rootBox.top - tipBox.height - 12;
          if (left + tipBox.width > rootBox.width) left = clientX - rootBox.left - tipBox.width - 12;
          if (top < 0) top = clientY - rootBox.top + 12;
          if (top + tipBox.height > rootBox.height) top = rootBox.height - tipBox.height;
          tooltip.style.left = `${{Math.max(0, left)}}px`;
          tooltip.style.top = `${{Math.max(0, top)}}px`;
        }}

        function createGroupChart(kind, cfg) {{
          const ownerKey = `${{groupConfig.id}}-${{kind}}`;
          const shellNode = root.querySelector(`[${{groupConfig.chartAttr}}="${{kind}}"]`);
          if (!shellNode) return {{ draw() {{}}, clearHover() {{}} }};
          const chartSvg = d3.select(shellNode.querySelector('svg'));
          chartSvg.selectAll('g').remove();
          let dimensions = null;
          let touchPinned = false;
          let resizeFrame = 0;
          let drawnWidth = 0;

          const base = chartSvg.append('g');
          const gridG = base.append('g').attr('class', 'jp-study-grid');
          const areasG = base.append('g');
          const totalPath = base.append('path').attr('class', 'jp-study-total-line');
          const xAxisG = base.append('g').attr('class', 'jp-study-axis');
          const yAxisG = base.append('g').attr('class', 'jp-study-axis');
          const frame = base.append('rect').attr('class', 'jp-study-frame').attr('data-chart-frame', '');
          const xTitle = base.append('text').attr('class', 'axis-title').attr('data-axis', 'x').attr('text-anchor', 'middle').text(cfg.xTitle);
          const yTitle = base.append('text').attr('class', 'axis-title').attr('data-axis', 'y').attr('text-anchor', 'middle').text(cfg.yTitle);
          const endLabel = base.append('text').attr('class', 'jp-study-end-label').attr('text-anchor', 'end');
          const guide = base.append('line').attr('class', 'jp-study-hover-guide').attr('data-chart-hover-guide', '').style('display', 'none');
          const markersG = base.append('g');
          const overlay = base.append('rect')
            .attr('fill', 'transparent')
            .attr('data-chart-hit', '')
            .attr('data-chart-hover-overlay', 'cross-series')
            .style('cursor', 'crosshair');

          function clearHover() {{
            touchPinned = false;
            guide.style('display', 'none');
            markersG.selectAll('*').remove();
            if (tooltip.dataset.owner === ownerKey) tooltip.hidden = true;
          }}

          function updateHover(event) {{
            if (!dimensions) return;
            const [px] = d3.pointer(event, chartSvg.node());
            const xPos = Math.max(dimensions.margin.left, Math.min(dimensions.width - dimensions.margin.right, px));
            const sample = interpolateGroupAt(cfg.values, dimensions.x.invert(xPos));
            const keys = groupOrder.filter(key => groupActive.has(key));
            let cumulativeSum = 0;
            const markerData = keys.map(key => {{
              const value = sample[key];
              const midpoint = cumulativeSum + value / 2;
              cumulativeSum += value;
              return {{ key, midpoint }};
            }});
            guide.style('display', null)
              .attr('x1', xPos).attr('x2', xPos)
              .attr('y1', dimensions.margin.top).attr('y2', dimensions.height - dimensions.margin.bottom);
            markersG.selectAll('circle.jp-study-hover-marker')
              .data(markerData, d => d.key)
              .join('circle')
              .attr('class', 'jp-study-hover-marker')
              .attr('r', 4)
              .attr('cx', xPos)
              .attr('cy', d => dimensions.y(d.midpoint))
              .attr('fill', d => groupMeta[d.key].color);
            markersG.selectAll('circle.jp-study-hover-total')
              .data([{{ total: cumulativeSum }}])
              .join('circle')
              .attr('class', 'jp-study-hover-marker jp-study-hover-total')
              .attr('r', 4)
              .attr('cx', xPos)
              .attr('cy', d => dimensions.y(d.total));
            renderGroupTooltip(ownerKey, cfg, sample, event.clientX, event.clientY);
          }}

          function draw(animate = false) {{
            const width = Math.round(shellNode.getBoundingClientRect().width);
            if (width < 160) return;
            drawnWidth = width;
            const height = width < 480 ? cfg.narrowHeight : cfg.normalHeight;
            const margin = width < 480
              ? {{ top: 14, right: 16, bottom: 58, left: 64 }}
              : {{ top: 16, right: 24, bottom: 58, left: 68 }};
            chartSvg.attr('viewBox', `0 0 ${{width}} ${{height}}`);
            const keys = groupOrder.filter(key => groupActive.has(key));
            const xExtent = d3.extent(cfg.values, d => d.date);
            const x = d3.scaleTime()
              .domain([d3.timeDay.offset(xExtent[0], -3), d3.timeDay.offset(xExtent[1], 3)])
              .range([margin.left, width - margin.right]);
            const maxTotal = d3.max(cfg.values, d => d3.sum(keys, key => d[key])) || 1;
            const y = d3.scaleLinear()
              .domain([0, maxTotal * 1.08])
              .nice()
              .range([height - margin.bottom, margin.top]);
            const stack = d3.stack().keys(keys)(cfg.values);
            const area = d3.area()
              .x(d => x(d.data.date))
              .y0(d => y(d[0]))
              .y1(d => y(d[1]))
              .curve(d3.curveMonotoneX);
            const totalLine = d3.line()
              .x(d => x(d.date))
              .y(d => y(d3.sum(keys, key => d[key])))
              .curve(d3.curveMonotoneX);

            chartSvg.interrupt();
            areasG.selectAll('path').interrupt();
            totalPath.interrupt();
            const transition = animate && !prefersReduced ? chartSvg.transition().duration(260) : null;
            const areaSelection = areasG.selectAll('path.jp-study-area')
              .data(stack, d => d.key)
              .join(
                enter => enter.append('path').attr('class', d => `jp-study-area ${{groupMeta[d.key].areaClass}}`),
                update => update,
                exit => exit.remove()
              );
            if (transition) {{
              areaSelection.transition(transition).attr('d', area);
              totalPath.transition(transition).attr('d', totalLine(cfg.values));
            }} else {{
              areaSelection.attr('d', area);
              totalPath.attr('d', totalLine(cfg.values));
            }}

            const xInterval = width < 480 ? d3.timeMonth.every(4) : d3.timeMonth.every(2);
            const yTickCount = width < 480 ? 4 : 6;
            const xAxis = d3.axisBottom(x).ticks(xInterval).tickFormat(d3.timeFormat('%Y-%m'));
            const yAxis = d3.axisLeft(y).ticks(yTickCount).tickFormat(d => d >= 1000 ? `${{(d / 1000).toFixed(d % 1000 === 0 ? 0 : 1)}}k` : `${{d}}`);
            const yGrid = d3.axisLeft(y).ticks(yTickCount).tickSize(-(width - margin.left - margin.right)).tickFormat('');
            gridG.attr('transform', `translate(${{margin.left}},0)`).call(yGrid).call(g => g.select('.domain').remove());
            xAxisG.attr('transform', `translate(0,${{height - margin.bottom}})`).call(xAxis);
            yAxisG.attr('transform', `translate(${{margin.left}},0)`).call(yAxis);
            xAxisG.selectAll('text').attr('fill', 'var(--foreground)').attr('font-size', 12);
            yAxisG.selectAll('text').attr('fill', 'var(--foreground)').attr('font-size', 12);

            frame.attr('x', margin.left).attr('y', margin.top)
              .attr('width', width - margin.left - margin.right)
              .attr('height', height - margin.top - margin.bottom);
            xTitle.attr('x', (margin.left + width - margin.right) / 2).attr('y', height - 10);
            yTitle.attr('transform', `translate(16,${{(margin.top + height - margin.bottom) / 2}}) rotate(-90)`);
            overlay.attr('x', margin.left).attr('y', margin.top)
              .attr('width', width - margin.left - margin.right)
              .attr('height', height - margin.top - margin.bottom);

            if (cfg.endLabel) {{
              const last = cfg.values[cfg.values.length - 1];
              const endTotal = d3.sum(keys, key => last[key]);
              endLabel.style('display', null)
                .attr('x', x(last.date) - 6)
                .attr('y', Math.max(margin.top + 12, y(endTotal) - 7))
                .text(cfg.formatTotal(endTotal));
            }} else {{
              endLabel.style('display', 'none');
            }}

            dimensions = {{ width, height, margin, x, y }};
          }}

          overlay.on('pointermove', event => {{
            if (!touchPinned && event.pointerType !== 'touch') updateHover(event);
          }}).on('pointerleave', () => {{
            if (!touchPinned) clearHover();
          }}).on('pointerdown', event => {{
            if (event.pointerType !== 'touch') return;
            if (touchPinned) clearHover();
            else {{ updateHover(event); touchPinned = true; }}
          }});
          const scheduleResize = () => {{
            if (resizeFrame) return;
            resizeFrame = requestAnimationFrame(() => {{
              resizeFrame = 0;
              const width = Math.round(shellNode.getBoundingClientRect().width);
              if (width !== drawnWidth) draw(false);
            }});
          }};
          if (typeof ResizeObserver === 'function') {{
            const observer = new ResizeObserver(scheduleResize);
            observer.observe(shellNode);
            cleanups.push(() => observer.disconnect());
          }} else {{
            window.addEventListener('resize', scheduleResize);
            cleanups.push(() => window.removeEventListener('resize', scheduleResize));
          }}
          cleanups.push(() => {{
            cancelAnimationFrame(resizeFrame);
            chartSvg.interrupt();
            chartSvg.selectAll('*').interrupt();
          }});
          draw(false);
          return {{ draw, clearHover }};
        }}

        const groupCharts = [
          createGroupChart('weekly', groupConfig.weekly),
          createGroupChart('cumulative', groupConfig.cumulative)
        ];
        root.querySelectorAll(`[${{groupConfig.seriesAttr}}]`).forEach(button => {{
          const toggle = () => {{
            const key = button.getAttribute(groupConfig.seriesAttr);
            if (groupActive.has(key) && groupActive.size === 1) return;
            if (groupActive.has(key)) groupActive.delete(key); else groupActive.add(key);
            button.setAttribute('aria-pressed', groupActive.has(key) ? 'true' : 'false');
            groupCharts.forEach(chart => {{
              chart.clearHover();
              chart.draw(true);
            }});
          }};
          button.addEventListener('click', toggle);
          cleanups.push(() => button.removeEventListener('click', toggle));
        }});
      }}

      createStackedVocabGroup({{
        id: 'vocab-added',
        chartAttr: 'data-vocab-added-chart',
        seriesAttr: 'data-vocab-added-series',
        order: ['addedAnime', 'addedNovel', 'addedOther'],
        meta: {{
          addedAnime: {{ label: '动画', color: 'var(--viz-series-4)', swatchClass: 'jp-study-swatch-n', areaClass: 'jp-study-area-n' }},
          addedNovel: {{ label: '轻小说', color: 'var(--viz-series-3)', swatchClass: 'jp-study-swatch-r', areaClass: 'jp-study-area-r' }},
          addedOther: {{ label: '其他', color: 'var(--viz-series-5)', swatchClass: 'jp-study-swatch-b', areaClass: 'jp-study-area-b' }}
        }},
        weekly: {{
          values: vocabWeeklyData,
          yTitle: '条 / 天',
          xTitle: '周（起始日期）',
          datePrefix: '约',
          normalHeight: 330,
          narrowHeight: 280,
          endLabel: false,
          formatValue: v => `${{v.toFixed(1)}} 条`,
          formatTotal: v => `${{v.toFixed(1)}} 条 / 天`
        }},
        cumulative: {{
          values: vocabCumulativeData,
          yTitle: '累计条数',
          xTitle: '日期',
          datePrefix: '截至',
          normalHeight: 300,
          narrowHeight: 260,
          endLabel: true,
          formatValue: v => `${{Math.round(v).toLocaleString('en-US')}} 条`,
          formatTotal: v => `${{Math.round(v).toLocaleString('en-US')}} 条`
        }}
      }});

      createStackedVocabGroup({{
        id: 'vocab-studied',
        chartAttr: 'data-vocab-studied-chart',
        seriesAttr: 'data-vocab-studied-series',
        order: ['kaishi', 'studiedAnime', 'studiedNovel', 'studiedOther'],
        meta: {{
          kaishi: {{ label: 'Kaishi 1.5k', color: 'var(--viz-series-1)', swatchClass: 'jp-study-swatch-a', areaClass: 'jp-study-area-a' }},
          studiedAnime: {{ label: '动画', color: 'var(--viz-series-4)', swatchClass: 'jp-study-swatch-n', areaClass: 'jp-study-area-n' }},
          studiedNovel: {{ label: '轻小说', color: 'var(--viz-series-3)', swatchClass: 'jp-study-swatch-r', areaClass: 'jp-study-area-r' }},
          studiedOther: {{ label: '其他', color: 'var(--viz-series-5)', swatchClass: 'jp-study-swatch-b', areaClass: 'jp-study-area-b' }}
        }},
        weekly: {{
          values: vocabWeeklyData,
          yTitle: '张 / 天',
          xTitle: '周（起始日期）',
          datePrefix: '约',
          normalHeight: 330,
          narrowHeight: 280,
          endLabel: false,
          formatValue: v => `${{v.toFixed(1)}} 张`,
          formatTotal: v => `${{v.toFixed(1)}} 张 / 天`
        }},
        cumulative: {{
          values: vocabCumulativeData,
          yTitle: '累计张数',
          xTitle: '日期',
          datePrefix: '截至',
          normalHeight: 300,
          narrowHeight: 260,
          endLabel: true,
          formatValue: v => `${{Math.round(v).toLocaleString('en-US')}} 张`,
          formatTotal: v => `${{Math.round(v).toLocaleString('en-US')}} 张`
        }}
      }});
    }}
  }}

  if (document.readyState === 'loading') {{
    document.addEventListener('DOMContentLoaded', start, {{ once: true }});
  }} else {{
    start();
  }}
}})();
</script>
</body>
</html>
"""


def summarize_daily(daily: list[dict]) -> dict:
    """Keep seconds as the source of truth, including incomplete final weeks."""
    if not daily:
        raise ValueError("No days to summarize")
    for previous, current in zip(daily, daily[1:]):
        if date.fromisoformat(current["d"]) - date.fromisoformat(previous["d"]) != timedelta(days=1):
            raise ValueError("Daily rows must be contiguous and ordered")
    if any(not math.isfinite(row[key]) or row[key] < 0 for row in daily for key in SERIES):
        raise ValueError("Study seconds must be finite and non-negative")
    totals = {key: math.fsum(row[key] for row in daily) for key in SERIES}
    weekly = []
    for offset in range(0, len(daily), 7):
        rows = daily[offset : offset + 7]
        weekly.append({
            "d": rows[0]["d"],
            "end": rows[-1]["d"],
            "days": len(rows),
            **{key: math.fsum(row[key] for row in rows) / len(rows) / 60 for key in SERIES},
        })
    cumulative = [{
        "d": (date.fromisoformat(daily[0]["d"]) - timedelta(days=1)).isoformat(),
        **{key: 0.0 for key in SERIES},
    }]
    running = {key: 0.0 for key in SERIES}
    for row in daily:
        for key in SERIES:
            running[key] += row[key]
        cumulative.append({"d": row["d"], **{key: running[key] / 3600 for key in SERIES}})
    recent = daily[-28:]
    peak = max(weekly, key=lambda row: sum(row[key] for key in SERIES))
    return {
        "dailySeconds": daily,
        "weeklyMinutesPerDay": weekly,
        "cumulativeHours": cumulative,
        "totalsSeconds": totals,
        "totalsHours": {key: value / 3600 for key, value in totals.items()},
        "totalHours": math.fsum(totals.values()) / 3600,
        "meanMinutesPerDay": math.fsum(totals.values()) / len(daily) / 60,
        "recent28Days": {
            "start": recent[0]["d"],
            "end": recent[-1]["d"],
            "days": len(recent),
            "meanMinutesPerDay": math.fsum(row[key] for row in recent for key in SERIES) / len(recent) / 60,
        },
        "peakWeek": {**peak, "totalMinutesPerDay": sum(peak[key] for key in SERIES)},
    }


def summarize_vocabulary(
    daily_vocab: list[dict],
    *,
    studied_mining_current: int | None = None,
    unstudied_mining_current: int | None = None,
    unstudied_by_source: dict[str, int] | None = None,
    detailed_added: dict[str, int] | None = None,
    detailed_studied: dict[str, int] | None = None,
    other_japanese_first_cards: int = 0,
) -> dict:
    """Summarize daily added mining notes and first-studied vocabulary cards by source."""
    if not daily_vocab:
        raise ValueError("No vocabulary days to summarize")
    normalized: list[dict] = []
    for previous, current in zip(daily_vocab, daily_vocab[1:]):
        if date.fromisoformat(current["d"]) - date.fromisoformat(previous["d"]) != timedelta(days=1):
            raise ValueError("Daily vocabulary rows must be contiguous and ordered")
    for row in daily_vocab:
        if "addedAnime" in row or "addedNovel" in row or "addedOther" in row:
            added_anime = int(row.get("addedAnime", 0))
            added_novel = int(row.get("addedNovel", 0))
            added_other = int(row.get("addedOther", 0))
            added = added_anime + added_novel + added_other
        else:
            added = int(row["added"])
            added_anime, added_novel, added_other = 0, 0, added
        kaishi = int(row["kaishi"])
        if "studiedAnime" in row or "studiedNovel" in row or "studiedOther" in row:
            studied_anime = int(row.get("studiedAnime", 0))
            studied_novel = int(row.get("studiedNovel", 0))
            studied_other = int(row.get("studiedOther", 0))
            mining = studied_anime + studied_novel + studied_other
        else:
            mining = int(row["mining"])
            studied_anime, studied_novel, studied_other = 0, 0, mining
        if min(added_anime, added_novel, added_other, kaishi, studied_anime, studied_novel, studied_other) < 0:
            raise ValueError("Vocabulary counts must be non-negative")
        normalized.append({
            "d": row["d"],
            "addedAnime": added_anime,
            "addedNovel": added_novel,
            "addedOther": added_other,
            "added": added,
            "kaishi": kaishi,
            "studiedAnime": studied_anime,
            "studiedNovel": studied_novel,
            "studiedOther": studied_other,
            "mining": mining,
            "studied": kaishi + mining,
        })
    totals = {key: sum(row[key] for row in normalized) for key in VOCAB_SERIES}
    weekly = []
    for offset in range(0, len(normalized), 7):
        rows = normalized[offset : offset + 7]
        weekly.append({
            "d": rows[0]["d"],
            "end": rows[-1]["d"],
            "days": len(rows),
            **{key: sum(row[key] for row in rows) / len(rows) for key in VOCAB_SERIES},
        })
    cumulative = [{
        "d": (date.fromisoformat(normalized[0]["d"]) - timedelta(days=1)).isoformat(),
        **{key: 0 for key in VOCAB_SERIES},
    }]
    running = {key: 0 for key in VOCAB_SERIES}
    for row in normalized:
        for key in VOCAB_SERIES:
            running[key] += row[key]
        cumulative.append({"d": row["d"], **running})
    recent = normalized[-28:]
    current_studied = totals["mining"] if studied_mining_current is None else int(studied_mining_current)
    recovered_studied = max(0, totals["mining"] - current_studied)
    unstudied = (
        max(0, totals["added"] - current_studied)
        if unstudied_mining_current is None
        else int(unstudied_mining_current)
    )
    other_first = int(other_japanese_first_cards)
    result_totals = {
        "addedMining": totals["added"],
        "addedAnime": totals["addedAnime"],
        "addedNovel": totals["addedNovel"],
        "addedOther": totals["addedOther"],
        "studiedTotal": totals["studied"],
        "studiedKaishi": totals["kaishi"],
        "studiedMining": totals["mining"],
        "studiedAnime": totals["studiedAnime"],
        "studiedNovel": totals["studiedNovel"],
        "studiedOther": totals["studiedOther"],
        "studiedMiningCurrent": current_studied,
        "studiedMiningRecoveredHistorical": recovered_studied,
        "unstudiedMiningCurrent": unstudied,
        "otherJapaneseFirstCards": other_first,
        "allJapaneseFirstCards": totals["studied"] + other_first,
    }
    if unstudied_by_source is not None:
        result_totals["unstudiedBySource"] = {
            "anime": int(unstudied_by_source.get("anime", 0)),
            "novel": int(unstudied_by_source.get("novel", 0)),
            "other": int(unstudied_by_source.get("other", 0)),
        }
    if detailed_added is not None or detailed_studied is not None:
        result_totals["byDetailedSource"] = {
            "added": {k: int((detailed_added or {}).get(k, 0)) for k in ("anime", "novel", "audiobook", "other")},
            "studied": {k: int((detailed_studied or {}).get(k, 0)) for k in ("anime", "novel", "audiobook", "other")},
        }
    return {
        "series": {
            "addedAnime": "动画",
            "addedNovel": "轻小说（含关联有声书）",
            "addedOther": "其他",
            "added": "新增词句挖掘卡总计",
            "kaishi": "Kaishi 1.5k",
            "studiedAnime": "词句挖掘（动画）",
            "studiedNovel": "词句挖掘（轻小说，含关联有声书）",
            "studiedOther": "词句挖掘（其他）",
            "mining": "已记忆词句挖掘卡总计",
            "studied": "已记忆单词总计",
        },
        "dailyCounts": normalized,
        "weeklyPerDay": weekly,
        "cumulativeCounts": cumulative,
        "totals": result_totals,
        "activeDays": {
            "added": sum(row["added"] > 0 for row in normalized),
            "studied": sum(row["studied"] > 0 for row in normalized),
            "kaishi": sum(row["kaishi"] > 0 for row in normalized),
            "mining": sum(row["mining"] > 0 for row in normalized),
        },
        "meanAddedPerDay": totals["added"] / len(normalized),
        "meanStudiedPerDay": totals["studied"] / len(normalized),
        "recent28Days": {
            "start": recent[0]["d"],
            "end": recent[-1]["d"],
            "days": len(recent),
            "meanAddedPerDay": sum(row["added"] for row in recent) / len(recent),
            "meanStudiedPerDay": sum(row["studied"] for row in recent) / len(recent),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START)
    parser.add_argument("--end", type=date.fromisoformat, default=datetime.now(TIME_ZONE).date() - timedelta(days=1))
    parser.add_argument("--db", type=Path, default=DEFAULT_ANKI_DB)
    parser.add_argument("--backups-dir", type=Path, default=DEFAULT_BACKUPS_DIR)
    parser.add_argument("--books-dir", type=Path, default=DEFAULT_BOOKS_DIR)
    parser.add_argument("--reading-script", type=Path, default=DEFAULT_READING_SCRIPT)
    parser.add_argument("--output", type=Path, default=Path("output/japanese_learning_time_data.json"))
    parser.add_argument("--html-output", type=Path, default=DEFAULT_HTML_OUTPUT)
    parser.add_argument("--no-html", action="store_true", help="Only write JSON without rendering the HTML trend chart.")
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="Render the HTML trend chart directly from an existing --output JSON file without re-reading source databases.",
    )
    parser.add_argument(
        "--publish-pages",
        action="store_true",
        help="Publish the generated trend HTML to the profile-specific GitHub Pages branch, preserving existing mining reports.",
    )
    parser.add_argument("--pages-remote", default="origin", help="Git remote used by --publish-pages. Default: %(default)s")
    parser.add_argument("--pages-branch-prefix", default="reports/", help="Prefix for the published branch. Default: %(default)s")
    parser.add_argument("--profile-name", default="", help="Profile name used for the published branch; defaults to the Anki DB parent directory name.")
    args = parser.parse_args()
    if args.publish_pages and args.no_html:
        raise SystemExit("--publish-pages requires the HTML trend chart (cannot combine with --no-html).")
    output = args.output.expanduser().resolve()
    html_output = args.html_output.expanduser().resolve()
    if args.render_only:
        payload = json.loads(output.read_text(encoding="utf-8"))
        html_output.parent.mkdir(parents=True, exist_ok=True)
        html_output.write_text(render_trend_html(payload), encoding="utf-8")
        result = {"renderedHtml": str(html_output), "start": payload["start"], "end": payload["end"], "dayCount": payload["dayCount"], "totalHours": payload["totalHours"]}
        if args.publish_pages:
            from scripts.visualize_lapis_sources import publish_reports_to_pages

            result["publishedBranch"] = publish_reports_to_pages(
                trend_report=html_output,
                db_path=args.db,
                remote=args.pages_remote,
                branch_prefix=args.pages_branch_prefix,
                profile_name=args.profile_name,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    days = date_range(args.start, args.end)
    extracted_at = datetime.now(TIME_ZONE)
    db = args.db.expanduser().resolve()
    print("Reading collection snapshot and restoring historical identities", file=sys.stderr, flush=True)
    temp_dir, snapshot = make_db_snapshot(db)
    try:
        conn = sqlite3.connect(snapshot)
        register_unicase(conn)
        try:
            missing_ids = find_missing_card_ids(conn, args.start, args.end)
            historical = recover_historical_card_identities(args.backups_dir.expanduser().resolve(), missing_ids)
            card_days, card_summary = load_anki_days(conn, args.start, args.end, historical)
            # Preserve the movie cutoff and the full span of cross-boundary episodes.
            history_start = min(DEFAULT_START, args.start)
            history_end = max(args.end, extracted_at.date())
            mining_days, mining_summary = load_mining_records(
                conn, history_start, history_end, books_dir=args.books_dir.expanduser().resolve()
            )
            anime_days, anime_summary = allocate_anime_days(mining_summary["records"], args.start, args.end)
            latest_feedback_ms = conn.execute("select max(id) from revlog").fetchone()[0]
            start_ms, end_ms = day_bounds_ms(args.start, args.end)
            books_dir = args.books_dir.expanduser().resolve()
            audiobook_names = load_audiobook_names(books_dir)
            lapis_note_type_id = find_note_type_id(conn, "Lapis")
            lapis_misc_ord = find_field_ord(conn, lapis_note_type_id, "MiscInfo")
            lapis_audio_ord = find_field_ord(conn, lapis_note_type_id, "SentenceAudio")
            nid_to_category = {record.note_id: record.category for record in mining_summary["records"]}
            studied_mining_by_day_source: dict[date, Counter] = defaultdict(Counter)
            detailed_studied_counts: Counter = Counter()
            studied_mining_current = 0
            for card_id, first_id, raw_deck, nid in conn.execute(
                """
                with first_reviews as (
                  select cid, min(id) as first_id
                  from revlog
                  group by cid
                )
                select f.cid, f.first_id, d.name, c.nid
                from first_reviews f
                left join cards c on c.id = f.cid
                left join decks d on d.id = c.did
                """
            ):
                if not start_ms <= int(first_id) < end_ms:
                    continue
                card_id = int(card_id)
                identity = historical.get(card_id) if raw_deck is None else None
                if exclude_historical_card(identity):
                    continue
                label = resolved_deck_label(
                    card_id,
                    str(raw_deck) if raw_deck is not None else None,
                    historical,
                )
                if label != "词句挖掘卡":
                    continue
                reviewed_day = datetime.fromtimestamp(int(first_id) / 1000, TIME_ZONE).date()
                raw_category = "other"
                if raw_deck is not None and nid is not None:
                    studied_mining_current += 1
                    raw_category = nid_to_category.get(int(nid), "other")
                elif identity is not None:
                    fields = identity.fields.split("\x1f")
                    misc = fields[lapis_misc_ord] if len(fields) > lapis_misc_ord else ""
                    lines = strip_misc_html(misc)
                    raw_source = lines[0] if lines else ""
                    source = extract_source_label(lines)
                    raw_category = classify_source_category(
                        raw_source,
                        source,
                        identity.tags,
                        sentence_audio=fields[lapis_audio_ord] if len(fields) > lapis_audio_ord else "",
                        audiobook_names=audiobook_names,
                    )
                detailed_studied_counts[raw_category] += 1
                studied_mining_by_day_source[reviewed_day][_vocab_source_bucket(raw_category)] += 1

            unstudied_by_source: Counter = Counter()
            for nid, first_id in conn.execute(
                """
                select n.id, min(r.id) as first_id
                from notes n
                left join cards c on c.nid = n.id
                left join revlog r on r.cid = c.id
                where n.mid = ? and n.id >= ? and n.id < ?
                group by n.id
                """,
                (lapis_note_type_id, start_ms, end_ms),
            ):
                if first_id is None or int(first_id) >= end_ms:
                    raw_category = nid_to_category.get(int(nid), "other")
                    unstudied_by_source[_vocab_source_bucket(raw_category)] += 1
            unstudied_mining_current = sum(unstudied_by_source.values())
        finally:
            conn.close()
    finally:
        temp_dir.cleanup()
    reading_days, reading_summary = load_reading_days(
        args.books_dir.expanduser().resolve(), args.reading_script.expanduser().resolve(), args.start, args.end
    )
    daily = []
    daily_vocab = []
    detailed_added_counts: Counter = Counter()
    for day in days:
        anime = anime_days.get(day, [])
        first_cards = card_days.get(day, {}).get("first_cards", {})
        day_mining = mining_days.get(day, [])
        added_buckets: Counter = Counter()
        for record in day_mining:
            detailed_added_counts[record.category] += 1
            added_buckets[_vocab_source_bucket(record.category)] += 1
        studied_buckets = studied_mining_by_day_source.get(day, Counter())
        assert sum(studied_buckets.values()) == int(first_cards.get("词句挖掘卡", 0))
        daily.append({
            "d": day.isoformat(),
            "a": card_days.get(day, {}).get("seconds", 0.0),
            "j": math.fsum(row["seconds"] for row in anime if row["mode"] == "日语字幕"),
            "n": math.fsum(row["seconds"] for row in anime if row["mode"] == "无字幕"),
            "r": math.fsum(row["seconds"] for row in reading_days.get(day, []) if row["category"] == "novel"),
            "b": math.fsum(row["seconds"] for row in reading_days.get(day, []) if row["category"] == "audiobook"),
        })
        daily_vocab.append({
            "d": day.isoformat(),
            "addedAnime": int(added_buckets["anime"]),
            "addedNovel": int(added_buckets["novel"]),
            "addedOther": int(added_buckets["other"]),
            "kaishi": int(first_cards.get("Kaishi 1.5k", 0)),
            "studiedAnime": int(studied_buckets["anime"]),
            "studiedNovel": int(studied_buckets["novel"]),
            "studiedOther": int(studied_buckets["other"]),
        })
    summary = summarize_daily(daily)
    other_first_cards = card_summary["first_review_total"] - sum(
        row["kaishi"] + row["studiedAnime"] + row["studiedNovel"] + row["studiedOther"]
        for row in daily_vocab
    )
    vocabulary = summarize_vocabulary(
        daily_vocab,
        studied_mining_current=int(studied_mining_current),
        unstudied_mining_current=int(unstudied_mining_current),
        unstudied_by_source=dict(unstudied_by_source),
        detailed_added=dict(detailed_added_counts),
        detailed_studied=dict(detailed_studied_counts),
        other_japanese_first_cards=other_first_cards,
    )
    assert math.isclose(summary["totalsSeconds"]["a"], card_summary["seconds"])
    assert math.isclose(summary["totalsSeconds"]["r"] + summary["totalsSeconds"]["b"], reading_summary["seconds"])
    assert vocabulary["totals"]["allJapaneseFirstCards"] == card_summary["first_review_total"]
    for key in SERIES:
        assert math.isclose(summary["cumulativeHours"][-1][key], summary["totalsHours"][key])
    for key in VOCAB_SERIES:
        assert vocabulary["cumulativeCounts"][-1][key] == sum(row[key] for row in vocabulary["dailyCounts"])
    payload = {
        "start": args.start.isoformat(),
        "end": args.end.isoformat(),
        "dayCount": len(days),
        "timezone": str(TIME_ZONE),
        "extractedAt": extracted_at.isoformat(),
        "subtitleCutoff": anime_summary["subtitle_cutoff"].isoformat(),
        "series": {"a": "背单词", "j": "看番（日语字幕）", "n": "看番（无字幕）", "r": "读轻小说", "b": "听有声书"},
        "bookCategories": reading_summary["categories"],
        "audiobookTitles": reading_summary["audiobook_titles"],
        "sources": {"collection": str(db), "books": str(args.books_dir.expanduser().resolve())},
        "coverage": {
            "latestCollectionFeedback": datetime.fromtimestamp(latest_feedback_ms / 1000, TIME_ZONE).isoformat(),
            "firstCardFeedbackInRange": card_summary["first_time"].isoformat() if card_summary["first_time"] else None,
            "lastCardDayInRange": max(card_days).isoformat() if card_days else None,
            "lastAnimeDayInRange": max(anime_days).isoformat() if anime_days else None,
            "lastReadingDayInRange": max((day.isoformat() for day, rows in reading_days.items() if any(row["category"] == "novel" for row in rows)), default=None),
            "lastAudiobookDayInRange": max((day.isoformat() for day, rows in reading_days.items() if any(row["category"] == "audiobook" for row in rows)), default=None),
            "cardActiveDays": card_summary["active_days"],
            "readingActiveDays": reading_summary["categories"]["novel"]["active_days"],
            "audiobookActiveDays": reading_summary["categories"]["audiobook"]["active_days"],
            "incompleteBookMediaTitles": reading_summary["incomplete_media_titles"],
            "recoveredHistoricalCards": len(historical),
            "unresolvedHistoricalCards": len(missing_ids - historical.keys()),
            "excludedHistoricalReviews": card_summary["excluded_review_count"],
            "excludedHistoricalSeconds": card_summary["excluded_seconds"],
        },
        "method": {
            "cards": "反馈计时，沿用日记牌组范围与历史英文课程排除规则",
            "anime": "普通 TV/OVA 24 分钟/集；高木剧场版按字幕进度估算；按完整来源进度分配后截取日期",
            "reading": "Hoshi Reader readingTime；charactersRead > 0 且单条时间至少 60 秒",
            "audiobook": "有效 Sasayaki 音频绑定及文字对齐的卷册，其 readingTime 从轻小说移入听有声书；只计一次；书籍级归类，不能拆分纯听与听读，未使用播放位置估算时长",
            "dailyZeros": "无相应可量化记录计为已记录投入 0，不代表没有实际学习",
            "weeks": "从开始日每七天一组；末组按实际天数计算；最近四周为截至结束日的 28 个自然日",
            "vocabularyAdded": "按现存词句挖掘卡（Lapis）笔记创建日期（notes.id）去重统计；已删除的旧挖词笔记无法自动恢复；Kaishi 1.5k 为预制词库，不计入手动新增",
            "vocabularyStudied": "按词汇类卡片（Kaishi 1.5k + 词句挖掘卡，含备份恢复身份的历史挖词卡）首次进入复习的日期统计；不含蓝宝书语法/例文、jlab 及数字与计数等非词汇卡片",
        },
        "vocabulary": vocabulary,
        **summary,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if not args.no_html:
        html_output.parent.mkdir(parents=True, exist_ok=True)
        html_output.write_text(render_trend_html(payload), encoding="utf-8")
    summary_output = {key: payload[key] for key in ("start", "end", "dayCount", "totalHours", "totalsHours", "meanMinutesPerDay", "recent28Days", "peakWeek", "coverage")}
    summary_output["vocabulary"] = {
        key: payload["vocabulary"][key]
        for key in ("totals", "activeDays", "meanAddedPerDay", "meanStudiedPerDay", "recent28Days")
    }
    if args.publish_pages:
        from scripts.visualize_lapis_sources import publish_reports_to_pages

        summary_output["publishedBranch"] = publish_reports_to_pages(
            trend_report=html_output,
            db_path=args.db,
            remote=args.pages_remote,
            branch_prefix=args.pages_branch_prefix,
            profile_name=args.profile_name,
        )
    print(json.dumps(summary_output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
