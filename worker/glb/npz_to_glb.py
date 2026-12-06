"""Command-line wrapper around :mod:`worker.glb.smplh_glb`.

Usage::

    .venv/bin/python -m worker.glb.npz_to_glb \\
        --npz motion.npz --model model.npz --out motion.glb [--inplace] [--name motion]

Exit codes: ``0`` success, ``1`` export failure, ``2`` bad usage (argparse).
Success prints one JSON line with the export stats; failures print
``<code>: <message>`` on stderr and leave no partial file behind.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from .smplh_glb import DEFAULT_ANIMATION_NAME, DEFAULT_NODE_PREFIX, GlbExportError, export_npz_to_glb


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="npz_to_glb",
        description="Export a FlowHMR motion .npz to a skinned, animated GLB.",
    )
    parser.add_argument("--npz", required=True, help="FlowHMR motion .npz (poses/trans/betas)")
    parser.add_argument("--model", required=True, help="SMPL-H model.npz (MANO licence)")
    parser.add_argument("--out", required=True, help="destination .glb (written atomically)")
    parser.add_argument("--inplace", action="store_true",
                        help="freeze the root XZ translation and keep the Y height")
    parser.add_argument("--name", default=DEFAULT_ANIMATION_NAME,
                        help="glTF animation name (default: %(default)s)")
    parser.add_argument("--node-prefix", default=DEFAULT_NODE_PREFIX,
                        help="armature/mesh/skin name prefix (default: %(default)s)")
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    try:
        stats = export_npz_to_glb(
            args.npz, args.model, args.out,
            animation_name=args.name,
            node_prefix=args.node_prefix,
            inplace=args.inplace,
        )
    except GlbExportError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        if exc.details:
            print(json.dumps(exc.details, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps(stats, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
