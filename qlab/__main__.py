try:
    from qlab.cli import main
except ModuleNotFoundError as exc:  # fresh machine or cloud image without the dependencies
    if exc.name in ("numpy", "pandas", "yaml"):
        raise SystemExit(f"qlab: missing dependency '{exc.name}'. Run once: bash scripts/setup.sh "
                         r"(Windows: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1), "
                         "then use: sh scripts/qlab <command>")
    raise

raise SystemExit(main())
