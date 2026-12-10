#!/usr/bin/env python3
"""Export daily, weekly and cumulative study time using the diary's definitions."""

from __future__ import annotations

import argparse
import html
import json
import math
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.generate_anniversary_diary import (
    DEFAULT_ANKI_DB,
    DEFAULT_BACKUPS_DIR,
    DEFAULT_BOOKS_DIR,
    DEFAULT_READING_SCRIPT,
    DEFAULT_START,
    TIME_ZONE,
    allocate_anime_days,
    date_range,
    find_missing_card_ids,
    load_anki_days,
    load_mining_records,
    load_reading_days,
    make_db_snapshot,
    recover_historical_card_identities,
    register_unicase,
)

SERIES = ("a", "j", "n", "r", "b")
DEFAULT_HTML_OUTPUT = Path("output/japanese_learning_all_time_trend.html")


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
            _, mining_summary = load_mining_records(
                conn, history_start, history_end, books_dir=args.books_dir.expanduser().resolve()
            )
            anime_days, anime_summary = allocate_anime_days(mining_summary["records"], args.start, args.end)
            latest_feedback_ms = conn.execute("select max(id) from revlog").fetchone()[0]
        finally:
            conn.close()
    finally:
        temp_dir.cleanup()
    reading_days, reading_summary = load_reading_days(
        args.books_dir.expanduser().resolve(), args.reading_script.expanduser().resolve(), args.start, args.end
    )
    daily = []
    for day in days:
        anime = anime_days.get(day, [])
        daily.append({
            "d": day.isoformat(),
            "a": card_days.get(day, {}).get("seconds", 0.0),
            "j": math.fsum(row["seconds"] for row in anime if row["mode"] == "日语字幕"),
            "n": math.fsum(row["seconds"] for row in anime if row["mode"] == "无字幕"),
            "r": math.fsum(row["seconds"] for row in reading_days.get(day, []) if row["category"] == "novel"),
            "b": math.fsum(row["seconds"] for row in reading_days.get(day, []) if row["category"] == "audiobook"),
        })
    summary = summarize_daily(daily)
    assert math.isclose(summary["totalsSeconds"]["a"], card_summary["seconds"])
    assert math.isclose(summary["totalsSeconds"]["r"] + summary["totalsSeconds"]["b"], reading_summary["seconds"])
    for key in SERIES:
        assert math.isclose(summary["cumulativeHours"][-1][key], summary["totalsHours"][key])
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
        },
        **summary,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if not args.no_html:
        html_output.parent.mkdir(parents=True, exist_ok=True)
        html_output.write_text(render_trend_html(payload), encoding="utf-8")
    summary_output = {key: payload[key] for key in ("start", "end", "dayCount", "totalHours", "totalsHours", "meanMinutesPerDay", "recent28Days", "peakWeek", "coverage")}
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
