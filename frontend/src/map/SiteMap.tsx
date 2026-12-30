import { useEffect, useRef, useState } from "react";
import { api, file } from "../api";
import type { Picture, Shape } from "../types";
import { addOutline, bounds, createMap, drawn, empty, maplibregl } from "./base";

export interface Outline {
  /** What a click leads to. Empty: nothing. */
  id: string;
  geometry: Shape;
  /** Where to put a dot, for changes too small to see from afar. */
  at?: { lon: number; lat: number } | null;
  label: string;
  /** Already decided, or closed: still shown, but not calling for attention. */
  faint?: boolean;
}

/** A site on the map: its own satellite picture, the area being watched, and what changed.
 *  Everything on it is also in a list beside it; the map is never the only way to an event. */
export default function SiteMap({ aoi, picture, outlines = [], mask, zoomTo, onPick, label }: {
  aoi: Shape; picture?: Picture | null; outlines?: Outline[]; mask?: number | null;
  zoomTo?: Shape; onPick?: (id: string) => void; label: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<maplibregl.Map>();
  const [broken, setBroken] = useState(false);
  const pick = useRef(onPick); pick.current = onPick;

  useEffect(() => {
    const m = createMap(box.current!, {
      bounds: bounds(zoomTo ?? aoi), cooperativeGestures: true,
      fitBoundsOptions: { padding: zoomTo ? 70 : 24, maxZoom: 16 } });
    if (!m) { setBroken(true); return; }
    m.addControl(new maplibregl.FullscreenControl(), "top-right");
    const tip = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10,
                                       className: "tip" });
    // Not "load", which waits for the map tiles: the picture and the outlines come first.
    m.once("style.load", () => {
      m.addSource("area", { type: "geojson",
                            data: { type: "Feature", properties: {}, geometry: aoi } });
      m.addSource("changes", { type: "geojson", data: empty });
      m.addSource("dots", { type: "geojson", data: empty });
      addOutline(m, "area", "#ffffff", 1.6);
      const color = ["case", ["get", "faint"], "#c9d1d6", "#ff8a3d"];
      m.addLayer({ id: "changes-fill", type: "fill", source: "changes",
                   filter: ["!", ["has", "from"]], paint: { "fill-opacity": 0 } });
      addOutline(m, "changes", color, 2);
      m.addLayer({ id: "dots", type: "circle", source: "dots", maxzoom: 14.5, paint: {
        "circle-radius": 5, "circle-color": color as unknown as string,
        "circle-stroke-width": 1.5, "circle-stroke-color": "#0b0f12" } });
      for (const layer of ["changes-fill", "dots"]) {
        m.on("mousemove", layer, (e) => {
          m.getCanvas().style.cursor = pick.current && e.features![0].properties.id
            ? "pointer" : "";
          tip.setLngLat(e.lngLat).setText(e.features![0].properties.label).addTo(m);
        });
        m.on("mouseleave", layer, () => { m.getCanvas().style.cursor = ""; tip.remove(); });
        m.on("click", layer, (e) => {
          e.originalEvent.stopPropagation();
          const { id } = e.features![0].properties;
          if (id) pick.current?.(id);
        });
      }
      setMap(m);
    });
    return () => { setMap(undefined); m.remove(); };
  }, []);

  useEffect(() => {
    if (!map) return;
    const feature = (o: Outline, geometry: GeoJSON.Geometry, more = {}) => ({
      type: "Feature" as const, geometry,
      properties: { id: o.id, label: o.label, faint: !!o.faint, ...more } });
    const source = (id: string) => map.getSource(id) as maplibregl.GeoJSONSource;
    source("changes").setData({ type: "FeatureCollection", features: outlines.flatMap((o) =>
      drawn(o.geometry).map(({ geometry, from }) => feature(o, geometry, from && { from }))) });
    source("dots").setData({ type: "FeatureCollection", features: outlines
      .filter((o) => o.at)
      .map((o) => feature(o, { type: "Point", coordinates: [o.at!.lon, o.at!.lat] })) });
  }, [map, outlines]);

  // Pictures are swapped in place, so stepping through the dates does not flash.
  useEffect(() => {
    if (!map) return;
    const source = map.getSource("picture") as maplibregl.ImageSource | undefined;
    if (!picture) {
      if (source) map.setLayoutProperty("picture", "visibility", "none");
    } else if (source) {
      source.updateImage({ url: file(picture.id), coordinates: picture.corners });
      map.setLayoutProperty("picture", "visibility", "visible");
    } else {
      map.addSource("picture", { type: "image", url: file(picture.id),
                                 coordinates: picture.corners });
      map.addLayer({ id: "picture", type: "raster", source: "picture",
                     paint: { "raster-resampling": "nearest", "raster-fade-duration": 0 } },
                   "area-edge");
    }
  }, [map, picture?.id]);

  useEffect(() => {
    if (!map || !mask) return;
    let gone = false;
    api.maskPicture(mask).then(({ url, coordinates }) => {
      if (gone) return;
      map.addSource("mask", { type: "image", url,
                              coordinates: coordinates as Picture["corners"] });
      map.addLayer({ id: "mask", type: "raster", source: "mask",
                     paint: { "raster-resampling": "nearest", "raster-fade-duration": 0 } },
                   "area-edge");
    }).catch(() => { /* the map is still right without it */ });
    return () => {
      gone = true;
      if (map.getLayer("mask")) map.removeLayer("mask");
      if (map.getSource("mask")) map.removeSource("mask");
    };
  }, [map, mask]);

  if (broken)
    return (
      <div className="map broken">
        {picture ? <img src={file(picture.id)} alt={label} />
          : <p>This browser cannot draw maps (WebGL is off).</p>}
      </div>
    );
  return <div ref={box} className="map" role="region" aria-label={label} />;
}
