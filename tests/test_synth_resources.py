from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

PROJECT_DIR = Path(__file__).resolve().parents[1]
RESOURCE_DIR = PROJECT_DIR / "regal" / "synth"


def check_resource_paths(commands):
    read_prefix = "read_verilog -lib "
    gal_path, tri_path = [
        command[len(read_prefix):] for command in commands
        if command.startswith(read_prefix)
    ]
    assert [command for command in commands if command.startswith("extract -map ")] == [
        "extract -map " + tri_path
    ]
    map_prefix = "techmap -map "
    map_path, = [
        command[len(map_prefix):] for command in commands
        if command.startswith(map_prefix)
    ]

    paths = [Path(gal_path), Path(tri_path), Path(map_path)]
    for path, filename in zip(paths, ("gal.v", "gal_tri.v", "gal_map.v")):
        assert path.is_file()
        assert path.read_bytes() == (RESOURCE_DIR / filename).read_bytes()
    return paths


def test_synth_resources_without_pkg_resources(tmp_path):
    archive = tmp_path / "regal.zip"
    with ZipFile(archive, "w") as package:
        for path in (PROJECT_DIR / "regal").rglob("*"):
            if path.suffix in (".py", ".v"):
                package.write(path, path.relative_to(PROJECT_DIR))

    subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-B", __file__, str(archive)],
        cwd=tmp_path,
        check=True,
    )


def test_suffixless_resources_are_cleaned_when_yosys_is_missing(tmp_path, monkeypatch):
    import pytest

    synth_module = import_module("regal.synth.synth")
    missing_yosys = FileNotFoundError("yosys")
    extracted_paths = []

    @contextmanager
    def resource_path(package, filename):
        assert package == "regal.synth"
        with TemporaryDirectory(dir=tmp_path) as directory:
            path = Path(directory) / "resource"
            path.write_bytes((RESOURCE_DIR / filename).read_bytes())
            yield path

    def run_yosys(args, *, stdout, stderr):
        extracted_paths.extend(check_resource_paths(args[8].split("; ")))
        assert all(not path.suffix for path in extracted_paths)
        raise missing_yosys

    monkeypatch.setattr(synth_module, "__file__", str(tmp_path / "archive.zip" / "synth.py"))
    monkeypatch.setattr(synth_module, "importlib_resources", SimpleNamespace(path=resource_path))
    with patch("subprocess.run", side_effect=run_yosys) as run:
        with pytest.raises(FileNotFoundError) as error:
            synth_module.synth("out.json", "top.v")
        run.assert_called_once()

    assert error.value is missing_yosys
    assert all(not path.exists() for path in extracted_paths)


def check_synth_from_zip(archive):
    sys.path.insert(0, archive)
    sys.modules["pkg_resources"] = None
    import regal

    for returncode, show in ((0, True), (1, False)):
        def run_yosys(args, *, stdout, stderr):
            assert args[:8] == ["yosys", "-f", "verilog", "-b", "json",
                               "-o", "out.json", "-p"]
            assert args[9:] == ["top.v", "extra.v"]
            assert stdout == stderr == subprocess.PIPE
            commands = args[8].split("; ")
            assert ("show -viewer xdot -format dot" in commands) is show

            extracted_paths.extend(check_resource_paths(commands))
            return subprocess.CompletedProcess(args, returncode, b"", b"")

        extracted_paths = []
        with patch("subprocess.run", side_effect=run_yosys) as run:
            assert regal.synth("out.json", "top.v", "extra.v", show=show) is (returncode == 0)
            run.assert_called_once()
        assert all(not path.exists() for path in extracted_paths)


if __name__ == "__main__":
    check_synth_from_zip(sys.argv[1])
