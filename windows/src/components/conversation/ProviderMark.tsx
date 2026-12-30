import { HGIcon } from "../Icons";

/** The emblem of the agent that somebody asked for help. */
export function ProviderMark({ provider, size = 14 }: { provider: string; size?: number }) {
  const id = provider.trim().toLowerCase();
  const middle = size / 2;
  const ends = (count: number, inner: number, outer: number) =>
    Array.from({ length: count }, (_, index) => {
      const angle = (index / count) * 2 * Math.PI - Math.PI / 2;
      const at = (radius: number) => `${middle + Math.cos(angle) * radius} ${middle + Math.sin(angle) * radius}`;
      return { inner: at(inner), outer: at(outer) };
    });
  if (id === "antigravity" || id === "agy") {
    const [near, far] = [middle - size * 0.19, middle + size * 0.19];
    return (
      <svg className="talk-provider" width={size} height={size} role="img" aria-label="Antigravity">
        <defs><linearGradient id="talk-antigravity" x2="1" y2="1"><stop stopColor="#5c8fff" /><stop offset="1" stopColor="#9e70fa" /></linearGradient></defs>
        <path fill="url(#talk-antigravity)" d={`M${middle} 0Q${far} ${near} ${size} ${middle}Q${far} ${far} ${middle} ${size}Q${near} ${far} 0 ${middle}Q${near} ${near} ${middle} 0Z`} />
      </svg>
    );
  }
  if (["claude", "claude-code", "anthropic"].includes(id)) {
    return (
      <svg className="talk-provider" width={size} height={size} role="img" aria-label="Claude Code">
        <path fill="none" stroke="#d97857" strokeWidth={Math.max(1.4, size * 0.12)} strokeLinecap="round" d={ends(8, size * 0.0968, size * 0.44).map((one) => `M${one.inner}L${one.outer}`).join("")} />
      </svg>
    );
  }
  if (id === "codex") {
    return (
      <svg className="talk-provider" width={size} height={size} role="img" aria-label="Codex">
        <path fill="none" stroke="var(--hg-ink)" strokeOpacity={0.88} strokeWidth={Math.max(1.3, size * 0.11)} strokeLinecap="round" strokeLinejoin="round" d={`M${ends(6, 0, size * 0.43).map((one) => one.outer).join("L")}Z`} />
      </svg>
    );
  }
  return <HGIcon name={id === "local" || id.startsWith("mlx") || id.startsWith("llama") ? "mac" : "talk"} size={size} className="talk-provider" />;
}
