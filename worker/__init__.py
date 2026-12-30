"""mocap_studio Python worker package.

v1 layout:

- ``worker/glb/`` — pure-numpy GLB exporter; importable without torch.
- ``worker/main.py`` … — the stdio JSON-lines worker, which reuses
  :func:`worker.glb.export_npz_to_glb` after FlowHMR writes ``motion.npz``.
"""
