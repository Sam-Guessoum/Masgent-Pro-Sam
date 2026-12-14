#!/usr/bin/env python3
"""Run VASP under custodian's error handlers, inside one Slurm allocation.

Scope is deliberately narrow. This project already has two mechanisms that
custodian also offers, and running both would have them fight:

  * wall-clock stop      run.slurm's USR1 trap writes STOPCAR itself, sized
                         from slurm.walltime_grace_s. custodian's
                         WalltimeHandler would write a second one.
  * cross-job continuation
                         q_infinite_vasp_resume submits a NEW Slurm job from the
                         CONTCAR. custodian's StoppedRunHandler and
                         UnconvergedErrorHandler instead restart in place, so
                         enabling them would produce two continuations.

So custodian is used for exactly what it is better at than either: recovering
from errors *within* the allocation. On this project's own history that means
the SCF pathologies -- the clean slab's density mixing running away to -9e4 eV,
and ALGO=Damped reaching +6.1e4 -- which NonConvergingErrorHandler and
PositiveEnergyErrorHandler both detect and act on automatically.

DriftErrorHandler is excluded for the same class of reason, and this one was
measured rather than reasoned about: it was enabled, and on both clean bcc(110)
slabs it fired twice and made things strictly worse.

    slab_110_0   drift 0.033 -> (PREC=High, ENAUG=1040) 0.117 -> (ENAUG=2080) 0.106
    slab_110_1   drift 0.020 -> (PREC=High, ENAUG=1040) 0.219 -> (ENAUG=2080) 0.225

It never got under its 0.02 threshold; it stopped only because the ENAUG ladder
ran out. The reason is that VASP's "total drift" is the net force summed over
ALL atoms, and a slab here has its bottom layers FROZEN -- the frozen layer
carries a reaction force, so the net force on the cell is non-zero as a matter
of physics, not numerics. LDIPOL on a one-sided slab adds a further real net
force along z, which is where slab_110_1's final drift actually sits (0.214 of
0.225). Raising PREC/ENAUG cannot fix a force that is supposed to be there;
DriftErrorHandler is written for fully-relaxed bulk cells where drift really is
grid noise. Cost of the episode was small but not zero: the slabs ended up at
PREC=High/ENAUG=2080 while the bulk reference is PREC=Accurate/default, an
energy shift of -0.19 meV/atom that moves gamma by 0.0008 J/m^2 out of 2.63.

The smearing handlers are excluded on purpose, not by oversight. This
workflow's _smearing()/_frozen_smearing() decide ISMEAR/SIGMA per stage and then
freeze the choice for a directory that has already produced an OSZICAR,
precisely so a retry cannot mix two conventions into one E_ads difference.
IncorrectSmearingHandler, LargeSigmaHandler and KspacingMetalHandler would
override that silently.
"""
from __future__ import annotations

import argparse
import sys

from custodian import Custodian
import custodian.vasp.handlers as vasp_handlers
from custodian.vasp.handlers import (
    AliasingErrorHandler, FrozenJobErrorHandler,
    MeshSymmetryErrorHandler, NonConvergingErrorHandler,
    PositiveEnergyErrorHandler, PotimErrorHandler, StdErrHandler,
    VaspErrorHandler,
)
from custodian.vasp.interpreter import VaspModder
from custodian.vasp.jobs import VaspJob


STDERR_FILE = "vasp.err"

# Tags custodian's handlers write when they escalate the electronic algorithm
# (ISEARCH only ever accompanies ALGO=All).
ALGO_TAGS = ("ALGO", "ISEARCH")


class KeepAlgoModder(VaspModder):
    """VaspModder that refuses to change ALGO/ISEARCH.

    VaspErrorHandler and NonConvergingErrorHandler both escalate ALGO
    (Normal -> All) through VaspModder.apply_actions. ALGO=All is a direct
    minimiser with no charge mixing, so it silently bypasses AMIX/BMIX and, when
    it follows a handler that also deletes CHGCAR, restarts from atomic charge.
    With --keep-algo every other correction still applies; the ALGO ones are
    dropped here.
    """

    def apply_actions(self, actions) -> None:
        kept = []
        for action in actions:
            if action.get("dict") == "INCAR":
                operations = {
                    op: ({k: v for k, v in tags.items() if k.upper() not in ALGO_TAGS}
                         if isinstance(tags, dict) else tags)
                    for op, tags in action["action"].items()}
                action = {**action, "action": {op: tags for op, tags in operations.items()
                                                if tags != {}}}
                if not action["action"]:
                    continue
            kept.append(action)
        super().apply_actions(kept)


def handlers(nionic: int, keep_algo: bool = False) -> list:
    if keep_algo:
        # The handlers import VaspModder by name, so replace it where they look it up.
        vasp_handlers.VaspModder = KeepAlgoModder
    return [
        VaspErrorHandler(),                       # the master handler
        # Its whole remedy for an SCF that hits NELM is the ALGO ladder
        # (-> All), so with --keep-algo there is nothing left for it to do.
        *([] if keep_algo else [NonConvergingErrorHandler(nionic_steps=nionic)]),
        PositiveEnergyErrorHandler(),
        FrozenJobErrorHandler(),
        MeshSymmetryErrorHandler(),
        AliasingErrorHandler(),
        PotimErrorHandler(),
        # StdErrHandler defaults to "std_err.txt" while VaspJob below is told to
        # write "vasp.err"; left mismatched it raises FileNotFoundError inside
        # custodian's monitor loop and kills the run four SCF steps in.
        StdErrHandler(output_filename=STDERR_FILE),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-errors", type=int, default=5)
    parser.add_argument("--nionic", type=int, default=5,
                        help="ionic steps NonConvergingErrorHandler looks back over")
    parser.add_argument("--keep-algo", action="store_true",
                        help="never let a handler change ALGO/ISEARCH; also drops "
                             "NonConvergingErrorHandler, whose only remedy is that change")
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="the VASP launch command, after --")
    args = parser.parse_args()

    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no VASP command given; pass it after --")

    # auto_npar off: NPAR/NCORE is already chosen by the workflow's parallel
    # sizing and must not be silently rewritten.
    job = VaspJob(command, auto_npar=False, output_file="vasp.out",
                  stderr_file=STDERR_FILE)
    result = Custodian(handlers(args.nionic, args.keep_algo), [job],
                       max_errors=args.max_errors).run()
    corrections = sum(len(r.get("corrections", [])) for r in result)
    if corrections:
        print(f"custodian applied {corrections} correction(s); see custodian.json",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
