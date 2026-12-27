import sys

try:
    from netmedic.cli import main
    code = main()
except KeyboardInterrupt:                                # stopped while it was still starting
    code = 130
sys.exit(code)
