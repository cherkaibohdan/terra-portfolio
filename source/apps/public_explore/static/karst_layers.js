(function (root) {
  "use strict";

  const arcgis = "https://tiles.arcgis.com/tiles/hoKRg7d6zCP8hwp2/arcgis/rest/services/";
  const virginia = "https://energy.virginia.gov/gis/rest/services/DGMR/KarstView/MapServer";
  const sources = Object.freeze([
    {
      title: "USGS karst and potential karst, 2014",
      url: "https://pubs.usgs.gov/of/2014/1156/",
      legendUrl: arcgis + "Carbonate_Karst/MapServer/legend",
      legends: ["Carbonate_Karst", "Evaporite_Karst", "Sandstone_Karst"].map(service => ({
        title: service.replace("_Karst", ""), url: arcgis + service + "/MapServer/legend",
      })),
      description: "Carbonate, evaporite and sandstone geology. Original source scales vary; this is regional context, not cave locations.",
    },
    {
      title: "Virginia Energy mapped sinkholes",
      url: virginia + "/5",
      legendUrl: virginia + "/legend",
      description: "Partial Virginia coverage. Nominal map scale 1:24,000; LiDAR-derived sinkholes were manually edited. A sinkhole does not establish a cave entrance.",
    },
  ]);

  function create(map, onError = function () {}) {
    const L = root.L;
    const layer = L.layerGroup();
    const national = [
      ["Carbonate_Karst", "Carbonate geology", [[24, -125], [50, -66]]],
      ["Evaporite_Karst", "Evaporite geology", [[30, -123], [50, -81]]],
      ["Sandstone_Karst", "Sandstone geology", [[45.7, -93.5], [46.8, -92.1]]],
    ].map(([service, name, bounds]) => ({
      name,
      layer: L.tileLayer(arcgis + service + "/MapServer/tile/{z}/{y}/{x}", {
        maxNativeZoom: 14, maxZoom: 19, opacity: 0.46, bounds,
        zIndex: 210,
        attribution: '<a href="https://pubs.usgs.gov/of/2014/1156/" target="_blank" rel="noopener">USGS karst (2014)</a>; Esri hosting',
      }),
    }));

    // ArcGIS export supports the standard Web Mercator tile grid without downloading features.
    const ExportTiles = L.TileLayer.extend({
      getTileUrl(coords) {
        const span = 40075016.68557849 / Math.pow(2, coords.z);
        const west = -20037508.342789244 + coords.x * span;
        const north = 20037508.342789244 - coords.y * span;
        const query = new URLSearchParams({
          f: "image", bbox: [west, north - span, west + span, north].join(","),
          bboxSR: "3857", imageSR: "3857", size: "256,256", format: "png32",
          transparent: "true", layers: "show:5",
        });
        return virginia + "/export?" + query.toString();
      },
    });
    const detailBounds = L.latLngBounds([[36.4, -82.4], [39.5, -77.7]]);
    const detail = new ExportTiles("", {
      minZoom: 11, maxNativeZoom: 14, maxZoom: 19, bounds: detailBounds,
      opacity: 0.72, zIndex: 220,
      attribution: '<a href="https://energy.virginia.gov/gis/rest/services/DGMR/KarstView/MapServer/5" target="_blank" rel="noopener">Virginia Energy mapped sinkholes (1:24,000)</a>',
    });
    const fallback = L.tileLayer(arcgis + "uskarst/MapServer/tile/{z}/{y}/{x}", {
      maxNativeZoom: 10, maxZoom: 19, opacity: 0.4, zIndex: 205,
      attribution: "USGS / NPS / AGI karst overview (1984); Esri hosting",
    });
    let enabled = false;
    let regionalFailed = false;
    let nationalFailed = false;
    let lastFailures = [];

    function inDetailArea() {
      return map.getZoom() >= 11 && map.getBounds().intersects(detailBounds);
    }
    function report() {
      const failures = enabled ? lastFailures.filter(name => name !== "Virginia sinkholes") : [];
      if (enabled && regionalFailed && inDetailArea()) failures.push("Virginia sinkholes");
      onError([...new Set(failures)]);
    }
    function updateDetail() {
      const wanted = enabled && inDetailArea() && !regionalFailed;
      if (wanted && !layer.hasLayer(detail)) layer.addLayer(detail);
      else if (!wanted && layer.hasLayer(detail)) layer.removeLayer(detail);
      report();
    }
    national.forEach(source => layer.addLayer(source.layer));
    const recovery = root.TerraTiles.watch(map, [
      ...national, { layer: detail, name: "Virginia sinkholes" },
      { layer: fallback, name: "Karst overview" },
    ], failures => {
      lastFailures = failures;
      nationalFailed = national.some(source => failures.includes(source.name));
      if (nationalFailed && enabled && !layer.hasLayer(fallback)) layer.addLayer(fallback);
      else if (!nationalFailed && layer.hasLayer(fallback)) layer.removeLayer(fallback);
      if (failures.includes("Virginia sinkholes")) {
        regionalFailed = true;
        // Keep the national geology visible if the optional state service is unavailable.
        if (layer.hasLayer(detail)) layer.removeLayer(detail);
      }
      report();
    });
    map.on("moveend zoomend", updateDetail);

    return {
      layer, sources,
      setEnabled(value) {
        enabled = Boolean(value);
        if (enabled) {
          if (!map.hasLayer(layer)) layer.addTo(map);
        } else if (map.hasLayer(layer)) map.removeLayer(layer);
        updateDetail();
      },
      retry() {
        regionalFailed = false;
        updateDetail();
        recovery.retry();
      },
      description() {
        let text = "USGS 2014 geology (regional).";
        if (enabled && inDetailArea()) text += regionalFailed
          ? " Virginia detail unavailable."
          : " Virginia sinkholes (1:24,000) where mapped.";
        if (nationalFailed) text += " Overview fallback active.";
        return text;
      },
    };
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { create, sources };
  else root.TerraKarst = { create, sources };
})(typeof window === "undefined" ? globalThis : window);
