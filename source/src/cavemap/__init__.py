"""cavemap: turn cave LiDAR point clouds into survey products.

Prototype pipeline:
  load -> downsample -> voxelize -> skeletonize -> centerline graph -> stations
       -> cross-sections -> plan-view walls -> exports (CSV, SVG, Survex)
"""
__version__ = "0.0.1"
