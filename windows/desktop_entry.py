"""Frozen GUI entry point; keep the worker as a separate console executable."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from freefall.windows_app import main

    raise SystemExit(main())
