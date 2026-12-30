import { TextField } from "./parts";
import type { Fold, Graph, GraphRow, Group, Tone } from "./graph";

const COLORS: Record<Tone, string> = {
  active: "var(--hg-muted)",
  quiet: "var(--hg-rule)",
  accent: "var(--hg-accent)",
  ink: "var(--hg-ink)",
  bad: "var(--hg-bad)",
};

/** Where things stand in the 44 points at the left: the main branch, and one beside it for open work. */
const MAIN = 12;
const BRANCH = 34;
const NODE_Y = 20;
const BEND = 6;

function Spine({ from, to, tone }: { from: number | string; to: number | string; tone: Tone }) {
  return <line x1={MAIN} x2={MAIN} y1={from} y2={to} stroke={COLORS[tone]} strokeWidth={2} />;
}

function Track({ row }: { row: GraphRow }) {
  const { node, arm, above, below } = row;
  return (
    <svg className="project-track" aria-hidden="true">
      <Spine from={-1} to={arm && !below ? NODE_Y - BEND : NODE_Y} tone={above} />
      {below && <Spine from={NODE_Y} to="100%" tone={below} />}
      {arm && (
        <path
          d={`M${MAIN} ${NODE_Y - BEND}Q${MAIN} ${NODE_Y} ${MAIN + BEND} ${NODE_Y}H${BRANCH - (node === "lost" ? 7 : 5)}`}
          fill="none"
          stroke={COLORS[arm.tone]}
          strokeWidth={1.5}
          strokeLinejoin="round"
          strokeLinecap={arm.isDashed ? "butt" : "round"}
          strokeDasharray={arm.isDashed ? "3 3" : undefined}
        />
      )}
      {(node === "recent" || node === "landed") && <circle cx={MAIN} cy={NODE_Y} r={5} fill={COLORS[node === "recent" ? "ink" : "active"]} />}
      {node === "unclear" && (
        <>
          <circle cx={MAIN} cy={NODE_Y} r={5} fill="var(--hg-bg)" />
          <path d="M9.87 24.52A5 5 0 0 1 9.87 15.48M14.13 15.48A5 5 0 0 1 14.13 24.52" fill="none" stroke={COLORS.active} strokeWidth={1.75} />
        </>
      )}
      {node === "lost" && (
        <>
          <circle cx={BRANCH} cy={NODE_Y} r={7} fill="var(--hg-bg)" stroke={COLORS.bad} strokeWidth={1.25} />
          <circle cx={BRANCH} cy={NODE_Y} r={5} fill={COLORS.bad} />
        </>
      )}
      {typeof node === "object" && (
        <>
          <circle cx={BRANCH} cy={NODE_Y} r={5} fill="var(--hg-bg)" stroke={COLORS[node.ring]} strokeWidth={1.75} />
          {node.hasDot && <circle cx={BRANCH} cy={NODE_Y} r={2} fill={COLORS.active} />}
        </>
      )}
    </svg>
  );
}

function PieceRow({ row, onOpen }: { row: GraphRow; onOpen: (piece: string) => void }) {
  const { piece, clash, time, node } = row;
  return (
    <button type="button" className={`project-node is-${piece.stage}`} aria-label={row.label} title="Shows details" onClick={() => onOpen(piece.id)}>
      <Track row={row} />
      <span className="project-node-words">
        <span className="project-node-title">
          <span className={node === "landed" ? "is-muted" : ""}>{piece.title}</span>
          {time && <time>{time}</time>}
        </span>
        {piece.note && <span className={piece.stage === "lost" ? "is-bad" : ""}>{piece.note}</span>}
        {clash && <span className={clash.isMain ? "is-bad" : ""}>{clash.text}</span>}
      </span>
    </button>
  );
}

function FoldRow({ fold, onToggle }: { fold: Fold; onToggle: (group: Group) => void }) {
  return (
    <div className="project-node is-fold">
      <svg className="project-track" aria-hidden="true">
        <Spine from={-1} to={fold.below ? "100%" : "50%"} tone={fold.above} />
      </svg>
      <button type="button" className="project-quiet project-node-words" onClick={() => onToggle(fold.group)}>
        {fold.title}
      </button>
    </div>
  );
}

export interface ProjectGraphProps {
  graph: Graph;
  project: string;
  filter: string;
  onFilter: (words: string) => void;
  onToggle: (group: Group) => void;
  onOpen: (piece: string) => void;
}

/** The main branch from the newest work down, with everything that is on its way to it. */
export function ProjectGraph({ graph, project, filter, onFilter, onToggle, onOpen }: ProjectGraphProps) {
  return (
    <section className="project-graph" aria-label={`Work heading to ${graph.target} in ${project}`}>
      {graph.hasFilter && (
        <div className="project-graph-filter">
          <TextField value={filter} placeholder="Filter items" aria-label="Filter items" onChange={(event) => onFilter(event.target.value)} />
        </div>
      )}
      <h2>{graph.target}</h2>
      {graph.entries.length === 0 && !graph.more ? (
        <p className="project-graph-none">No matching items.</p>
      ) : (
        <>
          <svg className="project-graph-cap" aria-hidden="true">
            <Spine from={0} to="100%" tone="active" />
          </svg>
          {graph.entries.map((entry) =>
            "piece" in entry ? <PieceRow key={entry.piece.id} row={entry} onOpen={onOpen} /> : <FoldRow key={`fold-${entry.group}`} fold={entry} onToggle={onToggle} />
          )}
          {graph.more && (
            <div className="project-node is-more">
              <svg className="project-track" aria-hidden="true">
                <Spine from={-1} to="50%" tone="quiet" />
              </svg>
              <span className="project-node-words">{graph.more}</span>
            </div>
          )}
        </>
      )}
    </section>
  );
}
