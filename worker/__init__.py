"""mocap_studio Python worker package.

v1 layout (see `.scratch/video-to-glb-v1/map.md`):

- ``worker/glb/`` — pure-numpy GLB exporter (this ticket); importable without torch.
- ``worker/main.py`` … — the stdio JSON-lines worker (ticket 08), which reuses
  :func:`worker.glb.export_npz_to_glb` after FlowHMR writes ``motion.npz``.
"""
