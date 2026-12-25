from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from . import __version__
from .exchange import ExchangeError
from .notify import send_telegram, telegram_configured
from .report import best_order_message
from .scanner import print_summary, run_scan, save_result


def _positive_int(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return value


def _nonnegative_float(text: str) -> float:
    value = float(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return value


def _positive_float(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return value


def _duration(text: str) -> float:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*", text.lower())
    if not m:
        raise argparse.ArgumentTypeError("use a duration such as 30s, 15m or 2h")
    value = float(m.group(1))
    unit = m.group(2) or "s"
    return value * {"s": 1, "m": 60, "h": 3600}[unit]


def _add_scan_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--symbols", help="逗号分隔的 USDT 永续合约，例如 BTCUSDT,ETHUSDT；不填则扫描全市场")
    p.add_argument("--exchange", choices=["auto", "binance", "okx"], default="auto",
                   help="行情源：auto=先Binance，遇地区限制/故障自动切OKX（默认）；也可强制binance或okx")
    p.add_argument("--min-volume", type=_nonnegative_float, default=5_000_000.0, help="评优池的24h USDT成交额下限（默认5,000,000；设为0可纳入低流动性币种）")
    p.add_argument("--limit", type=_positive_int, default=100, help="每个周期获取的已收盘K线根数（默认100；增大将增加API权重）")
    p.add_argument("--workers", type=_positive_int, default=6, help="并发请求线程数（默认6）")
    p.add_argument("--max-symbols", type=_positive_int, default=None, help="按24h成交额从高到低只扫描前N个（调试用）")
    p.add_argument("--risk-mode", choices=["atr", "percent", "absolute"], default="atr",
                   help="标准点定义：atr=1点=5mATR/12（默认，适配全市场）；percent=止损固定约0.53%%；absolute=裸12个报价单位（仅适合与ETH价格尺度相近的标的）")
    p.add_argument("--leverage", type=_positive_float, default=200.0,
                   help="使用杠杆倍数（默认200，即200倍）")
    p.add_argument("--max-loss-pct", type=_positive_float, default=200.0,
                   help="单笔最大保证金亏损百分比（默认200，即200%%）；对应价格止损上限 = 该值 ÷ 杠杆，200倍下为1.00%%")
    p.add_argument("--output-dir", default="reports", help="报告输出目录（默认./reports）")
    p.add_argument("--notify", choices=["none", "telegram"], default="none", help="可选通知渠道；telegram需设置环境变量")
    p.add_argument("--alert-min-score", type=int, default=60, help="watch/notify模式下达到该分数才推送（默认60）")
    p.add_argument("--notify-symbols", default="", help="除全市场最优外，额外固定推送这些币各自的模型最优单（逗号分隔，如 ETHUSDT,BTCUSDT）；不受 alert-min-score 限制")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crypto-radar",
        description="多周期加密货币全市场扫描器：单点入场、12/20/25标准点风控、规则化评分与最优观察单。仅研究，不下单。",
    )
    parser.add_argument("--version", action="version", version=f"crypto-radar {__version__}")
    sub = parser.add_subparsers(dest="command")

    scan = sub.add_parser("scan", help="扫描一次全市场并生成报告与最优观察单")
    _add_scan_options(scan)

    watch = sub.add_parser("watch", help="循环扫描并自动生成最新报告（可配Telegram）")
    _add_scan_options(watch)
    watch.add_argument("--interval", type=_duration, default=900.0, help="循环间隔，例如15m、1h（默认15m）")
    watch.add_argument("--iterations", type=int, default=0, help="运行次数；0=持续运行直到Ctrl+C")
    sub.add_parser("test-telegram", help="只发送一条Telegram私聊测试消息，跳过行情扫描")
    return parser


def _scan_once(args: argparse.Namespace) -> int:
    symbols = [x.strip().upper() for x in args.symbols.split(",") if x.strip()] if args.symbols else None
    try:
        result = run_scan(
            exchange=args.exchange,
            symbols=symbols,
            min_volume=args.min_volume,
            limit=args.limit,
            workers=args.workers,
            max_symbols=args.max_symbols,
            risk_mode=args.risk_mode,
            leverage=args.leverage,
            max_loss_pct=args.max_loss_pct,
        )
    except (ExchangeError, ValueError) as exc:
        print(f"扫描失败：{exc}", file=sys.stderr)
        return 1
    if result.best is None:
        print("扫描失败：没有可分析的合约。", file=sys.stderr)
        return 1
    outputs = save_result(result, args.output_dir)
    print_summary(result, outputs)
    if args.notify == "telegram":
        if not telegram_configured():
            print("提示：未设置 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID，本次不发送 Telegram。", file=sys.stderr)
        else:
            # 1) Global highest-scoring setup, optionally gated by score.
            dispatches: list[tuple[str, str]] = []
            if result.best.score_total >= args.alert_min_score:
                dispatches.append(("全市场最优", best_order_message(result.best, result.meta)))
            else:
                print(f"全市场最高分 {result.best.score_total} 低于 --alert-min-score {args.alert_min_score}，不推送全市场最优；固定币种专单不受此门槛限制。", file=sys.stderr)
            # 2) Dedicated follow-ups for fixed symbols such as ETHUSDT/BTCUSDT.
            by_symbol = {a.symbol: a for a in result.results}
            for raw_symbol in (args.notify_symbols or "").split(","):
                symbol = raw_symbol.strip().upper()
                if not symbol:
                    continue
                symbol_analysis = by_symbol.get(symbol)
                if symbol_analysis is None:
                    print(f"固定推送币种 {symbol} 不在本轮分析结果中，跳过。", file=sys.stderr)
                    continue
                dispatches.append((f"{symbol} 专单", best_order_message(symbol_analysis, result.meta, f"{symbol} 专单")))
            for label, message in dispatches:
                try:
                    sent = send_telegram(message)
                    print(f"Telegram 推送（{label}）：" + ("成功" if sent else "未发送"), file=sys.stderr)
                except Exception as exc:
                    print(f"Telegram 推送（{label}）失败（报告仍已保存）：{exc}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["scan"] + argv
    elif argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        argv = ["scan"] + argv
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "test-telegram":
        if not telegram_configured():
            print("未配置 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID。", file=sys.stderr)
            return 2
        try:
            send_telegram("Crypto Radar Alerts｜Telegram 私聊测试成功。本条无交易信号。")
        except Exception as exc:
            print(f"Telegram 测试消息发送失败：{exc}", file=sys.stderr)
            return 1
        print("Telegram 测试消息已发送，未读取行情。")
        return 0
    if args.command == "scan":
        return _scan_once(args)
    if args.command == "watch":
        count = 0
        try:
            while args.iterations <= 0 or count < args.iterations:
                count += 1
                print(f"\n===== crypto-radar watch · round {count} · {time.strftime('%Y-%m-%d %H:%M:%S')} =====", flush=True)
                _scan_once(args)
                if args.iterations > 0 and count >= args.iterations:
                    break
                time.sleep(args.interval)
        except KeyboardInterrupt:
            print("\n已停止 watch。", file=sys.stderr)
            return 130
        return 0
    parser.print_help()
    return 0
