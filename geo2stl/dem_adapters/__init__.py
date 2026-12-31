"""
geo2stl/dem_adapters - one adapter per built-in DEM source (F-DEMSOURCES).

Importing this package registers every adapter in ``geo2stl.dem_registry.DEM_SOURCES``, in the
order ``local``, ``h5_local``, the OpenTopography datasets, ``IDEE_MDT``, ``COP_AWS`` (the order
of the metadata table the registry replaces). Adding a source is one adapter module here plus
one ``CacheSpec`` row when it caches.
"""

from __future__ import annotations

from geo2stl.dem_adapters import copernicus_aws, h5, idee_mdt, local, opentopo
from geo2stl.dem_registry import register_dem_source

for _src in (local.SOURCE, h5.SOURCE, *opentopo.SOURCES.values(), idee_mdt.SOURCE,
             copernicus_aws.SOURCE):
    register_dem_source(_src)
