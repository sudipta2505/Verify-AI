"""Print recent user feedback, wrong answers first, to see where Verify AI goes wrong.

    cd backend && python ../scripts/feedback_report.py [--days 7] [--all]
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from sqlalchemy import select  # noqa: E402
from db import SessionLocal  # noqa: E402
from models import Feedback, SharedResult  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--days", type=float, default=7)
parser.add_argument("--all", action="store_true", help="also list thumbs-up answers")
args = parser.parse_args()
since = time.time() - args.days * 86400
with SessionLocal() as db:
    rows = list(db.scalars(select(Feedback).where(Feedback.created >= since).order_by(Feedback.created.desc())))
    up = sum(r.vote == "up" for r in rows)
    print(f"Last {args.days:g} days: {len(rows)} votes, {up} right, {len(rows) - up} wrong"
          + (f" ({up / len(rows):.0%} rated right)" if rows else ""))
    shares = list(db.scalars(select(SharedResult).where(SharedResult.created >= since)))
    print(f"Shared links created: {len(shares)}, opened {sum(s.views or 0 for s in shares)} times\n")
    for r in sorted(rows, key=lambda r: r.vote != "down"):
        if r.vote == "up" and not args.all:
            continue
        mark = "WRONG" if r.vote == "down" else "right"
        print(f"[{mark}] {time.strftime('%d %b %H:%M', time.localtime(r.created))}  answer: {r.answer}")
        print("   checked:", r.text[:300].replace("\n", " "))
        if r.comment:
            print("   user says:", r.comment)
        print()
