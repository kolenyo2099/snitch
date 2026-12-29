/** The area in a file or a piece of text: GeoJSON of any kind, or KML. What comes out still
 *  has to be checked by the server, which also repairs crossing lines. */
export function readArea(text: string): unknown {
  const t = text.trim();
  if (!t) throw new Error("There is nothing in it.");
  if (t.startsWith("<")) return fromKml(t);
  try { return JSON.parse(t); }
  catch { throw new Error("That is neither GeoJSON nor KML."); }
}

function fromKml(text: string) {
  const xml = new DOMParser().parseFromString(text, "application/xml");
  if (xml.querySelector("parsererror")) throw new Error("That file is not valid KML.");
  const all = (parent: Element | Document, name: string) =>
    [...parent.getElementsByTagNameNS("*", name)];
  const ring = (node: Element) => (all(node, "coordinates")[0]?.textContent ?? "").trim()
    .split(/\s+/).map((tuple) => tuple.split(",").slice(0, 2).map(Number));
  const polygons = all(xml, "Polygon").map((p) => [
    ...all(p, "outerBoundaryIs"), ...all(p, "innerBoundaryIs")].map(ring))
    .filter((rings) => rings.length && rings[0].length >= 4);
  if (!polygons.length)
    throw new Error("There is no area in that KML file, only points or lines.");
  if (polygons.flat(2).some((point) => point.length < 2 || !point.every(Number.isFinite)))
    throw new Error("Some coordinates in that KML file cannot be read.");
  return { type: "MultiPolygon", coordinates: polygons };
}
