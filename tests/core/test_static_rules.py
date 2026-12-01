"""Rules of CLAUDE.md that can be checked from the source: no shell=True, runner-path layering (§3.6), engine calls only through proc."""

import ast
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "mdjobs"
STDLIB = set(sys.stdlib_module_names)
ALLOWED_RUNNER = STDLIB | {"pydantic", "yaml", "mdjobs", "typing_extensions"}


def py_files(*parts):
    return sorted(p for part in parts for p in (SRC / part).rglob("*.py")) if parts else sorted(SRC.rglob("*.py"))


def imports(path: Path) -> set[str]:
    """Top-level module names imported at module level or inside functions, excluding `if TYPE_CHECKING` blocks."""
    tree = ast.parse(path.read_text())
    skip = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.If) and "TYPE_CHECKING" in ast.unparse(n.test):
            skip |= {id(x) for x in ast.walk(n)}
    out = set()
    for n in ast.walk(tree):
        if id(n) in skip:
            continue
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            out.add(n.module.split(".")[0])
    return out


def test_no_shell_true_anywhere():
    for p in py_files():
        for n in ast.walk(ast.parse(p.read_text())):
            if isinstance(n, ast.keyword) and n.arg == "shell" and isinstance(n.value, ast.Constant) and n.value.value:
                raise AssertionError(f"shell=True in {p}")
            if (
                isinstance(n, ast.Attribute)
                and n.attr in ("system", "popen")
                and isinstance(n.value, ast.Name)
                and n.value.id == "os"
            ):
                raise AssertionError(f"os.{n.attr} in {p}")


def test_runner_path_imports_only_stdlib_pydantic_yaml():
    """core/, engines/, non-analysis blocks and methods/*/stages.py|plugin.py|config.py run on compute nodes (CLAUDE.md §3.6)."""
    files = py_files("core", "engines", "blocks") + sorted((SRC / "methods").rglob("*.py")) + [SRC / "scaffold.py"]
    for p in files:
        rel = p.relative_to(SRC).as_posix()
        if "analysis" in rel or rel.endswith("analysis.py"):
            continue
        bad = imports(p) - ALLOWED_RUNNER
        if rel == "core/slurm/sbatch.py":
            bad -= {"jinja2"}  # batch scripts only (§3.6), imported inside the function that renders them
        assert not bad, (
            f"{rel} imports {sorted(bad)}; the runner path allows stdlib + pydantic + PyYAML only (typer lives in cli.py)"
        )


def test_jinja2_is_not_loaded_with_the_runner_path():
    tree = ast.parse((SRC / "core" / "slurm" / "sbatch.py").read_text())
    top = [a.name for n in tree.body if isinstance(n, ast.Import) for a in n.names]
    assert "jinja2" not in top


def test_typer_is_confined_to_cli_and_plugin_type_hints():
    for p in py_files():
        rel = p.relative_to(SRC).as_posix()
        if rel != "cli.py" and not rel.endswith("/analysis.py"):  # analysis subcommands are typer apps (CLAUDE.md §3.1)
            assert "typer" not in imports(p), f"{rel} imports typer at runtime"


def test_only_proc_starts_processes():
    for p in py_files():
        rel = p.relative_to(SRC).as_posix()
        if rel == "core/proc.py":
            continue
        imp = imports(p)
        text = p.read_text()
        assert "subprocess" not in imp, f"{rel} imports subprocess: external commands go through core/proc.py"
        assert "os.spawn" not in text and "os.exec" not in text, rel


def test_no_network_imports():
    banned = {"socket", "urllib", "http", "requests", "ftplib", "smtplib", "ssl", "xmlrpc"}
    for p in py_files():
        rel = p.relative_to(SRC).as_posix()
        if rel in (
            "core/machines.py",
            "core/state.py",
        ):  # socket.gethostname()/getfqdn() only (machine detection, stale-pid check)
            assert "create_connection" not in p.read_text() and ".connect(" not in p.read_text(), rel
            continue
        assert not (imports(p) & banned), (
            f"{rel} imports {sorted(imports(p) & banned)} (rule 8: no network at run time)"
        )


def test_every_package_has_an_init():
    for d in [SRC] + [p for p in SRC.rglob("*") if p.is_dir() and p.name != "__pycache__" and any(p.glob("*.py"))]:
        assert (d / "__init__.py").exists(), f"{d} lacks __init__.py"
