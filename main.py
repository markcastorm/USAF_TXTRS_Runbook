"""Entry point for the USAF_TXTRS pipeline."""

import sys
import orchestrator

if __name__ == '__main__':
    if '--backfill' in sys.argv:
        sys.exit(orchestrator.run_backfill())
    else:
        sys.exit(orchestrator.main())
