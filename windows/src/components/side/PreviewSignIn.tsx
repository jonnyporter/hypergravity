import { useState } from "react";
import { askSure } from "../../state/window";
import { Field, MacLabel, Pill, Quiet, Rule, Sheet } from "../mac";
import { WorkProblem } from "./Page";
import { siteOfAddress, type PreviewWork } from "./previewWork";
import { Preview as Words } from "./words";

/** Where somebody signs in to a site for this project, and takes that back. */
export function PreviewSignIn({ work }: { work: PreviewWork }) {
  const asksSignIn = work.use((state) => state.asksSignIn);
  return (
    <Sheet open={asksSignIn} onClose={() => work.set({ asksSignIn: false })} width={440} label={Words.signIn}>
      <SignInForm work={work} />
    </Sheet>
  );
}

function SignInForm({ work }: { work: PreviewWork }) {
  const { url, confirmed, found, isSigningIn, signInProblem } = work.use((state) => state);
  const [site, setSite] = useState(() => siteOfAddress(url));
  const active = [...new Set([...confirmed, ...found])].sort();
  const clear = (origin: string) =>
    askSure({
      title: Words.clearSignInQuestion,
      body: "",
      details: [{ label: Words.siteAddress, value: origin }],
      confirmLabel: Words.clearSignIn,
      destructive: true,
      undoNote: Words.noWayBack,
      onConfirm: () => work.clearSignIn(origin),
    });
  return (
    <form
      className="preview-sign-in"
      onSubmit={(event) => {
        event.preventDefault();
        void work.signIn(site);
      }}
    >
      <h2>{Words.signIn}</h2>
      <p>{Words.signInNote}</p>
      <div>
        <MacLabel>{Words.siteAddress}</MacLabel>
        <Field mono autoFocus value={site} placeholder="https://app.example.com" aria-label={Words.siteAddress} onChange={(event) => setSite(event.target.value)} />
      </div>
      {signInProblem && <WorkProblem text={signInProblem} />}
      <Rule />
      <div>
        <MacLabel>{Words.signedInSites}</MacLabel>
        {active.length === 0 && <small>{Words.noSignedInSites}</small>}
        {active.map((origin) => (
          <p key={origin} className="preview-site">
            <code title={origin}>{origin}</code>
            <Quiet className="preview-word" tone="bad" disabled={isSigningIn} onClick={() => clear(origin)}>{Words.clearSignIn}</Quiet>
          </p>
        ))}
      </div>
      <footer>
        <Pill onClick={() => work.set({ asksSignIn: false })}>{Words.cancel}</Pill>
        <Pill filled type="submit" disabled={isSigningIn || !site.trim()}>{Words.confirmSignIn}</Pill>
      </footer>
    </form>
  );
}
