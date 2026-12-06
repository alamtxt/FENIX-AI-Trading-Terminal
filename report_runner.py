
import sys
from datetime import datetime, timezone, timedelta

from src.reporting import send_report

IST = timezone(timedelta(hours=5, minutes=30))


def main():
    period = sys.argv[1].lower() if len(sys.argv) > 1 else "daily"

    if period not in ("daily", "weekly", "monthly"):
        raise SystemExit("Use: daily, weekly or monthly")

    success = send_report(period, datetime.now(IST))

    if not success:
        raise SystemExit("Report delivery failed")

    print(f"{period.title()} report sent successfully")


if __name__ == "__main__":
    main()
