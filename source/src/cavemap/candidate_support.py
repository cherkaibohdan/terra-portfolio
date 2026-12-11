"""Candidate-only continuation of a rough lower surface from classified anchors.

This is deliberately separate from measurement/clearance surface classification.
Recovered facets are hypotheses used to find visible relief, never traversable
floor. No unobserved cells are filled and no lowest/highest envelope is selected.
"""
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import connected_components

from .mesh_geometry import _surface_layers
from .mesh_raster import rasterize_surfaces


@dataclass
class CandidateSupport:
    surface: np.ndarray
    support: np.ndarray
    faces: np.ndarray
    recovered: np.ndarray
    stats: dict


def recover_candidate_surface(mesh, classification, raster, origin, shape, cell,
                              *, max_anchor_distance=0.75,
                              max_intersection_pairs=80_000_000):
    """Extend local relief evidence without changing the supplied surface raster.

    A recovered face must have a usable XY projection, be the lower of exactly
    two intersections at its centroid, and connect through such faces to an
    existing classified floor face. At raster centers it must remain uniquely
    resolved, have a separately classified ceiling, and lie within the bounded
    distance of an original resolved floor cell. Third layers/overhangs remain
    excluded by the exact surface raster. This intentionally omits isolated
    blocks, near-vertical walls and unsupported rough patches instead of guessing them.

    The 0.15 projected-normal cutoff rejects near-vertical faces; it does not
    declare the remaining slopes to be floors. Work is bounded by the existing
    intersection and raster budgets. Unqueried faces remain ineligible.
    """
    if not np.isfinite(max_anchor_distance) or max_anchor_distance <= 0:
        raise ValueError('max_anchor_distance must be finite and positive')
    if (isinstance(max_intersection_pairs, (bool, np.bool_))
            or not isinstance(max_intersection_pairs, (int, np.integer))
            or max_intersection_pairs <= 0):
        raise ValueError('max_intersection_pairs must be a positive integer')
    faces = np.asarray(classification.floor).copy()
    result = CandidateSupport(raster.floor.copy(), raster.floor_support.copy(),
                              faces, np.zeros(shape, bool),
                              dict(method='anchored-two-surface-candidate-continuation',
                                   original_supported_cells=int(raster.floor_support.sum()),
                                   recovered_supported_cells=0, recovered_faces=0,
                                   queried_faces=0, unqueried_faces=0,
                                   max_anchor_distance_model_m=float(max_anchor_distance),
                                   measurement_roles_unchanged=True,
                                   support_definition='candidate relief evidence, not traversable floor'))
    unassigned = ~(classification.floor | classification.ceiling)
    if not raster.floor_support.any() or not unassigned.any():
        return result
    query = np.flatnonzero(unassigned & (np.abs(mesh.face_normals[:, 2]) >= 0.15))
    if not len(query):
        return result
    # A stricter separation than the classifier's default prevents nearby mesh
    # layers from being merged merely to recover more symbol support.
    lower, upper, layers, work = _surface_layers(
        mesh, query, 0.01, max_intersection_pairs, None)
    eligible = ((layers == 2) & (upper - lower >= 0.20)
                & (np.abs(mesh.face_centers[:, 2] - lower) <= 0.01))
    result.stats.update(queried_faces=int(len(query)) - work['unqueried_horizontal_faces'],
                        unqueried_faces=work['unqueried_horizontal_faces'],
                        intersection_pairs=work['intersection_pairs'],
                        two_surface_lower_faces=int(eligible.sum()))
    if not eligible.any():
        return result
    allowed = classification.floor | eligible
    edges = mesh.face_adjacency
    edges = edges[allowed[edges].all(axis=1)]
    graph = sparse.coo_matrix((np.ones(len(edges), dtype=np.uint8),
                               (edges[:, 0], edges[:, 1])),
                              shape=(len(faces), len(faces))).tocsr()
    _, labels = connected_components(graph, directed=False)
    eligible &= np.isin(labels, np.unique(labels[classification.floor]))
    if not eligible.any():
        return result
    proposal = SimpleNamespace(floor=classification.floor | eligible,
                               ceiling=classification.ceiling)
    proposed = rasterize_surfaces(mesh, proposal, origin, shape, cell)
    distance = ndimage.distance_transform_edt(~raster.floor_support) * cell
    permitted = (proposed.floor_support & proposed.ceiling_support
                 & ~raster.ambiguous & (distance <= max_anchor_distance))
    recovered = permitted & ~raster.floor_support
    # Only recovered triangle centroids that land in resolved candidate support
    # can supply footprint pieces. Centroid limits remain explicit in callers.
    ij = np.floor((mesh.face_centers[:, :2] - origin) / cell).astype(int)
    ij = np.clip(ij, 0, np.asarray(shape) - 1)
    eligible &= permitted[ij[:, 0], ij[:, 1]]
    result.surface[recovered] = proposed.floor[recovered]
    result.support |= recovered
    result.faces |= eligible
    result.recovered = recovered
    result.stats.update(recovered_supported_cells=int(recovered.sum()),
                        recovered_faces=int(eligible.sum()))
    return result
