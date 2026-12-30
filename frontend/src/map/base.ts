import maplibregl, { type StyleSpecification } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { Point, Shape } from "../types";

const dark = () => window.matchMedia("(prefers-color-scheme: dark)").matches;

/** OpenStreetMap, toned down: it gives the surroundings, the satellite picture is the point. */
function style(): StyleSpecification {
  return {
    version: 8,
    sources: {
      osm: {
        type: "raster", tileSize: 256, maxzoom: 19,
        tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
        attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank"'
          + ' rel="noreferrer noopener">OpenStreetMap</a> contributors',
      },
    },
    layers: [
      { id: "ground", type: "background",
        paint: { "background-color": dark() ? "#1b2025" : "#e4e8e4" } },
      { id: "osm", type: "raster", source: "osm", paint: dark()
        ? { "raster-saturation": -0.7, "raster-brightness-max": 0.5, "raster-contrast": 0.1 }
        : { "raster-saturation": -0.35 } },
    ],
  };
}

export function bounds(...shapes: Shape[]): [Point, Point] {
  let west = Infinity, south = Infinity, east = -Infinity, north = -Infinity;
  for (const s of shapes)
    for (const ring of s.type === "Polygon" ? s.coordinates : s.coordinates.flat())
      for (const [x, y] of ring) {
        west = Math.min(west, x); east = Math.max(east, x);
        south = Math.min(south, y); north = Math.max(north, y);
      }
  return [[west, south], [east, north]];
}

/** A map with the usual controls, or undefined where the browser cannot draw one. */
export function createMap(container: HTMLElement, options: Partial<maplibregl.MapOptions>) {
  let map: maplibregl.Map;
  try {
    map = new maplibregl.Map({
      container, style: style(), attributionControl: { compact: true }, dragRotate: false,
      pitchWithRotate: false, touchPitch: false, maxZoom: 18, ...options });
  } catch (e) {
    console.warn("No map:", e);
    return undefined;
  }
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
  map.addControl(new maplibregl.ScaleControl({ maxWidth: 110 }), "bottom-left");
  return map;
}

export const empty = { type: "FeatureCollection" as const, features: [] };

/** An outline as it is drawn: its rim, and each gap in it as a line of its own. That one is only
 *  drawn ``from`` the zoom at which there is something to see inside it. A clearing can have
 *  hundreds of gaps, and together they would look like the change itself from afar. */
export function drawn(shape: Shape): { geometry: GeoJSON.Geometry; from?: number }[] {
  const patches = shape.type === "Polygon" ? [shape.coordinates] : shape.coordinates;
  return [
    { geometry: { type: "MultiPolygon", coordinates: patches.map(([rim]) => [rim]) } },
    ...patches.flatMap(([, ...gaps]) => gaps.map((gap) => (
      { geometry: { type: "LineString" as const, coordinates: gap }, from: seenFrom(gap) })))];
}

/** The zoom at which a ring covers as much of the screen as a square of eight pixels. */
function seenFrom(ring: Point[]) {
  const [[x0, y0]] = ring;
  const twice = ring.reduce((sum, [x, y], i) => {
    const [u, v] = ring[(i + 1) % ring.length];
    return sum + (x - x0) * (v - y0) - (u - x0) * (y - y0);
  }, 0);
  const side = Math.sqrt(Math.abs(twice) / 2 / Math.cos(y0 * Math.PI / 180));
  return Math.log2(8 / 512 * 360 / side);
}

/** A line that stands out on forest and on snow alike: light with a dark edge. */
export function addOutline(map: maplibregl.Map, source: string, color: string | unknown[],
                           width = 2) {
  // Thinner from afar, where the outline of a large fire would turn into a tangle.
  const wide = (w: number) => ["interpolate", ["linear"], ["zoom"], 10, w * 0.5, 13.5, w] as
    unknown as number;
  const filter: maplibregl.FilterSpecification =
    ["any", ["!", ["has", "from"]], [">=", ["zoom"], ["get", "from"]]];
  map.addLayer({ id: `${source}-edge`, type: "line", source, filter,
                 layout: { "line-join": "round" },
                 paint: { "line-color": "#0b0f12", "line-width": wide(width + 2.4),
                          "line-opacity": 0.65 } });
  map.addLayer({ id: `${source}-line`, type: "line", source, filter,
                 layout: { "line-join": "round" },
                 paint: { "line-color": color as string, "line-width": wide(width) } });
}

export { maplibregl };
