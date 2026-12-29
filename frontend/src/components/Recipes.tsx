import type { Recipe } from "../types";
import { Icon, Tag } from "./ui";

/** What a method looks at, which decides whether clouds can blind it. */
export function Sees({ recipe }: { recipe: Pick<Recipe, "sensor" | "secondary_sensor"> }) {
  return recipe.sensor === "S1"
    ? <Tag icon="eye" title="Radar works at night and through cloud.">Sees through cloud</Tag>
    : <Tag icon="image" title="Photographs show nothing under cloud.">Needs clear sky
        {recipe.secondary_sensor && ", uses radar too"}</Tag>;
}

/** Where a method comes from and what it cannot do. */
export function About({ recipe }: { recipe: Recipe }) {
  const { citation, url, note } = recipe.reference;
  return (
    <>
      <h4>How it works</h4>
      <p>{recipe.how}</p>
      <h4>What it cannot do</h4>
      <ul className="plainlist">{recipe.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
      <h4>Where it comes from</h4>
      <p>{citation}{" "}
        <a className="out" href={url} target="_blank" rel="noopener noreferrer">Read it<Icon
          name="external" size={14} /></a></p>
      {note && <p className="small dim">For specialists: {note}</p>}
      <p className="small dim">{recipe.id}, version {recipe.version}. Ground is compared in squares
        of {recipe.resolution_m} m.</p>
    </>
  );
}
