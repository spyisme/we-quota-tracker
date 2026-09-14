import os
import subprocess
import sys
from pathlib import Path

TARGETS = {
    "mywe":        {"name": "MyWE",        "script": "src/gui.py",     "console": False},
    "headlessgui": {"name": "HeadlessGUI", "script": "headlessgui.py", "console": False},
    "headless":    {"name": "Headless",    "script": "headless.py",    "console": True},
}


def build(target):
    cfg = TARGETS[target]
    print("========================================================")
    print(f"  Building {cfg['name']} Executable")
    print("========================================================")

    # Resolve paths relative to the project root (one level above scripts/)
    root_dir = Path(__file__).resolve().parent.parent
    main_file = root_dir / cfg["script"]
    dist_dir = root_dir / "dist"
    work_dir = root_dir / "build"
    spec_dir = root_dir / "build"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--name",
        cfg["name"],
        "--clean",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--exclude-module", "sqlite3",
        "--exclude-module", "unittest",
        "--exclude-module", "pydoc",
        "--exclude-module", "pdb",
        "--exclude-module", "xmlrpc",
        "--exclude-module", "multiprocessing",
        "--exclude-module", "asyncio",
        "--exclude-module", "test",
    ]
    if not cfg["console"]:
        cmd.append("--noconsole")
    cmd.append(str(main_file))

    # Run PyInstaller from the project root directory
    result = subprocess.run(cmd, cwd=root_dir)

    if result.returncode == 0:
        exe_path = dist_dir / f"{cfg['name']}.exe"
        print("\n========================================================")
        print("  Build completed successfully!")
        print(f"  Executable: {exe_path}")
        print("========================================================")
    else:
        print(
            "\n[ERROR] Build failed. Please inspect the PyInstaller errors above."
        )
        sys.exit(result.returncode)


if __name__ == "__main__":
    target = sys.argv[1].lower() if len(sys.argv) > 1 else "mywe"
    if target not in TARGETS:
        print(f"[ERROR] Unknown target '{target}'. Choose from: {', '.join(TARGETS)}")
        sys.exit(1)
    build(target)