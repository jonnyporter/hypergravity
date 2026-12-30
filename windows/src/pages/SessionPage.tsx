import { ConversationView } from "../components/ConversationView";
import { TerminalDrawer } from "../components/TerminalDrawer";
import { TopBar } from "../components/TopBar";
import { useApp, useSession } from "../state/app";
import { putDraft, useWindow, win } from "../state/window";

export function SessionPage({ id }: { id: string }) {
  const detail = useSession(id);
  const session = useApp((state) => state.sessions.find((one) => one.id === id)) ?? detail?.session;
  const showsTerminal = useWindow((state) => state.showsTerminal);
  if (!session) {
    return (
      <div className="hg-column-page">
        <TopBar rule={false} />
      </div>
    );
  }
  return (
    <div className="hg-column-page">
      <ConversationView key={id} session={session} />
      <TerminalDrawer
        open={showsTerminal}
        sessionId={id}
        onClose={() => win.set({ showsTerminal: false })}
        onAskAboutExcerpt={putDraft}
      />
    </div>
  );
}
