"""The `opes` method: GROMACS preparation and OPES-explore on helicity CVs with PLUMED (port of opes_pipeline/)."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from mdjobs.blocks.gromacs import mdp
from mdjobs.blocks.gromacs.stages import (
    HILLS_RECORD,
    PRODUCTION_DONE,
    PRODUCTION_TARGET,
    PRODUCTION_TARGET_NEW,
    VARIANT_FILE,
)
from mdjobs.blocks.gromacs.topology import (
    Gro,
    ca_residues,
    gro_complete,
    local_includes,
    ndx_atoms,
    ndx_groups,
    protein_atom_count,
    read_gro,
)
from mdjobs.blocks.plumed import general
from mdjobs.core import log
from mdjobs.core.errors import ConfigError
from mdjobs.core.identity import sha256_file
from mdjobs.core.jobdir import has_errors, load_resolved, make_context, stage_status
from mdjobs.core.plugin import Issue, MethodPlugin, OutputSpec, Progress, error, progress_from_status, warn
from mdjobs.core.proc import PHASE_ENV, PHASE_RUN

from .config import OpesMethodConfig, parse_range
from .stages import NO_ALPHARMSD, VARIANTS, build_stages, helix_ranges, rmsd_references, uses_alpharmsd

PREPARATION = ("em1", "em2", "heat", "density", "calpha", "equil")


def _protein_atoms(job, gro: Gro) -> int:
    n = job.system.protein_atoms
    if n == "auto":
        return protein_atom_count(gro, job.system.protein_end_resname)
    if not 1 <= n <= len(gro.atoms):
        raise ConfigError(f"system.protein_atoms {n} is outside 1-{len(gro.atoms)}")
    return n


def _lengths(job) -> mdp.Lengths:
    s, p = job.stages, job.prod
    return mdp.Lengths(
        temp=job.md.temp_k,
        em1_steps=s.em1_steps,
        em2_steps=s.em2_steps,
        heat_ps=s.heat_ps,
        dens_ps=s.dens_ps,
        ca_ps=s.ca_ps,
        equil_ns=s.equil_ns,
        unbiased_ns=s.unbiased_ns,
        prod_ns=p.ns,
        save_ps=p.save_ps,
    )


def seed_of(job) -> int:
    return job.replica * 100000 + 1 if job.prod.seed == "auto" else job.prod.seed


def _source_prod_mdp(job) -> str:
    """from_state with mdp_from: source: the source's production settings with this job's lengths. A legacy run folder has
    the templates in mdp/; an mdjobs job directory has the rendered file in inputs/ (only the length keys are replaced)."""
    source = job.start.from_dir
    lengths = _lengths(job)
    legacy = source / "mdp" / "prod.mdp"
    if legacy.is_file():
        return mdp.render("prod", legacy.read_text(), lengths)
    rendered = source / "inputs" / "prod.mdp"
    if not rendered.is_file():
        raise ConfigError(f"start.mdp_from: source needs {legacy} or {rendered}; or use start.mdp_from: package")
    text = rendered.read_text()
    dt = mdp.template_dt(text, str(rendered))
    values = {
        "nsteps": str(mdp.steps(lengths.prod_ns * 1000, dt)),
        "nstxout-compressed": str(mdp.steps(lengths.save_ps, dt)),
    }
    for key, value in values.items():
        text = re.sub(rf"(?m)^(\s*{key}\s*=\s*)[^\s;]+", rf"\g<1>{value}", text)
    temp = f"{lengths.temp:g}"

    def same_for_every_group(m: re.Match) -> str:
        values = m.group(2).rstrip()
        return m.group(1) + " ".join([temp] * len(values.split())) + m.group(2)[len(values) :]

    text = re.sub(r"(?m)^(\s*ref[-_]t\s*=\s*)([0-9. \t]+)", same_for_every_group, text)
    return re.sub(r"(?mi)^\s*ld[-_]seed\s*=.*\n", "", text)


def _start_files(job) -> list[str]:
    return [f"{job.start.prefix}.gro", f"{job.start.prefix}.cpt", VARIANT_FILE]


def _identity_inputs(job) -> dict[str, tuple[Path, str]]:
    """{name: (the source the job file names, the copy build puts in the job directory)}."""
    system = job.system
    out = {k: (p, f"inputs/{p.name}") for k, p in (("top", system.top), ("gro", system.gro), ("ndx", system.ndx))}
    if job.start.mode == "from_state":
        for ext in ("gro", "cpt"):
            name = f"{job.start.prefix}.{ext}"
            out[f"start_{ext}"] = (job.start.from_dir / name, f"inputs/start/{name}")
    for cv, path in rmsd_references(job).items():
        out[f"ref_{cv}"] = (path, f"inputs/{path.name}")
    return out


def _input_key(name: str) -> str:
    """The YAML key behind an entry of _identity_inputs."""
    if name.startswith("start_"):
        return "start.from_dir"
    if name.startswith("ref_"):
        return f"plumed.cvs.{name[4:]}.reference"
    return f"system.{name}"


def _counting_file(job, source: Path, copy: str) -> Path:
    """Inside `mdjobs run` the job's own copy counts, so a job does not depend on other folders once built (CLAUDE.md §3.2);
    validate and build read the source, so that a changed source refuses a rebuild."""
    own = job.workdir / copy
    path = own if os.environ.get(PHASE_ENV) == PHASE_RUN and own.is_file() else source
    if not path.is_file():
        raise ConfigError(f"identity file {path} does not exist; check the paths in the job file")
    return path


class OpesPlugin(MethodPlugin):
    name = "opes"
    engines = {"gromacs_plumed"}
    config_model = OpesMethodConfig
    version = "1.1"  # 1.1: barrier_kj default 100, the general plumed block

    # ------------------------------------------------------------------------------------------ validate
    def validate(self, job, machine) -> list[Issue]:
        issues: list[Issue] = []
        system = job.system
        files = (("system.top", system.top), ("system.gro", system.gro), ("system.ndx", system.ndx))
        for key, path in files:
            if not path.is_file():
                issues.append(error("file-missing", f"{path} does not exist", key))
        for name, (source, _) in _identity_inputs(job).items():
            if name.startswith("ref_") and not source.is_file():
                issues.append(error("file-missing", f"{source} does not exist", _input_key(name)))
            if source.resolve().is_relative_to(job.workdir.resolve()):
                issues.append(
                    error(
                        "input-in-workdir",
                        f"{source} lies inside the job directory",
                        _input_key(name),
                        "keep the job's inputs outside its workdir",
                    )
                )
        if len({p.name for _, p in files}) < len(files):
            issues.append(error("input-names", "top, gro and ndx need three different file names", "system"))
        references = set(rmsd_references(job).values())  # they are copied into inputs/ next to the other files
        taken = {p.name for _, p in files} | {f"{stage}.mdp" for stage in (*PREPARATION, "unbiased", "prod")}
        if len({p.name for p in references}) < len(references) or taken & {p.name for p in references}:
            issues.append(error("input-names", "the reference files need names of their own", "plumed.cvs"))
        if odd := sorted(p.name for p in references if re.search(r"[\s{}#]", p.name)):
            message = f"PLUMED cannot read a reference file name with spaces, braces or #: {', '.join(odd)}"
            issues.append(error("reference-name", message, "plumed.cvs"))
        if system.top.is_file() and (included := local_includes(system.top)):
            issues.append(
                error(
                    "top-not-self-contained",
                    f"{system.top.name} includes local files ({', '.join(included)}) that the job directory would miss",
                    "system.top",
                    "merge them into one .top (gmx grompp -pp writes one)",
                )
            )
        if system.ndx.is_file():
            try:
                missing = [g for g in ("System", "Solute") if g not in ndx_groups(system.ndx)]
            except ConfigError as e:
                missing = []
                issues.append(error("ndx", str(e), "system.ndx"))
            if missing:
                issues.append(error("ndx-groups", f"the index file has no group {', '.join(missing)}", "system.ndx"))
        if system.gro.is_file():
            issues += self._check_plumed(job) if job.plumed else self._check_residues(job)
        if job.start.mode == "from_state":
            issues += self._check_source(job)
        if job.prod.maxh == "machine" and machine.maxh is None:
            issues.append(
                warn(
                    "maxh-default",
                    "the machine entry has no maxh: the legacy budget of 23.3 h per job is used",
                    "prod.maxh",
                    "set maxh in machines.yaml or prod.maxh in the job",
                )
            )
        return issues

    def _check_residues(self, job) -> list[Issue]:
        try:
            gro = read_gro(job.system.gro)
            n_protein = _protein_atoms(job, gro)
        except ConfigError as e:
            return [error("structure", str(e), "system.gro")]
        issues: list[Issue] = []
        residues = ca_residues(gro.atoms, n_protein)
        names = {a.resnr: a.resname for a in gro.atoms[:n_protein]}
        o = job.opes
        ranges = [("opes.cv1", o.cv1.residues)] + ([("opes.cv2", o.cv2.residues)] if o.cv2 else [])
        ranges += [("opes.ee_residues", o.ee_residues)]
        ranges += [("opes.monitor_ranges", r) for r in o.monitor_ranges]
        ranges += [("opes.monitor_windows", o.monitor_windows)] if o.monitor_windows else []
        for key, text in ranges:
            first, last = parse_range(text)
            absent = [r for r in range(first, last + 1) if r not in residues]
            if absent:
                shown = ", ".join(map(str, absent[:5])) + (" ..." if len(absent) > 5 else "")
                issues.append(
                    error(
                        "residues-outside-protein",
                        f"{text}: no protein CA atom for residue(s) {shown} (protein = first {n_protein} atoms)",
                        key,
                    )
                )
            else:
                log.info(f"{key} {text}: first {first}{names[first]}, last {last}{names[last]}")
        cv_ranges = helix_ranges(job)
        low, high = min(r[0] for r in cv_ranges), max(r[1] for r in cv_ranges)
        if not has_errors(issues) and any(r not in residues for r in range(low, high + 1)):
            issues.append(
                warn(
                    "probe-range-gap",
                    f"the PLUMED variant probe spans residues {low}-{high}, and some of them have no protein CA atom: the probe "
                    "may reject every variant",
                    "opes",
                )
            )
        return issues

    def _check_plumed(self, job) -> list[Issue]:
        """Resolve every atom selection now, so that a wrong one never reaches the queue."""
        try:
            gro = read_gro(job.system.gro)
            n_protein = _protein_atoms(job, gro)
        except ConfigError as e:
            return [error("structure", str(e), "system.gro")]
        try:
            groups = ndx_atoms(job.system.ndx) if job.system.ndx.is_file() else {}
        except ConfigError as e:
            return [error("ndx", str(e), "system.ndx")]
        try:
            result = general.build(
                general.System(gro.atoms, n_protein, groups),
                job.plumed,
                temperature=float(job.md.temp_k),
                mode="production",
                gly="HA1",
                cvarg="helix.lessthan",
                restart=False,
                references={name: f"inputs/{path.name}" for name, path in rmsd_references(job).items()},
            )
        except ConfigError as e:
            return [error("cv-atoms", str(e), "plumed.cvs")]
        for line in result.resolved:
            log.info(f"plumed.cvs {line}")
        return []

    def _check_source(self, job) -> list[Issue]:
        source = job.start.from_dir
        if not source.is_dir():
            return [error("source-missing", f"{source} is not a directory", "start.from_dir")]
        if source.resolve() == job.workdir.resolve():
            return [error("source-is-workdir", "start.from_dir must not be the job's own workdir", "start.from_dir")]
        issues = []
        for name in _start_files(job):
            if not (source / name).is_file():
                issues.append(error("source-file", f"{source / name} does not exist", "start.from_dir"))
        gro = source / f"{job.start.prefix}.gro"
        if gro.is_file() and not gro_complete(gro):
            issues.append(error("source-gro", f"{gro} is incomplete or not a .gro file", "start.from_dir"))
        variant = source / VARIANT_FILE
        if variant.is_file():
            found = " ".join(variant.read_text().split())
            if found == NO_ALPHARMSD and uses_alpharmsd(job):
                issues.append(
                    error(
                        "source-variant",
                        f"{variant}: the source had no alpharmsd CV, so its PLUMED naming was never tested",
                        "start.from_dir",
                        "use start.mode: full, or a source that ran with an alpharmsd CV",
                    )
                )
            elif found not in (*VARIANTS, *(() if uses_alpharmsd(job) else (NO_ALPHARMSD,))):
                issues.append(
                    error("source-variant", f"{variant} is not '<HA1|HA2> <helix[.lessthan]>'", "start.from_dir")
                )
        if job.start.mdp_from == "source":
            try:
                _source_prod_mdp(job)
            except ConfigError as e:
                issues.append(error("source-mdp", str(e), "start.mdp_from"))
        return issues

    # ------------------------------------------------------------------------------------------ build
    def build(self, job, workdir: Path) -> None:
        inputs = workdir / "inputs"
        inputs.mkdir(parents=True, exist_ok=True)
        for path in (job.system.top, job.system.gro, job.system.ndx, *rmsd_references(job).values()):
            shutil.copyfile(path, inputs / path.name)
        lengths = _lengths(job)
        if job.start.mode == "full":
            stages = list(PREPARATION) + (["unbiased"] if job.stages.unbiased_ns > 0 else []) + ["prod"]
            mdp.render_all(mdp.templates_for(job.system.type), inputs, lengths, stages)
        else:
            if job.start.mdp_from == "source":
                (inputs / "prod.mdp").write_text(_source_prod_mdp(job))
            else:
                mdp.render_all(mdp.templates_for(job.system.type), inputs, lengths, ["prod"])
            (inputs / "start").mkdir(exist_ok=True)
            for name in _start_files(job):
                shutil.copyfile(job.start.from_dir / name, inputs / "start" / name)
        seed = seed_of(job)
        if seed != -1:
            prod = inputs / "prod.mdp"
            prod.write_text(mdp.with_seed(prod.read_text(), seed))

    # ------------------------------------------------------------------------------------------ stages, identity, outputs
    def stages(self, job):
        return build_stages(job)

    def identity(self, job) -> dict:
        """The sha256 of every input is a field (not an entry of `files`), because the file that counts differs between build
        (the source) and run (the job's copy)."""
        files = {name: _counting_file(job, *pair) for name, pair in _identity_inputs(job).items()}
        fields = {f"sha256_{name}": sha256_file(path) for name, path in files.items()}
        fields |= {
            "protein_atoms": _protein_atoms(job, read_gro(files["gro"])),
            "temp_k": job.md.temp_k,
            "start": job.start.mode if job.start.mode == "full" else f"from_state:{job.start.prefix}",
        }
        if job.plumed:
            # CVs and biases (they set the COLVAR columns and the ensemble), not how often things are written
            block = job.plumed.model_dump(
                mode="json",
                exclude={"print": True, "bias": {"opes": {"state_stride", "pace", "sigma_min"}, "metad": {"pace"}}},
            )
            for cv in block["cvs"]:
                cv.pop("reference", None)  # its content is hashed above
            fields["plumed"] = block
        else:
            o = job.opes
            fields |= {
                "cv1": o.cv1.residues,
                "cv2": o.cv2.residues if o.cv2 else "",
                "r0_nm": o.r0_nm,
                "barrier_kj": o.barrier_kj,
                "ee_residues": o.ee_residues,
                "monitor_ranges": o.monitor_ranges,
                "monitor_windows": o.monitor_windows or "",
            }
        if job.system.type != "solution":
            # added only for membrane, so existing solution runs keep their identity (a change of pressure coupling refuses a rerun)
            fields["system_type"] = job.system.type
        return {"fields": fields, "files": []}

    def outputs(self, job) -> OutputSpec:
        """The whitelist of run_opes_gmx.slurm, plus the files mdjobs adds (production length, state.json). The inputs and
        the intermediate .tpr files are never staged."""
        return OutputSpec(
            restart=[
                "*.gro",
                "*.cpt",
                "prod.tpr",
                PRODUCTION_DONE,
                PRODUCTION_TARGET,
                PRODUCTION_TARGET_NEW,
                "*.dat",
                "*.data",
                "COLVAR",
                "HILLS",
                HILLS_RECORD,
                "molinfo_helix.pdb",
                VARIANT_FILE,
                "state.json",
                "ptest/*",
            ],
            results=["*.edr", "*.xtc", "*.log", "prod.tpr.prev*", "prod.gro.prev*"],
            exclude=[f"{name}.tpr" for name in (*PREPARATION, "unbiased")]
            + ["inputs/*", "mdout.mdp", "ptest/*.tpr", "ptest/*.xtc"],
            inputs=["inputs/*", "job.resolved.yaml", "identity.json"],
        )

    def cli(self):
        from .analysis import app

        return app

    # ------------------------------------------------------------------------------------------ progress
    def progress(self, workdir) -> Progress:
        """Stage plus nanoseconds of biased production (from the times in COLVAR)."""
        workdir = Path(workdir)
        rj = load_resolved(workdir)
        ctx = make_context(rj)
        status = stage_status(workdir)
        result = progress_from_status(status)
        names = [name for name, _ in status]
        if result.stage and result.stage.startswith("plumed_") and result.index + 1 < len(names):
            if names[result.index + 1] == result.stage[len("plumed_") :]:  # plumed.dat is rewritten before each start
                result.stage, result.index = names[result.index + 1], result.index + 1
        production = rj.plugin.stages(rj.job)[-1]
        recorded = production.recorded_ps(ctx)
        total = max(rj.job.prod.ns, (recorded or 0) / 1000.0)
        if production.is_done(ctx):
            done = total if recorded is None else recorded / 1000.0  # what the tpr ran
        else:
            done = min(total, colvar_ns(workdir / "COLVAR"))
        result.done, result.total, result.unit = round(done, 6), round(total, 6), "ns"
        return result


def colvar_ns(path: Path) -> float:
    """Simulated time covered by a COLVAR (last minus first time, ps -> ns); 0 when there is none yet."""
    try:
        with open(path, "rb") as fh:
            first = None
            for raw in fh:
                if not raw.startswith(b"#") and raw.strip():
                    first = float(raw.split()[0])
                    break
            if first is None:
                return 0.0
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 4096))
            lines = [x for x in fh.read().splitlines() if x.strip() and not x.startswith(b"#")]
        return max(0.0, (float(lines[-1].split()[0]) - first) / 1000.0)
    except (OSError, ValueError, IndexError):
        return 0.0
