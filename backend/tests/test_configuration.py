import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest
from alembic.config import Config

BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("directory", ["root", "backend"])
@pytest.mark.parametrize("environment_override", [False, True])
def test_settings_in_fresh_process(
    tmp_path: Path, directory: str, environment_override: bool
) -> None:
    root = tmp_path / "project with spaces"
    backend = root / "backend"
    core = backend / "app/core"
    core.mkdir(parents=True)
    (backend / "app/__init__.py").touch()
    (core / "__init__.py").touch()
    shutil.copy2(BACKEND / "app/core/config.py", core / "config.py")
    canonical_url = "postgresql+psycopg://user:password@localhost/canonical"
    override_url = "postgresql+psycopg://user:password@localhost/override"
    (root / ".env").write_text(
        f"DATABASE_URL={canonical_url}\nAPP_NAME=Sentinel café\n", encoding="utf-8"
    )
    (backend / ".env").write_text("DATABASE_URL=wrong-directory\n", encoding="utf-8")
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"DATABASE_URL", "APP_NAME", "ENVIRONMENT"}
    }
    if environment_override:
        environment["DATABASE_URL"] = override_url
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
from app.core.config import DOTENV_PATH, settings
print(json.dumps([str(DOTENV_PATH), settings.database_url, settings.app_name]))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(backend)],
        cwd=root if directory == "root" else backend,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(result.stdout) == [
        str(root / ".env"),
        override_url if environment_override else canonical_url,
        "Sentinel café",
    ]


def test_windows_drive_and_spaces_in_alembic_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config()
    config.set_main_option("path_separator", "os")
    path = r"C:\Users\Example User\Sentinel\backend"
    config.set_main_option("prepend_sys_path", path)
    # Exercise Windows separator semantics even on the Linux CI runners.
    monkeypatch.setattr(os, "pathsep", ";")
    assert config.get_prepend_sys_paths_list() == [path]


def test_alembic_imports_without_editable_install(tmp_path: Path) -> None:
    backend = tmp_path / "project with spaces/backend"
    backend.mkdir(parents=True)
    shutil.copy2(BACKEND / "alembic.ini", backend / "alembic.ini")
    shutil.copytree(BACKEND / "app", backend / "app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        BACKEND / "migrations", backend / "migrations", ignore=shutil.ignore_patterns("__pycache__")
    )
    # -S prevents site initialization and editable-install .pth hooks. Add only
    # dependency directories; Alembic must provide the application's import path.
    code = """
import importlib.util, sys
sys.path.extend(sys.argv[2:])
assert importlib.util.find_spec("app") is None
from alembic import command
from alembic.config import Config
config = Config(sys.argv[1])
command.upgrade(config, "head", sql=True)
from app.db.base import Base
from pathlib import Path
assert Path(sys.modules["app"].__file__).resolve().parent == Path(sys.argv[1]).parent / "app"
"""
    result = subprocess.run(
        [
            sys.executable,
            "-S",
            "-c",
            code,
            str(backend / "alembic.ini"),
            sysconfig.get_path("purelib"),
            sysconfig.get_path("platlib"),
        ],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=True,
    )
    assert "0001_baseline" in result.stdout
