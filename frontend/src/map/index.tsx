import { lazy, Suspense, type ComponentProps } from "react";
import { Loading } from "../components/ui";

/** The map library is larger than all of Snitch, so it is fetched when a map is shown. */
const Site = lazy(() => import("./SiteMap"));
const World = lazy(() => import("./WorldMap"));
const Draw = lazy(() => import("./DrawMap"));

const waiting = <div className="map pending"><Loading what="Loading the map" /></div>;

export const SiteMap = (p: ComponentProps<typeof Site>) =>
  <Suspense fallback={waiting}><Site {...p} /></Suspense>;
export const WorldMap = (p: ComponentProps<typeof World>) =>
  <Suspense fallback={waiting}><World {...p} /></Suspense>;
export const DrawMap = (p: ComponentProps<typeof Draw>) =>
  <Suspense fallback={waiting}><Draw {...p} /></Suspense>;
