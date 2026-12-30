import { useEffect, useState } from "react";
import { columnOf, hasNoNumber, moment, notesOf, type LimitsRow } from "../model/limits";
import "../styles/limits.css";

/** How much of each plan is used, and when it starts over. `isShort` leaves the second lines out, as in the tray. */
export function PlanLimitsTable({ rows, isShort = false }: { rows: LimitsRow[]; isShort?: boolean }) {
  // Read again every minute, so that a time that has passed does not stay as a claim.
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now() / 1000), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const showsResets = rows.some((row) => row.main.resetsAt !== null);
  return (
    <table className={`hg-limits${isShort ? " is-short" : ""}`}>
      <thead>
        <tr>
          <th aria-label="Agent" />
          <th className="is-number">{isShort ? "This week" : "Used this week"}</th>
          {showsResets && <th>Resets</th>}
        </tr>
      </thead>
      {rows.map((row) => (
        <tbody key={row.id}>
          <tr>
            <th scope="row">{row.name}</th>
            {hasNoNumber(row) ? (
              <td colSpan={showsResets ? 2 : 1}>{columnOf(row.main)}</td>
            ) : (
              <>
                <td className={`is-number${row.main.amount === "usedUp" ? " is-bad" : ""}`}>{columnOf(row.main)}</td>
                {showsResets && <td className="is-time">{row.main.resetsAt === null ? "" : moment(row.main.resetsAt, "column", now)}</td>}
              </>
            )}
          </tr>
          {!isShort && notesOf(row, now).map((note) => (
            <tr key={note} className="is-note">
              <td colSpan={3}>{note}</td>
            </tr>
          ))}
        </tbody>
      ))}
    </table>
  );
}
