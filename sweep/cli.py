#!/usr/bin/env python3
"""Sweep CLI — non-GUI access to the same engine (handy for scripting/testing).

Examples:
  python3 -m sweep.cli list [--source rpm|flatpak] [--search TEXT]
  python3 -m sweep.cli leftovers NAME [--deep] [--loose]
  python3 -m sweep.cli uninstall NAME [--yes]
  python3 -m sweep.cli junk-scan
  python3 -m sweep.cli junk-clean ID[,ID2] [--yes]
  python3 -m sweep.cli startup
  python3 -m sweep.cli history [--clear]
"""

from __future__ import annotations

import argparse
import sys

from . import apps, history, junk, leftovers, startup


def cmd_list(args: argparse.Namespace) -> int:
    records = apps.list_apps()
    if args.source:
        records = [r for r in records if r.source == args.source]
    if args.search:
        q = args.search.lower()
        records = [r for r in records
                   if q in r.name.lower() or q in r.ref.lower()]
    for rec in records:
        size = junk.human_bytes(rec.size) if rec.size else "-"
        print(f"[{rec.source:7}] {rec.name} {rec.version}  {size}")
    print(f"\n{len(records)} program(s)")
    return 0


def cmd_leftovers(args: argparse.Namespace) -> int:
    rec = apps.find_app(apps.list_apps(), args.name)
    if rec:
        tokens = leftovers.tokens_for(rec.name, rec.ref if rec.source == "flatpak" else "")
    else:
        tokens = leftovers.tokens_for(args.name)
    roots = leftovers.USER_ROOTS + leftovers.SYSTEM_ROOTS
    result = leftovers.scan_by_name(tokens, roots, deep=args.deep,
                                    min_score=1 if args.loose else 2)
    for item in result.items:
        kind = "system" if item.is_system else "user"
        print(f"{junk.human_bytes(item.size):>10}  [{kind}:{item.score}] {item.path}")
    print(f"\n{len(result.items)} leftover(s), {junk.human_bytes(result.total_size)}"
          + (" (scan truncated)" if result.truncated else ""))
    for err in result.errors:
        print(f"note: {err}", file=sys.stderr)
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    records = apps.list_apps()
    rec = apps.find_app(records, args.name)
    if rec is None:
        # try fuzzy match on name
        matches = [r for r in records if args.name.lower() in r.name.lower()]
        if len(matches) == 1:
            rec = matches[0]
        elif not matches:
            print(f"No installed program matches '{args.name}'.", file=sys.stderr)
            return 1
        else:
            print("Multiple matches:", file=sys.stderr)
            for m in matches:
                print(f"  {m.source}: {m.ref} ({m.name})", file=sys.stderr)
            return 1
    if not args.yes:
        answer = input(f"Uninstall {rec.source} '{rec.name}' ({rec.ref})? [y/N] ")
        if answer.strip().lower() != "y":
            return 1
    ok, _ = apps.uninstall_app(rec)
    if ok:
        history.add("uninstall", rec.ref, f"{rec.source} {rec.name} {rec.version}")
        tokens = leftovers.tokens_for(rec.name,
                                      rec.ref if rec.source == "flatpak" else "")
        result = leftovers.scan_by_name(tokens,
                                        leftovers.USER_ROOTS + leftovers.SYSTEM_ROOTS)
        if result.items:
            print(f"\nLeftovers found ({junk.human_bytes(result.total_size)}):")
            for item in result.items:
                print(f"  {item.path}")
            answer = input("Delete leftovers? [y/N] ")
            if answer.strip().lower() == "y":
                deleted, freed, errors = leftovers.delete_paths(
                    [i.path for i in result.items])
                history.add("leftovers", rec.ref,
                            f"{deleted} removed for {rec.name}", freed)
                print(f"Deleted {deleted}, freed {junk.human_bytes(freed)}")
    return 0 if ok else 1


def cmd_junk_scan(_args: argparse.Namespace) -> int:
    total = 0
    for cat in junk.CATEGORIES:
        size, count = cat.scan_safe()
        total += size
        admin = " [admin]" if cat.admin else ""
        print(f"{cat.id:12} {junk.human_bytes(size):>10}  {count:>7} files{admin}  {cat.label}")
    print(f"\nTotal reclaimable: {junk.human_bytes(total)}")
    return 0


def cmd_junk_clean(args: argparse.Namespace) -> int:
    ids = [i.strip() for i in args.ids.split(",") if i.strip()]
    cats = [c for c in junk.CATEGORIES if c.id in ids]
    if not cats:
        print(f"Unknown category ids: {args.ids}", file=sys.stderr)
        return 1
    if not args.yes:
        answer = input(f"Clean {len(cats)} category(ies)? [y/N] ")
        if answer.strip().lower() != "y":
            return 1
    freed_total = 0
    for cat in cats:
        freed = cat.clean(print)
        freed_total += freed
        history.add("junk", cat.id, cat.label, freed)
        print(f"== {cat.id}: freed {junk.human_bytes(freed)}")
    print(f"\nTotal freed: {junk.human_bytes(freed_total)}")
    return 0


def cmd_startup(_args: argparse.Namespace) -> int:
    for item in startup.list_items():
        state = "enabled " if item.enabled else "disabled"
        print(f"[{item.kind:11}] {state}  {item.name}"
              + (f"  -> {item.exec_cmd[:70]}" if item.exec_cmd else ""))
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    if args.clear:
        history.clear()
        print("History cleared.")
        return 0
    entries = history.load()
    if not entries:
        print("No history yet.")
        return 0
    for e in entries:
        freed = junk.human_bytes(e.bytes_freed) if e.bytes_freed else ""
        print(f"{e.when}  [{e.kind}] {e.target}  {e.detail} {freed}".rstrip())
    print(f"\nTotal freed recorded: {junk.human_bytes(history.total_freed())}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sweep", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("list", help="list installed programs")
    sp.add_argument("--source", choices=["rpm", "flatpak"])
    sp.add_argument("--search")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("leftovers", help="scan leftover files of a program")
    sp.add_argument("name")
    sp.add_argument("--deep", action="store_true")
    sp.add_argument("--loose", action="store_true")
    sp.set_defaults(func=cmd_leftovers)

    sp = sub.add_parser("uninstall", help="uninstall a program (+ leftover scan)")
    sp.add_argument("name")
    sp.add_argument("--yes", action="store_true")
    sp.set_defaults(func=cmd_uninstall)

    sp = sub.add_parser("junk-scan", help="scan junk categories")
    sp.set_defaults(func=cmd_junk_scan)

    sp = sub.add_parser("junk-clean", help="clean junk categories")
    sp.add_argument("ids", help="comma-separated category ids")
    sp.add_argument("--yes", action="store_true")
    sp.set_defaults(func=cmd_junk_clean)

    sp = sub.add_parser("startup", help="list startup items")
    sp.set_defaults(func=cmd_startup)

    sp = sub.add_parser("history", help="show action history")
    sp.add_argument("--clear", action="store_true")
    sp.set_defaults(func=cmd_history)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())