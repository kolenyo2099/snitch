import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import type { Site } from "../types";
import { bounds, createMap, maplibregl } from "./base";

const NEEDS = (s: Site) => s.to_review > 0;

/** Where all the sites are. A pin opens its site. */
export default function WorldMap({ sites }: { sites: Site[] }) {
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<maplibregl.Map>();
  const [broken, setBroken] = useState(false);
  const go = useNavigate();

  useEffect(() => {
    const m = createMap(box.current!, {
      bounds: bounds(...sites.map((s) => s.aoi)), cooperativeGestures: true,
      // Room for the names, which stand above their place and are wider than it.
      fitBoundsOptions: { padding: { top: 70, bottom: 45, left: 105, right: 95 }, maxZoom: 9 } });
    if (!m) { setBroken(true); return; }
    setMap(m);
    return () => { setMap(undefined); m.remove(); };
  }, []);

  useEffect(() => {
    if (!map) return;
    const pins = sites.map((s) => {
      const a = document.createElement("a");
      a.href = `/projects/${s.uuid}`;
      a.className = `mapmark ${NEEDS(s) ? "waiting" : ""}`;
      a.append(s.name);
      if (NEEDS(s)) {
        const n = document.createElement("b");
        n.textContent = String(s.to_review);
        n.title = "to review";
        a.append(n);
      }
      a.onclick = (e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        go(`/projects/${s.uuid}`);
      };
      return new maplibregl.Marker({ element: a, anchor: "bottom" }).setLngLat(s.center)
        .addTo(map);
    });
    return () => pins.forEach((p) => p.remove());
  }, [map, sites]);

  if (broken) return <p className="dim">This browser cannot draw maps (WebGL is off).</p>;
  return <div ref={box} className="map" role="region" aria-label="Map of all sites" />;
}
