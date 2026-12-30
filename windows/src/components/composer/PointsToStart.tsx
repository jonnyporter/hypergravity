import { HGIcon } from "../Icons";
import { Chevron } from "../mac";
import { iconOf, offerOf, type StartPoint } from "./startPoints";
import "../../styles/composer.css";

/** What one could begin with. It steps back once somebody writes something else. */
export function PointsToStart({ points, isAway, onBegin }: { points: StartPoint[]; isAway: boolean; onBegin: (point: StartPoint) => void }) {
  const offer = offerOf(points);
  if (!offer) return null;
  return (
    <section className={`start-points${isAway ? " is-away" : ""}`} aria-hidden={isAway} inert={isAway}>
      <h2>{offer.title}</h2>
      {offer.points.map((point) => (
        <button key={point.id} type="button" className="start-row" onClick={() => onBegin(point)}>
          <HGIcon name={iconOf(point)} size={16} />
          <span>{point.label}</span>
          <small>{point.note}</small>
          {"open" in point.does && <Chevron to="forward" width={5} />}
        </button>
      ))}
    </section>
  );
}
