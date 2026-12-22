"""Frozen task process entry point and explicit offline packaging probe."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) == 3 and sys.argv[1] == "--package-probe":
        from package_probe import main

        raise SystemExit(main(sys.argv[2]))
    from freefall.windows_worker import main

    raise SystemExit(main())
