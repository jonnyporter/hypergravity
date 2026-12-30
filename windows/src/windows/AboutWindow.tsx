import { useEffect, useState } from "react";
import { openExternalUrl } from "../api/client";
import { HGIconButton } from "../components/Icons";
import { Quiet } from "../components/mac";
import { BlackHole } from "../graphics/BlackHole";
import { useColors } from "../state/colors";
import { VERSION } from "../state/version";
import { useWindowKeys } from "./smallWindow";
import { FixedWindow } from "./WindowFrame";
import fonts from "../../../shared/Fonts/LICENSES.txt?raw";
import "../styles/settings.css";

/** Everything inside, as `npm run pack` writes it down. The app is built without it while it is developed. */
const ALL = import.meta.glob<string>("/src/generated/licenses.txt", { query: "?raw", import: "default" });
const PARTS = import.meta.glob<string>(
  [
    "/node_modules/@tauri-apps/api/LICENSE-MIT",
    "/node_modules/@xterm/{addon-fit,xterm}/LICENSE",
    "/node_modules/{lucide-react,react,react-dom,scheduler}/LICENSE",
    "/node_modules/{qrcode,react-markdown,remark-gfm}/license",
  ],
  { query: "?raw", import: "default" }
);

/** Name, version, and the licenses of what is inside. */
export default function AboutWindow() {
  const [showsLicenses, setShowsLicenses] = useState(false);
  const { palette, dot } = useColors();
  useWindowKeys();
  return (
    <FixedWindow>
      {showsLicenses ? (
        <Licenses onBack={() => setShowsLicenses(false)} />
      ) : (
        <div className="about">
          <div className="about-hole">
            <BlackHole state="idle" size={230} framing="open" touch="turnAndRipple" kelvin={palette.kelvin} dot={dot} />
          </div>
          <h1>Hypergravity</h1>
          <p className="about-version">Version {VERSION}</p>
          <p className="about-note">Runs agents and models on your computer. Hypergravity has no account and stores nothing online.</p>
          <div className="about-links">
            <Quiet tone="accent" onClick={() => setShowsLicenses(true)}>Licenses</Quiet>
            <Quiet tone="accent" onClick={() => void openExternalUrl("https://oovra.net")}>oovra.net</Quiet>
          </div>
          <p className="about-maker">© 2026 Oovra Corp.</p>
        </div>
      )}
    </FixedWindow>
  );
}

function Licenses({ onBack }: { onBack: () => void }) {
  const [parts, setParts] = useState([fonts]);
  useEffect(() => {
    const [all] = Object.values(ALL);
    if (all) return void all().then((text) => setParts([text]));
    const read = Object.entries(PARTS).map(async ([path, load]) => `${path.split("/").slice(2, -1).join("/")}\n\n${await load()}`);
    void Promise.all(read).then((all) => setParts([fonts, ...all]));
  }, []);
  return (
    <section className="about is-licenses" aria-label="Licenses">
      <header>
        <HGIconButton icon="back" label="Back" onClick={onBack} />
        <h2 className="mac-title">Licenses</h2>
      </header>
      <div tabIndex={0} role="document" aria-label="Licenses">
        {parts.map((part) => part.replace(/\r/g, "").trim()).join("\n\n\n").split("\n\n").map((words, index) => <p key={index}>{words}</p>)}
      </div>
    </section>
  );
}
