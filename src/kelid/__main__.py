import sys

if "--version" in sys.argv[1:]:                 # used by the updater's smoke test; answers before Qt is imported
    import kelid
    print(kelid.__version__)
    raise SystemExit(0)

from kelid.app import main

raise SystemExit(main())
