"""The job directory (CLAUDE.md §6): build, load, validate and the helpers that need to read it back.

M0 writes: job.yaml (verbatim), job.resolved.yaml, identity.json, inputs/ (+ MANIFEST.sha256) and whatever the plugin renders.
submit.sbatch comes with M4. Nothing here starts an engine.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import identity as ident
from . import log, registry
from .config import LoadedJob
from .errors import ConfigError
from .machines import REPO_ROOT, Machine
from .plugin import Issue, error, warn
from .state import StateHandle, atomic_write_text, is_job_active

RESOLVED_FILE = "job.resolved.yaml"
JOB_FILE = "job.yaml"
REPLACED_DIR = ".replaced"


def git_hash(repo: Path = REPO_ROOT) -> str:
    """Commit of the mdjobs checkout, read from .git without starting a process. 'unknown' when not available."""
    try:
        head = (repo / ".git" / "HEAD").read_text().strip()
        if head.startswith("ref:"):
            ref = head.split(None, 1)[1]
            p = repo / ".git" / ref
            if p.is_file():
                return p.read_text().strip()[:12]
            for line in (repo / ".git" / "packed-refs").read_text().splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0][:12]
            return "unknown"
        return head[:12]
    except OSError:
        return "unknown"


# ------------------------------------------------------------------------------------------------ validate
def core_issues(loaded: LoadedJob) -> list[Issue]:
    job, plugin, machine, det = loaded.job, loaded.plugin, loaded.machine, loaded.detected
    issues: list[Issue] = []
    if job.machine and job.machine != det.name:
        issues.append(
            warn(
                "machine-mismatch",
                f"the job names machine '{job.machine}' but this host is '{det.name}' ({det.rule})",
                "machine",
                "jobs are submitted from the machine that runs them; submit will refuse",
            )
        )
    caps = machine.capabilities()
    for eng in sorted(plugin.engines):
        if eng not in caps:
            hint = "add it under `engines:` of this machine in machines.yaml"
            if eng == "gromacs_plumed" and "gromacs" in caps:
                hint = "set `engines.gromacs.plumed: true` if this GROMACS build has PLUMED"
            issues.append(
                error(
                    "engine-missing",
                    f"method '{plugin.name}' needs engine '{eng}', which machine '{det.name}' does not provide",
                    f"machines.yaml:{det.name}.engines",
                    hint,
                )
            )
    results_to = job.staging.results_to or machine.staging.results_to or "home"
    if results_to == "data" and not machine.paths.data:
        issues.append(
            error(
                "results-to-unavailable",
                f"staging.results_to is 'data' but machine '{det.name}' has no paths.data",
                "staging.results_to",
                "use results_to: home, an absolute path, or set paths.data in machines.yaml",
            )
        )
    elif results_to not in ("home", "data") and not results_to.startswith(("/", "$", "~")):
        issues.append(
            error(
                "results-to-invalid",
                f"staging.results_to '{results_to}' is not home, data or an absolute path",
                "staging.results_to",
            )
        )
    if job.staging.results_to is None and machine.staging.results_to is None and machine.paths.scratch:
        issues.append(
            warn(
                "staging-default",
                f"machine '{det.name}' has a scratch area; results_to defaults to 'home'",
                "staging.results_to",
                "set results_to explicitly (resubmissions must use the same one)",
            )
        )
    # adapters: static checks only
    from ..engines import get_adapter

    for eng in sorted(plugin.engines & caps):
        try:
            issues += get_adapter(eng, machine).available()
        except ConfigError as e:
            issues.append(error("engine-adapter", str(e)))
    # stage list
    try:
        stages = plugin.stages(job)
    except Exception as e:  # a plugin bug must be reported, not crash validate
        issues.append(error("stages-failed", f"{plugin.name}.stages() raised {type(e).__name__}: {e}"))
        stages = []
    seen: set[str] = set()
    for st in stages:
        if st.name in seen:
            issues.append(error("stage-duplicate", f"stage name '{st.name}' is used twice", "stages()"))
        seen.add(st.name)
        if st.reserved:
            issues.append(
                error(
                    "stage-reserved",
                    f"stage '{st.name}' is a {st.kind} stage; that type is reserved (interface only)",
                    "stages()",
                    "it needs a core implementation approved by the user first (CLAUDE.md §3.5)",
                )
            )
    issues += plugin.validate(job, machine)
    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)


# ------------------------------------------------------------------------------------------------ resolved job
def resolved_document(loaded: LoadedJob) -> dict[str, Any]:
    from .. import __version__

    return {
        "mdjobs": {"version": __version__, "git": git_hash()},
        "plugin": {"name": loaded.plugin.name, "version": loaded.plugin.version},
        "machine": {
            "name": loaded.detected.name,
            "rule": loaded.detected.rule,
            "entry": loaded.machine.model_dump(mode="json"),
        },
        "job": loaded.job.model_dump(mode="json", by_alias=True),
    }


@dataclass
class ResolvedJob:
    job: Any
    plugin: Any
    machine_name: str
    machine: Machine
    meta: dict[str, Any]
    workdir: Path


def load_resolved(workdir: str | Path) -> ResolvedJob:
    """Read job.resolved.yaml. The runner never re-detects the machine: it uses the one stored at build time."""
    workdir = Path(workdir).resolve()
    p = workdir / RESOLVED_FILE
    if not p.is_file():
        raise ConfigError(f"{p} not found: {workdir} is not a built job directory (run `mdjobs build JOB.yaml` first)")
    try:
        doc = yaml.safe_load(p.read_text())
        plugin = registry.get(doc["plugin"]["name"])
        machine = Machine.model_validate(doc["machine"]["entry"])
        job = registry.job_model(plugin.name).model_validate(doc["job"])
    except ConfigError:
        raise
    except Exception as e:
        raise ConfigError(
            f"{p} is not a valid resolved job ({type(e).__name__}: {e}); rebuild with `mdjobs build JOB.yaml --force`"
        ) from e
    return ResolvedJob(
        job=job, plugin=plugin, machine_name=doc["machine"]["name"], machine=machine, meta=doc, workdir=workdir
    )


def make_context(rj: ResolvedJob, *, smoke: bool = False, engines: dict | None = None):
    from .stages import StageContext

    rundir = rj.workdir / "dryrun" if smoke else rj.workdir
    rundir.mkdir(parents=True, exist_ok=True)
    return StageContext(
        job=rj.job,
        workdir=rundir,
        jobdir=rj.workdir,
        machine=rj.machine,
        engines=engines or {},
        state=StateHandle(rundir / "state.json"),
        smoke=smoke,
        budget_h=rj.machine.maxh,
    )


def stage_status(workdir: str | Path) -> list[tuple[str, bool]]:
    """[(stage name, done)] from the files on disk, with no engine involved."""
    rj = load_resolved(workdir)
    ctx = make_context(rj)
    return [(s.name, s.is_done(ctx)) for s in rj.plugin.stages(rj.job)]


# ------------------------------------------------------------------------------------------------ build
@dataclass
class BuildReport:
    workdir: Path
    written: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # hand-edited files that were not overwritten
    replaced: list[str] = field(default_factory=list)  # hand-edited files that --force replaced (copies in .replaced/)
    warnings: list[str] = field(default_factory=list)


def _rendered_files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def build_job(loaded: LoadedJob, *, force: bool = False) -> BuildReport:
    """Create or refresh the job directory (CLAUDE.md §2 rules 5-6, §6).

    - A non-empty directory built from a different identity (or not built by mdjobs) is refused unless force.
    - A directory whose state.json says queued/running is always refused (even with force).
    - Same identity: core files are rewritten; rendered inputs are refreshed unless the user edited them (sha256 differs from
      the manifest) -- those are kept with a warning, or replaced with a copy under .replaced/ when force.
    - Run outputs (logs, done markers, results) are never touched.
    """
    workdir = loaded.job.workdir
    plugin, job = loaded.plugin, loaded.job
    report = BuildReport(workdir)
    new_ident = ident.compute_identity(plugin, job)
    if workdir.exists() and any(workdir.iterdir()):
        active, why = is_job_active(workdir / "state.json")
        if active:
            raise ConfigError(
                f"{workdir}: {why}; not touching the directory of a queued or running job (check `squeue`). "
                "Wait for it to end, or use another workdir."
            )
        old = ident.read_identity(workdir)
        if old is None and not force:
            raise ConfigError(
                f"{workdir} is not empty and was not built by mdjobs (no identity.json); refusing to write into it. "
                "Use an empty directory, or --force to build anyway (existing files are not deleted)."
            )
        if old is not None:
            diffs = ident.diff_identity(old, new_ident)
            if diffs and not force:
                raise ConfigError(ident.refusal_message(diffs, str(workdir)))
            if diffs:
                report.warnings.append("identity changed; --force given:\n    " + "\n    ".join(diffs))
    workdir.mkdir(parents=True, exist_ok=True)
    manifest_old = ident.read_manifest(workdir)

    with tempfile.TemporaryDirectory(prefix=".build-", dir=workdir) as tmp_s:
        tmp = Path(tmp_s)
        plugin.build(job, tmp)
        manifest_new = dict(manifest_old)
        for rel in _rendered_files(tmp):
            src, dst = tmp / rel, workdir / rel
            new_sha = ident.sha256_file(src)
            if dst.exists():
                cur = ident.sha256_file(dst)
                if cur == new_sha:
                    manifest_new[rel] = new_sha
                    continue
                if cur == manifest_old.get(rel):  # untouched since build: refresh it
                    pass
                elif force:  # hand-edited: keep a copy, then replace
                    back = workdir / REPLACED_DIR / f"{rel}.{cur[:8]}"
                    back.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst, back)
                    report.replaced.append(rel)
                    log.warn(f"hand-edited {rel} replaced (copy in {REPLACED_DIR}/)")
                else:
                    report.kept.append(rel)
                    log.warn(
                        f"hand-edited: {rel} differs from the freshly rendered file; kept (use --force to replace)"
                    )
                    continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            manifest_new[rel] = new_sha
            report.written.append(rel)
    ident.write_manifest(workdir, manifest_new)
    atomic_write_text(workdir / JOB_FILE, loaded.yaml_text)
    atomic_write_text(workdir / RESOLVED_FILE, yaml.safe_dump(resolved_document(loaded), sort_keys=False))
    ident.write_identity(workdir, new_ident)
    report.written += [JOB_FILE, RESOLVED_FILE, ident.IDENTITY_FILE, ident.MANIFEST_FILE]
    return report
