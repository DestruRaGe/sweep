#!/usr/bin/env python3
"""Sweep launcher — starts the GTK4 GUI. Usage: python3 sweep.py"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from sweep.ui import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())