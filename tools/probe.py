"""Compatibility command for the recorded read-only DL04 readiness probe."""
from .dl04_session import main


if __name__ == '__main__':
    raise SystemExit(main())
