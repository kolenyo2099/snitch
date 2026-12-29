import { useEffect, useRef, useState } from "react";
import { TerraDraw, TerraDrawPolygonMode, TerraDrawRectangleMode, TerraDrawSelectMode }
  from "terra-draw";
import { TerraDrawMapLibreGLAdapter } from "terra-draw-maplibre-gl-adapter";
import { Icon, Spinner } from "../components/ui";
import type { Point, Shape } from "../types";
import { addOutline, bounds, createMap, empty, maplibregl } from "./base";

/** With "static", clicks do nothing: the area came from a file, and is as it should be. */
type Tool = "rectangle" | "polygon" | "select" | "static";
const HINT: Record<Tool, string> = {
  rectangle: "Click one corner of the area, then the opposite one.",
  polygon: "Click each corner, then the first one again to finish.",
  select: "Drag a corner to adjust the area, or the whole area to move it.",
  static: "The area to watch. To draw another one, choose a shape below.",
};
type Found = { place_id: number; display_name: string; lat: string; lon: string;
               boundingbox: [string, string, string, string] };

const INK = "#12704f" as const, PAPER = "#ffffff" as const;
const ADJUST = { feature: { draggable: true, coordinates: {
  draggable: true, midpoints: true, deletable: true } } };
const RESIZE = { feature: { draggable: true, coordinates: { resizable: "opposite" as const } } };

/** Finding a place and drawing the area to watch there. */
export default function DrawMap({ value, onDraw, onPlace }: {
  /** The area so far, whether it was drawn here, pasted or read from a file. */
  value: Shape | null; onDraw: (shape: Shape | null) => void; onPlace: (name: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<maplibregl.Map>();
  const [broken, setBroken] = useState(false);
  const draw = useRef<TerraDraw>();
  const drawn = useRef<string>("null");         // what this map last reported
  const [tool, setTool] = useState<Tool>("rectangle");
  const report = useRef(onDraw); report.current = onDraw;

  const say = (shape: Shape | null) => {
    drawn.current = JSON.stringify(shape);
    report.current(shape);
  };
  const use = (next: Tool) => { draw.current?.setMode(next); setTool(next); };

  useEffect(() => {
    const m = createMap(box.current!, value
      ? { bounds: bounds(value), fitBoundsOptions: { padding: 60, maxZoom: 15 } }
      : { center: [10, 25], zoom: 1.6 });
    if (!m) { setBroken(true); return; }
    let settling = 0;
    // Not "load", which waits for the map tiles: drawing works without them.
    m.once("style.load", () => {
      m.addSource("given", { type: "geojson", data: empty });
      addOutline(m, "given", "#ffffff", 2);
      const d = new TerraDraw({
        adapter: new TerraDrawMapLibreGLAdapter({ map: m }),
        modes: [
          // By clicks only: dragging has to move the map, or nobody finds their place.
          new TerraDrawRectangleMode({ drawInteraction: "click-move", styles: {
            fillColor: INK, fillOpacity: 0.12, outlineColor: INK, outlineWidth: 3 } }),
          new TerraDrawPolygonMode({ styles: {
            fillColor: INK, fillOpacity: 0.12, outlineColor: INK, outlineWidth: 3,
            closingPointColor: PAPER, closingPointOutlineColor: INK, closingPointWidth: 7,
            closingPointOutlineWidth: 2 } }),
          new TerraDrawSelectMode({
            flags: { polygon: ADJUST, rectangle: RESIZE },
            styles: {
              selectedPolygonColor: INK, selectedPolygonFillOpacity: 0.12,
              selectedPolygonOutlineColor: INK, selectedPolygonOutlineWidth: 3,
              selectionPointColor: PAPER, selectionPointOutlineColor: INK,
              selectionPointWidth: 7, selectionPointOutlineWidth: 2,
              midPointColor: INK, midPointOutlineColor: PAPER, midPointWidth: 4,
              midPointOutlineWidth: 1.5 } }),
        ],
      });
      d.start();
      d.setMode("rectangle");
      const areas = () => d.getSnapshot().filter((f) =>
        f.properties.mode === "rectangle" || f.properties.mode === "polygon");
      d.on("finish", (id) => {
        const shape = d.getSnapshotFeature(id)?.geometry as Shape | undefined;
        if (!shape) return;
        // One area per site: the newest shape replaces the one before.
        const others = areas().filter((f) => f.id !== id);
        if (others.length) d.removeFeatures(others.map((f) => f.id!));
        say(shape);
        if (d.getMode() !== "select") {
          use("select");
          d.selectFeature(id);
        }
      });
      // Taking away a corner, or everything with the Delete key, does not count as finishing.
      // What is saved has to be what is on the map all the same.
      d.on("change", () => {
        window.clearTimeout(settling);
        settling = window.setTimeout(() => {
          if (d.getMode() !== "select") return;             // not finished yet
          const shape = (areas()[0]?.geometry ?? null) as Shape | null;
          if (JSON.stringify(shape) !== drawn.current) say(shape);
          if (!shape) use("rectangle");
        }, 250);
      });
      draw.current = d;
      setMap(m);
    });
    return () => {
      window.clearTimeout(settling);
      draw.current?.stop(); draw.current = undefined; setMap(undefined); m.remove();
    };
  }, []);

  // An area that did not come from this map: show it, and make room for it.
  useEffect(() => {
    if (!map || JSON.stringify(value) === drawn.current) return;
    drawn.current = JSON.stringify(value);
    draw.current?.clear();
    (map.getSource("given") as maplibregl.GeoJSONSource).setData(value
      ? { type: "Feature", properties: {}, geometry: value } : empty);
    if (value) map.fitBounds(bounds(value), { padding: 60, maxZoom: 15, duration: 0 });
    use(value ? "static" : "rectangle");
  }, [map, value]);

  const start = (next: Tool) => {
    draw.current?.clear();
    (map?.getSource("given") as maplibregl.GeoJSONSource | undefined)?.setData(empty);
    if (value) say(null);
    use(next);
  };

  const square = (km: number) => {
    const d = draw.current;
    if (!d || !map) return;
    start("select");
    const { lng, lat } = map.getCenter();
    const dy = km / 111.32 / 2, dx = dy / Math.cos((lat * Math.PI) / 180);
    const at = (x: number, y: number): Point => [+x.toFixed(6), +y.toFixed(6)];
    const shape: Shape = { type: "Polygon", coordinates: [[
      at(lng - dx, lat - dy), at(lng + dx, lat - dy), at(lng + dx, lat + dy),
      at(lng - dx, lat + dy), at(lng - dx, lat - dy)]] };
    const [added] = d.addFeatures([{ type: "Feature", geometry: shape as never,
                                     properties: { mode: "rectangle" } }]);
    if (added.id !== undefined && added.valid) d.selectFeature(added.id);
    say(shape);
    map.fitBounds(bounds(shape), { padding: 70, duration: 400 });
  };

  if (broken)
    return <p className="dim">This browser cannot draw maps (WebGL is off). Paste or upload the
      area below instead.</p>;
  return (
    <div className="drawmap">
      <Search onGo={(to, name) => {
        if (to.box) map?.fitBounds(to.box, { padding: 40, maxZoom: 15 });
        else map?.flyTo({ center: to.point, zoom: 13 });
        if (name) onPlace(name);
      }} />
      <div className="stage">
        <div ref={box} className="map tall" role="region" aria-label="Map to draw the area on" />
        {map && <p className="hint">{HINT[tool]}</p>}
      </div>
      <div className="row wrap">
        <button type="button" className="btn" aria-pressed={tool === "rectangle"} disabled={!map}
                onClick={() => start("rectangle")}>Rectangle</button>
        <button type="button" className="btn" aria-pressed={tool === "polygon"} disabled={!map}
                onClick={() => start("polygon")}>Free shape</button>
        <span className="dim">or a square here of</span>
        {[1, 2, 5].map((km) => (
          <button type="button" key={km} className="btn" disabled={!map} onClick={() => square(km)}>
            {km} km</button>))}
        {value && <button type="button" className="btn quiet" onClick={() => start("rectangle")}>
          <Icon name="trash" size={16} />Clear</button>}
      </div>
    </div>
  );
}

type Target = { point: Point; box?: [Point, Point] };

/** A place by name, or by its coordinates. The name goes to OpenStreetMap's search, and only
 *  when it is sent off; coordinates stay here. */
function Search({ onGo }: { onGo: (to: Target, name?: string) => void }) {
  const [text, setText] = useState("");
  const [found, setFound] = useState<Found[]>();
  const [state, setState] = useState<"busy" | "failed">();

  const search = async () => {
    const q = text.trim();
    if (!q) return;
    const pair = q.match(/^(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)$/);
    if (pair) {
      const lat = +pair[1], lon = +pair[2];
      setFound(undefined);
      if (Math.abs(lat) <= 90 && Math.abs(lon) <= 180) onGo({ point: [lon, lat] });
      return;
    }
    setState("busy"); setFound(undefined);
    try {
      const r = await fetch("https://nominatim.openstreetmap.org/search?format=jsonv2&limit=5&q="
        + encodeURIComponent(q), { headers: { "accept-language": navigator.language } });
      if (!r.ok) throw new Error(String(r.status));
      setFound(await r.json());
      setState(undefined);
    } catch { setState("failed"); }
  };
  const go = (f: Found) => {
    const [s, n, w, e] = f.boundingbox.map(Number);
    const name = f.display_name.split(",")[0];
    onGo({ point: [+f.lon, +f.lat], box: [[w, s], [e, n]] }, name);
    setFound(undefined);
    setText(name);
  };
  return (
    <div className="placesearch">
      {/* Not a form: this sits inside the form of the new site, which Enter would send off. */}
      <div className="row" role="search">
        <input type="search" value={text} onChange={(e) => setText(e.target.value)}
               onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void search(); } }}
               placeholder="Place name, or latitude, longitude" aria-label="Find a place" />
        <button type="button" className="btn" disabled={!text.trim() || state === "busy"}
                onClick={search}>
          {state === "busy" ? <Spinner /> : <Icon name="search" size={16} />}Find</button>
      </div>
      {state === "failed" && <p className="error" role="alert">The place search did not answer.
        Move the map by hand, or enter coordinates.</p>}
      {found && (found.length
        ? <ul className="found">{found.map((f) => (
            <li key={f.place_id}><button type="button" onClick={() => go(f)}>{f.display_name}</button></li>))}
          </ul>
        : <p className="dim" role="status">No place by that name. Try a larger place nearby, or
            coordinates.</p>)}
    </div>
  );
}
