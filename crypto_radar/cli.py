from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from . import __version__
from .exchange import DEFAULT_LIMITS, ExchangeError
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
    p.add_argument("--limit", type=_positive_int, default=None,
                   help="兼容旧版的统一覆盖：所有周期都取N根已收盘K线；不设则逐周期使用默认4H150/1H200/15M250/5M300")
    p.add_argument("--limit-4h", type=_positive_int, default=DEFAULT_LIMITS["4h"], help="4H最多取多少根已收盘K线（默认150）")
    p.add_argument("--limit-1h", type=_positive_int, default=DEFAULT_LIMITS["1h"], help="1H最多取多少根已收盘K线（默认200）")
    p.add_argument("--limit-15m", type=_positive_int, default=DEFAULT_LIMITS["15m"], help="15M最多取多少根已收盘K线（默认250）")
    p.add_argument("--limit-5m", type=_positive_int, default=DEFAULT_LIMITS["5m"], help="5M最多取多少根已收盘K线（默认300）")
    p.add_argument("--workers", type=_positive_int, default=6, help="并发请求线程数（默认6）")
    p.add_argument("--max-symbols", type=_positive_int, default=None, help="按24h成交额从高到低只扫描前N个（调试用）")
    p.add_argument("--risk-mode", choices=["atr", "percent", "absolute"], default="atr",
                   help="止损基准：atr=5mATR14（默认）；percent=入场价×0.53%%；absolute=12个报价单位。随后都会按EasiCoin该币杠杆换算并限制到保证金止损区间")
    p.add_argument("--leverage", type=_positive_float, default=None,
                   help="仅用于手动覆盖；默认不设，逐币使用EasiCoin官网的单仓最大杠杆 spPosMaxLeverageE2/100")
    p.add_argument("--min-loss-pct", type=_positive_float, default=120.0,
                   help="单笔保证金止损下限百分比（默认120，即120%%）；价格下限 = 该值 ÷ 该币EasiCoin杠杆")
    p.add_argument("--max-loss-pct", type=_positive_float, default=200.0,
                   help="单笔保证金止损上限百分比（默认200，即200%%）；价格上限 = 该值 ÷ 该币EasiCoin杠杆")
    p.add_argument("--account-equity-usdt", type=_positive_float, default=10_000.0, help="账户本金/USDT（默认10,000）")
    p.add_argument("--margin-per-trade-usdt", type=_positive_float, default=100.0,
                   help="单次开仓的保证金/USDT（默认100；名义仓位=100×该币EasiCoin杠杆）")
    p.add_argument("--output-dir", default="reports", help="报告输出目录（默认./reports）")
    p.add_argument("--notify", choices=["none", "telegram"], default="none", help="可选通知渠道；telegram需设置环境变量")
    p.add_argument("--alert-min-score", type=int, default=60, help="watch/notify模式下达到该分数才推送（默认60）")
    p.add_argument("--notify-symbols", default="", help="除全市场最优外，额外固定推送这些币各自的模型最优单（逗号分隔，如 ETHUSDT,BTCUSDT）；不受 alert-min-score 限制")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crypto-radar",
        description="多周期加密货币全市场扫描器：EasiCoin逐币杠杆、保证金止损区间、≥1:1.5盈亏比、七项技术权重、固定保证金仓位管理。仅研究，不下单。",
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
    limits = args.limit if args.limit is not None else {
        "4h": args.limit_4h, "1h": args.limit_1h, "15m": args.limit_15m, "5m": args.limit_5m,
    }
    if args.min_loss_pct > args.max_loss_pct:
        print("扫描失败：--min-loss-pct 不能大于 --max-loss-pct。", file=sys.stderr)
        return 1
    if args.margin_per_trade_usdt > args.account_equity_usdt:
        print("扫描失败：单次保证金不能大于账户本金。", file=sys.stderr)
        return 1
    try:
        result = run_scan(
            exchange=args.exchange,
            symbols=symbols,
            min_volume=args.min_volume,
            limit=limits,
            workers=args.workers,
            max_symbols=args.max_symbols,
            risk_mode=args.risk_mode,
            leverage=args.leverage,
            min_loss_pct=args.min_loss_pct,
            max_loss_pct=args.max_loss_pct,
            account_equity_usdt=args.account_equity_usdt,
            margin_per_trade_usdt=args.margin_per_trade_usdt,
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
