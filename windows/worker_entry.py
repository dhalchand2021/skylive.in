"""Frozen task process entry point."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from freefall.windows_worker import main

    raise SystemExit(main())
