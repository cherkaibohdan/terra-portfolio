(function (root) {
  "use strict";
  function watch(map, sources, status, schedule = setTimeout, cancel = clearTimeout) {
    const records = new Map();
    function report() {
      status([...new Set([...records.values()]
        .filter(r => r.failed && map.hasLayer(r.source.layer))
        .map(r => r.source.name))]);
    }
    function discard(tile) {
      const record = records.get(tile);
      if (!record) return;
      if (record.timer !== null) cancel(record.timer);
      records.delete(tile);
      report();
    }
    for (const source of sources) {
      source.layer.on("tileerror", ({ tile }) => {
        if (!map.hasLayer(source.layer) || tile.isConnected === false) return;
        let record = records.get(tile);
        if (!record) {
          record = { source, original: tile.src, attempts: 0, timer: null, failed: false };
          records.set(tile, record);
        }
        if (record.timer !== null) return;
        if (record.attempts >= 2) {
          record.failed = true;
          report();
          return;
        }
        const attempt = ++record.attempts;
        record.timer = schedule(() => {
          record.timer = null;
          if (records.get(tile) !== record) return;
          if (!map.hasLayer(source.layer) || tile.isConnected === false) {
            discard(tile);
            return;
          }
          const url = new URL(record.original);
          url.searchParams.set("_terra_retry", String(attempt));
          tile.src = url.href;
        }, attempt === 1 ? 800 : 2400);
      });
      source.layer.on("tileload", ({ tile }) => discard(tile));
      source.layer.on("tileunload", ({ tile }) => discard(tile));
    }
    map.on("layerremove", ({ layer }) => {
      for (const [tile, record] of records) if (record.source.layer === layer) discard(tile);
      report();
    });
    return {
      retry() {
        for (const tile of [...records.keys()]) discard(tile);
        for (const { layer } of sources) if (map.hasLayer(layer)) layer.redraw();
        report();
      },
    };
  }
  if (typeof module !== "undefined" && module.exports) module.exports = { watch };
  else root.TerraTiles = { watch };
})(typeof window === "undefined" ? null : window);
