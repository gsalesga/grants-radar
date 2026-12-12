"""Allow running the CLI with: python3 -m grants_radar"""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
